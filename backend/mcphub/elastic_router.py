from __future__ import annotations

import re
import time
from typing import Any

import httpx

from config.settings import settings
from mcphub.contracts import DeepLinkBuilder, ElasticMode, MCPServerDescriptor, MCPToolResult

_ESQL_FORBIDDEN_RE = re.compile(
    r"\b(?:DROP|DELETE|UPDATE|INSERT|CREATE|ALTER|PUT|POST|EVAL\s+SCRIPT|DISSECT_SCRIPT)\b",
    re.IGNORECASE,
)
_ESQL_LIMIT_RE = re.compile(r"\|\s*LIMIT\s+(\d+)", re.IGNORECASE)
_ESQL_PIPE_ALLOWED = re.compile(r"^\s*FROM\s+[A-Za-z0-9._*,\-\s]+(?:\|[\s\S]*)?$", re.IGNORECASE)
_SAFE_INDEX_RE = re.compile(r"^[A-Za-z0-9._*\-]+$")
_MAX_ROWS = 200


def parse_major_minor(version: str | None) -> tuple[int, int] | None:
    if not version:
        return None
    match = re.search(r"(\d+)\.(\d+)", version.strip())
    if not match:
        return None
    return int(match.group(1)), int(match.group(2))


def validate_readonly_esql(query: str, max_rows: int = _MAX_ROWS) -> str:
    """Validate and bound an ES|QL query so compat mode stays strictly read-only."""
    cleaned = (query or "").strip()
    if not cleaned:
        raise ValueError("esql_query_required")
    if ";" in cleaned or "\x00" in cleaned:
        raise ValueError("esql_forbidden_character")
    if not _ESQL_PIPE_ALLOWED.match(cleaned):
        raise ValueError("esql_must_start_with_from")
    if _ESQL_FORBIDDEN_RE.search(cleaned):
        raise ValueError("esql_write_or_unsafe_keyword_blocked")
    if "@timestamp" not in cleaned:
        raise ValueError("esql_time_window_required")
    limit_match = _ESQL_LIMIT_RE.search(cleaned)
    if limit_match:
        requested = int(limit_match.group(1))
        if requested <= 0 or requested > max_rows:
            cleaned = _ESQL_LIMIT_RE.sub(f"| LIMIT {max_rows}", cleaned)
    else:
        cleaned = f"{cleaned} | LIMIT {max_rows}"
    return cleaned


def build_7x_dsl_query(
    *,
    index: str,
    query_text: str,
    minutes: int = 60,
    size: int = 50,
    agg_field: str | None = None,
) -> tuple[str, dict[str, Any]]:
    if not _SAFE_INDEX_RE.fullmatch(index.strip()):
        raise ValueError("invalid_index_pattern")
    safe_minutes = max(1, min(int(minutes), 24 * 7 * 60))
    safe_size = max(1, min(int(size), _MAX_ROWS))
    filters: list[dict[str, Any]] = [
        {"range": {"@timestamp": {"gte": f"now-{safe_minutes}m", "lte": "now"}}}
    ]
    if query_text.strip() and query_text.strip() != "*":
        filters.append({"query_string": {"query": query_text.strip()[:512], "default_operator": "AND"}})
    body: dict[str, Any] = {
        "size": 0 if agg_field else safe_size,
        "sort": [{"@timestamp": {"order": "desc"}}],
        "query": {"bool": {"filter": filters}},
    }
    if agg_field:
        if not re.fullmatch(r"[A-Za-z0-9_.@\-]{1,128}", agg_field):
            raise ValueError("invalid_agg_field")
        body["aggs"] = {
            "timeline": {
                "date_histogram": {
                    "field": "@timestamp",
                    "fixed_interval": "5m" if safe_minutes <= 180 else "1h",
                }
            },
            "top_values": {
                "terms": {
                    "field": agg_field,
                    "size": 20,
                }
            },
        }
    return index.strip(), body


