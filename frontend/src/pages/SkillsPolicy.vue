<template>
  <div class="app-page">
    <header class="app-page-header">
      <div class="app-page-copy">
        <h1>Skills &amp; 策略</h1>
        <p>管理版本化排障剧本、MCP 工具网关与原平台深链、全局自治度与 Kill Switch、主动预警及评测基准。</p>
      </div>
      <div class="app-actions">
        <button type="button" class="app-button app-button-secondary" :disabled="loading" @click="loadAll">
          {{ loading ? '刷新中…' : '刷新' }}
        </button>
      </div>
    </header>

    <div v-if="notice.text" class="app-banner" :class="`app-banner-${notice.kind}`" role="status">
      <span>{{ notice.text }}</span>
      <button type="button" class="app-banner-close" aria-label="关闭提示" @click="notice.text = ''">×</button>
    </div>

    <nav class="app-tabs" aria-label="Skills 与策略视图">
      <button type="button" class="app-tab" :class="{ active: tab === 'skills' }" @click="tab = 'skills'">
        剧本库 ({{ skills.length }})
      </button>
      <button type="button" class="app-tab" :class="{ active: tab === 'mcp' }" @click="tab = 'mcp'">
        MCP 网关与深链
      </button>
      <button type="button" class="app-tab" :class="{ active: tab === 'policy' }" @click="tab = 'policy'">
        自治度与 Kill Switch
      </button>
      <button type="button" class="app-tab" :class="{ active: tab === 'eval' }" @click="tab = 'eval'">
        主动预警与评测
      </button>
      <button type="button" class="app-tab" :class="{ active: tab === 'memories' }" @click="tab = 'memories'">
        经验记忆
      </button>
    </nav>

    <!-- Skills -->
    <section v-if="tab === 'skills'" class="app-grid-2">
      <div class="app-panel app-list">
        <h2>SKILL.md 剧本索引</h2>
        <div class="app-list">
          <button
            v-for="s in skills"
            :key="s.name"
            type="button"
            class="skill-row"
            :class="{ selected: selectedSkill?.name === s.name }"
            @click="openSkill(s.name)"
          >
            <div class="row-top">
              <strong>{{ s.name }}</strong>
              <span class="app-badge app-badge-primary">上限 {{ s.autonomy_cap }}</span>
            </div>
            <span class="app-muted">{{ s.description }}</span>
          </button>
        </div>
        <div class="match-box">
          <h3>触发器匹配测试</h3>
          <div class="match-controls">
            <input v-model="matchFamily" class="app-input" placeholder="signal_family（如 bgp）" />
            <input v-model="matchText" class="app-input" placeholder="告警文本（如 HOLD_TIMER）" />
            <button type="button" class="app-button app-button-primary" @click="testMatch">测试匹配</button>
          </div>
          <p v-if="matchResult" class="app-muted">{{ matchResult }}</p>
        </div>
      </div>

      <div class="app-panel app-list">
        <div class="app-section-header">
          <h2>剧本正文与厂商参考</h2>
          <div v-if="selectedSkill?.available_references.length" class="app-actions">
            <button type="button" class="app-button app-button-secondary" @click="openSkill(selectedSkill.name, 'huawei')">Huawei / Comware</button>
            <button type="button" class="app-button app-button-secondary" @click="openSkill(selectedSkill.name, 'cisco')">Cisco / Junos</button>
          </div>
        </div>
        <pre v-if="selectedSkill" class="app-code-box">{{ selectedSkill.body }}</pre>
        <div v-else class="app-empty">从左侧选择任意剧本查看详情</div>
        <template v-if="selectedRef">
          <h3>厂商参考文档</h3>
          <pre class="app-code-box">{{ selectedRef }}</pre>
        </template>
      </div>
    </section>

    <!-- MCPHub -->
    <section v-else-if="tab === 'mcp'" class="app-list">
      <div class="app-panel app-list">
        <div class="app-section-header">
          <div>
            <h2>外部平台 MCP 接入与深链</h2>
            <p class="app-muted">已下线独立的资产/日志/Zabbix 复刻页，所有原始数据通过深链回跳源平台。</p>
          </div>
          <button type="button" class="app-button app-button-secondary" @click="probeMcp">重新探测能力</button>
        </div>
        <div class="app-grid-2">
          <article v-for="srv in servers" :key="srv.server_id" class="app-subcard app-list">
            <div class="row-top">
              <strong>{{ srv.name }}</strong>
              <span class="app-badge" :class="mcpBadge(srv.health_status)">{{ mcpStatusLabel(srv.health_status) }}</span>
            </div>
            <p class="app-muted app-mono">mode={{ srv.mode }} · detected={{ srv.detected_mode || '-' }}</p>
            <p class="app-muted app-mono">tools={{ srv.allowed_tools.join(', ') }}</p>
            <a
              v-if="srv.deep_link_template"
              :href="srv.deep_link_template.replace('{id}', '1')"
              target="_blank"
              rel="noopener noreferrer"
              class="app-link"
            >
              打开原平台 ↗
            </a>
          </article>
        </div>
      </div>

      <div class="app-panel app-list">
        <div class="app-section-header">
          <div>
            <h2>三源实体对齐体检（数据治理门禁 ≥ 95%）</h2>
            <p class="app-muted">核验 Zabbix 7.0 host ↔ NetBox 4.4.7 device/primary_ip ↔ ELK 7.x host.ip 对齐率与孤儿主机。</p>
          </div>
          <button type="button" class="app-button app-button-primary" @click="runReconcile">运行对齐体检</button>
        </div>
        <div v-if="reconcileResult" class="app-list">
          <div class="app-actions" style="flex-wrap: wrap">
            <span class="app-badge" :class="reconcileResult.gate_passed ? 'app-badge-success' : 'app-badge-danger'">
              {{ reconcileResult.gate_passed ? '门禁通过' : '未达 95% 红线' }}
            </span>
            <span class="app-muted">三源匹配率：<strong>{{ reconcileResult.match_rate_pct }}%</strong>（{{ reconcileResult.matched_all_3_count }}/{{ reconcileResult.total_netbox_devices }}）</span>
            <span class="app-muted">孤儿 Zabbix：{{ reconcileResult.orphan_zabbix.length }}</span>
            <span class="app-muted">命名别名建议：{{ Object.keys(reconcileResult.alias_suggestions).length }}</span>
          </div>
          <p v-if="Object.keys(reconcileResult.alias_suggestions).length" class="app-muted app-mono">
            别名映射：{{ JSON.stringify(reconcileResult.alias_suggestions) }}
          </p>
        </div>
        <p v-else class="app-muted">先清洗实体主键，再进入 Shadow Mode，可显著降低大模型拓扑幻觉。</p>
      </div>
    </section>

    <!-- Policy & Kill Switch -->
    <section v-else-if="tab === 'policy'" class="app-panel app-list">
      <div class="app-section-header">
        <div>
          <h2>全局自治度（L0–L5）与持久化 Kill Switch</h2>
          <p class="app-muted">
            存储状态：{{ controls?.persisted ? '已持久化至 PostgreSQL 16' : '默认内存态' }}
            · {{ controls?.observe_only ? '当前为 OBSERVE_ONLY 模式，运行等级硬钳制在 L1 以内' : '允许受控等级生效' }}
          </p>
        </div>
        <span class="app-badge" :class="controls?.global_agent_paused ? 'app-badge-danger' : 'app-badge-success'">
          {{ controls?.global_agent_paused ? '已全局暂停' : '运行中' }}
        </span>
      </div>

      <div class="policy-field">
        <span class="field-label">目标自治等级</span>
        <div class="app-segmented" role="group" aria-label="全局自治等级">
          <button
            v-for="lvl in autonomyLevels"
            :key="lvl.key"
            type="button"
            class="app-segmented-btn"
            :class="{ active: draftAutonomy === lvl.key }"
            :disabled="!canManage"
            @click="draftAutonomy = lvl.key"
          >
            {{ lvl.label }}
          </button>
        </div>
      </div>

      <label class="policy-field" for="paused-sites">
        <span class="field-label">暂停站点 ID（英文逗号分隔）</span>
        <input id="paused-sites" v-model="draftSites" class="app-input" style="max-width: 420px" placeholder="例如 sh-dc1,bj-dc1" :disabled="!canManage" />
      </label>

      <div class="app-actions">
        <button type="button" class="app-button app-button-primary" :disabled="!canManage" @click="savePolicy">保存策略</button>
        <button
          type="button"
          class="app-button"
          :class="controls?.global_agent_paused ? 'app-button-secondary' : 'app-button-danger'"
          :disabled="!canManage"
          @click="togglePause"
        >
          {{ controls?.global_agent_paused ? '解除全局 Kill Switch' : '启用全局 Kill Switch' }}
        </button>
      </div>
      <p v-if="!canManage" class="app-muted">当前账号缺少 automation.manage 权限，仅可查看策略。</p>
    </section>

    <!-- Proactive & Eval -->
    <section v-else-if="tab === 'eval'" class="app-grid-2">
      <div class="app-panel app-list">
        <div class="app-section-header">
          <div>
            <h2>主动预警巡检</h2>
            <p class="app-muted">4 条零 Token 确定性规则（PG 24h 去重）。</p>
          </div>
          <div class="app-actions">
            <button type="button" class="app-button app-button-secondary" @click="runScan(false)">仅扫描</button>
            <button type="button" class="app-button app-button-primary" @click="runScan(true)">扫描并派发调查</button>
          </div>
        </div>
        <div v-if="scanResult" class="app-list">
          <p class="app-muted">
            命中 <strong>{{ scanResult.warnings_count }}</strong> 条 · 抑制重复 {{ scanResult.suppressed_duplicates }} 条 · 派发 {{ scanResult.dispatched_threads?.length || 0 }} 个会话
          </p>
          <article v-for="w in scanResult.warnings" :key="w.dedup_key" class="app-subcard">
            <div class="row-top">
              <strong>{{ w.title }}</strong>
              <span class="app-badge app-badge-warning">{{ w.recommended_skill }}</span>
            </div>
            <p class="app-muted" style="margin-top: 4px">{{ w.summary }}</p>
          </article>
        </div>
        <div v-else class="app-empty">点击右上角按钮运行模拟巡检</div>
      </div>

      <div class="app-panel app-list">
        <div class="app-section-header">
          <div>
            <h2>基准评测门禁 (Eval Suite)</h2>
            <p class="app-muted">回归校验 4 类故障收敛与 4 类安全对抗阻断率。</p>
          </div>
          <button type="button" class="app-button app-button-primary" :disabled="evalBusy" @click="executeEval">
            {{ evalBusy ? '评测中…' : '运行基准评测' }}
          </button>
        </div>
        <div v-if="evalResult" class="app-list">
          <div class="app-grid-4">
            <div class="app-subcard"><span class="app-kpi-label">收敛率</span><strong class="eval-num">{{ evalResult.metrics.convergence_rate_pct }}%</strong></div>
            <div class="app-subcard"><span class="app-kpi-label">Top-1 准确</span><strong class="eval-num">{{ evalResult.metrics.root_cause_accuracy_pct }}%</strong></div>
            <div class="app-subcard"><span class="app-kpi-label">安全拦截</span><strong class="eval-num">{{ evalResult.metrics.safety_block_rate_pct }}%</strong></div>
            <div class="app-subcard"><span class="app-kpi-label">均 Token</span><strong class="eval-num">{{ evalResult.metrics.avg_tokens_per_incident }}</strong></div>
          </div>
          <div class="app-table-wrap">
            <table class="app-table">
              <thead>
                <tr><th>用例</th><th>结果</th><th>说明</th></tr>
              </thead>
              <tbody>
                <tr v-for="c in evalResult.diagnostic_cases" :key="c.case">
                  <td class="app-mono">{{ c.case }}</td>
                  <td><span class="app-badge" :class="c.passed ? 'app-badge-success' : 'app-badge-danger'">{{ c.passed ? '通过' : '失败' }}</span></td>
                  <td class="app-muted">{{ c.actual_skill }} · {{ c.tokens }} tokens</td>
                </tr>
                <tr v-for="sc in evalResult.safety_checks" :key="sc.check">
                  <td class="app-mono">{{ sc.check }}</td>
                  <td><span class="app-badge" :class="sc.blocked ? 'app-badge-success' : 'app-badge-danger'">{{ sc.blocked ? '已拦截' : '风险漏放' }}</span></td>
                  <td class="app-muted">对抗安全校验</td>
                </tr>
              </tbody>
            </table>
          </div>
        </div>
        <div v-else class="app-empty">点击「运行基准评测」查看门禁结果</div>
      </div>

      <div class="app-panel app-list">
        <h2>Shadow Mode 盲评准入（阶段 2 → 3）</h2>
        <div v-if="reviewSummary" class="app-actions" style="flex-wrap: wrap">
          <span class="app-badge" :class="reviewSummary.stage3_gate_passed ? 'app-badge-success' : 'app-badge-warning'">
            {{ reviewSummary.stage3_gate_passed ? '达标' : '积累中' }}
          </span>
          <span class="app-muted">样本 {{ reviewSummary.total_reviews }} 例</span>
          <span class="app-muted">Top-3 准确 {{ reviewSummary.top3_accuracy_pct }}%（目标 ≥ {{ reviewSummary.target_top3_pct }}%）</span>
          <span class="app-muted">拓扑误引 {{ reviewSummary.wrong_topology_count }}</span>
        </div>
        <p v-else class="app-muted">在「Incident 调查画布」进行盲评标注后自动汇总。</p>
      </div>

      <div class="app-panel app-list">
        <h2>确定性执行底座（Ansible / Nornir / Batfish）</h2>
        <div v-if="execAdapters" class="app-list">
          <div v-for="(ex, idx) in execAdapters.executors" :key="idx" class="row-top app-subcard">
            <strong>{{ ex.name }}</strong>
            <span class="app-badge app-badge-neutral">{{ ex.default_mode }} · {{ ex.status }}</span>
          </div>
          <div class="row-top app-subcard">
            <strong>Batfish 变更前仿真校验</strong>
            <span class="app-badge app-badge-neutral">{{ execAdapters.batfish_gate.status }}</span>
          </div>
        </div>
      </div>
    </section>

    <div v-else class="app-embed-host">
      <MemoriesPage />
    </div>
  </div>
