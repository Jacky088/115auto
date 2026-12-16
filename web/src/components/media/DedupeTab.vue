<template>
  <div>
  <div class="media-pipeline">

  <!-- 节点 1：清理规则 -->
  <div class="pipe-node">
    <div class="pipe-dot">1</div>
    <div class="pipe-box">
      <div class="pipe-head has-body">
        <div class="pipe-title">清理规则（按 SHA1 查重）</div>
        <div class="step-ops">
          <el-button type="warning" size="small" @click="openDedupeRuleDialog()">+ 添加清理规则</el-button>
        </div>
      </div>

    <div v-if="dedupeRules.length" class="active-rules-table">
      <el-table :data="dedupeRules" size="small" stripe>
        <el-table-column prop="name" label="规则名称" min-width="120" />
        <el-table-column prop="source_dir" label="扫描目录" min-width="190" />
        <el-table-column label="扫描范围" width="105" align="center">
          <template #default="{ row }">
            <el-tag size="small" effect="plain" :type="row.include_subdirs ? 'primary' : 'info'">
              {{ row.include_subdirs ? '含子目录' : '仅当前层' }}
            </el-tag>
          </template>
        </el-table-column>
        <el-table-column label="忽略小于" width="95" align="center">
          <template #default="{ row }">{{ row.min_size_mb ? `${row.min_size_mb} MB` : '不过滤' }}</template>
        </el-table-column>
        <el-table-column label="启用" width="75" align="center">
          <template #default="{ row }">
            <el-switch :model-value="!!row.enabled" size="small" @change="(v) => toggleDedupeRule(row, v)" />
          </template>
        </el-table-column>
        <el-table-column label="操作" width="155" align="center">
          <template #default="{ row }">
            <el-button link type="primary" size="small" :disabled="!row.enabled || !dedupeEnabled || !status.running || isBusy || dedupePreviewing" @click="previewDedupeRule(row)">扫描预览</el-button>
            <el-button link type="primary" size="small" @click="openDedupeRuleDialog(row)">编辑</el-button>
            <el-button link type="danger" size="small" @click="delDedupeRule(row.id)">删除</el-button>
          </template>
        </el-table-column>
      </el-table>
    </div>
    <div v-else class="empty-rules-box">
      <span>当前暂无清理规则。请点击右上角「+ 添加清理规则」配置需要扫描重复文件的目录。</span>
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
          <span class="step-meta">
            启用规则 {{ activeDedupeRules.length }} 条 · 上次清理：{{ status.last_run.dedupe ? fmtTime(status.last_run.dedupe) : '尚未执行' }}
          </span>
          <el-tooltip :content="dedupeBtnTip" :disabled="!dedupeBtnDisabled" placement="top">
            <span>
              <el-button
                type="warning"
                size="default"
                :disabled="dedupeBtnDisabled"
                :loading="dedupePreviewing"
                @click="openDedupePreview()"
              >
                🔍 扫描并预览重复文件
              </el-button>
            </span>
          </el-tooltip>
        </div>
      </div>

      <div v-if="!dedupeEnabled" class="tip-box is-warn mt12" style="display: flex; align-items: center; justify-content: space-between; gap: 10px; flex-wrap: wrap">
        <span>⚠️ 「重复清理」功能总开关已关闭，扫描预览与移入回收站均已停用（既有清理规则已保留）。</span>
        <el-button type="primary" plain size="small" @click="switchTab('settings')">前往开启 →</el-button>
      </div>
      <div v-if="status.gate.active_mode === 'dedupe'" class="running-banner">
        <div class="rb-left">
          <el-tag type="warning" effect="dark" size="small">重复清理执行中</el-tag>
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

  <!-- 节点 3：最近一轮清理战报 -->
  <div class="pipe-node">
    <div class="pipe-dot">3</div>
    <div class="pipe-box pipe-ledger">
      <div class="pipe-head has-body">
        <div class="pipe-title">最近一轮清理战报</div>
        <div class="step-ops">
          <el-button size="small" plain :loading="reportLoading" @click="loadDedupeRecords">🔄 刷新</el-button>
          <el-button link type="primary" size="small" @click="$router.push('/transfers?tab=dedupe')">
            查看详细清理记录 →
          </el-button>
        </div>
      </div>

      <div class="tip-box mb12" style="display: flex; align-items: center; justify-content: space-between; gap: 10px; flex-wrap: wrap">
        <span>恢复方式：可前往「网盘文件 → 115 回收站」或登录 115 网页端回收站一键还原误删文件。</span>
        <el-button link type="primary" size="small" @click="$router.push('/files')">前往网盘文件 →</el-button>
      </div>

      <template v-if="!latestReport.empty">
        <div class="commit-bar" style="margin-bottom: 10px">
          <div class="cb-stats" style="display: flex; align-items: center; gap: 8px; flex-wrap: wrap">
            <span class="step-meta">{{ fmtTime(latestReport.finished_at) }} · #{{ latestReport.batch_id }}</span>
            <el-tag type="success" effect="light" size="small">已移入回收站 {{ latestReport.deleted || 0 }} 个</el-tag>
            <el-tag type="primary" effect="light" size="small">释放空间 {{ fmtSizeMb(latestReport.freed_bytes) || '0 MB' }}</el-tag>
            <el-tag v-if="(latestReport.failed || 0) > 0" type="danger" effect="light" size="small">
              失败 {{ latestReport.failed }} 个
            </el-tag>
          </div>
        </div>

        <el-table v-if="latestReport.items && latestReport.items.length" :data="latestReport.items" size="small" stripe max-height="420">
          <el-table-column prop="file_name" label="文件名" min-width="190" show-overflow-tooltip />
          <el-table-column prop="file_path" label="原路径" min-width="220" show-overflow-tooltip />
          <el-table-column label="大小" width="95">
            <template #default="{ row }">{{ fmtSizeMb(row.size) || '0 MB' }}</template>
          </el-table-column>
          <el-table-column label="状态" width="95">
            <template #default="{ row }">
              <el-tag size="small" :type="row.status === 'deleted' ? 'success' : 'danger'">
                {{ row.status === 'deleted' ? '已入回收站' : '失败' }}
              </el-tag>
            </template>
          </el-table-column>
          <el-table-column label="说明 / 失败原因" min-width="160" show-overflow-tooltip>
            <template #default="{ row }">{{ row.note || row.error || '—' }}</template>
          </el-table-column>
        </el-table>
        <div v-if="(latestReport.total || 0) > (latestReport.items?.length || 0)" class="tip-block mt8">
          … 其余 {{ latestReport.total - latestReport.items.length }} 项未展开，完整清理明细与按批次/文件名检索请前往「记录查询 → 清理记录」。
        </div>
      </template>
      <div v-else class="empty-box">暂无清理战报。完成一次重复清理后，此处将展示最近一轮清理结果与释放空间统计。</div>
    </div>
  </div>
  </div>

  <!-- 新增/编辑重复清理规则弹窗 -->
  <el-dialog
    v-model="dedupeRuleDialog.open"
    :title="dedupeRuleDialog.id ? '编辑重复清理规则' : '新增重复清理规则'"
    width="min(560px, calc(100vw - 36px))"
    align-center
  >
    <el-form
      :model="dedupeRuleDialog"
      :label-width="isMobile ? 'auto' : '110px'"
      :label-position="isMobile ? 'top' : 'left'"
    >
      <el-form-item label="规则名称">
        <el-input v-model="dedupeRuleDialog.name" placeholder="例如：电影库重复清理（留空自动取目录名）" />
      </el-form-item>
      <el-form-item label="扫描目录" required>
        <div class="dir-selector-wrap">
          <div v-if="dedupeRuleDialog.source_dir" class="dir-selected-box">
            <span class="dir-icon">📁</span>
            <span class="dir-path-text" :title="dedupeRuleDialog.source_dir">{{ dedupeRuleDialog.source_dir }}</span>
            <el-button size="small" type="primary" plain @click="openDedupeDirPicker">重新选取</el-button>
          </div>
          <div v-else class="dir-unselected-box">
            <el-button type="primary" plain @click="openDedupeDirPicker">📁 选取网盘目录</el-button>
            <span class="required-warn">（* 必选：必须选取扫描目录）</span>
          </div>
        </div>
        <div class="tip-block">将在此目录内扫描 SHA1 完全相同的重复文件（必须选取）</div>
      </el-form-item>
      <el-form-item label="扫描范围">
        <el-radio-group v-model="dedupeRuleDialog.include_subdirs">
          <el-radio-button :value="true">含子目录</el-radio-button>
          <el-radio-button :value="false">仅当前层</el-radio-button>
        </el-radio-group>
      </el-form-item>
      <el-form-item label="忽略小于">
        <div class="min-size-field">
          <div class="min-size-row">
            <el-input-number
              v-model="dedupeRuleDialog.min_size_mb"
              :min="0"
              :max="1024000"
              :step="10"
              :precision="0"
              :value-on-clear="0"
              style="width: 150px"
            />
            <span class="min-size-unit">MB</span>
          </div>
          <div class="tip-block">0 表示不忽略任何大小（仅限 0～1024000 整数）；小文件不参与查重</div>
        </div>
      </el-form-item>
      <el-form-item label="启用">
        <el-switch v-model="dedupeRuleDialog.enabled" />
      </el-form-item>
    </el-form>
    <template #footer>
      <el-button @click="dedupeRuleDialog.open = false">取消</el-button>
      <el-tooltip content="必须选取扫描目录方可保存规则" :disabled="!!dedupeRuleDialog.source_dir" placement="top">
        <span>
          <el-button type="primary" :disabled="!dedupeRuleDialog.source_dir" :loading="savingDedupeRule" @click="saveDedupeRule">
            保存规则
          </el-button>
        </span>
      </el-tooltip>
    </template>
  </el-dialog>

  <!-- 重复文件预览与保留项选择弹窗 -->
  <el-dialog v-model="dedupePreview.visible" title="重复文件预览 — 确认后移入 115 回收站" width="min(980px, calc(100vw - 36px))" align-center>
    <el-alert
      v-if="!dedupePreview.groups.length"
      type="success"
      :closable="false"
      show-icon
      class="mb12"
      :title="`未发现 SHA1 完全相同的重复文件（已扫描 ${dedupePreview.stats.scanned || 0} 个文件）`"
    />
    <div class="mb12" style="display: flex; flex-wrap: wrap; gap: 8px; align-items: center">
      <el-tag type="warning" effect="dark" size="small">重复组 {{ dedupePreview.stats.duplicate_groups || 0 }} 个</el-tag>
      <el-tag type="danger" size="small">可释放 {{ fmtSizeMb(dedupePreview.stats.freeable_bytes) || '0 MB' }}</el-tag>
      <el-tag size="small">已勾选删除 {{ dedupeDeleteCount }} 个</el-tag>
      <el-tag type="info" size="small">已扫描 {{ dedupePreview.stats.scanned || 0 }} 个文件</el-tag>
      <span class="step-meta">
        SHA1 为空跳过 {{ dedupePreview.stats.no_sha1 || 0 }} · 小于阈值跳过 {{ dedupePreview.stats.small_skipped || 0 }}
      </span>
    </div>

    <div class="mb12" style="display: flex; gap: 8px; flex-wrap: wrap; align-items: center">
      <el-input v-model="dedupeSearch" placeholder="搜索文件名 / 路径" clearable style="width: 260px" @input="dedupeGroupPage = 1" />
      <span class="step-meta">{{ dedupeFilteredGroups.length }} 组 · 当前页显示 {{ pagedDedupeGroups.length }} 组</span>
    </div>

    <div v-if="pagedDedupeGroups.length" class="dedupe-group-list">
      <div v-for="g in pagedDedupeGroups" :key="g.sha1" class="dedupe-group">
        <div class="dg-head">
          <el-tag size="small" effect="plain">SHA1 {{ g.sha1.slice(0, 12) }}</el-tag>
          <span>每个 {{ fmtSizeMb(g.size) }}</span>
          <span>本组可释放 {{ fmtSizeMb(g.freeable) }}</span>
          <span>{{ g.items.length }} 个副本</span>
          <span style="flex: 1"></span>
          <el-checkbox v-model="dedupeSkip[g.sha1]" size="small">跳过本组</el-checkbox>
        </div>
        <div class="dg-items">
          <div v-for="it in g.items" :key="it.file_id" class="dg-item">
            <el-radio
              v-model="dedupeKeep[g.sha1]"
              :value="it.file_id"
              :disabled="dedupeSkip[g.sha1]"
              @change="(v) => onDedupeKeepChange(g, v)"
            >保留</el-radio>
            <div class="dg-info">
              <span class="dg-name">{{ it.file_name }}</span>
              <span class="dg-path">{{ it.file_path }}</span>
            </div>
            <el-checkbox
              v-model="dedupeDel[it.file_id]"
              size="small"
              :disabled="dedupeSkip[g.sha1] || dedupeKeep[g.sha1] === it.file_id"
            >移入回收站</el-checkbox>
          </div>
        </div>
        <div class="dg-tip">
          {{ dedupeSkip[g.sha1]
            ? '本组已跳过：不会执行任何删除'
            : `保留所选 1 个文件，本次删除 ${dedupeGroupDeleteCount(g)} 个（移入回收站）` }}
        </div>
      </div>
    </div>
    <el-empty v-else :image-size="70" description="没有扫描到 SHA1 完全相同的重复文件" />

    <el-pagination
      v-if="dedupeGroupPageCount > 1"
      style="margin-top: 12px; justify-content: flex-end"
      layout="total, prev, pager, next"
      :total="dedupeFilteredGroups.length"
      :page-size="dedupeGroupPageSize"
      v-model:current-page="dedupeGroupPage"
    />

    <template #footer>
      <el-button :loading="dedupePreviewing" @click="rescanDedupe">重新扫描</el-button>
      <el-button @click="dedupePreview.visible = false">取消</el-button>
      <el-button
        type="danger"
        :loading="dedupeRunning"
        :disabled="!dedupeDeleteCount"
        @click="confirmDedupe"
      >
        🗑 确认执行（移入回收站 {{ dedupeDeleteCount }} 个文件）
      </el-button>
    </template>
  </el-dialog>

    <DirPicker v-model="dedupeDirPickerOpen" title="选择重复清理目录" @pick="onDedupeDirPicked" />
  </div>
