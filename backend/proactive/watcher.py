from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Literal

from pydantic import BaseModel, Field


class EarlyWarning(BaseModel):
    rule_id: Literal[
        "crc_error_slope",
        "optical_rx_decay",
        "bgp_flap_frequency",
        "netbox_intent_drift",
    ]
    dedup_key: str
    severity: Literal["warning", "minor", "major"]
    signal_family: str
    device_name: str
    site_id: str = "default"
    target: str
    title: str
    summary: str
    evidence: dict[str, Any] = Field(default_factory=dict)
    recommended_skill: str
    detected_at: str


def sample_telemetry_snapshot() -> dict[str, Any]:
    """Realistic telemetry snapshot for preview/simulation of all 4 proactive rules."""
    return {
        "interfaces": [
            {
                "device_name": "core-sw-sh-01",
                "site_id": "sh-dc1",
                "interface": "100GE1/0/1",
                "crc_delta_15m": 420,
                "baseline_p95_15m": 60,
                "link_down": False,
                "rx_power_series_dbm": [-7.4, -8.5, -9.8],
                "rx_alarm_threshold_dbm": -11.5,
            },
            {
                "device_name": "agg-sw-bj-02",
                "site_id": "bj-dc1",
                "interface": "TenGigE0/0/12",
                "crc_delta_15m": 10,
                "baseline_p95_15m": 20,
                "link_down": False,
                "rx_power_series_dbm": [-5.2, -5.1, -5.2],
                "rx_alarm_threshold_dbm": -11.5,
            },
        ],
        "bgp_events": [
            {
                "device_name": "edge-gw-sh-01",
                "site_id": "sh-dc1",
                "peer_ip": "10.255.1.2",
                "state_changes_1h": 5,
                "currently_down": False,
            },
        ],
        "intent_checks": [
            {
                "device_name": "edge-gw-sh-01",
                "site_id": "sh-dc1",
                "target": "Eth-Trunk10",
                "field": "admin_status",
                "netbox_expected": "up",
                "observed_actual": "down",
            },
        ],
    }


