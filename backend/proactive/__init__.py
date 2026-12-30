"""Deterministic zero-LLM proactive early-warning watcher."""

from .watcher import (
    EarlyWarning,
    ProactiveWatcher,
    proactive_watcher,
    sample_telemetry_snapshot,
)

__all__ = [
    "EarlyWarning",
    "ProactiveWatcher",
    "proactive_watcher",
    "sample_telemetry_snapshot",
]
