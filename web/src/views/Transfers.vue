<template>
  <div class="transfers-page">
  <PageHeader
    title="记录查询"
    icon="list"
    tone="doc"
    desc="查看转存、分流归档、整理刮削与重复清理的执行记录"
  >
    <template #actions>
      <el-tag v-if="activeTab === 'records'" size="small" class="count-tag">共 {{ total }} 条转存</el-tag>
      <el-tag v-else-if="activeTab === 'ledger'" size="small" class="count-tag">共 {{ ledgerTotal }} 条分流</el-tag>
    </template>
  </PageHeader>
  <el-card shadow="never" class="page-card">
    <el-tabs v-model="activeTab">
      <!-- ============ Tab 1：转存记录 ============ -->
      <el-tab-pane label="转存记录" name="records" lazy>
        <div class="status-chips">
          <span
            v-for="sc in QUICK_STATUS_CHIPS"
            :key="sc.value"
            class="status-chip"
            :class="{ active: filter.status === sc.value }"
            role="button"
            tabindex="0"
            :aria-pressed="filter.status === sc.value"
            @click="filter.status = sc.value; loadFromFirstPage()"
            @keydown.enter="filter.status = sc.value; loadFromFirstPage()"
            @keydown.space.prevent="filter.status = sc.value; loadFromFirstPage()"
          >
            <span>{{ sc.label }}</span>
            <span class="chip-cnt">{{ statusCounts[sc.key] ?? 0 }}</span>
          </span>
        </div>

        <div class="toolbar">
          <el-select v-model="filter.status" placeholder="状态" clearable style="width: 120px" @change="loadFromFirstPage">
            <el-option v-for="(v, k) in statusLabel" :key="k" :label="v" :value="k" />
            <el-option label="失败 / 已拦截" value="failed,blocked" />
          </el-select>
          <el-select v-model="filter.category" placeholder="分类" clearable style="width: 120px" @change="loadFromFirstPage">
            <el-option v-for="r in routeOptions" :key="r.category" :label="r.category" :value="r.category" />
          </el-select>
          <el-select v-model="filter.kind" placeholder="类型" clearable style="width: 105px" @change="loadFromFirstPage">
            <el-option label="分享" value="share" />
            <el-option label="云下载" value="offline" />
            <el-option label="追更" value="increment" />
            <el-option label="补全" value="backfill" />
          </el-select>
          <el-input v-model="filter.search" placeholder="搜索标题 / 分享码" clearable style="width: 220px"
                    @keyup.enter="loadFromFirstPage" @clear="loadFromFirstPage">
            <template #prefix><el-icon><Search /></el-icon></template>
          </el-input>
          <el-button @click="loadFromFirstPage">查询</el-button>
          <el-button type="primary" plain @click="openManualDialog">
            <el-icon><Plus /></el-icon>手动转存
          </el-button>
          <el-button type="warning" plain :loading="retrying" @click="retryAll">批量重试失败任务</el-button>
          <el-button :loading="backfilling" @click="backfillDestIds">补全落盘记录</el-button>
        </div>

        <el-alert v-if="loadError" type="error" :title="loadError" :closable="false" show-icon
                  style="margin-bottom: 10px" />

        <el-table :data="items" size="small" v-loading="loading" class="pc-only-table">
          <template #empty>
            <el-empty :image-size="60" description="暂无转存记录">
              <el-button v-if="filter.status || filter.category || filter.kind || filter.search" size="small"
                         @click="filter.status = ''; filter.category = ''; filter.kind = ''; filter.search = ''; loadFromFirstPage()">
                清空筛选
              </el-button>
              <el-button v-else type="primary" size="small" @click="openManualDialog">手动转存</el-button>
            </el-empty>
          </template>
          <el-table-column prop="created_at" label="时间" width="150">
            <template #default="{ row }">{{ fmtTime(row.created_at) }}</template>
          </el-table-column>
          <el-table-column label="标题" min-width="240">
            <template #default="{ row }">
              <div class="title-cell">
                <SoftIcon :name="kindMeta(row).icon" :tone="kindMeta(row).tone" size="sm" />
                <div class="tx">
                  <div class="row-title">{{ row.title || row.share_code }}</div>
                  <div v-if="row.error" class="row-error">{{ row.error }}</div>
                  <div v-if="row.inherit_note" class="row-note">{{ row.inherit_note }}</div>
                </div>
              </div>
            </template>
          </el-table-column>
          <el-table-column prop="channel" label="来源" width="120" />
          <el-table-column prop="category" label="分类" width="98">
            <template #default="{ row }">
              <CategoryTag v-if="row.category" :category="row.category" />
              <span v-else style="color: var(--saas-text-sub)">—</span>
            </template>
          </el-table-column>
          <el-table-column prop="kind" label="类型" width="88">
            <template #default="{ row }">
              <span class="ui-pill" :class="`is-${kindMeta(row).tone}`">{{ kindMeta(row).label }}</span>
            </template>
          </el-table-column>
          <el-table-column prop="target_dir" label="目标目录" width="150" show-overflow-tooltip />
          <el-table-column prop="size" label="大小" width="85">
            <template #default="{ row }">{{ row.size ? fmtSize(row.size) : '-' }}</template>
          </el-table-column>
          <el-table-column prop="file_count" label="文件数" width="75" />
          <el-table-column prop="attempts" label="尝试次数" width="80" />
          <el-table-column prop="status" label="状态" width="96">
            <template #default="{ row }">
              <el-tooltip :content="row.error" :disabled="!row.error">
                <span class="ui-pill" :class="`is-${transferStatusTone(row.status)}`">
                  <span class="dot"></span>{{ statusLabel[row.status] || row.status }}
                </span>
              </el-tooltip>
            </template>
          </el-table-column>
          <el-table-column label="操作" width="144" align="center" fixed="right">
            <template #default="{ row }">
              <TransferRecordActions
                :row="row"
                @changed="load"
                @backfill="openBackfill(row)"
                @canceled="onActionCanceled"
              />
            </template>
          </el-table-column>
        </el-table>

        <div class="mobile-card-list" v-loading="loading">
          <el-empty v-if="!loading && !items.length" :image-size="56" description="暂无转存记录">
            <el-button v-if="filter.status || filter.category || filter.kind || filter.search" size="small"
                       @click="filter.status = ''; filter.category = ''; filter.kind = ''; filter.search = ''; loadFromFirstPage()">
              清空筛选
            </el-button>
            <el-button v-else type="primary" size="small" @click="openManualDialog">手动转存</el-button>
          </el-empty>
          <div v-for="row in items" :key="row.id" class="m-card-item">
            <div class="m-card-head">
              <div class="m-card-title m-tr-title">
                <SoftIcon :name="kindMeta(row).icon" :tone="kindMeta(row).tone" size="sm" />
                <span class="m-tr-text">{{ row.title || row.share_code }}</span>
              </div>
              <span class="ui-pill" :class="`is-${transferStatusTone(row.status)}`">
                {{ statusLabel[row.status] || row.status }}
              </span>
            </div>
            <div class="m-card-meta">
              <span class="ui-pill" :class="`is-${kindMeta(row).tone}`">{{ kindMeta(row).label }}</span>
              <CategoryTag v-if="row.category" :category="row.category" size="sm" />
              <span v-if="row.channel">{{ row.channel }}</span>
              <span v-if="row.size">{{ fmtSize(row.size) }}</span>
              <span>{{ fmtTime(row.created_at) }}</span>
            </div>
            <div v-if="row.target_dir" class="m-card-sub">目录：{{ row.target_dir }}</div>
            <div v-if="row.error" class="m-card-err">{{ row.error }}</div>
            <div v-if="row.inherit_note" class="m-card-note">{{ row.inherit_note }}</div>
            <div v-if="rowHasActions(row)" class="m-card-actions">
              <TransferRecordActions
                :row="row"
                compact
                @changed="load"
                @backfill="openBackfill(row)"
                @canceled="onActionCanceled"
              />
            </div>
          </div>
        </div>

        <BackfillDialog ref="backfillDialogRef" @done="loadFromFirstPage" />

        <ManualTransferDialog ref="manualDialogRef" :route-options="routeOptions" @submitted="loadFromFirstPage" />

        <el-pagination style="margin-top: 14px; justify-content: flex-end" layout="total, sizes, prev, pager, next"
                       :total="total" :page-size="size" :page-sizes="[20, 50, 100]"
                       v-model:current-page="page" v-model:page-size="size"
                       @current-change="load" @size-change="onSizeChange" />
      </el-tab-pane>

      <!-- ============ Tab 2：分流记录（定时文件整理的移动账本） ============ -->
      <el-tab-pane label="分流记录" name="ledger" lazy>
        <div class="toolbar">
          <el-select v-model="ledgerFilter.undone" placeholder="状态" clearable style="width: 130px"
                     @change="loadLedgerFromFirstPage">
            <el-option label="已归档" value="0" />
            <el-option label="需人工核对" value="note" />
            <el-option label="已撤销" value="1" />
          </el-select>
          <el-select v-model="ledgerFilter.rule_id" placeholder="分流规则" clearable style="width: 200px"
                     @change="loadLedgerFromFirstPage">
            <el-option v-for="r in ledgerRules" :key="r.id" :value="r.id"
                       :label="`${r.source_dir} ${r.target_dir}`" />
          </el-select>
          <el-select v-model="ledgerFilter.batch_id" placeholder="批次" clearable style="width: 260px"
                     @change="loadLedgerFromFirstPage">
            <el-option v-for="b in ledgerBatches" :key="b.batch_id" :value="b.batch_id"
                       :label="`${fmtTime(b.t0)} · ${b.c} 个文件`" />
          </el-select>
          <el-select v-model="ledgerFilter.category" placeholder="分类" clearable style="width: 118px"
                     @change="loadLedgerFromFirstPage">
            <el-option v-for="c in ledgerCategories" :key="c" :label="c" :value="c" />
          </el-select>
          <el-input v-model="ledgerFilter.keyword" placeholder="搜索文件名 / 目标路径" clearable style="width: 220px"
                    @keyup.enter="loadLedgerFromFirstPage" @clear="loadLedgerFromFirstPage">
            <template #prefix><el-icon><Search /></el-icon></template>
          </el-input>
          <el-button @click="loadLedgerFromFirstPage">查询</el-button>
          <el-button v-if="ledgerFilter.batch_id && ledgerBatchAlive > 0" type="danger" plain @click="openUndoBatch">
            撤销本批{{ ledgerBatchAlive ? `（${ledgerBatchAlive}）` : '' }}
          </el-button>
        </div>

        <div class="tip-box mb12">
          以下为定时分流归档的移动记录；撤销会把文件移回原目录
        </div>

        <el-table :data="ledgerItems" size="small" v-loading="ledgerLoading" class="pc-only-table">
          <template #empty>
            <el-empty :image-size="60" description="暂无分流记录" />
          </template>
          <el-table-column prop="created_at" label="时间" width="148">
            <template #default="{ row }">{{ fmtTime(row.created_at) }}</template>
          </el-table-column>
          <el-table-column prop="orig_name" label="文件名" min-width="170" show-overflow-tooltip />
          <el-table-column label="状态" width="128">
            <template #default="{ row }">
              <el-tooltip :content="row.undo_note" :disabled="!row.undo_note">
                <ModuleStatusTag module="ledger" :status="row.undone === 1 ? 'undone' : (row.undo_note ? 'note' : 'archived')" />
              </el-tooltip>
            </template>
          </el-table-column>
          <el-table-column prop="orig_path" label="源位置" width="105" show-overflow-tooltip />
          <el-table-column prop="dest_path" label="目标位置" min-width="170" show-overflow-tooltip />
          <el-table-column label="分类" width="96">
            <template #default="{ row }">
              <CategoryTag v-if="row.category" :category="row.category" />
              <span v-else style="color: var(--saas-text-sub)">—</span>
            </template>
          </el-table-column>
          <el-table-column prop="rule_label" label="规则" min-width="120" show-overflow-tooltip />
          <el-table-column label="操作" width="68" align="center" fixed="right">
            <template #default="{ row }">
              <div class="table-actions">
                <el-button v-if="row.undone === 0" type="danger" text size="small" @click="openUndoOne(row)">撤销</el-button>
              </div>
            </template>
          </el-table-column>
        </el-table>

        <div class="mobile-card-list" v-loading="ledgerLoading">
          <el-empty v-if="!ledgerLoading && !ledgerItems.length" :image-size="56" description="暂无分流记录" />
          <div v-for="row in ledgerItems" :key="row.id" class="m-card-item">
            <div class="m-card-head">
              <div class="m-card-title m-tr-title">
                <SoftIcon name="swap" tone="blue" size="sm" />
                <span class="m-tr-text">{{ row.orig_name || '-' }}</span>
              </div>
              <ModuleStatusTag module="ledger" :status="row.undone === 1 ? 'undone' : (row.undo_note ? 'note' : 'archived')" />
            </div>
            <div class="m-card-meta">
              <CategoryTag v-if="row.category" :category="row.category" size="sm" />
              <span>{{ fmtTime(row.created_at) }}</span>
            </div>
            <div v-if="row.orig_path" class="m-card-sub">源：{{ row.orig_path }}</div>
            <div v-if="row.dest_path" class="m-card-sub">目标：{{ row.dest_path }}</div>
            <div v-if="row.rule_label" class="m-card-sub">规则：{{ row.rule_label }}</div>
            <div v-if="row.undo_note" class="m-card-err">{{ row.undo_note }}</div>
            <div v-if="row.undone === 0" class="m-card-actions">
              <el-button type="danger" text size="small" @click="openUndoOne(row)">撤销</el-button>
            </div>
          </div>
        </div>

        <el-pagination style="margin-top: 14px; justify-content: flex-end" layout="total, sizes, prev, pager, next"
                       :total="ledgerTotal" :page-size="ledgerSize" :page-sizes="[20, 50, 100]"
                       v-model:current-page="ledgerPage" v-model:page-size="ledgerSize"
                       @current-change="loadLedger" @size-change="onLedgerSizeChange" />

        <LedgerUndoDialog ref="undoDlgRef" @done="loadLedger" />
      </el-tab-pane>

      <!-- ============ Tab 3：整理记录（整理刮削 → 目录整理） ============ -->
      <el-tab-pane label="整理记录" name="organize" lazy>
        <OrganizeLedgerTab ref="organizeTabRef" />
      </el-tab-pane>

      <!-- ============ Tab 4：刮削记录（整理刮削 → 媒体刮削） ============ -->
      <el-tab-pane label="刮削记录" name="scrape" lazy>
        <ScrapeRecordsTab ref="scrapeTabRef" />
      </el-tab-pane>

      <!-- ============ Tab 5：STRM 记录（.strm 生成与洗版/对账清理审计） ============ -->
      <el-tab-pane label="STRM 记录" name="strm" lazy>
        <StrmLogsTab ref="strmTabRef" />
      </el-tab-pane>

      <!-- ============ Tab 6：清理记录（整理刮削 → 重复清理） ============ -->
      <el-tab-pane label="清理记录" name="dedupe" lazy>
        <DedupeRecordsTab ref="dedupeTabRef" />
      </el-tab-pane>
    </el-tabs>
  </el-card>
  </div>
