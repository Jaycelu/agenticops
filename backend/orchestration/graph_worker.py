from __future__ import annotations

import asyncio
import os
import socket
import uuid
from datetime import datetime, timedelta, timezone

from sqlalchemy import and_, exists, or_
from loguru import logger

from config.settings import settings
from database import SessionLocal
from models.agent_graph import AgentGraphRun, AgentTask
from observability.metrics import metrics_registry
from orchestration.graph_engine import case_graph_engine


class AgentGraphWorker:
    def __init__(self) -> None:
        self.owner = f"{socket.gethostname()}:{os.getpid()}:{uuid.uuid4().hex[:8]}"

    async def _renew_lease(self, run_id: str, lost_event: asyncio.Event) -> None:
        interval = max(5.0, settings.agent_graph_lease_seconds / 3)
        while True:
            await asyncio.sleep(interval)
            renew_db = SessionLocal()
            try:
                now = datetime.now(timezone.utc)
                renewed = renew_db.query(AgentGraphRun).filter(
                    AgentGraphRun.id == run_id,
                    AgentGraphRun.lease_owner == self.owner,
                ).update(
                    {"lease_expires_at": now + timedelta(seconds=settings.agent_graph_lease_seconds)},
                    synchronize_session=False,
                )
                renew_db.commit()
                if renewed:
                    metrics_registry.increment("case_graph_lease_renew_total")
                else:
                    logger.bind(graph_run_id=run_id, owner=self.owner).warning("agent_graph_lease_lost")
                    lost_event.set()
                    return
            except Exception:
                renew_db.rollback()
                logger.bind(graph_run_id=run_id).warning("agent_graph_lease_renew_failed")
            finally:
                renew_db.close()

    async def run_once(self) -> bool:
        db = SessionLocal()
        run_id = None
        try:
            now = datetime.now(timezone.utc)
            runnable_task_exists = exists().where(
                and_(
                    AgentTask.graph_run_id == AgentGraphRun.id,
                    or_(
                        AgentTask.status == "ready",
                        and_(
                            AgentTask.status == "running",
                            AgentGraphRun.lease_expires_at.isnot(None),
                            AgentGraphRun.lease_expires_at < now,
                        ),
                    ),
                )
            )
            run = db.query(AgentGraphRun).filter(
                AgentGraphRun.status.in_(["queued", "running", "waiting_evidence"]),
                AgentGraphRun.next_run_at <= now,
                or_(AgentGraphRun.lease_expires_at.is_(None), AgentGraphRun.lease_expires_at < now),
                runnable_task_exists,
            ).order_by(AgentGraphRun.next_run_at.asc(), AgentGraphRun.created_at.asc()).with_for_update(skip_locked=True).first()
            if run is None:
                db.rollback()
                return False
            run_id = run.id
            if run.lease_expires_at is not None and run.started_at is not None:
                running = db.query(AgentTask).filter(AgentTask.graph_run_id == run.id, AgentTask.status == "running").all()
                exhausted_task = False
                for task in running:
                    task.attempt_count = (task.attempt_count or 0) + 1
                    if task.attempt_count >= (task.max_attempts or 3):
                        task.status = "failed"
                        task.finished_at = now
                        task.error_message = "max_attempts_exceeded_after_lease_recovery"
                        exhausted_task = True
                    else:
                        task.status = "ready"
                        task.error_message = "recovered_after_worker_lease_expired"
                if exhausted_task:
                    run.status = "failed"
                    run.stop_reason = "max_attempts_exceeded_after_lease_recovery"
                    run.error_message = "max_attempts_exceeded_after_lease_recovery"
                    run.finished_at = now
                    run.lease_owner = None
                    run.lease_expires_at = None
                    db.commit()
                    logger.bind(case_id=run.case_id, graph_run_id=run.id).error("agent_graph_poison_task_failed")
                    return True
                metrics_registry.increment("case_graph_resume_total")
                logger.bind(
                    request_id=(run.input_payload or {}).get("request_id"), case_id=run.case_id,
                    task_id=None, agent_run_id=None, tool_call_id=None, graph_node=run.current_node,
                    correlation_id=None, graph_run_id=run.id,
                ).warning("agent_graph_lease_recovered")
                # Flush recovered task states so PostgreSQL's row-locking query
                # observes ready work in the same polling cycle.
                db.flush()
            run.lease_owner = self.owner
            run.lease_expires_at = now + timedelta(seconds=settings.agent_graph_lease_seconds)
            task = db.query(AgentTask).filter(
                AgentTask.graph_run_id == run.id,
                AgentTask.status == "ready",
            ).order_by(AgentTask.priority.asc(), AgentTask.created_at.asc()).with_for_update(skip_locked=True).first()
            if task is None:
                run.lease_owner = None
                run.lease_expires_at = None
                db.commit()
                return False
            db.commit()
            run = db.query(AgentGraphRun).filter(AgentGraphRun.id == run_id).one()
            task = db.query(AgentTask).filter(AgentTask.id == task.id).one()
            lost_event = asyncio.Event()
            renew_task = asyncio.create_task(self._renew_lease(run_id, lost_event))
            exec_task = asyncio.create_task(case_graph_engine.execute_task(db, run, task))
            lost_waiter = asyncio.create_task(lost_event.wait())
            try:
                done, pending = await asyncio.wait(
                    {exec_task, lost_waiter},
                    return_when=asyncio.FIRST_COMPLETED,
                )
                if lost_waiter in done and exec_task in pending:
                    exec_task.cancel()
                    await asyncio.gather(exec_task, return_exceptions=True)
                    db.rollback()
                    logger.bind(graph_run_id=run_id, owner=self.owner).warning("agent_graph_task_cancelled_lease_lost")
                else:
                    await exec_task
            except Exception:
                db.rollback()
                logger.bind(graph_run_id=run_id, owner=self.owner).exception("agent_graph_worker_execution_error")
            finally:
                lost_waiter.cancel()
                renew_task.cancel()
                await asyncio.gather(lost_waiter, renew_task, return_exceptions=True)
                release_db = SessionLocal()
                try:
                    release_db.query(AgentGraphRun).filter(
                        AgentGraphRun.id == run_id,
                        AgentGraphRun.lease_owner == self.owner,
                    ).update({"lease_owner": None, "lease_expires_at": None}, synchronize_session=False)
                    release_db.commit()
                except Exception:
                    release_db.rollback()
                finally:
                    release_db.close()
            return True
        finally:
            db.close()


agent_graph_worker = AgentGraphWorker()
