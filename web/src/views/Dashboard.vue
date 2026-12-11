<template>
  <div>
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
          <div class="stat-icon" :style="{ background: c.chip, color: c.color }">
            <el-icon :size="18"><component :is="c.icon" /></el-icon>
          </div>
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
        <div class="toolbar" style="margin-bottom: 0">
          <span>最近转存（最新 20 条）</span>
          <el-button text type="primary" style="margin-left: auto"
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
          <el-table-column prop="title" label="标题" min-width="260" show-overflow-tooltip />
          <el-table-column prop="category" label="分类" width="90" />
          <el-table-column prop="kind" label="类型" width="80">
            <template #default="{ row }">
              <el-tag :type="row.kind === 'offline' ? 'warning'
                              : (row.priority > 0 ? 'danger' : 'primary')" size="small">
                {{ row.kind === 'offline' ? '云下载'
                   : (row.priority > 0 ? '补全' : (row.increment ? '追更' : '分享')) }}
              </el-tag>
            </template>
          </el-table-column>
          <el-table-column prop="target_dir" label="目标目录" min-width="150" show-overflow-tooltip />
          <el-table-column prop="size" label="大小" width="90">
            <template #default="{ row }">{{ row.size ? fmtSize(row.size) : '-' }}</template>
          </el-table-column>
          <el-table-column prop="status" label="状态" width="90">
            <template #default="{ row }">
              <el-tag :type="statusTag(row.status)" size="small">{{ statusLabel[row.status] || row.status }}</el-tag>
            </template>
          </el-table-column>
        </el-table>
        <div class="mobile-card-list">
          <el-empty v-if="!recent.length" :image-size="56" description="暂无转存记录" />
          <div v-for="row in recent" :key="row.id || row.created_at + row.title" class="m-card-item">
            <div class="m-card-head">
              <div class="m-card-title">{{ row.title || '-' }}</div>
              <el-tag :type="statusTag(row.status)" size="small">{{ statusLabel[row.status] || row.status }}</el-tag>
            </div>
            <div class="m-card-meta">
              <el-tag :type="row.kind === 'offline' ? 'warning' : (row.priority > 0 ? 'danger' : 'primary')" size="small">
                {{ row.kind === 'offline' ? '云下载' : (row.priority > 0 ? '补全' : (row.increment ? '追更' : '分享')) }}
              </el-tag>
              <span v-if="row.category">{{ row.category }}</span>
              <span v-if="row.size">{{ fmtSize(row.size) }}</span>
              <span>{{ fmtTime(row.created_at) }}</span>
            </div>
            <div v-if="row.target_dir" class="m-card-sub">目录：{{ row.target_dir }}</div>
          </div>
        </div>
      </template>
    </el-card>

    <el-card shadow="never" class="page-card">
      <template #header>
        <div class="toolbar" style="margin-bottom: 0">
          <span>实时日志</span>
          <el-button @click="autoScroll = !autoScroll">{{ autoScroll ? '暂停滚动' : '自动滚动' }}</el-button>
          <el-tooltip content="仅清空当前窗口，不影响「系统日志」中的历史记录">
            <el-button @click="lines = []; modFilter = ''">清屏</el-button>
          </el-tooltip>
          <el-tag size="small" :type="wsOk ? 'success' : 'danger'">{{ wsOk ? '已连接' : '未连接' }}</el-tag>
          <el-button text type="primary" style="margin-left: auto" @click="$router.push('/history')">
            系统日志 →
          </el-button>
        </div>
      </template>
      <!-- 模块筛选：从日志流中动态收集出现过的 module，点击切换「全部/某模块」 -->
      <div class="module-chips">
        <span class="m-chip" :class="{ active: includeAllWorkspaces }" role="button" tabindex="0"
              :aria-pressed="includeAllWorkspaces"
              title="开启后显示全部工作区的实时日志，关闭时仅显示当前工作区与系统日志"
              @click="toggleAllWorkspaces" @keydown.enter="toggleAllWorkspaces" @keydown.space.prevent="toggleAllWorkspaces">全部工作区</span>
        <span class="m-chip" :class="{ active: modFilter === '' }" role="button" tabindex="0"
              :aria-pressed="modFilter === ''" aria-label="显示全部模块日志"
              @click="modFilter = ''" @keydown.enter="modFilter = ''" @keydown.space.prevent="modFilter = ''">全部</span>
        <span v-for="m in scopedModules" :key="m" class="m-chip" :class="{ active: modFilter === m }"
              role="button" tabindex="0" :aria-pressed="modFilter === m" :aria-label="'只看 ' + moduleLabel(m) + ' 模块日志'"
              @click="modFilter = m" @keydown.enter="modFilter = m" @keydown.space.prevent="modFilter = m">{{ moduleLabel(m) }}</span>
      </div>
      <div class="log-window" ref="logBox" @touchstart.passive="autoScroll = false">
        <div v-for="l in shownLines" :key="l._uid" class="log-line">
          <span style="color: var(--text-muted)">{{ ts(l.ts) }}</span>
          <span :class="'lv-' + l.level">[{{ l.level }}]</span>
          <span v-if="l.account_id && l.account_id !== currentAccountId" class="ws-badge" :title="'来自 ' + accountLabel(l.account_id)">{{ accountLabel(l.account_id) }}</span>
          <span class="mod">{{ moduleLabel(l.module) }}</span>
          <span>{{ l.message }}</span>
        </div>
      </div>
    </el-card>
  </div>