</template>

<script setup>
import { computed, onMounted, reactive, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElMessage } from 'element-plus'
import { Search } from '@element-plus/icons-vue'
import { api, errMsg, fmtSize, fmtTime, LONG_SCAN_TIMEOUT, saveOk, statusLabel } from '../api'
import { confirmAction } from '../composables/confirmDialog'
import { showScanLoading, closeScanLoading } from '../composables/scanLoading'
import { usePersistedTab } from '../composables/usePersistedTab'
import BackfillDialog from '../components/BackfillDialog.vue'
import ManualTransferDialog from '../components/transfers/ManualTransferDialog.vue'
import TransferRecordActions from '../components/transfers/TransferRecordActions.vue'
import { transferKindMeta, transferStatusTone } from '../components/transfers/transferUi'
import OrganizeLedgerTab from '../components/transfers/OrganizeLedgerTab.vue'
import ScrapeRecordsTab from '../components/transfers/ScrapeRecordsTab.vue'
import StrmLogsTab from '../components/transfers/StrmLogsTab.vue'
import DedupeRecordsTab from '../components/transfers/DedupeRecordsTab.vue'
import LedgerUndoDialog from '../components/transfers/LedgerUndoDialog.vue'

const route = useRoute()
const router = useRouter()
const routeOptions = ref([])
const manualDialogRef = ref(null)

