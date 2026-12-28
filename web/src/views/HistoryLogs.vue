<template>
  <div class="history-page">
  <PageHeader
    title="系统日志"
    icon="term"
    tone="green"
    desc="系统自动保留最近 7 天日志，到期自动清理"
  >
    <template #actions>
      <el-tag size="small" class="count-tag">共 {{ total }} 条日志</el-tag>
      <el-button :loading="exporting" :disabled="exporting" @click="exportTxt">
        {{ selDate ? '导出当天全部日志' : '导出近 7 天全部日志' }}
      </el-button>
    </template>
  </PageHeader>
  <el-card shadow="never" class="page-card">

    <div v-if="daysError" class="tip-box is-warn mb12" style="display: flex; align-items: center; justify-content: space-between; gap: 10px; flex-wrap: wrap">
      <span>按天统计加载失败：{{ daysError }}（已为你回退查询最近 7 天日志）</span>
      <el-button size="small" type="warning" plain @click="loadDays()">重新加载</el-button>
    </div>

    <!-- 按天选择（自适应左右箭头横滑条） -->
    <ScrollStrip ref="dayStripRef" class="day-chips-strip" v-loading="daysLoading">
      <div v-for="d in days" :key="d.d" class="day-chip" :class="{ active: d.d === selDate }"
           role="button" tabindex="0" :aria-pressed="d.d === selDate"
           @click="pickDay(d.d)" @keydown.enter="pickDay(d.d)" @keydown.space.prevent="pickDay(d.d)">
        <div class="d-name">
          <span class="d-label">{{ dayLabel(d.d) }}</span>
          <span v-if="d.err" class="d-badge err">错误 {{ d.err }}</span>
          <span v-else-if="d.warn" class="d-badge warn">警告 {{ d.warn }}</span>
          <span v-else class="d-badge okdot"></span>
        </div>
        <div class="d-sub">
          <span class="d-count">{{ d.c }} 条</span>
        </div>
      </div>
      <el-empty v-if="!daysLoading && !days.length" description="暂无日志" :image-size="60" />
    </ScrollStrip>

    <!-- 筛选 -->
    <div class="toolbar filter-toolbar" style="margin-top: 14px">
      <div class="filter-selects">
        <el-tooltip content="开启后按全部工作区统计与查询，关闭时仅看当前工作区" placement="top" effect="dark">
          <span class="m-chip" :class="{ active: includeAll }" role="button" tabindex="0"
                :aria-pressed="includeAll"
                @click="toggleIncludeAll" @keydown.enter="toggleIncludeAll" @keydown.space.prevent="toggleIncludeAll">
            全部工作区
          </span>
        </el-tooltip>
        <el-select v-model="filter.level" clearable placeholder="级别" class="filter-level" @change="loadFromFirstPage">
          <el-option label="信息" value="info" />
          <el-option label="警告" value="warn" />
          <el-option label="错误" value="error" />
        </el-select>
        <el-select v-model="filter.module" clearable filterable placeholder="模块" class="filter-module" @change="loadFromFirstPage">
          <el-option v-for="m in modules" :key="m" :label="moduleLabel(m)" :value="m" />
        </el-select>
      </div>
      <div class="filter-search-row">
        <el-input v-model="filter.search" placeholder="搜索日志内容" clearable class="filter-search"
                  @keyup.enter="loadFromFirstPage" @clear="loadFromFirstPage">
          <template #prefix><el-icon><Search /></el-icon></template>
        </el-input>
        <el-button type="primary" @click="loadFromFirstPage">查询</el-button>
        <span class="tip filter-count">共 {{ total }} 条</span>
      </div>
    </div>

    <el-table :data="items" size="small" v-loading="loading" class="pc-only-table">
      <template #empty>
        <el-empty :image-size="60" description="暂无符合条件的日志记录" />
      </template>
      <el-table-column label="时间" width="165">
        <template #default="{ row }">{{ fmtDateTimeSec(row.created_at) }}</template>
      </el-table-column>
      <el-table-column label="级别" width="92">
        <template #default="{ row }">
          <span class="ui-pill" :class="`is-${levelTone(row.level)}`">
            <span class="dot"></span>{{ levelLabel[row.level] || row.level }}
          </span>
        </template>
      </el-table-column>
      <el-table-column label="工作区" width="130">
        <template #default="{ row }">
          <span>{{ row.account_id ? accountLabel(row.account_id) : '系统' }}</span>
        </template>
      </el-table-column>
      <el-table-column prop="module" label="模块" width="132">
        <template #default="{ row }">
          <div class="title-cell">
            <SoftIcon name="term" tone="doc" size="sm" />
            <span>{{ moduleLabel(row.module) }}</span>
          </div>
        </template>
      </el-table-column>
      <el-table-column label="内容" min-width="480">
        <template #default="{ row }">
          <span class="msg-text">{{ row.message }}</span>
        </template>
      </el-table-column>
    </el-table>

    <div class="mobile-card-list" v-loading="loading">
      <el-empty v-if="!loading && !items.length" :image-size="56" description="暂无符合条件的日志记录" />
      <div v-for="row in items" :key="row.id || row.created_at + row.message" class="m-card-item">
        <div class="m-card-head">
          <span class="ui-pill" :class="`is-${levelTone(row.level)}`">
            <span class="dot"></span>{{ levelLabel[row.level] || row.level }}
          </span>
          <span class="m-card-meta">
            {{ row.account_id ? accountLabel(row.account_id) : '系统' }} · {{ moduleLabel(row.module) }} · {{ fmtDateTimeSec(row.created_at) }}
          </span>
        </div>
        <div class="m-card-sub" style="font-family: var(--font-family-mono)">{{ row.message }}</div>
      </div>
    </div>

    <el-pagination class="log-pager" style="margin-top: 14px; justify-content: flex-end"
                   layout="total, sizes, prev, pager, next, jumper"
                   :total="total" :page-size="size" :page-sizes="[20, 50, 100]"
                   v-model:current-page="page" v-model:page-size="size"
                   @current-change="load" @size-change="onSizeChange" />
  </el-card>
  </div>
