<template>
  <div>
    <PageHeader
      title="仪表盘"
      icon="grid"
      tone="blue"
      desc="运行状态、网盘容量与最近转存动态概览"
    />
    <div v-if="loadError" class="tip-box is-warn dash-err-bar">
      <span>仪表盘数据加载失败，请检查服务连接后重试</span>
      <el-button size="small" type="warning" plain @click="load(true); loadSpace()">立即重试</el-button>
    </div>
    <div v-if="pageLoading" class="stat-grid page-card">
      <el-card shadow="never" v-for="n in 4" :key="n" class="stat-card">
        <el-skeleton animated :rows="1" />
      </el-card>
    </div>
    <div v-else class="stat-grid page-card">
      <el-card
        shadow="never"
        v-for="c in cards"
        :key="c.label"
        class="stat-card stat-card--clickable"
        role="button"
        tabindex="0"
        @click="$router.push(c.to)"
        @keydown.enter="$router.push(c.to)"
        @keydown.space.prevent="$router.push(c.to)"
      >
        <div class="stat-top">
          <span class="soft-ic sm" :class="c.tone">
            <el-icon><component :is="c.icon" /></el-icon>
          </span>
          <span class="stat-label">{{ c.label }}</span>
          <span class="stat-arrow" aria-hidden="true">↗</span>
        </div>
        <div class="stat-main">
          <div class="stat-value" :style="{ color: c.valueColor || c.color }">
            <span>{{ c.value }}</span>
            <span v-if="c.denom" class="stat-denom">{{ c.denom }}</span>
          </div>
          <span v-if="c.badge" class="stat-badge" :class="c.badgeTone">{{ c.badge }}</span>
          <span v-else-if="c.sub" class="stat-sub">{{ c.sub }}</span>
        </div>
        <div v-if="c.progress !== undefined" class="stat-bar-track">
          <div class="stat-bar-fill" :style="{ width: `${c.progress}%`, background: c.barColor }"></div>
        </div>
      </el-card>
    </div>
    <!-- 第二行：115 空间（胶囊进度条 + 三项指标）+ 全历史分类占比（左紧凑圆环 + 右分类明细榜） -->
    <RiskCooldownCard :risk="stats.risk_115 || {}" @recovered="onRiskUpdated" />
    <OverviewCards
      :space="space"
      :space-loaded="spaceLoaded"
      :categories="stats.categories || {}"
    />
    <TrendChart v-if="stats.trend && stats.trend.length" :trend="stats.trend" />

    <el-card shadow="never" class="page-card">
      <template #header>
        <div class="toolbar dash-toolbar">
          <span class="dash-head-title"><SoftIcon name="clock" tone="blue" size="sm" />最近转存（最新 20 条）</span>
          <el-button text type="primary" class="dash-head-link"
                     @click="$router.push('/transfers?tab=records')">查看全部转存记录 →</el-button>
        </div>
      </template>
      <template v-if="pageLoading">
        <el-skeleton animated :rows="4" />
      </template>
      <template v-else>
        <el-table :data="recent" size="small" class="pc-only-table" empty-text="暂无转存记录">
          <el-table-column prop="created_at" label="时间" width="150">
            <template #default="{ row }">{{ fmtTime(row.created_at) }}</template>
          </el-table-column>
          <el-table-column label="标题" min-width="260">
            <template #default="{ row }">
              <div class="title-cell">
                <SoftIcon :name="kindMeta(row).icon" :tone="kindMeta(row).tone" size="sm" />
                <div class="tx"><span class="tx-title" :title="row.title || '-'">{{ row.title || '-' }}</span></div>
              </div>
            </template>
          </el-table-column>
          <el-table-column prop="category" label="分类" width="108">
            <template #default="{ row }">
              <CategoryTag v-if="row.category" :category="row.category" />
              <span v-else style="color: var(--saas-text-sub)">—</span>
            </template>
          </el-table-column>
          <el-table-column prop="kind" label="类型" width="88">
            <template #default="{ row }">
              <span class="ui-pill" :class="`is-${kindMeta(row).tone}`">{{ kindMeta(row).label }}</span>
            </template>
          </el-table-column>
          <el-table-column prop="target_dir" label="目标目录" min-width="150" show-overflow-tooltip />
          <el-table-column prop="size" label="大小" width="90">
            <template #default="{ row }">{{ row.size ? fmtSize(row.size) : '-' }}</template>
          </el-table-column>
          <el-table-column prop="status" label="状态" width="96">
            <template #default="{ row }">
              <span class="ui-pill" :class="`is-${transferStatusTone(row.status)}`">
                <span class="dot"></span>{{ statusLabel[row.status] || row.status }}
              </span>
            </template>
          </el-table-column>
        </el-table>
        <div class="mobile-card-list">
          <el-empty v-if="!recent.length" :image-size="56" description="暂无转存记录" />
          <div v-for="row in mobileRecent" :key="row.id || row.created_at + row.title" class="m-card-item">
            <div class="m-card-head">
              <div class="m-card-title m-recent-title">
                <SoftIcon :name="kindMeta(row).icon" :tone="kindMeta(row).tone" size="sm" />
                <span class="m-recent-text">{{ row.title || '-' }}</span>
              </div>
              <span class="ui-pill" :class="`is-${transferStatusTone(row.status)}`">
                {{ statusLabel[row.status] || row.status }}
              </span>
            </div>
            <div class="m-card-meta">
              <span class="ui-pill" :class="`is-${kindMeta(row).tone}`">{{ kindMeta(row).label }}</span>
              <CategoryTag v-if="row.category" :category="row.category" size="sm" />
              <span v-if="row.size">{{ fmtSize(row.size) }}</span>
              <span>{{ fmtTime(row.created_at) }}</span>
            </div>
            <div v-if="row.target_dir" class="m-card-sub">目录：{{ row.target_dir }}</div>
          </div>
          <div v-if="recent.length > MOBILE_RECENT_LIMIT" class="m-recent-toggle">
            <el-button text type="primary" size="small" @click="showAllRecent = !showAllRecent">
              {{ showAllRecent ? `收起（仅显示最新 ${MOBILE_RECENT_LIMIT} 条）` : `展开全部（共 ${recent.length} 条）` }}
            </el-button>
          </div>
        </div>
      </template>
    </el-card>

    <el-card shadow="never" class="page-card">
      <template #header>
        <div class="toolbar dash-toolbar dash-log-toolbar">
          <div class="dash-log-title-group">
            <SoftIcon name="term" tone="green" size="sm" />
            <span>实时日志</span>
            <el-tag size="small" :type="wsOk ? 'success' : 'danger'">{{ wsOk ? '已连接' : '未连接' }}</el-tag>
          </div>
          <div class="dash-log-controls">
            <el-button @click="autoScroll = !autoScroll">{{ autoScroll ? '暂停滚动' : '自动滚动' }}</el-button>
            <el-tooltip content="仅清空当前窗口，不影响「系统日志」中的历史记录" placement="top" effect="dark">
              <el-button @click="lines = []; modFilter = ''">清屏</el-button>
            </el-tooltip>
          </div>
          <el-button text type="primary" class="dash-head-link dash-log-link" @click="$router.push('/history')">
            系统日志 →
          </el-button>
        </div>
      </template>
      <!-- 模块筛选：从日志流中动态收集出现过的 module，点击切换「全部/某模块」 -->
      <ScrollStrip class="module-chips-strip">
        <el-tooltip content="开启后显示全部工作区的实时日志，关闭时仅显示当前工作区与系统日志" placement="top" effect="dark">
          <span class="m-chip" :class="{ active: includeAllWorkspaces }" role="button" tabindex="0"
                :aria-pressed="includeAllWorkspaces"
                @click="toggleAllWorkspaces" @keydown.enter="toggleAllWorkspaces" @keydown.space.prevent="toggleAllWorkspaces">全部工作区</span>
        </el-tooltip>
        <span class="m-chip" :class="{ active: modFilter === '' }" role="button" tabindex="0"
              :aria-pressed="modFilter === ''" aria-label="显示全部模块日志"
              @click="modFilter = ''" @keydown.enter="modFilter = ''" @keydown.space.prevent="modFilter = ''">全部</span>
        <span v-for="m in scopedModules" :key="m" class="m-chip" :class="{ active: modFilter === m }"
              role="button" tabindex="0" :aria-pressed="modFilter === m" :aria-label="'只看 ' + moduleLabel(m) + ' 模块日志'"
              @click="modFilter = m" @keydown.enter="modFilter = m" @keydown.space.prevent="modFilter = m">{{ moduleLabel(m) }}</span>
      </ScrollStrip>
      <div class="log-window" ref="logBox" @scroll.passive="onLogScroll">
        <div v-if="!shownLines.length" class="log-empty">
          {{ wsOk ? '暂无实时日志，系统运行事件将在此实时滚动展示' : '日志流连接中…' }}
        </div>
        <div v-for="l in shownLines" :key="l._uid" class="log-line">
          <span class="log-ts">{{ ts(l.ts) }}</span>
          <span :class="'lv-' + l.level">[{{ levelLabel(l.level) }}]</span>
          <el-tooltip v-if="l.account_id && l.account_id !== currentAccountId" :content="'来自 ' + accountLabel(l.account_id)" placement="top" effect="dark">
            <span class="ws-badge">{{ accountLabel(l.account_id) }}</span>
          </el-tooltip>
          <span class="mod">{{ moduleLabel(l.module) }}</span>
          <span>{{ l.message }}</span>
        </div>
      </div>
    </el-card>
  </div>