const loadRoutes = async () => {
  try {
    const { data } = await api.get('/api/rules')
    routeOptions.value = Array.isArray(data.routes)
      ? data.routes.filter((r) => r && r.category)
      : []
  } catch { /* ignore */ }
}

const openManualDialog = () => {
  manualDialogRef.value?.open()
}

const organizeTabRef = ref(null)
const scrapeTabRef = ref(null)
const strmTabRef = ref(null)
const dedupeTabRef = ref(null)
const activeTab = usePersistedTab('transfers', ['records', 'ledger', 'organize', 'scrape', 'strm', 'dedupe'], 'records', route, router)
const onTabChange = (tab) => {
  if (tab === 'ledger' && !ledgerLoaded.value) {
    loadLedger()
    loadLedgerRules()
  } else if (tab === 'organize') {
    organizeTabRef.value?.load()
  } else if (tab === 'scrape') {
    scrapeTabRef.value?.load()
  } else if (tab === 'strm') {
    strmTabRef.value?.load()
  } else if (tab === 'dedupe') {
    dedupeTabRef.value?.load()
  }
}

// ---- Tab 1：转存记录（原有逻辑，保持不变） ----
const items = ref([])
const total = ref(0)
const page = ref(1)
const size = ref(50)  // 每页条数：默认 50，可在分页器里切换（20/50/100）
const loading = ref(false)
const retrying = ref(false)
const backfilling = ref(false)
const filter = reactive({ status: '', category: '', kind: '', search: '' })
const statusCounts = ref({ all: 0 })
const QUICK_STATUS_CHIPS = [
  { key: 'all', value: '', label: '全部' },
  { key: 'queued', value: 'queued', label: '排队中' },
  { key: 'failed', value: 'failed', label: '失败' },
  { key: 'blocked', value: 'blocked', label: '已拦截' },
  { key: 'skipped', value: 'skipped', label: '已跳过' },
  { key: 'duplicate', value: 'duplicate', label: '重复' },
  { key: 'success', value: 'success', label: '成功' },
]
const kindMeta = transferKindMeta

