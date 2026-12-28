<template>
  <div class="overview-grid page-card">
    <!-- 左卡：115 空间（胶囊进度条 + 三项结构化指标） -->
    <el-card shadow="never" class="ov-card space-card">
      <template #header>
        <div class="ov-header">
          <span class="ov-title title-with-soft"><SoftIcon name="folder" tone="amber" size="sm" />115 空间</span>
          <span v-if="space.total" class="space-badge" :class="spaceLevel">
            <span class="space-badge-dot"></span>
            {{ spaceRatioLabel }}
          </span>
        </div>
      </template>

      <div v-if="space.total" class="space-body">
        <div class="space-hero">
          <div class="space-pct-wrap">
            <span class="space-pct" :style="{ color: spaceColor }">{{ spaceRatioText }}%</span>
            <span class="space-pct-sub">已使用</span>
          </div>
          <span class="space-free-pct">90% 保护线 · {{ fmtSize(space.total * 0.9) }}</span>
        </div>

        <div class="space-track" role="progressbar" :aria-valuenow="spaceRatio" aria-valuemin="0" aria-valuemax="100">
          <div
            class="space-fill"
            :class="spaceLevel"
            :style="{ width: `${spaceBarWidth}%` }"
          ></div>
          <el-tooltip content="90% 空间保护参考线（实际是否拦截由「系统设置」中的空间保护开关决定）" placement="top" effect="dark">
            <span class="space-threshold"></span>
          </el-tooltip>
        </div>

        <div class="space-metrics">
          <div class="space-metric">
            <span class="sm-label">已用空间</span>
            <span class="sm-val">{{ splitSize(space.use).num }}<span class="sm-unit">{{ splitSize(space.use).unit }}</span></span>
          </div>
          <div class="space-metric">
            <span class="sm-label">剩余可用</span>
            <span class="sm-val sm-val-free">{{ splitSize(spaceFree).num }}<span class="sm-unit">{{ splitSize(spaceFree).unit }}</span></span>
          </div>
          <div class="space-metric">
            <span class="sm-label">总容量</span>
            <span class="sm-val">{{ splitSize(space.total).num }}<span class="sm-unit">{{ splitSize(space.total).unit }}</span></span>
          </div>
        </div>
      </div>

      <div v-else class="ov-empty">
        {{ spaceLoaded ? '未登录或读取失败' : '正在读取空间信息…' }}
      </div>
    </el-card>

    <!-- 右卡：转存分类占比（左紧凑圆环 + 右分类明细榜 + 时间范围切换） -->
    <el-card shadow="never" class="ov-card cat-card">
      <template #header>
        <div class="ov-header">
          <div class="ov-title-group">
            <span class="ov-title title-with-soft"><SoftIcon name="layers" tone="purple" size="sm" />转存分类占比</span>
            <el-tooltip content="统计已成功转存及已提交云下载的有效记录" placement="top" effect="dark">
              <el-icon class="info-tip-icon" :size="14" tabindex="0"><InfoFilled /></el-icon>
            </el-tooltip>
          </div>
          <div class="seg-group" role="group" aria-label="统计时间范围">
            <button
              v-for="opt in RANGE_OPTIONS"
              :key="opt.key"
              type="button"
              class="seg-btn"
              :class="{ active: range === opt.key }"
              :aria-pressed="range === opt.key"
              @click="range = opt.key"
            >
              {{ opt.label }}
            </button>
          </div>
        </div>
      </template>

      <div v-if="currentBucket.total > 0" class="cat-body">
        <div class="cat-main">
          <div ref="pieRef" class="cat-donut"></div>

          <div class="cat-list">
            <div
              v-for="(item, idx) in rankedItems"
              :key="item.category"
              class="cat-row"
              :class="{ hovered: hoveredIdx === idx }"
              :style="{ '--cat-color': item.color }"
              @mouseenter="onRowEnter(idx)"
              @mouseleave="onRowLeave(idx)"
            >
              <div class="cat-row-top">
                <span class="cat-name-wrap">
                  <span class="cat-name">{{ item.category }}</span>
                  <span class="cat-meta-inline">
                    <strong class="cat-count">{{ item.count }} 条</strong>
                    <template v-if="item.size > 0">
                      <span class="cat-sep">·</span>
                      <span class="cat-size">{{ fmtSize(item.size) }}</span>
                    </template>
                  </span>
                </span>
                <span class="cat-pct-badge">{{ item.pctText }}%</span>
              </div>
              <div class="cat-bar-track">
                <div
                  class="cat-bar-fill"
                  :style="{ width: `${item.barWidth}%`, background: item.gradient }"
                ></div>
              </div>
            </div>
          </div>
        </div>

        <div class="cat-footer">
          <span>共 {{ rankedItems.length }} 个分类</span>
          <span v-if="currentBucket.total_size > 0" class="cat-footer-size">
            累计体积 {{ fmtSize(currentBucket.total_size) }}
          </span>
        </div>
      </div>

      <div v-else class="ov-empty">
        {{ emptyText }}
      </div>
    </el-card>
  </div>
