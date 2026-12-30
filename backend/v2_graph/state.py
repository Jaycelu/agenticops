from __future__ import annotations

from typing import Annotated, Any, Literal, TypedDict

from pydantic import BaseModel, Field


class EvidenceItem(BaseModel):
    id: str
    source: str  # netbox | zabbix | elastic | device_probe | proactive_rule
    tool_name: str
    summary: str
    collected_at: str
    direct_device: bool = False
    contradicts: list[str] = Field(default_factory=list)
    deep_link: str | None = None
    data: dict[str, Any] = Field(default_factory=dict)


class Hypothesis(BaseModel):
    id: str
    title: str
    confidence: float = Field(ge=0.0, le=1.0)
    supporting_evidence_ids: list[str] = Field(default_factory=list)
    contradicting_evidence_ids: list[str] = Field(default_factory=list)
    verification_gap: str | None = None


class CriticFinding(BaseModel):
    passed: bool
    verdict: Literal["confirmed", "needs_evidence", "escalate"]
    reasons: list[str] = Field(default_factory=list)
    independent_sources: int = 0
    has_direct_device_evidence: bool = False
    contradiction_count: int = 0
    primary_hypothesis_id: str | None = None


class PlanAction(BaseModel):
    action_id: str
    tool_id: str
    description: str
    risk_level: Literal["low", "medium", "high"]
    target: str
    rollback_hint: str
    requires_approval: bool = True


class RemediationCandidate(BaseModel):
    summary: str
    effective_autonomy: str = "L0"
    observe_only: bool = True
    actions: list[PlanAction] = Field(default_factory=list)
    plan_hash: str = ""
    verification_checks: list[str] = Field(default_factory=list)
    safety_passed: bool = False
    safety_notes: list[str] = Field(default_factory=list)


class TimelineEntry(BaseModel):
    id: str
    node: str
    status: Literal["ok", "waiting", "blocked", "escalated", "skipped", "error"]
    message: str
    timestamp: str
    meta: dict[str, Any] = Field(default_factory=dict)


def append_unique_by_id(
    existing: list[dict[str, Any]] | None,
    incoming: list[dict[str, Any]] | None,
) -> list[dict[str, Any]]:
    """LangGraph reducer: preserve Round 0 context/evidence across rounds without duplicates."""
    merged: list[dict[str, Any]] = []
    seen_ids: dict[str, int] = {}
    for item in list(existing or []) + list(incoming or []):
        if not isinstance(item, dict):
            continue
        item_id = str(item.get("id") or "")
        if item_id and item_id in seen_ids:
            merged[seen_ids[item_id]] = item
            continue
        if item_id:
            seen_ids[item_id] = len(merged)
        merged.append(item)
    return merged


class IncidentState(TypedDict, total=False):
    schema_version: str
    thread_id: str
    kind: str  # alert | early_warning
    scenario: str
    simulation: bool
    title: str
    severity: str
    signal_family: str
    site_id: str
    device_name: str
    device_vendor: str
    target: str
    initiator_id: str
    initiator_name: str
    credential_id: int | None
    global_autonomy_level: str
    status: str
    kill_switch_hit: bool
    active_skills: list[dict[str, Any]]
    skill_body_excerpt: str
    vendor_reference_loaded: str | None
    anchored_topology: dict[str, Any] | None
    memory_hits: list[dict[str, Any]]
    batfish_check: dict[str, Any] | None
    effective_allowed_tools: dict[str, list[str]]
    evidence: Annotated[list[dict[str, Any]], append_unique_by_id]
    hypotheses: list[dict[str, Any]]
    critic: dict[str, Any] | None
    pending_probe_requests: list[dict[str, Any]]
    remediation_plan: dict[str, Any] | None
    human_decision: dict[str, Any] | None
    waiting_reason: str | None
    execution_result: dict[str, Any] | None
    ticket: dict[str, Any] | None
    timeline: Annotated[list[dict[str, Any]], append_unique_by_id]
    diagnostic_rounds: int
    max_rounds: int
    llm_calls: int
    max_llm_calls: int
    probe_calls: int
    max_probe_calls: int
    token_usage: dict[str, Any]
    error: str | None


def compact_state_view(state: IncidentState, max_chars: int = 6000) -> str:
    """Budgeted context view passed to LLM reasoning rounds (prevents prompt blowup)."""
    lines: list[str] = [
        f"Incident: {state.get('title', '')} | severity={state.get('severity')} | device={state.get('device_name')} ({state.get('device_vendor', 'unknown')}) | target={state.get('target')}",
        f"Skills: {', '.join(s.get('name', '') for s in (state.get('active_skills') or [])) or 'none'}",
        f"Rounds: {state.get('diagnostic_rounds', 0)}/{state.get('max_rounds', 2)} | Probes: {state.get('probe_calls', 0)}/{state.get('max_probe_calls', 4)}",
        "Evidence:",
    ]
    for ev in (state.get("evidence") or [])[-16:]:
        lines.append(
            f"- [{ev.get('id')}] ({ev.get('source')}/{ev.get('tool_name')}, direct={ev.get('direct_device')}): {str(ev.get('summary') or '')[:220]}"
        )
    if state.get("skill_body_excerpt"):
        lines.append("Skill guide:")
        lines.append(str(state.get("skill_body_excerpt") or "")[:1200])
    rendered = "\n".join(lines)
    return rendered[:max_chars]
