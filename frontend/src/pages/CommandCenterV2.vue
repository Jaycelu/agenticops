<template>
  <div class="app-page">
    <header class="app-page-header">
      <div class="app-page-copy">
        <h1>Incident 调查画布</h1>
        <p>汇集多源精炼证据、原平台深链、确定性反证与双人分离审批门禁。</p>
      </div>
      <div class="app-actions">
        <span class="app-badge" :class="overview?.kill_switch.observe_only ? 'app-badge-warning' : 'app-badge-success'">
          {{ overview?.kill_switch.observe_only ? '观察预演 (L1)' : '受控执行 (L2)' }}
        </span>
        <button
          v-if="canManageAutomation"
          type="button"
          class="app-button"
          :class="overview?.kill_switch.global_agent_paused ? 'app-button-danger' : 'app-button-secondary'"
          :disabled="busy.killSwitch"
          @click="toggleKillSwitch"
        >
          {{ overview?.kill_switch.global_agent_paused ? '恢复 Agent（已暂停）' : 'Kill Switch' }}
        </button>
        <button type="button" class="app-button app-button-secondary" :disabled="busy.loading" @click="refreshAll">
          {{ busy.loading ? '刷新中…' : '刷新' }}
        </button>
      </div>
    </header>

    <div v-if="banner.text" class="app-banner" :class="`app-banner-${banner.kind}`" role="status">
      <span>{{ banner.text }}</span>
      <button type="button" class="app-banner-close" aria-label="关闭提示" @click="banner.text = ''">×</button>
    </div>

    <section class="app-panel kpi-strip" aria-label="关键指标">
      <div class="kpi-cell">
        <span class="app-kpi-label">持久化会话</span>
        <strong class="app-kpi-value">{{ overview?.kpis.active_incidents ?? 0 }}</strong>
        <span class="app-kpi-sub">已完成 {{ overview?.kpis.completed ?? 0 }} 项</span>
      </div>
      <div class="kpi-cell">
        <span class="app-kpi-label">待人工审批</span>
        <strong class="app-kpi-value kpi-warn">{{ overview?.kpis.waiting_human ?? 0 }}</strong>
        <span class="app-kpi-sub">双人职责分离门禁</span>
      </div>
      <div class="kpi-cell">
        <span class="app-kpi-label">主动预警</span>
        <strong class="app-kpi-value">{{ overview?.kpis.early_warnings ?? 0 }}</strong>
        <span class="app-kpi-sub">故障前确定性识别</span>
      </div>
      <div class="kpi-cell">
        <span class="app-kpi-label">累计 Token</span>
        <strong class="app-kpi-value">{{ overview?.kpis.total_tokens ?? 0 }}</strong>
        <span class="app-kpi-sub">{{ overview?.llm_configured ? overview.llm_model : '当前未配置 LLM Key' }}</span>
      </div>
    </section>

    <nav class="app-tabs" aria-label="工作台视图">
      <button type="button" class="app-tab" :class="{ active: activeTab === 'canvas' }" @click="activeTab = 'canvas'">
        调查画布
      </button>
      <button type="button" class="app-tab" :class="{ active: activeTab === 'skills' }" @click="activeTab = 'skills'">
        关联剧本 ({{ overview?.skills_count ?? 0 }})
      </button>
      <button type="button" class="app-tab" :class="{ active: activeTab === 'mcp' }" @click="activeTab = 'mcp'">
        MCP 状态与预警
      </button>
    </nav>

    <!-- Tab 1: AI Canvas -->
    <section v-if="activeTab === 'canvas'" class="canvas-layout">
      <aside class="app-panel sidebar-panel">
        <div class="sim-block">
          <h2>发起模拟排障</h2>
          <p class="app-muted">执行完整多轮采证、反证与审批挂起流程。</p>
          <label class="field-label" for="sim-scenario">故障剧本</label>
          <select id="sim-scenario" v-model="simScenario" class="app-select">
            <option value="bgp_flap">BGP 邻居震荡（Hold Timer）</option>
            <option value="crc_errors">接口 CRC 误码与光衰</option>
            <option value="high_cpu">控制面 CPU 周期尖峰</option>
            <option value="link_down">主链路中断影响面收敛</option>
            <option value="ip_mac_port_trace">未知 IP 定位与端口溯源（L1 只读）</option>
          </select>
          <label class="field-label" for="sim-kind">信号来源</label>
          <select id="sim-kind" v-model="simKind" class="app-select">
            <option value="alert">被动告警</option>
            <option value="early_warning">主动预警</option>
          </select>
          <button type="button" class="app-button app-button-primary full-width" :disabled="busy.simulate" @click="runSimulation">
            {{ busy.simulate ? '排障推演中…' : '模拟发起多轮排障' }}
          </button>
        </div>

        <div class="thread-section">
          <h3>会话列表</h3>
          <div v-if="!incidents.length" class="app-empty" style="min-height: 72px">暂无会话</div>
          <button
            v-for="inc in incidents"
            :key="inc.thread_id"
            type="button"
            class="thread-row"
            :class="{ selected: selectedThreadId === inc.thread_id }"
            @click="selectedThreadId = inc.thread_id"
          >
            <div class="row-top">
              <span class="app-badge" :class="statusBadgeClass(inc.status)">{{ statusLabel(inc.status) }}</span>
              <span class="app-muted">{{ inc.state.kind === 'early_warning' ? '主动预警' : '被动告警' }}</span>
            </div>
            <strong class="thread-title">{{ inc.state.title || inc.thread_id }}</strong>
            <span class="app-muted app-mono">{{ inc.state.device_name }} · {{ inc.state.diagnostic_rounds || 0 }} 轮</span>
          </button>
        </div>
      </aside>

      <main class="app-panel canvas-main">
        <div v-if="!selectedIncident" class="app-empty">
          <h2>请选择左侧会话查看调查画布</h2>
          <p>画布集中展示证据、原平台深链、根因反证与审批恢复操作。</p>
        </div>

        <div v-else class="app-divider-list">
          <div class="detail-head">
            <div class="badge-row">
              <span class="app-badge" :class="statusBadgeClass(selectedIncident.status)">
                {{ statusLabel(selectedIncident.status) }}
              </span>
              <span v-if="selectedIncident.state.active_skills?.length" class="app-badge app-badge-primary">
                剧本 {{ selectedIncident.state.active_skills[0].name }}
              </span>
              <span v-if="selectedIncident.state.vendor_reference_loaded" class="app-badge app-badge-neutral">
                参考 {{ selectedIncident.state.vendor_reference_loaded }}
              </span>
            </div>
            <h2>{{ selectedIncident.state.title }}</h2>
            <p class="app-muted app-mono meta-wrap">
              {{ selectedIncident.thread_id }} · 发起人 {{ selectedIncident.state.initiator_name || 'system' }}
              · 轮次 {{ selectedIncident.state.diagnostic_rounds || 0 }}/{{ selectedIncident.state.max_rounds || 2 }}
              · LLM {{ selectedIncident.state.llm_calls || 0 }}/{{ selectedIncident.state.max_llm_calls || 6 }}
              · 采证 {{ selectedIncident.state.probe_calls || 0 }}/{{ selectedIncident.state.max_probe_calls || 4 }}
            </p>
            <p v-if="selectedIncident.state.anchored_topology" class="app-muted app-mono meta-wrap" style="margin-top: 4px">
              拓扑锚点：ip={{ selectedIncident.state.anchored_topology.device_ip || '-' }}
              · 对端={{ selectedIncident.state.anchored_topology.peer_device || selectedIncident.state.anchored_topology.peer_ip || '-' }}
              · 接口={{ selectedIncident.state.anchored_topology.interface || '-' }}
              · 历史记忆={{ selectedIncident.state.memory_hits?.length || 0 }} 条
            </p>
          </div>

          <!-- Approval Gate -->
          <section v-if="selectedIncident.interrupts.length" class="interrupt-panel">
            <h3>等待人工审批恢复</h3>
            <p class="app-muted">{{ String(selectedIncident.interrupts[0].message || '请复核冻结预案并提交审批结论') }}</p>
            <p class="app-muted app-mono meta-wrap">
              hash {{ String(selectedIncident.interrupts[0].plan_hash || '').slice(0, 20) }}…
              · 发起人ID {{ String(selectedIncident.interrupts[0].initiator_id || '-') }}
              · 当前账号 {{ auth.user?.username }} (ID={{ auth.user?.id }})
            </p>
            <div v-if="isSelfInitiator" class="app-banner app-banner-error">
              <span>当前账号与发起人相同，提交将被双人分离规则拦截（403）。请切换至 approver 账号复核。</span>
            </div>
            <div class="approval-row">
              <input v-model="approvalComment" type="text" class="app-input" placeholder="审批意见（可选）" />
              <button type="button" class="app-button app-button-primary" :disabled="busy.resume" @click="submitResume('approved')">
                批准预演
              </button>
              <button type="button" class="app-button app-button-danger" :disabled="busy.resume" @click="submitResume('rejected')">
                驳回并转人工
              </button>
            </div>
          </section>

          <!-- Evidence -->
          <section class="block">
            <h3>精炼证据</h3>
            <div class="app-grid-2">
              <article v-for="ev in selectedIncident.state.evidence || []" :key="ev.id" class="app-subcard ev-item">
                <div class="row-top">
                  <span class="app-badge" :class="ev.direct_device ? 'app-badge-success' : 'app-badge-neutral'">
                    {{ ev.source }}{{ ev.direct_device ? ' · 实机直采' : '' }}
                  </span>
                  <span class="app-mono app-muted">{{ ev.tool_name }}</span>
                </div>
                <p>{{ ev.summary }}</p>
                <a v-if="ev.deep_link" :href="ev.deep_link" target="_blank" rel="noopener noreferrer" class="app-link">
                  打开原平台 ↗
                </a>
              </article>
            </div>
          </section>

          <!-- Hypotheses & Critic -->
          <section class="app-grid-2">
            <div class="block">
              <h3>根因假设</h3>
              <div v-for="hyp in selectedIncident.state.hypotheses || []" :key="hyp.id" class="app-subcard ev-item">
                <div class="row-top">
                  <strong>{{ hyp.title }}</strong>
                  <span class="app-badge app-badge-primary">{{ Math.round((hyp.confidence || 0) * 100) }}%</span>
                </div>
                <p class="app-muted app-mono">支持：{{ (hyp.supporting_evidence_ids || []).join(', ') || '-' }}</p>
                <p v-if="hyp.contradicting_evidence_ids?.length" class="app-muted app-mono">
                  反证：{{ hyp.contradicting_evidence_ids.join(', ') }}
                </p>
              </div>
            </div>

            <div class="block">
              <h3>反证校验与预案</h3>
              <div v-if="selectedIncident.state.critic" class="app-subcard ev-item">
                <div class="badge-row">
                  <span class="app-badge" :class="selectedIncident.state.critic.passed ? 'app-badge-success' : 'app-badge-warning'">
                    {{ selectedIncident.state.critic.passed ? '反证通过' : '需补充或转人工' }}
                  </span>
                  <span class="app-muted">独立源 {{ selectedIncident.state.critic.independent_sources }}</span>
                  <span class="app-muted">实机直采 {{ selectedIncident.state.critic.has_direct_device_evidence ? '有' : '无' }}</span>
                </div>
                <ul class="plain-list">
                  <li v-for="(r, idx) in selectedIncident.state.critic.reasons" :key="idx">{{ r }}</li>
                </ul>
              </div>
              <p v-else class="app-muted">尚未到达反证节点。</p>

              <div v-if="selectedIncident.state.remediation_plan" class="app-subcard ev-item">
                <div class="row-top">
                  <strong>冻结预案（{{ selectedIncident.state.remediation_plan.effective_autonomy }}）</strong>
                  <span class="app-mono app-muted">{{ selectedIncident.state.remediation_plan.plan_hash.slice(0, 14) }}…</span>
                </div>
                <ul class="plain-list">
                  <li v-for="act in selectedIncident.state.remediation_plan.actions" :key="act.action_id">
                    <span class="app-mono action-tag">{{ act.tool_id }}</span>{{ act.description }}（目标：{{ act.target }}）
                  </li>
                </ul>
              </div>

              <div v-if="selectedIncident.state.execution_result" class="app-subcard ev-item">
                <strong>{{ selectedIncident.state.execution_result.dry_run ? '预演结果' : '执行结果' }}</strong>
                <ul class="plain-list">
                  <li v-for="it in selectedIncident.state.execution_result.items" :key="it.action_id">
                    <span class="app-mono action-tag">{{ it.tool_id }}</span>{{ it.status }} — {{ it.note }}
                  </li>
                </ul>
                <p v-if="selectedIncident.state.ticket" class="app-muted">
                  已关联工单 <strong class="app-mono">{{ selectedIncident.state.ticket.ticket_code }}</strong>
                </p>
              </div>
            </div>
          </section>

          <!-- Timeline -->
          <section class="block">
            <h3>Shadow Mode 盲评标注（阶段 2 → 3 准入指标）</h3>
            <div class="app-actions" style="flex-wrap: wrap">
              <button type="button" class="app-button app-button-secondary" @click="submitReview('accurate')">根因准确</button>
              <button type="button" class="app-button app-button-secondary" @click="submitReview('partial')">部分准确</button>
              <button type="button" class="app-button app-button-secondary" @click="submitReview('wrong')">误判</button>
              <button type="button" class="app-button app-button-danger" @click="submitReview('wrong_topology')">拓扑引用错误</button>
            </div>
          </section>

          <section class="block">
            <h3>状态机时间线</h3>
            <ol class="timeline-list">
              <li v-for="item in selectedIncident.state.timeline || []" :key="item.id" class="timeline-row">
                <span class="app-badge" :class="timelineClass(item.status)">{{ item.node }}</span>
                <span>{{ item.message }}</span>
              </li>
            </ol>
          </section>
        </div>
      </main>
    </section>

    <!-- Tab 2: Skills -->
    <section v-if="activeTab === 'skills'" class="app-grid-2">
      <div class="app-panel app-list">
        <h2>剧本索引</h2>
        <button
          v-for="skill in skills"
          :key="skill.name"
          type="button"
          class="thread-row"
          :class="{ selected: selectedSkillName === skill.name }"
          @click="loadSkill(skill.name)"
        >
          <div class="row-top">
            <strong>{{ skill.name }}</strong>
            <span class="app-badge app-badge-primary">上限 {{ skill.autonomy_cap }}</span>
          </div>
          <span class="app-muted">{{ skill.description }}</span>
        </button>
        <div class="match-box">
          <h3>触发器测试</h3>
          <div class="match-controls">
            <input v-model="matchFamily" class="app-input" placeholder="signal_family" />
            <input v-model="matchText" class="app-input" placeholder="告警文本" />
            <button type="button" class="app-button app-button-primary" @click="runSkillMatch">匹配</button>
          </div>
          <p v-for="m in matchResults" :key="m.name" class="app-muted">
            <strong>{{ m.name }}</strong>（分值 {{ m.score }}，上限 {{ m.autonomy_cap }}）— {{ m.reasons.join(', ') }}
          </p>
        </div>
      </div>

      <div class="app-panel app-list">
        <div class="app-section-header">
          <h2>剧本正文与参考</h2>
          <div v-if="selectedSkillDetail?.available_references?.length" class="app-actions">
            <button type="button" class="app-button app-button-secondary" @click="loadSkill(selectedSkillName, 'huawei')">Huawei / Comware</button>
            <button type="button" class="app-button app-button-secondary" @click="loadSkill(selectedSkillName, 'cisco')">Cisco / Junos</button>
          </div>
        </div>
        <pre v-if="selectedSkillDetail" class="app-code-box">{{ selectedSkillDetail.body }}</pre>
        <div v-else class="app-empty">选择左侧剧本查看正文</div>
        <template v-if="selectedSkillReference">
          <h3>厂商参考</h3>
          <pre class="app-code-box">{{ selectedSkillReference }}</pre>
        </template>
      </div>
    </section>

    <!-- Tab 3: MCP & Proactive -->
    <section v-if="activeTab === 'mcp'" class="app-list">
      <div class="app-panel app-list">
        <div class="app-section-header">
          <h2>MCP 工具网关状态</h2>
          <button type="button" class="app-button app-button-secondary" :disabled="busy.probeMcp" @click="probeMcp">
            {{ busy.probeMcp ? '探测中…' : '重新探测能力' }}
          </button>
        </div>
        <div class="app-grid-2">
          <article v-for="srv in overview?.mcp_servers || []" :key="srv.server_id" class="app-subcard ev-item">
            <div class="row-top">
              <strong>{{ srv.name }}</strong>
              <span class="app-badge" :class="mcpHealthClass(srv.health_status)">{{ srv.health_status }}</span>
            </div>
            <p class="app-muted app-mono">mode={{ srv.mode }} · detected={{ srv.detected_mode || '-' }}</p>
            <p class="app-muted app-mono">tools={{ srv.allowed_tools.join(', ') }}</p>
          </article>
        </div>
      </div>

      <div class="app-panel app-list">
        <div class="app-section-header">
          <h2>主动预警巡检</h2>
          <button type="button" class="app-button app-button-primary" :disabled="busy.scan" @click="runProactive">
            {{ busy.scan ? '扫描中…' : '运行模拟巡检' }}
          </button>
        </div>
        <div v-if="scanResult" class="app-list">
          <p class="app-muted">命中 {{ scanResult.warnings_count }} 条 · 抑制重复 {{ scanResult.suppressed_duplicates }} 条</p>
          <article v-for="w in scanResult.warnings" :key="w.dedup_key" class="app-subcard ev-item">
            <div class="row-top">
              <strong>{{ w.title }}</strong>
              <span class="app-badge app-badge-warning">{{ w.recommended_skill }}</span>
            </div>
            <p class="app-muted">{{ w.summary }}</p>
          </article>
        </div>
        <div v-else class="app-empty" style="min-height: 80px">点击「运行模拟巡检」验证 4 条确定性规则</div>
      </div>
    </section>
  </div>
