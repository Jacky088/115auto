<template>
  <el-dialog
    v-model="dialog.open"
    class="media-dialog"
    :title="dialog.id ? '编辑重复清理规则' : '新增重复清理规则'"
    width="min(520px, calc(100vw - 48px))"
    align-center
  >
    <el-form
      :model="dialog"
      :label-width="isMobile ? 'auto' : '110px'"
      :label-position="isMobile ? 'top' : 'left'"
    >
      <el-form-item label="规则名称">
        <el-input v-model="dialog.name" placeholder="例如：电影库重复清理（留空自动取目录名）" />
      </el-form-item>
      <el-form-item label="扫描目录" required>
        <div class="dir-selector-wrap">
          <div v-if="dialog.source_dir" class="dir-selected-box">
            <SoftIcon name="folder" tone="amber" size="sm" />
            <span class="dir-path-text" :title="dialog.source_dir">{{ dialog.source_dir }}</span>
            <el-button size="small" type="primary" plain @click="dirPickerOpen = true">重新选取</el-button>
          </div>
          <div v-else class="dir-unselected-box">
            <el-button type="primary" plain @click="dirPickerOpen = true">选取网盘目录</el-button>
            <span class="required-warn">（* 必选：必须选取扫描目录）</span>
          </div>
        </div>
        <div class="tip-block">将在此目录内扫描 SHA1 完全相同的重复文件（必须选取）</div>
      </el-form-item>
      <el-form-item label="扫描范围">
        <el-radio-group v-model="dialog.include_subdirs">
          <el-radio-button :value="true">含子目录</el-radio-button>
          <el-radio-button :value="false">仅当前层</el-radio-button>
        </el-radio-group>
      </el-form-item>
      <el-form-item label="忽略小于">
        <div class="min-size-field">
          <div class="min-size-row">
            <el-input-number
              v-model="dialog.min_size_mb"
              :min="0"
              :max="1024000"
              :step="10"
              :precision="0"
              :value-on-clear="0"
              style="width: 150px"
            />
            <span class="min-size-unit">MB</span>
          </div>
          <div class="tip-block">0 表示不忽略任何大小（仅限 0～1024000 整数）；小文件不参与查重</div>
        </div>
      </el-form-item>
      <el-form-item label="启用状态">
        <div class="feature-switches-grid" style="width: 100%">
          <div class="feature-switch-pill" :class="{ 'is-active': dialog.enabled }">
            <div class="feature-meta">
              <span class="feature-name">启用此清理规则</span>
              <span class="feature-hint">关闭后保留配置但跳过扫描</span>
            </div>
            <el-switch v-model="dialog.enabled" />
          </div>
        </div>
      </el-form-item>
    </el-form>
    <template #footer>
      <el-button @click="dialog.open = false">取消</el-button>
      <el-tooltip content="必须选取扫描目录方可保存规则" :disabled="!!dialog.source_dir" placement="top">
        <span>
          <el-button type="primary" :disabled="!dialog.source_dir" :loading="saving" @click="saveRule">
            保存规则
          </el-button>
        </span>
      </el-tooltip>
    </template>
  </el-dialog>

  <DirPicker v-model="dirPickerOpen" title="选择重复清理目录" memory-key="dedupe-dir" @pick="onDirPicked" />
</template>

<script setup>
import { inject, reactive, ref } from 'vue'
import { api, errMsg, toast } from '../../api'
import { alertWarning } from '../../composables/confirmDialog'
import DirPicker from '../DirPicker.vue'

const emit = defineEmits(['saved'])
const { isMobile, loadStatus } = inject('mediaCtx')

const saving = ref(false)
const dirPickerOpen = ref(false)
const dialog = reactive({
  open: false,
  id: 0,
  name: '',
  source_dir: '',
  include_subdirs: true,
  min_size_mb: 0,
  enabled: true,
})

function open(row = null) {
  Object.assign(dialog, row ? {
    open: true,
    id: row.id,
    name: row.name || '',
    source_dir: row.source_dir || '',
    include_subdirs: !!row.include_subdirs,
    min_size_mb: Number(row.min_size_mb || 0),
    enabled: !!row.enabled,
  } : {
    open: true,
    id: 0,
    name: '',
    source_dir: '',
    include_subdirs: true,
    min_size_mb: 0,
    enabled: true,
  })
}

function onDirPicked(pickedPath) {
  dialog.source_dir = pickedPath
  if (!dialog.name.trim() && pickedPath) {
    const segs = pickedPath.split('/').filter(Boolean)
    if (segs.length) dialog.name = `${segs[segs.length - 1]}重复清理`
  }
}

async function saveRule() {
  const srcDir = String(dialog.source_dir || '').trim()
  if (!srcDir || srcDir === '/') {
    dialog.source_dir = ''
    await alertWarning({ title: '目录无效', message: '扫描目录为必选项且不能为根目录 /，请重新选取网盘目录' })
    return
  }
  const rawMin = dialog.min_size_mb
  const minSizeMb = rawMin === '' || rawMin === null || rawMin === undefined ? 0 : Number(rawMin)
  if (!Number.isFinite(minSizeMb) || !Number.isInteger(minSizeMb) || minSizeMb < 0 || minSizeMb > 1024000) {
    dialog.min_size_mb = 0
    await alertWarning({ title: '体积参数不合法', message: '忽略体积请输入 0～1024000 之间的整数（单位 MB）' })
    return
  }
  dialog.min_size_mb = minSizeMb
  saving.value = true
  try {
    const payload = {
      name: (dialog.name || '').trim(),
      source_dir: dialog.source_dir,
      include_subdirs: !!dialog.include_subdirs,
      min_size_mb: minSizeMb,
      enabled: !!dialog.enabled,
    }
    if (dialog.id) await api.put(`/api/media/dedupe/rules/${dialog.id}`, payload)
    else await api.post('/api/media/dedupe/rules', payload)
    dialog.open = false
    toast.success('清理规则保存成功')
    emit('saved')
    await loadStatus?.()
  } catch (e) { toast.error(errMsg(e)) }
  finally { saving.value = false }
}

defineExpose({ open })
</script>