</template>

<script setup>
import { onMounted, reactive, ref } from 'vue'
import { ElMessage } from 'element-plus'
import { Search } from '@element-plus/icons-vue'
import { api, errMsg, fmtDateTimeSec } from '../api'
import { useAccountStore } from '../composables/accountStore'
import { moduleLabel, LOG_LEVEL_LABELS } from '../utils/logModules'
import ScrollStrip from '../components/ScrollStrip.vue'

const { accounts } = useAccountStore()
const accountLabel = (id) => {
  const acc = (accounts.value || []).find(a => a.id === id)
  return acc?.name || `工作区#${id}`
}

const days = ref([])
const dayStripRef = ref(null)
const centerActiveDay = (smooth = true) => {
  dayStripRef.value?.centerSelector?.('.day-chip.active', smooth)
}
const daysLoading = ref(false)
const daysError = ref('')
const selDate = ref('')
const modules = ref([])
// 与仪表盘实时日志共用「全部工作区」会话内偏好
const LOG_SCOPE_KEY = '115as_log_include_all'
const includeAll = ref(false)
try { includeAll.value = sessionStorage.getItem(LOG_SCOPE_KEY) === '1' } catch { /* ignore */ }
const items = ref([])
const total = ref(0)
const page = ref(1)
const size = ref(50)  // 每页条数：默认 50，可在分页器里切换（20/50/100）
const loading = ref(false)
const exporting = ref(false)
const filter = reactive({ level: '', module: '', search: '' })

// 切换每页条数：回到第 1 页并重新加载
const onSizeChange = () => { page.value = 1; load() }

const levelTone = (lv) => ({ info: 'blue', warn: 'amber', error: 'red' }[lv] || 'blue')
const levelLabel = LOG_LEVEL_LABELS

