<template>
  <SoftIcon :name="iconName" :tone="tone" :size="size" />
</template>

<script setup>
import { computed } from 'vue'
import { fileKind } from './fileIcons'

const props = defineProps({
  row: { type: Object, required: true },
  size: { type: String, default: 'md' },
})

const KIND_MAP = {
  folder: { icon: 'folder', tone: 'amber' },
  video: { icon: 'video', tone: 'blue' },
  archive: { icon: 'archive', tone: 'purple' },
  audio: { icon: 'music', tone: 'audio' },
  image: { icon: 'image', tone: 'image' },
  sub: { icon: 'sub', tone: 'sub' },
  doc: { icon: 'doc', tone: 'doc' },
}

const kind = computed(() => (props.row?.is_dir ? 'folder' : fileKind(props.row?.name)))
const iconName = computed(() => (KIND_MAP[kind.value] || KIND_MAP.doc).icon)
const tone = computed(() => (KIND_MAP[kind.value] || KIND_MAP.doc).tone)
</script>
