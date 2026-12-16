import { describe, it, expect, beforeEach, vi } from 'vitest'

const { confirm, alert } = vi.hoisted(() => ({ confirm: vi.fn(), alert: vi.fn() }))

vi.mock('element-plus', () => ({ ElMessageBox: { confirm, alert } }))

import { confirmAction, alertWarning } from './confirmDialog'

describe('confirmAction', () => {
  beforeEach(() => {
    confirm.mockReset()
    alert.mockReset()
  })

  it('标题包含删除类关键词时自动使用红色危险按钮', async () => {
    confirm.mockResolvedValue('confirm')
    const ok = await confirmAction({ title: '确认删除该任务？' })

    expect(ok).toBe(true)
    expect(confirm).toHaveBeenCalledTimes(1)
    const [message, title, opts] = confirm.mock.calls[0]
    expect(message).toBe('确认删除该任务？')
    expect(title).toBe('确认操作')
    expect(opts.confirmButtonType).toBe('danger')
    expect(opts.confirmButtonClass).toContain('el-button--danger')
  })

  it('确认按钮文案包含清空类关键词时同样标记为危险', async () => {
    confirm.mockResolvedValue('confirm')
    await confirmAction({ title: '操作确认', confirmText: '立即清空' })

    const [, , opts] = confirm.mock.calls[0]
    expect(opts.confirmButtonType).toBe('danger')
  })

  it('普通保存确认使用主色按钮且不附加危险样式类', async () => {
    confirm.mockResolvedValue('confirm')
    await confirmAction({ title: '保存设置', message: '确认保存？', confirmText: '保存' })

    const [message, title, opts] = confirm.mock.calls[0]
    expect(message).toBe('确认保存？')
    expect(title).toBe('保存设置')
    expect(opts.confirmButtonType).toBe('primary')
    expect(opts.confirmButtonClass).toBe('')
  })

  it('显式 danger=false 可覆盖标题中的危险关键词', async () => {
    confirm.mockResolvedValue('confirm')
    await confirmAction({ title: '确认删除？', danger: false })

    const [, , opts] = confirm.mock.calls[0]
    expect(opts.confirmButtonType).toBe('primary')
  })

  it('type=danger 时弹窗与按钮均为危险态', async () => {
    confirm.mockResolvedValue('confirm')
    await confirmAction({ title: '异常操作', type: 'danger' })

    const [, , opts] = confirm.mock.calls[0]
    expect(opts.type).toBe('danger')
    expect(opts.confirmButtonType).toBe('danger')
  })

  it('用户取消时返回 false 且不抛出异常', async () => {
    confirm.mockRejectedValue(new Error('cancel'))
    await expect(confirmAction({ title: '确认操作' })).resolves.toBe(false)
  })
})

describe('alertWarning', () => {
  beforeEach(() => {
    confirm.mockReset()
    alert.mockReset()
  })

  it('以醒目弹窗展示阻塞性提示', async () => {
    alert.mockResolvedValue('confirm')
    await alertWarning({ title: '无法转存', message: '请先配置 Cookie' })

    expect(alert).toHaveBeenCalledWith('请先配置 Cookie', '无法转存', expect.objectContaining({
      type: 'warning',
      confirmButtonText: '我知道了',
      confirmButtonType: 'primary',
    }))
  })

  it('未传 message 时以标题作为正文', async () => {
    alert.mockResolvedValue('confirm')
    await alertWarning({ title: '参数不合规' })

    expect(alert).toHaveBeenCalledWith('参数不合规', '提示', expect.objectContaining({
      confirmButtonText: '我知道了',
    }))
  })

  it('关闭弹窗时不抛出异常', async () => {
    alert.mockRejectedValue(new Error('close'))
    await expect(alertWarning({ title: '提示' })).resolves.toBeUndefined()
  })
})
