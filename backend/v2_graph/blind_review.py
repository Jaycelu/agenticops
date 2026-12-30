from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from sqlalchemy.orm import Session

from models.automation_settings import AutomationSetting

BLIND_REVIEWS_KEY = "v2_blind_reviews"
VALID_VERDICTS = ("accurate", "partial", "wrong", "wrong_topology")


class BlindReviewStore:
    """Shadow-Mode blind review persistence & Stage-2 -> Stage-3 gate calculator (zero migration)."""

    def _load(self, db: Session) -> dict[str, dict[str, Any]]:
        row = db.query(AutomationSetting).filter(AutomationSetting.setting_key == BLIND_REVIEWS_KEY).first()
        if row is None:
            return {}
        items = (row.value or {}).get("reviews") or {}
        return dict(items) if isinstance(items, dict) else {}

    def save_review(
        self,
        db: Session,
        *,
        thread_id: str,
        verdict: str,
        notes: str = "",
        reviewer_id: str = "",
        reviewer_name: str = "",
    ) -> dict[str, Any]:
        normalized = (verdict or "").strip().lower()
        if normalized not in VALID_VERDICTS:
            raise ValueError(f"invalid_review_verdict:{normalized}")
        row = (
            db.query(AutomationSetting)
            .filter(AutomationSetting.setting_key == BLIND_REVIEWS_KEY)
            .with_for_update()
            .first()
        )
        reviews = dict(((row.value or {}).get("reviews") or {}) if row is not None else {})
        entry = {
            "thread_id": thread_id,
            "verdict": normalized,
            "notes": (notes or "")[:500],
            "reviewer_id": str(reviewer_id),
            "reviewer_name": reviewer_name[:100],
            "reviewed_at": datetime.now(timezone.utc).isoformat(),
        }
        reviews[thread_id] = entry
        if len(reviews) > 500:
            reviews = dict(sorted(reviews.items(), key=lambda kv: str(kv[1].get("reviewed_at") or ""))[-500:])
        if row is None:
            row = AutomationSetting(
                setting_key=BLIND_REVIEWS_KEY,
                display_name="AgenticOps v2 Shadow Mode Blind Reviews",
                value={"reviews": reviews},
                notes="managed_by_agenticops_v2",
            )
            db.add(row)
        else:
            row.value = {"reviews": reviews}
        db.commit()
        return {"review": entry, "summary": self.summarize(db)}

    def summarize(self, db: Session | None, *, min_prod_samples: int = 20) -> dict[str, Any]:
        if db is None:
            reviews: dict[str, dict[str, Any]] = {}
        else:
            reviews = self._load(db)
        total = len(reviews)
        counts = {v: 0 for v in VALID_VERDICTS}
        for item in reviews.values():
            v = str(item.get("verdict") or "")
            if v in counts:
                counts[v] += 1
        top1_pct = round(counts["accurate"] / total * 100.0, 1) if total else 0.0
        top3_pct = round((counts["accurate"] + counts["partial"]) / total * 100.0, 1) if total else 0.0
        wrong_topo = counts["wrong_topology"]
        stage3_gate_passed = bool(total > 0 and top3_pct >= 80.0 and wrong_topo == 0)
        return {
            "total_reviews": total,
            "counts": counts,
            "top1_accuracy_pct": top1_pct,
            "top3_accuracy_pct": top3_pct,
            "wrong_topology_count": wrong_topo,
            "target_top3_pct": 80.0,
            "min_prod_samples": min_prod_samples,
            "sample_maturity_met": total >= min_prod_samples,
            "stage3_gate_passed": stage3_gate_passed,
            "recent_reviews": sorted(
                reviews.values(),
                key=lambda x: str(x.get("reviewed_at") or ""),
                reverse=True,
            )[:20],
        }


blind_review_store = BlindReviewStore()
