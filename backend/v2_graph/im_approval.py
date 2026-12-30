from __future__ import annotations

import hashlib
import hmac
import secrets
import time
from typing import Any

from sqlalchemy.orm import Session

from audit.service import security_audit_service
from config.settings import settings
from v2_graph.runtime_store import v2_runtime_store
from v2_graph.tickets_port import builtin_ticket_adapter

SUPPORTED_IM_CHANNELS = {
    "wecom": "企业微信审批卡片",
    "dingtalk": "钉钉审批卡片",
    "feishu": "飞书审批卡片",
}
_SIGNATURE_MAX_SKEW_SECONDS = 300


def _channel_secret(channel: str) -> str:
    if channel == "wecom":
        return settings.wecom_approval_secret
    if channel == "dingtalk":
        return settings.dingtalk_approval_secret
    if channel == "feishu":
        return settings.feishu_approval_secret
    return ""


def compute_im_signature(secret: str, timestamp: str, raw_body: bytes) -> str:
    """HMAC-SHA256 over '{timestamp}.{raw_body}' for IM approval callbacks."""
    material = timestamp.encode("utf-8") + b"." + raw_body
    return hmac.new(secret.encode("utf-8"), material, hashlib.sha256).hexdigest()


def verify_im_callback_signature(
    *,
    channel: str,
    timestamp: str,
    signature: str,
    raw_body: bytes,
    secret_override: str | None = None,
    now_ts: int | None = None,
) -> tuple[bool, str | None]:
    secret = secret_override if secret_override is not None else _channel_secret(channel)
    if not secret:
        return False, "im_channel_secret_not_configured"
    if not timestamp or not signature:
        return False, "missing_signature_headers"
    try:
        ts_int = int(timestamp)
    except ValueError:
        return False, "invalid_timestamp"
    current = int(now_ts if now_ts is not None else time.time())
    if abs(current - ts_int) > _SIGNATURE_MAX_SKEW_SECONDS:
        return False, "expired_timestamp"
    expected = compute_im_signature(secret, timestamp, raw_body)
    if not hmac.compare_digest(expected, signature.strip().lower()):
        return False, "invalid_signature"
    return True, None


