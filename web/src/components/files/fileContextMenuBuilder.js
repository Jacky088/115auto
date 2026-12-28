import { fileKindLabel, formatDirStatSize, rowIconClass, rowIconName } from './fileIcons'

/**
 * 构建网盘文件自定义右键菜单数据（支持单文件、单文件夹、多选批量与空白区 4 种上下文）。
 */
export function buildContextMenuPayload({
  kind,
  row = null,
  selectedRows = [],
  dirStats = {},
  dirStatLoading = {},
  busy = false,
  clipboard = null,
  isSearching = false,
  searchScope = 'all',
  cid = '0',
  currentName = '根目录',
  currentFullPath = '/',
  hasBookmark = () => false,
  fmtSize = (v) => String(v || 0),
  selectedSizeText = '',
}) {
  if (kind === 'blank') {
    const canPaste = Boolean(clipboard && !isSearching && !busy)
    const curBookmarked = cid !== '0' && !isSearching && hasBookmark(cid)
    return {
      header: {
        iconName: 'FolderOpened',
        iconClass: 'folder-icon',
        title: isSearching
          ? (searchScope === 'dir' && cid !== '0' ? `目录内搜索` : '全盘搜索结果')
          : currentName,
        sub: isSearching ? '当前目录操作' : currentFullPath,
      },
      groups: [
        [
          { cmd: 'refresh', label: '刷新当前目录', icon: 'Refresh' },
          { cmd: 'mkdir', label: '新建文件夹', icon: 'FolderAdd' },
          {
            cmd: 'paste_here',
            label: clipboard ? `粘贴到此目录（${clipboard.items.length} 项）` : '粘贴到此目录',
            icon: 'Files',
            shortcut: 'Ctrl+V',
            disabled: !canPaste,
            hidden: !clipboard || isSearching,
          },
        ],
        [
          {
            cmd: 'bookmark_current',
            label: curBookmarked ? '取消收藏当前目录' : '收藏当前目录',
            icon: curBookmarked ? 'StarFilled' : 'Star',
            hidden: cid === '0' || isSearching,
          },
          { cmd: 'open_recycle_bin', label: '查看回收站', icon: 'Delete' },
        ],
      ],
    }
  }

  // 勾选多项且在已选行上右键：批量上下文菜单
  if (kind === 'multi') {
    const count = selectedRows.length
    return {
      header: {
        iconName: 'Files',
        iconClass: 'file-icon file-icon--video',
        title: `已选中 ${count} 项`,
        sub: selectedSizeText || '批量操作',
      },
      groups: [
        [
          { cmd: 'move_to', label: `移动 ${count} 项到…`, icon: 'Files', disabled: busy },
          { cmd: 'copy', label: '复制', icon: 'DocumentCopy', shortcut: 'Ctrl+C', disabled: busy },
          { cmd: 'cut', label: '剪切', icon: 'DocumentCopy', shortcut: 'Ctrl+X', disabled: busy },
        ],
        [
          {
            cmd: 'paste_here',
            label: clipboard ? `粘贴到此目录（${clipboard.items.length} 项）` : '粘贴到此目录',
            icon: 'Files',
            shortcut: 'Ctrl+V',
            disabled: !clipboard || isSearching || busy,
            hidden: !clipboard || isSearching,
          },
        ],
        [
          { cmd: 'delete', label: `删除选中项 (${count})`, icon: 'Delete', danger: true, shortcut: 'Del', disabled: busy },
        ],
      ],
    }
  }

  // 单行：文件夹
  if (row?.is_dir) {
    const idStr = String(row.id || '')
    const hasStat = Boolean(dirStats[idStr])
    const isLoadingStat = Boolean(dirStatLoading[idStr])
    const bookmarked = hasBookmark(idStr)
    const sub = hasStat
      ? `${formatDirStatSize(dirStats[idStr])} · ${dirStats[idStr].file_count} 个文件`
      : '文件夹'
    return {
      header: {
        iconName: rowIconName(row),
        iconClass: rowIconClass(row),
        title: row.name,
        sub,
      },
      groups: [
        [
          { cmd: 'open_dir', label: '打开目录', icon: 'FolderOpened', primary: true },
          {
            cmd: 'calc_dir_stat',
            label: hasStat ? '刷新目录大小' : '统计目录大小',
            icon: 'Odometer',
            disabled: isLoadingStat,
          },
          {
            cmd: 'bookmark_row',
            label: bookmarked ? '取消常用目录收藏' : '收藏到常用目录',
            icon: bookmarked ? 'StarFilled' : 'Star',
          },
          {
            cmd: 'locate_parent',
            label: '进入所在目录',
            icon: 'Back',
            hidden: !isSearching || !row.parent_id,
          },
        ],
        [
          { cmd: 'copy_name', label: '复制文件夹名', icon: 'Document' },
        ],
        [
          { cmd: 'move_to', label: '移动到…', icon: 'Files', disabled: busy },
          { cmd: 'copy', label: '复制', icon: 'DocumentCopy', shortcut: 'Ctrl+C', disabled: busy },
          { cmd: 'cut', label: '剪切', icon: 'DocumentCopy', shortcut: 'Ctrl+X', disabled: busy },
          { cmd: 'rename', label: '重命名', icon: 'EditPen', shortcut: 'F2', disabled: busy },
        ],
        [
          {
            cmd: 'paste_here',
            label: clipboard ? `粘贴到此处（${clipboard.items.length} 项）` : '粘贴到此处',
            icon: 'Files',
            shortcut: 'Ctrl+V',
            disabled: !clipboard || isSearching || busy,
            hidden: !clipboard || isSearching,
          },
        ],
        [
          { cmd: 'delete', label: '删除', icon: 'Delete', danger: true, shortcut: 'Del', disabled: busy },
        ],
      ],
    }
  }

  // 单行：普通文件
  const sub = `${fileKindLabel(row?.name)} · ${fmtSize(row?.size)}`
  return {
    header: {
      iconName: rowIconName(row),
      iconClass: rowIconClass(row),
      title: row?.name || '',
      sub,
    },
    groups: [
      [
        { cmd: 'show_detail', label: '查看文件详情', icon: 'InfoFilled', primary: true },
        {
          cmd: 'locate_parent',
          label: '进入所在目录',
          icon: 'Back',
          hidden: !isSearching || !row?.parent_id,
        },
      ],
      [
        { cmd: 'copy_name', label: '复制文件名', icon: 'Document' },
      ],
      [
        { cmd: 'move_to', label: '移动到…', icon: 'Files', disabled: busy },
        { cmd: 'copy', label: '复制', icon: 'DocumentCopy', shortcut: 'Ctrl+C' },
        { cmd: 'cut', label: '剪切', icon: 'DocumentCopy', shortcut: 'Ctrl+X' },
        { cmd: 'rename', label: '重命名', icon: 'EditPen', shortcut: 'F2', disabled: busy },
      ],
      [
        {
          cmd: 'paste_here',
          label: clipboard ? `粘贴到此处（${clipboard.items.length} 项）` : '粘贴到此处',
          icon: 'Files',
          shortcut: 'Ctrl+V',
          disabled: !clipboard || isSearching || busy,
          hidden: !clipboard || isSearching,
        },
      ],
      [
        { cmd: 'delete', label: '删除', icon: 'Delete', danger: true, shortcut: 'Del', disabled: busy },
      ],
    ],
  }
}
