<template>
  <div class="top-notice" :class="`is-${type}`" role="alert">
    <el-icon class="top-notice-icon" :size="15">
      <WarningFilled v-if="type === 'danger' || type === 'warning'" />
      <CircleCheckFilled v-else-if="type === 'success'" />
      <InfoFilled v-else />
    </el-icon>
    <div class="top-notice-main">
      <div class="top-notice-title">{{ title }}</div>
      <div v-if="$slots.default" class="top-notice-body"><slot /></div>
      <div v-if="$slots.actions" class="top-notice-actions"><slot name="actions" /></div>
    </div>
    <button
      v-if="closable"
      type="button"
      class="top-notice-close"
      aria-label="关闭提示"
      @click="$emit('close')"
    >
      ×
    </button>
  </div>
</template>

<script setup>
import { CircleCheckFilled, InfoFilled, WarningFilled } from '@element-plus/icons-vue'

// 顶栏统一告示条：与全站 .tip-box 虚线胶囊视觉一致，取代零散的 el-alert 原生样式。
defineProps({
  type: { type: String, default: 'info' }, // danger | warning | info | success
  title: { type: String, default: '' },
  closable: { type: Boolean, default: false },
})
defineEmits(['close'])
</script>

<style scoped>
.top-notice {
  display: flex;
  align-items: flex-start;
  gap: 9px;
  flex: none;
  margin: 8px 10px 0;
  padding: 9px 12px;
  border-radius: var(--r-md, 10px);
  border: 1px dashed rgba(37, 107, 245, 0.3);
  background: rgba(37, 107, 245, 0.06);
  color: var(--el-color-primary);
  font-size: var(--fs-caption);
  line-height: 1.6;
}
.top-notice-icon {
  flex: none;
  margin-top: 1px;
}
.top-notice-main {
  flex: 1;
  min-width: 0;
}
.top-notice-title {
  font-weight: 600;
  color: inherit;
}
.top-notice-body {
  margin-top: 2px;
  color: var(--saas-text-sub);
  overflow-wrap: anywhere;
}
.top-notice-actions {
  margin-top: 7px;
}
.top-notice-close {
  flex: none;
  width: 20px;
  height: 20px;
  margin: -2px -4px 0 2px;
  padding: 0;
  border: none;
  border-radius: 6px;
  background: transparent;
  color: inherit;
  font-size: 16px;
  line-height: 18px;
  cursor: pointer;
  opacity: 0.7;
}
.top-notice-close:hover {
  opacity: 1;
  background: rgba(127, 127, 127, 0.14);
}
.top-notice.is-danger {
  color: #b91c1c;
  background: rgba(239, 68, 68, 0.07);
  border-color: rgba(239, 68, 68, 0.32);
}
.top-notice.is-warning {
  color: #b45309;
  background: rgba(217, 119, 6, 0.08);
  border-color: rgba(217, 119, 6, 0.32);
}
.top-notice.is-success {
  color: #15803d;
  background: rgba(22, 163, 74, 0.08);
  border-color: rgba(22, 163, 74, 0.3);
}
html.dark .top-notice.is-danger {
  color: #f87171;
  background: rgba(239, 68, 68, 0.11);
  border-color: rgba(248, 113, 113, 0.3);
}
html.dark .top-notice.is-warning {
  color: #fbbf24;
  background: rgba(234, 138, 0, 0.1);
  border-color: rgba(234, 138, 0, 0.28);
}
html.dark .top-notice.is-success {
  color: #4ade80;
  background: rgba(22, 163, 74, 0.1);
  border-color: rgba(34, 197, 94, 0.28);
}
html.dark .top-notice.is-info {
  color: #8cb3fa;
  background: rgba(37, 107, 245, 0.08);
  border-color: rgba(37, 107, 245, 0.28);
}
</style>
