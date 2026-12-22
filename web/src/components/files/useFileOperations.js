import { h, ref } from 'vue'
import { ElMessage } from 'element-plus'
import { api, errMsg, saveOk } from '../../api'
import { alertWarning, confirmAction } from '../../composables/confirmDialog'

const shortLabel = (name, max = 36) => {
  const s = String(name || '')
  return s.length > max ? `${s.slice(0, max)}…` : s
}

const singleItemText = (row) => `${row?.is_dir ? '文件夹' : '文件'}「${shortLabel(row?.name)}」`

const describeItems = (rows) => {
  if (!rows || !rows.length) return '0 项'
  if (rows.length === 1) return singleItemText(rows[0])
  return `「${shortLabel(rows[0]?.name, 22)}」等 ${rows.length} 项`
}

const buildFileListVNode = (rows, noteText, maxShow = 5) => {
  const shown = rows.slice(0, maxShow)
  const rest = rows.length - shown.length
  const listChildren = shown.map((r) => h('div', { class: 'confirm-file-row', key: r.id }, [
    h('span', { class: ['confirm-file-kind', { 'is-dir': r.is_dir }] }, r.is_dir ? '[文件夹]' : '[文件]'),
    h('span', String(r.name || '')),
  ]))
  if (rest > 0) {
    listChildren.push(h('div', { class: 'confirm-file-more' }, `… 等共 ${rows.length} 项`))
  }
  return h('div', { class: 'confirm-file-summary' }, [
    h('div', { class: 'confirm-file-list' }, listChildren),
    noteText ? h('div', { class: 'confirm-file-note' }, noteText) : null,
  ])
}

export function useFileOperations({
  cid,
  path,
  currentName,
  isSearching,
  selected,
  clearSelection,
  load,
  clearLocalDirStats,
}) {
  const busy = ref(false)
  const clipboard = ref(null)
  const movePickerVisible = ref(false)
  const moveTargets = ref([])

  const copyRows = (rows) => {
    if (busy.value || !rows.length) return
    clipboard.value = {
      mode: 'copy',
      items: rows.map((r) => ({ id: String(r.id), name: r.name, is_dir: r.is_dir, parent_id: String(r.parent_id || cid.value) })),
    }
    ElMessage.success(`已复制${describeItems(rows)}，进入目标目录后可点击底部「粘贴」`)
  }

  const cutRows = (rows) => {
    if (busy.value || !rows.length) return
    clipboard.value = {
      mode: 'move',
      items: rows.map((r) => ({ id: String(r.id), name: r.name, is_dir: r.is_dir, parent_id: String(r.parent_id || cid.value) })),
    }
    ElMessage.success(`已剪切${describeItems(rows)}，进入目标目录后可点击底部「粘贴」`)
  }

  const copySelected = () => copyRows(selected.value)
  const cutSelected = () => cutRows(selected.value)

  const openMovePicker = (rows) => {
    if (busy.value || !rows || !rows.length) return
    moveTargets.value = rows.map((r) => ({ id: String(r.id), name: r.name, is_dir: r.is_dir, parent_id: String(r.parent_id || cid.value) }))
    movePickerVisible.value = true
  }

  const onMoveTargetPicked = async (node) => {
    if (busy.value || !node || !moveTargets.value.length) return
    const targetCid = String(node.cid ?? '0')
    const targets = [...moveTargets.value]
    const ids = targets.map((i) => i.id).filter(Boolean)
    if (!ids.length) return
    const ancestorIds = new Set([targetCid, ...((node.ancestorIds || []).map(String))])
    if (targets.some((i) => i.is_dir && ancestorIds.has(String(i.id)))) {
      alertWarning({ title: '操作无效', message: '不能将目录移动到其自身或其子目录内部' })
      return
    }
    if (targets.every((i) => String(i.parent_id) === targetCid)) {
      ElMessage.info('目标目录即当前所在目录，无需移动')
      return
    }
    busy.value = true
    try {
      await api.post('/api/files/move', { ids, target_cid: targetCid })
      saveOk('移动完成', `${describeItems(targets)}已移动到「${node.path || node.name}」`)
      clearSelection?.()
      moveTargets.value = []
      clearLocalDirStats()
      load()
    } catch (e) {
      ElMessage.error(errMsg(e))
    } finally {
      busy.value = false
    }
  }

  const paste = async () => {
    if (busy.value || !clipboard.value || isSearching.value) return
    const clipRef = clipboard.value
    const items = [...clipRef.items]
    const ids = items.map((i) => i.id).filter(Boolean)
    if (!ids.length) return
    const targetCid = String(cid.value)
    const ancestorIds = new Set([targetCid, ...((path?.value || []).map((p) => String(p.id)))])
    if (items.some((i) => i.is_dir && ancestorIds.has(String(i.id)))) {
      alertWarning({ title: '操作无效', message: '不能将目录粘贴到其自身或其子目录内部' })
      return
    }
    const moving = clipRef.mode === 'move'
    if (moving && items.every((i) => String(i.parent_id) === targetCid)) {
      ElMessage.info('目标目录即源文件所在目录，无需移动')
      return
    }
    busy.value = true
    try {
      await api.post(moving ? '/api/files/move' : '/api/files/copy', {
        ids,
        target_cid: targetCid,
      })
      saveOk(
        moving ? '移动完成' : '复制完成',
        `${describeItems(items)}已${moving ? '移动' : '复制'}到「${currentName.value}」`,
      )
      if (moving && clipboard.value === clipRef) clipboard.value = null
      clearSelection?.()
      clearLocalDirStats()
      load()
    } catch (e) {
      ElMessage.error(errMsg(e))
    } finally {
      busy.value = false
    }
  }

  const deleteRows = async (rows) => {
    if (busy.value || !rows.length) return
    const title = rows.length === 1
      ? `删除${singleItemText(rows[0])}？`
      : `删除选中的 ${rows.length} 项内容？`
    const ok = await confirmAction({
      title,
      message: buildFileListVNode(rows, '删除后可在 115 回收站中找回。'),
      confirmText: '删除',
      type: 'danger',
      danger: true,
    })
    if (!ok) return

    const ids = rows.map((r) => String(r.id))
    busy.value = true
    try {
      const { data } = await api.post('/api/files/delete', { ids })
      const desc = rows.length === 1 ? singleItemText(rows[0]) : `${data.count || rows.length} 项内容`
      saveOk('已移入回收站', `${desc}可在回收站还原`)
      if (clipboard.value && clipboard.value.items.some((i) => ids.includes(String(i.id)))) {
        clipboard.value = null
      }
      clearSelection?.()
      clearLocalDirStats()
      load()
    } catch (e) {
      ElMessage.error(errMsg(e))
    } finally {
      busy.value = false
    }
  }

  const deleteSelected = () => deleteRows(selected.value)

  return {
    busy,
    clipboard,
    movePickerVisible,
    moveTargets,
    copyRows,
    cutRows,
    copySelected,
    cutSelected,
    openMovePicker,
    onMoveTargetPicked,
    paste,
    deleteRows,
    deleteSelected,
  }
}
