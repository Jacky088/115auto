<template>
  <el-card shadow="never" class="page-card">
    <template #header>
      <div class="card-head">
        <div class="title-with-badge">
          <span class="card-title">记录查询</span>
          <el-tag v-if="activeTab === 'records'" size="small" class="count-tag">共 {{ total }} 条转存</el-tag>
          <el-tag v-else-if="activeTab === 'ledger'" size="small" class="count-tag">共 {{ ledgerTotal }} 条分流</el-tag>
        </div>
      </div>
    </template>

    <el-tabs v-model="activeTab" @tab-change="onTabChange">
      <!-- ============ Tab 1：转存记录 ============ -->
      <el-tab-pane label="转存记录" name="records">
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
          <el-select v-model="filter.category" placeholder="分类" clearable style="width: 115px" @change="loadFromFirstPage">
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
          <el-table-column prop="title" label="标题" min-width="240">
            <template #default="{ row }">
              <div class="row-title" :title="row.title || row.share_code">{{ row.title || row.share_code }}</div>
              <div v-if="row.error" class="row-error" :title="row.error">{{ row.error }}</div>
            </template>
          </el-table-column>
          <el-table-column prop="channel" label="来源" width="120" />
          <el-table-column prop="category" label="分类" width="85" />
          <el-table-column prop="kind" label="类型" width="80">
            <template #default="{ row }">
              <el-tag :type="row.kind === 'offline' ? 'warning'
                              : (row.priority > 0 ? 'danger' : 'primary')" size="small">
                {{ row.kind === 'offline' ? '云下载'
                   : (row.priority > 0 ? '补全' : (row.increment ? '追更' : '分享')) }}
              </el-tag>
            </template>
          </el-table-column>
          <el-table-column prop="target_dir" label="目标目录" width="150" show-overflow-tooltip />
          <el-table-column prop="size" label="大小" width="85">
            <template #default="{ row }">{{ row.size ? fmtSize(row.size) : '-' }}</template>
          </el-table-column>
          <el-table-column prop="file_count" label="文件数" width="75" />
          <el-table-column prop="attempts" label="尝试次数" width="80" />
          <el-table-column prop="status" label="状态" width="90">
            <template #default="{ row }">
              <el-tooltip :content="row.error" :disabled="!row.error">
                <el-tag :type="statusTag(row.status)" size="small">{{ statusLabel[row.status] || row.status }}</el-tag>
              </el-tooltip>
            </template>
          </el-table-column>
          <el-table-column label="操作" width="150" fixed="right">
            <template #default="{ row }">
              <div class="table-actions">
                <el-button v-if="['failed', 'skipped', 'blocked'].includes(row.status)"
                           type="primary" text @click="retry(row)">重试</el-button>
                <el-button v-if="row.status === 'success' && row.kind === 'share'
                                && row.channel && row.message_id"
                           type="primary" text @click="openBackfill(row)">补全</el-button>
                <el-button v-if="row.status === 'queued'"
                           type="danger" text @click="cancelQueued(row)">取消排队</el-button>
              </div>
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
              <div class="m-card-title">{{ row.title || row.share_code }}</div>
              <el-tag :type="statusTag(row.status)" size="small">{{ statusLabel[row.status] || row.status }}</el-tag>
            </div>
            <div class="m-card-meta">
              <el-tag :type="row.kind === 'offline' ? 'warning' : (row.priority > 0 ? 'danger' : 'primary')" size="small">
                {{ row.kind === 'offline' ? '云下载' : (row.priority > 0 ? '补全' : (row.increment ? '追更' : '分享')) }}
              </el-tag>
              <span v-if="row.category">{{ row.category }}</span>
              <span v-if="row.channel">{{ row.channel }}</span>
              <span v-if="row.size">{{ fmtSize(row.size) }}</span>
              <span>{{ fmtTime(row.created_at) }}</span>
            </div>
            <div v-if="row.target_dir" class="m-card-sub">目录：{{ row.target_dir }}</div>
            <div v-if="row.error" class="m-card-err">{{ row.error }}</div>
            <div v-if="['failed', 'skipped', 'blocked', 'queued'].includes(row.status) || (row.status === 'success' && row.kind === 'share' && row.channel && row.message_id)"
                 class="m-card-actions">
              <el-button v-if="['failed', 'skipped', 'blocked'].includes(row.status)"
                         type="primary" text size="small" @click="retry(row)">重试</el-button>
              <el-button v-if="row.status === 'success' && row.kind === 'share' && row.channel && row.message_id"
                         type="primary" text size="small" @click="openBackfill(row)">补全</el-button>
              <el-button v-if="row.status === 'queued'"
                         type="danger" text size="small" @click="cancelQueued(row)">取消排队</el-button>
            </div>
          </div>
        </div>

        <BackfillDialog ref="backfillDialogRef" />

        <!-- 手动转存 / Web Share Target 接收弹窗 -->
        <el-dialog v-model="manualDialog.open" title="手动添加转存" width="min(540px, calc(100vw - 36px))" align-center class="pc-dialog">
          <el-form :model="manualDialog" label-width="84px" @submit.prevent>
            <el-form-item label="转存内容" required>
              <el-input v-model="manualDialog.text" type="textarea" :rows="4"
                        placeholder="支持粘贴 115 分享链接（含提取码）、磁力链接 (magnet:?)、电驴链接 (ed2k://)，或包含链接的整段消息文本..." />
            </el-form-item>
            <el-form-item label="转存方式">
              <el-radio-group v-model="manualDialog.mode">
                <el-radio value="route">按分类自动选择目录</el-radio>
                <el-radio value="dir">指定 115 网盘目录</el-radio>
              </el-radio-group>
            </el-form-item>
            <el-form-item v-if="manualDialog.mode === 'route'" label="指定分类">
              <el-select v-model="manualDialog.category" placeholder="默认按标题规则自动分类" clearable style="width: 100%">
                <el-option v-for="r in routeOptions" :key="r.category" :label="r.category" :value="r.category">
                  <div class="route-opt-row">
                    <span>{{ r.category }}</span>
                    <span class="route-opt-dir" :class="{ skip: r.target_dir === 'skip' }">
                      {{ r.target_dir === 'skip' ? '跳过（不转存）' : (r.target_dir || '未设置') }}
                    </span>
                  </div>
                </el-option>
              </el-select>
            </el-form-item>
            <el-form-item v-else label="目标目录" required>
              <div class="manual-dir-row">
                <el-button class="manual-dir-btn" @click="manualDirPicker = true">
                  <el-icon><FolderOpened /></el-icon>
                  <span class="manual-dir-text" :class="{ empty: !manualDialog.target_dir }">
                    {{ manualDialog.target_dir || '点击选择 115 网盘目录' }}
                  </span>
                </el-button>
                <el-button v-if="manualDialog.target_dir" text type="info" @click="manualDialog.target_dir = ''">
                  清空
                </el-button>
              </div>
            </el-form-item>
          </el-form>
          <template #footer>
            <div class="dialog-footer">
              <el-button @click="manualDialog.open = false">取消</el-button>
              <el-button type="primary" :loading="manualDialog.submitting" @click="submitManualTransfer">
                加入转存队列
              </el-button>
            </div>
          </template>
        </el-dialog>

        <DirPicker v-model="manualDirPicker" title="选择手动转存目标目录" @pick="onPickManualDir" />

        <el-pagination style="margin-top: 14px; justify-content: flex-end" layout="total, sizes, prev, pager, next"
                       :total="total" :page-size="size" :page-sizes="[20, 50, 100]"
                       v-model:current-page="page" v-model:page-size="size"
                       @current-change="load" @size-change="onSizeChange" />
      </el-tab-pane>

      <!-- ============ Tab 2：分流记录（定时文件整理的移动账本） ============ -->
      <el-tab-pane label="分流记录" name="ledger">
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
                       :label="`${r.source_dir} ➔ ${r.target_dir}`" />
          </el-select>
          <el-select v-model="ledgerFilter.batch_id" placeholder="批次" clearable style="width: 260px"
                     @change="loadLedgerFromFirstPage">
            <el-option v-for="b in ledgerBatches" :key="b.batch_id" :value="b.batch_id"
                       :label="`${fmtTime(b.t0)} · ${b.c} 个文件`" />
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

        <el-alert type="info" :closable="false" show-icon style="margin-bottom: 10px"
                  title="以下为定时分流归档的移动记录；撤销会把文件移回原目录" />

        <el-table :data="ledgerItems" size="small" v-loading="ledgerLoading">
          <template #empty>
            <el-empty :image-size="60" description="暂无分流记录" />
          </template>
          <el-table-column prop="created_at" label="时间" width="150">
            <template #default="{ row }">{{ fmtTime(row.created_at) }}</template>
          </el-table-column>
          <el-table-column prop="orig_name" label="文件名" min-width="200" show-overflow-tooltip />
          <el-table-column prop="orig_path" label="源位置" width="160" show-overflow-tooltip />
          <el-table-column prop="dest_path" label="目标位置" min-width="220" show-overflow-tooltip />
          <el-table-column prop="rule_label" label="规则" width="170" show-overflow-tooltip />
          <el-table-column label="状态" width="110">
            <template #default="{ row }">
              <el-tooltip :content="row.undo_note" :disabled="!row.undo_note">
                <el-tag v-if="row.undone === 1" type="info" size="small">已撤销</el-tag>
                <el-tag v-else-if="row.undo_note" type="warning" size="small">需人工核对</el-tag>
                <el-tag v-else type="success" size="small">已归档</el-tag>
              </el-tooltip>
            </template>
          </el-table-column>
          <el-table-column label="操作" width="80" fixed="right">
            <template #default="{ row }">
              <el-button v-if="row.undone === 0" type="danger" text @click="openUndoOne(row)">撤销</el-button>
            </template>
          </el-table-column>
        </el-table>

        <el-pagination style="margin-top: 14px; justify-content: flex-end" layout="total, sizes, prev, pager, next"
                       :total="ledgerTotal" :page-size="ledgerSize" :page-sizes="[20, 50, 100]"
                       v-model:current-page="ledgerPage" v-model:page-size="ledgerSize"
                       @current-change="loadLedger" @size-change="onLedgerSizeChange" />

        <!-- 撤销确认弹窗：说明「再移走」后果，可选停用涉及规则 -->
        <el-dialog v-model="undoDialog.visible" title="撤销分流" width="min(480px, calc(100vw - 36px))" align-center>
          <p style="margin: 0 0 8px">
            将撤销 <b>{{ undoDialog.label }}</b>，文件会被移回分流前的源目录。
          </p>
          <el-alert type="warning" :closable="false" show-icon style="margin-bottom: 10px"
                    title="规则未停用时，下次定时分流会再次移走该文件" />
          <div class="feature-switch-pill" :class="{ 'is-active': undoDialog.stopRules }">
            <div class="feature-meta">
              <span class="feature-name">同时停用涉及的分流规则</span>
              <span class="feature-hint">{{ undoDialog.ruleLabels || '无' }}</span>
            </div>
            <el-switch v-model="undoDialog.stopRules" />
          </div>
          <template #footer>
            <el-button @click="undoDialog.visible = false">取消</el-button>
            <el-button type="danger" :loading="undoDialog.loading" @click="doUndo">撤销并移回</el-button>
          </template>
        </el-dialog>
      </el-tab-pane>

      <!-- ============ Tab 3：整理记录（整理刮削 → 目录整理） ============ -->
      <el-tab-pane label="整理记录" name="organize">
        <OrganizeLedgerTab ref="organizeTabRef" />
      </el-tab-pane>

      <!-- ============ Tab 4：刮削记录（整理刮削 → 媒体刮削） ============ -->
      <el-tab-pane label="刮削记录" name="scrape">
        <ScrapeRecordsTab ref="scrapeTabRef" />
      </el-tab-pane>

      <!-- ============ Tab 5：STRM 记录（.strm 生成与洗版/对账清理审计） ============ -->
      <el-tab-pane label="STRM 记录" name="strm">
        <StrmLogsTab ref="strmTabRef" />
      </el-tab-pane>

      <!-- ============ Tab 6：清理记录（整理刮削 → 重复清理） ============ -->
      <el-tab-pane label="清理记录" name="dedupe">
        <DedupeRecordsTab ref="dedupeTabRef" />
      </el-tab-pane>
    </el-tabs>
  </el-card>