const dayLabel = (d) => {
  const s = String(d || '')
  if (!s) return ''
  const today = new Date()
  const p = (n) => String(n).padStart(2, '0')
  const todayStr = `${today.getFullYear()}-${p(today.getMonth() + 1)}-${p(today.getDate())}`
  const yest = new Date(today.getTime() - 86400_000)
  const yestStr = `${yest.getFullYear()}-${p(yest.getMonth() + 1)}-${p(yest.getDate())}`
  if (s === todayStr) return '今天'
  if (s === yestStr) return '昨天'
  return s.slice(5)
}

let daysSeq = 0
const loadDays = async (silent = false) => {
  const seq = ++daysSeq
  if (!silent) {
    daysLoading.value = true
    daysError.value = ''
  }
  try {
    const { data } = await api.get('/api/logs/days', { params: { include_all: includeAll.value } })
    if (seq !== daysSeq) return false
    const list = Array.isArray(data) ? data : []
    days.value = list
    daysError.value = ''
    if (!selDate.value || !list.some((x) => x.d === selDate.value)) {
      selDate.value = list[0]?.d || ''
    }
    centerActiveDay(false)
    return true
  } catch (e) {
    if (seq !== daysSeq) return false
    if (!silent) daysError.value = errMsg(e)
    return false
  } finally {
    if (!silent && seq === daysSeq) daysLoading.value = false
  }
}

let modulesSeq = 0
const loadModules = async () => {
  const seq = ++modulesSeq
  try {
    const data = (await api.get('/api/logs/modules', { params: { include_all: includeAll.value } })).data
    if (seq !== modulesSeq) return
    const list = Array.isArray(data) ? data : []
    modules.value = list
    if (filter.module && !list.includes(filter.module)) {
      filter.module = ''
    }
  } catch { /* 模块列表加载失败不阻塞日志主表，筛选下拉降级为空 */ }
}

const toggleIncludeAll = async () => {
  includeAll.value = !includeAll.value
  try { sessionStorage.setItem(LOG_SCOPE_KEY, includeAll.value ? '1' : '0') } catch { /* ignore */ }
  page.value = 1
  await loadDays(true)
  await loadModules()
  load()
}

const pickDay = (d) => {
  selDate.value = d
  page.value = 1
  centerActiveDay(true)
  load()
  loadDays(true)
}

let loadSeq = 0
const load = async () => {
  const seq = ++loadSeq
  loading.value = true
  try {
    const { data } = await api.get('/api/logs', {
      params: { date: selDate.value, level: filter.level, module: filter.module,
                search: filter.search, include_all: includeAll.value,
                page: page.value, size: size.value },
    })
    if (seq !== loadSeq) return  // 丢弃过期响应，防止快速筛选时旧页覆盖新页
    const nextItems = data.items || []
    const nextTotal = data.total || 0
    if (page.value > 1 && nextItems.length === 0 && nextTotal > 0) {
      page.value = Math.max(1, Math.ceil(nextTotal / size.value))
      load()
      return
    }
    items.value = nextItems
    total.value = nextTotal
  } catch (e) {
    if (seq === loadSeq) ElMessage.error(errMsg(e))
  } finally {
    if (seq === loadSeq) loading.value = false
  }
}

// 筛选/搜索条件变化：重置回第 1 页，避免停在全空页
const loadFromFirstPage = () => { page.value = 1; load() }

const exportTxt = async () => {
  if (exporting.value) return
  exporting.value = true
  try {
    const resp = await api.get('/api/logs/export', {
      params: {
        date: selDate.value,
        level: filter.level,
        module: filter.module,
        search: filter.search,
        include_all: includeAll.value,
      },
      responseType: 'blob',
    })
    const url = URL.createObjectURL(resp.data)
    const a = document.createElement('a')
    a.href = url
    a.download = `logs_${includeAll.value ? 'all_' : ''}${selDate.value || '7days'}.txt`
    document.body.appendChild(a)
    a.click()
    document.body.removeChild(a)
    setTimeout(() => URL.revokeObjectURL(url), 1000)
  } catch (e) {
    // blob 响应的错误信息也是 blob
    let msg = errMsg(e, '导出失败')
    if (e.response?.data instanceof Blob) {
      try { msg = JSON.parse(await e.response.data.text()).detail || msg } catch { /* keep */ }
    }
    ElMessage.error(msg)
  } finally {
    exporting.value = false
  }
}

