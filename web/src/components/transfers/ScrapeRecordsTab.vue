<template>
  <div>
    <div class="toolbar">
      <el-select v-model="status" clearable placeholder="全部状态" style="width: 135px" @change="loadFromFirst">
        <el-option label="已完成" value="done" />
        <el-option label="待确认" value="need_confirm" />
        <el-option label="待提交执行" value="staged" />
        <el-option label="失败" value="failed" />
        <el-option label="已跳过" value="skipped" />
        <el-option label="已忽略" value="ignored" />
        <el-option label="已淘汰/替换" value="replaced" />
      </el-select>
      <el-input
        v-model="search"
        clearable
        placeholder="搜索片名 / 原文件名 / 路径..."
        style="width: 250px"
        @keyup.enter="loadFromFirst"
        @clear="loadFromFirst"
      />
      <el-button :loading="loading" @click="load">刷新</el-button>
    </div>

    <el-table :data="rows" size="small" v-loading="loading" stripe style="width: 100%" class="pc-only-table" empty-text="暂无媒体刮削记录">
      <el-table-column label="时间" width="150">
        <template #default="{ row }">{{ fmtTime(row.finished_at || row.updated_at || row.created_at) }}</template>
      </el-table-column>
      <el-table-column label="影视标题" min-width="200" show-overflow-tooltip>
        <template #default="{ row }">
          <b>{{ row.selected_title || row.orig_name }}</b>
          <span v-if="row.selected_year"> ({{ row.selected_year }})</span>
        </template>
      </el-table-column>
      <el-table-column label="TMDB" width="110">
        <template #default="{ row }">
          <span v-if="row.selected_tmdb_id" class="mono">{{ row.selected_tmdb_id }}</span>
          <span v-else style="color: var(--text-muted)">-</span>
        </template>
      </el-table-column>
      <el-table-column prop="orig_name" label="原文件名" min-width="180" show-overflow-tooltip />
      <el-table-column prop="target_path" label="目标目录" min-width="200" show-overflow-tooltip />
      <el-table-column label="本地元数据" width="105">
        <template #default="{ row }">
          <el-tag v-if="row.local_meta_dir" type="success" effect="plain" size="small">已落盘</el-tag>
          <span v-else style="color: var(--text-muted)">-</span>
        </template>
      </el-table-column>
      <el-table-column label="状态" width="100">
        <template #default="{ row }">
          <el-tag :type="statusType(row.status)" size="small">{{ statusLabel(row.status) }}</el-tag>
        </template>
      </el-table-column>
      <el-table-column label="原因 / 说明" min-width="170" show-overflow-tooltip>
        <template #default="{ row }">{{ reasonText(row) }}</template>
      </el-table-column>
      <el-table-column label="操作" width="170" fixed="right">
        <template #default="{ row }">
          <el-button
            v-if="row.status === 'done' && row.local_meta_dir"
            link
            type="primary"
            size="small"
            @click="openMetaModal(row)"
          >
            查看元数据
          </el-button>
          <el-button
            v-if="row.status === 'done' || row.status === 'skipped'"
            link
            type="warning"
            size="small"
            @click="manualDialogRef?.open(row, 'rebind')"
          >
            纠偏改绑
          </el-button>
          <el-button
            v-else-if="row.status === 'failed' || row.status === 'need_confirm' || row.status === 'staged'"
            link
            type="primary"
            size="small"
            @click="goProcessTask(row)"
          >
            前往处理
          </el-button>
        </template>
      </el-table-column>
    </el-table>

    <div class="mobile-card-list" v-loading="loading">
      <el-empty v-if="!loading && !rows.length" :image-size="56" description="暂无媒体刮削记录" />
      <div v-for="row in rows" :key="row.id" class="m-card-item">
        <div class="m-card-head">
          <div class="m-card-title">{{ row.selected_title || row.orig_name }}<span v-if="row.selected_year"> ({{ row.selected_year }})</span></div>
          <el-tag :type="statusType(row.status)" size="small">{{ statusLabel(row.status) }}</el-tag>
        </div>
        <div class="m-card-meta">
          <span v-if="row.selected_tmdb_id" class="mono">TMDB {{ row.selected_tmdb_id }}</span>
          <el-tag v-if="row.local_meta_dir" type="success" effect="plain" size="small">元数据已落盘</el-tag>
          <span>{{ fmtTime(row.finished_at || row.updated_at || row.created_at) }}</span>
        </div>
        <div class="m-card-sub">原名：{{ row.orig_name }}</div>
        <div v-if="row.target_path" class="m-card-sub">目标：{{ row.target_path }}</div>
        <div v-if="reasonText(row) && reasonText(row) !== '—'" :class="row.error ? 'm-card-err' : 'm-card-sub'">{{ reasonText(row) }}</div>
        <div v-if="(row.status === 'done' && row.local_meta_dir) || row.status === 'done' || row.status === 'skipped' || row.status === 'failed' || row.status === 'need_confirm' || row.status === 'staged'" class="m-card-actions">
          <el-button v-if="row.status === 'done' && row.local_meta_dir" text type="primary" size="small" @click="openMetaModal(row)">查看元数据</el-button>
          <el-button v-if="row.status === 'done' || row.status === 'skipped'" text type="warning" size="small" @click="manualDialogRef?.open(row, 'rebind')">纠偏改绑</el-button>
          <el-button v-else-if="row.status === 'failed' || row.status === 'need_confirm' || row.status === 'staged'" text type="primary" size="small" @click="goProcessTask(row)">前往处理</el-button>
        </div>
      </div>
    </div>

    <ScrapeMetaDialog v-model="metaDialog.open" :task-id="metaDialog.taskId" :data="metaDialog.data" />
    <ScrapeManualDialog ref="manualDialogRef" @done="load" />

    <el-pagination
      v-if="total > 0"
      class="pager"
      v-model:current-page="page"
      v-model:page-size="pageSize"
      :total="total"
      :page-sizes="[20, 30, 50]"
      layout="total, sizes, prev, pager, next"
      @current-change="load"
      @size-change="loadFromFirst"
    />
  </div>