</template>

<script setup>
import { computed, inject, ref, watch } from 'vue'
import { api, errMsg, fmtTime, toast } from '../../api'
import { runPreviewJob } from '../../composables/previewJob'
import { alertWarning, confirmAction } from '../../composables/confirmDialog'
import DirPicker from '../DirPicker.vue'

const {
  status,
  isBusy,
  isMobile,
  phaseLabel,
  activeProgressLabel,
  progressPercent,
  stopping,
  stopMedia,
  loadStatus,
  fmtSizeMb,
  switchTab,
} = inject('mediaCtx')

const dedupeDirPickerOpen = ref(false)
function openDedupeDirPicker() {
  dedupeDirPickerOpen.value = true
}
function onDedupeDirPicked(pickedPath) {
  dedupeRuleDialog.value.source_dir = pickedPath
  if (!dedupeRuleDialog.value.name.trim() && pickedPath) {
    const segs = pickedPath.split('/').filter(Boolean)
    if (segs.length) dedupeRuleDialog.value.name = `${segs[segs.length - 1]}重复清理`
  }
}

// ---------- 重复清理状态 ----------
const dedupeRules = ref([])
const activeDedupeRules = computed(() => dedupeRules.value.filter(r => !!r.enabled))
const dedupePreviewing = ref(false)
const dedupeRunning = ref(false)
const savingDedupeRule = ref(false)
const reportLoading = ref(false)
const latestReport = ref({ empty: true })