</template>

<script setup>
import { computed, onMounted, onUnmounted, reactive, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElMessage } from 'element-plus'
import { Search } from '@element-plus/icons-vue'
import { api, errMsg, fmtSize, fmtTime, saveOk, statusLabel, statusTagType } from '../api'
import { alertWarning, confirmAction } from '../composables/confirmDialog'
import { usePersistedTab } from '../composables/usePersistedTab'
import BackfillDialog from '../components/BackfillDialog.vue'
import DirPicker from '../components/DirPicker.vue'
import OrganizeLedgerTab from '../components/transfers/OrganizeLedgerTab.vue'
import ScrapeRecordsTab from '../components/transfers/ScrapeRecordsTab.vue'
import StrmLogsTab from '../components/transfers/StrmLogsTab.vue'
import DedupeRecordsTab from '../components/transfers/DedupeRecordsTab.vue'

const route = useRoute()
const router = useRouter()
const routeOptions = ref([])
const manualDirPicker = ref(false)
const manualDialog = reactive({
  open: false,
  text: '',
  mode: 'route',
  category: '',
  target_dir: '',
  submitting: false,
})

const loadRoutes = async () => {
  try {
    const { data } = await api.get('/api/rules')
    routeOptions.value = Array.isArray(data.routes)
      ? data.routes.filter((r) => r && r.category)
      : []
  } catch { /* ignore */ }
}

