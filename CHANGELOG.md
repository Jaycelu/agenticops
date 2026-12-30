# Changelog

All notable changes to **AgenticOps** are documented in this file.

## [v0.2.2] - 2026-12-30

### Added
- **LangGraph v2 durable orchestrator (`backend/v2_graph/`)**:
  - `StateGraph` + `AsyncPostgresSaver` reusing existing PostgreSQL 16 (`checkpoints` tables ignored by Alembic `include_object`).
  - Native `interrupt()` / `Command(resume=...)` human-in-the-loop gate with strict SoD (`approver != initiator`).
  - `append_unique_by_id` reducer preventing Round 1 probes from wiping Round 0 context.
  - Deterministic `diagnostic_critic` (dual-source, direct device output, contradiction, gap checks) and `safety_critic`.
  - Windows `SelectorEventLoop` worker wrapper so `psycopg` async runs cleanly under default Windows uvicorn/pytest loops.
- **Unified MCPHub & Elastic dual-mode compatibility (`backend/mcphub/`)**:
  - `ElasticMCPRouter` supporting both **Elastic 9.2/9.3+ native Kibana Agent Builder MCP** and **ELK 7.x/8.x read-only compat** (`_query` ES|QL with forced `@timestamp` window & `LIMIT <= 200`, 7.x parameterized Query DSL + aggregations).
  - `NetBoxMCPClient` (`netboxlabs/netbox-mcp-server`, `netbox_branching_enabled` gate) and `ZabbixMCPClient` (read-only + allowlisted write blocked in `OBSERVE_ONLY`).
  - `probe_mcp_server.py` wrapping `ProbeGateway` as an official `mcp` v2.4.1 `MCPServer`.
  - `DeepLinkBuilder` enforcing `http`/`https` schemes for NetBox / Zabbix / Kibana Discover backlinks.
- **Git-versioned `SKILL.md` progressive disclosure (`skills/`, `backend/skills_engine/`)**:
  - Added `bgp-flap-triage`, `interface-crc-errors`, `high-cpu-control-plane`, `link-down-impact-analysis` plus vendor reference docs.
  - Tier-1/2/3 loading with path-traversal rejection (`../`), `allowed_tools` intersection, and `min(skill_cap, global_level)` autonomy clamping.
- **Proactive Watcher (`backend/proactive/`) & multi-vendor CLI parser (`backend/probes/parser.py`)**:
  - 4 zero-LLM early-warning rules (`crc_error_slope`, `optical_rx_decay`, `bgp_flap_frequency`, `netbox_intent_drift`) with PG16 24h dedup persistence and one-click dispatch into LangGraph.
  - Structured parsers for Huawei VRP, H3C Comware, Cisco IOS/NX-OS, and Juniper Junos across all 4 probes.
- **PG16 Runtime Controls, Phase 3 IM Approvals, Phase 4 ITSM & Eval Suite**:
  - `v2_runtime_store.py` persisting Kill Switch, paused site IDs, L0–L5 autonomy level (hard-clamped to `L1` when `OBSERVE_ONLY=true`), and hashed one-time IM approval tokens in `AutomationSetting`.
  - `im_approval.py` supporting WeCom / DingTalk / Feishu signed cards and HMAC-SHA256 callbacks (`300s` replay window, atomic token consumption, SoD, audit hash chain).
  - `itsm_adapter.py` supporting Jira Service Management, ServiceNow ITSM, and `NetBoxBranchingGate`.
  - `eval_suite.py` (`POST /api/v2/eval/run`) verifying diagnostic convergence, root-cause accuracy, adversarial safety blocks (100%), token budget, and proactive dedup.
- **New API & Frontend AI Canvas**:
  - Mounted `/api/v2/*` router and added `CommandCenterV2.vue`, `ApprovalsTickets.vue`, `SkillsPolicy.vue`, `SystemAudit.vue`, `frontend/src/api/v2.ts`, `frontend/src/utils/theme.ts`.
  - Added `backend/scripts/seed_preview_demo.py` (reads demo password exclusively from `PREVIEW_ADMIN_PASSWORD` env var).
  - Added unit & PG16 integration tests: `test_v2_mcphub_and_skills.py`, `test_v2_langgraph_flow.py`, `test_v2_phase234.py`.

