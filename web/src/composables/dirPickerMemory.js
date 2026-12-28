import { getActiveAccountId } from './accountStore'

/**
 * 目录选择弹窗的本地记忆（按「场景 + 当前 115 工作区」隔离，仅存 localStorage，不发起任何请求）。
 * 记录内容：上次确认的目录面包屑（name + id）、排序方式、最近确认过的目录（最多 4 个）。
 */
const PREFIX = 'sa_dir_picker_v1'
const MAX_RECENT = 4

export function dirPickerStorageKey(memoryKey = 'default') {
  let accountId = 1
  try {
    const id = Number(getActiveAccountId())
    if (Number.isInteger(id) && id > 0) accountId = id
  } catch {
    // 账户状态不可用时回退默认工作区
  }
  return `${PREFIX}:${accountId}:${memoryKey || 'default'}`
}

const emptyMemory = () => ({ remember: true, sortBy: 'default', names: [], ids: [], recent: [] })

const sanitizePath = (names, ids) => {
  if (!Array.isArray(names) || !Array.isArray(ids) || !names.length || names.length !== ids.length) return null
  if (String(names[0]) !== '根目录') return null
  const outNames = names.map((n) => String(n || '').trim())
  const outIds = ids.map((i) => String(i ?? '0'))
  if (outNames.some((n) => !n) || outIds.some((i) => !i)) return null
  return { names: outNames, ids: outIds }
}

export function loadDirPickerMemory(memoryKey) {
  const base = emptyMemory()
  if (typeof localStorage === 'undefined') return base
  try {
    const raw = localStorage.getItem(dirPickerStorageKey(memoryKey))
    if (!raw) return base
    const data = JSON.parse(raw)
    if (!data || typeof data !== 'object') return base
    base.remember = data.remember !== false
    if (typeof data.sortBy === 'string' && data.sortBy) base.sortBy = data.sortBy
    const path = sanitizePath(data.names, data.ids)
    if (path) {
      base.names = path.names
      base.ids = path.ids
    }
    if (Array.isArray(data.recent)) {
      const seen = new Set()
      const list = []
      for (const item of data.recent) {
        const p = sanitizePath(item?.names, item?.ids)
        if (!p || p.names.length <= 1) continue
        const key = p.names.join('/')
        if (seen.has(key)) continue
        seen.add(key)
        list.push(p)
        if (list.length >= MAX_RECENT) break
      }
      base.recent = list
    }
    return base
  } catch {
    return base
  }
}

export function saveDirPickerMemory(memoryKey, data = {}) {
  if (typeof localStorage === 'undefined') return
  const path = sanitizePath(data.names, data.ids)
  const recent = []
  if (Array.isArray(data.recent)) {
    const seen = new Set()
    for (const item of data.recent) {
      const p = sanitizePath(item?.names, item?.ids)
      if (!p || p.names.length <= 1) continue
      const key = p.names.join('/')
      if (seen.has(key)) continue
      seen.add(key)
      recent.push(p)
      if (recent.length >= MAX_RECENT) break
    }
  }
  const payload = {
    remember: data.remember !== false,
    sortBy: typeof data.sortBy === 'string' && data.sortBy ? data.sortBy : 'default',
    names: path ? path.names : [],
    ids: path ? path.ids : [],
    recent,
  }
  try {
    localStorage.setItem(dirPickerStorageKey(memoryKey), JSON.stringify(payload))
  } catch {
    // 存储受限或隐私模式时静默忽略
  }
}

export function clearDirPickerMemory(memoryKey) {
  if (typeof localStorage === 'undefined') return
  try {
    localStorage.removeItem(dirPickerStorageKey(memoryKey))
  } catch {
    // 忽略存储异常
  }
}
