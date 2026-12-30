# 生产渐进式落地手册（Zabbix 7.0 LTS · NetBox 4.4.7+ · ELK 7.x）

## 1. 组件选型与避坑要点

| 系统 | 现场版本 | 推荐接入方式 | 必须规避的坑 |
| --- | --- | --- | --- |
| **Zabbix** | `7.0` LTS | `mpeirone/zabbix-mcp-server`（3 工具，省 Token）或 `mhajder/zabbix-mcp`（只读 + 限流 + 标签过滤） | **不要**全量暴露 `initMAX/zabbix-mcp-server`（约 232 个工具，启动即占 ~100k Token） |
| **NetBox** | `4.4.7`（建议后续平滑升级最新 4.x） | 官方只读 `netboxlabs/netbox-mcp-server` | 为 Agent 创建**独立非超级用户 + 只读 v2 Token**；开启写入前必须启用 **NetBox Branching** |
| **ELK Stack** | `7.x` | 内置 `ElasticMCPRouter` 自动走 `compat_fastmcp` (`dsl_7x`)，强制 `@timestamp ±15m` 与 `LIMIT <= 200` | `7.x` 不支持 ES\|QL / Agent Builder MCP；独立 `elastic/mcp-server-elasticsearch` 已于 2025-10 弃用 |

## 2. 三阶段 12 周放权节奏与验收红线

1. **阶段 1 · 只读副驾（第 1–3 周，`AUTOMATION_OBSERVE_ONLY=true`）**
   - 先运行 **三源实体对齐体检**（`/skills-policy` → MCP 网关与深链 → 实体对齐），确保 `Zabbix host.name` ↔ `NetBox device/primary_ip` ↔ `ELK host.ip` 匹配率 **≥ 95%**。
   - 用 `ip-mac-port-trace`（未知 IP 溯源）与告警历史查询建立运维信任。
2. **阶段 2 · 影子模式（第 4–8 周，Shadow Mode）**
   - 启用 `/api/v2/intake` **30s 滑动窗口聚合** + **NetBox 先行锚定 → 并发查 Zabbix/ELK（`±15m`）**。
   - 值班工程师在 `/v2` Incident 画布进行 **盲评标注**（`根因准确 / 部分准确 / 误判 / 拓扑引用错误`）。
   - **准入红线**：连续 2 周（建议 ≥ 20 例）**Top-3 根因命中率 ≥ 80%** 且 **拓扑误引 = 0**，方可进入阶段 3。
3. **阶段 3 · 受控审批闭环（第 9–12 周+）**
   - 启用 **NetBox Branching** + 可选 **Batfish** 变更前仿真校验 + 企微/钉钉/飞书 HMAC 签名审批卡片（SoD 双人分离）+ **Ansible (`--check --diff`) / Nornir (`dry_run`)** 幂等执行。
   - 连续稳定后再物理删除旧版 `backend/pipelines/`、`backend/engines/case_orchestrator.py`、`backend/orchestration/*`。

## 3. 环境变量模板
见仓库根目录 [`.env.v2.example`](../.env.v2.example)。