class ElasticMCPRouter:
    """Dual-mode Elastic MCP adapter supporting 9.2/9.3+ native Agent Builder MCP and ELK 7.x/8.x compat."""

    server_id = "elastic"
    allowed_tools = [
        "elk_search_logs",
        "elk_aggregate_logs",
        "elk_execute_esql",
        "elk_build_deep_link",
    ]

    def __init__(
        self,
        *,
        mode: str | None = None,
        kibana_url: str | None = None,
        elk_url: str | None = None,
        api_key: str | None = None,
        username: str | None = None,
        password: str | None = None,
        version_hint: str | None = None,
        timeout_seconds: float = 15.0,
    ) -> None:
        self.configured_mode = (mode if mode is not None else settings.elk_mcp_mode).strip().lower()
        self.kibana_url = (kibana_url if kibana_url is not None else settings.elk_kibana_url).strip().rstrip("/")
        self.elk_url = (elk_url if elk_url is not None else settings.elk_url).strip().rstrip("/")
        self.api_key = api_key if api_key is not None else settings.elk_api_key
        self.username = username if username is not None else settings.elk_username
        self.password = password if password is not None else settings.elk_password
        self.version_hint = version_hint if version_hint is not None else settings.elk_version_hint
        self.timeout_seconds = timeout_seconds

    def detect_mode(self) -> ElasticMode:
        """Select native Agent Builder MCP vs read-only compat mode deterministically."""
        if self.configured_mode == ElasticMode.NATIVE_AGENT_BUILDER.value:
            return ElasticMode.NATIVE_AGENT_BUILDER if self.kibana_url else ElasticMode.UNCONFIGURED
        if self.configured_mode == ElasticMode.COMPAT_FASTMCP.value:
            return ElasticMode.COMPAT_FASTMCP if self.elk_url else ElasticMode.UNCONFIGURED

        parsed_ver = parse_major_minor(self.version_hint)
        if parsed_ver is not None:
            if parsed_ver >= (9, 2) and self.kibana_url:
                return ElasticMode.NATIVE_AGENT_BUILDER
            if self.elk_url:
                return ElasticMode.COMPAT_FASTMCP
            return ElasticMode.UNCONFIGURED

        if self.kibana_url and self.api_key:
            return ElasticMode.NATIVE_AGENT_BUILDER
        if self.elk_url:
            return ElasticMode.COMPAT_FASTMCP
        return ElasticMode.UNCONFIGURED

    def compat_dialect(self) -> str:
        parsed = parse_major_minor(self.version_hint)
        if parsed is not None and parsed[0] <= 7:
            return "dsl_7x"
        return "esql_8x"

    def _auth_headers(self) -> dict[str, str]:
        if self.api_key:
            return {"Authorization": f"ApiKey {self.api_key}"}
        return {}

    def _basic_auth(self) -> tuple[str, str] | None:
        if self.username and self.password and not self.api_key:
            return (self.username, self.password)
        return None

    async def probe_capabilities(self) -> ElasticMode:
        """Optional live version probe for auto mode when ELK URL is reachable."""
        mode = self.detect_mode()
        if self.configured_mode != ElasticMode.AUTO.value or not self.elk_url:
            return mode
        try:
            async with httpx.AsyncClient(timeout=min(self.timeout_seconds, 5.0)) as client:
                resp = await client.get(
                    f"{self.elk_url}/",
                    headers=self._auth_headers(),
                    auth=self._basic_auth(),
                )
            if resp.status_code == 200:
                version = str((resp.json().get("version") or {}).get("number") or "")
                self.version_hint = version or self.version_hint
                return self.detect_mode()
        except Exception:
            return mode
        return mode

    def descriptor(self) -> MCPServerDescriptor:
        mode = self.detect_mode()
        if mode == ElasticMode.NATIVE_AGENT_BUILDER:
            health = "degraded" if not self.api_key else "healthy"
            endpoint = f"{self.kibana_url}/api/agent_builder/mcp"
        elif mode == ElasticMode.COMPAT_FASTMCP:
            health = "healthy"
            endpoint = f"{self.elk_url} ({self.compat_dialect()})"
        else:
            health = "unconfigured"
            endpoint = None
        return MCPServerDescriptor(
            server_id=self.server_id,
            name="Elastic / ELK Dual-Mode MCP Router",
            mode="read_only",
            protocol="mcp_streamable_http" if mode == ElasticMode.NATIVE_AGENT_BUILDER else "fastmcp_compat",
            health_status=health,
            detected_mode=mode.value,
            timeout_seconds=self.timeout_seconds,
            allowed_tools=list(self.allowed_tools),
            deep_link_template=f"{self.kibana_url}/app/discover" if self.kibana_url else None,
            details={
                "configured_mode": self.configured_mode,
                "version_hint": self.version_hint or "auto",
                "compat_dialect": self.compat_dialect(),
                "endpoint": endpoint,
            },
        )

    async def build_deep_link(
        self,
        *,
        query: str = "*",
        from_time: str = "now-1h",
        to_time: str = "now",
        index_pattern: str | None = None,
    ) -> MCPToolResult:
        link = DeepLinkBuilder.kibana_discover(
            self.kibana_url or self.elk_url,
            query=query,
            from_time=from_time,
            to_time=to_time,
            index_pattern=index_pattern,
        )
        return MCPToolResult(
            status="ok" if link else "unavailable",
            server_id=self.server_id,
            tool_name="elk_build_deep_link",
            summary="已生成 Kibana Discover 深链" if link else "未配置 Kibana/ELK 地址",
            data={"deep_link": link, "query": query, "from_time": from_time, "to_time": to_time},
            deep_link=link,
            error_hint=None if link else "set ELK_KIBANA_URL or ELK_URL",
        )

    async def execute_esql(self, query: str, *, minutes: int = 60, index_pattern: str | None = None) -> MCPToolResult:
        started = time.monotonic()
        try:
            safe_query = validate_readonly_esql(query)
        except ValueError as exc:
            return MCPToolResult(
                status="blocked",
                server_id=self.server_id,
                tool_name="elk_execute_esql",
                summary=f"ES|QL 被安全策略阻断: {exc}",
                error_hint=str(exc),
                retryable=False,
            )

        mode = self.detect_mode()
        deep_link = DeepLinkBuilder.kibana_discover(
            self.kibana_url or self.elk_url,
            query=query,
            from_time=f"now-{max(1, min(minutes, 10080))}m",
            to_time="now",
            index_pattern=index_pattern,
        )
        if mode == ElasticMode.UNCONFIGURED:
            return MCPToolResult(
                status="unavailable",
                server_id=self.server_id,
                tool_name="elk_execute_esql",
                summary="ELK/Elastic 未配置（已通过只读安全校验）",
                data={"validated_query": safe_query, "mode": mode.value},
                deep_link=deep_link,
                error_hint="configure ELK_KIBANA_URL+ELK_API_KEY (9.2+) or ELK_URL (7.x/8.x)",
            )

        if mode == ElasticMode.NATIVE_AGENT_BUILDER:
            return await self._call_native_agent_builder(
                "platform.core.execute_esql",
                {"query": safe_query},
                deep_link=deep_link,
                started=started,
                tool_name="elk_execute_esql",
            )

        if self.compat_dialect() == "dsl_7x":
            return MCPToolResult(
                status="partial",
                server_id=self.server_id,
                tool_name="elk_execute_esql",
                summary="检测到 ELK 7.x，不支持 ES|QL，请使用 elk_search_logs / elk_aggregate_logs",
                data={"mode": mode.value, "compat_dialect": "dsl_7x", "validated_query": safe_query},
                deep_link=deep_link,
                next_actions=["elk_search_logs", "elk_aggregate_logs"],
                latency_ms=int((time.monotonic() - started) * 1000),
            )

        return await self._call_compat_esql(safe_query, deep_link=deep_link, started=started)

    async def search_logs(
        self,
        *,
        index: str = "logs-*",
        query_text: str = "*",
        minutes: int = 60,
        size: int = 50,
    ) -> MCPToolResult:
        started = time.monotonic()
        try:
            idx, dsl = build_7x_dsl_query(index=index, query_text=query_text, minutes=minutes, size=size)
        except ValueError as exc:
            return MCPToolResult(
                status="blocked",
                server_id=self.server_id,
                tool_name="elk_search_logs",
                summary=f"日志检索参数被拦截: {exc}",
                error_hint=str(exc),
            )

        mode = self.detect_mode()
        deep_link = DeepLinkBuilder.kibana_discover(
            self.kibana_url or self.elk_url,
            query=query_text,
            from_time=f"now-{max(1, min(minutes, 10080))}m",
            to_time="now",
            index_pattern=idx,
        )
        if mode == ElasticMode.UNCONFIGURED:
            return MCPToolResult(
                status="unavailable",
                server_id=self.server_id,
                tool_name="elk_search_logs",
                summary="ELK/Elastic 未配置",
                data={"index": idx, "query": query_text, "mode": mode.value},
                deep_link=deep_link,
                error_hint="configure ELK_KIBANA_URL or ELK_URL",
            )
        if mode == ElasticMode.NATIVE_AGENT_BUILDER:
            esql = f'FROM {idx} | WHERE @timestamp >= NOW() - {max(1, min(minutes, 10080))} minutes | SORT @timestamp DESC | LIMIT {min(size, _MAX_ROWS)}'
            return await self._call_native_agent_builder(
                "platform.core.execute_esql",
                {"query": esql},
                deep_link=deep_link,
                started=started,
                tool_name="elk_search_logs",
            )
        return await self._call_compat_dsl(idx, dsl, deep_link=deep_link, started=started, tool_name="elk_search_logs")

    async def aggregate_logs(
        self,
        *,
        index: str = "logs-*",
        query_text: str = "*",
        agg_field: str = "host.name.keyword",
        minutes: int = 60,
    ) -> MCPToolResult:
        started = time.monotonic()
        try:
            idx, dsl = build_7x_dsl_query(
                index=index,
                query_text=query_text,
                minutes=minutes,
                size=0,
                agg_field=agg_field,
            )
        except ValueError as exc:
            return MCPToolResult(
                status="blocked",
                server_id=self.server_id,
                tool_name="elk_aggregate_logs",
                summary=f"日志聚合参数被拦截: {exc}",
                error_hint=str(exc),
            )
        mode = self.detect_mode()
        deep_link = DeepLinkBuilder.kibana_discover(
            self.kibana_url or self.elk_url,
            query=query_text,
            from_time=f"now-{max(1, min(minutes, 10080))}m",
            to_time="now",
            index_pattern=idx,
        )
        if mode == ElasticMode.UNCONFIGURED:
            return MCPToolResult(
                status="unavailable",
                server_id=self.server_id,
                tool_name="elk_aggregate_logs",
                summary="ELK/Elastic 未配置",
                data={"index": idx, "agg_field": agg_field, "mode": mode.value},
                deep_link=deep_link,
                error_hint="configure ELK_KIBANA_URL or ELK_URL",
            )
        return await self._call_compat_dsl(idx, dsl, deep_link=deep_link, started=started, tool_name="elk_aggregate_logs")

    async def search_anchored_window(
        self,
        *,
        device_ip: str = "",
        hostname: str = "",
        keywords: list[str] | None = None,
        index: str = "logs-*",
        minutes: int = 15,
        size: int = 50,
    ) -> MCPToolResult:
        """ELK 7.x-first anchored log search using NetBox-resolved IP/hostname within a ±window."""
        parts: list[str] = []
        id_clauses: list[str] = []
        if device_ip.strip():
            safe_ip = re.sub(r"[^0-9A-Fa-f:.]", "", device_ip.strip())
            if safe_ip:
                id_clauses.append(f'(host.ip:"{safe_ip}" OR source.address:"{safe_ip}")')
        if hostname.strip():
            safe_host = re.sub(r"[^A-Za-z0-9._\-]", "", hostname.strip())
            if safe_host:
                id_clauses.append(f'host.name:"{safe_host}"')
        if id_clauses:
            parts.append("(" + " OR ".join(id_clauses) + ")")
        if keywords:
            safe_kws = [re.sub(r"[^A-Za-z0-9_%\-]", "", k) for k in keywords if k and k.strip()]
            safe_kws = [k for k in safe_kws if k][:6]
            if safe_kws:
                parts.append("(" + " OR ".join(safe_kws) + ")")
        query_text = " AND ".join(parts) if parts else "*"
        return await self.search_logs(
            index=index,
            query_text=query_text,
            minutes=max(1, min(int(minutes), 1440)),
            size=max(1, min(int(size), _MAX_ROWS)),
        )

    async def _call_native_agent_builder(
        self,
        remote_tool: str,
        arguments: dict[str, Any],
        *,
        deep_link: str | None,
        started: float,
        tool_name: str,
    ) -> MCPToolResult:
        try:
            from mcp.client.session import ClientSession
            from mcp.client.streamable_http import create_mcp_http_client, streamable_http_client

            url = f"{self.kibana_url}/api/agent_builder/mcp"
            async with create_mcp_http_client(headers=self._auth_headers() or None) as http_client:
                async with streamable_http_client(url, http_client=http_client) as (read, write, _):
                    async with ClientSession(read, write) as session:
                        await session.initialize()
                        result = await session.call_tool(remote_tool, arguments)
            content = [getattr(item, "text", str(item)) for item in getattr(result, "content", [])]
            return MCPToolResult(
                status="ok",
                server_id=self.server_id,
                tool_name=tool_name,
                summary=f"Elastic 9.2+ 原生 MCP 调用成功 ({remote_tool})",
                data={"mode": ElasticMode.NATIVE_AGENT_BUILDER.value, "content": content[:20]},
                deep_link=deep_link,
                latency_ms=int((time.monotonic() - started) * 1000),
            )
        except Exception as exc:
            return MCPToolResult(
                status="error",
                server_id=self.server_id,
                tool_name=tool_name,
                summary="Elastic 9.2+ 原生 MCP 调用失败",
                error_hint=str(exc)[:300],
                deep_link=deep_link,
                retryable=True,
                latency_ms=int((time.monotonic() - started) * 1000),
            )

    async def _call_compat_esql(
        self,
        safe_query: str,
        *,
        deep_link: str | None,
        started: float,
    ) -> MCPToolResult:
        try:
            async with httpx.AsyncClient(timeout=self.timeout_seconds) as client:
                resp = await client.post(
                    f"{self.elk_url}/_query",
                    headers=self._auth_headers(),
                    auth=self._basic_auth(),
                    json={"query": safe_query},
                )
            resp.raise_for_status()
            payload = resp.json()
            rows = payload.get("values") or []
            return MCPToolResult(
                status="ok" if rows else "empty",
                server_id=self.server_id,
                tool_name="elk_execute_esql",
                summary=f"ELK 8.x 兼容 ES|QL 返回 {len(rows)} 行",
                data={
                    "mode": ElasticMode.COMPAT_FASTMCP.value,
                    "compat_dialect": "esql_8x",
                    "columns": payload.get("columns") or [],
                    "values": rows[:_MAX_ROWS],
                },
                deep_link=deep_link,
                latency_ms=int((time.monotonic() - started) * 1000),
            )
        except Exception as exc:
            return MCPToolResult(
                status="error",
                server_id=self.server_id,
                tool_name="elk_execute_esql",
                summary="ELK 8.x ES|QL 查询失败",
                error_hint=str(exc)[:300],
                deep_link=deep_link,
                retryable=True,
                latency_ms=int((time.monotonic() - started) * 1000),
            )

    async def _call_compat_dsl(
        self,
        index: str,
        dsl: dict[str, Any],
        *,
        deep_link: str | None,
        started: float,
        tool_name: str,
    ) -> MCPToolResult:
        try:
            async with httpx.AsyncClient(timeout=self.timeout_seconds) as client:
                resp = await client.post(
                    f"{self.elk_url}/{index}/_search",
                    headers=self._auth_headers(),
                    auth=self._basic_auth(),
                    json=dsl,
                )
            resp.raise_for_status()
            payload = resp.json()
            hits = (payload.get("hits") or {}).get("hits") or []
            return MCPToolResult(
                status="ok" if hits or payload.get("aggregations") else "empty",
                server_id=self.server_id,
                tool_name=tool_name,
                summary=f"ELK 兼容 DSL 返回 {len(hits)} 条命中",
                data={
                    "mode": ElasticMode.COMPAT_FASTMCP.value,
                    "compat_dialect": self.compat_dialect(),
                    "total": (payload.get("hits") or {}).get("total"),
                    "hits": [item.get("_source") or {} for item in hits[:_MAX_ROWS]],
                    "aggregations": payload.get("aggregations") or {},
                },
                deep_link=deep_link,
                latency_ms=int((time.monotonic() - started) * 1000),
            )
        except Exception as exc:
            return MCPToolResult(
                status="error",
                server_id=self.server_id,
                tool_name=tool_name,
                summary="ELK 兼容 DSL 查询失败",
                error_hint=str(exc)[:300],
                deep_link=deep_link,
                retryable=True,
                latency_ms=int((time.monotonic() - started) * 1000),
            )
