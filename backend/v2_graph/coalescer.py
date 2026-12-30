from __future__ import annotations

import ipaddress
import time
from dataclasses import dataclass, field
from typing import Any

from config.settings import settings


def _normalize_group_target(site_id: str, target: str, device_name: str) -> str:
    raw = (target or device_name or "unknown").strip()
    try:
        ip = ipaddress.ip_address(raw.split("/")[0])
        if ip.version == 4:
            net = ipaddress.ip_network(f"{ip}/24", strict=False)
            return f"{site_id}:{net}"
    except ValueError:
        pass
    return f"{site_id}:{raw.lower()}"


@dataclass
class CoalescedBucket:
    bucket_key: str
    site_id: str
    group_target: str
    window_start_ts: float
    count: int = 0
    severities: set[str] = field(default_factory=set)
    sample_titles: list[str] = field(default_factory=list)
    devices: set[str] = field(default_factory=set)
    signal_family: str = "generic"


class AlarmCoalescer:
    """Deterministic 30-second sliding-window coalescer preventing alarm-storm LLM fan-out."""

    def __init__(self, window_seconds: int | None = None) -> None:
        self.window_seconds = max(5, int(window_seconds if window_seconds is not None else settings.v2_coalesce_window_seconds))

    def coalesce(self, events: list[dict[str, Any]], *, now_ts: float | None = None) -> dict[str, Any]:
        ts_now = float(now_ts if now_ts is not None else time.time())
        buckets: dict[str, CoalescedBucket] = {}

        for ev in events:
            site = str(ev.get("site_id") or "default").strip() or "default"
            device = str(ev.get("device_name") or ev.get("host") or "unknown").strip()
            target = str(ev.get("target") or ev.get("peer_ip") or ev.get("ip") or device).strip()
            sig_family = str(ev.get("signal_family") or "generic").strip().lower()
            raw_ts = float(ev.get("timestamp") if ev.get("timestamp") is not None else ts_now)
            window_slot = int(raw_ts // self.window_seconds)
            group_target = _normalize_group_target(site, target, device)
            # Group same site + /24 subnet or peer target inside a 30s window.
            bucket_key = f"{group_target}:{sig_family}:{window_slot}"
            b = buckets.get(bucket_key)
            if b is None:
                b = CoalescedBucket(
                    bucket_key=bucket_key,
                    site_id=site,
                    group_target=group_target,
                    window_start_ts=window_slot * self.window_seconds,
                    signal_family=sig_family,
                )
                buckets[bucket_key] = b
            b.count += 1
            b.severities.add(str(ev.get("severity") or "warning").lower())
            b.devices.add(device)
            title = str(ev.get("title") or "").strip()
            if title and len(b.sample_titles) < 3 and title not in b.sample_titles:
                b.sample_titles.append(title)

        total_raw = len(events)
        merged_count = len(buckets)
        noise_reduction_pct = round(((total_raw - merged_count) / total_raw * 100.0), 1) if total_raw else 0.0
        severity_rank = {"critical": 4, "major": 3, "minor": 2, "warning": 1, "info": 0}

        incidents = []
        for b in buckets.values():
            highest = max(b.severities, key=lambda s: severity_rank.get(s, 0)) if b.severities else "warning"
            rep_device = sorted(b.devices)[0] if b.devices else "unknown"
            incidents.append(
                {
                    "bucket_key": b.bucket_key,
                    "site_id": b.site_id,
                    "group_target": b.group_target,
                    "signal_family": b.signal_family,
                    "representative_device": rep_device,
                    "affected_devices": sorted(b.devices),
                    "highest_severity": highest,
                    "coalesced_count": b.count,
                    "sample_titles": b.sample_titles,
                    "window_seconds": self.window_seconds,
                }
            )
        return {
            "raw_event_count": total_raw,
            "coalesced_incident_count": merged_count,
            "suppressed_events": max(0, total_raw - merged_count),
            "noise_reduction_pct": noise_reduction_pct,
            "window_seconds": self.window_seconds,
            "incidents": incidents,
        }


alarm_coalescer = AlarmCoalescer()