</template>

<script setup>
import { computed, defineAsyncComponent, h, nextTick, onMounted, onUnmounted, ref } from 'vue'
import { api, fmtSize, fmtTime, statusLabel } from '../api'
import { usePolling } from '../composables/usePolling'
import { useAccountStore } from '../composables/accountStore'
import { moduleLabel, LOG_LEVEL_LABELS } from '../utils/logModules'
import { transferKindMeta, transferStatusTone } from '../components/transfers/transferUi'
import RiskCooldownCard from '../components/dashboard/RiskCooldownCard.vue'
import ScrollStrip from '../components/ScrollStrip.vue'

// ECharts 体积较大：异步拆包加载，并提供轻量骨架避免图表面板加载期间留白
const OverviewSkeleton = {
  render: () => h('div', {
    class: 'page-card',
    style: 'display:grid;grid-template-columns:repeat(auto-fit,minmax(260px,1fr));gap:16px',
  }, [0, 1].map((i) => h('div', {
    key: i,
    class: 'el-card',
    style: 'padding:18px 20px;border-radius:var(--r-lg,14px)',
  }, [
    h('div', { style: 'height:132px;border-radius:10px;background:var(--el-fill-color-light,rgba(148,163,184,0.12))' }),
  ]))),
}
const OverviewCards = defineAsyncComponent({
  loader: () => import('../components/dashboard/OverviewCards.vue'),
  delay: 0,
  loadingComponent: OverviewSkeleton,
})
const TrendChart = defineAsyncComponent(() => import('../components/dashboard/TrendChart.vue'))

