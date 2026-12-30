"""End-to-end approval -> execution -> outbox -> idempotency integration tests.

Requires a real PostgreSQL test database (RUN_POSTGRES_TESTS=1).
Exercises the real ApprovalService.initiate -> ApprovalService.decide
(with separation of duties) -> ExecutionService.execute_plan chain.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

import pytest
from alembic import command
from sqlalchemy import text

from auth.rbac import Permission
from auth.schemas import Principal


pytestmark = pytest.mark.integration


@pytest.fixture(scope="module", autouse=True)
def migrated_database():
    from database import engine, get_alembic_config

    if not (engine.url.database or "").endswith("_test"):
        raise RuntimeError("refusing to reset non-test database")
    with engine.begin() as connection:
        connection.execute(text("DROP SCHEMA public CASCADE"))
        connection.execute(text("CREATE SCHEMA public"))
    command.upgrade(get_alembic_config(), "head")
    yield


def _create_user_and_principal(db, role: str, perms: frozenset[str]) -> Principal:
    from models.auth import UserAccount

    suffix = uuid.uuid4().hex[:8]
    user = UserAccount(
        username=f"e2e-{role}-{suffix}",
        display_name=f"E2E {role}",
        active=True,
        is_emergency=False,
    )
    db.add(user)
    db.flush()
    return Principal(
        user_id=int(user.id),
        username=user.username,
        display_name=user.display_name,
        roles=frozenset({role}),
        permissions=perms,
        session_id=f"sess_{uuid.uuid4().hex}",
    )


def _seed_case_and_plan(db) -> tuple[int, int, Principal, Principal]:
    from models.agenticops import (
        CaseRecord,
        CaseStatus,
        RemediationPlan,
        RemediationPlanStatus,
        SourceEvent,
        SourceEventStatus,
    )

    initiator = _create_user_and_principal(
        db,
        "operator",
        frozenset({Permission.APPROVALS_REQUEST.value, Permission.EXECUTIONS_RUN.value}),
    )
    approver = _create_user_and_principal(
        db,
        "approver",
        frozenset({Permission.APPROVALS_DECIDE.value}),
    )
    suffix = uuid.uuid4().hex[:10]
    source = SourceEvent(
        source_type="manual",
        source_system="pytest",
        dedup_key=f"e2e:{suffix}",
        title="E2E Approval Execution Case",
        severity="high",
        status=SourceEventStatus.CASE_CREATED,
        raw_payload={},
        normalized_payload={},
    )
    db.add(source)
    db.flush()
    case = CaseRecord(
        case_code=f"CASE-E2E-{suffix}",
        title=source.title,
        source_event_id=source.id,
        device_ip="192.0.2.10",
        host="edge-e2e-1",
        priority="P2",
        risk_level="medium",
        status=CaseStatus.PLANNING,
        current_phase="planning",
        case_metadata={},
        opened_at=datetime.now(timezone.utc),
        last_activity_at=datetime.now(timezone.utc),
    )
    db.add(case)
    db.flush()
    plan = RemediationPlan(
        case_id=case.id,
        plan_code=f"PLAN-E2E-{suffix}",
        status=RemediationPlanStatus.DRAFT,
        execution_mode="manual",
        approval_status="required",
        risk_level="medium",
        summary="E2E notification + manual review plan",
        plan_payload={
            "recommended_actions": [
                {
                    "tool_id": "notify.dingtalk",
                    "action_type": "notification",
                    "mode": "execute",
                    "params": {"title": "E2E Notice", "message": "Approved execution notice"},
                },
                {
                    "tool_id": "manual.review",
                    "action_type": "manual",
                    "mode": "observe",
                    "params": {"message": "Operator verification"},
                },
            ]
        },
        rollback_payload={"steps": ["notify rollback"]},
        safety_checks={},
    )
    db.add(plan)
    db.commit()
    return int(case.id), int(plan.id), initiator, approver


@pytest.mark.asyncio
async def test_dry_run_returns_guard_decisions_and_preserves_state():
    from approvals.service import approval_service
    from database import SessionLocal
    from models.agenticops import CaseRecord, CaseStatus
    from models.execution_job import ExecutionJob
    from services.execution_service import execution_service

    db = SessionLocal()
    try:
        case_id, plan_id, initiator, approver = _seed_case_and_plan(db)
        approval_service.initiate(db, plan_id, initiator)
        approval_service.decide(db, plan_id, "approved", "looks safe", approver)
        before_status = db.query(CaseRecord.status).filter(CaseRecord.id == case_id).scalar()
        assert before_status == CaseStatus.AWAITING_APPROVAL

        result = await execution_service.execute_plan(
            db,
            plan_id,
            principal=initiator,
            idempotency_key=f"dry-run-{uuid.uuid4().hex}",
            dry_run=True,
        )
        assert result["dry_run"] is True
        assert result["status"] == "dry_run"
        assert len(result["executions"]) == 2
        assert result["executions"][0]["tool_id"] == "notify.dingtalk"
        assert result["executions"][1]["tool_id"] == "manual.review"
        assert db.query(ExecutionJob).filter(ExecutionJob.remediation_plan_id == plan_id).count() == 0
        after_status = db.query(CaseRecord.status).filter(CaseRecord.id == case_id).scalar()
        assert after_status == before_status
    finally:
        db.close()


def test_self_approval_is_forbidden():
    from approvals.service import approval_service
    from database import SessionLocal

    db = SessionLocal()
    try:
        _case_id, plan_id, initiator, _approver = _seed_case_and_plan(db)
        approval_service.initiate(db, plan_id, initiator)
        with pytest.raises(ValueError, match="self_approval_forbidden"):
            approval_service.decide(db, plan_id, "approved", "self approve attempt", initiator)
    finally:
        db.close()


@pytest.mark.asyncio
async def test_full_approve_execute_and_idempotency_replay():
    from approvals.service import approval_service
    from database import SessionLocal
    from models.execution_job import ExecutionJob
    from models.webhook import OutboxEvent
    from services.execution_service import execution_service

    db = SessionLocal()
    try:
        _case_id, plan_id, initiator, approver = _seed_case_and_plan(db)
        approval_service.initiate(db, plan_id, initiator)
        approval_service.decide(db, plan_id, "approved", "approved for e2e", approver)
        idem_key = f"exec-{uuid.uuid4().hex}"

        result = await execution_service.execute_plan(
            db,
            plan_id,
            principal=initiator,
            idempotency_key=idem_key,
        )
        assert result["success"] is True
        assert result["execution_job_id"] > 0
        assert len(result["executions"]) == 2
        assert result["executions"][0]["tool_id"] == "notify.dingtalk"
        assert result["executions"][1]["tool_id"] == "manual.review"
        assert result["executions"][1]["status"] == "skipped"
        assert db.query(ExecutionJob).filter(ExecutionJob.remediation_plan_id == plan_id).count() == 1
        assert db.query(OutboxEvent).filter(OutboxEvent.event_type == "automation.notification").count() >= 1

        replay = await execution_service.execute_plan(
            db,
            plan_id,
            principal=initiator,
            idempotency_key=idem_key,
        )
        assert replay == result
    finally:
        db.close()


@pytest.mark.asyncio
async def test_unapproved_plan_cannot_execute():
    from database import SessionLocal
    from services.execution_service import execution_service

    db = SessionLocal()
    try:
        _case_id, plan_id, initiator, _approver = _seed_case_and_plan(db)
        with pytest.raises((ValueError, LookupError)):
            await execution_service.execute_plan(
                db,
                plan_id,
                principal=initiator,
                idempotency_key=f"reject-{uuid.uuid4().hex}",
            )
    finally:
        db.close()
