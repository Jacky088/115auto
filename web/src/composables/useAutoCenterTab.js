import { nextTick } from 'vue'

/**
 * 将横向滚动容器中的激活项平滑居中（仅修改容器自身 scrollLeft，绝不触发外层页面滚动）。
 */
export function centerScrollItem(scrollEl, itemEl, smooth = true) {
  if (!scrollEl || !itemEl) return
  if (scrollEl.scrollWidth <= scrollEl.clientWidth + 1) return

  const wrapRect = scrollEl.getBoundingClientRect()
  const itemRect = itemEl.getBoundingClientRect()
  if (!wrapRect.width || !itemRect.width) return

  const delta = (itemRect.left - wrapRect.left) - (wrapRect.width - itemRect.width) / 2
  const maxScroll = Math.max(0, scrollEl.scrollWidth - scrollEl.clientWidth)
  const targetLeft = Math.max(0, Math.min(maxScroll, scrollEl.scrollLeft + delta))

  if (Math.abs(targetLeft - scrollEl.scrollLeft) < 2) return
  if (typeof scrollEl.scrollTo === 'function') {
    scrollEl.scrollTo({ left: targetLeft, behavior: smooth ? 'smooth' : 'auto' })
  } else {
    scrollEl.scrollLeft = targetLeft
  }
}

/**
 * 居中 Element Plus <el-tabs> 内部当前激活的标签项。
 */
export function centerActiveElTab(rootEl, smooth = true) {
  if (!rootEl || typeof rootEl.querySelectorAll !== 'function') return
  const tabsList = rootEl.classList?.contains('el-tabs')
    ? [rootEl]
    : Array.from(rootEl.querySelectorAll('.el-tabs'))

  for (const tabsEl of tabsList) {
    const scrollEl = tabsEl.querySelector('.el-tabs__nav-scroll')
    const activeEl = tabsEl.querySelector('.el-tabs__item.is-active')
    if (scrollEl && activeEl) {
      centerScrollItem(scrollEl, activeEl, smooth)
    }
  }
}

/**
 * 在 DOM 更新与浏览器完成一帧布局后执行居中（兼容异步挂载与过渡动画）。
 */
export function scheduleCenterElTab(getRoot, smooth = true) {
  nextTick(() => {
    const run = () => {
      const el = typeof getRoot === 'function' ? getRoot() : getRoot
      if (el) centerActiveElTab(el, smooth)
    }
    if (typeof window !== 'undefined' && typeof window.requestAnimationFrame === 'function') {
      window.requestAnimationFrame(() => window.requestAnimationFrame(run))
    } else {
      run()
    }
  })
}
