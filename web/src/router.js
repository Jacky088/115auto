import { createRouter, createWebHashHistory } from 'vue-router'
import { api, isLoggedInFlag } from './api'

const routes = [
  { path: '/login', component: () => import('./views/Login.vue'), meta: { public: true } },
  {
    path: '/', component: () => import('./components/Layout.vue'),
    children: [
      { path: '', redirect: '/dashboard' },
      { path: 'dashboard', component: () => import('./views/Dashboard.vue') },
      { path: 'files', component: () => import('./views/Files.vue') },
      { path: 'channels', redirect: '/account' },
      { path: 'subscriptions', component: () => import('./views/Subscriptions.vue') },
      { path: 'dirs', component: () => import('./views/Dirs.vue') },
      { path: 'media', component: () => import('./views/OrganizeScrape.vue') },
      { path: 'match', component: () => import('./views/MatchRules.vue') },
      { path: 'rules', redirect: '/dirs' },       // 旧地址兼容
      { path: 'blacklist', redirect: '/match' },  // 旧地址兼容
      { path: 'transfers', component: () => import('./views/Transfers.vue') },
      { path: 'history', component: () => import('./views/HistoryLogs.vue') },
      { path: 'account', component: () => import('./views/Account.vue') },
      { path: 'settings', component: () => import('./views/Settings.vue') },
      { path: 'setup', component: () => import('./views/Setup.vue') },
    ],
  },
]

const router = createRouter({ history: createWebHashHistory(), routes })

// 浏览器标签页标题：页面标题统一展示在内容区顶部，顶栏不再重复显示
const ROUTE_TITLES = {
  dashboard: '仪表盘', files: '网盘文件', dirs: '转存整理', match: '匹配规则',
  subscriptions: '订阅追剧', transfers: '记录查询', media: '媒体中心',
  history: '系统日志', account: '账号管理', settings: '系统设置',
  setup: '初始化向导', login: '登录',
}
router.afterEach((to) => {
  const key = String(to.path || '/').replace(/^\//, '').split('/')[0]
  const name = ROUTE_TITLES[key]
  document.title = name ? `${name} - 115 自动转存助手` : '115 自动转存助手'
})

// 向导完成状态缓存：完成后不再每次切页或强刷都等 /api/wizard/status 返回才渲染
const WIZARD_DONE_KEY = 'sa_wizard_done'
let wizardDone = null  // null=未检查
let wizardVerified = false

function readWizardCache() {
  if (wizardDone === true) return true
  try {
    if (localStorage.getItem(WIZARD_DONE_KEY) === '1') {
      wizardDone = true
      return true
    }
  } catch { /* 隐私模式禁用 localStorage 时仅使用内存缓存 */ }
  return false
}

function writeWizardCache(val) {
  wizardDone = val
  try {
    if (val === true) localStorage.setItem(WIZARD_DONE_KEY, '1')
    else localStorage.removeItem(WIZARD_DONE_KEY)
  } catch { /* ignore */ }
}

export function resetWizardCache() {
  wizardVerified = false
  writeWizardCache(null)
}

router.beforeEach(async (to) => {
  if (to.meta.public) return true
  // 登录态凭证在 HttpOnly Cookie 中（JS 不可读）：本地只存非敏感的「已登录」标记用于快速拦截；
  // 标记存在但 Cookie 已过期时，由 api.js 的 401 拦截器兜底跳转登录页
  if (!isLoggedInFlag()) return '/login'
  // 首次使用 → 引导向导：命中本地缓存时立即放行渲染，并在后台静默核验一次服务端状态
  if (to.path !== '/setup') {
    if (readWizardCache()) {
      if (!wizardVerified) {
        wizardVerified = true
        api.get('/api/wizard/status').then(({ data }) => {
          if (!data?.completed) {
            resetWizardCache()
            if (router.currentRoute.value.path !== '/setup') router.replace('/setup')
          }
        }).catch(() => { wizardVerified = false })
      }
      return true
    }
    try {
      const { data } = await api.get('/api/wizard/status')
      writeWizardCache(!!data.completed)
      wizardVerified = true
      if (!wizardDone) return '/setup'
    } catch { /* 网络错误放行，由页面自行提示 */ }
  }
  return true
})

router.onError((err) => {
  const msg = String(err?.message || err || '')
  if (!/Loading chunk|Failed to fetch dynamically imported module|Importing a module script failed|Unable to preload CSS/i.test(msg)) {
    return
  }
  const key = 'sa_chunk_reload_at'
  const last = Number(sessionStorage.getItem(key) || 0)
  if (Date.now() - last > 10000) {
    sessionStorage.setItem(key, String(Date.now()))
    location.reload()
  }
})

export default router
