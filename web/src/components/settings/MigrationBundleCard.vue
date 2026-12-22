<template>
  <div class="section-card">
    <div class="section-title">整机迁移包（手动跨机完整迁移 ZIP）</div>
    <el-form-item label="体积预估">
      <div class="bundle-est-box">
        <div class="bundle-est-head">
          <span class="bundle-est-caption">当前数据与媒体资产</span>
          <el-button size="small" text :loading="estLoading" @click="loadBundleEstimate">刷新估算</el-button>
        </div>
        <div v-if="bundleEst" class="bundle-metrics">
          <div class="bundle-metric">
            <span class="bm-label">数据库</span>
            <b class="bm-value">{{ fmtSize(bundleEst.db_bytes) }}</b>
          </div>
          <div class="bundle-metric">
            <span class="bm-label">待刮削</span>
            <b class="bm-value">{{ bundleEst.pending_media_tasks }}/{{ bundleEst.total_media_tasks }} 条</b>
          </div>
          <div class="bundle-metric">
            <span class="bm-label">NFO</span>
            <b class="bm-value">{{ bundleEst.meta_nfo_count }} 个 · {{ fmtSize(bundleEst.meta_nfo_bytes) }}</b>
          </div>
          <div class="bundle-metric">
            <span class="bm-label">海报图</span>
            <b class="bm-value">{{ bundleEst.meta_asset_count }} 个 · {{ fmtSize(bundleEst.meta_asset_bytes) }}</b>
          </div>
          <div class="bundle-metric">
            <span class="bm-label">凭据</span>
            <b class="bm-value">{{ bundleEst.credentials_count }} 项</b>
          </div>
        </div>
        <div v-else class="tip">进入页面自动估算，可点击「刷新估算」更新</div>
        <div v-if="bundleEst?.meta_root" class="tip bundle-meta-root">
          当前本地元数据目录：<code>{{ bundleEst.meta_root }}</code>
        </div>
      </div>
    </el-form-item>
    <el-form-item label="导出迁移包">
      <div class="bundle-opts">
        <div class="range-row">
          <span class="bundle-label">备份途径：</span>
          <el-radio-group v-model="f.bundle_export_dest" class="bundle-capsule-radios" @change="emit('dirty')">
            <el-radio-button value="local">本地下载（.zip）</el-radio-button>
            <el-tooltip
              :disabled="davReady"
              content="WebDAV 尚未配置或测试未通过，请先配置 WebDAV 并测试通过"
              placement="top"
            >
              <el-radio-button value="webdav" :disabled="!davReady">WebDAV 云端</el-radio-button>
            </el-tooltip>
          </el-radio-group>
        </div>
        <div class="range-row">
          <span class="bundle-label">打包内容：</span>
          <el-radio-group v-model="f.bundle_meta_mode" class="bundle-capsule-radios" @change="emit('dirty')">
            <el-radio-button value="nfo">数据库 + .nfo（推荐）</el-radio-button>
            <el-radio-button value="all">完整（含 .nfo 与海报图）</el-radio-button>
            <el-radio-button value="none">仅数据库（不含 NFO/海报）</el-radio-button>
          </el-radio-group>
          <span v-if="bundleEst && bundleEst.meta_nfo_count === 0 && bundleEst.meta_asset_count === 0" class="tip meta-empty-tip">
            （当前本地暂无刮削资产，增量 0 B）
          </span>
        </div>
        <div class="tip bundle-core-guarantee">
          💡 核心保障：无论选择哪档打包内容，系统的转存规则、分类路由、追更订阅与查重记录均完整包含在核心数据库中。
        </div>
        <div class="bundle-switch-group">
          <label class="bundle-check">
            <el-switch v-model="f.bundle_slim_db" @change="emit('dirty')" />
            <span>瘦身数据库副本（剥离日志/TMDB 缓存并压缩，不影响当前运行库）</span>
          </label>
          <label class="bundle-check">
            <el-switch v-model="f.bundle_include_credentials" @change="emit('dirty')" />
            <span>包含凭据与登录会话（115 Cookie / TG 会话 / 加密密钥 / 登录密码 / OpenList 管理员凭据，导出需验证密码）</span>
          </label>
        </div>
        <div class="range-row" style="margin-top: 2px">
          <el-button
            v-if="f.bundle_export_dest === 'local'"
            type="primary"
            :loading="bundleExporting"
            @click="exportBundle"
          >
            导出迁移包（.zip）
          </el-button>
          <el-button
            v-else
            type="success"
            plain
            :loading="webdavExporting"
            :disabled="!davReady"
            @click="emit('export-webdav', {
              meta_mode: f.bundle_meta_mode || 'nfo',
              slim_db: f.bundle_slim_db !== undefined ? f.bundle_slim_db : true,
              include_credentials: !!f.bundle_include_credentials,
            })"
          >
            备份并上传至 WebDAV
          </el-button>
          <span v-if="bundleEst" class="tip row-hint">
            当前所选内容估算原始体积约 <b>{{ fmtSize(estBundleBytes) }}</b>
            <template v-if="f.bundle_slim_db && bundleEst.slim_db_bytes && bundleEst.slim_db_bytes < bundleEst.db_bytes">
              （已瘦身节省约 {{ fmtSize(bundleEst.db_bytes - bundleEst.slim_db_bytes) }}）
            </template>
          </span>
        </div>
        <div v-if="f.bundle_include_credentials" class="tip-box is-warn" style="width: 100%">
          安全提示：含凭据的迁移包等同于完整账号与登录权限，请勿上传至公网网盘或分享给他人。
        </div>
      </div>
    </el-form-item>
    <el-form-item label="从迁移包恢复">
      <div class="bundle-opts">
        <div class="range-row">
          <span class="bundle-label">恢复来源：</span>
          <el-radio-group v-model="f.bundle_restore_source" class="bundle-capsule-radios" @change="emit('dirty')">
            <el-radio-button value="local">本地迁移包</el-radio-button>
            <el-tooltip
              :disabled="davReady"
              content="WebDAV 尚未配置或测试未通过，请先配置 WebDAV 并测试通过"
              placement="top"
            >
              <el-radio-button value="webdav" :disabled="!davReady">WebDAV 云端</el-radio-button>
            </el-tooltip>
          </el-radio-group>
        </div>
        <template v-if="f.bundle_restore_source === 'local'">
          <div class="range-row">
            <input
              ref="bundleInput"
              type="file"
              accept=".zip,application/zip"
              style="display: none"
              @change="onBundleFile"
            />
            <el-button @click="bundleInput?.click()">选择迁移包（.zip）</el-button>
            <el-button
              type="danger"
              plain
              :loading="bundleRestoring"
              :disabled="!bundleFile"
              @click="doBundleRestore"
            >
              预览并恢复迁移包
            </el-button>
          </div>
          <div v-if="bundleFile" class="tip selected-count">
            已选：{{ bundleFile.name }}（{{ fmtSize(bundleFile.size) }}）
          </div>
        </template>
        <div v-else class="range-row">
          <el-button
            type="primary"
            plain
            :disabled="!davReady"
            @click="emit('open-webdav-restore')"
          >
            从 WebDAV 恢复整机迁移包
          </el-button>
          <span class="tip row-hint">从已配置的 WebDAV 云端备份目录中选择历史迁移包并执行预览还原</span>
        </div>
        <div class="bundle-switch-group">
          <label class="bundle-check">
            <el-switch v-model="f.bundle_restore_credentials" @change="emit('dirty')" />
            <span>覆盖恢复凭据与登录会话（开启后恢复前需输入当前登录密码，不判断包内是否含凭据；关闭则保留本机密码与登录态）</span>
          </label>
          <label class="bundle-check">
            <el-switch v-model="f.bundle_restore_meta" @change="emit('dirty')" />
            <span>还原媒体刮削资产（.nfo 与海报图片，并自动迁移路径到本机元数据目录）</span>
          </label>
        </div>
        <div v-if="bundleRestoring" class="bundle-progress-wrap">
          <div class="tip">{{ bundlePhase }}</div>
          <el-progress :percentage="bundleProgress" :stroke-width="14" />
        </div>
        <div class="tip-box" style="width: 100%">
          支持最大 <b>2 GB</b> 迁移包（导入前请先在顶栏点「停止运行」）；恢复后系统保持停止，当前页面会自动续签保持登录，恢复前签发的其他登录会话将失效，其他设备需重新登录。
        </div>
      </div>
    </el-form-item>
  </div>
