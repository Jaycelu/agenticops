"""Seed realistic simulated data into a local preview/demo database.

Safety guards:
- Refuses to run unless the target database name ends with '_preview' or '_demo'.
- Requires PREVIEW_ADMIN_PASSWORD in the process environment (no hardcoded password).
- Idempotent: safe to re-run without duplicating demo records.
"""

from __future__ import annotations

import os
import sys
from datetime import datetime, timedelta, timezone

from approvals.service import canonical_plan_payload, plan_payload_hash
from auth.providers.local import LocalPasswordService
from auth.rbac import Role
from database import SessionLocal, engine, verify_database_ready
from models.agent_graph import (
    AgentBudget,
    AgentGraphRun,
    AgentMessage,
    AgentTask,
    CaseHypothesis,
    CaseStateTransition,
    CaseTimelineEvent,
)
from models.agenticops import (
    AgentClaim,
    AgentRun,
    AgentRunStatus,
    AgentType,
    CaseRecord,
    CaseStatus,
    ClaimStatus,
    EvidenceItem,
    EvidenceType,
    ExecutionRun,
    ExecutionRunStatus,
    MemoryEntry,
    MemoryType,
    RemediationPlan,
    RemediationPlanStatus,
    SourceEvent,
    SourceEventStatus,
)
from models.approval import ApprovalDecision, PlanVersion
from models.auth import IdentityProvider, RoleBinding, UserAccount
from models.automation import AssetDevice, Site
from models.log_scope import LogScope
from models.runtime import WorkerHeartbeat
from models.webhook import WebhookEndpoint


def _ensure_users(db, admin_password: str) -> tuple[UserAccount, UserAccount]:
    provider = db.query(IdentityProvider).filter(IdentityProvider.provider_key == "local").first()
    if provider is None:
        provider = IdentityProvider(
            provider_key="local",
            provider_type="local",
            display_name="本地紧急登录（预览）",
            enabled=True,
            config={},
            secrets_encrypted={},
            group_role_mapping={},
        )
        db.add(provider)
        db.flush()
    else:
        provider.enabled = True

    pw_service = LocalPasswordService()
    admin = db.query(UserAccount).filter(UserAccount.username == "admin").first()
    if admin is None:
        admin = UserAccount(
            username="admin",
            display_name="预览管理员",
            email="admin@preview.local",
            active=True,
            is_emergency=True,
            password_hash=pw_service.hash_password(admin_password),
        )
        db.add(admin)
        db.flush()
        db.add(RoleBinding(user_id=admin.id, role=Role.ADMIN.value, source="bootstrap", provider_id=None))

    approver = db.query(UserAccount).filter(UserAccount.username == "approver").first()
    if approver is None:
        approver = UserAccount(
            username="approver",
            display_name="复核审批员",
            email="approver@preview.local",
            active=True,
            is_emergency=False,
            password_hash=pw_service.hash_password(admin_password),
        )
        db.add(approver)
        db.flush()
        db.add(RoleBinding(user_id=approver.id, role=Role.APPROVER.value, source="bootstrap", provider_id=None))
    return admin, approver