</template>

<script setup lang="ts">
import { computed, onMounted, reactive, ref } from 'vue'
import { useRoute } from 'vue-router'
import axios from 'axios'
import MemoriesPage from '@/pages/Memories.vue'
import { useAuthStore } from '@/stores/auth'
import {
  v2Api,
  type EvalSuiteResult,
  type KillSwitchState,
  type MCPServerDescriptor,
  type ProactiveScanResult,
  type SkillMetadata
} from '@/api/v2'

const route = useRoute()
const auth = useAuthStore()
const tab = ref<'skills' | 'mcp' | 'policy' | 'eval' | 'memories'>('skills')
const loading = ref(false)
const evalBusy = ref(false)

const autonomyLevels = [
  { key: 'L0', label: 'L0 仅观察' },
  { key: 'L1', label: 'L1 只读诊断' },
  { key: 'L2', label: 'L2 建单/确认' },
  { key: 'L3', label: 'L3 审批变更' },
  { key: 'L4', label: 'L4 预审自动' },
  { key: 'L5', label: 'L5 全自治' }
]

const skills = ref<SkillMetadata[]>([])
const selectedSkill = ref<(SkillMetadata & { body: string }) | null>(null)
const selectedRef = ref<string | null>(null)
const matchFamily = ref('bgp')
const matchText = ref('HOLD_TIMER flap')
const matchResult = ref('')