const loadError = ref('')
let loadSeq = 0
const load = async () => {
  const seq = ++loadSeq
  loading.value = true
  loadError.value = ''
  try {
    const { data } = await api.get('/api/transfers', {
      params: {
        status: filter.status,
        category: filter.category,
        kind: filter.kind,
        search: filter.search,
        page: page.value,
        size: size.value,
      },
    })
    if (seq !== loadSeq) return  // 已有更新的请求：丢弃过期响应，防止快速筛选时旧页覆盖新页
    const nextItems = data.items || []
    const nextTotal = data.total || 0
    if (page.value > 1 && nextItems.length === 0 && nextTotal > 0) {
      page.value = Math.max(1, Math.ceil(nextTotal / size.value))
      load()
      return
    }
    items.value = nextItems
    total.value = nextTotal
    if (data.status_counts) statusCounts.value = data.status_counts
  } catch (e) {
    if (seq === loadSeq) loadError.value = errMsg(e)
  } finally {
    if (seq === loadSeq) loading.value = false
  }
}

// 筛选/搜索条件变化：重置回第 1 页，避免停在全空页
const loadFromFirstPage = () => { page.value = 1; load() }

// 切换每页条数：回到第 1 页并重新加载
const onSizeChange = () => { page.value = 1; load() }
const retryAll = async () => {
  if (!await confirmAction({
    title: '重试全部失败任务？',
    message: '所有失败任务将重新进入处理队列。',
    confirmText: '重试',
  })) return
  retrying.value = true
  try {
    const { data } = await api.post('/api/transfers/retry-failed')
    if (data.count > 0) {
      saveOk('批量重试成功', `${data.count} 个失败任务已重新入队`)
    } else {
      ElMessage.info('当前没有失败任务')
    }
    load()
  } catch (e) { ElMessage.error(errMsg(e)) } finally { retrying.value = false }
}
const rowHasActions = (row) => ['failed', 'skipped', 'blocked', 'queued', 'duplicate'].includes(row.status)
  || (row.status === 'success' && row.kind === 'share' && row.channel && row.message_id)
  || (['share', 'offline'].includes(row.kind) && !['queued', 'running', 'submitted'].includes(row.status))