const stats = ref({})
const space = ref({ total: 0, use: 0, free: 0, ratio: 0 })
const spaceLoaded = ref(false)
const recent = ref([])
const MOBILE_RECENT_LIMIT = 5
const showAllRecent = ref(false)
const mobileRecent = computed(() => (
  showAllRecent.value ? recent.value : recent.value.slice(0, MOBILE_RECENT_LIMIT)
))
const lines = ref([])
const wsOk = ref(false)
const autoScroll = ref(true)
const logBox = ref(null)

// ---- 模块筛选：从日志流中出现过的 module 动态收集 ----
const levelLabel = (lv) => LOG_LEVEL_LABELS[lv] || lv
const modFilter = ref('')
// 实时日志作用域：默认仅当前工作区 + 系统日志；显式开启后展示全部工作区（会话内记忆）
const LOG_SCOPE_KEY = '115as_log_include_all'
const includeAllWorkspaces = ref(false)
try { includeAllWorkspaces.value = sessionStorage.getItem(LOG_SCOPE_KEY) === '1' } catch { /* ignore */ }
const inLogScope = (l) => includeAllWorkspaces.value
  || !l.account_id || l.account_id === currentAccountId.value
const scopedModules = computed(() => {
  const seen = new Set()
  const out = []
  for (const l of lines.value) {
    if (!l.module || seen.has(l.module) || !inLogScope(l)) continue
    seen.add(l.module)
    out.push(l.module)
  }
  return out
})
const shownLines = computed(() => lines.value.filter(
  (l) => inLogScope(l) && (!modFilter.value || l.module === modFilter.value)))
