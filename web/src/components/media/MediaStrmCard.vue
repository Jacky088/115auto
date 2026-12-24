<template>
  <div id="media-strm-card" class="section-card">
    <div class="section-title">STRM 直链与内置 302 播放网关</div>

    <div class="cfg-card-body">
      <div v-if="!cfg.media_strm_enabled" class="tip-box mb12">
        ℹ️ 「STRM 生成」总开关当前未开启，可先在此预先配置；开启上方「STRM 生成」总开关并点击「保存设置」即可生效。
      </div>

      <!-- 待重建 STRM 常驻告警（切换模式 / 改地址 / 轮换密钥） -->
      <div v-if="cfg.strm_rebuild_needed" class="tip-box is-warn mb12 rebuild-warn-bar">
        <span>⚠️ <strong>待重建 .strm：</strong>{{ cfg.strm_rebuild_needed.label || '播放模式或地址已变更' }}。历史 .strm 不会自动改写，可能新旧混存。</span>
        <el-button type="warning" plain size="small" @click="goStrmTab">前往重建 →</el-button>
      </div>

      <!-- 部署地域总闸横幅 -->
      <div v-if="cfg.media_strm_deploy_region === 'overseas'" class="tip-box is-success mb12">
        🛡 <strong>海外 VPS 隔离模式已开启（全局硬锁）：</strong>主 Cookie 仅用于低频浏览、整理与 TG 分享转存；302 播放与字幕下载强制走内网 OpenList，故障时严格返回 503，<strong>绝不静默回退 Cookie</strong>。
      </div>
      <div v-else-if="cfg.pan115_login_risk_flag" class="tip-box is-warn mb12">
        ⚠️ 检测到本机曾命中 115 登录风控（{{ cfg.pan115_login_risk_flag.reason || '机房 IP 异常' }}），强烈建议切换为「海外 VPS 隔离模式」以保护主 Cookie。
      </div>
      <div v-else class="tip-box mb12">
        💡 当前为「国内直取模式」：国内 NAS / VPS 可直接走 <code>p115 Cookie</code> 302 直取，无需部署 OpenList。
      </div>

      <el-form-item>
        <template #label>
          <span class="label-with-tip">
            部署网络环境（全局总闸）
            <el-tooltip
              content="同一台服务器所有工作区共用同一出口 IP。海外 VPS 必须选「海外隔离模式」以杜绝主 Cookie 被风控踢掉。"
              placement="top"
              effect="dark"
            >
              <el-icon class="info-tip-icon" :size="14" tabindex="0"><InfoFilled /></el-icon>
            </el-tooltip>
          </span>
        </template>
        <el-radio-group v-model="cfg.media_strm_deploy_region" size="small" @change="onRegionChange">
          <el-radio-button value="domestic">国内 NAS / VPS</el-radio-button>
          <el-radio-button value="overseas">海外 VPS（隔离保护）</el-radio-button>
        </el-radio-group>
      </el-form-item>

      <el-form-item label="STRM 播放模式">
        <el-radio-group v-model="cfg.media_strm_mode" size="small">
          <el-radio-button value="gateway">内置 302 网关（推荐）</el-radio-button>
          <el-radio-button value="openlist">OpenList /d/ 兼容模式</el-radio-button>
        </el-radio-group>
        <div class="tip-block mt6">
          <template v-if="isGateway">
            基于 <code>pick_code</code> 生成带独立 HMAC 签名的地址，不暴露 OpenList 公网地址，支持客户端访问控制。
          </template>
          <template v-else>
            兼容老版本 OpenList <code>/d/</code> 静态直链模式，要求 OpenList 关闭下载代理并放行 <code>/d/</code> 无签访问。
          </template>
        </div>
      </el-form-item>

      <!-- 内置 302 网关模式 -->
      <template v-if="isGateway">
        <el-form-item :required="!!cfg.media_strm_enabled">
          <template #label>
            <span class="label-with-tip">
              网关外部访问地址
              <el-tooltip
                content="播放器与 Emby 实际请求的 115AutoSave 地址（如 https://autosave.example.com 或局域网 http://192.168.1.10:8115）。经 Cloudflare/反代时请对 /api/strm/play/* 绕过缓存。"
                placement="top"
                effect="dark"
              >
                <el-icon class="info-tip-icon" :size="14" tabindex="0"><InfoFilled /></el-icon>
              </el-tooltip>
            </span>
          </template>
          <el-input v-model="cfg.media_strm_gateway_url" placeholder="https://autosave.example.com" clearable />
          <div v-if="isGwLoopback && !cfg.media_strm_gateway_allow_loopback" class="tip-box is-warn mt6">
            ⚠️ 检测到本机回环地址，手机/电视播放器 302 跳转后将无法连接；若仅同机 Docker 内网 Emby 使用，请开启下方显式允许开关。
          </div>
          <div v-if="savedSnapshot.gatewayUrl" class="saved-echo mt6">
            <el-tag type="success" effect="plain" size="small">✓ 已保存网关地址：{{ savedSnapshot.gatewayUrl }}</el-tag>
          </div>
        </el-form-item>

        <el-form-item label="回环地址放行">
          <div class="feature-switches-grid" style="width: 100%">
            <div class="feature-switch-pill" :class="{ 'is-active': cfg.media_strm_gateway_allow_loopback }">
              <div class="feature-meta">
                <span class="feature-name">允许本机回环网关地址（127.0.0.1 / localhost）</span>
                <span class="feature-hint">仅限同机 Docker 内网 Emby 直接拉取 .strm 时开启；外部手机/电视播放器将无法访问</span>
              </div>
              <el-switch v-model="cfg.media_strm_gateway_allow_loopback" />
            </div>
          </div>
        </el-form-item>

        <el-form-item label="302 取链通道">
          <el-select v-model="cfg.media_strm_link_channel" style="width: 100%; max-width: 360px">
            <el-option
              value="p115_cookie"
              label="p115 Cookie 直取（国内推荐，免装 OpenList）"
              :disabled="cfg.media_strm_deploy_region === 'overseas'"
            />
            <el-option
              value="openlist"
              label="OpenList 内网代取（海外隔离必选 / 不暴露 /d/）"
            />
            <el-option
              value="p115_open"
              label="115 OpenAPI 原生端（二期可选，暂未开放）"
              disabled
            />
          </el-select>
          <div v-if="cfg.media_strm_link_channel === 'openlist'" class="tip-box is-warn mt6">
            ℹ️ OpenList 内网代取通道仍依赖本地索引记录的网盘路径（在 115 App 外部手动改名后需重建索引）；且部分带 <code>f=1</code> 的直链若播放器 UA 与 OpenList 请求 UA 不一致可能返回 403，请真机实测确认。
          </div>
        </el-form-item>

        <el-form-item label="直链缓存有效期">
          <el-input-number v-model="cfg.media_strm_cache_ttl_min" :min="10" :max="45" :precision="0" :value-on-clear="30" />
          <span class="tip-inline">分钟（默认 30，短于 115 直链实际有效期；并发拖动进度条将自动合并为 1 次上游取链）</span>
        </el-form-item>

        <el-form-item label="播放签名密钥">
          <div class="secret-status-row">
            <el-tag :type="cfg.media_strm_play_secret_configured ? 'success' : 'info'" effect="plain" size="small">
              {{ cfg.media_strm_play_secret_configured ? '✓ 已生成独立密钥（不回显）' : '首次生成 .strm 时自动创建' }}
            </el-tag>
            <el-button type="danger" plain size="small" :loading="rotatingSecret" @click="rotateSecret">
              轮换播放密钥
            </el-button>
          </div>
          <div class="tip-block mt6">
            与后台登录会话完全隔离。轮换后历史已泄露的 .strm 链接将立即失效，需重新生成/重建 .strm 文件。
          </div>
        </el-form-item>
      </template>

      <!-- OpenList /d/ 兼容模式 -->
      <template v-else>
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
        </el-form-item>

        <el-form-item :required="!!cfg.media_strm_enabled" label="OpenList 挂载路径">
          <el-input v-model="cfg.media_strm_openlist_mount" placeholder="/d/115媒体库" clearable />
        </el-form-item>
      </template>

      <el-form-item label="115 根路径剥离">
        <el-input v-model="cfg.media_strm_pan_root" placeholder="可选，如 /影视库（OpenList 挂载子目录时用于对齐路径）" clearable />
      </el-form-item>

      <el-form-item label=".strm 链接预览">
        <div class="tip-box" style="width: 100%; word-break: break-all">
          <div style="font-weight: 600; margin-bottom: 4px">示例生成内容：</div>
          <code>{{ previewUrl || '请填写上方地址参数' }}</code>
        </div>
      </el-form-item>

      <el-form-item v-if="gatewayStats" label="网关运行期计数">
        <div class="stats-pill-row">
          <el-tag size="small" effect="plain">OpenList 取链：{{ gatewayStats.openlist_fetch || 0 }}</el-tag>
          <el-tag size="small" :type="cfg.media_strm_deploy_region === 'overseas' && gatewayStats.cookie_fetch ? 'danger' : 'info'" effect="plain">
            Cookie 302 取链：{{ gatewayStats.cookie_fetch || 0 }}
          </el-tag>
          <el-tag size="small" type="success" effect="plain">缓存复用：{{ gatewayStats.cache_hit || 0 }}</el-tag>
          <el-tag size="small" type="warning" effect="plain">规则拦截：{{ gatewayStats.acl_blocked || 0 }}</el-tag>
        </div>
      </el-form-item>

      <el-form-item label="链路自检">
        <div style="display: flex; align-items: center; gap: 10px; flex-wrap: wrap">
          <el-button type="primary" plain size="small" :loading="checking" @click="runCheck">
            🔍 一键链路自检
          </el-button>
          <el-button plain size="small" :loading="loadingStats" @click="loadStats">刷新计数</el-button>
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
import { computed, inject, onMounted, ref, watch } from 'vue'
import { InfoFilled } from '@element-plus/icons-vue'
import { api, errMsg, toast } from '../../api'
import { confirmAction } from '../../composables/confirmDialog'

