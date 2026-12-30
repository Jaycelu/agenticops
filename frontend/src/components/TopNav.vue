<template>
  <aside class="sidebar-nav" aria-label="主导航">
    <div class="nav-logo">
      <div class="nav-brand-left">
        <img src="/agenticops.jpg" alt="AgenticOps" class="logo-icon" />
        <div class="brand-copy">
          <strong>AgenticOps</strong>
          <span>智能运维控制台</span>
        </div>
      </div>
      <div class="mobile-actions">
        <button
          type="button"
          class="theme-toggle mobile-icon-btn"
          :aria-label="currentTheme === 'dark' ? '切换为浅色主题' : '切换为暗色主题'"
          :aria-pressed="currentTheme === 'dark'"
          @click="toggleTheme"
        >
          <Sun v-if="currentTheme === 'dark'" :size="16" />
          <Moon v-else :size="16" />
        </button>
        <button type="button" class="logout-button mobile-logout-btn" @click="logout">退出</button>
      </div>
    </div>

    <div class="nav-sections">
      <div class="nav-section" v-for="section in navSections" :key="section.title">
        <span class="section-title">{{ section.title }}</span>
        <nav class="nav-menu" :aria-label="section.title">
          <router-link
            v-for="item in section.items"
            :key="item.path"
            :to="item.path"
            class="nav-item"
            exact-active-class="active"
          >
            <component :is="item.icon" :size="18" />
            <div class="nav-copy">
              <span>{{ item.label }}</span>
            </div>
          </router-link>
        </nav>
      </div>
    </div>

    <div class="sidebar-foot">
      <div class="user-row">
        <span class="user-avatar" aria-hidden="true">{{ userInitial }}</span>
        <div class="user-copy">
          <strong>{{ auth.user?.display_name || auth.user?.username }}</strong>
          <p>{{ auth.user?.roles.join(' / ') || '已认证用户' }}</p>
        </div>
      </div>
      <button
        type="button"
        class="theme-toggle"
        :aria-label="currentTheme === 'dark' ? '切换为浅色主题' : '切换为暗色主题'"
        :aria-pressed="currentTheme === 'dark'"
        @click="toggleTheme"
      >
        <Sun v-if="currentTheme === 'dark'" :size="14" />
        <Moon v-else :size="14" />
        <span>{{ currentTheme === 'dark' ? '浅色模式' : '暗色模式' }}</span>
      </button>
      <button type="button" class="logout-button" @click="logout">退出登录</button>
      <span class="sidebar-version">{{ appVersion }}</span>
    </div>
  </aside>
</template>

<script setup lang="ts">
import { computed } from 'vue'
import { useRouter } from 'vue-router'
import { useAuthStore } from '@/stores/auth'
import { currentTheme, toggleTheme } from '@/utils/theme'
import packageJson from '../../package.json'
import {
  Activity,
  Brain,
  House,
  Moon,
  ShieldCheck,
  Sun,
  Ticket
} from 'lucide-vue-next'

type NavItem = {
  path: string
  label: string
  icon: typeof House
  permission?: string
}

type NavSection = { title: string; items: NavItem[] }

const rawNavSections: NavSection[] = [
  {
    title: '智能运维中心',
    items: [
      { path: '/', label: '值班驾驶舱', icon: House },
      { path: '/v2', label: 'Incident 调查画布', icon: Brain },
      { path: '/approvals-tickets', label: '审批与工单', icon: Ticket },
      { path: '/skills-policy', label: 'Skills & 策略', icon: Activity },
      { path: '/system-audit', label: '系统与审计', icon: ShieldCheck }
    ]
  }
]

const auth = useAuthStore()
const router = useRouter()
const userInitial = computed(() => (auth.user?.display_name || auth.user?.username || 'U').slice(0, 1).toUpperCase())
const navSections = computed(() => rawNavSections.map((section) => ({
  ...section,
  items: section.items.filter((item) => !item.permission || auth.user?.permissions.includes(item.permission))
})).filter((section) => section.items.length > 0))

async function logout() {
  await auth.logout()
  await router.replace({ name: 'Login' })
}

const appVersion = `v${packageJson.version}`
</script>

<style scoped>
.sidebar-nav {
  position: sticky;
  top: 0;
  width: 232px;
  height: 100vh;
  flex: 0 0 232px;
  min-height: 100vh;
  overflow-y: auto;
  color: var(--app-text);
  background: var(--app-surface);
  border-right: 1px solid var(--app-border);
  padding: 18px 12px 14px;
  display: flex;
  flex-direction: column;
  gap: 16px;
}

.nav-logo {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  padding: 2px 8px 16px;
  border-bottom: 1px solid var(--app-border);
}

.nav-brand-left {
  display: flex;
  align-items: center;
  gap: 10px;
  min-width: 0;
}

.mobile-actions {
  display: none;
  align-items: center;
  gap: 8px;
}

.nav-logo strong {
  display: block;
  font-size: 16px;
  line-height: 1.2;
  color: var(--app-text);
}

