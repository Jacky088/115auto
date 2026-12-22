<template>
  <div class="section-card">
    <div class="openlist-card-head">
      <div class="openlist-head-left">
        <span class="section-title" style="margin-bottom: 0">OpenList 服务（只读与播放直链）</span>
        <el-tag :type="statusBadge.type" size="small" effect="plain">{{ statusBadge.text }}</el-tag>
        <span v-if="status.latency_ms" class="openlist-meta-time">延迟 {{ status.latency_ms }}ms</span>
      </div>
      <div class="openlist-head-right">
        <span class="openlist-meta-time">最近检测：{{ checkedAtText }}</span>
        <el-button size="small" :loading="probing" :disabled="!cfg.media_openlist_enabled" @click="runProbe(false)">
          立即检测
        </el-button>
      </div>
    </div>

    <div class="tip-box" style="margin-bottom: 12px">
      本页 OpenList 配置为独立保存：开关切换后立即生效；访问地址、请求超时与巡检周期修改后需点击「保存连接参数」，管理员凭据需点击「保存并验证」。
    </div>

    <div v-if="loadError" class="tip-box is-warn" style="margin-bottom: 12px; display: flex; align-items: center; justify-content: space-between; gap: 10px">
      <span>OpenList 服务信息读取失败：{{ loadError }}</span>
      <el-button size="small" type="danger" plain @click="loadAll">重试</el-button>
    </div>

    <div class="feature-switches-grid" style="margin-bottom: 14px">
      <div class="feature-switch-pill" :class="{ 'is-active': cfg.media_openlist_enabled }">
        <div class="feature-meta">
          <div class="feature-name">启用 OpenList 服务联动</div>
          <div class="feature-hint">用于媒体直链检测与各工作区挂载映射，关闭时不发起任何连接</div>
        </div>
        <el-switch
          v-model="cfg.media_openlist_enabled"
          :loading="savingCfg"
          :disabled="savingCfg"
          @change="(v) => saveSwitch('media_openlist_enabled', v)"
        />
      </div>

      <div class="feature-switch-pill" :class="{ 'is-active': cfg.media_openlist_verify_tls }">
        <div class="feature-meta">
          <div class="feature-name">校验服务端证书</div>
          <div class="feature-hint">内网使用自签证书时可关闭此项</div>
        </div>
        <el-switch
          v-model="cfg.media_openlist_verify_tls"
          :loading="savingCfg"
          :disabled="savingCfg"
          @change="(v) => saveSwitch('media_openlist_verify_tls', v)"
        />
      </div>

      <div class="feature-switch-pill" :class="{ 'is-active': cfg.media_openlist_notify }">
        <div class="feature-meta">
          <div class="feature-name">异常状态提醒</div>
          <div class="feature-hint">仅在服务可用状态发生变化时发送 Telegram 通知</div>
        </div>
        <el-switch
          v-model="cfg.media_openlist_notify"
          :loading="savingCfg"
          :disabled="savingCfg"
          @change="(v) => saveSwitch('media_openlist_notify', v)"
        />
      </div>
    </div>

    <el-form-item>
      <template #label>
        <span>内部访问地址<el-tooltip placement="top" effect="dark" content="容器同网段部署时填 http://openlist:5244；独立部署可填局域网地址"><el-icon class="info-tip-icon" :size="14" tabindex="0"><InfoFilled /></el-icon></el-tooltip>：</span>
      </template>
      <div class="openlist-mount-row">
        <el-input v-model="cfg.media_openlist_internal_url" placeholder="http://openlist:5244" style="max-width: 360px" />
        <el-button type="primary" plain size="small" :loading="savingCfg" @click="saveConfig">保存连接参数</el-button>
      </div>
    </el-form-item>

    <el-form-item label="请求超时与巡检：">
      <div class="openlist-mount-row">
        <el-input-number v-model="cfg.media_openlist_timeout_seconds" :min="3" :max="30" :step="1" :step-strictly="true" :precision="0" size="small" />
        <span class="openlist-unit">秒超时</span>
        <el-input-number v-model="cfg.media_openlist_health_interval" :min="60" :max="3600" :step="30" :step-strictly="true" :precision="0" size="small" style="margin-left: 12px" />
        <span class="openlist-unit">秒巡检周期</span>
      </div>
    </el-form-item>

    <el-form-item label="管理员凭据：">
      <div v-if="cred.configured && !editingCred" class="openlist-cred-row">
        <div>
          <el-tag type="success" size="small" effect="plain">✓ 已配置（不回显）</el-tag>
          <span class="openlist-unit">账号：{{ cred.username }}</span>
        </div>
        <div class="openlist-cred-actions">
          <el-button text type="primary" size="small" :disabled="clearingCred" @click="editingCred = true">更换</el-button>
          <el-button text type="danger" size="small" :loading="clearingCred" :disabled="clearingCred" @click="clearCred">清除</el-button>
        </div>
      </div>

      <div v-else style="width: 100%; max-width: 420px">
        <el-input v-model="credForm.username" autocomplete="off" placeholder="管理员账号（默认 admin）" style="margin-bottom: 8px" />
        <el-input v-model="credForm.password" type="password" autocomplete="new-password" show-password placeholder="管理员密码" style="margin-bottom: 8px" />
        <el-input v-if="need2fa" v-model="credForm.otp_code" autocomplete="one-time-code" placeholder="请输入 6 位两步验证码" maxlength="6" style="margin-bottom: 8px" />
        <div class="openlist-cred-actions">
          <el-button type="primary" size="small" :loading="savingCred" @click="saveCred">保存并验证</el-button>
          <el-button v-if="cred.configured" size="small" @click="cancelEditCred">取消</el-button>
        </div>
      </div>
    </el-form-item>

    <div v-if="status.detail && cfg.media_openlist_enabled" class="tip-box" :class="statusHealthy ? 'is-success' : 'is-warn'" style="margin-bottom: 8px">
      状态说明：{{ status.detail }}（存储：共 {{ status.storages?.total || 0 }} 个，正常 {{ status.storages?.work || 0 }} 个）
    </div>

    <div v-if="cfg.media_openlist_enabled && mappingIssues.length" class="tip-box is-warn" style="margin-bottom: 8px">
      <div style="font-weight: 600; margin-bottom: 4px">工作区挂载映射异常明细：</div>
      <ul class="openlist-issue-list">
        <li v-for="item in mappingIssues" :key="item.account_id || item.account_name">
          <strong>{{ item.account_name || `工作区 #${item.account_id}` }}</strong>
          <template v-if="item.fs_mount">（{{ item.fs_mount }}）</template>
          ：{{ item.detail || item.mapping }}
        </li>
      </ul>
    </div>

    <div class="tip-box is-warn">
      OpenList 面板与播放直链共用 5244 端口。若直接暴露到公网，请务必设置强密码；有条件请置于反向代理并启用 HTTPS。若迁移后仅恢复了凭据而未恢复 OpenList 数据目录，容器会重新生成随机密码，请从容器日志获取新密码后点「更换」重填。
    </div>
  </div>
