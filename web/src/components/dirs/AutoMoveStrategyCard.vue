<template>
  <div class="config-card">
    <div class="config-card-header">
      <div class="config-card-title">
        <el-icon><Operation /></el-icon>
        <span>归档分流策略</span>
      </div>
      <span v-if="settings.auto_move_last_run" class="last-run-chip">
        上次执行：{{ formatTime(settings.auto_move_last_run) }}
      </span>
    </div>

    <div class="config-form-item">
      <span class="config-label">默认模式：</span>
      <div class="config-control">
        <el-tooltip
          :content="settings.auto_move_mode === 'library'
            ? '总库智能分流（推荐）：自动分发到库内同名剧目文件夹'
            : '一对一精确匹配：仅移动匹配此剧名的文件'"
          placement="top"
        >
          <div class="capsule-toggle" role="group" aria-label="默认归档模式">
            <button
              type="button"
              class="capsule-seg"
              :aria-pressed="settings.auto_move_mode === 'library'"
              :class="{ 'is-active': settings.auto_move_mode === 'library' }"
              @click="emit('change-mode', 'library')"
            >
              总库智能分流
            </button>
            <div class="capsule-divider"></div>
            <button
              type="button"
              class="capsule-seg"
              :aria-pressed="settings.auto_move_mode === 'exact'"
              :class="{ 'is-active': settings.auto_move_mode === 'exact' }"
              @click="emit('change-mode', 'exact')"
            >
              一对一精确匹配
            </button>
          </div>
        </el-tooltip>
      </div>
    </div>

    <!-- 功能特性开关网格 -->
    <div class="feature-switches-grid">
      <div class="feature-switch-pill" :class="{ 'is-active': settings.auto_move_season_folder }">
        <div class="feature-meta">
          <span class="feature-name">按季入库</span>
          <span class="feature-hint">归入对应 Season/第一季 文件夹</span>
        </div>
        <el-switch v-model="settings.auto_move_season_folder" @change="emit('save')" />
      </div>

      <div class="feature-switch-pill" :class="{ 'is-active': settings.auto_move_fuzzy_t2s }">
        <div class="feature-meta">
          <span class="feature-name">简繁互通</span>
          <span class="feature-hint">繁体与简体剧名智能互通命中</span>
        </div>
        <el-switch v-model="settings.auto_move_fuzzy_t2s" @change="emit('save')" />
      </div>

      <div class="feature-switch-pill" :class="{ 'is-active': settings.auto_move_scan_subdirs }">
        <div class="feature-meta">
          <span class="feature-name">穿透子文件夹</span>
          <span class="feature-hint">检索源目录下最多 2 层子文件夹（兼容 剧名/Season 目录）</span>
        </div>
        <el-switch v-model="settings.auto_move_scan_subdirs" @change="emit('save')" />
      </div>

      <div class="feature-switch-pill" :class="{ 'is-active': settings.auto_move_dedup_by_episode }">
        <div class="feature-meta">
          <span class="feature-name">按季集查重</span>
          <span class="feature-hint">同剧目标已有同季同集视频时跳过，防多版本重复</span>
        </div>
        <el-switch v-model="settings.auto_move_dedup_by_episode" @change="emit('save')" />
      </div>

      <div class="feature-switch-pill" :class="{ 'is-active': settings.auto_move_dir_match_root_files }">
        <div class="feature-meta">
          <span class="feature-name">云下载根目录单文件</span>
          <span class="feature-hint">云下载任务直接落在根目录的单文件也按文件名匹配（默认关闭）</span>
        </div>
        <el-switch v-model="settings.auto_move_dir_match_root_files" @change="emit('save')" />
      </div>

      <div class="feature-switch-pill" :class="{ 'is-active': settings.auto_move_notify }">
        <div class="feature-meta">
          <span class="feature-name">推送通知</span>
          <span class="feature-hint">归档完成后推送汇总明细</span>
        </div>
        <el-switch v-model="settings.auto_move_notify" @change="emit('save')" />
      </div>
    </div>
  </div>
</template>

<script setup>
import { formatTime } from './autoMoveUtils'

defineProps({
  settings: { type: Object, required: true },
})

const emit = defineEmits(['change-mode', 'save'])
</script>
