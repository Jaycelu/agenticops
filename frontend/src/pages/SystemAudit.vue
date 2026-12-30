<template>
  <div class="app-page">
    <header class="app-page-header">
      <div class="app-page-copy">
        <h1>系统与审计</h1>
        <p>查看不可篡改的 SHA-256 安全审计链，管理身份源与 RBAC 角色，维护出站 Webhook。</p>
      </div>
      <div class="app-actions">
        <router-link to="/settings" class="app-button app-button-secondary">集成参数设置</router-link>
      </div>
    </header>

    <nav class="app-tabs" aria-label="系统与审计视图">
      <button type="button" class="app-tab" :class="{ active: tab === 'audit' }" @click="tab = 'audit'">
        安全审计链
      </button>
      <button v-if="canIdentities" type="button" class="app-tab" :class="{ active: tab === 'identity' }" @click="tab = 'identity'">
        身份与权限
      </button>
      <button v-if="canWebhooks" type="button" class="app-tab" :class="{ active: tab === 'webhooks' }" @click="tab = 'webhooks'">
        Webhook 出站
      </button>
    </nav>

    <section v-if="tab === 'audit'" class="app-panel app-list">
      <div class="app-section-header">
        <div>
          <h2>安全审计记录</h2>
          <p class="app-muted">每条记录通过 previous_event_hash 串接成防篡改哈希链。</p>
        </div>
        <button type="button" class="app-button app-button-secondary" @click="loadAudit">刷新</button>
      </div>
      <div v-if="auditError" class="app-banner app-banner-warning">{{ auditError }}</div>
      <div v-else-if="events.length" class="app-table-wrap">
        <table class="app-table">
          <thead>
            <tr>
              <th>ID</th>
              <th>事件类型</th>
              <th>结果</th>
              <th>目标对象</th>
              <th>哈希指纹</th>
              <th>时间</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="ev in events" :key="ev.id">
              <td class="app-mono">{{ ev.id }}</td>
              <td class="app-mono">{{ ev.event_type }}</td>
              <td>
                <span class="app-badge" :class="ev.outcome === 'success' ? 'app-badge-success' : 'app-badge-danger'">
                  {{ ev.outcome === 'success' ? '成功' : ev.outcome === 'denied' ? '拒绝' : ev.outcome }}
                </span>
              </td>
              <td class="app-mono">{{ ev.target_type }}:{{ ev.target_id }}</td>
              <td class="app-mono">{{ ev.event_hash.slice(0, 12) }}…</td>
              <td class="app-mono app-muted">{{ formatTs(ev.created_at) }}</td>
            </tr>
          </tbody>
        </table>
      </div>
      <div v-else class="app-empty">暂无审计记录</div>
    </section>

    <div v-else-if="tab === 'identity'" class="app-embed-host">
      <IdentityAdminPage />
    </div>
    <div v-else class="app-embed-host">
      <WebhooksPage />
    </div>
  </div>
</template>

<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import axios from 'axios'
import IdentityAdminPage from '@/pages/IdentityAdmin.vue'
import WebhooksPage from '@/pages/Webhooks.vue'
import { useAuthStore } from '@/stores/auth'
import { v2Api, type AuditEventItem } from '@/api/v2'

const auth = useAuthStore()
const tab = ref<'audit' | 'identity' | 'webhooks'>('audit')
const events = ref<AuditEventItem[]>([])
const auditError = ref('')

const canIdentities = computed(() => Boolean(auth.user?.permissions.includes('identities.manage')))
const canWebhooks = computed(() => Boolean(auth.user?.permissions.includes('webhooks.manage')))

function formatTs(raw: string | null): string {
  if (!raw) return '-'
  return new Date(raw).toLocaleString('zh-CN')
}

async function loadAudit() {
  auditError.value = ''
  try {
    events.value = await v2Api.auditEvents(40)
  } catch (err) {
    auditError.value = axios.isAxiosError(err) && err.response?.status === 403
      ? '当前账号缺少 audit.read 权限，请使用管理员账号查看审计链。'
      : '加载审计链失败，请稍后重试。'
  }
}

onMounted(loadAudit)
</script>
