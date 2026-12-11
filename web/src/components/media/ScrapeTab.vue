<template>
  <div>
  <div class="media-pipeline">

  <!-- 节点 1：刮削媒体目录 -->
  <div class="pipe-node">
    <div class="pipe-dot">1</div>
    <div class="pipe-box">
      <div class="pipe-head has-body">
        <div class="pipe-title">刮削媒体目录</div>
        <div class="step-ops">
          <template v-if="status.tmdb_configured">
            <el-tag size="small" type="success" effect="plain">TMDB 已就绪</el-tag>
            <el-tooltip
              placement="top"
              effect="dark"
              content="已使用你个人配置的 TMDB API Key；如遇刮削偶发超时，可在「系统设置」检查代理或在「订阅追剧」更换个人 Key"
            >
              <el-icon class="info-tip-icon" :size="14" tabindex="0"><InfoFilled /></el-icon>
            </el-tooltip>
          </template>
          <el-button v-else link type="warning" size="small" @click="$router.push('/subscriptions')">去订阅追剧配置 TMDB API →</el-button>
          <el-button type="success" size="small" @click="openScrapeRuleDialog()">+ 添加刮削目录</el-button>
        </div>
      </div>

      <div v-if="!status.tmdb_configured" class="tip-box is-warn mb12" style="display: flex; align-items: center; justify-content: space-between; gap: 10px; flex-wrap: wrap">
        <span>🔑 媒体刮削需填写你个人专属的 TMDB API Key（可在 themoviedb.org 免费申请），避免公共接口限流或超时。</span>
        <el-button type="primary" plain size="small" @click="$router.push('/subscriptions')">去订阅追剧填写 →</el-button>
      </div>

    <div v-if="scrapeRules.length" class="active-rules-table">
      <el-table :data="scrapeRules" size="small" stripe>
        <el-table-column prop="name" label="规则名称" min-width="120" />
        <el-table-column label="刮削媒体目录（已整理媒体库）" min-width="260">
          <template #default="{ row }">{{ row.target_dir || row.source_dir }}</template>
        </el-table-column>
        <el-table-column label="启用" width="75" align="center">
          <template #default="{ row }">
            <el-switch :model-value="!!row.enabled" size="small" @change="(v) => toggleRuleEnabled(row, v)" />
          </template>
        </el-table-column>
        <el-table-column label="操作" width="120" align="center">
          <template #default="{ row }">
            <el-button link type="primary" size="small" @click="openScrapeRuleDialog(row)">编辑</el-button>
            <el-button link type="danger" size="small" @click="confirmDelRule(row.id)">删除</el-button>
          </template>
        </el-table-column>
      </el-table>
    </div>
    <div v-else class="empty-rules-box">
      <span>当前暂无刮削媒体目录。请点击右上角「+ 添加刮削目录」选择已整理好的影视库目录。</span>
    </div>
    </div>
  </div>

  <!-- 节点 2：执行控制 -->
  <div class="pipe-node">
    <div class="pipe-dot">2</div>
    <div class="pipe-box">
      <div class="pipe-head">
        <div class="pipe-title">执行控制</div>
        <div class="step-actions">
          <el-tag
            v-if="status.schedule?.scrape_auto_on_new"
            type="success"
            effect="plain"
            size="small"
            style="cursor: pointer"
            @click="switchTab('settings')"
          >
            ✨ 自动增量已开启
          </el-tag>
          <template v-else>
            <el-tag type="info" effect="plain" size="small">自动增量未开启</el-tag>
            <el-button link type="primary" size="small" @click="switchTab('settings')">开启自动 →</el-button>
          </template>
          <span class="step-meta">
            待确认 {{ status.counts.need_confirm || 0 }} · 已选待提交 {{ status.counts.staged || 0 }}
            <template v-if="status.last_run.scrape"> · 上次：{{ fmtTime(status.last_run.scrape) }}</template>
          </span>
          <el-tooltip :content="scrapeBtnTip" :disabled="!scrapeBtnDisabled" placement="top">
            <span>
              <el-button
                type="success"
                size="default"
                :disabled="scrapeBtnDisabled"
                :loading="startingScrape || status.gate.scrape_running"
                @click="runScrape"
              >
                🎬 运行媒体刮削
              </el-button>
            </span>
          </el-tooltip>
        </div>
      </div>

      <div v-if="!scrapeEnabled" class="tip-box is-warn mt12" style="display: flex; align-items: center; justify-content: space-between; gap: 10px; flex-wrap: wrap">
        <span>⚠️ 「媒体刮削」功能总开关已关闭，手动刮削、提交入队与新片自动增量刮削均已停用。</span>
        <el-button type="primary" plain size="small" @click="switchTab('settings')">前往开启 →</el-button>
      </div>
      <div v-if="status.gate.active_mode === 'scrape'" class="running-banner">
        <div class="rb-left">
          <el-tag type="success" effect="dark" size="small">媒体刮削执行中</el-tag>
          <span class="rb-phase">{{ phaseLabel }}</span>
          <span class="rb-label">{{ activeProgressLabel }}</span>
        </div>
        <div class="rb-right">
          <el-progress
            v-if="progressPercent > 0"
            :percentage="progressPercent"
            :stroke-width="10"
            style="width: 180px"
          />
          <el-button type="danger" size="small" plain :loading="stopping" @click="stopMedia">
            安全中断（处理完当前文件后停止）
          </el-button>
        </div>
      </div>
    </div>
  </div>

  <!-- 节点 3：待核对与提交队列 -->
  <div class="pipe-node">
    <div class="pipe-dot">3</div>
    <div class="pipe-box pipe-ledger">
      <div class="pipe-head has-body">
        <div class="pipe-title">待核对与提交队列</div>
      </div>

    <!-- 统一暂存 & 提交控制台 -->
    <div class="commit-bar">
      <div class="cb-stats">
        <el-radio-group v-model="taskFilter" size="small" @change="onTaskFilterChange">
          <el-radio-button value="need_confirm">待确认 ({{ status.counts.need_confirm || 0 }})</el-radio-button>
          <el-radio-button value="commit_group">待提交执行 ({{ (status.counts.staged || 0) + (status.counts.queued || 0) + (status.counts.running || 0) }})</el-radio-button>
          <el-radio-button value="failed">失败 ({{ status.counts.failed || 0 }})</el-radio-button>
        </el-radio-group>
      </div>
      <div class="cb-actions">
        <el-tooltip
          v-if="taskFilter === 'need_confirm'"
          content="暂无待确认任务"
          :disabled="(status.counts.need_confirm || 0) > 0"
          placement="top"
        >
          <span>
            <el-button
              size="small"
              plain
              :disabled="(status.counts.need_confirm || 0) === 0"
              :loading="batchStaging"
              @click="batchStageTop1"
            >
              ✨ 批量暂存首选项 (≥50分)
            </el-button>
          </span>
        </el-tooltip>
        <el-button
          v-if="taskFilter === 'need_confirm' && (status.counts.staged || 0) > 0"
          size="small"
          type="primary"
          plain
          @click="goCommitTab"
        >
          待提交执行 ({{ status.counts.staged }}) →
        </el-button>
        <el-tooltip
          v-if="taskFilter === 'commit_group'"
          :content="!status.running ? '顶栏系统开关已停止，暂不允许提交执行' : (!scrapeEnabled ? '「媒体刮削」总开关已关闭，请先在「策略与设置」中开启' : ((status.counts.staged||0)===0 ? '请先在「待确认」中选片暂存，再点击此按钮统一入队执行' : '当前有互斥任务正在执行，请稍候'))"
          :disabled="!commitDisabled"
          placement="top"
        >
          <span>
            <el-button
              type="primary"
              size="small"
              :disabled="commitDisabled"
              :loading="committing"
              @click="commitStaged"
            >
              🚀 提交队列（执行已选 {{ status.counts.staged || 0 }} 条）
            </el-button>
          </span>
        </el-tooltip>
        <el-tooltip
          v-if="taskFilter === 'failed'"
          content="暂无失败任务"
          :disabled="(status.counts.failed || 0) > 0"
          placement="top"
        >
          <span>
            <el-button
              size="small"
              type="danger"
              plain
              :disabled="(status.counts.failed || 0) === 0"
              :loading="clearingTasks"
              @click="clearFailedTasks"
            >
              清理失败项
            </el-button>
          </span>
        </el-tooltip>
      </div>
    </div>

    <div v-if="!tasks.length" class="empty-box">
      当前暂无待核对或待提交的刮削任务。新刮削结果可在下方「最近一轮刮削战报」或「记录查询 → 刮削记录」查看。
    </div>

    <div v-else class="task-list">
      <ScrapeTaskCard
        v-for="t in pagedTasks"
        :key="t.id"
        :t="t"
        :expanded="!!expandedGroups[t.id]"
        :batch-applying="batchApplyingId === t.id"
        :fmt-size-mb="fmtSizeMb"
        :tmdb-url="tmdbUrl"
        @manual-search="openManualSearch"
        @unstage="unstageTask"
        @ignore="ignoreTask"
        @retry="retryTask"
        @open-meta="openMetaModal"
        @toggle-expand="toggleGroupExpand"
        @batch-apply="batchApplySameTitle"
        @select-candidate="selectCandidate"
      />
    </div>

    <!-- 刮削结果分页栏（与整理结果完全对齐） -->
    <div v-if="tasks.length" class="pagination-bar">
      <el-pagination
        v-model:current-page="taskPage"
        v-model:page-size="taskPageSize"
        :page-sizes="[5, 10, 20, 50]"
        :total="tasks.length"
        :layout="paginationLayout"
        :pager-count="isMobile ? 5 : 7"
        background
        size="small"
      />
    </div>
    </div>
  </div>

  <!-- 节点 4：最近一轮刮削战报 -->
  <ScrapeReportCard :report="latestReport" :loading="reportLoading" @refresh="loadLatestReport" />
  </div>

  <!-- 手动搜索 TMDB 弹窗 -->
  <ScrapeManualDialog
    :dialog="manualDialog"
    :rebinding="rebinding"
    :tmdb-url="tmdbUrl"
    @search="searchManualTmdb"
    @pick="pickManualResult"
  />

  <!-- 本地元数据 NFO / 海报 / STRM 预览弹窗 -->
  <ScrapeMetaDialog v-model="metaDialog.open" :task-id="metaDialog.taskId" :data="metaDialog.data" />
  </div>
