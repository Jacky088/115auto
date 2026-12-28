<template>
  <div>
  <div class="media-pipeline">

  <!-- 节点 1：整理规则 -->
  <div class="pipe-node">
    <div class="pipe-box">
      <div class="pipe-head has-body">
        <div class="pipe-title"><SoftIcon name="layers" tone="purple" size="sm" />整理规则</div>
        <div class="step-ops">
          <el-button type="primary" size="small" @click="openOrganizeRuleDialog()">+ 添加整理规则</el-button>
        </div>
      </div>

    <div v-if="organizeRules.length" class="active-rules-table">
      <el-table :data="organizeRules" size="small" stripe class="pc-only-table">
        <el-table-column prop="name" label="规则名称" min-width="120" />
        <el-table-column prop="source_dir" label="源扫描目录（杂乱文件）" min-width="180" />
        <el-table-column label="目标整理目录（规范存放）" min-width="180">
          <template #default="{ row }">
            <span :class="{ 'text-muted': !row.target_dir || row.target_dir === row.source_dir }">
              {{ row.target_dir || (row.source_dir + '（默认在源目录整理）') }}
            </span>
          </template>
        </el-table-column>
        <el-table-column label="媒体类型" width="125" align="center">
          <template #default="{ row }">
            <el-tag v-if="row.media_type === 'movie'" size="small" type="primary" effect="plain">仅电影</el-tag>
            <el-tag v-else-if="row.media_type === 'tv'" size="small" type="success" effect="plain">仅剧集/动漫</el-tag>
            <el-tag v-else size="small" type="info" effect="plain">全部处理(不限)</el-tag>
          </template>
        </el-table-column>
        <el-table-column label="启用" width="75" align="center">
          <template #default="{ row }">
            <el-switch :model-value="!!row.enabled" size="small" @change="(v) => toggleRuleEnabled(row, v)" />
          </template>
        </el-table-column>
        <el-table-column label="操作" width="104" align="center">
          <template #default="{ row }">
            <div class="table-actions">
              <el-button link type="primary" size="small" @click="openOrganizeRuleDialog(row)">编辑</el-button>
              <el-button link type="danger" size="small" @click="confirmDelRule(row.id)">删除</el-button>
            </div>
          </template>
        </el-table-column>
      </el-table>
      <div class="mobile-card-list">
        <div v-for="row in organizeRules" :key="row.id" class="m-card-item">
          <div class="m-card-head">
            <div class="m-card-title">{{ row.name }}</div>
            <el-switch :model-value="!!row.enabled" size="small" @change="(v) => toggleRuleEnabled(row, v)" />
          </div>
          <div class="m-card-meta">
            <el-tag v-if="row.media_type === 'movie'" size="small" type="primary" effect="plain">仅电影</el-tag>
            <el-tag v-else-if="row.media_type === 'tv'" size="small" type="success" effect="plain">仅剧集/动漫</el-tag>
            <el-tag v-else size="small" type="info" effect="plain">全部处理</el-tag>
          </div>
          <div class="m-card-sub">源：{{ row.source_dir }}</div>
          <div class="m-card-sub">目标：{{ row.target_dir || (row.source_dir + '（源目录整理）') }}</div>
          <div class="m-card-actions">
            <el-button text type="primary" size="small" @click="openOrganizeRuleDialog(row)">编辑</el-button>
            <el-button text type="danger" size="small" @click="confirmDelRule(row.id)">删除</el-button>
          </div>
        </div>
      </div>
    </div>
    <div v-else class="empty-rules-box">
      <span>当前暂无整理规则。请点击右上角「+ 添加整理规则」配置杂乱源目录与归档目标目录。</span>
    </div>
    </div>
  </div>

  <!-- 节点 2：执行控制 -->
  <div class="pipe-node">
    <div class="pipe-box">
      <div class="pipe-head">
        <div class="pipe-title"><SoftIcon name="play" tone="blue" size="sm" />执行控制</div>
        <div class="step-actions">
          <el-tag
            v-if="status.schedule?.organize_enabled"
            type="success"
            effect="plain"
            class="clickable-tag"
            @click="switchTab('settings')"
          >
            定时已开启（{{ status.schedule.organize_type === 'fixed_times' ? '固定时段' : `每 ${status.schedule.organize_hours || 12} 小时` }}）
          </el-tag>
          <template v-else>
            <el-tag type="info" effect="plain" size="small">定时未开启</el-tag>
            <el-button link type="primary" size="small" @click="switchTab('settings')">开启定时 →</el-button>
          </template>
          <span class="step-meta">
            启用规则 {{ activeOrganizeRules.length }} 条 · 上次运行：{{ status.last_run.organize ? fmtTime(status.last_run.organize) : '尚未执行' }}
          </span>
          <el-button size="default" :disabled="organizeBtnDisabled || startingOrganize" :loading="previewing" @click="openPreview">
            预览整理效果
          </el-button>
          <el-tooltip :content="organizeBtnTip" :disabled="!organizeBtnDisabled && !previewing" placement="top">
            <span>
              <el-button
                type="primary"
                size="default"
                :disabled="organizeBtnDisabled || previewing"
                :loading="startingOrganize || status.gate.organize_running"
                @click="runOrganize"
              >
                运行目录整理
              </el-button>
            </span>
          </el-tooltip>
        </div>
      </div>

      <div v-if="!organizeEnabled" class="tip-box is-warn mt12" style="display: flex; align-items: center; justify-content: space-between; gap: 10px; flex-wrap: wrap">
        <span>「目录整理」功能总开关已关闭，手动预览/执行与后台定时整理均已停用。</span>
        <el-button type="primary" plain size="small" @click="switchTab('settings')">前往开启 →</el-button>
      </div>
      <div v-if="status.gate.active_mode === 'organize'" class="running-banner">
        <div class="rb-left">
          <el-tag type="primary" effect="dark" size="small">目录整理执行中</el-tag>
          <span class="rb-phase">{{ phaseLabel }}</span>
          <span class="rb-label">{{ activeProgressLabel }}</span>
        </div>
        <div class="rb-right">
          <el-progress
            v-if="progressPercent > 0"
            :percentage="progressPercent"
            :stroke-width="10"
            style="width: 180px"
          />
          <el-button type="danger" size="small" plain :loading="stopping" @click="stopMedia">
            安全中断（处理完当前文件后停止）
          </el-button>
        </div>
      </div>
    </div>
  </div>

  <!-- 节点 3：最近一轮整理战报 -->
  <div class="pipe-node">
    <div class="pipe-box pipe-ledger">
      <div class="pipe-head has-body">
        <div class="pipe-title"><SoftIcon name="clock" tone="green" size="sm" />最近一轮整理战报</div>
        <div class="step-ops">
          <el-button
            v-if="!latestReport.empty && latestReport.active_count > 0"
            type="danger"
            plain
            size="small"
            :loading="undoingBatch"
            @click="undoBatch(latestReport.batch_id)"
          >
            撤销本轮整理
          </el-button>
          <el-button size="small" plain @click="loadRecords">刷新</el-button>
          <el-button link type="primary" size="small" @click="$router.push('/transfers?tab=organize')">
            查看详细整理记录 →
          </el-button>
        </div>
      </div>

      <template v-if="!latestReport.empty">
        <div class="commit-bar" style="margin-bottom: 10px">
          <div class="cb-stats" style="display: flex; align-items: center; gap: 8px; flex-wrap: wrap">
            <el-tag size="small" effect="plain">{{ latestReport.trigger === 'schedule' ? '定时执行' : '手动执行' }}</el-tag>
            <span class="step-meta">{{ fmtTime(latestReport.finished_at) }} · #{{ latestReport.batch_id }}</span>
            <el-tag type="success" effect="light" size="small">成功整理 {{ latestReport.done || 0 }} 项</el-tag>
            <el-tooltip
              :content="`跳过 ${latestReport.skipped || 0} 项 · 失败 ${latestReport.failed || 0} 项`"
              :disabled="!(latestReport.unorganized > 0)"
              placement="top"
            >
              <el-tag :type="(latestReport.unorganized || 0) > 0 ? 'warning' : 'info'" effect="light" size="small">
                未整理 {{ latestReport.unorganized || 0 }} 项
              </el-tag>
            </el-tooltip>
            <el-tag v-if="latestReport.undone_count > 0 && latestReport.active_count === 0" type="info" effect="plain" size="small">
              本轮已撤销
            </el-tag>
            <el-tag v-else-if="latestReport.undone_count > 0" type="warning" effect="plain" size="small">
              含 {{ latestReport.undone_count }} 项已单条撤销
            </el-tag>
          </div>
        </div>

        <el-table v-if="latestReport.groups && latestReport.groups.length" :data="latestReport.groups" stripe size="small" class="pc-only-table">
          <el-table-column label="作品 / 剧集" min-width="200" show-overflow-tooltip>
            <template #default="{ row }">
              <span><SoftIcon :name="row.media_type === 'tv' ? 'tv' : 'video'" :tone="row.media_type === 'tv' ? 'sub' : 'blue'" size="sm" style="margin-right:6px;vertical-align:middle" />{{ row.title }}</span>
              <span v-if="row.year" class="step-meta"> ({{ row.year }})</span>
            </template>
          </el-table-column>
          <el-table-column label="整理数量" width="150">
            <template #default="{ row }">
              <span>{{ row.count }} {{ row.media_type === 'tv' ? '集' : (row.is_bdmv ? '套' : '部') }}</span>
              <span v-if="row.sub_count > 0" class="step-meta">（含 {{ row.sub_count }} 字幕）</span>
            </template>
          </el-table-column>
          <el-table-column prop="target_disp" label="目标规范路径" min-width="240" show-overflow-tooltip />
        </el-table>
        <div v-if="latestReport.groups && latestReport.groups.length" class="mobile-card-list">
          <div v-for="(row, idx) in latestReport.groups" :key="row.target_disp || idx" class="m-card-item">
            <div class="m-card-head">
              <div class="m-card-title title-with-soft"><SoftIcon :name="row.media_type === 'tv' ? 'tv' : 'video'" :tone="row.media_type === 'tv' ? 'sub' : 'blue'" size="sm" /><span class="m-title-text">{{ row.title }}<span v-if="row.year" class="step-meta"> ({{ row.year }})</span></span></div>
              <el-tag size="small" effect="plain">{{ row.count }} {{ row.media_type === 'tv' ? '集' : (row.is_bdmv ? '套' : '部') }}</el-tag>
            </div>
            <div class="m-card-sub">目标：{{ row.target_disp }}<span v-if="row.sub_count > 0">（含 {{ row.sub_count }} 字幕）</span></div>
          </div>
        </div>
        <div v-else class="empty-box">
          本轮无新移动文件（已全部达标或跳过）。
        </div>
        <div v-if="(latestReport.total_groups || 0) > (latestReport.groups?.length || 0)" class="tip-block mt8">
          … 其余 {{ latestReport.total_groups - latestReport.groups.length }} 部作品未展开，完整逐文件明细与单条撤销请前往「记录查询 → 整理记录」。
        </div>
      </template>
      <div v-else class="empty-box">
        暂无整理战报。配置上方目录整理规则并运行后，此处将展示最近一轮整理战报（不论手动或定时均自动更新）。
      </div>
    </div>
  </div>
  </div>

  <!-- 预览抽屉 -->
  <el-drawer v-model="previewDrawer.open" class="media-dialog" title="目录整理预览（只读，不修改网盘）" :size="isMobile ? '94%' : '72%'">
    <div class="mb12">
      共扫描到 <b>{{ previewDrawer.total }}</b> 个视频/原盘项目，其中
      <el-tag type="warning" size="small">{{ previewDrawer.pending_count }} 项需要调整命名/位置</el-tag>
      ，其余已符合规范结构。
      <div v-if="previewDrawer.scan_stats" class="stat-line" style="margin-top: var(--sp-1)">
        已过滤：非视频 {{ previewDrawer.scan_stats.non_video || 0 }} ·
        类型互斥 {{ previewDrawer.scan_stats.media_type_skip || 0 }} ·
        花絮广告 {{ previewDrawer.scan_stats.extra_skip || 0 }} ·
        已被其他规则处理 {{ previewDrawer.scan_stats.dedup_seen || 0 }}
      </div>
    </div>
    <div v-if="previewDrawer.items.length" class="mb12" style="display: flex; gap: 8px; flex-wrap: wrap; align-items: center">
      <el-input
        v-model="drawerSearch"
        placeholder="搜索文件名 / 路径"
        clearable
        size="small"
        style="width: 240px"
        @input="drawerPage = 1"
      />
      <el-radio-group v-model="drawerStatus" size="small" @change="drawerPage = 1">
        <el-radio-button value="all">全部 ({{ previewDrawer.items.length }})</el-radio-button>
        <el-radio-button value="pending">待调整 ({{ previewDrawer.pending_count }})</el-radio-button>
        <el-radio-button value="ok">已规范 ({{ Math.max(0, previewDrawer.total - previewDrawer.pending_count) }})</el-radio-button>
      </el-radio-group>
      <span class="step-meta">匹配 {{ drawerFilteredItems.length }} 条</span>
    </div>
    <el-table :data="drawerPagedItems" size="small" stripe max-height="66vh" class="pc-only-table">
      <template #empty><el-empty :image-size="60" description="无匹配条目" /></template>
      <el-table-column type="index" :index="(i) => (drawerPage - 1) * drawerPageSize + i + 1" label="#" width="55" />
      <el-table-column prop="orig_path" label="当前 115 路径" min-width="230" show-overflow-tooltip />
      <el-table-column label="整理后规范路径" min-width="250" show-overflow-tooltip>
        <template #default="{ row }">{{ row.target_path }}/{{ row.target_name }}</template>
      </el-table-column>
      <el-table-column label="类型" width="75">
        <template #default="{ row }"><el-tag size="small">{{ row.media_type === 'tv' ? '剧集' : '电影' }}</el-tag></template>
      </el-table-column>
      <el-table-column label="字幕" width="60" align="center" prop="subtitle_count" />
      <el-table-column label="状态" width="110">
        <template #default="{ row }">
          <el-tag size="small" :type="row.already_ok ? 'success' : 'warning'">
            {{ row.already_ok ? '已规范跳过' : '待重命名/移动' }}
          </el-tag>
        </template>
      </el-table-column>
    </el-table>
    <div class="mobile-card-list">
      <el-empty v-if="!drawerPagedItems.length" :image-size="60" description="无匹配条目" />
      <div v-for="(row, i) in drawerPagedItems" :key="row.orig_path || i" class="m-card-item">
        <div class="m-card-head">
          <div class="m-card-meta">
            <el-tag size="small">{{ row.media_type === 'tv' ? '剧集' : '电影' }}</el-tag>
            <span v-if="row.subtitle_count">字幕 {{ row.subtitle_count }}</span>
          </div>
          <el-tag size="small" :type="row.already_ok ? 'success' : 'warning'">
            {{ row.already_ok ? '已规范跳过' : '待重命名/移动' }}
          </el-tag>
        </div>
        <div class="m-card-sub">原：{{ row.orig_path }}</div>
        <div class="m-card-sub">新：{{ row.target_path }}/{{ row.target_name }}</div>
      </div>
    </div>
    <el-pagination
      v-if="drawerPageCount > 1"
      style="margin-top: 12px; justify-content: flex-end"
      layout="total, prev, pager, next"
      :total="drawerFilteredItems.length"
      :page-size="drawerPageSize"
      v-model:current-page="drawerPage"
    />
  </el-drawer>


  <OrganizePreviewDialog
    v-model:visible="orgPreview.visible"
    :items="orgPreview.items"
    :pending="orgPreview.pending"
    :total="orgPreview.total"
    :scan-stats="orgPreview.scan_stats"
    :from-cache="orgFromCache"
    :countdown="orgCountdown"
    :confirming="orgConfirming"
    @rescan="orgRescan"
    @confirm="confirmRunOrganize"
  />
  </div>
