---
name: ip-mac-port-trace
description: 执行未知 IP、ARP/MAC 地址定位与接入交换机端口溯源（L1 高频只读排障剧本）。当查询含 IP 定位、端口溯源、ARP、MAC 或未知终端时激活。
triggers:
  signal_families: [ip_trace, access, ipam]
  keywords: [IP, MAC, ARP, port, trace, switchport, 溯源, 定位, 终端]
allowed_tools:
  read_only:
    - netbox_search_objects
    - netbox_get_object_by_id
    - zabbix_problem_get
    - elk_search_logs
    - network.interface_status
  guarded_write:
    - ticket_create
autonomy_cap: L1
verification_checks:
  - port_identity_verified
---

# 未知 IP 定位与交换机端口溯源（L1 只读剧本）

## 1. 拓扑优先只读步骤
1. 先查询 NetBox IPAM（prefix / IP / VLAN / 所属站点）确认目标 IP 是否已登记以及对应网关设备。
2. 并发检索 ELK 7.x（±15m 至 ±24h 窗口）中的 DHCP / ARP / MAC 变更日志，锁定 MAC 地址与接入交换机 IP。
3. 核对 Zabbix 7.0 对应交换机与接口状态（Up/Down、错包、历史告警）。
4. 如需实时确认端口，调用只读探针 `network.interface_status`（禁止任何 `shutdown` / VLAN 写操作）。

## 2. 输出要求
- 明确标注：`目标 IP -> MAC -> 接入交换机/接口 -> VLAN -> NetBox 登记状态`。
- 始终附带 NetBox / ELK / Zabbix 原始平台深链。
- 最高自治上限 `L1`：仅输出只读溯源报告或建核查工单。
