<template>
  <div id="media-strm-card" class="section-card">
    <div class="section-title">STRM 直链与 Emby 联动</div>

    <div class="cfg-card-body">
      <div v-if="!cfg.media_strm_enabled" class="tip-box mb12">
        ℹ️ 「STRM 生成」总开关当前未开启，可先在此预先填写并核对 OpenList 参数；开启上方「STRM 生成」总开关并点击「保存设置」即可生效。
      </div>

      <el-form-item :required="!!cfg.media_strm_enabled">
          <template #label>
            <span class="label-with-tip">
              OpenList 公网地址
              <el-tooltip
                content="必须填写手机/电视播放器也能访问的 OpenList 地址（如 https://ol.example.com），不能填 127.0.0.1 或 localhost。"
                placement="top"
                effect="dark"
              >
                <el-icon class="info-tip-icon" :size="14" tabindex="0"><InfoFilled /></el-icon>
              </el-tooltip>
            </span>
          </template>
          <el-input v-model="cfg.media_strm_openlist_url" placeholder="https://ol.example.com" clearable />
          <div v-if="isLoopbackUrl" class="tip-box is-warn mt6">
            ⚠️ 检测到本机回环地址，手机/电视上的播放器 302 跳转后将无法连接，请改为公网或局域网 IP/域名。
          </div>
          <div v-else-if="isIpUrl" class="tip-box is-warn mt6">
            ⚠️ 当前填写的是 IP 直连地址，生成的 .strm 文件会直接暴露服务器 IP；建议改为域名（如 https://ol.example.com）并配合 Cloudflare 小黄云反代隐藏源站。修改地址并保存后，请到「媒体中心 → STRM 生成」点击「立即生成 / 重建 STRM」批量更新已有文件。
          </div>
          <div v-else class="tip-box mt6">
            💡 建议填写域名（如 https://ol.example.com）而不是 IP:端口：播放器会直接读取 .strm 里的地址，用域名配合 Cloudflare 小黄云反代（或 Tunnel）可隐藏服务器 IP。修改地址并保存后，请到「媒体中心 → STRM 生成」点击「立即生成 / 重建 STRM」批量更新已有文件。
          </div>
        </el-form-item>

        <el-form-item :required="!!cfg.media_strm_enabled">
          <template #label>
            <span class="label-with-tip">
              OpenList 挂载路径
              <el-tooltip
                content="直接走 OpenList 的 /d/挂载名 HTTP 302 直链播放，无需 WebDAV 登录账号密码（在 OpenList 中对该目录关闭「Web 代理」并放行无签访问即可）。"
                placement="top"
                effect="dark"
              >
                <el-icon class="info-tip-icon" :size="14" tabindex="0"><InfoFilled /></el-icon>
              </el-tooltip>
            </span>
          </template>
          <el-input v-model="cfg.media_strm_openlist_mount" placeholder="/d/115媒体库" clearable />
        </el-form-item>

        <el-form-item label="115 根路径剥离">
          <el-input v-model="cfg.media_strm_pan_root" placeholder="可选，如 /影视库（若 OpenList 挂载的就是该子目录则填写以对齐相对路径）" clearable />
          <div class="tip-block">
            若 115 刮削目标为 <code>/影视库/剧集/狂飙/S01E01.mkv</code> 且 OpenList 从 <code>/影视库</code> 开始挂载，此处填 <code>/影视库</code> 即可自动对齐。
          </div>
        </el-form-item>

        <el-form-item label=".strm 链接预览">
          <div class="tip-box" style="width: 100%; word-break: break-all">
            <div style="font-weight: 600; margin-bottom: 4px">示例生成内容（已自动 URL 编码）：</div>
            <code>{{ previewUrl || '请填写上方 OpenList 公网地址与挂载路径' }}</code>
          </div>
          <div v-if="savedSnapshot.openlistUrl && savedSnapshot.openlistMount" class="saved-echo mt6">
            <el-tag type="success" effect="plain" size="small">
              ✓ 已保存生效：{{ savedSnapshot.openlistUrl }}{{ savedSnapshot.openlistMount }}<template v-if="savedSnapshot.panRoot">（剥离 {{ savedSnapshot.panRoot }}）</template>
            </el-tag>
          </div>
        </el-form-item>

      <el-form-item label="Emby 服务地址">
        <el-input v-model="cfg.media_emby_url" placeholder="如 http://127.0.0.1:8096 或 https://emby.example.com" clearable />
        <div v-if="savedSnapshot.embyUrl" class="saved-echo mt6">
          <el-tag type="success" effect="plain" size="small">✓ 已保存生效地址：{{ savedSnapshot.embyUrl }}</el-tag>
        </div>
      </el-form-item>

      <el-form-item label="Emby API Key" :required="Boolean(String(cfg.media_emby_url || '').trim() || cfg.media_emby_auto_refresh)">
        <div v-if="cfg.media_emby_api_key_configured && !editingEmbyKey" class="secret-status-row">
          <el-tag type="success" effect="plain" size="small">✓ 已配置（不回显）</el-tag>
          <el-button text type="primary" size="small" @click="startEditEmbyKey">更换</el-button>
          <el-button text type="danger" size="small" :loading="clearingEmbyKey" @click="clearEmbyKey">清除</el-button>
        </div>
        <div v-else class="secret-edit-row">
          <el-input
            v-model="embyKeyInput"
            type="password"
            show-password
            placeholder="必填，输入 Emby 后台生成的 API Key"
            clearable
          />
          <el-button type="primary" size="small" :loading="savingEmbyKey" @click="saveEmbyKey">保存</el-button>
          <el-button v-if="cfg.media_emby_api_key_configured" size="small" @click="cancelEditEmbyKey">取消</el-button>
        </div>
      </el-form-item>

      <el-form-item label="自动刷新 Emby">
        <div class="feature-switches-grid" style="width: 100%">
          <div class="feature-switch-pill" :class="{ 'is-active': cfg.media_emby_auto_refresh && canAutoRefreshEmby }">
            <div class="feature-meta">
              <span class="feature-name">刮削 / 改绑 / STRM 完成后通知 Emby 刷新</span>
              <span class="feature-hint">
                {{ canAutoRefreshEmby ? '每次媒体刮削有新增/清理、纠偏改绑或 STRM 生成完成后，自动通知 Emby 全库刷新（建议在 Emby 中关闭 .strm 媒体信息探测以防触发 115 并发直链请求）' : '需先填写 Emby 地址并保存 Emby API Key 后才可开启' }}
              </span>
            </div>
            <el-switch
              v-model="cfg.media_emby_auto_refresh"
              :disabled="!canAutoRefreshEmby"
              @change="onAutoRefreshChange"
            />
          </div>
        </div>
      </el-form-item>

      <el-form-item label="链路自检">
        <div style="display: flex; align-items: center; gap: 10px; flex-wrap: wrap">
          <el-button type="primary" plain size="small" :loading="checking" @click="runCheck">
            🔍 一键链路自检
          </el-button>
          <el-button link type="primary" size="small" @click="switchTab?.('strm')">
            前往「STRM 生成」标签页执行 →
          </el-button>
        </div>
        <div v-if="checkResult" class="tip-box mt8" style="width: 100%">
          <div v-for="s in checkResult.steps" :key="s.key" class="strm-check-row">
            <span>{{ s.skipped ? '⏭️' : (s.ok ? '✅' : '❌') }}</span>
            <b>{{ s.title }}：</b>
            <span>{{ s.detail }}</span>
          </div>
        </div>
      </el-form-item>
    </div>
  </div>