</template>

<script setup>
import { computed, inject, onUnmounted, ref, watch } from 'vue'
import { api, errMsg, fmtTime, toast } from '../../api'
import { runPreviewJob } from '../../composables/previewJob'
import { alertWarning, confirmAction } from '../../composables/confirmDialog'
import OrganizePreviewDialog from './OrganizePreviewDialog.vue'

const {
  status,
  organizeRules,
  activeOrganizeRules,
  isBusy,
  isMobile,
  phaseLabel,
  activeProgressLabel,
  progressPercent,
  stopping,
  stopMedia,
  loadStatus,
  openOrganizeRuleDialog,
  toggleRuleEnabled,
  delRule,
  switchTab,
} = inject('mediaCtx')

const latestReport = ref({ empty: true })
const recordsLoaded = ref(false)
const startingOrganize = ref(false)
const previewing = ref(false)
const undoingBatch = ref(false)

const organizeEnabled = computed(() => !!status.value.enabled?.organize)
const organizeBtnDisabled = computed(() => !status.value.running || !organizeEnabled.value || isBusy.value || activeOrganizeRules.value.length === 0)
const organizeBtnTip = computed(() => {
  if (!status.value.running) return '顶栏系统处于停止状态，请先启动系统'
  if (!organizeEnabled.value) return '「目录整理」总开关已关闭，请先在「策略与设置」中开启'
  if (activeOrganizeRules.value.length === 0) return '暂无启用的整理目录规则，请先点击上方添加'
  if (isBusy.value) return '已有互斥任务运行中（自动归档 / 目录整理 / 媒体刮削 / STRM / 重复清理），同一时间只能执行一项，请等待结束'
  return ''
})

