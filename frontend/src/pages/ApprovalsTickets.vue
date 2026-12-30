<template>
  <div class="app-page">
    <header class="app-page-header">
      <div class="app-page-copy">
        <h1>审批与工单</h1>
        <p>统一复核待批准的排障预案、签发 IM 审批卡片（企微 / 钉钉 / 飞书）、同步外部 ITSM 与跟踪本地工单。</p>
      </div>
      <div class="app-actions">
        <button type="button" class="app-button app-button-secondary" :disabled="loading" @click="loadData">
          {{ loading ? '刷新中…' : '刷新' }}
        </button>
      </div>
    </header>

    <div v-if="notice.text" class="app-banner" :class="`app-banner-${notice.kind}`" role="status">
      <span>{{ notice.text }}</span>
      <button type="button" class="app-banner-close" aria-label="关闭提示" @click="notice.text = ''">×</button>
    </div>

    <nav class="app-tabs" aria-label="审批与工单视图">
      <button type="button" class="app-tab" :class="{ active: tab === 'v2' }" @click="tab = 'v2'">
        待审批会话
        <span class="app-badge" :class="waitingIncidents.length ? 'app-badge-warning' : 'app-badge-neutral'">
          {{ waitingIncidents.length }}
        </span>
      </button>
      <button type="button" class="app-tab" :class="{ active: tab === 'fabric' }" @click="tab = 'fabric'">
        冻结变更预案
      </button>
      <button type="button" class="app-tab" :class="{ active: tab === 'tickets' }" @click="tab = 'tickets'">
        本地工单
      </button>
    </nav>

    <section v-if="tab === 'v2'" class="app-list">
      <div class="app-panel">
        <div class="app-section-header">
          <div>
            <h2>待人工复核的排障预案</h2>
            <p class="app-muted">强制双人职责分离：审批人不能与会话发起人为同一账号。</p>
          </div>
        </div>
        <div v-if="!waitingIncidents.length" class="app-empty">
          <p>当前没有待审批的会话</p>
          <router-link to="/v2" class="app-button app-button-primary">前往 Incident 调查画布</router-link>
        </div>
        <div v-else class="app-divider-list" style="margin-top: 12px">
          <article v-for="inc in waitingIncidents" :key="inc.thread_id" class="approval-row">
            <div class="row-top">
              <div class="title-line">
                <strong>{{ inc.state.title || inc.thread_id }}</strong>
                <span class="app-badge app-badge-warning">待审批</span>
              </div>
              <span class="app-mono app-muted">{{ inc.thread_id }}</span>
            </div>
            <p class="app-muted app-mono">
              发起人 {{ inc.state.initiator_name }} (ID={{ inc.state.initiator_id }}) · 预案指纹 {{ String(inc.interrupts[0]?.plan_hash || '').slice(0, 16) }}…
            </p>
            <div class="action-bar">
              <button type="button" class="app-button app-button-primary" @click="decide(inc.thread_id, 'approved')">批准预演</button>
              <button type="button" class="app-button app-button-danger" @click="decide(inc.thread_id, 'rejected')">驳回</button>
              <span class="bar-sep" aria-hidden="true"></span>
              <select v-model="imChannel" class="app-select compact-select" aria-label="选择 IM 渠道">
                <option value="wecom">企业微信</option>
                <option value="dingtalk">钉钉</option>
                <option value="feishu">飞书</option>
              </select>
              <button type="button" class="app-button app-button-secondary" @click="previewImCard(inc.thread_id)">生成审批卡片</button>
              <button type="button" class="app-button app-button-secondary" @click="syncTicket(inc.thread_id, 'jira')">同步 Jira</button>
              <button type="button" class="app-button app-button-secondary" @click="syncTicket(inc.thread_id, 'servicenow')">同步 ServiceNow</button>
            </div>
          </article>
        </div>
      </div>

      <div v-if="cardPreview" class="app-panel">
        <div class="app-section-header">
          <div>
            <h2>IM 审批卡片载荷（{{ channelLabel(cardPreview.channel) }}）</h2>
            <p class="app-muted">一次性审批令牌仅以 SHA-256 哈希落库，回调走 HMAC-SHA256 验签与 300s 时间窗防重放；有效期至 {{ cardPreview.expires_at }}。</p>
          </div>
          <button type="button" class="app-button app-button-secondary" @click="cardPreview = null">收起</button>
        </div>
        <pre class="app-code-box" style="margin-top: 10px">{{ JSON.stringify(cardPreview.card_payload, null, 2) }}</pre>
      </div>

      <div class="app-panel">
        <h2>工单与审批渠道接入状态</h2>
        <div class="app-grid-2" style="margin-top: 12px">
          <div class="channel-group">
            <h3>工单端口</h3>
            <ul class="status-list">
              <li v-for="(it, idx) in adapters?.tickets || []" :key="`tk-${idx}`">
                <span>{{ it.name }}</span>
                <span class="app-badge" :class="adapterBadgeClass(String(it.status))">
                  {{ it.phase }} · {{ adapterStatusLabel(String(it.status)) }}
                </span>
              </li>
            </ul>
          </div>
          <div class="channel-group">
            <h3>审批与通知渠道</h3>
            <ul class="status-list">
              <li v-for="(it, idx) in adapters?.approval_channels || []" :key="`ch-${idx}`">
                <span>{{ it.name }}</span>
                <span class="app-badge" :class="adapterBadgeClass(String(it.status))">
                  {{ it.phase }} · {{ adapterStatusLabel(String(it.status)) }}
                </span>
              </li>
            </ul>
          </div>
        </div>
      </div>
    </section>

    <div v-else-if="tab === 'fabric'" class="app-embed-host">
      <FabricPage />
    </div>
    <div v-else class="app-embed-host">
      <TicketsPage />
    </div>
  </div>
