from __future__ import annotations

import hashlib
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy.orm import Session

from config.settings import settings
from models.automation_settings import AutomationSetting

RUNTIME_CONTROLS_KEY = "v2_runtime_controls"
PROACTIVE_DEDUP_KEY = "v2_proactive_dedup"
IM_TOKEN_PREFIX = "imtok:"
VALID_AUTONOMY_LEVELS = ("L0", "L1", "L2", "L3", "L4", "L5")


def _default_controls() -> dict[str, Any]:
    return {
        "global_agent_paused": bool(settings.v2_global_agent_paused),
        "paused_site_ids": sorted(
            {s.strip() for s in (settings.v2_paused_site_ids or "").split(",") if s.strip()}
        ),
        "global_autonomy_level": "L1" if settings.automation_observe_only else "L2",
    }


def _clamp_autonomy(level: str) -> str:
    candidate = (level or "L1").strip().upper()
    if candidate not in VALID_AUTONOMY_LEVELS:
        raise ValueError(f"invalid_autonomy_level:{candidate}")
    # Hard safety guardrail: observe_only prevents raising runtime autonomy above L1.
    if settings.automation_observe_only and VALID_AUTONOMY_LEVELS.index(candidate) > 1:
        return "L1"
    return candidate


def _get_or_create_setting(db: Session, key: str, display_name: str, default_value: dict[str, Any]) -> AutomationSetting:
    row = (
        db.query(AutomationSetting)
        .filter(AutomationSetting.setting_key == key)
        .with_for_update()
        .first()
    )
    if row is None:
        row = AutomationSetting(
            setting_key=key,
            display_name=display_name,
            value=default_value,
            notes="managed_by_agenticops_v2",
        )
        db.add(row)
        db.flush()
    return row


class V2RuntimeStore:
    """PostgreSQL-backed runtime control store reusing AutomationSetting (zero extra migration)."""

    def get_controls(self, db: Session | None) -> dict[str, Any]:
        defaults = _default_controls()
        if db is None:
            return {**defaults, "observe_only": bool(settings.automation_observe_only), "persisted": False}
        row = db.query(AutomationSetting).filter(AutomationSetting.setting_key == RUNTIME_CONTROLS_KEY).first()
        merged = {**defaults, **(row.value or {})} if row is not None else defaults
        raw_level = str(merged.get("global_autonomy_level") or defaults["global_autonomy_level"])
        merged["global_autonomy_level"] = _clamp_autonomy(raw_level)
        merged["paused_site_ids"] = sorted({str(s).strip() for s in (merged.get("paused_site_ids") or []) if str(s).strip()})
        merged["global_agent_paused"] = bool(merged.get("global_agent_paused"))
        merged["observe_only"] = bool(settings.automation_observe_only)
        merged["persisted"] = row is not None
        merged["requested_autonomy_level"] = raw_level
        return merged

    def update_controls(
        self,
        db: Session,
        *,
        global_agent_paused: bool | None = None,
        paused_site_ids: list[str] | None = None,
        global_autonomy_level: str | None = None,
    ) -> dict[str, Any]:
        defaults = _default_controls()
        row = _get_or_create_setting(db, RUNTIME_CONTROLS_KEY, "AgenticOps v2 Runtime Controls", defaults)
        current = {**defaults, **(row.value or {})}
        if global_agent_paused is not None:
            current["global_agent_paused"] = bool(global_agent_paused)
        if paused_site_ids is not None:
            current["paused_site_ids"] = sorted({str(s).strip() for s in paused_site_ids if str(s).strip()})
        if global_autonomy_level is not None:
            current["global_autonomy_level"] = _clamp_autonomy(global_autonomy_level)
        current["updated_at"] = datetime.now(timezone.utc).isoformat()
        row.value = current
        db.commit()
        db.refresh(row)
        return self.get_controls(db)

    def load_proactive_dedup_keys(self, db: Session | None) -> set[str]:
        if db is None:
            return set()
        row = db.query(AutomationSetting).filter(AutomationSetting.setting_key == PROACTIVE_DEDUP_KEY).first()
        if row is None:
            return set()
        entries = (row.value or {}).get("keys") or {}
        cutoff = datetime.now(timezone.utc) - timedelta(hours=24)
        valid: set[str] = set()
        for key, ts_raw in entries.items():
            try:
                if datetime.fromisoformat(str(ts_raw)) >= cutoff:
                    valid.add(str(key))
            except Exception:
                continue
        return valid

    def save_proactive_dedup_keys(self, db: Session | None, new_keys: list[str]) -> None:
        if db is None or not new_keys:
            return
        row = _get_or_create_setting(db, PROACTIVE_DEDUP_KEY, "AgenticOps v2 Proactive Dedup", {"keys": {}})
        now = datetime.now(timezone.utc)
        cutoff = now - timedelta(hours=24)
        entries: dict[str, str] = {}
        for key, ts_raw in ((row.value or {}).get("keys") or {}).items():
            try:
                if datetime.fromisoformat(str(ts_raw)) >= cutoff:
                    entries[str(key)] = str(ts_raw)
            except Exception:
                continue
        for key in new_keys:
            entries[str(key)] = now.isoformat()
        # Keep bounded to the newest 500 keys.
        if len(entries) > 500:
            entries = dict(sorted(entries.items(), key=lambda kv: kv[1])[-500:])
        row.value = {"keys": entries}
        db.commit()

    @staticmethod
    def hash_im_token(raw_token: str) -> str:
        return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()

    def store_im_token(
        self,
        db: Session,
        *,
        raw_token: str,
        channel: str,
        thread_id: str,
        plan_hash: str,
        initiator_id: str,
        ttl_minutes: int | None = None,
    ) -> dict[str, Any]:
        digest = self.hash_im_token(raw_token)
        key = f"{IM_TOKEN_PREFIX}{digest[:32]}"
        ttl = max(1, min(int(ttl_minutes or settings.im_approval_token_ttl_minutes), 120))
        expires_at = datetime.now(timezone.utc) + timedelta(minutes=ttl)
        payload = {
            "channel": channel,
            "thread_id": thread_id,
            "plan_hash": plan_hash,
            "initiator_id": str(initiator_id),
            "token_hash": digest,
            "expires_at": expires_at.isoformat(),
            "used_at": None,
        }
        row = AutomationSetting(
            setting_key=key,
            display_name=f"IM Approval Token ({channel})",
            value=payload,
            notes="one_time_approval_token_hashed",
        )
        db.add(row)
        db.commit()
        return {"expires_at": expires_at.isoformat(), "token_key": key}

    def consume_im_token(self, db: Session, *, raw_token: str, channel: str) -> dict[str, Any]:
        digest = self.hash_im_token(raw_token)
        key = f"{IM_TOKEN_PREFIX}{digest[:32]}"
        row = (
            db.query(AutomationSetting)
            .filter(AutomationSetting.setting_key == key)
            .with_for_update()
            .first()
        )
        if row is None:
            raise LookupError("invalid_approval_token")
        data = dict(row.value or {})
        if data.get("token_hash") != digest or data.get("channel") != channel:
            raise LookupError("invalid_approval_token")
        if data.get("used_at"):
            raise RuntimeError("approval_token_already_used")
        expires_at = datetime.fromisoformat(str(data["expires_at"]))
        if datetime.now(timezone.utc) > expires_at:
            raise TimeoutError("approval_token_expired")
        data["used_at"] = datetime.now(timezone.utc).isoformat()
        row.value = data
        db.commit()
        return data


v2_runtime_store = V2RuntimeStore()
