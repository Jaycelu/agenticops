from __future__ import annotations

import re
from typing import Any

# Multi-vendor CLI output extractors (Huawei VRP, H3C Comware, Cisco IOS/NX-OS, Juniper Junos).
# Keeps zero mandatory native deps; optional TextFSM template loading can plug in when installed.
_BGP_STATE_RE = re.compile(
    r"(?:BGP state\s*[=:]\s*|State:\s*|Current state:\s*)(Established|Idle|Active|Connect|OpenSent|OpenConfirm)",
    re.IGNORECASE,
)
_BGP_AS_RE = re.compile(r"(?:remote AS|Remote AS|Peer AS)\s*[=:]?\s*(\d+)", re.IGNORECASE)
_BGP_PREFIX_RE = re.compile(r"(?:Prefixes? received|Received routes?|Total accepted|PrefixesCurrent)\s*[=:]?\s*(\d+)", re.IGNORECASE)
_BGP_LAST_ERR_RE = re.compile(r"(?:Last error\s*[=:]\s*|Last reset[^\r\n:]*:\s*|Last Notification:\s*)([^\r\n]+)", re.IGNORECASE)
_BGP_UPTIME_RE = re.compile(r"(?:up for|Up/Down|Estab Time)\s*[=:]?\s*([0-9A-Za-z:]+)", re.IGNORECASE)

_CRC_RE = re.compile(r"(?:(\d+)\s+CRC\b|CRC(?:\s+errors?)?\s*[:=]?\s*(\d+))", re.IGNORECASE)
_INPUT_ERR_RE = re.compile(r"(?:(\d+)\s+input errors?|Input\s+errors?\s*[:=]\s*(\d+))", re.IGNORECASE)
_OUTPUT_DROP_RE = re.compile(r"(?:(\d+)\s+output drops?|Output\s+drops?\s*[:=]\s*(\d+)|Total output drops:\s*(\d+))", re.IGNORECASE)
_RX_POWER_RE = re.compile(r"(?:Rx\s*Power|Receive power|Laser receiver power)[^\d\-+]*([\-+]?\d+(?:\.\d+)?)\s*dBm", re.IGNORECASE)
_TX_POWER_RE = re.compile(r"(?:Tx\s*Power|Transmit power|Laser output power)[^\d\-+]*([\-+]?\d+(?:\.\d+)?)\s*dBm", re.IGNORECASE)
_DUPLEX_RE = re.compile(r"\b(Full|Half)[-\s]?duplex\b", re.IGNORECASE)
_SPEED_RE = re.compile(r"\b(\d+(?:\.\d+)?\s*(?:Gb/s|Gbps|Mb/s|Mbps|G))\b", re.IGNORECASE)

_CPU_RE = re.compile(r"(?:CPU utilization[^\d]*|CPU usage\s*[:=]?\s*)(\d+(?:\.\d+)?)\s*%", re.IGNORECASE)
_MEM_RE = re.compile(r"(?:Memory (?:Using Percentage|utilization)[^\d]*)(\d+(?:\.\d+)?)\s*%", re.IGNORECASE)
_VER_RE = re.compile(r"(?:VRP[^\r\n,]{0,40}|IOS[^\r\n,]{0,50}|JUNOS\s+[0-9A-Za-z.\-]+|Comware[^\r\n,]{0,40})", re.IGNORECASE)

_ROUTE_TOTAL_RE = re.compile(r"(?:Summary|Total)\s*[:=]?\s*(\d+)\s*(?:routes?)?", re.IGNORECASE)
_ROUTE_BGP_RE = re.compile(r"\bBGP\s+(\d+)", re.IGNORECASE)
_ROUTE_OSPF_RE = re.compile(r"\bOSPF\s+(\d+)", re.IGNORECASE)
_ROUTE_STATIC_RE = re.compile(r"\bStatic\s+(\d+)", re.IGNORECASE)


