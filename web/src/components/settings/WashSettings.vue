<template>
  <div class="wash-settings-group">
    <!-- 订阅质量与洗版 -->
    <div class="section-card">
      <div class="section-title">订阅转存画质过滤与追更洗版</div>
      <el-form-item label="质量策略">
        <div class="switch-row">
          <el-switch
            v-model="f.quality_policy_enabled"
            @change="(v) => { if (!v) f.wash_enabled = false }"
          />
          <span class="tip">
            开启后按标题识别画质（分辨率/来源/编码）：同一订阅的同一集出现多份分享时自动择优，
            画质相同时不再重复转存。识别不出画质的一律放行，不会误拦正常资源
          </span>
        </div>
      </el-form-item>
      <el-form-item label="最低画质">
        <el-select v-model="f.quality_min_resolution" :disabled="!f.quality_policy_enabled" style="width: 200px">
          <el-option label="不限" value="" />
          <el-option label="720p 及以上" value="720p" />
          <el-option label="1080p 及以上" value="1080p" />
          <el-option label="2160p (4K)" value="2160p" />
        </el-select>
        <div class="tip-box mt8" style="width: 100%">明确识别为低于该画质的分享直接跳过；订阅页可为单个订阅单独设置（优先于此处）</div>
      </el-form-item>
      <el-form-item label="洗版升级">
        <div class="switch-row">
          <el-switch v-model="f.wash_enabled" :disabled="!f.quality_policy_enabled" />
          <span class="tip">
            同一集出现更高画质时自动转存新版，并把旧版移入下方归档目录（只移动、不删除，可随时取回）
            <span v-if="!f.quality_policy_enabled" class="warn-text">（需先开启上方「质量策略」）</span>
          </span>
        </div>
      </el-form-item>
      <el-form-item label="旧版归档目录" :required="!!f.wash_enabled">
        <div class="dir-pick-row">
          <el-button class="dir-btn" @click="washPickerOpen = true">
            <el-icon><FolderOpened /></el-icon>
            <span>{{ f.wash_archive_dir || '点击选择 115 网盘目录' }}</span>
          </el-button>
          <el-button v-if="f.wash_archive_dir" text @click="clearArchiveDir">清空</el-button>
        </div>
        <div v-if="f.wash_enabled && !f.wash_archive_dir" class="tip-box is-warn" style="width: 100%; margin-top: 6px">
          已开启「洗版升级」，请先选择上方「旧版归档目录」，否则无法保存。
        </div>
        <div class="tip-box mt8" style="width: 100%">开启洗版升级（或媒体中心「高画质替换」）必须先在此选择该目录，两处共用同一目录；升级/替换时旧版只会被移入此处，不会删除。</div>
      </el-form-item>
    </div>

    <DirPicker v-model="washPickerOpen" title="选择洗版旧版归档目录" memory-key="wash-archive" @pick="onWashArchivePicked" />
  </div>
</template>

<script setup>
import { ref } from 'vue'
import { FolderOpened } from '@element-plus/icons-vue'
import DirPicker from '../DirPicker.vue'
import { alertWarning, confirmAction } from '../../composables/confirmDialog'

const props = defineProps({
  f: {
    type: Object,
    required: true,
  },
})

const emit = defineEmits(['dirty'])

const washPickerOpen = ref(false)

const onWashArchivePicked = (path) => {
  const p = String(path || '').trim()
  if (!p) return
  if (p === '/') {
    alertWarning({ title: '目录选择无效', message: '归档目录不能是网盘根目录，请选择或新建一个子目录' })
    return
  }
  props.f.wash_archive_dir = p
  emit('dirty')
}

const clearArchiveDir = async () => {
  const ok = await confirmAction({
    title: '清空旧版归档目录？',
    message: '清空后若开启洗版升级将因未指定归档目录而无法归档旧版本。',
    confirmText: '清空',
    danger: true,
  })
  if (!ok) return
  props.f.wash_archive_dir = ''
  emit('dirty')
}
</script>
