<template>
  <div class="section-card cfg-card-wide">
    <div class="section-title">四大模块功能总开关与自动化调度</div>
    <div class="cfg-card-body">
      <div class="feature-switches-grid">
        <div class="feature-switch-pill module-pill" :class="{ 'is-active': cfg.media_organize_enabled }">
          <div class="module-pill-top">
            <div class="feature-meta">
              <span class="feature-name">目录整理</span>
              <span class="feature-hint">关闭后禁止手动整理与定时整理</span>
            </div>
            <el-switch v-model="cfg.media_organize_enabled" @change="onMasterOrganizeChange" />
          </div>
          <div class="module-notify-row">
            <span class="notify-label">🔔 完成后推送通知</span>
            <el-switch v-model="cfg.media_organize_notify" size="small" :disabled="!cfg.media_organize_enabled" />
          </div>
        </div>
        <div class="feature-switch-pill module-pill" :class="{ 'is-active': cfg.media_scrape_enabled }">
          <div class="module-pill-top">
            <div class="feature-meta">
              <span class="feature-name">媒体刮削</span>
              <span class="feature-hint">关闭后禁止手动刮削与入库自动刮削</span>
            </div>
            <el-switch v-model="cfg.media_scrape_enabled" @change="onMasterScrapeChange" />
          </div>
          <div class="module-notify-row">
            <span class="notify-label">🔔 完成后推送通知</span>
            <el-switch v-model="cfg.media_scrape_notify" size="small" :disabled="!cfg.media_scrape_enabled" />
          </div>
        </div>
        <div class="feature-switch-pill module-pill" :class="{ 'is-active': cfg.media_strm_enabled }">
          <div class="module-pill-top">
            <div class="feature-meta">
              <span class="feature-name">STRM 生成</span>
              <span class="feature-hint">关闭后禁止手动重建及增量写入 .strm</span>
            </div>
            <el-switch v-model="cfg.media_strm_enabled" @change="onMasterStrmChange" />
          </div>
          <div class="module-notify-row">
            <span class="notify-label">🔔 完成后推送通知</span>
            <el-switch v-model="cfg.media_strm_notify" size="small" :disabled="!cfg.media_strm_enabled" />
          </div>
        </div>
        <div class="feature-switch-pill module-pill" :class="{ 'is-active': cfg.media_dedupe_enabled }">
          <div class="module-pill-top">
            <div class="feature-meta">
              <span class="feature-name">重复清理</span>
              <span class="feature-hint">关闭后禁止扫描预览与移入回收站</span>
            </div>
            <el-switch v-model="cfg.media_dedupe_enabled" />
          </div>
          <div class="module-notify-row">
            <span class="notify-label">🔔 完成后推送通知</span>
            <el-switch v-model="cfg.media_dedupe_notify" size="small" :disabled="!cfg.media_dedupe_enabled" />
          </div>
        </div>
      </div>
      <div class="tip-block mt8">
        所有模块默认关闭以防误操作；关闭总开关不会清除已配置的目录或清理规则，随时开启并保存即可恢复使用。
      </div>

      <!-- 自动化调度（合并至总开关下方，逻辑一脉相承） -->
      <div class="cfg-sub-divider">自动化调度（定时与增量）</div>
      <el-form-item label="自动触发开关">
        <div class="feature-switches-grid">
          <div class="feature-switch-pill" :class="{ 'is-active': cfg.media_organize_schedule_enabled }">
            <div class="feature-meta">
              <span class="feature-name">定时整理</span>
              <span class="feature-hint">{{ canOrgSchedule ? '后台无人值守自动扫描并执行目录整理' : orgScheduleHint }}</span>
            </div>
            <el-switch v-model="cfg.media_organize_schedule_enabled" :disabled="!canOrgSchedule && !cfg.media_organize_schedule_enabled" />
          </div>
          <div class="feature-switch-pill" :class="{ 'is-active': cfg.media_scrape_auto_on_new }">
            <div class="feature-meta">
              <span class="feature-name">新片/洗版自动增量刮削</span>
              <span class="feature-hint">{{ canScrapeAuto ? '仅对新入库/新整理影片生效（存量旧片请先手动刮削）' : scrapeAutoHint }}</span>
            </div>
            <el-switch v-model="cfg.media_scrape_auto_on_new" :disabled="!canScrapeAuto && !cfg.media_scrape_auto_on_new" />
          </div>
          <div class="feature-switch-pill" :class="{ 'is-active': cfg.media_strm_auto_on_scrape && canStrmAuto }">
            <div class="feature-meta">
              <span class="feature-name">刮削后自动增量生成 STRM</span>
              <span class="feature-hint">{{ canStrmAuto ? '刮削落盘后自动顺带写入本地 .strm（无需额外请求 115）' : strmAutoHint }}</span>
            </div>
            <el-switch v-model="cfg.media_strm_auto_on_scrape" :disabled="!canStrmAuto && !cfg.media_strm_auto_on_scrape" />
          </div>
        </div>
        <div v-if="!canOrgSchedule || !canScrapeAuto || !canStrmAuto" class="tip-box is-warn mt8" style="width: 100%; display: flex; flex-direction: column; gap: 6px">
          <div v-if="!canOrgSchedule" style="display: flex; align-items: center; justify-content: space-between; gap: 8px; flex-wrap: wrap">
            <span>⚠️ <b>定时整理</b>未就绪：{{ orgScheduleHint }}</span>
            <el-button link type="primary" size="small" @click="switchTab?.('organize')">前往「目录整理」配置 →</el-button>
          </div>
          <div v-if="!canScrapeAuto" style="display: flex; align-items: center; justify-content: space-between; gap: 8px; flex-wrap: wrap">
            <span>⚠️ <b>自动增量刮削</b>未就绪：{{ scrapeAutoHint }}</span>
            <el-button link type="primary" size="small" @click="status?.tmdb_configured ? switchTab?.('scrape') : $router.push('/subscriptions')">
              {{ status?.tmdb_configured ? '前往「媒体刮削」配置 →' : '前往「订阅追剧」配置 TMDB →' }}
            </el-button>
          </div>
          <div v-if="!canStrmAuto" style="display: flex; align-items: center; justify-content: space-between; gap: 8px; flex-wrap: wrap">
            <span>⚠️ <b>自动增量生成 STRM</b>未就绪：{{ strmAutoHint }}</span>
            <el-button link type="primary" size="small" @click="switchTab?.('strm')">前往「STRM 生成」查看 →</el-button>
          </div>
        </div>
      </el-form-item>

      <template v-if="cfg.media_organize_schedule_enabled">
        <div class="config-form-item mb12">
          <span class="config-label">调度方式：</span>
          <div class="config-control">
            <el-tooltip
              :content="cfg.media_organize_schedule_type === 'interval'
                ? '固定间隔：按设定间隔周期性整理'
                : '当前为【每天固定时间点】：在每天设定的指定时间点准时排队扫描并整理'"
              placement="top"
            >
              <div class="seg-group" role="group" aria-label="调度方式">
                <button
                  type="button"
                  class="seg-btn"
                  :class="{ active: cfg.media_organize_schedule_type === 'interval' }"
                  @click="changeScheduleType('interval')"
                >
                  固定间隔轮询
                </button>
                <button
                  type="button"
                  class="seg-btn"
                  :class="{ active: cfg.media_organize_schedule_type === 'fixed_times' }"
                  @click="changeScheduleType('fixed_times')"
                >
                  每天固定时间点
                </button>
              </div>
            </el-tooltip>
          </div>
        </div>

        <div v-if="cfg.media_organize_schedule_type === 'interval'" class="config-form-item mb12">
          <span class="config-label">间隔时长：</span>
          <div class="config-control">
            <el-select v-model="cfg.media_organize_schedule_hours" style="width: 170px">
              <el-option label="每 2 小时" :value="2" />
              <el-option label="每 4 小时" :value="4" />
              <el-option label="每 6 小时" :value="6" />
              <el-option label="每 8 小时" :value="8" />
              <el-option label="每 12 小时" :value="12" />
              <el-option label="每 24 小时" :value="24" />
              <el-option label="每 48 小时" :value="48" />
            </el-select>
          </div>
        </div>

        <div v-else class="fixed-times-layout mb12">
          <div class="config-form-item">
            <span class="config-label">已设时段：</span>
            <div class="fixed-tags-scroll">
              <el-tag
                v-for="t in (cfg.media_organize_fixed_times || [])"
                :key="t"
                closable
                :type="isOutsideRiskWindow(t) ? 'warning' : 'primary'"
                effect="light"
                class="fixed-time-tag"
                @close="removeFixedTime(t)"
              >
                {{ t }}{{ isOutsideRiskWindow(t) ? '（时段外顺延）' : '' }}
              </el-tag>
              <span v-if="!(cfg.media_organize_fixed_times || []).length" class="empty-tag-tip">
                暂未配置时间点，请在下方选择并添加
              </span>
            </div>
          </div>
          <div v-if="hasOutsideRiskTimes" class="tip-box is-warn mb12">
            ⚠️ 标为橙色的时间点位于系统「风控管理」允许时段（{{ cfg.risk_schedule_start }} ~ {{ cfg.risk_schedule_end }}）之外，到点后将自动等待至允许时段开启时顺延执行。
          </div>

          <div class="config-form-item">
            <span class="config-label">添加时段：</span>
            <div class="time-select-row">
              <el-time-select
                v-model="newFixedTime"
                start="00:00"
                step="01:00"
                end="23:00"
                placeholder="选择时间点"
                style="width: 140px"
              />
              <el-button type="primary" plain :disabled="!newFixedTime" @click="addFixedTime">
                <el-icon><Plus /></el-icon>
                <span>添加时段</span>
              </el-button>
            </div>
          </div>
        </div>

        <div v-if="nextRuns && nextRuns.length" class="prediction-box">
          <div class="prediction-header">
            <el-icon style="color: var(--el-color-primary)"><Calendar /></el-icon>
            <span>接下来 2 天（48 小时）预计开启时间点：</span>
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
      </template>
    </div>
  </div>
