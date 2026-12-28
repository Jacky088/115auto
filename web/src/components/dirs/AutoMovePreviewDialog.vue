<template>
<!-- 整理预览弹窗（两段式执行第一步）：确认后才真正排队执行 -->
<el-dialog
  v-model="previewVisible"
  title="整理预览 — 将移动以下文件"
  :width="'min(860px, calc(100vw - 48px))'"
  align-center
  destroy-on-close
  :close-on-click-modal="!previewConfirming"
  :close-on-press-escape="!previewConfirming"
  :show-close="!previewConfirming"
  @closed="stopPreviewCountdown"
>
  <div v-if="previewFromCache" class="tip-box is-warn mb12">
    当前展示暂存的预览缓存（{{ previewCountdown > 0 ? `${Math.floor(previewCountdown / 60)}分${previewCountdown % 60}秒后过期` : '即将过期' }}），确认后将重新扫描执行；规则或目录变更后建议点「重新扫描」。
  </div>
  <div v-else class="tip-box mb12">
    预览快照，确认后仅移动你勾选的文件（执行时会重新校验目标库防重）。
  </div>
  <div v-if="previewData?.risk_aborted" class="tip-box is-warn mb12">
    预览过程触发 115 风控信号，已中止剩余规则的预览，以下仅为部分结果。
  </div>
  <div v-if="!previewRows.length" class="tip-box mb12" :class="{ 'is-success': !previewSkipTotal }">
    <template v-if="previewSkipTotal > 0">本次无需移动（共跳过 {{ previewSkipTotal }} 项，详见下方明细）。</template>
    <template v-else>本次没有需要移动的文件。</template>
  </div>
  <div v-if="previewCountdown > 0 && !previewFromCache" class="stat-line" style="margin-bottom: 8px">
    ⏱ 预览结果缓存剩余 {{ Math.floor(previewCountdown / 60) }} 分 {{ previewCountdown % 60 }} 秒
  </div>
  <div v-if="previewGroups.length" style="display: flex; gap: 10px; flex-wrap: wrap; align-items: center; margin-bottom: 8px">
    <span style="font-size: var(--fs-caption); color: var(--saas-text-sub)">按规则整组：</span>
    <el-checkbox
      v-for="g in previewGroups"
      :key="g.key"
      :model-value="g.allSelected"
      @change="(v) => togglePreviewGroup(g, v)"
    >{{ g.label }}（{{ g.keys.length }}）</el-checkbox>
  </div>
  <div v-if="previewRows.length" style="display: flex; gap: 10px; flex-wrap: wrap; align-items: center; margin-bottom: 8px">
    <el-input
      v-model="previewSearch"
      placeholder="搜索文件名 / 路径 / 命中词"
      clearable
      size="small"
      style="width: 240px"
    />
    <span style="font-size: var(--fs-caption); color: var(--saas-text-sub)">
      {{ previewSearch.trim() ? `匹配 ${previewFilteredRows.length} / 共 ${previewRows.length} 条` : `共 ${previewRows.length} 条` }} · 已勾选 {{ previewSelectedCount }} 条
    </span>
  </div>
  <el-table :data="previewPagedRows" row-key="_rowKey" size="small" max-height="46vh" class="pc-only-table">
    <template #empty><el-empty :image-size="60" :description="previewSearch.trim() ? '无匹配文件' : '暂无待移动文件'" /></template>
    <el-table-column width="50" align="center">
      <template #header>
        <el-checkbox
          :model-value="previewAllSelected"
          :indeterminate="previewPartSelected"
          @change="togglePreviewAll"
        />
      </template>
      <template #default="{ row }">
        <el-checkbox v-model="previewSelected[row._rowKey]" />
      </template>
    </el-table-column>
    <el-table-column type="index" :index="(i) => (previewPage - 1) * previewPageSize + i + 1" label="#" width="55" />
    <el-table-column prop="name" label="文件名" min-width="220" show-overflow-tooltip />
    <el-table-column prop="from_path" label="源位置" width="150" show-overflow-tooltip />
    <el-table-column prop="dest_path" label="目标位置" min-width="220" show-overflow-tooltip />
    <el-table-column prop="size" label="大小" width="90">
      <template #default="{ row }">{{ row.size ? fmtSize(row.size) : '-' }}</template>
    </el-table-column>
    <el-table-column prop="matched" label="命中词" width="120" show-overflow-tooltip />
    <el-table-column prop="rule_label" label="规则" width="170" show-overflow-tooltip />
  </el-table>
  <div class="mobile-card-list" style="max-height: 46vh; overflow-y: auto">
    <el-empty v-if="!previewPagedRows.length" :image-size="56" :description="previewSearch.trim() ? '无匹配文件' : '暂无待移动文件'" />
    <div v-for="row in previewPagedRows" :key="row._rowKey" class="m-card-item">
      <div class="m-card-head">
        <div style="display: flex; align-items: flex-start; gap: 8px; flex: 1; min-width: 0">
          <el-checkbox v-model="previewSelected[row._rowKey]" />
          <div class="m-card-title">{{ row.name }}</div>
        </div>
        <span class="m-card-meta" style="flex: none">{{ row.size ? fmtSize(row.size) : '-' }}</span>
      </div>
      <div class="m-card-sub">源：{{ row.from_path }}</div>
      <div class="m-card-sub">目标：{{ row.dest_path }}</div>
      <div class="m-card-meta">
        <span v-if="row.matched">命中：{{ row.matched }}</span>
        <span v-if="row.rule_label">规则：{{ row.rule_label }}</span>
      </div>
    </div>
  </div>
  <el-pagination
    v-if="previewPageCount > 1"
    style="margin-top: 10px; justify-content: flex-end"
    layout="total, prev, pager, next"
    :total="previewFilteredRows.length"
    :page-size="previewPageSize"
    v-model:current-page="previewPage"
  />
  <div v-if="previewSkipRules.length" class="amp-skip-list">
    <div v-for="r in previewSkipRules" :key="r.rule_id" class="tip-box amp-skip-card">
      <div class="amp-skip-head">
        <span class="amp-skip-target">跳过明细（{{ r.target_dir }}）</span>
        <span v-if="r.error" class="amp-skip-err">{{ r.error }}</span>
      </div>
      <div v-if="r.skip_category > 0" class="amp-skip-row">
        <span class="amp-skip-label">转存分类不符</span>
        <span class="amp-skip-num">共 {{ r.skip_category }} 项</span>
        <div class="amp-skip-tags">
          <span v-if="r.skip_category_unknown" class="amp-chip is-warn">未知分类 {{ r.skip_category_unknown }}</span>
          <span v-if="r.skip_category_other" class="amp-chip">其他分类 {{ r.skip_category_other }}</span>
          <span v-if="r.skip_category_claimed" class="amp-chip is-info">被同源规则认领 {{ r.skip_category_claimed }}</span>
        </div>
        <div v-if="r.skip_category_samples?.length" class="amp-skip-sample" :title="r.skip_category_samples.slice(0, 2).join('、')">
          示例：{{ r.skip_category_samples.slice(0, 2).join('、') }}
        </div>
      </div>
      <div v-if="r.skip_ep > 0" class="amp-skip-row">
        <span class="amp-skip-label">按季集查重跳过</span>
        <span class="amp-skip-num">{{ r.skip_ep }} 项</span>
        <div v-if="r.skip_ep_samples?.length" class="amp-skip-sample" :title="r.skip_ep_samples.slice(0, 2).join('、')">
          示例：{{ r.skip_ep_samples.slice(0, 2).join('、') }}
        </div>
      </div>
      <div v-if="r.skip_movie > 0" class="amp-skip-row">
        <span class="amp-skip-label">电影库跳过剧集</span>
        <span class="amp-skip-num">{{ r.skip_movie }} 项</span>
      </div>
      <div v-if="r.skip_ambiguous > 0" class="amp-skip-row">
        <span class="amp-skip-label is-warn">多库同名歧义</span>
        <span class="amp-skip-num">{{ r.skip_ambiguous }} 项（留源目录待手动处理）</span>
        <div v-if="r.skip_ambiguous_samples?.length" class="amp-skip-sample" :title="r.skip_ambiguous_samples.slice(0, 2).join('、')">
          示例：{{ r.skip_ambiguous_samples.slice(0, 2).join('、') }}
        </div>
      </div>
      <div v-if="r.skip_junk > 0" class="amp-skip-row">
        <span class="amp-skip-label">云下载垃圾过滤</span>
        <span class="amp-skip-num">{{ r.skip_junk }} 项（广告域名/微小体积）</span>
      </div>
      <div v-if="r.skip_dedup > 0" class="amp-skip-row">
        <span class="amp-skip-label">同名或 SHA1 查重</span>
        <span class="amp-skip-num">{{ r.skip_dedup }} 项</span>
      </div>
    </div>
    <div v-if="previewUnknownTotal > 0" class="tip-box is-warn amp-warn-bar">
      <div class="amp-warn-text">
        有 <strong>{{ previewUnknownTotal }}</strong> 项为未知分类（多为历史漏记落盘条目），补全后重新扫描即可匹配。
      </div>
      <el-button text type="primary" size="small" class="amp-warn-btn" @click="goTransfers">
        去记录查询 →
      </el-button>
    </div>
  </div>
  <template #footer>
    <el-button :disabled="previewConfirming" @click="previewVisible = false">关闭</el-button>
    <el-button :disabled="previewConfirming || runningMove" @click="rescanPreview">重新扫描</el-button>
    <el-button
      v-if="previewRows.length"
      type="primary"
      :loading="previewConfirming"
      :disabled="!previewSelectedCount"
      @click="confirmRunAfterPreview"
    >
      确认执行（已选 {{ previewSelectedCount }} / {{ previewRows.length }} 个文件）
    </el-button>
  </template>
