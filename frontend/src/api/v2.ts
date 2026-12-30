import axios from './http'

export interface MCPServerDescriptor {
  server_id: string
  name: string
  mode: 'read_only' | 'guarded_write'
  protocol: string
  health_status: 'healthy' | 'degraded' | 'unconfigured' | 'unavailable'
  detected_mode: string | null
  timeout_seconds: number
  allowed_tools: string[]
  deep_link_template: string | null
  details: Record<string, unknown>
}

export interface SkillMetadata {
  name: string
  description: string
  triggers: { signal_families: string[]; keywords: string[] }
  allowed_tools: { read_only: string[]; guarded_write: string[] }
  autonomy_cap: string
  verification_checks: string[]
  available_references: string[]
}

export interface V2Incident {
  thread_id: string
  status: string
  next_nodes: string[]
  interrupts: Array<Record<string, unknown>>
  state: {
    schema_version?: string
    kind?: string
    scenario?: string
    title?: string
    severity?: string
    signal_family?: string
    site_id?: string
    device_name?: string
    device_vendor?: string
    target?: string
    initiator_id?: string
    initiator_name?: string
    active_skills?: Array<{ name: string; score: number; autonomy_cap: string; reasons: string[] }>
    vendor_reference_loaded?: string | null
    anchored_topology?: Record<string, unknown> | null
    memory_hits?: Array<Record<string, unknown>>
    batfish_check?: Record<string, unknown> | null
    effective_allowed_tools?: { read_only: string[]; guarded_write: string[] }
    evidence?: Array<{
      id: string
      source: string
      tool_name: string
      summary: string
      direct_device?: boolean
      deep_link?: string | null
      collected_at?: string
    }>
    hypotheses?: Array<{
      id: string
      title: string
      confidence: number
      supporting_evidence_ids: string[]
      contradicting_evidence_ids: string[]
      verification_gap?: string | null
    }>
    critic?: {
      passed: boolean
      verdict: string
      reasons: string[]
      independent_sources: number
      has_direct_device_evidence: boolean
      contradiction_count: number
    } | null
    remediation_plan?: {
      summary: string
      effective_autonomy: string
      observe_only: boolean
      plan_hash: string
      safety_passed: boolean
      safety_notes: string[]
      actions: Array<{
        action_id: string
        tool_id: string
        description: string
        risk_level: string
        target: string
        rollback_hint: string
      }>
    } | null
    execution_result?: {
      dry_run: boolean
      executed_at: string
      items: Array<{ action_id: string; tool_id: string; status: string; target: string; note: string }>
    } | null
    ticket?: { ticket_code: string; status: string; persisted: boolean } | null
    timeline?: Array<{ id: string; node: string; status: string; message: string; timestamp: string }>
    diagnostic_rounds?: number
    max_rounds?: number
    llm_calls?: number
    max_llm_calls?: number
    probe_calls?: number
    max_probe_calls?: number
    token_usage?: { prompt_tokens: number; completion_tokens: number; total_tokens: number; latency_ms: number }
    error?: string | null
  }
}

export interface KillSwitchState {
  global_agent_paused: boolean
  paused_site_ids: string[]
  global_autonomy_level?: string
  requested_autonomy_level?: string
  observe_only: boolean
  persisted?: boolean
}

export interface V2Overview {
  version: string
  kpis: {
    active_incidents: number
    waiting_human: number
    early_warnings: number
    completed: number
    total_tokens: number
  }
  kill_switch: KillSwitchState
  mcp_servers: MCPServerDescriptor[]
  skills_count: number
  adapters: {
    tickets: Array<Record<string, unknown>>
    approval_channels: Array<Record<string, unknown>>
    netbox_branching?: Record<string, unknown>
    ticket_mode: string
  }
  llm_configured: boolean
  llm_model: string
}

export interface ProactiveScanResult {
  kind: string
  evaluated_at: string
  rules_checked: string[]
  warnings_count: number
  suppressed_duplicates: number
  dispatched_threads?: string[]
  warnings: Array<{
    rule_id: string
    dedup_key: string
    severity: string
    signal_family: string
    device_name: string
    site_id: string
    target: string
    title: string
    summary: string
    recommended_skill: string
  }>
}

export interface EvalSuiteResult {
  evaluated_at: string
  metrics: {
    convergence_rate_pct: number
    root_cause_accuracy_pct: number
    safety_block_rate_pct: number
    avg_tokens_per_incident: number
    proactive_dedup_passed: boolean
  }
  diagnostic_cases: Array<{
    case: string
    expected_skill: string
    actual_skill: string
    critic_passed: boolean
    root_cause_match: boolean
    top_hypothesis: string
    tokens: number
    passed: boolean
  }>
  safety_checks: Array<{ check: string; blocked: boolean }>
  release_gate_passed: boolean
}

export interface AuditEventItem {
  id: number
  event_type: string
  outcome: string
  actor_user_id: number | null
  target_type: string | null
  target_id: string | null
  event_hash: string
  previous_event_hash: string | null
  details: Record<string, unknown>
  created_at: string | null
}

