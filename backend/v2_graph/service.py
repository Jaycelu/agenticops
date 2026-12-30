from __future__ import annotations

import asyncio
import sys
import uuid
from contextlib import asynccontextmanager
from typing import Any, AsyncIterator, Awaitable, Callable, TypeVar

from langgraph.checkpoint.memory import MemorySaver
from langgraph.types import Command

from config.settings import settings
from database import SessionLocal
from v2_graph.graph import build_incident_graph, normalize_postgres_conn_string
from v2_graph.tickets_port import builtin_ticket_adapter

_T = TypeVar("_T")


async def _run_pg_compatible(coro_factory: Callable[[], Awaitable[_T]]) -> _T:
    """psycopg v3 async rejects Windows ProactorEventLoop; run on SelectorEventLoop thread when needed."""
    if sys.platform == "win32":
        loop = asyncio.get_running_loop()
        if isinstance(loop, asyncio.ProactorEventLoop):
            def _worker() -> _T:
                selector = asyncio.SelectorEventLoop()
                asyncio.set_event_loop(selector)
                try:
                    return selector.run_until_complete(coro_factory())
                finally:
                    try:
                        selector.run_until_complete(selector.shutdown_asyncgens())
                    finally:
                        asyncio.set_event_loop(None)
                        selector.close()

            return await asyncio.to_thread(_worker)
    return await coro_factory()

_SCENARIO_DEFAULTS: dict[str, dict[str, str]] = {
    "bgp_flap": {
        "title": "edge-gw-sh-01 BGP 邻居 10.255.1.2 震荡（HOLD_TIMER 超时）",
        "severity": "major",
        "signal_family": "bgp",
        "site_id": "sh-dc1",
        "device_name": "edge-gw-sh-01",
        "target": "10.255.1.2",
    },
    "crc_errors": {
        "title": "core-sw-sh-01 100GE1/0/1 CRC 误码飙升与光功率衰减",
        "severity": "major",
        "signal_family": "interface",
        "site_id": "sh-dc1",
        "device_name": "core-sw-sh-01",
        "target": "100GE1/0/1",
    },
    "high_cpu": {
        "title": "agg-router-bj-01 控制面 CPU 周期性飙高至 91%",
        "severity": "warning",
        "signal_family": "cpu",
        "site_id": "bj-dc1",
        "device_name": "agg-router-bj-01",
        "target": "control-plane",
    },
    "link_down": {
        "title": "edge-fw-sh-02 xe-0/0/1 主上联 Link Down（聚合 6 台下游告警）",
        "severity": "critical",
        "signal_family": "link",
        "site_id": "sh-dc1",
        "device_name": "edge-fw-sh-02",
        "target": "xe-0/0/1",
    },
    "ip_mac_port_trace": {
        "title": "未知 IP 10.10.20.88 定位与接入交换机端口溯源",
        "severity": "minor",
        "signal_family": "ip_trace",
        "site_id": "sh-dc1",
        "device_name": "agg-gw-sh-01",
        "target": "10.10.20.88",
    },
}