### Changed
- **5-page AI Canvas UI convergence & unified theme system**:
  - Converged sidebar navigation from 14 items to 5 pages: `值班驾驶舱`, `Incident 调查画布`, `审批与工单`, `Skills & 策略`, `系统与审计`.
  - Unified light/dark tokens and shared `.app-tabs` / `.app-banner` / `.app-table` / `.app-segmented` / `.app-code-box` / `.app-embed-host` primitives in `frontend/src/style.css` (eliminated duplicate `<h1>` headers inside embedded tabs).
  - Upgraded `TopNav.vue` to pure semantic `--app-*` tokens so light mode renders a light sidebar and dark mode switches cohesively; hid horizontal scrollbar track on mobile nav pills.
  - Localized ticket status labels in `Tickets.vue` and fixed leading full-width colon formatting on `/v2` action plans.
- **Dependency updates**:
  - Added `langgraph==1.3.6`, `langgraph-checkpoint-postgres==3.3.1`, `psycopg[binary,pool]>=3.2,<4`, `mcp==2.4.1`, `PyYAML>=6.0,<7` to `backend/requirements.txt`.
  - Upgraded `aiohttp==3.14.4`, `authlib==1.9.1`, `anyio==4.14.2`, and applied non-breaking `npm audit fix` (`0` prod advisories).
  - Bumped backend and frontend version to `0.2.2`.
- **Reliability & security hardening**:
  - Auth login browser-binding cookie + sliding-window rate limit (429) + digested failed-login identifier.
  - Fail-closed policy guard / execution engine, empty-target circuit breaker, SoD self-approval check, pinned SSH host keys (`DeviceHostKey`), expanded secret redaction, 64 KiB streaming webhook cap, bounded interleaved SSH polling.
  - Preserved Round 0 context in legacy `graph_engine.py`, isolated probe DB transactions, Windows worker signal fallback, DB-backed Prometheus gauges, and explicit LLM token logging.
  - Added `backend/mcp/__init__.py` `__path__` bridge for seamless coexistence with the official PyPI `mcp` package during Shadow Mode.

### Fixed
- Fixed pre-existing HTTP 500 `ResponseValidationError` in `POST /api/fabric/plans/{id}/execute?dry_run=true` (`_dry_run_preview` missing `status` field).
- Fixed Cisco `"32 CRC"` interface counter regex in `backend/probes/parser.py`.
- Fixed `redaction.py` multiline secret regex, `probes/catalog.py` `"$(`"` typo, `TrendChart.vue` DPR/resize race & dark-mode reactivity, and `ingestion/worker.py` `case.severity` crash outside `try`.

### Removed
- Removed deprecated compat endpoints and dead code: `backend/api/compat.py`, `backend/compat/*` (10 files), `backend/services/automation_orchestrator.py`.
- Retired duplicate observation UIs and unused API clients: `frontend/src/pages/{Assets,Logs,Zabbix}.vue` and `frontend/src/api/{assets,logs,zabbix}.ts` (routes `/assets`, `/logs`, `/zabbix` now redirect to `/skills-policy?tab=mcp`).

## [v0.2.1] - 2026-12

- Unified frontend visual language (removed Tailwind/gradients/hardcoded hex), auto-trigger diagnostic graph, memory closed-loop filtering, `waiting_human` resume API, worker lease heartbeat, explicit LLM failure propagation, dry-run execution mode, Chinese status labels, compact 32px desktop controls, dark theme tokens, Dashboard 24h `TrendChart`, and approval e2e tests.

## [v0.2.0] - 2026-12

- Introduced durable asynchronous diagnostic graph (`202 Accepted` on `run-agents`), Case Supervisor dynamic task graph, persistent checkpoints/timeline/hypotheses/budgets, and strict read-only `agent_selectable` probe catalog.
