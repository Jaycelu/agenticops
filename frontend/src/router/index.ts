import { createRouter, createWebHistory, RouteRecordRaw } from 'vue-router'
import Layout from '@/components/Layout.vue'
import { useAuthStore } from '@/stores/auth'

const routes: RouteRecordRaw[] = [
  {
    path: '/login',
    name: 'Login',
    component: () => import('@/pages/Login.vue'),
    meta: { public: true }
  },
  {
    path: '/auth/callback',
    name: 'AuthCallback',
    component: () => import('@/pages/Login.vue'),
    meta: { public: true }
  },
  {
    path: '/',
    component: Layout,
    children: [
      // 5 core AI Canvas pages (PRD v2.0 §5)
      {
        path: '',
        name: 'Dashboard',
        component: () => import('@/pages/Dashboard/Home.vue')
      },
      {
        path: 'dashboard',
        redirect: '/'
      },
      {
        path: 'v2',
        name: 'CommandCenterV2',
        component: () => import('@/pages/CommandCenterV2.vue')
      },
      {
        path: 'approvals-tickets',
        name: 'ApprovalsTickets',
        component: () => import('@/pages/ApprovalsTickets.vue')
      },
      {
        path: 'skills-policy',
        name: 'SkillsPolicy',
        component: () => import('@/pages/SkillsPolicy.vue')
      },
      {
        path: 'system-audit',
        name: 'SystemAudit',
        component: () => import('@/pages/SystemAudit.vue')
      },
      // Retired observation UIs redirect cleanly to MCPHub deep-link hub
      { path: 'assets', redirect: '/skills-policy?tab=mcp' },
      { path: 'logs', redirect: '/skills-policy?tab=mcp' },
      { path: 'zabbix', redirect: '/skills-policy?tab=mcp' },
      // Legacy sub-routes preserved as direct links during Shadow Mode
      { path: 'alerts', redirect: '/events' },
      {
        path: 'events',
        name: 'Events',
        component: () => import('@/pages/Events.vue')
      },
      {
        path: 'cases',
        name: 'Cases',
        component: () => import('@/pages/Cases.vue')
      },
      {
        path: 'agents',
        name: 'Agents',
        component: () => import('@/pages/Agents.vue')
      },
      {
        path: 'memories',
        name: 'Memories',
        component: () => import('@/pages/Memories.vue')
      },
      {
        path: 'fabric',
        name: 'Fabric',
        component: () => import('@/pages/Fabric.vue')
      },
      {
        path: 'tickets',
        name: 'Tickets',
        component: () => import('@/pages/Tickets.vue')
      },
      {
        path: 'settings',
        name: 'Settings',
        component: () => import('@/pages/Settings.vue')
      },
      {
        path: 'identity',
        name: 'IdentityAdmin',
        component: () => import('@/pages/IdentityAdmin.vue')
      },
      {
        path: 'webhooks',
        name: 'Webhooks',
        component: () => import('@/pages/Webhooks.vue')
      }
    ]
  }
]

const router = createRouter({
  history: createWebHistory(),
  routes
})

router.beforeEach(async (to) => {
  if (to.meta.public) return true
  const auth = useAuthStore()
  if (await auth.initialize()) return true
  return { name: 'Login', query: { redirect: to.fullPath } }
})

export default router