</template>

<script setup lang="ts">
import { computed, onMounted, reactive, ref } from 'vue'
import axios from 'axios'
import FabricPage from '@/pages/Fabric.vue'
import TicketsPage from '@/pages/Tickets.vue'
import { v2Api, type V2Incident, type V2Overview } from '@/api/v2'

const tab = ref<'v2' | 'fabric' | 'tickets'>('v2')
const loading = ref(false)
const incidents = ref<V2Incident[]>([])
const adapters = ref<V2Overview['adapters'] | null>(null)
const imChannel = ref<'wecom' | 'dingtalk' | 'feishu'>('feishu')
const cardPreview = ref<{ channel: string; callback_path: string; expires_at: string; card_payload: Record<string, unknown> } | null>(null)
const notice = reactive({ kind: 'info' as 'info' | 'success' | 'error', text: '' })

const waitingIncidents = computed(() => incidents.value.filter((i) => i.status === 'waiting_human' && i.interrupts.length))

function errMsg(err: unknown): string {
  if (axios.isAxiosError(err)) {
    const data = err.response?.data as Record<string, unknown> | undefined
    return String(data?.detail || data?.message || err.message)
  }
  return err instanceof Error ? err.message : '请求失败'
}

function channelLabel(ch: string): string {
  return ({ wecom: '企业微信', dingtalk: '钉钉', feishu: '飞书' } as Record<string, string>)[ch] || ch
}

function adapterStatusLabel(status: string): string {
  return ({ active: '已启用', ready_unconfigured: '就绪待配置', planned: '规划中' } as Record<string, string>)[status] || status
}

function adapterBadgeClass(status: string): string {
  if (status === 'active') return 'app-badge-success'
  if (status === 'ready_unconfigured') return 'app-badge-primary'
  return 'app-badge-neutral'
}

async function loadData() {
  loading.value = true
  try {
    const [ov, inc] = await Promise.all([v2Api.overview(), v2Api.listIncidents()])
    adapters.value = ov.adapters
    incidents.value = inc
  } catch (err) {
    notice.kind = 'error'
    notice.text = `加载失败：${errMsg(err)}`
  } finally {
    loading.value = false
  }
}

async function decide(threadId: string, decision: 'approved' | 'rejected') {
  try {
    await v2Api.resumeIncident(threadId, { decision, dry_run: true, comment: '审批中心操作' })
    notice.kind = 'success'
    notice.text = `已提交「${decision === 'approved' ? '批准' : '驳回'}」：${threadId}`
    await loadData()
  } catch (err) {
    notice.kind = 'error'
    notice.text = `审批被拦截：${errMsg(err)}`
  }
}

async function previewImCard(threadId: string) {
  try {
    cardPreview.value = await v2Api.issueImCard(imChannel.value, threadId)
    notice.kind = 'success'
    notice.text = `已签发${channelLabel(imChannel.value)}一次性审批卡片。`
  } catch (err) {
    notice.kind = 'error'
    notice.text = `生成审批卡片失败：${errMsg(err)}`
  }
}

async function syncTicket(threadId: string, provider: 'jira' | 'servicenow') {
  try {
    const res = await v2Api.syncItsm(threadId, provider)
    notice.kind = res.itsm.status === 'created' ? 'success' : 'info'
    notice.text = `${provider === 'jira' ? 'Jira' : 'ServiceNow'} 同步状态：${String(res.itsm.status)}（NetBox Branching=${String(res.netbox_branching.mode)}）`
  } catch (err) {
    notice.kind = 'error'
    notice.text = `外部工单同步失败：${errMsg(err)}`
  }
}

onMounted(loadData)
</script>

<style scoped>
.approval-row {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.row-top,
.title-line,
.action-bar {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

.row-top {
  justify-content: space-between;
}

.bar-sep {
  width: 1px;
  height: 20px;
  background: var(--app-border);
  margin: 0 4px;
}

.compact-select {
  width: auto;
  min-width: 112px;
}

.channel-group {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.channel-group h3 {
  font-size: 13px;
  color: var(--app-text-soft);
}

.status-list {
  list-style: none;
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.status-list li {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  padding: 8px 10px;
  border-radius: var(--app-radius-sm);
  background: var(--app-surface-subtle);
  border: 1px solid var(--app-border);
  font-size: 13px;
}

@media (max-width: 720px) {
  .bar-sep {
    display: none;
  }

  .compact-select {
    width: 100%;
  }
}
</style>
