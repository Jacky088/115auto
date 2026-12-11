<template>
  <transition name="page-fade">
    <div v-if="visible" class="save-dock" role="region" aria-label="未保存更改提醒">
      <span class="dock-hint">{{ hint }}</span>
      <div class="dock-actions">
        <el-button
          v-if="showCancel"
          size="small"
          :disabled="loading"
          :loading="canceling"
          @click="$emit('cancel')"
        >
          {{ cancelText }}
        </el-button>
        <el-button type="primary" size="small" :loading="loading" :disabled="canceling" @click="$emit('save')">
          {{ buttonText }}
        </el-button>
      </div>
    </div>
  </transition>
</template>

<script setup>
defineProps({
  visible: { type: Boolean, default: false },
  hint: { type: String, default: '有未保存的更改' },
  buttonText: { type: String, default: '保存设置' },
  cancelText: { type: String, default: '取消' },
  showCancel: { type: Boolean, default: true },
  loading: { type: Boolean, default: false },
  canceling: { type: Boolean, default: false },
})

defineEmits(['save', 'cancel'])
</script>

<style scoped>
.save-dock {
  position: fixed;
  left: 50%;
  bottom: calc(16px + env(safe-area-inset-bottom, 0px));
  transform: translateX(-50%);
  z-index: 2000;
  display: flex;
  align-items: center;
  gap: 12px;
  max-width: calc(100vw - 32px);
  box-sizing: border-box;
  padding: 8px 10px 8px 16px;
  border-radius: var(--r-pill);
  background: var(--glass-bg-strong);
  -webkit-backdrop-filter: var(--glass-blur);
  backdrop-filter: var(--glass-blur);
  border: 1px solid var(--glass-border);
  box-shadow: var(--glass-shadow-lg);
}
.dock-hint {
  font-size: var(--fs-caption);
  color: var(--text-muted);
  white-space: nowrap;
}
.dock-actions {
  display: flex;
  align-items: center;
  gap: 8px;
}
@media (max-width: 420px) {
  .save-dock {
    gap: 0;
    padding: 8px 10px;
  }
  .dock-hint {
    display: none;
  }
}
</style>