</el-dialog>
</template>

<script setup>
import { computed, onUnmounted, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import { ElMessage } from 'element-plus'
import { api, errMsg, fmtSize } from '../../api'
import { alertWarning } from '../../composables/confirmDialog'
import { runPreviewJob } from '../../composables/previewJob'

const emit = defineEmits(['started'])
const router = useRouter()

const previewSkipRules = computed(() => (previewData.value?.rules || []).filter((r) => (
  r.skip_ep > 0 || r.skip_movie > 0 || r.skip_ambiguous > 0
  || r.skip_junk > 0 || r.skip_dedup > 0 || r.skip_category > 0 || r.error
)))
const previewSkipTotal = computed(() => previewSkipRules.value.reduce((acc, r) => (
  acc + Number(r.skip_ep || 0) + Number(r.skip_movie || 0) + Number(r.skip_ambiguous || 0)
  + Number(r.skip_junk || 0) + Number(r.skip_dedup || 0) + Number(r.skip_category || 0)
), 0))
const previewUnknownTotal = computed(() => previewSkipRules.value.reduce(
  (acc, r) => acc + Number(r.skip_category_unknown || 0), 0,
))
const goTransfers = () => {
  previewVisible.value = false
  router.push('/transfers')
}

const runningMove = ref(false)
const previewVisible = ref(false)
const previewData = ref(null)
const previewConfirming = ref(false)
const lastRuleIds = ref(null)

const PREVIEW_CACHE_TTL = 10 * 60 * 1000
const previewCache = ref(null)      // { ts, data }
const previewFromCache = ref(false)
const previewCountdown = ref(0)     // 缓存剩余寿命（秒）
let previewTimer = null
let previewAbort = null

const invalidateCache = () => {
  previewCache.value = null
  previewCountdown.value = 0
}

const makeRowKey = (ruleId, itemId) => `${ruleId ?? 'r'}:${itemId}`

const openPreviewDialog = (data, fromCache, useCacheCountdown = true) => {
  previewData.value = data
  previewFromCache.value = !!fromCache
  const sel = {}
  for (const r of (data?.rules || [])) {
    for (const it of (r.planned || [])) sel[makeRowKey(r.rule_id, it.id)] = true
  }
  previewSelected.value = sel
  previewSearch.value = ''
  previewPage.value = 1
  previewVisible.value = true
  if (useCacheCountdown && previewCache.value) {
    startPreviewCountdown()
  } else {
    stopPreviewCountdown()
    previewCountdown.value = 0
  }
}

const startPreviewCountdown = () => {
  stopPreviewCountdown()
  const tick = () => {
    if (!previewCache.value) {
      stopPreviewCountdown()
      if (!previewConfirming.value) previewCountdown.value = 0
      return
    }
    const remainMs = previewCache.value.ts + PREVIEW_CACHE_TTL - Date.now()
    previewCountdown.value = Math.max(0, Math.ceil(remainMs / 1000))
    if (remainMs <= 0) {
      stopPreviewCountdown()
      previewCache.value = null
      if (!previewConfirming.value && previewVisible.value) {
        ElMessage.info('预览缓存已过期，如需执行请点击「重新扫描」')
      }
    }
  }
  tick()
  previewTimer = setInterval(tick, 1000)
}

const stopPreviewCountdown = () => {
  if (previewTimer) { clearInterval(previewTimer); previewTimer = null }
}

const runPreview = async (ruleIds = null, force = false) => {
  if (runningMove.value) return
  const hasFilter = Array.isArray(ruleIds) && ruleIds.length > 0
  lastRuleIds.value = hasFilter ? [...ruleIds] : null
  if (!force && !hasFilter && previewCache.value && Date.now() - previewCache.value.ts < PREVIEW_CACHE_TTL) {
    openPreviewDialog(previewCache.value.data, true)
    return
  }
  if (previewAbort) previewAbort.abort()
  const ac = new AbortController()
  previewAbort = ac
  runningMove.value = true
  let pv
  try {
    pv = await runPreviewJob(
      '/api/auto-move/preview',
      hasFilter ? { rule_ids: ruleIds } : {},
      { text: '正在扫描待整理文件，请勿进行其他操作……（按 Esc 可取消扫描）', signal: ac.signal },
    )
  } catch (e) {
    if (e?.aborted || e?.silent) return
    if (e?.cancelled) ElMessage.info('已取消扫描')
    else ElMessage.error(errMsg(e))
    return
  } finally {
    if (previewAbort === ac) previewAbort = null
    runningMove.value = false
  }
  if (ac.signal.aborted) return
  if (!pv || !pv.ok) {
    ElMessage.warning((pv && pv.msg) || '预览失败')
    return
  }
  if (pv.truncated) ElMessage.warning(pv.msg || '本轮扫描达到预算上限，已返回部分结果')
  if (!hasFilter) previewCache.value = { ts: Date.now(), data: pv }
  openPreviewDialog(pv, false, !hasFilter)
}

const rescanPreview = async () => {
  if (previewConfirming.value || runningMove.value) return
  if (!lastRuleIds.value?.length) invalidateCache()
  stopPreviewCountdown()
  previewVisible.value = false
  await runPreview(lastRuleIds.value, true)
}

const previewRows = computed(() => {
  const rows = []
  for (const r of (previewData.value?.rules || [])) {
    const label = `${r.source_dir} ${r.target_dir}${r.rule_category ? `（仅${r.rule_category}）` : ''}`
    for (const it of (r.planned || [])) {
      rows.push({
        _rowKey: makeRowKey(r.rule_id, it.id),
        rule_id: r.rule_id,
        rule_label: label,
        ...it,
      })
    }
  }
  return rows
})

const previewSearch = ref('')
const previewPage = ref(1)
const previewPageSize = 50
watch(previewSearch, () => { previewPage.value = 1 })
const previewFilteredRows = computed(() => {
  const kw = previewSearch.value.trim().toLowerCase()
  if (!kw) return previewRows.value
  return previewRows.value.filter((r) =>
    [r.name, r.from_path, r.dest_path, r.matched, r.rule_label]
      .some((s) => String(s || '').toLowerCase().includes(kw)))
})
const previewPageCount = computed(() =>
  Math.max(1, Math.ceil(previewFilteredRows.value.length / previewPageSize)))
const previewPagedRows = computed(() =>
  previewFilteredRows.value.slice(
    (previewPage.value - 1) * previewPageSize,
    previewPage.value * previewPageSize,
  ))

const previewSelected = ref({})
const previewGroups = computed(() => {
  const map = new Map()
  for (const r of previewRows.value) {
    const gk = String(r.rule_id ?? r.rule_label)
    if (!map.has(gk)) map.set(gk, { key: gk, label: r.rule_label, keys: [] })
    map.get(gk).keys.push(r._rowKey)
  }
  return [...map.values()].map((g) => ({
    ...g,
    allSelected: g.keys.length > 0 && g.keys.every((k) => !!previewSelected.value[k]),
  }))
})
const previewSelectedIds = computed(() => {
  const seen = new Set()
  const out = []
  for (const r of previewRows.value) {
    if (!previewSelected.value[r._rowKey]) continue
    if (seen.has(r.id)) continue
    seen.add(r.id)
    out.push(r.id)
  }
  return out
})
const previewSelectedCount = computed(() => previewRows.value.filter((r) => !!previewSelected.value[r._rowKey]).length)
const previewAllSelected = computed(() =>
  previewRows.value.length > 0 && previewSelectedCount.value === previewRows.value.length)
const previewPartSelected = computed(() =>
  previewSelectedCount.value > 0 && previewSelectedCount.value < previewRows.value.length)
const togglePreviewAll = (val) => {
  const next = {}
  for (const r of previewRows.value) next[r._rowKey] = !!val
  previewSelected.value = next
}
const togglePreviewGroup = (group, val) => {
  const next = { ...previewSelected.value }
  for (const k of group.keys) next[k] = !!val
  previewSelected.value = next
}

const confirmRunAfterPreview = async () => {
  if (previewConfirming.value) return
  if (!previewSelectedIds.value.length) {
    alertWarning({ title: '未选择文件', message: '请至少勾选一个需要执行分流整理的文件' })
    return
  }
  previewConfirming.value = true
  try {
    const runBody = { include_ids: previewSelectedIds.value }
    if (lastRuleIds.value?.length) runBody.rule_ids = lastRuleIds.value
    const { data } = await api.post('/api/auto-move/run', runBody)
    if (data.ok) {
      previewVisible.value = false
      invalidateCache()
      stopPreviewCountdown()
      ElMessage.info(data.msg || '已发起排队整理，正在等待转存/云下载队列终点...')
      emit('started', {
        gate_state: data.gate_state || 'draining',
        drain_status: data.drain_status || null,
      })
    } else {
      ElMessage.warning(data.msg || '执行未完成')
    }
  } catch (e) {
    ElMessage.error(errMsg(e))
  } finally {
    previewConfirming.value = false
  }
}

onUnmounted(() => {
  stopPreviewCountdown()
  if (previewAbort) {
    previewAbort.abort()
    previewAbort = null
  }
})

defineExpose({
  runPreview,
  invalidateCache,
  runningMove,
})
</script>
