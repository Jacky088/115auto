<template>
  <div class="aside" :style="fullHeight ? 'height: 100%' : undefined">
    <div class="logo">
      <img src="/icon-192.png?v=2" alt="115" class="logo-mark" />
      <div class="logo-text">115 自动转存助手</div>
    </div>
    <el-menu :default-active="$route.path" router class="aside-menu" @select="$emit('select')">
      <div class="aside-group-label">概览与文件</div>
      <el-menu-item index="/dashboard"><SoftIcon name="grid" tone="blue" size="sm" />仪表盘</el-menu-item>
      <el-menu-item index="/files"><SoftIcon name="folder" tone="amber" size="sm" />网盘文件</el-menu-item>

      <div class="aside-group-label">自动转存</div>
      <el-menu-item index="/dirs"><SoftIcon name="swap" tone="blue" size="sm" />转存整理</el-menu-item>
      <el-menu-item index="/match"><SoftIcon name="check-list" tone="purple" size="sm" />匹配规则</el-menu-item>
      <el-menu-item index="/subscriptions"><SoftIcon name="tv" tone="pink" size="sm" />订阅追剧</el-menu-item>
      <el-menu-item index="/transfers"><SoftIcon name="list" tone="doc" size="sm" />记录查询</el-menu-item>

      <div class="aside-group-label">媒体工作台</div>
      <el-menu-item index="/media"><SoftIcon name="spark" tone="purple" size="sm" />媒体中心</el-menu-item>

      <div class="aside-group-label">系统与运维</div>
      <el-menu-item index="/history"><SoftIcon name="term" tone="green" size="sm" />系统日志</el-menu-item>
      <el-menu-item index="/account"><SoftIcon name="user" tone="blue" size="sm" />账号管理</el-menu-item>
      <el-menu-item index="/settings"><SoftIcon name="gear" tone="doc" size="sm" />系统设置</el-menu-item>
    </el-menu>
    <el-tooltip v-if="version" content="GitHub 仓库" placement="top" effect="dark">
      <a
        class="footer-ver aside-foot"
        :href="repoUrl"
        target="_blank"
        rel="noopener"
        aria-label="GitHub 仓库"
      >
        <svg class="gh-icon" viewBox="0 0 16 16" aria-hidden="true">
          <path d="M8 0C3.58 0 0 3.58 0 8c0 3.54 2.29 6.53 5.47 7.59.4.07.55-.17.55-.38 0-.19-.01-.82-.01-1.49-2.01.37-2.53-.49-2.69-.94-.09-.23-.48-.94-.82-1.13-.28-.15-.68-.52-.01-.53.63-.01 1.08.58 1.23.82.72 1.21 1.87.87 2.33.66.07-.52.28-.87.51-1.07-1.78-.2-3.64-.89-3.64-3.95 0-.87.31-1.59.82-2.15-.08-.2-.36-1.02.08-2.12 0 0 .67-.21 2.2.82.64-.18 1.32-.27 2-.27s1.36.09 2 .27c1.53-1.04 2.2-.82 2.2-.82.44 1.1.16 1.92.08 2.12.51.56.82 1.27.82 2.15 0 3.07-1.87 3.75-3.65 3.95.29.25.54.73.54 1.48 0 1.07-.01 1.93-.01 2.2 0 .21.15.46.55.38A8.01 8.01 0 0 0 16 8c0-4.42-3.58-8-8-8z" />
        </svg>
        <span>v{{ version }}</span>
      </a>
    </el-tooltip>
  </div>
</template>

<script setup>
defineProps({
  version: { type: String, default: '' },
  repoUrl: { type: String, required: true },
  fullHeight: { type: Boolean, default: false },
})

defineEmits(['select'])
</script>

<style scoped>
.aside {
  height: 100%;
  display: flex;
  flex-direction: column;
  background: var(--saas-sidebar-1);
  -webkit-backdrop-filter: var(--glass-blur);
  backdrop-filter: var(--glass-blur);
  border-right: 1px solid var(--glass-border);
}
.logo { display: flex; align-items: center; gap: 10px; padding: 20px 18px 16px; }
.logo-mark {
  width: 32px; height: 32px; border-radius: var(--r-md); flex: none;
  display: block; object-fit: contain;
  box-shadow: 0 4px 12px rgba(34, 120, 248, .28);
}
.logo-text { color: var(--saas-text-main); font-weight: 600; font-size: var(--fs-title); letter-spacing: .5px; }
.aside-menu { flex: 1; min-height: 0; overflow-y: auto; }
.aside-menu :deep(.el-menu-item) { gap: 10px; }
.aside-menu :deep(.el-menu-item .soft-ic) { width: 26px; height: 26px; border-radius: 8px; }
.aside-group-label {
  padding: 12px 20px 4px;
  font-size: 11px;
  font-weight: 600;
  color: var(--text-muted);
  letter-spacing: 0.04em;
  user-select: none;
}
.aside-group-label:first-child { padding-top: 4px; }
.aside-foot { flex: none; display: flex; justify-content: center; padding: 12px 0 14px; }
.footer-ver {
  display: inline-flex; align-items: center; gap: 6px;
  color: var(--saas-text-sub); font-size: var(--fs-caption);
  text-decoration: none; opacity: .75; transition: opacity .2s;
}
.footer-ver:hover { opacity: 1; color: var(--saas-text-main); }
.gh-icon { width: 14px; height: 14px; fill: currentColor; flex: none; }
</style>
