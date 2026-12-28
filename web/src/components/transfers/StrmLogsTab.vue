<template>
  <div>
    <div class="toolbar">
      <el-select v-model="action" clearable placeholder="全部动作" style="width: 130px" @change="loadFromFirst">
        <el-option label="生成" value="generate" />
        <el-option label="批量重建" value="rebuild" />
        <el-option label="清理（洗版 / 对账）" value="clean" />
      </el-select>
      <el-input
        v-model="search"
        clearable
        placeholder="搜索片名 / .strm 路径 / 直链..."
        style="width: 250px"
        @keyup.enter="loadFromFirst"
        @clear="loadFromFirst"
      />
      <el-button :loading="loading" @click="load">刷新</el-button>
    </div>

    <el-table :data="rows" size="small" v-loading="loading" stripe style="width: 100%" class="pc-only-table" empty-text="暂无 STRM 生成或清理记录">
      <el-table-column label="时间" width="150">
        <template #default="{ row }">{{ fmtTime(row.created_at) }}</template>
      </el-table-column>
      <el-table-column label="动作" width="95">
        <template #default="{ row }">
          <el-tag :type="actionType(row.action)" size="small">{{ actionLabel(row.action) }}</el-tag>
        </template>
      </el-table-column>
      <el-table-column prop="title" label="影视目录" min-width="170" show-overflow-tooltip />
      <el-table-column prop="strm_path" label="本地 .strm 路径" min-width="220" show-overflow-tooltip />
      <el-table-column prop="strm_url" label="映射直链 URL" min-width="240" show-overflow-tooltip />
      <el-table-column prop="detail" label="说明" width="150" show-overflow-tooltip />
      <el-table-column label="操作" width="92" align="center" fixed="right">
        <template #default="{ row }">
          <div class="table-actions">
            <el-button v-if="row.strm_url" link type="primary" size="small" @click="copyUrl(row.strm_url)">复制链接</el-button>
          </div>
        </template>
      </el-table-column>
    </el-table>

    <div class="mobile-card-list" v-loading="loading">
      <el-empty v-if="!loading && !rows.length" :image-size="56" description="暂无 STRM 生成或清理记录" />
      <div v-for="row in rows" :key="row.id || row.strm_path + row.created_at" class="m-card-item">
        <div class="m-card-head">
          <div class="m-card-title">{{ row.title || row.strm_path }}</div>
          <el-tag :type="actionType(row.action)" size="small">{{ actionLabel(row.action) }}</el-tag>
        </div>
        <div class="m-card-meta"><span>{{ fmtTime(row.created_at) }}</span></div>
        <div v-if="row.strm_path" class="m-card-sub">.strm：{{ row.strm_path }}</div>
        <div v-if="row.strm_url" class="m-card-sub mono" style="word-break: break-all">{{ row.strm_url }}</div>
        <div v-if="row.detail" class="m-card-sub">{{ row.detail }}</div>
        <div v-if="row.strm_url" class="m-card-actions">
          <el-button text type="primary" size="small" @click="copyUrl(row.strm_url)">复制链接</el-button>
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
import { copyText } from '../files/clipboardUtils'

const rows = ref([])
const total = ref(0)
const page = ref(1)
const pageSize = ref(30)
const action = ref('')
const search = ref('')
const loading = ref(false)

const actionLabel = (a) => ({ generate: '生成', rebuild: '批量重建', clean: '清理（洗版 / 对账）' }[a] || a)
const actionType = (a) => ({ generate: 'success', rebuild: 'primary', clean: 'warning' }[a] || 'info')

let loadSeq = 0
async function load() {
  const seq = ++loadSeq
  loading.value = true
  try {
    const { data } = await api.get('/api/media/strm/logs', {
      params: { action: action.value, search: search.value, page: page.value, page_size: pageSize.value },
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

function copyUrl(url) {
  return copyText(url)
}

onMounted(load)
defineExpose({ load })
</script>
