<template>
  <el-dialog :model-value="visible" class="media-dialog" title="目录整理预览 — 确认后执行" :width="'min(860px, calc(100vw - 48px))'" align-center
             @update:model-value="(v) => emit('update:visible', v)">
    <el-alert
      v-if="!orgPendingItems.length"
      type="success"
      :closable="false"
      show-icon
      class="mb12"
      :title="`当前没有需要整理的文件（已符合规范 ${total || 0} 条）`"
    />
    <div class="mb12" style="display: flex; flex-wrap: wrap; gap: 8px; align-items: center">
      <el-tag type="warning" effect="dark" size="small">待整理 {{ pending }} 条</el-tag>
      <el-tag type="success" size="small">已符合规范 {{ total - pending }} 条</el-tag>
      <el-tag size="small">涉及 {{ orgGroups.length }} 个目标目录</el-tag>
      <span style="font-size: var(--fs-caption); color: var(--saas-text-sub)">
        {{ fromCache ? '暂存的预览缓存，确认后重新扫描执行' : '预览快照，确认后重新扫描执行' }}
      </span>
    </div>
    <div v-if="scanStats" class="tip-box skip-stats mb12">
      已过滤：非视频 {{ scanStats.non_video || 0 }} ·
      类型互斥 {{ scanStats.media_type_skip || 0 }} ·
      花絮广告 {{ scanStats.extra_skip || 0 }} ·
      已被其他规则处理 {{ scanStats.dedup_seen || 0 }}
    </div>
    <div v-if="countdown > 0" class="stat-line">
      ⏱ {{ Math.floor(countdown / 60) }} 分 {{ countdown % 60 }} 秒后自动暂存
    </div>

    <el-collapse v-if="orgGroups.length" v-model="orgCollapseNames" class="mb12">
      <el-collapse-item :title="`分组摘要（${orgGroups.length} 个目标目录）`" name="groups">
        <div v-for="g in orgGroups" :key="g.path"
             class="org-group-row"
             role="button"
             tabindex="0"
             @click="orgGroupFilter = orgGroupFilter === g.path ? '' : g.path; orgPage = 1"
             @keydown.enter.prevent="orgGroupFilter = orgGroupFilter === g.path ? '' : g.path; orgPage = 1"
             @keydown.space.prevent="orgGroupFilter = orgGroupFilter === g.path ? '' : g.path; orgPage = 1">
          <span style="overflow: hidden; text-overflow: ellipsis; white-space: nowrap"
                :style="orgGroupFilter === g.path ? 'color: var(--el-color-primary); font-weight: 600' : ''">
            {{ g.path }}
          </span>
          <span style="flex-shrink: 0; color: var(--saas-text-sub); display: flex; align-items: center; gap: 8px">
            <el-checkbox
              :model-value="orgGroupAllSelected(g.path)"
              size="small"
              @click.stop
              @change="(v) => toggleOrgGroup(g.path, v)"
            >整组执行</el-checkbox>
            {{ g.count }} 条
          </span>
        </div>
      </el-collapse-item>
    </el-collapse>

    <div class="mb12" style="display: flex; gap: 8px; flex-wrap: wrap; align-items: center">
      <el-input v-model="orgSearch" placeholder="搜索文件名 / 剧名 / 路径" clearable style="width: 240px"
                @input="orgPage = 1" />
      <el-select v-model="orgGroupFilter" placeholder="按目标目录筛选" clearable filterable
                 style="width: 280px" @change="orgPage = 1">
        <el-option v-for="g in orgGroups" :key="g.path" :value="g.path"
                   :label="`${g.path}（${g.count}）`" />
      </el-select>
      <span style="font-size: var(--fs-caption); color: var(--saas-text-sub)">
        {{ orgFiltered.length }} 条{{ orgGroupFilter ? '（已筛选）' : '' }} · 已勾选 {{ orgSelectedCount }} / {{ orgPendingItems.length }} 条
      </span>
      <span style="font-size: var(--fs-caption); color: var(--saas-text-sub)">
        取消勾选即本次不执行；预览后新增文件不会处理
      </span>
    </div>

    <el-table :data="orgPagedRows" size="small" stripe max-height="44vh" class="pc-only-table">
      <template #empty><el-empty :image-size="60" description="无匹配条目" /></template>
      <el-table-column width="50" align="center">
        <template #header>
          <el-checkbox
            :model-value="orgAllSelected"
            :indeterminate="orgPartSelected"
            @change="toggleOrgAll"
          />
        </template>
        <template #default="{ row }">
          <el-checkbox v-model="orgSelected[row.file_id]" />
        </template>
      </el-table-column>
      <el-table-column type="index" :index="(i) => (orgPage - 1) * orgPageSize + i + 1" width="55" />
      <el-table-column prop="orig_name" label="文件名" min-width="230" show-overflow-tooltip />
      <el-table-column label="解析结果" width="210" show-overflow-tooltip>
        <template #default="{ row }">
          {{ orgParsedLabel(row) }}
          <el-tag v-if="row.is_bdmv" size="small" type="info" style="margin-left: 4px">原盘</el-tag>
        </template>
      </el-table-column>
      <el-table-column label="现位置 → 目标" min-width="300" show-overflow-tooltip>
        <template #default="{ row }">
          <span style="color: var(--saas-text-sub)">{{ row.orig_path }}</span>
          <span style="margin: 0 4px">→</span>
          <span>{{ row.target_path }}/{{ row.target_name }}</span>
        </template>
      </el-table-column>
      <el-table-column label="类型" width="70">
        <template #default="{ row }">
          <el-tag size="small" :type="row.media_type === 'tv' ? 'success' : 'primary'">
            {{ row.media_type === 'tv' ? '剧' : '影' }}
          </el-tag>
        </template>
      </el-table-column>
    </el-table>

    <div class="mobile-card-list" style="max-height: 44vh; overflow-y: auto">
      <el-empty v-if="!orgPagedRows.length" :image-size="56" description="无匹配条目" />
      <div v-for="row in orgPagedRows" :key="row.file_id" class="m-card-item">
        <div class="m-card-head">
          <div style="display: flex; align-items: flex-start; gap: 8px; flex: 1; min-width: 0">
            <el-checkbox v-model="orgSelected[row.file_id]" />
            <div class="m-card-title">{{ row.orig_name }}</div>
          </div>
          <el-tag size="small" :type="row.media_type === 'tv' ? 'success' : 'primary'">
            {{ row.media_type === 'tv' ? '剧' : '影' }}
          </el-tag>
        </div>
        <div class="m-card-meta">
          <span>{{ orgParsedLabel(row) }}</span>
          <el-tag v-if="row.is_bdmv" size="small" type="info">原盘</el-tag>
        </div>
        <div class="m-card-sub">原：{{ row.orig_path }}</div>
        <div class="m-card-sub">新：{{ row.target_path }}/{{ row.target_name }}</div>
      </div>
    </div>

    <el-pagination v-if="orgPageCount > 1"
                   style="margin-top: 12px; justify-content: flex-end"
                   layout="total, prev, pager, next" :total="orgFiltered.length"
                   :page-size="orgPageSize" v-model:current-page="orgPage" />

    <template #footer>
      <el-button :disabled="confirming" @click="emit('rescan')">重新扫描</el-button>
      <el-button :disabled="confirming" @click="emit('update:visible', false)">取消</el-button>
      <el-button type="primary" :loading="confirming" :disabled="!orgSelectedCount" @click="onConfirm">
        确认执行（已选 {{ orgSelectedCount }} / {{ pending }} 个文件）
      </el-button>
    </template>
  </el-dialog>
