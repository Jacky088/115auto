<template>
  <el-header height="52px" class="header">
    <el-button class="menu-btn" text title="打开导航菜单" aria-label="打开导航菜单"
               @click="$emit('open-menu')">
      <el-icon :size="20"><Fold /></el-icon>
    </el-button>
    <div class="header-left">
      <template v-if="!isMobile">
          <el-tag disable-transitions v-if="sysRunning && !sysPaused" size="small" class="run-tag run-tag--live">
            <span class="live-dot"></span>运行中
          </el-tag>
          <el-tag disable-transitions v-else-if="sysRunning && sysPaused" size="small" class="run-tag run-tag--paused">
            <span class="paused-dot"></span>已暂停
          </el-tag>
          <el-tag disable-transitions v-else-if="sysReady" size="small" class="run-tag run-tag--ready">
            <span class="ready-dot"></span>待启动
          </el-tag>
          <el-tag disable-transitions v-else size="small" class="run-tag run-tag--not-ready">
            <span class="not-ready-dot"></span>未就绪
          </el-tag>
          <el-tooltip v-if="sysSpaceBlocked" placement="bottom"
                      :content="'115 空间不足（' + (sysSpaceReason || '剩余空间不足') + '）：转存队列已自动暂停，待处理任务保留在队列中；清理空间后自动恢复（可在「系统设置 → 转存控制」关闭此保护）。'">
            <el-tag disable-transitions size="small" class="run-tag run-tag--space">
              <span class="space-dot"></span><span class="space-tag-full">空间不足·已暂停</span><span class="space-tag-short">空间不足</span>
            </el-tag>
          </el-tooltip>
        </template>
        <!-- 移动端：状态胶囊与启停控制合并为单枚可点击下拉按钮，杜绝挤压与重叠 -->
        <el-dropdown v-else trigger="click" @command="onMobileStatusCmd">
          <button
            type="button"
            class="mobile-status-btn"
            :class="mobileStatusClass"
            :disabled="toggling"
            :aria-label="`当前系统状态：${mobileStatusLabel}，点击操作`"
          >
            <span :class="mobileDotClass" />
            <span>{{ mobileStatusLabel }}</span>
            <span class="mobile-status-caret">▾</span>
          </button>
          <template #dropdown>
            <el-dropdown-menu>
              <el-dropdown-item v-if="sysSpaceBlocked" disabled class="mobile-status-reason">
                空间不足已暂停：{{ sysSpaceReason || '剩余空间不足' }}
              </el-dropdown-item>
              <el-dropdown-item v-if="!sysRunning && !sysReady && sysReasons.length" disabled class="mobile-status-reason">
                未就绪：{{ sysReasons.join('；') }}
              </el-dropdown-item>
              <el-dropdown-item v-if="!sysRunning" command="start" :disabled="!sysReady || toggling">
                <span style="color: var(--el-color-primary); font-weight: 600">▶ 开始运行</span>
              </el-dropdown-item>
              <el-dropdown-item v-if="sysRunning && sysPaused" command="resume" :disabled="toggling">
                <span style="color: #d97706; font-weight: 600">▶ 恢复转存</span>
              </el-dropdown-item>
              <el-dropdown-item v-if="sysRunning" command="stop" :divided="sysPaused" :disabled="toggling">
                <span style="color: var(--el-color-danger); font-weight: 600">■ 停止运行</span>
              </el-dropdown-item>
            </el-dropdown-menu>
          </template>
        </el-dropdown>
      <el-tooltip v-if="!isMobile" :disabled="sysRunning || sysReady" placement="bottom"
                  :content="sysReasons.length ? '无法开始运行：' + sysReasons.join('；') : ''">
        <span class="start-wrap">
          <el-button v-if="!sysRunning" type="primary" class="start-btn"
                     :disabled="!sysReady" :loading="toggling" @click="$emit('start')">开始运行</el-button>
          <el-button v-else-if="sysPaused" type="warning" class="start-btn start-btn--resume"
                     :loading="toggling" @click="$emit('resume')">恢复转存</el-button>
          <el-button v-else type="danger" plain class="start-btn"
                     :loading="toggling" @click="$emit('stop')">停止运行</el-button>
        </span>
      </el-tooltip>
    </div>

    <div class="header-right">
      <!-- 多 115 账户工作区切换器 -->
      <el-dropdown
        v-if="accounts.length > 0"
        trigger="click"
        @visible-change="(v) => v && $emit('account-dropdown-open')"
        @command="$emit('account-cmd', $event)"
      >
        <button class="acc-switch-btn" type="button" :title="`当前工作区：${currentAccount?.name || '默认账户'}`">
          <span class="acc-dot" :class="accountDotClass(currentAccount)" />
          <span class="acc-switch-name">{{ currentAccount?.name || '默认账户' }}</span>
          <WorkspaceStateTag
            v-if="!isMobile && currentAccount && !currentAccount.enabled"
            :enabled="false"
            class="acc-switch-state"
          />
          <span class="acc-switch-caret">▾</span>
        </button>
        <template #dropdown>
          <el-dropdown-menu>
            <el-dropdown-item
              v-for="acc in accounts"
              :key="acc.id"
              :command="`switch:${acc.id}`"
            >
              <div class="acc-menu-row" :class="{ 'is-current': acc.id === currentAccountId }">
                <span class="acc-dot" :class="accountDotClass(acc)" />
                <span class="acc-menu-name">{{ acc.name }}</span>
                <span v-if="acc.is_default" class="acc-menu-tag">默认</span>
                <WorkspaceStateTag :enabled="!!acc.enabled" />
                <span v-if="acc.risk?.cooling" class="acc-menu-tag is-warn">冷却</span>
                <span v-if="acc.id === currentAccountId" class="acc-menu-check">✓</span>
              </div>
            </el-dropdown-item>
            <el-dropdown-item divided command="manage">管理工作区与账户</el-dropdown-item>
          </el-dropdown-menu>
        </template>
      </el-dropdown>

      <!-- 快捷刷新按钮 -->
      <el-tooltip content="刷新当前数据" placement="bottom">
        <button class="theme-btn refresh-btn" :class="{ 'is-refreshing': isRefreshing }"
                aria-label="刷新当前数据" @click="$emit('refresh')">
          <svg class="topbar-svg" viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" stroke-width="1.85" stroke-linecap="round" stroke-linejoin="round">
            <path d="M21 12a9 9 0 1 1-9-9c2.52 0 4.93 1 6.74 2.74L21 8" />
            <path d="M21 3v5h-5" />
          </svg>
        </button>
      </el-tooltip>

      <el-tooltip v-if="!isInstalled && !isMobile" content="安装为独立应用 (PWA)" placement="bottom">
        <button class="theme-btn" aria-label="安装为独立应用" @click="$emit('install')">
          <svg class="topbar-svg" viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" stroke-width="1.85" stroke-linecap="round" stroke-linejoin="round">
            <path d="M12 13V4" />
            <path d="m9 10 3 3 3-3" />
            <path d="M8 4H5a2 2 0 0 0-2 2v9a2 2 0 0 0 2 2h14a2 2 0 0 0 2-2V6a2 2 0 0 0-2-2h-3" />
            <path d="M8 21h8" />
            <path d="M12 17v4" />
          </svg>
        </button>
      </el-tooltip>

      <el-tooltip :content="isDark ? '切换到浅色模式' : '切换到深色模式'" placement="bottom">
        <button class="theme-btn"
                :aria-label="isDark ? '切换到浅色模式' : '切换到深色模式'"
                @click="$emit('toggle-theme')">
          <transition name="theme-icon" mode="out-in">
            <svg v-if="isDark" key="sun" class="topbar-svg" viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" stroke-width="1.85" stroke-linecap="round" stroke-linejoin="round" shape-rendering="geometricPrecision">
              <circle cx="12" cy="12" r="4" />
              <path d="M12 2v2.5M12 19.5V22M4.93 4.93l1.77 1.77M17.3 17.3l1.77 1.77M2 12h2.5M19.5 12H22M6.7 17.3l-1.77 1.77M19.07 4.93 17.3 6.7" />
            </svg>
            <svg v-else key="moon" class="topbar-svg" viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" stroke-width="1.85" stroke-linecap="round" stroke-linejoin="round">
              <path d="M20.354 15.354A9 9 0 0 1 8.646 3.646 9.003 9.003 0 0 0 12 21a9.003 9.003 0 0 0 8.354-5.646Z" />
            </svg>
          </transition>
        </button>
      </el-tooltip>

      <el-dropdown trigger="click" @command="$emit('user-cmd', $event)">
        <div class="user-chip">
          <div class="avatar">{{ (username || 'A').slice(0, 1).toUpperCase() }}</div>
          <span class="user-name">{{ username || 'admin' }}</span>
          <el-icon :size="12" color="#8a97b3"><ArrowDown /></el-icon>
        </div>
        <template #dropdown>
          <el-dropdown-menu>
            <el-dropdown-item v-if="isMobile" disabled>当前账号：{{ username || 'admin' }}</el-dropdown-item>
            <el-dropdown-item v-if="isMobile && !isInstalled" command="install" divided>
              安装为独立应用 (PWA)
            </el-dropdown-item>
            <el-dropdown-item command="pwd" :divided="isMobile">修改用户名 / 密码</el-dropdown-item>
            <el-dropdown-item command="logout" divided>退出登录</el-dropdown-item>
          </el-dropdown-menu>
        </template>
      </el-dropdown>
    </div>
  </el-header>
