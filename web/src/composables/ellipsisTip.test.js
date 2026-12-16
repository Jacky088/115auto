import { describe, it, expect, beforeEach, vi } from 'vitest'
import { installEllipsisTooltips } from './ellipsisTip'

const POPPER_SELECTOR = '.global-ellipsis-popper'
const SINGLE_LINE_STYLE = {
  textOverflow: 'ellipsis',
  display: 'block',
  overflow: 'visible',
  overflowY: 'visible',
}

function clearBox(el, { sw = 0, cw = 0, sh = 0, ch = 0 } = {}) {
  Object.defineProperties(el, {
    scrollWidth: { value: sw, configurable: true },
    clientWidth: { value: cw, configurable: true },
    scrollHeight: { value: sh, configurable: true },
    clientHeight: { value: ch, configurable: true },
  })
  return el
}

function firePointer(target, type = 'pointerover', pointerType = 'mouse', relatedTarget = null) {
  const ev = new Event(type, { bubbles: true })
  Object.defineProperty(ev, 'pointerType', { value: pointerType })
  Object.defineProperty(ev, 'relatedTarget', { value: relatedTarget })
  target.dispatchEvent(ev)
}

function popper() {
  return document.querySelector(POPPER_SELECTOR)
}

function appendTruncatedSingleLine(text, fullTip) {
  const el = document.createElement('span')
  el.textContent = text
  if (fullTip) el.setAttribute('data-full-tip', fullTip)
  clearBox(el, { sw: 200, cw: 100 })
  document.body.appendChild(el)
  return el
}

describe('installEllipsisTooltips', () => {
  beforeEach(() => {
    document.body.replaceChildren()
    delete window.__ellipsisTooltipsInstalled
    installEllipsisTooltips()
  })

  it('重复安装只创建唯一气泡容器', () => {
    installEllipsisTooltips()
    installEllipsisTooltips()
    expect(document.querySelectorAll(POPPER_SELECTOR)).toHaveLength(1)
  })

  it('桌面端悬停单行截断文案时展示 data-full-tip 完整文案，移出即关闭', () => {
    vi.spyOn(window, 'getComputedStyle').mockReturnValue(SINGLE_LINE_STYLE)
    const el = appendTruncatedSingleLine('被截断的标题', '完整提示文案')
    const tip = popper()

    firePointer(el)
    expect(tip.style.display).toBe('block')
    expect(tip.textContent).toBe('完整提示文案')
    expect(tip.getAttribute('aria-hidden')).toBe('false')

    firePointer(el, 'pointerout', 'mouse', null)
    expect(tip.style.display).toBe('none')
  })

  it('多行 -webkit-line-clamp 截断文案也可识别', () => {
    vi.spyOn(window, 'getComputedStyle').mockReturnValue({
      textOverflow: 'clip',
      display: '-webkit-box',
      overflow: 'hidden',
      overflowY: 'hidden',
    })
    const el = document.createElement('div')
    el.textContent = '多行截断的完整描述'
    clearBox(el, { sh: 90, ch: 40 })
    document.body.appendChild(el)

    firePointer(el)
    expect(popper().style.display).toBe('block')
    expect(popper().textContent).toBe('多行截断的完整描述')
  })

  it('未发生实际截断时不弹气泡', () => {
    vi.spyOn(window, 'getComputedStyle').mockReturnValue(SINGLE_LINE_STYLE)
    const el = document.createElement('span')
    el.textContent = '刚好放得下'
    clearBox(el, { sw: 100, cw: 100 })
    document.body.appendChild(el)

    firePointer(el)
    expect(popper().style.display).toBe('none')
  })

  it('跳过带 aria-describedby 的元素（避免与 Element Plus 自带气泡冲突）', () => {
    vi.spyOn(window, 'getComputedStyle').mockReturnValue(SINGLE_LINE_STYLE)
    const el = appendTruncatedSingleLine('带气泡的文案')
    el.setAttribute('aria-describedby', 'el-tooltip-1')

    firePointer(el)
    expect(popper().style.display).toBe('none')
  })

  it('跳过 Element Plus 弹层内部的元素', () => {
    vi.spyOn(window, 'getComputedStyle').mockReturnValue(SINGLE_LINE_STYLE)
    const wrap = document.createElement('div')
    wrap.className = 'el-popper'
    const el = document.createElement('span')
    el.textContent = '弹层内文案'
    clearBox(el, { sw: 200, cw: 100 })
    wrap.appendChild(el)
    document.body.appendChild(wrap)

    firePointer(el)
    expect(popper().style.display).toBe('none')
  })

  it('触屏点击展开、再次点击收起', () => {
    vi.spyOn(window, 'getComputedStyle').mockReturnValue(SINGLE_LINE_STYLE)
    const el = appendTruncatedSingleLine('移动端文案')

    firePointer(el, 'click', 'touch')
    expect(popper().style.display).toBe('block')

    firePointer(el, 'click', 'touch')
    expect(popper().style.display).toBe('none')
  })

  it('按 Escape 关闭气泡', () => {
    vi.spyOn(window, 'getComputedStyle').mockReturnValue(SINGLE_LINE_STYLE)
    const el = appendTruncatedSingleLine('键盘关闭')

    firePointer(el)
    expect(popper().style.display).toBe('block')

    document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape' }))
    expect(popper().style.display).toBe('none')
  })
})