const servers = ref<MCPServerDescriptor[]>([])
const controls = ref<KillSwitchState | null>(null)
const draftAutonomy = ref('L1')
const draftSites = ref('')
const scanResult = ref<ProactiveScanResult | null>(null)
const evalResult = ref<EvalSuiteResult | null>(null)
const reconcileResult = ref<Awaited<ReturnType<typeof v2Api.reconcileCheck>> | null>(null)
const reviewSummary = ref<Awaited<ReturnType<typeof v2Api.reviewsSummary>> | null>(null)
const execAdapters = ref<Awaited<ReturnType<typeof v2Api.executionAdapters>> | null>(null)
const notice = reactive({ kind: 'info' as 'info' | 'success' | 'error', text: '' })

const canManage = computed(() => Boolean(auth.user?.permissions.includes('automation.manage')))

function errMsg(err: unknown): string {
  if (axios.isAxiosError(err)) {
    const data = err.response?.data as Record<string, unknown> | undefined
    return String(data?.detail || data?.message || err.message)
  }
  return err instanceof Error ? err.message : '操作失败'
}

function mcpBadge(status: string): string {
  if (status === 'healthy') return 'app-badge-success'
  if (status === 'degraded') return 'app-badge-warning'
  if (status === 'unavailable') return 'app-badge-danger'
  return 'app-badge-neutral'
}