let recordLoadSeq = 0
async function loadRecords() {
  const seq = ++recordLoadSeq
  try {
    const { data } = await api.get('/api/media/organize/latest-report')
    if (seq === recordLoadSeq) {
      latestReport.value = data || { empty: true }
      recordsLoaded.value = true
    }
  } catch (e) {
    if (seq === recordLoadSeq) toast.error(errMsg(e))
  }
}

// 预览缓存与自动暂存：与转存分流同一套交互——扫描结果缓存 10 分钟，
// 期内再次点击直接调出（确认执行仍会重新扫描，文件有变动按最新状态整理）
const ORG_PREVIEW_CACHE_TTL = 10 * 60 * 1000
const orgPreviewCache = ref(null)   // { ts, data }
const orgFromCache = ref(false)
const orgCountdown = ref(0)         // 弹窗自动暂存倒计时（秒）= 缓存剩余寿命
let orgPreviewTimer = null

const openOrgPreviewDialog = (data, fromCache) => {
  orgPreview.value = {
    visible: true,
    items: data.items || [],
    pending: data.pending_count,
    total: data.total,
    scan_stats: data.scan_stats || null,
  }
  orgFromCache.value = !!fromCache
  startOrgCountdown()
}
const startOrgCountdown = () => {
  stopOrgCountdown()
  const tick = () => {
    if (!orgPreviewCache.value) { stopOrgCountdown(); orgPreview.value.visible = false; return }
    const remainMs = orgPreviewCache.value.ts + ORG_PREVIEW_CACHE_TTL - Date.now()
    orgCountdown.value = Math.max(0, Math.ceil(remainMs / 1000))
    if (remainMs <= 0) {
      // 10 分钟到期：清理缓存；若弹窗已关闭则安静退出，打开中仅提示不强关以免丢失勾选
      stopOrgCountdown()
      orgPreviewCache.value = null
      orgFromCache.value = false
      toast.info('预览缓存已过期，确认执行前建议点击「重新扫描」获取最新目录')
    }
  }
  tick()
  orgPreviewTimer = setInterval(tick, 1000)
}
const stopOrgCountdown = () => {
  if (orgPreviewTimer) { clearInterval(orgPreviewTimer); orgPreviewTimer = null }
}
const previewAbort = new AbortController()

