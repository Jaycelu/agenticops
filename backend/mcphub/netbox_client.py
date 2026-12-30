from __future__ import annotations

import time
from typing import Any

from config.settings import settings
from mcphub.contracts import DeepLinkBuilder, MCPServerDescriptor, MCPToolResult


class NetBoxMCPClient:
    """Client adapter for official read-only netboxlabs/netbox-mcp-server."""

    server_id = "netbox"
    allowed_tools = [
        "netbox_get_objects",
        "netbox_get_object_by_id",
        "netbox_search_objects",
        "netbox_get_changelogs",
        "netbox_get_available_prefixes",
    ]

    def __init__(
        self,
        *,
        mcp_url: str | None = None,
        netbox_url: str | None = None,
        api_token: str | None = None,
        branching_enabled: bool | None = None,
        timeout_seconds: float = 12.0,
    ) -> None:
        self.mcp_url = (mcp_url if mcp_url is not None else settings.netbox_mcp_url).strip().rstrip("/")
        self.netbox_url = (netbox_url if netbox_url is not None else settings.netbox_url).strip().rstrip("/")
        self.api_token = api_token if api_token is not None else settings.netbox_api_token
        self.branching_enabled = (
            branching_enabled if branching_enabled is not None else settings.netbox_branching_enabled
        )
        self.timeout_seconds = timeout_seconds

    def descriptor(self) -> MCPServerDescriptor:
        if self.mcp_url:
            health = "healthy"
            detected = "official_netbox_mcp"
        else:
            health = "unconfigured"
            detected = "unconfigured"
        return MCPServerDescriptor(
            server_id=self.server_id,
            name="NetBox MCP Server",
            mode="guarded_write" if self.branching_enabled else "read_only",
            protocol="mcp_streamable_http",
            health_status=health,
            detected_mode=detected,
            timeout_seconds=self.timeout_seconds,
            allowed_tools=list(self.allowed_tools),
            deep_link_template=f"{self.netbox_url}/dcim/devices/{{id}}/" if self.netbox_url else None,
            details={
                "branching_enabled": bool(self.branching_enabled),
                "endpoint": self.mcp_url or None,
            },
        )

    async def call_tool(self, tool_name: str, arguments: dict[str, Any]) -> MCPToolResult:
        started = time.monotonic()
        if tool_name not in self.allowed_tools:
            return MCPToolResult(
                status="blocked",
                server_id=self.server_id,
                tool_name=tool_name,
                summary=f"工具 {tool_name} 不在 NetBox 只读白名单内",
                error_hint="tool_not_allowlisted",
            )
        device_id = arguments.get("object_id") or arguments.get("device_id")
        deep_link = (
            DeepLinkBuilder.netbox_changelogs(self.netbox_url, str(arguments.get("q") or ""))
            if tool_name == "netbox_get_changelogs"
            else DeepLinkBuilder.netbox_device(self.netbox_url, device_id or "")
        )
        if not self.mcp_url:
            return MCPToolResult(
                status="unavailable",
                server_id=self.server_id,
                tool_name=tool_name,
                summary="NetBox MCP 未配置（请在 NetBox 中查看拓扑与变更记录）",
                deep_link=deep_link,
                error_hint="configure NETBOX_MCP_URL",
            )
        try:
            from mcp.client.session import ClientSession
            from mcp.client.streamable_http import create_mcp_http_client, streamable_http_client

            headers = {"Authorization": f"Token {self.api_token}"} if self.api_token else None
            async with create_mcp_http_client(headers=headers) as http_client:
                async with streamable_http_client(self.mcp_url, http_client=http_client) as (read, write, _):
                    async with ClientSession(read, write) as session:
                        await session.initialize()
                        result = await session.call_tool(tool_name, arguments)
            content = [getattr(item, "text", str(item)) for item in getattr(result, "content", [])]
            return MCPToolResult(
                status="ok",
                server_id=self.server_id,
                tool_name=tool_name,
                summary=f"NetBox MCP {tool_name} 返回 {len(content)} 段结果",
                data={"content": content[:20], "branching_enabled": self.branching_enabled},
                deep_link=deep_link,
                latency_ms=int((time.monotonic() - started) * 1000),
            )
        except Exception as exc:
            return MCPToolResult(
                status="error",
                server_id=self.server_id,
                tool_name=tool_name,
                summary=f"NetBox MCP {tool_name} 调用失败",
                deep_link=deep_link,
                error_hint=str(exc)[:300],
                retryable=True,
                latency_ms=int((time.monotonic() - started) * 1000),
            )
