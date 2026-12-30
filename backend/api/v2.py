from __future__ import annotations

import json
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from auth.dependencies import require_permissions
from auth.rbac import Permission
from auth.schemas import Principal
from config.settings import settings
from database import get_db
from mcphub.hub import mcp_hub
from mcphub.reconcile import reconcile_entities, sample_entity_snapshot
from models.auth import SecurityAuditEvent
from proactive.watcher import proactive_watcher, sample_telemetry_snapshot
from skills_engine.loader import skill_registry
from v2_graph.blind_review import blind_review_store
from v2_graph.coalescer import alarm_coalescer
from v2_graph.eval_suite import run_eval_suite
from v2_graph.execution_ports import (
    AnsibleExecutionAdapter,
    BatfishValidationGate,
    NornirExecutionAdapter,
    list_execution_ports,
)
from v2_graph.im_approval import IMApprovalAdapter, SUPPORTED_IM_CHANNELS
from v2_graph.itsm_adapter import JiraTicketAdapter, NetBoxBranchingGate, ServiceNowTicketAdapter
from v2_graph.memory_bridge import record_outcome_memory
from v2_graph.runtime_store import v2_runtime_store
from v2_graph.service import v2_graph_service
from v2_graph.tickets_port import adapter_registry_status

router = APIRouter(prefix="/api/v2", tags=["v2-command-center"])


class SkillMatchRequest(BaseModel):
    signal_family: str = ""
    text: str = ""
    max_hits: int = Field(default=2, ge=1, le=5)


class KillSwitchUpdateRequest(BaseModel):
    global_agent_paused: bool | None = None
    paused_site_ids: list[str] | None = None
    global_autonomy_level: str | None = None


class ProactiveScanRequest(BaseModel):
    snapshot: dict[str, Any] | None = None
    use_sample: bool = True
    persist_dedup: bool = False
    dispatch_incidents: bool = False


class SimulateIncidentRequest(BaseModel):
    scenario: str = Field(default="bgp_flap", pattern="^(bgp_flap|crc_errors|high_cpu|link_down|ip_mac_port_trace)$")
    kind: str = Field(default="alert", pattern="^(alert|early_warning)$")
    title: str | None = None
    site_id: str | None = None
    target: str | None = None


class ReconcileCheckRequest(BaseModel):
    snapshot: dict[str, Any] | None = None
    use_sample: bool = True
    min_match_pct: float | None = Field(default=None, ge=0.0, le=100.0)


class AlarmIntakeRequest(BaseModel):
    events: list[dict[str, Any]]
    dispatch_incidents: bool = False


class BlindReviewRequest(BaseModel):
    verdict: str = Field(pattern="^(accurate|partial|wrong|wrong_topology)$")
    notes: str = ""


class ExecutionPreviewRequest(BaseModel):
    executor: str = Field(default="ansible", pattern="^(ansible|nornir)$")
    target_host: str
    playbook_or_task: str = "safe_interface_check.yml"
    variables: dict[str, Any] = Field(default_factory=dict)
    check_mode: bool = True


class ResumeIncidentRequest(BaseModel):
    decision: str | None = None
    comment: str = ""
    credential_id: int | None = None
    dry_run: bool = True


class IMCardIssueRequest(BaseModel):
    thread_id: str


class ITSMSyncRequest(BaseModel):
    provider: str = Field(default="jira", pattern="^(jira|servicenow)$")


@router.get("/overview")
async def get_v2_overview(
    principal: Principal = Depends(require_permissions(Permission.CASES_READ.value)),
):
    incidents = await v2_graph_service.list_incidents(limit=30)
    waiting = sum(1 for item in incidents if item["status"] == "waiting_human")
    early = sum(1 for item in incidents if (item["state"] or {}).get("kind") == "early_warning")
    completed = sum(1 for item in incidents if item["status"] == "completed")
    total_tokens = sum(int(((item["state"] or {}).get("token_usage") or {}).get("total_tokens") or 0) for item in incidents)
    return {
        "version": "v0.4.0-roadmap",
        "kpis": {
            "active_incidents": len(incidents),
            "waiting_human": waiting,
            "early_warnings": early,
            "completed": completed,
            "total_tokens": total_tokens,
        },
        "kill_switch": v2_graph_service.get_kill_switch(),
        "mcp_servers": [d.model_dump() for d in mcp_hub.descriptors()],
        "skills_count": len(skill_registry.list_metadata()),
        "adapters": adapter_registry_status(),
        "llm_configured": bool(settings.llm_api_key),
        "llm_model": settings.llm_model_name,
    }


@router.get("/adapters/status")
async def get_adapters_status(
    principal: Principal = Depends(require_permissions(Permission.CASES_READ.value)),
):
    return adapter_registry_status()


