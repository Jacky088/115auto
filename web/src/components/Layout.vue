<template>
  <el-container style="height: 100%">
    <!-- 移动端：侧边栏抽屉化 -->
    <el-drawer v-model="menuOpen" direction="ltr" size="216px" :with-header="false"
               class="menu-drawer">
      <LayoutAsideMenu :version="version" :repo-url="REPO_URL" full-height @select="menuOpen = false" />
    </el-drawer>
    <!-- 桌面端侧边栏 -->
    <el-aside width="216px" class="pc-only">
      <LayoutAsideMenu :version="version" :repo-url="REPO_URL" />
    </el-aside>
    <el-container direction="vertical" style="height: 100%; min-width: 0">
      <LayoutHeader
        :title="title"
        :is-mobile="isMobile"
        :sys-running="sysRunning"
        :sys-paused="sysPaused"
        :sys-ready="sysReady"
        :sys-reasons="sysReasons"
        :sys-space-blocked="sysSpaceBlocked"
        :sys-space-reason="sysSpaceReason"
        :toggling="toggling"
        :accounts="accounts"
        :current-account-id="currentAccountId"
        :current-account="currentAccount"
        :is-refreshing="isRefreshing"
        :is-installed="isInstalled"
        :is-dark="isDark"
        :username="username"
        @open-menu="menuOpen = true"
        @start="startSystem"
        @resume="resumeSystem"
        @stop="stopSystem"
        @account-cmd="onAccountCmd"
        @account-dropdown-open="loadAccounts"
        @refresh="handlePageRefresh"
        @install="handleInstall"
        @toggle-theme="toggleTheme"
        @user-cmd="onCommand"
      />
      <TopNotice v-if="cookieExpired" :type="cookieNoticeType" :title="cookieNoticeTitle">
        <div>{{ cookieNoticeMessage }}</div>
        <template #actions>
          <el-button size="small" type="primary" plain @click="router.push('/account')">
            去账号管理
          </el-button>
        </template>
      </TopNotice>
      <TopNotice
        v-if="autoStop"
        type="danger"
        title="系统已自动停止运行（运行期间检测到故障）"
        closable
        @close="autoStop = ''"
      >
        <div>原因：{{ autoStop }}</div>
        <div>处理：按上述原因修正后，点击网页顶栏「开始运行」恢复（队列与配置已保留，任务不会丢失）。</div>
      </TopNotice>
      <el-main ref="mainContainerRef" class="layout-main"
               style="padding: 0; overflow-y: auto; overflow-x: hidden; position: relative"
               @touchstart="handleTouchStart"
               @touchmove="handleTouchMove"
               @touchend="handleTouchEnd">
        <!-- 移动端下拉刷新极光玻璃指示器 -->
        <div class="pull-refresh-indicator"
             :class="{ 'is-refreshing': isRefreshing }"
             :style="{ transform: `translateY(${pullDistance}px)`, opacity: pullOpacity }">
          <div class="pull-refresh-bubble">
            <svg class="pull-refresh-icon"
                 :class="{ 'is-spinning': isRefreshing }"
                 :style="{ transform: isRefreshing ? '' : `rotate(${pullRotate}deg)` }"
                 viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
              <path d="M21 12a9 9 0 1 1-9-9c2.52 0 4.93 1 6.74 2.74L21 8" />
              <path d="M21 3v5h-5" />
            </svg>
            <span class="pull-refresh-text">{{ pullText }}</span>
          </div>
        </div>
        <router-view v-slot="{ Component, route: currentRoute }">
          <transition name="page-fade" mode="out-in" @before-enter="onPageBeforeEnter">
            <component :is="Component" :key="`${currentRoute.path}:${currentAccountId}:${routerKey}`" />
          </transition>
        </router-view>
      </el-main>
    </el-container>
    <ChangePasswordDialog ref="pwdDialogRef" :username="username" />
  </el-container>
</template>

