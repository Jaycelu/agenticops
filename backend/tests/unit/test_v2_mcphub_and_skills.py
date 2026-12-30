from __future__ import annotations

import asyncio

import pytest

from mcphub.contracts import DeepLinkBuilder, ElasticMode
from mcphub.elastic_router import ElasticMCPRouter, build_7x_dsl_query, validate_readonly_esql
from mcphub.hub import MCPHub
from mcphub.probe_mcp_server import build_probe_mcp_server, parse_probe_output
from proactive.watcher import ProactiveWatcher, sample_telemetry_snapshot
from skills_engine.loader import (
    SkillRegistry,
    compute_effective_autonomy,
    intersect_allowed_tools,
)
from v2_graph.tickets_port import BuiltinTicketApprovalAdapter


def test_elastic_router_dual_mode_detection():
    unconfigured = ElasticMCPRouter(mode="auto", kibana_url="", elk_url="", api_key="", version_hint="")
    assert unconfigured.detect_mode() == ElasticMode.UNCONFIGURED

    native_93 = ElasticMCPRouter(
        mode="auto",
        kibana_url="https://kibana.corp.local",
        elk_url="https://es.corp.local",
        api_key="test-key",
        version_hint="9.3.0",
    )
    assert native_93.detect_mode() == ElasticMode.NATIVE_AGENT_BUILDER

    compat_8 = ElasticMCPRouter(
        mode="auto",
        kibana_url="https://kibana.corp.local",
        elk_url="https://es.corp.local",
        api_key="",
        version_hint="8.15.2",
    )
    assert compat_8.detect_mode() == ElasticMode.COMPAT_FASTMCP
    assert compat_8.compat_dialect() == "esql_8x"

    compat_7 = ElasticMCPRouter(
        mode="auto",
        kibana_url="",
        elk_url="https://es7.corp.local",
        version_hint="7.17.18",
    )
    assert compat_7.detect_mode() == ElasticMode.COMPAT_FASTMCP
    assert compat_7.compat_dialect() == "dsl_7x"


def test_esql_and_7x_dsl_guardrails():
    q = validate_readonly_esql("FROM logs-* | WHERE @timestamp >= NOW() - 1 hour | LIMIT 5000")
    assert "| LIMIT 200" in q

    q_auto_limit = validate_readonly_esql("FROM logs-* | WHERE @timestamp >= NOW() - 1 hour")
    assert q_auto_limit.endswith("| LIMIT 200")

    for bad in [
        "DELETE FROM logs-* WHERE @timestamp < NOW()",
        "FROM logs-* | WHERE message == 'hi'",
        "FROM logs-* | WHERE @timestamp >= NOW() - 1 hour; DROP TABLE x",
        "SELECT * FROM logs-*",
    ]:
        with pytest.raises(ValueError):
            validate_readonly_esql(bad)

    idx, dsl = build_7x_dsl_query(index="netops-*", query_text="BGP AND HOLD_TIMER", minutes=60, agg_field="host.name.keyword")
    assert idx == "netops-*"
    assert dsl["size"] == 0
    assert "aggs" in dsl
    with pytest.raises(ValueError):
        build_7x_dsl_query(index="../secret", query_text="x")


def test_deep_link_builder_rejects_unsafe_scheme():
    assert DeepLinkBuilder.netbox_device("javascript:alert(1)", 1) is None
    assert DeepLinkBuilder.kibana_discover("https://kibana.local", query="BGP flap").startswith(
        "https://kibana.local/app/discover#/"
    )
    assert DeepLinkBuilder.zabbix_problem("https://zbx.local", host_name="edge-1").startswith(
        "https://zbx.local/zabbix.php?"
    )


def test_probe_output_parsing_and_mcp_server_registration():
    bgp_parsed = parse_probe_output(
        "network.bgp.neighbor_detail",
        "BGP state = Active, up for 00:00:00\nLast reset 00:01:02: Hold Timer Expired\n",
    )
    assert bgp_parsed["peer_state"] == "Active"
    assert "Hold Timer Expired" in bgp_parsed["last_error"]

    intf_parsed = parse_probe_output(
        "network.interface_status",
        "100GE1/0/1 current state : UP\nLine protocol current state : UP\nCRC: 1842\nRx Power: -9.8 dBm\n12 input errors",
    )
    assert intf_parsed["crc_errors"] == 1842
    assert intf_parsed["rx_power_dbm"] == -9.8
    assert intf_parsed["input_errors"] == 12
    assert intf_parsed["link_up"] is True

    server = build_probe_mcp_server()
    assert server is not None


def test_skills_engine_progressive_disclosure_and_guardrails():
    reg = SkillRegistry()
    meta = reg.list_metadata()
    names = {m.name for m in meta}
    assert {"bgp-flap-triage", "interface-crc-errors", "high-cpu-control-plane", "link-down-impact-analysis"} <= names

    hits = reg.match_skills(signal_family="bgp", text="BGP peer 10.255.1.2 HOLD_TIMER flap")
    assert hits and hits[0]["name"] == "bgp-flap-triage"

    body = reg.load_skill_body("bgp-flap-triage")
    assert body is not None and "假设树" in body.body

    ref = reg.load_reference("bgp-flap-triage", "huawei")
    assert ref is not None and len(ref) > 20

    with pytest.raises(ValueError):
        reg.load_reference("bgp-flap-triage", "../SKILL")

    assert compute_effective_autonomy("L4", "L1") == "L1"
    assert compute_effective_autonomy("L1", "L3") == "L1"

    tools_obs = intersect_allowed_tools(
        body,
        policy_read_only={"elk_execute_esql", "network.bgp.neighbor_detail"},
        policy_guarded_write={"ticket_create"},
        observe_only=True,
    )
    assert tools_obs["read_only"] == ["elk_execute_esql", "network.bgp.neighbor_detail"]
    assert tools_obs["guarded_write"] == []


def test_mcphub_blocks_disallowed_tool():
    hub = MCPHub()
    res = asyncio.run(
        hub.invoke(
            "zabbix_event_ack",
            {"event_id": "100"},
            allowed_tools={"elk_search_logs"},
            correlation_id="corr-test",
        )
    )
    assert res.status == "blocked"
    assert hub.recent_audit(limit=5)[-1]["status"] == "blocked"


def test_proactive_watcher_rules_and_dedup():
    watcher = ProactiveWatcher()
    snap = sample_telemetry_snapshot()
    first = watcher.evaluate(snap)
    rule_ids = {w["rule_id"] for w in first["warnings"]}
    assert rule_ids == {
        "crc_error_slope",
        "optical_rx_decay",
        "bgp_flap_frequency",
        "netbox_intent_drift",
    }
    existing = {w["dedup_key"] for w in first["warnings"]}
    second = watcher.evaluate(snap, existing_dedup_keys=existing)
    assert second["warnings_count"] == 0
    assert second["suppressed_duplicates"] == 4


def test_builtin_approval_adapter_enforces_sod():
    adapter = BuiltinTicketApprovalAdapter()
    ok, reason = adapter.validate_decision(initiator_id="1", approver_id="1", decision="approved")
    assert not ok and reason == "self_approval_forbidden"

    ok2, reason2 = adapter.validate_decision(initiator_id="1", approver_id="2", decision="approved")
    assert ok2 and reason2 is None