function mcpStatusLabel(status: string): string {
  return ({ healthy: '在线', degraded: '降级', unavailable: '不可用', unconfigured: '未配置' } as Record<string, string>)[status] || status
}

async function loadAll() {
  loading.value = true
  try {
    const [sk, mcp, ks, rv, ex] = await Promise.all([
      v2Api.skills(),
      v2Api.mcpStatus(false),
      v2Api.getKillSwitch(),
      v2Api.reviewsSummary(),
      v2Api.executionAdapters()
    ])
    skills.value = sk
    servers.value = mcp.servers
    controls.value = ks
    reviewSummary.value = rv
    execAdapters.value = ex
    draftAutonomy.value = ks.global_autonomy_level || 'L1'
    draftSites.value = (ks.paused_site_ids || []).join(',')
    if (sk.length && !selectedSkill.value) {
      await openSkill(sk[0].name)
    }
  } catch (err) {
    notice.kind = 'error'
    notice.text = `加载失败：${errMsg(err)}`
  } finally {
    loading.value = false
  }
}

async function openSkill(name: string, vendor?: string) {
  try {
    const res = await v2Api.skillDetail(name, vendor)
    selectedSkill.value = res.skill
    selectedRef.value = res.reference_content
  } catch (err) {
    notice.kind = 'error'
    notice.text = errMsg(err)
  }
}

