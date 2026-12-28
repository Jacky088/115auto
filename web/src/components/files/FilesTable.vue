<template>
  <div class="files-table-wrap" @contextmenu="onTableContextMenu">
    <el-table
      ref="tableRef"
      :data="items"
      size="small"
      class="pc-only-table"
      v-loading="loading"
      row-key="id"
      :row-class-name="rowClassName"
      @selection-change="onTableSelectionChange"
      @cell-click="onCellClick"
      @row-click="onRowClick"
      @row-dblclick="onRowDblclick"
      @row-contextmenu="onRowContextMenu"
      @sort-change="$emit('sort-change', $event)"
    >
      <template #empty>
        <el-empty v-if="!loading" :image-size="60" :description="emptyDesc" />
      </template>
      <el-table-column type="selection" width="48" />
      <el-table-column prop="name" label="名称" min-width="280" sortable="custom">
        <template #default="{ row }">
          <div
            class="file-name"
            role="button"
            tabindex="0"
            :title="(row.is_dir ? '双击打开文件夹：' : '双击查看详情：') + row.name"
            :aria-label="(row.is_dir ? '打开目录 ' : '查看详情 ') + row.name"
            @keydown.enter="$emit('name-click', row)"
            @keydown.space.prevent="$emit('name-click', row)"
          >
            <FileTypeIcon :row="row" size="sm" />
            <span class="file-text">{{ row.name }}</span>
            <el-tag v-if="row.is_dir" size="small" type="warning" effect="plain" class="dir-tag">目录</el-tag>
          </div>
        </template>
      </el-table-column>
      <el-table-column label="大小" width="118">
        <template #default="{ row }">
          <template v-if="!row.is_dir">{{ fmtSize(row.size) }}</template>
          <template v-else-if="dirStats[row.id]">
            <el-tooltip :content="`共 ${dirStats[row.id].file_count} 个文件，${dirStats[row.id].folder_count} 个子目录（点击刷新）`">
              <button
                class="dir-size-btn"
                :disabled="!!dirStatLoading[row.id]"
                @click.stop="$emit('calc-dir-stat', row, true)"
              >
                <el-icon v-if="dirStatLoading[row.id]" class="is-loading"><Loading /></el-icon>
                <span v-else>{{ formatDirStatSize(dirStats[row.id]) }}</span>
              </button>
            </el-tooltip>
          </template>
          <button
            v-else
            type="button"
            class="stat-muted"
            :disabled="!!dirStatLoading[row.id]"
            @click.stop="$emit('calc-dir-stat', row, false)"
          >
            <el-icon v-if="dirStatLoading[row.id]" class="is-loading"><Loading /></el-icon>
            <span v-else>— 点击统计</span>
          </button>
        </template>
      </el-table-column>
      <el-table-column prop="mtime" label="修改时间" width="155" sortable="custom">
        <template #default="{ row }">{{ row.mtime ? fmtTime(row.mtime) : '-' }}</template>
      </el-table-column>
      <el-table-column label="操作" width="144" align="center" fixed="right">
        <template #default="{ row }">
          <div class="table-actions files-row-actions">
            <el-button v-if="row.is_dir" text type="primary" size="small" class="open-dir-btn" @click.stop="$emit('open-dir', row)">打开</el-button>
            <span v-else aria-hidden="true"></span>
            <el-button text size="small" class="detail-btn" @click.stop="$emit('show-detail', row)">详情</el-button>
            <el-dropdown trigger="click" @command="$emit('row-command', $event, row)">
              <el-button text size="small" class="more-btn" aria-label="更多操作"><el-icon><MoreFilled /></el-icon></el-button>
              <template #dropdown>
                <el-dropdown-menu>
                  <el-dropdown-item v-if="row.is_dir" command="open_dir">打开目录</el-dropdown-item>
                  <el-dropdown-item v-if="row.is_dir" command="calc_dir_stat" :disabled="!!dirStatLoading[row.id]">
                    {{ dirStats[row.id] ? '刷新目录大小' : '统计目录大小' }}
                  </el-dropdown-item>
                  <el-dropdown-item v-if="row.is_dir" command="bookmark_row">
                    {{ isBookmarked(row.id) ? '取消常用目录收藏' : '收藏到常用目录' }}
                  </el-dropdown-item>
                  <el-dropdown-item v-if="isSearching && row.parent_id" command="locate_parent">
                    进入所在目录
                  </el-dropdown-item>
                  <el-dropdown-item command="copy_name">复制名称</el-dropdown-item>
                  <el-dropdown-item command="move_to" :disabled="busy">移动到…</el-dropdown-item>
                  <el-dropdown-item command="copy" :disabled="busy">复制</el-dropdown-item>
                  <el-dropdown-item command="cut" :disabled="busy">剪切</el-dropdown-item>
                  <el-dropdown-item command="rename" :disabled="busy">重命名</el-dropdown-item>
                  <el-dropdown-item
                    v-if="canPasteHere && !isSearching"
                    command="paste_here"
                    :disabled="busy || isSearching"
                  >
                    粘贴到此处（{{ clipboard.items.length }} 项）
                  </el-dropdown-item>
                  <el-dropdown-item command="delete" divided class="danger-dropdown-item" :disabled="busy">删除</el-dropdown-item>
                </el-dropdown-menu>
              </template>
            </el-dropdown>
          </div>
        </template>
      </el-table-column>
    </el-table>

    <!-- 移动端扁平分组列表（统一圆角柔彩图标 + 内缩分割线 + 底部操作面板） -->
    <div class="mobile-card-list files-m-list" v-loading="loading">
      <el-empty v-if="!loading && !items.length" :image-size="60" :description="emptyDesc" />
      <template v-for="(group, gIdx) in mobileGroups" :key="group.key">
        <div v-if="group.label" class="fm-section-label">{{ group.label }}</div>
        <div
          v-for="(row, rIdx) in group.rows"
          :key="row.id"
          class="fm-row"
          :class="{ 'is-selected': isMobileSelected(row.id), 'is-selecting': mobileSelectMode }"
          @touchstart.passive="onRowTouchStart($event, row)"
          @touchmove.passive="onRowTouchMove"
          @touchend="onRowTouchEnd"
          @touchcancel="onRowTouchEnd"
        >
          <div v-if="mobileSelectMode" class="fm-check-zone" @click.stop="toggleMobileSelect(row)">
            <el-checkbox
              :model-value="isMobileSelected(row.id)"
              @click.stop
              @change="() => toggleMobileSelect(row)"
            />
          </div>
          <div
            class="fm-row-main"
            role="button"
            tabindex="0"
            :aria-label="(row.is_dir ? '打开目录 ' : '查看详情 ') + row.name"
            @click="onMobileRowClick(row)"
            @keydown.enter="onMobileRowKey(row)"
            @keydown.space.prevent="onMobileRowKey(row)"
          >
            <FileTypeIcon :row="row" size="md" />
            <div
              class="fm-content"
              :class="{ 'no-divider': rIdx === group.rows.length - 1 && gIdx === mobileGroups.length - 1 }"
            >
              <div class="fm-name">{{ row.name }}</div>
              <div class="fm-meta">{{ mobileRowMeta(row) }}</div>
            </div>
          </div>
          <button
            type="button"
            class="fm-more-btn"
            aria-label="更多操作"
            @click.stop="openSheet(row)"
          >
            <el-icon :size="18"><MoreFilled /></el-icon>
          </button>
        </div>
      </template>
    </div>

    <FilesMobileActionSheet
      v-model="sheetVisible"
      :row="sheetRow"
      :busy="busy"
      :is-searching="isSearching"
      :dir-stat="sheetRow ? (dirStats[sheetRow.id] || null) : null"
      :stat-loading="sheetRow ? !!dirStatLoading[sheetRow.id] : false"
      :bookmarked="sheetRow ? isBookmarked(sheetRow.id) : false"
      :clipboard="clipboard"
      @action="onSheetAction"
    />

    <div class="pager">
      <span class="hint">
        <template v-if="isSearching">
          共搜索到 {{ total }} 项（{{ searchScope === 'dir' && cid !== '0' ? '当前目录' : '全盘' }}）
        </template>
        <template v-else>
          当前目录共 {{ total }} 项
          <template v-if="folderCount !== null && fileCount !== null">
            （{{ folderCount }} 个文件夹，{{ fileCount }} 个文件）
          </template>
        </template>
        <template v-if="clipboard"> · 剪贴板 {{ clipboard.items.length }} 项待{{ clipboard.mode === 'copy' ? '复制' : '剪切' }}</template>
        <template v-if="selectedCount > 0"> · 已选 {{ selectedCount }} 项</template>
      </span>
      <div class="pager-desktop">
        <el-pagination
          layout="total, sizes, prev, pager, next"
          :total="total"
          :page-size="size"
          :page-sizes="[20, 50, 100]"
          :current-page="page"
          :disabled="loading"
          @current-change="onCurrentChange"
          @size-change="$emit('size-change', $event)"
        />
      </div>
      <div class="pager-mobile">
        <button
          type="button"
          class="m-page-btn"
          :disabled="loading || page <= 1"
          aria-label="上一页"
          @click="onCurrentChange(page - 1)"
        >
          ‹
        </button>
        <span class="m-page-num">{{ page }} / {{ totalPages }}</span>
        <button
          type="button"
          class="m-page-btn"
          :disabled="loading || page >= totalPages"
          aria-label="下一页"
          @click="onCurrentChange(page + 1)"
        >
          ›
        </button>
      </div>
    </div>
  </div>