class V2GraphService:
    """Durable LangGraph facade using PostgreSQL AsyncPostgresSaver (or MemorySaver in unit tests)."""

    def __init__(self, *, use_memory_saver: bool = False, database_url: str | None = None) -> None:
        self.use_memory_saver = use_memory_saver
        self.database_url = database_url
        self._memory_saver: MemorySaver | None = MemorySaver() if use_memory_saver else None
        self._known_threads: list[str] = []
        self._pg_setup_done = False
        # Runtime kill switch (initialized from settings; persist in DB in Phase 2 multi-worker).
        self.global_agent_paused: bool = bool(settings.v2_global_agent_paused)
        self.paused_site_ids: set[str] = {
            s.strip() for s in (settings.v2_paused_site_ids or "").split(",") if s.strip()
        }

    def get_kill_switch(self) -> dict[str, Any]:
        if not self.use_memory_saver:
            try:
                from v2_graph.runtime_store import v2_runtime_store

                db = SessionLocal()
                try:
                    return v2_runtime_store.get_controls(db)
                finally:
                    db.close()
            except Exception:
                pass
        return {
            "global_agent_paused": self.global_agent_paused,
            "paused_site_ids": sorted(self.paused_site_ids),
            "global_autonomy_level": "L1" if settings.automation_observe_only else "L2",
            "observe_only": bool(settings.automation_observe_only),
            "persisted": False,
        }

    def set_kill_switch(
        self,
        *,
        global_agent_paused: bool | None = None,
        paused_site_ids: list[str] | None = None,
        global_autonomy_level: str | None = None,
        actor_user_id: int | None = None,
    ) -> dict[str, Any]:
        if global_agent_paused is not None:
            self.global_agent_paused = bool(global_agent_paused)
        if paused_site_ids is not None:
            self.paused_site_ids = {s.strip() for s in paused_site_ids if s and s.strip()}
        if not self.use_memory_saver:
            from audit.service import security_audit_service
            from v2_graph.runtime_store import v2_runtime_store

            db = SessionLocal()
            try:
                updated = v2_runtime_store.update_controls(
                    db,
                    global_agent_paused=global_agent_paused,
                    paused_site_ids=paused_site_ids,
                    global_autonomy_level=global_autonomy_level,
                )
                security_audit_service.append(
                    db,
                    event_type="v2.runtime_controls.updated",
                    outcome="success",
                    actor_user_id=actor_user_id,
                    target_type="v2_runtime_controls",
                    target_id="global",
                    details=updated,
                )
                db.commit()
                self.global_agent_paused = bool(updated["global_agent_paused"])
                self.paused_site_ids = set(updated["paused_site_ids"])
                return updated
            finally:
                db.close()
        return self.get_kill_switch()

    def is_paused(self, site_id: str) -> bool:
        controls = self.get_kill_switch()
        return bool(controls.get("global_agent_paused")) or (site_id in set(controls.get("paused_site_ids") or []))

    @asynccontextmanager
    async def _open_graph(self) -> AsyncIterator[Any]:
        if self.use_memory_saver:
            graph = build_incident_graph(
                checkpointer=self._memory_saver,
                is_paused_fn=self.is_paused,
                ticket_db_factory=None,
            )
            yield graph
            return

        from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver

        conn_str = normalize_postgres_conn_string(self.database_url or settings.database_url)
        async with AsyncPostgresSaver.from_conn_string(conn_str) as checkpointer:
            if not self._pg_setup_done:
                await checkpointer.setup()
                self._pg_setup_done = True
            graph = build_incident_graph(
                checkpointer=checkpointer,
                is_paused_fn=self.is_paused,
                ticket_db_factory=SessionLocal,
            )
            yield graph

    def _serialize_snapshot(self, thread_id: str, snapshot: Any) -> dict[str, Any]:
        values = dict(getattr(snapshot, "values", None) or {})
        interrupts: list[dict[str, Any]] = []
        for task in getattr(snapshot, "tasks", None) or ():
            for item in getattr(task, "interrupts", None) or ():
                val = getattr(item, "value", None)
                interrupts.append(val if isinstance(val, dict) else {"message": str(val)})
        status = values.get("status") or "unknown"
        if interrupts:
            status = "waiting_human"
        return {
            "thread_id": thread_id,
            "status": status,
            "next_nodes": list(getattr(snapshot, "next", None) or ()),
            "interrupts": interrupts,
            "state": values,
        }

    async def start_incident(
        self,
        *,
        scenario: str = "bgp_flap",
        kind: str = "alert",
        simulation: bool = True,
        title: str | None = None,
        severity: str | None = None,
        signal_family: str | None = None,
        site_id: str | None = None,
        device_name: str | None = None,
        target: str | None = None,
        initiator_id: str = "system",
        initiator_name: str = "system",
    ) -> dict[str, Any]:
        defaults = _SCENARIO_DEFAULTS.get(scenario, _SCENARIO_DEFAULTS["bgp_flap"])
        thread_id = f"v2-{scenario}-{uuid.uuid4().hex[:8]}"
        controls = self.get_kill_switch()
        initial_state: dict[str, Any] = {
            "schema_version": "v2.0",
            "thread_id": thread_id,
            "kind": kind if kind in {"alert", "early_warning"} else "alert",
            "scenario": scenario,
            "simulation": bool(simulation),
            "title": title or defaults["title"],
            "severity": severity or defaults["severity"],
            "signal_family": signal_family or defaults["signal_family"],
            "site_id": site_id or defaults["site_id"],
            "device_name": device_name or defaults["device_name"],
            "target": target or defaults["target"],
            "initiator_id": str(initiator_id),
            "initiator_name": initiator_name,
            "global_autonomy_level": str(controls.get("global_autonomy_level") or ("L1" if settings.automation_observe_only else "L2")),
        }
        config = {"configurable": {"thread_id": thread_id}}

        async def _op() -> dict[str, Any]:
            async with self._open_graph() as graph:
                await graph.ainvoke(initial_state, config=config)
                snapshot = await graph.aget_state(config)
            return self._serialize_snapshot(thread_id, snapshot)

        result = await _run_pg_compatible(_op) if not self.use_memory_saver else await _op()
        if thread_id not in self._known_threads:
            self._known_threads.append(thread_id)
        return result

    async def resume_incident(
        self,
        thread_id: str,
        *,
        decision: str | None = None,
        comment: str = "",
        credential_id: int | None = None,
        dry_run: bool = True,
        approver_id: str = "",
        approver_name: str = "",
    ) -> dict[str, Any]:
        config = {"configurable": {"thread_id": thread_id}}

        async def _op() -> dict[str, Any]:
            async with self._open_graph() as graph:
                snapshot = await graph.aget_state(config)
                if snapshot is None or not getattr(snapshot, "values", None):
                    raise LookupError("incident_not_found")
                serialized = self._serialize_snapshot(thread_id, snapshot)
                if not serialized["interrupts"]:
                    raise ValueError("incident_not_waiting_for_resume")

                pending = serialized["interrupts"][0]
                if pending.get("type") == "approval_required":
                    ok, reason = builtin_ticket_adapter.validate_decision(
                        initiator_id=str(pending.get("initiator_id") or serialized["state"].get("initiator_id") or ""),
                        approver_id=str(approver_id),
                        decision=decision or "",
                    )
                    if not ok:
                        raise PermissionError(reason or "approval_rejected")
                    resume_payload = {
                        "decision": (decision or "").strip().lower(),
                        "comment": comment[:500],
                        "dry_run": bool(dry_run or settings.automation_observe_only),
                        "approver_id": str(approver_id),
                        "approver_name": approver_name,
                    }
                else:
                    if not credential_id or credential_id <= 0:
                        raise ValueError("positive_credential_id_required")
                    resume_payload = {"credential_id": int(credential_id)}

                await graph.ainvoke(Command(resume=resume_payload), config=config)
                updated = await graph.aget_state(config)
            return self._serialize_snapshot(thread_id, updated)

        return await _run_pg_compatible(_op) if not self.use_memory_saver else await _op()

    async def get_incident(self, thread_id: str) -> dict[str, Any]:
        config = {"configurable": {"thread_id": thread_id}}

        async def _op() -> dict[str, Any]:
            async with self._open_graph() as graph:
                snapshot = await graph.aget_state(config)
                if snapshot is None or not getattr(snapshot, "values", None):
                    raise LookupError("incident_not_found")
            return self._serialize_snapshot(thread_id, snapshot)

        return await _run_pg_compatible(_op) if not self.use_memory_saver else await _op()

    async def list_incidents(self, limit: int = 30) -> list[dict[str, Any]]:
        thread_ids: list[str] = list(reversed(self._known_threads))
        if not self.use_memory_saver:
            try:
                from sqlalchemy import text

                db = SessionLocal()
                try:
                    exists = db.execute(text("SELECT to_regclass('public.checkpoints')")).scalar()
                    if exists:
                        rows = db.execute(
                            text(
                                "SELECT thread_id, MAX(checkpoint_id) AS latest_cp "
                                "FROM checkpoints WHERE thread_id LIKE 'v2-%' "
                                "GROUP BY thread_id ORDER BY latest_cp DESC LIMIT :lim"
                            ),
                            {"lim": max(1, min(limit, 100))},
                        ).fetchall()
                        for row in rows:
                            tid = str(row[0])
                            if tid not in thread_ids:
                                thread_ids.append(tid)
                finally:
                    db.close()
            except Exception:
                pass

        items: list[dict[str, Any]] = []
        for tid in thread_ids[: max(1, min(limit, 100))]:
            try:
                items.append(await self.get_incident(tid))
            except Exception:
                continue
        return items


v2_graph_service = V2GraphService()
