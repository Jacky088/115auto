<template>
  <div class="ub-box" :class="{ compact }">
    <div class="ub-status">
      <span>连接状态：</span>
      <el-tag :type="st.connected ? 'success' : 'danger'" size="small">
        {{ st.connected ? '已连接' : '未连接' }}
      </el-tag>
      <el-tag v-if="st.connected && who" type="success" effect="plain" size="small">账号：{{ who }}</el-tag>
      <el-button v-if="st.connected && !editing" text type="primary" size="small" @click="openEdit">
        更换凭证
      </el-button>
      <el-button v-if="st.connected && !editing" text type="danger" size="small" :loading="loggingOut" @click="doLogout">
        退出登录
      </el-button>
      <el-button v-if="st.connected && editing" text size="small" @click="cancelEdit">
        取消更换
      </el-button>
    </div>

    <!-- 登录流程：api_id/api_hash → 验证码 →（可选）两步验证密码 -->
    <el-form v-if="!st.connected || editing || flowStep > 0" label-width="96px" size="default" class="ub-form" autocomplete="off"
             @submit.prevent>
      <template v-if="flowStep === 0">
        <el-form-item label="API ID">
          <el-input v-model="form.api_id" autocomplete="off" placeholder="my.telegram.org 获取（纯数字）" />
        </el-form-item>
        <el-form-item label="API Hash">
          <el-input v-model="form.api_hash" type="password" autocomplete="new-password" show-password
                    placeholder="my.telegram.org 获取" />
        </el-form-item>
        <el-form-item label="手机号">
          <el-input v-model="form.phone" autocomplete="off" :placeholder="phonePlaceholder" />
        </el-form-item>
        <el-button type="primary" :loading="busy" @click="startLogin">发送验证码（同时校验 API 凭证）</el-button>
        <div class="tip-box" style="margin-top: 8px">发送验证码时会同时校验 API ID / API Hash 是否正确</div>
      </template>
      <template v-else-if="flowStep === 1">
        <el-form-item label="验证码">
          <el-input v-model="form.code" autocomplete="off" placeholder="TG 官方发来的验证码" />
        </el-form-item>
        <el-button type="primary" :loading="busy" @click="submitCode">提交验证码</el-button>
        <el-button @click="resetFlow">重填凭证</el-button>
      </template>
      <template v-else>
        <el-form-item label="两步密码">
          <el-input v-model="form.password" type="password" autocomplete="new-password" show-password
                    placeholder="该账号开启了两步验证" />
        </el-form-item>
        <el-button type="primary" :loading="busy" @click="submitPwd">完成登录</el-button>
      </template>
      <el-alert v-if="flowErr" :title="flowErr" type="error" :closable="false" show-icon class="ub-err" />
    </el-form>

    <!-- 已连接：一键自检（频道可见性） -->
    <template v-else>
      <el-button type="primary" plain :loading="testing" @click="runTest">
        测试连接与频道
      </el-button>
      <div class="tip-box">逐个验证已启用的 Userbot 频道是否可访问（能否解析到频道实体）</div>
      <div v-if="testResult" class="ub-result">
        <el-alert v-if="!testResult.ok && testResult.err" :title="testResult.err" type="error"
                  :closable="false" show-icon />
        <template v-else>
          <el-alert :title="testResult.ok ? '连接与授权正常' + (testResult.channels.length ? '，频道全部可访问' : '') : '部分频道无法访问'"
                    :type="testResult.ok ? 'success' : 'warning'" :closable="false" show-icon />
          <div v-for="c in testResult.channels" :key="c.name" class="ub-ch">
            <el-icon :size="14" :class="c.ok ? 'ok' : 'bad'">
              <CircleCheckFilled v-if="c.ok" /><CircleCloseFilled v-else />
            </el-icon>
            <span class="ub-ch-name">{{ c.name }}</span>
            <span v-if="c.ok" class="ub-ch-title">{{ c.title }}</span>
            <span v-else class="ub-ch-err">{{ c.err }}</span>
          </div>
          <div v-if="!testResult.channels.length" class="tip-box" style="margin-top: 8px">
            尚未添加 Userbot 类型频道；连接与授权已验证通过。添加频道后可再次测试。
          </div>
        </template>
      </div>
    </template>
  </div>
</template>

<script setup>
import { onMounted, reactive, ref } from 'vue'
import { ElMessage } from 'element-plus'
import { api, errMsg, SECRET_MASK } from '../api'
import { confirmAction } from '../composables/confirmDialog'

defineProps({ compact: Boolean })  // compact: 用于弹窗内（缩小留白）
const emit = defineEmits(['update', 'logged-in'])

const st = reactive({ configured: false, connected: false, me: '' })
const editing = ref(false)
const flowStep = ref(0)  // 0 凭证 / 1 验证码 / 2 两步密码
const flowErr = ref('')
const busy = ref(false)
const loggingOut = ref(false)
const form = reactive({ api_id: '', api_hash: '', phone: '', code: '', password: '' })
const testing = ref(false)
const testResult = ref(null)
let editSeq = 0

const who = ref('')

const loadStatus = async () => {
  try {
    const d = (await api.get('/api/tg/userbot/status')).data
    st.configured = !!d.configured
    st.connected = !!d.connected
  } catch { /* ignore */ }
}

const clearSensitive = () => {
  editSeq += 1
  form.api_hash = ''
  form.code = ''
  form.password = ''
  flowErr.value = ''
  flowStep.value = 0
  editing.value = false
}

