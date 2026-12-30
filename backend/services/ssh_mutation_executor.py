from __future__ import annotations

from typing import Any, Dict
import re

from database import SessionLocal
from probes.ssh_transport import ssh_probe_transport
from probes.redaction import redact_output
from services.execution_engine import ExecutionStatus, Executor, ExecutorType


_MAX_COMMANDS = 50
_MIN_TIMEOUT = 1
_MAX_TIMEOUT = 120


class SSHMutationExecutor(Executor):
    _FORBIDDEN = re.compile(
        r"(?i)(?:[\r\n;`<>|]|&&|\$\(|\b(?:password|passwd|secret|community|private-key|pre-shared-key|cipher|token|api_key|apikey|reload|reboot|erase|delete|format|mkfs|reset\s+saved-configuration)\b|\brm\s+-rf\b)"
    )

    def __init__(self) -> None:
        super().__init__(ExecutorType.SSH)

    @staticmethod
    def _is_positive_int(value: Any) -> bool:
        return type(value) is int and value > 0

    def validate_config(self, action_config: Dict[str, Any]) -> bool:
        commands = action_config.get("commands")
        return bool(
            isinstance(commands, list)
            and 0 < len(commands) <= _MAX_COMMANDS
            and all(
                isinstance(command, str)
                and 0 < len(command.strip()) <= 1000
                and not self._FORBIDDEN.search(command)
                for command in commands
            )
            and self._is_positive_int(action_config.get("credential_id"))
            and self._is_positive_int(action_config.get("netbox_device_id"))
        )

    async def execute(self, task_id: int, action_config: Dict[str, Any], context: Dict[str, Any]) -> Dict[str, Any]:
        del task_id
        if (
            bool(action_config.get("read_only"))
            or bool(action_config.get("dry_run"))
            or str(action_config.get("mode") or "").lower() == "observe"
            or bool((context or {}).get("dry_run"))
        ):
            return {"status": ExecutionStatus.ABORTED.value, "message": "SSH mutation refused in read-only or dry-run mode"}
        if not self.validate_config(action_config):
            return {"status": ExecutionStatus.FAILED.value, "message": "invalid SSH mutation configuration"}
        raw_timeout = action_config.get("timeout")
        try:
            timeout = int(raw_timeout) if raw_timeout is not None else 60
        except (TypeError, ValueError):
            timeout = 60
        timeout = max(_MIN_TIMEOUT, min(_MAX_TIMEOUT, timeout))
        db = SessionLocal()
        try:
            target = ssh_probe_transport.resolve_target(
                db,
                action_config["credential_id"],
                action_config["netbox_device_id"],
                required_scope="device.mutate",
            )
            results = ssh_probe_transport.execute(
                target,
                [command.strip() for command in action_config["commands"]],
                timeout,
            )
            for item in results:
                item["output"] = redact_output(str(item.get("output") or ""), max_bytes=262144)[0]
                item["stderr"] = redact_output(str(item.get("stderr") or ""), max_bytes=262144)[0]
            failed = [item for item in results if item.get("exit_status") not in (0, None)]
            return {
                "status": ExecutionStatus.FAILED.value if failed else ExecutionStatus.SUCCESS.value,
                "message": "SSH mutation completed" if not failed else "SSH mutation command failed",
                "details": {"results": results},
            }
        except Exception as exc:
            return {
                "status": ExecutionStatus.FAILED.value,
                "message": "SSH mutation failed",
                "error": type(exc).__name__,
            }
        finally:
            db.close()


ssh_mutation_executor = SSHMutationExecutor()
