<template>
  <div class="transfer-settings-group">
    <div class="settings-col">
    <!-- 功能开关 -->
    <div class="section-card">
      <div class="section-title">功能开关</div>
      <el-form-item label="转存与云下载总开关">
        <div class="feature-switches-grid">
          <div class="feature-switch-pill" :class="{ 'is-active': f.enable_share_transfer }">
            <div class="feature-meta">
              <span class="feature-name">115 分享转存</span>
              <span class="feature-hint">关闭后新分享链接不再转存，排队任务跳过</span>
            </div>
            <el-switch v-model="f.enable_share_transfer" />
          </div>
          <div class="feature-switch-pill" :class="{ 'is-active': f.enable_offline_download }">
            <div class="feature-meta">
              <span class="feature-name">云下载（ED2K / 磁力）</span>
              <span class="feature-hint">关闭后电驴/磁力链接不再提交云下载</span>
            </div>
            <el-switch v-model="f.enable_offline_download" />
          </div>
        </div>
      </el-form-item>

      <el-form-item label="增量与去重开关">
        <div class="feature-switches-grid">
          <div class="feature-switch-pill" :class="{ 'is-active': f.share_update_enabled }">
            <div class="feature-meta">
              <span class="feature-name">分享追更</span>
              <span class="feature-hint">同链接加更时只转存新增集数，跳过已存文件</span>
            </div>
            <el-switch v-model="f.share_update_enabled" :disabled="!f.enable_share_transfer" />
          </div>
          <div class="feature-switch-pill" :class="{ 'is-active': f.dedup_by_name }">
            <div class="feature-meta">
              <span class="feature-name">按文件名去重</span>
              <span class="feature-hint">网盘目标目录已存在同名文件时自动跳过</span>
            </div>
            <el-switch v-model="f.dedup_by_name" :disabled="!f.enable_share_transfer" />
          </div>
          <div class="feature-switch-pill" :class="{ 'is-active': f.share_update_inherit_dir }">
            <div class="feature-meta">
              <span class="feature-name">追更沿用历史目录</span>
              <span class="feature-hint">同链接追更沿用上次成功的分类与目录；关闭后按当前规则重新分类</span>
            </div>
            <el-switch v-model="f.share_update_inherit_dir" :disabled="!f.enable_share_transfer || !f.share_update_enabled" />
          </div>
        </div>
        <div v-if="!f.enable_share_transfer" class="tip-box is-warn mt8" style="width: 100%">
          「分享追更」「追更沿用历史目录」与「按文件名去重」需先在上方开启「115 分享转存」总开关后方可启用。
        </div>
      </el-form-item>
    </div>

    <!-- Telegram 接入与代理 -->
    <div class="section-card">
      <div class="section-title">Telegram</div>
      <el-form-item label="接入方式">
        <el-radio-group v-model="f.tg_mode">
          <el-radio value="polling">网页轮询</el-radio>
          <el-radio value="userbot">Userbot</el-radio>
          <el-radio value="both">两者</el-radio>
        </el-radio-group>
        <div class="tip-box is-neutral mt8" style="width: 100%">
          <div>{{ tgModeTip }}</div>
          <div class="warn-text">接入方式的变更保存后需重启程序，才会开启/停止对应监听（重启容器：<code>docker restart autosave115</code>）</div>
        </div>
      </el-form-item>

      <el-form-item v-if="f.tg_mode !== 'userbot'" label="轮询间隔">
        <div class="range-row">
          <el-select
            :model-value="pollPreset"
            style="width: 220px"
            @update:model-value="$emit('update:pollPreset', $event)"
          >
            <el-option
              v-for="p in POLL_PRESETS"
              :key="p.label"
              :label="p.label"
              :value="p.label"
            />
            <el-option v-if="pollPreset === CUSTOM_PRESET_LABEL" :label="customPollLabel" :value="CUSTOM_PRESET_LABEL" disabled />
          </el-select>
          <span class="tip range-tip">每轮轮询在区间内随机等待，降低被识别风险；仅作用于网页轮询频道</span>
        </div>
      </el-form-item>

      <el-form-item v-if="f.tg_mode !== 'polling'" label="Userbot">
        <div class="ub-inline">
          <el-tag :type="ub.connected ? 'success' : 'danger'" size="small">
            {{ ub.connected ? '已连接' : '未连接' }}
          </el-tag>
          <span class="tip">
            {{ ub.connected
              ? 'TG 账号监听运行中（实时接收私密频道消息）'
              : '未登录 Userbot，相关频道无法收消息' }}
          </span>
        </div>
      </el-form-item>

      <el-form-item label="TG 代理">
        <div v-if="f.proxy === SECRET_MASK && !editingProxy" class="range-row" style="width: 100%; align-items: center">
          <el-tag type="success" effect="plain">✓ 已配置（不回显）</el-tag>
          <el-button size="small" @click="startEditProxy">更换</el-button>
        </div>
        <div v-else class="range-row input-btn-row" style="width: 100%">
          <el-input
            v-model="f.proxy"
            name="tg_proxy_url"
            autocomplete="off"
            autocapitalize="off"
            autocorrect="off"
            spellcheck="false"
            data-lpignore="true"
            data-1p-ignore="true"
            data-bwignore="true"
            data-form-type="other"
            placeholder="socks5://127.0.0.1:1080 或 http://127.0.0.1:7890（仅 TG 流量走代理，留空直连）"
          />
          <el-button
            :loading="proxyTesting"
            :disabled="proxyCooldown > 0"
            @click="testProxy"
          >
            {{ proxyCooldown > 0 ? `已测试 (${proxyCooldown}s)` : '测试代理' }}
          </el-button>
          <el-button v-if="editingProxy" size="small" @click="cancelEditProxy">取消</el-button>
        </div>
        <div class="tip-box is-neutral mt8" style="width: 100%">
          <div>国内部署必填：所有 TG 流量（频道抓取/补漏/按钮解析/通知/Bot 指令）都走此代理，115 直连不受影响。</div>
          <div class="warn-text">网页轮询与 Bot 推送即时生效；若已开启 Userbot 监听，修改代理后需重启容器方可切换至新代理（无需重新登录账号）。</div>
          <div v-if="editingProxy && !String(f.proxy || '').trim()">说明：当前输入为空，保存后将清空已保存的代理并切换为直连。</div>
        </div>
      </el-form-item>
    </div>

    </div>

    <div class="settings-col">
    <!-- 转存控制 -->
    <div class="section-card">
      <div class="section-title">转存控制</div>
      <el-form-item label="转存间隔">
        <div class="range-row">
          <el-select
            :model-value="transferPreset"
            style="width: 220px"
            @update:model-value="$emit('update:transferPreset', $event)"
          >
            <el-option
              v-for="p in TRANSFER_PRESETS"
              :key="p.label"
              :label="p.label"
              :value="p.label"
            />
            <el-option v-if="transferPreset === CUSTOM_PRESET_LABEL" :label="customTransferLabel" :value="CUSTOM_PRESET_LABEL" disabled />
          </el-select>
          <span class="tip range-tip">每笔转存在区间内随机等待；频繁触发风控请选「稳健」</span>
        </div>
      </el-form-item>

      <el-form-item label="每日转存上限">
        <div class="range-row">
          <el-input-number
            v-model="f.daily_limit"
            :min="1"
            :max="50"
            :step="1"
            :step-strictly="true"
            :precision="0"
          />
          <span class="tip range-tip">1~50；115 单账号每日转存的安全上限，不建议设为最大值</span>
        </div>
      </el-form-item>

      <el-form-item label="分享体积下限">
        <div class="range-row">
          <el-input-number
            v-model="f.min_size_gb"
            :min="0"
            :max="1000"
            :step="0.1"
            :precision="1"
          />
          <span class="tip range-tip">单位 GB；低于此值的分享视为广告并拦截（可在「匹配规则 → 黑名单命中记录」复核放行），0 表示关闭</span>
        </div>
      </el-form-item>

      <el-form-item>
        <template #label>
          <span>云下载正片最小体积</span>
          <el-tooltip placement="top" effect="dark" content="115 云下载显示完成后，将实际核查目录（含剧集子目录）内是否存在达到此体积的有效视频；若仅下到几百 KB 广告文件则判为失败并提醒（保留目录不自动删除），0 表示关闭实检。">
            <el-icon class="info-tip-icon" :size="14" tabindex="0"><InfoFilled /></el-icon>
          </el-tooltip>
        </template>
        <div class="range-row">
          <el-input-number
            v-model="f.offline_min_valid_mb"
            :min="0"
            :max="10240"
            :step="10"
            :step-strictly="true"
            :precision="0"
          />
          <span class="tip range-tip">MB；默认 50 MB，电影与剧集/动漫单集通用，0 表示关闭</span>
        </div>
      </el-form-item>

      <el-form-item label="失败重试">
        <div class="range-row">
          <el-select
            :model-value="retryPreset"
            style="width: 220px"
            @update:model-value="$emit('update:retryPreset', $event)"
          >
            <el-option
              v-for="p in RETRY_PRESETS"
              :key="p.label"
              :label="p.label"
              :value="p.label"
            />
            <el-option v-if="retryPreset === CUSTOM_PRESET_LABEL" :label="customRetryLabel" :value="CUSTOM_PRESET_LABEL" disabled />
          </el-select>
          <span class="tip range-tip">失败后按预设间隔逐级重试，最多 5 次尝试（含首次）</span>
        </div>
      </el-form-item>

      <el-form-item label="空间不足自动暂停">
        <div class="switch-row">
          <el-switch v-model="f.space_guard_enabled" />
          <span class="tip">剩余空间 &lt;10GB 或使用率 ≥90% 时暂停转存（当前任务标记跳过，其余保留排队）；空间恢复至 &lt;88% 且 ≥10GB 后自动继续</span>
        </div>
      </el-form-item>
    </div>
    </div>
  </div>
