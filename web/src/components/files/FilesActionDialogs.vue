<template>
  <div>
    <!-- 新建文件夹 -->
    <el-dialog
      v-model="mkdirVisible"
      class="files-dialog"
      title="新建文件夹"
      :width="'min(420px, calc(100vw - 36px))'"
      align-center
      @opened="focusMkdirInput"
    >
      <el-form label-position="top" @submit.prevent="saveMkdir">
        <el-form-item label="文件夹名称">
          <el-input ref="mkdirInputRef" v-model="mkdirName" :maxlength="255" placeholder="输入文件夹名称" />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button :disabled="busy" @click="mkdirVisible = false">取消</el-button>
        <el-button type="primary" :loading="busy" @click="saveMkdir">创建</el-button>
      </template>
    </el-dialog>

    <!-- 重命名（普通文件默认锁定扩展名，防误改） -->
    <el-dialog
      v-model="renameVisible"
      class="files-dialog"
      :title="renameForm.isDir ? '重命名文件夹' : '重命名文件'"
      :width="'min(460px, calc(100vw - 36px))'"
      align-center
      @opened="focusRenameInput"
    >
      <el-form label-position="top" @submit.prevent="saveRename">
        <el-form-item label="新名称">
          <el-input
            v-if="isExtLocked"
            ref="renameBaseInputRef"
            v-model="renameForm.base"
            :maxlength="255 - renameForm.origExt.length"
            placeholder="输入新文件名（已自动锁定扩展名）"
            @keydown.enter.prevent="saveRename"
          >
            <template #append>
              <span class="rename-ext-lock" :title="`已锁定扩展名 ${renameForm.origExt}`">
                {{ renameForm.origExt }}
              </span>
            </template>
          </el-input>
          <el-input
            v-else
            ref="renameFullInputRef"
            v-model="renameForm.fullName"
            :maxlength="255"
            :placeholder="renameForm.isDir ? '输入新文件夹名称' : '输入完整文件名（含扩展名）'"
            @keydown.enter.prevent="saveRename"
          />
        </el-form-item>

        <el-form-item v-if="renameForm.hasExt && !renameForm.isDir" label="扩展名保护">
          <div class="feature-switches-grid" style="width: 100%">
            <div class="feature-switch-pill" :class="{ 'is-active': renameForm.editExt }">
              <div class="feature-meta">
                <span class="feature-name">允许修改扩展名</span>
                <span class="feature-hint">默认锁定 {{ renameForm.origExt }} 防止误改导致无法播放</span>
              </div>
              <el-switch v-model="renameForm.editExt" @change="onToggleEditExt" />
            </div>
          </div>
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="renameVisible = false">取消</el-button>
        <el-button type="primary" :loading="busy" @click="saveRename">保存</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<script setup>
import { computed, nextTick, reactive, ref } from 'vue'
import { ElMessage } from 'element-plus'
import { api, errMsg, saveOk } from '../../api'
import { alertWarning, confirmAction } from '../../composables/confirmDialog'
import { composeRenamedName, hasExtensionChanged, splitFileName } from './fileNameUtils'
import { validateEntryName } from './clipboardUtils'

const props = defineProps({
  cid: { type: String, default: '0' },
})

const emit = defineEmits(['saved'])

const busy = ref(false)
const mkdirVisible = ref(false)
const mkdirName = ref('')
const mkdirInputRef = ref(null)

const renameVisible = ref(false)
const renameBaseInputRef = ref(null)
const renameFullInputRef = ref(null)
const renameForm = reactive({
  id: '',
  isDir: false,
  origName: '',
  hasExt: false,
  origExt: '',
  base: '',
  fullName: '',
  editExt: false,
})

const isExtLocked = computed(() =>
  !renameForm.isDir && renameForm.hasExt && !renameForm.editExt,
)

const focusMkdirInput = () => {
  mkdirInputRef.value?.focus?.()
}