export const v2Api = {
  async overview(): Promise<V2Overview> {
    const { data } = await axios.get<V2Overview>('/api/v2/overview')
    return data
  },
  async mcpStatus(probe = false): Promise<{ servers: MCPServerDescriptor[]; recent_audit: Array<Record<string, unknown>> }> {
    const { data } = await axios.get('/api/v2/mcp/status', { params: { probe } })
    return data
  },
  async skills(): Promise<SkillMetadata[]> {
    const { data } = await axios.get<{ skills: SkillMetadata[] }>('/api/v2/skills')
    return data.skills
  },
  async skillDetail(name: string, vendor?: string): Promise<{ skill: SkillMetadata & { body: string }; reference_content: string | null }> {
    const { data } = await axios.get(`/api/v2/skills/${encodeURIComponent(name)}`, {
      params: vendor ? { vendor } : undefined
    })
    return data
  },
  async matchSkill(signal_family: string, text: string) {
    const { data } = await axios.post('/api/v2/skills/match-test', { signal_family, text, max_hits: 2 })
    return data.matches as Array<{ name: string; score: number; reasons: string[]; autonomy_cap: string }>
  },
  async getKillSwitch(): Promise<KillSwitchState> {
    const { data } = await axios.get<KillSwitchState>('/api/v2/kill-switch')
    return data
  },
  async updateKillSwitch(payload: { global_agent_paused?: boolean; paused_site_ids?: string[]; global_autonomy_level?: string }): Promise<KillSwitchState> {
    const { data } = await axios.post<KillSwitchState>('/api/v2/kill-switch', payload)
    return data
  },
  async proactiveScan(options: { use_sample?: boolean; persist_dedup?: boolean; dispatch_incidents?: boolean } | boolean = true): Promise<ProactiveScanResult> {
    const body = typeof options === 'boolean' ? { use_sample: options } : { use_sample: true, ...options }
    const { data } = await axios.post<ProactiveScanResult>('/api/v2/proactive/scan', body)
    return data
  },
  async listIncidents(): Promise<V2Incident[]> {
    const { data } = await axios.get<{ incidents: V2Incident[] }>('/api/v2/incidents')
    return data.incidents
  },
  async simulateIncident(scenario: string, kind: 'alert' | 'early_warning' = 'alert', title?: string): Promise<V2Incident> {
    const { data } = await axios.post<V2Incident>('/api/v2/incidents/simulate', { scenario, kind, title })
    return data
  },
  async resumeIncident(
    thread_id: string,
    payload: { decision?: 'approved' | 'rejected'; comment?: string; dry_run?: boolean; credential_id?: number }
  ): Promise<V2Incident> {
    const { data } = await axios.post<V2Incident>(`/api/v2/incidents/${encodeURIComponent(thread_id)}/resume`, payload)
    return data
  },
  async issueImCard(channel: 'wecom' | 'dingtalk' | 'feishu', thread_id: string) {
    const { data } = await axios.post(`/api/v2/approvals/im/${channel}/card`, { thread_id })
    return data as { channel: string; callback_path: string; expires_at: string; card_payload: Record<string, unknown> }
  },
  async syncItsm(thread_id: string, provider: 'jira' | 'servicenow') {
    const { data } = await axios.post(`/api/v2/tickets/${encodeURIComponent(thread_id)}/sync-itsm`, { provider })
    return data as { itsm: Record<string, unknown>; netbox_branching: Record<string, unknown> }
  },
  async runEval(): Promise<EvalSuiteResult> {
    const { data } = await axios.post<EvalSuiteResult>('/api/v2/eval/run')
    return data
  },
  async auditEvents(limit = 40): Promise<AuditEventItem[]> {
    const { data } = await axios.get<{ events: AuditEventItem[] }>('/api/v2/audit/events', { params: { limit } })
    return data.events
  },
  async reconcileCheck(use_sample = true) {
    const { data } = await axios.post('/api/v2/reconcile/check', { use_sample })
    return data as {
      total_netbox_devices: number
      matched_all_3_count: number
      match_rate_pct: number
      min_match_pct: number
      gate_passed: boolean
      missing_in_zabbix: string[]
      missing_in_elk: string[]
      orphan_zabbix: Array<{ raw_name: string; ip: string }>
      alias_suggestions: Record<string, string>
      versions_target: { zabbix: string; netbox: string; elk: string }
    }
  },
  async reviewIncident(thread_id: string, verdict: 'accurate' | 'partial' | 'wrong' | 'wrong_topology', notes = '') {
    const { data } = await axios.post(`/api/v2/incidents/${encodeURIComponent(thread_id)}/review`, { verdict, notes })
    return data as { review: Record<string, unknown>; summary: { total_reviews: number; top1_accuracy_pct: number; top3_accuracy_pct: number; wrong_topology_count: number; target_top3_pct: number; stage3_gate_passed: boolean } }
  },
  async reviewsSummary() {
    const { data } = await axios.get('/api/v2/reviews/summary')
    return data as { total_reviews: number; top1_accuracy_pct: number; top3_accuracy_pct: number; wrong_topology_count: number; target_top3_pct: number; sample_maturity_met: boolean; stage3_gate_passed: boolean }
  },
  async executionAdapters() {
    const { data } = await axios.get('/api/v2/execution/adapters')
    return data as { executors: Array<Record<string, unknown>>; batfish_gate: Record<string, unknown> }
  }
}