</template>

<script setup>
import { computed, ref, watch } from 'vue'
import { alertWarning } from '../../composables/confirmDialog'

const props = defineProps({
  visible: { type: Boolean, default: false },
  items: { type: Array, default: () => [] },
  pending: { type: Number, default: 0 },
  total: { type: Number, default: 0 },
  scanStats: { type: Object, default: null },
  fromCache: { type: Boolean, default: false },
  countdown: { type: Number, default: 0 },
  confirming: { type: Boolean, default: false },
})
const emit = defineEmits(['update:visible', 'rescan', 'confirm'])

const orgSearch = ref('')
const orgGroupFilter = ref('')
const orgPage = ref(1)
const orgPageSize = 50
const orgCollapseNames = ref([])
const orgSelected = ref({})

// 只列「待整理」条目；已符合规范的仅在统计头计数
const orgPendingItems = computed(() =>
  (props.items || []).filter((it) => !it.already_ok))

// 分组摘要：按目标目录（剧/季）聚合，错位归档在此层面一眼可见
const orgGroups = computed(() => {
  const map = new Map()
  for (const it of orgPendingItems.value) {
    const key = it.target_path || '(未知目标)'
    const g = map.get(key) || { path: key, count: 0 }
    g.count += 1
    map.set(key, g)
  }
  return Array.from(map.values()).sort((a, b) => b.count - a.count)
})