const focusRenameInput = () => {
  if (isExtLocked.value) {
    renameBaseInputRef.value?.focus?.()
    renameBaseInputRef.value?.select?.()
  } else {
    renameFullInputRef.value?.focus?.()
    renameFullInputRef.value?.select?.()
  }
}

const openMkdir = () => {
  mkdirName.value = ''
  mkdirVisible.value = true
}

const openRename = (row) => {
  if (!row) return
  const rawName = String(row.name || '')
  const isDir = !!row.is_dir
  const { hasExt, base, ext } = splitFileName(rawName, isDir)
  Object.assign(renameForm, {
    id: String(row.id),
    isDir,
    origName: rawName.trim(),
    hasExt,
    origExt: ext,
    base,
    fullName: rawName,
    editExt: false,
  })
  renameVisible.value = true
}

const onToggleEditExt = (val) => {
  if (val) {
    const { name } = composeRenamedName({
      base: renameForm.base,
      fullName: renameForm.fullName,
      origExt: renameForm.origExt,
      lockExt: true,
    })
    renameForm.fullName = name
    nextTick(() => {
      renameFullInputRef.value?.focus?.()
    })
  } else {
    const { base } = splitFileName(renameForm.fullName, false)
    renameForm.base = base || renameForm.base
    nextTick(() => {
      renameBaseInputRef.value?.focus?.()
      renameBaseInputRef.value?.select?.()
    })
  }
}

const saveMkdir = async () => {
  if (busy.value) return
  const name = mkdirName.value.trim()
  const err = validateEntryName(name, '文件夹名称')
  if (err) {
    alertWarning({ title: '名称格式不合法', message: err })
    return
  }
  busy.value = true
  try {
    await api.post('/api/files/mkdir', { pid: props.cid, name })
    saveOk('文件夹已创建', `「${name}」，位于当前目录`)
    mkdirVisible.value = false
    mkdirName.value = ''
    emit('saved')
  } catch (e) {
    ElMessage.error(errMsg(e))
  } finally {
    busy.value = false
  }
}

const saveRename = async () => {
  if (busy.value) return
  const { name, deduped } = isExtLocked.value
    ? composeRenamedName({
      base: renameForm.base,
      fullName: renameForm.fullName,
      origExt: renameForm.origExt,
      lockExt: true,
    })
    : { name: renameForm.fullName.trim(), deduped: false }

  const err = validateEntryName(name, '名称')
  if (err) {
    alertWarning({ title: '名称格式不合法', message: err })
    return
  }
  if (name === renameForm.origName) {
    if (deduped) {
      ElMessage.info(`已保留原扩展名 ${renameForm.origExt}，名称未变化`)
    }
    renameVisible.value = false
    return
  }
  if (hasExtensionChanged(renameForm.origName, name, renameForm.isDir)) {
    const nextSplit = splitFileName(name, false)
    const ok = await confirmAction({
      title: '确认修改文件扩展名？',
      message: `将把扩展名从「${renameForm.origExt}」修改为「${nextSplit.hasExt ? nextSplit.ext : '无扩展名'}」，修改扩展名可能导致文件无法正常播放或识别。`,
      confirmText: '确认修改',
      type: 'warning',
      danger: true,
    })
    if (!ok) return
  }
  busy.value = true
  try {
    await api.post('/api/files/rename', { id: renameForm.id, name })
    saveOk('重命名成功', deduped ? `已重命名为「${name}」（已自动避免重复后缀）` : `已重命名为「${name}」`)
    renameVisible.value = false
    emit('saved')
  } catch (e) {
    ElMessage.error(errMsg(e))
  } finally {
    busy.value = false
  }
}

defineExpose({
  openMkdir,
  openRename,
})
</script>

<style scoped>
.rename-ext-lock {
  font-family: var(--font-family-mono);
  font-weight: 600;
  color: var(--saas-text-sub);
  user-select: none;
}
</style>