def _ensure_sites_and_assets(db, admin: UserAccount) -> tuple[Site, Site]:
    sh = db.query(Site).filter(Site.site_code == "SH-DC1").first()
    if sh is None:
        sh = Site(site_code="SH-DC1", site_name="上海核心机房", description="演示核心数据中心")
        db.add(sh)
    bj = db.query(Site).filter(Site.site_code == "BJ-EDGE1").first()
    if bj is None:
        bj = Site(site_code="BJ-EDGE1", site_name="北京边缘节点", description="演示边缘汇接站点")
        db.add(bj)
    db.flush()

    assets = [
        (1001, "sh-core-sw-01", "CE6881-48S6CQ", "SH-DC1", "core", "huawei", "active", "10.10.0.1"),
        (1002, "sh-edge-rtr-01", "NE40E-X8A", "SH-DC1", "edge", "huawei", "active", "10.10.0.2"),
        (1003, "bj-dist-sw-02", "Catalyst 9300", "BJ-EDGE1", "distribution", "cisco", "active", "10.20.0.2"),
        (1004, "bj-fw-dmz-01", "SRX1500", "BJ-EDGE1", "firewall", "junos", "maintenance", "10.20.0.254"),
    ]
    for nb_id, name, dtype, site, role, vendor, status, ip in assets:
        if db.query(AssetDevice).filter(AssetDevice.netbox_device_id == nb_id).first() is None:
            db.add(
                AssetDevice(
                    netbox_device_id=nb_id,
                    name=name,
                    device_type=dtype,
                    site=site,
                    role=role,
                    vendor=vendor,
                    status=status,
                    primary_ip=ip,
                    tags=["demo", role],
                )
            )
    if db.query(LogScope).filter(LogScope.scope_key == "demo-sh-dc1").first() is None:
        db.add(
            LogScope(
                scope_key="demo-sh-dc1",
                display_name="上海核心机房日志（示例）",
                netbox_site_id=sh.id,
                site_code_snapshot="SH-DC1",
                site_name_snapshot="上海核心机房",
                aliases=["sh-core"],
                query_filter="site:SH-DC1 AND level:(ERROR OR WARN)",
                default_time_range="-24h,now",
                enabled=False,
                sort_order=10,
                scope_metadata={"demo": True},
            )
        )
    if db.query(WebhookEndpoint).filter(WebhookEndpoint.name == "演示告警回调（未启用）").first() is None:
        db.add(
            WebhookEndpoint(
                name="演示告警回调（未启用）",
                url="https://example.invalid/agenticops-demo-webhook",
                enabled=False,
                event_types=["case.created", "approval.requested", "execution.completed"],
                secret_encrypted="demo-placeholder-disabled",
                secret_fingerprint="demo000000000000",
                timeout_seconds=10,
                max_attempts=3,
                created_by_user_id=admin.id,
            )
        )
    return sh, bj


