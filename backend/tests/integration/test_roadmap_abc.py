from __future__ import annotations

import asyncio
import os
import time

import httpx
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from config.settings import settings
from mcphub.elastic_router import ElasticMCPRouter
from mcphub.reconcile import normalize_entity_name, reconcile_entities, sample_entity_snapshot
from mcphub.zabbix_client import ZabbixMCPClient
from skills_engine.loader import SkillRegistry
from v2_graph.blind_review import BlindReviewStore
from v2_graph.coalescer import AlarmCoalescer
from v2_graph.execution_ports import (
    AnsibleExecutionAdapter,
    BatfishValidationGate,
    NornirExecutionAdapter,
)
from v2_graph.memory_bridge import record_outcome_memory, retrieve_scoped_memories
from v2_graph.service import V2GraphService


def _make_pg_session():
    url = os.environ.get("TEST_DATABASE_URL") or os.environ.get("DATABASE_URL")
    if not url or not url.startswith("postgresql"):
        return None
    engine = create_engine(url)
    return sessionmaker(bind=engine)()


def test_reconcile_entity_gate_catches_mismatch_and_orphans():
    assert normalize_entity_name("CORE-SW-SH-01.corp.local") == "core-sw-sh-01"
    res = reconcile_entities(sample_entity_snapshot(), min_match_pct=95.0)
    assert res["match_rate_pct"] == 100.0
    assert res["gate_passed"] is True
    assert "zabbix:CORE-SW-SH-01.corp.local" in res["alias_suggestions"]
    assert res["orphan_zabbix"][0]["raw_name"] == "legacy-lab-sw-99"

    # When ELK is missing a device, gate must fail (< 95%)
    degraded = sample_entity_snapshot()
    degraded["elk"] = degraded["elk"][:2]
    dres = reconcile_entities(degraded, min_match_pct=95.0)
    assert dres["match_rate_pct"] == 50.0
    assert dres["gate_passed"] is False
    assert len(dres["missing_in_elk"]) == 2


def test_zabbix_70_profile_mapping_and_rate_limit(monkeypatch):
    monkeypatch.setattr(settings, "automation_observe_only", False)
    client = ZabbixMCPClient(
        mcp_url="",
        profile="mpeirone_3tool",
        read_only=True,
        rpm_limit=2,
    )
    assert client.resolve_remote_tool("zabbix_problem_get") == "zabbix_alerts"
    assert client.resolve_remote_tool("zabbix_item_history") == "zabbix_history"
    assert "zabbix_event_ack" not in client.descriptor().allowed_tools

    # Write tool blocked even when observe_only=False because read_only=True
    blocked = asyncio.run(client.call_tool("zabbix_event_ack", {"event_id": "1"}))
    assert blocked.status == "blocked" and blocked.error_hint == "zabbix_read_only_enforced"

    # RPM limit blocks the 3rd call inside 60s
    r1 = asyncio.run(client.call_tool("zabbix_problem_get", {"host": "sw1"}))
    r2 = asyncio.run(client.call_tool("zabbix_problem_get", {"host": "sw2"}))
    r3 = asyncio.run(client.call_tool("zabbix_problem_get", {"host": "sw3"}))
    assert r1.status == "unavailable" and r2.status == "unavailable"
    assert r3.status == "blocked" and r3.error_hint == "rate_limit_exceeded"


def test_elk_7x_anchored_window_query_guardrails():
    router = ElasticMCPRouter(mode="auto", elk_url="", kibana_url="https://kibana7.local", version_hint="7.17")
    assert router.compat_dialect() == "dsl_7x"
    res = asyncio.run(
        router.search_anchored_window(device_ip="10.10.0.1", hostname="edge-gw-sh-01", keywords=["BGP", "HOLD_TIMER"], minutes=15)
    )
    assert res.status == "unavailable"
    assert "10.10.0.1" in res.data["query"]
    assert res.deep_link and "now-15m" in res.deep_link


def test_alarm_coalescer_30s_window_reduces_storm():
    coalescer = AlarmCoalescer(window_seconds=30)
    now = 1_700_000_010.0
    events = [
        {"site_id": "sh-dc1", "device_name": f"acc-{i}", "target": f"10.10.1.{i}", "signal_family": "link", "severity": "major", "timestamp": now}
        for i in range(1, 51)
    ]
    res = coalescer.coalesce(events, now_ts=now)
    assert res["raw_event_count"] == 50
    assert res["coalesced_incident_count"] == 1
    assert res["noise_reduction_pct"] == 98.0


