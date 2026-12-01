/**
 * 全局截断文案自适应气泡提示（不改动任何现有布局）：
 * 1. 自动检测单行 `text-overflow: ellipsis`（scrollWidth > clientWidth）与多行 `-webkit-line-clamp`（scrollHeight > clientHeight）截断元素；
 * 2. 桌面端鼠标悬停自动弹出深色气泡展示完整文案，移出即关闭；
 * 3. 移动端（无 hover / 触屏）点击截断文案弹出气泡，再次点击或点击空白/滚动即关闭。
 */
export function installEllipsisTooltips() {
  if (typeof window === 'undefined' || typeof document === 'undefined') return
  if (window.__ellipsisTooltipsInstalled) return
  window.__ellipsisTooltipsInstalled = true

  const popper = document.createElement('div')
  popper.className = 'global-ellipsis-popper el-popper is-dark'
  popper.setAttribute('role', 'tooltip')
  popper.setAttribute('aria-hidden', 'true')
  popper.style.display = 'none'

  const textEl = document.createElement('span')
  textEl.className = 'global-ellipsis-text'
  popper.appendChild(textEl)
  document.body.appendChild(popper)

  let activeEl = null
  let openMode = '' // 'hover' | 'tap'

  const hide = () => {
    if (!activeEl && popper.style.display === 'none') return
    activeEl = null
    openMode = ''
    popper.style.display = 'none'
    popper.setAttribute('aria-hidden', 'true')
  }

  const show = ({ el, text }, mode) => {
    activeEl = el
    openMode = mode
    textEl.textContent = text
    popper.style.visibility = 'hidden'
    popper.style.display = 'block'
    popper.setAttribute('aria-hidden', 'false')

    const er = el.getBoundingClientRect()
    const pr = popper.getBoundingClientRect()
    const margin = 12

    let left = er.left + er.width / 2 - pr.width / 2
    left = Math.max(margin, Math.min(left, window.innerWidth - pr.width - margin))

    let top = er.top - pr.height - 8
    if (top < margin) {
      top = er.bottom + 8
    }
    if (top + pr.height > window.innerHeight - margin) {
      top = Math.max(margin, window.innerHeight - pr.height - margin)
    }

    popper.style.left = `${Math.round(left)}px`
    popper.style.top = `${Math.round(top)}px`
    popper.style.visibility = 'visible'
  }

  const findTruncatedElement = (start) => {
    if (activeEl && !activeEl.isConnected) hide()
    let el = start
    for (let depth = 0; el && el !== document.body && depth < 5; depth += 1, el = el.parentElement) {
      if (el.nodeType !== 1) continue
      if (el.closest('.global-ellipsis-popper, .el-popper')) return null
      if (el.hasAttribute('aria-describedby')) return null

      const cs = window.getComputedStyle(el)
      const isSingleLine = cs.textOverflow === 'ellipsis' && el.scrollWidth > el.clientWidth + 1
      const isMultiLine = cs.display === '-webkit-box'
        && (cs.overflow === 'hidden' || cs.overflowY === 'hidden')
        && el.scrollHeight > el.clientHeight + 2

      if (isSingleLine || isMultiLine) {
        const text = (el.getAttribute('data-full-tip') || el.innerText || el.textContent || '').trim()
        if (text) return { el, text }
      }
    }
    return null
  }

  document.addEventListener('pointerover', (e) => {
    if (e.pointerType !== 'mouse') return
    const hit = findTruncatedElement(e.target)
    if (hit) {
      if (activeEl !== hit.el || openMode !== 'hover') show(hit, 'hover')
    } else if (openMode === 'hover') {
      hide()
    }
  })

  document.addEventListener('pointerout', (e) => {
    if (e.pointerType !== 'mouse' || openMode !== 'hover' || !activeEl) return
    if (!e.relatedTarget || !activeEl.contains(e.relatedTarget)) {
      hide()
    }
  })

  document.addEventListener('click', (e) => {
    const isTouch = (e.pointerType && e.pointerType !== 'mouse')
      || window.matchMedia?.('(hover: none)')?.matches
    if (!isTouch) {
      if (openMode === 'tap' && activeEl && !activeEl.contains(e.target)) hide()
      return
    }
    const hit = findTruncatedElement(e.target)
    if (hit) {
      if (activeEl === hit.el && openMode === 'tap') {
        hide()
      } else {
        show(hit, 'tap')
      }
    } else if (openMode === 'tap') {
      hide()
    }
  })

  window.addEventListener('scroll', hide, { capture: true, passive: true })
  window.addEventListener('resize', hide, { passive: true })
  document.addEventListener('keydown', (e) => {
    if (e.key === 'Escape') hide()
  })
}
