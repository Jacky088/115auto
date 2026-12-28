<template>
  <el-drawer
    :model-value="modelValue"
    direction="btt"
    :with-header="false"
    size="auto"
    append-to-body
    class="files-action-sheet"
    @update:model-value="$emit('update:modelValue', $event)"
  >
    <div v-if="row" class="fas-wrap">
      <div class="fas-grab" aria-hidden="true" />
      <div class="fas-head">
        <FileTypeIcon :row="row" size="md" />
        <div class="fas-head-meta">
          <div class="fas-title">{{ row.name }}</div>
          <div class="fas-sub">
            <template v-if="row.is_dir">
              {{ dirStat ? formatDirStatSize(dirStat) : '文件夹' }}
            </template>
            <template v-else>{{ fmtSize(row.size) }}</template>
            <template v-if="row.mtime"> · {{ fmtTime(row.mtime) }}</template>
          </div>
        </div>
        <button type="button" class="fas-close" aria-label="关闭操作菜单" @click="close">
          <el-icon :size="18"><Close /></el-icon>
        </button>
      </div>

      <div class="fas-list">
        <button v-if="row.is_dir" type="button" class="fas-item is-primary" @click="pick('open_dir')">
          <el-icon :size="18"><FolderOpened /></el-icon>
          <span>打开目录</span>
        </button>
        <button type="button" class="fas-item" @click="pick('detail')">
          <el-icon :size="18"><InfoFilled /></el-icon>
          <span>查看详情</span>
        </button>
        <button
          v-if="row.is_dir"
          type="button"
          class="fas-item"
          :disabled="statLoading"
          @click="pick('calc_dir_stat')"
        >
          <el-icon :size="18"><DataAnalysis /></el-icon>
          <span>{{ dirStat ? '刷新目录大小' : '统计目录大小' }}</span>
        </button>
        <button v-if="row.is_dir" type="button" class="fas-item" @click="pick('bookmark_row')">
          <el-icon :size="18"><Star /></el-icon>
          <span>{{ bookmarked ? '取消常用目录收藏' : '收藏到常用目录' }}</span>
        </button>
        <button v-if="isSearching && row.parent_id" type="button" class="fas-item" @click="pick('locate_parent')">
          <el-icon :size="18"><Position /></el-icon>
          <span>进入所在目录</span>
        </button>

        <div class="fas-divider" />

        <button type="button" class="fas-item" @click="pick('copy_name')">
          <el-icon :size="18"><CopyDocument /></el-icon>
          <span>复制名称</span>
        </button>
        <button
          v-if="clipboard && clipboard.items && clipboard.items.length"
          type="button"
          class="fas-item is-paste"
          :disabled="busy || isSearching"
          @click="pick('paste_here')"
        >
          <el-icon :size="18"><Files /></el-icon>
          <span>粘贴到此处（{{ clipboard.items.length }} 项）</span>
        </button>
        <button type="button" class="fas-item" :disabled="busy" @click="pick('move_to')">
          <el-icon :size="18"><Rank /></el-icon>
          <span>移动到…</span>
        </button>
        <button type="button" class="fas-item" :disabled="busy" @click="pick('copy')">
          <el-icon :size="18"><DocumentCopy /></el-icon>
          <span>复制</span>
        </button>
        <button type="button" class="fas-item" :disabled="busy" @click="pick('cut')">
          <el-icon :size="18"><Scissor /></el-icon>
          <span>剪切</span>
        </button>
        <button type="button" class="fas-item" :disabled="busy" @click="pick('rename')">
          <el-icon :size="18"><Edit /></el-icon>
          <span>重命名</span>
        </button>

        <div class="fas-divider" />

        <button type="button" class="fas-item is-danger" :disabled="busy" @click="pick('delete')">
          <el-icon :size="18"><Delete /></el-icon>
          <span>删除</span>
        </button>
      </div>
    </div>
  </el-drawer>
</template>

<script setup>
import {
  Close,
  CopyDocument,
  DataAnalysis,
  Delete,
  DocumentCopy,
  Edit,
  FolderOpened,
  InfoFilled,
  Files,
  Position,
  Rank,
  Scissor,
  Star,
} from '@element-plus/icons-vue'
import { fmtSize, fmtTime } from '../../api'
import { formatDirStatSize } from './fileIcons'
import FileTypeIcon from './FileTypeIcon.vue'

const props = defineProps({
  modelValue: { type: Boolean, default: false },
  row: { type: Object, default: null },
  busy: { type: Boolean, default: false },
  isSearching: { type: Boolean, default: false },
  dirStat: { type: Object, default: null },
  statLoading: { type: Boolean, default: false },
  bookmarked: { type: Boolean, default: false },
  clipboard: { type: Object, default: null },
})

const emit = defineEmits(['update:modelValue', 'action'])

const close = () => emit('update:modelValue', false)
const pick = (cmd) => {
  if (!props.row) return
  const target = props.row
  close()
  emit('action', cmd, target)
}
</script>
