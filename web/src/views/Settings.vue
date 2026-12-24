<template>
  <div class="settings-page">
    <el-card v-if="loadError" shadow="never" class="page-card">
      <el-result icon="warning" title="设置加载失败" :sub-title="loadError">
        <template #extra>
          <el-button type="primary" @click="load">重试</el-button>
        </template>
      </el-result>
    </el-card>

    <el-card v-if="loaded" shadow="never" class="page-card">
      <template #header>
        <div class="settings-toolbar">
          <div class="toolbar-left">
            <span class="settings-title">系统设置</span>
            <el-tag v-if="dirty" type="danger" effect="plain" size="small">● 有未保存的更改</el-tag>
            <el-button v-if="dirty" type="primary" size="small" :loading="saving" :disabled="saving || canceling" @click="save">保存设置</el-button>
            <el-button size="small" class="doctor-btn" :loading="doctorLoading" @click="onDoctorClick">系统自检</el-button>
            <span class="tip pc-only-tip" style="margin-left: 4px">
              {{ saveHint }}
            </span>
          </div>

          <div class="toolbar-right">
            <el-autocomplete
              v-model="searchQuery"
              :fetch-suggestions="querySearch"
              :trigger-on-focus="true"
              placeholder="搜索设置、302、客户端拦截、Bark..."
              clearable
              class="settings-search-input"
              popper-class="settings-search-popper"
              @select="onSearchSelect"
            >
              <template #prefix><el-icon><Search /></el-icon></template>
              <template #default="scope">
                <div v-if="scope && scope.item" class="search-item">
                  <div class="search-item-main">
                    <span class="search-label">
                      <template v-for="(part, idx) in splitHighlightParts(scope.item.value, searchQuery)" :key="idx">
                        <mark v-if="part.hit" class="search-hl">{{ part.text }}</mark>
                        <template v-else>{{ part.text }}</template>
                      </template>
                    </span>
                    <span v-if="scope.item.desc" class="search-desc">{{ scope.item.desc }}</span>
                  </div>
                  <el-tag
                    size="small"
                    :type="scope.item.route ? 'warning' : 'info'"
                    effect="plain"
                    class="search-tab-tag"
                  >
                    {{ scope.item.route ? `${scope.item.pageLabel || '跳转'} →` : tabLabel(scope.item.tab) }}
                  </el-tag>
                </div>
              </template>
            </el-autocomplete>
          </div>
        </div>
      </template>

      <el-form label-position="top" class="settings-form" autocomplete="off" @submit.prevent>
        <!-- 阻止浏览器密码管理器将设置页首个输入框（TG 代理）误认为登录用户名 -->
        <div style="position: absolute; top: -9999px; left: -9999px; width: 0; height: 0; overflow: hidden;" aria-hidden="true">
          <input type="text" name="fake_username_remember" tabindex="-1" autocomplete="username" />
          <input type="password" name="fake_password_remember" tabindex="-1" autocomplete="current-password" />
        </div>
        <div class="tip-box" style="margin-bottom: 12px">
          <span v-if="activeTab === 'transfer'">
            <strong>作用域提示：</strong>115 分享转存与云下载开关、每日上限、分享体积下限、云下载正片最小体积按当前工作区「<strong>{{ currentAccount?.name || '默认账户' }}</strong>」独立保存；分享追更、追更沿用历史目录、按文件名去重、转存间隔、失败重试退避、115 空间不足自动暂停及 Telegram 相关配置为全局共享。
          </span>
          <span v-else-if="activeTab === 'media'">
            <strong>作用域提示：</strong>OpenList 服务连接与管理员凭据为<strong>全局共享</strong>；各工作区的存储映射请在「媒体中心 → 策略与设置」中配置。
          </span>
          <span v-else>
            <strong>作用域提示：</strong>此页签配置为<strong>全局共享</strong>，修改后对所有 115 工作区共同生效。
          </span>
        </div>
        <el-tabs v-model="activeTab" class="settings-tabs" @tab-change="onTabChange">
          <el-tab-pane name="transfer">
            <template #label><span class="tab-label"><el-icon><Refresh /></el-icon><span>转存控制</span></span></template>
            <TransferSettings
              ref="transferRef"
              :f="f"
              v-model:poll-preset="pollPreset"
              v-model:transfer-preset="transferPreset"
              v-model:retry-preset="retryPreset"
            />
          </el-tab-pane>

          <el-tab-pane name="notify">
            <template #label><span class="tab-label"><el-icon><Bell /></el-icon><span>消息通知</span></span></template>
            <NotifySettings :f="f" @sync-f="syncF" />
          </el-tab-pane>

          <el-tab-pane name="schedule">
            <template #label><span class="tab-label"><el-icon><Timer /></el-icon><span>风控管理</span></span></template>
            <ScheduleSettings :f="f" />
          </el-tab-pane>

          <el-tab-pane name="wash">
            <template #label><span class="tab-label"><el-icon><MagicStick /></el-icon><span>洗版升级</span></span></template>
            <WashSettings :f="f" @dirty="onChildDirty" />
          </el-tab-pane>

          <el-tab-pane name="backup">
            <template #label><span class="tab-label"><el-icon><FolderChecked /></el-icon><span>备份恢复</span></span></template>
            <BackupSettings ref="backupRef" :f="f" @dirty="onChildDirty" @clear-dirty="clearDirty" @sync-f="syncF" />
          </el-tab-pane>

          <el-tab-pane name="media">
            <template #label><span class="tab-label"><el-icon><VideoCamera /></el-icon><span>媒体服务</span></span></template>
            <div id="settings-openlist-service" class="media-settings-group">
              <OpenListServiceCard />
            </div>
          </el-tab-pane>

          <el-tab-pane name="api">
            <template #label><span class="tab-label"><el-icon><Key /></el-icon><span>接口与服务</span></span></template>
            <ApiSettings :f="f" @sync-f="syncF" />
          </el-tab-pane>
        </el-tabs>

        <div class="btn-row" style="margin-top: 16px">
          <el-button :disabled="!dirty || saving" :loading="canceling" @click="cancelChanges">取消更改</el-button>
          <el-button type="primary" :disabled="!dirty || canceling || saving" :loading="saving" @click="save">保存设置</el-button>
        </div>
      </el-form>
    </el-card>

    <!-- 未保存提醒浮动条：长表单滚到任何位置都能直接保存或取消。
         放在 el-card 之外，避免卡片 backdrop-filter 成为 position:fixed 的包含块 -->
    <SaveDock :visible="loaded && dirty" :loading="saving" :canceling="canceling" @save="save" @cancel="cancelChanges" />

    <!-- 系统自检弹窗 -->
    <el-dialog v-model="doctorOpen" title="系统自检" width="min(760px, calc(100vw - 36px))" align-center>
      <div v-if="doctor" class="toolbar" style="margin-bottom: 10px">
        <el-tag :type="doctorTagType(doctor.overall)" effect="dark">
          {{ doctorTagText(doctor.overall) }}
        </el-tag>
        <span class="tip">{{ doctorSummary }}</span>
      </div>
      <el-table v-loading="doctorLoading" :data="doctor ? doctor.checks : []" size="small" max-height="420" class="pc-only-table">
        <el-table-column prop="name" label="检查项" width="150" />
        <el-table-column label="状态" width="88">
          <template #default="{ row }">
            <el-tag :type="doctorTagType(row.status)" size="small">{{ doctorTagText(row.status) }}</el-tag>
          </template>
        </el-table-column>
        <el-table-column prop="detail" label="结果" min-width="260" show-overflow-tooltip />
      </el-table>
      <div v-loading="doctorLoading" class="mobile-card-list" style="max-height: 420px; overflow-y: auto">
        <div v-for="(row, idx) in (doctor ? doctor.checks : [])" :key="row.name || idx" class="m-card-item">
          <div class="m-card-head">
            <div class="m-card-title">{{ row.name }}</div>
            <el-tag :type="doctorTagType(row.status)" size="small">{{ doctorTagText(row.status) }}</el-tag>
          </div>
          <div class="m-card-sub">{{ row.detail }}</div>
        </div>
      </div>
      <template #footer>
        <el-button :disabled="!doctor" @click="copyDoctor">复制报告</el-button>
        <el-button type="primary" :loading="doctorLoading" @click="executeDoctor">重新检查</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<script setup>