</template>

<script setup>
import { computed, onMounted, ref } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { api, errMsg, fmtSize, saveOk } from '../../api'
import { alertWarning, confirmAction } from '../../composables/confirmDialog'

const props = defineProps({
  f: { type: Object, required: true },
  davReady: { type: Boolean, default: false },
  webdavExporting: { type: Boolean, default: false },
  fmtBackupCounts: { type: Function, required: true },
})

const emit = defineEmits(['dirty', 'clear-dirty', 'export-webdav', 'open-webdav-restore'])

const bundleEst = ref(null)
const estLoading = ref(false)
const bundleExporting = ref(false)
const bundleInput = ref(null)
const bundleFile = ref(null)
const bundleRestoring = ref(false)
const bundlePhase = ref('')
const bundleProgress = ref(0)
const MAX_BUNDLE_BYTES = 2 * 1024 * 1024 * 1024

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

const loadBundleEstimate = async () => {
  estLoading.value = true
  try {
    const { data } = await api.get('/api/backup/bundle/estimate')
    bundleEst.value = data
  } catch { /* ignore */ } finally {
    estLoading.value = false
  }
}

const estBundleBytes = computed(() => {
  const e = bundleEst.value
  if (!e) return 0
  const slim = props.f.bundle_slim_db !== undefined ? props.f.bundle_slim_db : true
  const baseDb = slim ? (e.slim_db_bytes || e.db_bytes || 0) : (e.db_bytes || 0)
  let total = baseDb
  if (props.f.bundle_include_credentials) total += e.credentials_bytes || 0
  const mode = props.f.bundle_meta_mode || 'nfo'
  if (mode === 'nfo') total += e.meta_nfo_bytes || 0
  else if (mode === 'all') total += (e.meta_nfo_bytes || 0) + (e.meta_asset_bytes || 0)
  return total
})

