<template>
  <div class="table-actions">
    <el-button
      v-if="['failed', 'skipped', 'blocked'].includes(row.status)"
      type="primary" text size="small" :disabled="busy" :loading="busyAction === 'retry'" @click="retry"
    >重试</el-button>
    <el-button
      v-if="row.status === 'duplicate'"
      type="danger" text size="small" :disabled="busy" :loading="busyAction === 'force'" @click="forceRetry"
    >强制转存</el-button>
    <el-button
      v-if="row.status === 'success' && row.kind === 'share' && row.channel && row.message_id"
      type="primary" text size="small" :disabled="busy" @click="$emit('backfill')"
    >补全</el-button>
    <el-button
      v-if="canReclassify"
      type="warning" text size="small" :disabled="busy" :loading="busyAction === 'reclassify'" @click="reclassify"
    >改判</el-button>
    <el-button
      v-if="row.status === 'queued'"
      type="danger" text size="small" :disabled="busy" :loading="busyAction === 'cancel'" @click="cancelQueued"
    >取消排队</el-button>
    <ReclassifyDialog ref="reclassifyRef" @done="$emit('changed')" />
  </div>
</template>

<script setup>
import { computed, ref } from 'vue'
import { ElMessage } from 'element-plus'
import { api, errMsg } from '../../api'
import { confirmAction } from '../../composables/confirmDialog'
import ReclassifyDialog from './ReclassifyDialog.vue'

const props = defineProps({
  row: { type: Object, required: true },
  compact: { type: Boolean, default: false },
})
const emit = defineEmits(['changed', 'backfill', 'canceled'])

const busyAction = ref('')
const busy = computed(() => Boolean(busyAction.value))
const canReclassify = computed(() => ['share', 'offline'].includes(props.row.kind)
  && !['queued', 'running', 'submitted'].includes(props.row.status)
  && Boolean(props.row.title || props.row.share_code))

const retry = async () => {
  if (busy.value) return
  if (!await confirmAction({
    title: '确认重试这条任务？',
    message: `将把「${props.row.title || props.row.share_code}」重新加入处理队列。`,
    confirmText: '确认重试',
  })) return
  busyAction.value = 'retry'
  try {
    await api.post(`/api/transfers/${props.row.id}/retry`)
    ElMessage.success('已重新入队')
    emit('changed')
  } catch (e) { ElMessage.error(errMsg(e)) } finally { busyAction.value = '' }
}

// 同名去重跳过后的唯一出路：记录级强制转存（仅本次跳过同名去重，不改全局设置）
const forceRetry = async () => {
  if (busy.value) return
  if (!await confirmAction({
    title: '强制转存这条记录？',
    message: `将跳过目标目录的同名去重再转存一次。115 可能生成同名副本文件夹（如「${props.row.title || '名称'}(1)」）或与已有同名条目并存；请确认这是新分享的新内容，而不是同一分享的旧集数。`,
    confirmText: '强制转存',
    cancelText: '取消',
    danger: true,
  })) return
  busyAction.value = 'force'
  try {
    await api.post(`/api/transfers/${props.row.id}/retry`, null, { params: { force: true } })
    ElMessage.success('已强制入队（本次跳过同名去重）')
    emit('changed')
  } catch (e) { ElMessage.error(errMsg(e)) } finally { busyAction.value = '' }
}

const reclassifyRef = ref(null)

// 改判弹窗：先预览前后差异，支持「按当前规则重算」或「手动指定分类」
const reclassify = () => {
  if (busy.value) return
  reclassifyRef.value?.open(props.row)
}

const cancelQueued = async () => {
  if (busy.value) return
  if (!await confirmAction({
    title: '取消这条排队转存任务？',
    message: `将从等待队列移除「${props.row.title || props.row.share_code}」，不再执行转存。`,
    confirmText: '确认取消',
    danger: true,
  })) return
  busyAction.value = 'cancel'
  try {
    await api.delete(`/api/transfers/${props.row.id}`)
    ElMessage.success('已取消排队任务')
    emit('canceled')
  } catch (e) { ElMessage.error(errMsg(e)) } finally { busyAction.value = '' }
}
</script>
