<template>
  <div class="pipe-node">
    <div class="pipe-box pipe-ledger">
      <div class="pipe-head has-body">
        <div class="pipe-title">最近一轮刮削战报</div>
        <div class="step-ops">
          <el-button size="small" plain :loading="loading" @click="$emit('refresh')">刷新</el-button>
          <el-button link type="primary" size="small" @click="$router.push('/transfers?tab=scrape')">
            查看详细刮削记录 →
          </el-button>
        </div>
      </div>

      <template v-if="!report.empty">
        <div class="commit-bar" style="margin-bottom: 10px">
          <div class="cb-stats" style="display: flex; align-items: center; gap: 8px; flex-wrap: wrap">
            <el-tag size="small" effect="plain">{{ triggerLabel }}</el-tag>
            <span class="step-meta">
              {{ fmtTime(report.finished_at) }}
              <template v-if="report.batch_id && report.batch_id !== 'latest'"> · #{{ report.batch_id }}</template>
            </span>
            <el-tag type="success" effect="light" size="small">成功刮削 {{ report.done || 0 }} 项</el-tag>
            <el-tag v-if="(report.need_confirm || 0) > 0" type="warning" effect="light" size="small">
              待确认 {{ report.need_confirm }} 项
            </el-tag>
            <el-tooltip
              :content="`跳过 ${report.skipped || 0} 项 · 失败 ${report.failed || 0} 项`"
              :disabled="!((report.unscraped || 0) > 0)"
              placement="top"
            >
              <el-tag :type="(report.unscraped || 0) > 0 ? 'danger' : 'info'" effect="light" size="small">
                未刮削 {{ report.unscraped || 0 }} 项
              </el-tag>
            </el-tooltip>
          </div>
        </div>

        <el-table v-if="report.groups && report.groups.length" :data="report.groups" stripe size="small" class="pc-only-table">
          <el-table-column label="作品 / 剧集" min-width="220" show-overflow-tooltip>
            <template #default="{ row }">
              <span><SoftIcon :name="row.media_type === 'tv' ? 'tv' : 'video'" :tone="row.media_type === 'tv' ? 'sub' : 'blue'" size="sm" style="margin-right:6px;vertical-align:middle" />{{ row.title }}</span>
              <span v-if="row.year" class="step-meta"> ({{ row.year }})</span>
              <el-tag v-if="row.tmdb_id" size="small" effect="plain" style="margin-left: 6px">
                TMDB {{ row.tmdb_id }}
              </el-tag>
            </template>
          </el-table-column>
          <el-table-column label="刮削数量" width="140">
            <template #default="{ row }">
              <span>{{ row.count }} {{ row.media_type === 'tv' ? '集' : (row.is_bdmv ? '套' : '部') }}</span>
              <span v-if="row.sub_count > 0" class="step-meta">（含 {{ row.sub_count }} 字幕）</span>
            </template>
          </el-table-column>
          <el-table-column label="本地元数据" width="160">
            <template #default="{ row }">
              <div style="display: flex; gap: 4px; flex-wrap: wrap">
                <el-tag v-if="row.has_nfo" size="small" type="success" effect="plain">NFO</el-tag>
                <el-tag v-if="row.has_poster" size="small" type="success" effect="plain">海报</el-tag>
                <el-tag v-if="row.has_strm" size="small" type="primary" effect="plain">STRM</el-tag>
                <span v-if="!row.has_nfo && !row.has_poster && !row.has_strm" class="step-meta">-</span>
              </div>
            </template>
          </el-table-column>
          <el-table-column prop="target_disp" label="目标规范路径" min-width="230" show-overflow-tooltip />
        </el-table>
        <div v-if="report.groups && report.groups.length" class="mobile-card-list">
          <div v-for="(row, idx) in report.groups" :key="row.target_disp || idx" class="m-card-item">
            <div class="m-card-head">
              <div class="m-card-title title-with-soft"><SoftIcon :name="row.media_type === 'tv' ? 'tv' : 'video'" :tone="row.media_type === 'tv' ? 'sub' : 'blue'" size="sm" /><span class="m-title-text">{{ row.title }}<span v-if="row.year" class="step-meta"> ({{ row.year }})</span></span></div>
              <el-tag size="small" effect="plain">{{ row.count }} {{ row.media_type === 'tv' ? '集' : (row.is_bdmv ? '套' : '部') }}</el-tag>
            </div>
            <div class="m-card-meta">
              <el-tag v-if="row.tmdb_id" size="small" effect="plain">TMDB {{ row.tmdb_id }}</el-tag>
              <el-tag v-if="row.has_nfo" size="small" type="success" effect="plain">NFO</el-tag>
              <el-tag v-if="row.has_poster" size="small" type="success" effect="plain">海报</el-tag>
              <el-tag v-if="row.has_strm" size="small" type="primary" effect="plain">STRM</el-tag>
            </div>
            <div class="m-card-sub">目标：{{ row.target_disp }}<span v-if="row.sub_count > 0">（含 {{ row.sub_count }} 字幕）</span></div>
          </div>
        </div>
        <div v-else class="empty-box">
          本轮无新落盘作品（{{ (report.need_confirm || 0) > 0 ? '请先在上方「待核对与提交队列」选片确认' : '已全部达标或跳过' }}）。
        </div>
        <div v-if="(report.total_groups || 0) > (report.groups?.length || 0)" class="tip-block mt8">
          … 其余 {{ report.total_groups - report.groups.length }} 部作品未展开，完整逐文件明细与失败原因请前往「记录查询 → 刮削记录」。
        </div>
      </template>
      <div v-else class="empty-box">
        暂无刮削战报。配置上方刮削目录并运行后，此处将展示最近一轮刮削战报（不论手动执行、自动增量或队列提交均自动更新）。
      </div>
    </div>
  </div>
</template>

<script setup>
import { computed } from 'vue'
import { fmtTime } from '../../api'

const props = defineProps({
  report: { type: Object, default: () => ({ empty: true }) },
  loading: Boolean,
})
defineEmits(['refresh'])

const triggerLabel = computed(() => ({
  manual: '手动执行',
  auto: '自动增量',
  commit: '队列提交',
}[props.report?.trigger] || '手动执行'))
</script>
