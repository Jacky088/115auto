<template>
  <div class="section-card">
    <div class="section-title">WebDAV 云端备份存储</div>

    <div v-if="loadError" class="tip-box is-warn" style="margin-bottom: 12px; display: flex; align-items: center; justify-content: space-between; gap: 10px">
      <span>WebDAV 配置读取失败：{{ loadError }}</span>
      <el-button size="small" type="danger" plain @click="loadConfig">重试</el-button>
    </div>

    <!-- 已配置状态（隐藏敏感输入框，展示连接状态与更换按钮） -->
    <template v-if="configured && !editing">
      <el-form-item label="配置状态">
        <div class="range-row dav-status-row">
          <div class="dav-identity">
            <el-tag :type="form.last_test_ok ? 'success' : 'info'" effect="plain" size="small">
              {{ form.last_test_ok ? '✓ 已配置并连接' : '✓ 已配置' }}
            </el-tag>
            <span v-if="form.last_test_ms" class="status-meta-tip">
              · 延迟 <b>{{ form.last_test_ms }}ms</b>
            </span>
            <span v-if="form.last_test_at" class="status-meta-tip">
              （检测于 {{ fmtClock(form.last_test_at) }}）
            </span>
            <span class="tip dav-identity-text">
              <code>{{ form.url }}</code>（{{ form.username }}）
            </span>
          </div>
          <div class="row-actions">
            <el-button
              :loading="testing"
              :disabled="testCooldown > 0"
              size="small"
              @click="testSavedWebDAV"
            >
              {{ testCooldown > 0 ? `已测试 (${testCooldown}s)` : '测试连接' }}
            </el-button>
            <el-button text type="primary" size="small" @click="startEdit">更换</el-button>
            <el-button text type="danger" size="small" @click="handleClear">清除</el-button>
          </div>
        </div>
        <div class="tip dav-subline">
          远端目录：<code>{{ form.root_dir }}</code>（定时 <code>auto/</code> · 迁移 <code>manual/</code>）
        </div>
        <div v-if="form.last_backup_status" class="tip dav-last-backup">
          上次备份执行：{{ form.last_backup_status }}
          <template v-if="formattedLastBackupTime">（{{ formattedLastBackupTime }}）</template>
        </div>
      </el-form-item>
      <el-form-item label="自动清理">
        <div class="range-row dav-keep-row">
          <span class="dav-inline-text">定时备份保留最近</span>
          <el-input-number
            v-model="keepCountInput"
            :min="1"
            :max="100"
            :step="1"
            :step-strictly="true"
            :precision="0"
            size="small"
          />
          <span class="dav-inline-text">份（默认 10，仅清理 <code>auto/</code>，<code>manual/</code> 永久保留）</span>
          <el-button
            type="primary"
            plain
            size="small"
            :disabled="keepCountInput === savedKeepCount"
            :loading="savingKeep"
            @click="saveKeepCount()"
          >
            保存
          </el-button>
        </div>
      </el-form-item>
    </template>

    <!-- 未配置或更换时的编辑输入区 -->
    <template v-else>
      <el-form-item label="服务地址">
        <div class="range-row">
          <el-input
            v-model="form.url"
            class="dav-url-input"
            placeholder="例如 https://dav.jianguoyun.com/dav/ 或 http://192.168.1.100:5005"
            @input="onFieldChange"
          />
          <el-button
            type="primary"
            plain
            :loading="testing"
            :disabled="testCooldown > 0"
            @click="testWebDAV"
          >
            {{ testCooldown > 0 ? `已测试 (${testCooldown}s)` : '测试连接' }}
          </el-button>
          <span v-if="testedOk" class="tip dav-tested">
            ✅ 连接与读写权限测试通过<template v-if="testLatency">（耗时 {{ testLatency }}ms）</template>
          </span>
        </div>
        <div class="tip">支持坚果云、群晖、威联通、Alist、Nextcloud 或自建 WebDAV，可用于自动异地容灾冷备</div>
      </el-form-item>

      <el-form-item label="账户认证">
        <div class="range-row dav-cred-row">
          <el-input
            v-model="form.username"
            autocomplete="off"
            placeholder="用户名 / 账户"
            @input="onFieldChange"
          />
          <el-input
            v-model="form.password"
            type="password"
            autocomplete="new-password"
            show-password
            :placeholder="configured ? '留空则保持原有应用密码' : '应用密码 / Token'"
            @input="onFieldChange"
          />
        </div>
      </el-form-item>

      <el-form-item label="备份目录">
        <div class="range-row">
          <el-input
            v-model="form.root_dir"
            class="dav-dir-input"
            placeholder="/115AutoSave_Backup"
            @input="onFieldChange"
          />
        </div>
        <div class="tip">远端根目录，不存在时将自动创建，并按类型拆分 <code>auto/</code>（定时备份）与 <code>manual/</code>（手动迁移）子目录</div>
      </el-form-item>

      <el-form-item label="自动轮转">
        <div class="range-row">
          <span class="tip">保留最近</span>
          <el-input-number
            v-model="form.keep_count"
            :min="1"
            :max="100"
            :step="1"
            :step-strictly="true"
            :precision="0"
          />
          <span class="tip row-hint">份定时自动备份（仅清理 <code>auto/</code> 超期旧备份，<code>manual/</code> 手动整机迁移包永久保留）</span>
        </div>
      </el-form-item>

      <el-form-item>
        <div class="range-row">
          <el-button
            type="primary"
            :loading="saving"
            @click="saveWebDAV"
          >
            保存 WebDAV 配置
          </el-button>
          <el-button v-if="configured" @click="cancelEdit">取消</el-button>
          <span v-if="!testedOk" class="tip warn-text row-hint">
            ⚠️ 必须先点击「测试连接」验证通过后方可保存
          </span>
        </div>
      </el-form-item>
    </template>

    <!-- 从 WebDAV 恢复弹窗 -->
    <WebDAVRestoreDialog
      v-model="restoreVisible"
      :root-dir="form.root_dir"
      :initial-filter="restoreFilter"
      :restore-credentials="restoreCredentials"
      :restore-meta="restoreMeta"
      @clear-dirty="emit('clear-dirty')"
    />
  </div>