async function runOrganize() {
  if (startingOrganize.value) return
  // 缓存命中：10 分钟内的预览结果直接拉起，不重复消耗 115 扫描请求
  if (orgPreviewCache.value && Date.now() - orgPreviewCache.value.ts < ORG_PREVIEW_CACHE_TTL) {
    openOrgPreviewDialog(orgPreviewCache.value.data, true)
    return
  }
  // 两段式执行：先试运行预览待整理清单，用户在弹窗确认后才真正发起。
  // 异步扫描任务 + 轮询进度：大目录不再阻塞请求超时，按 Esc 可取消
  startingOrganize.value = true
  let data
  try {
    data = await runPreviewJob('/api/media/organize/preview', {},
      { text: '正在扫描待整理媒体，请勿进行其他操作……（按 Esc 可取消扫描）', signal: previewAbort.signal })
  } catch (e) {
    if (e?.silent) return  // 等待超时：已由预览任务给出提示，扫描仍在后台继续
    if (e?.cancelled) toast.info('已取消扫描')
    else toast.error(errMsg(e))
    return
  } finally {
    startingOrganize.value = false
  }
  if (!data.ok) {
    toast.error(data.msg || '预览失败')
    return
  }
  const blocked = data.scan_stats?.blocked_rules || []
  if (blocked.length) {
    if (!data.total) {
      await alertWarning({
        title: '扫描目录被拦截',
        message: blocked.map((b) => `${b.dir || b.source_dir}: ${b.reason || b.msg}`).join('\n'),
      })
      return
    }
    toast.warning(`有 ${blocked.length} 条规则源目录不合规已跳过，其余规则已正常预览`)
  }
  if (data.truncated) toast.warning(data.msg || '本轮扫描达到预算上限，已返回部分结果')
  orgPreviewCache.value = { ts: Date.now(), data }
  openOrgPreviewDialog(data, false)
}

