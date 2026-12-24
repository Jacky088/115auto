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
      @selection-change="$emit('selection-change', $event)"
      @cell-click="onCellClick"
      @row-dblclick="$emit('row-dblclick', $event)"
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
            :aria-label="(row.is_dir ? '打开目录 ' : '查看详情 ') + row.name"
            @click="$emit('name-click', row)"
            @keydown.enter="$emit('name-click', row)"
            @keydown.space.prevent="$emit('name-click', row)"
          >
            <el-icon :size="17" :class="rowIconClass(row)">
              <component :is="rowIconName(row)" />
            </el-icon>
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
          <el-button
            v-else
            text
            type="primary"
            size="small"
            class="stat-calc-btn"
            :loading="!!dirStatLoading[row.id]"
            @click.stop="$emit('calc-dir-stat', row, false)"
          >
            统计大小
          </el-button>
        </template>
      </el-table-column>
      <el-table-column prop="mtime" label="修改时间" width="155" sortable="custom">
        <template #default="{ row }">{{ row.mtime ? fmtTime(row.mtime) : '-' }}</template>
      </el-table-column>
      <el-table-column label="操作" width="185" fixed="right">
        <template #default="{ row }">
          <div class="table-actions">
            <el-button v-if="row.is_dir" text type="primary" @click="$emit('open-dir', row)">打开</el-button>
            <el-button text class="detail-btn" @click="$emit('show-detail', row)">详情</el-button>
            <el-dropdown trigger="click" @command="$emit('row-command', $event, row)">
              <el-button text class="more-btn" aria-label="更多操作"><el-icon><MoreFilled /></el-icon></el-button>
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
                  <el-dropdown-item command="delete" divided class="danger-dropdown-item" :disabled="busy">删除</el-dropdown-item>
                </el-dropdown-menu>
              </template>
            </el-dropdown>
          </div>
        </template>
      </el-table-column>
    </el-table>

    <!-- 移动端双行紧凑卡片列表 + 底部操作面板 -->
    <div class="mobile-card-list files-m-list" v-loading="loading">
      <el-empty v-if="!loading && !items.length" :image-size="60" :description="emptyDesc" />
      <div
        v-for="row in items"
        :key="row.id"
        class="fm-card"
        :class="{ 'is-selected': isMobileSelected(row.id) }"
      >
        <div class="fm-check-zone" @click.stop="toggleMobileSelect(row)">
          <el-checkbox
            :model-value="isMobileSelected(row.id)"
            @click.stop
            @change="() => toggleMobileSelect(row)"
          />
        </div>
        <div
          class="fm-main"
          role="button"
          tabindex="0"
          :aria-label="(row.is_dir ? '打开目录 ' : '查看详情 ') + row.name"
          @click="$emit('name-click', row)"
          @keydown.enter="$emit('name-click', row)"
          @keydown.space.prevent="$emit('name-click', row)"
        >
          <el-icon :size="20" class="fm-icon" :class="rowIconClass(row)">
            <component :is="rowIconName(row)" />
          </el-icon>
          <div class="fm-info">
            <div class="fm-name">{{ row.name }}</div>
            <div class="fm-meta">
              <span v-if="!row.is_dir">{{ fmtSize(row.size) }}</span>
              <span v-else-if="dirStats[row.id]">{{ formatDirStatSize(dirStats[row.id]) }}</span>
              <span v-else class="fm-dir-lbl">目录</span>
              <span v-if="row.mtime">· {{ fmtTime(row.mtime) }}</span>
            </div>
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
    </div>

    <FilesMobileActionSheet
      v-model="sheetVisible"
      :row="sheetRow"
      :busy="busy"
      :is-searching="isSearching"
      :dir-stat="sheetRow ? (dirStats[sheetRow.id] || null) : null"
      :stat-loading="sheetRow ? !!dirStatLoading[sheetRow.id] : false"
      :bookmarked="sheetRow ? isBookmarked(sheetRow.id) : false"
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
      </span>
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
  </div>
</template>

<script setup>
import { computed, ref, watch } from 'vue'
import { Loading, MoreFilled } from '@element-plus/icons-vue'
import { fmtSize, fmtTime } from '../../api'
import { formatDirStatSize, rowIconClass, rowIconName } from './fileIcons'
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

const isBookmarked = (id) => props.bookmarkedIds.some((x) => String(x) === String(id))

const onRowContextMenu = (row, column, event) => {
  if (event?.shiftKey) return
  event?.preventDefault?.()
  emit('row-contextmenu', event, row)
}

const onTableContextMenu = (event) => {
  if (event?.shiftKey) return
  if (event?.target?.closest?.('.el-table__row, .el-table__header-wrapper, .pager')) return
  event?.preventDefault?.()
  emit('blank-contextmenu', event)
}

const onCurrentChange = (val) => {
  emit('update:page', val)
  emit('page-change', val)
}

const tableRef = ref(null)
const mobileSelectedIds = ref([])
const mobileSelectedSet = computed(() => new Set(mobileSelectedIds.value.map((x) => String(x))))
const isMobileSelected = (id) => mobileSelectedSet.value.has(String(id))

watch(
  () => props.items,
  (list) => {
    const alive = new Set((list || []).map((r) => String(r.id)))
    mobileSelectedIds.value = mobileSelectedIds.value.filter((id) => alive.has(String(id)))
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

const rowClassName = ({ row }) => (
  props.ctxActiveId !== '' && String(row?.id) === String(props.ctxActiveId)
    ? 'is-ctx-active'
    : ''
)

const onCellClick = (row, column, cell, event) => {
  if (column?.type !== 'selection') return
  // 若直接点中 el-checkbox 本体，交由组件原生逻辑处理，避免重复切换
  if (event?.target?.closest?.('.el-checkbox')) return
  tableRef.value?.toggleRowSelection?.(row)
}

defineExpose({
  sort: (prop, order) => tableRef.value?.sort(prop, order),
  clearSort: () => tableRef.value?.clearSort(),
  clearSelection: () => {
    mobileSelectedIds.value = []
    tableRef.value?.clearSelection()
  },
  toggleRowSelection: (row, selected) => tableRef.value?.toggleRowSelection?.(row, selected),
})
</script>
