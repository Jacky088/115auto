<template>
  <el-dialog
    v-model="preview.visible"
    class="media-dialog"
    title="重复文件预览 — 确认后移入 115 回收站"
    width="min(980px, calc(100vw - 36px))"
    align-center
  >
    <el-alert
      v-if="!preview.groups.length"
      type="success"
      :closable="false"
      show-icon
      class="mb12"
      :title="`未发现 SHA1 完全相同的重复文件（已扫描 ${preview.stats.scanned || 0} 个文件）`"
    />
    <div class="mb12" style="display: flex; flex-wrap: wrap; gap: 8px; align-items: center">
      <el-tag type="warning" effect="dark" size="small">重复组 {{ preview.stats.duplicate_groups || 0 }} 个</el-tag>
      <el-tag type="danger" size="small">将释放 {{ fmtSizeMb(selectedFreeableBytes) || '0 MB' }}</el-tag>
      <el-tag size="small">已勾选删除 {{ deleteCount }} 个</el-tag>
      <el-tag type="info" size="small">已扫描 {{ preview.stats.scanned || 0 }} 个文件</el-tag>
      <span class="step-meta">
        SHA1 为空跳过 {{ preview.stats.no_sha1 || 0 }} · 小于阈值跳过 {{ preview.stats.small_skipped || 0 }}
      </span>
    </div>

    <div class="mb12" style="display: flex; gap: 8px; flex-wrap: wrap; align-items: center">
      <el-input v-model="search" placeholder="搜索文件名 / 路径" clearable style="width: 260px" @input="groupPage = 1" />
      <span class="step-meta">{{ filteredGroups.length }} 组 · 当前页显示 {{ pagedGroups.length }} 组</span>
    </div>

    <div v-if="pagedGroups.length" class="dedupe-group-list">
      <div v-for="g in pagedGroups" :key="g.sha1" class="dedupe-group">
        <div class="dg-head">
          <el-tag size="small" effect="plain">SHA1 {{ g.sha1.slice(0, 12) }}</el-tag>
          <span>每个 {{ fmtSizeMb(g.size) }}</span>
          <span>本组可释放 {{ fmtSizeMb(g.freeable) }}</span>
          <span>{{ g.items.length }} 个副本</span>
          <span style="flex: 1"></span>
          <el-checkbox v-model="skipMap[g.sha1]" size="small">跳过本组</el-checkbox>
        </div>
        <div class="dg-items">
          <div v-for="it in g.items" :key="it.file_id" class="dg-item">
            <el-radio
              v-model="keepMap[g.sha1]"
              :value="it.file_id"
              :disabled="skipMap[g.sha1]"
              @change="(v) => onKeepChange(g, v)"
            >保留</el-radio>
            <div class="dg-info">
              <span class="dg-name">{{ it.file_name }}</span>
              <span class="dg-path">{{ it.file_path }}</span>
            </div>
            <el-checkbox
              v-model="delMap[it.file_id]"
              size="small"
              :disabled="skipMap[g.sha1] || keepMap[g.sha1] === it.file_id"
            >移入回收站</el-checkbox>
          </div>
        </div>
        <div class="dg-tip">
          {{ skipMap[g.sha1]
            ? '本组已跳过：不会执行任何删除'
            : `保留所选 1 个文件，本次删除 ${groupDeleteCount(g)} 个（移入回收站）` }}
        </div>
      </div>
    </div>
    <el-empty
      v-else
      :image-size="70"
      :description="preview.groups.length ? '当前搜索条件下无匹配重复组' : '没有扫描到 SHA1 完全相同的重复文件'"
    />

    <el-pagination
      v-if="groupPageCount > 1"
      style="margin-top: 12px; justify-content: flex-end"
      layout="total, prev, pager, next"
      :total="filteredGroups.length"
      :page-size="groupPageSize"
      v-model:current-page="groupPage"
    />

    <template #footer>
      <el-button :loading="previewing" :disabled="running" @click="$emit('rescan')">重新扫描</el-button>
      <el-button :disabled="running" @click="preview.visible = false">取消</el-button>
      <el-button
        type="danger"
        :loading="running"
        :disabled="!deleteCount"
        @click="onConfirm"
      >
        🗑 确认执行（移入回收站 {{ deleteCount }} 个文件）
      </el-button>
    </template>
  </el-dialog>