import { computed, nextTick, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElMessage } from 'element-plus'
import { api, errMsg, saveOk, SECRET_MASK } from '../api'
import { confirmAction } from '../composables/confirmDialog'
import { useUnsavedGuard } from '../composables/unsavedGuard'
import { usePersistedTab } from '../composables/usePersistedTab'
import { scheduleCenterElTab } from '../composables/useAutoCenterTab'
import SaveDock from '../components/SaveDock.vue'
import TransferSettings from '../components/settings/TransferSettings.vue'
import ScheduleSettings from '../components/settings/ScheduleSettings.vue'
import NotifySettings from '../components/settings/NotifySettings.vue'
import WashSettings from '../components/settings/WashSettings.vue'
import BackupSettings from '../components/settings/BackupSettings.vue'
import ApiSettings from '../components/settings/ApiSettings.vue'
import OpenListServiceCard from '../components/settings/OpenListServiceCard.vue'
import {
  CUSTOM_PRESET_LABEL,
  POLL_PRESETS,
  RETRY_PRESETS,
  SETTINGS_SAVE_HINTS,
  SETTINGS_TAB_LABELS,
  TRANSFER_PRESETS,
  searchSettingsIndex,
  splitHighlightParts,
  validateSettingsForm,
} from '../components/settings/settingsMeta'
import { copyText } from '../components/files/clipboardUtils'
import { useAccountStore } from '../composables/accountStore'
import '../components/settings/settings.css'
import '../components/settings/settings-cards.css'

