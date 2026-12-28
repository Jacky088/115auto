<template>
  <div class="files-toolbar">
    <el-button type="primary" plain @click="$emit('mkdir')">
      <el-icon><FolderAdd /></el-icon>
      <span>新建文件夹</span>
    </el-button>
    <el-button plain @click="$emit('open-recycle-bin')">
      <el-icon><DeleteFilled /></el-icon>
      <span>回收站</span>
    </el-button>

    <span class="files-hint">单击选中 · 双击打开 · 右键更多</span>

    <div class="toolbar-filters">
      <el-dropdown trigger="click" :disabled="loading" @command="onSortCommand">
        <button
          type="button"
          class="sort-trigger"
          :disabled="loading"
          :aria-label="`排序方式：${sortLabel}${sortOrder === 'asc' ? '升序' : '降序'}，点击切换`"
        >
          <el-icon :size="14"><Sort /></el-icon>
          <span>{{ sortLabel }} {{ sortOrder === 'asc' ? '↑' : '↓' }}</span>
        </button>
        <template #dropdown>
          <el-dropdown-menu>
            <el-dropdown-item command="sort:name">{{ sortBy === 'name' ? '✓ ' : '' }}按名称</el-dropdown-item>
            <el-dropdown-item command="sort:mtime">{{ sortBy === 'mtime' ? '✓ ' : '' }}修改时间</el-dropdown-item>
            <el-dropdown-item command="sort:ptime">{{ sortBy === 'ptime' ? '✓ ' : '' }}创建时间</el-dropdown-item>
            <el-dropdown-item divided command="order">
              切换为{{ sortOrder === 'asc' ? '降序 ↓' : '升序 ↑' }}
            </el-dropdown-item>
          </el-dropdown-menu>
        </template>
      </el-dropdown>
    </div>
  </div>
</template>

<script setup>
import { computed } from 'vue'
import {
  DeleteFilled,
  FolderAdd,
  Sort,
} from '@element-plus/icons-vue'

const props = defineProps({
  loading: { type: Boolean, default: false },
  sortBy: { type: String, default: 'name' },
  sortOrder: { type: String, default: 'asc' },
})

const emit = defineEmits([
  'mkdir',
  'open-recycle-bin',
  'update:sortBy',
  'toggle-sort-order',
])

const sortLabel = computed(() => ({
  name: '名称',
  mtime: '修改时间',
  ptime: '创建时间',
}[props.sortBy] || '名称'))

const onSortCommand = (cmd) => {
  if (cmd === 'order') {
    emit('toggle-sort-order')
    return
  }
  if (typeof cmd === 'string' && cmd.startsWith('sort:')) {
    emit('update:sortBy', cmd.slice(5))
  }
}
</script>