const dedupeEnabled = computed(() => !!status.value.enabled?.dedupe)
const dedupeBtnDisabled = computed(() =>
  !status.value.running || !dedupeEnabled.value || isBusy.value || !activeDedupeRules.value.length)

const dedupeBtnTip = computed(() => {
  if (!status.value.running) return '顶栏系统处于停止状态，请先启动系统'
  if (!dedupeEnabled.value) return '「重复清理」总开关已关闭，请先在「策略与设置」中开启'
  if (activeDedupeRules.value.length === 0) return '暂无启用的清理规则，请先点击上方添加'
  if (isBusy.value) return '已有互斥任务正在执行（自动归档 / 目录整理 / 媒体刮削 / STRM / 重复清理），同一时间只能执行一项，请稍候'
  return ''
})

async function loadDedupeRules() {
  try {
    const { data } = await api.get('/api/media/dedupe/rules')
    dedupeRules.value = Array.isArray(data) ? data : []
  } catch (e) { toast.error(errMsg(e)) }
}

async function loadDedupeRecords() {
  reportLoading.value = true
  try {
    const { data } = await api.get('/api/media/dedupe/latest-report')
    latestReport.value = data || { empty: true }
  } catch (e) { toast.error(errMsg(e)) }
  finally { reportLoading.value = false }
}