</template>

<script setup>
import { computed, onMounted, reactive, ref, watch } from 'vue'
import { ElMessage } from 'element-plus'
import { InfoFilled } from '@element-plus/icons-vue'
import { api, errMsg, saveOk, SECRET_MASK } from '../../api'
import { alertWarning } from '../../composables/confirmDialog'
import { useCooldown } from '../../composables/useCooldown'
import { CUSTOM_PRESET_LABEL, POLL_PRESETS, RETRY_PRESETS, TRANSFER_PRESETS } from './settingsMeta'

const props = defineProps({
  f: {
    type: Object,
    required: true,
  },
  pollPreset: {
    type: String,
    default: '标准（30秒~2分）',
  },
  transferPreset: {
    type: String,
    default: '标准（1~3分）',
  },
  retryPreset: {
    type: String,
    default: '标准（1分/5分/30分）',
  },
})

defineEmits(['update:pollPreset', 'update:transferPreset', 'update:retryPreset'])

const customPollLabel = computed(() => `自定义（${props.f.poll_interval_min ?? '?'}~${props.f.poll_interval_max ?? '?'}秒）`)
const customTransferLabel = computed(() => `自定义（${props.f.transfer_interval_min ?? '?'}~${props.f.transfer_interval_max ?? '?'}秒）`)
const customRetryLabel = computed(() => {
  const arr = Array.isArray(props.f.retry_backoff) ? props.f.retry_backoff.join('/') : ''
  return arr ? `自定义（${arr}秒）` : '自定义'
})