const backfillDestIds = async () => {
  if (!await confirmAction({
    title: '补全历史记录的落盘条目？',
    message: '将扫描已成功但缺少落盘条目的转存/云下载记录，在各自目标目录中按标题匹配顶层文件/文件夹并回填（仅补全有把握的唯一匹配，匹配不确定的会跳过）。补全后自动归档的「转存分类联动」才能反查这些历史文件的分类；操作会读取网盘目录，可能耗时数十秒。',
    confirmText: '开始补全',
  })) return
  backfilling.value = true
  showScanLoading({
    title: '正在补全历史落盘记录',
    desc: '正在读取 115 目标目录，请勿切换页面或进行其他操作',
    cancelable: false,
  })
  try {
    const { data } = await api.post('/api/transfers/backfill-dest-ids', {}, { timeout: LONG_SCAN_TIMEOUT })
    if (!data.scanned) {
      ElMessage.info(data.msg || '没有需要补全的成功记录')
    } else {
      saveOk('补全完成', `扫描 ${data.scanned} 条：补全 ${data.updated || 0} 条，未匹配 ${data.unmatched || 0} 条`)
    }
    load()
  } catch (e) { ElMessage.error(errMsg(e)) } finally {
    closeScanLoading()
    backfilling.value = false
  }
}

