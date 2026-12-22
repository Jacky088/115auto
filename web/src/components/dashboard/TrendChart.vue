<template>
  <el-card shadow="never" class="page-card trend-card">
    <template #header>
      <div class="trend-head">
        <div class="trend-title-wrap">
          <span>转存与体积趋势</span>
          <div class="trend-pills">
            <span class="trend-pill is-ok">成功 <b>{{ summary.success }}</b> 笔</span>
            <span class="trend-pill" :class="summary.failed > 0 ? 'is-bad' : 'is-muted'">
              失败/拦截 <b>{{ summary.failed }}</b> 笔
            </span>
            <span class="trend-pill is-vol">累计 <b>{{ summary.gb }} GB</b></span>
          </div>
        </div>
        <div class="seg-group" role="group" aria-label="趋势时间范围">
          <button
            type="button"
            class="seg-btn"
            :class="{ active: range === 7 }"
            :aria-pressed="range === 7"
            @click="range = 7"
          >近 7 天</button>
          <button
            type="button"
            class="seg-btn"
            :class="{ active: range === 30 }"
            :aria-pressed="range === 30"
            @click="range = 30"
          >近 30 天</button>
        </div>
      </div>
    </template>
    <div ref="chartEl" class="trend-chart"></div>
  </el-card>
</template>

<script setup>
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import * as echarts from 'echarts/core'
import { BarChart, LineChart } from 'echarts/charts'
import { GridComponent, LegendComponent, TooltipComponent } from 'echarts/components'
import { CanvasRenderer } from 'echarts/renderers'

echarts.use([BarChart, LineChart, GridComponent, LegendComponent, TooltipComponent, CanvasRenderer])

const props = defineProps({
  trend: { type: Array, default: () => [] },
})

const range = ref(7)
const chartEl = ref(null)
let chart = null
let ro = null
let darkObs = null

const sliced = computed(() => {
  const arr = Array.isArray(props.trend) ? props.trend : []
  return arr.slice(-range.value)
})

const summary = computed(() => {
  let success = 0
  let failed = 0
  let totalBytes = 0
  for (const d of sliced.value) {
    success += Number(d.success || 0)
    failed += Number(d.failed || 0) + Number(d.blocked || 0)
    if (d.size_bytes != null) totalBytes += Number(d.size_bytes || 0)
    else totalBytes += Number(d.size_gb || 0) * (1024 ** 3)
  }
  return { success, failed, gb: (totalBytes / (1024 ** 3)).toFixed(2) }
})

