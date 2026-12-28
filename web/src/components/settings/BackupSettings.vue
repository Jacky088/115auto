<template>
  <div class="backup-settings-group">
    <div class="settings-col">
    <!-- 定时自动备份 -->
    <div class="section-card">
      <div class="section-title">定时自动备份</div>
      <el-form-item label="自动备份">
        <div class="switch-row">
          <el-switch v-model="f.auto_backup_enabled" @change="onEnabledChange" />
          <span class="tip">开启后按设定周期自动备份（可分发至 Telegram Bot、WebDAV 云端或本地存储）</span>
        </div>
      </el-form-item>
      <el-form-item label="备份途径">
        <div class="feature-switches-grid" style="width: 100%">
          <div class="feature-switch-pill" :class="{ 'is-active': selectedChannels.includes('tgbot') }">
            <div class="feature-meta">
              <span class="feature-name">Telegram Bot</span>
              <span class="feature-hint">
                JSON 业务数据
                <template v-if="!hasTgBot">（未配置，请先在「消息通知」设置）</template>
              </span>
            </div>
            <el-switch
              :model-value="selectedChannels.includes('tgbot')"
              :disabled="!f.auto_backup_enabled"
              @update:model-value="toggleChannel('tgbot', $event)"
            />
          </div>
          <el-tooltip
            :disabled="davReady"
            content="WebDAV 尚未配置或测试未通过，请先在下方配置"
            placement="top"
          >
            <div class="feature-switch-pill" :class="{ 'is-active': selectedChannels.includes('webdav') }">
              <div class="feature-meta">
                <span class="feature-name">WebDAV 云端</span>
                <span class="feature-hint">整机包 ZIP：瘦身库 + .nfo</span>
              </div>
              <el-switch
                :model-value="selectedChannels.includes('webdav')"
                :disabled="!f.auto_backup_enabled || !davReady"
                @update:model-value="toggleChannel('webdav', $event)"
              />
            </div>
          </el-tooltip>
          <div class="feature-switch-pill" :class="{ 'is-active': selectedChannels.includes('local') }">
            <div class="feature-meta">
              <span class="feature-name">本地存储</span>
              <span class="feature-hint">JSON.GZ，服务器 data/backups/ 目录</span>
            </div>
            <el-switch
              :model-value="selectedChannels.includes('local')"
              :disabled="!f.auto_backup_enabled"
              @update:model-value="toggleChannel('local', $event)"
            />
          </div>
        </div>
      </el-form-item>
      <el-form-item label="备份间隔">
        <div class="range-row">
          <span class="tip">每</span>
          <el-input-number
            v-model="f.auto_backup_days"
            :min="1"
            :max="365"
            :step="1"
            :step-strictly="true"
            :precision="0"
            :disabled="!f.auto_backup_enabled"
            @change="emit('dirty')"
          />
          <span class="tip">天</span>
          <template v-if="f.auto_backup_enabled">
            <span class="tip">推送时间</span>
            <el-time-select
              v-model="f.auto_backup_time"
              start="00:00"
              step="00:30"
              end="23:30"
              placeholder="选择时间"
              style="width: 116px"
              @change="emit('dirty')"
            />
          </template>
        </div>
        <div v-if="f.auto_backup_enabled" class="tip-box mt8" style="width: 100%">
          周期到达当天在此时间推送（默认 04:00，推荐凌晨闲时备份）
        </div>
        <div v-else class="tip-box is-warn mt8" style="width: 100%">需先开启上方「自动备份」总开关</div>
      </el-form-item>

      <!-- 已开通途径与恢复指引 -->
      <el-form-item label="开通与恢复">
        <div v-if="!f.auto_backup_enabled" class="tip-box is-warn" style="width: 100%">
          请先开启上方「自动备份」总开关以激活所选途径的定时备份任务
        </div>
        <div v-else-if="selectedChannels.length === 0" class="tip-box is-warn" style="width: 100%">
          当前尚未勾选任何备份途径，定时备份任务触发时将不会分发到任何目标。请至少勾选一种备份途径并保存设置。
        </div>
        <div v-else class="channel-status-list">
          <!-- TG Bot 状态与恢复说明 -->
          <div v-if="selectedChannels.includes('tgbot')" class="channel-status-item">
            <div class="channel-status-header">
              <el-tag type="success" size="small" effect="plain">Telegram Bot</el-tag>
              <span class="channel-title">自动推送已开通</span>
            </div>
            <div class="channel-desc">
              备份文件将按设定的周期自动打包推送到您的 Telegram Bot 私聊。<br />
              <b>恢复方式：</b>在 Telegram 私聊中把备份文件发送/转发给 Bot，并回复 <code>/restore confirm</code> 即可一键恢复业务数据。
            </div>
            <div v-if="!hasTgBot" class="tip warn-text" style="margin-top: 4px">
              检测到尚未配置 Telegram Bot，请前往「消息通知」设置 Bot Token 与 Chat ID，否则定时备份无法推送。
            </div>
          </div>

          <!-- WebDAV 状态与恢复入口 -->
          <div v-if="selectedChannels.includes('webdav')" class="channel-status-item">
            <div class="channel-status-header">
              <el-tag type="success" size="small" effect="plain">WebDAV 云端</el-tag>
              <span class="channel-title">云端备份已开通</span>
              <el-button
                type="primary"
                plain
                size="small"
                class="channel-action-btn"
                @click="webdavRef?.openRestoreDialog('auto')"
              >
                从 WebDAV 恢复历史备份
              </el-button>
            </div>
            <div class="channel-desc">
              备份文件将按设定的周期自动生成整机迁移包并上传至已配置的 WebDAV 目录，并按策略自动轮转旧备份。<br />
              <b>固定策略：</b>固定打包为「瘦身数据库 + 仅 .nfo」（不含海报大图与敏感凭据），不受手动迁移包档位影响。<br />
              <b>恢复方式：</b>点击「从 WebDAV 恢复历史备份」即可在线拉取远端历史备份包并执行覆盖还原。
            </div>
            <div class="channel-retention-row">
              <span class="channel-retention-label">自动清理：</span>
              <span>定时备份保留最近</span>
              <el-input-number
                v-model="davKeepDraft"
                :min="1"
                :max="100"
                :step="1"
                :step-strictly="true"
                :precision="0"
                size="small"
                :disabled="!davReady"
              />
              <span>份（默认 10，仅清理 <code>auto/</code>）</span>
              <el-button
                type="primary"
                plain
                size="small"
                :disabled="!davReady || davKeepDraft === davSavedKeep"
                :loading="davSavingKeep"
                @click="applyDavKeepCount"
              >
                保存
              </el-button>
            </div>
          </div>

          <!-- 本地存储状态与恢复入口 -->
          <div v-if="selectedChannels.includes('local')" class="channel-status-item">
            <div class="channel-status-header">
              <el-tag type="success" size="small" effect="plain">本地存储</el-tag>
              <span class="channel-title">本地自动备份已开通</span>
              <el-button
                type="primary"
                plain
                size="small"
                class="channel-action-btn"
                @click="localRestoreVisible = true"
              >
                查看并恢复本地备份
              </el-button>
            </div>
            <div class="channel-desc">
              备份文件将按设定的周期自动保存至服务器 <code>data/backups/</code> 目录，并自动保留最新 10 份历史备份。<br />
              <b>恢复方式：</b>点击「查看并恢复本地备份」可查看本地备份列表、下载文件或一键执行覆盖还原。
            </div>
          </div>
        </div>
      </el-form-item>
    </div>

    <!-- JSON 备份恢复 -->
    <div class="section-card">
      <div class="section-title">JSON 备份恢复</div>
      <el-form-item label="备份数据">
        <div class="range-row" style="width: 100%">
          <el-button :loading="exporting" :disabled="exporting" @click="backupExport">导出数据备份</el-button>
        </div>
        <div class="tip" style="width: 100%">
          备份含设置/频道/规则/路由/黑名单/订阅/转存记录/自动整理/媒体规则/操作账本及待刮削/跳过任务（JSON，不含登录密码、Bot Token 等敏感凭据与本地海报目录）
        </div>
      </el-form-item>
      <el-form-item label="从备份恢复">
        <div class="range-row" style="width: 100%">
          <input
            ref="restoreInput"
            type="file"
            accept=".json,.gz,.zip,application/json,application/gzip,application/x-gzip,application/zip"
            style="display: none"
            @change="onRestoreFile"
          />
          <el-button @click="restoreInput?.click()">选择备份文件（JSON / GZ / ZIP）</el-button>
          <el-button
            type="danger"
            plain
            :loading="restoring"
            :disabled="!restoreFile"
            @click="doRestore"
          >
            恢复数据
          </el-button>
        </div>
        <div v-if="restoreFile" class="tip selected-count">
          已选：{{ restoreFile.name }}（{{ Math.max(1, Math.round(restoreFile.size / 1024)) }} KB）
        </div>
        <div class="tip" style="width: 100%">
          支持网页导出的 <code>.json</code> 与 TG 自动备份的 <code>.json.gz</code>（及 <code>.zip</code>），将<b class="warn-text">整体覆盖</b>上述全部业务数据
          （本机登录密码、各类密钥凭据及 115/TG 登录态保留不变；新版备份可恢复待刮削/跳过任务，旧版备份会清空旧刮削队列，恢复后系统回到停止状态）。也可把备份文件私聊发给 Bot，回复 <code>/restore confirm</code> 恢复
        </div>
      </el-form-item>
    </div>

    </div>

    <div class="settings-col">
    <!-- 整机迁移包（ZIP · 跨机完整迁移） -->
    <MigrationBundleCard
      ref="bundleCardRef"
      :f="f"
      :dav-ready="davReady"
      :webdav-exporting="!!webdavRef?.isExporting"
      :fmt-backup-counts="fmtBackupCounts"
      @dirty="emit('dirty')"
      @clear-dirty="emit('clear-dirty')"
      @export-webdav="webdavRef?.exportToWebDAV($event)"
      @open-webdav-restore="webdavRef?.openRestoreDialog('migration')"
    />

    <!-- WebDAV 云端备份存储 -->
    <WebDAVSettings
      ref="webdavRef"
      :restore-credentials="!!f.bundle_restore_credentials"
      :restore-meta="f.bundle_restore_meta !== false"
      @status-changed="onDavStatusChanged"
      @keep-count-changed="onDavKeepChanged"
      @backup-done="bundleCardRef?.loadBundleEstimate()"
      @clear-dirty="emit('clear-dirty')"
    />
    </div>

    <!-- 本地备份历史与恢复弹窗 -->
    <LocalBackupRestoreDialog v-model="localRestoreVisible" @clear-dirty="emit('clear-dirty')" />
  </div>
