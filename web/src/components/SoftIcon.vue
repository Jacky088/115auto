<template>
  <span class="soft-ic" :class="[`t-${tone}`, sizeCls]" aria-hidden="true">
    <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round">
      <path
        v-for="(p, idx) in paths"
        :key="idx"
        :d="p.d"
        :fill="p.fill ? 'currentColor' : 'none'"
        :stroke="p.fill ? 'none' : 'currentColor'"
      />
    </svg>
  </span>
</template>

<script setup>
import { computed } from 'vue'

const props = defineProps({
  name: { type: String, default: 'doc' },
  tone: { type: String, default: 'blue' },
  size: { type: String, default: 'md' },
})

const sizeCls = computed(() => (props.size === 'sm' || props.size === 'lg' ? props.size : ''))

const ICONS = {
  folder: [{ d: 'M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z' }],
  video: [{ d: 'M8 5h8a3 3 0 0 1 3 3v8a3 3 0 0 1-3 3H8a3 3 0 0 1-3-3V8a3 3 0 0 1 3-3z' }, { d: 'M10 9.2v5.6l4.6-2.8z', fill: true }],
  music: [{ d: 'M9 18V5l11-2v13' }, { d: 'M9 18a2.5 2.5 0 1 1-5 0 2.5 2.5 0 0 1 5 0z' }, { d: 'M20 16a2.5 2.5 0 1 1-5 0 2.5 2.5 0 0 1 5 0z' }],
  archive: [{ d: 'M14 3H6a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V9z' }, { d: 'M14 3v6h6M9 13h2M9 17h2M13 14h2M13 18h2' }],
  image: [{ d: 'M5 4h14a2 2 0 0 1 2 2v12a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V6a2 2 0 0 1 2-2z' }, { d: 'M8.5 10.5a1.2 1.2 0 1 0 0-2.4 1.2 1.2 0 0 0 0 2.4z', fill: true }, { d: 'M21 15l-5-5L5 20' }],
  doc: [{ d: 'M14 3H6a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V9z' }, { d: 'M14 3v6h6M8 13h8M8 17h5' }],
  sub: [{ d: 'M5 5h14a3 3 0 0 1 3 3v9a3 3 0 0 1-3 3H5a3 3 0 0 1-3-3V8a3 3 0 0 1 3-3z' }, { d: 'M6 12h4M14 12h4M6 16h6M15 16h3' }],
  grid: [{ d: 'M5 3h3a2 2 0 0 1 2 2v3a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2z' }, { d: 'M16 3h3a2 2 0 0 1 2 2v3a2 2 0 0 1-2 2h-3a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2z' }, { d: 'M5 14h3a2 2 0 0 1 2 2v3a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-3a2 2 0 0 1 2-2z' }, { d: 'M16 14h3a2 2 0 0 1 2 2v3a2 2 0 0 1-2 2h-3a2 2 0 0 1-2-2v-3a2 2 0 0 1 2-2z' }],
  swap: [{ d: 'M4 8h14l-3-3M20 16H6l3 3' }],
  layers: [{ d: 'M12 3l9 5-9 5-9-5z' }, { d: 'M3 13l9 5 9-5' }],
  'check-list': [{ d: 'M9 6h11M9 12h11M9 18h11' }, { d: 'M4 6l1 1 2-2M4 12l1 1 2-2M4 18l1 1 2-2' }],
  tv: [{ d: 'M5 4h14a2 2 0 0 1 2 2v10a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V6a2 2 0 0 1 2-2z' }, { d: 'M8 21h8M12 18v3' }, { d: 'M10 8.5v5l4-2.5z', fill: true }],
  list: [{ d: 'M8 6h13M8 12h13M8 18h13' }, { d: 'M3.5 6h.01M3.5 12h.01M3.5 18h.01' }],
  spark: [{ d: 'M12 3l1.8 5.2L19 10l-5.2 1.8L12 17l-1.8-5.2L5 10l5.2-1.8z' }, { d: 'M19 16l.8 2.2L22 19l-2.2.8L19 22l-.8-2.2L16 19l2.2-.8z' }],
  term: [{ d: 'M5 4h14a2 2 0 0 1 2 2v12a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V6a2 2 0 0 1 2-2z' }, { d: 'M7 9l3 3-3 3M12 15h5' }],
  user: [{ d: 'M12 12a4 4 0 1 0 0-8 4 4 0 0 0 0 8z' }, { d: 'M4 21a8 8 0 0 1 16 0' }],
  gear: [{ d: 'M12 15a3 3 0 1 0 0-6 3 3 0 0 0 0 6z' }, { d: 'M19.4 15a1.7 1.7 0 0 0 .3 1.9l.1.1a2 2 0 1 1-2.8 2.8l-.1-.1a1.7 1.7 0 0 0-1.9-.3 1.7 1.7 0 0 0-1 1.5V21a2 2 0 1 1-4 0v-.1a1.7 1.7 0 0 0-1-1.5 1.7 1.7 0 0 0-1.9.3l-.1.1a2 2 0 1 1-2.8-2.8l.1-.1a1.7 1.7 0 0 0 .3-1.9 1.7 1.7 0 0 0-1.5-1H3a2 2 0 1 1 0-4h.1a1.7 1.7 0 0 0 1.5-1 1.7 1.7 0 0 0-.3-1.9l-.1-.1a2 2 0 1 1 2.8-2.8l.1.1a1.7 1.7 0 0 0 1.9.3h.1a1.7 1.7 0 0 0 1-1.5V3a2 2 0 1 1 4 0v.1a1.7 1.7 0 0 0 1 1.5 1.7 1.7 0 0 0 1.9-.3l.1-.1a2 2 0 1 1 2.8 2.8l-.1.1a1.7 1.7 0 0 0-.3 1.9v.1a1.7 1.7 0 0 0 1.5 1H21a2 2 0 1 1 0 4h-.1a1.7 1.7 0 0 0-1.5 1z' }],
  shield: [{ d: 'M12 3l8 3v6c0 4.5-3.2 7.8-8 9-4.8-1.2-8-4.5-8-9V6z' }, { d: 'M9 12l2 2 4-4' }],
  info: [{ d: 'M12 21a9 9 0 1 0 0-18 9 9 0 0 0 0 18z' }, { d: 'M12 11v5M12 8h.01' }],
  warn: [{ d: 'M12 4l9 16H3z' }, { d: 'M12 10v4M12 17h.01' }],
  check: [{ d: 'M5 12l5 5 9-10' }],
  trash: [{ d: 'M4 7h16M9 7V4h6v3M6 7l1 13h10l1-13M10 11v6M14 11v6' }],
  copy: [{ d: 'M10 8h8a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2h-8a2 2 0 0 1-2-2v-8a2 2 0 0 1 2-2z' }, { d: 'M16 8V6a2 2 0 0 0-2-2H6a2 2 0 0 0-2 2v8a2 2 0 0 0 2 2h2' }],
  edit: [{ d: 'M4 20l4-.8L20 7.2a2 2 0 0 0-2.8-2.8L5 16.2z' }],
  clock: [{ d: 'M12 21a9 9 0 1 0 0-18 9 9 0 0 0 0 18z' }, { d: 'M12 7v5l3 2' }],
  star: [{ d: 'M12 3l2.7 5.6 6.1.9-4.4 4.3 1 6.1L12 17l-5.4 2.9 1-6.1L3.2 9.5l6.1-.9z' }],
  link: [{ d: 'M10 14a4 4 0 0 0 5.7 0l3-3a4 4 0 0 0-5.7-5.7l-1 1' }, { d: 'M14 10a4 4 0 0 0-5.7 0l-3 3a4 4 0 0 0 5.7 5.7l1-1' }],
  upload: [{ d: 'M12 16V5M7 9l5-5 5 5M4 19h16' }],
  search: [{ d: 'M11 18a7 7 0 1 0 0-14 7 7 0 0 0 0 14z' }, { d: 'M20 20l-3.5-3.5' }],
  refresh: [{ d: 'M20 11a8 8 0 0 0-14.6-4M4 5v4h4' }, { d: 'M4 13a8 8 0 0 0 14.6 4M20 19v-4h-4' }],
  filter: [{ d: 'M4 5h16l-6 7v6l-4 2v-8z' }],
  sort: [{ d: 'M8 5v14M5 8l3-3 3 3M16 19V5M13 16l3 3 3-3' }],
  more: [{ d: 'M5 12h.01M12 12h.01M19 12h.01' }],
  stop: [{ d: 'M12 21a9 9 0 1 0 0-18 9 9 0 0 0 0 18z' }, { d: 'M9 9h6v6H9z', fill: true }],
  play: [{ d: 'M12 21a9 9 0 1 0 0-18 9 9 0 0 0 0 18z' }, { d: 'M10 8.5v7l6-3.5z', fill: true }],
  mic: [{ d: 'M12 3a3 3 0 0 0-3 3v5a3 3 0 0 0 6 0V6a3 3 0 0 0-3-3z' }, { d: 'M5 11a7 7 0 0 0 14 0M12 18v3M8 21h8' }],
  globe: [{ d: 'M12 21a9 9 0 1 0 0-18 9 9 0 0 0 0 18z' }, { d: 'M3 12h18M12 3c2.6 2.6 3.9 5.6 3.9 9s-1.3 6.4-3.9 9c-2.6-2.6-3.9-5.6-3.9-9S9.4 5.6 12 3z' }],
  smile: [{ d: 'M12 21a9 9 0 1 0 0-18 9 9 0 0 0 0 18z' }, { d: 'M8 14s1.5 2 4 2 4-2 4-2M9 9h.01M15 9h.01' }],
  undo: [{ d: 'M9 14L4 9l5-5' }, { d: 'M4 9h10a6 6 0 0 1 0 12h-3' }],
}

const paths = computed(() => ICONS[props.name] || ICONS.doc)
</script>