const orgRescan = async () => {
  orgPreview.value.visible = false
  orgPreviewCache.value = null
  stopOrgCountdown()
  await runOrganize()
}

// ---- 整理预览确认弹窗（分层应对大清单：汇总 → 分组摘要 → 搜索/筛选 + 前端分页） ----
const orgPreview = ref({ visible: false, items: [], pending: 0, total: 0 })
const orgConfirming = ref(false)

const confirmRunOrganize = async (selectedIds) => {
  if (!status.value.running || !organizeEnabled.value || isBusy.value) {
    await alertWarning({
      title: '当前无法执行目录整理',
      message: !status.value.running
        ? '顶栏系统处于停止状态，请先启动系统。'
        : (!organizeEnabled.value ? '「目录整理」总开关已关闭，请先在「策略与设置」中开启。' : '已有互斥任务正在执行，请等待结束后再试。'),
    })
    return
  }
  const ids = Array.isArray(selectedIds) ? selectedIds : []
  if (!ids.length) {
    alertWarning({ title: '未选择文件', message: '请至少勾选一个需要执行目录整理的文件' })
    return
  }
  orgConfirming.value = true
  try {
    const { data } = await api.post('/api/media/organize/run', {
      include_ids: ids,
    })
    orgPreview.value.visible = false
    orgPreviewCache.value = null  // 执行会改变网盘状态，缓存预览已过时
    stopOrgCountdown()
    toast.success(data.msg || '目录整理已发起')
    await Promise.all([loadStatus(), loadRecords()])
  } catch (e) { toast.error(errMsg(e)) }
  finally { orgConfirming.value = false }
}