</template>

<script setup>
import { computed, inject, ref, watch } from 'vue'
import { api, errMsg, fmtTime, toast } from '../../api'
import { confirmAction } from '../../composables/confirmDialog'
import ScrapeReportCard from './ScrapeReportCard.vue'
import ScrapeMetaDialog from './ScrapeMetaDialog.vue'
import ScrapeManualDialog from './ScrapeManualDialog.vue'
import ScrapeTaskCard from './ScrapeTaskCard.vue'

const {
  status,
  scrapeRules,
  activeScrapeRules,
  isBusy,
  isMobile,
  paginationLayout,
  phaseLabel,
  activeProgressLabel,
  progressPercent,
  stopping,
  stopMedia,
  loadStatus,
  openScrapeRuleDialog,
  toggleRuleEnabled,
  delRule,
  fmtSizeMb,
  tmdbUrl,
  switchTab,
} = inject('mediaCtx')

const taskFilter = ref('need_confirm')
const taskPage = ref(1)
const taskPageSize = ref(10)
const tasks = ref([])
const latestReport = ref({ empty: true })
const reportLoading = ref(false)
const startingScrape = ref(false)
const committing = ref(false)

const pagedTasks = computed(() => {
  const start = (taskPage.value - 1) * taskPageSize.value
  return tasks.value.slice(start, start + taskPageSize.value)
})
watch(taskPageSize, () => { taskPage.value = 1 })