const props = defineProps({
  cfg: { type: Object, required: true },
  dirty: Boolean,
})

const { switchTab, loadStatus } = inject('mediaCtx', {})
const goStrmTab = () => switchTab?.('strm')
const checking = ref(false)
const rotatingSecret = ref(false)
const loadingStats = ref(false)
const checkResult = ref(null)
const gatewayStats = ref(null)
const savedSnapshot = ref({ gatewayUrl: '' })

const isGateway = computed(() => (props.cfg.media_strm_mode || 'gateway') === 'gateway')
const isLoopbackUrl = computed(() => /^https?:\/\/(127\.0\.0\.1|localhost|0\.0\.0\.0|\[::1\])(?::|\/|$)/i.test(String(props.cfg.media_strm_openlist_url || '').trim()))
const isGwLoopback = computed(() => /^https?:\/\/(127\.0\.0\.1|localhost|0\.0\.0\.0|\[::1\])(?::|\/|$)/i.test(String(props.cfg.media_strm_gateway_url || '').trim()))

function syncSavedSnapshot() {
  savedSnapshot.value = {
    gatewayUrl: String(props.cfg.media_strm_gateway_url || '').trim().replace(/\/+$/, ''),
  }
}

watch(() => [props.dirty, props.cfg.media_strm_gateway_url], ([d]) => { if (!d) syncSavedSnapshot() }, { immediate: true })
watch(() => [props.cfg.media_strm_mode, props.cfg.media_strm_gateway_url, props.cfg.media_strm_openlist_url, props.cfg.media_strm_openlist_mount, props.cfg.media_strm_link_channel], () => { checkResult.value = null })