</template>

<script setup>
import { computed, ref } from 'vue'
import { Calendar, Plus } from '@element-plus/icons-vue'
import { toast } from '../../api'
import { alertWarning } from '../../composables/confirmDialog'

const props = defineProps({
  cfg: { type: Object, required: true },
  status: { type: Object, default: () => ({}) },
  nextRuns: { type: Array, default: () => [] },
  canOrgSchedule: { type: Boolean, default: false },
  orgScheduleHint: { type: String, default: '' },
  canScrapeAuto: { type: Boolean, default: false },
  scrapeAutoHint: { type: String, default: '' },
  canStrmAuto: { type: Boolean, default: false },
  strmAutoHint: { type: String, default: '' },
  switchTab: { type: Function, default: null },
})

const newFixedTime = ref('')

function onMasterOrganizeChange(val) {
  if (!val && props.cfg.media_organize_schedule_enabled) {
    props.cfg.media_organize_schedule_enabled = false
  }
}

function onMasterScrapeChange(val) {
  if (!val && props.cfg.media_scrape_auto_on_new) {
    props.cfg.media_scrape_auto_on_new = false
  }
  if (!val && props.cfg.media_strm_auto_on_scrape) {
    props.cfg.media_strm_auto_on_scrape = false
  }
}

function onMasterStrmChange(val) {
  if (!val && props.cfg.media_strm_auto_on_scrape) {
    props.cfg.media_strm_auto_on_scrape = false
  }
}