const renderChart = () => {
  if (!chartEl.value) return
  if (!chart) chart = echarts.init(chartEl.value)
  const dark = document.documentElement.classList.contains('dark')
  const textCol = dark ? '#9da4b3' : '#64748b'
  const lineCol = dark ? 'rgba(255,255,255,0.08)' : 'rgba(15,23,42,0.08)'
  const dates = sliced.value.map((d) => d.date)
  const badData = sliced.value.map((d) => Number(d.failed || 0) + Number(d.blocked || 0))
  const okData = sliced.value.map((d, i) => ({
    value: Number(d.success || 0),
    // 当同日无失败/拦截时才在「转存成功」顶部做圆角，避免堆叠处出现缺口
    itemStyle: { borderRadius: (badData[i] || 0) > 0 ? [0, 0, 0, 0] : [5, 5, 0, 0] },
  }))
  const gbData = sliced.value.map((d) => Number(d.size_gb || 0))

  chart.setOption({
    tooltip: {
      trigger: 'axis',
      axisPointer: {
        type: 'line',
        lineStyle: { color: dark ? 'rgba(148,163,184,0.35)' : 'rgba(37,107,245,0.28)', type: 'dashed' },
      },
    },
    legend: {
      top: 0,
      textStyle: { color: textCol, fontSize: 12 },
      data: ['转存成功', '失败/拦截', '体积 (GB)'],
    },
    grid: { left: 38, right: 44, top: 36, bottom: 24 },
    xAxis: {
      type: 'category',
      data: dates,
      axisLabel: { color: textCol, fontSize: 11 },
      axisTick: { show: false },
      axisLine: { lineStyle: { color: lineCol } },
    },
    yAxis: [
      {
        type: 'value',
        minInterval: 1,
        axisLabel: { color: textCol, fontSize: 11 },
        splitLine: { lineStyle: { color: lineCol, type: 'dashed' } },
      },
      {
        type: 'value',
        axisLabel: { color: textCol, fontSize: 11, formatter: '{value}G' },
        splitLine: { show: false },
      },
    ],
    series: [
      {
        name: '转存成功',
        type: 'bar',
        stack: 'cnt',
        barMaxWidth: 18,
        itemStyle: {
          color: new echarts.graphic.LinearGradient(0, 0, 0, 1, [
            { offset: 0, color: '#3b82f6' },
            { offset: 1, color: '#256bf5' },
          ]),
        },
        data: okData,
      },
      {
        name: '失败/拦截',
        type: 'bar',
        stack: 'cnt',
        barMaxWidth: 18,
        itemStyle: {
          color: new echarts.graphic.LinearGradient(0, 0, 0, 1, [
            { offset: 0, color: '#f87171' },
            { offset: 1, color: '#ef4444' },
          ]),
          borderRadius: [5, 5, 0, 0],
        },
        data: badData,
      },
      {
        name: '体积 (GB)',
        type: 'line',
        yAxisIndex: 1,
        smooth: true,
        symbol: 'circle',
        symbolSize: 6,
        showSymbol: false,
        itemStyle: { color: '#10b981' },
        lineStyle: { width: 2.2, color: '#10b981' },
        areaStyle: {
          color: new echarts.graphic.LinearGradient(0, 0, 0, 1, [
            { offset: 0, color: dark ? 'rgba(16, 185, 129, 0.24)' : 'rgba(16, 185, 129, 0.16)' },
            { offset: 1, color: 'rgba(16, 185, 129, 0.01)' },
          ]),
        },
        data: gbData,
      },
    ],
  })
}

let lastTrendFp = ''
const trendFp = (arr) => arr.map((d) => `${d.date}:${d.success}:${d.failed}:${d.blocked}:${d.size_bytes ?? d.size_gb}`).join('|')
watch(sliced, (arr) => {
  const fp = trendFp(arr)
  if (fp === lastTrendFp) return
  lastTrendFp = fp
  renderChart()
})

onMounted(() => {
  renderChart()
  if (typeof ResizeObserver !== 'undefined' && chartEl.value) {
    ro = new ResizeObserver(() => chart?.resize())
    ro.observe(chartEl.value)
  }
  darkObs = new MutationObserver(() => renderChart())
  darkObs.observe(document.documentElement, { attributes: true, attributeFilter: ['class'] })
})

onBeforeUnmount(() => {
  ro?.disconnect()
  darkObs?.disconnect()
  chart?.dispose()
  chart = null
})
</script>

<style scoped>
.trend-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
}
.trend-title-wrap {
  display: flex;
  align-items: center;
  gap: 12px;
  flex-wrap: wrap;
}
.trend-pills {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
}
.trend-pill {
  font-size: var(--fs-caption);
  font-weight: 400;
  padding: 2px 9px;
  border-radius: var(--r-pill);
  background: var(--el-fill-color-light);
  color: var(--saas-text-sub);
  font-variant-numeric: tabular-nums;
}
.trend-pill b { font-weight: 600; }
.trend-pill.is-ok { color: #256bf5; background: rgba(37, 107, 245, 0.08); }
.trend-pill.is-bad { color: #ef4444; background: rgba(239, 68, 68, 0.10); }
.trend-pill.is-vol { color: #059669; background: rgba(16, 185, 129, 0.10); }
html.dark .trend-pill.is-ok { color: #8cb3fa; background: rgba(37, 107, 245, 0.18); }
html.dark .trend-pill.is-bad { color: #f87171; background: rgba(239, 68, 68, 0.20); }
html.dark .trend-pill.is-vol { color: #34d399; background: rgba(16, 185, 129, 0.18); }
.trend-chart {
  width: 100%;
  height: 220px;
}
</style>
