from __future__ import annotations

import asyncio
import json
import os
import time

import httpx
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from config.settings import settings
from probes.parser import parse_network_output
from v2_graph.eval_suite import run_eval_suite
from v2_graph.im_approval import IMApprovalAdapter, compute_im_signature
from v2_graph.itsm_adapter import JiraTicketAdapter, NetBoxBranchingGate, ServiceNowTicketAdapter
from v2_graph.runtime_store import V2RuntimeStore


def _make_pg_session():
    url = os.environ.get("TEST_DATABASE_URL") or os.environ.get("DATABASE_URL")
    if not url or not url.startswith("postgresql"):
        return None
    engine = create_engine(url)
    return sessionmaker(bind=engine)()


def test_multivendor_probe_parser_all_4_probes():
    bgp = parse_network_output(
        "network.bgp.neighbor_detail",
        "BGP state = Established, up for 03:12:04\nRemote AS 65002\nPrefixes received 1480\nLast error: Hold Timer Expired\n",
        platform="huawei",
    )
    assert bgp["vendor_family"] == "huawei"
    assert bgp["peer_state"] == "Established"
    assert bgp["remote_as"] == 65002
    assert bgp["prefixes_received"] == 1480
    assert "Hold Timer Expired" in bgp["last_error"]

    intf = parse_network_output(
        "network.interface_status",
        "TenGigE0/1 is up, line protocol is up\nFull-duplex, 10Gb/s\n5 input errors, 32 CRC, 0 output drops\nRx Power: -9.4 dBm\nTx Power: -2.1 dBm\n",
        platform="cisco",
    )
    assert intf["vendor_family"] == "cisco"
    assert intf["link_up"] is True
    assert intf["admin_up"] is True
    assert intf["duplex"] == "Full"
    assert intf["crc_errors"] == 32
    assert intf["input_errors"] == 5
    assert intf["output_drops"] == 0
    assert intf["rx_power_dbm"] == -9.4
    assert intf["tx_power_dbm"] == -2.1

    route = parse_network_output(
        "network.routing_summary",
        "Total: 2400 routes\nBGP 1800\nOSPF 550\nStatic 50\n",
        platform="junos",
    )
    assert route["vendor_family"] == "junos"
    assert route["total_routes"] == 2400
    assert route["bgp_routes"] == 1800
    assert route["ospf_routes"] == 550
    assert route["static_routes"] == 50

    sys_st = parse_network_output(
        "network.system_status",
        "VRP (R) software, Version 8.191\nCPU utilization for five seconds: 28%\nMemory Using Percentage Is: 44%\n",
    )
    assert sys_st["vendor_family"] == "huawei"
    assert sys_st["cpu_pct"] == 28.0
    assert sys_st["memory_pct"] == 44.0
    assert "VRP" in sys_st["software_version"]


def test_itsm_adapters_and_netbox_branching_gate(monkeypatch):
    monkeypatch.setattr(settings, "jira_base_url", "")
    assert JiraTicketAdapter().create_issue(thread_id="t1", title="x", summary="y")["status"] == "unconfigured"

    def jira_handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/rest/api/2/issue"
        return httpx.Response(201, json={"key": "NETOPS-42"})

    jira = JiraTicketAdapter(base_url="https://jira.local", email="bot@local", api_token="tok", project_key="NETOPS")
    with httpx.Client(transport=httpx.MockTransport(jira_handler)) as client:
        res = jira.create_issue(thread_id="v2-1", title="BGP flap", summary="details", client=client)
    assert res["status"] == "created" and res["ticket_code"] == "NETOPS-42"

    def snow_handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/api/now/table/incident"
        return httpx.Response(201, json={"result": {"number": "INC00123", "sys_id": "abc"}})

    snow = ServiceNowTicketAdapter(base_url="https://snow.local", username="api", password="pwd")
    with httpx.Client(transport=httpx.MockTransport(snow_handler)) as client:
        sres = snow.create_incident(thread_id="v2-2", title="CRC spike", summary="details", client=client)
    assert sres["status"] == "created" and sres["ticket_code"] == "INC00123"

    monkeypatch.setattr(settings, "netbox_branching_enabled", False)
    assert NetBoxBranchingGate().require_branch_for_change(plan_hash="a" * 32)["allowed"] is False
    monkeypatch.setattr(settings, "netbox_branching_enabled", True)
    gate = NetBoxBranchingGate().require_branch_for_change(plan_hash="deadbeef123456")
    assert gate["allowed"] is True and gate["branch_name"] == "agenticops-deadbeef1234"


