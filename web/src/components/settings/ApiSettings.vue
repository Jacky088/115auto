<template>
  <div class="api-settings-group">
    <div class="section-card">
      <div class="section-title">对外 API</div>
      <el-form-item label="API Token">
        <SecretConfig
          v-slot="{ save, saving, cancel, configured: isConfigured }"
          :configured="!!f.api_token"
          :save="saveToken"
          inline-actions
          @open="openToken"
          @cancel="resetToken"
        >
          <div class="range-row input-btn-row" style="width: 100%">
            <el-input
              v-model="af.token"
              type="password"
              autocomplete="new-password"
              show-password
              placeholder="输入自定义 Token 或点击右侧生成"
              clearable
            />
            <el-button @click="genToken">生成随机 Token</el-button>
            <el-button :disabled="!af.token" @click="copyToken">复制</el-button>
          </div>
          <div class="range-row" style="width: 100%">
            <el-button type="primary" size="small" :loading="saving" @click="save">保存</el-button>
            <el-button v-if="isConfigured" size="small" @click="cancel">取消</el-button>
          </div>
        </SecretConfig>
        <div v-if="f.api_token" class="mt8" style="width: 100%">
          <el-button type="danger" plain size="small" :loading="disabling" @click="disableApi">
            关闭对外 API
          </el-button>
        </div>
        <div class="tip-box mt8" style="width: 100%">
          未配置时对外 API 处于关闭状态。开启后调用方需在请求头携带 <code>X-API-Token</code> 访问 <code>/api/ext/v1/*</code> 接口。
        </div>
      </el-form-item>
    </div>
  </div>
</template>

<script setup>
import { reactive, ref } from 'vue'
import { ElMessage } from 'element-plus'
import { api, errMsg, SECRET_MASK } from '../../api'
import { alertWarning, confirmAction } from '../../composables/confirmDialog'
import { copyText } from '../files/clipboardUtils'
import SecretConfig from '../SecretConfig.vue'

const props = defineProps({
  f: {
    type: Object,
    required: true,
  },
})

const emit = defineEmits(['sync-f'])

const af = reactive({ token: '' })
const disabling = ref(false)

const openToken = () => {
  af.token = ''
}

const resetToken = () => {
  af.token = ''
}

const genToken = async () => {
  if (props.f.api_token && !await confirmAction({
    title: '确认重新生成 API Token？',
    message: '保存后将覆盖当前已配置的 Token，旧 Token 立即失效，外部调用方需同步更新。',
    confirmText: '重新生成',
    danger: true,
  })) return
  const bytes = new Uint8Array(16)
  crypto.getRandomValues(bytes)
  af.token = Array.from(bytes, (b) => b.toString(16).padStart(2, '0')).join('')
  ElMessage.success('已生成随机 Token，点击下方「保存」后生效')
}

const copyToken = async () => {
  const val = String(af.token || '').trim()
  if (!val) return
  await copyText(val)
}

const saveToken = async () => {
  const val = String(af.token || '').trim()
  if (!val) {
    await alertWarning({
      title: '请输入 API Token',
      message: props.f.api_token
        ? 'API Token 不能为空；如需关闭对外 API，请点击下方的「关闭对外 API」按钮。'
        : '请先输入自定义 Token 或点击「生成随机 Token」后再保存。',
    })
    throw new Error('invalid')
  }
  try {
    await api.put('/api/settings', { api_token: val })
    emit('sync-f', { api_token: SECRET_MASK })
    af.token = ''
    ElMessage.success('API Token 已保存（不回显）')
  } catch (e) {
    ElMessage.error(errMsg(e))
    throw e
  }
}

const disableApi = async () => {
  if (!await confirmAction({
    title: '关闭对外 API？',
    message: '将清空当前 API Token，外部调用方将无法继续访问 /api/ext/v1/* 接口。',
    confirmText: '确认关闭',
    danger: true,
  })) return
  disabling.value = true
  try {
    await api.put('/api/settings', { api_token: '' })
    emit('sync-f', { api_token: '' })
    af.token = ''
    ElMessage.success('已关闭对外 API')
  } catch (e) {
    ElMessage.error(errMsg(e))
  } finally {
    disabling.value = false
  }
}
</script>