</template>

<script setup>
import { computed, ref } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { api, errMsg, saveOk } from '../../api'
import { alertWarning, confirmAction } from '../../composables/confirmDialog'
import WebDAVSettings from './WebDAVSettings.vue'
import LocalBackupRestoreDialog from './LocalBackupRestoreDialog.vue'
import MigrationBundleCard from './MigrationBundleCard.vue'

const props = defineProps({
  f: {
    type: Object,
    required: true,
  },
})

const emit = defineEmits(['dirty', 'clear-dirty', 'sync-f'])

const webdavRef = ref(null)
const bundleCardRef = ref(null)
const localRestoreVisible = ref(false)
const davReady = computed(() => !!webdavRef.value?.davReady)
const davKeepDraft = ref(10)
const davSavedKeep = ref(10)
const davSavingKeep = ref(false)
const hasTgBot = computed(() => !!(props.f.notify_token && props.f.notify_chat_id))

const onDavKeepChanged = (val) => {
  const n = Number(val) || 10
  davSavedKeep.value = n
  davKeepDraft.value = n
}

const applyDavKeepCount = async () => {
  if (!webdavRef.value?.saveKeepCount) return
  davSavingKeep.value = true
  try {
    await webdavRef.value.saveKeepCount(davKeepDraft.value)
  } finally {
    davSavingKeep.value = false
  }
}

