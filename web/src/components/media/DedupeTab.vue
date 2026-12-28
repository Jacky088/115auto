<template>
  <div>
  <div class="media-pipeline">

  <!-- 节点 1：清理规则 -->
  <div class="pipe-node">
    <div class="pipe-box">
      <div class="pipe-head has-body">
        <div class="pipe-title"><SoftIcon name="layers" tone="purple" size="sm" />清理规则（按 SHA1 查重）</div>
        <div class="step-ops">
          <el-button type="warning" size="small" @click="ruleDialogRef?.open()">+ 添加清理规则</el-button>
        </div>
      </div>

    <div v-if="dedupeRules.length" class="active-rules-table">
      <el-table :data="dedupeRules" size="small" stripe class="pc-only-table">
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
        <el-table-column label="操作" width="164" align="center">
          <template #default="{ row }">
            <div class="table-actions">
              <el-button link type="primary" size="small" :disabled="!row.enabled || !dedupeEnabled || !status.running || isBusy || dedupePreviewing" @click="previewDedupeRule(row)">扫描预览</el-button>
              <el-button link type="primary" size="small" @click="ruleDialogRef?.open(row)">编辑</el-button>
              <el-button link type="danger" size="small" @click="delDedupeRule(row.id)">删除</el-button>
            </div>
          </template>
        </el-table-column>
      </el-table>
      <div class="mobile-card-list">
        <div v-for="row in dedupeRules" :key="row.id" class="m-card-item">
          <div class="m-card-head">
            <div class="m-card-title">{{ row.name }}</div>
            <el-switch :model-value="!!row.enabled" size="small" @change="(v) => toggleDedupeRule(row, v)" />
          </div>
          <div class="m-card-meta">
            <el-tag size="small" effect="plain" :type="row.include_subdirs ? 'primary' : 'info'">
              {{ row.include_subdirs ? '含子目录' : '仅当前层' }}
            </el-tag>
            <span>忽略小于：{{ row.min_size_mb ? `${row.min_size_mb} MB` : '不过滤' }}</span>
          </div>
          <div class="m-card-sub">目录：{{ row.source_dir }}</div>
          <div class="m-card-actions">
            <el-button text type="primary" size="small" :disabled="!row.enabled || !dedupeEnabled || !status.running || isBusy || dedupePreviewing" @click="previewDedupeRule(row)">扫描预览</el-button>
            <el-button text type="primary" size="small" @click="ruleDialogRef?.open(row)">编辑</el-button>
            <el-button text type="danger" size="small" @click="delDedupeRule(row.id)">删除</el-button>
          </div>
        </div>
      </div>
    </div>
    <div v-else class="empty-rules-box">
      <span>当前暂无清理规则。请点击右上角「+ 添加清理规则」配置需要扫描重复文件的目录。</span>
    </div>
    </div>
  </div>

  <!-- 节点 2：执行控制 -->
  <div class="pipe-node">
    <div class="pipe-box">
      <div class="pipe-head">
        <div class="pipe-title"><SoftIcon name="play" tone="blue" size="sm" />执行控制</div>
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
                扫描并预览重复文件
              </el-button>
            </span>
          </el-tooltip>
        </div>
      </div>

      <div v-if="!dedupeEnabled" class="tip-box is-warn mt12" style="display: flex; align-items: center; justify-content: space-between; gap: 10px; flex-wrap: wrap">
        <span>「重复清理」功能总开关已关闭，扫描预览与移入回收站均已停用（既有清理规则已保留）。</span>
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
    <div class="pipe-box pipe-ledger">
      <div class="pipe-head has-body">
        <div class="pipe-title"><SoftIcon name="clock" tone="green" size="sm" />最近一轮清理战报</div>
        <div class="step-ops">
          <el-button size="small" plain :loading="reportLoading" @click="loadDedupeRecords">刷新</el-button>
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

        <el-table v-if="latestReport.items && latestReport.items.length" :data="latestReport.items" size="small" stripe max-height="420" class="pc-only-table">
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
        <div v-if="latestReport.items && latestReport.items.length" class="mobile-card-list">
          <div v-for="(row, idx) in latestReport.items" :key="row.file_path || idx" class="m-card-item">
            <div class="m-card-head">
              <div class="m-card-title">{{ row.file_name }}</div>
              <el-tag size="small" :type="row.status === 'deleted' ? 'success' : 'danger'">
                {{ row.status === 'deleted' ? '已入回收站' : '失败' }}
              </el-tag>
            </div>
            <div class="m-card-meta"><span>{{ fmtSizeMb(row.size) || '0 MB' }}</span></div>
            <div class="m-card-sub">原路径：{{ row.file_path }}</div>
            <div v-if="row.note || row.error" :class="row.error ? 'm-card-err' : 'm-card-sub'">{{ row.note || row.error }}</div>
          </div>
        </div>
        <div v-if="(latestReport.total || 0) > (latestReport.items?.length || 0)" class="tip-block mt8">
          … 其余 {{ latestReport.total - latestReport.items.length }} 项未展开，完整清理明细与按批次/文件名检索请前往「记录查询 → 清理记录」。
        </div>
      </template>
      <div v-else class="empty-box">暂无清理战报。完成一次重复清理后，此处将展示最近一轮清理结果与释放空间统计。</div>
    </div>
  </div>
  </div>

  <DedupeRuleDialog ref="ruleDialogRef" @saved="loadDedupeRules" />
  <DedupePreviewDialog
    ref="previewDialogRef"
    :status="status"
    :dedupe-enabled="dedupeEnabled"
    :is-busy="isBusy"
    :previewing="dedupePreviewing"
    :running="dedupeRunning"
    :fmt-size-mb="fmtSizeMb"
    @rescan="rescanDedupe"
    @confirm="confirmDedupe"
  />
  </div>
