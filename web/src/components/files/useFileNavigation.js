import { computed, reactive, ref } from 'vue'
import { ElMessage } from 'element-plus'
import { api, errMsg } from '../../api'

/**
 * 115 网盘文件浏览器的目录导航、面包屑路径、目录统计与详情弹窗状态管理。
 */
export function useFileNavigation({
  searchTerm,
  searchScope,
  isSearching,
  page,
  loading,
  resetDirCounts,
  headerRef,
  load,
}) {
  const cid = ref('0')
  const path = ref([{ id: '0', name: '根目录' }])
  const pathFromSearch = ref(false)
  const dirStats = reactive({})
  const dirStatLoading = reactive({})
  const dirNameCache = reactive({ '0': '根目录' })

  const currentName = computed(() => path.value[path.value.length - 1]?.name || '根目录')
  const currentFullPath = computed(() => {
    const segs = path.value.slice(1).map((p) => p.name).filter(Boolean)
    return segs.length ? `/${segs.join('/')}` : '/'
  })
  const itemFullPath = (row) => {
    if (!row) return currentFullPath.value
    if (isSearching.value) {
      return dirStats[String(row.id)]?.full_path || ''
    }
    const base = currentFullPath.value
    return base === '/' ? `/${row.name}` : `${base}/${row.name}`
  }

  let statEpoch = 0
  const clearLocalDirStats = () => {
    statEpoch += 1
    for (const k of Object.keys(dirStats)) delete dirStats[k]
  }

  const calcDirStat = async (row, refresh = false) => {
    if (!row || !row.is_dir || !row.id || String(row.id) === '0') return
    const key = String(row.id)
    if (dirStatLoading[key]) return
    if (Object.values(dirStatLoading).some(Boolean)) {
      ElMessage.info('已有目录正在统计大小，请稍候…')
      return
    }
    const epoch = statEpoch
    dirStatLoading[key] = true
    try {
      const { data } = await api.get('/api/files/stat', {
        params: { cid: key, refresh },
      })
      if (epoch !== statEpoch) return
      dirStats[key] = data
      if (data?.parent_name && row.parent_id) {
        dirNameCache[String(row.parent_id)] = data.parent_name
      }
    } catch (e) {
      if (epoch === statEpoch) ElMessage.error(errMsg(e, '目录大小统计失败'))
    } finally {
      dirStatLoading[key] = false
    }
  }

  const normalizePath = (raw, fallbackName = '') => {
    const list = []
    for (const p of raw || []) {
      const id = String(p.id ?? '')
      const name = String(p.name ?? '')
      if (!id || (id === '0' && list.length)) continue
      if (list.length && list[list.length - 1].id === id) continue
      list.push({ id, name: !name || name === id ? '' : name })
    }
    if (!list.length || list[0].id !== '0') {
      list.unshift({ id: '0', name: '根目录' })
    }
    const last = list[list.length - 1]
    const curName = fallbackName || currentName.value
    if (!last || String(last.id) !== String(cid.value)) {
      if (last && last.name && last.name === curName) {
        last.id = String(cid.value)
      } else {
        list.push({ id: String(cid.value), name: curName })
      }
    } else if (!last.name) {
      last.name = curName
    }
    return list
  }

  const goRoot = () => {
    searchTerm.value = ''
    searchScope.value = 'all'
    page.value = 1
    resetDirCounts()
    cid.value = '0'
    path.value = [{ id: '0', name: '根目录' }]
    pathFromSearch.value = false
    headerRef.value?.resetSearchInput('')
    headerRef.value?.collapseCrumbs()
    load()
  }

  const clearSearch = () => {
    searchTerm.value = ''
    page.value = 1
    resetDirCounts()
    headerRef.value?.resetSearchInput('')
    load()
  }

  const goHome = () => {
    if (isSearching.value) clearSearch()
    else goRoot()
  }

  const goPath = (index) => {
    if (index === path.value.length - 1) return
    const node = path.value[index]
    if (!node || !node.id) return
    searchTerm.value = ''
    page.value = 1
    resetDirCounts()
    cid.value = String(node.id)
    if (cid.value === '0') searchScope.value = 'all'
    path.value = path.value.slice(0, index + 1)
    pathFromSearch.value = false
    headerRef.value?.resetSearchInput('')
    headerRef.value?.collapseCrumbs()
    load()
  }

  const goParent = () => {
    if (isSearching.value || path.value.length <= 1) return
    goPath(path.value.length - 2)
  }

  const openBookmark = (bm) => {
    if (!bm || !bm.id) return
    searchTerm.value = ''
    page.value = 1
    resetDirCounts()
    cid.value = String(bm.id)
    path.value = [{ id: '0', name: '根目录' }, { id: String(bm.id), name: bm.name }]
    pathFromSearch.value = true
    headerRef.value?.resetSearchInput('')
    headerRef.value?.collapseCrumbs()
    load()
  }

  const openDir = (row) => {
    if (!row || !row.is_dir) return
    const targetId = String(row.id)
    if (loading.value && targetId === String(cid.value)) return
    const wasSearching = isSearching.value
    searchTerm.value = ''
    page.value = 1
    resetDirCounts()
    cid.value = targetId
    const existing = path.value.findIndex((p) => String(p.id) === targetId)
    if (existing >= 0) {
      path.value = path.value.slice(0, existing + 1)
    } else if (wasSearching) {
      path.value = [{ id: '0', name: '根目录' }, { id: targetId, name: row.name }]
      pathFromSearch.value = true
    } else {
      path.value = [...path.value, { id: targetId, name: row.name }]
    }
    headerRef.value?.resetSearchInput('')
    headerRef.value?.collapseCrumbs()
    load()
  }

  const detailVisible = ref(false)
  const detailRow = ref(null)

  const locateParentDir = (row) => {
    if (!row || !row.parent_id) return
    const pid = String(row.parent_id)
    detailVisible.value = false
    if (pid === '0') {
      goRoot()
      return
    }
    searchTerm.value = ''
    page.value = 1
    resetDirCounts()
    cid.value = pid
    const pName = dirNameCache[pid] || dirStats[String(row.id)]?.parent_name || pid
    path.value = [{ id: '0', name: '根目录' }, { id: pid, name: pName }]
    pathFromSearch.value = true
    headerRef.value?.resetSearchInput('')
    headerRef.value?.collapseCrumbs()
    load()
  }

  const detailParentName = computed(() => {
    const row = detailRow.value
    if (!row || !row.parent_id) return ''
    const pid = String(row.parent_id)
    if (pid === '0') return '根目录'
    if (!isSearching.value && String(cid.value) === pid) return currentName.value
    const st = dirStats[String(row.id)]
    if (st?.parent_name) return st.parent_name
    return dirNameCache[pid] || ''
  })

  const detailFullPath = computed(() => {
    const row = detailRow.value
    if (!row) return ''
    if (!isSearching.value) return itemFullPath(row)
    return dirStats[String(row.id)]?.full_path || ''
  })

  const fetchParentName = async (pid) => {
    const key = String(pid || '')
    if (!key || key === '0' || dirNameCache[key]) return
    try {
      const { data } = await api.get('/api/files/name', { params: { cid: key } })
      if (data?.name) dirNameCache[key] = data.name
    } catch { /* 容错回退 */ }
  }

  const showDetail = (row) => {
    detailRow.value = row
    detailVisible.value = true
    if (row?.is_dir) {
      if (!dirStats[String(row.id)]) {
        calcDirStat(row).then(() => {
          if (detailRow.value && String(detailRow.value.id) === String(row.id)
              && isSearching.value && !detailParentName.value && row?.parent_id && String(row.parent_id) !== '0') {
            fetchParentName(row.parent_id)
          }
        })
      } else if (isSearching.value && !detailParentName.value && row?.parent_id && String(row.parent_id) !== '0') {
        fetchParentName(row.parent_id)
      }
    } else if (isSearching.value && row?.parent_id && String(row.parent_id) !== '0') {
      fetchParentName(row.parent_id)
    }
  }

  return {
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
    goRoot,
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
  }
}
