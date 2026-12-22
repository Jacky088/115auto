<template>
  <el-card shadow="never">
    <template #header>
      <div class="pan-card-head">
        <b>115 网盘</b>
        <span class="pan-scope">
          <el-tag v-if="currentAccount" size="small" effect="plain">当前工作区 · {{ currentAccount.name }}</el-tag>
          <el-tooltip placement="top" effect="dark" content="此处展示的登录态、账号名与容量仅属于当前工作区；切换顶部工作区后，本卡片会同步切换为对应工作区的 115 账号，互不影响。">
            <el-icon class="info-tip-icon" :size="14" tabindex="0"><InfoFilled /></el-icon>
          </el-tooltip>
        </span>
      </div>
    </template>

    <div v-if="!pageLoading && status.login === false" class="tip-box is-warn" style="margin-bottom: 12px">
      <span>当前工作区「<strong>{{ currentAccount?.name || '默认账户' }}</strong>」尚未绑定 115 登录态。请直接在本卡片下方「扫码登录」或「手动导入 Cookie」——此登录态只属于本工作区，不会影响其他工作区已绑定的账号。</span>
    </div>

    <el-descriptions :column="1" border size="small">
      <el-descriptions-item label="登录状态">
        <div class="status-cell">
          <el-tag v-if="status.login === true" type="success" size="small">有效</el-tag>
          <el-tag v-else-if="status.login === false" type="danger" size="small">未登录 / 失效</el-tag>
          <el-tag v-else type="info" size="small">待检测</el-tag>
          <span v-if="status.latency_ms !== undefined && status.latency_ms !== null" class="status-meta-tip">
            · 延迟 <b>{{ status.latency_ms }}ms</b>
          </span>
          <span v-if="status.checked_at" class="status-meta-tip">
            （检测于 {{ fmtClock(status.checked_at) }}）
          </span>
        </div>
      </el-descriptions-item>
      <el-descriptions-item label="账号">{{ status.name || '-' }}</el-descriptions-item>
      <el-descriptions-item label="说明">使用 Cookie 维持登录，并按「系统设置 → 风控管理」自动检测有效性。国内推荐扫码登录，海外服务器建议「手动导入 Cookie」。</el-descriptions-item>
    </el-descriptions>

    <div class="btn-row" style="margin-top: 14px">
      <el-tooltip
        :content="isDefinitelyUnbound ? '使用 115 App 扫码绑定当前工作区' : '重新扫码会覆盖当前工作区已绑定的 Cookie'"
        placement="top"
        effect="dark"
      >
        <el-button type="primary" :loading="openingQr" @click="openQr">扫码登录 / 重新登录</el-button>
      </el-tooltip>
      <el-button @click="openCookieImport">手动导入 Cookie</el-button>
      <el-button
        :loading="refreshing"
        :disabled="cooldown > 0"
        @click="refresh115Status"
      >
        {{ cooldown > 0 ? `已刷新 (${cooldown}s)` : '刷新状态' }}
      </el-button>
    </div>

    <!-- 115 扫码对话框 -->
    <el-dialog v-model="qrVisible" title="115 扫码登录" :width="'min(380px, calc(100vw - 36px))'" align-center destroy-on-close @close="stopQrPoll">
      <div style="text-align: center; min-height: 220px">
        <template v-if="qr.svg">
          <!-- 后端生成的 SVG 改用 data URI 承载：不再以 v-html 直插外部接口数据 -->
          <div class="qr-box" role="button" tabindex="0" aria-label="刷新 115 登录二维码"
               @click="createQr" @keydown.enter="createQr" @keydown.space.prevent="createQr">
            <img :src="qrSvgUrl" alt="115 登录二维码">
          </div>
          <p v-if="qr.err" class="qr-err">❌ {{ qr.err }}</p>
          <p v-else-if="qr.scanned" style="color: var(--el-color-success); margin: 4px">✅ 已扫描，请在手机上确认</p>
          <p v-else style="color: var(--text-muted); font-size: var(--fs-caption)">请用 115 App 扫码，点击二维码可刷新</p>
        </template>
        <el-button v-else type="primary" :loading="qr.loading" @click="createQr">生成二维码</el-button>
      </div>
      <div v-if="qr.err" style="text-align: center">
        <el-button text type="primary" @click="cookieVisible = true; qrVisible = false">
          扫码被风控？改用手动导入 Cookie →
        </el-button>
      </div>
    </el-dialog>

    <!-- 手动导入 Cookie -->
    <CookieImportDialog v-model="cookieVisible" @success="emit('auth-updated')" />
  </el-card>
</template>

<script setup>
import { computed, onUnmounted, reactive, ref } from 'vue'
import { ElMessage } from 'element-plus'
import { InfoFilled } from '@element-plus/icons-vue'
import { api, errMsg, fmtClock, saveOk } from '../../api'
import { confirmAction } from '../../composables/confirmDialog'
import { useCooldown } from '../../composables/useCooldown'
import { useAccountStore } from '../../composables/accountStore'
import CookieImportDialog from '../CookieImportDialog.vue'

const props = defineProps({
  status: { type: Object, default: () => ({}) },
  pageLoading: { type: Boolean, default: false },
})

const emit = defineEmits(['updated', 'auth-updated'])

const { currentAccount } = useAccountStore()
const refreshing = ref(false)
const { cooldown, startCooldown } = useCooldown(5)

const qrVisible = ref(false)
const openingQr = ref(false)
const cookieVisible = ref(false)
const qr = reactive({ loading: false, svg: '', token: null, app: '', scanned: false, err: '' })
let pollSeq = 0   // 轮询会话号：关闭弹窗/重新生成二维码时 +1 使旧循环退出
let pollErrCount = 0
const MAX_POLL_ERRORS = 10