<script setup>
import { computed, onMounted, onUnmounted, provide, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import { api, errMsg, saveOk, clearLoggedIn } from '../api'
import { resetWizardCache } from '../router'
import { usePolling } from '../composables/usePolling'
import { usePwaInstall } from '../composables/usePwaInstall'
import { useTheme } from '../composables/useTheme'
import { resetAccountStore, useAccountStore } from '../composables/accountStore'
import { confirmAction } from '../composables/confirmDialog'
import { confirmDiscardIfDirty } from '../composables/unsavedGuard'
import LayoutAsideMenu from './LayoutAsideMenu.vue'
import LayoutHeader from './LayoutHeader.vue'
import TopNotice from './TopNotice.vue'
import ChangePasswordDialog from './ChangePasswordDialog.vue'

const route = useRoute()
const router = useRouter()
// 顶栏页面标题：与左侧导航菜单名保持一致，避免同一功能出现两套叫法
const titles = { dashboard: '仪表盘', files: '网盘文件', channels: '账号管理', subscriptions: '订阅追剧',
                 dirs: '转存整理', media: '媒体中心', match: '匹配规则',
                 transfers: '记录查询', history: '系统日志',
                 account: '账号管理', settings: '系统设置', setup: '初始化向导' }
const title = computed(() => titles[route.path.slice(1)] || '')

// 移动端菜单抽屉
const menuOpen = ref(false)
const sysRunning = ref(false)
const sysPaused = ref(false)
const sysReady = ref(false)
const sysReasons = ref([])
const sysSpaceBlocked = ref(false)
const sysSpaceReason = ref('')
const autoStop = ref('')
const toggling = ref(false)

// 页面刷新与手势下拉刷新状态
const routerKey = ref(0)
const isRefreshing = ref(false)
const mainContainerRef = ref(null)

const touchStartY = ref(0)
const pullDistance = ref(0)
const isPulling = ref(false)

const PULL_THRESHOLD = 50 // 触发刷新的临界位移
const PULL_MAX = 74       // 最大弹性拉伸位移

const pullOpacity = computed(() => {
  if (isRefreshing.value) return 1
  if (pullDistance.value <= 4) return 0
  return Math.min(1, pullDistance.value / 24)
})

const pullRotate = computed(() => pullDistance.value * 5.5)

const pullText = computed(() => {
  if (isRefreshing.value) return '正在刷新数据...'
  return pullDistance.value >= PULL_THRESHOLD ? '释放立即刷新' : '下拉刷新'
})

let touchStartTarget = null

const isPullBlockedTarget = (el, container) => {
  let node = el instanceof Element ? el : el?.parentElement
  while (node && node !== container) {
    const tag = node.tagName
    if (tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT' || node.isContentEditable) {
      return true
    }
    if (node.matches?.('.el-dialog, .el-drawer, .el-overlay, .el-popper, .el-select__popper')) {
      return true
    }
    const style = window.getComputedStyle(node)
    const oy = style.overflowY
    if ((oy === 'auto' || oy === 'scroll' || oy === 'overlay')
        && node.scrollHeight > node.clientHeight + 1
        && node.scrollTop > 0) {
      return true
    }
    node = node.parentElement
  }
  return false
}

const handleTouchStart = (e) => {
  if (isRefreshing.value) return
  const container = mainContainerRef.value?.$el || mainContainerRef.value
  if (!container || container.scrollTop > 1 || isPullBlockedTarget(e.target, container)) {
    isPulling.value = false
    touchStartTarget = null
    return
  }
  if (e.touches && e.touches.length === 1) {
    touchStartY.value = e.touches[0].clientY
    touchStartTarget = e.target
    isPulling.value = true
  }
}

const handleTouchMove = (e) => {
  if (!isPulling.value || isRefreshing.value) return
  const container = mainContainerRef.value?.$el || mainContainerRef.value
  if (!container || container.scrollTop > 1 || isPullBlockedTarget(touchStartTarget, container)) {
    isPulling.value = false
    pullDistance.value = 0
    return
  }
  if (e.touches && e.touches.length === 1) {
    const deltaY = e.touches[0].clientY - touchStartY.value
    if (deltaY > 0) {
      const dist = Math.min(deltaY * 0.42, PULL_MAX)
      pullDistance.value = dist
      if (dist > 6 && e.cancelable) {
        e.preventDefault()
      }
    } else {
      isPulling.value = false
      pullDistance.value = 0
    }
  }
}

const handleTouchEnd = () => {
  if (!isPulling.value) return
  isPulling.value = false
  touchStartTarget = null
  if (pullDistance.value >= PULL_THRESHOLD && !isRefreshing.value) {
    pullDistance.value = 46
    handlePageRefresh()
  } else {
    pullDistance.value = 0
  }
}

const handlePageRefresh = async () => {
  if (isRefreshing.value) return
  if (!(await confirmDiscardIfDirty('刷新当前页面'))) {
    pullDistance.value = 0
    return
  }
  isRefreshing.value = true
  try {
    await Promise.allSettled([
      loadAccounts(),
      loadSys(),
      check(),
    ])
    window.dispatchEvent(new CustomEvent('app:refresh'))
  } catch { /* ignore */ }
  routerKey.value++
  setTimeout(() => {
    isRefreshing.value = false
    pullDistance.value = 0
    ElMessage.success({ message: '已刷新数据', duration: 1200, grouping: true })
  }, 650)
}

provide('refreshPage', handlePageRefresh)

let sysSeq = 0
const loadSys = async () => {
  const seq = ++sysSeq
  try {
    const { data } = await api.get('/api/system/state')
    if (seq !== sysSeq) return
    sysRunning.value = data.running
    // 暂停态与运行态独立展示：Bot 侧 /pause 后网页顶栏同步可见、可恢复
    sysPaused.value = !!data.paused
    // 空间门闸：队列因 115 空间不足自动挂起时，顶栏给出醒目提示（任务仍在排队，不会丢）
    sysSpaceBlocked.value = !!data.space_blocked
    sysSpaceReason.value = data.space_blocked_reason || ''
    // 就绪 = 115 登录 + 启用中频道 +（纯 Userbot 频道时）Userbot 在线；未就绪时按钮灰置并提示缺什么
    sysReady.value = !!data.ready
    sysReasons.value = data.reasons || []
    // 运行期健康监控自动停止的原因（运行中或已手动恢复时后端返回空）
    autoStop.value = data.auto_stop_reason || ''
  } catch { /* ignore */ }
}
const startSystem = async () => {
  toggling.value = true
  try {
    await api.post('/api/system/start')
    saveOk('系统已启动', '开始监控频道并自动转存')
    await loadSys()
  } catch (e) { ElMessage.error(errMsg(e)) } finally { toggling.value = false }
}
const resumeSystem = async () => {
  toggling.value = true
  try {
    await api.post('/api/system/resume')
    saveOk('已恢复转存', '队列继续按优先级处理')
    await loadSys()
  } catch (e) { ElMessage.error(errMsg(e)) } finally { toggling.value = false }
}
const stopSystem = async () => {
  if (!await confirmAction({
    title: '确定停止系统运行？',
    message: '停止后将暂停频道监听、自动转存及定时任务（各功能开关与队列配置保留，重新启动后接续生效）。',
    confirmText: '确认停止',
    danger: true,
  })) return
  toggling.value = true
  try {
    await api.post('/api/system/stop')
    saveOk('系统已停止', '配置与队列保留')
    await loadSys()
  } catch (e) { ElMessage.error(errMsg(e)) } finally { toggling.value = false }
}

const isMobile = ref(window.innerWidth <= 768)
const onResize = () => {
  isMobile.value = window.innerWidth <= 768
  if (!isMobile.value) menuOpen.value = false
}
onMounted(() => window.addEventListener('resize', onResize))
onUnmounted(() => window.removeEventListener('resize', onResize))

const cookieExpired = ref(false)
const cookieAccountName = ref('')
const cookieAccountEnabled = ref(true)
const cookieNeverBound = ref(false)
const cookieNoticeType = computed(() => (cookieExpired.value && cookieAccountEnabled.value ? 'danger' : 'warning'))
const cookieNoticeTitle = computed(() => {
  const ws = cookieAccountName.value || '当前工作区'
  const paused = cookieAccountEnabled.value ? '' : '（该工作区当前为停用状态）'
  return cookieNeverBound.value
    ? `工作区「${ws}」尚未绑定 115 登录态${paused}`
    : `工作区「${ws}」的 115 Cookie 已失效${paused}`
})
const cookieNoticeMessage = computed(() => {
  if (cookieNeverBound.value) {
    return '转存已暂停。请前往「账号管理」为该工作区扫码登录或手动导入 Cookie，绑定后即可恢复。'
  }
  if (!cookieAccountEnabled.value) {
    return '该工作区已停用，暂不参与转存。如需恢复使用，请前往「账号管理」重新登录并开启「启用」。'
  }
  return '转存已暂停。请前往「账号管理」重新扫码登录；扫码失败时可改用手动导入 Cookie。'
})
let prevCookieOk = null  // 上一次巡检的已知状态：true=有效 / false=失效 / null=未知
let checkSeq = 0
const check = async () => {
  const seq = ++checkSeq
  try {
    const { data } = await api.get('/api/wizard/status')
    if (seq !== checkSeq) return
    const bad = data.cookie_ok === false
    cookieExpired.value = bad && data.completed
    // 告示条文案按当前工作区区分「从未绑定」与「已绑定后失效」，并识别停用工作区
    cookieAccountName.value = data.account_name || ''
    cookieAccountEnabled.value = data.account_enabled !== false
    cookieNeverBound.value = bad && !data.pan_name
    // Cookie 从失效→有效的「状态翻转」那一拍才提示（仅一次，不会重复弹）
    if (prevCookieOk === false && !bad) {
      autoStop.value = ''
      ElMessage.success(sysRunning.value
        ? '✅ 115 Cookie 已恢复有效，转存继续进行'
        : '✅ 115 Cookie 已恢复有效；点顶栏「开始运行」恢复转存')
    }
    // 记录本次已知状态：只有确认有效/失效才更新，未知（null）保持原状
    if (bad) prevCookieOk = false
    else if (data.cookie_ok === true) prevCookieOk = true
  } catch { /* ignore */ }
}

// 页面切换进入前将主滚动区归位到顶部（与 out-in 退场衔接，避免旧页面跳闪）
const onPageBeforeEnter = () => {
  const container = mainContainerRef.value?.$el || mainContainerRef.value
  if (container && container.scrollTop > 0) container.scrollTop = 0
}

// ---- 深色模式：偏好存 localStorage('theme')，初始类已在 main.js 挂载前应用 ----
const { isDark, toggleTheme } = useTheme()

// ---- 版本号：取免登录的 /api/health，失败静默不显示 ----
const REPO_URL = 'https://github.com/Jacky088/115auto'  // 仓库地址统一常量（改名/转移只改这里）
const version = ref('')
const loadVersion = async () => {
  try { version.value = (await api.get('/api/health')).data.version || '' } catch { /* ignore */ }
}

// ---- 多 115 账户工作区切换：集中监听 currentAccountId，任何入口切换都同步刷新顶栏状态 ----
const { accounts, currentAccountId, currentAccount, loadAccounts, switchAccount } = useAccountStore()
watch(currentAccountId, async (newId, oldId) => {
  if (!newId || newId === oldId) return
  // 作废旧工作区在途请求并复位状态，防止跨工作区状态残影
  sysSeq += 1
  checkSeq += 1
  prevCookieOk = null
  cookieExpired.value = false
  sysSpaceBlocked.value = false
  sysSpaceReason.value = ''
  await Promise.allSettled([loadSys(), check()])
  if (oldId !== undefined) {
    ElMessage.success({ message: `已切换至「${currentAccount.value?.name || newId}」`, duration: 1500, grouping: true })
  }
})

const onAccountCmd = async (cmd) => {
  if (cmd === 'manage') {
    router.push('/account')
    return
  }
  if (typeof cmd === 'string' && cmd.startsWith('switch:')) {
    const id = Number(cmd.slice(7))
    if (id === currentAccountId.value) return
    if (!(await confirmDiscardIfDirty('切换工作区'))) return
    switchAccount(id)
  }
}

// 定时刷新系统状态/ cookie 状态：页面不可见时暂停轮询，组件销毁时自动清理（避免退出登录后定时器累积）
const sysPoll = usePolling(loadSys, 10000)
const cookiePoll = usePolling(check, 10000)  // Cookie 巡检与状态同频：恢复后 10 秒内消除警示
onMounted(() => {
  try { window.AndroidBridge?.setDarkMode(isDark.value) } catch { /* ignore */ }
  loadAccounts().catch(() => {})
  loadSys()
  check()
  loadUsername()
  loadVersion()
  sysPoll.start()
  cookiePoll.start()
})

const pwdDialogRef = ref(null)
const username = ref('')
const loadUsername = async () => {
  try { username.value = (await api.get('/api/auth/me')).data.username || 'admin' } catch { /* ignore */ }
}
const { canInstall, isInstalled, isIosSafari, promptInstall } = usePwaInstall()
const handleInstall = () => {
  if (canInstall.value) {
    promptInstall()
  } else if (isIosSafari) {
    ElMessageBox.alert(
      '在 iPhone / iPad Safari 上安装为独立 App：\n\n1. 点击 Safari 底部工具栏的【分享】图标（方框带向上箭头）；\n2. 向上滑动菜单，点击【添加到主屏幕】；\n3. 点击右上角【添加】即可！',
      '添加到主屏幕',
      { confirmButtonText: '我知道了' }
    )
  } else {
    ElMessageBox.alert(
      '将 115 自动转存助手安装为桌面应用：\n\n1. Chrome / Edge 浏览器：点击地址栏最右侧的【安装】图标 ⊕，或点击右上角「···」菜单 →「应用」→「将此站点作为应用安装」；\n2. 局域网访问提示：浏览器规范要求仅在 HTTPS 或 localhost 下支持一键弹窗；局域网 IP 访问请通过上述浏览器菜单手动添加；\n3. 手机/平板设备：在浏览器菜单选择「添加到主屏幕」即可。',
      '安装为独立应用',
      { confirmButtonText: '我知道了' }
    )
  }
}

const onCommand = async (cmd) => {
  if (cmd === 'theme') {
    toggleTheme()
    return
  }
  if (cmd === 'install') {
    handleInstall()
    return
  }
  if (cmd === 'pwd') {
    pwdDialogRef.value?.open()
  }
  if (cmd === 'logout') {
    if (!await confirmAction({
      title: '确认退出当前账号？',
      message: '退出后需重新输入用户名和密码登录管理面板（后台服务运行状态不受影响）。',
      confirmText: '确认退出',
      danger: true,
    })) return
    // 同时清除服务端海报 HttpOnly Cookie；网络失败不影响前端退出
    try { await api.post('/api/auth/logout') } catch { /* ignore */ }
    clearLoggedIn()  // 登出时服务端已吊销全部 token 并清除 HttpOnly Cookie
    resetAccountStore()
    resetWizardCache()  // 下次登录重新检查向导状态（可能换账号/重置数据）
    router.push('/login')
  }
}
</script>

<style scoped>
@media (max-width: 768px) {
  .pc-only { display: none; }
  .page-card, :deep(.page-card) { margin: 10px !important; }
}

@keyframes spin-refresh {
  from { transform: rotate(0deg); }
  to { transform: rotate(360deg); }
}

/* 移动端下拉刷新气泡指示器 */
.pull-refresh-indicator {
  position: absolute;
  top: -46px;
  left: 0;
  right: 0;
  display: flex;
  justify-content: center;
  pointer-events: none;
  z-index: 99;
  transition: transform 0.16s cubic-bezier(0.2, 0.8, 0.2, 1), opacity 0.2s ease;
}
.pull-refresh-indicator.is-refreshing {
  transition: transform 0.25s cubic-bezier(0.34, 1.56, 0.64, 1), opacity 0.2s ease;
}
.pull-refresh-bubble {
  display: inline-flex;
  align-items: center;
  gap: 7px;
  padding: 5px 14px;
  background: var(--saas-card);
  border: 1px solid var(--glass-border);
  box-shadow: 0 4px 14px rgba(0, 0, 0, 0.12);
  backdrop-filter: var(--glass-blur);
  -webkit-backdrop-filter: var(--glass-blur);
  border-radius: 20px;
  color: var(--el-color-primary);
  font-size: 12px;
  font-weight: 500;
}
.pull-refresh-icon {
  display: block;
  flex-shrink: 0;
  transition: transform 0.08s linear;
}
.pull-refresh-icon.is-spinning {
  animation: spin-refresh 0.75s cubic-bezier(0.4, 0, 0.2, 1) infinite;
}

/* PWA 独立全屏 / 移动端刘海与状态栏避让（兼容 iOS Safari 与 Android APK 沉浸全屏） */
.menu-drawer .aside {
  padding-top: var(--android-status-bar-height, env(safe-area-inset-top, 0px));
  padding-bottom: env(safe-area-inset-bottom, 0px);
}
</style>

<style>
/* 全局：菜单抽屉内背景（非 scoped 以作用到 el-drawer 内部） */
.menu-drawer .el-drawer__body { padding: 0; background: transparent; }
.menu-drawer .aside {
  background: var(--saas-sidebar-1);
  border-right: 1px solid var(--glass-border);
}
</style>
