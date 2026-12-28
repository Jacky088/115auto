import { createApp, nextTick } from 'vue'
import 'element-plus/dist/index.css'
// 深色模式变量（配合 html.dark 切换，切换入口在 Layout 顶栏）
import 'element-plus/theme-chalk/dark/css-vars.css'
import ElementPlus from './element'
import icons from './icons'
import App from './App.vue'
import router from './router'
import SoftIcon from './components/SoftIcon.vue'
import CategoryTag from './components/CategoryTag.vue'
import ModuleStatusTag from './components/ModuleStatusTag.vue'
import PageHeader from './components/PageHeader.vue'
import { installNoAutofill } from './composables/noAutofill'
import { installEllipsisTooltips } from './composables/ellipsisTip'
import { installElTabsNativeScroll } from './composables/elTabsScroll'
import './style.css'

// 深色模式偏好：挂载前应用，避免闪烁（默认浅色）
if (localStorage.getItem('theme') === 'dark') {
  document.documentElement.classList.add('dark')
  try { window.AndroidBridge?.setDarkMode(true) } catch { /* ignore */ }
} else {
  try { window.AndroidBridge?.setDarkMode(false) } catch { /* ignore */ }
}

function dismissBootSplash() {
  const el = document.getElementById('app-boot-splash')
  if (!el || el.classList.contains('is-hidden')) return
  el.classList.add('is-hidden')
  window.setTimeout(() => el.remove(), 280)
}

// 兜底超时：防止极端网络异常导致启动遮罩永久滞留
const splashGuardTimer = window.setTimeout(dismissBootSplash, 12000)

const app = createApp(App)
for (const [name, comp] of Object.entries(icons)) app.component(name, comp)
app.component('SoftIcon', SoftIcon)
app.component('CategoryTag', CategoryTag)
app.component('ModuleStatusTag', ModuleStatusTag)
app.component('PageHeader', PageHeader)
app.use(router).use(ElementPlus)

// 等待路由守卫与首屏懒加载路由块（如 Layout/Dashboard）全部就绪后再挂载并淡出遮罩，消除中间空白期
router.isReady().catch(() => {}).finally(async () => {
  app.mount('#app')
  installNoAutofill()
  installEllipsisTooltips()
  installElTabsNativeScroll()
  await nextTick()
  window.requestAnimationFrame(() => {
    window.requestAnimationFrame(() => {
      window.setTimeout(() => {
        window.clearTimeout(splashGuardTimer)
        dismissBootSplash()
      }, 150)
    })
  })
})

// 升级换版后若命中有旧资产引用触发 Vite 预加载失败，自动刷新切入新版（10s 防循环）
window.addEventListener('vite:preloadError', () => {
  const key = 'sa_chunk_reload_at'
  const last = Number(sessionStorage.getItem(key) || 0)
  if (Date.now() - last > 10000) {
    sessionStorage.setItem(key, String(Date.now()))
    location.reload()
  }
})

// PWA Service Worker：仅生产环境注册，离线时静态资源走缓存 fallback，支持版本更新
if ('serviceWorker' in navigator && import.meta.env.PROD) {
  window.addEventListener('load', () => {
    navigator.serviceWorker.register('/sw.js').then((reg) => {
      reg.addEventListener('updatefound', () => {
        const newWorker = reg.installing
        if (newWorker) {
          newWorker.addEventListener('statechange', () => {
            if (newWorker.state === 'installed' && navigator.serviceWorker.controller) {
              console.log('[PWA] 新版本资源已准备就绪')
            }
          })
        }
      })
    }).catch(() => {})
  })
}
