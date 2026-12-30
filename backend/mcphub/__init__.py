"""Unified MCP gateway contracts and adapters for AgenticOps v2."""

from .contracts import (
    DeepLinkBuilder,
    ElasticMode,
    MCPServerDescriptor,
    MCPToolResult,
)
from .elastic_router import ElasticMCPRouter, validate_readonly_esql
from .hub import MCPHub, mcp_hub
from .netbox_client import NetBoxMCPClient
from .probe_mcp_server import build_probe_mcp_server, parse_probe_output
from .zabbix_client import ZabbixMCPClient

__all__ = [
    "DeepLinkBuilder",
    "ElasticMCPRouter",
    "ElasticMode",
    "MCPHub",
    "MCPServerDescriptor",
    "MCPToolResult",
    "NetBoxMCPClient",
    "ZabbixMCPClient",
    "build_probe_mcp_server",
    "mcp_hub",
    "parse_probe_output",
    "validate_readonly_esql",
]
