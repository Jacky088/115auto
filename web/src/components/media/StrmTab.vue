<template>
  <div class="media-pipeline">
    <!-- 节点 1：STRM 环境概览 -->
    <div class="pipe-node">
      <div class="pipe-dot">1</div>
      <div class="pipe-box">
        <div class="pipe-head has-body">
          <div class="pipe-title">STRM 环境概览</div>
          <div class="step-ops">
            <el-button size="small" plain @click="switchTab('settings')">前往「策略与设置」配置 →</el-button>
          </div>
        </div>

        <div v-if="!strmEnabled" class="tip-box is-warn mb12" style="display: flex; align-items: center; justify-content: space-between; gap: 10px; flex-wrap: wrap">
          <span>⚠️ 「STRM 生成」功能总开关当前已关闭，手动执行与刮削自动写入均已停用。</span>
          <el-button type="primary" plain size="small" @click="switchTab('settings')">前往开启 →</el-button>
        </div>
        <div v-else-if="!status.strm_configured" class="tip-box is-warn mb12" style="display: flex; align-items: center; justify-content: space-between; gap: 10px; flex-wrap: wrap">
          <span>⚠️ 尚未完善 OpenList 公网地址或挂载路径前缀，请先在「策略与设置 → STRM 直链与 Emby 联动」保存配置。</span>
          <el-button type="primary" plain size="small" @click="switchTab('settings')">去配置 OpenList →</el-button>
        </div>

        <div class="strm-summary-grid">
          <div class="strm-stat-box">
            <span class="strm-stat-label">模块总开关</span>
            <el-tag :type="strmEnabled ? 'success' : 'info'" size="small" effect="plain">
              {{ strmEnabled ? '已开启' : '已关闭' }}
            </el-tag>
          </div>
          <div class="strm-stat-box">
            <span class="strm-stat-label">OpenList 链路配置</span>
            <el-tag :type="status.strm_configured ? 'success' : 'warning'" size="small" effect="plain">
              {{ status.strm_configured ? '已就绪' : '待配置' }}
            </el-tag>
          </div>
          <div class="strm-stat-box">
            <span class="strm-stat-label">可生成影视任务</span>
            <strong class="strm-stat-val">{{ status.counts?.strm_ready || 0 }} 项</strong>
          </div>
          <div class="strm-stat-box">
            <span class="strm-stat-label">上次全量生成</span>
            <span class="strm-stat-val">{{ status.last_run?.strm ? fmtTime(status.last_run.strm) : '尚未执行' }}</span>
          </div>
        </div>
      </div>
    </div>

    <!-- 节点 2：执行控制 -->
    <div class="pipe-node">
      <div class="pipe-dot">2</div>
      <div class="pipe-box">
        <div class="pipe-head">
          <div class="pipe-title">执行控制</div>
          <div class="step-actions">
            <span class="step-meta">
              就绪任务 {{ status.counts?.strm_ready || 0 }} 部 · 上次运行：{{ status.last_run?.strm ? fmtTime(status.last_run.strm) : '尚未执行' }}
            </span>
            <el-tooltip :content="strmBtnTip" :disabled="!strmBtnDisabled" placement="top" effect="dark">
              <span>
                <el-button
                  class="btn-strm"
                  size="default"
                  :disabled="strmBtnDisabled"
                  :loading="startingStrm || status.gate?.strm_running"
                  @click="runStrm"
                >
                  🚀 立即生成 / 重建 STRM
                </el-button>
              </span>
            </el-tooltip>
          </div>
        </div>

        <div v-if="status.gate?.active_mode === 'strm'" class="running-banner">
          <div class="rb-left">
            <el-tag effect="dark" size="small" style="background: #7c3aed; border-color: #7c3aed; color: #fff">STRM 生成执行中</el-tag>
            <span class="rb-phase">{{ strmPhaseLabel }}</span>
            <span class="rb-label">{{ activeProgressLabel }}</span>
          </div>
          <div class="rb-right">
            <el-progress
              v-if="progressPercent > 0"
              :percentage="progressPercent"
              :stroke-width="10"
              style="width: 180px"
            />
            <el-button type="danger" size="small" plain :loading="stopping" @click="stopMedia">
              安全中断（处理完当前片目后停止）
            </el-button>
          </div>
        </div>
      </div>
    </div>

    <!-- 节点 3：最近一轮 STRM 战报 -->
    <div class="pipe-node">
      <div class="pipe-dot">3</div>
      <div class="pipe-box pipe-ledger">
        <div class="pipe-head has-body">
          <div class="pipe-title">最近一轮 STRM 战报</div>
          <div class="step-ops">
            <el-button size="small" plain :loading="reportLoading" @click="loadLogs">🔄 刷新</el-button>
            <el-button link type="primary" size="small" @click="$router.push('/transfers?tab=strm')">
              查看完整 STRM 记录 →
            </el-button>
          </div>
        </div>

        <template v-if="!latestReport.empty">
          <div class="commit-bar" style="margin-bottom: 10px">
            <div class="cb-stats" style="display: flex; align-items: center; gap: 8px; flex-wrap: wrap">
              <el-tag size="small" effect="plain">{{ latestReport.trigger === 'scrape' ? '刮削联动' : (latestReport.trigger === 'schedule' ? '定时执行' : '手动执行') }}</el-tag>
              <span class="step-meta">
                {{ fmtTime(latestReport.finished_at) }}
                <template v-if="latestReport.batch_id && latestReport.batch_id !== 'latest'"> · #{{ latestReport.batch_id }}</template>
              </span>
              <el-tag type="success" effect="light" size="small">生成 / 更新 {{ latestReport.files_written || 0 }} 个 .strm</el-tag>
              <el-tag v-if="(latestReport.files_unchanged || 0) > 0" type="info" effect="plain" size="small">
                无需变更 {{ latestReport.files_unchanged }} 个
              </el-tag>
              <el-tag v-if="latestReport.tasks_ok > 0" type="primary" effect="light" size="small">涉及 {{ latestReport.tasks_ok }} 部作品</el-tag>
              <el-tag :type="embyTagType" effect="plain" size="small">{{ embyLabel }}</el-tag>
            </div>
          </div>

          <div v-if="latestReport.warnings && latestReport.warnings.length" class="tip-box is-warn mt8">
            <div v-for="(w, i) in latestReport.warnings" :key="i">{{ w }}</div>
          </div>

          <el-table v-if="latestReport.groups && latestReport.groups.length" :data="latestReport.groups" size="small" stripe>
            <el-table-column label="作品 / 剧集" min-width="200" show-overflow-tooltip>
              <template #default="{ row }">
                <span>{{ row.media_type === 'tv' ? '📺' : '🎬' }} {{ row.title }}</span>
                <span v-if="row.year" class="step-meta"> ({{ row.year }})</span>
                <el-tag v-if="row.tmdb_id" size="small" effect="plain" style="margin-left: 6px">TMDB {{ row.tmdb_id }}</el-tag>
              </template>
            </el-table-column>
            <el-table-column label="生成数量" width="140">
              <template #default="{ row }">{{ row.count }} 个 .strm</template>
            </el-table-column>
            <el-table-column prop="meta_dir" label="本地元数据目录" min-width="220" show-overflow-tooltip />
          </el-table>
          <div v-else class="empty-box">
            本轮未写入新的 .strm 文件（可能无可生成任务或已达标）。
          </div>
          <div v-if="(latestReport.total_groups || 0) > (latestReport.groups?.length || 0)" class="tip-block mt8">
            … 其余 {{ latestReport.total_groups - latestReport.groups.length }} 部作品未展开，完整逐文件 .strm 路径与映射直链请前往「记录查询 → STRM 记录」。
          </div>
        </template>
        <div v-else class="empty-box">
          暂无 STRM 战报。配置 OpenList 并点击上方「立即生成 / 重建 STRM」后，此处将展示最近一轮生成战报与 Emby 联动状态。
        </div>
      </div>
    </div>
  </div>