</template>

<script setup lang="ts">
import { computed, onMounted, reactive, ref } from 'vue'
import { useRoute } from 'vue-router'
import axios from 'axios'
import { useAuthStore } from '@/stores/auth'
import {
  v2Api,
  type ProactiveScanResult,
  type SkillMetadata,
  type V2Incident,
  type V2Overview
} from '@/api/v2'

const auth = useAuthStore()
const route = useRoute()
const activeTab = ref<'canvas' | 'skills' | 'mcp'>('canvas')
const overview = ref<V2Overview | null>(null)
const incidents = ref<V2Incident[]>([])
const selectedThreadId = ref('')
const skills = ref<SkillMetadata[]>([])
const selectedSkillName = ref('')
const selectedSkillDetail = ref<(SkillMetadata & { body: string }) | null>(null)
const selectedSkillReference = ref<string | null>(null)
const scanResult = ref<ProactiveScanResult | null>(null)

const simScenario = ref('bgp_flap')
const simKind = ref<'alert' | 'early_warning'>('alert')
const approvalComment = ref('已复核双源证据与预案指纹，同意执行预演。')

const matchFamily = ref('bgp')
const matchText = ref('BGP peer 10.255.1.2 HOLD_TIMER expired flap')
const matchResults = ref<Array<{ name: string; score: number; reasons: string[]; autonomy_cap: string }>>([])