async function onRegionChange(nextRegion) {
  if (nextRegion === 'overseas') {
    if (props.cfg.media_strm_link_channel === 'p115_cookie') {
      props.cfg.media_strm_link_channel = 'openlist'
    }
    return
  }
  const ok = await confirmAction({
    title: '确定切换为「国内直取模式」？',
    message: '海外机房 IP 若启用 Cookie 302 极易触发 115 风控，导致主 Cookie 掉线并中断 TG 分享转存。请确认当前服务器出口位于国内网络环境。',
    confirmText: '确认切换',
    cancelText: '保持海外隔离',
    danger: true,
    type: 'warning',
  })
  if (!ok) {
    props.cfg.media_strm_deploy_region = 'overseas'
  }
}

const previewUrl = computed(() => {
  if (isGateway.value) {
    const base = String(props.cfg.media_strm_gateway_url || '').trim().replace(/\/+$/, '')
    if (!base) return ''
    const aid = Number(props.cfg.account_id || 1)
    return `${base}/api/strm/play/${aid}/abcdef123456/狂飙%20-%20S01E01.mkv?sig=***`
  }
  const base = String(props.cfg.media_strm_openlist_url || '').trim().replace(/\/+$/, '')
  const mount = String(props.cfg.media_strm_openlist_mount || '').trim().replace(/^\/+|\/+$/g, '')
  if (!base || !mount) return ''
  const panRoot = String(props.cfg.media_strm_pan_root || '').trim().replace(/\/+$/, '')
  let samplePath = '/影视库/剧集/狂飙 (2023)/Season 01/狂飙 - S01E01.mkv'
  if (panRoot && samplePath.startsWith(panRoot + '/')) samplePath = samplePath.slice(panRoot.length)
  const encMount = mount.split('/').filter(Boolean).map(encodeURIComponent).join('/')
  const enc = samplePath.replace(/^\/+/, '').split('/').filter(Boolean).map(encodeURIComponent).join('/')
  return `${base}/${encMount}/${enc}`
})