.brand-copy span {
  display: block;
  margin-top: 3px;
  color: var(--app-text-muted);
  font-size: 12px;
}

.logo-icon {
  width: 34px;
  height: 34px;
  border: 1px solid var(--app-border);
  border-radius: 6px;
}

.nav-sections {
  display: flex;
  flex: 1;
  flex-direction: column;
  gap: 16px;
}

.theme-toggle {
  display: inline-flex;
  min-height: 36px;
  padding: 6px 10px;
  align-items: center;
  justify-content: center;
  gap: 6px;
  color: var(--app-text-soft);
  background: transparent;
  border: 1px solid var(--app-border);
  border-radius: 6px;
  font-size: 12px;
  cursor: pointer;
  transition: color 0.16s ease, border-color 0.16s ease, background 0.16s ease;
}

.theme-toggle:hover {
  color: var(--app-text);
  background: var(--app-surface-subtle);
  border-color: var(--app-border-strong);
}

.logout-button {
  min-height: 36px;
  padding: 6px 10px;
  color: var(--app-text-soft);
  background: transparent;
  border: 1px solid var(--app-border);
  border-radius: 6px;
  font-size: 12px;
  cursor: pointer;
  transition: color 0.16s ease, border-color 0.16s ease, background 0.16s ease;
}

.logout-button:hover {
  color: var(--app-text);
  background: var(--app-surface-subtle);
  border-color: var(--app-border-strong);
}

.nav-section {
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.section-title {
  padding: 0 10px;
  color: var(--app-text-muted);
  font-size: 11px;
  font-weight: 600;
  letter-spacing: 0.04em;
}

.nav-menu {
  display: flex;
  flex-direction: column;
  gap: 2px;
}

.nav-item {
  display: flex;
  min-height: 42px;
  align-items: center;
  gap: 9px;
  padding: 9px 10px;
  color: var(--app-text-soft);
  text-decoration: none;
  border: 1px solid transparent;
  border-radius: 6px;
  font-size: 14px;
  font-weight: 500;
  position: relative;
  transition: background 0.16s ease, color 0.16s ease;
}

.nav-copy {
  display: flex;
  flex-direction: column;
  gap: 3px;
  min-width: 0;
}

.nav-item:hover {
  color: var(--app-text);
  background: var(--app-surface-subtle);
}

.nav-item.active {
  color: var(--app-primary-text);
  background: var(--app-primary-soft);
  border-color: var(--app-primary-border);
  font-weight: 600;
}

.nav-item.active::after {
  content: '';
  position: absolute;
  left: 0;
  top: 8px;
  bottom: 8px;
  width: 3px;
  background: var(--app-primary);
  border-radius: 2px;
}

.sidebar-foot {
  display: grid;
  gap: 10px;
  padding: 12px 8px 0;
  border-top: 1px solid var(--app-border);
}

.user-row {
  display: flex;
  min-width: 0;
  align-items: center;
  gap: 9px;
}

.user-avatar {
  display: inline-flex;
  width: 30px;
  height: 30px;
  flex: 0 0 30px;
  align-items: center;
  justify-content: center;
  color: var(--app-primary-text);
  background: var(--app-primary-soft);
  border: 1px solid var(--app-primary-border);
  border-radius: 50%;
  font-size: 12px;
  font-weight: 700;
}

.user-copy {
  min-width: 0;
}

.user-copy strong,
.user-copy p {
  display: block;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.user-copy strong {
  color: var(--app-text);
  font-size: 13px;
}

.user-copy p {
  margin-top: 2px;
  color: var(--app-text-muted);
  font-size: 11px;
}

.sidebar-version {
  color: var(--app-text-muted);
  font-size: 12px;
  text-align: center;
}

@media (max-width: 980px) {
  .sidebar-nav {
    position: static;
    width: 100%;
    height: auto;
    flex-basis: auto;
    min-height: auto;
    overflow: visible;
    padding: 12px;
    gap: 10px;
  }

  .nav-logo {
    padding: 0 4px 10px;
  }

  .mobile-actions {
    display: flex;
    flex-shrink: 0;
  }

  .mobile-icon-btn,
  .mobile-logout-btn {
    min-width: 44px;
    min-height: 44px;
    padding: 8px 12px;
  }

  .nav-sections {
    display: block;
    overflow-x: auto;
    white-space: nowrap;
    scrollbar-width: none;
  }

  .nav-sections::-webkit-scrollbar {
    display: none;
  }

  .nav-section {
    display: inline-flex;
    margin-right: 12px;
    vertical-align: top;
  }

  .section-title {
    display: none;
  }

  .nav-menu {
    flex-direction: row;
  }

  .nav-item {
    min-height: 44px;
    padding: 8px 12px;
  }

  .nav-item.active::after {
    inset: auto 8px 0;
    width: auto;
    height: 3px;
  }

  .sidebar-foot {
    display: flex;
    align-items: center;
    justify-content: space-between;
    padding: 8px 4px 0;
  }

  .sidebar-foot .theme-toggle,
  .sidebar-foot .logout-button,
  .sidebar-foot .sidebar-version {
    display: none;
  }
}
</style>