</template>

<script setup>
import './OverviewCards.css'
import { computed, nextTick, onMounted, onUnmounted, ref, watch } from 'vue'
import { fmtSize } from '../../api'
import * as echarts from 'echarts/core'
import { PieChart } from 'echarts/charts'
import { TitleComponent, TooltipComponent } from 'echarts/components'
import { CanvasRenderer } from 'echarts/renderers'

echarts.use([PieChart, TitleComponent, TooltipComponent, CanvasRenderer])

const props = defineProps({
  space: {
    type: Object,
    default: () => ({ total: 0, use: 0, free: 0, ratio: 0 }),
  },
  spaceLoaded: {
    type: Boolean,
    default: false,
  },
  categories: {
    type: Object,
    default: () => ({}),
  },
})

const PALETTE = [
  { color: '#256bf5', gradient: 'linear-gradient(90deg, #256bf5 0%, #4382f7 100%)' },
  { color: '#8b5cf6', gradient: 'linear-gradient(90deg, #8b5cf6 0%, #a78bfa 100%)' },
  { color: '#06b6d4', gradient: 'linear-gradient(90deg, #06b6d4 0%, #22d3ee 100%)' },
  { color: '#10b981', gradient: 'linear-gradient(90deg, #10b981 0%, #34d399 100%)' },
  { color: '#f59e0b', gradient: 'linear-gradient(90deg, #f59e0b 0%, #fbbf24 100%)' },
  { color: '#ec4899', gradient: 'linear-gradient(90deg, #ec4899 0%, #f472b6 100%)' },
  { color: '#6366f1', gradient: 'linear-gradient(90deg, #6366f1 0%, #818cf8 100%)' },
  { color: '#14b8a6', gradient: 'linear-gradient(90deg, #14b8a6 0%, #2dd4bf 100%)' },
]
const RANGE_OPTIONS = [
  { key: 'all', label: '全部', subtext: '累计条数' },
  { key: '30d', label: '近30天', subtext: '近30天条数' },
  { key: '7d', label: '近7天', subtext: '近7天条数' },
]

const range = ref('all')
const hoveredIdx = ref(-1)
const pieRef = ref(null)
let pieChart = null
let ro = null
let roTimer = null
let renderRetryTimer = null
let themeObs = null

