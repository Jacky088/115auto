import { ref } from 'vue'

/**
 * 深色模式切换（支持 View Transitions 圆形扩散与低动态模式降级）。
 */
export function useTheme() {
  const isDark = ref(localStorage.getItem('theme') === 'dark')
  let themeTimer = null

  const applyTheme = () => {
    isDark.value = !isDark.value
    document.documentElement.classList.toggle('dark', isDark.value)
    localStorage.setItem('theme', isDark.value ? 'dark' : 'light')
    try { window.AndroidBridge?.setDarkMode(isDark.value) } catch { /* ignore */ }
  }

  const toggleTheme = (e) => {
    const reduced = window.matchMedia?.('(prefers-reduced-motion: reduce)').matches
    if (!reduced && typeof document.startViewTransition === 'function') {
      const rect = e?.currentTarget?.getBoundingClientRect?.()
      const x = rect ? rect.left + rect.width / 2 : (e?.clientX ?? window.innerWidth - 60)
      const y = rect ? rect.top + rect.height / 2 : (e?.clientY ?? 26)
      const endRadius = Math.hypot(
        Math.max(x, window.innerWidth - x),
        Math.max(y, window.innerHeight - y),
      )
      const root = document.documentElement
      root.classList.add('vt-switching')
      const transition = document.startViewTransition(() => applyTheme())
      transition.ready.then(() => {
        root.animate(
          { clipPath: [`circle(0px at ${x}px ${y}px)`, `circle(${endRadius}px at ${x}px ${y}px)`] },
          {
            duration: 420,
            easing: 'cubic-bezier(0.22, 1, 0.36, 1)',
            fill: 'both',
            pseudoElement: '::view-transition-new(root)',
          },
        )
      }).catch(() => {})
      transition.finished.finally(() => {
        root.classList.remove('vt-switching')
      })
      return
    }
    if (!reduced) {
      document.documentElement.classList.add('theme-transitioning')
      clearTimeout(themeTimer)
      themeTimer = setTimeout(() => document.documentElement.classList.remove('theme-transitioning'), 280)
    }
    applyTheme()
  }

  return { isDark, toggleTheme }
}