const onPickManualDir = (path) => {
  if (!path || path === '/') {
    alertWarning({ title: '目录选择无效', message: '不能选择网盘根目录 /，请选择具体子目录' })
    return
  }
  manualDialog.target_dir = path
}

const openManualDialog = () => {
  manualDialog.open = true
  loadRoutes()
}

const submitManualTransfer = async () => {
  const text = manualDialog.text.trim()
  if (!text) {
    alertWarning({ title: '请输入链接', message: '请输入转存链接或包含链接的文本' })
    return
  }
  if (manualDialog.mode === 'dir' && !manualDialog.target_dir) {
    alertWarning({ title: '未选择目录', message: '请先选择 115 目标目录' })
    return
  }
  manualDialog.submitting = true
  try {
    const payload = manualDialog.mode === 'dir'
      ? { text, target_dir: manualDialog.target_dir }
      : { text, category: manualDialog.category }
    const { data } = await api.post('/api/transfers/manual', payload)
    const res = data.result || {}
    if (res.queued > 0) {
      saveOk('转存任务已入队', `已添加 ${res.queued} 个任务${res.duplicates ? `，重复跳过 ${res.duplicates} 个` : ''}`)
      manualDialog.open = false
      manualDialog.text = ''
      manualDialog.category = ''
      loadFromFirstPage()
    } else if (res.duplicates > 0) {
      ElMessage.info(`链接已存在，重复跳过 ${res.duplicates} 个任务`)
      manualDialog.open = false
      loadFromFirstPage()
    } else if (res.blocked) {
      alertWarning({ title: '链接已被拦截', message: '该链接命中黑名单规则，无法加入转存队列' })
    } else if (res.disabled > 0) {
      alertWarning({ title: '转存功能已关闭', message: '对应的「分享转存」或「云下载」功能开关已关闭，请先在「系统设置 → 转存控制」开启后再试' })
    } else if (res.skipped > 0) {
      alertWarning({ title: '未匹配到目标目录', message: '未匹配到有效目标目录（未命中分类或该分类设为「跳过」），请指定分类或切换到「指定 115 目录」后重试' })
    } else {
      alertWarning({ title: '未识别到有效链接', message: '未能识别到有效的 115 分享链接或云下载链接' })
    }
  } catch (e) {
    ElMessage.error(errMsg(e))
  } finally {
    manualDialog.submitting = false
  }
}