const scrapeEnabled = computed(() => !!status.value.enabled?.scrape)
const scrapeBtnDisabled = computed(() => !status.value.running || !scrapeEnabled.value || isBusy.value || !status.value.tmdb_configured || activeScrapeRules.value.length === 0)
const commitDisabled = computed(() =>
  !status.value.running
  || !scrapeEnabled.value
  || (status.value.counts.staged || 0) === 0
  || ['organize', 'auto_move', 'strm', 'dedupe'].includes(status.value.gate.active_mode)
)
const scrapeBtnTip = computed(() => {
  if (!status.value.running) return '顶栏系统处于停止状态，请先启动系统'
  if (!scrapeEnabled.value) return '「媒体刮削」总开关已关闭，请先在「策略与设置」中开启'
  if (!status.value.tmdb_configured) return '请先在「订阅追剧」配置 TMDB API Key'
  if (activeScrapeRules.value.length === 0) return '暂无启用的刮削目录规则，请先点击上方添加'
  if (isBusy.value) return '已有互斥的后台任务（自动归档 / 目录整理 / 媒体刮削 / STRM / 重复清理）运行中，请等待结束'
  return ''
})

const expandedGroups = ref({})

function toggleGroupExpand(taskId) {
  expandedGroups.value[taskId] = !expandedGroups.value[taskId]
}

let taskLoadSeq = 0
async function loadLatestReport() {
  reportLoading.value = true
  try {
    const { data } = await api.get('/api/media/scrape/latest-report')
    latestReport.value = data || { empty: true }
  } catch { /* ignore */ }
  finally { reportLoading.value = false }
}