</template>

<script setup>
import { computed } from 'vue'
import WorkspaceStateTag from './WorkspaceStateTag.vue'

const props = defineProps({
  isMobile: { type: Boolean, default: false },
  sysRunning: { type: Boolean, default: false },
  sysPaused: { type: Boolean, default: false },
  sysReady: { type: Boolean, default: false },
  sysReasons: { type: Array, default: () => [] },
  sysSpaceBlocked: { type: Boolean, default: false },
  sysSpaceReason: { type: String, default: '' },
  toggling: { type: Boolean, default: false },
  accounts: { type: Array, default: () => [] },
  currentAccountId: { type: [Number, String], default: 1 },
  currentAccount: { type: Object, default: null },
  isRefreshing: { type: Boolean, default: false },
  isInstalled: { type: Boolean, default: false },
  isDark: { type: Boolean, default: false },
  username: { type: String, default: '' },
})

const emit = defineEmits([
  'open-menu', 'start', 'resume', 'stop', 'account-cmd', 'account-dropdown-open',
  'refresh', 'install', 'toggle-theme', 'user-cmd',
])

const mobileStatusLabel = computed(() => {
  if (props.sysSpaceBlocked) return '空间不足'
  if (props.sysRunning && !props.sysPaused) return '运行中'
  if (props.sysRunning && props.sysPaused) return '已暂停'
  return props.sysReady ? '待启动' : '未就绪'
})
const mobileStatusClass = computed(() => {
  if (props.sysSpaceBlocked) return 'is-space'
  if (props.sysRunning && !props.sysPaused) return 'is-live'
  if (props.sysRunning && props.sysPaused) return 'is-paused'
  return props.sysReady ? 'is-ready' : 'is-not-ready'
})
const mobileDotClass = computed(() => {
  if (props.sysSpaceBlocked) return 'space-dot'
  if (props.sysRunning && !props.sysPaused) return 'live-dot'
  if (props.sysRunning && props.sysPaused) return 'paused-dot'
  return props.sysReady ? 'ready-dot' : 'not-ready-dot'
})