// 重复清理规则弹窗（与整理/刮削规则完全独立）
const dedupeRuleDialog = ref({
  open: false, id: 0, name: '', source_dir: '', include_subdirs: true, min_size_mb: 0, enabled: true,
})


// ---------- 重复清理：规则 CRUD ----------
function openDedupeRuleDialog(row = null) {
  dedupeRuleDialog.value = row ? {
    open: true,
    id: row.id,
    name: row.name || '',
    source_dir: row.source_dir || '',
    include_subdirs: !!row.include_subdirs,
    min_size_mb: Number(row.min_size_mb || 0),
    enabled: !!row.enabled,
  } : {
    open: true, id: 0, name: '', source_dir: '', include_subdirs: true, min_size_mb: 0, enabled: true,
  }
}

async function saveDedupeRule() {
  const srcDir = String(dedupeRuleDialog.value.source_dir || '').trim()
  if (!srcDir || srcDir === '/') {
    dedupeRuleDialog.value.source_dir = ''
    await alertWarning({ title: '目录无效', message: '扫描目录为必选项且不能为根目录 /，请重新选取网盘目录' })
    return
  }
  const rawMin = dedupeRuleDialog.value.min_size_mb
  const minSizeMb = rawMin === '' || rawMin === null || rawMin === undefined ? 0 : Number(rawMin)
  if (!Number.isFinite(minSizeMb) || !Number.isInteger(minSizeMb) || minSizeMb < 0 || minSizeMb > 1024000) {
    dedupeRuleDialog.value.min_size_mb = 0
    await alertWarning({ title: '体积参数不合法', message: '忽略体积请输入 0～1024000 之间的整数（单位 MB）' })
    return
  }
  dedupeRuleDialog.value.min_size_mb = minSizeMb
  savingDedupeRule.value = true
  try {
    const payload = {
      name: (dedupeRuleDialog.value.name || '').trim(),
      source_dir: dedupeRuleDialog.value.source_dir,
      include_subdirs: !!dedupeRuleDialog.value.include_subdirs,
      min_size_mb: minSizeMb,
      enabled: !!dedupeRuleDialog.value.enabled,
    }
    if (dedupeRuleDialog.value.id) await api.put(`/api/media/dedupe/rules/${dedupeRuleDialog.value.id}`, payload)
    else await api.post('/api/media/dedupe/rules', payload)
    dedupeRuleDialog.value.open = false
    toast.success('清理规则保存成功')
    await Promise.all([loadDedupeRules(), loadStatus()])
  } catch (e) { toast.error(errMsg(e)) }
  finally { savingDedupeRule.value = false }
}