const onEnabledChange = () => {
  emit('dirty')
}

const selectedChannels = computed({
  get() {
    return Array.isArray(props.f.auto_backup_channels) ? props.f.auto_backup_channels : []
  },
  set(vals) {
    const clean = Array.isArray(vals) ? [...vals] : []
    if (clean.includes('tgbot') && !hasTgBot.value) {
      props.f.auto_backup_channels = clean.filter((c) => c !== 'tgbot')
      emit('dirty')
      alertWarning({ title: '前置配置未完成', message: '尚未配置 Telegram Bot，请前往「消息通知」设置 Bot Token 与 Chat ID' })
      return
    }
    props.f.auto_backup_channels = clean
    emit('dirty')
  },
})

const toggleChannel = (value, enabled) => {
  const next = new Set(selectedChannels.value)
  if (enabled) next.add(value)
  else next.delete(value)
  selectedChannels.value = [...next]
}

const onDavStatusChanged = (ready, isInitial = false) => {
  if (!ready) {
    const patch = {}
    if (props.f.bundle_export_dest === 'webdav') patch.bundle_export_dest = 'local'
    if (props.f.bundle_restore_source === 'webdav') patch.bundle_restore_source = 'local'
    if (Array.isArray(props.f.auto_backup_channels) && props.f.auto_backup_channels.includes('webdav')) {
      patch.auto_backup_channels = props.f.auto_backup_channels.filter((c) => c !== 'webdav')
    }
    if (Object.keys(patch).length) {
      if (isInitial) {
        emit('sync-f', patch)
      } else {
        Object.assign(props.f, patch)
        emit('dirty')
      }
    }
  }
}