// ---- 115 空间计算 ----
const spaceRatio = computed(() => {
  const r = Number(props.space?.ratio || 0)
  return Math.min(100, Math.max(0, r))
})
const spaceRatioText = computed(() => spaceRatio.value.toFixed(1))
const spaceBarWidth = computed(() => (spaceRatio.value > 0 ? Math.max(2, spaceRatio.value) : 0))
const splitSize = (bytes) => {
  const s = fmtSize(bytes)
  const m = String(s).match(/^([\d.]+)\s*(.*)$/)
  return m ? { num: m[1], unit: m[2] } : { num: s, unit: '' }
}
const spaceFree = computed(() => {
  if (props.space?.free) return Number(props.space.free)
  return Math.max(0, Number(props.space?.total || 0) - Number(props.space?.use || 0))
})
const spaceLevel = computed(() => (spaceRatio.value >= 90 ? 'danger' : spaceRatio.value >= 70 ? 'warn' : 'ok'))
const spaceColor = computed(() => (spaceRatio.value >= 90 ? '#ef4444' : spaceRatio.value >= 70 ? '#f59e0b' : '#256bf5'))
const spaceRatioLabel = computed(() => (
  spaceRatio.value >= 90 ? '空间不足' : spaceRatio.value >= 70 ? '空间偏满' : '空间充足'
))

// ---- 分类占比计算 ----
const currentRangeMeta = computed(() => RANGE_OPTIONS.find((o) => o.key === range.value) || RANGE_OPTIONS[0])
const currentBucket = computed(() => {
  const b = props.categories?.[range.value]
  if (b && Array.isArray(b.items)) return b
  return { total: 0, total_size: 0, items: [] }
})
const rankedItems = computed(() => {
  const total = currentBucket.value.total || 0
  if (!total) return []
  return currentBucket.value.items.map((item, idx) => {
    const pct = (item.count / total) * 100
    const tone = PALETTE[idx % PALETTE.length]
    return {
      ...item,
      color: tone.color,
      gradient: tone.gradient,
      pct,
      pctText: pct >= 10 || Number.isInteger(pct) ? pct.toFixed(1).replace(/\.0$/, '') : pct.toFixed(1),
      barWidth: Math.max(2, pct),
    }
  })
})
const emptyText = computed(() => (
  range.value === 'all' ? '暂无有效转存记录' : `${currentRangeMeta.value.label}暂无有效转存记录`
))

// ---- ECharts 紧凑圆环渲染 ----
const chartSizeOk = (el) => !!(el && el.clientWidth > 0 && el.clientHeight > 0)
const chartIsDark = () => document.documentElement.classList.contains('dark')
const chartMainColor = () => (chartIsDark() ? '#f1f3f7' : '#0f172a')
const chartSubColor = () => (chartIsDark() ? '#9da4b3' : '#64748b')
const chartBorderColor = () => (chartIsDark() ? '#12141c' : '#ffffff')

const renderPie = () => {
  const el = pieRef.value
  const items = rankedItems.value
  if (!el || !chartSizeOk(el) || !items.length) return
  if (!pieChart) {
    pieChart = echarts.init(el)
    pieChart.on('mouseover', (params) => {
      if (typeof params.dataIndex === 'number') hoveredIdx.value = params.dataIndex
    })
    pieChart.on('mouseout', () => {
      hoveredIdx.value = -1
    })
  }
  const total = currentBucket.value.total
  const totalText = total >= 10000 ? `${(total / 10000).toFixed(1)}万` : String(total)
  const activeItem = hoveredIdx.value >= 0 ? items[hoveredIdx.value] : null
  const centerText = activeItem ? `${activeItem.pctText}%` : totalText
  const centerSub = activeItem ? `${activeItem.category} · ${activeItem.count}条` : currentRangeMeta.value.subtext
  pieChart.setOption({
    tooltip: {
      trigger: 'item',
      confine: true,
      formatter: (p) => {
        const raw = items[p.dataIndex]
        const sz = raw && raw.size > 0 ? ` · ${fmtSize(raw.size)}` : ''
        const safeName = echarts.format.encodeHTML(String(p.name || ''))
        return `${safeName}：${p.value} 条（${p.percent}%）${sz}`
      },
    },
    title: {
      text: centerText,
      subtext: centerSub,
      left: 'center',
      top: '36.5%',
      itemGap: 4,
      textStyle: {
        fontSize: centerText.length >= 5 ? 18 : 22,
        fontWeight: 700,
        color: activeItem ? activeItem.color : chartMainColor(),
      },
      subtextStyle: {
        fontSize: 11.5,
        color: chartSubColor(),
      },
    },
    series: [{
      type: 'pie',
      radius: ['54%', '88%'],
      center: ['50%', '50%'],
      avoidLabelOverlap: false,
      label: { show: false },
      emphasis: {
        scale: true,
        scaleSize: 4,
      },
      itemStyle: {
        borderRadius: 7,
        borderColor: chartBorderColor(),
        borderWidth: 2.5,
      },
      data: items.map((it) => ({
        name: it.category,
        value: it.count,
        itemStyle: { color: it.color },
      })),
    }],
  }, true)
}