@router.get("/mcp/status")
async def get_mcp_status(
    probe: bool = Query(default=False),
    principal: Principal = Depends(require_permissions(Permission.CASES_READ.value)),
):
    if probe:
        await mcp_hub.elastic.probe_capabilities()
    return {
        "servers": [d.model_dump() for d in mcp_hub.descriptors()],
        "recent_audit": mcp_hub.recent_audit(limit=20),
    }


@router.get("/skills")
async def list_skills(
    principal: Principal = Depends(require_permissions(Permission.CASES_READ.value)),
):
    return {"skills": [s.model_dump() for s in skill_registry.list_metadata()]}


@router.get("/skills/{name}")
async def get_skill_detail(
    name: str,
    vendor: str | None = Query(default=None),
    principal: Principal = Depends(require_permissions(Permission.CASES_READ.value)),
):
    skill = skill_registry.load_skill_body(name)
    if skill is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="skill_not_found")
    reference_content = None
    if vendor:
        try:
            reference_content = skill_registry.load_reference(name, vendor)
        except ValueError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    return {
        "skill": skill.model_dump(),
        "reference_vendor": vendor,
        "reference_content": reference_content,
    }


@router.post("/skills/match-test")
async def test_skill_match(
    payload: SkillMatchRequest,
    principal: Principal = Depends(require_permissions(Permission.CASES_READ.value)),
):
    matches = skill_registry.match_skills(
        signal_family=payload.signal_family,
        text=payload.text,
        max_hits=payload.max_hits,
    )
    return {"matches": matches}


@router.get("/kill-switch")
async def get_kill_switch(
    principal: Principal = Depends(require_permissions(Permission.CASES_READ.value)),
):
    return v2_graph_service.get_kill_switch()


@router.post("/kill-switch")
async def update_kill_switch(
    payload: KillSwitchUpdateRequest,
    principal: Principal = Depends(require_permissions(Permission.AUTOMATION_MANAGE.value)),
):
    try:
        return v2_graph_service.set_kill_switch(
            global_agent_paused=payload.global_agent_paused,
            paused_site_ids=payload.paused_site_ids,
            global_autonomy_level=payload.global_autonomy_level,
            actor_user_id=principal.user_id,
        )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc


@router.post("/proactive/scan")
async def run_proactive_scan(
    payload: ProactiveScanRequest,
    principal: Principal = Depends(require_permissions(Permission.CASES_READ.value)),
    db: Session = Depends(get_db),
):
    snapshot = payload.snapshot if payload.snapshot else (sample_telemetry_snapshot() if payload.use_sample else {})
    existing_keys = v2_runtime_store.load_proactive_dedup_keys(db) if payload.persist_dedup else set()
    result = proactive_watcher.evaluate(snapshot, existing_dedup_keys=existing_keys)
    if payload.persist_dedup and result["warnings"]:
        v2_runtime_store.save_proactive_dedup_keys(db, [w["dedup_key"] for w in result["warnings"]])

    dispatched: list[str] = []
    if payload.dispatch_incidents and Permission.PROBES_RUN.value in set(principal.permissions):
        rule_to_scenario = {
            "crc_error_slope": "crc_errors",
            "optical_rx_decay": "crc_errors",
            "bgp_flap_frequency": "bgp_flap",
            "netbox_intent_drift": "link_down",
        }
        seen_scenarios: set[str] = set()
        for warn in result["warnings"]:
            sc = rule_to_scenario.get(warn["rule_id"], "bgp_flap")
            if sc in seen_scenarios:
                continue
            seen_scenarios.add(sc)
            created = await v2_graph_service.start_incident(
                scenario=sc,
                kind="early_warning",
                simulation=True,
                title=warn["title"],
                site_id=warn["site_id"],
                initiator_id=str(principal.user_id),
                initiator_name=principal.username,
            )
            dispatched.append(created["thread_id"])
    result["dispatched_threads"] = dispatched
    return result


@router.get("/incidents")
async def list_v2_incidents(
    limit: int = Query(default=30, ge=1, le=100),
    principal: Principal = Depends(require_permissions(Permission.CASES_READ.value)),
):
    return {"incidents": await v2_graph_service.list_incidents(limit=limit)}


@router.get("/incidents/{thread_id}")
async def get_v2_incident(
    thread_id: str,
    principal: Principal = Depends(require_permissions(Permission.CASES_READ.value)),
):
    try:
        return await v2_graph_service.get_incident(thread_id)
    except LookupError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc


