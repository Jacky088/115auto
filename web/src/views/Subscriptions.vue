<template>
  <div class="sub-page">
  <PageHeader
    title="订阅追剧"
    icon="tv"
    tone="pink"
    desc="订阅关键词自动追更、补全与重置进度，可在「账号管理」为每个频道单独设置「仅订阅」或「全盘转存」"
  />
  <el-card shadow="never" class="page-card" v-loading="loading">
    <!-- 订阅关键词列表 -->
    <div class="sub-section">
      <div class="sub-title">
        <div style="display: flex; align-items: center; gap: 8px; flex-wrap: wrap">
          <span class="title-with-soft"><SoftIcon name="star" tone="pink" size="sm" />订阅关键词</span>
          <el-tag size="small" class="count-tag">
            共 {{ items.length }} 条<template v-if="filteredSubs.length !== items.length">（筛选后 {{ filteredSubs.length }} 条）</template>
          </el-tag>
          <el-tag size="small" :type="subscriptionOnly ? 'warning' : 'info'" effect="plain">
            仅订阅全局兜底：{{ subscriptionOnly ? '开' : '关' }}
          </el-tag>
          <el-tag size="small" :type="qualityPolicyOn ? 'success' : 'info'" effect="plain">
            质量策略：{{ qualityPolicyOn ? '已开启' : '未开启' }}
          </el-tag>
          <el-tag v-if="qualityPolicyOn" size="small" :type="washEnabled ? 'success' : 'info'" effect="plain">
            洗版：{{ washEnabled ? '已开启' : '未开启' }}
          </el-tag>
          <el-button link type="primary" size="small" @click="$router.push('/settings?tab=wash')">
            {{ qualityPolicyOn ? '调整画质 / 洗版 →' : '去开启质量策略 →' }}
          </el-button>
        </div>
        <span class="tip">命中频道消息后自动转存并追更；在下方 TMDB 海报墙点选「订阅」即可添加</span>
      </div>

      <div class="status-chips sub-status-chips">
        <span class="status-chip" :class="{ active: statusFilter === 'all' }" role="button" tabindex="0"
              :aria-pressed="statusFilter === 'all'"
              @click="statusFilter = 'all'" @keydown.enter="statusFilter = 'all'" @keydown.space.prevent="statusFilter = 'all'">
          <span>全部状态</span><span class="chip-cnt">{{ statusCounts.all }}</span>
        </span>
        <span class="status-chip" :class="{ active: statusFilter === 'enabled' }" role="button" tabindex="0"
              :aria-pressed="statusFilter === 'enabled'"
              @click="statusFilter = 'enabled'" @keydown.enter="statusFilter = 'enabled'" @keydown.space.prevent="statusFilter = 'enabled'">
          <span>已启用</span><span class="chip-cnt">{{ statusCounts.enabled }}</span>
        </span>
        <span class="status-chip" :class="{ active: statusFilter === 'disabled' }" role="button" tabindex="0"
              :aria-pressed="statusFilter === 'disabled'"
              @click="statusFilter = 'disabled'" @keydown.enter="statusFilter = 'disabled'" @keydown.space.prevent="statusFilter = 'disabled'">
          <span>已停用</span><span class="chip-cnt">{{ statusCounts.disabled }}</span>
        </span>
      </div>

      <div class="sub-controls">
        <el-input v-model="searchText" size="small" clearable placeholder="搜索关键词 / 别名 / 备注"
                  style="width: 220px" />
        <el-select v-model="sortBy" size="small" style="width: 136px">
          <el-option label="默认排序" value="default" />
          <el-option label="最近命中优先" value="recent" />
          <el-option label="最近添加优先" value="added" />
          <el-option label="关键词排序" value="keyword" />
        </el-select>
        <el-button size="small" :type="showTest ? 'primary' : 'default'" @click="showTest = !showTest">
          {{ showTest ? '收起匹配测试' : '匹配测试' }}
        </el-button>
        <template v-if="selectedIds.length">
          <span class="sel-count">已选 {{ selectedIds.length }} 条</span>
          <el-button size="small" type="success" plain :loading="batchLoading" @click="batchAction('enable')">批量启用</el-button>
          <el-button size="small" type="warning" plain :loading="batchLoading" @click="batchAction('disable')">批量停用</el-button>
          <el-button size="small" type="danger" plain :loading="batchLoading" @click="batchAction('delete')">批量删除</el-button>
          <el-button size="small" link :disabled="batchLoading" @click="clearSelected">取消选择</el-button>
        </template>
      </div>

      <div v-if="showTest" class="sub-test-panel">
        <div class="sub-test-row">
          <el-input
            v-model="testText"
            type="textarea"
            :rows="2"
            maxlength="5000"
            show-word-limit
            placeholder="粘贴一条频道消息文本，测试会命中哪些订阅、是否被排除词拦截、是否会被判为新集（只预览，不写入进度）"
          />
        </div>
        <div class="sub-test-row">
          <el-input v-model="testChannel" size="small" clearable placeholder="可选：频道名（留空按全局仅订阅设置）"
                    style="width: 240px" />
          <el-button size="small" type="primary" :loading="testing" @click="runTest">测试匹配</el-button>
          <span class="tip">测试不会修改任何订阅进度或转存记录</span>
        </div>
        <div v-if="testResult" class="sub-test-result">
          <div class="test-summary">
            <span>解析集数：<b>{{ testResult.ep_key || '未识别' }}</b></span>
            <el-tag v-if="testResult.sub_only" size="small" type="warning" effect="plain">
              仅订阅模式（{{ testResult.sub_only_source === 'channel' ? '频道设置' : '全局兜底' }}）
            </el-tag>
            <el-tag v-else size="small" type="info" effect="plain">全盘转存模式</el-tag>
          </div>
          <div v-if="testResult.sub_only_skipped" class="tip-box is-warn test-warn-box">
            当前{{ testResult.sub_only_source === 'channel' ? '频道' : '全局兜底' }}处于仅订阅模式且未命中任何订阅，消息将被跳过、不转存
          </div>
          <div v-if="!testResult.items || !testResult.items.length" class="test-empty">
            未命中任何已启用订阅的关键词或别名
          </div>
          <div v-for="it in (testResult.items || [])" :key="it.id" class="test-item">
            <el-tag size="small" :type="it.matched ? 'success' : 'info'" effect="plain">{{ it.keyword }}</el-tag>
            <span class="test-line">命中词：{{ it.matched_term }}</span>
            <span v-if="it.excluded_by" class="test-line danger">排除词：{{ it.excluded_by }}（被拦截）</span>
            <span v-else-if="it.matched" class="test-line">
              {{ it.is_new ? '将记录为新集并推送通知' : '非新集（已记录或更早的旧集）' }}
            </span>
            <span v-if="it.last_ep" class="test-line muted">当前进度：{{ it.last_ep }}</span>
          </div>
        </div>
      </div>

      <el-table ref="tableRef" :data="pagedSubs" class="pc-only-table" row-key="id"
                @selection-change="onSelectionChange">
        <el-table-column type="selection" width="42" />
        <template #empty>
          <el-empty :image-size="60" :description="emptyText" />
        </template>
        <el-table-column prop="keyword" label="关键词" min-width="170" show-overflow-tooltip>
          <template #default="{ row }">
            <div class="title-cell">
              <SoftIcon name="star" tone="pink" size="sm" />
              <div class="tx">
                <span class="sub-keyword">{{ row.keyword }}</span>
              </div>
            </div>
            <el-tag v-if="isAutoDisabledMovie(row)" size="small" type="warning" effect="plain" class="auto-off-tag">
              电影完结自动停用
            </el-tag>
            <div v-if="row.aliases && row.aliases.length" class="sub-alias">别名：{{ row.aliases.join('、') }}</div>
            <div v-if="row.exclude_keywords && row.exclude_keywords.length" class="sub-alias">排除：{{ row.exclude_keywords.join('、') }}</div>
          </template>
        </el-table-column>
        <el-table-column prop="note" label="备注" min-width="120" show-overflow-tooltip>
          <template #default="{ row }">{{ row.note || '-' }}</template>
        </el-table-column>
        <el-table-column label="启用" width="80">
          <template #default="{ row }">
            <el-switch :model-value="!!row.enabled" :loading="!!rowPending[row.id]" :disabled="!!rowPending[row.id]" @change="(v) => toggle(row, v)" />
          </template>
        </el-table-column>
        <el-table-column label="最低画质" width="124">
          <template #default="{ row }">
            <el-tooltip :disabled="qualityPolicyOn" content="需先在「系统设置 → 洗版升级」开启质量策略" placement="top" effect="dark">
              <el-select :model-value="row.min_quality || ''" size="small"
                         :disabled="!qualityPolicyOn || !!rowPending[row.id]"
                         @change="(v) => setMinQuality(row, v)">
                <el-option v-for="o in QUALITY_OPTS" :key="o.value" :label="o.label" :value="o.value" />
              </el-select>
            </el-tooltip>
          </template>
        </el-table-column>
        <el-table-column label="最近集数" width="100">
          <template #default="{ row }">{{ row.last_ep || '-' }}</template>
        </el-table-column>
        <el-table-column label="最近命中" min-width="180">
          <template #default="{ row }">
            <template v-if="row.last_match_at">
              <div>{{ fmtTime(row.last_match_at) }}</div>
              <div v-if="row.last_title" class="hit-title">{{ row.last_title }}</div>
            </template>
            <span v-else>-</span>
          </template>
        </el-table-column>
        <el-table-column label="操作" width="256" align="center" fixed="right">
          <template #default="{ row }">
            <div class="table-actions">
              <el-button type="primary" text size="small" @click="openEdit(row)">编辑</el-button>
              <el-button type="primary" text size="small" @click="openBackfill(row)">向前补全</el-button>
              <el-button type="warning" text size="small" @click="resetProgress(row)">重置进度</el-button>
              <el-button type="danger" text size="small" @click="del(row)">删除</el-button>
            </div>
          </template>
        </el-table-column>
      </el-table>
      <div class="mobile-card-list">
        <el-empty v-if="!pagedSubs.length" :image-size="56" :description="emptyText" />
        <div v-for="row in pagedSubs" :key="row.id || row.keyword" class="m-card-item">
          <div class="m-card-head">
            <div class="m-card-title">
              <el-checkbox :model-value="selectedIdSet.has(row.id)" @change="(v) => toggleSelect(row, v)" />
              <SoftIcon name="star" tone="pink" size="sm" />
              {{ row.keyword }}
              <el-tag v-if="isAutoDisabledMovie(row)" size="small" type="warning" effect="plain">电影完结自动停用</el-tag>
            </div>
            <el-switch :model-value="!!row.enabled" :loading="!!rowPending[row.id]" :disabled="!!rowPending[row.id]" @change="(v) => toggle(row, v)" />
          </div>
          <div v-if="row.aliases && row.aliases.length" class="m-card-sub">别名：{{ row.aliases.join('、') }}</div>
          <div v-if="row.exclude_keywords && row.exclude_keywords.length" class="m-card-sub">排除：{{ row.exclude_keywords.join('、') }}</div>
          <div class="m-card-meta">
            <span>最近集数：{{ row.last_ep || '-' }}</span>
            <span v-if="row.last_match_at">命中：{{ fmtTime(row.last_match_at) }}</span>
            <span v-if="row.note">备注：{{ row.note }}</span>
          </div>
          <div v-if="row.last_title" class="m-card-sub">{{ row.last_title }}</div>
          <div class="m-card-actions">
            <el-select v-if="qualityPolicyOn" :model-value="row.min_quality || ''" size="small" style="width: 112px"
                       :disabled="!!rowPending[row.id]"
                       @change="(v) => setMinQuality(row, v)">
              <el-option v-for="o in QUALITY_OPTS" :key="o.value" :label="o.label" :value="o.value" />
            </el-select>
            <el-button type="primary" text size="small" @click="openEdit(row)">编辑</el-button>
            <el-button type="primary" text size="small" @click="openBackfill(row)">向前补全</el-button>
            <el-button type="warning" text size="small" @click="resetProgress(row)">重置进度</el-button>
            <el-button type="danger" text size="small" @click="del(row)">删除</el-button>
          </div>
        </div>
      </div>
      <div v-if="filteredSubs.length > subPageSize" class="sub-pager">
        <el-pagination v-model:current-page="subPage" :page-size="subPageSize"
                       :total="filteredSubs.length" layout="total, prev, pager, next" size="small" />
      </div>
    </div>

    <el-divider />

    <TmdbDiscoverPanel
      :tmdb-key="tmdbKey"
      :subscriptions="items"
      @key-updated="(k) => { tmdbKey = k }"
      @edit-sub="openEdit"
      @configure-sub="openEdit"
      @backfill-sub="openBackfill"
    />
  </el-card>

  <BackfillDialog ref="backfillDialogRef" />
  <SubEditDialog v-model="editOpen" :row="editRow" :quality-policy-on="qualityPolicyOn" @saved="loadSubsOnly" />
  </div>
