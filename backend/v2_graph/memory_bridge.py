from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from sqlalchemy.orm import Session

from models.agenticops import MemoryEntry, MemoryType


def retrieve_scoped_memories(
    db: Session | None,
    *,
    site_id: str,
    signal_family: str,
    limit: int = 3,
) -> list[dict[str, Any]]:
    """Retrieve historical MemoryEntry items strictly scoped to (site_id OR signal_family) to prevent cross-site leaks."""
    if db is None:
        return []
    safe_site = (site_id or "").strip().lower()
    safe_family = (signal_family or "").strip().lower()
    try:
        rows = (
            db.query(MemoryEntry)
            .order_by(MemoryEntry.success_score.desc(), MemoryEntry.confidence.desc(), MemoryEntry.id.desc())
            .limit(40)
            .all()
        )
    except Exception:
        return []

    hits: list[dict[str, Any]] = []
    for row in rows:
        tags = {str(t).strip().lower() for t in (row.tags or [])}
        content = row.content if isinstance(row.content, dict) else {}
        row_site = str(content.get("site_id") or "").strip().lower()
        row_family = str(content.get("signal_family") or "").strip().lower()
        site_match = bool(safe_site and (row_site == safe_site or f"site:{safe_site}" in tags))
        family_match = bool(safe_family and (row_family == safe_family or safe_family in tags))
        # Enforce strict site isolation when a memory explicitly belongs to another site.
        if row_site and safe_site and row_site != safe_site:
            continue
        if not (site_match or family_match):
            continue
        hits.append(
            {
                "id": int(row.id),
                "memory_type": row.memory_type.value if hasattr(row.memory_type, "value") else str(row.memory_type),
                "title": row.title,
                "summary": (row.summary or "")[:240],
                "confidence": float(row.confidence or 0.0),
                "success_score": float(row.success_score or 0.0),
            }
        )
        if len(hits) >= max(1, min(limit, 5)):
            break
    return hits


def record_outcome_memory(
    db: Session | None,
    *,
    thread_id: str,
    title: str,
    summary: str,
    site_id: str,
    signal_family: str,
    device_name: str,
    skill_name: str | None = None,
    confidence: float = 0.8,
    success_score: float = 1.0,
) -> dict[str, Any] | None:
    """Write a scoped OUTCOME MemoryEntry when a v2 Incident completes or passes blind review."""
    if db is None:
        return None
    memory_key = f"v2:{thread_id}"
    try:
        existing = db.query(MemoryEntry).filter(MemoryEntry.memory_key == memory_key).first()
        tags = [t for t in [signal_family, f"site:{site_id}", skill_name or "", "v2"] if t]
        payload = {
            "thread_id": thread_id,
            "site_id": site_id,
            "signal_family": signal_family,
            "device_name": device_name,
            "skill": skill_name,
            "recorded_at": datetime.now(timezone.utc).isoformat(),
        }
        if existing is not None:
            existing.summary = summary[:1000]
            existing.confidence = float(confidence)
            existing.success_score = float(success_score)
            existing.content = payload
            existing.tags = tags
            db.commit()
            return {"id": int(existing.id), "memory_key": memory_key, "updated": True}
        entry = MemoryEntry(
            case_id=None,
            memory_type=MemoryType.OUTCOME,
            memory_key=memory_key,
            title=title[:250],
            summary=summary[:1000],
            source="agenticops_v2",
            tags=tags,
            confidence=float(confidence),
            success_score=float(success_score),
            content=payload,
        )
        db.add(entry)
        db.commit()
        db.refresh(entry)
        return {"id": int(entry.id), "memory_key": memory_key, "updated": False}
    except Exception:
        try:
            db.rollback()
        except Exception:
            pass
        return None