const isMobile = ref(window.innerWidth <= 768)
const onRz = () => { isMobile.value = window.innerWidth <= 768 }
onMounted(() => window.addEventListener('resize', onRz))
onUnmounted(() => window.removeEventListener('resize', onRz))

const organizeTabRef = ref(null)
const scrapeTabRef = ref(null)
const strmTabRef = ref(null)
const dedupeTabRef = ref(null)
const activeTab = usePersistedTab('transfers', ['records', 'ledger', 'organize', 'scrape', 'strm', 'dedupe'], 'records', route)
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
const statusTag = statusTagType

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
    items.value = data.items
    total.value = data.total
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
const retry = async (row) => {
  if (!await confirmAction({
    title: '确认重试这条任务？',
    message: `将把「${row.title || row.share_code}」重新加入处理队列。`,
    confirmText: '确认重试',
  })) return
  try {
    await api.post(`/api/transfers/${row.id}/retry`)
    ElMessage.success('已重新入队')
    load()
  } catch (e) { ElMessage.error(errMsg(e)) }
}
// ---- 向前补全：通过统一 BackfillDialog 组件处理 ----
const backfillDialogRef = ref(null)
const openBackfill = (row) => backfillDialogRef.value?.openForTransfer(row)

const cancelQueued = async (row) => {
  if (!await confirmAction({
    title: '取消这条排队转存任务？',
    message: `将从等待队列移除「${row.title || row.share_code}」，不再执行转存。`,
    confirmText: '确认取消',
    danger: true,
  })) return
  try {
    await api.delete(`/api/transfers/${row.id}`)
    ElMessage.success('已取消排队任务')
    if (items.value.length <= 1 && page.value > 1) page.value -= 1
    load()
  } catch (e) { ElMessage.error(errMsg(e)) }
}