</template>

<script setup>
import { computed, nextTick, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue'
import { ElMessage } from 'element-plus'
import { api, errMsg, fmtTime } from '../api'
import { alertWarning, confirmAction } from '../composables/confirmDialog'
import BackfillDialog from '../components/BackfillDialog.vue'
import SubEditDialog from '../components/subscriptions/SubEditDialog.vue'
import TmdbDiscoverPanel from '../components/subscriptions/TmdbDiscoverPanel.vue'

const items = ref([])
const loading = ref(false)
const tmdbKey = ref('')
const qualityPolicyOn = ref(false)
const washEnabled = ref(false)
const subscriptionOnly = ref(false)
const subPage = ref(1)
const subPageSize = 15

const searchText = ref('')
const statusFilter = ref('all')
const sortBy = ref('default')
const tableRef = ref(null)
const selectedIds = ref([])
const selectedIdSet = computed(() => new Set(selectedIds.value))
const statusCounts = computed(() => {
  let enabled = 0
  let disabled = 0
  for (const row of items.value || []) {
    if (row.enabled) enabled += 1
    else disabled += 1
  }
  return { all: (items.value || []).length, enabled, disabled }
})

const showTest = ref(false)
const testing = ref(false)
const batchLoading = ref(false)
const rowPending = reactive({})
const testText = ref('')
const testChannel = ref('')
const testResult = ref(null)
let listSeq = 0
let unmounted = false

const QUALITY_OPTS = [
  { label: '跟随全局', value: '' },
  { label: '720p', value: '720p' },
  { label: '1080p', value: '1080p' },
  { label: '2160p', value: '2160p' },
]

const filteredSubs = computed(() => {
  const q = searchText.value.trim().toLowerCase()
  let list = items.value.filter((row) => {
    if (statusFilter.value === 'enabled' && !row.enabled) return false
    if (statusFilter.value === 'disabled' && row.enabled) return false
    if (!q) return true
    const hay = [
      row.keyword || '',
      ...(Array.isArray(row.aliases) ? row.aliases : []),
      row.note || '',
      ...(Array.isArray(row.exclude_keywords) ? row.exclude_keywords : []),
    ].join('\n').toLowerCase()
    return hay.includes(q)
  })
  if (sortBy.value === 'recent') {
    list = [...list].sort((a, b) => (b.last_match_at || 0) - (a.last_match_at || 0))
  } else if (sortBy.value === 'added') {
    list = [...list].sort((a, b) => (b.created_at || 0) - (a.created_at || 0) || (b.id || 0) - (a.id || 0))
  } else if (sortBy.value === 'keyword') {
    list = [...list].sort((a, b) => String(a.keyword || '').localeCompare(String(b.keyword || ''), 'zh-CN'))
  }
  return list
})

const pagedSubs = computed(() => {
  const start = (subPage.value - 1) * subPageSize
  return filteredSubs.value.slice(start, start + subPageSize)
})

const emptyText = computed(() => {
  if (items.value.length && !filteredSubs.value.length) return '没有符合筛选条件的订阅'
  return '还没有订阅，可在下方浏览或搜索后点击「订阅」添加'
})

const isAutoDisabledMovie = (row) => (
  row.kind === 'movie' && !row.enabled && row.auto_disable_movie !== false && Boolean(row.last_match_at)
)

const clampPage = () => {
  const maxPage = Math.max(1, Math.ceil(filteredSubs.value.length / subPageSize))
  if (subPage.value > maxPage) subPage.value = maxPage
}

watch([searchText, statusFilter, sortBy], () => {
  subPage.value = 1
  clearSelected()
})
watch(subPage, () => {
  clearSelected()
})

const onSelectionChange = (rows) => {
  selectedIds.value = rows.map((r) => r.id)
}

const toggleSelect = (row, v) => {
  const id = row.id
  if (v && !selectedIdSet.value.has(id)) selectedIds.value = [...selectedIds.value, id]
  else if (!v) selectedIds.value = selectedIds.value.filter((x) => x !== id)
}

const clearSelected = () => {
  selectedIds.value = []
  nextTick(() => tableRef.value?.clearSelection())
}

const pruneSelected = () => {
  const valid = new Set(items.value.map((r) => r.id))
  const next = selectedIds.value.filter((id) => valid.has(id))
  if (next.length !== selectedIds.value.length) selectedIds.value = next
}

const loadSubsOnly = async () => {
  const seq = ++listSeq
  try {
    const sub = await api.get('/api/subscriptions')
    if (unmounted || seq !== listSeq) return
    items.value = sub.data.items || []
    subscriptionOnly.value = !!sub.data.subscription_only
    pruneSelected()
    clampPage()
  } catch (e) {
    if (!unmounted && seq === listSeq) ElMessage.error(errMsg(e))
  }
}

const load = async () => {
  const seq = ++listSeq
  loading.value = true
  try {
    const [sub, st] = await Promise.all([
      api.get('/api/subscriptions'),
      api.get('/api/settings').catch((e) => ({ __err: e })),
    ])
    if (unmounted || seq !== listSeq) return
    items.value = sub.data.items || []
    subscriptionOnly.value = !!sub.data.subscription_only
    pruneSelected()
    clampPage()
    if (st && st.__err) {
      ElMessage.warning(`读取系统设置失败：${errMsg(st.__err)}`)
    } else if (st?.data) {
      tmdbKey.value = String(st.data.tmdb_api_key || '')
      qualityPolicyOn.value = !!st.data.quality_policy_enabled
      washEnabled.value = !!st.data.wash_enabled && !!String(st.data.wash_archive_dir || '').trim()
    }
  } catch (e) {
    if (!unmounted && seq === listSeq) ElMessage.error(errMsg(e))
  } finally {
    if (!unmounted && seq === listSeq) loading.value = false
  }
}

const runTest = async () => {
  if (testing.value) return
  if (!testText.value.trim()) {
    alertWarning({ title: '请完善输入', message: '请先粘贴要测试的消息文本' })
    return
  }
  testing.value = true
  try {
    const { data } = await api.post('/api/subscriptions/test', {
      text: testText.value,
      channel: testChannel.value.trim(),
    })
    if (!unmounted) testResult.value = data
  } catch (e) {
    if (!unmounted) ElMessage.error(errMsg(e))
  } finally {
    if (!unmounted) testing.value = false
  }
}

const batchAction = async (action) => {
  if (batchLoading.value) return
  const ids = [...selectedIds.value]
  if (!ids.length) return
  const label = { enable: '启用', disable: '停用', delete: '删除' }[action]
  if (action === 'delete') {
    if (!await confirmAction({
      title: `确认批量删除 ${ids.length} 条订阅？`,
      message: '删除后将不再按这些关键词自动追剧与推送进度通知；已转存的资源与历史记录不受影响。',
      confirmText: '确认删除',
      danger: true,
    })) return
  }
  batchLoading.value = true
  try {
    const { data } = await api.post('/api/subscriptions/batch', { action, ids })
    if (!unmounted) {
      ElMessage.success(`已${label} ${data.count ?? ids.length} 条订阅`)
      clearSelected()
      await loadSubsOnly()
    }
  } catch (e) {
    if (!unmounted) ElMessage.error(errMsg(e))
  } finally {
    if (!unmounted) batchLoading.value = false
  }
}

const toggle = async (row, v) => {
  if (rowPending[row.id]) return
  rowPending[row.id] = true
  try {
    await api.put(`/api/subscriptions/${row.id}`, { enabled: !!v })
    row.enabled = v ? 1 : 0
    if (!unmounted) ElMessage.success(v ? `已启用订阅「${row.keyword}」` : `已停用订阅「${row.keyword}」`)
  } catch (e) {
    row.enabled = v ? 0 : 1
    if (!unmounted) ElMessage.error(errMsg(e))
  } finally {
    delete rowPending[row.id]
  }
}

const setMinQuality = async (row, v) => {
  if (rowPending[row.id]) return
  rowPending[row.id] = true
  try {
    await api.put(`/api/subscriptions/${row.id}`, { min_quality: v })
    row.min_quality = v
    if (!unmounted) ElMessage.success(v ? `「${row.keyword}」最低画质已设为 ${v}` : `「${row.keyword}」已改为跟随全局画质`)
  } catch (e) {
    if (!unmounted) ElMessage.error(errMsg(e))
  } finally {
    delete rowPending[row.id]
  }
}

const resetProgress = async (row) => {
  if (!await confirmAction({
    title: `确认重置「${row.keyword}」的追更进度？`,
    message: '已记录的追更集数进度将被清空，下次命中资源时重新记录。',
    confirmText: '确认重置',
    danger: true,
  })) return
  try {
    await api.put(`/api/subscriptions/${row.id}`, { reset_progress: true })
    ElMessage.success(`已重置「${row.keyword}」的追更进度`)
    loadSubsOnly()
  } catch (e) { ElMessage.error(errMsg(e)) }
}

const editOpen = ref(false)
const editRow = ref(null)
const openEdit = (row) => {
  editRow.value = row
  editOpen.value = true
}
const backfillDialogRef = ref(null)
const openBackfill = (row) => backfillDialogRef.value?.openForSubscription(row)

const del = async (row) => {
  if (!await confirmAction({
    title: `确认删除订阅「${row.keyword}」？`,
    message: '删除后将不再按该关键词自动追剧与推送进度通知；已转存的资源与历史记录不受影响。',
    confirmText: '确认删除',
    danger: true,
  })) return
  try {
    await api.delete(`/api/subscriptions/${row.id}`)
    ElMessage.success(`已删除订阅「${row.keyword}」`)
    loadSubsOnly()
  } catch (e) { ElMessage.error(errMsg(e)) }
}

onMounted(load)
onBeforeUnmount(() => {
  unmounted = true
  listSeq += 1
})
</script>

<style scoped>
.sub-status-chips { margin-bottom: 10px; }
.sub-keyword { font-weight: 500; font-size: var(--fs-body); }
.tip { color: var(--saas-text-sub); font-size: var(--fs-caption); font-weight: 400; }
.hit-title { font-size: var(--fs-caption); color: var(--text-muted); margin-top: 2px; word-break: break-all; }
.sub-alias { font-size: var(--fs-caption); color: var(--text-muted); margin-top: 2px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.auto-off-tag { margin-left: 6px; vertical-align: middle; }
.sub-pager { display: flex; justify-content: flex-end; margin-top: 10px; }
.sub-section { margin-bottom: 4px; min-width: 0; }
.sub-title {
  display: flex; align-items: center; gap: 8px; flex-wrap: wrap;
  font-weight: 700; font-size: var(--fs-body); color: var(--saas-text-main);
  margin-bottom: 12px; padding: 9px 14px;
  background: var(--subcard-head-bg); border: 1px solid var(--saas-line); border-radius: var(--r-md);
}
.sub-title .tip { font-weight: 400; }
.sub-controls { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; margin-bottom: 10px; }
.sel-count { font-size: var(--fs-caption); color: var(--saas-text-sub); margin-left: 4px; }
.sub-test-panel {
  border: 1px dashed rgba(37, 107, 245, 0.30);
  background: var(--subcard-bg);
  border-radius: var(--r-sm);
  padding: 10px 12px;
  margin-bottom: 12px;
}
.sub-test-row { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; margin-bottom: 8px; }
.sub-test-row:last-child { margin-bottom: 0; }
.sub-test-result { border-top: 1px solid var(--saas-line); margin-top: 8px; padding-top: 8px; font-size: var(--fs-caption); }
.test-summary { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; margin-bottom: 6px; color: var(--saas-text-main); }
.test-warn-box { margin-bottom: 6px; }
.test-empty { color: var(--saas-text-sub); }
.test-item { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; padding: 3px 0; }
.test-line { color: var(--saas-text-main); }
.test-line.danger { color: var(--el-color-danger); }
.test-line.muted { color: var(--text-muted); }
.m-card-title { display: flex; align-items: center; gap: 6px; flex-wrap: wrap; }
</style>