const banner = reactive({ kind: 'info' as 'info' | 'success' | 'error', text: '' })
const busy = reactive({
  loading: false,
  simulate: false,
  resume: false,
  killSwitch: false,
  scan: false,
  probeMcp: false
})

const canManageAutomation = computed(() => Boolean(auth.user?.permissions.includes('automation.manage')))
const selectedIncident = computed(() => incidents.value.find((x) => x.thread_id === selectedThreadId.value) || null)
const isSelfInitiator = computed(() => {
  const inc = selectedIncident.value
  if (!inc || !inc.interrupts.length) return false
  return String(inc.interrupts[0].initiator_id || '') === String(auth.user?.id ?? '')
})

function extractError(err: unknown): string {
  if (axios.isAxiosError(err)) {
    const data = err.response?.data as Record<string, unknown> | undefined
    return String(data?.detail || data?.message || err.message)
  }
  return err instanceof Error ? err.message : '操作失败'
}

function showBanner(kind: 'info' | 'success' | 'error', text: string) {
  banner.kind = kind
  banner.text = text
}

function statusLabel(status: string): string {
  const map: Record<string, string> = {
    waiting_human: '待审批',
    completed: '已完成',
    escalated: '已转人工',
    rejected: '已驳回',
    paused_by_kill_switch: '已暂停',
    running: '运行中'
  }
  return map[status] || status
}