def _seed_events_and_cases(db, sh: Site, bj: Site, admin: UserAccount, approver: UserAccount) -> None:
    if db.query(CaseRecord).filter(CaseRecord.case_code == "CASE-DEMO-001").first() is not None:
        print("Preview demo data already seeded; skipping duplicates.")
        return

    now = datetime.now(timezone.utc)
    # 36 events spread over the past 23 rolling hours for a vivid TrendChart curve
    hourly_counts = [
        1, 1, 0, 1, 0, 1, 2, 1,
        2, 3, 2, 1, 2, 4, 3, 2,
        1, 2, 3, 2, 1, 2, 1, 2,
    ]
    created_events: list[SourceEvent] = []
    seq = 0
    for hours_ago_idx, count in enumerate(hourly_counts):
        hours_ago = 23 - hours_ago_idx
        for j in range(count):
            seq += 1
            ts = now - timedelta(hours=hours_ago, minutes=10 * j + 5)
            source_sys = "Zabbix" if seq % 3 == 0 else ("ELK" if seq % 3 == 1 else "external")
            severity = "critical" if seq in (14, 22, 31) else ("high" if seq % 5 == 0 else ("warning" if seq % 2 == 0 else "info"))
            disposition = "case_required" if severity in ("critical", "high") else ("ticket_only" if severity == "warning" else "noise")
            ev = SourceEvent(
                source_type="zabbix_alert" if source_sys == "Zabbix" else "log_signal",
                source_system=source_sys,
                external_event_id=f"demo-ext-{seq:03d}",
                dedup_key=f"demo-event-{seq:03d}",
                site_id=sh.id if seq % 2 == 0 else bj.id,
                netbox_device_id=1002 if seq % 4 == 0 else (1001 if seq % 2 == 0 else 1003),
                device_ip="10.10.0.2" if seq % 4 == 0 else ("10.10.0.1" if seq % 2 == 0 else "10.20.0.2"),
                host="sh-edge-rtr-01" if seq % 4 == 0 else ("sh-core-sw-01" if seq % 2 == 0 else "bj-dist-sw-02"),
                title=(
                    "BGP Peer 192.0.2.1 频繁震荡（Idle）" if seq == 14
                    else "上联口 GE0/0/12 CRC 误码激增" if seq == 22
                    else "核心交换机 CPU 短时升至 86%" if seq == 31
                    else f"模拟信号 #{seq:02d}：{source_sys} 接口/日志波动"
                ),
                severity=severity,
                status=SourceEventStatus.CASE_CREATED if seq in (14, 22, 31) else SourceEventStatus.NEW,
                occurred_at=ts,
                collected_at=ts + timedelta(seconds=12),
                raw_payload={"demo": True, "seq": seq, "disposition": disposition},
                normalized_payload={"disposition": disposition, "signal_family": "bgp" if seq == 14 else ("interface" if seq == 22 else "telemetry")},
            )
            db.add(ev)
            created_events.append(ev)
    db.flush()

    ev_bgp = next(e for e in created_events if e.dedup_key == "demo-event-014")
    ev_crc = next(e for e in created_events if e.dedup_key == "demo-event-022")
    ev_cpu = next(e for e in created_events if e.dedup_key == "demo-event-031")

    # Case 1: Completed multi-round diagnostic graph (observe_only_stop) + approved plan ready for dry-run
    case1 = CaseRecord(
        case_code="CASE-DEMO-001",
        title="BGP 邻居 192.0.2.1 震荡（多轮自主诊断闭环）",
        summary="Supervisor 触发两轮诊断，自动追采只读 BGP 详情并通过 Diagnostic Critic 反证确认根因，在 Observe-only 闸门停止。",
        source_event_id=ev_bgp.id,
        site_id=sh.id,
        netbox_device_id=1002,
        device_ip="10.10.0.2",
        host="sh-edge-rtr-01",
        priority="P1",
        risk_level="high",
        status=CaseStatus.OBSERVING,
        current_phase="approval",
        case_metadata={"demo": True, "device_role": "edge", "tags": ["bgp", "wan"]},
        opened_at=now - timedelta(hours=3),
        last_activity_at=now - timedelta(minutes=8),
    )
    # Case 2: waiting_human graph run (awaiting credential input)
    case2 = CaseRecord(
        case_code="CASE-DEMO-002",
        title="GE0/0/12 接口 CRC 误码持续上涨（等待人工补凭据）",
        summary="首轮诊断发现需追采接口误码详情，但尚未绑定只读 SSH 凭据，已挂起为 waiting_human。",
        source_event_id=ev_crc.id,
        site_id=bj.id,
        netbox_device_id=1003,
        device_ip="10.20.0.2",
        host="bj-dist-sw-02",
        priority="P2",
        risk_level="medium",
        status=CaseStatus.EVIDENCE_COLLECTING,
        current_phase="evidence",
        case_metadata={"demo": True, "device_role": "distribution"},
        opened_at=now - timedelta(hours=2),
        last_activity_at=now - timedelta(minutes=18),
    )
    # Case 3: Resolved historical case
    case3 = CaseRecord(
        case_code="CASE-DEMO-003",
        title="核心交换机 CPU 短时升至 86%（已验证恢复）",
        summary="已通过限速策略通知值班人员并完成验证闭环，沉淀至 outcome 记忆。",
        source_event_id=ev_cpu.id,
        site_id=sh.id,
        netbox_device_id=1001,
        device_ip="10.10.0.1",
        host="sh-core-sw-01",
        priority="P2",
        risk_level="medium",
        status=CaseStatus.RESOLVED,
        current_phase="closure",
        case_metadata={"demo": True, "device_role": "core"},
        opened_at=now - timedelta(hours=6),
        last_activity_at=now - timedelta(hours=4),
        closed_at=now - timedelta(hours=4),
    )
    db.add_all([case1, case2, case3])
    db.flush()

    # Evidence for Case 1 (multi-source + redacted probe output)
    e1 = EvidenceItem(
        case_id=case1.id, source_event_id=ev_bgp.id, evidence_type=EvidenceType.ALERT,
        source_system="Zabbix", source_ref="demo-ext-014", device_ip="10.10.0.2", host="sh-edge-rtr-01",
        summary="BGP Peer 192.0.2.1 state transitioned Established -> Idle",
        payload={"peer": "192.0.2.1", "state": "Idle", "flaps": 6},
        occurred_at=now - timedelta(hours=3), collected_at=now - timedelta(hours=2, minutes=59),
    )
    e2 = EvidenceItem(
        case_id=case1.id, source_event_id=ev_bgp.id, evidence_type=EvidenceType.LOG,
        source_system="ELK", source_ref="demo-sh-dc1", device_ip="10.10.0.2", host="sh-edge-rtr-01",
        summary="ELK 聚合摘要：过去 15 分钟出现 14 条 BGP HOLD_TIMER_EXPIRED",
        payload={"signature": "BGP_HOLD_TIMER_EXPIRED", "count": 14, "window": "-15m,now"},
        occurred_at=now - timedelta(hours=2, minutes=55), collected_at=now - timedelta(hours=2, minutes=54),
    )
    e3 = EvidenceItem(
        case_id=case1.id, source_event_id=ev_bgp.id, evidence_type=EvidenceType.COMMAND_OUTPUT,
        source_system="probe_gateway", source_ref="demo-probe-1", device_ip="10.10.0.2", host="sh-edge-rtr-01",
        summary="追采 BGP 邻居详情（已自动脱敏）",
        payload={"outputs": [{"command": "display bgp peer 192.0.2.1 verbose", "output": "Peer: 192.0.2.1 State: Idle LastError: Hold Timer Expired\nAuthentication: password <redacted>", "stderr": ""}]},
        occurred_at=now - timedelta(hours=2, minutes=50), collected_at=now - timedelta(hours=2, minutes=50),
    )
    db.add_all([e1, e2, e3])
    db.flush()

    # Completed multi-round graph run on Case 1
    gr1_id = "gr_demo_completed_001"
    cid1 = "cid_demo_bgp_001"
    gr1 = AgentGraphRun(
        id=gr1_id, case_id=case1.id, graph_version="diagnostic_v1", status="completed",
        current_state="OBSERVING", current_node="supervisor", stop_reason="observe_only_stop",
        input_payload={"correlation_id": cid1, "time_range": "-15m,now", "demo": True},
        started_at=now - timedelta(hours=2, minutes=58), finished_at=now - timedelta(hours=2, minutes=45),
    )
    db.add(gr1)
    db.flush()
    db.add(AgentBudget(
        graph_run_id=gr1_id, case_id=case1.id,
        max_agent_runs=12, max_llm_calls=6, max_tool_calls=6, max_probe_calls=4,
        max_replan_count=3, max_runtime_seconds=300, max_target_devices=3,
        used_agent_runs=6, used_llm_calls=2, used_tool_calls=1, used_probe_calls=1,
        used_replan_count=1, used_runtime_seconds=42.6, target_device_ids=[1002],
    ))

    t_diag = AgentTask(
        graph_run_id=gr1_id, case_id=case1.id, task_code="diagnostic:1:demo",
        task_type="agent", graph_node="diagnostic", goal="结合追采 BGP 证据复核根因假设",
        assigned_agent_type="insight_analysis", assigned_agent_name="Insight Analysis Agent",
        status="completed", insight_round=1, idempotency_key="diagnostic:demo:1",
        output_payload={"root_cause": "bgp_hold_timer_expired_link_jitter", "confidence": 0.91},
    )
    db.add(t_diag)
    db.flush()

    r_triage = AgentRun(
        case_id=case1.id, graph_run_id=gr1_id, agent_type=AgentType.TRIAGE, agent_name="Alert Triage Agent",
        status=AgentRunStatus.COMPLETED, duration_ms=120, output_payload={"priority": "P1"},
    )
    r_insight = AgentRun(
        case_id=case1.id, graph_run_id=gr1_id, task_id=t_diag.id, agent_type=AgentType.INSIGHT,
        agent_name="Insight Analysis Agent", status=AgentRunStatus.COMPLETED, duration_ms=1840,
        output_payload={"root_cause": "bgp_hold_timer_expired_link_jitter", "confidence": 0.91, "recommendations": ["检查广域网链路丢包与光衰", "通知运营商核查对端 MTU 与 BFD 状态"]},
    )
    r_critic = AgentRun(
        case_id=case1.id, graph_run_id=gr1_id, agent_type=AgentType.INSIGHT,
        agent_name="Diagnostic Critic Agent", status=AgentRunStatus.COMPLETED, duration_ms=45,
        output_payload={"decision": "accept", "findings": []},
    )
    r_safety = AgentRun(
        case_id=case1.id, graph_run_id=gr1_id, agent_type=AgentType.SAFETY_CRITIC,
        agent_name="Safety Critic Agent", status=AgentRunStatus.COMPLETED, duration_ms=32,
        output_payload={"decision": "pass", "hard_count": 0, "soft_count": 0},
    )
    db.add_all([r_triage, r_insight, r_critic, r_safety])
    db.flush()

    db.add(AgentClaim(
        case_id=case1.id, agent_run_id=r_insight.id, agent_type=AgentType.INSIGHT,
        claim_type="root_cause_assessment", claim_text="直接设备证据显示 BGP Keepalive/Hold Timer 超时导致邻居跌落 Idle。",
        status=ClaimStatus.SUPPORTED, confidence=0.91, evidence_refs=[{"type": "evidence", "ref": str(e3.id)}],
    ))
    db.add_all([
        CaseHypothesis(
            graph_run_id=gr1_id, case_id=case1.id, task_id=t_diag.id,
            hypothesis_code="h1", cause_code="bgp_hold_timer_expired_link_jitter",
            cause="广域网链路抖动/丢包导致 BGP Hold Timer 超时", confidence=0.91,
            supporting_evidence_ids=[e1.id, e2.id, e3.id], contradicting_evidence_ids=[],
            missing_evidence=[], status="confirmed", insight_round=1, critic_decision="accept",
        ),
        CaseHypothesis(
            graph_run_id=gr1_id, case_id=case1.id, task_id=t_diag.id,
            hypothesis_code="h2", cause_code="bgp_auth_mismatch",
            cause="BGP MD5 认证密钥变更不匹配", confidence=0.22,
            supporting_evidence_ids=[], contradicting_evidence_ids=[e3.id],
            missing_evidence=[], status="rejected", insight_round=1, critic_decision="reject",
        ),
    ])
    db.add(AgentMessage(
        graph_run_id=gr1_id, case_id=case1.id, task_id=t_diag.id,
        sender_type="supervisor", sender_id="case_supervisor", receiver_type="graph", receiver_id=gr1_id,
        message_type="safety_review", content={"decision": "observe_only_stop"}, correlation_id=cid1,
    ))
    for idx, (etype, title, actor) in enumerate([
        ("graph_run", "Agent graph accepted", "human"),
        ("agent_run", "Alert Triage completed (P1)", "alert_triage"),
        ("hypothesis", "Round 0: 2 hypotheses generated; requesting BGP probe", "insight_analysis"),
        ("evidence", "Probe collected: network.bgp.neighbor_detail (redacted)", "probe_gateway"),
        ("critic", "Diagnostic Critic accepted h1 (confidence 0.91)", "diagnostic_critic"),
        ("supervisor_decision", "Safety review passed; stopped in Observe-only mode", "case_supervisor"),
    ]):
        db.add(CaseTimelineEvent(
            case_id=case1.id, graph_run_id=gr1_id, event_type=etype, title=title,
            actor_type="agent", actor_id=actor, correlation_id=cid1,
            idempotency_key=f"demo-tl-1-{idx}", payload={"step": idx + 1},
            created_at=now - timedelta(hours=2, minutes=58 - idx * 2),
        ))
    db.add(CaseStateTransition(
        case_id=case1.id, graph_run_id=gr1_id, from_state="safety_review", to_state="observing",
        trigger_type="supervisor", trigger_id="case_supervisor", reason="Observe-only safety stop",
        correlation_id=cid1, idempotency_key="demo-tr-1",
    ))

    # Case 2: waiting_human graph run
    gr2_id = "gr_demo_waiting_002"
    gr2 = AgentGraphRun(
        id=gr2_id, case_id=case2.id, graph_version="diagnostic_v1", status="waiting_human",
        current_state="EVIDENCE_COLLECTING", current_node="human_gate",
        input_payload={"correlation_id": "cid_demo_crc_002", "demo": True},
        started_at=now - timedelta(hours=1, minutes=50),
    )
    db.add(gr2)
    db.flush()
    db.add(AgentTask(
        graph_run_id=gr2_id, case_id=case2.id, task_code="probe:1:demo",
        task_type="probe", graph_node="evidence_collection", goal="追采 bj-dist-sw-02 接口误码统计",
        status="waiting_human", insight_round=1, idempotency_key="probe:demo:crc",
        error_message="credential_required_for_probe",
        input_payload={"requests": [{"probe_id": "network.interface_status", "target": {"netbox_device_id": 1003}, "parameters": {"interface": "GigabitEthernet0/0/12"}, "reason": "核查 CRC 错误增量", "expected_evidence_type": "command_output"}]},
    ))
    db.add(AgentBudget(
        graph_run_id=gr2_id, case_id=case2.id,
        max_agent_runs=12, max_llm_calls=6, max_tool_calls=6, max_probe_calls=4,
        max_replan_count=3, max_runtime_seconds=300, max_target_devices=3,
        used_agent_runs=3, used_llm_calls=1, used_tool_calls=0, used_probe_calls=0,
        used_replan_count=1, used_runtime_seconds=15.2, target_device_ids=[1003],
    ))
    db.add(CaseTimelineEvent(
        case_id=case2.id, graph_run_id=gr2_id, event_type="human_handoff",
        title="Human input required: probe credential", actor_type="supervisor",
        actor_id="case_supervisor", correlation_id="cid_demo_crc_002",
        idempotency_key="demo-tl-2-handoff", payload={"reason": "credential_required_for_probe"},
    ))

    # Memories across all 4 types
    db.add_all([
        MemoryEntry(
            case_id=case1.id, memory_type=MemoryType.OUTCOME, memory_key="demo-outcome-1",
            title="BGP Hold Timer 超时诊断结论", summary="两轮诊断通过追采 verbose 输出确认链路抖动而非认证错配。",
            source="agent_graph", tags=["bgp", "site:SH-DC1", "device:1002"], confidence=0.91, success_score=1.0,
            content={"root_cause": "bgp_hold_timer_expired_link_jitter"},
        ),
        MemoryEntry(
            case_id=case3.id, memory_type=MemoryType.PATTERN, memory_key="demo-pattern-1",
            title="核心交换机 SNMP 轮询风暴模式", summary="并发高频 SNMP walk 会引起控制平面 CPU 短时尖峰。",
            source="feedback", tags=["cpu", "snmp"], confidence=0.84, success_score=0.9,
            content={"signature": "HIGH_CPU_SNMP"},
        ),
        MemoryEntry(
            case_id=case3.id, memory_type=MemoryType.EPISODE, memory_key="demo-episode-1",
            title="CASE-DEMO-003 处置记录", summary="调整轮询周期后 CPU 恢复至 28%。",
            source="case_closure", tags=["resolved"], confidence=0.95, success_score=1.0,
            content={"before_cpu": 86, "after_cpu": 28},
        ),
        MemoryEntry(
            case_id=case3.id, memory_type=MemoryType.FEEDBACK, memory_key="demo-feedback-1",
            title="人工复核：处置准确", summary="根因定位准确，未对核心业务造成中断。",
            source="human_review", tags=["approved"], confidence=1.0, success_score=1.0,
            content={"verdict": "correct"},
        ),
    ])

    # Remediation Plans: one approved frozen plan (ready for dry_run=true!) and one draft
    plan1 = RemediationPlan(
        case_id=case1.id, plan_code="PLAN-DEMO-001", generated_by_agent_run_id=r_insight.id,
        status=RemediationPlanStatus.APPROVED, execution_mode="manual", approval_status="approved",
        risk_level="medium", summary="通知值班群并创建人工链路核查任务（可安全执行 Dry-run 预演）",
        plan_payload={
            "root_cause": "bgp_hold_timer_expired_link_jitter",
            "recommended_actions": [
                {"tool_id": "notify.dingtalk", "action_type": "notification", "title": "发送 BGP 震荡告警通告", "mode": "execute", "params": {"title": "BGP 震荡处置通告", "message": "sh-edge-rtr-01 邻居 192.0.2.1 发生 Hold Timer 超时，请协调运营商核查链路丢包。"}},
                {"tool_id": "manual.review", "action_type": "manual", "title": "人工核查光衰与 BFD 计时器", "mode": "observe", "params": {"message": "确认链路恢复稳定"}},
            ],
        },
        rollback_payload={"steps": ["通知已发无需回滚；如链路异常继续保持观察"]},
        safety_checks={"observe_only": True, "confidence": 0.91, "priority": "P1"},
        approved_at=now - timedelta(minutes=15),
    )
    plan2 = RemediationPlan(
        case_id=case2.id, plan_code="PLAN-DEMO-002",
        status=RemediationPlanStatus.DRAFT, execution_mode="manual", approval_status="required",
        risk_level="medium", summary="待补齐接口误码证据后生成正式修复草案",
        plan_payload={"recommended_actions": [{"tool_id": "manual.review", "action_type": "manual", "title": "补充只读 SSH 凭据", "mode": "observe"}]},
        rollback_payload={"steps": ["无设备变更"]},
        safety_checks={"observe_only": True},
    )
    db.add_all([plan1, plan2])
    db.flush()

    canonical = canonical_plan_payload(plan1)
    pv = PlanVersion(
        remediation_plan_id=plan1.id, version=1, plan_hash=plan_payload_hash(canonical),
        canonical_payload=canonical, state="approved",
        initiated_by_user_id=admin.id, initiated_by_session_id="demo-session-admin",
        expires_at=now + timedelta(hours=24), decided_at=now - timedelta(minutes=15),
    )
    db.add(pv)
    db.flush()
    db.add(ApprovalDecision(
        plan_version_id=pv.id, decision="approved", comment="演示环境已由独立审批员 approver 复核通过",
        decided_by_user_id=approver.id, decided_by_session_id="demo-session-approver",
        decided_plan_hash=pv.plan_hash,
    ))
    db.add(ExecutionRun(
        case_id=case3.id, remediation_plan_id=plan1.id, executor_type="notification",
        executor_name="钉钉通知", status=ExecutionRunStatus.SUCCEEDED,
        command_summary="历史执行示例：发送告警通知",
        request_payload={"target_id": "1001"},
        result_payload={"status": "success", "message": "notification queued in webhook outbox"},
        audit_trail=[{"action": "policy_guard", "decision": {"allowed": True}}],
        started_at=now - timedelta(hours=4, minutes=10), finished_at=now - timedelta(hours=4, minutes=9),
    ))
    db.add(WorkerHeartbeat(
        worker_name="preview-local-worker", status="healthy",
        details={"mode": "preview", "webhook": 0, "agent_graph": 1},
        last_seen_at=now,
    ))
    print("Seeded preview demo data successfully.")


def main() -> int:
    db_name = (engine.url.database or "").lower()
    if not (db_name.endswith("_preview") or db_name.endswith("_demo")):
        print(f"Refusing to seed non-preview database: {db_name}", file=sys.stderr)
        return 2
    admin_password = os.getenv("PREVIEW_ADMIN_PASSWORD", "")
    if len(admin_password) < 12:
        print("PREVIEW_ADMIN_PASSWORD (>=12 chars) must be set via environment variable", file=sys.stderr)
        return 2
    verify_database_ready()
    db = SessionLocal()
    try:
        admin, approver = _ensure_users(db, admin_password)
        sh, bj = _ensure_sites_and_assets(db, admin)
        _seed_events_and_cases(db, sh, bj, admin, approver)
        db.commit()
        print(f"Preview users ready: admin / approver (db={db_name})")
        return 0
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


if __name__ == "__main__":
    raise SystemExit(main())
