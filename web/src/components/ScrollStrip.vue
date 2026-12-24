<template>
  <div class="scroll-strip" :class="{ 'has-left': canLeft, 'has-right': canRight }">
    <button
      v-if="canLeft"
      type="button"
      class="scroll-strip-btn is-left"
      aria-label="向左滚动"
      @click="scrollByDir(-1)"
    >
      <el-icon :size="14"><ArrowLeft /></el-icon>
    </button>
    <div
      ref="trackRef"
      class="scroll-strip-track"
      @scroll.passive="updateArrows"
    >
      <slot />
    </div>
    <button
      v-if="canRight"
      type="button"
      class="scroll-strip-btn is-right"
      aria-label="向右滚动"
      @click="scrollByDir(1)"
    >
      <el-icon :size="14"><ArrowRight /></el-icon>
    </button>
  </div>
</template>

<script setup>
import { nextTick, onMounted, onUnmounted, ref } from 'vue'
import { ArrowLeft, ArrowRight } from '@element-plus/icons-vue'
import { centerScrollItem } from '../composables/useAutoCenterTab'

const trackRef = ref(null)
const canLeft = ref(false)
const canRight = ref(false)

let ro = null
let mo = null

const updateArrows = () => {
  const el = trackRef.value
  if (!el) return
  const max = el.scrollWidth - el.clientWidth
  canLeft.value = el.scrollLeft > 2
  canRight.value = max > 2 && el.scrollLeft < max - 2
}

const scrollByDir = (dir) => {
  const el = trackRef.value
  if (!el) return
  const step = Math.max(140, Math.round(el.clientWidth * 0.65))
  if (typeof el.scrollBy === 'function') {
    el.scrollBy({ left: dir * step, behavior: 'smooth' })
  } else {
    el.scrollLeft += dir * step
  }
}

const centerSelector = (selector = '.active', smooth = true) => {
  nextTick(() => {
    const el = trackRef.value
    const target = el?.querySelector?.(selector)
    if (el && target) centerScrollItem(el, target, smooth)
    updateArrows()
  })
}

onMounted(() => {
  nextTick(updateArrows)
  const el = trackRef.value
  if (el && typeof ResizeObserver !== 'undefined') {
    ro = new ResizeObserver(updateArrows)
    ro.observe(el)
  }
  if (el && typeof MutationObserver !== 'undefined') {
    mo = new MutationObserver(() => nextTick(updateArrows))
    mo.observe(el, { childList: true, subtree: true, characterData: true })
  }
  window.addEventListener('resize', updateArrows)
})

onUnmounted(() => {
  if (ro) ro.disconnect()
  if (mo) mo.disconnect()
  window.removeEventListener('resize', updateArrows)
})

defineExpose({ updateArrows, centerSelector, getTrack: () => trackRef.value })
</script>

<style scoped>
.scroll-strip {
  position: relative;
  display: flex;
  align-items: center;
  min-width: 0;
  max-width: 100%;
}
.scroll-strip-track {
  display: flex;
  align-items: center;
  gap: 8px;
  flex: 1;
  min-width: 0;
  flex-wrap: nowrap;
  overflow-x: auto;
  scrollbar-width: none;
  -webkit-overflow-scrolling: touch;
  padding: 1px 0;
}
.scroll-strip-track::-webkit-scrollbar {
  display: none;
}
.scroll-strip-track > :deep(*) {
  flex-shrink: 0;
}
.scroll-strip-btn {
  position: absolute;
  top: 50%;
  transform: translateY(-50%);
  z-index: 3;
  width: 26px;
  height: 26px;
  border-radius: 50%;
  border: 1px solid var(--saas-line);
  background: var(--glass-bg-strong, #ffffff);
  color: var(--saas-text-main);
  box-shadow: 0 2px 8px rgba(15, 23, 42, 0.14);
  display: inline-flex;
  align-items: center;
  justify-content: center;
  cursor: pointer;
  padding: 0;
  transition: color 0.15s ease, border-color 0.15s ease, background-color 0.15s ease;
}
.scroll-strip-btn:hover {
  color: var(--el-color-primary);
  border-color: var(--el-color-primary);
}
.scroll-strip-btn.is-left { left: 2px; }
.scroll-strip-btn.is-right { right: 2px; }
.scroll-strip.has-left::before,
.scroll-strip.has-right::after {
  content: "";
  position: absolute;
  top: 0;
  bottom: 0;
  width: 34px;
  pointer-events: none;
  z-index: 2;
}
.scroll-strip.has-left::before {
  left: 0;
  background: linear-gradient(to right, var(--glass-bg-strong, #ffffff) 35%, transparent);
}
.scroll-strip.has-right::after {
  right: 0;
  background: linear-gradient(to left, var(--glass-bg-strong, #ffffff) 35%, transparent);
}
html.dark .scroll-strip-btn {
  background: rgba(24, 29, 42, 0.96);
  box-shadow: 0 2px 10px rgba(0, 0, 0, 0.45);
}
</style>