@router.post("/incidents/simulate")
async def simulate_v2_incident(
    payload: SimulateIncidentRequest,
    principal: Principal = Depends(require_permissions(Permission.PROBES_RUN.value)),
):
    return await v2_graph_service.start_incident(
        scenario=payload.scenario,
        kind=payload.kind,
        simulation=True,
        title=payload.title,
        site_id=payload.site_id,
        target=payload.target,
        initiator_id=str(principal.user_id),
        initiator_name=principal.username,
    )


@router.get("/reconcile/sample")
async def get_reconcile_sample(
    principal: Principal = Depends(require_permissions(Permission.CASES_READ.value)),
):
    return sample_entity_snapshot()


@router.post("/reconcile/check")
async def run_reconcile_check(
    payload: ReconcileCheckRequest,
    principal: Principal = Depends(require_permissions(Permission.CASES_READ.value)),
):
    snap = payload.snapshot if payload.snapshot else (sample_entity_snapshot() if payload.use_sample else {})
    return reconcile_entities(snap, min_match_pct=payload.min_match_pct)


@router.post("/intake")
async def intake_and_coalesce_alarms(
    payload: AlarmIntakeRequest,
    principal: Principal = Depends(require_permissions(Permission.PROBES_RUN.value)),
):
    result = alarm_coalescer.coalesce(payload.events)
    dispatched: list[str] = []
    if payload.dispatch_incidents:
        fam_to_scenario = {
            "bgp": "bgp_flap",
            "interface": "crc_errors",
            "optical": "crc_errors",
            "cpu": "high_cpu",
            "link": "link_down",
            "ip_trace": "ip_mac_port_trace",
        }
        for inc in result["incidents"][:10]:
            sc = fam_to_scenario.get(inc["signal_family"], "bgp_flap")
            created = await v2_graph_service.start_incident(
                scenario=sc,
                kind="alert",
                simulation=True,
                title=f"[聚合×{inc['coalesced_count']}] {inc['representative_device']} {inc['signal_family']}",
                site_id=inc["site_id"],
                initiator_id=str(principal.user_id),
                initiator_name=principal.username,
            )
            dispatched.append(created["thread_id"])
    result["dispatched_threads"] = dispatched
    return result


@router.post("/incidents/{thread_id}/review")
async def submit_blind_review(
    thread_id: str,
    payload: BlindReviewRequest,
    principal: Principal = Depends(require_permissions(Permission.CASES_READ.value)),
    db: Session = Depends(get_db),
):
    try:
        incident = await v2_graph_service.get_incident(thread_id)
    except LookupError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    saved = blind_review_store.save_review(
        db,
        thread_id=thread_id,
        verdict=payload.verdict,
        notes=payload.notes,
        reviewer_id=str(principal.user_id),
        reviewer_name=principal.username,
    )
    if payload.verdict == "accurate":
        st = incident["state"]
        record_outcome_memory(
            db,
            thread_id=thread_id,
            title=str(st.get("title") or thread_id),
            summary=f"盲评准确：{payload.notes or 'confirmed'}",
            site_id=str(st.get("site_id") or "default"),
            signal_family=str(st.get("signal_family") or "generic"),
            device_name=str(st.get("device_name") or "unknown"),
            skill_name=(st.get("active_skills") or [{}])[0].get("name") if st.get("active_skills") else None,
            confidence=0.95,
            success_score=1.0,
        )
    return saved


@router.get("/reviews/summary")
async def get_blind_review_summary(
    principal: Principal = Depends(require_permissions(Permission.CASES_READ.value)),
    db: Session = Depends(get_db),
):
    return blind_review_store.summarize(db)


@router.get("/execution/adapters")
async def get_execution_adapters(
    principal: Principal = Depends(require_permissions(Permission.CASES_READ.value)),
):
    return list_execution_ports()


@router.post("/execution/dry-run-preview")
async def preview_deterministic_execution(
    payload: ExecutionPreviewRequest,
    principal: Principal = Depends(require_permissions(Permission.CASES_READ.value)),
):
    batfish = BatfishValidationGate().validate_candidate(
        plan_hash="preview",
        target_device=payload.target_host,
    )
    adapter = AnsibleExecutionAdapter() if payload.executor == "ansible" else NornirExecutionAdapter()
    exec_preview = adapter.preview_or_execute(
        target_host=payload.target_host,
        playbook_or_task=payload.playbook_or_task,
        variables=payload.variables,
        check_mode=payload.check_mode,
    )
    return {"executor": exec_preview, "batfish_gate": batfish}


@router.post("/incidents/{thread_id}/resume")
async def resume_v2_incident(
    thread_id: str,
    payload: ResumeIncidentRequest,
    principal: Principal = Depends(require_permissions(Permission.APPROVALS_DECIDE.value)),
):
    try:
        return await v2_graph_service.resume_incident(
            thread_id,
            decision=payload.decision,
            comment=payload.comment,
            credential_id=payload.credential_id,
            dry_run=payload.dry_run,
            approver_id=str(principal.user_id),
            approver_name=principal.username,
        )
    except LookupError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except PermissionError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc


