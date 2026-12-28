<template>
  <div>
  <!-- 定时文件整理（按目录映射移动中文文件） -->
  <el-card shadow="never" class="page-card" style="margin-top: 16px">
    <template #header>
      <div class="organize-header-toolbar">
        <div class="header-left">
          <span class="organize-main-title title-with-soft"><SoftIcon name="swap" tone="blue" size="sm" />定时自动归档分流</span>
          <el-switch
            v-model="moveSettings.auto_move_enabled"
            class="organize-master-switch"
            active-text="功能已开启"
            inactive-text="功能已关闭"
            inline-prompt
            @change="onToggleAutoMove"
          />
        </div>
        <div class="header-actions">
          <el-tooltip
            effect="dark"
            :disabled="systemRunning && !!moveSettings.auto_move_enabled && !isMediaMutexActive && gateState === 'idle'"
            :content="!systemRunning ? '系统处于停止状态，请先在顶栏点击「开始运行」' : (gateState !== 'idle' && !isMediaMutexActive ? '当前正在执行自动归档分流，请等待完成' : (isMediaMutexActive ? `当前正在执行「${({ organize: '目录整理', scrape: '媒体刮削', strm: 'STRM 生成', dedupe: '重复清理' }[activeMode] || '独占任务')}」，请稍后再试` : '定时自动归档分流功能当前为关闭状态，请先开启左侧总开关'))"
            placement="top"
          >
            <span>
              <el-button
                type="primary"
                :disabled="!systemRunning || !moveSettings.auto_move_enabled || isMediaMutexActive || gateState !== 'idle'"
                :loading="runningMove"
                @click="runAutoMoveNow"
              >
                <el-icon><CaretRight /></el-icon>
                <span>立即排队执行</span>
              </el-button>
            </span>
          </el-tooltip>
        </div>
      </div>
    </template>

    <div class="tip-box" style="margin-bottom: 12px">
      <strong>作用域提示：</strong>本页功能总开关与归档规则、目录映射均按<strong>当前工作区独立保存</strong>；在某个工作区关闭总开关不会影响其他工作区。定时计划、默认归档模式及 6 项分流策略开关为<strong>全局共享</strong>，停用某个工作区后它将自动退出定时任务。
    </div>

    <div v-if="!systemRunning" class="tip-box is-warn" style="margin-bottom: 12px">
      系统未运行，自动归档仅保留开关与规则配置、暂停定时触发，请先点击顶栏「开始运行」。
    </div>

    <div v-if="isMediaMutexActive" class="tip-box is-warn" style="margin-bottom: 12px">
      互斥任务执行中：当前正在执行「{{ ({ organize: '目录整理', scrape: '媒体刮削', strm: 'STRM 生成', dedupe: '重复清理' }[activeMode] || '独占任务') }}」，当前任务结束后自动解除。
    </div>

    <!-- 规则说明与风控隔离保护 -->
    <div class="tip-box" style="margin-bottom: 12px">
      <strong>自动归档规则说明与风控保护：</strong>按规则顺序<strong>仅移动正片视频与匹配字幕（不移动文件夹；云下载模式仅移正片视频）</strong>，默认需文件名含<strong>汉字</strong>且<strong>匹配剧名</strong>（如 <code>折月亮.S01E12.mkv</code> 移动，<code>1.mp4</code> 不移动）。执行期间会<strong>自动暂停转存</strong>以防风控，完成后自动恢复。
    </div>

    <div v-if="mixedSources.length" class="tip-box is-warn" style="margin-bottom: 12px; display: flex; align-items: center; justify-content: space-between; gap: 10px; flex-wrap: wrap">
      <span>源目录 <strong>{{ mixedSources.join('、') }}</strong> 下同时存在「限定分类」与「未限定分类」的启用规则；未限定分类的规则会自动避开已被限定分类规则认领的分类，建议给同源目录所有规则都设置分类，避免同名剧被总库规则误认领。</span>
      <el-button size="small" type="warning" plain @click="openBatchCat">批量补全分类</el-button>
    </div>

    <!-- 整理参数控制面板：2栏响应式卡片布局 -->
    <div class="organize-config-grid">
      <!-- 卡片 A：分流模式与匹配规则 -->
      <AutoMoveStrategyCard
        :settings="moveSettings"
        @change-mode="changeMoveMode"
        @save="saveMoveSettings"
      />

      <!-- 卡片 B：调度计划与时间预测 -->
      <AutoMoveScheduleCard
        :settings="moveSettings"
        :next-runs="nextRuns"
        :system-running="systemRunning"
        @change-schedule-type="changeScheduleType"
        @add-time="addFixedTime"
        @remove-time="removeFixedTime"
        @update-interval="onUpdateInterval"
      />
    </div>

    <!-- 动态排空/整理状态条（强点或定时触发时实时跟踪队列终点） -->
    <div v-if="gateState === 'draining'" class="drain-banner">
      <el-icon class="is-loading" style="color: #e6a23c; font-size: var(--fs-title); flex-shrink: 0"><Loading /></el-icon>
      <span>
        <strong>正在等待当前转存与云下载队列完成：</strong>
        剩余 <strong>{{ drainStatus.unfinished }}</strong> 个任务
        <template v-if="drainStatus.running">（{{ drainStatus.running }} 个转存中）</template>
        <template v-if="drainStatus.submitted">（{{ drainStatus.submitted }} 个云下载中）</template>
        <template v-if="drainStatus.retrying">（{{ drainStatus.retrying }} 个等待重试）</template>
        <template v-if="drainStatus.queued">（{{ drainStatus.queued }} 个排队中）</template>
        ，全部结束后将自动开始归档。
      </span>
    </div>

    <div v-else-if="gateState === 'organizing'" class="organizing-banner">
      <el-icon class="is-loading" style="color: var(--el-color-primary); font-size: var(--fs-title); flex-shrink: 0"><Loading /></el-icon>
      <span>
        <strong>正在执行自动归档分流：</strong>转存已暂停（防并发风控），正在扫描各源目录并归类...
      </span>
    </div>

    <!-- 规则表格子组件 -->
    <AutoMoveRulesTable
      :rules="moveRules"
      :move-settings="moveSettings"
      :cloud-dirs="cloudDirs"
      :categories="categories"
      :route-dirs="routeDirs"
      :can-preview="systemRunning && !!moveSettings.auto_move_enabled && !isMediaMutexActive && gateState === 'idle' && !runningMove"
      @add="openAddMoveRule"
      @pick-dir="onTablePickDir"
      @save-rule="saveMoveRule"
      @delete-rule="deleteMoveRule"
      @toggle-dir-match="toggleDirMatch"
      @preview-rule="previewSingleRule"
    />
  </el-card>

  <!-- 目录选择器（供表格行路径修改使用） -->
  <DirPicker v-model="pickerVisible" :title="pickerTitle" :memory-key="`auto-move-${pickerKind}`" @pick="onPickDir" @closed="pickerRow = null" />

  <!-- 添加归档规则弹窗子组件 -->
  <AutoMoveRuleDialog
    v-model="dialogVisible"
    :move-settings="moveSettings"
    :cloud-dirs="cloudDirs"
    :categories="categories"
    @created="onRulesMutated"
  />

  <AutoMovePreviewDialog ref="previewDlgRef" @started="onPreviewStarted" />

  <el-dialog v-model="batchCatVisible" title="批量补全归档规则分类" width="min(520px, calc(100vw - 48px))" align-center destroy-on-close>
    <el-form label-width="90px" size="small">
      <el-form-item label="源目录">
        <el-select v-model="batchCatForm.source_dir" style="width: 100%" placeholder="选择源目录">
          <el-option v-for="s in mixedSources" :key="s" :label="s" :value="s" />
        </el-select>
      </el-form-item>
      <el-form-item label="转存分类">
        <el-select v-model="batchCatForm.category" style="width: 100%" clearable placeholder="选择分类（清空=不限）">
          <el-option v-for="c in categories" :key="c" :label="c" :value="c" />
        </el-select>
      </el-form-item>
      <div class="tip-box" style="font-size: var(--fs-caption); line-height: 1.5">
        仅修改该源目录下「未限定分类」的规则；已设置分类的规则保持不变。
      </div>
    </el-form>
    <template #footer>
      <el-button @click="batchCatVisible = false">取消</el-button>
      <el-button type="primary" :loading="batchCatSaving" :disabled="!batchCatForm.source_dir" @click="applyBatchCat">确定</el-button>
    </template>
  </el-dialog>
  </div>
