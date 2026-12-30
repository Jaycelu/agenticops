---
name: high-cpu-control-plane
description: 诊断交换机或路由器控制平面 CPU 持续偏高、SNMP 轮询风暴或路由震荡引发的 CPU 尖峰。
triggers:
  signal_families: [cpu, telemetry, snmp]
  keywords: [CPU, high_cpu, SNMP, control plane, process, 85%, 90%]
allowed_tools:
  read_only:
    - netbox_get_object_by_id
    - zabbix_problem_get
    - elk_execute_esql
    - elk_search_logs
    - network.system_status
    - network.routing_summary
  guarded_write:
    - ticket_create
    - zabbix_event_ack
autonomy_cap: L2
verification_checks:
  - cpu_below_threshold
---

# 控制平面 CPU 飙高排查剧本

1. 核对 Zabbix CPU 指标曲线：区分**短时周期尖峰**（常见 SNMP walk/定时备份）与**持续攀升**（常见路由震荡/攻击/死循环进程）。
2. 通过 ELK 检索同期 `SNMP`、`OSPF`/`BGP`、`ARP`、`CONFIG_SAVE` 日志突发特征。
3. 通过 NetBox changelogs 核对最近 24 小时是否有变更或新接入网管轮询。
4. 输出降频轮询/排查异常流量来源的建议与工单，禁止直接重启设备。
