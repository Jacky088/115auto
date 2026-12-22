<template>
  <!-- 卡片 B：调度计划与时间预测 -->
  <div class="config-card">
    <div class="config-card-header">
      <div class="config-card-title">
        <el-icon><Timer /></el-icon>
        <span>定时计划调度</span>
      </div>
      <el-tooltip content="受系统设置防风控定时计划保护" placement="top" effect="dark">
        <span class="schedule-risk-badge">
          <el-icon><Lock /></el-icon> 受防风控时段保护
        </span>
      </el-tooltip>
    </div>

    <div class="tip-box is-neutral" style="margin-bottom: 10px">
      执行周期同时受防风控允许时段管辖，时段外触发将自动顺延，避免深夜高频写操作。
    </div>

    <div class="config-form-item">
      <span class="config-label">调度方式：</span>
      <div class="config-control">
        <el-tooltip
          :content="settings.auto_move_schedule_type === 'interval'
            ? '固定间隔：按设定间隔周期性归档'
            : '当前为【每天固定时间点】：在每天设定的指定整点准时排队扫描并归档'"
          placement="top"
        >
          <div class="capsule-toggle" role="group" aria-label="调度方式">
            <button
              type="button"
              class="capsule-seg"
              :aria-pressed="settings.auto_move_schedule_type === 'interval'"
              :class="{ 'is-active': settings.auto_move_schedule_type === 'interval' }"
              @click="emit('change-schedule-type', 'interval')"
            >
              固定间隔轮询
            </button>
            <div class="capsule-divider"></div>
            <button
              type="button"
              class="capsule-seg"
              :aria-pressed="settings.auto_move_schedule_type === 'fixed_times'"
              :class="{ 'is-active': settings.auto_move_schedule_type === 'fixed_times' }"
              @click="emit('change-schedule-type', 'fixed_times')"
            >
              每天固定时间点
            </button>
          </div>
        </el-tooltip>
      </div>
    </div>

    <!-- 间隔模式配置 -->
    <div v-if="settings.auto_move_schedule_type === 'interval'" class="config-form-item">
      <span class="config-label">间隔时长：</span>
      <div class="config-control">
        <el-select :model-value="settings.auto_move_interval_hours" style="width: 170px" @update:model-value="(v) => emit('update-interval', v)">
          <el-option label="每 2 小时" :value="2" />
          <el-option label="每 4 小时" :value="4" />
          <el-option label="每 6 小时" :value="6" />
          <el-option label="每 8 小时" :value="8" />
          <el-option label="每 12 小时" :value="12" />
          <el-option label="每 24 小时" :value="24" />
        </el-select>
      </div>
    </div>

    <!-- 固定时间点配置 -->
    <div v-else class="fixed-times-layout">
      <div class="config-form-item">
        <span class="config-label">已设时段：</span>
        <div class="fixed-tags-scroll">
          <el-tag
            v-for="t in (settings.auto_move_fixed_times || [])"
            :key="t"
            closable
            type="primary"
            effect="light"
            class="fixed-time-tag"
            @close="emit('remove-time', t)"
          >
            {{ t }}
          </el-tag>
          <span v-if="!(settings.auto_move_fixed_times || []).length" class="empty-tag-tip">
            暂未配置时间点，请在下方选择并添加
          </span>
        </div>
      </div>

      <div class="config-form-item">
        <span class="config-label">添加时段：</span>
        <div class="time-select-row">
          <el-time-select
            v-model="localTime"
            start="00:00"
            step="01:00"
            end="23:00"
            placeholder="选择时间点"
            style="width: 140px"
          />
          <el-button type="primary" plain :disabled="!localTime" @click="onAddTime">
            <el-icon><Plus /></el-icon>
            <span>添加时段</span>
          </el-button>
        </div>
      </div>
    </div>

    <!-- 未来 48 小时执行时间预测嵌入 -->
    <div v-if="nextRuns && nextRuns.length" class="prediction-box">
      <div class="prediction-header">
        <el-icon style="color: var(--el-color-primary)"><Calendar /></el-icon>
        <span>{{ !settings.auto_move_enabled ? '按当前设定（总开关开启后生效）预计时间点：' : (systemRunning ? '接下来 2 天（48 小时）预计执行时间点：' : '定时已开启（点击顶栏「开始运行」后按下列时间点执行）：') }}</span>
      </div>
      <div class="prediction-tags">
        <el-tag
          v-for="(timeStr, idx) in nextRuns"
          :key="idx"
          size="small"
          :type="idx === 0 ? 'success' : 'info'"
          :effect="idx === 0 ? 'light' : 'plain'"
          class="prediction-chip"
        >
          {{ timeStr }}
        </el-tag>
      </div>
    </div>
  </div>
</template>

<script setup>
import { ref } from 'vue'

defineProps({
  settings: { type: Object, required: true },
  nextRuns: { type: Array, default: () => [] },
  systemRunning: { type: Boolean, default: false },
})
const emit = defineEmits(['change-schedule-type', 'add-time', 'remove-time', 'update-interval'])
const localTime = ref('')
const onAddTime = () => {
  if (!localTime.value) return
  emit('add-time', localTime.value)
  localTime.value = ''
}
</script>