const exportBundle = async () => {
  if (bundleExporting.value) return
  let password = ''
  try {
    if (props.f.bundle_include_credentials) {
      const res = await ElMessageBox.prompt(
        '迁移包将包含 115 Cookie、TG Session、应用签名密钥、Web 登录密码哈希与 OpenList 管理员凭据。请输入当前登录密码确认导出：',
        '安全验证',
        {
          inputType: 'password',
          confirmButtonText: '验证并导出',
          cancelButtonText: '取消',
          inputPlaceholder: '请输入当前 Web 登录密码',
        },
      )
      password = String(res?.value || '')
      if (!password) {
        alertWarning({ title: '需要登录密码', message: '请输入当前登录密码后再导出含凭据迁移包' })
        return
      }
    }
    bundleExporting.value = true
    const resp = await api.post('/api/backup/bundle/export', {
      include_credentials: !!props.f.bundle_include_credentials,
      meta_mode: props.f.bundle_meta_mode || 'nfo',
      slim_db: props.f.bundle_slim_db !== undefined ? props.f.bundle_slim_db : true,
      password,
    }, { responseType: 'blob', timeout: 600000 })
    const url = URL.createObjectURL(resp.data)
    const a = document.createElement('a')
    a.href = url
    const cd = resp.headers['content-disposition'] || ''
    const m = cd.match(/filename="?([^";]+)"?/)
    a.download = m ? m[1] : 'autosave_migration.zip'
    a.click()
    setTimeout(() => URL.revokeObjectURL(url), 1000)
    saveOk(
      '整机迁移包已导出',
      props.f.bundle_include_credentials ? '已包含凭据与登录会话，请妥善加密保管' : '已打包数据库与所选元数据（不含敏感凭据）',
    )
  } catch (e) {
    if (e !== 'cancel' && e !== 'close' && e?.message !== 'cancel' && e?.message !== 'close') {
      ElMessage.error(await extractBlobErr(e))
    }
  } finally {
    bundleExporting.value = false
  }
}

const onBundleFile = (ev) => {
  const file = ev.target.files?.[0] || null
  ev.target.value = ''
  bundleFile.value = null
  if (!file) return
  if (file.size > MAX_BUNDLE_BYTES) {
    alertWarning({ title: '迁移包体积超限', message: `迁移包体积超过 2 GB 上限（当前 ${fmtSize(file.size)}），请导出「数据库 + .nfo」版本后再迁移` })
    return
  }
  if (!(file.name || '').toLowerCase().endsWith('.zip')) {
    alertWarning({ title: '文件格式无效', message: '请选择 .zip 格式的整机迁移包' })
    return
  }
  bundleFile.value = file
  bundleProgress.value = 0
  bundlePhase.value = ''
}