async function toggleDedupeRule(row, val) {
  try {
    await api.put(`/api/media/dedupe/rules/${row.id}`, {
      name: row.name || '',
      source_dir: row.source_dir,
      include_subdirs: !!row.include_subdirs,
      min_size_mb: Number(row.min_size_mb || 0),
      enabled: !!val,
    })
    await Promise.all([loadDedupeRules(), loadStatus()])
  } catch (e) {
    toast.error(errMsg(e))
    await loadDedupeRules()
  }
}

async function delDedupeRule(id) {
  if (!await confirmAction({
    title: '删除这条清理规则？',
    message: '已产生的清理记录不会被删除。',
    confirmText: '删除',
    danger: true,
  })) return
  try {
    await api.delete(`/api/media/dedupe/rules/${id}`)
    toast.success('已删除清理规则')
    await Promise.all([loadDedupeRules(), loadStatus()])
  } catch (e) { toast.error(errMsg(e)) }
}

// ---------- 重复清理：扫描预览与确认执行 ----------
const dedupePreview = ref({ visible: false, ruleIds: [], groups: [], stats: {} })
const dedupeKeep = ref({})
const dedupeDel = ref({})
const dedupeSkip = ref({})
const dedupeSearch = ref('')
const dedupeGroupPage = ref(1)
const dedupeGroupPageSize = 20