</template>

<script setup>
import { computed, reactive, ref, watch } from 'vue'
import { alertWarning } from '../../composables/confirmDialog'

const props = defineProps({
  status: { type: Object, required: true },
  dedupeEnabled: Boolean,
  isBusy: Boolean,
  previewing: Boolean,
  running: Boolean,
  fmtSizeMb: { type: Function, required: true },
})
const emit = defineEmits(['rescan', 'confirm'])

const groupPageSize = 20
const preview = reactive({ visible: false, ruleIds: [], groups: [], stats: {} })
const keepMap = ref({})
const delMap = ref({})
const skipMap = ref({})
const search = ref('')
const groupPage = ref(1)

const filteredGroups = computed(() => {
  const kw = search.value.trim().toLowerCase()
  const groups = preview.groups || []
  if (!kw) return groups
  return groups.filter(g => (g.items || []).some(it =>
    `${it.file_name || ''} ${it.file_path || ''}`.toLowerCase().includes(kw)))
})
const groupPageCount = computed(() =>
  Math.max(1, Math.ceil(filteredGroups.value.length / groupPageSize)))
watch(() => filteredGroups.value.length, (len) => {
  const maxPage = Math.max(1, Math.ceil(len / groupPageSize))
  if (groupPage.value > maxPage) groupPage.value = maxPage
})
const pagedGroups = computed(() =>
  filteredGroups.value.slice((groupPage.value - 1) * groupPageSize, groupPage.value * groupPageSize))

const groupDeleteCount = (g) => {
  if (skipMap.value[g.sha1]) return 0
  const keep = keepMap.value[g.sha1] || g.keep_id
  return (g.items || []).filter(it => it.file_id !== keep && delMap.value[it.file_id] !== false).length
}

const deleteItems = computed(() => {
  const out = []
  for (const g of preview.groups || []) {
    if (skipMap.value[g.sha1]) continue
    const keep = keepMap.value[g.sha1] || g.keep_id
    for (const it of g.items || []) {
      if (it.file_id !== keep && delMap.value[it.file_id] !== false) {
        out.push({ file_id: it.file_id, sha1: g.sha1, size: it.size })
      }
    }
  }
  return out
})
const deleteCount = computed(() => deleteItems.value.length)
const selectedFreeableBytes = computed(() => deleteItems.value.reduce((s, it) => s + Number(it.size || 0), 0))

function onKeepChange(g, keepId) {
  const next = { ...delMap.value }
  for (const it of g.items || []) next[it.file_id] = it.file_id !== keepId
  delMap.value = next
}

function openWithData(data, ruleIds) {
  const keep = {}
  const del = {}
  const skip = {}
  for (const g of data.groups || []) {
    keep[g.sha1] = g.keep_id
    skip[g.sha1] = false
    for (const it of g.items || []) del[it.file_id] = it.file_id !== g.keep_id
  }
  keepMap.value = keep
  delMap.value = del
  skipMap.value = skip
  preview.visible = true
  preview.ruleIds = [...ruleIds]
  preview.groups = data.groups || []
  preview.stats = data.stats || {}
  search.value = ''
  groupPage.value = 1
}

function close() {
  preview.visible = false
}

async function onConfirm() {
  if (!props.status.running || !props.dedupeEnabled || props.isBusy) {
    await alertWarning({
      title: '当前无法执行重复清理',
      message: !props.status.running
        ? '顶栏系统处于停止状态，请先启动系统。'
        : (!props.dedupeEnabled ? '「重复清理」总开关已关闭，请先在「策略与设置」中开启。' : '已有互斥任务正在执行，请等待结束后再试。'),
    })
    return
  }
  if (!deleteCount.value) {
    await alertWarning({ title: '无可删除项', message: '每个重复组至少保留一个文件，当前没有可删除项。' })
    return
  }
  emit('confirm', {
    ruleIds: [...preview.ruleIds],
    deleteItems: deleteItems.value,
  })
}

defineExpose({ openWithData, close, getRuleIds: () => [...preview.ruleIds] })
</script>