function isOutsideRiskWindow(hm) {
  if (!props.cfg.risk_schedule_enabled) return false
  const s = String(props.cfg.risk_schedule_start || '22:00').padStart(5, '0')
  const e = String(props.cfg.risk_schedule_end || '08:00').padStart(5, '0')
  const cur = String(hm || '').padStart(5, '0')
  if (!s || !e || s === e) return false
  return s <= e ? (cur < s || cur > e) : (cur < s && cur > e)
}

const hasOutsideRiskTimes = computed(() =>
  (props.cfg.media_organize_fixed_times || []).some(isOutsideRiskWindow),
)

function changeScheduleType(type) {
  if (props.cfg.media_organize_schedule_type === type) return
  props.cfg.media_organize_schedule_type = type
  if (type === 'fixed_times' && (!props.cfg.media_organize_fixed_times || !props.cfg.media_organize_fixed_times.length)) {
    props.cfg.media_organize_fixed_times = ['06:00', '12:00', '18:00']
    toast.info('已为您预置常用时间点 06:00、12:00、18:00，请点击「保存设置」生效')
  }
}

function addFixedTime() {
  if (!newFixedTime.value) return
  const raw = newFixedTime.value.trim()
  const m = raw.match(/^([01]?\d|2[0-3]):([0-5]\d)$/)
  if (!m) {
    newFixedTime.value = ''
    alertWarning({ title: '时间格式不合法', message: '时间格式须为 HH:MM（如 06:00）。' })
    return
  }
  const t = `${String(Number(m[1])).padStart(2, '0')}:${m[2]}`
  const cur = Array.isArray(props.cfg.media_organize_fixed_times) ? [...props.cfg.media_organize_fixed_times] : []
  if (cur.includes(t)) {
    newFixedTime.value = ''
    toast.info('该时间点已存在')
    return
  }
  cur.push(t)
  cur.sort()
  props.cfg.media_organize_fixed_times = cur
  newFixedTime.value = ''
}

function removeFixedTime(t) {
  const cur = (props.cfg.media_organize_fixed_times || []).filter(x => x !== t)
  const isScheduleActive = props.cfg.media_organize_schedule_enabled && props.cfg.media_organize_schedule_type === 'fixed_times'
  if (isScheduleActive && cur.length === 0) {
    alertWarning({ title: '无法移除最后一个时间点', message: '定时整理处于开启状态，固定时间点至少需保留一个；若要清空，请先关闭定时整理开关。' })
    return
  }
  props.cfg.media_organize_fixed_times = cur
}
</script>

<style scoped>
.cfg-sub-divider {
  margin: 16px 0 12px;
  padding-top: 14px;
  border-top: 1px dashed var(--saas-line, rgba(148, 163, 184, 0.35));
  font-size: 13.5px;
  font-weight: 600;
  color: var(--saas-text-main);
}
</style>