const onActionCanceled = () => {
  if (items.value.length <= 1 && page.value > 1) page.value -= 1
  load()
}

// ---- 向前补全：通过统一 BackfillDialog 组件处理 ----
const backfillDialogRef = ref(null)
const openBackfill = (row) => backfillDialogRef.value?.openForTransfer(row)

// ---- Tab 2：分流记录（定时自动归档分流的移动账本） ----
const ledgerLoaded = ref(false)
const ledgerLoading = ref(false)
const ledgerItems = ref([])
const ledgerTotal = ref(0)
const ledgerPage = ref(1)
const ledgerSize = ref(50)
const ledgerFilter = reactive({ undone: '', rule_id: null, batch_id: '', keyword: '', category: '' })
const ledgerRules = ref([])
const ledgerBatches = ref([])
const ledgerCategories = ref([])

const ledgerBatchAlive = computed(() => {
  const b = ledgerBatches.value.find((x) => x.batch_id === ledgerFilter.batch_id)
  return b ? Number(b.alive || 0) : 0
})

const loadLedgerRules = async () => {
  try {
    const { data } = await api.get('/api/auto-move/rules')
    ledgerRules.value = data.rules || []
  } catch { /* 规则列表加载失败不阻塞账本 */ }
}

let ledgerSeq = 0
const loadLedger = async () => {
  const seq = ++ledgerSeq
  ledgerLoading.value = true
  try {
    const { data } = await api.get('/api/auto-move/records', {
      params: {
        undone: ['0', '1', 'note'].includes(ledgerFilter.undone) ? ledgerFilter.undone : '',
        rule_id: ledgerFilter.rule_id || 0,
        batch_id: ledgerFilter.batch_id, keyword: ledgerFilter.keyword,
        category: ledgerFilter.category || '',
        page: ledgerPage.value, size: ledgerSize.value,
      },
    })
    if (seq !== ledgerSeq) return
    const nextItems = data.items || []
    const nextTotal = data.total || 0
    if (ledgerPage.value > 1 && nextItems.length === 0 && nextTotal > 0) {
      ledgerPage.value = Math.max(1, Math.ceil(nextTotal / ledgerSize.value))
      loadLedger()
      return
    }
    ledgerItems.value = nextItems
    ledgerTotal.value = nextTotal
    ledgerBatches.value = data.batches || []
    ledgerCategories.value = data.categories || []
    ledgerLoaded.value = true
  } catch (e) {
    if (seq === ledgerSeq) ElMessage.error(errMsg(e))
  } finally {
    if (seq === ledgerSeq) ledgerLoading.value = false
  }
}
const loadLedgerFromFirstPage = () => { ledgerPage.value = 1; loadLedger() }
const onLedgerSizeChange = () => { ledgerPage.value = 1; loadLedger() }

