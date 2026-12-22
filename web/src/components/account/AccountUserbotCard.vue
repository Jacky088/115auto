<template>
  <el-card shadow="never">
    <template #header><b>Telegram Userbot</b></template>
    <el-descriptions :column="1" border size="small">
      <el-descriptions-item label="配置状态">
        <el-tag :type="tg.configured ? 'success' : 'info'" size="small">
          {{ tg.configured ? '已配置' : '未配置' }}
        </el-tag>
      </el-descriptions-item>
      <el-descriptions-item label="连接状态">
        <div class="status-cell">
          <el-tag :type="tg.connected ? 'success' : 'danger'" size="small">
            {{ tg.connected ? '已连接' : '未连接' }}
          </el-tag>
          <span v-if="testResult?.latency_ms !== undefined && testResult?.latency_ms !== null" class="status-meta-tip">
            · 延迟 <b>{{ testResult.latency_ms }}ms</b>
          </span>
          <span v-if="testResult?.tested_at" class="status-meta-tip">
            （检测于 {{ fmtClock(testResult.tested_at) }}）
          </span>
        </div>
      </el-descriptions-item>
      <el-descriptions-item label="说明">用于实时监听频道（含私密频道）。建议使用小号；API ID / API Hash 从 my.telegram.org 申请</el-descriptions-item>
    </el-descriptions>

    <div class="btn-row" style="margin-top: 14px">
      <el-button type="primary" @click="loginVisible = true">登录 / 重新登录</el-button>
      <el-button
        :loading="testing"
        :disabled="cooldown > 0"
        @click="runTest"
      >
        {{ cooldown > 0 ? `已测试 (${cooldown}s)` : '测试连接与频道' }}
      </el-button>
    </div>

    <div v-if="testResult" class="tg-test">
      <el-alert v-if="!testResult.ok && testResult.err" :title="testResult.err"
                type="error" :closable="false" show-icon />
      <template v-else>
        <el-alert :title="testResult.ok ? `连接与授权正常${testResult.me ? '（' + testResult.me + '）' : ''}${testResult.channels.length ? '，已启用频道全部可访问' : ''}` : '部分频道无法访问，请检查账号是否已加入'"
                  :type="testResult.ok ? 'success' : 'warning'" :closable="false" show-icon />
        <div v-for="c in testResult.channels" :key="c.name" class="tg-ch">
          <el-icon :size="14" :class="c.ok ? 'ok' : 'bad'">
            <CircleCheckFilled v-if="c.ok" /><CircleCloseFilled v-else />
          </el-icon>
          <span class="tg-ch-name">{{ c.name }}</span>
          <span v-if="c.ok" class="tg-ch-sub">{{ c.title }}</span>
          <span v-else class="tg-ch-err">{{ c.err }}</span>
        </div>
      </template>
    </div>

    <!-- Userbot 登录对话框 -->
    <el-dialog v-model="loginVisible" title="Userbot 登录" :width="'min(480px, calc(100vw - 36px))'" align-center destroy-on-close @close="onDialogClose">
      <UserbotLogin ref="ubLoginRef" compact @update="onUbUpdate" @logged-in="onUbLoggedIn" />
    </el-dialog>
  </el-card>
</template>

<script setup>
import { ref } from 'vue'
import { ElMessage } from 'element-plus'
import { CircleCheckFilled, CircleCloseFilled } from '@element-plus/icons-vue'
import { api, errMsg, fmtClock, saveOk } from '../../api'
import { useCooldown } from '../../composables/useCooldown'
import UserbotLogin from '../UserbotLogin.vue'

defineProps({
  tg: { type: Object, default: () => ({}) },
})

const emit = defineEmits(['updated'])

const loginVisible = ref(false)
const ubLoginRef = ref(null)
const testing = ref(false)
const testResult = ref(null)
const { cooldown, startCooldown } = useCooldown(5)

const onUbUpdate = () => {
  emit('updated')
}

const onUbLoggedIn = () => {
  testResult.value = null
  loginVisible.value = false
  emit('updated')
}

const onDialogClose = () => {
  ubLoginRef.value?.clearSensitive?.()
  emit('updated')
}

const runTest = async () => {
  if (testing.value || cooldown.value > 0) return
  testing.value = true
  testResult.value = null
  try {
    const { data } = await api.post('/api/tg/userbot/test')
    testResult.value = data
    startCooldown(5)
    const lat = data.latency_ms !== undefined && data.latency_ms !== null ? `（耗时 ${data.latency_ms}ms）` : ''
    if (data.ok) {
      saveOk(`Userbot 连接测试通过${lat}`)
    } else {
      ElMessage.warning(`Userbot 连接测试未通过：${data.err || '部分频道无法访问'}${lat}`)
    }
  } catch (e) {
    testResult.value = { ok: false, err: errMsg(e) }
    ElMessage.error(errMsg(e))
  } finally {
    testing.value = false
  }
}
</script>

<style scoped>
.tg-test { margin-top: 12px; display: flex; flex-direction: column; gap: 6px; }
.tg-ch { display: flex; align-items: center; gap: 6px; font-size: var(--fs-body); }
.tg-ch .ok { color: var(--el-color-success); }
.tg-ch .bad { color: var(--el-color-danger, #ef4444); }
.tg-ch-name { font-weight: 600; }
.tg-ch-sub { color: var(--el-text-color-secondary); }
.tg-ch-err { color: var(--el-color-danger, #ef4444); font-size: var(--fs-caption); }
.status-cell { display: inline-flex; align-items: center; flex-wrap: wrap; gap: 6px; }
.status-meta-tip { font-size: var(--fs-caption); color: var(--text-muted); }
</style>
