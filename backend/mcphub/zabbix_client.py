from __future__ import annotations

import time
from typing import Any

from config.settings import settings
from mcphub.contracts import DeepLinkBuilder, MCPServerDescriptor, MCPToolResult


class ZabbixMCPClient:
    """Client adapter for Zabbix MCP Server (read-only + allowlisted ack/maintenance)."""

    server_id = "zabbix"
    read_only_tools = [
        "zabbix_problem_get",
        "zabbix_trigger_get",
        "zabbix_item_history",
    ]
    guarded_write_tools = [
        "zabbix_event_ack",
        "zabbix_maintenance_create",
    ]
    allowed_tools = read_only_tools + guarded_write_tools

    def __init__(
        self,
        *,
        mcp_url: str | None = None,
        zabbix_url: str | None = None,
        api_token: str | None = None,
        timeout_seconds: float = 12.0,
    ) -> None:
        self.mcp_url = (mcp_url if mcp_url is not None else settings.zabbix_mcp_url).strip().rstrip("/")
        self.zabbix_url = (zabbix_url if zabbix_url is not None else settings.zabbix_url).strip().rstrip("/")
        self.api_token = api_token if api_token is not None else settings.zabbix_api_token
        self.timeout_seconds = timeout_seconds

    def descriptor(self) -> MCPServerDescriptor:
        return MCPServerDescriptor(
            server_id=self.server_id,
            name="Zabbix MCP Server",
            mode="guarded_write",
            protocol="mcp_streamable_http",
            health_status="healthy" if self.mcp_url else "unconfigured",
            detected_mode="zabbix_mcp" if self.mcp_url else "unconfigured",
            timeout_seconds=self.timeout_seconds,
            allowed_tools=list(self.allowed_tools),
            deep_link_template=f"{self.zabbix_url}/zabbix.php?action=problem.view" if self.zabbix_url else None,
            details={"endpoint": self.mcp_url or None},
        )

    async def call_tool(self, tool_name: str, arguments: dict[str, Any]) -> MCPToolResult:
        started = time.monotonic()
        if tool_name not in self.allowed_tools:
            return MCPToolResult(
                status="blocked",
                server_id=self.server_id,
                tool_name=tool_name,
                summary=f"工具 {tool_name} 不在 Zabbix 白名单内",
                error_hint="tool_not_allowlisted",
            )
        if tool_name in self.guarded_write_tools and settings.automation_observe_only:
            return MCPToolResult(
                status="blocked",
                server_id=self.server_id,
                tool_name=tool_name,
                summary="OBSERVE_ONLY 模式下阻止 Zabbix 写操作",
                error_hint="automation_observe_only",
            )
        deep_link = DeepLinkBuilder.zabbix_problem(
            self.zabbix_url,
            event_id=str(arguments.get("event_id") or "") or None,
            host_name=str(arguments.get("host") or "") or None,
        )
        if not self.mcp_url:
            return MCPToolResult(
                status="unavailable",
                server_id=self.server_id,
                tool_name=tool_name,
                summary="Zabbix MCP 未配置",
                deep_link=deep_link,
                error_hint="configure ZABBIX_MCP_URL",
            )
        try:
            from mcp.client.session import ClientSession
            from mcp.client.streamable_http import create_mcp_http_client, streamable_http_client

            headers = {"Authorization": f"Bearer {self.api_token}"} if self.api_token else None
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
                summary=f"Zabbix MCP {tool_name} 返回 {len(content)} 段结果",
                data={"content": content[:20]},
                deep_link=deep_link,
                latency_ms=int((time.monotonic() - started) * 1000),
            )
        except Exception as exc:
            return MCPToolResult(
                status="error",
                server_id=self.server_id,
                tool_name=tool_name,
                summary=f"Zabbix MCP {tool_name} 调用失败",
                deep_link=deep_link,
                error_hint=str(exc)[:300],
                retryable=True,
                latency_ms=int((time.monotonic() - started) * 1000),
            )