</template>

<script setup>
import { onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { ElMessage } from 'element-plus'
import { api, errMsg, fmtTime } from '../../api'
import '../media/media.css'
import ScrapeMetaDialog from '../media/ScrapeMetaDialog.vue'
import ScrapeManualDialog from '../media/ScrapeManualDialog.vue'

const router = useRouter()
const rows = ref([])
const total = ref(0)
const page = ref(1)
const pageSize = ref(30)
const status = ref('')
const search = ref('')
const loading = ref(false)
const manualDialogRef = ref(null)

const STATUS_MAP = {
  done: ['已完成', 'success'],
  need_confirm: ['待确认', 'warning'],
  staged: ['待提交执行', 'warning'],
  replaced: ['已淘汰/替换', 'info'],
  failed: ['失败', 'danger'],
  skipped: ['已跳过', 'info'],
  ignored: ['已忽略', 'info'],
  queued: ['排队中', 'primary'],
  running: ['执行中', 'primary'],
}

const statusLabel = (s) => (STATUS_MAP[s] ? STATUS_MAP[s][0] : s)
const statusType = (s) => (STATUS_MAP[s] ? STATUS_MAP[s][1] : 'info')
const reasonText = (row) => {
  if (row?.error) return row.error
  if (row?.status === 'need_confirm') return '等待人工选片确认'
  if (row?.status === 'staged') return '已选片，等待提交队列执行'
  if (row?.status === 'skipped') return '已跳过（如已有同级或更高版本）'
  if (row?.status === 'ignored') return '人工忽略'
  if (row?.status === 'replaced') return '已淘汰/替换'
  return '—'
}

function goProcessTask(row) {
  const filter = row.status === 'failed'
    ? 'failed'
    : (row.status === 'staged' ? 'commit_group' : 'need_confirm')
  router.push({ path: '/media', query: { tab: 'scrape', filter } })
}

const metaDialog = ref({ open: false, taskId: 0, data: null })
let metaSeq = 0
async function openMetaModal(row) {
  const seq = ++metaSeq
  try {
    const { data } = await api.get('/api/media/meta/inspect', { params: { task_id: row.id } })
    if (seq !== metaSeq) return
    metaDialog.value = { open: true, taskId: row.id, data }
  } catch (e) {
    if (seq === metaSeq) ElMessage.error(errMsg(e))
  }
}

let loadSeq = 0
async function load() {
  const seq = ++loadSeq
  loading.value = true
  try {
    const { data } = await api.get('/api/media/scrape/records', {
      params: { status: status.value, search: search.value, page: page.value, page_size: pageSize.value },
    })
    if (seq !== loadSeq) return
    const nextItems = data.items || []
    const nextTotal = data.total || 0
    if (page.value > 1 && nextItems.length === 0 && nextTotal > 0) {
      page.value = Math.max(1, Math.ceil(nextTotal / pageSize.value))
      load()
      return
    }
    rows.value = nextItems
    total.value = nextTotal
  } catch (e) {
    if (seq === loadSeq) ElMessage.error(errMsg(e))
  } finally {
    if (seq === loadSeq) loading.value = false
  }
}

function loadFromFirst() {
  page.value = 1
  load()
}

onMounted(load)
defineExpose({ load })
</script>