</template>

<script setup>
import { computed, ref, watch } from 'vue'
import { Loading, MoreFilled } from '@element-plus/icons-vue'
import { fmtSize, fmtTime } from '../../api'
import { formatDirStatSize } from './fileIcons'
import FileTypeIcon from './FileTypeIcon.vue'
import FilesMobileActionSheet from './FilesMobileActionSheet.vue'

const props = defineProps({
  items: { type: Array, default: () => [] },
  loading: { type: Boolean, default: false },
  busy: { type: Boolean, default: false },
  emptyDesc: { type: String, default: '当前目录为空' },
  dirStats: { type: Object, default: () => ({}) },
  dirStatLoading: { type: Object, default: () => ({}) },
  isSearching: { type: Boolean, default: false },
  searchScope: { type: String, default: 'all' },
  cid: { type: String, default: '0' },
  total: { type: Number, default: 0 },
  folderCount: { type: Number, default: null },
  fileCount: { type: Number, default: null },
  clipboard: { type: Object, default: null },
  bookmarkedIds: { type: Array, default: () => [] },
  page: { type: Number, default: 1 },
  size: { type: Number, default: 50 },
  ctxActiveId: { type: [String, Number], default: '' },
  selectedCount: { type: Number, default: 0 },
})

const emit = defineEmits([
  'selection-change',
  'row-dblclick',
  'row-contextmenu',
  'blank-contextmenu',
  'sort-change',
  'name-click',
  'open-dir',
  'show-detail',
  'row-command',
  'calc-dir-stat',
  'update:page',
  'page-change',
  'size-change',
])