// ---- 备份恢复 ----
const restoreInput = ref(null)
const restoreFile = ref(null)
const restoring = ref(false)
const exporting = ref(false)

const extractBlobErr = async (e) => {
  const d = e?.response?.data
  if (d instanceof Blob) {
    try {
      const txt = await d.text()
      const parsed = JSON.parse(txt)
      if (parsed?.detail) return String(parsed.detail)
    } catch { /* ignore */ }
  }
  return errMsg(e)
}

const onRestoreFile = (ev) => {
  const file = ev.target.files?.[0]
  ev.target.value = ''
  restoreFile.value = null
  if (!file) return
  const lower = (file.name || '').toLowerCase()
  if (!lower.endsWith('.json') && !lower.endsWith('.gz') && !lower.endsWith('.zip')) {
    alertWarning({ title: '文件格式无效', message: '请选择 .json、.json.gz 或 .zip 格式的备份文件' })
    return
  }
  if (file.size > 64 * 1024 * 1024) {
    alertWarning({ title: '备份文件过大', message: '文件超过 64MB 上限，无法作为备份导入' })
    return
  }
  restoreFile.value = file
}

const fmtBackupCounts = (s) => (
  `频道 ${s.channels || 0}、规则 ${s.rules || 0}、路由 ${s.routes || 0}、` +
  `黑名单 ${s.blacklist || 0}、订阅 ${s.subscriptions || 0}、转存 ${s.transfers || 0}、` +
  `自动整理 ${s.auto_move_rules || 0}、媒体规则 ${s.media_rules || 0}、操作账本 ${s.organized_records || 0}` +
  (s.media_tasks != null ? `、待刮削任务 ${s.media_tasks}` : '')
)

const backupExport = async () => {
  if (exporting.value) return
  exporting.value = true
  try {
    const resp = await api.get('/api/backup/export', { responseType: 'blob' })
    const url = URL.createObjectURL(resp.data)
    const a = document.createElement('a')
    a.href = url
    const cd = resp.headers['content-disposition'] || ''
    const m = cd.match(/filename="?([^";]+)"?/)
    a.download = m ? m[1] : 'autosave_backup.json'
    a.click()
    setTimeout(() => URL.revokeObjectURL(url), 1000)
    saveOk('备份已导出', '包含设置/频道/规则/路由/黑名单/订阅/转存记录/自动整理/媒体规则/操作账本及待刮削/跳过任务')
  } catch (e) {
    ElMessage.error(await extractBlobErr(e))
  } finally {
    exporting.value = false
  }
}