const doBundleRestore = async () => {
  const file = bundleFile.value
  if (!file) return
  bundleRestoring.value = true
  bundleProgress.value = 0
  bundlePhase.value = '正在上传并校验迁移包（1/2）'
  try {
    const { data: prevResp } = await api.post('/api/backup/bundle/preview', file, {
      timeout: 600000,
      headers: { 'Content-Type': 'application/octet-stream' },
      onUploadProgress: (ev) => {
        if (ev.total) bundleProgress.value = Math.min(99, Math.round((ev.loaded / ev.total) * 100))
      },
    })
    bundleProgress.value = 100
    const p = prevResp.preview || {}
    const c = p.counts || {}
    const restoreCreds = !!props.f.bundle_restore_credentials
    const restoreMeta = props.f.bundle_restore_meta !== undefined ? props.f.bundle_restore_meta : true

    const hasCredFiles = Boolean(p.include_credentials || (p.credential_files || []).length)
    const willRestoreCreds = Boolean(restoreCreds && hasCredFiles)
    const credNames = (p.credential_files || []).join('、')
    const credLine = hasCredFiles
      ? (willRestoreCreds
        ? `凭据与 Session：${credNames ? `包内包含（${credNames}）` : '包内包含凭据'}，将【覆盖本机凭据与密码】`
        : '凭据与 Session：包内包含，当前设为【保留本机凭据（跳过覆盖）】')
      : '凭据与 Session：包内未包含，将保留本机密码与登录态'
    const metaLine = p.has_meta
      ? (restoreMeta
        ? `媒体刮削资产：NFO ${p.meta_nfo_count || 0} 个、图片 ${p.meta_asset_count || 0} 个（${fmtSize(p.meta_bytes || 0)}），将【恢复并适配本机目录】`
        : `媒体刮削资产：包内含 ${p.meta_nfo_count || 0} NFO / ${p.meta_asset_count || 0} 图片，当前设为【跳过不恢复】`)
      : '媒体刮削资产：包内未包含'
    const ok = await confirmAction({
      title: '从整机迁移包恢复？',
      message: (
        `迁移包导出于 ${p.exported_at || '未知时间'}（压缩包 ${fmtSize(p.bundle_bytes || file.size)}）。\n` +
        `数据库内容：设置 ${c.settings || 0} 项、${props.fmtBackupCounts(c)}。\n` +
        `${credLine}。\n${metaLine}。\n\n` +
        `恢复将整库替换当前数据，系统回到停止状态。`
      ),
      confirmText: '覆盖恢复',
      cancelText: '取消',
      type: 'warning',
      danger: true,
    })
    if (!ok) return

    let restorePassword = ''
    if (willRestoreCreds) {
      const pwRes = await ElMessageBox.prompt(
        '恢复将覆盖本机凭据与登录密码，并轮换登录密钥。请输入当前登录密码确认：',
        '安全验证',
        {
          inputType: 'password',
          confirmButtonText: '验证并恢复',
          cancelButtonText: '取消',
          inputPlaceholder: '请输入当前 Web 登录密码',
        },
      )
      restorePassword = String(pwRes?.value || '')
      if (!restorePassword) {
        alertWarning({ title: '需要登录密码', message: '请输入当前登录密码后再恢复含凭据迁移包' })
        return
      }
    }

    bundleProgress.value = 0
    bundlePhase.value = '正在上传并写入整机数据（2/2）'
    const qs = `restore_credentials=${willRestoreCreds ? 'true' : 'false'}&restore_meta=${restoreMeta ? 'true' : 'false'}`
    const restoreHeaders = { 'Content-Type': 'application/octet-stream' }
    if (willRestoreCreds) restoreHeaders['X-Restore-Password'] = encodeURIComponent(restorePassword)
    const { data: res } = await api.post(`/api/backup/bundle/restore?${qs}`, file, {
      timeout: 600000,
      headers: restoreHeaders,
      onUploadProgress: (ev) => {
        if (ev.total) bundleProgress.value = Math.min(99, Math.round((ev.loaded / ev.total) * 100))
      },
    })
    bundleProgress.value = 100
    const rc = res.counts || {}
    try {
      await ElMessageBox.alert(
        `迁移包恢复完成：设置 ${rc.settings || 0} 项、${props.fmtBackupCounts(rc)}；` +
        `凭据${res.restored_credentials ? '已还原' : '未覆盖'}；` +
        `本地元数据写入 ${res.meta_files_restored || 0} 个文件。页面即将刷新。`,
        '迁移恢复成功',
        { confirmButtonText: '刷新页面' },
      )
    } catch { /* 关闭弹窗仍继续刷新 */ } finally {
      emit('clear-dirty')
      location.reload()
    }
  } catch (e) {
    if (e !== 'cancel' && e !== 'close' && e?.message !== 'cancel' && e?.message !== 'close') {
      ElMessage.error(errMsg(e))
    }
  } finally {
    bundleRestoring.value = false
    bundlePhase.value = ''
    bundleProgress.value = 0
  }
}

onMounted(() => {
  loadBundleEstimate()
})

defineExpose({
  loadBundleEstimate,
})
</script>