const canPasteHere = computed(() => Boolean(props.clipboard && props.clipboard.items?.length))

const totalPages = computed(() => Math.max(1, Math.ceil((props.total || 0) / (props.size || 50))))

const mobileGroups = computed(() => {
  const dirs = []
  const files = []
  for (const r of props.items || []) {
    if (r?.is_dir) dirs.push(r)
    else files.push(r)
  }
  const out = []
  if (dirs.length) out.push({ key: 'dirs', label: `文件夹 · ${dirs.length}`, rows: dirs })
  if (files.length) out.push({ key: 'files', label: `文件 · ${files.length}`, rows: files })
  return out
})

const mobileRowMeta = (row) => {
  const timeText = row?.mtime ? fmtTime(row.mtime) : ''
  if (row?.is_dir) {
    const st = props.dirStats[row.id]
    if (st) {
      const cnt = Number(st.file_count || 0) + Number(st.folder_count || 0)
      return [cnt > 0 ? `${cnt} 项` : formatDirStatSize(st), timeText].filter(Boolean).join(' · ')
    }
    return timeText || '文件夹'
  }
  return [fmtSize(row.size), timeText].filter(Boolean).join(' · ')
}

const isBookmarked = (id) => props.bookmarkedIds.some((x) => String(x) === String(id))

const isTouchMobile = () => (
  window.innerWidth <= 768 || Boolean(window.matchMedia?.('(hover: none)')?.matches)
)

const onRowContextMenu = (row, column, event) => {
  if (event?.shiftKey || isTouchMobile()) return
  event?.preventDefault?.()
  emit('row-contextmenu', event, row)
}

const onTableContextMenu = (event) => {
  if (event?.shiftKey || isTouchMobile()) return
  if (event?.target?.closest?.('.el-table__row, .el-table__header-wrapper, .pager')) return
  event?.preventDefault?.()
  emit('blank-contextmenu', event)
}

const onCurrentChange = (val) => {
  emit('update:page', val)
  emit('page-change', val)
}

const tableRef = ref(null)
const desktopSelected = ref([])
const onTableSelectionChange = (rows) => {
  desktopSelected.value = rows || []
  emit('selection-change', rows)
}

const mobileSelectedIds = ref([])
const mobileSelectMode = ref(false)
const mobileSelectedSet = computed(() => new Set(mobileSelectedIds.value.map((x) => String(x))))
const isMobileSelected = (id) => mobileSelectedSet.value.has(String(id))

watch(
  () => props.items,
  (list) => {
    const alive = new Set((list || []).map((r) => String(r.id)))
    const next = mobileSelectedIds.value.filter((id) => alive.has(String(id)))
    if (next.length !== mobileSelectedIds.value.length) {
      mobileSelectedIds.value = next
      const kept = new Set(next.map((x) => String(x)))
      emit('selection-change', (list || []).filter((r) => kept.has(String(r.id))))
    }
  },
)

watch(
  () => mobileSelectedIds.value.length,
  (len) => {
    if (len === 0 && mobileSelectMode.value) mobileSelectMode.value = false
  },
)