const doRestore = async () => {
  const file = restoreFile.value
  if (!file) return
  restoring.value = true
  try {
    const head = new Uint8Array(await file.slice(0, 2).arrayBuffer())
    const lowerName = (file.name || '').toLowerCase()
    const isCompressed = (
      lowerName.endsWith('.gz') || lowerName.endsWith('.json.gz') || lowerName.endsWith('.zip')
      || (head[0] === 0x1f && head[1] === 0x8b)
      || (head[0] === 0x50 && head[1] === 0x4b)
    )
    const kb = Math.max(1, Math.round(file.size / 1024))
    let summary
    let rawBuf = null
    let jsonData = null
    if (isCompressed) {
      rawBuf = await file.arrayBuffer()
      const { data: prev } = await api.post('/api/backup/preview', rawBuf, {
        timeout: 60000,
        headers: {
          'Content-Type': 'application/octet-stream',
          'X-Backup-Filename': encodeURIComponent(file.name || 'backup.json.gz'),
        },
      })
      summary = prev.summary
    } else {
      const text = await file.text()
      try { jsonData = JSON.parse(text) } catch { throw new Error('文件不是合法 JSON') }
      if (!jsonData?._meta || !jsonData.settings) throw new Error('不是本程序的备份文件（缺少备份标记）')
      summary = {
        exported_at: jsonData._meta.exported_at || '未知时间',
        settings: Object.keys(jsonData.settings || {}).length,
        channels: (jsonData.channels || []).length,
        rules: (jsonData.rules || []).length,
        routes: (jsonData.routes || []).length,
        blacklist: (jsonData.blacklist || []).length,
        subscriptions: (jsonData.subscriptions || []).length,
        transfers: (jsonData.transfers || []).length,
        auto_move_rules: (jsonData.auto_move_rules || []).length,
        media_rules: (jsonData.media_rules || []).length,
        organized_records: (jsonData.organized_records || []).length,
        media_tasks: Array.isArray(jsonData.media_tasks) ? jsonData.media_tasks.length : undefined,
      }
    }
    const ok = await confirmAction({
      title: '恢复备份？',
      message: (
        `备份导出于 ${summary.exported_at || '未知时间'}（${kb} KB），包含：` +
        `设置 ${summary.settings || 0} 项、${fmtBackupCounts(summary)}。\n\n` +
        `恢复将覆盖当前全部业务数据（本机登录密码、各类密钥凭据及 115/TG 登录态保持不变；新版备份含待刮削任务，旧版备份会清空现有队列）。恢复后系统将回到停止状态。`
      ),
      confirmText: '覆盖恢复',
      cancelText: '取消',
      type: 'warning',
      danger: true,
    })
    if (!ok) return
    const { data: resp } = isCompressed
      ? await api.post('/api/backup/restore', rawBuf, {
          timeout: 120000,
          headers: {
            'Content-Type': 'application/octet-stream',
            'X-Backup-Filename': encodeURIComponent(file.name || 'backup.json.gz'),
          },
        })
      : await api.post('/api/backup/restore', jsonData, { timeout: 120000 })
    try {
      await ElMessageBox.alert(
        `恢复完成：设置 ${resp.stats.settings} 项、${fmtBackupCounts(resp.stats)}。` +
        `页面即将刷新以加载恢复后的数据。`, '恢复成功', { confirmButtonText: '刷新页面' })
    } catch { /* 关闭弹窗仍继续刷新 */ } finally {
      emit('clear-dirty')
      location.reload()
    }
  } catch (e) {
    if (e !== 'cancel' && e !== 'close' && e?.message !== 'cancel' && e?.message !== 'close') {
      ElMessage.error(errMsg(e))
    }
  } finally {
    restoring.value = false
  }
}

defineExpose({
  loadBundleEstimate: () => bundleCardRef.value?.loadBundleEstimate(),
  refreshWebDAV: () => webdavRef.value?.loadConfig(),
})
</script>

<style scoped>
.channel-status-list {
  display: flex;
  flex-direction: column;
  gap: 10px;
  width: 100%;
  margin-top: 4px;
}

.channel-status-item {
  padding: 10px 14px;
  background: var(--subcard-bg, #fbfdff);
  border: 1px solid var(--saas-line, rgba(0, 0, 0, 0.08));
  border-radius: var(--r-sm, 10px);
  font-size: 13px;
  transition: all var(--t-fast, 0.2s) ease;
}

.channel-status-header {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-bottom: 6px;
  flex-wrap: wrap;
}

.channel-title {
  font-weight: 600;
  color: var(--saas-text-main, #1e2a44);
}

.channel-action-btn {
  margin-left: auto;
  flex-shrink: 0;
}

.channel-desc {
  font-size: 12px;
  color: var(--text-muted, #6b7a99);
  line-height: 1.6;
}

.channel-retention-row {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
  margin-top: 8px;
  padding-top: 8px;
  border-top: 1px dashed var(--saas-line, rgba(0, 0, 0, 0.08));
  font-size: 12px;
  color: var(--text-muted, #6b7a99);
}

.channel-retention-label {
  font-weight: 600;
  color: var(--saas-text-main, #1e2a44);
}
</style>