async function loadStats() {
  loadingStats.value = true
  try {
    const { data } = await api.get('/api/media/strm/gateway/stats')
    gatewayStats.value = data?.stats || null
  } catch {
    // 忽略未就绪状态
  } finally {
    loadingStats.value = false
  }
}

async function rotateSecret() {
  if (!await confirmAction({
    title: '轮换播放签名密钥？',
    message: '轮换后当前工作区所有已生成的 .strm 播放链接会立即失效（403），需重新前往「STRM 生成」批量重建。',
    confirmText: '确认轮换',
    danger: true,
  })) return
  rotatingSecret.value = true
  try {
    const { data } = await api.post('/api/media/strm/gateway/secret/rotate')
    props.cfg.media_strm_play_secret_configured = true
    if (data.strm_rebuild_needed) {
      props.cfg.strm_rebuild_needed = data.strm_rebuild_needed
    }
    await loadStatus?.()
    toast.success(data.msg || '播放签名密钥已轮换')
    if (data.strm_rebuild_needed) {
      const go = await confirmAction({
        title: '密钥已轮换，是否立即前往重建？',
        message: '当前工作区历史 .strm 链接的签名已全部失效（403），需重新生成/重建才能恢复播放。',
        confirmText: '前往 STRM 重建',
        cancelText: '稍后处理',
      })
      if (go) goStrmTab()
    }
  } catch (e) {
    toast.error(errMsg(e))
  } finally {
    rotatingSecret.value = false
  }
}

async function runCheck() {
  checking.value = true
  try {
    const { data } = await api.post('/api/media/strm/check', {
      media_strm_deploy_region: props.cfg.media_strm_deploy_region,
      media_strm_mode: props.cfg.media_strm_mode,
      media_strm_gateway_url: props.cfg.media_strm_gateway_url,
      media_strm_gateway_allow_loopback: props.cfg.media_strm_gateway_allow_loopback,
      media_strm_link_channel: props.cfg.media_strm_link_channel,
      media_strm_openlist_url: props.cfg.media_strm_openlist_url,
      media_strm_openlist_mount: props.cfg.media_strm_openlist_mount,
      media_strm_pan_root: props.cfg.media_strm_pan_root,
      media_openlist_fs_mount: props.cfg.media_openlist_fs_mount,
      media_strm_acl_mode: props.cfg.media_strm_acl_mode,
      media_strm_acl_block_empty_ua: props.cfg.media_strm_acl_block_empty_ua,
      media_strm_acl_preset_downloaders: props.cfg.media_strm_acl_preset_downloaders,
      media_strm_acl_preset_browsers: props.cfg.media_strm_acl_preset_browsers,
      media_strm_acl_preset_probes: props.cfg.media_strm_acl_preset_probes,
      media_strm_acl_selected_presets: props.cfg.media_strm_acl_selected_presets,
      media_strm_acl_rules: props.cfg.media_strm_acl_rules,
      media_emby_url: props.cfg.media_emby_url,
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

onMounted(() => { loadStats() })
</script>

<style scoped>
.label-with-tip { display: inline-flex; align-items: center; gap: 4px; }
.mt6 { margin-top: 6px; }
.mt8 { margin-top: 8px; }
.mb12 { margin-bottom: 12px; }
.saved-echo { width: 100%; }
.secret-status-row { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
.stats-pill-row { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
.strm-check-row { line-height: 1.6; font-size: 12.5px; word-break: break-all; }
.strm-check-row + .strm-check-row { margin-top: 4px; }
.rebuild-warn-bar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  flex-wrap: wrap;
}
</style>