const retryRender = (tries = 5) => {
  clearTimeout(renderRetryTimer)
  if (pieChart && chartSizeOk(pieRef.value)) pieChart.resize()
  renderPie()
  if (rankedItems.value.length && !chartSizeOk(pieRef.value) && tries > 0) {
    renderRetryTimer = setTimeout(() => retryRender(tries - 1), 150)
  }
}

const updatePieCenter = () => {
  if (!pieChart) return
  const items = rankedItems.value
  const total = currentBucket.value.total
  const totalText = total >= 10000 ? `${(total / 10000).toFixed(1)}万` : String(total)
  const activeItem = hoveredIdx.value >= 0 ? items[hoveredIdx.value] : null
  const centerText = activeItem ? `${activeItem.pctText}%` : totalText
  const centerSub = activeItem ? `${activeItem.category} · ${activeItem.count}条` : currentRangeMeta.value.subtext
  pieChart.setOption({
    title: {
      text: centerText,
      subtext: centerSub,
      textStyle: {
        fontSize: centerText.length >= 5 ? 18 : 22,
        color: activeItem ? activeItem.color : chartMainColor(),
      },
    },
  })
}

watch(hoveredIdx, () => updatePieCenter())

const onRowEnter = (idx) => {
  hoveredIdx.value = idx
  if (pieChart) pieChart.dispatchAction({ type: 'highlight', seriesIndex: 0, dataIndex: idx })
}
const onRowLeave = (idx) => {
  hoveredIdx.value = -1
  if (pieChart) pieChart.dispatchAction({ type: 'downplay', seriesIndex: 0, dataIndex: idx })
}

watch(pieRef, (el) => {
  if (!el) {
    if (pieChart) {
      pieChart.dispose()
      pieChart = null
    }
    return
  }
  if (ro) ro.observe(el)
  nextTick(() => retryRender())
})

const catFingerprint = (cats) => {
  const keys = ['all', '30d', '7d']
  return keys.map((k) => {
    const b = cats?.[k]
    if (!b || !Array.isArray(b.items)) return ''
    return `${b.total}:${b.total_size}:${b.items.map((x) => `${x.category}=${x.count}/${x.size}`).join(',')}`
  }).join('|')
}

let lastCatFp = ''
watch(() => props.categories, (val) => {
  const fp = catFingerprint(val)
  if (fp === lastCatFp) return
  lastCatFp = fp
  nextTick(() => retryRender())
}, { deep: true })

watch(range, () => {
  hoveredIdx.value = -1
  nextTick(() => retryRender())
})

const onResize = () => {
  if (pieChart && chartSizeOk(pieRef.value)) pieChart.resize()
}

onMounted(() => {
  window.addEventListener('resize', onResize)
  ro = new ResizeObserver(() => {
    clearTimeout(roTimer)
    roTimer = setTimeout(() => retryRender(), 100)
  })
  if (pieRef.value) ro.observe(pieRef.value)
  nextTick(() => retryRender())
  themeObs = new MutationObserver(() => renderPie())
  themeObs.observe(document.documentElement, { attributes: true, attributeFilter: ['class'] })
})

onUnmounted(() => {
  clearTimeout(roTimer)
  clearTimeout(renderRetryTimer)
  window.removeEventListener('resize', onResize)
  if (ro) ro.disconnect()
  if (themeObs) themeObs.disconnect()
  if (pieChart) {
    pieChart.dispose()
    pieChart = null
  }
})
</script>