const resetFlow = () => {
  const hadPending = flowStep.value > 0
  clearSensitive()
  if (hadPending) {
    api.post('/api/tg/userbot/cancel-login').catch(() => {})
  }
}

const cancelEdit = () => {
  const hadPending = flowStep.value > 0
  clearSensitive()
  if (hadPending) {
    api.post('/api/tg/userbot/cancel-login').catch(() => {})
  }
}

const phonePlaceholder = ref('+8613800138000（建议小号）')

// 更换凭证：展开凭证表单（独立流程，不联动页面其他保存按钮），
// 预填 API ID 与真实手机号（若后端返回脱敏掩码则留空避免提交掩码串），API Hash 需重新填写
const openEdit = async () => {
  const seq = ++editSeq
  editing.value = true
  flowStep.value = 0
  flowErr.value = ''
  form.api_hash = ''
  form.code = ''
  form.password = ''
  phonePlaceholder.value = '+8613800138000（建议小号）'
  try {
    const s = (await api.get('/api/settings')).data
    if (seq !== editSeq || !editing.value) return
    if (s.tg_api_id) form.api_id = String(s.tg_api_id)
    if (s.tg_phone && s.tg_phone !== SECRET_MASK) {
      form.phone = s.tg_phone
    } else if (s.tg_phone === SECRET_MASK) {
      form.phone = ''
      phonePlaceholder.value = '已保存原手机号，请重新输入完整手机号'
    }
  } catch { /* 预填失败不阻塞 */ }
}

const startLogin = async () => {
  if (busy.value) return
  if (!form.api_id.trim() || !form.api_hash.trim() || !form.phone.trim()) {
    flowErr.value = '请完整填写 API ID / API Hash / 手机号'
    return
  }
  if (!/^[1-9]\d{0,9}$/.test(form.api_id.trim())) {
    flowErr.value = 'API ID 必须为正整数（可从 my.telegram.org 获取）'
    return
  }
  busy.value = true
  flowErr.value = ''
  try {
    await api.post('/api/tg/userbot/start-login', {
      api_id: Number(form.api_id), api_hash: form.api_hash.trim(), phone: form.phone.trim(),
    })
    flowStep.value = 1
    ElMessage.success('验证码已发送，请在 Telegram 官方会话或已登录设备中查收')
  } catch (e) { flowErr.value = errMsg(e) } finally { busy.value = false }
}

const _finish = async () => {
  clearSensitive()
  who.value = ''
  testResult.value = null
  await loadStatus()
  ElMessage.success('Userbot 登录成功，建议点「测试连接与频道」验证频道可见性')
  emit('update')
  emit('logged-in')
}

const doLogout = async () => {
  if (loggingOut.value) return
  const ok = await confirmAction({
    title: '确认退出 Userbot 登录？',
    message: '将注销并清理当前 Userbot 会话与 API 凭据，所有 Userbot 类型频道将暂停监听。',
    confirmText: '确认退出',
    danger: true,
  })
  if (!ok) return
  loggingOut.value = true
  try {
    await api.post('/api/tg/userbot/logout')
    clearSensitive()
    who.value = ''
    testResult.value = null
    await loadStatus()
    ElMessage.success('Userbot 已退出登录')
    emit('update')
  } catch (e) {
    ElMessage.error(errMsg(e))
  } finally {
    loggingOut.value = false
  }
}

const submitCode = async () => {
  if (busy.value) return
  if (!form.code.trim()) { flowErr.value = '请输入验证码'; return }
  busy.value = true
  flowErr.value = ''
  try {
    const { data } = await api.post('/api/tg/userbot/submit-code', { code: form.code })
    if (data.needs_password) flowStep.value = 2
    else await _finish()
  } catch (e) { flowErr.value = errMsg(e) } finally { busy.value = false }
}

const submitPwd = async () => {
  if (busy.value) return
  if (!form.password) { flowErr.value = '请输入两步验证密码'; return }
  busy.value = true
  flowErr.value = ''
  try {
    await api.post('/api/tg/userbot/submit-password', { password: form.password })
    await _finish()
  } catch (e) { flowErr.value = errMsg(e) } finally { busy.value = false }
}

const runTest = async () => {
  if (testing.value) return
  testing.value = true
  testResult.value = null
  try {
    testResult.value = (await api.post('/api/tg/userbot/test')).data
    if (testResult.value?.me) who.value = testResult.value.me
  } catch (e) { testResult.value = { ok: false, err: errMsg(e) } } finally { testing.value = false }
}

onMounted(loadStatus)
defineExpose({ loadStatus, runTest, clearSensitive })
</script>

<style scoped>
.ub-box { display: flex; flex-direction: column; gap: 12px; }
.ub-box.compact { gap: 10px; }
.ub-status { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; font-size: var(--fs-body); }
.ub-form :deep(.el-button + .el-button) { margin-left: 10px; }
.ub-hint { color: var(--text-muted); font-size: var(--fs-caption); }
.ub-err { margin-top: 10px; }
.ub-result { display: flex; flex-direction: column; gap: 6px; }
.ub-ch { display: flex; align-items: center; gap: 6px; font-size: var(--fs-body); padding-left: 4px; }
.ub-ch .ok { color: var(--el-color-success); }
.ub-ch .bad { color: var(--el-color-danger, #ef4444); }
.ub-ch-name { font-weight: 600; }
.ub-ch-title { color: var(--el-text-color-secondary); }
.ub-ch-err { color: var(--el-color-danger, #ef4444); font-size: var(--fs-caption); }
</style>