class IMApprovalAdapter:
    """Phase 3 adapter for WeCom / DingTalk / Feishu signed approval cards & anti-replay callbacks."""

    def __init__(self, channel: str) -> None:
        if channel not in SUPPORTED_IM_CHANNELS:
            raise ValueError(f"unsupported_im_channel:{channel}")
        self.channel = channel
        self.name = SUPPORTED_IM_CHANNELS[channel]

    def describe(self) -> dict[str, Any]:
        configured = bool(_channel_secret(self.channel))
        return {
            "channel_id": self.channel,
            "name": self.name,
            "status": "active" if configured else "ready_unconfigured",
            "configured": configured,
            "phase": "Phase 3",
            "supports_sod": True,
            "anti_replay": "one_time_hashed_token+hmac_sha256+300s_window",
            "callback_path": f"/api/v2/approvals/im/{self.channel}/callback",
        }

    def build_card_payload(
        self,
        *,
        thread_id: str,
        title: str,
        plan_hash: str,
        actions: list[dict[str, Any]],
        one_time_token: str,
        expires_at: str,
    ) -> dict[str, Any]:
        summary_lines = [f"- {a.get('tool_id')}: {a.get('description')}" for a in actions[:5]]
        callback_path = f"/api/v2/approvals/im/{self.channel}/callback"
        if self.channel == "feishu":
            card = {
                "msg_type": "interactive",
                "card": {
                    "header": {"title": {"tag": "plain_text", "content": f"[AgenticOps 审批] {title}"}},
                    "elements": [
                        {"tag": "markdown", "content": f"thread: `{thread_id}`\nplan_hash: `{plan_hash[:16]}…`\n" + "\n".join(summary_lines)},
                        {
                            "tag": "action",
                            "actions": [
                                {"tag": "button", "type": "primary", "text": {"tag": "plain_text", "content": "批准预演"}, "value": {"decision": "approved", "token": one_time_token}},
                                {"tag": "button", "type": "danger", "text": {"tag": "plain_text", "content": "驳回"}, "value": {"decision": "rejected", "token": one_time_token}},
                            ],
                        },
                    ],
                },
            }
        elif self.channel == "dingtalk":
            card = {
                "msgtype": "actionCard",
                "actionCard": {
                    "title": f"[AgenticOps 审批] {title}",
                    "text": f"thread={thread_id}\nplan_hash={plan_hash[:16]}…\n\n" + "\n".join(summary_lines),
                    "btns": [
                        {"title": "批准预演", "actionURL": f"{callback_path}?decision=approved"},
                        {"title": "驳回", "actionURL": f"{callback_path}?decision=rejected"},
                    ],
                },
            }
        else:
            card = {
                "msgtype": "template_card",
                "template_card": {
                    "card_type": "button_interaction",
                    "main_title": {"title": f"[AgenticOps 审批] {title}", "desc": f"hash {plan_hash[:16]}…"},
                    "sub_title_text": "\n".join(summary_lines),
                    "task_id": thread_id,
                    "button_list": [
                        {"text": "批准预演", "style": 1, "key": "approved"},
                        {"text": "驳回", "style": 3, "key": "rejected"},
                    ],
                },
            }
        return {
            "channel": self.channel,
            "callback_path": callback_path,
            "expires_at": expires_at,
            "one_time_token": one_time_token,
            "card_payload": card,
        }

    def issue_card(
        self,
        db: Session,
        *,
        thread_id: str,
        title: str,
        plan_hash: str,
        initiator_id: str,
        actions: list[dict[str, Any]],
        actor_user_id: int | None = None,
    ) -> dict[str, Any]:
        raw_token = secrets.token_urlsafe(32)
        stored = v2_runtime_store.store_im_token(
            db,
            raw_token=raw_token,
            channel=self.channel,
            thread_id=thread_id,
            plan_hash=plan_hash,
            initiator_id=initiator_id,
        )
        # Never persist or log the raw one-time token in audit details.
        security_audit_service.append(
            db,
            event_type="v2.im_approval.card_issued",
            outcome="success",
            actor_user_id=actor_user_id,
            target_type="v2_incident",
            target_id=thread_id,
            details={"channel": self.channel, "plan_hash": plan_hash, "expires_at": stored["expires_at"]},
        )
        db.commit()
        return self.build_card_payload(
            thread_id=thread_id,
            title=title,
            plan_hash=plan_hash,
            actions=actions,
            one_time_token=raw_token,
            expires_at=stored["expires_at"],
        )

    def validate_and_consume_callback(
        self,
        db: Session,
        *,
        timestamp: str,
        signature: str,
        raw_body: bytes,
        payload: dict[str, Any],
        secret_override: str | None = None,
    ) -> dict[str, Any]:
        ok, err = verify_im_callback_signature(
            channel=self.channel,
            timestamp=timestamp,
            signature=signature,
            raw_body=raw_body,
            secret_override=secret_override,
        )
        if not ok:
            security_audit_service.append(
                db,
                event_type="v2.im_approval.callback_rejected",
                outcome="denied",
                target_type="im_channel",
                target_id=self.channel,
                details={"reason": err},
            )
            db.commit()
            raise PermissionError(err or "invalid_signature")

        raw_token = str(payload.get("token") or "").strip()
        approver_id = str(payload.get("approver_id") or "").strip()
        approver_name = str(payload.get("approver_name") or approver_id)[:100]
        decision = str(payload.get("decision") or "").strip().lower()
        comment = str(payload.get("comment") or "")[:500]
        if not raw_token:
            raise ValueError("missing_approval_token")

        token_record = v2_runtime_store.consume_im_token(db, raw_token=raw_token, channel=self.channel)
        sod_ok, sod_err = builtin_ticket_adapter.validate_decision(
            initiator_id=str(token_record.get("initiator_id") or ""),
            approver_id=approver_id,
            decision=decision,
        )
        if not sod_ok:
            security_audit_service.append(
                db,
                event_type="v2.im_approval.sod_blocked",
                outcome="denied",
                target_type="v2_incident",
                target_id=str(token_record.get("thread_id")),
                details={"channel": self.channel, "reason": sod_err, "approver_id": approver_id},
            )
            db.commit()
            raise PermissionError(sod_err or "approval_rejected")

        security_audit_service.append(
            db,
            event_type="v2.im_approval.callback_accepted",
            outcome="success",
            target_type="v2_incident",
            target_id=str(token_record.get("thread_id")),
            details={
                "channel": self.channel,
                "decision": decision,
                "approver_id": approver_id,
                "plan_hash": token_record.get("plan_hash"),
            },
        )
        db.commit()
        return {
            "thread_id": str(token_record["thread_id"]),
            "plan_hash": str(token_record["plan_hash"]),
            "decision": decision,
            "comment": comment,
            "approver_id": approver_id,
            "approver_name": approver_name,
        }


def list_im_adapter_descriptors() -> list[dict[str, Any]]:
    return [IMApprovalAdapter(ch).describe() for ch in ("wecom", "dingtalk", "feishu")]