</template>

<script setup>
import { computed, onMounted, onUnmounted, ref } from 'vue'
import { ElMessage } from 'element-plus'
import { api, errMsg, saveOk } from '../../api'
import { usePolling } from '../../composables/usePolling'
import { alertWarning, confirmAction } from '../../composables/confirmDialog'
import DirPicker from '../DirPicker.vue'
import AutoMoveRulesTable from './AutoMoveRulesTable.vue'
import AutoMoveRuleDialog from './AutoMoveRuleDialog.vue'
import AutoMovePreviewDialog from './AutoMovePreviewDialog.vue'
import AutoMoveScheduleCard from './AutoMoveScheduleCard.vue'
import AutoMoveStrategyCard from './AutoMoveStrategyCard.vue'
import { extractKeyword, normPath } from './autoMoveUtils'
import './auto-move.css'

const previewDlgRef = ref(null)
const pickerVisible = ref(false)
const pickerKind = ref('move_source')
const pickerTitle = ref('选择 115 目录')
let pickerRow = null

// ---------- 定时文件整理（按目录映射移动中文文件） ----------
const moveRules = ref([])
const moveSettings = ref({
  auto_move_enabled: false,
  auto_move_schedule_type: 'interval',
  auto_move_interval_hours: 6,
  auto_move_fixed_times: ['06:00', '12:00', '18:00'],
  auto_move_scan_subdirs: true,
  auto_move_dedup_by_episode: true,
  auto_move_notify: true,
  auto_move_last_run: 0,
  auto_move_mode: 'library',
  auto_move_season_folder: true,
  auto_move_fuzzy_t2s: true,
  auto_move_dir_match_root_files: false,
})
const gateState = ref('idle')
const activeMode = ref('none')
const exclusiveBusy = ref(false)
const isMediaMutexActive = computed(() => exclusiveBusy.value && ['organize', 'scrape', 'strm', 'dedupe'].includes(activeMode.value))
const drainStatus = ref({ unfinished: 0, queued: 0, retrying: 0, running: 0, submitted: 0 })
const nextRuns = ref([])
const systemRunning = ref(false)
const runningMove = ref(false)
const dialogVisible = ref(false)
const cloudDirs = ref([])
const categories = ref([])
const routeDirs = ref([])
const mixedSources = ref([])
const batchCatVisible = ref(false)
const batchCatSaving = ref(false)
const batchCatForm = ref({ source_dir: '', category: '' })

