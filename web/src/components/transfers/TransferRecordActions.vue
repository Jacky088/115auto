<template>
  <div class="table-actions">
    <el-button
      v-if="['failed', 'skipped', 'blocked'].includes(row.status)"
      type="primary" text :size="btnSize" :disabled="busy" :loading="busyAction === 'retry'" @click="retry"
    >重试</el-button>
    <el-button
      v-if="row.status === 'duplicate'"
      type="danger" text :size="btnSize" :disabled="busy" :loading="busyAction === 'force'" @click="forceRetry"
    >强制转存</el-button>
    <el-button
      v-if="row.status === 'success' && row.kind === 'share' && row.channel && row.message_id"
      type="primary" text :size="btnSize" :disabled="busy" @click="$emit('backfill')"
    >补全</el-button>
    <el-button
      v-if="canReclassify"
      type="warning" text :size="btnSize" :disabled="busy" :loading="busyAction === 'reclassify'" @click="reclassify"
    >改判</el-button>
    <el-button
      v-if="row.status === 'queued'"
      type="danger" text :size="btnSize" :disabled="busy" :loading="busyAction === 'cancel'" @click="cancelQueued"
    >取消排队</el-button>
  </div>
</template>

<script setup>
import { computed, ref } from 'vue'
import { ElMessage } from 'element-plus'
import { api, errMsg, saveOk } from '../../api'
import { alertWarning, confirmAction } from '../../composables/confirmDialog'

const props = defineProps({
  row: { type: Object, required: true },
  compact: { type: Boolean, default: false },
})
const emit = defineEmits(['changed', 'backfill', 'canceled'])

const busyAction = ref('')
const busy = computed(() => Boolean(busyAction.value))
const btnSize = computed(() => (props.compact ? 'small' : 'default'))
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

// 沿用历史目录后规则已改：按当前规则重新分类并更新该分享/云下载链接历史记录（后续追更沿用新目录）
const reclassify = async () => {
  if (busy.value) return
  const isOffline = props.row.kind === 'offline'
  if (!await confirmAction({
    title: isOffline ? '按当前规则改判这条云下载记录？' : '按当前规则改判这条分享？',
    message: isOffline
      ? `将用当前分类规则重新判定云下载记录「${props.row.title || props.row.share_code}」，并更新同一链接全部历史记录的分类与目标目录（云下载目录）。注意：已下载的旧文件不会自动移动，请先把旧目录里的文件移动到新目录，否则下次追更/整理按新目录比对时可能把旧文件当成新增。`
      : `将用当前分类规则重新判定「${props.row.title || props.row.share_code}」，并更新该分享全部历史记录的分类与目标目录，后续追更会沿用新目录。注意：已转存的旧文件不会自动移动，请先把旧目录里的文件移动到新目录，否则下次追更按新目录比对时可能把旧集数当成新增重新转存。`,
    confirmText: '按当前规则改判',
    cancelText: '取消',
    type: 'warning',
  })) return
  busyAction.value = 'reclassify'
  try {
    const { data } = await api.post(`/api/transfers/${props.row.id}/reclassify`)
    const linkLabel = isOffline ? '同链接' : '同分享'
    if (data.old_category === data.category && data.old_target_dir === data.target_dir) {
      saveOk('无需改判', `当前规则仍判为「${data.category}」→ ${data.target_dir}`)
    } else {
      saveOk('已按当前规则改判', `「${data.category}」→ ${data.target_dir}（${data.affected} 条${linkLabel}记录已更新）`)
    }
    emit('changed')
  } catch (e) {
    alertWarning({ title: '无法按当前规则改判', message: errMsg(e) })
  } finally { busyAction.value = '' }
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
