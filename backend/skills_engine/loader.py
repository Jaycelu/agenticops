from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, Field

from config.settings import settings

_FRONTMATTER_RE = re.compile(r"^---\r?\n([\s\S]*?)\r?\n---\r?\n([\s\S]*)$")
_AUTONOMY_ORDER = {"L0": 0, "L1": 1, "L2": 2, "L3": 3, "L4": 4, "L5": 5}
_VENDOR_REFERENCE_MAP = {
    "huawei": "huawei-comware",
    "vrp": "huawei-comware",
    "h3c": "huawei-comware",
    "comware": "huawei-comware",
    "cisco": "cisco-junos",
    "ios": "cisco-junos",
    "nxos": "cisco-junos",
    "junos": "cisco-junos",
    "juniper": "cisco-junos",
}


class SkillTriggers(BaseModel):
    signal_families: list[str] = Field(default_factory=list)
    keywords: list[str] = Field(default_factory=list)


class SkillAllowedTools(BaseModel):
    read_only: list[str] = Field(default_factory=list)
    guarded_write: list[str] = Field(default_factory=list)


class SkillMetadata(BaseModel):
    """Tier-1 compact index (~100 tokens per skill)."""

    name: str
    description: str
    triggers: SkillTriggers = Field(default_factory=SkillTriggers)
    allowed_tools: SkillAllowedTools = Field(default_factory=SkillAllowedTools)
    autonomy_cap: str = "L1"
    verification_checks: list[str] = Field(default_factory=list)
    available_references: list[str] = Field(default_factory=list)


class SkillDefinition(SkillMetadata):
    body: str = ""
    directory: str = ""


def _default_skills_dir() -> Path:
    if settings.skills_dir.strip():
        return Path(settings.skills_dir.strip()).resolve()
    # backend/skills_engine/loader.py -> repo_root/skills
    return Path(__file__).resolve().parents[2] / "skills"


def _parse_skill_file(skill_md: Path) -> SkillDefinition:
    raw = skill_md.read_text(encoding="utf-8")
    match = _FRONTMATTER_RE.match(raw)
    if not match:
        raise ValueError(f"missing_yaml_frontmatter:{skill_md.name}")
    frontmatter_raw, body = match.groups()
    data = yaml.safe_load(frontmatter_raw) or {}
    if not isinstance(data, dict):
        raise ValueError(f"invalid_yaml_frontmatter:{skill_md.name}")
    name = str(data.get("name") or "").strip()
    description = str(data.get("description") or "").strip()
    if not name or not description:
        raise ValueError(f"skill_missing_required_fields:{skill_md}")
    autonomy_cap = str(data.get("autonomy_cap") or "L1").strip().upper()
    if autonomy_cap not in _AUTONOMY_ORDER:
        raise ValueError(f"invalid_autonomy_cap:{autonomy_cap}")

    ref_dir = skill_md.parent / "references"
    refs = sorted(p.stem for p in ref_dir.glob("*.md")) if ref_dir.is_dir() else []

    return SkillDefinition(
        name=name,
        description=description,
        triggers=SkillTriggers.model_validate(data.get("triggers") or {}),
        allowed_tools=SkillAllowedTools.model_validate(data.get("allowed_tools") or {}),
        autonomy_cap=autonomy_cap,
        verification_checks=[str(x) for x in (data.get("verification_checks") or [])],
        available_references=refs,
        body=body.strip(),
        directory=str(skill_md.parent.resolve()),
    )


def compute_effective_autonomy(skill_cap: str, global_level: str) -> str:
    """Enforce min(skill autonomy_cap, global level)."""
    cap_key = (skill_cap or "L0").upper()
    global_key = (global_level or "L0").upper()
    cap_rank = _AUTONOMY_ORDER.get(cap_key, 0)
    global_rank = _AUTONOMY_ORDER.get(global_key, 0)
    effective_rank = min(cap_rank, global_rank)
    return f"L{effective_rank}"