@router.post("/approvals/im/{channel}/card")
async def issue_im_approval_card(
    channel: str,
    payload: IMCardIssueRequest,
    principal: Principal = Depends(require_permissions(Permission.APPROVALS_REQUEST.value)),
    db: Session = Depends(get_db),
):
    if channel not in SUPPORTED_IM_CHANNELS:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="unsupported_im_channel")
    try:
        incident = await v2_graph_service.get_incident(payload.thread_id)
    except LookupError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    if not incident["interrupts"]:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="incident_not_waiting_for_approval")
    pending = incident["interrupts"][0]
    adapter = IMApprovalAdapter(channel)
    return adapter.issue_card(
        db,
        thread_id=payload.thread_id,
        title=str(incident["state"].get("title") or payload.thread_id),
        plan_hash=str(pending.get("plan_hash") or ""),
        initiator_id=str(pending.get("initiator_id") or incident["state"].get("initiator_id") or ""),
        actions=list(pending.get("actions") or []),
        actor_user_id=principal.user_id,
    )


@router.post("/approvals/im/{channel}/callback")
async def handle_im_approval_callback(
    channel: str,
    request: Request,
    db: Session = Depends(get_db),
):
    """HMAC-SHA256 verified IM callback endpoint with one-time anti-replay token & SoD."""
    if channel not in SUPPORTED_IM_CHANNELS:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="unsupported_im_channel")
    raw_body = await request.body()
    try:
        body = json.loads(raw_body.decode("utf-8"))
    except Exception as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="invalid_json") from exc

    timestamp = request.headers.get("x-im-timestamp", "")
    signature = request.headers.get("x-im-signature", "")
    adapter = IMApprovalAdapter(channel)
    try:
        accepted = adapter.validate_and_consume_callback(
            db,
            timestamp=timestamp,
            signature=signature,
            raw_body=raw_body,
            payload=body,
        )
        resumed = await v2_graph_service.resume_incident(
            accepted["thread_id"],
            decision=accepted["decision"],
            comment=f"[IM:{channel}] {accepted['comment']}",
            dry_run=True,
            approver_id=accepted["approver_id"],
            approver_name=accepted["approver_name"],
        )
        return {"accepted": True, "channel": channel, "incident": resumed}
    except PermissionError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc
    except LookupError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    except TimeoutError as exc:
        raise HTTPException(status_code=status.HTTP_410_GONE, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc


@router.post("/tickets/{thread_id}/sync-itsm")
async def sync_incident_to_itsm(
    thread_id: str,
    payload: ITSMSyncRequest,
    principal: Principal = Depends(require_permissions(Permission.TICKETS_MANAGE.value)),
):
    try:
        incident = await v2_graph_service.get_incident(thread_id)
    except LookupError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    title = f"[AgenticOps] {incident['state'].get('title') or thread_id}"
    summary = f"status={incident['status']} device={incident['state'].get('device_name')} evidence={len(incident['state'].get('evidence') or [])}"
    branch_gate = NetBoxBranchingGate().require_branch_for_change(
        plan_hash=str((incident["state"].get("remediation_plan") or {}).get("plan_hash") or "0" * 12)
    )
    if payload.provider == "servicenow":
        result = ServiceNowTicketAdapter().create_incident(thread_id=thread_id, title=title, summary=summary)
    else:
        result = JiraTicketAdapter().create_issue(thread_id=thread_id, title=title, summary=summary)
    return {"itsm": result, "netbox_branching": branch_gate}


@router.post("/eval/run")
async def run_v2_eval_suite(
    principal: Principal = Depends(require_permissions(Permission.CASES_READ.value)),
):
    return await run_eval_suite()


@router.get("/audit/events")
async def list_audit_events(
    limit: int = Query(default=40, ge=1, le=200),
    principal: Principal = Depends(require_permissions(Permission.AUDIT_READ.value)),
    db: Session = Depends(get_db),
):
    rows = db.query(SecurityAuditEvent).order_by(SecurityAuditEvent.id.desc()).limit(limit).all()
    return {
        "events": [
            {
                "id": r.id,
                "event_type": r.event_type,
                "outcome": r.outcome,
                "actor_user_id": r.actor_user_id,
                "target_type": r.target_type,
                "target_id": r.target_id,
                "event_hash": r.event_hash,
                "previous_event_hash": r.previous_event_hash,
                "details": r.details,
                "created_at": r.created_at.isoformat() if r.created_at else None,
            }
            for r in rows
        ]
    }