const openBatchCat = () => {
  batchCatForm.value = { source_dir: mixedSources.value[0] || '', category: categories.value[0] || '' }
  batchCatVisible.value = true
}

const applyBatchCat = async () => {
  if (!batchCatForm.value.source_dir) return
  batchCatSaving.value = true
  try {
    const { data } = await api.post('/api/auto-move/rules/batch-category', {
      source_dir: batchCatForm.value.source_dir,
      category: batchCatForm.value.category || '',
    })
    batchCatVisible.value = false
    previewDlgRef.value?.invalidateCache()
    saveOk('已批量补全规则分类', `更新 ${data.updated || 0} 条未限定分类的规则`)
    await loadAutoMove()
  } catch (e) {
    ElMessage.error(errMsg(e))
  } finally {
    batchCatSaving.value = false
  }
}

const onToggleAutoMove = () => {
  if (moveSettings.value.auto_move_enabled) {
    if (moveSettings.value.auto_move_schedule_type === 'fixed_times') {
      const ft = moveSettings.value.auto_move_fixed_times || []
      if (!ft.length) {
        moveSettings.value.auto_move_enabled = false
        alertWarning({ title: '无法开启自动归档分流', message: '调度方式已设为每天固定时间点，但尚未配置执行时段，请先在下方添加时段后再开启！' })
        return
      }
    }
    const enabledRules = (moveRules.value || []).filter(r => r.enabled !== false && r.enabled !== 0)
    if (!enabledRules.length) {
      moveSettings.value.auto_move_enabled = false
      alertWarning({ title: '无法开启自动归档分流', message: '当前工作区暂无启用的归档规则，请先在下方添加并启用至少一条归档规则后再开启！' })
      return
    }
  }
  saveMoveSettings()
}