</template>

<script setup>
import { computed, onMounted, reactive, ref } from 'vue'
import { InfoFilled } from '@element-plus/icons-vue'
import { api, errMsg, fmtTime, toast } from '../../api'
import { alertWarning, confirmAction } from '../../composables/confirmDialog'
import '../media/openlist.css'

const cfg = reactive({
  media_openlist_enabled: false,
  media_openlist_internal_url: 'http://openlist:5244',
  media_openlist_username: 'admin',
  media_openlist_timeout_seconds: 8,
  media_openlist_verify_tls: true,
  media_openlist_health_interval: 300,
  media_openlist_notify: false,
})
const status = ref({
  enabled: false,
  checked_at: 0,
  latency_ms: 0,
  reachable: false,
  auth: 'unknown',
  storages: { total: 0, work: 0, broken: 0 },
  detail: '',
})
const cred = reactive({ configured: false, username: 'admin', need_2fa: false })
const credForm = reactive({ username: 'admin', password: '', otp_code: '' })
const editingCred = ref(false)
const need2fa = ref(false)
const savingCfg = ref(false)
const savingCred = ref(false)
const clearingCred = ref(false)
const probing = ref(false)
const loadError = ref('')

const checkedAtText = computed(() => (status.value.checked_at ? fmtTime(status.value.checked_at) : '尚未检测'))

// 工作区映射异常（未映射不算异常）：存在时即使服务本身可用也要提示降级并列出受影响工作区
const mappingIssues = computed(() => (status.value.accounts || [])
  .filter((a) => !['ok', 'unmapped'].includes(String(a?.mapping || ''))))
const mappingIssueCount = computed(() => mappingIssues.value.length)
const statusHealthy = computed(() => Boolean(
  status.value.reachable
  && status.value.auth === 'ok'
  && mappingIssueCount.value === 0
  && (status.value.storages?.broken || 0) === 0,
))

