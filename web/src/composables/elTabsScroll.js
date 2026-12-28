/**
 * 胶囊页签横滑增强（全局安装一次）：
 * 1) 屏蔽 Element Plus 自带的触摸/滚轮平移（其会 preventDefault 并移动内部 navOffset，与原生横向滚动冲突），
 *    改由浏览器原生 overflow-x 滚动处理触摸横滑（带惯性）与滚轮横滑；
 * 2) 接管左右箭头点击，改为滚动原生容器，并按滚动位置刷新箭头淡出状态。
 * 仅调整标签栏自身滚动，不影响页面其他交互，也不产生任何后端 / 115 请求。
 */
function updateElTabArrows(tabsEl) {
  if (!tabsEl) return
  const scrollEl = tabsEl.querySelector('.el-tabs__nav-scroll')
  if (!scrollEl) return
  const max = scrollEl.scrollWidth - scrollEl.clientWidth
  const atStart = max <= 1 || scrollEl.scrollLeft <= 1
  const atEnd = max <= 1 || scrollEl.scrollLeft >= max - 1
  const prev = tabsEl.querySelector('.el-tabs__nav-prev')
  const next = tabsEl.querySelector('.el-tabs__nav-next')
  if (prev) prev.classList.toggle('is-disabled', atStart)
  if (next) next.classList.toggle('is-disabled', atEnd)
}

export function installElTabsNativeScroll() {
  if (typeof document === 'undefined' || typeof window === 'undefined') return
  if (window.__saElTabsNativeScrollInstalled) return
  window.__saElTabsNativeScrollInstalled = true

  const blockLibraryScroll = (e) => {
    const target = e.target
    if (target && typeof target.closest === 'function' && target.closest('.el-tabs__nav')) {
      e.stopPropagation()
    }
  }
  for (const type of ['touchstart', 'touchmove', 'touchend', 'touchcancel', 'wheel']) {
    document.addEventListener(type, blockLibraryScroll, { capture: true, passive: true })
  }

  document.addEventListener(
    'click',
    (e) => {
      const target = e.target
      if (!target || typeof target.closest !== 'function') return
      const arrow = target.closest('.el-tabs__nav-prev, .el-tabs__nav-next')
      if (!arrow) return
      const tabsEl = arrow.closest('.el-tabs')
      const scrollEl = tabsEl && tabsEl.querySelector('.el-tabs__nav-scroll')
      if (!scrollEl) return
      e.preventDefault()
      e.stopPropagation()
      const max = scrollEl.scrollWidth - scrollEl.clientWidth
      if (max <= 1) return
      const step = Math.max(140, Math.round(scrollEl.clientWidth * 0.7))
      const dir = arrow.classList.contains('el-tabs__nav-prev') ? -1 : 1
      const left = Math.max(0, Math.min(max, scrollEl.scrollLeft + dir * step))
      if (typeof scrollEl.scrollTo === 'function') {
        scrollEl.scrollTo({ left, behavior: 'smooth' })
      } else {
        scrollEl.scrollLeft = left
      }
    },
    true,
  )

  document.addEventListener(
    'scroll',
    (e) => {
      const el = e.target
      if (el && el.classList && el.classList.contains('el-tabs__nav-scroll')) {
        updateElTabArrows(el.closest('.el-tabs'))
      }
    },
    true,
  )

  let resizeRaf = 0
  window.addEventListener('resize', () => {
    if (resizeRaf) window.cancelAnimationFrame(resizeRaf)
    resizeRaf = window.requestAnimationFrame(() => {
      resizeRaf = 0
      document.querySelectorAll('.el-tabs').forEach(updateElTabArrows)
    })
  })
}
