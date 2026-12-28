<template>
  <div>
    <div class="toolbar">
      <el-select v-model="batchId" clearable filterable placeholder="全部清理批次" style="width: 220px" @change="loadFromFirst">
        <el-option
          v-for="b in batches"
          :key="b.batch_id"
          :value="b.batch_id"
          :label="`${b.batch_id}（成功 ${b.deleted || 0}${b.failed ? ` · 失败 ${b.failed}` : ''}）`"
        />
      </el-select>
      <el-select v-model="status" clearable placeholder="全部状态" style="width: 130px" @change="loadFromFirst">
        <el-option label="已入回收站" value="deleted" />
        <el-option label="失败" value="failed" />
      </el-select>
      <el-input
        v-model="search"
        clearable
        placeholder="搜索文件名 / 原路径 / 错误..."
        style="width: 240px"
        @keyup.enter="loadFromFirst"
        @clear="loadFromFirst"
      />
      <el-button :loading="loading" @click="load">刷新</el-button>
    </div>

    <div class="tip-box mb12" style="display: flex; align-items: center; justify-content: space-between; gap: 10px; flex-wrap: wrap">
      <span>恢复方式：误删文件已移入 115 回收站，可前往「网盘文件 → 115 回收站」一键还原。</span>
      <el-button link type="primary" size="small" @click="$router.push('/files')">前往网盘文件 →</el-button>
    </div>

    <el-table :data="rows" size="small" v-loading="loading" stripe style="width: 100%" class="pc-only-table" empty-text="暂无重复清理记录">
      <el-table-column label="清理时间" width="148">
        <template #default="{ row }">{{ fmtTime(row.created_at) }}</template>
      </el-table-column>
      <el-table-column label="文件名" min-width="160" show-overflow-tooltip>
        <template #default="{ row }">
          <div class="title-cell">
            <SoftIcon name="trash" tone="red" size="sm" />
            <div class="tx"><span class="tx-title">{{ row.file_name }}</span></div>
          </div>
        </template>
      </el-table-column>
      <el-table-column label="状态" width="130">
        <template #default="{ row }">
          <ModuleStatusTag module="dedupe" :status="row.status" />
        </template>
      </el-table-column>
      <el-table-column prop="file_path" label="原路径" min-width="160" show-overflow-tooltip />
      <el-table-column label="大小" width="86">
        <template #default="{ row }">{{ row.size ? fmtSize(row.size) : '-' }}</template>
      </el-table-column>
      <el-table-column label="SHA1" width="100" show-overflow-tooltip>
        <template #default="{ row }"><span class="mono">{{ (row.sha1 || '').slice(0, 12) || '-' }}</span></template>
      </el-table-column>
      <el-table-column prop="batch_id" label="批次" width="108" show-overflow-tooltip />
      <el-table-column label="说明 / 失败原因" min-width="140" show-overflow-tooltip>
        <template #default="{ row }">{{ row.note || row.error || '—' }}</template>
      </el-table-column>
    </el-table>

    <div class="mobile-card-list" v-loading="loading">
      <el-empty v-if="!loading && !rows.length" :image-size="56" description="暂无重复清理记录" />
      <div v-for="row in rows" :key="row.id || row.file_path + row.created_at" class="m-card-item">
        <div class="m-card-head">
          <div class="m-card-title title-with-soft">
            <SoftIcon name="trash" tone="red" size="sm" />
            <span>{{ row.file_name }}</span>
          </div>
          <ModuleStatusTag module="dedupe" :status="row.status" />
        </div>
        <div class="m-card-meta">
          <span>{{ row.size ? fmtSize(row.size) : '-' }}</span>
          <span v-if="row.batch_id">#{{ row.batch_id }}</span>
          <span>{{ fmtTime(row.created_at) }}</span>
        </div>
        <div class="m-card-sub">原路径：{{ row.file_path }}</div>
        <div v-if="row.sha1" class="m-card-meta mono">SHA1：{{ row.sha1.slice(0, 12) }}</div>
        <div v-if="row.note || row.error" :class="row.error ? 'm-card-err' : 'm-card-sub'">{{ row.note || row.error }}</div>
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
import { api, errMsg, fmtSize, fmtTime } from '../../api'

const rows = ref([])
const batches = ref([])
const total = ref(0)
const page = ref(1)
const pageSize = ref(30)
const batchId = ref('')
const status = ref('')
const search = ref('')
const loading = ref(false)

let loadSeq = 0
async function load() {
  const seq = ++loadSeq
  loading.value = true
  try {
    const { data } = await api.get('/api/media/dedupe/records/paged', {
      params: {
        batch_id: batchId.value || '',
        status: status.value || '',
        search: search.value || '',
        page: page.value,
        page_size: pageSize.value,
      },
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
    batches.value = data.batches || []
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
