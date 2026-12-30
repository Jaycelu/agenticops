from __future__ import annotations

import time
from collections import deque
from typing import Any

from config.settings import settings
from mcphub.contracts import DeepLinkBuilder, MCPServerDescriptor, MCPToolResult

# Mapping to mpeirone/zabbix-mcp-server (3 unified tools, avoids ~100k token bloat of initMAX's 232 tools).
_MPEIRONE_3TOOL_MAP = {
    "zabbix_problem_get": "zabbix_alerts",
    "zabbix_trigger_get": "zabbix_query",
    "zabbix_item_history": "zabbix_history",
}


class ZabbixMCPClient:
    """Zabbix 7.0 LTS MCP adapter supporting mpeirone (3-tool), mhajder (RO+ratelimit), and generic profiles."""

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
        profile: str | None = None,
        read_only: bool | None = None,
        rpm_limit: int | None = None,
        timeout_seconds: float = 12.0,
    ) -> None:
        self.mcp_url = (mcp_url if mcp_url is not None else settings.zabbix_mcp_url).strip().rstrip("/")
        self.zabbix_url = (zabbix_url if zabbix_url is not None else settings.zabbix_url).strip().rstrip("/")
        self.api_token = api_token if api_token is not None else settings.zabbix_api_token
        self.profile = (profile if profile is not None else settings.zabbix_mcp_profile).strip().lower()
        self.read_only = bool(settings.zabbix_mcp_read_only if read_only is None else read_only)
        self.rpm_limit = max(1, int(rpm_limit if rpm_limit is not None else settings.zabbix_mcp_rpm_limit))
        self.timeout_seconds = timeout_seconds
        self._call_timestamps: deque[float] = deque()

    def _effective_allowed_tools(self) -> list[str]:
        if self.read_only or settings.automation_observe_only:
            return list(self.read_only_tools)
        return list(self.allowed_tools)

    def _check_rate_limit(self) -> bool:
        now = time.monotonic()
        window_start = now - 60.0
        while self._call_timestamps and self._call_timestamps[0] < window_start:
            self._call_timestamps.popleft()
        if len(self._call_timestamps) >= self.rpm_limit:
            return False
        self._call_timestamps.append(now)
        return True

    def resolve_remote_tool(self, tool_name: str) -> str:
        if self.profile == "mpeirone_3tool":
            return _MPEIRONE_3TOOL_MAP.get(tool_name, tool_name)
        return tool_name

    def descriptor(self) -> MCPServerDescriptor:
        eff_tools = self._effective_allowed_tools()
        return MCPServerDescriptor(
            server_id=self.server_id,
            name=f"Zabbix {settings.zabbix_version_hint} MCP ({self.profile})",
            mode="read_only" if (self.read_only or settings.automation_observe_only) else "guarded_write",
            protocol="mcp_streamable_http",
            health_status="healthy" if self.mcp_url else "unconfigured",
            detected_mode=self.profile if self.mcp_url else "unconfigured",
            timeout_seconds=self.timeout_seconds,
            allowed_tools=eff_tools,
            deep_link_template=f"{self.zabbix_url}/zabbix.php?action=problem.view" if self.zabbix_url else None,
            details={
                "version_hint": settings.zabbix_version_hint,
                "profile": self.profile,
                "read_only_enforced": self.read_only,
                "rpm_limit": self.rpm_limit,
                "avoid_bloat_note": "Prefer mpeirone (3 tools) or mhajder (RO+ratelimit) over initMAX (~232 tools / ~100k tokens).",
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
                summary=f"工具 {tool_name} 不在 Zabbix 白名单内",
                error_hint="tool_not_allowlisted",
            )
        if tool_name in self.guarded_write_tools and (self.read_only or settings.automation_observe_only):
            return MCPToolResult(
                status="blocked",
                server_id=self.server_id,
                tool_name=tool_name,
                summary="只读/OBSERVE_ONLY 模式下阻止 Zabbix 写操作",
                error_hint="zabbix_read_only_enforced",
            )
        if not self._check_rate_limit():
            return MCPToolResult(
                status="blocked",
                server_id=self.server_id,
                tool_name=tool_name,
                summary=f"Zabbix MCP 触发速率限制 ({self.rpm_limit}/min)",
                error_hint="rate_limit_exceeded",
                retryable=True,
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
                summary=f"Zabbix {settings.zabbix_version_hint} MCP 未配置（profile={self.profile}）",
                deep_link=deep_link,
                error_hint="configure ZABBIX_MCP_URL",
            )
        remote_name = self.resolve_remote_tool(tool_name)
        try:
            from mcp.client.session import ClientSession
            from mcp.client.streamable_http import create_mcp_http_client, streamable_http_client

            headers = {"Authorization": f"Bearer {self.api_token}"} if self.api_token else None
            async with create_mcp_http_client(headers=headers) as http_client:
                async with streamable_http_client(self.mcp_url, http_client=http_client) as (read, write, _):
                    async with ClientSession(read, write) as session:
                        await session.initialize()
                        result = await session.call_tool(remote_name, arguments)
            content = [getattr(item, "text", str(item)) for item in getattr(result, "content", [])]
            return MCPToolResult(
                status="ok",
                server_id=self.server_id,
                tool_name=tool_name,
                summary=f"Zabbix MCP {remote_name} 返回 {len(content)} 段结果",
                data={"content": content[:20], "profile": self.profile, "remote_tool": remote_name},
                deep_link=deep_link,
                latency_ms=int((time.monotonic() - started) * 1000),
            )
        except Exception as exc:
            return MCPToolResult(
                status="error",
                server_id=self.server_id,
                tool_name=tool_name,
                summary=f"Zabbix MCP {remote_name} 调用失败",
                deep_link=deep_link,
                error_hint=str(exc)[:300],
                retryable=True,
                latency_ms=int((time.monotonic() - started) * 1000),
            )