const statusBadge = computed(() => {
  if (!cfg.media_openlist_enabled) return { type: 'info', text: '未启用' }
  if (!status.value.checked_at) return { type: 'info', text: '尚未检测' }
  if (!status.value.reachable) return { type: 'danger', text: '不可达' }
  if (status.value.auth === 'need_2fa') return { type: 'warning', text: '需要两步验证' }
  if (status.value.auth === 'failed') return { type: 'danger', text: '认证失败' }
  if (mappingIssueCount.value > 0) return { type: 'warning', text: `${mappingIssueCount.value} 个工作区映射异常` }
  if ((status.value.storages?.broken || 0) > 0) return { type: 'warning', text: '降级' }
  return { type: 'success', text: '正常' }
})

async function loadAll(preserveCredForm = false) {
  loadError.value = ''
  try {
    const [c, s, cr] = await Promise.all([api.openlistConfig(), api.openlistStatus(), api.openlistGetCred()])
    Object.assign(cfg, c || {})
    status.value = s || status.value
    Object.assign(cred, cr || {})
    if (!preserveCredForm) {
      credForm.username = cred.username || cfg.media_openlist_username || 'admin'
    }
    need2fa.value = !!cred.need_2fa
  } catch (e) {
    loadError.value = errMsg(e, '加载失败')
  }
}

async function saveSwitch(key, val) {
  if (savingCfg.value) return
  savingCfg.value = true
  try {
    const res = await api.openlistSaveConfig({ [key]: val })
    Object.assign(cfg, res?.config || {})
    toast.success('已保存 OpenList 开关设置')
  } catch (e) {
    cfg[key] = !val
    toast.error(errMsg(e))
  } finally {
    savingCfg.value = false
  }
}

async function saveConfig() {
  if (savingCfg.value) return
  savingCfg.value = true
  try {
    const res = await api.openlistSaveConfig({ ...cfg })
    Object.assign(cfg, res?.config || {})
    toast.success('已保存 OpenList 服务配置')
  } catch (e) {
    toast.error(errMsg(e))
    await loadAll(true)
  } finally {
    savingCfg.value = false
  }
}

async function runProbe(silent429 = false) {
  probing.value = true
  try {
    status.value = await api.openlistProbe()
    toast.success('已完成服务探测')
  } catch (e) {
    if (silent429 && e?.response?.status === 429) return
    toast.error(errMsg(e))
  } finally {
    probing.value = false
  }
}

async function saveCred() {
  if (!credForm.password.trim()) {
    alertWarning({ title: '缺少管理员密码', message: '请先输入 OpenList 管理员密码后再保存验证。' })
    return
  }
  savingCred.value = true
  try {
    const res = await api.openlistSaveCred({
      username: credForm.username.trim() || 'admin',
      password: credForm.password,
      otp_code: credForm.otp_code.trim(),
      internal_url: cfg.media_openlist_internal_url,
    })
    cred.configured = !!res?.configured
    cred.username = res?.username || credForm.username
    credForm.password = ''
    credForm.otp_code = ''
    editingCred.value = false
    need2fa.value = false
    toast.success('OpenList 凭据验证并保存成功')
    await runProbe(true)
  } catch (e) {
    const msg = errMsg(e)
    if (msg.includes('两步验证')) need2fa.value = true
    alertWarning({ title: '凭据验证未通过', message: msg })
  } finally {
    savingCred.value = false
  }
}

function cancelEditCred() {
  credForm.username = cred.username || cfg.media_openlist_username || 'admin'
  credForm.password = ''
  credForm.otp_code = ''
  editingCred.value = false
}

async function clearCred() {
  if (clearingCred.value) return
  const ok = await confirmAction({
    title: '清除 OpenList 管理员凭据',
    message: '清除后将无法读取 OpenList 存储与探测状态，确认继续？',
    confirmText: '确认清除',
    danger: true,
  })
  if (!ok) return
  clearingCred.value = true
  try {
    await api.openlistClearCred()
    cred.configured = false
    cred.need_2fa = false
    need2fa.value = false
    editingCred.value = false
    status.value = {
      enabled: cfg.media_openlist_enabled,
      checked_at: 0,
      latency_ms: 0,
      reachable: false,
      auth: 'unknown',
      storages: { total: 0, work: 0, broken: 0 },
      detail: '',
    }
    toast.success('已清除 OpenList 凭据')
  } catch (e) {
    toast.error(errMsg(e))
  } finally {
    clearingCred.value = false
  }
}

onMounted(loadAll)
</script>