// Userbot 状态
const ub = reactive({ connected: false })
const loadUb = async () => {
  try {
    ub.connected = !!(await api.get('/api/tg/userbot/status')).data.connected
  } catch { /* ignore */ }
}

watch(() => props.f.tg_mode, (v) => {
  if (v && v !== 'polling') loadUb()
})

onMounted(() => {
  if (props.f.tg_mode && props.f.tg_mode !== 'polling') loadUb()
})

const tgModeTip = computed(() => ({
  polling: '网页轮询：仅抓取公开频道，免 TG 账号',
  userbot: 'Userbot：TG 小号实时监听，支持私密频道',
  both: '当前模式：两者——按每个频道自身的接入方式分流处理，互不影响',
}[props.f.tg_mode] || ''))

// 代理测试与更换
const editingProxy = ref(false)
const startEditProxy = () => {
  props.f.proxy = ''
  editingProxy.value = true
}
const cancelEditProxy = () => {
  props.f.proxy = SECRET_MASK
  editingProxy.value = false
}
const proxyTesting = ref(false)
const { cooldown: proxyCooldown, startCooldown: startProxyCooldown } = useCooldown(5)
const testProxy = async () => {
  if (proxyTesting.value || proxyCooldown.value > 0) return
  if (editingProxy.value && !String(props.f.proxy || '').trim()) {
    await alertWarning({
      title: '尚未输入新代理地址',
      message: '留空测试将使用当前已保存的代理（如需直连测试，请先保存清空后再测试，或点击「取消」恢复已保存状态）。',
    })
    return
  }
  proxyTesting.value = true
  try {
    const { data } = await api.post('/api/settings/proxy/test', { proxy: props.f.proxy })
    startProxyCooldown(5)
    const lat = data.latency_ms !== undefined && data.latency_ms !== null ? `（耗时 ${data.latency_ms}ms）` : ''
    saveOk(`代理可用${lat}`, data.detail)
  } catch (e) {
    ElMessage.error(errMsg(e))
  } finally {
    proxyTesting.value = false
  }
}

defineExpose({
  loadUb,
  resetProxyEdit: () => { editingProxy.value = false },
  POLL_PRESETS,
  TRANSFER_PRESETS,
  RETRY_PRESETS,
})
</script>