const dedupeFilteredGroups = computed(() => {
  const kw = dedupeSearch.value.trim().toLowerCase()
  const groups = dedupePreview.value.groups || []
  if (!kw) return groups
  return groups.filter(g => (g.items || []).some(it =>
    `${it.file_name || ''} ${it.file_path || ''}`.toLowerCase().includes(kw)))
})
const dedupeGroupPageCount = computed(() =>
  Math.max(1, Math.ceil(dedupeFilteredGroups.value.length / dedupeGroupPageSize)))
watch(() => dedupeFilteredGroups.value.length, (len) => {
  const maxPage = Math.max(1, Math.ceil(len / dedupeGroupPageSize))
  if (dedupeGroupPage.value > maxPage) dedupeGroupPage.value = maxPage
})
const pagedDedupeGroups = computed(() =>
  dedupeFilteredGroups.value.slice(
    (dedupeGroupPage.value - 1) * dedupeGroupPageSize,
    dedupeGroupPage.value * dedupeGroupPageSize,
  ))
const dedupeGroupDeleteCount = (g) => {
  if (dedupeSkip.value[g.sha1]) return 0
  const keep = dedupeKeep.value[g.sha1] || g.keep_id
  return (g.items || []).filter((it) =>
    it.file_id !== keep && dedupeDel.value[it.file_id] !== false).length
}
const dedupeDeleteItems = computed(() => {
  const out = []
  for (const g of dedupePreview.value.groups || []) {
    if (dedupeSkip.value[g.sha1]) continue
    const keep = dedupeKeep.value[g.sha1] || g.keep_id
    for (const it of g.items || []) {
      if (it.file_id !== keep && dedupeDel.value[it.file_id] !== false) {
        out.push({ file_id: it.file_id, sha1: g.sha1, size: it.size })
      }
    }
  }
  return out
})
const dedupeDeleteCount = computed(() => dedupeDeleteItems.value.length)

