from __future__ import annotations

import asyncio
import os

import pytest

from v2_graph.graph import normalize_postgres_conn_string
from v2_graph.service import V2GraphService


def _test_pg_url() -> str | None:
    url = os.environ.get("TEST_DATABASE_URL") or os.environ.get("DATABASE_URL")
    if not url or not url.startswith("postgresql"):
        return None
    return normalize_postgres_conn_string(url)


def test_v2_langgraph_multi_round_interrupt_and_sod_memory():
    async def _run():
        svc = V2GraphService(use_memory_saver=True)
        started = await svc.start_incident(
            scenario="bgp_flap",
            kind="early_warning",
            simulation=True,
            initiator_id="10",
            initiator_name="alice",
        )
        assert started["status"] == "waiting_human"
        assert started["interrupts"]
        state = started["state"]
        # Multi-round preserved Round 0 evidence (netbox/zabbix/elastic) AND added Round 1 probe.
        sources = {ev["source"] for ev in state["evidence"]}
        assert {"netbox", "zabbix", "elastic", "device_probe"} <= sources
        assert state["diagnostic_rounds"] == 2
        assert state["critic"]["passed"] is True
        assert state["remediation_plan"]["safety_passed"] is True
        assert state["active_skills"][0]["name"] == "bgp-flap-triage"
        assert state["vendor_reference_loaded"] == "bgp-flap-triage/huawei"

        # SoD: initiator cannot self-approve
        with pytest.raises(PermissionError, match="self_approval_forbidden"):
            await svc.resume_incident(
                started["thread_id"],
                decision="approved",
                approver_id="10",
                approver_name="alice",
            )

        resumed = await svc.resume_incident(
            started["thread_id"],
            decision="approved",
            comment="peer verified",
            dry_run=True,
            approver_id="20",
            approver_name="bob",
        )
        assert resumed["status"] == "completed"
        assert resumed["state"]["execution_result"]["dry_run"] is True
        assert resumed["state"]["ticket"]["ticket_code"].startswith("TKT-V2-")

        # Kill Switch immediately blocks new incident before skill_select/diagnose_round
        svc.set_kill_switch(global_agent_paused=True)
        paused = await svc.start_incident(scenario="crc_errors", simulation=True, initiator_id="10", initiator_name="alice")
        assert paused["status"] == "paused_by_kill_switch"
        assert paused["state"]["kill_switch_hit"] is True
        assert paused["state"].get("diagnostic_rounds", 0) == 0

    asyncio.run(_run())


def test_v2_langgraph_postgres_checkpoint_roundtrip():
    pg_url = _test_pg_url()
    if not pg_url:
        pytest.skip("PostgreSQL TEST_DATABASE_URL/DATABASE_URL not configured")

    async def _run():
        svc1 = V2GraphService(use_memory_saver=False, database_url=pg_url)
        created = await svc1.start_incident(
            scenario="crc_errors",
            kind="alert",
            simulation=True,
            initiator_id="101",
            initiator_name="admin",
        )
        assert created["status"] == "waiting_human"
        thread_id = created["thread_id"]

        # Simulate a fresh process instance reloading state from PostgreSQL 16 checkpoints.
        svc2 = V2GraphService(use_memory_saver=False, database_url=pg_url)
        reloaded = await svc2.get_incident(thread_id)
        assert reloaded["status"] == "waiting_human"
        assert reloaded["state"]["active_skills"][0]["name"] == "interface-crc-errors"

        completed = await svc2.resume_incident(
            thread_id,
            decision="rejected",
            comment="schedule maintenance window",
            approver_id="202",
            approver_name="approver",
        )
        assert completed["status"] == "rejected"

    asyncio.run(_run())
