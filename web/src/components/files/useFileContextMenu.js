import { reactive } from 'vue'
import { buildContextMenuPayload } from './fileContextMenuBuilder'

/**
 * 网盘文件自定义右键菜单与单文件下载直链交互封装。
 */
export function useFileContextMenu(deps) {
  const {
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
    refreshList,
    toggleRowSelection,
  } = deps

  let tempSelectedRow = null
  const clearTempSelection = () => {
    if (!tempSelectedRow) return
    const row = tempSelectedRow
    tempSelectedRow = null
    toggleRowSelection?.(row, false)
  }

  const ctxMenu = reactive({
    visible: false,
    x: 0,
    y: 0,
    kind: 'blank',
    row: null,
    targetRows: [],
    header: null,
    groups: [],
  })

  const closeCtxMenu = () => {
    ctxMenu.visible = false
    clearTempSelection()
  }

  const hasBookmark = (id) => Boolean(headerRef.value?.hasBookmark?.(id))

  const openMenuAt = (event, kind, row, targetRows) => {
    const payload = buildContextMenuPayload({
      kind,
      row,
      selectedRows: targetRows,
      dirStats,
      dirStatLoading,
      busy: busy.value,
      clipboard: clipboard.value,
      isSearching: isSearching.value,
      searchScope: searchScope.value,
      cid: cid.value,
      currentName: currentName.value,
      currentFullPath: currentFullPath.value,
      hasBookmark,
      fmtSize,
      selectedSizeText: selectedSizeText.value,
    })
    ctxMenu.x = event?.clientX ?? 0
    ctxMenu.y = event?.clientY ?? 0
    ctxMenu.kind = kind
    ctxMenu.row = row
    ctxMenu.targetRows = targetRows
    ctxMenu.header = payload.header
    ctxMenu.groups = payload.groups
    ctxMenu.visible = true
  }

  const onRowContextMenu = (event, row) => {
    if (!row) return
    clearTempSelection()
    const isAlreadySelected = selected.value.some((r) => String(r.id) === String(row.id))
    const isMulti = selected.value.length > 1 && isAlreadySelected
    if (isMulti) {
      openMenuAt(event, 'multi', null, [...selected.value])
    } else {
      if (!isAlreadySelected) {
        // 已有其他勾选时右键未选行：先清掉旧勾选，避免底部「已选 2 项」与单行右键菜单语义撕裂
        for (const prev of [...selected.value]) {
          toggleRowSelection?.(prev, false)
        }
        tempSelectedRow = row
        toggleRowSelection?.(row, true)
      }
      openMenuAt(event, 'single', row, [row])
    }
  }

  const onBlankContextMenu = (event) => {
    clearTempSelection()
    openMenuAt(event, 'blank', null, [])
  }

  const ROW_ACTION_CMDS = new Set([
    'move_to', 'copy', 'cut', 'delete', 'rename', 'show_detail', 'calc_dir_stat', 'bookmark_row',
  ])

  const onContextMenuCommand = (cmd) => {
    const row = ctxMenu.row
    const rows = ctxMenu.targetRows
    // 执行行操作时保留当前勾选状态，让用户在弹窗/提示期间能清楚看到正在处理的目标
    if (ROW_ACTION_CMDS.has(cmd)) {
      tempSelectedRow = null
    }
    if (cmd === 'refresh') {
      refreshList()
    } else if (cmd === 'mkdir') {
      openMkdir()
    } else if (cmd === 'open_recycle_bin') {
      openRecycleBin()
    } else if (cmd === 'bookmark_current') {
      headerRef.value?.toggleBookmarkFor?.({ id: cid.value, name: currentName.value, path: currentFullPath.value })
    } else if (cmd === 'paste_here') {
      paste()
    } else if (cmd === 'open_dir' && row) {
      openDir(row)
    } else if (cmd === 'show_detail' && row) {
      showDetail(row)
    } else if (cmd === 'calc_dir_stat' && row) {
      calcDirStat(row, Boolean(dirStats[String(row.id)]))
    } else if (cmd === 'bookmark_row' && row) {
      headerRef.value?.toggleBookmarkFor?.({ id: row.id, name: row.name, path: itemFullPath(row) })
    } else if (cmd === 'copy_name' && row) {
      copyText(row.name)
    } else if (cmd === 'locate_parent' && row) {
      locateParentDir(row)
    } else if (cmd === 'move_to') {
      openMovePicker(rows)
    } else if (cmd === 'copy') {
      copyRows(rows)
    } else if (cmd === 'cut') {
      cutRows(rows)
    } else if (cmd === 'rename' && row) {
      startRename(row)
    } else if (cmd === 'delete') {
      deleteRows(rows)
    }
  }

  return {
    ctxMenu,
    closeCtxMenu,
    onRowContextMenu,
    onBlankContextMenu,
    onContextMenuCommand,
  }
}
