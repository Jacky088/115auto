<template>
  <div class="files-page" :class="{ 'has-dock': selected.length > 0 || Boolean(clipboard) }">
    <PageHeader
      title="网盘文件"
      icon="folder"
      tone="amber"
      desc="浏览与管理 115 网盘文件，支持搜索、新建、转存粘贴与回收站还原"
    />
    <el-card shadow="never" class="page-card">
      <template #header>
        <FilesHeader
          ref="headerRef"
          :cid="cid"
          :path="path"
          :is-searching="isSearching"
          :search-term="searchTerm"
          v-model:search-scope="searchScope"
          :loading="loading"
          :current-name="currentName"
          :current-full-path="currentFullPath"
          @go-home="goHome"
          @go-parent="goParent"
          @go-path="goPath"
          @open-bookmark="openBookmark"
          @bookmarks-change="bookmarkedIds = $event"
          @search="handleSearch"
          @clear-search="clearSearch"
          @refresh="load(true)"
        />
      </template>
      <FilesToolbar
        :loading="loading"
        v-model:sort-by="sortBy"
        :sort-order="sortOrder"
        @mkdir="actionDialogsRef?.openMkdir()"
        @open-recycle-bin="openRecycleBin"
        @toggle-sort-order="toggleSortOrder"
      />
      <el-alert
        v-if="loadError"
        :title="loadError"
        type="error"
        show-icon
        :closable="false"
        class="load-alert"
      >
        <template #default>
          <div class="btn-row">
            <el-button text type="primary" @click="load(true)">重试</el-button>
            <el-button
              v-if="needLogin"
              text
              type="primary"
              @click="$router.push('/account')"
            >
              去账号管理 →
            </el-button>
          </div>
        </template>
      </el-alert>
      <FilesTable
        ref="tableRef"
        :items="items"
        :loading="loading"
        :busy="busy"
        :empty-desc="emptyDesc"
        :dir-stats="dirStats"
        :dir-stat-loading="dirStatLoading"
        :is-searching="isSearching"
        :search-scope="searchScope"
        :cid="cid"
        :total="total"
        :folder-count="folderCount"
        :file-count="fileCount"
        :clipboard="clipboard"
        :bookmarked-ids="bookmarkedIds"
        :ctx-active-id="ctxMenu.visible && ctxMenu.row ? ctxMenu.row.id : ''"
        :selected-count="selected.length"
        v-model:page="page"
        :size="size"
        @selection-change="onSelection"
        @row-dblclick="onRowDblclick"
        @row-contextmenu="onRowContextMenu"
        @blank-contextmenu="onBlankContextMenu"
        @sort-change="onTableSortChange"
        @name-click="onNameClick"
        @open-dir="openDir"
        @show-detail="showDetail"
        @row-command="onRowCommand"
        @calc-dir-stat="calcDirStat"
        @page-change="onPageChange"
        @size-change="onSizeChange"
      />
    </el-card>
    <!-- 自定义右键菜单 -->
    <FileContextMenu
      :visible="ctxMenu.visible"
      :x="ctxMenu.x"
      :y="ctxMenu.y"
      :header="ctxMenu.header"
      :groups="ctxMenu.groups"
      @select="onContextMenuCommand"
      @close="closeCtxMenu"
    />
    <!-- 底部悬浮批量操作与剪贴板栏（组件内部已 Teleport 至 body） -->
    <FilesActionDock
      :selected="selected"
      :selected-size-text="selectedSizeText"
      :clipboard="clipboard"
      :current-name="currentName"
      :is-searching="isSearching"
      :busy="busy"
      @move-selected="openMovePicker(selected)"
      @copy-selected="copySelected"
      @cut-selected="cutSelected"
      @rename-selected="startRename(selected[0])"
      @delete-selected="deleteSelected"
      @clear-selection="clearSelection"
      @paste="paste"
      @clear-clipboard="clipboard = null"
    />
    <!-- 移动到：直接弹窗选择目标目录 -->
    <DirPicker
      v-model="movePickerVisible"
      title="移动到目标目录"
      :subtitle="movePickerSubtitle"
      confirm-text="移动到此目录"
      target-label="移动到"
      memory-key="files-move"
      :blocked-ids="moveBlockedIds"
      @pick-node="onMoveTargetPicked"
    />
    <!-- 新建文件夹与重命名弹窗 -->
    <FilesActionDialogs ref="actionDialogsRef" :cid="cid" @saved="reloadFresh" />

    <!-- 文件详情弹窗 -->
    <FilesDetailDialog
      v-model="detailVisible"
      :detail-row="detailRow"
      :is-searching="isSearching"
      :detail-parent-name="detailParentName"
      :detail-full-path="detailFullPath"
      :dir-stats="dirStats"
      :dir-stat-loading="dirStatLoading"
      @locate-parent="locateParentDir"
      @calc-dir-stat="calcDirStat"
      @copy-text="copyText"
    />
    <!-- 回收站查看与一键还原 -->
    <FilesRecycleBinDialog v-model="rbVisible" @recovered="onRecycleRecovered" />
  </div>