// ---- 撤销（单条 / 整批），可选停用涉及规则 ----
const undoDlgRef = ref(null)
const openUndoOne = (row) => {
  undoDlgRef.value?.openOne(row)
}
const openUndoBatch = () => {
  const b = ledgerBatches.value.find((x) => x.batch_id === ledgerFilter.batch_id)
  if (!b) return
  const ids = String(b.rule_ids || '').split(',').filter((x) => x && x !== '0').map(Number)
  const ruleLabels = ids
    .map((id) => ledgerRules.value.find((r) => r.id === id))
    .filter(Boolean)
    .map((r) => `${r.source_dir} ${r.target_dir}`)
    .join('；') || '（规则已删除）'
  undoDlgRef.value?.openBatch({
    batchId: b.batch_id,
    count: Number(b.alive || 0),
    ruleLabels,
    stopRuleIds: ids,
  })
}

watch(activeTab, (tab) => {
  onTabChange(tab)
})

const consumeQueryStatus = () => {
  if (!route.query.status) return
  const nextQuery = { ...route.query }
  delete nextQuery.status
  router.replace({ path: route.path, query: nextQuery }).catch(() => {})
}

watch(() => route.query.status, (stVal) => {
  if (typeof stVal === 'string' && stVal.trim()) {
    activeTab.value = 'records'
    filter.status = stVal.trim()
    page.value = 1
    load()
    consumeQueryStatus()
  }
})

onMounted(() => {
  loadRoutes()
  const q = route.query
  const qStatus = typeof q.status === 'string' ? q.status.trim() : ''
  const st = String(q.share_text || q.text || '').trim()
  const su = String(q.share_url || q.url || '').trim()
  const sharedText = st && su && !st.includes(su) ? `${st}\n${su}` : (st || su)

  if (qStatus) {
    activeTab.value = 'records'
    filter.status = qStatus
  }
  if (sharedText) {
    manualDialogRef.value?.open(sharedText)
    router.replace({ path: '/transfers', query: {} }).catch(() => {})
  } else if (q.tab || q.status) {
    const nextQuery = { ...q }
    delete nextQuery.tab
    delete nextQuery.status
    router.replace({ path: route.path, query: nextQuery }).catch(() => {})
  }

  if (activeTab.value === 'records') {
    load()
  } else if (activeTab.value === 'ledger') {
    loadLedger()
    loadLedgerRules()
  }
})
</script>

<style scoped>
.card-head { display: flex; align-items: center; justify-content: space-between; flex-wrap: wrap; gap: 10px; }
.title-with-badge { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
.card-title { font-weight: 700; font-size: var(--fs-title); color: var(--saas-text-main); }
.m-tr-title { display: flex; align-items: center; gap: 8px; min-width: 0; }
.m-tr-text { min-width: 0; word-break: break-all; }
.status-chips { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; margin-bottom: 10px; }
.status-chip {
  display: inline-flex; align-items: center; gap: 6px; padding: 4px 12px; border-radius: 6px;
  font-size: var(--fs-caption); cursor: pointer; user-select: none; white-space: nowrap;
  background: var(--glass-bg-strong); color: var(--saas-text-sub);
  border: 1px solid var(--saas-line); transition: all .15s ease;
}
.status-chip:hover { border-color: var(--el-color-primary); color: var(--el-color-primary); }
.status-chip.active {
  background: var(--el-color-primary); border-color: transparent; color: #fff; font-weight: 600;
}
.chip-cnt { font-variant-numeric: tabular-nums; opacity: .85; }
.row-title { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.row-error {
  font-size: var(--fs-caption); color: var(--el-color-danger); margin-top: 2px;
  overflow: hidden; text-overflow: ellipsis; white-space: nowrap;
}
.row-note, .m-card-note {
  font-size: var(--fs-caption); color: var(--el-color-warning); margin-top: 2px;
  overflow: hidden; text-overflow: ellipsis; white-space: nowrap;
}
</style>