def test_ip_mac_port_trace_skill_and_topology_first_graph():
    reg = SkillRegistry()
    hits = reg.match_skills(signal_family="ip_trace", text="未知 IP 10.10.20.88 端口溯源")
    assert hits and hits[0]["name"] == "ip-mac-port-trace"

    async def _run():
        svc = V2GraphService(use_memory_saver=True)
        started = await svc.start_incident(
            scenario="ip_mac_port_trace",
            kind="alert",
            simulation=True,
            initiator_id="1",
            initiator_name="op",
        )
        assert started["status"] == "waiting_human"
        st = started["state"]
        nodes = [t["node"] for t in st["timeline"]]
        assert nodes.index("anchor_topology") < nodes.index("gather_signals_parallel")
        assert st["anchored_topology"]["device_ip"] == "10.10.20.254"
        assert st["active_skills"][0]["name"] == "ip-mac-port-trace"

    asyncio.run(_run())


def test_iteration_c_execution_ports_and_batfish(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "automation_observe_only", True)
    pb = tmp_path / "safe_check.yml"
    pb.write_text("---\n", encoding="utf-8")
    ansible = AnsibleExecutionAdapter(enabled=True, playbook_dir=str(tmp_path))
    preview = ansible.preview_or_execute(target_host="edge-gw-sh-01", playbook_or_task="safe_check.yml", check_mode=False)
    # Even with check_mode=False, OBSERVE_ONLY forces --check --diff
    assert preview["status"] == "preview_ready"
    assert "--check" in preview["command_preview"] and "--diff" in preview["command_preview"]

    traversal = ansible.preview_or_execute(target_host="edge-gw-sh-01", playbook_or_task="../secret.yml")
    assert traversal["status"] == "blocked"

    nornir = NornirExecutionAdapter(enabled=True)
    nres = nornir.preview_or_execute(target_host="edge-gw-sh-01", playbook_or_task="get_interfaces", check_mode=False)
    assert nres["dry_run"] is True and nres["status"] == "preview_ready"

    assert BatfishValidationGate(url="").validate_candidate(plan_hash="abc", target_device="sw1")["status"] == "skipped_unconfigured"

    def bf_handler(req: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"passed": False, "findings": ["acl_drops_mgmt"]})

    with httpx.Client(transport=httpx.MockTransport(bf_handler)) as client:
        bf_fail = BatfishValidationGate(url="https://batfish.local").validate_candidate(
            plan_hash="abc", target_device="sw1", client=client
        )
    assert bf_fail["passed"] is False and bf_fail["status"] == "failed"


def test_iteration_b_memory_isolation_and_blind_review_gate():
    db = _make_pg_session()
    if db is None:
        pytest.skip("PostgreSQL not configured")
    try:
        tid_ok = f"v2-mem-ok-{int(time.time() * 1000)}"
        tid_other = f"v2-mem-other-{int(time.time() * 1000)}"
        record_outcome_memory(
            db,
            thread_id=tid_ok,
            title="SH BGP Hold Timer outcome",
            summary="Optic clean resolved flap",
            site_id="sh-dc1",
            signal_family="bgp",
            device_name="edge-gw-sh-01",
            skill_name="bgp-flap-triage",
        )
        record_outcome_memory(
            db,
            thread_id=tid_other,
            title="BJ BGP Hold Timer outcome",
            summary="Peer policy fix",
            site_id="bj-dc1",
            signal_family="bgp",
            device_name="edge-gw-bj-01",
            skill_name="bgp-flap-triage",
        )
        hits = retrieve_scoped_memories(db, site_id="sh-dc1", signal_family="bgp", limit=5)
        titles = [h["title"] for h in hits]
        assert "SH BGP Hold Timer outcome" in titles
        # Strict site isolation: bj-dc1 must NOT leak into sh-dc1
        assert "BJ BGP Hold Timer outcome" not in titles

        store = BlindReviewStore()
        store.save_review(db, thread_id=f"rv-1-{int(time.time())}", verdict="accurate", reviewer_id="2", reviewer_name="bob")
        summary = store.summarize(db)
        assert summary["total_reviews"] >= 1
        assert "top3_accuracy_pct" in summary and "stage3_gate_passed" in summary
    finally:
        db.close()
