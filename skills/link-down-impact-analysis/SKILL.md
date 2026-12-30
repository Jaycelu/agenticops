---
name: link-down-impact-analysis
description: 分析链路中断（Link Down / 端口掉线）对拓扑下游站点、冗余路径与业务告警风暴的影响面并收敛根因。
triggers:
  signal_families: [link, topology]
  keywords: [link down, port down, unreachable, interface down, outage]
allowed_tools:
  read_only:
    - netbox_get_object_by_id
    - netbox_search_objects
    - zabbix_problem_get
    - elk_search_logs
    - network.interface_status
    - network.routing_summary
  guarded_write:
    - ticket_create
    - zabbix_event_ack
autonomy_cap: L2
verification_checks:
  - link_up_or_rerouted
  - zabbix_problem_resolved
---

# 链路中断影响面分析剧本

1. 查询 NetBox 拓扑与电缆连接，区分**根因上联链路**与**下游连带不可达告警**（防止误报风暴）。
2. 检查冗余链路与路由收敛摘要（`network.routing_summary`），评估是否已触发保护倒换。
3. 汇总受影响站点/设备清单，生成单一主 Incident 与合并后的工单建议，避免对下游每台设备重复派单。