function statusBadgeClass(status: string): string {
  if (status === 'completed') return 'app-badge-success'
  if (status === 'waiting_human') return 'app-badge-warning'
  if (status === 'rejected' || status === 'paused_by_kill_switch') return 'app-badge-danger'
  return 'app-badge-primary'
}

function timelineClass(status: string): string {
  if (status === 'ok') return 'app-badge-success'
  if (status === 'blocked' || status === 'error') return 'app-badge-danger'
  if (status === 'escalated' || status === 'waiting') return 'app-badge-warning'
  return 'app-badge-neutral'
}

function mcpHealthClass(health: string): string {
  if (health === 'healthy') return 'app-badge-success'
  if (health === 'degraded') return 'app-badge-warning'
  if (health === 'unavailable') return 'app-badge-danger'
  return 'app-badge-neutral'
}

async function refreshAll() {
  busy.loading = true
  try {
    const [ov, incList, skList] = await Promise.all([v2Api.overview(), v2Api.listIncidents(), v2Api.skills()])
    overview.value = ov
    incidents.value = incList
    skills.value = skList
    if (!selectedThreadId.value && incList.length) {
      selectedThreadId.value = incList[0].thread_id
    }
    if (!selectedSkillName.value && skList.length) {
      await loadSkill(skList[0].name)
    }
  } catch (err) {
    showBanner('error', `加载失败：${extractError(err)}`)
  } finally {
    busy.loading = false
  }
}