// ---- Tab 2：分流记录（定时自动归档分流的移动账本） ----
const ledgerLoaded = ref(false)
const ledgerLoading = ref(false)
const ledgerItems = ref([])
const ledgerTotal = ref(0)
const ledgerPage = ref(1)
const ledgerSize = ref(50)
const ledgerFilter = reactive({ undone: '', rule_id: null, batch_id: '', keyword: '' })
const ledgerRules = ref([])
const ledgerBatches = ref([])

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
const undoDialog = reactive({
  visible: false, loading: false, label: '', ruleLabels: '',
  record_id: 0, batch_id: '', stopRules: false,
})
const openUndoOne = (row) => {
  undoDialog.record_id = row.id
  undoDialog.batch_id = ''
  undoDialog.label = `「${row.orig_name}」`
  undoDialog.ruleLabels = row.rule_label || ''
  undoDialog.stopRules = false
  undoDialog.visible = true
}
const openUndoBatch = () => {
  const b = ledgerBatches.value.find((x) => x.batch_id === ledgerFilter.batch_id)
  if (!b) return
  undoDialog.record_id = 0
  undoDialog.batch_id = b.batch_id
  undoDialog.label = `本批次（${b.c} 条记录）`
  const ids = String(b.rule_ids || '').split(',').filter((x) => x && x !== '0').map(Number)
  undoDialog.ruleLabels = ids
    .map((id) => ledgerRules.value.find((r) => r.id === id))
    .filter(Boolean)
    .map((r) => `${r.source_dir} ➔ ${r.target_dir}`)
    .join('；') || '（规则已删除）'
  undoDialog.stopRules = false
  undoDialog.visible = true
}
const doUndo = async () => {
  undoDialog.loading = true
  try {
    const { data } = await api.post('/api/auto-move/records/undo', {
      record_id: undoDialog.record_id || undefined,
      batch_id: undoDialog.batch_id || undefined,
      stop_rule_ids: undoDialog.stopRules ? currentStopRuleIds() : [],
    })
    const parts = [`恢复 ${data.undone} 条`]
    if (data.failed) parts.push(`失败 ${data.failed} 条`)
    if (data.skipped?.length) parts.push(`跳过 ${data.skipped.length} 条（${data.skipped[0].reason}）`)
    if (data.disabled_rules?.length) parts.push(`已停用 ${data.disabled_rules.length} 条规则`)
    if (data.undone > 0) saveOk('撤销完成', parts.join('，'))
    else ElMessage.warning(parts.join('，') || '没有可撤销的记录')
    undoDialog.visible = false
    loadLedger()
  } catch (e) { ElMessage.error(errMsg(e)) } finally { undoDialog.loading = false }
}
// 停用规则 id 取当前撤销目标的涉及规则（单条=该行规则；整批=批次聚合的 rule_ids）
const currentStopRuleIds = () => {
  if (undoDialog.record_id) {
    const row = ledgerItems.value.find((x) => x.id === undoDialog.record_id)
    return row ? [row.task_id] : []
  }
  const b = ledgerBatches.value.find((x) => x.batch_id === undoDialog.batch_id)
  return String(b?.rule_ids || '').split(',').filter((x) => x && x !== '0').map(Number)
}