const sleep = (ms) => new Promise((r) => setTimeout(r, ms))
const stopQrPoll = () => {
  pollSeq += 1
  qr.token = null
  qr.app = ''
  qr.err = ''
  qr.scanned = false
  qr.loading = false
}

const qrSvgUrl = computed(() => (qr.svg ? 'data:image/svg+xml;charset=utf-8,' + encodeURIComponent(qr.svg) : ''))

// 仅当明确判定为「未绑定且无历史账号名」时才免确认；状态未知/检测失败/已绑定一律二次确认防误覆盖
const isDefinitelyUnbound = computed(() => (
  props.status?.login === false
  && !props.status?.name
  && currentAccount.value?.cookie_ok === false
))

const confirmRebind115 = async (action) => {
  if (isDefinitelyUnbound.value) return true
  const uncertainHint = props.status?.login !== true
    ? '当前登录状态尚未确认（可能已绑定有效 Cookie），'
    : ''
  return await confirmAction({
    title: `确认覆盖工作区「${currentAccount.value?.name || '默认账户'}」的 115 登录态？`,
    message: `${uncertainHint}${action}会覆盖当前工作区已绑定的账号${props.status?.name ? `（${props.status.name}）` : ''}，原 Cookie 将立即失效。若要登录的是其他工作区的账号，请先切换顶部工作区，避免覆盖本工作区账号。`,
    confirmText: '继续覆盖',
    danger: true,
  })
}

const refresh115Status = async () => {
  if (refreshing.value || cooldown.value > 0) return
  refreshing.value = true
  try {
    const { data } = await api.get('/api/account/115/status?force=1')
    emit('updated', data)
    startCooldown(5)
    const lat = data.latency_ms !== undefined && data.latency_ms !== null ? `（耗时 ${data.latency_ms}ms）` : ''
    if (data.login === true) {
      saveOk(`115 账号状态有效${lat}`)
    } else if (data.login === false) {
      ElMessage.warning(`115 未登录或 Cookie 已失效${lat}`)
    } else {
      ElMessage.info(`暂无法确认 115 登录状态${data.err ? '：' + data.err : ''}${lat}`)
    }
  } catch (e) {
    ElMessage.error(errMsg(e))
  } finally {
    refreshing.value = false
  }
}

const openCookieImport = async () => {
  if (!await confirmRebind115('手动导入 Cookie')) return
  cookieVisible.value = true
}

const openQr = async () => {
  if (openingQr.value) return
  openingQr.value = true
  try {
    if (!await confirmRebind115('重新扫码登录')) return
    qrVisible.value = true
    qr.svg = ''
    createQr()
  } finally {
    openingQr.value = false
  }
}

const createQr = async () => {
  const my = ++pollSeq
  qr.loading = true
  qr.scanned = false
  qr.svg = ''
  qr.token = null
  qr.app = ''
  qr.err = ''
  pollErrCount = 0
  try {
    const { data } = await api.post('/api/account/115/qrcode')
    if (my !== pollSeq) return
    qr.svg = data.qr_svg
    qr.token = data.token
    qr.app = data.app
    pollLoop(my)
  } catch (e) {
    if (my !== pollSeq) return
    const msg = errMsg(e)
    qr.err = msg
    ElMessage.error(msg)
  } finally {
    if (my === pollSeq) qr.loading = false
  }
}

const pollLoop = async (my) => {
  while (my === pollSeq && qr.token) {
    try {
      const { data } = await api.post('/api/account/115/qrcode/poll',
        { token: qr.token, app: qr.app }, { timeout: 45000 })
      if (my !== pollSeq) return
      pollErrCount = 0
      if (data.status === 1) qr.scanned = true
      if (data.status === 2) {
        if (data.ok) {
          ElMessage.success('115 登录成功')
          qrVisible.value = false
          emit('auth-updated')
        } else {
          qr.err = data.error || '获取 Cookie 失败，请点击二维码刷新重试'
        }
        return
      }
      if (data.status < 0) {
        qr.svg = ''
        qr.err = data.error || '二维码已过期，请点击重新生成'
        return
      }
    } catch (e) {
      if (my !== pollSeq) return
      pollErrCount += 1
      if (pollErrCount === 3) {
        ElMessage.warning('登录状态查询失败：' + errMsg(e) + '（将继续自动重试）')
      }
      if (pollErrCount >= MAX_POLL_ERRORS) {
        qr.svg = ''
        qr.err = '连续查询失败次数过多，已停止轮询，请点击重新生成二维码'
        return
      }
      await sleep(3000)
      continue
    }
    await sleep(500)
  }
}

onUnmounted(stopQrPoll)
</script>

<style scoped>
.pan-card-head { display: flex; align-items: center; justify-content: space-between; gap: 8px; flex-wrap: wrap; }
.pan-scope { display: inline-flex; align-items: center; gap: 4px; min-width: 0; max-width: 100%; }
.qr-box { width: 200px; margin: 0 auto; cursor: pointer; background: #fff; padding: 8px; border-radius: 8px; }
.qr-box :deep(svg), .qr-box img { width: 100%; height: auto; display: block; }
.qr-err { color: var(--el-color-danger, #ef4444); font-size: var(--fs-body); margin: 4px; }
.status-cell { display: inline-flex; align-items: center; flex-wrap: wrap; gap: 6px; }
.status-meta-tip { font-size: var(--fs-caption); color: var(--text-muted); }
</style>