async function runSimulation() {
  busy.simulate = true
  try {
    const created = await v2Api.simulateIncident(simScenario.value, simKind.value)
    await refreshAll()
    selectedThreadId.value = created.thread_id
    showBanner('success', `会话 ${created.thread_id} 已推进至「${statusLabel(created.status)}」。`)
  } catch (err) {
    showBanner('error', `模拟失败：${extractError(err)}`)
  } finally {
    busy.simulate = false
  }
}

async function submitResume(decision: 'approved' | 'rejected') {
  if (!selectedIncident.value) return
  busy.resume = true
  try {
    const updated = await v2Api.resumeIncident(selectedIncident.value.thread_id, {
      decision,
      comment: approvalComment.value,
      dry_run: true
    })
    await refreshAll()
    selectedThreadId.value = updated.thread_id
    showBanner('success', `审批已提交：${decision === 'approved' ? '批准' : '驳回'} → ${statusLabel(updated.status)}`)
  } catch (err) {
    showBanner('error', `审批被拦截：${extractError(err)}`)
  } finally {
    busy.resume = false
  }
}

async function toggleKillSwitch() {
  if (!overview.value) return
  busy.killSwitch = true
  try {
    const next = !overview.value.kill_switch.global_agent_paused
    overview.value.kill_switch = await v2Api.updateKillSwitch({ global_agent_paused: next })
    showBanner('info', next ? 'Kill Switch 已启用：新会话暂停推理与执行。' : 'Kill Switch 已解除。')
  } catch (err) {
    showBanner('error', `切换失败：${extractError(err)}`)
  } finally {
    busy.killSwitch = false
  }
}