const toggleAllWorkspaces = () => {
  includeAllWorkspaces.value = !includeAllWorkspaces.value
  try { sessionStorage.setItem(LOG_SCOPE_KEY, includeAllWorkspaces.value ? '1' : '0') } catch { /* ignore */ }
  modFilter.value = ''
}

const cards = computed(() => {
  const s = stats.value
  const ok = Number(s.today_success || 0)
  const fail = Number(s.today_failed || 0)
  const totalToday = ok + fail
  const okRate = totalToday > 0 ? `${Math.round((ok / totalToday) * 100)}%` : null
  const quota = Number(s.quota || 0)
  const limit = Number(s.daily_limit || 0)
  const quotaPct = limit > 0 ? Math.min(100, Math.round((quota / limit) * 100)) : 0
  const quotaLeft = limit > 0 ? Math.max(0, limit - quota) : null
  const barColor = quotaPct >= 95 ? '#ef4444' : quotaPct >= 80 ? '#f59e0b' : '#256bf5'
  const queue = Number(s.queue || 0)
  const channels = Number(s.channels || 0)
  return [
    {
      label: '今日成功',
      value: s.today_success ?? '-',
      color: '#16a34a',
      tone: 't-green',
      icon: 'CircleCheck',
      badge: okRate ? `成功率 ${okRate}` : '暂无转存',
      badgeTone: okRate ? 'is-ok' : 'is-muted',
      to: '/transfers?status=success',
    },
    {
      label: '今日失败',
      value: s.today_failed ?? '-',
      color: fail > 0 ? '#ef4444' : '#64748b',
      valueColor: fail > 0 ? '#ef4444' : 'var(--saas-text-main)',
      tone: fail > 0 ? 't-red' : 't-doc',
      icon: 'CircleClose',
      badge: fail > 0 ? '需关注' : '运行平稳',
      badgeTone: fail > 0 ? 'is-danger' : 'is-ok',
      to: '/transfers?status=failed,blocked',
    },
    {
      label: '今日限额',
      value: s.quota ?? 0,
      denom: `/${s.daily_limit ?? '-'}`,
      color: '#256bf5',
      tone: 't-blue',
      icon: 'Odometer',
      sub: quotaLeft !== null ? `余 ${quotaLeft} 次` : '',
      progress: limit > 0 ? Math.max(quota > 0 ? 4 : 0, quotaPct) : 0,
      barColor,
      to: '/settings?tab=transfer',
    },
    {
      label: '排队中',
      value: s.queue ?? 0,
      color: queue > 0 ? '#d97706' : '#64748b',
      valueColor: queue > 0 ? '#d97706' : 'var(--saas-text-main)',
      tone: queue > 0 ? 't-amber' : 't-doc',
      icon: 'FolderOpened',
      badge: `${queue > 0 ? '待处理' : '队列空闲'} · 监控 ${channels} 频道`,
      badgeTone: queue > 0 ? 'is-info' : 'is-muted',
      to: '/transfers?status=queued',
    },
  ]
})

