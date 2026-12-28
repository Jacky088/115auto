<template>
  <span class="cat-tag" :class="[`tone-${meta.tone}`, size === 'sm' ? 'is-sm' : '']" :title="category">
    <SoftIcon :name="meta.icon" :tone="meta.tone" size="sm" class="cat-ic" />
    <span class="cat-name">{{ category }}</span>
  </span>
</template>

<script setup>
import { computed } from 'vue'

const props = defineProps({
  category: { type: String, default: '' },
  size: { type: String, default: 'md' },
})

const KNOWN = {
  电影: { icon: 'video', tone: 'blue' },
  电视剧: { icon: 'tv', tone: 'purple' },
  动漫: { icon: 'spark', tone: 'pink' },
  国漫: { icon: 'spark', tone: 'pink' },
  动画: { icon: 'spark', tone: 'pink' },
  综艺: { icon: 'mic', tone: 'amber' },
  纪录片: { icon: 'globe', tone: 'green' },
  少儿: { icon: 'smile', tone: 'sub' },
  儿童: { icon: 'smile', tone: 'sub' },
  音乐: { icon: 'music', tone: 'purple' },
  学习: { icon: 'doc', tone: 'blue' },
  课程: { icon: 'doc', tone: 'blue' },
  未分类: { icon: 'folder', tone: 'gray' },
  其他: { icon: 'folder', tone: 'gray' },
}
// 关键词推断：新增分类名称包含常见题材关键词时自动匹配对应配色与图标
const KEYWORD_RULES = [
  { keys: ['纪录', '纪实', '紀錄', '紀實', 'documentary'], meta: { icon: 'globe', tone: 'green' } },
  { keys: ['少儿', '少兒', '儿童', '兒童', '亲子', '親子', '卡通', '幼教', 'kids'], meta: { icon: 'smile', tone: 'sub' } },
  { keys: ['动漫', '動漫', '动画', '動畫', '番剧', '番劇', '国漫', '日漫', '美漫', 'anime'], meta: { icon: 'spark', tone: 'pink' } },
  { keys: ['综艺', '綜藝', '真人秀', '脱口秀', '脫口秀', '晚会', '晚會', '访谈', '訪談', 'reality'], meta: { icon: 'mic', tone: 'amber' } },
  { keys: ['电影', '電影', '影片', '影版', 'movie'], meta: { icon: 'video', tone: 'blue' } },
  { keys: ['电视剧', '電視劇', '连续剧', '連續劇', '剧集', '劇集', '短剧', '短劇', '美剧', '日剧', '韩剧', '港剧', '台剧', '国剧', '网剧', 'drama'], meta: { icon: 'tv', tone: 'purple' } },
  { keys: ['音乐', '音樂', '歌曲', '原声', '原聲', '演唱会', '演唱會', '演奏', '古典', '流行', '摇滚', '爵士', '民谣', '电音', 'ost'], meta: { icon: 'music', tone: 'purple' } },
  { keys: ['学习', '學習', '课程', '課程', '教育', '教程', '知识', '知識', '网课', '考研', '外语', '外語'], meta: { icon: 'doc', tone: 'blue' } },
  { keys: ['体育', '體育', '运动', '運動', '赛事', '賽事', '比赛', '比賽', '足球', '篮球', '籃球', '奥运'], meta: { icon: 'grid', tone: 'green' } },
  { keys: ['未分类', '未分類', '其他', '其它', '未知'], meta: { icon: 'folder', tone: 'gray' } },
]
const FALLBACK = [
  { icon: 'folder', tone: 'blue' },
  { icon: 'folder', tone: 'purple' },
  { icon: 'folder', tone: 'amber' },
  { icon: 'folder', tone: 'green' },
  { icon: 'folder', tone: 'pink' },
  { icon: 'folder', tone: 'sub' },
  { icon: 'folder', tone: 'doc' },
]

const meta = computed(() => {
  const name = String(props.category || '').trim()
  if (KNOWN[name]) return KNOWN[name]
  const lower = name.toLowerCase()
  for (const rule of KEYWORD_RULES) {
    if (rule.keys.some((k) => lower.includes(k.toLowerCase()))) return rule.meta
  }
  let sum = 0
  for (let i = 0; i < name.length; i += 1) sum = (sum * 31 + name.charCodeAt(i)) % 9973
  return FALLBACK[sum % FALLBACK.length]
})
</script>
