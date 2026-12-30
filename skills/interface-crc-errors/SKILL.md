---
name: interface-crc-errors
description: 诊断物理接口 CRC 误码、Input Error 飙升、丢包或光衰异常。当告警或日志含 CRC、input error、optical、Rx power 或 interface flap 时激活。
triggers:
  signal_families: [interface, optical]
  keywords: [CRC, input error, optical, Rx power, transceiver, drop, flap]
allowed_tools:
  read_only:
    - netbox_get_object_by_id
    - zabbix_problem_get
    - elk_execute_esql
    - elk_search_logs
    - network.interface_status
    - network.system_status
  guarded_write:
    - ticket_create
    - zabbix_event_ack
autonomy_cap: L2
verification_checks:
  - interface_error_rate_stable
  - elk_count_reduced
---

# 接口 CRC 误码与光衰排查剧本

## 1. 上下文采集
1. 从 NetBox 确认接口对端连接关系、速率与链路用途（上联/核心/业务）。
2. 通过 Zabbix 获取近 24h 接口错包率与光模块 Rx/Tx 功率趋势。
3. 参照 `references/optic-thresholds.md` 判断是否接近接收灵敏度下限。
4. 通过 `network.interface_status` 采集实时计数器。

## 2. 根因区分与反证
- **Layer 1 光模块/光纤劣化**：CRC 与 Rx Power 持续下降同时出现。
- **双工/协商或拥塞**：无光衰但存在 Output Drops / Runts / Giants。
- 若缺少直接接口计数器证据，必须请求补采 `network.interface_status` 或在缺 SSH 凭据时挂起等待人工补充。

## 3. 处置建议
- 输出光纤清洁/更换光模块工单建议与变更窗口提醒；严禁自动 shutdown 上联核心口。