const kindMeta = transferKindMeta
const { accounts, currentAccountId } = useAccountStore()
const accountLabel = (id) => {
  const acc = (accounts.value || []).find(a => a.id === id)
  return acc?.name || `工作区#${id}`
}
const ts = (t) => {
  const d = new Date(t * 1000)
  const p = (n) => String(n).padStart(2, '0')
  return `${p(d.getHours())}:${p(d.getMinutes())}:${p(d.getSeconds())}`
}

let ws = null
let wsTimer = null
let wsRetryDelay = 2000
let disposed = false
let lastSeq = null        // 已显示的最大日志序号：后端重连补发时据此去重
let lastBootId = null
let replayWithoutSeq = false
let logUid = 0
let scrollQueued = false

const onLogScroll = () => {
  const el = logBox.value
  if (!el) return
  const nearBottom = (el.scrollHeight - el.scrollTop - el.clientHeight) < 36
  if (!nearBottom && autoScroll.value) autoScroll.value = false
  else if (nearBottom && !autoScroll.value) autoScroll.value = true
}

const scheduleLogScroll = () => {
  if (!autoScroll.value || scrollQueued) return
  scrollQueued = true
  nextTick(() => {
    scrollQueued = false
    if (autoScroll.value && logBox.value) logBox.value.scrollTop = logBox.value.scrollHeight
  })
}

const scheduleWsReconnect = () => {
  if (disposed) return
  clearTimeout(wsTimer)
  const delay = wsRetryDelay
  wsRetryDelay = Math.min(30000, Math.round(wsRetryDelay * 1.6))
  wsTimer = setTimeout(() => {
    if (!disposed && !document.hidden) connectWs()
    else if (!disposed) scheduleWsReconnect()
  }, delay)
}

const connectWs = () => {
  if (disposed) return
  if (ws && (ws.readyState === WebSocket.OPEN || ws.readyState === WebSocket.CONNECTING)) return
  if (ws) {
    ws.onopen = null
    ws.onmessage = null
    ws.onclose = null
    ws.onerror = null
    try { ws.close() } catch { /* ignore */ }
    ws = null
  }
  const proto = location.protocol === 'https:' ? 'wss' : 'ws'
  // 鉴权走 HttpOnly Cookie（sa_auth，WebSocket 握手自动携带同源 Cookie）：
  // token 不再经子协议传递，前端无需持有任何 token
  const sock = new WebSocket(`${proto}://${location.host}/ws/logs`)
  ws = sock
  sock.onopen = () => {
    if (sock !== ws) return
    wsOk.value = true
    replayWithoutSeq = true
    wsRetryDelay = 2000
  }
  sock.onmessage = (ev) => {
    if (sock !== ws) return
    let l
    try { l = JSON.parse(ev.data) } catch { return } // 丢弃异常帧，不中断消息处理
    if (!l || l.type === 'ping') return
    if (l.boot_id) {
      if (lastBootId && l.boot_id !== lastBootId) {
        lastSeq = null
      }
      lastBootId = l.boot_id
    }
    if (typeof l.seq === 'number') {
      // 后端重连时会补发最近 500 条：seq <= lastSeq 的都是已显示过的，直接丢弃
      if (lastSeq !== null && l.seq <= lastSeq) return
      lastSeq = l.seq
    } else if (replayWithoutSeq) {
      lines.value = [] // 旧后端无 seq：重连补发前先清屏，避免重复累积
    }
    replayWithoutSeq = false
    l._uid = ++logUid
    lines.value.push(l)
    if (lines.value.length > 400) lines.value.splice(0, lines.value.length - 400)
    scheduleLogScroll()
  }
  sock.onclose = (ev) => {
    if (sock !== ws) return
    ws = null
    wsOk.value = false
    if (ev?.code === 4001 || ev?.code === 1008) return
    scheduleWsReconnect()
  }
  sock.onerror = () => {
    try { sock.close() } catch { /* ignore */ }
  }
}

