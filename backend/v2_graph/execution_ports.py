from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Protocol

import httpx

from config.settings import settings

_SAFE_PLAYBOOK_RE = re.compile(r"^[A-Za-z0-9_\-]{1,64}\.ya?ml$")
_SAFE_HOST_RE = re.compile(r"^[A-Za-z0-9._\-:]{1,128}$")


class ExecutionPort(Protocol):
    adapter_id: str

    def describe(self) -> dict[str, Any]: ...

    def preview_or_execute(
        self,
        *,
        target_host: str,
        playbook_or_task: str,
        variables: dict[str, Any] | None = None,
        check_mode: bool = True,
    ) -> dict[str, Any]: ...


class AnsibleExecutionAdapter:
    """Iteration C (v0.4.0): idempotent Ansible execution port defaulting to --check --diff."""

    adapter_id = "ansible"

    def __init__(self, *, enabled: bool | None = None, playbook_dir: str | None = None) -> None:
        self.enabled = bool(settings.ansible_enabled if enabled is None else enabled)
        self.playbook_dir = (playbook_dir if playbook_dir is not None else settings.ansible_playbook_dir).strip()

    def describe(self) -> dict[str, Any]:
        return {
            "adapter_id": self.adapter_id,
            "name": "Ansible Idempotent Runner",
            "enabled": self.enabled,
            "status": "active" if (self.enabled and self.playbook_dir) else "ready_unconfigured",
            "default_mode": "check_diff",
            "observe_only_enforced": bool(settings.automation_observe_only),
            "phase": "v0.4.0",
        }

    def build_command(self, *, target_host: str, playbook_name: str, check_mode: bool = True) -> list[str]:
        if not _SAFE_HOST_RE.fullmatch((target_host or "").strip()):
            raise ValueError("invalid_target_host")
        if not _SAFE_PLAYBOOK_RE.fullmatch((playbook_name or "").strip()):
            raise ValueError("invalid_playbook_name")
        if not self.playbook_dir:
            raise ValueError("ansible_playbook_dir_not_configured")
        root = Path(self.playbook_dir).resolve()
        candidate = (root / playbook_name.strip()).resolve()
        if not candidate.is_relative_to(root):
            raise ValueError("playbook_path_traversal_blocked")
        effective_check = bool(check_mode or settings.automation_observe_only)
        cmd = ["ansible-playbook", str(candidate), "--limit", target_host.strip()]
        if effective_check:
            cmd.extend(["--check", "--diff"])
        return cmd

    def preview_or_execute(
        self,
        *,
        target_host: str,
        playbook_or_task: str,
        variables: dict[str, Any] | None = None,
        check_mode: bool = True,
    ) -> dict[str, Any]:
        effective_check = bool(check_mode or settings.automation_observe_only)
        if not self.enabled or not self.playbook_dir:
            return {
                "adapter_id": self.adapter_id,
                "status": "unconfigured",
                "check_mode": effective_check,
                "note": "Set ANSIBLE_ENABLED=true and ANSIBLE_PLAYBOOK_DIR to enable live check/diff execution.",
            }
        try:
            cmd = self.build_command(target_host=target_host, playbook_name=playbook_or_task, check_mode=effective_check)
        except ValueError as exc:
            return {"adapter_id": self.adapter_id, "status": "blocked", "error": str(exc)}
        return {
            "adapter_id": self.adapter_id,
            "status": "preview_ready" if effective_check else "pending_approval",
            "check_mode": effective_check,
            "command_preview": cmd,
            "extra_vars_keys": sorted((variables or {}).keys()),
        }


class NornirExecutionAdapter:
    """Iteration C (v0.4.0): deterministic Nornir runner defaulting to dry_run=True."""

    adapter_id = "nornir"

    def __init__(self, *, enabled: bool | None = None) -> None:
        self.enabled = bool(settings.nornir_enabled if enabled is None else enabled)

    def describe(self) -> dict[str, Any]:
        return {
            "adapter_id": self.adapter_id,
            "name": "Nornir Deterministic Runner",
            "enabled": self.enabled,
            "status": "active" if self.enabled else "ready_unconfigured",
            "default_mode": "dry_run",
            "observe_only_enforced": bool(settings.automation_observe_only),
            "phase": "v0.4.0",
        }

    def preview_or_execute(
        self,
        *,
        target_host: str,
        playbook_or_task: str,
        variables: dict[str, Any] | None = None,
        check_mode: bool = True,
    ) -> dict[str, Any]:
        if not _SAFE_HOST_RE.fullmatch((target_host or "").strip()):
            return {"adapter_id": self.adapter_id, "status": "blocked", "error": "invalid_target_host"}
        effective_dry = bool(check_mode or settings.automation_observe_only)
        return {
            "adapter_id": self.adapter_id,
            "status": "preview_ready" if (self.enabled and effective_dry) else "unconfigured" if not self.enabled else "pending_approval",
            "dry_run": effective_dry,
            "target_host": target_host.strip(),
            "task": playbook_or_task[:120],
            "params_keys": sorted((variables or {}).keys()),
        }


class BatfishValidationGate:
    """Optional pre-change simulation gate verifying BGP/ACL/reachability before human approval."""

    def __init__(self, *, url: str | None = None) -> None:
        self.url = (url if url is not None else settings.batfish_url).strip().rstrip("/")

    def describe(self) -> dict[str, Any]:
        return {
            "enabled": bool(self.url),
            "status": "active" if self.url else "skipped_unconfigured",
            "endpoint": self.url or None,
            "phase": "v0.4.0",
        }

    def validate_candidate(
        self,
        *,
        plan_hash: str,
        target_device: str,
        checks: list[str] | None = None,
        client: httpx.Client | None = None,
    ) -> dict[str, Any]:
        if not self.url:
            return {
                "passed": True,
                "status": "skipped_unconfigured",
                "checks": checks or ["bgp_session_compatibility", "acl_differential_reachability"],
                "note": "Batfish 未配置，跳过离线配置仿真；人工审批前需结合现网只读基线复核。",
            }
        own_client = client is None
        http = client or httpx.Client(timeout=15.0)
        try:
            resp = http.post(
                f"{self.url}/api/v1/validate",
                json={"plan_hash": plan_hash, "device": target_device, "checks": checks or []},
            )
            resp.raise_for_status()
            data = resp.json()
            return {
                "passed": bool(data.get("passed", False)),
                "status": "validated" if data.get("passed") else "failed",
                "findings": data.get("findings") or [],
            }
        except Exception as exc:
            return {"passed": False, "status": "error", "error": str(exc)[:240]}
        finally:
            if own_client:
                http.close()


def list_execution_ports() -> dict[str, Any]:
    return {
        "executors": [AnsibleExecutionAdapter().describe(), NornirExecutionAdapter().describe()],
        "batfish_gate": BatfishValidationGate().describe(),
    }
