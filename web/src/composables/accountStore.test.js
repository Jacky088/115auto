import { describe, it, expect, beforeEach, vi } from 'vitest'

const { get } = vi.hoisted(() => ({ get: vi.fn() }))

vi.mock('../api', () => ({ api: { get } }))

/** 重新导入模块以拿到干净的模块级状态（accounts / currentAccountId 等为单例 ref） */
async function loadStore() {
  vi.resetModules()
  const mod = await import('./accountStore')
  return mod.useAccountStore()
}

const ACCOUNTS_RESPONSE = {
  data: {
    accounts: [
      { id: 1, name: '主账户' },
      { id: 3, name: '备用账户' },
    ],
    default_account_id: 3,
  },
}

describe('accountStore', () => {
  beforeEach(() => {
    localStorage.clear()
    get.mockReset()
  })

  it('从 localStorage 恢复有效的当前账户 ID', async () => {
    localStorage.setItem('active_account_id', '5')
    const store = await loadStore()
    expect(store.currentAccountId.value).toBe(5)
  })

  it('localStorage 中的非法值回退为 1', async () => {
    localStorage.setItem('active_account_id', 'abc')
    const store = await loadStore()
    expect(store.currentAccountId.value).toBe(1)
  })

  it('switchAccount 接受正整数并持久化、递增工作区版本', async () => {
    const store = await loadStore()
    expect(store.workspaceVersion.value).toBe(0)

    expect(store.switchAccount(3)).toBe(true)
    expect(store.currentAccountId.value).toBe(3)
    expect(localStorage.getItem('active_account_id')).toBe('3')
    expect(store.workspaceVersion.value).toBe(1)
  })

  it('switchAccount 对相同 ID 或非法入参返回 false 且不改变状态', async () => {
    const store = await loadStore()

    expect(store.switchAccount(1)).toBe(false)
    expect(store.switchAccount(0)).toBe(false)
    expect(store.switchAccount(-2)).toBe(false)
    expect(store.switchAccount(1.5)).toBe(false)
    expect(store.switchAccount('abc')).toBe(false)

    expect(store.currentAccountId.value).toBe(1)
    expect(store.workspaceVersion.value).toBe(0)
  })

  it('loadAccounts 加载账户列表并保留有效选择', async () => {
    localStorage.setItem('active_account_id', '1')
    const store = await loadStore()
    get.mockResolvedValue(ACCOUNTS_RESPONSE)

    await store.loadAccounts()

    expect(get).toHaveBeenCalledWith('/api/accounts')
    expect(store.accounts.value).toHaveLength(2)
    expect(store.defaultAccountId.value).toBe(3)
    expect(store.currentAccountId.value).toBe(1)
    expect(store.loadingAccounts.value).toBe(false)
    expect(store.currentAccount.value.id).toBe(1)
  })

  it('loadAccounts 修复失效选择（回退默认账户并递增版本）', async () => {
    localStorage.setItem('active_account_id', '99')
    const store = await loadStore()
    expect(store.currentAccountId.value).toBe(99)
    get.mockResolvedValue(ACCOUNTS_RESPONSE)

    await store.loadAccounts()

    expect(store.currentAccountId.value).toBe(3)
    expect(store.workspaceVersion.value).toBe(1)
    expect(localStorage.getItem('active_account_id')).toBe('3')
    expect(store.currentAccount.value.id).toBe(3)
  })

  it('账户列表为空时保持当前选择且 currentAccount 为 null', async () => {
    const store = await loadStore()
    get.mockResolvedValue({ data: { accounts: [], default_account_id: 1 } })

    await store.loadAccounts()

    expect(store.accounts.value).toEqual([])
    expect(store.currentAccountId.value).toBe(1)
    expect(store.currentAccount.value).toBeNull()
    expect(store.loadingAccounts.value).toBe(false)
  })
})