let loading = false
let loadSeq = 0
let everLoaded = false
const loadError = ref(false)
// 首屏加载遮罩：只在第一次拉取时显示，之后的定时刷新不闪遮罩
const pageLoading = ref(true)
const load = async (force = false) => {
  if (loading && !force) return // 上一轮未完成时跳过，防止定时器并发堆积
  const seq = ++loadSeq
  loading = true
  try {
    const [s, r] = await Promise.all([api.get('/api/dashboard/stats'), api.get('/api/dashboard/recent')])
    if (seq !== loadSeq) return
    stats.value = s.data
    recent.value = r.data
    everLoaded = true
    loadError.value = false
  } catch {
    if (seq === loadSeq && !everLoaded) loadError.value = true
  } finally {
    if (seq === loadSeq) {
      loading = false
      pageLoading.value = false
    }
  }
}

const onRiskUpdated = (riskData) => {
  if (riskData && typeof riskData === 'object') {
    stats.value = { ...stats.value, risk_115: riskData }
  }
  load(true)
}

// 115 空间单独加载，与统计/分类占比互不阻塞（后端另有 5 分钟缓存）
let spaceLoading = false
const loadSpace = async () => {
  if (spaceLoading) return
  spaceLoading = true
  try {
    const sp = await api.get('/api/account/115/status')
    if (sp.data?.space && sp.data?.login !== false) {
      space.value = sp.data.space
    } else if (sp.data?.login === false) {
      space.value = { total: 0, use: 0, free: 0, ratio: 0 }
    }
    // login === null 或存在 space_err 时保留上次有效容量，防止偶发抖动清零卡片
  } catch { /* 网络抖动时保持上次数据 */ } finally {
    spaceLoading = false
    spaceLoaded.value = true
  }
}

const onVisibility = () => {
  if (!document.hidden && !disposed && (!ws || (ws.readyState !== WebSocket.OPEN && ws.readyState !== WebSocket.CONNECTING))) {
    wsRetryDelay = 2000
    clearTimeout(wsTimer)
    connectWs()
  }
}

let tick = 0
// 10 秒刷新统计/最近记录；115 空间每 60 秒才查一次，避免频繁请求 115 接口。
// 页面不可见时轮询自动暂停（切回标签页立即补一次）
const statPoll = usePolling(() => {
  tick += 1
  load()
  if (tick % 6 === 0) loadSpace()
}, 10000)
onMounted(() => {
  load()
  loadSpace()
  connectWs()
  statPoll.start()
  document.addEventListener('visibilitychange', onVisibility)
})
onUnmounted(() => {
  disposed = true
  statPoll.stop()
  document.removeEventListener('visibilitychange', onVisibility)
  clearTimeout(wsTimer)
  if (ws) {
    ws.onopen = null
    ws.onmessage = null
    ws.onclose = null
    ws.onerror = null
    try { ws.close() } catch { /* ignore */ }
    ws = null
  }
})
</script>

