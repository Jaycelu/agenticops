from __future__ import annotations

import asyncio
import time
from collections import deque
from typing import Any

from mcphub.contracts import MCPServerDescriptor, MCPToolResult
from mcphub.elastic_router import ElasticMCPRouter
from mcphub.netbox_client import NetBoxMCPClient
from mcphub.probe_mcp_server import PROBE_ALLOWED_TOOLS, probe_server_descriptor, run_probe_tool
from mcphub.zabbix_client import ZabbixMCPClient
from probes.redaction import redact_output


class MCPHub:
    """Central MCP registry enforcing allowlist intersection, timeout, redaction, and audit records."""

    def __init__(
        self,
        *,
        netbox: NetBoxMCPClient | None = None,
        zabbix: ZabbixMCPClient | None = None,
        elastic: ElasticMCPRouter | None = None,
    ) -> None:
        self.netbox = netbox or NetBoxMCPClient()
        self.zabbix = zabbix or ZabbixMCPClient()
        self.elastic = elastic or ElasticMCPRouter()
        self._audit_log: deque[dict[str, Any]] = deque(maxlen=200)

    def descriptors(self) -> list[MCPServerDescriptor]:
        return [
            self.elastic.descriptor(),
            self.netbox.descriptor(),
            self.zabbix.descriptor(),
            probe_server_descriptor(),
        ]

    def all_allowed_tools(self) -> set[str]:
        allowed: set[str] = set()
        for desc in self.descriptors():
            allowed.update(desc.allowed_tools)
        return allowed

    async def invoke(
        self,
        tool_name: str,
        arguments: dict[str, Any] | None = None,
        *,
        allowed_tools: set[str] | None = None,
        correlation_id: str = "",
        timeout_seconds: float = 15.0,
    ) -> MCPToolResult:
        started = time.monotonic()
        args = dict(arguments or {})
        effective_allow = self.all_allowed_tools() if allowed_tools is None else (self.all_allowed_tools() & allowed_tools)
        if tool_name not in effective_allow:
            blocked = MCPToolResult(
                status="blocked",
                server_id="mcphub",
                tool_name=tool_name,
                summary=f"工具 {tool_name} 不在 Skill ∩ Policy 白名单内",
                error_hint="tool_blocked_by_allowlist",
            )
            self._record_audit(correlation_id, blocked)
            return blocked

        try:
            result = await asyncio.wait_for(self._dispatch(tool_name, args), timeout=timeout_seconds)
        except asyncio.TimeoutError:
            result = MCPToolResult(
                status="error",
                server_id="mcphub",
                tool_name=tool_name,
                summary=f"MCP 工具调用超时 ({timeout_seconds}s)",
                error_hint="timeout",
                retryable=True,
                latency_ms=int((time.monotonic() - started) * 1000),
            )
        # Always redact text summary and excerpt fields before returning to LLM/UI.
        redacted_summary, _, _ = redact_output(result.summary, max_bytes=1024)
        result = result.model_copy(
            update={
                "summary": redacted_summary,
                "latency_ms": result.latency_ms or int((time.monotonic() - started) * 1000),
            }
        )
        self._record_audit(correlation_id, result)
        return result

    async def _dispatch(self, tool_name: str, args: dict[str, Any]) -> MCPToolResult:
        if tool_name == "elk_execute_esql":
            return await self.elastic.execute_esql(
                str(args.get("query") or ""),
                minutes=int(args.get("minutes") or 60),
                index_pattern=args.get("index_pattern"),
            )
        if tool_name == "elk_search_logs":
            return await self.elastic.search_logs(
                index=str(args.get("index") or "logs-*"),
                query_text=str(args.get("query_text") or "*"),
                minutes=int(args.get("minutes") or 60),
                size=int(args.get("size") or 50),
            )
        if tool_name == "elk_aggregate_logs":
            return await self.elastic.aggregate_logs(
                index=str(args.get("index") or "logs-*"),
                query_text=str(args.get("query_text") or "*"),
                agg_field=str(args.get("agg_field") or "host.name.keyword"),
                minutes=int(args.get("minutes") or 60),
            )
        if tool_name == "elk_build_deep_link":
            return await self.elastic.build_deep_link(
                query=str(args.get("query") or "*"),
                from_time=str(args.get("from_time") or "now-1h"),
                to_time=str(args.get("to_time") or "now"),
                index_pattern=args.get("index_pattern"),
            )
        if tool_name in self.netbox.allowed_tools:
            return await self.netbox.call_tool(tool_name, args)
        if tool_name in self.zabbix.allowed_tools:
            return await self.zabbix.call_tool(tool_name, args)
        if tool_name in PROBE_ALLOWED_TOOLS:
            return await run_probe_tool(
                tool_name,
                credential_id=int(args["credential_id"]),
                netbox_device_id=int(args["netbox_device_id"]),
                parameters=args.get("parameters") or {},
            )
        return MCPToolResult(
            status="blocked",
            server_id="mcphub",
            tool_name=tool_name,
            summary=f"未注册的 MCP 工具: {tool_name}",
            error_hint="unknown_tool",
        )

    def _record_audit(self, correlation_id: str, result: MCPToolResult) -> None:
        self._audit_log.append(
            {
                "correlation_id": correlation_id,
                "server_id": result.server_id,
                "tool_name": result.tool_name,
                "status": result.status,
                "latency_ms": result.latency_ms,
                "summary": result.summary[:200],
            }
        )

    def recent_audit(self, limit: int = 30) -> list[dict[str, Any]]:
        return list(self._audit_log)[-max(1, min(limit, 200)) :]


mcp_hub = MCPHub()