async function loadSkill(name: string, vendor?: string) {
  selectedSkillName.value = name
  try {
    const detail = await v2Api.skillDetail(name, vendor)
    selectedSkillDetail.value = detail.skill
    selectedSkillReference.value = detail.reference_content
  } catch (err) {
    showBanner('error', `加载剧本失败：${extractError(err)}`)
  }
}

async function runSkillMatch() {
  matchResults.value = await v2Api.matchSkill(matchFamily.value, matchText.value)
}

async function runProactive() {
  busy.scan = true
  try {
    scanResult.value = await v2Api.proactiveScan({ use_sample: true, persist_dedup: true })
    showBanner('success', `主动巡检完成，命中 ${scanResult.value.warnings_count} 条早期预警。`)
  } catch (err) {
    showBanner('error', `巡检失败：${extractError(err)}`)
  } finally {
    busy.scan = false
  }
}

async function submitReview(verdict: 'accurate' | 'partial' | 'wrong' | 'wrong_topology') {
  if (!selectedIncident.value) return
  try {
    const res = await v2Api.reviewIncident(selectedIncident.value.thread_id, verdict)
    showBanner(
      'success',
      `盲评已记录（Top-3 准确率 ${res.summary.top3_accuracy_pct}%，拓扑误引 ${res.summary.wrong_topology_count} 次）。`
    )
  } catch (err) {
    showBanner('error', `盲评保存失败：${extractError(err)}`)
  }
}