async function loadTasks() {
  const seq = ++taskLoadSeq
  try {
    const [{ data }] = await Promise.all([
      api.get('/api/media/tasks', {
        params: { status: taskFilter.value, task_kind: 'scrape', limit: 150 },
      }),
      loadLatestReport(),
    ])
    if (seq !== taskLoadSeq) return
    tasks.value = data
    const maxPage = Math.max(1, Math.ceil((data?.length || 0) / taskPageSize.value))
    if (taskPage.value > maxPage) taskPage.value = maxPage
  } catch (e) {
    if (seq === taskLoadSeq) toast.error(errMsg(e))
  }
}

async function onTaskFilterChange() {
  taskPage.value = 1
  await loadTasks()
}

async function goCommitTab() {
  taskFilter.value = 'commit_group'
  await onTaskFilterChange()
}

async function runScrape() {
  if (!await confirmAction({
    title: '确认开始媒体刮削？',
    message: `将按已启用的 ${activeScrapeRules.value.length} 条刮削目录扫描并匹配 TMDB（执行期间短暂暂停自动转存，结束后自动恢复）。`,
    confirmText: '开始刮削',
  })) return
  startingScrape.value = true
  try {
    const { data } = await api.post('/api/media/scrape/run', {})
    toast.success(data.msg || '媒体刮削已发起')
    await Promise.all([loadStatus(), loadTasks()])
  } catch (e) { toast.error(errMsg(e)) }
  finally { startingScrape.value = false }
}

const batchApplyingId = ref(null)
async function batchApplySameTitle(task) {
  const parsedTitle = task?.parsed?.title
  const tmdbId = task?.selected_tmdb_id
  if (!parsedTitle || !tmdbId) return
  batchApplyingId.value = task.id
  try {
    const { data } = await api.post('/api/media/tasks/batch-apply-tmdb', {
      parsed_title: parsedTitle,
      tmdb_id: tmdbId,
      kind: task.selected_kind || 'tv',
    })
    toast.success(data.msg || `已批量套用 ${data.count || 0} 条`)
    await Promise.all([loadStatus(), loadTasks()])
  } catch (e) {
    toast.error(errMsg(e))
  } finally {
    batchApplyingId.value = null
  }
}

const selectingTaskId = ref(null)
async function selectCandidate(task, idx) {
  if (selectingTaskId.value === task.id) return
  selectingTaskId.value = task.id
  try {
    const { data } = await api.post(`/api/media/tasks/${task.id}/select`, { cand_idx: idx })
    toast.success(data.msg)
    await Promise.all([loadStatus(), loadTasks()])
  } catch (e) {
    toast.error(errMsg(e))
    await loadTasks()
  } finally {
    selectingTaskId.value = null
  }
}

async function unstageTask(task) {
  try {
    const { data } = await api.post(`/api/media/tasks/${task.id}/unstage`)
    toast.info(data.msg)
    await Promise.all([loadStatus(), loadTasks()])
  } catch (e) { toast.error(errMsg(e)) }
}

async function confirmDelRule(id) {
  if (!await confirmAction({
    title: '删除这条刮削目录规则？',
    message: '删除后无法恢复。',
    confirmText: '删除',
    danger: true,
  })) return
  await delRule(id)
}

async function ignoreTask(task) {
  if (!await confirmAction({
    title: '忽略这条视频？',
    message: '本轮及后续刮削将不再处理。',
    confirmText: '忽略',
    type: 'info',
  })) return
  try {
    const { data } = await api.post(`/api/media/tasks/${task.id}/ignore`)
    toast.info(data.msg)
    await Promise.all([loadStatus(), loadTasks()])
  } catch (e) { toast.error(errMsg(e)) }
}

const batchStaging = ref(false)
async function batchStageTop1() {
  if (batchStaging.value) return
  if (!await confirmAction({
    title: '确认批量暂存首选项？',
    message: '将为所有待确认且首选项得分 ≥ 50 的条目自动选定首位候选并移入「已选待提交」（暂不改盘，提交队列前仍可逐条调整）。',
    confirmText: '确认暂存',
    type: 'info',
  })) return
  batchStaging.value = true
  try {
    const { data } = await api.post('/api/media/tasks/batch-stage', { mode: 'auto_top1', min_score: 50 })
    toast.success(data.msg)
    await Promise.all([loadStatus(), loadTasks()])
  } catch (e) { toast.error(errMsg(e)) }
  finally { batchStaging.value = false }
}

async function retryTask(task) {
  try {
    const { data } = await api.post(`/api/media/tasks/${task.id}/retry`)
    toast.success(data.msg || '已重试')
    await Promise.all([loadStatus(), loadTasks()])
  } catch (e) { toast.error(errMsg(e)) }
}

