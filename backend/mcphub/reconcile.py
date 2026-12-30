from __future__ import annotations

import ipaddress
import re
from typing import Any

from config.settings import settings

_DOMAIN_SUFFIX_RE = re.compile(r"\.(?:corp|local|internal|lan|intra|net)(?:\.[a-z0-9\-]+)*$", re.IGNORECASE)


def normalize_entity_name(raw: str | None) -> str:
    """Canonical key for NetBox/Zabbix/ELK hostname matching."""
    text = (raw or "").strip().lower()
    if not text:
        return ""
    text = _DOMAIN_SUFFIX_RE.sub("", text)
    text = re.sub(r"-(?:mgmt|oob|lo0)$", "", text)
    text = re.sub(r"\s+", "-", text)
    return text


def normalize_ip(raw: str | None) -> str:
    text = (raw or "").strip().split("/")[0]
    if not text:
        return ""
    try:
        return str(ipaddress.ip_address(text))
    except ValueError:
        return ""


def sample_entity_snapshot() -> dict[str, Any]:
    """Sample NetBox 4.4.7 / Zabbix 7.0 / ELK 7.x inventory snapshot with 1 domain mismatch & 1 orphan."""
    return {
        "netbox": [
            {"name": "edge-gw-sh-01", "primary_ip": "10.10.0.1/32", "site": "sh-dc1"},
            {"name": "core-sw-sh-01", "primary_ip": "10.10.0.2/32", "site": "sh-dc1"},
            {"name": "agg-router-bj-01", "primary_ip": "10.20.0.1/32", "site": "bj-dc1"},
            {"name": "edge-fw-sh-02", "primary_ip": "10.10.0.3/32", "site": "sh-dc1"},
        ],
        "zabbix": [
            {"host": "edge-gw-sh-01", "ip": "10.10.0.1"},
            {"host": "CORE-SW-SH-01.corp.local", "ip": "10.10.0.2"},
            {"host": "agg-router-bj-01", "ip": "10.20.0.1"},
            {"host": "edge-fw-sh-02", "ip": "10.10.0.3"},
            {"host": "legacy-lab-sw-99", "ip": "10.99.0.99"},
        ],
        "elk": [
            {"host.name": "edge-gw-sh-01", "host.ip": "10.10.0.1"},
            {"host.name": "core-sw-sh-01", "source.address": "10.10.0.2"},
            {"host.name": "agg-router-bj-01", "host.ip": "10.20.0.1"},
            {"host.name": "edge-fw-sh-02", "host.ip": "10.10.0.3"},
        ],
    }


def reconcile_entities(
    snapshot: dict[str, Any],
    *,
    min_match_pct: float | None = None,
) -> dict[str, Any]:
    """Data-quality gate verifying NetBox <-> Zabbix <-> ELK entity alignment before Shadow Mode."""
    threshold = float(min_match_pct if min_match_pct is not None else settings.v2_reconcile_min_match_pct)

    nb_by_name: dict[str, dict[str, Any]] = {}
    nb_by_ip: dict[str, str] = {}
    for item in snapshot.get("netbox") or []:
        raw_name = str(item.get("name") or "").strip()
        norm = normalize_entity_name(raw_name)
        ip = normalize_ip(item.get("primary_ip") or item.get("ip"))
        if not norm:
            continue
        nb_by_name[norm] = {"raw_name": raw_name, "norm_name": norm, "ip": ip, "site": item.get("site") or ""}
        if ip:
            nb_by_ip[ip] = norm

    alias_suggestions: dict[str, str] = {}
    zbx_matched: set[str] = set()
    zbx_orphans: list[dict[str, str]] = []
    for item in snapshot.get("zabbix") or []:
        raw_host = str(item.get("host") or item.get("name") or "").strip()
        norm = normalize_entity_name(raw_host)
        ip = normalize_ip(item.get("ip"))
        target = norm if norm in nb_by_name else nb_by_ip.get(ip, "")
        if target:
            zbx_matched.add(target)
            if raw_host != nb_by_name[target]["raw_name"]:
                alias_suggestions[f"zabbix:{raw_host}"] = nb_by_name[target]["raw_name"]
        elif raw_host:
            zbx_orphans.append({"source": "zabbix", "raw_name": raw_host, "ip": ip})

    elk_matched: set[str] = set()
    elk_orphans: list[dict[str, str]] = []
    for item in snapshot.get("elk") or []:
        raw_host = str(item.get("host.name") or item.get("host") or item.get("name") or "").strip()
        norm = normalize_entity_name(raw_host)
        ip = normalize_ip(item.get("host.ip") or item.get("source.address") or item.get("ip"))
        target = norm if norm in nb_by_name else nb_by_ip.get(ip, "")
        if target:
            elk_matched.add(target)
            if raw_host and raw_host != nb_by_name[target]["raw_name"]:
                alias_suggestions[f"elk:{raw_host}"] = nb_by_name[target]["raw_name"]
        elif raw_host or ip:
            elk_orphans.append({"source": "elk", "raw_name": raw_host or ip, "ip": ip})

    total_nb = len(nb_by_name)
    matched_all_3 = sorted(set(nb_by_name) & zbx_matched & elk_matched)
    missing_in_zabbix = sorted(set(nb_by_name) - zbx_matched)
    missing_in_elk = sorted(set(nb_by_name) - elk_matched)
    match_rate_pct = round((len(matched_all_3) / total_nb * 100.0), 1) if total_nb else 0.0
    gate_passed = bool(total_nb > 0 and match_rate_pct >= threshold)

    return {
        "total_netbox_devices": total_nb,
        "matched_all_3_count": len(matched_all_3),
        "matched_all_3": [nb_by_name[k]["raw_name"] for k in matched_all_3],
        "missing_in_zabbix": [nb_by_name[k]["raw_name"] for k in missing_in_zabbix],
        "missing_in_elk": [nb_by_name[k]["raw_name"] for k in missing_in_elk],
        "orphan_zabbix": zbx_orphans,
        "orphan_elk": elk_orphans,
        "alias_suggestions": alias_suggestions,
        "match_rate_pct": match_rate_pct,
        "min_match_pct": threshold,
        "gate_passed": gate_passed,
        "versions_target": {
            "zabbix": settings.zabbix_version_hint,
            "netbox": settings.netbox_version_hint,
            "elk": settings.elk_version_hint,
        },
    }