// ---------- 只读预览抽屉（搜索 + 状态筛选 + 前端分页） ----------
const previewDrawer = ref({ open: false, total: 0, pending_count: 0, items: [] })
const drawerSearch = ref('')
const drawerStatus = ref('all')
const drawerPage = ref(1)
const drawerPageSize = 50
const drawerFilteredItems = computed(() => {
  const kw = drawerSearch.value.trim().toLowerCase()
  return (previewDrawer.value.items || []).filter((it) => {
    if (drawerStatus.value === 'pending' && it.already_ok) return false
    if (drawerStatus.value === 'ok' && !it.already_ok) return false
    if (!kw) return true
    return [it.orig_name, it.orig_path, it.target_path, it.target_name]
      .some((s) => String(s || '').toLowerCase().includes(kw))
  })
})
const drawerPageCount = computed(() =>
  Math.max(1, Math.ceil(drawerFilteredItems.value.length / drawerPageSize)))
const drawerPagedItems = computed(() =>
  drawerFilteredItems.value.slice(
    (drawerPage.value - 1) * drawerPageSize,
    drawerPage.value * drawerPageSize,
  ))

async function openPreview() {
  if (previewing.value) return
  previewing.value = true
  try {
    const data = await runPreviewJob('/api/media/organize/preview', {},
      { text: '正在扫描待整理媒体，请勿进行其他操作……（按 Esc 可取消扫描）', signal: previewAbort.signal })
    if (!data.ok) {
      toast.error(data.msg || '预览失败')
      return
    }
    if (data.truncated) toast.warning(data.msg || '本轮扫描达到预算上限，已返回部分结果')
    const blockedRules = data.scan_stats?.blocked_rules || []
    if (blockedRules.length) {
      if (!data.total) {
        alertWarning({
          title: '源目录设置不合法',
          message: blockedRules.map((b) => `${b.source_dir || ''}: ${b.msg || '源目录不合法'}`).join('\n'),
        })
        return
      }
      toast.warning(`有 ${blockedRules.length} 条规则源目录不合规已跳过，其余规则已正常预览`)
    }
    drawerSearch.value = ''
    drawerStatus.value = 'all'
    drawerPage.value = 1
    previewDrawer.value = { open: true, total: data.total, pending_count: data.pending_count,
                            items: data.items || [], scan_stats: data.scan_stats || null }
  } catch (e) {
    if (e?.silent) return  // 等待超时：已由预览任务给出提示，扫描仍在后台继续
    if (e?.cancelled) toast.info('已取消扫描')
    else toast.error(errMsg(e))
  }
  finally { previewing.value = false }
}