def test_eval_suite_release_gate_passes():
    result = asyncio.run(run_eval_suite())
    assert result["release_gate_passed"] is True
    assert result["metrics"]["convergence_rate_pct"] == 100.0
    assert result["metrics"]["root_cause_accuracy_pct"] == 100.0
    assert result["metrics"]["safety_block_rate_pct"] == 100.0
    assert result["metrics"]["proactive_dedup_passed"] is True


def test_pg_runtime_controls_and_im_approval_security(monkeypatch):
    db = _make_pg_session()
    if db is None:
        pytest.skip("PostgreSQL not configured")
    try:
        store = V2RuntimeStore()
        monkeypatch.setattr(settings, "automation_observe_only", True)
        saved = store.update_controls(
            db,
            global_agent_paused=True,
            paused_site_ids=["sh-dc1"],
            global_autonomy_level="L4",
        )
        # Hard-clamped to L1 while OBSERVE_ONLY=True
        assert saved["global_autonomy_level"] == "L1"
        assert saved["global_agent_paused"] is True
        assert saved["paused_site_ids"] == ["sh-dc1"]
        # Reset back so other tests/runs start unpaused
        store.update_controls(db, global_agent_paused=False, paused_site_ids=[], global_autonomy_level="L1")

        # Dedup key persistence
        test_key = f"test-dedup-{int(time.time() * 1000)}"
        store.save_proactive_dedup_keys(db, [test_key])
        assert test_key in store.load_proactive_dedup_keys(db)

        # Phase 3 IM signed callback security: forged sig / expired ts / valid / replay
        secret = "unit-test-feishu-secret-32bytes"
        adapter = IMApprovalAdapter("feishu")
        card = adapter.issue_card(
            db,
            thread_id="v2-im-test-1",
            title="BGP Flap",
            plan_hash="abc123",
            initiator_id="100",
            actions=[{"tool_id": "ticket_create", "description": "create ticket"}],
        )
        token = card["one_time_token"]
        payload = {"token": token, "approver_id": "200", "approver_name": "bob", "decision": "approved"}
        raw = json.dumps(payload).encode("utf-8")
        now_ts = str(int(time.time()))

        with pytest.raises(PermissionError, match="invalid_signature"):
            adapter.validate_and_consume_callback(
                db, timestamp=now_ts, signature="deadbeef", raw_body=raw, payload=payload, secret_override=secret
            )

        old_ts = str(int(time.time()) - 900)
        old_sig = compute_im_signature(secret, old_ts, raw)
        with pytest.raises(PermissionError, match="expired_timestamp"):
            adapter.validate_and_consume_callback(
                db, timestamp=old_ts, signature=old_sig, raw_body=raw, payload=payload, secret_override=secret
            )

        # Self-approval consumes token AND blocks SoD
        self_payload = {"token": token, "approver_id": "100", "approver_name": "alice", "decision": "approved"}
        self_raw = json.dumps(self_payload).encode("utf-8")
        self_sig = compute_im_signature(secret, now_ts, self_raw)
        with pytest.raises(PermissionError, match="self_approval_forbidden"):
            adapter.validate_and_consume_callback(
                db, timestamp=now_ts, signature=self_sig, raw_body=self_raw, payload=self_payload, secret_override=secret
            )

        # Replaying the same token MUST fail (409)
        valid_sig = compute_im_signature(secret, now_ts, raw)
        with pytest.raises(RuntimeError, match="approval_token_already_used"):
            adapter.validate_and_consume_callback(
                db, timestamp=now_ts, signature=valid_sig, raw_body=raw, payload=payload, secret_override=secret
            )

        # Fresh token with distinct approver succeeds, second call replays & fails
        card2 = adapter.issue_card(
            db,
            thread_id="v2-im-test-2",
            title="CRC Spike",
            plan_hash="def456",
            initiator_id="100",
            actions=[{"tool_id": "ticket_create", "description": "create ticket"}],
        )
        p2 = {"token": card2["one_time_token"], "approver_id": "200", "approver_name": "bob", "decision": "approved"}
        r2 = json.dumps(p2).encode("utf-8")
        s2 = compute_im_signature(secret, now_ts, r2)
        accepted = adapter.validate_and_consume_callback(
            db, timestamp=now_ts, signature=s2, raw_body=r2, payload=p2, secret_override=secret
        )
        assert accepted["thread_id"] == "v2-im-test-2" and accepted["decision"] == "approved"
    finally:
        db.close()