const { currentAccount } = useAccountStore()
const route = useRoute()
const router = useRouter()
const transferRef = ref(null)
const backupRef = ref(null)
const f = ref({})
const loaded = ref(false)
const loadError = ref('')

const tabLabel = (tab) => SETTINGS_TAB_LABELS[tab] || tab

const activeTab = usePersistedTab('settings', Object.keys(SETTINGS_TAB_LABELS), 'transfer', route, router)
const saveHint = computed(() => SETTINGS_SAVE_HINTS[activeTab.value] || '修改需点击「保存设置」后生效')
const searchQuery = ref('')

const retryPreset = ref('标准（1分/5分/30分）')
const pollPreset = ref('标准（30秒~2分）')
const transferPreset = ref('标准（1~3分）')
const dirty = ref(false)

let suppressWatch = false

const querySearch = (queryString, cb) => {
  cb(searchSettingsIndex(queryString))
}

const onSearchSelect = (item) => {
  if (!item) return
  searchQuery.value = ''
  if (item.route) {
    router.push({
      path: item.route,
      query: item.tab ? { tab: item.tab } : undefined,
    }).catch(() => {})
    if (item.anchor) {
      window.setTimeout(() => {
        const el = document.querySelector(item.anchor)
        if (el) {
          el.scrollIntoView({ behavior: 'smooth', block: 'center' })
          el.classList.add('setting-highlight-flash')
          setTimeout(() => el.classList.remove('setting-highlight-flash'), 1800)
        }
      }, 420)
    }
    return
  }
  activeTab.value = item.tab
  nextTick(() => {
    scheduleCenterElTab(() => document.querySelector('.settings-page'), true)
    const anchor = item.anchor
      ? document.querySelector(`.settings-page ${item.anchor}`)
      : null
    const pane = document.querySelector(`.settings-page #pane-${item.tab}`) ||
      document.querySelector(`.settings-page .${item.tab}-settings-group`)
    let target = null
    if (pane) {
      const term = item.value.toLowerCase()
      const candidates = pane.querySelectorAll('.el-form-item, .subcard, .feature-switch-pill, .el-card')
      for (const node of candidates) {
        const label = node.querySelector('.el-form-item__label, .section-title, .feature-name, .el-card__header')
        if (label && label.textContent.toLowerCase().includes(term)) {
          target = node
          break
        }
      }
      if (!target) {
        for (const node of candidates) {
          const text = node.textContent.toLowerCase()
          if (item.keywords?.some((kw) => text.includes(kw.toLowerCase()))) {
            target = node
            break
          }
        }
      }
    }
    const el = anchor || target || document.querySelector(`.settings-page .${item.tab}-settings-group`) || pane
    if (el) {
      el.scrollIntoView({ behavior: 'smooth', block: 'center' })
      el.classList.add('setting-highlight-flash')
      setTimeout(() => el.classList.remove('setting-highlight-flash'), 1800)
    }
  })
}

const onTabChange = () => {
  // 保持组件内部响应式状态切换，不劫持修改 window.location.hash，避免与 Hash 路由发生冲突
}

const syncF = (patch) => {
  suppressWatch = true
  Object.assign(f.value, patch)
  nextTick(() => {
    try {
      const base = JSON.parse(baselineSnapshot)
      Object.assign(base.f, patch)
      baselineSnapshot = JSON.stringify(base)
    } catch {
      baselineSnapshot = takeSnapshot()
    }
    dirty.value = takeSnapshot() !== baselineSnapshot
    suppressWatch = false
  })
}

const onChildDirty = () => {
  dirty.value = true
}

