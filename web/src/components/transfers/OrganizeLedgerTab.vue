<template>
  <div>
    <div class="toolbar">
      <el-select v-model="statusFilter" clearable placeholder="全部状态" style="width: 145px" @change="loadFromFirst">
        <el-option label="已整理" value="done" />
        <el-option label="未整理（跳过）" value="skipped" />
        <el-option label="失败" value="failed" />
        <el-option label="已撤销" value="undone" />
      </el-select>
      <el-input
        v-model="search"
        clearable
        placeholder="搜索文件名 / 路径..."
        style="width: 240px"
        @keyup.enter="loadFromFirst"
        @clear="loadFromFirst"
      />
      <el-button :loading="loading" @click="load">刷新</el-button>
    </div>

    <el-table :data="rows" size="small" v-loading="loading" stripe style="width: 100%" class="pc-only-table" empty-text="暂无目录整理记录">
      <el-table-column label="时间" width="150">
        <template #default="{ row }">{{ fmtTime(row.created_at) }}</template>
      </el-table-column>
      <el-table-column prop="orig_name" label="原文件名" min-width="190" show-overflow-tooltip />
      <el-table-column prop="orig_path" label="源位置" min-width="170" show-overflow-tooltip />
      <el-table-column prop="dest_path" label="目标目录" min-width="200" show-overflow-tooltip />
      <el-table-column prop="dest_name" label="目标文件名" min-width="190" show-overflow-tooltip />
      <el-table-column label="状态" width="95">
        <template #default="{ row }">
          <el-tag v-if="row.undone" type="info" size="small">已撤销</el-tag>
          <el-tag v-else-if="row.status === 'skipped'" type="warning" size="small">未整理</el-tag>
          <el-tag v-else-if="row.status === 'failed'" type="danger" size="small">失败</el-tag>
          <el-tag v-else type="success" size="small">已整理</el-tag>
        </template>
      </el-table-column>
      <el-table-column label="原因 / 说明" min-width="170" show-overflow-tooltip>
        <template #default="{ row }">{{ row.note || row.undo_note || '—' }}</template>
      </el-table-column>
      <el-table-column label="操作" width="90" fixed="right">
        <template #default="{ row }">
          <el-button
            v-if="!row.undone && (!row.status || row.status === 'done')"
            link
            type="danger"
            size="small"
            :loading="undoingId === row.id"
            :disabled="undoingId > 0 && undoingId !== row.id"
            @click="undoOne(row)"
          >撤销</el-button>
          <el-button v-else-if="row.status === 'failed'" link type="primary" size="small" @click="$router.push('/media?tab=organize')">前往重扫</el-button>
        </template>
      </el-table-column>
    </el-table>

    <div class="mobile-card-list" v-loading="loading">
      <el-empty v-if="!loading && !rows.length" :image-size="56" description="暂无目录整理记录" />
      <div v-for="row in rows" :key="row.id" class="m-card-item">
        <div class="m-card-head">
          <div class="m-card-title">{{ row.dest_name || row.orig_name }}</div>
          <el-tag v-if="row.undone" type="info" size="small">已撤销</el-tag>
          <el-tag v-else-if="row.status === 'skipped'" type="warning" size="small">未整理</el-tag>
          <el-tag v-else-if="row.status === 'failed'" type="danger" size="small">失败</el-tag>
          <el-tag v-else type="success" size="small">已整理</el-tag>
        </div>
        <div class="m-card-meta"><span>{{ fmtTime(row.created_at) }}</span></div>
        <div class="m-card-sub">源：{{ row.orig_path }}/{{ row.orig_name }}</div>
        <div v-if="row.dest_path" class="m-card-sub">目标：{{ row.dest_path }}/{{ row.dest_name || row.orig_name }}</div>
        <div v-if="row.note || row.undo_note" class="m-card-sub">{{ row.note || row.undo_note }}</div>
        <div v-if="(!row.undone && (!row.status || row.status === 'done')) || row.status === 'failed'" class="m-card-actions">
          <el-button
            v-if="!row.undone && (!row.status || row.status === 'done')"
            text type="danger" size="small"
            :loading="undoingId === row.id"
            :disabled="undoingId > 0 && undoingId !== row.id"
            @click="undoOne(row)"
          >撤销</el-button>
          <el-button v-else-if="row.status === 'failed'" text type="primary" size="small" @click="$router.push('/media?tab=organize')">前往重扫</el-button>
        </div>
      </div>
    </div>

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
import { ElMessage } from 'element-plus'
import { api, errMsg, fmtTime } from '../../api'
import { confirmAction } from '../../composables/confirmDialog'

const rows = ref([])
const total = ref(0)
const page = ref(1)
const pageSize = ref(30)
const statusFilter = ref('')
const search = ref('')
const loading = ref(false)
const undoingId = ref(0)

let loadSeq = 0
async function load() {
  const seq = ++loadSeq
  loading.value = true
  try {
    const { data } = await api.get('/api/media/records/paged', {
      params: { status: statusFilter.value || '', search: search.value, page: page.value, page_size: pageSize.value },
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

async function undoOne(row) {
  if (undoingId.value) return
  if (!await confirmAction({
    title: '确定撤销该条目录整理？',
    message: `将把「${row.dest_name || row.orig_name}」还原为原名「${row.orig_name}」并移回原路径「${row.orig_path}」。`,
    confirmText: '撤销并移回',
    danger: true,
  })) return
  undoingId.value = row.id
  try {
    const { data } = await api.post('/api/media/records/undo', { record_id: row.id })
    ElMessage.success(data.msg || '已撤销')
    load()
  } catch (e) {
    ElMessage.error(errMsg(e))
  } finally {
    undoingId.value = 0
  }
}

onMounted(load)
defineExpose({ load })
</script>