def _detect_vendor(platform: str | None, text: str) -> str:
    hint = f"{platform or ''} {text[:300]}".lower()
    if any(k in hint for k in ("huawei", "vrp", "display ")):
        return "huawei"
    if any(k in hint for k in ("h3c", "comware")):
        return "comware"
    if any(k in hint for k in ("junos", "juniper", "xe-", "et-")):
        return "junos"
    if any(k in hint for k in ("cisco", "ios", "nx-os", "nxos")):
        return "cisco"
    return "unknown"


def _first_group_int(match: re.Match[str] | None) -> int | None:
    if not match:
        return None
    for grp in match.groups():
        if grp is not None:
            return int(grp)
    return None


def parse_network_output(probe_id: str, raw_text: str, *, platform: str | None = None) -> dict[str, Any]:
    """Parse raw CLI output from Huawei/H3C/Cisco/Junos read-only probes into structured JSON."""
    text = raw_text or ""
    vendor = _detect_vendor(platform, text)
    parsed: dict[str, Any] = {
        "probe_id": probe_id,
        "vendor_family": vendor,
        "parser": "multi_vendor_regex_v2",
    }

    if probe_id == "network.bgp.neighbor_detail":
        state_match = _BGP_STATE_RE.search(text)
        as_match = _BGP_AS_RE.search(text)
        prefix_match = _BGP_PREFIX_RE.search(text)
        err_match = _BGP_LAST_ERR_RE.search(text)
        up_match = _BGP_UPTIME_RE.search(text)
        parsed["peer_state"] = state_match.group(1) if state_match else "unknown"
        if as_match:
            parsed["remote_as"] = int(as_match.group(1))
        if prefix_match:
            parsed["prefixes_received"] = int(prefix_match.group(1))
        if err_match:
            parsed["last_error"] = err_match.group(1).strip()[:160]
        if up_match:
            parsed["uptime"] = up_match.group(1).strip()[:64]
    elif probe_id == "network.interface_status":
        crc_val = _first_group_int(_CRC_RE.search(text))
        rx_match = _RX_POWER_RE.search(text)
        tx_match = _TX_POWER_RE.search(text)
        duplex_match = _DUPLEX_RE.search(text)
        speed_match = _SPEED_RE.search(text)
        in_err = _first_group_int(_INPUT_ERR_RE.search(text))
        out_drop = _first_group_int(_OUTPUT_DROP_RE.search(text))
        if crc_val is not None:
            parsed["crc_errors"] = crc_val
        if in_err is not None:
            parsed["input_errors"] = in_err
        if out_drop is not None:
            parsed["output_drops"] = out_drop
        if rx_match:
            parsed["rx_power_dbm"] = float(rx_match.group(1))
        if tx_match:
            parsed["tx_power_dbm"] = float(tx_match.group(1))
        if duplex_match:
            parsed["duplex"] = duplex_match.group(1).capitalize()
        if speed_match:
            parsed["speed"] = speed_match.group(1)
        parsed["admin_up"] = not bool(re.search(r"administratively down|current state\s*:\s*ADM", text, re.I))
        parsed["link_up"] = bool(
            re.search(r"line protocol(?:\s+is)?\s+up|current state\s*:\s*UP|Physical link is Up", text, re.I)
        )
    elif probe_id == "network.routing_summary":
        for field, regex in (
            ("total_routes", _ROUTE_TOTAL_RE),
            ("bgp_routes", _ROUTE_BGP_RE),
            ("ospf_routes", _ROUTE_OSPF_RE),
            ("static_routes", _ROUTE_STATIC_RE),
        ):
            m = regex.search(text)
            if m:
                parsed[field] = int(m.group(1))
    elif probe_id == "network.system_status":
        cpu_m = _CPU_RE.search(text)
        mem_m = _MEM_RE.search(text)
        ver_m = _VER_RE.search(text)
        if cpu_m:
            parsed["cpu_pct"] = float(cpu_m.group(1))
        if mem_m:
            parsed["memory_pct"] = float(mem_m.group(1))
        if ver_m:
            parsed["software_version"] = ver_m.group(0).strip()[:120]

    return parsed