class ProactiveWatcher:
    """Evaluates 4 deterministic early-warning rules at zero LLM token cost."""

    def evaluate(
        self,
        snapshot: dict[str, Any],
        *,
        existing_dedup_keys: set[str] | None = None,
        now: datetime | None = None,
    ) -> dict[str, Any]:
        ts = now or datetime.now(timezone.utc)
        hour_bucket = ts.strftime("%Y%m%d%H")
        seen = set(existing_dedup_keys or ())
        warnings: list[EarlyWarning] = []
        suppressed = 0

        def _emit(item: EarlyWarning) -> None:
            nonlocal suppressed
            if item.dedup_key in seen:
                suppressed += 1
                return
            seen.add(item.dedup_key)
            warnings.append(item)

        # Rule 1 & 2: Interface CRC error slope + Optical Rx power decay
        for item in snapshot.get("interfaces") or []:
            device = str(item.get("device_name") or "unknown")
            site = str(item.get("site_id") or "default")
            intf = str(item.get("interface") or "unknown")
            crc_delta = float(item.get("crc_delta_15m") or 0)
            baseline = max(1.0, float(item.get("baseline_p95_15m") or 1))
            if not item.get("link_down") and crc_delta > baseline * 5.0:
                ratio = round(crc_delta / baseline, 2)
                _emit(
                    EarlyWarning(
                        rule_id="crc_error_slope",
                        dedup_key=f"crc_error_slope:{device}:{intf}:{hour_bucket}",
                        severity="major" if ratio >= 7 else "warning",
                        signal_family="interface",
                        device_name=device,
                        site_id=site,
                        target=intf,
                        title=f"{device} {intf} CRC 误码斜率异常（{ratio}x 基线）",
                        summary=f"15 分钟 CRC 增量 {int(crc_delta)}，超过 7 天基线 P95（{int(baseline)}）的 {ratio} 倍，接口尚未 Down。",
                        evidence={"crc_delta_15m": crc_delta, "baseline_p95_15m": baseline, "ratio": ratio},
                        recommended_skill="interface-crc-errors",
                        detected_at=ts.isoformat(),
                    )
                )

            series = [float(x) for x in (item.get("rx_power_series_dbm") or [])]
            threshold = float(item.get("rx_alarm_threshold_dbm") or -12.0)
            if len(series) >= 3:
                last3 = series[-3:]
                strictly_declining = last3[0] > last3[1] > last3[2]
                headroom = round(last3[-1] - threshold, 2)
                if strictly_declining and headroom <= 2.0:
                    _emit(
                        EarlyWarning(
                            rule_id="optical_rx_decay",
                            dedup_key=f"optical_rx_decay:{device}:{intf}:{hour_bucket}",
                            severity="major" if headroom <= 1.0 else "warning",
                            signal_family="optical",
                            device_name=device,
                            site_id=site,
                            target=intf,
                            title=f"{device} {intf} 光模块 Rx 功率持续衰减",
                            summary=f"连续 3 次采样下降 {last3} dBm，距阈值 {threshold} dBm 仅剩 {headroom} dB。",
                            evidence={
                                "rx_power_last3_dbm": last3,
                                "alarm_threshold_dbm": threshold,
                                "headroom_db": headroom,
                            },
                            recommended_skill="interface-crc-errors",
                            detected_at=ts.isoformat(),
                        )
                    )

        # Rule 3: BGP flap frequency before hard outage
        for item in snapshot.get("bgp_events") or []:
            device = str(item.get("device_name") or "unknown")
            site = str(item.get("site_id") or "default")
            peer = str(item.get("peer_ip") or "unknown")
            changes = int(item.get("state_changes_1h") or 0)
            if changes >= 3 and not item.get("currently_down"):
                _emit(
                    EarlyWarning(
                        rule_id="bgp_flap_frequency",
                        dedup_key=f"bgp_flap_frequency:{device}:{peer}:{hour_bucket}",
                        severity="major" if changes >= 5 else "warning",
                        signal_family="bgp",
                        device_name=device,
                        site_id=site,
                        target=peer,
                        title=f"{device} BGP 邻居 {peer} 1 小时内抖动 {changes} 次",
                        summary=f"邻居尚未持续中断，但 1 小时内状态切换 {changes} 次（阈值 ≥ 3），建议提前排障。",
                        evidence={"peer_ip": peer, "state_changes_1h": changes},
                        recommended_skill="bgp-flap-triage",
                        detected_at=ts.isoformat(),
                    )
                )

        # Rule 4: Observed config/topology drift against NetBox intent
        for item in snapshot.get("intent_checks") or []:
            expected = item.get("netbox_expected")
            actual = item.get("observed_actual")
            if expected is not None and actual is not None and str(expected) != str(actual):
                device = str(item.get("device_name") or "unknown")
                site = str(item.get("site_id") or "default")
                target = str(item.get("target") or "unknown")
                field = str(item.get("field") or "state")
                _emit(
                    EarlyWarning(
                        rule_id="netbox_intent_drift",
                        dedup_key=f"netbox_intent_drift:{device}:{target}:{field}:{hour_bucket}",
                        severity="minor",
                        signal_family="link" if field == "admin_status" else "topology",
                        device_name=device,
                        site_id=site,
                        target=target,
                        title=f"{device} {target} 与 NetBox 声明漂移 ({field})",
                        summary=f"NetBox 期望 {field}={expected}，实测为 {actual}。",
                        evidence={"field": field, "expected": expected, "actual": actual},
                        recommended_skill="link-down-impact-analysis",
                        detected_at=ts.isoformat(),
                    )
                )

        return {
            "kind": "early_warning",
            "evaluated_at": ts.isoformat(),
            "rules_checked": [
                "crc_error_slope",
                "optical_rx_decay",
                "bgp_flap_frequency",
                "netbox_intent_drift",
            ],
            "warnings_count": len(warnings),
            "suppressed_duplicates": suppressed,
            "warnings": [w.model_dump() for w in warnings],
        }


proactive_watcher = ProactiveWatcher()