let sysCheckedOnce = false
let unmounted = false
let loadSeq = 0
let settingsSaveSeq = 0

const checkSysState = async () => {
  try {
    const { data } = await api.get('/api/system/state')
    if (unmounted) return
    const running = !!data.running
    const prev = systemRunning.value
    const wasFirst = !sysCheckedOnce
    sysCheckedOnce = true
    systemRunning.value = running
    if (!wasFirst && running && !prev) {
      loadAutoMove()
    }
  } catch {}
}

// 系统运行状态的轻量轮询（3 秒），页面不可见时自动暂停
const sysPoll = usePolling(checkSysState, 3000)

const loadAutoMove = async (invalidatePreview = false) => {
  if (invalidatePreview) previewDlgRef.value?.invalidateCache()
  const seq = ++loadSeq
  try {
    const { data } = await api.get('/api/auto-move/rules')
    if (unmounted || seq !== loadSeq) return
    if (data.system_running !== undefined) {
      systemRunning.value = !!data.system_running
    }
    moveRules.value = data.rules || []
    cloudDirs.value = data.cloud_dirs || []
    categories.value = data.categories || []
    routeDirs.value = data.route_dirs || []
    mixedSources.value = data.mixed_sources || []
    if (data.settings) {
      moveSettings.value = { ...moveSettings.value, ...data.settings }
    }
    gateState.value = data.gate_state || 'idle'
    activeMode.value = data.active_mode || 'none'
    exclusiveBusy.value = !!data.exclusive_busy
    drainStatus.value = data.drain_status || { unfinished: 0, queued: 0, retrying: 0, running: 0, submitted: 0 }
    nextRuns.value = data.next_runs || []

    if (gateState.value !== 'idle') {
      runningMove.value = !['organize', 'scrape', 'strm', 'dedupe'].includes(activeMode.value)
      startAutoMovePolling()
    } else if (!runningMove.value) {
      stopAutoMovePolling()
    }
  } catch (e) {
    if (!unmounted && seq === loadSeq) ElMessage.error(errMsg(e))
  }
}

const onRulesMutated = () => {
  previewDlgRef.value?.invalidateCache()
  return loadAutoMove()
}

// 排队整理进度轮询（2.5 秒），使用独立 pollSeq，避免吞掉主动 loadAutoMove 响应
let pollSeq = 0
const movePoll = usePolling(async () => {
  const seq = ++pollSeq
  try {
    const wasRunningMove = runningMove.value
    const { data } = await api.get('/api/auto-move/rules')
    if (unmounted || seq !== pollSeq) return
    if (data.system_running !== undefined) systemRunning.value = !!data.system_running
    gateState.value = data.gate_state || 'idle'
    activeMode.value = data.active_mode || 'none'
    exclusiveBusy.value = !!data.exclusive_busy
    drainStatus.value = data.drain_status || { unfinished: 0, queued: 0, retrying: 0, running: 0, submitted: 0 }
    nextRuns.value = data.next_runs || []
    if (data.categories) categories.value = data.categories
    if (data.cloud_dirs) cloudDirs.value = data.cloud_dirs
    if (data.route_dirs) routeDirs.value = data.route_dirs
    if (data.mixed_sources) mixedSources.value = data.mixed_sources
    if (gateState.value === 'idle') {
      stopAutoMovePolling()
      runningMove.value = false
      moveRules.value = data.rules || []
      if (data.settings) moveSettings.value = { ...moveSettings.value, ...data.settings }
      if (wasRunningMove) {
        const lr = data.last_result
        if (lr && lr.risk_aborted) {
          ElMessage.warning('排队归档因触发 115 风控信号已熔断中止，请检查账号状态（转存已恢复）')
        } else if (lr && lr.cancelled) {
          ElMessage.info('排队归档已安全中断（转存已恢复）')
        } else if (lr && lr.ok === false) {
          ElMessage.error(lr.msg || '排队归档未完成，请查看系统日志')
        } else if (lr && lr.total_moved !== undefined) {
          ElMessage.success(`排队归档完成：共处理 ${lr.total_rules} 条规则，移动 ${lr.total_moved} 个文件（转存已恢复）`)
        } else {
          ElMessage.success('排队归档流程已全部完成（转存已恢复）')
        }
      }
    } else {
      runningMove.value = !['organize', 'scrape', 'strm', 'dedupe'].includes(activeMode.value)
    }
  } catch (e) {
    console.debug('[auto-move]', e)
  }
}, 2500)