onMounted(async () => {
  await Promise.all([loadDays(), loadModules()])
  load()
})
</script>

<style scoped>
.card-head { display: flex; align-items: center; justify-content: space-between; flex-wrap: wrap; gap: 10px; }
.title-with-badge { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
.card-title { font-weight: 700; font-size: var(--fs-title); color: var(--saas-text-main); }
.tip { color: var(--saas-text-sub); font-size: var(--fs-caption); font-weight: 400; }
.day-chips-strip { width: 100%; }
.day-chip {
  flex: 1 0 142px; min-width: 142px; padding: 12px 16px; border-radius: var(--r-md); cursor: pointer;
  border: 1px solid var(--saas-line); background: var(--glass-bg-strong); color: var(--saas-text-main); transition: all .15s ease;
}
.day-chip:hover {
  border-color: var(--el-color-primary);
  background: var(--saas-hover);
  transform: translateY(-1px);
}
.day-chip.active {
  border-color: var(--el-color-primary);
  background: var(--el-color-primary-light-9);
  box-shadow: 0 2px 8px rgba(37, 107, 245, .14);
}
.d-name { font-weight: 600; font-size: var(--fs-body); color: var(--saas-text-main);
          display: flex; align-items: center; gap: 8px; white-space: nowrap; }
.d-label { white-space: nowrap; }
.d-badge {
  font-size: var(--fs-caption); font-weight: 600; padding: 1px 8px; border-radius: 9px; white-space: nowrap; flex-shrink: 0;
}
.d-badge.err { background: #fee2e2; color: #dc2626; }
.d-badge.warn { background: #fef3c7; color: #d97706; }
.d-badge.okdot { width: 8px; height: 8px; border-radius: 50%; background: #d1e0ff; padding: 0; }
.d-sub { display: flex; gap: 8px; margin-top: 5px; font-size: var(--fs-caption); align-items: center; flex-wrap: nowrap; white-space: nowrap; font-variant-numeric: tabular-nums; }
.d-count { color: var(--saas-text-sub); white-space: nowrap; }
.d-warn-text { color: #d97706; font-weight: 500; white-space: nowrap; }
.d-err-text { color: #dc2626; font-weight: 500; white-space: nowrap; }
.msg-text { font-size: var(--fs-caption); word-break: break-all; white-space: normal; line-height: 1.6; }

/* 筛选栏：桌面端同一行铺开；移动端拆成双栏下拉 + 搜索按钮行，不撑宽卡片 */
.filter-selects { display: inline-flex; align-items: center; gap: 10px; }
.filter-level { width: 120px; }
.filter-module { width: 180px; }
.filter-search-row { display: inline-flex; align-items: center; gap: 10px; }
.filter-search { width: 260px; }
.filter-count { white-space: nowrap; }

@media (max-width: 768px) {
  .day-chip {
    flex: 0 0 auto;
    min-width: 84px;
    padding: 8px 12px;
  }
  .day-chip.active {
    background: var(--el-color-primary, #256bf5);
    border-color: transparent;
    color: #fff;
    box-shadow: 0 2px 6px rgba(37, 107, 245, 0.25);
  }
  .day-chip.active .d-name,
  .day-chip.active .d-label,
  .day-chip.active .d-count {
    color: #fff;
  }
  .day-chip.active .d-badge.okdot {
    background: rgba(255, 255, 255, 0.85);
  }
  .day-chip .d-sub { margin-top: 3px; }
  .filter-toolbar { flex-direction: column; align-items: stretch; gap: 8px; }
  .filter-selects { width: 100%; display: flex; gap: 8px; }
  .filter-level { flex: 1; min-width: 0; width: auto; }
  .filter-module { flex: 1.25; min-width: 0; width: auto; }
  .filter-search-row { width: 100%; display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
  .filter-toolbar .filter-search { flex: 1 1 150px; min-width: 0; width: auto; }
  .log-pager { justify-content: center !important; }
}
</style>