// 本地搜索 + 按目标目录筛选（纯前端过滤，零请求）
const orgFiltered = computed(() => {
  const kw = orgSearch.value.trim().toLowerCase()
  return orgPendingItems.value.filter((it) => {
    if (orgGroupFilter.value && (it.target_path || '(未知目标)') !== orgGroupFilter.value) return false
    if (!kw) return true
    return [it.orig_name, it.orig_path, it.target_name, it.target_path,
            it.parsed_title, it.year].some((s) => String(s || '').toLowerCase().includes(kw))
  })
})
const orgPageCount = computed(() => Math.max(1, Math.ceil(orgFiltered.value.length / orgPageSize)))
const orgPagedRows = computed(() =>
  orgFiltered.value.slice((orgPage.value - 1) * orgPageSize, orgPage.value * orgPageSize))

const orgSelectedIds = computed(() => orgPendingItems.value
  .filter((it) => !!orgSelected.value[it.file_id])
  .map((it) => it.file_id))
const orgSelectedCount = computed(() => orgSelectedIds.value.length)
const orgAllSelected = computed(() =>
  orgPendingItems.value.length > 0 && orgSelectedCount.value === orgPendingItems.value.length)
const orgPartSelected = computed(() =>
  orgSelectedCount.value > 0 && orgSelectedCount.value < orgPendingItems.value.length)
const orgGroupIds = (path) => orgPendingItems.value
  .filter((it) => (it.target_path || '(未知目标)') === path)
  .map((it) => it.file_id)
const orgGroupAllSelected = (path) => {
  const ids = orgGroupIds(path)
  return ids.length > 0 && ids.every((id) => !!orgSelected.value[id])
}
const toggleOrgAll = (val) => {
  const next = {}
  for (const it of orgPendingItems.value) next[it.file_id] = !!val
  orgSelected.value = next
}
const toggleOrgGroup = (path, val) => {
  const next = { ...orgSelected.value }
  for (const id of orgGroupIds(path)) next[id] = !!val
  orgSelected.value = next
}
const orgParsedLabel = (it) => {
  const parts = [it.parsed_title || it.orig_name]
  if (it.year) parts.push(`(${it.year})`)
  if (it.media_type === 'tv' && (it.season != null || it.episode != null)) {
    parts.push(` S${String(it.season ?? 1).padStart(2, '0')}E${String(it.episode ?? 0).padStart(2, '0')}`)
  }
  return parts.join('')
}

const resetState = () => {
  const sel = {}
  for (const it of (props.items || [])) {
    if (!it.already_ok && it.file_id) sel[it.file_id] = true
  }
  orgSelected.value = sel
  orgPage.value = 1
  orgSearch.value = ''
  orgGroupFilter.value = ''
  orgCollapseNames.value = []
}

watch(() => props.visible, (v) => {
  if (v) resetState()
})

const onConfirm = () => {
  if (!orgSelectedIds.value.length) {
    alertWarning({ title: '未选择文件', message: '请至少勾选一个需要执行目录整理的文件' })
    return
  }
  emit('confirm', orgSelectedIds.value)
}
</script>

<style scoped>
.org-group-row {
  display: flex;
  justify-content: space-between;
  gap: 10px;
  padding: 3px 4px;
  font-size: var(--fs-caption);
  cursor: pointer;
}
</style>
