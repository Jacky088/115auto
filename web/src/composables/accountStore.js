import { computed, ref } from 'vue'
import { api } from '../api'

const STORAGE_KEY = 'active_account_id'

function _parsePositiveInt(raw) {
  const n = Number(raw)
  return Number.isInteger(n) && n > 0 ? n : null
}

function _readStoredId() {
  try {
    // 优先读取当前标签页独享的 sessionStorage，防止多标签页同时操作不同工作区时互相覆盖
    const tabRaw = typeof sessionStorage !== 'undefined' ? sessionStorage.getItem(STORAGE_KEY) : null
    const tabId = _parsePositiveInt(tabRaw)
    if (tabId !== null) return tabId
    // 新开标签页首次加载时，沿用 localStorage 中上次活跃的工作区作为初始种子
    const raw = typeof localStorage !== 'undefined' ? localStorage.getItem(STORAGE_KEY) : null
    return _parsePositiveInt(raw)
  } catch {
    return null
  }
}

function _writeStoredId(id) {
  try {
    if (id) {
      if (typeof sessionStorage !== 'undefined') {
        sessionStorage.setItem(STORAGE_KEY, String(id))
      }
      if (typeof localStorage !== 'undefined') {
        localStorage.setItem(STORAGE_KEY, String(id))
      }
    } else {
      if (typeof sessionStorage !== 'undefined') {
        sessionStorage.removeItem(STORAGE_KEY)
      }
      if (typeof localStorage !== 'undefined') {
        localStorage.removeItem(STORAGE_KEY)
      }
    }
  } catch {
    // ignore storage quota errors
  }
}

const accounts = ref([])
const defaultAccountId = ref(1)
const currentAccountId = ref(_readStoredId() || 1)
const loadingAccounts = ref(false)
const workspaceVersion = ref(0)
let loadSeq = 0

/** 供 axios 请求拦截器读取内存单源真相，确保界面展示工作区与 X-Account-Id 绝对一致 */
export function getActiveAccountId() {
  return currentAccountId.value
}

const currentAccount = computed(() => {
  const list = accounts.value
  return (
    list.find((a) => a.id === currentAccountId.value) ||
    list.find((a) => a.id === defaultAccountId.value) ||
    list[0] ||
    null
  )
})

async function loadAccounts() {
  const seq = ++loadSeq
  loadingAccounts.value = true
  try {
    const { data } = await api.get('/api/accounts')
    if (seq !== loadSeq) return
    const list = Array.isArray(data?.accounts) ? data.accounts : []
    accounts.value = list
    defaultAccountId.value = data?.default_account_id || 1
    const valid = list.some((a) => a.id === currentAccountId.value)
    if (!valid && list.length > 0) {
      const fallback = defaultAccountId.value || list[0].id
      if (currentAccountId.value !== fallback) {
        currentAccountId.value = fallback
        workspaceVersion.value += 1
      }
      _writeStoredId(fallback)
    } else if (valid) {
      _writeStoredId(currentAccountId.value)
    }
  } finally {
    if (seq === loadSeq) {
      loadingAccounts.value = false
    }
  }
}

function switchAccount(id) {
  const n = Number(id)
  if (!Number.isInteger(n) || n <= 0) return false
  if (currentAccountId.value === n) return false
  loadSeq += 1
  loadingAccounts.value = false
  currentAccountId.value = n
  _writeStoredId(n)
  workspaceVersion.value += 1
  return true
}

export function resetAccountStore() {
  loadSeq += 1
  loadingAccounts.value = false
  accounts.value = []
  defaultAccountId.value = 1
  currentAccountId.value = 1
  workspaceVersion.value += 1
  _writeStoredId(null)
}

export function useAccountStore() {
  return {
    accounts,
    currentAccountId,
    defaultAccountId,
    currentAccount,
    loadingAccounts,
    workspaceVersion,
    getActiveAccountId,
    loadAccounts,
    switchAccount,
    resetAccountStore,
  }
}
