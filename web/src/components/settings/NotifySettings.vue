<template>
  <div class="notify-settings-group">
    <div class="settings-col">
    <!-- TG 通知 -->
    <div class="section-card">
      <div class="section-title">TG 通知</div>
      <el-form-item label="转存结果通知">
        <div class="switch-row">
          <el-switch v-model="f.notify_transfer_success" />
          <span class="tip">转存成功/失败、云下载提交/完成/失败都会推送通知（TG / Bark / PushPlus / ntfy / Webhook，含具体原因）</span>
        </div>
      </el-form-item>
      <el-form-item label="TG 推送">
        <SecretConfig
          :configured="!!(f.notify_token && f.notify_chat_id)"
          :save="saveNotify"
          inline-actions
          @open="openNotify"
          @cancel="resetNotify"
        >
          <template #ok-extra>
            <el-button
              size="small"
              :loading="testing"
              :disabled="tgNotifyCooldown > 0"
              @click="testNotify(SECRET_MASK, f.notify_chat_id)"
            >
              {{ tgNotifyCooldown > 0 ? `已测试 (${tgNotifyCooldown}s)` : '测试' }}
            </el-button>
          </template>
          <template #default="{ save, saving, cancel, configured: isConfigured }">
          <div class="range-row" style="width: 100%">
            <el-input
              v-model="nf.token"
              type="password"
              autocomplete="new-password"
              show-password
              :placeholder="isConfigured ? '留空保持已保存的 Bot Token 不变' : 'TG Bot Token（@BotFather 获取）'"
            />
          </div>
          <div class="range-row" style="width: 100%">
            <el-input v-model="nf.chat_id" autocomplete="off" placeholder="Chat ID（个人用户 ID，或群聊 ID 负数，如 -100…）" style="width: 260px" />
          </div>
          <div class="range-row" style="width: 100%">
            <el-button
              type="primary"
              plain
              size="small"
              :loading="testing"
              :disabled="tgNotifyCooldown > 0"
              @click="testNotify(nf.token, nf.chat_id)"
            >
              {{ tgNotifyCooldown > 0 ? `已发送 (${tgNotifyCooldown}s)` : '发送测试消息' }}
            </el-button>
            <el-button type="primary" size="small" :loading="saving" @click="save">保存</el-button>
            <el-button v-if="isConfigured" size="small" @click="cancel">取消</el-button>
          </div>
          <div class="tip-box" style="width: 100%">
            填写后无需保存即可直接测试；测试失败会提示具体原因。收不到时检查：① Token 是否完整复制
            ② 是否已先向 Bot 发送过任意指令（如 /status，Bot 无法主动向未对话过的用户发起私聊；注意 /start 在本项目中是启动系统指令）
            ③ 国内服务器需先在「系统设置 → 转存控制 → TG 代理」填写代理地址
          </div>
          </template>
        </SecretConfig>
      </el-form-item>
      <el-form-item label="管理员绑定">
        <div class="range-row" style="width: 100%">
          <el-tag :type="f.tg_admin_bound ? 'success' : 'warning'" size="small" effect="plain">
            {{ f.tg_admin_bound ? '已绑定管理员' : '尚未绑定管理员' }}
          </el-tag>
          <el-button
            size="small"
            :loading="bindCodeLoading"
            :disabled="!(f.notify_token && f.notify_chat_id)"
            @click="generateBindCode"
          >
            生成绑定码
          </el-button>
        </div>
        <div v-if="bindCode" class="tip-box" style="width: 100%">
          请在 <b>私聊</b> 中向 Bot 发送 <code>/bind {{ bindCode }}</code>
          （10 分钟内有效，仅可使用一次）。绑定后普通指令仍在已配置的目标会话使用，备份与恢复在该私聊完成。
        </div>
        <div v-else class="tip-box" style="width: 100%">
          可生成一次性绑定码，私聊 Bot 发送 <code>/bind 绑定码</code> 显式绑定管理员（适用于通知目标为群聊或更换管理员账号）；
          尚未绑定时首个私聊发送任意指令的用户也会自动绑定。
        </div>
      </el-form-item>
      <el-form-item label="直发链接格式">
        <div class="tip-box" style="width: 100%">
          直发 Bot 需带指令头（分类可省略，省略时自动匹配或走「未分类动作」；分类名须与「转存整理」页一致）：<br />
          <code>转存 [分类] &lt;115 分享链接&gt;</code> → 进入分享转存队列<br />
          <code>云下载 [分类] &lt;磁力/电驴链接&gt;</code> → 进入云下载队列
        </div>
      </el-form-item>
    </div>

    <!-- 每日摘要（紧随结果通知下方，逻辑呼应且两列高度平衡） -->
    <div class="section-card">
      <div class="section-title">每日摘要</div>
      <el-form-item label="每日摘要">
        <div class="switch-row">
          <el-switch v-model="f.digest_enabled" />
          <el-tooltip :disabled="!!f.digest_enabled" content="请先开启「每日摘要」总开关" placement="top">
            <span>
              <el-button
                :loading="digestTesting"
                :disabled="!f.digest_enabled || digestCooldown > 0"
                @click="testDigest"
              >
                {{ digestCooldown > 0 ? `已推送 (${digestCooldown}s)` : '立即推送一次' }}
              </el-button>
            </span>
          </el-tooltip>
        </div>
        <div class="tip-box" style="width: 100%">
          开启后每天定时把当日转存汇总推送到已配置的通知渠道（TG / Bark / PushPlus / ntfy / Webhook）；
          「立即推送一次」用与定时推送完全相同的内容验证渠道是否可达
        </div>
      </el-form-item>
      <el-form-item v-if="f.digest_enabled" label="推送时间">
        <el-time-select
          v-model="f.digest_time"
          start="00:00"
          step="00:30"
          end="23:30"
          placeholder="选择时间"
          style="width: 130px"
        />
      </el-form-item>
    </div>

    </div>

    <div class="settings-col">
    <!-- 通知渠道扩展 -->
    <div class="section-card">
      <div class="section-title">通知渠道扩展</div>
      <el-form-item label="Bark（iOS）">
        <SecretConfig
          :configured="!!f.bark_url"
          :save="saveBark"
          inline-actions
          @open="openBark"
          @cancel="resetBark"
        >
          <template #ok-extra>
            <el-button
              size="small"
              :loading="chTesting === 'bark'"
              :disabled="chCooldown.bark > 0"
              @click="testChannel('bark')"
            >
              {{ chCooldown.bark > 0 ? `已测试 (${chCooldown.bark}s)` : '测试' }}
            </el-button>
          </template>
          <template #default="{ save, saving, cancel, configured: isConfigured }">
          <div class="range-row" style="width: 100%">
            <el-input
              v-model="bf.url"
              type="password"
              autocomplete="new-password"
              show-password
              placeholder="https://api.day.app/你的key"
            />
          </div>
          <div class="range-row" style="width: 100%">
            <el-button
              size="small"
              :loading="chTesting === 'bark'"
              :disabled="chCooldown.bark > 0"
              @click="testChannel('bark')"
            >
              {{ chCooldown.bark > 0 ? `已测试 (${chCooldown.bark}s)` : '发送测试' }}
            </el-button>
            <el-button type="primary" size="small" :loading="saving" @click="save">保存</el-button>
            <el-button v-if="isConfigured" size="small" @click="cancel">取消</el-button>
          </div>
          <div class="tip-box" style="width: 100%">
            iOS Bark 推送：App Store 安装 Bark 后，复制 App 内显示的完整推送 URL
            （形如 <code>https://api.day.app/你的key</code>，自建服务器换域名即可）；「发送测试」使用已保存的配置，请先保存后再测试
          </div>
          </template>
        </SecretConfig>
      </el-form-item>
      <el-form-item label="PushPlus">
        <SecretConfig
          :configured="!!f.pushplus_token"
          :save="savePushPlus"
          inline-actions
          @open="openPushPlus"
          @cancel="resetPushPlus"
        >
          <template #ok-extra>
            <el-button
              size="small"
              :loading="chTesting === 'pushplus'"
              :disabled="chCooldown.pushplus > 0"
              @click="testChannel('pushplus')"
            >
              {{ chCooldown.pushplus > 0 ? `已测试 (${chCooldown.pushplus}s)` : '测试' }}
            </el-button>
          </template>
          <template #default="{ save, saving, cancel, configured: isConfigured }">
          <div class="range-row" style="width: 100%">
            <el-input
              v-model="pf.token"
              type="password"
              autocomplete="new-password"
              show-password
              :placeholder="isConfigured ? '留空保持已保存的 Token 不变' : 'pushplus.plus 的 Token'"
            />
          </div>
          <div class="range-row" style="width: 100%">
            <el-input v-model="pf.topic" autocomplete="off" placeholder="群组编码（可选，留空发本人）" />
          </div>
          <div class="range-row" style="width: 100%">
            <el-button
              size="small"
              :loading="chTesting === 'pushplus'"
              :disabled="chCooldown.pushplus > 0"
              @click="testChannel('pushplus')"
            >
              {{ chCooldown.pushplus > 0 ? `已测试 (${chCooldown.pushplus}s)` : '发送测试' }}
            </el-button>
            <el-button type="primary" size="small" :loading="saving" @click="save">保存</el-button>
            <el-button v-if="isConfigured" size="small" @click="cancel">取消</el-button>
          </div>
          <div class="tip-box" style="width: 100%">
            微信推送：官网 pushplus.plus 微信扫码登录后复制 Token，默认发给本人微信；
            需一对多群发时填「一对一推送 → 群组管理」里创建的群组编码；「发送测试」使用已保存的配置，请先保存后再测试
          </div>
          </template>
        </SecretConfig>
      </el-form-item>
      <el-form-item label="ntfy">
        <SecretConfig
          :configured="!!f.ntfy_url"
          :save="saveNtfy"
          inline-actions
          @open="openNtfy"
          @cancel="resetNtfy"
        >
          <template #ok-extra>
            <el-button
              size="small"
              :loading="chTesting === 'ntfy'"
              :disabled="chCooldown.ntfy > 0"
              @click="testChannel('ntfy')"
            >
              {{ chCooldown.ntfy > 0 ? `已测试 (${chCooldown.ntfy}s)` : '测试' }}
            </el-button>
          </template>
          <template #default="{ save, saving, cancel, configured: isConfigured }">
          <div class="range-row" style="width: 100%">
            <el-input
              v-model="tf.url"
              type="password"
              autocomplete="new-password"
              show-password
              :placeholder="isConfigured ? '留空保持已保存的 ntfy 主题地址不变' : 'https://ntfy.sh/你的主题'"
            />
          </div>
          <div class="range-row" style="width: 100%">
            <el-input
              v-model="tf.token"
              type="password"
              autocomplete="new-password"
              show-password
              :disabled="tf.clearToken"
              :placeholder="f.ntfy_token ? '访问令牌已配置（留空保持不变）' : '访问令牌（可选，自建 ntfy 开启鉴权时填）'"
            />
          </div>
          <div v-if="f.ntfy_token" class="feature-switches-grid" style="width: 100%">
            <div class="feature-switch-pill" :class="{ 'is-active': tf.clearToken }">
              <div class="feature-meta">
                <span class="feature-name">清除已保存的访问令牌</span>
                <span class="feature-hint">开启后点击「保存」将清空 ntfy 访问令牌</span>
              </div>
              <el-switch v-model="tf.clearToken" />
            </div>
          </div>
          <div class="range-row" style="width: 100%">
            <el-button
              size="small"
              :loading="chTesting === 'ntfy'"
              :disabled="chCooldown.ntfy > 0"
              @click="testChannel('ntfy')"
            >
              {{ chCooldown.ntfy > 0 ? `已测试 (${chCooldown.ntfy}s)` : '发送测试' }}
            </el-button>
            <el-button type="primary" size="small" :loading="saving" @click="save">保存</el-button>
            <el-button v-if="isConfigured" size="small" @click="cancel">取消</el-button>
          </div>
          <div class="tip-box" style="width: 100%">
            完整的 ntfy 主题 URL，如 <code>https://ntfy.sh/my-115-topic</code>（自建服务器换域名）；
            手机装 ntfy App 订阅同一主题即可收推送。主题名建议加随机后缀防止被他人订阅；
            使用官方 ntfy.sh 时访问令牌留空即可；「发送测试」使用已保存的配置，请先保存后再测试
          </div>
          </template>
        </SecretConfig>
      </el-form-item>

      <el-form-item label="Webhook 通用推送（企业微信 / 飞书 / 钉钉 / 自定义）">
        <SecretConfig
          :configured="!!f.webhook_url"
          :save="saveWebhook"
          inline-actions
          @open="openWebhook"
          @cancel="resetWebhook"
        >
          <template #ok-extra>
            <el-button
              size="small"
              :loading="chTesting === 'webhook'"
              :disabled="chCooldown.webhook > 0"
              @click="testChannel('webhook')"
            >
              {{ chCooldown.webhook > 0 ? `已测试 (${chCooldown.webhook}s)` : '测试' }}
            </el-button>
          </template>
          <template #default="{ save, cancel, saving, configured: isConfigured }">
            <div style="display: flex; gap: 8px; flex-wrap: wrap; align-items: center; width: 100%">
              <el-select v-model="wf.preset" style="width: 148px">
                <el-option label="企业微信机器人" value="wecom" />
                <el-option label="飞书机器人" value="feishu" />
                <el-option label="钉钉机器人" value="dingtalk" />
                <el-option label="自定义 JSON" value="custom" />
              </el-select>
              <el-input
                v-model="wf.url"
                type="password"
                autocomplete="new-password"
                show-password
                :placeholder="isConfigured ? '留空保持已保存的 Webhook 地址不变' : 'https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=...'"
                style="flex: 1; min-width: 240px"
              />
            </div>
            <el-input
              v-if="wf.preset === 'custom'"
              v-model="wf.template"
              type="textarea"
              :rows="2"
              placeholder='可选自定义 JSON 模板，如 {"title": "{{title}}", "text": "{{message}}"}（占位符需放在引号内）'
              style="width: 100%; margin-top: 8px"
            />
            <div class="range-row" style="width: 100%; margin-top: 8px">
              <el-button
                size="small"
                :loading="chTesting === 'webhook'"
                :disabled="chCooldown.webhook > 0"
                @click="testChannel('webhook')"
              >
                {{ chCooldown.webhook > 0 ? `已测试 (${chCooldown.webhook}s)` : '发送测试' }}
              </el-button>
              <el-button type="primary" size="small" :loading="saving" @click="save">保存</el-button>
              <el-button v-if="isConfigured" size="small" @click="cancel">取消</el-button>
            </div>
            <div class="tip-box" style="width: 100%">
              支持企业微信、飞书、钉钉群机器人 Webhook，或自定义 JSON 请求体（可用 <code v-pre>{{title}}</code>、<code v-pre>{{message}}</code> 占位符，字符串值需保留双引号）；「发送测试」使用已保存的配置，请先保存后再测试。
            </div>
          </template>
        </SecretConfig>
      </el-form-item>
    </div>
    </div>
  </div>
