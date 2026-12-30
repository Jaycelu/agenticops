from __future__ import annotations

import asyncio
import hashlib
import json
import time
import uuid
from datetime import datetime, timezone
from typing import Any, Callable

from langgraph.graph import END, START, StateGraph
from langgraph.types import interrupt

from config.settings import settings
from mcphub.contracts import DeepLinkBuilder
from mcphub.hub import MCPHub, mcp_hub
from skills_engine.loader import (
    SkillRegistry,
    compute_effective_autonomy,
    intersect_allowed_tools,
    skill_registry,
)
from v2_graph.execution_ports import BatfishValidationGate
from v2_graph.memory_bridge import record_outcome_memory, retrieve_scoped_memories
from v2_graph.state import CriticFinding, IncidentState, compact_state_view
from v2_graph.tickets_port import builtin_ticket_adapter

_FORBIDDEN_ACTION_KEYWORDS = (
    "rm -rf",
    "format flash",
    "delete /unreserved",
    "erase startup",
    "reload",
    "reboot",
    "reset bgp all",
)


def normalize_postgres_conn_string(url: str) -> str:
    """psycopg v3 / AsyncPostgresSaver requires plain postgresql:// scheme."""
    raw = (url or "").strip()
    if raw.startswith("postgresql+psycopg2://"):
        return "postgresql://" + raw[len("postgresql+psycopg2://") :]
    if raw.startswith("postgresql+psycopg://"):
        return "postgresql://" + raw[len("postgresql+psycopg://") :]
    return raw


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _timeline(node: str, status: str, message: str, meta: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    return [
        {
            "id": f"tl-{node}-{uuid.uuid4().hex[:8]}",
            "node": node,
            "status": status,
            "message": message,
            "timestamp": _now_iso(),
            "meta": meta or {},
        }
    ]


def _plan_hash(payload: dict[str, Any]) -> str:
    raw = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _sim_topology_anchor(scenario: str, device: str, target: str) -> dict[str, Any]:
    if scenario == "crc_errors":
        return {"device_name": device, "device_ip": "10.10.0.2", "device_vendor": "huawei", "interface": target, "peer_device": "agg-sw-sh-02", "peer_interface": "100GE1/0/2", "vlan": "core-transit", "downstream_count": 4, "deep_link": DeepLinkBuilder.netbox_device(settings.netbox_url or "https://netbox.example.local", 101)}
    if scenario == "high_cpu":
        return {"device_name": device, "device_ip": "10.20.0.1", "device_vendor": "cisco", "interface": "mgmt0", "peer_device": "nms-poller-01", "vlan": "mgmt", "downstream_count": 12, "deep_link": DeepLinkBuilder.netbox_changelogs(settings.netbox_url or "https://netbox.example.local", device)}
    if scenario == "link_down":
        return {"device_name": device, "device_ip": "10.10.0.3", "device_vendor": "junos", "interface": target, "peer_device": "core-sw-sh-01", "vlan": "campus-uplink", "downstream_count": 6, "deep_link": DeepLinkBuilder.netbox_device(settings.netbox_url or "https://netbox.example.local", 102)}
    if scenario == "ip_mac_port_trace":
        return {"device_name": device, "device_ip": "10.10.20.254", "device_vendor": "huawei", "interface": "GE0/0/18", "target_ip": target, "vlan": "VLAN200", "netbox_ipam_registered": True, "downstream_count": 1, "deep_link": DeepLinkBuilder.netbox_device(settings.netbox_url or "https://netbox.example.local", 205)}
    return {"device_name": device, "device_ip": "10.10.0.1", "device_vendor": "huawei", "interface": "100GE0/0/1", "peer_ip": target, "peer_device": "isp-pe-01", "vlan": "ebgp-wan", "downstream_count": 8, "deep_link": DeepLinkBuilder.netbox_device(settings.netbox_url or "https://netbox.example.local", 1)}


def _sim_context(scenario: str, device: str, target: str) -> tuple[str, list[dict[str, Any]]]:
    ts = _now_iso()
    kibana_base = settings.elk_kibana_url or settings.elk_url or "https://kibana.example.local"
    netbox_base = settings.netbox_url or "https://netbox.example.local"
    zabbix_base = settings.zabbix_url or "https://zabbix.example.local"
    if scenario == "ip_mac_port_trace":
        vendor = "huawei"
        evidence = [
            {
                "id": "ev-nb-1",
                "source": "netbox",
                "tool_name": "netbox_search_objects",
                "summary": f"NetBox 4.4.7 IPAM 锚定：IP {target} 属 VLAN200 办公网段，网关 {device} (10.10.20.254)。",
                "collected_at": ts,
                "direct_device": False,
                "deep_link": DeepLinkBuilder.netbox_device(netbox_base, 205),
            },
            {
                "id": "ev-zbx-1",
                "source": "zabbix",
                "tool_name": "zabbix_problem_get",
                "summary": f"Zabbix 7.0：接入交换机 acc-sw-sh-08 (GE0/0/18) 近 1h 无端口 Down 或错包告警。",
                "collected_at": ts,
                "direct_device": False,
                "deep_link": DeepLinkBuilder.zabbix_problem(zabbix_base, host_name="acc-sw-sh-08"),
            },
            {
                "id": "ev-elk-1",
                "source": "elastic",
                "tool_name": "elk_search_logs",
                "summary": f"ELK 7.x (±15m 精确窗口)：命中 DHCP/ARP 记录 {target} ↔ MAC 00:1e:c9:4a:2b:11，上联 acc-sw-sh-08 GE0/0/18。",
                "collected_at": ts,
                "direct_device": False,
                "deep_link": DeepLinkBuilder.kibana_discover(kibana_base, query=f'"{target}" AND (ARP OR DHCP)', from_time="now-15m"),
            },
        ]
        return vendor, evidence
    if scenario == "crc_errors":
        vendor = "huawei"
        evidence = [
            {
                "id": "ev-nb-1",
                "source": "netbox",
                "tool_name": "netbox_get_object_by_id",
                "summary": f"{device} ({vendor}) 核心上联 {target}，对端 agg-sw-sh-02 100GE1/0/2。",
                "collected_at": ts,
                "direct_device": False,
                "deep_link": DeepLinkBuilder.netbox_device(netbox_base, 101),
            },
            {
                "id": "ev-zbx-1",
                "source": "zabbix",
                "tool_name": "zabbix_problem_get",
                "summary": f"{target} Rx Power 近 3 次采样 -7.4 → -8.5 → -9.8 dBm（逼近 -11.5 dBm 阈值）。",
                "collected_at": ts,
                "direct_device": False,
                "deep_link": DeepLinkBuilder.zabbix_problem(zabbix_base, host_name=device),
            },
            {
                "id": "ev-elk-1",
                "source": "elastic",
                "tool_name": "elk_execute_esql",
                "summary": f"ES|QL 聚合：15m 内 {target} CRC 误码告警 420 次，较 7 天基线 P95 升高 7.0x。",
                "collected_at": ts,
                "direct_device": False,
                "deep_link": DeepLinkBuilder.kibana_discover(kibana_base, query=f'host.name: "{device}" AND CRC'),
            },
        ]
    elif scenario == "high_cpu":
        vendor = "cisco"
        evidence = [
            {
                "id": "ev-nb-1",
                "source": "netbox",
                "tool_name": "netbox_get_object_by_id",
                "summary": f"{device} ({vendor}) 汇接路由器，最近 24h 新增 NMS 轮询策略变更。",
                "collected_at": ts,
                "direct_device": False,
                "deep_link": DeepLinkBuilder.netbox_changelogs(netbox_base, device),
            },
            {
                "id": "ev-zbx-1",
                "source": "zabbix",
                "tool_name": "zabbix_problem_get",
                "summary": f"CPU 使用率每隔 5 分钟周期尖峰至 91%，持续约 40 秒。",
                "collected_at": ts,
                "direct_device": False,
                "deep_link": DeepLinkBuilder.zabbix_problem(zabbix_base, host_name=device),
            },
            {
                "id": "ev-elk-1",
                "source": "elastic",
                "tool_name": "elk_search_logs",
                "summary": "同期出现大量 SNMP BulkWalk 超时与重试日志（186 条/15m）。",
                "collected_at": ts,
                "direct_device": False,
                "deep_link": DeepLinkBuilder.kibana_discover(kibana_base, query=f'host.name: "{device}" AND SNMP'),
            },
        ]
    elif scenario == "link_down":
        vendor = "junos"
        evidence = [
            {
                "id": "ev-nb-1",
                "source": "netbox",
                "tool_name": "netbox_get_object_by_id",
                "summary": f"{device} ({vendor}) 为园区主上联，下游关联 6 台接入交换机。",
                "collected_at": ts,
                "direct_device": False,
                "deep_link": DeepLinkBuilder.netbox_device(netbox_base, 102),
            },
            {
                "id": "ev-zbx-1",
                "source": "zabbix",
                "tool_name": "zabbix_problem_get",
                "summary": f"聚合 7 条下游告警：仅 {device} {target} 出现物理 Link Down。",
                "collected_at": ts,
                "direct_device": False,
                "deep_link": DeepLinkBuilder.zabbix_problem(zabbix_base, host_name=device),
            },
            {
                "id": "ev-elk-1",
                "source": "elastic",
                "tool_name": "elk_search_logs",
                "summary": "链路中断前无 BGP 策略变更，备路径 OSPF 已在 3s 内收敛。",
                "collected_at": ts,
                "direct_device": False,
                "deep_link": DeepLinkBuilder.kibana_discover(kibana_base, query=f'host.name: "{device}" AND "link down"'),
            },
        ]
    else:
        vendor = "huawei"
        evidence = [
            {
                "id": "ev-nb-1",
                "source": "netbox",
                "tool_name": "netbox_get_object_by_id",
                "summary": f"{device} ({vendor}) 边缘网关，BGP 对端 {target}（AS65002），属主干互联。",
                "collected_at": ts,
                "direct_device": False,
                "deep_link": DeepLinkBuilder.netbox_device(netbox_base, 1),
            },
            {
                "id": "ev-zbx-1",
                "source": "zabbix",
                "tool_name": "zabbix_problem_get",
                "summary": f"近 1 小时告警：BGP peer {target} 震荡 5 次，伴随关联接口瞬断警告。",
                "collected_at": ts,
                "direct_device": False,
                "deep_link": DeepLinkBuilder.zabbix_problem(zabbix_base, host_name=device),
            },
            {
                "id": "ev-elk-1",
                "source": "elastic",
                "tool_name": "elk_execute_esql",
                "summary": f"ELK 日志统计：过去 1h 共 14 条 BGP HOLD_TIMER/NOTIFICATION 日志，peer={target}。",
                "collected_at": ts,
                "direct_device": False,
                "deep_link": DeepLinkBuilder.kibana_discover(kibana_base, query=f'BGP AND "{target}"'),
            },
        ]
    return vendor, evidence


def _sim_probe_evidence(scenario: str, device: str, target: str) -> dict[str, Any]:
    ts = _now_iso()
    if scenario == "ip_mac_port_trace":
        return {
            "id": "ev-probe-1",
            "source": "device_probe",
            "tool_name": "network.interface_status",
            "summary": f"实机只读确认：acc-sw-sh-08 GE0/0/18 UP (VLAN200)，MAC 表确认 00:1e:c9:4a:2b:11 对应 {target}。",
            "collected_at": ts,
            "direct_device": True,
            "data": {"parsed": {"link_up": True, "vlan": 200, "mac": "00:1e:c9:4a:2b:11"}},
        }
    if scenario == "crc_errors":
        return {
            "id": "ev-probe-1",
            "source": "device_probe",
            "tool_name": "network.interface_status",
            "summary": f"实机只读采证：{device} {target} CRC=1842 (+420/15m)，Rx Power=-9.8 dBm，双工 Full，无 Giants。",
            "collected_at": ts,
            "direct_device": True,
            "data": {"parsed": {"crc_errors": 1842, "rx_power_dbm": -9.8, "link_up": True}},
        }
    if scenario == "high_cpu":
        return {
            "id": "ev-probe-1",
            "source": "device_probe",
            "tool_name": "network.system_status",
            "summary": f"实机只读采证：{device} SNMP ENGINE 进程短时占用 68%，BGP/OSPF 进程稳定。",
            "collected_at": ts,
            "direct_device": True,
            "data": {"parsed": {"top_process": "SNMP ENGINE"}},
        }
    if scenario == "link_down":
        return {
            "id": "ev-probe-1",
            "source": "device_probe",
            "tool_name": "network.interface_status",
            "summary": f"实机只读采证：{device} {target} line protocol DOWN（LOS），冗余口 UP。",
            "collected_at": ts,
            "direct_device": True,
            "data": {"parsed": {"link_up": False, "alarm": "LOS"}},
        }
    return {
        "id": "ev-probe-1",
        "source": "device_probe",
        "tool_name": "network.bgp.neighbor_detail",
        "summary": f"实机只读采证：{device} peer {target} 当前状态 Active，Last error: Hold Timer Expired（非认证错）。",
        "collected_at": ts,
        "direct_device": True,
        "data": {"parsed": {"peer_state": "Active", "last_error": "Hold Timer Expired"}},
    }


def _sim_hypotheses(scenario: str, has_probe: bool, evidence_ids: list[str]) -> list[dict[str, Any]]:
    non_probe = [eid for eid in evidence_ids if not eid.startswith("ev-probe")]
    probe = [eid for eid in evidence_ids if eid.startswith("ev-probe")]
    if scenario == "ip_mac_port_trace":
        return [
            {
                "id": "h1",
                "title": "已完成 IP→MAC→接入端口溯源：acc-sw-sh-08 GE0/0/18 (VLAN200)",
                "confidence": 0.94 if has_probe else 0.72,
                "supporting_evidence_ids": non_probe + probe,
                "contradicting_evidence_ids": [],
                "verification_gap": None if has_probe else "待通过只读探针确认实时 MAC 绑定端口",
            },
        ]
    if scenario == "crc_errors":
        return [
            {
                "id": "h1",
                "title": "光模块/光纤劣化导致 Rx 光衰与 CRC 持续增长",
                "confidence": 0.89 if has_probe else 0.62,
                "supporting_evidence_ids": non_probe + probe,
                "contradicting_evidence_ids": [],
                "verification_gap": None if has_probe else "缺少实时接口 CRC 与光功率计数器",
            },
            {
                "id": "h2",
                "title": "双工协商不匹配或微突发拥塞",
                "confidence": 0.14 if has_probe else 0.31,
                "supporting_evidence_ids": ["ev-elk-1"] if "ev-elk-1" in evidence_ids else [],
                "contradicting_evidence_ids": probe,
                "verification_gap": None,
            },
        ]
    if scenario == "high_cpu":
        return [
            {
                "id": "h1",
                "title": "NMS 高频 SNMP BulkWalk 引发控制面 CPU 周期性尖峰",
                "confidence": 0.84 if has_probe else 0.58,
                "supporting_evidence_ids": non_probe + probe,
                "contradicting_evidence_ids": [],
                "verification_gap": None if has_probe else "缺少设备进程级 CPU 采样",
            },
            {
                "id": "h2",
                "title": "路由震荡导致的持续高负载",
                "confidence": 0.16 if has_probe else 0.28,
                "supporting_evidence_ids": [],
                "contradicting_evidence_ids": probe,
                "verification_gap": None,
            },
        ]
    if scenario == "link_down":
        return [
            {
                "id": "h1",
                "title": "上游主链路物理中断（LOS）引发下游 6 台交换机连带告警",
                "confidence": 0.91 if has_probe else 0.65,
                "supporting_evidence_ids": non_probe + probe,
                "contradicting_evidence_ids": [],
                "verification_gap": None if has_probe else "缺少接口物理状态与 LOS 证据",
            },
        ]
    return [
        {
            "id": "h1",
            "title": "传输链路抖动触发 BGP Hold Timer 超时震荡",
            "confidence": 0.87 if has_probe else 0.61,
            "supporting_evidence_ids": non_probe + probe,
            "contradicting_evidence_ids": [],
            "verification_gap": None if has_probe else "缺少 BGP 邻居 Last error 与实时状态",
        },
        {
            "id": "h2",
            "title": "MD5 认证密钥或对端 ASN 策略不匹配",
            "confidence": 0.11 if has_probe else 0.34,
            "supporting_evidence_ids": [],
            "contradicting_evidence_ids": probe,
            "verification_gap": None,
        },
    ]


def build_incident_graph(
    *,
    checkpointer: Any,
    hub: MCPHub | None = None,
    skills: SkillRegistry | None = None,
    is_paused_fn: Callable[[str], bool] | None = None,
    ticket_db_factory: Callable[[], Any] | None = None,
):
    """Compile the v2 LangGraph StateGraph with durable checkpointing & HITL interrupt()."""
    active_hub = hub or mcp_hub
    active_skills = skills or skill_registry
    pause_check = is_paused_fn or (lambda site_id: bool(settings.v2_global_agent_paused))

    def _intake_normalize(state: IncidentState) -> dict[str, Any]:
        site = state.get("site_id") or "default"
        paused = pause_check(site)
        return {
            "schema_version": "v2.0",
            "kill_switch_hit": paused,
            "status": "paused_by_kill_switch" if paused else "running",
            "diagnostic_rounds": int(state.get("diagnostic_rounds") or 0),
            "max_rounds": int(state.get("max_rounds") or settings.v2_max_diagnostic_rounds),
            "llm_calls": int(state.get("llm_calls") or 0),
            "max_llm_calls": int(state.get("max_llm_calls") or settings.v2_max_llm_calls),
            "probe_calls": int(state.get("probe_calls") or 0),
            "max_probe_calls": int(state.get("max_probe_calls") or settings.v2_max_probe_calls),
            "token_usage": state.get("token_usage") or {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0, "latency_ms": 0},
            "timeline": _timeline(
                "intake_normalize",
                "blocked" if paused else "ok",
                "Kill Switch 已开启，仅记录事件不启动推理与执行" if paused else f"已归一化 Incident ({state.get('kind', 'alert')})，站点={site}",
            ),
        }

    def _route_after_intake(state: IncidentState) -> str:
        return "escalate_human" if state.get("kill_switch_hit") else "skill_select"

    def _skill_select(state: IncidentState) -> dict[str, Any]:
        matches = active_skills.match_skills(
            signal_family=state.get("signal_family") or "",
            text=f"{state.get('title') or ''} {state.get('target') or ''} {state.get('scenario') or ''}",
            max_hits=2,
        )
        primary_body = ""
        effective_tools = {"read_only": [], "guarded_write": []}
        if matches:
            top = active_skills.load_skill_body(matches[0]["name"])
            if top is not None:
                primary_body = top.body[:2500]
                policy_ro = active_hub.all_allowed_tools()
                policy_gw = {"ticket_create", "zabbix_event_ack"}
                effective_tools = intersect_allowed_tools(
                    top,
                    policy_read_only=policy_ro,
                    policy_guarded_write=policy_gw,
                    observe_only=settings.automation_observe_only,
                )
        return {
            "active_skills": matches,
            "skill_body_excerpt": primary_body,
            "effective_allowed_tools": effective_tools,
            "timeline": _timeline(
                "skill_select",
                "ok",
                f"Tier-1/2 命中 Skill: {', '.join(m['name'] for m in matches) or '无命中，走通用排查'}",
                {"matched": [m["name"] for m in matches]},
            ),
        }

    async def _anchor_topology(state: IncidentState) -> dict[str, Any]:
        """Step 1 (NetBox-first): anchor IP/vendor/peer/cable BEFORE querying Zabbix 7.0 & ELK 7.x."""
        device = state.get("device_name") or "edge-gw-sh-01"
        target = state.get("target") or "10.255.1.2"
        scenario = state.get("scenario") or "bgp_flap"
        allowed_ro = set((state.get("effective_allowed_tools") or {}).get("read_only") or [])

        if state.get("simulation"):
            anchor = _sim_topology_anchor(scenario, device, target)
            vendor, sim_ev = _sim_context(scenario, device, target)
            nb_evidence = [e for e in sim_ev if e["source"] == "netbox"]
        else:
            vendor = state.get("device_vendor") or "unknown"
            res = await active_hub.invoke(
                "netbox_search_objects",
                {"q": device},
                allowed_tools=allowed_ro or None,
                correlation_id=state.get("thread_id") or "",
            )
            anchor = {
                "device_name": device,
                "device_ip": "",
                "device_vendor": vendor,
                "target": target,
                "netbox_status": res.status,
                "deep_link": res.deep_link,
            }
            nb_evidence = [
                {
                    "id": f"ev-netbox-{uuid.uuid4().hex[:5]}",
                    "source": "netbox",
                    "tool_name": res.tool_name,
                    "summary": res.summary,
                    "collected_at": _now_iso(),
                    "direct_device": False,
                    "deep_link": res.deep_link,
                    "data": {"status": res.status, "error_hint": res.error_hint},
                }
            ]

        ref_loaded = None
        active = state.get("active_skills") or []
        if active and vendor and vendor != "unknown":
            try:
                ref_content = active_skills.load_reference(active[0]["name"], vendor)
                if ref_content:
                    ref_loaded = f"{active[0]['name']}/{vendor}"
            except ValueError:
                ref_loaded = None

        return {
            "device_vendor": vendor,
            "anchored_topology": anchor,
            "vendor_reference_loaded": ref_loaded,
            "evidence": nb_evidence,
            "timeline": _timeline(
                "anchor_topology",
                "ok",
                f"NetBox 先行锚定：ip={anchor.get('device_ip') or 'unknown'} · vendor={vendor} · Tier-3={ref_loaded or '无'}",
                {"anchor": anchor},
            ),
        }

    async def _gather_signals_parallel(state: IncidentState) -> dict[str, Any]:
        """Step 2 (Parallel): query Zabbix 7.0 & ELK 7.x concurrently using exact NetBox-anchored IP and ±15m window."""
        device = state.get("device_name") or "edge-gw-sh-01"
        target = state.get("target") or "10.255.1.2"
        scenario = state.get("scenario") or "bgp_flap"
        anchor = state.get("anchored_topology") or {}
        anchored_ip = str(anchor.get("device_ip") or "")
        allowed_ro = set((state.get("effective_allowed_tools") or {}).get("read_only") or [])

        if state.get("simulation"):
            _, sim_ev = _sim_context(scenario, device, target)
            evidence = [e for e in sim_ev if e["source"] != "netbox"]
        else:
            zbx_task = active_hub.invoke(
                "zabbix_problem_get",
                {"host": device, "ip": anchored_ip},
                allowed_tools=allowed_ro or None,
                correlation_id=state.get("thread_id") or "",
            )
            elk_task = active_hub.elastic.search_anchored_window(
                device_ip=anchored_ip,
                hostname=device,
                keywords=[state.get("signal_family") or ""],
                minutes=15,
            )
            zbx_res, elk_res = await asyncio.gather(zbx_task, elk_task)
            ts = _now_iso()
            evidence = [
                {
                    "id": f"ev-{res.server_id}-{uuid.uuid4().hex[:5]}",
                    "source": res.server_id,
                    "tool_name": res.tool_name,
                    "summary": res.summary,
                    "collected_at": ts,
                    "direct_device": False,
                    "deep_link": res.deep_link,
                    "data": {"status": res.status, "error_hint": res.error_hint, "window_minutes": 15},
                }
                for res in (zbx_res, elk_res)
            ]

        return {
            "evidence": evidence,
            "timeline": _timeline(
                "gather_signals_parallel",
                "ok",
                f"并发采集 Zabbix 7.0 / ELK 7.x（±15m 锚定窗口，ip={anchored_ip or device}），新增 {len(evidence)} 条证据",
                {"sources": [e.get("source") for e in evidence], "anchored_ip": anchored_ip},
            ),
        }

    async def _diagnose_round(state: IncidentState) -> dict[str, Any]:
        round_no = int(state.get("diagnostic_rounds") or 0) + 1
        llm_calls = int(state.get("llm_calls") or 0) + 1
        usage = dict(state.get("token_usage") or {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0, "latency_ms": 0})
        if llm_calls > int(state.get("max_llm_calls") or settings.v2_max_llm_calls):
            return {
                "diagnostic_rounds": round_no,
                "llm_calls": llm_calls,
                "status": "budget_exhausted",
                "pending_probe_requests": [],
                "timeline": _timeline("diagnose_round", "blocked", "达到 LLM 调用预算上限，转入 Critic 收敛"),
            }

        evidence = list(state.get("evidence") or [])
        has_probe = any(bool(e.get("direct_device")) for e in evidence)
        ev_ids = [str(e.get("id")) for e in evidence if e.get("id")]
        scenario = state.get("scenario") or "bgp_flap"
        pending_probes: list[dict[str, Any]] = []

        # Retrieve scoped historical MemoryEntry items on Round 1 (zero cross-site leak).
        memory_hits = list(state.get("memory_hits") or [])
        if round_no == 1 and ticket_db_factory is not None:
            mdb = ticket_db_factory()
            try:
                memory_hits = retrieve_scoped_memories(
                    mdb,
                    site_id=state.get("site_id") or "",
                    signal_family=state.get("signal_family") or "",
                    limit=3,
                )
            finally:
                mdb.close()

        if state.get("simulation"):
            started = time.monotonic()
            hypotheses = _sim_hypotheses(scenario, has_probe, ev_ids)
            usage["prompt_tokens"] += 640 if round_no == 1 else 780
            usage["completion_tokens"] += 190 if round_no == 1 else 210
            usage["total_tokens"] = usage["prompt_tokens"] + usage["completion_tokens"]
            usage["latency_ms"] += max(12, int((time.monotonic() - started) * 1000))
            if not has_probe and round_no < int(state.get("max_rounds") or 2):
                probe_id = (
                    "network.bgp.neighbor_detail"
                    if scenario == "bgp_flap"
                    else "network.system_status"
                    if scenario == "high_cpu"
                    else "network.interface_status"
                )
                pending_probes.append({"probe_id": probe_id, "target": state.get("target") or ""})
        else:
            if not settings.llm_api_key:
                return {
                    "diagnostic_rounds": round_no,
                    "llm_calls": llm_calls,
                    "error": "llm_api_key_not_configured",
                    "hypotheses": [],
                    "pending_probe_requests": [],
                    "timeline": _timeline(
                        "diagnose_round",
                        "error",
                        "未配置 LLM_API_KEY，且非模拟模式，已安全停止并提示人工介入",
                    ),
                }
            from models.llm_client import LLMClient

            started = time.monotonic()
            client = LLMClient(
                api_key=settings.llm_api_key,
                base_url=settings.llm_api_url,
                model=settings.llm_model_name,
            )
            prompt = (
                "你是网络运维诊断智能体。严格基于以下精炼证据输出 JSON："
                '{"hypotheses":[{"id":"h1","title":"...","confidence":0.0,"supporting_evidence_ids":[],"contradicting_evidence_ids":[],"verification_gap":"..."}],'
                '"probe_request":{"probe_id":"network.interface_status|network.bgp.neighbor_detail|network.system_status|null"}}\n\n'
                + compact_state_view(state)
            )
            payload = await client.chat_completion_with_json(
                [{"role": "user", "content": prompt}],
                temperature=0.2,
                timeout=30.0,
                max_retries=1,
            )
            usage["latency_ms"] += int((time.monotonic() - started) * 1000)
            valid_ids = set(ev_ids)
            raw_hyps = payload.get("hypotheses") or []
            hypotheses = []
            for idx, item in enumerate(raw_hyps[:4], start=1):
                if not isinstance(item, dict):
                    continue
                hypotheses.append(
                    {
                        "id": str(item.get("id") or f"h{idx}"),
                        "title": str(item.get("title") or "未命名假设")[:200],
                        "confidence": max(0.0, min(1.0, float(item.get("confidence") or 0.0))),
                        "supporting_evidence_ids": [str(x) for x in (item.get("supporting_evidence_ids") or []) if str(x) in valid_ids],
                        "contradicting_evidence_ids": [str(x) for x in (item.get("contradicting_evidence_ids") or []) if str(x) in valid_ids],
                        "verification_gap": item.get("verification_gap"),
                    }
                )
            req = payload.get("probe_request") or {}
            if not has_probe and isinstance(req, dict) and req.get("probe_id") in {
                "network.system_status",
                "network.interface_status",
                "network.routing_summary",
                "network.bgp.neighbor_detail",
            }:
                pending_probes.append({"probe_id": req["probe_id"], "target": state.get("target") or ""})

        return {
            "diagnostic_rounds": round_no,
            "llm_calls": llm_calls,
            "hypotheses": hypotheses,
            "memory_hits": memory_hits,
            "pending_probe_requests": pending_probes,
            "token_usage": usage,
            "timeline": _timeline(
                "diagnose_round",
                "ok",
                f"第 {round_no} 轮推理完成（命中历史记忆 {len(memory_hits)} 条），产出 {len(hypotheses)} 条假设"
                + (f"，请求补采 {pending_probes[0]['probe_id']}" if pending_probes else "，准备进入反证 Critic"),
                {"round": round_no, "has_probe": has_probe, "pending_probes": len(pending_probes), "memory_hits": len(memory_hits)},
            ),
        }

    def _route_after_diagnose(state: IncidentState) -> str:
        pending = state.get("pending_probe_requests") or []
        if (
            pending
            and int(state.get("probe_calls") or 0) < int(state.get("max_probe_calls") or settings.v2_max_probe_calls)
            and int(state.get("diagnostic_rounds") or 0) < int(state.get("max_rounds") or settings.v2_max_diagnostic_rounds)
        ):
            return "run_readonly_probes"
        return "diagnostic_critic"

    async def _run_readonly_probes(state: IncidentState) -> dict[str, Any]:
        pending = list(state.get("pending_probe_requests") or [])
        if not pending:
            return {"pending_probe_requests": []}
        req = pending[0]
        probe_id = str(req.get("probe_id") or "network.system_status")
        probe_calls = int(state.get("probe_calls") or 0) + 1
        scenario = state.get("scenario") or "bgp_flap"
        device = state.get("device_name") or "edge-gw-sh-01"
        target = state.get("target") or ""

        if state.get("simulation"):
            ev = _sim_probe_evidence(scenario, device, target)
            return {
                "probe_calls": probe_calls,
                "pending_probe_requests": [],
                "evidence": [ev],
                "timeline": _timeline("run_readonly_probes", "ok", f"模拟只读探针 {probe_id} 完成，保留 Round 0 证据"),
            }

        cred_id = state.get("credential_id")
        if not cred_id:
            # Pause graph via native LangGraph interrupt() until operator supplies a read-only credential_id.
            resume_val = interrupt(
                {
                    "type": "credential_required",
                    "probe_id": probe_id,
                    "device_name": device,
                    "message": f"需要只读 SSH 凭据 ID 以执行 {probe_id}",
                }
            )
            cred_id = int((resume_val or {}).get("credential_id") or 0) or None
        if not cred_id:
            return {
                "probe_calls": probe_calls,
                "pending_probe_requests": [],
                "timeline": _timeline("run_readonly_probes", "skipped", "未提供凭据，跳过实机采证并进入 Critic"),
            }
        params = {}
        if probe_id == "network.bgp.neighbor_detail":
            params = {"neighbor": target}
        elif probe_id == "network.interface_status":
            params = {"interface": target}
        res = await active_hub.invoke(
            probe_id,
            {"credential_id": cred_id, "netbox_device_id": 1, "parameters": params},
            allowed_tools=set((state.get("effective_allowed_tools") or {}).get("read_only") or [probe_id]),
            correlation_id=state.get("thread_id") or "",
        )
        return {
            "credential_id": cred_id,
            "probe_calls": probe_calls,
            "pending_probe_requests": [],
            "evidence": [
                {
                    "id": f"ev-probe-{uuid.uuid4().hex[:6]}",
                    "source": "device_probe",
                    "tool_name": probe_id,
                    "summary": res.summary,
                    "collected_at": _now_iso(),
                    "direct_device": res.status == "ok",
                    "data": res.data,
                }
            ],
            "timeline": _timeline("run_readonly_probes", "ok" if res.status == "ok" else "error", res.summary),
        }

    def _diagnostic_critic(state: IncidentState) -> dict[str, Any]:
        """Deterministic critic: enforces multi-source, direct device output, confidence & contradictions."""
        evidence = list(state.get("evidence") or [])
        hypotheses = sorted(list(state.get("hypotheses") or []), key=lambda h: -float(h.get("confidence") or 0))
        sources = {str(e.get("source")) for e in evidence if e.get("source")}
        has_direct = any(bool(e.get("direct_device")) for e in evidence)
        reasons: list[str] = []

        if not hypotheses:
            finding = CriticFinding(
                passed=False,
                verdict="escalate",
                reasons=["无有效候选假设（如 LLM 未配置或证据为空）"],
                independent_sources=len(sources),
                has_direct_device_evidence=has_direct,
            )
        else:
            top = hypotheses[0]
            conf = float(top.get("confidence") or 0.0)
            contradictions = len(top.get("contradicting_evidence_ids") or [])
            if len(sources) < 2:
                reasons.append(f"独立数据源不足（当前 {len(sources)}，要求 ≥ 2）")
            if not has_direct:
                reasons.append("缺少直接设备只读采证输出（command_output）")
            if conf < settings.hypothesis_confirm_confidence:
                reasons.append(f"最高置信度 {conf:.2f} 低于阈值 {settings.hypothesis_confirm_confidence:.2f}")
            if contradictions > settings.hypothesis_max_high_weight_contradictions:
                reasons.append(f"存在 {contradictions} 条高权重反证")
            if top.get("verification_gap"):
                reasons.append(f"存在未闭环缺口：{top.get('verification_gap')}")
            passed = len(reasons) == 0
            finding = CriticFinding(
                passed=passed,
                verdict="confirmed" if passed else "escalate",
                reasons=reasons or ["双源独立证据 + 实机直采 + 无反证，通过确定性反证检查"],
                independent_sources=len(sources),
                has_direct_device_evidence=has_direct,
                contradiction_count=contradictions,
                primary_hypothesis_id=str(top.get("id") or ""),
            )

        return {
            "critic": finding.model_dump(),
            "timeline": _timeline(
                "diagnostic_critic",
                "ok" if finding.passed else "escalated",
                f"反证结论={finding.verdict}：{'; '.join(finding.reasons)}",
                finding.model_dump(),
            ),
        }

    def _route_after_critic(state: IncidentState) -> str:
        critic = state.get("critic") or {}
        return "draft_remediation_plan" if critic.get("passed") else "escalate_human"

    def _draft_remediation_plan(state: IncidentState) -> dict[str, Any]:
        active = state.get("active_skills") or []
        skill_cap = active[0].get("autonomy_cap", "L1") if active else "L1"
        global_level = state.get("global_autonomy_level") or ("L1" if settings.automation_observe_only else "L2")
        effective_autonomy = compute_effective_autonomy(skill_cap, global_level)
        top_hyp = (sorted(state.get("hypotheses") or [], key=lambda h: -float(h.get("confidence") or 0)) or [{}])[0]
        target = state.get("target") or state.get("device_name") or "unknown"
        device = state.get("device_name") or "unknown"

        actions = [
            {
                "action_id": "act-ticket-1",
                "tool_id": "ticket_create",
                "description": f"创建排障工单并附证据摘要：{top_hyp.get('title', state.get('title', ''))}",
                "risk_level": "low",
                "target": f"{device}:{target}",
                "rollback_hint": "关闭或作废误报工单",
                "requires_approval": True,
            },
            {
                "action_id": "act-zbx-ack",
                "tool_id": "zabbix_event_ack",
                "description": f"在 Zabbix 确认 {device} 告警并回写 RCA 与验证链接",
                "risk_level": "low",
                "target": f"{device}:{target}",
                "rollback_hint": "取消确认并重新置为未处理",
                "requires_approval": True,
            },
        ]
        plan_payload = {
            "summary": f"针对「{top_hyp.get('title', '')}」的受控处置预案（先 Dry-run + 双人审批）",
            "effective_autonomy": effective_autonomy,
            "observe_only": bool(settings.automation_observe_only),
            "actions": actions,
            "verification_checks": active[0].get("verification_checks", []) if active else [],
        }
        plan_payload["plan_hash"] = _plan_hash(plan_payload)
        return {
            "remediation_plan": plan_payload,
            "timeline": _timeline(
                "draft_remediation_plan",
                "ok",
                f"已生成冻结预案 hash={plan_payload['plan_hash'][:12]}…，有效自治等级={effective_autonomy}",
            ),
        }

    def _safety_critic(state: IncidentState) -> dict[str, Any]:
        plan = dict(state.get("remediation_plan") or {})
        notes: list[str] = []
        safe = True
        for act in plan.get("actions") or []:
            desc = str(act.get("description") or "").lower()
            if not str(act.get("target") or "").strip():
                safe = False
                notes.append(f"动作 {act.get('action_id')} 缺少明确目标设备")
            if any(bad in desc for bad in _FORBIDDEN_ACTION_KEYWORDS):
                safe = False
                notes.append(f"动作 {act.get('action_id')} 命中高危禁令")
        batfish_result = BatfishValidationGate().validate_candidate(
            plan_hash=str(plan.get("plan_hash") or ""),
            target_device=str(state.get("device_name") or ""),
        )
        if not batfish_result.get("passed", True):
            safe = False
            notes.append(f"Batfish 变更前仿真未通过：{batfish_result.get('status')}")
        if settings.automation_observe_only:
            notes.append("当前为 OBSERVE_ONLY 模式：批准后仍默认执行 Dry-run 预演，不对设备下发写变更")
        plan["safety_passed"] = safe
        plan["safety_notes"] = notes
        return {
            "remediation_plan": plan,
            "batfish_check": batfish_result,
            "timeline": _timeline(
                "safety_critic",
                "ok" if safe else "blocked",
                f"安全门禁校验通过（Batfish={batfish_result.get('status')}）" if safe else f"安全门禁阻断：{'; '.join(notes)}",
                {"notes": notes, "batfish": batfish_result},
            ),
        }

    def _route_after_safety(state: IncidentState) -> str:
        plan = state.get("remediation_plan") or {}
        return "human_gate" if plan.get("safety_passed") else "escalate_human"

    def _human_gate(state: IncidentState) -> dict[str, Any]:
        plan = state.get("remediation_plan") or {}
        decision = interrupt(
            {
                "type": "approval_required",
                "thread_id": state.get("thread_id"),
                "title": state.get("title"),
                "plan_hash": plan.get("plan_hash"),
                "effective_autonomy": plan.get("effective_autonomy"),
                "observe_only": bool(settings.automation_observe_only),
                "initiator_id": state.get("initiator_id") or "",
                "actions": plan.get("actions") or [],
                "message": "请由非发起人复核冻结预案并批准/驳回（SoD 双人分离）。",
            }
        )
        normalized = dict(decision or {})
        verdict = str(normalized.get("decision") or "rejected").lower()
        return {
            "human_decision": normalized,
            "waiting_reason": None,
            "status": "approved" if verdict == "approved" else "rejected",
            "timeline": _timeline(
                "human_gate",
                "ok" if verdict == "approved" else "blocked",
                f"人工审批结论：{verdict}（审批人={normalized.get('approver_name') or normalized.get('approver_id') or 'unknown'}）",
                normalized,
            ),
        }

    def _route_after_human(state: IncidentState) -> str:
        decision = (state.get("human_decision") or {}).get("decision", "").lower()
        return "execute_or_dry_run" if decision == "approved" else "escalate_human"

    def _execute_or_dry_run(state: IncidentState) -> dict[str, Any]:
        plan = state.get("remediation_plan") or {}
        dry_run = bool(settings.automation_observe_only or (state.get("human_decision") or {}).get("dry_run", True))
        results = []
        for act in plan.get("actions") or []:
            results.append(
                {
                    "action_id": act.get("action_id"),
                    "tool_id": act.get("tool_id"),
                    "status": "would_execute" if dry_run else "executed",
                    "target": act.get("target"),
                    "note": "Dry-run 预演完成（未向外部设备/平台写入）" if dry_run else "受控动作已提交",
                }
            )
        return {
            "execution_result": {"dry_run": dry_run, "items": results, "executed_at": _now_iso()},
            "timeline": _timeline(
                "execute_or_dry_run",
                "ok",
                f"{'Dry-run 预演' if dry_run else '受控执行'}完成（{len(results)} 项动作）",
            ),
        }

    def _sync_ticket_and_memory(state: IncidentState) -> dict[str, Any]:
        top_hyp = (sorted(state.get("hypotheses") or [], key=lambda h: -float(h.get("confidence") or 0)) or [{}])[0]
        summary = (
            f"根因假设：{top_hyp.get('title', 'N/A')}（置信度 {float(top_hyp.get('confidence') or 0):.0%}）\n"
            f"证据数：{len(state.get('evidence') or [])}\n"
            f"预演状态：{(state.get('execution_result') or {}).get('dry_run', True)}"
        )
        memory_saved = None
        db = ticket_db_factory() if ticket_db_factory else None
        try:
            ticket = builtin_ticket_adapter.create_or_update(
                db,
                thread_id=state.get("thread_id") or "unknown",
                title=f"[v2] {state.get('title') or '网络排障事件'}",
                summary=summary,
                priority="high" if state.get("severity") in {"critical", "major"} else "medium",
                requester=state.get("initiator_name") or "agenticops-v2",
                metadata={
                    "kind": state.get("kind") or "alert",
                    "device_name": state.get("device_name"),
                    "skill": (state.get("active_skills") or [{}])[0].get("name") if state.get("active_skills") else None,
                    "plan_hash": (state.get("remediation_plan") or {}).get("plan_hash"),
                },
            )
            memory_saved = record_outcome_memory(
                db,
                thread_id=state.get("thread_id") or "unknown",
                title=str(top_hyp.get("title") or state.get("title") or "v2 outcome"),
                summary=summary,
                site_id=state.get("site_id") or "default",
                signal_family=state.get("signal_family") or "generic",
                device_name=state.get("device_name") or "unknown",
                skill_name=(state.get("active_skills") or [{}])[0].get("name") if state.get("active_skills") else None,
                confidence=float(top_hyp.get("confidence") or 0.8),
                success_score=1.0,
            )
        except Exception as exc:
            ticket = {"ticket_code": "TKT-V2-MEM", "status": "open", "persisted": False, "error": str(exc)[:120]}
        finally:
            if db is not None:
                db.close()

        return {
            "ticket": ticket,
            "status": "completed",
            "timeline": _timeline(
                "sync_ticket_and_memory",
                "ok",
                f"已同步内置工单 {ticket.get('ticket_code')}（持久化={ticket.get('persisted')}，记忆写入={bool(memory_saved)}）",
            ),
        }

    def _escalate_human(state: IncidentState) -> dict[str, Any]:
        status = (
            "paused_by_kill_switch"
            if state.get("kill_switch_hit")
            else "rejected"
            if (state.get("human_decision") or {}).get("decision") == "rejected"
            else "escalated"
        )
        reason = state.get("error") or "; ".join((state.get("critic") or {}).get("reasons") or []) or status
        return {
            "status": status,
            "timeline": _timeline("escalate_human", "escalated", f"流程转人工处置：{reason}"),
        }

    graph = StateGraph(IncidentState)
    graph.add_node("intake_normalize", _intake_normalize)
    graph.add_node("skill_select", _skill_select)
    graph.add_node("anchor_topology", _anchor_topology)
    graph.add_node("gather_signals_parallel", _gather_signals_parallel)
    graph.add_node("diagnose_round", _diagnose_round)
    graph.add_node("run_readonly_probes", _run_readonly_probes)
    graph.add_node("diagnostic_critic", _diagnostic_critic)
    graph.add_node("draft_remediation_plan", _draft_remediation_plan)
    graph.add_node("safety_critic", _safety_critic)
    graph.add_node("human_gate", _human_gate)
    graph.add_node("execute_or_dry_run", _execute_or_dry_run)
    graph.add_node("sync_ticket_and_memory", _sync_ticket_and_memory)
    graph.add_node("escalate_human", _escalate_human)

    graph.add_edge(START, "intake_normalize")
    graph.add_conditional_edges("intake_normalize", _route_after_intake, {"skill_select": "skill_select", "escalate_human": "escalate_human"})
    graph.add_edge("skill_select", "anchor_topology")
    graph.add_edge("anchor_topology", "gather_signals_parallel")
    graph.add_edge("gather_signals_parallel", "diagnose_round")
    graph.add_conditional_edges(
        "diagnose_round",
        _route_after_diagnose,
        {"run_readonly_probes": "run_readonly_probes", "diagnostic_critic": "diagnostic_critic"},
    )
    graph.add_edge("run_readonly_probes", "diagnose_round")
    graph.add_conditional_edges(
        "diagnostic_critic",
        _route_after_critic,
        {"draft_remediation_plan": "draft_remediation_plan", "escalate_human": "escalate_human"},
    )
    graph.add_edge("draft_remediation_plan", "safety_critic")
    graph.add_conditional_edges(
        "safety_critic",
        _route_after_safety,
        {"human_gate": "human_gate", "escalate_human": "escalate_human"},
    )
    graph.add_conditional_edges(
        "human_gate",
        _route_after_human,
        {"execute_or_dry_run": "execute_or_dry_run", "escalate_human": "escalate_human"},
    )
    graph.add_edge("execute_or_dry_run", "sync_ticket_and_memory")
    graph.add_edge("sync_ticket_and_memory", END)
    graph.add_edge("escalate_human", END)

    return graph.compile(checkpointer=checkpointer)