</template>

<script setup>
import { computed, inject, onUnmounted, ref } from 'vue'
import { api, errMsg, fmtTime, toast } from '../../api'
import { runPreviewJob } from '../../composables/previewJob'
import { alertWarning, confirmAction } from '../../composables/confirmDialog'
import DedupeRuleDialog from './DedupeRuleDialog.vue'
import DedupePreviewDialog from './DedupePreviewDialog.vue'

const {
  status,
  isBusy,
  phaseLabel,
  activeProgressLabel,
  progressPercent,
  stopping,
  stopMedia,
  loadStatus,
  fmtSizeMb,
  switchTab,
} = inject('mediaCtx')

const ruleDialogRef = ref(null)
const previewDialogRef = ref(null)

const dedupeRules = ref([])
const activeDedupeRules = computed(() => dedupeRules.value.filter(r => !!r.enabled))
const previewAbort = new AbortController()
onUnmounted(() => previewAbort.abort())

const dedupePreviewing = ref(false)
const dedupeRunning = ref(false)
const reportLoading = ref(false)
const latestReport = ref({ empty: true })
const recordsLoaded = ref(false)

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

let reportLoadSeq = 0
async function loadDedupeRecords() {
  const seq = ++reportLoadSeq
  reportLoading.value = true
  try {
    const { data } = await api.get('/api/media/dedupe/latest-report')
    if (seq !== reportLoadSeq) return
    latestReport.value = data || { empty: true }
    recordsLoaded.value = true
  } catch (e) {
    if (seq === reportLoadSeq) toast.error(errMsg(e))
  } finally {
    if (seq === reportLoadSeq) reportLoading.value = false
  }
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
      { text: '正在扫描重复文件，请勿进行其他操作……（按 Esc 可取消扫描）', signal: previewAbort.signal })
    if (!data.ok) {
      toast.error(data.msg || '预览失败')
      return
    }
    if (data.truncated) toast.warning(data.msg || '本轮扫描达到预算上限，已返回部分结果')
    const blocked = data.stats?.blocked_rules || []
    if (blocked.length) {
      if (!(data.groups || []).length) {
        await alertWarning({
          title: '源目录设置不合法',
          message: blocked.map((b) => `${b.source_dir || ''}: ${b.msg || '源目录不合法'}`).join('\n'),
        })
        return
      }
      toast.warning(`有 ${blocked.length} 条清理规则源目录不合规已跳过，其余规则已正常预览`)
    }
    previewDialogRef.value?.openWithData(data, ruleIds)
  } catch (e) {
    if (e?.silent) return
    if (e?.cancelled) toast.info('已取消扫描')
    else toast.error(errMsg(e))
  } finally {
    dedupePreviewing.value = false
  }
}

async function rescanDedupe() {
  const ruleIds = previewDialogRef.value?.getRuleIds?.() || []
  previewDialogRef.value?.close()
  await openDedupePreview(ruleIds.length ? ruleIds : null)
}

async function confirmDedupe({ ruleIds, deleteItems }) {
  dedupeRunning.value = true
  try {
    const { data } = await api.post('/api/media/dedupe/run', {
      rule_ids: ruleIds,
      delete_items: deleteItems,
    })
    previewDialogRef.value?.close()
    toast.success(data.msg || `已发起重复清理（批次 ${data.batch_id}）`)
    await Promise.all([loadStatus(), loadDedupeRecords()])
  } catch (e) { toast.error(errMsg(e)) }
  finally { dedupeRunning.value = false }
}

defineExpose({
  loadDedupeRules,
  loadDedupeRecords,
  hasLoadedRecords: () => recordsLoaded.value,
})
</script>
