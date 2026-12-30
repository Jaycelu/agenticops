import sysconfig
from pathlib import Path

from .base import BaseMCP, MCPResult

# Bridge coexistence: legacy backend/mcp/{base,elk_mcp,netbox_mcp}.py shares the
# top-level `mcp` name with the official PyPI `mcp` SDK during Phase 1 Strangler
# migration. Extending __path__ lets `from mcp.server.*` and `from mcp.client.*`
# resolve to the installed SDK without renaming legacy modules before Phase 2.
for _key in ("purelib", "platlib"):
    _base = sysconfig.get_paths().get(_key)
    if _base:
        _sdk_dir = Path(_base) / "mcp"
        if _sdk_dir.is_dir() and str(_sdk_dir) not in __path__:
            __path__.append(str(_sdk_dir))

__all__ = ["BaseMCP", "MCPResult"]