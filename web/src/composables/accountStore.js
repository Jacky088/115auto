import { computed, ref } from 'vue'
import { api } from '../api'

const STORAGE_KEY = 'active_account_id'

function _readStoredId() {
  try {
    const raw = localStorage.getItem(STORAGE_KEY)
    const n = Number(raw)
    return Number.isInteger(n) && n > 0 ? n : null
  } catch {
    return null
  }
}

function _writeStoredId(id) {
  try {
    if (id) {
      localStorage.setItem(STORAGE_KEY, String(id))
    } else {
      localStorage.removeItem(STORAGE_KEY)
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
  loadingAccounts.value = true
  try {
    const { data } = await api.get('/api/accounts')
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
    loadingAccounts.value = false
  }
}

function switchAccount(id) {
  const n = Number(id)
  if (!Number.isInteger(n) || n <= 0) return false
  if (currentAccountId.value === n) return false
  currentAccountId.value = n
  _writeStoredId(n)
  workspaceVersion.value += 1
  return true
}

export function useAccountStore() {
  return {
    accounts,
    currentAccountId,
    defaultAccountId,
    currentAccount,
    loadingAccounts,
    workspaceVersion,
    loadAccounts,
    switchAccount,
  }
}
