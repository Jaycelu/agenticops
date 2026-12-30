from __future__ import annotations

from enum import StrEnum
from typing import Any, Literal
from urllib.parse import quote, urlencode, urlparse

from pydantic import BaseModel, Field


class ElasticMode(StrEnum):
    AUTO = "auto"
    NATIVE_AGENT_BUILDER = "native_agent_builder"
    COMPAT_FASTMCP = "compat_fastmcp"
    UNCONFIGURED = "unconfigured"


class MCPToolResult(BaseModel):
    """Canonical observation envelope returned by every MCP adapter."""

    status: Literal["ok", "partial", "empty", "unavailable", "blocked", "error"]
    server_id: str
    tool_name: str
    summary: str
    data: dict[str, Any] = Field(default_factory=dict)
    deep_link: str | None = None
    artifacts: list[dict[str, Any]] = Field(default_factory=list)
    next_actions: list[str] = Field(default_factory=list)
    error_hint: str | None = None
    retryable: bool = False
    latency_ms: int = 0


class MCPServerDescriptor(BaseModel):
    server_id: str
    name: str
    mode: Literal["read_only", "guarded_write"] = "read_only"
    protocol: str = "mcp"
    health_status: Literal["healthy", "degraded", "unconfigured", "unavailable"] = "unconfigured"
    detected_mode: str | None = None
    timeout_seconds: float = 15.0
    allowed_tools: list[str] = Field(default_factory=list)
    deep_link_template: str | None = None
    details: dict[str, Any] = Field(default_factory=dict)


def _safe_base_url(raw: str) -> str | None:
    cleaned = (raw or "").strip().rstrip("/")
    if not cleaned:
        return None
    parsed = urlparse(cleaned)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        return None
    return cleaned


class DeepLinkBuilder:
    """Build deep links back to source platforms so we never clone their UIs."""

    @staticmethod
    def netbox_device(base_url: str, device_id: int | str) -> str | None:
        base = _safe_base_url(base_url)
        if not base or not str(device_id).strip():
            return None
        return f"{base}/dcim/devices/{quote(str(device_id), safe='')}/"

    @staticmethod
    def netbox_changelogs(base_url: str, query: str = "") -> str | None:
        base = _safe_base_url(base_url)
        if not base:
            return None
        if query.strip():
            return f"{base}/core/object-changes/?{urlencode({'q': query.strip()})}"
        return f"{base}/core/object-changes/"

    @staticmethod
    def zabbix_problem(base_url: str, event_id: str | None = None, host_name: str | None = None) -> str | None:
        base = _safe_base_url(base_url)
        if not base:
            return None
        if event_id:
            return f"{base}/tr_events.php?{urlencode({'eventid': event_id})}"
        if host_name:
            return f"{base}/zabbix.php?{urlencode({'action': 'problem.view', 'host': host_name})}"
        return f"{base}/zabbix.php?action=problem.view"

    @staticmethod
    def kibana_discover(
        kibana_url: str,
        *,
        query: str = "*",
        from_time: str = "now-1h",
        to_time: str = "now",
        index_pattern: str | None = None,
    ) -> str | None:
        base = _safe_base_url(kibana_url)
        if not base:
            return None
        safe_from = quote(from_time, safe="-+:.")
        safe_to = quote(to_time, safe="-+:.")
        safe_query = quote(query or "*", safe="")
        index_part = f"index:'{quote(index_pattern, safe='-*_.')}'," if index_pattern else ""
        return (
            f"{base}/app/discover#/"
            f"?_g=(time:(from:'{safe_from}',to:'{safe_to}'))"
            f"&_a=({index_part}query:(language:kuery,query:'{safe_query}'))"
        )
