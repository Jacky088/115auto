import { getCurrentInstance, onMounted, ref, watch } from 'vue'
import { scheduleCenterElTab } from './useAutoCenterTab'

/**
 * 持久化当前页面的激活 Tab 到 localStorage，刷新后自动恢复。
 * 若路由带有合法的 ?tab=xxx 查询参数，则优先直达该 Tab；传入 router 时消费后自动清理 query 避免刷新/回跳粘连。
 * 同时在挂载、路由直达与切换 Tab 时自动将激活的横向标签居中（仅调整标签滚动容器自身 scrollLeft）。
 */
export function usePersistedTab(storageKey, allowedTabs, defaultTab, route = null, router = null) {
  const fullKey = `tab:${storageKey}`
  const isAllowed = (v) => typeof v === 'string' && allowedTabs.includes(v)
  const inst = getCurrentInstance()

  const getRootEl = () => {
    const el = inst?.proxy?.$el
    if (!el) return null
    return el.nodeType === 1 ? el : el.parentElement
  }

  const centerTab = (smooth = true) => {
    scheduleCenterElTab(getRootEl, smooth)
  }

  const consumeQueryTab = () => {
    if (!router || !route?.query?.tab) return
    const nextQuery = { ...route.query }
    delete nextQuery.tab
    router.replace({ path: route.path, query: nextQuery }).catch(() => {})
  }

  let initial = defaultTab
  try {
    const saved = typeof localStorage !== 'undefined' ? localStorage.getItem(fullKey) : null
    if (isAllowed(saved)) initial = saved
  } catch {
    // 隐私模式或禁用存储时静默回退到默认 Tab
  }

  const queryTab = String(route?.query?.tab || '').toLowerCase()
  if (isAllowed(queryTab)) {
    initial = queryTab
    consumeQueryTab()
  }

  const activeTab = ref(initial)

  onMounted(() => {
    centerTab(false)
    // 兼容部分页面异步数据返回后再渲染 el-tabs 或字体加载引起宽度变化的情况
    if (typeof window !== 'undefined') {
      window.setTimeout(() => centerTab(false), 180)
      window.setTimeout(() => centerTab(false), 480)
    }
  })

  watch(
    activeTab,
    (val) => {
      if (!isAllowed(val)) return
      try {
        if (typeof localStorage !== 'undefined') {
          localStorage.setItem(fullKey, val)
        }
      } catch {
        // 忽略存储写入异常
      }
      centerTab(true)
    },
    { immediate: true },
  )

  if (route) {
    watch(
      () => route.query?.tab,
      (q) => {
        const next = String(q || '').toLowerCase()
        if (isAllowed(next)) {
          activeTab.value = next
          consumeQueryTab()
          centerTab(true)
        }
      },
    )
  }

  return activeTab
}