</template>

<script setup>
import { computed, onMounted, reactive, ref } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { api, errMsg, fmtClock, fmtSize, fmtTime, saveOk } from '../../api'
import { alertWarning, confirmAction } from '../../composables/confirmDialog'
import { useCooldown } from '../../composables/useCooldown'
import WebDAVRestoreDialog from './WebDAVRestoreDialog.vue'

defineProps({
  restoreCredentials: { type: Boolean, default: false },
  restoreMeta: { type: Boolean, default: true },
})

const emit = defineEmits(['backup-done', 'status-changed', 'keep-count-changed', 'clear-dirty'])

const form = reactive({
  url: '',
  username: '',
  password: '',
  root_dir: '/115AutoSave_Backup',
  keep_count: 10,
  password_set: false,
  last_test_ok: false,
  last_test_at: 0,
  last_test_ms: 0,
  last_backup_status: '',
  last_backup_at: 0,
})

const editing = ref(false)
const testing = ref(false)
const testedOk = ref(false)
const testLatency = ref(0)
const { cooldown: testCooldown, startCooldown: startTestCooldown } = useCooldown(5)
const saving = ref(false)
const savingKeep = ref(false)
const keepCountInput = ref(10)
const savedKeepCount = ref(10)
const exporting = ref(false)
const restoreVisible = ref(false)
const restoreFilter = ref('all')
const loadError = ref('')
let testSeq = 0
let savedCredKey = ''

const configured = computed(() => !!(form.url && form.username && (form.password || form.password_set)))
const davReady = computed(() => configured.value && (testedOk.value || form.last_test_ok) && !editing.value)

const formattedLastBackupTime = computed(() => {
  if (form.last_backup_at && Number(form.last_backup_at) > 946684800) {
    const t = fmtTime(form.last_backup_at)
    if (t && t !== '-') return t
  }
  if (form.last_backup_status) {
    const m = form.last_backup_status.match(/(\d{4})(\d{2})(\d{2})_(\d{2})(\d{2})(\d{2})/)
    if (m) {
      return `${m[1]}-${m[2]}-${m[3]} ${m[4]}:${m[5]}`
    }
  }
  return ''
})

const onFieldChange = () => {
  // 任何关键参数变动均需重新测试通过
  testedOk.value = false
}