// 切换保留项：新保留项取消删除勾选，其余副本恢复默认“删除”
const onDedupeKeepChange = (g, keepId) => {
  const next = { ...dedupeDel.value }
  for (const it of g.items || []) next[it.file_id] = it.file_id !== keepId
  dedupeDel.value = next
}

function applyDedupePreview(data, ruleIds) {
  const keep = {}
  const del = {}
  const skip = {}
  for (const g of data.groups || []) {
    keep[g.sha1] = g.keep_id
    skip[g.sha1] = false
    for (const it of g.items || []) del[it.file_id] = it.file_id !== g.keep_id
  }
  dedupeKeep.value = keep
  dedupeDel.value = del
  dedupeSkip.value = skip
  dedupePreview.value = {
    visible: true,
    ruleIds: [...ruleIds],
    groups: data.groups || [],
    stats: data.stats || {},
  }
  dedupeSearch.value = ''
  dedupeGroupPage.value = 1
}

async function previewDedupeRule(row) {
  await openDedupePreview([row.id])
}

async function openDedupePreview(targetRuleIds = null) {
  if (dedupePreviewing.value) return
  const ruleIds = Array.isArray(targetRuleIds) && targetRuleIds.length
    ? targetRuleIds
    : activeDedupeRules.value.map(r => r.id)
  if (!ruleIds.length) {
    await alertWarning({ title: '暂无启用的清理规则', message: '请先在上方添加并启用至少一条重复清理规则。' })
    return
  }
  dedupePreviewing.value = true
  try {
    const data = await runPreviewJob('/api/media/dedupe/preview', { rule_ids: ruleIds },
      { text: '正在扫描重复文件，请勿进行其他操作……（按 Esc 可取消扫描）' })
    if (!data.ok) {
      toast.error(data.msg || '预览失败')
      return
    }
    if (data.truncated) toast.warning(data.msg || '本轮扫描达到预算上限，已返回部分结果')
    const blocked = data.stats?.blocked_rules || []
    if (blocked.length && !(data.groups || []).length) {
      await alertWarning({ title: '源目录设置不合法', message: blocked[0].msg || '源目录设置不合法，已跳过扫描。' })
      return
    }
    applyDedupePreview(data, ruleIds)
  } catch (e) {
    if (e?.silent) return  // 等待超时：已由预览任务给出提示，扫描仍在后台继续
    if (e?.cancelled) toast.info('已取消扫描')
    else toast.error(errMsg(e))
  }
  finally { dedupePreviewing.value = false }
}

async function rescanDedupe() {
  const ruleIds = dedupePreview.value.ruleIds || []
  dedupePreview.value.visible = false
  await openDedupePreview(ruleIds.length ? ruleIds : null)
}

async function confirmDedupe() {
  if (!status.value.running || !dedupeEnabled.value || isBusy.value) {
    await alertWarning({
      title: '当前无法执行重复清理',
      message: !status.value.running
        ? '顶栏系统处于停止状态，请先启动系统。'
        : (!dedupeEnabled.value ? '「重复清理」总开关已关闭，请先在「策略与设置」中开启。' : '已有互斥任务正在执行，请等待结束后再试。'),
    })
    return
  }
  if (!dedupeDeleteCount.value) {
    toast.info('每个重复组至少保留一个文件，当前没有可删除项')
    return
  }
  dedupeRunning.value = true
  try {
    const { data } = await api.post('/api/media/dedupe/run', {
      rule_ids: dedupePreview.value.ruleIds,
      delete_items: dedupeDeleteItems.value,
    })
    dedupePreview.value.visible = false
    toast.success(data.msg || `已发起重复清理（批次 ${data.batch_id}）`)
    await Promise.all([loadStatus(), loadDedupeRecords()])
  } catch (e) { toast.error(errMsg(e)) }
  finally { dedupeRunning.value = false }
}

defineExpose({
  loadDedupeRules,
  loadDedupeRecords,
  hasRecords: () => !latestReport.value.empty,
})
</script>
