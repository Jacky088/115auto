<template>
  <span class="ms-tag" :class="[`ms-${module}`, `st-${state.tone}`]">
    <i class="ms-dot" />
    <span class="ms-label">{{ label || state.label }}</span>
  </span>
</template>

<script setup>
import { computed } from 'vue'

const props = defineProps({
  // ledger=分流记录，organize=整理记录，scrape=刮削记录，dedupe=清理记录
  module: { type: String, default: 'ledger' },
  status: { type: String, default: '' },
  label: { type: String, default: '' },
})

const STATES = {
  ledger: {
    archived: { tone: 'green', label: '已归档' },
    note: { tone: 'amber', label: '需人工核对' },
    undone: { tone: 'gray', label: '已撤销' },
    pending: { tone: 'blue', label: '待处理' },
  },
  organize: {
    done: { tone: 'green', label: '已整理' },
    skipped: { tone: 'amber', label: '未整理' },
    failed: { tone: 'red', label: '失败' },
    undone: { tone: 'gray', label: '已撤销' },
    pending: { tone: 'blue', label: '待处理' },
  },
  scrape: {
    done: { tone: 'green', label: '已完成' },
    need_confirm: { tone: 'amber', label: '待确认' },
    staged: { tone: 'blue', label: '待提交执行' },
    failed: { tone: 'red', label: '失败' },
    skipped: { tone: 'gray', label: '已跳过' },
    ignored: { tone: 'gray', label: '已忽略' },
    replaced: { tone: 'purple', label: '已淘汰/替换' },
    queued: { tone: 'blue', label: '排队中' },
    running: { tone: 'blue', label: '执行中' },
  },
  dedupe: {
    deleted: { tone: 'green', label: '已入回收站' },
    failed: { tone: 'red', label: '失败' },
    skipped: { tone: 'gray', label: '已跳过' },
  },
}

const state = computed(() => {
  const map = STATES[props.module] || STATES.ledger
  return map[props.status] || { tone: 'gray', label: props.status || '未知' }
})
</script>