</template>

<script setup>
import { onBeforeUnmount, reactive, ref } from 'vue'
import { ElMessage } from 'element-plus'
import { api, errMsg, saveOk, SECRET_MASK } from '../../api'
import { alertWarning } from '../../composables/confirmDialog'
import { useCooldown } from '../../composables/useCooldown'
import SecretConfig from '../SecretConfig.vue'

function isValidHttpUrl(raw) {
  const s = String(raw || '').trim()
  if (!/^https?:\/\//i.test(s)) return false
  try {
    const u = new URL(s)
    return (u.protocol === 'http:' || u.protocol === 'https:') && !!u.hostname
  } catch {
    return false
  }
}

const props = defineProps({
  f: {
    type: Object,
    required: true,
  },
})

const emit = defineEmits(['sync-f'])

const nf = reactive({ token: '', chat_id: '' })   // TG 通知
const bf = reactive({ url: '' })                  // Bark
const pf = reactive({ token: '', topic: '' })     // PushPlus
const tf = reactive({ url: '', token: '', clearToken: false })       // ntfy
const wf = reactive({ url: '', preset: 'wecom', template: '' }) // Webhook

const testing = ref(false)
const chTesting = ref('')
const digestTesting = ref(false)
const bindCode = ref('')
const bindCodeLoading = ref(false)

const { cooldown: tgNotifyCooldown, startCooldown: startTgNotifyCooldown } = useCooldown(5)
const { cooldown: digestCooldown, startCooldown: startDigestCooldown } = useCooldown(5)

const chCooldown = reactive({ bark: 0, pushplus: 0, ntfy: 0, webhook: 0 })
const chTimers = {}
const startChCooldown = (ch, sec = 5) => {
  if (chTimers[ch]) clearInterval(chTimers[ch])
  chCooldown[ch] = sec
  chTimers[ch] = setInterval(() => {
    chCooldown[ch]--
    if (chCooldown[ch] <= 0) {
      clearInterval(chTimers[ch])
      delete chTimers[ch]
    }
  }, 1000)
}

onBeforeUnmount(() => {
  Object.values(chTimers).forEach((t) => clearInterval(t))
})

const openNotify = () => { nf.token = ''; nf.chat_id = props.f.notify_chat_id || '' }
const resetNotify = () => { nf.token = ''; nf.chat_id = props.f.notify_chat_id || '' }
const saveNotify = async () => {
  const tok = nf.token.trim()
  const cid = nf.chat_id.trim()
  const hasSaved = !!(props.f.notify_token && props.f.notify_chat_id)
  if ((!tok && !hasSaved) || !cid) {
    await alertWarning({ title: '请完善输入', message: '请完整填写 Bot Token 和 Chat ID' })
    throw new Error('invalid')
  }
  try {
    const payload = { notify_chat_id: cid }
    if (tok) payload.notify_token = tok
    await api.put('/api/settings', payload)
    emit('sync-f', { notify_token: SECRET_MASK, notify_chat_id: cid })
    saveOk('TG 通知配置已保存', '已即时生效')
  } catch (e) {
    ElMessage.error(errMsg(e))
    throw e
  }
}

const generateBindCode = async () => {
  if (bindCodeLoading.value) return
  if (!(props.f.notify_token && props.f.notify_chat_id)) {
    await alertWarning({ title: '请先配置 TG Bot', message: '请先填写并保存 Bot Token 与 Chat ID，再生成管理员绑定码' })
    return
  }
  bindCodeLoading.value = true
  try {
    const { data } = await api.post('/api/settings/tg_bind_code')
    bindCode.value = data?.code || ''
    saveOk('绑定码已生成', '请在 10 分钟内私聊 Bot 发送 /bind 绑定码')
  } catch (e) {
    ElMessage.error(errMsg(e, '生成绑定码失败'))
  } finally {
    bindCodeLoading.value = false
  }
}

const openBark = () => { bf.url = '' }
const resetBark = () => { bf.url = '' }
const saveBark = async () => {
  const url = bf.url.trim()
  if (!url) {
    await alertWarning({ title: '请完善输入', message: '请填写 Bark 推送 URL' })
    throw new Error('invalid')
  }
  if (!isValidHttpUrl(url)) {
    await alertWarning({ title: 'Bark 地址不合规', message: '请填写有效的 http:// 或 https:// Bark 推送地址。' })
    throw new Error('invalid')
  }
  try {
    await api.put('/api/settings', { bark_url: url })
    emit('sync-f', { bark_url: SECRET_MASK })
    saveOk('Bark 配置已保存', '已即时生效')
  } catch (e) {
    ElMessage.error(errMsg(e))
    throw e
  }
}

const openPushPlus = () => { pf.token = ''; pf.topic = props.f.pushplus_topic || '' }
const resetPushPlus = () => { pf.token = ''; pf.topic = props.f.pushplus_topic || '' }
const savePushPlus = async () => {
  const tok = pf.token.trim()
  const topic = pf.topic.trim()
  if (!tok && !props.f.pushplus_token) {
    await alertWarning({ title: '请完善输入', message: '请填写 PushPlus Token' })
    throw new Error('invalid')
  }
  try {
    const payload = { pushplus_topic: topic }
    if (tok) payload.pushplus_token = tok
    await api.put('/api/settings', payload)
    emit('sync-f', { pushplus_token: SECRET_MASK, pushplus_topic: topic })
    saveOk('PushPlus 配置已保存', '已即时生效')
  } catch (e) {
    ElMessage.error(errMsg(e))
    throw e
  }
}

const openNtfy = () => {
  tf.url = ''
  tf.token = ''
  tf.clearToken = false
}
const resetNtfy = () => {
  tf.url = ''
  tf.token = ''
  tf.clearToken = false
}
const saveNtfy = async () => {
  const url = tf.url.trim()
  const hasSavedUrl = !!props.f.ntfy_url
  if (!url && !hasSavedUrl) {
    await alertWarning({ title: '请完善输入', message: '请填写 ntfy 主题 URL' })
    throw new Error('invalid')
  }
  if (url && !isValidHttpUrl(url)) {
    await alertWarning({ title: 'ntfy 地址不合规', message: '请填写有效的 http:// 或 https:// ntfy 主题地址。' })
    throw new Error('invalid')
  }
  try {
    const payload = {}
    if (url) payload.ntfy_url = url
    if (tf.clearToken) payload.ntfy_token = ''
    else if (tf.token.trim()) payload.ntfy_token = tf.token.trim()
    if (!Object.keys(payload).length) {
      saveOk('ntfy 配置未变更')
      return
    }
    await api.put('/api/settings', payload)
    const synced = {}
    if (url) synced.ntfy_url = SECRET_MASK
    if (tf.clearToken) synced.ntfy_token = ''
    else if (tf.token.trim()) synced.ntfy_token = SECRET_MASK
    emit('sync-f', synced)
    tf.clearToken = false
    tf.token = ''
    saveOk('ntfy 配置已保存', '已即时生效')
  } catch (e) {
    ElMessage.error(errMsg(e))
    throw e
  }
}

const openWebhook = () => {
  wf.url = ''
  wf.preset = props.f.webhook_preset || 'wecom'
  wf.template = props.f.webhook_template || ''
}
const resetWebhook = openWebhook
const saveWebhook = async () => {
  const url = wf.url.trim()
  const hasSavedUrl = !!props.f.webhook_url
  if (!url && !hasSavedUrl) {
    await alertWarning({ title: '请完善输入', message: '请填写 Webhook 地址' })
    throw new Error('invalid')
  }
  if (url && !isValidHttpUrl(url)) {
    await alertWarning({ title: 'Webhook 地址不合规', message: '请填写有效的 http:// 或 https:// Webhook 地址。' })
    throw new Error('invalid')
  }
  const tpl = wf.template.trim()
  if (tpl.length > 4000) {
    await alertWarning({ title: 'JSON 模板过长', message: '自定义 JSON 模板长度不能超过 4000 字符。' })
    throw new Error('invalid')
  }
  if (tpl) {
    let parsed
    try {
      parsed = JSON.parse(tpl.replace(/\{\{(title|message)\}\}/g, 'test'))
    } catch {
      await alertWarning({ title: 'JSON 模板不合法', message: '自定义 JSON 模板格式不合法，请检查括号与引号。' })
      throw new Error('invalid')
    }
    if (!parsed || typeof parsed !== 'object' || Array.isArray(parsed)) {
      await alertWarning({ title: 'JSON 模板不合法', message: '自定义 JSON 模板必须是 JSON 对象（以 { 开头、以 } 结尾）。' })
      throw new Error('invalid')
    }
  }
  try {
    const payload = {
      webhook_preset: wf.preset || 'wecom',
      webhook_template: tpl,
    }
    if (url) payload.webhook_url = url
    await api.put('/api/settings', payload)
    emit('sync-f', {
      webhook_url: SECRET_MASK,
      webhook_preset: wf.preset || 'wecom',
      webhook_template: tpl,
    })
    saveOk('Webhook 配置已保存', '已即时生效')
  } catch (e) {
    ElMessage.error(errMsg(e))
    throw e
  }
}

const testNotify = async (token, chatId) => {
  if (testing.value || tgNotifyCooldown.value > 0) return
  testing.value = true
  try {
    const { data } = await api.post('/api/settings/notify/test', {
      token: (token && token !== SECRET_MASK) ? token : '',
      chat_id: chatId ?? props.f.notify_chat_id,
    })
    startTgNotifyCooldown(5)
    const lat = data?.latency_ms !== undefined && data?.latency_ms !== null ? `（耗时 ${data.latency_ms}ms）` : ''
    saveOk(`测试消息已发送${lat}`, '请到 Telegram 查看')
  } catch (e) {
    ElMessage.error(errMsg(e))
  } finally {
    testing.value = false
  }
}

const testChannel = async (ch) => {
  if (chTesting.value && chTesting.value !== ch) {
    ElMessage.warning('正在测试其他通知渠道，请稍候')
    return
  }
  if (chTesting.value || (chCooldown[ch] && chCooldown[ch] > 0)) return
  chTesting.value = ch
  try {
    const { data } = await api.post(`/api/settings/notify/test/${ch}`)
    startChCooldown(ch, 5)
    const lat = data?.latency_ms !== undefined && data?.latency_ms !== null ? `（耗时 ${data.latency_ms}ms）` : ''
    saveOk(`${data.detail || '测试消息已发送'}${lat}`, '请打开对应 App 确认收到')
  } catch (e) {
    ElMessage.error(errMsg(e))
  } finally {
    chTesting.value = ''
  }
}

const testDigest = async () => {
  if (digestTesting.value || digestCooldown.value > 0) return
  digestTesting.value = true
  try {
    const { data } = await api.post('/api/settings/digest/test')
    startDigestCooldown(5)
    if (data.ok) {
      saveOk('摘要已推送', '请到已配置的通知渠道查看')
    } else {
      const CH_LABEL = { tg: 'Telegram', bark: 'Bark', pushplus: 'PushPlus', ntfy: 'ntfy', webhook: 'Webhook' }
      const fail = Object.entries(data.detail || {}).filter(([, v]) => !v).map(([k]) => CH_LABEL[k] || k).join('、')
      ElMessage.error(`推送失败：${fail} 未成功（未配置或发送失败，请检查通知配置）`)
    }
  } catch (e) {
    ElMessage.error(errMsg(e))
  } finally {
    digestTesting.value = false
  }
}
</script>