const clearDirty = () => {
  dirty.value = false
  baselineSnapshot = takeSnapshot()
}

// ---- 系统自检 ----
const doctorOpen = ref(false)
const doctorLoading = ref(false)
const doctor = ref(null)
const DOCTOR_TEXT = { ok: '正常', warn: '警告', fail: '失败', skip: '跳过' }
const doctorTagText = (s) => DOCTOR_TEXT[s] || s || ''
const doctorSummary = computed(() => {
  const d = doctor.value
  if (!d) return ''
  const c = d.counts || {}
  const parts = [`正常 ${c.ok || 0}`, `警告 ${c.warn || 0}`, `失败 ${c.fail || 0}`]
  if (c.skip) parts.push(`跳过 ${c.skip}`)
  return `共 ${d.checks.length} 项：${parts.join(' / ')} · 版本 ${d.version}`
})
const doctorTagType = (s) => (s === 'ok' ? 'success' : s === 'warn' ? 'warning'
  : s === 'fail' ? 'danger' : 'info')
const executeDoctor = async () => {
  doctorLoading.value = true
  try {
    doctor.value = (await api.get('/api/system/doctor')).data
    doctorOpen.value = true
  } catch (e) {
    ElMessage.error(errMsg(e) || '自检失败')
  } finally {
    doctorLoading.value = false
  }
}

const onDoctorClick = async () => {
  const ok = await confirmAction({
    title: '是否执行系统自检？',
    message: '将对数据库、磁盘与 115 容量、账号登录及队列状态进行只读检查，并生成脱敏诊断报告（不修改任何数据）。',
    confirmText: '开始自检',
    cancelText: '取消',
    type: 'info',
  })
  if (!ok) return
  await executeDoctor()
}
const copyDoctor = async () => {
  const text = doctor.value && doctor.value.report
  if (!text) return
  await copyText(text)
}

useUnsavedGuard(dirty, () => {
  dirty.value = false
})

let baselineSnapshot = ''

const takeSnapshot = () => JSON.stringify({
  f: f.value,
  retry: retryPreset.value,
  poll: pollPreset.value,
  trans: transferPreset.value,
})

const checkDirty = () => {
  if (suppressWatch || !baselineSnapshot) return
  dirty.value = takeSnapshot() !== baselineSnapshot
}

watch([f, retryPreset, pollPreset, transferPreset], checkDirty, { deep: true })

const load = async () => {
  suppressWatch = true
  loadError.value = ''
  try {
    const raw = (await api.get('/api/settings')).data || {}
    
    // 强类型安全归一化，防止 Element Plus 挂载后隐式转换触发 watch 误判 dirty
    f.value = {
      ...raw,
      daily_limit: Number(raw.daily_limit || 50),
      min_size_gb: Number(raw.min_size_gb ?? 0.2),
      offline_min_valid_mb: Number(raw.offline_min_valid_mb ?? 50),
      schedule_jitter_min: Number(raw.schedule_jitter_min ?? 5),
      batch_rest_count: Number(raw.batch_rest_count ?? 3),
      batch_rest_min_min: Number(raw.batch_rest_min_min ?? 2),
      batch_rest_max_min: Number(raw.batch_rest_max_min ?? 5),
      health_check_interval_min: Number(raw.health_check_interval_min ?? 10),
      dedup_cache_ttl_sec: Number(raw.dedup_cache_ttl_sec ?? 90),
      auto_backup_days: Number(raw.auto_backup_days ?? 7),
      auto_backup_time: raw.auto_backup_time || '04:00',
      auto_backup_channels: Array.isArray(raw.auto_backup_channels)
        ? raw.auto_backup_channels
        : (raw.auto_backup_channels ? String(raw.auto_backup_channels).split(',').map(s => s.trim()).filter(Boolean) : []),
      bundle_meta_mode: raw.bundle_meta_mode || 'nfo',
      bundle_slim_db: raw.bundle_slim_db !== undefined ? !!raw.bundle_slim_db : true,
      bundle_include_credentials: raw.bundle_include_credentials !== undefined ? !!raw.bundle_include_credentials : false,
      bundle_export_dest: raw.bundle_export_dest || 'local',
      bundle_restore_source: raw.bundle_restore_source || 'local',
      bundle_restore_credentials: raw.bundle_restore_credentials !== undefined ? !!raw.bundle_restore_credentials : false,
      bundle_restore_meta: raw.bundle_restore_meta !== undefined ? !!raw.bundle_restore_meta : true,
      batch_rest_enabled: raw.batch_rest_enabled !== undefined ? !!raw.batch_rest_enabled : true,
    }

    // 回填三组预设（非预设自定义值保留原值，不被误覆盖为「标准」）
    const hit = (arr, cur, pick) => {
      if (!Array.isArray(cur) || cur.some((x) => x === null || x === undefined)) return arr[1].label
      const m = arr.find((p) => pick(p).length === cur.length && pick(p).every((n, i) => Number(n) === Number(cur[i])))
      return m ? m.label : CUSTOM_PRESET_LABEL
    }
    retryPreset.value = hit(RETRY_PRESETS, f.value.retry_backoff || [], (p) => p.sec)
    pollPreset.value = hit(POLL_PRESETS, [f.value.poll_interval_min, f.value.poll_interval_max],
                           (p) => [p.min, p.max])
    transferPreset.value = hit(TRANSFER_PRESETS, [f.value.transfer_interval_min, f.value.transfer_interval_max],
                               (p) => [p.min, p.max])

    loaded.value = true
    await nextTick()
    scheduleCenterElTab(() => document.querySelector('.settings-page'), false)
    // 挂载稳定后锁定基准快照
    baselineSnapshot = takeSnapshot()
    dirty.value = false
    suppressWatch = false
    return true
  } catch (e) {
    loadError.value = errMsg(e) || '设置加载失败'
    ElMessage.error(loadError.value)
    suppressWatch = false
    return false
  }
}