const onMobileStatusCmd = (cmd) => {
  if (cmd === 'start') emit('start')
  else if (cmd === 'resume') emit('resume')
  else if (cmd === 'stop') emit('stop')
}

const accountDotClass = (acc) => {
  if (!acc || !acc.enabled) return 'is-muted'
  if (acc.risk?.cooling) return 'is-warn'
  if (acc.cookie_ok === false) return 'is-danger'
  return 'is-ok'
}
</script>

<style scoped>
.theme-btn {
  width: 32px;
  height: 32px;
  border-radius: 8px;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  color: var(--saas-text-main);
  background: transparent;
  border: 1px solid transparent;
  cursor: pointer;
  padding: 0;
  transition: all 0.2s cubic-bezier(0.4, 0, 0.2, 1);
}
.theme-btn:hover {
  color: var(--el-color-primary);
  background: rgba(37, 107, 245, 0.08);
  border-color: rgba(37, 107, 245, 0.18);
}
html.dark .theme-btn:hover {
  color: var(--el-color-primary-light-3);
  background: rgba(37, 107, 245, 0.14);
  border-color: rgba(37, 107, 245, 0.28);
}
.topbar-svg { display: block; flex-shrink: 0; }
.header {
  display: flex; align-items: center; gap: 8px; flex-shrink: 0; width: 100%;
  flex-wrap: nowrap !important; white-space: nowrap;
  background: rgba(255, 255, 255, 0.86);
  -webkit-backdrop-filter: blur(12px);
  backdrop-filter: blur(12px);
  border-bottom: 1px solid var(--glass-border);
  padding-left: 12px; padding-right: 12px; padding-bottom: 0;
  box-sizing: border-box;
  --header-safe-top: var(--android-status-bar-height, env(safe-area-inset-top, 0px));
  padding-top: var(--header-safe-top);
  height: calc(52px + var(--header-safe-top)) !important;
}
html.dark .header { background: rgba(18, 20, 28, 0.82); }
.header-left { flex: 1 1 auto; display: flex; align-items: center; gap: 10px; min-width: 0; overflow: hidden; white-space: nowrap; }
.header-right { display: flex; align-items: center; gap: 3px; flex-shrink: 0; margin-left: auto; white-space: nowrap; }
.header-title {
  font-weight: 600; font-size: var(--fs-title); color: var(--saas-text-main);
  flex: 0 1 auto; display: inline-flex; align-items: center; gap: 8px;
  min-width: 0; overflow: hidden;
}
.header-title .title-text { flex: 0 1 auto; min-width: 0; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.run-tag { flex-shrink: 0; white-space: nowrap; }
.space-tag-short { display: none; }
.user-chip { display: flex; align-items: center; gap: 6px; cursor: pointer; padding: 2px 6px; border-radius: var(--r-pill); transition: background .15s ease; flex-shrink: 0; }
.user-chip:hover { background: var(--saas-hover); }
.avatar {
  width: 30px; height: 30px; border-radius: 50%;
  background: var(--grad-brand); color: #fff;
  display: flex; align-items: center; justify-content: center;
  font-size: var(--fs-body); font-weight: 600;
  box-shadow: 0 2px 6px rgba(0, 0, 0, 0.18); flex-shrink: 0;
}
.user-name { color: var(--saas-text-main); font-size: var(--fs-body); }
.menu-btn { display: none; padding: 6px; flex-shrink: 0; }
.start-wrap { display: inline-flex; flex-shrink: 0; align-items: center; }
.start-btn {
  width: auto; min-width: 76px; height: 28px; padding: 0 12px;
  justify-content: center; flex: none; box-sizing: border-box; white-space: nowrap;
  transition: background-color .15s ease, border-color .15s ease, color .15s ease, box-shadow .15s ease !important;
}
.start-btn.start-btn--resume { width: auto; min-width: 88px; }
.refresh-btn.is-refreshing svg { animation: spin-refresh 0.75s cubic-bezier(0.4, 0, 0.2, 1) infinite; }
@keyframes spin-refresh { from { transform: rotate(0deg); } to { transform: rotate(360deg); } }

/* 顶栏 115 账户工作区切换按钮 */
.acc-switch-btn {
  display: inline-flex; align-items: center; gap: 6px;
  height: 30px; padding: 0 11px; margin-right: 10px;
  border-radius: 999px; border: 1px solid rgba(37, 107, 245, 0.28);
  background: rgba(37, 107, 245, 0.08); color: var(--el-color-primary);
  font-size: 12.5px; font-weight: 600; cursor: pointer;
  transition: border-color 0.15s ease, background 0.15s ease, box-shadow 0.15s ease;
}
.acc-switch-btn:hover { border-color: var(--el-color-primary); background: rgba(37, 107, 245, 0.14); }
.acc-switch-name { max-width: 110px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.acc-switch-state { margin-left: 1px; }
.acc-switch-caret { font-size: 11px; opacity: 0.8; }
.acc-dot { width: 7px; height: 7px; border-radius: 50%; flex-shrink: 0; background: var(--text-muted); }
.acc-dot.is-ok { background: #10b981; }
.acc-dot.is-warn { background: #f59e0b; }
.acc-dot.is-danger { background: #ef4444; }
.acc-dot.is-muted { background: #94a3b8; }
.acc-menu-row { display: flex; align-items: center; gap: 8px; min-width: 165px; white-space: nowrap; }
.acc-menu-row.is-current .acc-menu-name { font-weight: 600; color: var(--el-color-primary); }
.acc-menu-name { flex: 1; }
.acc-menu-tag { font-size: 11px; padding: 1px 6px; border-radius: 999px; background: rgba(37, 107, 245, 0.12); color: var(--el-color-primary); }
.acc-menu-tag.is-warn { background: rgba(245, 158, 11, 0.14); color: #d97706; }
.acc-menu-check { color: var(--el-color-primary); font-weight: 700; }

/* 移动端防重叠适配 */
@media (max-width: 768px) {
  .menu-btn { display: inline-flex; width: 34px; height: 34px; padding: 4px; margin-right: -2px; flex-shrink: 0; }
  /* 提升移动端顶栏舒适高度至 58px，仅覆写左右内边距，保留顶部安全区避让 */
  .header {
    height: calc(58px + var(--header-safe-top)) !important;
    padding-left: 10px;
    padding-right: 10px;
    gap: 6px;
  }
  .header-left { gap: 7px; min-width: 0; flex: 1 1 auto; overflow: hidden; }
  .header-title { font-size: var(--fs-title); gap: 7px; min-width: 0; flex: 0 1 auto; overflow: hidden; }
  .header-title .title-text { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; max-width: none; }
  .mobile-status-btn {
    display: inline-flex; align-items: center; gap: 5px;
    height: 28px; padding: 0 10px; border-radius: 999px;
    font-size: 12px; font-weight: 600; white-space: nowrap;
    cursor: pointer; flex-shrink: 0;
    border: 1px solid var(--glass-border); background: var(--saas-hover); color: var(--saas-text-main);
  }
  .mobile-status-btn.is-live { background: rgba(16, 185, 129, 0.12); border-color: rgba(16, 185, 129, 0.35); color: #059669; }
  .mobile-status-btn.is-paused { background: rgba(245, 158, 11, 0.14); border-color: rgba(245, 158, 11, 0.4); color: #d97706; }
  .mobile-status-btn.is-ready { background: rgba(37, 107, 245, 0.1); border-color: rgba(37, 107, 245, 0.32); color: var(--el-color-primary); }
  .mobile-status-btn.is-not-ready { background: rgba(148, 163, 184, 0.14); border-color: rgba(148, 163, 184, 0.32); color: var(--text-muted); }
  .mobile-status-btn.is-space { background: rgba(239, 68, 68, 0.12); border-color: rgba(239, 68, 68, 0.38); color: #dc2626; }
  .mobile-status-caret { font-size: 10px; opacity: 0.75; }
  .user-name { display: none; }
  .user-chip { padding: 2px; gap: 0; }
  .user-chip .el-icon { display: none !important; }
  .header-right { gap: 4px; flex-shrink: 0; margin-left: auto; }
  .theme-btn { width: 32px; height: 32px; padding: 2px; flex-shrink: 0; }
  .avatar { width: 28px; height: 28px; font-size: var(--fs-caption); }
  .acc-switch-name { max-width: 64px; }
  .acc-switch-btn { padding: 0 9px; gap: 5px; margin-right: 2px; height: 30px; font-size: 12px; }
}
@media (max-width: 390px) {
  .header { padding-left: 8px; padding-right: 8px; gap: 4px; }
  .header-left { gap: 5px; }
  .header-title { gap: 5px; }
  .header-title .title-text { font-size: 14px; }
  .mobile-status-btn { height: 26px; padding: 0 7px; font-size: 11.5px; }
  .header-right { gap: 2px; }
  .theme-btn { width: 30px; height: 30px; }
  .avatar { width: 27px; height: 27px; }
  .acc-switch-name { max-width: 52px; }
  .acc-switch-btn { padding: 0 7px; margin-right: 1px; height: 28px; }
}
@media (max-width: 330px) {
  .header-title .title-text { max-width: 48px; }
}
.header-page-ic { flex: none; }
@media (max-width: 768px) {
  .header-page-ic { width: 24px; height: 24px; border-radius: 7px; }
  .header-page-ic svg { width: 13px; height: 13px; }
}
@media (max-width: 330px) {
  .header-page-ic { display: none; }
}
</style>