def intersect_allowed_tools(
    skill: SkillMetadata,
    *,
    policy_read_only: set[str],
    policy_guarded_write: set[str] | None = None,
    observe_only: bool = True,
) -> dict[str, list[str]]:
    """Intersect Skill allowed_tools with PolicyGuard allowlists; empty writes in observe_only."""
    ro = sorted(set(skill.allowed_tools.read_only) & policy_read_only)
    if observe_only or not policy_guarded_write:
        gw: list[str] = []
    else:
        gw = sorted(set(skill.allowed_tools.guarded_write) & policy_guarded_write)
    return {"read_only": ro, "guarded_write": gw}


class SkillRegistry:
    """3-tier progressive-disclosure registry over Git-managed skills/*/SKILL.md."""

    def __init__(self, root_dir: Path | None = None) -> None:
        self.root_dir = (root_dir or _default_skills_dir()).resolve()
        self._cache: dict[str, SkillDefinition] = {}
        self.reload()

    def reload(self) -> int:
        loaded: dict[str, SkillDefinition] = {}
        if self.root_dir.is_dir():
            for skill_md in sorted(self.root_dir.glob("*/SKILL.md")):
                skill = _parse_skill_file(skill_md)
                loaded[skill.name] = skill
        self._cache = loaded
        return len(self._cache)

    def list_metadata(self) -> list[SkillMetadata]:
        """Tier 1: return compact metadata only."""
        return [
            SkillMetadata(
                name=s.name,
                description=s.description,
                triggers=s.triggers,
                allowed_tools=s.allowed_tools,
                autonomy_cap=s.autonomy_cap,
                verification_checks=s.verification_checks,
                available_references=s.available_references,
            )
            for s in self._cache.values()
        ]

    def match_skills(
        self,
        *,
        signal_family: str = "",
        text: str = "",
        max_hits: int = 2,
    ) -> list[dict[str, Any]]:
        """Tier 1 deterministic trigger matcher returning 0..max_hits ranked skills."""
        family = (signal_family or "").strip().lower()
        haystack = (text or "").lower()
        scored: list[tuple[int, SkillDefinition, list[str]]] = []
        for skill in self._cache.values():
            score = 0
            reasons: list[str] = []
            families = [f.lower() for f in skill.triggers.signal_families]
            if family and family in families:
                score += 10
                reasons.append(f"signal_family:{family}")
            for kw in skill.triggers.keywords:
                if kw.lower() in haystack:
                    score += 3
                    reasons.append(f"keyword:{kw}")
            if score > 0:
                scored.append((score, skill, reasons))
        scored.sort(key=lambda item: (-item[0], item[1].name))
        return [
            {
                "name": skill.name,
                "score": score,
                "reasons": reasons,
                "autonomy_cap": skill.autonomy_cap,
                "allowed_tools": skill.allowed_tools.model_dump(),
                "available_references": list(skill.available_references),
            }
            for score, skill, reasons in scored[: max(0, max_hits)]
        ]

    def load_skill_body(self, name: str) -> SkillDefinition | None:
        """Tier 2: load full SKILL.md markdown body after trigger match."""
        return self._cache.get((name or "").strip())

    def load_reference(self, name: str, ref_or_vendor: str) -> str | None:
        """Tier 3: load vendor/topic reference markdown with strict path-traversal protection."""
        skill = self._cache.get((name or "").strip())
        if skill is None or not ref_or_vendor:
            return None
        skill_dir = Path(skill.directory).resolve()
        ref_root = (skill_dir / "references").resolve()
        if not ref_root.is_dir():
            return None

        raw_key = ref_or_vendor.strip().lower()
        # Reject explicit traversal markers or separators immediately.
        if "/" in raw_key or "\\" in raw_key or ".." in raw_key:
            raise ValueError("invalid_reference_path")
        mapped = _VENDOR_REFERENCE_MAP.get(raw_key, raw_key)
        if not mapped.endswith(".md"):
            mapped = f"{mapped}.md"
        candidate = (ref_root / mapped).resolve()
        if not candidate.is_relative_to(ref_root) or not candidate.is_file():
            # Fallback substring match strictly within enumerated available references.
            for stem in skill.available_references:
                if raw_key in stem.lower():
                    alt = (ref_root / f"{stem}.md").resolve()
                    if alt.is_relative_to(ref_root) and alt.is_file():
                        return alt.read_text(encoding="utf-8")
            return None
        return candidate.read_text(encoding="utf-8")


skill_registry = SkillRegistry()
