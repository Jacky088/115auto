<template>
  <Teleport to="body">
    <transition name="dock-slide">
      <div
        v-if="visible"
        class="files-action-dock-wrap"
        role="region"
        aria-label="网盘文件批量操作栏"
      >
      <!-- 上层：独立剪贴板迷你条（桌面单行胶囊 / 手机双行圆角卡片） -->
      <div
        v-if="clipboard"
        class="dock-clip-bar"
        :class="clipboard.mode === 'move' ? 'is-move' : 'is-copy'"
      >
        <span class="dock-clip-info" :title="clipboardTooltip">
          <el-icon class="dock-clip-icon">
            <Scissor v-if="clipboard.mode === 'move'" />
            <CopyDocument v-else />
          </el-icon>
          <span class="dock-clip-text">{{ clipboardText }}</span>
        </span>
        <div class="dock-clip-row-bottom">
          <span class="dock-clip-target dock-m-label" :class="{ 'is-warn': isSearching }">
            {{ isSearching ? '请先退出搜索再粘贴' : `目标：${shortName(currentName, 10)}` }}
          </span>
          <div class="dock-clip-actions">
            <el-tooltip
              effect="dark"
              :content="isSearching ? '请先退出搜索后再粘贴' : `粘贴到「${currentName}」`"
              placement="top"
            >
              <span>
                <el-button
                  type="primary"
                  size="small"
                  round
                  class="dock-paste-btn"
                  :loading="busy"
                  :disabled="isSearching || !clipboard.items.length"
                  @click="$emit('paste')"
                >
                  <el-icon><DocumentCopy /></el-icon>
                  <span class="dock-pc-label">粘贴到「{{ shortName(currentName, 12) }}」</span>
                  <span class="dock-m-label">粘贴到此处</span>
                </el-button>
              </span>
            </el-tooltip>
            <el-button
              size="small"
              round
              class="dock-cancel-clip-btn"
              :class="clipboard.mode === 'move' ? 'is-move' : 'is-copy'"
              :disabled="busy"
              @click="$emit('clear-clipboard')"
            >
              {{ clipboard.mode === 'move' ? '取消剪切' : '取消复制' }}
            </el-button>
          </div>
        </div>
      </div>

      <!-- 下层：选中项主操作栏（桌面端单行紧凑 / 手机端原生等分图标底栏） -->
      <div v-if="selected.length" class="dock-main-bar">
        <div class="dock-main-head">
          <span class="dock-summary" :title="selectedTooltip">
            已选 <strong>{{ selected.length }}</strong> 项<template v-if="selectedSizeText"> · {{ selectedSizeText }}</template>
          </span>
          <el-button
            text
            size="small"
            class="dock-clear-btn dock-m-label"
            @click="$emit('clear-selection')"
          >
            取消选择
          </el-button>
        </div>

        <div class="dock-btns" :class="{ 'is-multi': selected.length !== 1 }">
          <button
            type="button"
            class="dock-action-btn"
            :disabled="busy"
            @click="$emit('move-selected')"
          >
            <el-icon><FolderOpened /></el-icon>
            <span>移动</span>
          </button>
          <button
            type="button"
            class="dock-action-btn"
            :disabled="busy"
            @click="$emit('copy-selected')"
          >
            <el-icon><CopyDocument /></el-icon>
            <span>复制</span>
          </button>
          <button
            type="button"
            class="dock-action-btn"
            :disabled="busy"
            @click="$emit('cut-selected')"
          >
            <el-icon><Scissor /></el-icon>
            <span>剪切</span>
          </button>
          <button
            v-if="selected.length === 1"
            type="button"
            class="dock-action-btn"
            :disabled="busy"
            @click="$emit('rename-selected')"
          >
            <el-icon><EditPen /></el-icon>
            <span>重命名</span>
          </button>
          <button
            type="button"
            class="dock-action-btn is-danger"
            :disabled="busy"
            @click="$emit('delete-selected')"
          >
            <el-icon><Delete /></el-icon>
            <span>删除</span>
          </button>
        </div>

        <el-button
          text
          size="small"
          class="dock-clear-btn dock-pc-label"
          @click="$emit('clear-selection')"
        >
          取消选择
          </el-button>
        </div>
      </div>
    </transition>
  </Teleport>
</template>

<script setup>
import { computed } from 'vue'
import {
  CopyDocument,
  Delete,
  DocumentCopy,
  EditPen,
  FolderOpened,
  Scissor,
} from '@element-plus/icons-vue'

const props = defineProps({
  selected: { type: Array, default: () => [] },
  selectedSizeText: { type: String, default: '' },
  clipboard: { type: Object, default: null },
  currentName: { type: String, default: '根目录' },
  isSearching: { type: Boolean, default: false },
  busy: { type: Boolean, default: false },
})

defineEmits([
  'move-selected',
  'copy-selected',
  'cut-selected',
  'rename-selected',
  'delete-selected',
  'clear-selection',
  'paste',
  'clear-clipboard',
])

const visible = computed(() => props.selected.length > 0 || Boolean(props.clipboard))

const shortName = (name, max = 18) => {
  const s = String(name || '')
  return s.length > max ? `${s.slice(0, max)}…` : s
}

const selectedTooltip = computed(() => (
  props.selected.map((r) => `${r.is_dir ? '[文件夹]' : '[文件]'} ${r.name}`).join('\n')
))

const clipboardTooltip = computed(() => {
  if (!props.clipboard?.items?.length) return ''
  const action = props.clipboard.mode === 'move' ? '待剪切移动' : '待复制'
  const lines = props.clipboard.items.map((i) => `${i.is_dir ? '[文件夹]' : '[文件]'} ${i.name}`)
  return `${action}（${lines.length} 项）：\n${lines.join('\n')}`
})

const clipboardText = computed(() => {
  const items = props.clipboard?.items || []
  if (!items.length) return ''
  const verb = props.clipboard.mode === 'move' ? '已剪切' : '已复制'
  if (items.length === 1) {
    return `${verb}「${shortName(items[0].name, 16)}」`
  }
  return `${verb}「${shortName(items[0].name, 12)}」等 ${items.length} 项`
})
</script>