const validateForm = () => validateSettingsForm(f.value, (tab) => { activeTab.value = tab })

const canceling = ref(false)
const saving = ref(false)

const cancelChanges = async () => {
  const ok = await confirmAction({
    title: '放弃未保存的更改？',
    message: '将丢弃当前在系统设置页中尚未保存的所有修改，并还原为上次已保存的配置。',
    confirmText: '放弃更改',
    cancelText: '继续编辑',
    type: 'warning',
    danger: true,
  })
  if (!ok) return
  canceling.value = true
  try {
    const okLoad = await load()
    if (okLoad) {
      transferRef.value?.resetProxyEdit?.()
      saveOk('已取消更改', '已还原为上次保存的配置')
    }
  } finally {
    canceling.value = false
  }
}

const save = async () => {
  if (saving.value || canceling.value) return
  if (!validateForm()) return
  const retrySel = RETRY_PRESETS.find((p) => p.label === retryPreset.value)
  const pollSel = POLL_PRESETS.find((p) => p.label === pollPreset.value)
  const transSel = TRANSFER_PRESETS.find((p) => p.label === transferPreset.value)
  const backoff = retrySel ? retrySel.sec : f.value.retry_backoff
  const pollMin = pollSel ? pollSel.min : f.value.poll_interval_min
  const pollMax = pollSel ? pollSel.max : f.value.poll_interval_max
  const transMin = transSel ? transSel.min : f.value.transfer_interval_min
  const transMax = transSel ? transSel.max : f.value.transfer_interval_max
  saving.value = true
  try {
    const payload = JSON.parse(JSON.stringify(f.value))
    for (const k of Object.keys(payload)) {
      if (k.startsWith('auto_move_')) delete payload[k]
    }
    const sentRetry = retryPreset.value
    const sentPoll = pollPreset.value
    const sentTrans = transferPreset.value
    const submitted = {
      ...payload,
      retry_backoff: backoff,
      poll_interval_min: pollMin,
      poll_interval_max: pollMax,
      transfer_interval_min: transMin,
      transfer_interval_max: transMax,
    }
    await api.put('/api/settings', submitted)
    const sentProxy = String(payload.proxy || '').trim()
    const baseF = JSON.parse(JSON.stringify(f.value))
    Object.assign(baseF, submitted)
    if (sentProxy && sentProxy !== SECRET_MASK) {
      baseF.proxy = SECRET_MASK
      if (String(f.value.proxy || '').trim() === sentProxy) {
        suppressWatch = true
        f.value.proxy = SECRET_MASK
        transferRef.value?.resetProxyEdit?.()
        await nextTick()
        suppressWatch = false
      }
    }
    baselineSnapshot = JSON.stringify({
      f: baseF,
      retry: sentRetry,
      poll: sentPoll,
      trans: sentTrans,
    })
    dirty.value = takeSnapshot() !== baselineSnapshot
    saveOk('设置已保存', '转存间隔、限额、开关等已即时生效')
  } catch (e) {
    ElMessage.error(errMsg(e))
  } finally {
    saving.value = false
  }
}

onMounted(load)
</script>