async function commitStaged() {
  const count = status.value.counts.staged || 0
  if (!await confirmAction({
    title: `确认提交已选的 ${count} 条刮削任务？`,
    message: '提交后将按顺序重命名/移动文件并在本地生成 NFO 与海报（执行期间短暂暂停自动转存）。',
    confirmText: '确认提交',
  })) return
  committing.value = true
  try {
    const { data } = await api.post('/api/media/tasks/commit', {})
    toast.success(data.msg)
    await Promise.all([loadStatus(), loadTasks()])
  } catch (e) { toast.error(errMsg(e)) }
  finally { committing.value = false }
}

const clearingTasks = ref(false)
async function clearFailedTasks() {
  if (clearingTasks.value) return
  if (!await confirmAction({
    title: '清理所有失败的刮削任务？',
    message: '仅清理「失败」队列任务，已完成的历史刮削记录将继续保留在「记录查询 → 刮削记录」。',
    confirmText: '清理',
    danger: true,
  })) return
  clearingTasks.value = true
  try {
    await api.delete('/api/media/tasks/clear', { params: { scope: 'failed' } })
    toast.success('已清理失败任务')
    await Promise.all([loadStatus(), loadTasks()])
  } catch (e) { toast.error(errMsg(e)) }
  finally { clearingTasks.value = false }
}

// ---------- 手动搜索 TMDB ----------
const manualDialog = ref({ open: false, mode: 'stage', task: null, q: '', kind: 'multi', year: '', loading: false, results: [] })
const rebinding = ref(false)

function openManualSearch(task, mode = 'stage') {
  manualDialog.value = {
    open: true,
    mode,
    task,
    q: task.selected_title || task.parsed?.title || task.orig_name.replace(/\.[^.]+$/, ''),
    kind: (task.selected_kind || task.media_type) === 'tv' ? 'tv' : 'multi',
    year: task.selected_year || task.parsed?.year || '',
    loading: false,
    results: [],
  }
  searchManualTmdb()
}

let manualSearchSeq = 0
async function searchManualTmdb() {
  if (!manualDialog.value.q.trim()) return
  const seq = ++manualSearchSeq
  manualDialog.value.loading = true
  try {
    const { data } = await api.get('/api/media/tmdb/search', {
      params: { q: manualDialog.value.q, kind: manualDialog.value.kind, year: manualDialog.value.year },
    })
    if (seq === manualSearchSeq) manualDialog.value.results = data
  } catch (e) {
    if (seq === manualSearchSeq) toast.error(errMsg(e))
  } finally {
    if (seq === manualSearchSeq) manualDialog.value.loading = false
  }
}

async function pickManualResult(r) {
  if (!manualDialog.value.task) return
  if (manualDialog.value.mode === 'rebind') {
    if (rebinding.value) return
    if (!await confirmAction({
      title: `确认纠偏改绑为「${r.title}${r.year ? ` (${r.year})` : ''}」？`,
      message: '将把 115 网盘内已落盘文件迁移至新片名目录、清理旧错误本地元数据并重建 NFO/海报（若已开启 STRM 生成及刮削后自动增量生成则同步重建 .strm）。',
      confirmText: '确认改绑',
      type: 'warning',
    })) return
    rebinding.value = true
    try {
      const { data } = await api.post(`/api/media/tasks/${manualDialog.value.task.id}/rebind`, {
        tmdb_id: r.tmdb_id,
        kind: r.kind,
      })
      toast.success(data.msg || '纠偏改绑完成')
      manualDialog.value.open = false
      await Promise.all([loadStatus(), loadTasks()])
    } catch (e) { toast.error(errMsg(e)) }
    finally { rebinding.value = false }
    return
  }
  if (rebinding.value) return
  rebinding.value = true
  try {
    const { data } = await api.post(`/api/media/tasks/${manualDialog.value.task.id}/select`, {
      tmdb_id: r.tmdb_id,
      kind: r.kind,
    })
    toast.success(data.msg)
    manualDialog.value.open = false
    await Promise.all([loadStatus(), loadTasks()])
  } catch (e) { toast.error(errMsg(e)) }
  finally { rebinding.value = false }
}

const metaDialog = ref({ open: false, taskId: 0, data: null })

async function openMetaModal(task) {
  try {
    const { data } = await api.get('/api/media/meta/inspect', { params: { task_id: task.id } })
    metaDialog.value = { open: true, taskId: task.id, data }
  } catch (e) { toast.error(errMsg(e)) }
}

defineExpose({
  loadTasks,
})
</script>
