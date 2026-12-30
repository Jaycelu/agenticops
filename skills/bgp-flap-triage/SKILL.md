---
name: bgp-flap-triage
description: 诊断 BGP 邻居震荡、Hold Timer 超时或状态跌落 Idle/Active。当告警或日志含 BGP peer down、flap 或 HOLD_TIMER 时激活。
triggers:
  signal_families: [bgp]
  keywords: [BGP, neighbor, peer, Idle, Active, HOLD_TIMER, flap]
allowed_tools:
  read_only:
    - netbox_get_object_by_id
    - zabbix_problem_get
    - elk_execute_esql
    - elk_search_logs
    - network.bgp.neighbor_detail
    - network.interface_status
    - network.routing_summary
  guarded_write:
    - ticket_create
    - zabbix_event_ack
autonomy_cap: L2
verification_checks:
  - bgp_peer_established
  - elk_count_reduced
---

# BGP 邻居震荡排查剧本（Skill）

## 1. 上下文采集（只读）
1. 通过 NetBox 获取设备角色、站点、互联对端与厂商平台（`huawei` / `comware` / `cisco` / `junos`）。
2. 通过 Zabbix 检查同设备及对端近 1 小时告警（光衰、接口 Up/Down、CPU、丢包）。
3. 通过 ELK 查询最近 1 小时 `BGP` / `HOLD_TIMER` / `NOTIFICATION` 日志计数与错误码分布。
4. 按厂商加载对应参考文档：`references/huawei-comware.md` 或 `references/cisco-junos.md`。

## 2. 假设树与反证要求
至少构造 2 个可证伪候选假设：
- **h1（传输抖动 / Hold Timer 超时）**：需结合接口错误/丢包或链路事件验证。
- **h2（认证/参数不匹配或对端策略变更）**：需用 `network.bgp.neighbor_detail` 的 `LastError` / `Notification` 码验证或证伪。
- 禁止在无直接设备证据（`command_output`）且仅有单一数据源时给出高置信度根因。

## 3. 处置与审批边界
- **只读观察阶段**：输出影响面、证据摘要、回跳原平台深链与核查建议。
- **受控动作**：允许创建预防/排障工单、在 Zabbix 确认告警并备注 RCA 摘要。
- **禁止**：未经人工双人审批不得执行任何 BGP session reset 或配置修改。
