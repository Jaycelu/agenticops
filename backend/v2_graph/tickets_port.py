from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any, Protocol

from sqlalchemy.orm import Session

from config.settings import settings
from models.automation import LocalTicket


class TicketPort(Protocol):
    adapter_id: str

    def create_or_update(
        self,
        db: Session | None,
        *,
        thread_id: str,
        title: str,
        summary: str,
        priority: str,
        requester: str,
        metadata: dict[str, Any],
    ) -> dict[str, Any]: ...


class ApprovalChannelPort(Protocol):
    channel_id: str

    def describe(self) -> dict[str, Any]: ...

    def validate_decision(
        self,
        *,
        initiator_id: str,
        approver_id: str,
        decision: str,
    ) -> tuple[bool, str | None]: ...


class BuiltinTicketApprovalAdapter:
    """Phase 1 MVP adapter reusing existing LocalTicket table and SoD approval rules."""

    adapter_id = "builtin_local"
    channel_id = "builtin_ui"

    def describe(self) -> dict[str, Any]:
        return {
            "channel_id": self.channel_id,
            "adapter_id": self.adapter_id,
            "name": "内置轻工单与双人审批台",
            "status": "active",
            "phase": "Phase 1 MVP",
            "supports_sod": True,
        }

    def validate_decision(
        self,
        *,
        initiator_id: str,
        approver_id: str,
        decision: str,
    ) -> tuple[bool, str | None]:
        normalized = (decision or "").strip().lower()
        if normalized not in {"approved", "rejected"}:
            return False, "decision_must_be_approved_or_rejected"
        if not approver_id:
            return False, "approver_required"
        if initiator_id and str(approver_id) == str(initiator_id):
            return False, "self_approval_forbidden"
        return True, None

    def create_or_update(
        self,
        db: Session | None,
        *,
        thread_id: str,
        title: str,
        summary: str,
        priority: str,
        requester: str,
        metadata: dict[str, Any],
    ) -> dict[str, Any]:
        ticket_code = f"TKT-V2-{thread_id[-8:].upper()}"
        payload = {
            "ticket_code": ticket_code,
            "provider": "local",
            "title": title[:200],
            "priority": priority,
            "status": "open",
            "requester": requester,
            "metadata": {**metadata, "thread_id": thread_id},
            "persisted": False,
        }
        if db is None:
            return payload
        existing = db.query(LocalTicket).filter(LocalTicket.ticket_code == ticket_code).first()
        if existing is not None:
            meta = dict(existing.ticket_metadata or {})
            meta.update(metadata)
            meta["thread_id"] = thread_id
            meta["updated_by_v2_at"] = datetime.now(timezone.utc).isoformat()
            existing.ticket_metadata = meta
            existing.description = summary
            db.commit()
            db.refresh(existing)
            return {
                **payload,
                "id": existing.id,
                "status": existing.status,
                "persisted": True,
            }
        ticket = LocalTicket(
            ticket_code=ticket_code,
            provider="local",
            title=title[:200],
            description=summary,
            priority=priority if priority in {"critical", "high", "medium", "low"} else "medium",
            requester=requester[:100],
            status="open",
            ticket_metadata={**metadata, "thread_id": thread_id, "created_at_v2": datetime.now(timezone.utc).isoformat()},
        )
        db.add(ticket)
        db.commit()
        db.refresh(ticket)
        return {
            **payload,
            "id": ticket.id,
            "status": ticket.status,
            "persisted": True,
        }


class IMApprovalAdapterStub:
    """Phase 3 reserved port for WeCom / DingTalk / Feishu approval cards & callbacks."""

    def __init__(self, channel_id: str, name: str) -> None:
        self.channel_id = channel_id
        self.name = name

    def describe(self) -> dict[str, Any]:
        return {
            "channel_id": self.channel_id,
            "name": self.name,
            "status": "planned",
            "phase": "Phase 3",
            "supports_sod": True,
        }


class ITSMTicketAdapterStub:
    """Phase 4 reserved port for Jira / ServiceNow / ITSM ticket sync."""

    def __init__(self, adapter_id: str, name: str) -> None:
        self.adapter_id = adapter_id
        self.name = name

    def describe(self) -> dict[str, Any]:
        return {
            "adapter_id": self.adapter_id,
            "name": self.name,
            "status": "planned",
            "phase": "Phase 4",
            "configured": bool(settings.ticket_system_base_url),
        }


builtin_ticket_adapter = BuiltinTicketApprovalAdapter()


def adapter_registry_status() -> dict[str, Any]:
    from v2_graph.im_approval import list_im_adapter_descriptors
    from v2_graph.itsm_adapter import JiraTicketAdapter, NetBoxBranchingGate, ServiceNowTicketAdapter

    return {
        "tickets": [
            builtin_ticket_adapter.describe(),
            JiraTicketAdapter().describe(),
            ServiceNowTicketAdapter().describe(),
        ],
        "approval_channels": [
            builtin_ticket_adapter.describe(),
            *list_im_adapter_descriptors(),
        ],
        "netbox_branching": NetBoxBranchingGate().describe(),
        "ticket_mode": settings.ticket_mode,
        "nonce": uuid.uuid4().hex[:8],
    }