const startAutoMovePolling = () => {
  movePoll.start()
}

const stopAutoMovePolling = () => {
  movePoll.stop()
}

const onTablePickDir = ({ row, kind }) => {
  pickerRow = row
  pickerKind.value = kind
  pickerTitle.value = kind === 'move_source'
    ? '选择归档监控的源目录'
    : (moveSettings.value.auto_move_mode === 'library' ? '选择媒体总库目标目录' : '选择剧集目标目录')
  pickerVisible.value = true
}

const onPickDir = async (val) => {
  const picked = normPath(val)
  if (!picked || picked === '/') {
    await alertWarning({
      title: '不能选择网盘根目录',
      message: '请选择具体的子目录作为源目录或目标目录。',
    })
    return
  }
  if (pickerKind.value === 'move_source') {
    if (pickerRow) {
      const dst = normPath(pickerRow.target_dir)
      if (dst && (picked === dst || dst.startsWith(`${picked}/`) || picked.startsWith(`${dst}/`))) {
        await alertWarning({
          title: '源目录与目标目录不能相同或互相包含',
          message: '请确保源目录与目标目录相互独立，避免归档时产生循环移动。',
        })
        return
      }
      const oldSource = pickerRow.source_dir
      if (pickerRow.dir_match && !(cloudDirs.value || []).includes(picked)) {
        const ok = await confirmAction({
          title: '修改源目录？',
          message: '新源目录不是云下载目录，云下载模式将自动关闭，回落为按文件名匹配的基本规则并保持启用。',
          confirmText: '修改并关闭',
        })
        if (!ok || unmounted) return
        pickerRow.dir_match = 0
      }
      pickerRow.source_dir = val
      const saved = await saveMoveRule(pickerRow)
      if (saved === false && !unmounted) pickerRow.source_dir = oldSource
    }
  } else if (pickerKind.value === 'move_target') {
    if (pickerRow) {
      const src = normPath(pickerRow.source_dir)
      if (src && (src === picked || picked.startsWith(`${src}/`) || src.startsWith(`${picked}/`))) {
        await alertWarning({
          title: '源目录与目标目录不能相同或互相包含',
          message: '请确保源目录与目标目录相互独立，避免归档时产生循环移动。',
        })
        return
      }
      const prevAutoKw = extractKeyword(pickerRow.target_dir)
      pickerRow.target_dir = val
      if (!pickerRow.keyword || pickerRow.keyword === prevAutoKw) {
        pickerRow.keyword = extractKeyword(val)
      }
      await saveMoveRule(pickerRow)
    }
  }
}

const changeMoveMode = (mode) => {
  if (moveSettings.value.auto_move_mode === mode) return
  moveSettings.value.auto_move_mode = mode
  saveMoveSettings()
}

const onUpdateInterval = (v) => {
  moveSettings.value.auto_move_interval_hours = v
  saveMoveSettings()
}

const changeScheduleType = (type) => {
  if (moveSettings.value.auto_move_schedule_type === type) return
  moveSettings.value.auto_move_schedule_type = type
  if (type === 'fixed_times' && (!moveSettings.value.auto_move_fixed_times || !moveSettings.value.auto_move_fixed_times.length)) {
    moveSettings.value.auto_move_fixed_times = ['06:00', '12:00', '18:00']
    ElMessage.info('已为您预置常用时间点 [06:00, 12:00, 18:00]，可自由增删')
  }
  saveMoveSettings()
}

const saveMoveSettings = async () => {
  const seq = ++settingsSaveSeq
  try {
    const payload = { ...moveSettings.value }
    const { data } = await api.put('/api/auto-move/settings', payload)
    if (seq !== settingsSaveSeq) return
    previewDlgRef.value?.invalidateCache()
    if (data && data.next_runs) {
      nextRuns.value = data.next_runs
    }
    saveOk('归档设置已更新')
  } catch (e) {
    if (seq !== settingsSaveSeq) return
    ElMessage.error(errMsg(e))
    loadAutoMove()
  }
}