watch(activeTab, (tab) => {
  onTabChange(tab)
})

watch(() => route.query.status, (stVal) => {
  if (typeof stVal === 'string' && stVal.trim()) {
    activeTab.value = 'records'
    filter.status = stVal.trim()
    page.value = 1
    load()
  }
})

onMounted(() => {
  loadRoutes()
  const qStatus = typeof route.query.status === 'string' ? route.query.status.trim() : ''
  if (qStatus) {
    activeTab.value = 'records'
    filter.status = qStatus
  }
  if (activeTab.value === 'records') {
    load()
  } else {
    onTabChange(activeTab.value)
  }
  const q = route.query
  const st = String(q.share_text || q.text || '').trim()
  const su = String(q.share_url || q.url || '').trim()
  const sharedText = st && su && !st.includes(su) ? `${st}\n${su}` : (st || su)
  if (sharedText) {
    manualDialog.text = sharedText
    manualDialog.open = true
    loadRoutes()
    router.replace({ path: '/transfers', query: {} })
  }
})
</script>

<style scoped>
.card-head { display: flex; align-items: center; justify-content: space-between; flex-wrap: wrap; gap: 10px; }
.title-with-badge { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
.card-title { font-weight: 700; font-size: var(--fs-title); color: var(--saas-text-main); }
.route-opt-row { display: flex; align-items: center; justify-content: space-between; gap: 12px; width: 100%; }
.route-opt-dir { font-size: var(--fs-caption); color: var(--text-muted); max-width: 240px; overflow: hidden; text-overflow: ellipsis; }
.route-opt-dir.skip { color: var(--el-color-warning); }
.manual-dir-row { display: flex; align-items: center; gap: 8px; width: 100%; }
.manual-dir-btn { flex: 1; min-width: 0; justify-content: flex-start; }
.manual-dir-text { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.manual-dir-text.empty { color: var(--text-muted); }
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
</style>