const toggleMobileSelect = (row) => {
  const key = String(row.id)
  const set = new Set(mobileSelectedIds.value.map((x) => String(x)))
  if (set.has(key)) set.delete(key)
  else set.add(key)
  mobileSelectedIds.value = Array.from(set)
  const rows = (props.items || []).filter((r) => set.has(String(r.id)))
  emit('selection-change', rows)
}

// 移动端长按进入多选态：450ms 内未滑动则勾选该行，并抑制随后的 click 以免误打开目录/详情
let pressTimer = null
let longPressFired = false
let pressOrigin = null
const clearPressTimer = () => {
  if (pressTimer) {
    clearTimeout(pressTimer)
    pressTimer = null
  }
  pressOrigin = null
}
const onRowTouchStart = (event, row) => {
  if (!isTouchMobile() || event.touches?.length !== 1) return
  clearPressTimer()
  longPressFired = false
  const t = event.touches[0]
  pressOrigin = { x: t.clientX, y: t.clientY }
  pressTimer = setTimeout(() => {
    pressTimer = null
    longPressFired = true
    if (!mobileSelectMode.value) mobileSelectMode.value = true
    if (!isMobileSelected(row.id)) toggleMobileSelect(row)
  }, 450)
}
const onRowTouchMove = (event) => {
  const t = event.touches?.[0]
  if (!pressOrigin || !t) return
  if (Math.abs(t.clientX - pressOrigin.x) > 10 || Math.abs(t.clientY - pressOrigin.y) > 10) {
    clearPressTimer()
  }
}
const onRowTouchEnd = () => {
  clearPressTimer()
}
const onMobileRowClick = (row) => {
  if (longPressFired) {
    longPressFired = false
    return
  }
  if (mobileSelectMode.value) {
    toggleMobileSelect(row)
    return
  }
  emit('name-click', row)
}
const onMobileRowKey = (row) => {
  if (mobileSelectMode.value) toggleMobileSelect(row)
  else emit('name-click', row)
}

const sheetVisible = ref(false)
const sheetRow = ref(null)
const openSheet = (row) => {
  sheetRow.value = row
  sheetVisible.value = true
}
const onSheetAction = (cmd, row) => {
  if (cmd === 'detail') {
    emit('show-detail', row)
    return
  }
  if (cmd === 'open_dir') {
    emit('open-dir', row)
    return
  }
  emit('row-command', cmd, row)
}

const rowClassName = ({ row }) => {
  const cls = []
  if (props.ctxActiveId !== '' && String(row?.id) === String(props.ctxActiveId)) cls.push('is-ctx-active')
  if (desktopSelected.value.some((r) => String(r?.id) === String(row?.id))) cls.push('is-row-selected')
  return cls.join(' ')
}

const onCellClick = (row, column, cell, event) => {
  if (column?.type !== 'selection') return
  // 若直接点中 el-checkbox 本体，交由组件原生逻辑处理，避免重复切换
  if (event?.target?.closest?.('.el-checkbox')) return
  tableRef.value?.toggleRowSelection?.(row)
}

const _isRowControlTarget = (event) => {
  const target = event?.target
  if (!target || typeof target.closest !== 'function') return false
  return Boolean(target.closest('button, a, input, .el-checkbox, .el-dropdown, .el-select, .el-tag__close'))
}

// 桌面端：单击行选中（Ctrl / Cmd 多选，复选框列保持独立多选），双击行打开目录 / 查看文件详情
const onRowClick = (row, column, event) => {
  if (isTouchMobile()) return
  if (column?.type === 'selection' || _isRowControlTarget(event)) return
  const table = tableRef.value
  if (!table || !row) return
  if (event?.ctrlKey || event?.metaKey) {
    const checked = desktopSelected.value.some((r) => String(r?.id) === String(row.id))
    table.toggleRowSelection?.(row, !checked)
    return
  }
  table.clearSelection?.()
  table.toggleRowSelection?.(row, true)
}

const onRowDblclick = (row, column, event) => {
  if (isTouchMobile()) return
  if (column?.type === 'selection' || _isRowControlTarget(event)) return
  if (row) emit('row-dblclick', row)
}

defineExpose({
  sort: (prop, order) => tableRef.value?.sort(prop, order),
  clearSort: () => tableRef.value?.clearSort(),
  clearSelection: () => {
    mobileSelectedIds.value = []
    mobileSelectMode.value = false
    tableRef.value?.clearSelection()
  },
  selectAll: () => {
    const list = props.items || []
    if (!list.length) return
    if (isTouchMobile() || window.innerWidth <= 768) {
      mobileSelectMode.value = true
      mobileSelectedIds.value = list.map((r) => String(r.id))
      emit('selection-change', [...list])
      return
    }
    if (desktopSelected.value.length < list.length) {
      tableRef.value?.toggleAllSelection?.()
    }
  },
  toggleRowSelection: (row, selected) => tableRef.value?.toggleRowSelection?.(row, selected),
})
</script>
