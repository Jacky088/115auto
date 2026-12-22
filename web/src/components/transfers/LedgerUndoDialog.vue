<template>
  <!-- 撤销确认弹窗：说明「再移走」后果，可选停用涉及规则 -->
  <el-dialog
    v-model="undoDialog.visible"
    title="撤销分流"
    width="min(480px, calc(100vw - 36px))"
    align-center
    :close-on-click-modal="!undoDialog.loading"
    :close-on-press-escape="!undoDialog.loading"
    :show-close="!undoDialog.loading"
  >
    <p style="margin: 0 0 8px">
      将撤销 <b>{{ undoDialog.label }}</b>，文件会被移回分流前的源目录。
    </p>
    <div class="tip-box is-warn mb12">
      ⚠️ 规则未停用时，下次定时分流会再次移走该文件
    </div>
    <div class="feature-switch-pill" :class="{ 'is-active': undoDialog.stopRules }">
      <div class="feature-meta">
        <span class="feature-name">同时停用涉及的分流规则</span>
        <span class="feature-hint">{{ undoDialog.ruleLabels || '无' }}</span>
      </div>
      <el-switch v-model="undoDialog.stopRules" :disabled="undoDialog.loading || !undoDialog.stopRuleIds.length" />
    </div>
    <template #footer>
      <el-button :disabled="undoDialog.loading" @click="undoDialog.visible = false">取消</el-button>
      <el-button type="danger" :loading="undoDialog.loading" @click="doUndo">撤销并移回</el-button>
    </template>
  </el-dialog>
</template>

<script setup>
import { reactive } from 'vue'
import { ElMessage } from 'element-plus'
import { api, errMsg, saveOk } from '../../api'

const emit = defineEmits(['done'])

const undoDialog = reactive({
  visible: false, loading: false, label: '', ruleLabels: '',
  record_id: 0, batch_id: '', stopRules: false,
  stopRuleIds: [],
})

const openOne = (row) => {
  undoDialog.record_id = row.id
  undoDialog.batch_id = ''
  undoDialog.label = `「${row.orig_name}」`
  undoDialog.ruleLabels = row.rule_label || ''
  undoDialog.stopRuleIds = row.task_id ? [row.task_id] : []
  undoDialog.stopRules = false
  undoDialog.visible = true
}

const openBatch = ({ batchId, count, ruleLabels, stopRuleIds }) => {
  undoDialog.record_id = 0
  undoDialog.batch_id = batchId
  undoDialog.label = `本批次（${count || 0} 条记录）`
  undoDialog.ruleLabels = ruleLabels
  undoDialog.stopRuleIds = stopRuleIds
  undoDialog.stopRules = false
  undoDialog.visible = true
}

const doUndo = async () => {
  undoDialog.loading = true
  try {
    const { data } = await api.post('/api/auto-move/records/undo', {
      record_id: undoDialog.record_id || undefined,
      batch_id: undoDialog.batch_id || undefined,
      stop_rule_ids: undoDialog.stopRules ? undoDialog.stopRuleIds : [],
    })
    const parts = [`恢复 ${data.undone} 条`]
    if (data.failed) parts.push(`失败 ${data.failed} 条`)
    if (data.skipped?.length) parts.push(`跳过 ${data.skipped.length} 条（${data.skipped[0].reason}）`)
    if (data.disabled_rules?.length) parts.push(`已停用 ${data.disabled_rules.length} 条规则`)
    if (data.undone > 0) saveOk('撤销完成', parts.join('，'))
    else ElMessage.warning(parts.join('，') || '没有可撤销的记录')
    undoDialog.visible = false
    emit('done')
  } catch (e) { ElMessage.error(errMsg(e)) } finally { undoDialog.loading = false }
}

defineExpose({ openOne, openBatch })
</script>