</template>

<script setup>
import { computed, inject, ref } from 'vue'
import { api, errMsg, fmtTime, toast } from '../../api'
import { confirmAction } from '../../composables/confirmDialog'

const {
  status,
  isBusy,
  activeProgressLabel,
  progressPercent,
  stopping,
  stopMedia,
  loadStatus,
  switchTab,
} = inject('mediaCtx')

const startingStrm = ref(false)
const reportLoading = ref(false)
const latestReport = ref({ empty: true })
const logsLoaded = ref(false)

const embyLabel = computed(() => ({
  notified: 'Emby 联动：已通知刷新',
  failed: 'Emby 联动：通知失败',
  skipped: 'Emby 联动：未配置',
  idle: 'Emby 联动：无新增跳过',
  disabled: 'Emby 联动：未开启',
}[latestReport.value?.emby_status] || 'Emby 联动：未开启'))

const embyTagType = computed(() => ({
  notified: 'success',
  failed: 'danger',
  skipped: 'warning',
}[latestReport.value?.emby_status] || 'info'))

const strmEnabled = computed(() => !!status.value.enabled?.strm)

const strmBtnDisabled = computed(() =>
  !status.value.running || !strmEnabled.value || !status.value.strm_configured || isBusy.value,
)

const strmBtnTip = computed(() => {
  if (!status.value.running) return '顶栏系统处于停止状态，请先启动系统'
  if (!strmEnabled.value) return '「STRM 生成」总开关已关闭，请先在「策略与设置」中开启'
  if (!status.value.strm_configured) return '请先在「策略与设置」配置并保存 OpenList 公网地址与挂载路径'
  if (isBusy.value) return '已有互斥任务运行中，请等待结束'
  return ''
})

