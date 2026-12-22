<template>
  <el-dialog
    v-model="dialog.open"
    class="media-dialog"
    :title="dialog.mode === 'rebind' ? '手动搜索 TMDB 并纠偏改绑' : '手动搜索 TMDB 并暂存绑定'"
    width="min(640px, calc(100vw - 36px))"
    align-center
  >
    <div class="mb12 meta-hint">
      待绑定文件：<b>{{ dialog.task?.orig_name }}</b>
      <template v-if="dialog.mode === 'rebind'">（确认改绑后将迁移 115 目录文件、清理旧元数据并重建 NFO/海报，若开启 STRM 自动增量生成则同步重建 .strm）</template>
      <template v-else>（选定后移入「待提交执行」，需点「提交队列」才执行）</template>
    </div>
    <div class="manual-search-bar mb12">
      <el-input v-model="dialog.q" placeholder="输入片名或剧名关键字，按回车搜索..." @keyup.enter="search" />
      <el-select v-model="dialog.kind" style="width:105px">
        <el-option value="multi" label="全部" />
        <el-option value="tv" label="剧集" />
        <el-option value="movie" label="电影" />
      </el-select>
      <el-input v-model="dialog.year" placeholder="年份" style="width:90px" />
      <el-button type="primary" :loading="dialog.loading" @click="search">搜索</el-button>
    </div>
    <div v-if="!dialog.results.length && !dialog.loading" class="empty-box">
      {{ dialog.mode === 'rebind'
        ? '请输入片名或剧名搜索 TMDB；在结果列表中点击右侧「确认改绑」即可迁移并重建元数据。'
        : '请输入片名或剧名搜索 TMDB；在结果列表中点击右侧「选定暂存」即可加入待提交执行。' }}
    </div>
    <div class="manual-results">
      <div v-for="r in dialog.results" :key="r.kind + '-' + r.tmdb_id" class="mr-row">
        <img v-if="r.poster_path" :src="`/api/tmdb/poster?path=${encodeURIComponent(r.poster_path)}`" class="cand-poster" loading="lazy" />
        <div v-else class="cand-poster cand-no-poster">无海报</div>
        <div class="mr-info">
          <div>
            <el-tag size="small" :type="r.kind === 'tv' ? 'success' : 'primary'">{{ r.kind === 'tv' ? '剧' : '影' }}</el-tag>
            <b class="mx8">{{ r.title }}</b>
            <span v-if="r.year" class="cand-yr mx8">({{ r.year }})</span>
            <span v-if="r.rating > 0" class="cand-rating mx8">★{{ Number(r.rating).toFixed(1) }}</span>
            <a
              :href="tmdbUrl(r.kind, r.tmdb_id)"
              target="_blank"
              rel="noopener noreferrer"
              class="tmdb-link"
              style="font-size:12px"
            >
              TMDB:{{ r.tmdb_id }} ↗
            </a>
          </div>
          <div v-if="r.original_title && r.original_title !== r.title" class="cand-orig-title">
            原名：{{ r.original_title }}
          </div>
          <div class="mr-over">{{ r.overview || '暂无简介' }}</div>
        </div>
        <el-button type="primary" size="small" :loading="submitting" @click="pickResult(r)">
          {{ dialog.mode === 'rebind' ? '确认改绑' : '选定暂存' }}
        </el-button>
      </div>
    </div>
  </el-dialog>
</template>

<script setup>
import { reactive, ref } from 'vue'
import { api, errMsg, toast } from '../../api'
import { confirmAction } from '../../composables/confirmDialog'

const emit = defineEmits(['done'])

const submitting = ref(false)
const dialog = reactive({
  open: false,
  mode: 'stage',
  task: null,
  q: '',
  kind: 'multi',
  year: '',
  loading: false,
  results: [],
})

function tmdbUrl(kind, tmdbId) {
  const safeKind = kind === 'tv' ? 'tv' : 'movie'
  const idNum = Number(tmdbId)
  if (!Number.isFinite(idNum) || idNum <= 0) return 'https://www.themoviedb.org/'
  return `https://www.themoviedb.org/${safeKind}/${Math.trunc(idNum)}`
}

function open(task, mode = 'stage') {
  if (!task) return
  Object.assign(dialog, {
    open: true,
    mode,
    task,
    q: task.selected_title || task.parsed?.title || String(task.orig_name || '').replace(/\.[^.]+$/, ''),
    kind: (() => {
      const k = String(task.selected_kind || task.media_type || '').toLowerCase()
      return (k === 'tv' || k === 'movie') ? k : 'multi'
    })(),
    year: task.selected_year || task.parsed?.year || '',
    loading: false,
    results: [],
  })
  search()
}

let searchSeq = 0
async function search() {
  if (!dialog.q.trim()) return
  const seq = ++searchSeq
  dialog.loading = true
  try {
    const { data } = await api.get('/api/media/tmdb/search', {
      params: { q: dialog.q, kind: dialog.kind, year: dialog.year },
    })
    if (seq === searchSeq) dialog.results = data
  } catch (e) {
    if (seq === searchSeq) toast.error(errMsg(e))
  } finally {
    if (seq === searchSeq) dialog.loading = false
  }
}

async function pickResult(r) {
  if (!dialog.task || submitting.value) return
  if (dialog.mode === 'rebind') {
    if (!await confirmAction({
      title: `确认纠偏改绑为「${r.title}${r.year ? ` (${r.year})` : ''}」？`,
      message: '将把 115 网盘内已落盘文件迁移至新片名目录、清理旧错误本地元数据并重建 NFO/海报（若已开启 STRM 生成及刮削后自动增量生成则同步重建 .strm）。',
      confirmText: '确认改绑',
      type: 'warning',
      danger: true,
    })) return
    submitting.value = true
    try {
      const { data } = await api.post(`/api/media/tasks/${dialog.task.id}/rebind`, {
        tmdb_id: r.tmdb_id,
        kind: r.kind,
      })
      toast.success(data.msg || '纠偏改绑完成')
      dialog.open = false
      emit('done')
    } catch (e) { toast.error(errMsg(e)) }
    finally { submitting.value = false }
    return
  }
  submitting.value = true
  try {
    const { data } = await api.post(`/api/media/tasks/${dialog.task.id}/select`, {
      tmdb_id: r.tmdb_id,
      kind: r.kind,
    })
    toast.success(data.msg)
    dialog.open = false
    emit('done')
  } catch (e) { toast.error(errMsg(e)) }
  finally { submitting.value = false }
}

defineExpose({ open })
</script>
