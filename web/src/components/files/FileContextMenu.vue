<template>
  <Teleport to="body">
    <Transition name="ctx-fade">
      <div
        v-if="visible"
        ref="menuRef"
        class="file-ctx-menu"
        role="menu"
        :aria-label="header?.title || '文件操作菜单'"
        :style="{ left: `${pos.x}px`, top: `${pos.y}px` }"
        @contextmenu.prevent
        @click.stop
      >
        <div v-if="header" class="ctx-header">
          <el-icon :size="16" :class="header.iconClass">
            <component :is="header.iconName" />
          </el-icon>
          <div class="ctx-head-meta">
            <div class="ctx-head-title">{{ header.title }}</div>
            <div v-if="header.sub" class="ctx-head-sub">{{ header.sub }}</div>
          </div>
        </div>

        <template v-for="(group, gIdx) in visibleGroups" :key="gIdx">
          <div v-if="gIdx > 0" class="ctx-divider" role="separator" />
          <button
            v-for="item in group"
            :key="item.cmd"
            type="button"
            role="menuitem"
            class="ctx-item"
            :class="{
              'is-primary': item.primary,
              'is-danger': item.danger,
              'is-disabled': item.disabled,
            }"
            :disabled="item.disabled"
            @click="onPick(item)"
          >
            <el-icon v-if="item.icon" :size="15" class="ctx-icon">
              <component :is="item.icon" />
            </el-icon>
            <span class="ctx-label">{{ item.label }}</span>
            <span v-if="item.shortcut" class="ctx-shortcut">{{ item.shortcut }}</span>
          </button>
        </template>
      </div>
    </Transition>
  </Teleport>
</template>

<script setup>
import { computed, nextTick, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue'

const props = defineProps({
  visible: { type: Boolean, default: false },
  x: { type: Number, default: 0 },
  y: { type: Number, default: 0 },
  header: { type: Object, default: null },
  groups: { type: Array, default: () => [] },
})

const emit = defineEmits(['select', 'close'])

const menuRef = ref(null)
const pos = reactive({ x: 0, y: 0 })

const visibleGroups = computed(() =>
  (props.groups || [])
    .map((g) => (Array.isArray(g) ? g.filter((it) => it && !it.hidden) : []))
    .filter((g) => g.length > 0),
)

watch(
  () => [props.visible, props.x, props.y],
  async ([vis]) => {
    if (!vis) return
    pos.x = props.x
    pos.y = props.y
    await nextTick()
    const el = menuRef.value
    if (!el || typeof window === 'undefined') return
    const pad = 8
    const rect = el.getBoundingClientRect()
    const maxX = Math.max(pad, window.innerWidth - rect.width - pad)
    const maxY = Math.max(pad, window.innerHeight - rect.height - pad)
    pos.x = Math.min(Math.max(pad, props.x), maxX)
    pos.y = Math.min(Math.max(pad, props.y), maxY)
  },
)

function onPick(item) {
  if (!item || item.disabled) return
  emit('select', item.cmd)
  emit('close')
}

function onPointerDown(e) {
  if (!props.visible) return
  if (e.button === 2) return // 右键交由新的 contextmenu 事件直接切换定位，避免闪烁
  if (menuRef.value && menuRef.value.contains(e.target)) return
  emit('close')
}

function onKeydown(e) {
  if (!props.visible) return
  if (e.key === 'Escape') {
    e.preventDefault()
    emit('close')
    return
  }
  if (e.key === 'ArrowDown' || e.key === 'ArrowUp' || e.key === 'Home' || e.key === 'End') {
    const items = Array.from(menuRef.value?.querySelectorAll('.ctx-item:not(:disabled)') || [])
    if (!items.length) return
    e.preventDefault()
    const idx = items.indexOf(document.activeElement)
    let next = 0
    if (e.key === 'ArrowDown') next = idx >= 0 ? (idx + 1) % items.length : 0
    else if (e.key === 'ArrowUp') next = idx > 0 ? idx - 1 : items.length - 1
    else if (e.key === 'Home') next = 0
    else if (e.key === 'End') next = items.length - 1
    items[next]?.focus?.()
  }
}

function onGlobalScroll(e) {
  if (!props.visible) return
  if (menuRef.value && menuRef.value.contains(e.target)) return
  emit('close')
}

function onGlobalClose() {
  if (props.visible) emit('close')
}

onMounted(() => {
  window.addEventListener('pointerdown', onPointerDown, true)
  window.addEventListener('scroll', onGlobalScroll, true)
  window.addEventListener('keydown', onKeydown)
  window.addEventListener('resize', onGlobalClose)
  window.addEventListener('blur', onGlobalClose)
})

onBeforeUnmount(() => {
  window.removeEventListener('pointerdown', onPointerDown, true)
  window.removeEventListener('scroll', onGlobalScroll, true)
  window.removeEventListener('keydown', onKeydown)
  window.removeEventListener('resize', onGlobalClose)
  window.removeEventListener('blur', onGlobalClose)
})
</script>