async function confirmDelRule(id) {
  if (!await confirmAction({
    title: '删除这条整理规则？',
    message: '删除后无法恢复。',
    confirmText: '删除',
    danger: true,
  })) return
  await delRule(id)
}

// ---------- 本轮战报整批撤销 ----------
async function undoBatch(batchId) {
  if (!await confirmAction({
    title: '撤销本轮全部整理？',
    message: '将把本轮整理的文件批量移回源目录（单条撤销请前往「记录查询 → 整理记录」）。',
    confirmText: '确认撤销本轮',
    danger: true,
  })) return
  undoingBatch.value = true
  try {
    const { data } = await api.post('/api/media/records/undo', { batch_id: batchId })
    toast.success(data.msg)
    await loadRecords()
  } catch (e) { toast.error(errMsg(e)) }
  finally { undoingBatch.value = false }
}

function clearPreviewCache() {
  orgPreviewCache.value = null
  stopOrgCountdown()
}

watch(() => orgPreview.value.visible, (vis) => {
  if (!vis) stopOrgCountdown()
})

onUnmounted(() => {
  stopOrgCountdown()
  previewAbort.abort()
})

defineExpose({
  loadRecords,
  clearPreviewCache,
  hasLoadedRecords: () => recordsLoaded.value,
})
</script>