const loadConfig = async (isInitial = false) => {
  loadError.value = ''
  try {
    const { data } = await api.get('/api/backup/webdav/config')
    if (data) {
      form.url = data.url || ''
      form.username = data.username || ''
      form.password = ''
      form.password_set = !!data.password_set
      savedCredKey = `${form.url}|${form.username}`
      form.root_dir = data.root_dir || '/115AutoSave_Backup'
      form.keep_count = data.keep_count || 10
      keepCountInput.value = form.keep_count
      savedKeepCount.value = form.keep_count
      form.last_test_ok = !!data.last_test_ok
      form.last_test_at = data.last_test_at || 0
      form.last_test_ms = data.last_test_ms || 0
      form.last_backup_status = data.last_backup_status || ''
      form.last_backup_at = data.last_backup_at || 0
      testedOk.value = !!data.last_test_ok

      // 若后端已配置且有有效密码，默认折叠隐藏；若未配置则展开编辑态
      if (data.enabled && data.password_set) {
        editing.value = false
      } else {
        editing.value = true
      }
      emit('status-changed', davReady.value, isInitial)
      emit('keep-count-changed', savedKeepCount.value)
    }
  } catch (e) {
    loadError.value = errMsg(e, '读取失败')
  }
}

const startEdit = () => {
  form.password = ''
  testedOk.value = false
  editing.value = true
}

const cancelEdit = () => {
  editing.value = false
  loadConfig()
}

const isValidHttpUrl = (val) => {
  try {
    const u = new URL(String(val || '').trim())
    return (u.protocol === 'http:' || u.protocol === 'https:') && Boolean(u.hostname)
  } catch {
    return false
  }
}

const hasBadRootDir = (val) => {
  const s = String(val || '').trim()
  if (!s) return false
  if (s.includes('\\') || s.includes('\0')) return true
  return s.split('/').some((seg) => seg === '.' || seg === '..')
}

const testWebDAV = async () => {
  if (testing.value || testCooldown.value > 0) return
  if (!form.url || !form.username) {
    alertWarning({ title: '请先完善配置', message: '请先填写 WebDAV 服务地址与用户名' })
    return
  }
  if (!isValidHttpUrl(form.url)) {
    alertWarning({ title: 'WebDAV 地址不合规', message: '请输入以 http:// 或 https:// 开头的有效 WebDAV 服务地址' })
    return
  }
  if (hasBadRootDir(form.root_dir)) {
    alertWarning({ title: '远端目录不合规', message: '远端备份目录不能包含反斜杠、. 或 .. 路径段' })
    return
  }
  const seq = ++testSeq
  const isSameSaved = `${form.url}|${form.username}` === savedCredKey && !form.password
  testing.value = true
  try {
    const { data } = await api.post('/api/backup/webdav/test', {
      url: form.url,
      username: form.username,
      password: form.password,
      root_dir: form.root_dir,
    })
    if (seq !== testSeq) return
    if (data?.ok) {
      testedOk.value = true
      if (isSameSaved) form.last_test_ok = true
      const lat = data.latency_ms || data.elapsed_ms || 0
      testLatency.value = lat
      if (isSameSaved) {
        form.last_test_ms = lat
        form.last_test_at = data.tested_at || (Date.now() / 1000)
      }
      startTestCooldown(5)
      saveOk(`WebDAV 测试成功（耗时 ${lat}ms）`, data.message || '读写删权限已全部验证通过')
    } else {
      testedOk.value = false
      if (isSameSaved) form.last_test_ok = false
      ElMessage.error(data?.message || '测试失败')
    }
  } catch (e) {
    if (seq !== testSeq) return
    testedOk.value = false
    if (isSameSaved) form.last_test_ok = false
    ElMessage.error(errMsg(e, 'WebDAV 连接测试失败'))
  } finally {
    if (seq === testSeq) testing.value = false
  }
}

const testSavedWebDAV = async () => {
  if (testing.value || testCooldown.value > 0) return
  const seq = ++testSeq
  testing.value = true
  try {
    const { data } = await api.post('/api/backup/webdav/test', {
      url: form.url,
      username: form.username,
      password: '',
      root_dir: form.root_dir,
    })
    if (seq !== testSeq) return
    if (data?.ok) {
      testedOk.value = true
      form.last_test_ok = true
      const lat = data.latency_ms || data.elapsed_ms || 0
      testLatency.value = lat
      form.last_test_ms = lat
      form.last_test_at = data.tested_at || (Date.now() / 1000)
      startTestCooldown(5)
      emit('status-changed', davReady.value, false)
      saveOk(`WebDAV 连接正常（耗时 ${lat}ms）`, data.message || '读写删权限已全部验证通过')
    } else {
      testedOk.value = false
      form.last_test_ok = false
      emit('status-changed', davReady.value, false)
      ElMessage.error(data?.message || 'WebDAV 连接测试未通过')
    }
  } catch (e) {
    if (seq !== testSeq) return
    testedOk.value = false
    form.last_test_ok = false
    emit('status-changed', davReady.value, false)
    ElMessage.error(errMsg(e, 'WebDAV 连接测试失败'))
  } finally {
    if (seq === testSeq) testing.value = false
  }
}

