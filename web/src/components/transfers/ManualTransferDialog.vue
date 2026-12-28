<template>
  <!-- 手动转存 / Web Share Target 接收弹窗 -->
  <el-dialog
    v-model="manualDialog.open"
    title="手动添加转存"
    width="min(520px, calc(100vw - 48px))"
    align-center
   
    :close-on-click-modal="!manualDialog.submitting"
    :close-on-press-escape="!manualDialog.submitting"
    :show-close="!manualDialog.submitting"
  >
    <el-form :model="manualDialog" label-width="84px" @submit.prevent>
      <el-form-item label="转存内容" required>
        <el-input v-model="manualDialog.text" type="textarea" :rows="4"
                  placeholder="支持粘贴 115 分享链接（含提取码）、磁力链接 (magnet:?)、电驴链接 (ed2k://)，或包含链接的整段消息文本..." />
      </el-form-item>
      <el-form-item label="转存方式">
        <el-radio-group v-model="manualDialog.mode">
          <el-radio value="route">按分类自动选择目录</el-radio>
          <el-radio value="dir">指定 115 网盘目录</el-radio>
        </el-radio-group>
      </el-form-item>
      <el-form-item v-if="manualDialog.mode === 'route'" label="指定分类">
        <el-select v-model="manualDialog.category" placeholder="默认按标题规则自动分类" clearable style="width: 100%">
          <el-option v-for="r in routeOptions" :key="r.category" :label="r.category" :value="r.category">
            <div class="route-opt-row">
              <span>{{ r.category }}</span>
              <span class="route-opt-dir" :class="{ skip: r.target_dir === 'skip' }">
                {{ r.target_dir === 'skip' ? '跳过（不转存）' : (r.target_dir || '未设置') }}
              </span>
            </div>
          </el-option>
        </el-select>
      </el-form-item>
      <el-form-item v-else label="目标目录" required>
        <div class="manual-dir-row">
          <el-button class="manual-dir-btn" @click="manualDirPicker = true">
            <el-icon><FolderOpened /></el-icon>
            <span class="manual-dir-text" :class="{ empty: !manualDialog.target_dir }">
              {{ manualDialog.target_dir || '点击选择 115 网盘目录' }}
            </span>
          </el-button>
          <el-button v-if="manualDialog.target_dir" text type="info" @click="manualDialog.target_dir = ''">
            清空
          </el-button>
        </div>
      </el-form-item>
    </el-form>
    <template #footer>
      <div class="dialog-footer">
        <el-button :disabled="manualDialog.submitting" @click="manualDialog.open = false">取消</el-button>
        <el-button type="primary" :loading="manualDialog.submitting" @click="submitManualTransfer">
          加入转存队列
        </el-button>
      </div>
    </template>
  </el-dialog>

  <DirPicker v-model="manualDirPicker" title="选择手动转存目标目录" memory-key="manual-transfer-dir" @pick="onPickManualDir" />
</template>

<script setup>
import { reactive, ref } from 'vue'
import { ElMessage } from 'element-plus'
import { api, errMsg, saveOk } from '../../api'
import { alertWarning } from '../../composables/confirmDialog'
import DirPicker from '../DirPicker.vue'

defineProps({
  routeOptions: { type: Array, default: () => [] },
})
const emit = defineEmits(['submitted'])

const manualDirPicker = ref(false)
const manualDialog = reactive({
  open: false,
  text: '',
  mode: 'route',
  category: '',
  target_dir: '',
  submitting: false,
})

const onPickManualDir = (path) => {
  if (!path || path === '/') {
    alertWarning({ title: '目录选择无效', message: '不能选择网盘根目录 /，请选择具体子目录' })
    return
  }
  manualDialog.target_dir = path
}

const resetForm = () => {
  manualDialog.text = ''
  manualDialog.mode = 'route'
  manualDialog.category = ''
  manualDialog.target_dir = ''
}

const open = (initialText = '') => {
  resetForm()
  if (initialText) manualDialog.text = initialText
  manualDialog.open = true
}

const submitManualTransfer = async () => {
  const text = manualDialog.text.trim()
  if (!text) {
    alertWarning({ title: '请输入链接', message: '请输入转存链接或包含链接的文本' })
    return
  }
  if (manualDialog.mode === 'dir' && !manualDialog.target_dir) {
    alertWarning({ title: '未选择目录', message: '请先选择 115 目标目录' })
    return
  }
  manualDialog.submitting = true
  try {
    const payload = manualDialog.mode === 'dir'
      ? { text, target_dir: manualDialog.target_dir }
      : { text, category: manualDialog.category }
    const { data } = await api.post('/api/transfers/manual', payload)
    const res = data.result || {}
    if (res.queued > 0) {
      saveOk('转存任务已入队', `已添加 ${res.queued} 个任务${res.duplicates ? `，重复跳过 ${res.duplicates} 个` : ''}`)
      manualDialog.open = false
      resetForm()
      emit('submitted')
    } else if (res.duplicates > 0) {
      ElMessage.info(`链接已存在，重复跳过 ${res.duplicates} 个任务`)
      manualDialog.open = false
      resetForm()
      emit('submitted')
    } else if (res.blocked) {
      alertWarning({ title: '链接已被拦截', message: '该链接命中黑名单规则，无法加入转存队列' })
    } else if (res.disabled > 0) {
      alertWarning({ title: '转存功能已关闭', message: '对应的「分享转存」或「云下载」功能开关已关闭，请先在「系统设置 → 转存控制」开启后再试' })
    } else if (res.skipped > 0) {
      alertWarning({ title: '未匹配到目标目录', message: '未匹配到有效目标目录（未命中分类或该分类设为「跳过」），请指定分类或切换到「指定 115 目录」后重试' })
    } else {
      alertWarning({ title: '未识别到有效链接', message: '未能识别到有效的 115 分享链接或云下载链接' })
    }
  } catch (e) {
    ElMessage.error(errMsg(e))
  } finally {
    manualDialog.submitting = false
  }
}

defineExpose({ open })
</script>

<style scoped>
.route-opt-row { display: flex; align-items: center; justify-content: space-between; gap: 12px; width: 100%; }
.route-opt-dir { font-size: var(--fs-caption); color: var(--text-muted); max-width: 240px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.route-opt-dir.skip { color: var(--el-color-warning); }
.manual-dir-row { display: flex; align-items: center; gap: 8px; width: 100%; }
.manual-dir-btn { flex: 1; min-width: 0; justify-content: flex-start; }
.manual-dir-text { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.manual-dir-text.empty { color: var(--text-muted); }
</style>