</template>

<script setup>
import { computed, inject, ref, watch } from 'vue'
import { api, errMsg, toast } from '../../api'
import { alertWarning, confirmAction } from '../../composables/confirmDialog'

const props = defineProps({
  cfg: { type: Object, required: true },
  dirty: Boolean,
})

const { switchTab } = inject('mediaCtx', {})
const checking = ref(false)
const savingEmbyKey = ref(false)
const clearingEmbyKey = ref(false)
const editingEmbyKey = ref(false)
const embyKeyInput = ref('')
const checkResult = ref(null)
const savedSnapshot = ref({
  openlistUrl: '',
  openlistMount: '',
  panRoot: '',
  embyUrl: '',
})

function syncSavedSnapshot() {
  savedSnapshot.value = {
    openlistUrl: String(props.cfg.media_strm_openlist_url || '').trim().replace(/\/+$/, ''),
    openlistMount: String(props.cfg.media_strm_openlist_mount || '').trim(),
    panRoot: String(props.cfg.media_strm_pan_root || '').trim(),
    embyUrl: String(props.cfg.media_emby_url || '').trim().replace(/\/+$/, ''),
  }
}

watch(
  () => [
    props.dirty,
    props.cfg.media_strm_openlist_url,
    props.cfg.media_strm_openlist_mount,
    props.cfg.media_strm_pan_root,
    props.cfg.media_emby_url,
  ],
  ([isDirty]) => {
    if (!isDirty) syncSavedSnapshot()
  },
  { immediate: true },
)

const canAutoRefreshEmby = computed(() =>
  /^https?:\/\//i.test(String(props.cfg.media_emby_url || '').trim()) && !!props.cfg.media_emby_api_key_configured,
)

watch(
  () => [
    props.cfg.media_strm_openlist_url,
    props.cfg.media_strm_openlist_mount,
    props.cfg.media_strm_pan_root,
    props.cfg.media_emby_url,
  ],
  () => {
    checkResult.value = null
  },
)

watch(
  () => props.cfg.media_emby_url,
  (val) => {
    if (!String(val || '').trim() && props.cfg.media_emby_auto_refresh) {
      props.cfg.media_emby_auto_refresh = false
    }
  },
)

function startEditEmbyKey() {
  embyKeyInput.value = ''
  editingEmbyKey.value = true
}

function cancelEditEmbyKey() {
  embyKeyInput.value = ''
  editingEmbyKey.value = false
}

