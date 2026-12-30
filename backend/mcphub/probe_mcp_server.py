from __future__ import annotations

import asyncio
from typing import Any

from mcphub.contracts import MCPServerDescriptor, MCPToolResult
from probes.gateway import probe_gateway
from probes.parser import parse_network_output
from probes.redaction import redact_output
from probes.schemas import ProbeRequest

PROBE_ALLOWED_TOOLS = [
    "network.system_status",
    "network.interface_status",
    "network.routing_summary",
    "network.bgp.neighbor_detail",
]


def parse_probe_output(probe_id: str, raw_text: str, platform: str | None = None) -> dict[str, Any]:
    """Delegate to the multi-vendor structured CLI parser."""
    return parse_network_output(probe_id, raw_text, platform=platform)


def probe_server_descriptor() -> MCPServerDescriptor:
    return MCPServerDescriptor(
        server_id="device_probe",
        name="Device Probe Read-Only MCP",
        mode="read_only",
        protocol="mcp_in_process",
        health_status="healthy",
        detected_mode="probe_gateway_fastmcp",
        timeout_seconds=25.0,
        allowed_tools=list(PROBE_ALLOWED_TOOLS),
        details={"host_key_policy": "pinned", "redaction": "enabled"},
    )


async def run_probe_tool(
    probe_id: str,
    *,
    credential_id: int,
    netbox_device_id: int,
    parameters: dict[str, Any] | None = None,
) -> MCPToolResult:
    if probe_id not in PROBE_ALLOWED_TOOLS:
        return MCPToolResult(
            status="blocked",
            server_id="device_probe",
            tool_name=probe_id,
            summary=f"未允许的只读探针: {probe_id}",
            error_hint="probe_not_allowlisted",
        )
    req = ProbeRequest(
        probe_id=probe_id,
        credential_id=credential_id,
        netbox_device_id=netbox_device_id,
        parameters=parameters or {},
    )
    result = await asyncio.to_thread(probe_gateway.run_isolated, req, None)
    if result.status != "succeeded" or result.evidence is None:
        return MCPToolResult(
            status="error",
            server_id="device_probe",
            tool_name=probe_id,
            summary=f"设备采证失败: {result.status}",
            error_hint=result.error_detail or result.status,
            retryable=False,
        )
    combined = "\n".join(str(item.get("output") or "") for item in result.evidence.outputs)
    redacted, _, truncated = redact_output(combined, max_bytes=32_768)
    parsed = parse_probe_output(probe_id, redacted)
    return MCPToolResult(
        status="ok",
        server_id="device_probe",
        tool_name=probe_id,
        summary=f"设备只读采证成功 (run_id={result.run_id})",
        data={"run_id": result.run_id, "parsed": parsed, "output_excerpt": redacted[:4000], "truncated": truncated},
    )


def build_probe_mcp_server():
    """Expose ProbeGateway as an official MCP v2 MCPServer instance (read-only tools)."""
    from mcp.server.mcpserver import MCPServer

    server = MCPServer("agenticops-device-probe")

    @server.tool(name="network.system_status")
    async def system_status(credential_id: int, netbox_device_id: int) -> dict[str, Any]:
        res = await run_probe_tool(
            "network.system_status",
            credential_id=credential_id,
            netbox_device_id=netbox_device_id,
        )
        return res.model_dump()

    @server.tool(name="network.interface_status")
    async def interface_status(credential_id: int, netbox_device_id: int, interface: str) -> dict[str, Any]:
        res = await run_probe_tool(
            "network.interface_status",
            credential_id=credential_id,
            netbox_device_id=netbox_device_id,
            parameters={"interface": interface},
        )
        return res.model_dump()

    @server.tool(name="network.routing_summary")
    async def routing_summary(credential_id: int, netbox_device_id: int) -> dict[str, Any]:
        res = await run_probe_tool(
            "network.routing_summary",
            credential_id=credential_id,
            netbox_device_id=netbox_device_id,
        )
        return res.model_dump()

    @server.tool(name="network.bgp.neighbor_detail")
    async def bgp_neighbor_detail(credential_id: int, netbox_device_id: int, neighbor: str) -> dict[str, Any]:
        res = await run_probe_tool(
            "network.bgp.neighbor_detail",
            credential_id=credential_id,
            netbox_device_id=netbox_device_id,
            parameters={"neighbor": neighbor},
        )
        return res.model_dump()

    return server
