<template>
  <span class="ws-state" :class="enabled ? 'is-enabled' : 'is-disabled'">
    <span class="ws-state-dot" />
    {{ enabled ? '启用' : '停用' }}
  </span>
</template>

<script setup>
// 工作区启用状态统一标签：顶部切换器与账号管理列表共用，仅表达 enabled 单一含义。
defineProps({
  enabled: { type: Boolean, default: false },
})
</script>

<style scoped>
.ws-state {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  flex: none;
  padding: 1px 7px;
  border-radius: 999px;
  border: 1px solid transparent;
  font-size: 11px;
  font-weight: 600;
  line-height: 1.5;
  white-space: nowrap;
}
.ws-state-dot {
  width: 5px;
  height: 5px;
  border-radius: 50%;
  background: currentColor;
  opacity: 0.9;
}
.ws-state.is-enabled {
  color: #059669;
  background: rgba(16, 185, 129, 0.1);
  border-color: rgba(16, 185, 129, 0.26);
}
.ws-state.is-disabled {
  color: #64748b;
  background: rgba(148, 163, 184, 0.14);
  border-color: rgba(148, 163, 184, 0.3);
}
html.dark .ws-state.is-enabled {
  color: #34d399;
  background: rgba(16, 185, 129, 0.14);
  border-color: rgba(52, 211, 153, 0.28);
}
html.dark .ws-state.is-disabled {
  color: #94a3b8;
  background: rgba(148, 163, 184, 0.16);
  border-color: rgba(148, 163, 184, 0.26);
}
</style>