async function saveEmbyKey() {
  const key = embyKeyInput.value.trim()
  if (!key) {
    await alertWarning({ title: '缺少 Emby API Key', message: '请先输入 Emby 后台生成的 API Key，再点击保存。' })
    return
  }
  savingEmbyKey.value = true
  try {
    // 独立保存 API Key 时不隐式落盘未保存的 Emby 地址，避免随后点「取消更改」产生幽灵配置
    await api.post('/api/media/emby/key', {
      media_emby_api_key: key,
      media_emby_url: null,
    })
    props.cfg.media_emby_api_key_configured = true
    embyKeyInput.value = ''
    editingEmbyKey.value = false
    checkResult.value = null
    toast.success('Emby API Key 已保存并隐藏')
  } catch (e) {
    toast.error(errMsg(e))
  } finally {
    savingEmbyKey.value = false
  }
}

async function clearEmbyKey() {
  if (!await confirmAction({
    title: '清除 Emby API Key',
    message: '确定清除已保存的 Emby API Key 吗？清除后将同步关闭「自动刷新 Emby」。',
    confirmText: '确认清除',
    danger: true,
  })) return
  clearingEmbyKey.value = true
  try {
    await api.delete('/api/media/emby/key')
    props.cfg.media_emby_api_key_configured = false
    props.cfg.media_emby_auto_refresh = false
    embyKeyInput.value = ''
    editingEmbyKey.value = false
    toast.success('Emby API Key 已清除')
  } catch (e) {
    toast.error(errMsg(e))
  } finally {
    clearingEmbyKey.value = false
  }
}

async function onAutoRefreshChange(val) {
  if (val && !canAutoRefreshEmby.value) {
    props.cfg.media_emby_auto_refresh = false
    await alertWarning({
      title: '无法开启「自动刷新 Emby」',
      message: '请先填写 Emby 服务地址并保存 Emby API Key，再开启此开关。',
    })
  }
}

const isLoopbackUrl = computed(() => {
  const u = String(props.cfg.media_strm_openlist_url || '').trim().toLowerCase()
  return /^https?:\/\/(127\.0\.0\.1|localhost|0\.0\.0\.0|\[::1\])(?::|\/|$)/.test(u)
})

const isIpUrl = computed(() => {
  const raw = String(props.cfg.media_strm_openlist_url || '').trim()
  if (!/^https?:\/\//i.test(raw)) return false
  try {
    const host = new URL(raw).hostname.replace(/^\[|\]$/g, '')
    return /^\d{1,3}(\.\d{1,3}){3}$/.test(host) || host.includes(':')
  } catch {
    return false
  }
})

const previewUrl = computed(() => {
  const base = String(props.cfg.media_strm_openlist_url || '').trim().replace(/\/+$/, '')
  const mount = String(props.cfg.media_strm_openlist_mount || '').trim().replace(/^\/+|\/+$/g, '')
  if (!base || !mount) return ''
  const panRoot = String(props.cfg.media_strm_pan_root || '').trim().replace(/\/+$/, '')
  let samplePath = '/影视库/剧集/狂飙 (2023)/Season 01/狂飙 - S01E01.mkv'
  if (panRoot && samplePath.startsWith(panRoot + '/')) {
    samplePath = samplePath.slice(panRoot.length)
  }
  const encodedMount = mount.split('/').filter(Boolean).map(s => encodeURIComponent(s)).join('/')
  const encoded = samplePath.replace(/^\/+/, '').split('/').filter(Boolean).map(s => encodeURIComponent(s)).join('/')
  return `${base}/${encodedMount}/${encoded}`
})

async function runCheck() {
  checking.value = true
  try {
    const { data } = await api.post('/api/media/strm/check', {
      media_strm_openlist_url: props.cfg.media_strm_openlist_url,
      media_strm_openlist_mount: props.cfg.media_strm_openlist_mount,
      media_strm_pan_root: props.cfg.media_strm_pan_root,
      media_emby_url: props.cfg.media_emby_url,
      media_emby_api_key: embyKeyInput.value.trim(),
    })
    checkResult.value = data
    if (data.ok) toast.success('STRM 与 302 链路自检通过')
    else toast.warning('自检发现待处理项，请查看下方逐项结果')
  } catch (e) {
    toast.error(errMsg(e))
  } finally {
    checking.value = false
  }
}
</script>

<style scoped>
.label-with-tip {
  display: inline-flex;
  align-items: center;
  gap: 4px;
}
.mt6 { margin-top: 6px; }
.mt8 { margin-top: 8px; }
.saved-echo { width: 100%; }
.strm-check-row {
  line-height: 1.6;
  font-size: 12.5px;
  word-break: break-all;
}
.strm-check-row + .strm-check-row {
  margin-top: 4px;
}
.secret-status-row {
  display: flex;
  align-items: center;
  gap: 8px;
}
.secret-edit-row {
  display: flex;
  align-items: center;
  gap: 8px;
  width: 100%;
}
.secret-edit-row .el-input {
  flex: 1;
  min-width: 0;
}
</style>