</template>

<script setup>
import { computed, defineAsyncComponent, h, nextTick, onMounted, onUnmounted, ref } from 'vue'
import { api, fmtSize, fmtTime, statusLabel, statusTagType } from '../api'
import { usePolling } from '../composables/usePolling'
import { useAccountStore } from '../composables/accountStore'
import RiskCooldownCard from '../components/dashboard/RiskCooldownCard.vue'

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
const lines = ref([])
const wsOk = ref(false)
const autoScroll = ref(true)
const logBox = ref(null)

// ---- 模块筛选：从日志流中出现过的 module 动态收集 ----
const MODULE_LABELS = {
  system: '系统',
  transfer: '频道转存',
  polling: '网页轮询',
  userbot: 'TG 客户端',
  pipeline: '消息处理',
  resolver: '链接解析',
  backfill: '缺口补漏',
  subscribe: '订阅追剧',
  offline: '云下载',
  115: '115 网盘',
  auto_move: '分流归档',
  organize: '目录整理',
  scrape: '媒体刮削',
  strm: 'STRM / Emby',
  dedupe: '重复清理',
  scan: '目录扫描',
  rules: '匹配规则',
  blacklist: '黑名单',
  channels: '频道管理',
  account: '工作区管理',
  health: '健康监控',
  database: '数据库',
  wizard: '初始化向导',
  backup: '备份恢复',
  webdav: 'WebDAV',
  notify: '消息通知',
  auth: '账号安全',
}
const moduleLabel = (m) => MODULE_LABELS[m] || m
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
      chip: 'rgba(22,163,74,.12)',
      icon: 'CircleCheck',
      badge: okRate ? `成功率 ${okRate}` : '暂无转存',
      badgeTone: okRate ? 'is-ok' : 'is-muted',
      to: '/transfers?status=success',
    },
    {
      label: '今日失败/拦截',
      value: s.today_failed ?? '-',
      color: fail > 0 ? '#ef4444' : '#64748b',
      valueColor: fail > 0 ? '#ef4444' : 'var(--saas-text-main)',
      chip: fail > 0 ? 'rgba(239,68,68,.12)' : 'rgba(100,116,139,.10)',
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
      chip: 'rgba(37,107,245,.12)',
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
      chip: queue > 0 ? 'rgba(217,119,6,.12)' : 'rgba(100,116,139,.10)',
      icon: 'FolderOpened',
      badge: `监控 ${channels} 频道`,
      badgeTone: channels > 0 ? 'is-info' : 'is-muted',
      sub: queue > 0 ? '处理中' : '队列空闲',
      to: '/account',
    },
  ]
})