</template>
<script setup>
import { computed, nextTick, onMounted, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import { api, errMsg, fmtSize } from '../api'
import { copyText } from '../components/files/clipboardUtils'
import DirPicker from '../components/DirPicker.vue'
import FilesHeader from '../components/files/FilesHeader.vue'
import FilesToolbar from '../components/files/FilesToolbar.vue'
import FilesTable from '../components/files/FilesTable.vue'
import FilesDetailDialog from '../components/files/FilesDetailDialog.vue'
import FilesRecycleBinDialog from '../components/files/FilesRecycleBinDialog.vue'
import FilesActionDialogs from '../components/files/FilesActionDialogs.vue'
import FilesActionDock from '../components/files/FilesActionDock.vue'
import FileContextMenu from '../components/files/FileContextMenu.vue'
import { useFileOperations } from '../components/files/useFileOperations'
import { useFileContextMenu } from '../components/files/useFileContextMenu'
import { useFileShortcuts } from '../components/files/useFileShortcuts'
import { useFileNavigation } from '../components/files/useFileNavigation'
import '../components/files/files.css'
import '../components/files/files-mobile.css'
const SORT_KEY = 'files_sort_by'
const ORDER_KEY = 'files_sort_order'
const VALID_SORTS = ['name', 'mtime', 'ptime']

const $router = useRouter()
const readSavedSort = () => {
  const s = localStorage.getItem(SORT_KEY)
  return VALID_SORTS.includes(s) ? s : 'name'
}
const readSavedOrder = () => (localStorage.getItem(ORDER_KEY) === 'desc' ? 'desc' : 'asc')

const headerRef = ref(null)
const actionDialogsRef = ref(null)
const tableRef = ref(null)
const items = ref([])
const total = ref(0)
const folderCount = ref(null)
const fileCount = ref(null)
const page = ref(1)
const size = ref(50)
const loading = ref(false)
const loadError = ref('')
const selected = ref([])
const sortBy = ref(readSavedSort())
const sortOrder = ref(readSavedOrder())
const searchScope = ref('all')
const bookmarkedIds = ref([])
const searchTerm = ref('')
const isSearching = computed(() => !!searchTerm.value)
const resetDirCounts = () => {
  folderCount.value = null
  fileCount.value = null
  total.value = 0
}
let loadSeq = 0
const load = async (forceRefresh = false) => {
  const isForce = forceRefresh === true
  const seq = ++loadSeq
  loading.value = true
  loadError.value = ''
  // 切换目录/翻页/刷新时立即清空旧选择，避免加载期间误对上一目录的勾选条目执行删除或移动
  selected.value = []
  tableRef.value?.clearSelection?.()
  if (isForce) resetDirCounts()
  try {
    const { data } = await api.get('/api/files/list', {
      params: {
        cid: cid.value,
        search: searchTerm.value,
        search_scope: searchScope.value,
        sort: sortBy.value,
        order: sortOrder.value,
        page: page.value,
        size: size.value,
        fc: !isForce && folderCount.value !== null ? folderCount.value : undefined,
        file_count: !isForce && fileCount.value !== null ? fileCount.value : undefined,
        total_count: !isForce && total.value ? total.value : undefined,
        refresh: isForce ? true : undefined,
      },
    })
    if (seq !== loadSeq) return
    const nextItems = data.items || []
    const nextTotal = data.total || 0
    if (page.value > 1 && nextItems.length === 0 && nextTotal > 0) {
      const targetPage = Math.max(1, Math.ceil(nextTotal / size.value))
      if (targetPage < page.value) {
        page.value = targetPage
        load(isForce)
        return
      }
    }
    items.value = nextItems
    total.value = nextTotal
    folderCount.value = data.folder_count ?? null
    fileCount.value = data.file_count ?? null
    if (!isSearching.value) {
      const cur = path.value[path.value.length - 1]
      if (pathFromSearch.value || !cur || String(cur.id) !== String(cid.value)) {
        const fallbackName = cur?.name || '根目录'
        path.value = normalizePath(data.path, fallbackName)
        pathFromSearch.value = false
      } else if (!cur.name) {
        cur.name = String(cid.value) === '0' ? '根目录' : String(cid.value)
      }
    }
  } catch (e) {
    if (seq !== loadSeq) return
    items.value = []
    total.value = 0
    folderCount.value = null
    fileCount.value = null
    selected.value = []
    tableRef.value?.clearSelection?.()
    loadError.value = errMsg(e)
  } finally {
    if (seq === loadSeq) loading.value = false
  }
}
const {
  cid,
  path,
  pathFromSearch,
  dirStats,
  dirStatLoading,
  currentName,
  currentFullPath,
  itemFullPath,
  clearLocalDirStats,
  calcDirStat,
  normalizePath,
  clearSearch,
  goHome,
  goParent,
  goPath,
  openBookmark,
  openDir,
  locateParentDir,
  detailVisible,
  detailRow,
  detailParentName,
  detailFullPath,
  showDetail,
} = useFileNavigation({
  searchTerm,
  searchScope,
  isSearching,
  page,
  loading,
  resetDirCounts,
  headerRef,
  load: () => load(),
})

const selectedSizeText = computed(() => {
  if (!selected.value.length) return ''
  let bytes = 0
  let counted = 0
  let uncountedDirs = 0
  for (const r of selected.value) {
    if (!r.is_dir) {
      bytes += Number(r.size || 0)
      counted += 1
    } else if (dirStats[String(r.id)] && dirStats[String(r.id)].size >= 0) {
      bytes += Number(dirStats[String(r.id)].size || 0)
      counted += 1
    } else {
      uncountedDirs += 1
    }
  }
  if (counted === 0) return ''
  return uncountedDirs > 0 ? `共 ${fmtSize(bytes)}+` : `共 ${fmtSize(bytes)}`
})
let ignoreNextPageChange = false
const onSizeChange = (val) => {
  if (val === size.value) return
  const nextMaxPage = Math.max(1, Math.ceil((total.value || 0) / val))
  if (page.value > nextMaxPage) {
    ignoreNextPageChange = true
    nextTick(() => { ignoreNextPageChange = false })
  }
  size.value = val
  page.value = 1
  load()
}
const onPageChange = (val) => {
  if (ignoreNextPageChange) {
    ignoreNextPageChange = false
    return
  }
  page.value = val
  load()
}
const needLogin = computed(() => /未登录|Cookie|登录/.test(loadError.value))
const emptyDesc = computed(() => {
  if (isSearching.value) return '没有找到匹配的文件'
  return '当前目录为空'
})
const persistSort = () => {
  localStorage.setItem(SORT_KEY, sortBy.value)
  localStorage.setItem(ORDER_KEY, sortOrder.value)
}
let syncingSort = false
const syncTableSortArrow = () => {
  const tb = tableRef.value
  if (!tb) return
  syncingSort = true
  try {
    if (sortBy.value === 'name' || sortBy.value === 'mtime') {
      tb.sort(sortBy.value, sortOrder.value === 'desc' ? 'descending' : 'ascending')
    } else {
      tb.clearSort()
    }
  } finally {
    syncingSort = false
  }
}

const onTableSortChange = ({ prop, order }) => {
  if (syncingSort) return
  const nextSortBy = !order ? 'name' : prop
  const nextSortOrder = !order ? 'asc' : (order === 'descending' ? 'desc' : 'asc')
  const sortByChanged = sortBy.value !== nextSortBy
  sortBy.value = nextSortBy
  sortOrder.value = nextSortOrder
  if (!sortByChanged) {
    persistSort()
    page.value = 1
    resetDirCounts()
    nextTick(syncTableSortArrow)
    load()
  }
}
watch(sortBy, () => {
  persistSort()
  page.value = 1
  resetDirCounts()
  nextTick(syncTableSortArrow)
  load()
})
const toggleSortOrder = () => {
  sortOrder.value = sortOrder.value === 'asc' ? 'desc' : 'asc'
  persistSort()
  page.value = 1
  resetDirCounts()
  nextTick(syncTableSortArrow)
  load()
}
watch(searchScope, () => {
  if (isSearching.value) {
    page.value = 1
    resetDirCounts()
    load()
  }
})

const onSelection = (rows) => {
  selected.value = rows
}
const clearSelection = () => {
  selected.value = []
  tableRef.value?.clearSelection?.()
}
const movePickerSubtitle = computed(() => {
  const list = moveTargets.value
  if (!list.length) return ''
  if (list.length === 1) return `待移动：${list[0].name || ''}`
  const names = list.slice(0, 2).map((i) => i.name || '').join('、')
  return `待移动 ${list.length} 项：${names}${list.length > 2 ? ' 等' : ''}`
})

const moveBlockedIds = computed(() => moveTargets.value.filter((i) => i.is_dir).map((i) => String(i.id)))

const reloadFresh = () => {
  clearLocalDirStats()
  resetDirCounts()
  load(true)
}
const {
  busy,
  clipboard,
  movePickerVisible,
  moveTargets,
  copySelected,
  cutSelected,
  openMovePicker,
  onMoveTargetPicked,
  paste,
  deleteSelected,
  copyRows,
  cutRows,
  deleteRows,
} = useFileOperations({
  cid,
  path,
  currentName,
  isSearching,
  selected,
  clearSelection,
  load: reloadFresh,
  clearLocalDirStats,
})
const onNameClick = (row) => {
  if (row.is_dir) openDir(row)
  else showDetail(row)
}
const onRowDblclick = (row) => {
  if (!row) return
  if (row.is_dir) openDir(row)
  else showDetail(row)
}

const handleSearch = ({ term, scope }) => {
  if (!term) {
    clearSearch()
    return
  }
  if (loading.value && term === searchTerm.value && (!scope || scope === searchScope.value)) return
  searchTerm.value = term
  if (scope) searchScope.value = scope
  page.value = 1
  resetDirCounts()
  selected.value = []
  tableRef.value?.clearSelection?.()
  load()
}
const startRename = (row) => {
  actionDialogsRef.value?.openRename(row)
}
const openMkdir = () => actionDialogsRef.value?.openMkdir()
const openRecycleBin = () => { rbVisible.value = true }

const {
  ctxMenu,
  closeCtxMenu,
  onRowContextMenu,
  onBlankContextMenu,
  onContextMenuCommand,
} = useFileContextMenu({
  selected,
  selectedSizeText,
  dirStats,
  dirStatLoading,
  busy,
  clipboard,
  isSearching,
  searchScope,
  cid,
  currentName,
  currentFullPath,
  headerRef,
  itemFullPath,
  fmtSize,
  copyText,
  openDir,
  showDetail,
  calcDirStat,
  locateParentDir,
  openMovePicker,
  copyRows,
  cutRows,
  paste,
  startRename,
  deleteRows,
  openMkdir,
  openRecycleBin,
  refreshList: () => load(true),
  toggleRowSelection: (row, sel) => tableRef.value?.toggleRowSelection?.(row, sel),
})

useFileShortcuts({
  selected,
  clipboard,
  isSearching,
  busy,
  onRename: startRename,
  onDelete: deleteSelected,
  onCopy: copySelected,
  onCut: cutSelected,
  onPaste: paste,
  onCloseContextMenu: closeCtxMenu,
  onUp: goParent,
  canGoUp: () => !isSearching.value && path.value.length > 1,
  onSelectAll: () => tableRef.value?.selectAll?.(),
  onEscape: clearSelection,
})

const onRowCommand = (cmd, row) => {
  if (cmd === 'open_dir') openDir(row)
  else if (cmd === 'calc_dir_stat') calcDirStat(row, Boolean(dirStats[String(row.id)]))
  else if (cmd === 'bookmark_row') headerRef.value?.toggleBookmarkFor?.({ id: row.id, name: row.name, path: itemFullPath(row) })
  else if (cmd === 'copy_name') copyText(row.name)
  else if (cmd === 'locate_parent') locateParentDir(row)
  else if (cmd === 'move_to') openMovePicker([row])
  else if (cmd === 'copy') copyRows([row])
  else if (cmd === 'cut') cutRows([row])
  else if (cmd === 'paste_here') paste()
  else if (cmd === 'rename') startRename(row)
  else if (cmd === 'delete') deleteRows([row])
}
const rbVisible = ref(false)
const onRecycleRecovered = () => {
  clearLocalDirStats()
  reloadFresh()
}
onMounted(() => {
  nextTick(syncTableSortArrow)
  load()
})
</script>