const strmPhaseLabel = computed(() => {
  const mp = status.value.gate?.media_progress || status.value.gate?.progress || {}
  if (status.value.gate?.gate_state === 'draining' || mp.phase === 'draining') {
    return '正在暂停新转存，等待排队任务处理完'
  }
  return '正在按序写入本地 .strm 文件'
})

let logSeq = 0
async function loadLogs() {
  const seq = ++logSeq
  reportLoading.value = true
  try {
    const { data } = await api.get('/api/media/strm/latest-report')
    if (seq === logSeq) {
      latestReport.value = data || { empty: true }
      logsLoaded.value = true
    }
  } catch (e) {
    if (seq === logSeq) toast.error(errMsg(e))
  } finally {
    if (seq === logSeq) reportLoading.value = false
  }
}

async function runStrm() {
  if (!await confirmAction({
    title: '确认执行 STRM 生成 / 重建？',
    message: '将按当前已保存的 OpenList 地址与挂载路径，排队为所有已刮削完成任务生成或更新本地 .strm 文件（不联网查 TMDB，不动 115 文件）。',
    confirmText: '确认执行',
  })) return
  startingStrm.value = true
  try {
    const { data } = await api.post('/api/media/strm/rebuild')
    toast.success(data.msg || '已发起 STRM 生成/重建')
    await loadStatus()
  } catch (e) {
    toast.error(errMsg(e))
  } finally {
    startingStrm.value = false
  }
}

defineExpose({
  loadLogs,
  hasLoadedLogs: () => logsLoaded.value,
})
</script>

<style scoped>
.strm-summary-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(180px, 1fr));
  gap: 10px;
}
.strm-stat-box {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  padding: 10px 12px;
  border-radius: var(--r-sm);
  border: 1px solid var(--border-subtle, rgba(148, 163, 184, 0.25));
  background: var(--bg-soft, rgba(148, 163, 184, 0.06));
}
.strm-stat-label {
  font-size: 12.5px;
  color: var(--text-muted);
}
.strm-stat-val {
  font-size: 13px;
  font-weight: 600;
}
</style>