const statusTag = statusTagType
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
let disposed = false
let lastSeq = null        // 已显示的最大日志序号：后端重连补发时据此去重
let lastBootId = null
let replayWithoutSeq = false
let logUid = 0
const connectWs = () => {
  if (disposed) return
  const proto = location.protocol === 'https:' ? 'wss' : 'ws'
  // 鉴权走 HttpOnly Cookie（sa_auth，WebSocket 握手自动携带同源 Cookie）：
  // token 不再经子协议传递，前端无需持有任何 token
  ws = new WebSocket(`${proto}://${location.host}/ws/logs`)
  ws.onopen = () => { wsOk.value = true; replayWithoutSeq = true }
  ws.onmessage = (ev) => {
    let l
    try { l = JSON.parse(ev.data) } catch { return } // 丢弃异常帧，不中断消息处理
    if (l.boot_id) {
      if (lastBootId && l.boot_id !== lastBootId) {
        lastSeq = null
      }
      lastBootId = l.boot_id
    }
    if (typeof l.seq === 'number') {
      // 后端重连时会补发最近 100 条：seq <= lastSeq 的都是已显示过的，直接丢弃
      if (lastSeq !== null && l.seq <= lastSeq) return
      lastSeq = l.seq
    } else if (replayWithoutSeq) {
      lines.value = [] // 旧后端无 seq：重连补发前先清屏，避免重复累积
    }
    replayWithoutSeq = false
    l._uid = ++logUid
    lines.value.push(l)
    if (lines.value.length > 400) lines.value.splice(0, lines.value.length - 400)
    if (autoScroll.value) nextTick(() => { if (logBox.value) logBox.value.scrollTop = logBox.value.scrollHeight })
  }
  ws.onclose = (ev) => {
    wsOk.value = false
    if (ev?.code === 4001) return
    if (!disposed) wsTimer = setTimeout(connectWs, 3000)
  }
  ws.onerror = () => ws.close()
}

let loading = false
let loadSeq = 0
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
  } catch { /* 网络抖动时保留上次数据，不打断定时刷新 */ } finally {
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
    if (sp.data?.login && sp.data?.space) {
      space.value = sp.data.space
    } else {
      space.value = { total: 0, use: 0, free: 0, ratio: 0 }
    }
  } catch { /* 网络抖动时保持上次数据 */ } finally {
    spaceLoading = false
    spaceLoaded.value = true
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
})
onUnmounted(() => {
  disposed = true
  statPoll.stop()
  clearTimeout(wsTimer)
  if (ws) ws.onclose = null
  if (ws) ws.close()
})
</script>

<style scoped>
.stat-grid { display: grid; grid-template-columns: repeat(4, 1fr); gap: 16px; }
@media (max-width: 1100px) { .stat-grid { grid-template-columns: repeat(2, 1fr); } }
@media (max-width: 480px) { .stat-grid { grid-template-columns: 1fr; } }
.stat-card :deep(.el-card__body) { padding: 16px 18px; }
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
.module-chips { display: flex; gap: 8px; flex-wrap: wrap; margin-bottom: 10px; }
.m-chip {
  padding: 3px 12px; border-radius: 6px; font-size: var(--fs-caption); cursor: pointer; user-select: none;
  border: 1px solid var(--saas-line); color: var(--saas-text-sub); white-space: nowrap;
  background: var(--glass-bg-strong); transition: all .15s ease;
}
.m-chip:hover { border-color: var(--el-color-primary); background: var(--saas-hover); color: var(--el-color-primary); }
.m-chip.active {
  background: var(--el-color-primary, #256bf5); border-color: transparent; color: #fff;
  box-shadow: 0 1px 3px rgba(0, 0, 0, 0.22);
}
</style>