const addFixedTime = (raw) => {
  const m = String(raw || '').trim().match(/^([01]?\d|2[0-3]):([0-5]\d)$/)
  if (!raw || !String(raw).trim()) return
  if (!m) {
    alertWarning({ title: '时间格式无效', message: '时间格式须为 HH:MM（如 06:00）' })
    return
  }
  const t = `${String(parseInt(m[1], 10)).padStart(2, '0')}:${m[2]}`
  const cur = Array.isArray(moveSettings.value.auto_move_fixed_times) ? [...moveSettings.value.auto_move_fixed_times] : []
  if (cur.includes(t)) {
    ElMessage.info('该时间点已存在')
    return
  }
  cur.push(t)
  cur.sort()
  moveSettings.value.auto_move_fixed_times = cur
  saveMoveSettings()
}

const removeFixedTime = (t) => {
  const cur = (moveSettings.value.auto_move_fixed_times || []).filter(x => x !== t)
  if (moveSettings.value.auto_move_enabled && moveSettings.value.auto_move_schedule_type === 'fixed_times' && cur.length === 0) {
    alertWarning({ title: '无法清空时段', message: '总开关处于开启状态，固定时间点至少需保留一个！若要清空，请先关闭总开关' })
    return
  }
  moveSettings.value.auto_move_fixed_times = cur
  saveMoveSettings()
}

const saveMoveRule = async (rule) => {
  try {
    const { data } = await api.post('/api/auto-move/rules', rule)
    previewDlgRef.value?.invalidateCache()
    saveOk('归档规则已更新')
    if (data?.warning) ElMessage.warning({ message: data.warning, duration: 6000 })
    await loadAutoMove()
  } catch (e) {
    ElMessage.error(errMsg(e))
    await loadAutoMove()  // 保存失败：以服务端为准还原本地行状态（防止 UI 与库不一致）
  }
}

// 云下载模式内联开关（非对称）：开 = 校验源目录 + 确认弹窗；关 = 直接生效
const toggleDirMatch = async (row) => {
  if (!row.dir_match) {
    await saveMoveRule(row)
    return
  }
  const ok = await confirmAction({
    title: '开启云下载模式？',
    message: '本规则将按任务子目录名匹配（子目录内文件可为纯英文名），不再按文件名匹配；' +
      '源目录根部散落的文件不参与归档；目录内广告/微小体积文件自动过滤。',
    confirmText: '开启',
  })
  if (!ok) {
    row.dir_match = 0
    return
  }
  await saveMoveRule(row)
}

const deleteMoveRule = async (id) => {
  if (!await confirmAction({
    title: '删除这条归档规则？',
    message: '删除后该规则立即失效。',
    confirmText: '删除',
    danger: true,
  })) return
  try {
    await api.delete(`/api/auto-move/rules/${id}`)
    previewDlgRef.value?.invalidateCache()
    ElMessage.success('归档规则已删除')
    await loadAutoMove()
  } catch (e) {
    ElMessage.error(errMsg(e))
  }
}

const openAddMoveRule = () => {
  dialogVisible.value = true
}

const previewSingleRule = async (row) => {
  if (runningMove.value || !row?.id) return
  runningMove.value = true
  try {
    await previewDlgRef.value?.runPreview([row.id])
  } finally {
    runningMove.value = false
  }
}

const runAutoMoveNow = async () => {
  if (runningMove.value) return
  if (!moveSettings.value.auto_move_enabled) {
    alertWarning({ title: '功能尚未开启', message: '定时自动归档分流功能尚未开启，请先打开功能总开关！' })
    return
  }
  runningMove.value = true
  try {
    await previewDlgRef.value?.runPreview()
  } finally {
    runningMove.value = false
  }
}

const onPreviewStarted = ({ gate_state, drain_status }) => {
  runningMove.value = false
  gateState.value = gate_state || 'draining'
  if (drain_status) drainStatus.value = drain_status
  startAutoMovePolling()
}

onMounted(() => {
  checkSysState()
  sysPoll.start()
  window.addEventListener('focus', checkSysState)
})

onUnmounted(() => {
  unmounted = true
  stopAutoMovePolling()
  sysPoll.stop()
  window.removeEventListener('focus', checkSysState)
})

defineExpose({ loadAutoMove })
</script>
