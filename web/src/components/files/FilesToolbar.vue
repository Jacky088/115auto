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

    <div class="toolbar-filters">
      <el-select
        :model-value="fileType"
        :disabled="loading"
        class="filter-select"
        aria-label="文件类型筛选"
        @update:model-value="$emit('update:fileType', $event)"
      >
        <el-option :value="0" label="全部类型" />
        <el-option :value="4" label="视频" />
        <el-option :value="2" label="图片" />
        <el-option :value="5" label="压缩包" />
        <el-option :value="1" label="文档" />
        <el-option :value="3" label="音频" />
      </el-select>
      <el-select
        :model-value="sortBy"
        :disabled="loading"
        class="sort-select"
        aria-label="排序字段"
        @update:model-value="$emit('update:sortBy', $event)"
      >
        <el-option value="name" label="按名称" />
        <el-option value="mtime" label="修改时间" />
        <el-option value="ptime" label="创建时间" />
      </el-select>
      <el-button
        class="order-btn"
        :disabled="loading"
        :title="sortOrder === 'asc' ? '当前升序，点击切换降序' : '当前降序，点击切换升序'"
        @click="$emit('toggle-sort-order')"
      >
        <el-icon><Sort /></el-icon>
        <span>{{ sortOrder === 'asc' ? '升序' : '降序' }}</span>
      </el-button>
    </div>
  </div>
</template>

<script setup>
import {
  DeleteFilled,
  FolderAdd,
  Sort,
} from '@element-plus/icons-vue'

defineProps({
  loading: { type: Boolean, default: false },
  fileType: { type: Number, default: 0 },
  sortBy: { type: String, default: 'name' },
  sortOrder: { type: String, default: 'asc' },
})

defineEmits([
  'mkdir',
  'open-recycle-bin',
  'update:fileType',
  'update:sortBy',
  'toggle-sort-order',
])
</script>