const saveWebDAV = async () => {
  if (!testedOk.value) {
    alertWarning({ title: '请先测试连接', message: '请先点击「测试连接」验证权限通过后方可保存（更换配置同理）' })
    return
  }
  saving.value = true
  try {
    await api.post('/api/backup/webdav/config', {
      url: form.url,
      username: form.username,
      password: form.password,
      root_dir: form.root_dir,
      keep_count: form.keep_count,
    })
    saveOk('WebDAV 配置已保存')
    editing.value = false
    await loadConfig()
  } catch (e) {
    ElMessage.error(errMsg(e, '保存 WebDAV 配置失败'))
  } finally {
    saving.value = false
  }
}

const saveKeepCount = async (targetCount = keepCountInput.value) => {
  const n = Number(targetCount)
  if (!Number.isInteger(n) || n < 1 || n > 100) {
    keepCountInput.value = savedKeepCount.value
    alertWarning({ title: '保留份数不合规', message: 'WebDAV 定时备份保留份数必须是 1 ~ 100 之间的整数' })
    return false
  }
  savingKeep.value = true
  try {
    await api.patch('/api/backup/webdav/keep_count', { keep_count: n })
    form.keep_count = n
    keepCountInput.value = n
    savedKeepCount.value = n
    emit('keep-count-changed', n)
    saveOk('WebDAV 自动清理已更新', `定时备份将保留 auto/ 目录下最近 ${n} 份，超出自动删除`)
    return true
  } catch (e) {
    ElMessage.error(errMsg(e, '更新 WebDAV 保留份数失败'))
    return false
  } finally {
    savingKeep.value = false
  }
}

const handleClear = async () => {
  const confirmed = await confirmAction({
    title: '清除 WebDAV 配置？',
    message: '确定要清除当前 WebDAV 云端备份配置与凭据吗？清除后将停止自动云端备份。',
    confirmText: '清除配置',
    danger: true,
  })
  if (!confirmed) return
  try {
    await api.delete('/api/backup/webdav/config')
    saveOk('WebDAV 配置已清除')
    form.url = ''
    form.username = ''
    form.password = ''
    form.root_dir = '/115autosave'
    form.keep_count = 10
    keepCountInput.value = 10
    savedKeepCount.value = 10
    form.password_set = false
    form.last_test_ok = false
    form.last_test_at = 0
    form.last_test_ms = 0
    form.last_backup_at = 0
    form.last_backup_status = ''
    testedOk.value = false
    editing.value = true
    emit('keep-count-changed', 10)
    emit('status-changed', false)
  } catch (e) {
    ElMessage.error(errMsg(e, '清除配置失败'))
  }
}

const exportToWebDAV = async (bundleOpt) => {
  if (exporting.value) return
  if (!davReady.value) {
    alertWarning({ title: 'WebDAV 未就绪', message: '请先在下方配置 WebDAV 并测试连接成功后再执行备份' })
    return
  }
  let password = ''
  try {
    if (bundleOpt?.include_credentials) {
      const res = await ElMessageBox.prompt(
        '迁移包将包含 115 Cookie、TG Session、加密密钥与 Web 登录密码哈希。请输入当前登录密码确认上传：',
        '安全验证',
        {
          inputType: 'password',
          confirmButtonText: '验证并上传',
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
    exporting.value = true
    const { data } = await api.post('/api/backup/webdav/export_now', {
      meta_mode: bundleOpt?.meta_mode || 'nfo',
      slim_db: bundleOpt?.slim_db ?? true,
      include_credentials: !!bundleOpt?.include_credentials,
      password,
    }, { timeout: 600000 })
    const pruneMsg = data.pruned > 0 ? `，已自动清理 ${data.pruned} 份旧备份` : ''
    saveOk('WebDAV 上传完成', `${data.filename}（${fmtSize(data.bytes)}）上传成功${pruneMsg}`)
    emit('backup-done')
    await loadConfig()
  } catch (e) {
    if (e !== 'cancel' && e !== 'close' && e?.message !== 'cancel' && e?.message !== 'close') {
      ElMessage.error(errMsg(e, '上传至 WebDAV 失败'))
    }
  } finally {
    exporting.value = false
  }
}

const openRestoreDialog = (filter = 'all') => {
  restoreFilter.value = filter || 'all'
  restoreVisible.value = true
}

onMounted(() => {
  loadConfig(true)
})

defineExpose({
  davReady,
  isExporting: exporting,
  exportToWebDAV,
  openRestoreDialog,
  loadConfig,
  saveKeepCount,
})
</script>
