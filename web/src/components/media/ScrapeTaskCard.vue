<template>
  <div class="task-card" :class="'is-' + t.status">
    <div class="tc-head">
      <div class="tc-title-row">
        <span class="tc-id">#{{ t.id }}</span>
        <el-tag size="small" :type="taskStatusType(t.status)" effect="dark">
          {{ taskStatusText(t) }}
        </el-tag>
        <el-tag v-if="groupedItems(t).length > 1" size="small" type="warning" effect="plain">
          📦 合并 {{ groupedItems(t).length }} 集
        </el-tag>
        <el-tag v-if="t.select_source && t.status !== 'ignored'" size="small" type="info" effect="plain">
          {{ t.select_source === 'tg' ? '📱 已在 TG 选片' : '🌐 已点选候选' }}
        </el-tag>
        <span class="tc-orig" :title="t.orig_path">
          {{ t.orig_name }}<template v-if="groupedItems(t).length > 1"> 等共 {{ groupedItems(t).length }} 集</template>
        </span>
      </div>
      <div class="tc-ops">
        <el-button
          v-if="t.status === 'need_confirm' || t.status === 'staged'"
          size="small"
          plain
          @click="$emit('manual-search', t, 'stage')"
        >
          🔎 手动搜 TMDB
        </el-button>
        <el-button
          v-if="t.status === 'staged'"
          size="small"
          type="warning"
          plain
          @click="$emit('unstage', t)"
        >
          ↩ 撤销暂存
        </el-button>
        <el-button
          v-if="t.status === 'need_confirm' || t.status === 'staged'"
          size="small"
          plain
          @click="$emit('ignore', t)"
        >忽略</el-button>
        <el-button
          v-if="t.status === 'failed'"
          size="small"
          type="primary"
          plain
          @click="$emit('retry', t)"
        >🔄 重试</el-button>
        <el-button
          v-if="t.status === 'done' || t.status === 'skipped'"
          size="small"
          type="warning"
          plain
          @click="$emit('manual-search', t, 'rebind')"
        >✏️ 纠偏改绑</el-button>
        <el-button
          v-if="t.local_meta_dir"
          size="small"
          type="primary"
          plain
          @click="$emit('open-meta', t)"
        >
          📄 本地元数据
        </el-button>
      </div>
    </div>

    <div class="tc-meta">
      <span>原路径：<code>{{ t.orig_path }}</code></span>
      <span v-if="t.parsed && t.parsed.title">
        · 解析词：<b>{{ t.parsed.title }}</b>
        <template v-if="t.parsed.year">({{ t.parsed.year }})</template>
        <template v-if="t.parsed.episode != null"> · S{{ String(t.parsed.season ?? 1).padStart(2,'0') }}E{{ String(t.parsed.episode).padStart(2,'0') }}</template>
        <template v-if="t.parsed.resolution"> · {{ t.parsed.resolution }}</template>
      </span>
      <span v-if="t.target_name && t.status === 'done'">
        → 落盘：<code>{{ t.target_path }}/{{ t.target_name }}</code>
      </span>
      <span v-if="t.error && t.status === 'failed'" class="tc-err"> · 错误：{{ t.error }}</span>
      <el-button
        v-if="groupedItems(t).length > 1"
        link
        type="primary"
        size="small"
        class="group-toggle-btn"
        @click="$emit('toggle-expand', t.id)"
      >
        {{ expanded ? '收起剧集清单 ▴' : `展开本组 ${groupedItems(t).length} 集清单 ▾` }}
      </el-button>
    </div>

    <!-- 同剧合并剧集清单（按需展开核对全组集数） -->
    <div v-if="groupedItems(t).length > 1 && expanded" class="group-files-box">
      <div v-for="(gi, gidx) in groupedItems(t)" :key="gi.file_id || gidx" class="gf-row">
        <span class="gf-idx">{{ gidx + 1 }}.</span>
        <span class="gf-name" :title="gi.orig_path">{{ gi.orig_name }}</span>
        <el-tag v-if="gi.parsed && gi.parsed.episode != null" size="small" effect="plain">
          S{{ String(gi.parsed.season ?? 1).padStart(2,'0') }}E{{ String(gi.parsed.episode).padStart(2,'0') }}
        </el-tag>
        <span v-if="fmtSizeMb(gi.size)" class="gf-size">{{ fmtSizeMb(gi.size) }}</span>
      </div>
    </div>

    <!-- 已暂存提示横幅 -->
    <div v-if="t.status === 'staged'" class="staged-banner">
      🟡 已选定：<b>{{ t.selected_title }}</b>
      <template v-if="t.selected_year"> ({{ t.selected_year }})</template>
      <span>
        [{{ t.selected_kind === 'tv' ? '剧集' : '电影' }} ·
        <a
          v-if="t.selected_tmdb_id"
          :href="tmdbUrl(t.selected_kind, t.selected_tmdb_id)"
          target="_blank"
          rel="noopener noreferrer"
          class="tmdb-link"
        >tmdb={{ t.selected_tmdb_id }} ↗</a>]
      </span>
      — 等待点击右上角「🚀 提交队列」生效（点击其他候选可直接改选）
      <el-button
        v-if="t.parsed && t.parsed.title && t.selected_tmdb_id"
        size="small"
        type="primary"
        plain
        style="margin-left: 8px"
        :loading="batchApplying"
        @click="$emit('batch-apply', t)"
      >
        同剧一键套用此 TMDB
      </el-button>
    </div>

    <!-- 候选卡片点选区（need_confirm 或 staged 时展示；其余状态只读折叠） -->
    <div v-if="(t.status === 'need_confirm' || t.status === 'staged') && t.candidates && t.candidates.length" class="cand-grid">
      <div
        v-for="(c, idx) in t.candidates"
        :key="c.tmdb_id + '-' + idx"
        class="cand-item"
        :class="{ selected: t.selected_tmdb_id === c.tmdb_id && t.status === 'staged' }"
        role="button"
        tabindex="0"
        @click="$emit('select-candidate', t, idx)"
        @keydown.enter.prevent="$emit('select-candidate', t, idx)"
        @keydown.space.prevent="$emit('select-candidate', t, idx)"
      >
        <img
          v-if="c.poster_path"
          :src="`/api/tmdb/poster?path=${encodeURIComponent(c.poster_path)}`"
          class="cand-poster"
          loading="lazy"
        />
        <div v-else class="cand-poster cand-no-poster">无海报</div>
        <div class="cand-info">
          <div>
            <div class="cand-top">
              <el-tag size="small" :type="c.kind === 'tv' ? 'success' : 'primary'" effect="plain">
                {{ c.kind === 'tv' ? '剧' : '影' }}
              </el-tag>
              <span class="cand-name" :title="c.title">{{ c.title }}</span>
              <span v-if="c.year" class="cand-yr">({{ c.year }})</span>
              <span v-if="c.rating > 0" class="cand-rating">★{{ Number(c.rating).toFixed(1) }}</span>
            </div>
            <div v-if="c.original_title && c.original_title !== c.title" class="cand-orig-title" :title="c.original_title">
              原名：{{ c.original_title }}
            </div>
          </div>
          <div class="cand-sub">
            <a
              :href="tmdbUrl(c.kind, c.tmdb_id)"
              target="_blank"
              rel="noopener noreferrer"
              class="tmdb-link"
              title="在新标签打开 TMDB 详情页核对"
              @click.stop
            >
              TMDB: {{ c.tmdb_id }} ↗
            </a>
            <span class="cand-score" :class="{ high: c.score >= 85 }">{{ Number(c.score || 0).toFixed(0) }} 分</span>
          </div>
          <div v-if="c.overview" class="cand-over" :title="c.overview">{{ c.overview }}</div>
          <div v-if="c.reasons && c.reasons.length" class="cand-reasons" :title="c.reasons.join('；')">
            {{ c.reasons.slice(0, 2).join(' · ') }}
          </div>
        </div>
      </div>
    </div>
    <div v-else-if="t.status === 'need_confirm' && (!t.candidates || !t.candidates.length)" class="tip-box is-warn no-cand-tip">
      ⚠️ 未从 TMDB 匹配到高相似候选，请点击右侧「🔎 手动搜 TMDB」指定正确条目。
    </div>
  </div>
</template>

<script setup>
defineProps({
  t: { type: Object, required: true },
  expanded: { type: Boolean, default: false },
  batchApplying: { type: Boolean, default: false },
  fmtSizeMb: { type: Function, required: true },
  tmdbUrl: { type: Function, required: true },
})

defineEmits([
  'manual-search',
  'unstage',
  'ignore',
  'retry',
  'open-meta',
  'toggle-expand',
  'batch-apply',
  'select-candidate',
])

function groupedItems(t) {
  return Array.isArray(t?.parsed?._grouped_items) ? t.parsed._grouped_items : []
}

function taskStatusText(t) {
  return {
    need_confirm: '待确认',
    staged: '已选待提交',
    queued: '排队执行中',
    running: '正在落盘',
    done: '已完成',
    skipped: '已跳过',
    failed: '失败',
    ignored: '已忽略',
    no_match: '未匹配到影片',
    pending: '待处理',
    canceled: '已取消',
  }[t.status] || t.status
}

function taskStatusType(s) {
  return {
    need_confirm: 'info',
    staged: 'warning',
    queued: 'primary',
    running: 'primary',
    done: 'success',
    skipped: 'info',
    failed: 'danger',
    ignored: 'info',
  }[s] || 'info'
}
</script>