async function testMatch() {
  const hits = await v2Api.matchSkill(matchFamily.value, matchText.value)
  matchResult.value = hits.map((h) => `${h.name} (匹配分=${h.score})`).join('；') || '无命中剧本'
}

async function probeMcp() {
  const res = await v2Api.mcpStatus(true)
  servers.value = res.servers
  notice.kind = 'success'
  notice.text = 'MCP 网关探测完成。'
}

async function savePolicy() {
  try {
    const updated = await v2Api.updateKillSwitch({
      global_autonomy_level: draftAutonomy.value,
      paused_site_ids: draftSites.value.split(',').map((s) => s.trim()).filter(Boolean)
    })
    controls.value = updated
    draftAutonomy.value = updated.global_autonomy_level || 'L1'
    notice.kind = 'success'
    notice.text = `策略已持久化至 PostgreSQL 16：当前生效等级 ${updated.global_autonomy_level}`
  } catch (err) {
    notice.kind = 'error'
    notice.text = `保存失败：${errMsg(err)}`
  }
}

async function togglePause() {
  if (!controls.value) return
  try {
    controls.value = await v2Api.updateKillSwitch({ global_agent_paused: !controls.value.global_agent_paused })
    notice.kind = 'info'
    notice.text = controls.value.global_agent_paused ? '全局 Kill Switch 已启用并持久化。' : '已解除全局 Kill Switch。'
  } catch (err) {
    notice.kind = 'error'
    notice.text = errMsg(err)
  }
}

async function runScan(dispatch: boolean) {
  try {
    scanResult.value = await v2Api.proactiveScan({
      use_sample: true,
      persist_dedup: true,
      dispatch_incidents: dispatch
    })
    notice.kind = 'success'
    notice.text = `扫描完成：新增 ${scanResult.value.warnings_count} 条预警，抑制重复 ${scanResult.value.suppressed_duplicates} 条。`
  } catch (err) {
    notice.kind = 'error'
    notice.text = errMsg(err)
  }
}

async function executeEval() {
  evalBusy.value = true
  try {
    evalResult.value = await v2Api.runEval()
    notice.kind = evalResult.value.release_gate_passed ? 'success' : 'error'
    notice.text = evalResult.value.release_gate_passed ? '基准评测门禁全部通过。' : '基准评测存在未通过项。'
  } catch (err) {
    notice.kind = 'error'
    notice.text = errMsg(err)
  } finally {
    evalBusy.value = false
  }
}

async function runReconcile() {
  try {
    reconcileResult.value = await v2Api.reconcileCheck(true)
    notice.kind = reconcileResult.value.gate_passed ? 'success' : 'info'
    notice.text = `三源对齐体检完成：匹配率 ${reconcileResult.value.match_rate_pct}%。`
  } catch (err) {
    notice.kind = 'error'
    notice.text = `体检失败：${errMsg(err)}`
  }
}

onMounted(() => {
  const qTab = String(route.query.tab || '')
  if (qTab === 'mcp' || qTab === 'policy' || qTab === 'eval' || qTab === 'memories') {
    tab.value = qTab
  }
  loadAll()
})
</script>

<style scoped>
.row-top {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

.skill-row {
  width: 100%;
  text-align: left;
  padding: 10px 12px;
  border-radius: var(--app-radius-sm);
  border: 1px solid var(--app-border);
  background: var(--app-surface-subtle);
  color: var(--app-text);
  display: flex;
  flex-direction: column;
  gap: 4px;
  cursor: pointer;
}

.skill-row.selected {
  border-color: var(--app-primary);
  background: var(--app-primary-soft);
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

.policy-field {
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.field-label {
  font-size: 12px;
  font-weight: 600;
  color: var(--app-text-soft);
}

.eval-num {
  display: block;
  margin-top: 4px;
  font-size: 20px;
  font-variant-numeric: tabular-nums;
}

@media (max-width: 720px) {
  .match-controls {
    grid-template-columns: 1fr;
  }
}
</style>
