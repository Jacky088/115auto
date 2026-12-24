<template>
  <div class="section-card">
    <div class="section-title">外挂字幕同步与 Emby 联动</div>

    <div class="cfg-card-body">
      <el-form-item label="外挂字幕本地同步">
        <div class="feature-switches-grid" style="width: 100%">
          <div class="feature-switch-pill" :class="{ 'is-active': cfg.media_strm_sync_subtitles }">
            <div class="feature-meta">
              <span class="feature-name">同步云端外挂字幕到 .strm 同级目录</span>
              <span class="feature-hint">自动下载 .srt / .ass / .ssa / .vtt / .sup（单文件 ≤ 30MB，原子落盘；海外隔离模式下严格走内网 OpenList）</span>
            </div>
            <el-switch v-model="cfg.media_strm_sync_subtitles" />
          </div>
        </div>
      </el-form-item>

      <el-form-item label="Emby 服务地址">
        <el-input v-model="cfg.media_emby_url" placeholder="如 http://127.0.0.1:8096 或 https://emby.example.com" clearable />
        <div v-if="savedEmbyUrl" class="saved-echo mt6">
          <el-tag type="success" effect="plain" size="small">✓ 已保存生效地址：{{ savedEmbyUrl }}</el-tag>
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

      <el-form-item label="局部刷新路径映射">
        <div class="prefix-grid">
          <el-input v-model="cfg.media_strm_emby_local_prefix" placeholder="本程序元数据目录前缀，如 /data/media_meta" clearable />
          <el-input v-model="cfg.media_strm_emby_container_prefix" placeholder="Emby 容器内路径前缀，如 /strm" clearable />
        </div>
        <div class="tip-block mt6">
          配置后单批变更 ≤ 20 个目录时优先调用 Emby 目录级局部刷新接口；留空或大批量变更时自动回退全库刷新。
        </div>
      </el-form-item>

      <el-form-item label="自动刷新 Emby">
        <div class="feature-switches-grid" style="width: 100%">
          <div class="feature-switch-pill" :class="{ 'is-active': cfg.media_emby_auto_refresh && canAutoRefreshEmby }">
            <div class="feature-meta">
              <span class="feature-name">刮削 / 改绑 / STRM 完成后通知 Emby 刷新</span>
              <span class="feature-hint">
                {{ canAutoRefreshEmby ? '建议在 Emby 媒体库设置中关闭 .strm 媒体信息探测以防触发 115 并发直链请求' : '需先填写 Emby 地址并保存 Emby API Key 后才可开启' }}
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
    </div>
  </div>
</template>

<script setup>
import { computed, ref, watch } from 'vue'
import { api, errMsg, toast } from '../../api'
import { alertWarning, confirmAction } from '../../composables/confirmDialog'

const props = defineProps({
  cfg: { type: Object, required: true },
  dirty: Boolean,
})

const savingEmbyKey = ref(false)
const clearingEmbyKey = ref(false)
const editingEmbyKey = ref(false)
const embyKeyInput = ref('')
const savedEmbyUrl = ref('')

watch(
  () => [props.dirty, props.cfg.media_emby_url],
  ([isDirty]) => {
    if (!isDirty) savedEmbyUrl.value = String(props.cfg.media_emby_url || '').trim().replace(/\/+$/, '')
  },
  { immediate: true },
)

const canAutoRefreshEmby = computed(() =>
  /^https?:\/\//i.test(String(props.cfg.media_emby_url || '').trim()) && !!props.cfg.media_emby_api_key_configured,
)

watch(() => props.cfg.media_emby_url, (val) => {
  if (!String(val || '').trim() && props.cfg.media_emby_auto_refresh) {
    props.cfg.media_emby_auto_refresh = false
  }
})

function startEditEmbyKey() { embyKeyInput.value = ''; editingEmbyKey.value = true }
function cancelEditEmbyKey() { embyKeyInput.value = ''; editingEmbyKey.value = false }

async function saveEmbyKey() {
  const key = embyKeyInput.value.trim()
  if (!key) {
    await alertWarning({ title: '缺少 Emby API Key', message: '请先输入 Emby 后台生成的 API Key，再点击保存。' })
    return
  }
  savingEmbyKey.value = true
  try {
    await api.post('/api/media/emby/key', { media_emby_api_key: key, media_emby_url: null })
    props.cfg.media_emby_api_key_configured = true
    embyKeyInput.value = ''
    editingEmbyKey.value = false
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
</script>

<style scoped>
.mt6 { margin-top: 6px; }
.saved-echo { width: 100%; }
.secret-status-row { display: flex; align-items: center; gap: 8px; }
.secret-edit-row { display: flex; align-items: center; gap: 8px; width: 100%; }
.secret-edit-row .el-input { flex: 1; min-width: 0; }
.prefix-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(220px, 1fr)); gap: 8px; width: 100%; }
</style>