async function probeMcp() {
  busy.probeMcp = true
  try {
    const res = await v2Api.mcpStatus(true)
    if (overview.value) overview.value.mcp_servers = res.servers
    showBanner('success', 'MCP 能力探测已更新。')
  } catch (err) {
    showBanner('error', `探测失败：${extractError(err)}`)
  } finally {
    busy.probeMcp = false
  }
}

onMounted(() => {
  const qs = String(route.query.scenario || '')
  if (['bgp_flap', 'crc_errors', 'high_cpu', 'link_down', 'ip_mac_port_trace'].includes(qs)) {
    simScenario.value = qs
  }
  refreshAll()
})
</script>

<style scoped>
.kpi-strip {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 0;
  padding: 0;
}

.kpi-cell {
  display: flex;
  flex-direction: column;
  padding: 16px 18px;
  gap: 2px;
  border-right: 1px solid var(--app-border);
}

.kpi-cell:last-child {
  border-right: 0;
}

.kpi-warn {
  color: var(--app-warning-text);
}

.canvas-layout {
  display: grid;
  grid-template-columns: 300px minmax(0, 1fr);
  gap: 16px;
  align-items: start;
}

.sidebar-panel,
.sim-block,
.thread-section,
.block,
.ev-item {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.sidebar-panel {
  gap: 14px;
}

.sim-block {
  padding-bottom: 14px;
  border-bottom: 1px solid var(--app-border);
}

.field-label {
  font-size: 12px;
  font-weight: 600;
  color: var(--app-text-soft);
}

.full-width {
  width: 100%;
}

.thread-row {
  width: 100%;
  text-align: left;
  padding: 10px;
  border-radius: var(--app-radius-sm);
  border: 1px solid var(--app-border);
  background: var(--app-surface-subtle);
  color: var(--app-text);
  cursor: pointer;
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.thread-row.selected {
  border-color: var(--app-primary);
  background: var(--app-primary-soft);
}

.thread-title {
  font-size: 13px;
  line-height: 1.35;
}

.row-top,
.badge-row {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

.row-top {
  justify-content: space-between;
}

.meta-wrap {
  overflow-wrap: anywhere;
  font-size: 12px;
}

.interrupt-panel {
  padding: 14px;
  border-radius: var(--app-radius-sm);
  border: 1px solid var(--app-warning-border);
  background: var(--app-warning-soft);
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.approval-row {
  display: flex;
  gap: 8px;
  flex-wrap: wrap;
}

.approval-row .app-input {
  flex: 1 1 200px;
}

.plain-list,
.timeline-list {
  list-style: none;
  display: flex;
  flex-direction: column;
  gap: 6px;
  font-size: 13px;
}

.action-tag {
  display: inline-block;
  margin-right: 6px;
  padding: 1px 6px;
  border-radius: 4px;
  background: var(--app-pill-bg);
  color: var(--app-pill-text);
  font-size: 12px;
}

.timeline-row {
  display: flex;
  align-items: flex-start;
  gap: 8px;
  padding: 6px 0;
  border-bottom: 1px dashed var(--app-border);
}

.match-box {
  border-top: 1px solid var(--app-border);
  padding-top: 12px;
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.match-controls {
  display: grid;
  grid-template-columns: 1fr 1.4fr auto;
  gap: 8px;
}

@media (max-width: 1100px) {
  .kpi-strip {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }

  .kpi-cell:nth-child(2n) {
    border-right: 0;
  }

  .kpi-cell:nth-child(-n + 2) {
    border-bottom: 1px solid var(--app-border);
  }
}

@media (max-width: 980px) {
  .canvas-layout {
    grid-template-columns: 1fr;
  }
}

@media (max-width: 720px) {
  .kpi-strip {
    grid-template-columns: 1fr;
  }

  .kpi-cell {
    border-right: 0;
    border-bottom: 1px solid var(--app-border);
  }

  .kpi-cell:last-child {
    border-bottom: 0;
  }

  .match-controls {
    grid-template-columns: 1fr;
  }
}
</style>
