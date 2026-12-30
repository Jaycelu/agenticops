from __future__ import annotations

import base64
import hashlib
import time
from dataclasses import dataclass
from typing import Any

import paramiko
from sqlalchemy.orm import Session

from config.settings import settings
from models.automation import SSHCredential, SSHCredentialDeviceBinding
from models.probe import DeviceHostKey
from services.ssh_service import ssh_service


class HostKeyRejected(RuntimeError):
    pass


def sha256_fingerprint(key: paramiko.PKey) -> str:
    digest = hashlib.sha256(key.asbytes()).digest()
    return "SHA256:" + base64.b64encode(digest).decode("ascii").rstrip("=")


class PinnedHostKeyPolicy(paramiko.MissingHostKeyPolicy):
    def __init__(self, expected_algorithm: str, expected_fingerprint: str) -> None:
        self.expected_algorithm = expected_algorithm
        self.expected_fingerprint = expected_fingerprint

    def missing_host_key(self, client: paramiko.SSHClient, hostname: str, key: paramiko.PKey) -> None:
        del client, hostname
        actual = sha256_fingerprint(key)
        if key.get_name() != self.expected_algorithm or actual != self.expected_fingerprint:
            raise HostKeyRejected("device_host_key_mismatch")


@dataclass(frozen=True)
class ProbeTarget:
    device_ip: str
    platform: str | None
    credential: SSHCredential
    host_key: DeviceHostKey


class SSHProbeTransport:
    def resolve_target(
        self,
        db: Session,
        credential_id: int,
        netbox_device_id: int,
        *,
        required_scope: str = "probe.read",
    ) -> ProbeTarget:
        binding = (
            db.query(SSHCredentialDeviceBinding)
            .filter(
                SSHCredentialDeviceBinding.credential_id == credential_id,
                SSHCredentialDeviceBinding.netbox_device_id == netbox_device_id,
            )
            .first()
        )
        if binding is None:
            raise ValueError("credential_not_bound_to_device")
        credential = db.query(SSHCredential).filter(SSHCredential.id == credential_id).first()
        if credential is None or not credential.enabled:
            raise ValueError("credential_unavailable")
        if required_scope not in (credential.capability_scope or []):
            raise ValueError(f"credential_missing_scope:{required_scope}")
        device = ssh_service._device_by_id(netbox_device_id)
        device_ip = ssh_service._extract_primary_ip(device)
        if not device_ip:
            raise ValueError("device_primary_ip_missing")
        host_key = (
            db.query(DeviceHostKey)
            .filter(
                DeviceHostKey.netbox_device_id == netbox_device_id,
                DeviceHostKey.port == credential.port,
                DeviceHostKey.active.is_(True),
            )
            .first()
        )
        if host_key is None:
            raise HostKeyRejected("device_host_key_not_registered")
        return ProbeTarget(
            device_ip=device_ip,
            platform=binding.platform,
            credential=credential,
            host_key=host_key,
        )

    @staticmethod
    def _read_channel_bounded(channel: paramiko.Channel, *, timeout: float, max_bytes: int) -> tuple[str, str, int | None]:
        deadline = time.monotonic() + max(1.0, float(timeout))
        stdout_buf = bytearray()
        stderr_buf = bytearray()
        truncated = False
        while True:
            drained = False
            if channel.recv_ready():
                chunk = channel.recv(65536)
                drained = True
                remaining = max_bytes - len(stdout_buf)
                if remaining > 0:
                    stdout_buf.extend(chunk[:remaining])
                if len(chunk) > max(0, remaining):
                    truncated = True
            if channel.recv_stderr_ready():
                chunk = channel.recv_stderr(65536)
                drained = True
                remaining = max_bytes - len(stderr_buf)
                if remaining > 0:
                    stderr_buf.extend(chunk[:remaining])
                if len(chunk) > max(0, remaining):
                    truncated = True
            if truncated:
                channel.close()
                raise TimeoutError("ssh_output_limit_exceeded")
            if channel.exit_status_ready() and not channel.recv_ready() and not channel.recv_stderr_ready():
                break
            if time.monotonic() >= deadline:
                channel.close()
                raise TimeoutError("ssh_command_wall_timeout")
            if not drained:
                time.sleep(0.05)
        exit_status = channel.recv_exit_status()
        return (
            stdout_buf.decode("utf-8", errors="replace"),
            stderr_buf.decode("utf-8", errors="replace"),
            exit_status,
        )

    def execute(self, target: ProbeTarget, commands: list[str], timeout: int) -> list[dict[str, Any]]:
        client = paramiko.SSHClient()
        client.set_missing_host_key_policy(
            PinnedHostKeyPolicy(target.host_key.algorithm, target.host_key.fingerprint_sha256)
        )
        max_bytes = max(4096, int(settings.probe_max_output_bytes) + 4096)
        results: list[dict[str, Any]] = []
        try:
            params = ssh_service._build_connect_params(target.credential, target.device_ip, timeout=timeout)
            client.connect(**params)
            for command in commands:
                _stdin, stdout, _stderr = client.exec_command(command, timeout=timeout)
                output, error, exit_status = self._read_channel_bounded(
                    stdout.channel, timeout=timeout, max_bytes=max_bytes
                )
                results.append(
                    {"command": command, "output": output, "stderr": error, "exit_status": exit_status}
                )
            return results
        finally:
            client.close()


ssh_probe_transport = SSHProbeTransport()