<style scoped>
.stat-grid { display: grid; grid-template-columns: repeat(4, 1fr); gap: 16px; }
@media (max-width: 1100px) { .stat-grid { grid-template-columns: repeat(2, 1fr); } }
@media (max-width: 480px) { .stat-grid { grid-template-columns: 1fr; } }
.stat-card :deep(.el-card__body) { padding: 16px 18px; }
@media (max-width: 768px) {
  .stat-card :deep(.el-card__body) { padding: 13px 14px; }
}
@media (hover: none), (max-width: 768px) {
  .stat-arrow { display: none; }
}
.stat-card--clickable {
  cursor: pointer;
  transition: transform .18s cubic-bezier(.22, 1, .36, 1), border-color .18s ease, box-shadow .18s ease;
}
.stat-card--clickable:hover {
  transform: translateY(-2px);
  border-color: var(--el-color-primary-light-5) !important;
  box-shadow: var(--glass-shadow-lg) !important;
}
.stat-top { display: flex; align-items: center; gap: 9px; }
.stat-icon {
  width: 32px; height: 32px; border-radius: 9px; flex: none;
  display: flex; align-items: center; justify-content: center;
}
.dash-head-title { display: inline-flex; align-items: center; gap: 8px; }
.m-recent-title { display: flex; align-items: center; gap: 8px; min-width: 0; }
.m-recent-text { min-width: 0; overflow: hidden; display: -webkit-box; -webkit-line-clamp: 2; -webkit-box-orient: vertical; word-break: break-all; }
.stat-label {
  color: var(--saas-text-sub);
  font-size: var(--fs-body);
  font-weight: 500;
  white-space: nowrap;
  flex: 1;
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
}
.stat-badge {
  font-size: 11px;
  font-weight: 600;
  padding: 2px 8px;
  border-radius: var(--r-pill);
  white-space: nowrap;
}
.stat-badge.is-ok { color: #16a34a; background: rgba(22, 163, 74, .10); }
.stat-badge.is-danger { color: #ef4444; background: rgba(239, 68, 68, .12); }
.stat-badge.is-info { color: var(--el-color-primary); background: rgba(37, 107, 245, .10); }
.stat-badge.is-muted { color: var(--text-muted); background: var(--el-fill-color-light); }
html.dark .stat-badge.is-ok { color: #4ade80; background: rgba(22, 163, 74, .18); }
html.dark .stat-badge.is-danger { color: #f87171; background: rgba(239, 68, 68, .20); }
html.dark .stat-badge.is-info { color: #8cb3fa; background: rgba(37, 107, 245, .20); }
.stat-arrow {
  font-size: 12px;
  color: var(--text-muted);
  opacity: 0;
  transform: translate(-2px, 2px);
  transition: opacity .16s ease, transform .16s ease;
  margin-left: 2px;
}
.stat-card--clickable:hover .stat-arrow {
  opacity: 1;
  transform: translate(0, 0);
  color: var(--el-color-primary);
}
.stat-main {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 6px 8px;
  margin-top: 12px;
}
.stat-value {
  font-size: var(--fs-stat); font-weight: 700; letter-spacing: -.2px; line-height: 1.15;
  font-variant-numeric: tabular-nums; white-space: nowrap;
}
.stat-denom {
  font-size: 14px;
  font-weight: 500;
  color: var(--text-muted);
  margin-left: 1px;
}
.stat-sub {
  font-size: var(--fs-caption);
  color: var(--text-muted);
  font-variant-numeric: tabular-nums;
  white-space: nowrap;
}
.stat-bar-track {
  margin-top: 10px;
  height: 4px;
  border-radius: var(--r-pill);
  background: var(--el-fill-color-light);
  overflow: hidden;
}
.stat-bar-fill {
  height: 100%;
  border-radius: var(--r-pill);
  transition: width .45s cubic-bezier(.22, 1, .36, 1);
}
.module-chips-strip { margin-bottom: 10px; }
.dash-err-bar { display: flex; align-items: center; justify-content: space-between; gap: 10px; margin-bottom: 12px; flex-wrap: wrap; }
.dash-toolbar { margin-bottom: 0; }
.dash-log-title-group { display: inline-flex; align-items: center; gap: 8px; flex: none; }
.dash-log-controls { display: inline-flex; align-items: center; gap: 8px; flex: none; }
.dash-head-link { margin-left: auto; flex: none; }
.m-recent-toggle { display: flex; justify-content: center; padding-top: 2px; }
.log-ts { color: var(--text-muted); }
.log-empty { color: var(--text-muted); font-size: var(--fs-caption); padding: 14px 6px; text-align: center; }
@media (max-width: 768px) {
  .dash-log-toolbar { row-gap: 8px; }
  .dash-log-title-group { order: 1; }
  .dash-log-link { order: 2; margin-left: auto; }
  .dash-log-controls { order: 3; width: 100%; }
  .dash-log-controls > .el-button { flex: 0 0 auto; }
  .dash-log-controls > .el-button + .el-button { margin-left: 0; }
}
</style>
