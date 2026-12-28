<template>
  <div class="page-header">
    <div class="ph-title-row">
      <span class="ph-title title-with-soft">
        <SoftIcon :name="icon" :tone="tone" size="sm" />
        <span class="ph-title-text">{{ title }}</span>
      </span>
      <div v-if="$slots.actions" class="ph-actions">
        <slot name="actions" />
      </div>
    </div>
    <div v-if="desc" class="tip-box ph-desc">{{ desc }}</div>
    <slot />
  </div>
</template>

<script setup>
defineProps({
  title: { type: String, required: true },
  icon: { type: String, default: 'grid' },
  tone: { type: String, default: 'blue' },
  desc: { type: String, default: '' },
})
</script>

<style scoped>
.page-header {
  margin: 16px 16px 0;
  display: flex;
  flex-direction: column;
  gap: 8px;
  min-width: 0;
}
.ph-title-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px 14px;
  flex-wrap: wrap;
  min-width: 0;
}
.ph-title {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  min-width: 0;
  font-weight: 700;
  font-size: var(--fs-title);
  line-height: 1.35;
  color: var(--saas-text-main);
}
.ph-title-text {
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.ph-actions {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
  margin-left: auto;
  min-width: 0;
}
.ph-desc {
  margin: 0;
}
@media (max-width: 768px) {
  .page-header {
    margin: 10px 10px 0;
    gap: 6px;
  }
  .ph-actions {
    gap: 6px;
  }
  .ph-desc {
    padding: 5px 9px;
    font-size: 12px;
  }
}
@media (max-width: 360px) {
  .page-header {
    margin: 8px 8px 0;
  }
}
</style>
