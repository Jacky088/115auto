<template>
  <div class="account-page" v-loading="pageLoading">
    <!-- 多 115 账户池管理 -->
    <AccountPoolCard @switched="load" @login-requested="focusLoginCard" />

    <!-- 顶部账户卡片：115 网盘 与 Telegram Userbot -->
    <div class="account-grid page-card">
      <!-- 115 -->
      <el-card shadow="never">
        <template #header>
          <div style="display: flex; align-items: center; justify-content: space-between; gap: 8px">
            <b>115 网盘</b>
            <span class="pan-scope">
              <el-tag v-if="currentAccount" size="small" effect="plain">当前工作区 · {{ currentAccount.name }}</el-tag>
              <el-tooltip placement="top" effect="dark" content="此处展示的登录态、账号名与容量仅属于当前工作区；切换顶部工作区后，本卡片会同步切换为对应工作区的 115 账号，互不影响。">
                <el-icon class="info-tip-icon" :size="14" tabindex="0"><InfoFilled /></el-icon>
              </el-tooltip>
            </span>
          </div>
        </template>
        <div v-if="!pageLoading && s115.login === false" class="tip-box is-warn" style="margin-bottom: 12px">
          <span>当前工作区「<strong>{{ currentAccount?.name || '默认账户' }}</strong>」尚未绑定 115 登录态。请直接在本卡片下方「扫码登录」或「手动导入 Cookie」——此登录态只属于本工作区，不会影响其他工作区已绑定的账号。</span>
        </div>
        <el-descriptions :column="1" border size="small">
          <el-descriptions-item label="登录状态">
            <div class="status-cell">
              <el-tag v-if="s115.login" type="success" size="small">有效</el-tag>
              <el-tag v-else type="danger" size="small">未登录 / 失效</el-tag>
              <span v-if="s115.latency_ms !== undefined && s115.latency_ms !== null" class="status-meta-tip">
                · 延迟 <b>{{ s115.latency_ms }}ms</b>
              </span>
              <span v-if="s115.checked_at" class="status-meta-tip">
                （检测于 {{ fmtClock(s115.checked_at) }}）
              </span>
            </div>
          </el-descriptions-item>
          <el-descriptions-item label="账号">{{ s115.name || '-' }}</el-descriptions-item>
          <el-descriptions-item label="说明">使用 Cookie 维持登录，并按「系统设置 → 风控管理」自动检测有效性。国内推荐扫码登录，海外服务器建议「手动导入 Cookie」。</el-descriptions-item>
        </el-descriptions>
        <div class="btn-row" style="margin-top: 14px">
          <el-tooltip content="重新扫码会覆盖当前工作区已绑定的 Cookie" placement="top" effect="dark">
            <el-button type="primary" @click="openQr">扫码登录 / 重新登录</el-button>
          </el-tooltip>
          <el-button @click="openCookieImport">手动导入 Cookie</el-button>
          <el-button
            :loading="s115Refreshing"
            :disabled="s115Cooldown > 0"
            @click="refresh115Status"
          >
            {{ s115Cooldown > 0 ? `已刷新 (${s115Cooldown}s)` : '刷新状态' }}
          </el-button>
        </div>
      </el-card>

      <!-- TG Userbot -->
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
              <span v-if="tgTestResult?.latency_ms !== undefined && tgTestResult?.latency_ms !== null" class="status-meta-tip">
                · 延迟 <b>{{ tgTestResult.latency_ms }}ms</b>
              </span>
              <span v-if="tgTestResult?.tested_at" class="status-meta-tip">
                （检测于 {{ fmtClock(tgTestResult.tested_at) }}）
              </span>
            </div>
          </el-descriptions-item>
          <el-descriptions-item label="说明">用于实时监听频道（含私密频道）。建议使用小号；API ID / API Hash 从 my.telegram.org 申请</el-descriptions-item>
        </el-descriptions>
        <div class="btn-row" style="margin-top: 14px">
          <el-button type="primary" @click="tgVisible = true">登录 / 重新登录</el-button>
          <el-button
            :loading="tgTesting"
            :disabled="tgCooldown > 0"
            @click="runTgTest"
          >
            {{ tgCooldown > 0 ? `已测试 (${tgCooldown}s)` : '测试连接与频道' }}
          </el-button>
        </div>
        <div v-if="tgTestResult" class="tg-test">
          <el-alert v-if="!tgTestResult.ok && tgTestResult.err" :title="tgTestResult.err"
                    type="error" :closable="false" show-icon />
          <template v-else>
            <el-alert :title="tgTestResult.ok ? `连接与授权正常${tgTestResult.me ? '（' + tgTestResult.me + '）' : ''}${tgTestResult.channels.length ? '，已启用频道全部可访问' : ''}` : '部分频道无法访问，请检查账号是否已加入'"
                      :type="tgTestResult.ok ? 'success' : 'warning'" :closable="false" show-icon />
            <div v-for="c in tgTestResult.channels" :key="c.name" class="tg-ch">
              <el-icon :size="14" :class="c.ok ? 'ok' : 'bad'">
                <CircleCheckFilled v-if="c.ok" /><CircleCloseFilled v-else />
              </el-icon>
              <span class="tg-ch-name">{{ c.name }}</span>
              <span v-if="c.ok" class="tg-ch-sub">{{ c.title }}</span>
              <span v-else class="tg-ch-err">{{ c.err }}</span>
            </div>
          </template>
        </div>
      </el-card>
    </div>

    <!-- Telegram 监控频道（原频道管理并入） -->
    <el-card shadow="never" class="page-card" style="margin-top: 16px">
      <template #header>
        <div class="toolbar" style="margin-bottom: 0">
          <div style="display: flex; align-items: center; gap: 8px">
            <b>Telegram 监控频道</b>
            <el-tag size="small" class="count-tag">共 {{ channels.length }} 个频道</el-tag>
          </div>
          <el-button type="primary" @click="addVisible = true">
            <el-icon><Plus /></el-icon>
            <span>添加频道</span>
          </el-button>
        </div>
      </template>
      <el-table :data="channels">
        <template #empty>
          <el-empty :image-size="60" description="还没有监控频道，点击右上角「添加频道」开始添加" />
        </template>
        <el-table-column prop="name" label="频道" min-width="160">
          <template #default="{ row }"><span class="mono">@{{ row.name }}</span></template>
        </el-table-column>
        <el-table-column prop="type" label="接入方式" width="200">
          <template #default="{ row }">
            <el-tooltip
              :disabled="!!row.enabled"
              content="频道已停用，请先开启「启用」开关"
              placement="top"
            >
              <span>
                <el-select :model-value="row.type" style="width: 172px"
                           :disabled="!row.enabled"
                           @change="(v) => changeType(row, v)">
                  <el-option label="网页轮询" value="polling" />
                  <el-option :label="ubConnected ? 'Userbot' : 'Userbot（未登录）'" value="userbot"
                             :disabled="!ubConnected" />
                </el-select>
              </span>
            </el-tooltip>
          </template>
        </el-table-column>
        <el-table-column prop="msg_count" label="消息数" width="90" />
        <el-table-column prop="last_fetch_at" label="最近抓取" width="160">
          <template #default="{ row }">{{ row.last_fetch_at ? fmtTime(row.last_fetch_at) : '-' }}</template>
        </el-table-column>
        <el-table-column label="抓取健康" width="130">
          <template #default="{ row }">
            <span v-if="row.fail_count > 0" class="health-bad">连续失败 {{ row.fail_count }} 轮</span>
            <span v-else class="health-ok">抓取正常</span>
          </template>
        </el-table-column>
        <el-table-column prop="enabled" label="启用" width="80">
          <template #default="{ row }">
            <el-switch :model-value="!!row.enabled" @change="(v) => toggle(row, v)" />
          </template>
        </el-table-column>
        <el-table-column label="仅订阅" width="100">
          <template #header>
            <span class="info-tip-label">
              <span>仅订阅</span>
              <el-tooltip
                content="开启后该频道只转存命中订阅关键词的内容；关闭则全盘转存。每个频道独立设置"
                placement="top"
                effect="dark"
              >
                <el-icon class="info-tip-icon" :size="14" tabindex="0"><InfoFilled /></el-icon>
              </el-tooltip>
            </span>
          </template>
          <template #default="{ row }">
            <el-tooltip
              :disabled="!!row.enabled"
              content="频道已停用，请先开启「启用」开关"
              placement="top"
            >
              <span>
                <el-switch :model-value="!!row.sub_only" :disabled="!row.enabled" @change="(v) => toggleSubOnly(row, v)" />
              </span>
            </el-tooltip>
          </template>
        </el-table-column>
        <el-table-column label="操作" width="220" fixed="right">
          <template #default="{ row }">
            <div class="table-actions">
              <el-button type="primary" text @click="preview(row)">预览</el-button>
              <el-button type="warning" text @click="reset(row)">重置进度</el-button>
              <el-button type="danger" text @click="del(row)">删除</el-button>
            </div>
          </template>
        </el-table-column>
      </el-table>
    </el-card>

    <!-- 115 扫码对话框 -->
    <el-dialog v-model="qrVisible" title="115 扫码登录" :width="'min(380px, calc(100vw - 36px))'" align-center @close="stopQrPoll">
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
    <CookieImportDialog v-model="cookieVisible" @success="on115AuthUpdated" />

    <!-- Userbot 登录对话框 -->
    <el-dialog v-model="tgVisible" title="Userbot 登录" :width="'min(480px, calc(100vw - 36px))'" align-center @close="load">
      <UserbotLogin compact @update="load" />
    </el-dialog>

    <!-- 添加频道对话框 -->
    <el-dialog v-model="addVisible" title="添加监控频道" :width="'min(460px, calc(100vw - 36px))'" align-center
               @close="addForm.name = ''; addForm.type = 'polling'; addForm.subOnly = null">
      <el-form label-width="96px">
        <el-form-item label="频道">
          <el-input v-model="addForm.name" placeholder="@channel_name 或 https://t.me/s/xxx" />
        </el-form-item>
        <el-form-item label="接入方式">
          <el-radio-group v-model="addForm.type">
            <el-radio value="polling">网页轮询</el-radio>
            <el-radio value="userbot" :disabled="!ubConnected">Userbot{{ ubConnected ? '' : '（未连接）' }}</el-radio>
          </el-radio-group>
        </el-form-item>
        <el-form-item label="订阅模式">
          <div style="width: 100%">
            <el-radio-group v-model="addForm.subOnly">
              <el-radio :value="false">全盘转存</el-radio>
              <el-radio :value="true">仅订阅</el-radio>
            </el-radio-group>
            <div class="tip" style="margin-top: 4px">
              全盘转存：转存该频道全部资源；仅订阅：仅转存命中订阅关键词的内容。
            </div>
            <div v-if="addForm.subOnly === null" class="warn-text" style="font-size: var(--fs-caption); margin-top: 4px">
              ⚠️ 请先选择订阅模式
            </div>
          </div>
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="addVisible = false">取消</el-button>
        <el-button type="primary" :loading="adding" :disabled="addForm.subOnly === null"
                   @click="add">确定</el-button>
      </template>
    </el-dialog>

    <!-- 消息预览抽屉 -->
    <el-drawer v-model="previewVisible" :title="`@${previewCh} 最近消息`" :size="drawerSize">
      <el-empty v-if="!previewMsgs.length" description="暂无抓取到的消息" />
      <div v-for="m in previewMsgs" :key="m.message_id" class="msg-item">
        <div class="msg-head">
          <span class="mono">#{{ m.message_id }}</span>
          <div class="msg-head-right">
            <el-tag size="small" :type="m.transfer_status ? statusTagType(m.transfer_status) : 'info'">
              {{ m.transfer_status ? statusLabel[m.transfer_status] : '未转存' }}
            </el-tag>
            <el-button size="small" type="primary" plain :loading="transferingId === m.message_id"
                       @click="transferMsg(m)">转存此消息</el-button>
          </div>
        </div>
        <div class="msg-body" v-html="highlightLinks(m.text)"></div>
      </div>
    </el-drawer>
  </div>
</template>

<script setup>
import { computed, nextTick, onMounted, onUnmounted, reactive, ref } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { Plus, CircleCheckFilled, CircleCloseFilled, InfoFilled } from '@element-plus/icons-vue'
import { api, errMsg, fmtClock, fmtTime, highlightLinks, saveOk, statusLabel, statusTagType } from '../api'
import { alertWarning, confirmAction } from '../composables/confirmDialog'
import { useCooldown } from '../composables/useCooldown'
import { useAccountStore } from '../composables/accountStore'
import AccountPoolCard from '../components/settings/AccountPoolCard.vue'
import CookieImportDialog from '../components/CookieImportDialog.vue'
import UserbotLogin from '../components/UserbotLogin.vue'

// ---------- 115 与 Userbot 账号状态 ----------
const s115 = ref({})
const s115Refreshing = ref(false)
const { cooldown: s115Cooldown, startCooldown: startS115Cooldown } = useCooldown(5)

const tg = ref({})
const qrVisible = ref(false)
const cookieVisible = ref(false)
const qr = reactive({ loading: false, svg: '', token: null, app: '', scanned: false, err: '' })
let pollSeq = 0   // 轮询会话号：关闭弹窗/重新生成二维码时 +1 使旧循环退出
let pollErrCount = 0

const sleep = (ms) => new Promise((r) => setTimeout(r, ms))
const stopQrPoll = () => { pollSeq++ }

const refresh115Status = async () => {
  if (s115Refreshing.value || s115Cooldown.value > 0) return
  s115Refreshing.value = true
  try {
    const { data } = await api.get('/api/account/115/status?force=1')
    s115.value = data
    startS115Cooldown(5)
    const lat = data.latency_ms !== undefined && data.latency_ms !== null ? `（耗时 ${data.latency_ms}ms）` : ''
    if (data.login) {
      saveOk(`115 账号状态有效${lat}`)
    } else {
      ElMessage.warning(`115 未登录或 Cookie 已失效${lat}`)
    }
  } catch (e) {
    ElMessage.error(errMsg(e))
  } finally {
    s115Refreshing.value = false
  }
}

// ---------- 频道管理状态与逻辑 ----------
const channels = ref([])
const addVisible = ref(false)
const addForm = reactive({ name: '', type: 'polling', subOnly: null })
const previewVisible = ref(false)
const previewCh = ref('')
const previewChId = ref('')
const previewMsgs = ref([])
const transferingId = ref('')
const drawerSize = ref(window.innerWidth <= 768 ? '94%' : '600px')
const onRz = () => { drawerSize.value = window.innerWidth <= 768 ? '94%' : '600px' }

const ubConnected = computed(() => !!tg.value.connected)

const { currentAccount, loadAccounts } = useAccountStore()
const on115AuthUpdated = async () => {
  await Promise.allSettled([load(), loadAccounts()])
}

// 从工作区列表点「切换并登录」后，把视线引导到当前工作区的 115 登录卡片
const focusLoginCard = () => {
  nextTick(() => {
    document.querySelector('.account-grid')?.scrollIntoView({ behavior: 'smooth', block: 'start' })
  })
}

// 当前工作区已绑定登录态时，重新扫码/导入会覆盖原账号：必须明确确认并点明工作区
const confirmRebind115 = async (action) => {
  if (!s115.value.login) return true
  return await confirmAction({
    title: `确认覆盖工作区「${currentAccount.value?.name || '默认账户'}」的 115 登录态？`,
    message: `${action}会覆盖当前工作区已绑定的账号${s115.value.name ? `（${s115.value.name}）` : ''}，原 Cookie 将立即失效。若要登录的是其他工作区的账号，请先切换顶部工作区，避免覆盖本工作区账号。`,
    confirmText: '继续覆盖',
    danger: true,
  })
}

const openCookieImport = async () => {
  if (!await confirmRebind115('手动导入 Cookie')) return
  cookieVisible.value = true
}

const pageLoading = ref(true)
const load = async () => {
  // 各面板独立结算并先到先渲染：防止 115 状态检测慢/失败时拖垮或隐藏 TG 频道列表
  try {
    await Promise.allSettled([
      api.get('/api/account/115/status').then((res) => { s115.value = res.data }).catch(() => {}),
      api.get('/api/tg/userbot/status').then((res) => { tg.value = res.data }).catch(() => {}),
      api.get('/api/channels').then((res) => { channels.value = res.data }).catch(() => {}),
    ])
    loadAccounts().catch(() => {})
  } finally {
    pageLoading.value = false
  }
}

const loadChannels = async () => {
  try {
    channels.value = (await api.get('/api/channels')).data
  } catch (e) {
    ElMessage.error(errMsg(e))
  }
}

// ---- 115 QR ----
const openQr = async () => {
  if (!await confirmRebind115('重新扫码登录')) return
  qrVisible.value = true
  qr.svg = ''
  createQr()
}
// SVG → data URI（encodeURIComponent 兼容任意字符）：供 <img> 展示，替代 v-html 直插
const qrSvgUrl = computed(() => qr.svg ? 'data:image/svg+xml;charset=utf-8,' + encodeURIComponent(qr.svg) : '')
const createQr = async () => {
  const my = ++pollSeq
  qr.loading = true
  qr.scanned = false
  qr.svg = ''
  qr.err = ''
  pollErrCount = 0
  try {
    const { data } = await api.post('/api/account/115/qrcode')
    if (my !== pollSeq) return
    qr.svg = data.qr_svg
    qr.token = data.token
    qr.app = data.app
    pollLoop(my)
  } catch (e) { ElMessage.error(errMsg(e)) } finally { qr.loading = false }
}

const pollLoop = async (my) => {
  while (my === pollSeq && qr.token) {
    try {
      const { data } = await api.post('/api/account/115/qrcode/poll',
        { token: qr.token, app: qr.app }, { timeout: 45000 })
      if (my !== pollSeq) return
      if (data.status === 1) qr.scanned = true
      if (data.status === 2) {
        if (data.ok) {
          ElMessage.success('115 登录成功')
          qrVisible.value = false
          on115AuthUpdated()
        } else {
          qr.err = data.error || '获取 Cookie 失败，请点击二维码刷新重试'
        }
        return
      }
      if (data.status < 0) {
        qr.svg = ''
        qr.err = '二维码已过期，请点击重新生成'
        return
      }
    } catch (e) {
      if (my !== pollSeq) return
      if (++pollErrCount === 3) {
        ElMessage.warning('登录状态查询失败：' + errMsg(e) + '（将继续自动重试）')
      }
      await sleep(3000)
      continue
    }
    await sleep(500)
  }
}

// ---- TG userbot ----
const tgVisible = ref(false)
const tgTesting = ref(false)
const tgTestResult = ref(null)
const { cooldown: tgCooldown, startCooldown: startTgCooldown } = useCooldown(5)

const runTgTest = async () => {
  if (tgTesting.value || tgCooldown.value > 0) return
  tgTesting.value = true
  tgTestResult.value = null
  try {
    const { data } = await api.post('/api/tg/userbot/test')
    tgTestResult.value = data
    startTgCooldown(5)
    const lat = data.latency_ms !== undefined && data.latency_ms !== null ? `（耗时 ${data.latency_ms}ms）` : ''
    if (data.ok) {
      saveOk(`Userbot 连接测试通过${lat}`)
    } else {
      ElMessage.warning(`Userbot 连接测试未通过：${data.err || '部分频道无法访问'}${lat}`)
    }
  } catch (e) {
    tgTestResult.value = { ok: false, err: errMsg(e) }
    ElMessage.error(errMsg(e))
  } finally {
    tgTesting.value = false
  }
}

// ---- 频道增删改查操作 ----
const adding = ref(false)
const add = async () => {
  if (adding.value) return
  if (!addForm.name.trim()) { alertWarning({ title: '请完善输入', message: '请输入频道用户名或私有频道 ID' }); return }
  if (addForm.subOnly === null) { alertWarning({ title: '请选择订阅模式', message: '请先选择订阅模式（全盘转存 / 仅订阅）' }); return }
  adding.value = true
  try {
    const { data } = await api.post('/api/channels', {
      name: addForm.name,
      type: addForm.type,
      sub_only: addForm.subOnly,
    })
    ElMessage.success(data.title ? `已添加 @${data.name}（${data.title}）` : `已添加 @${data.name}`)
    addVisible.value = false
    addForm.name = ''
    addForm.subOnly = null
    loadChannels()
  } catch (e) { ElMessage.error(errMsg(e)) }
  finally { adding.value = false }
}

const toggle = async (row, v) => {
  const isEn = v ? 1 : 0
  const oldSubOnly = row.sub_only
  try {
    if (!isEn) {
      await api.put(`/api/channels/${row.id}`, { enabled: 0, sub_only: 0 })
      row.enabled = 0
      row.sub_only = 0
    } else {
      await api.put(`/api/channels/${row.id}`, { enabled: 1 })
      row.enabled = 1
    }
    ElMessage.success(isEn ? `已启用监控 @${row.name}` : `已停用监控 @${row.name}（订阅模式已自动联动关闭）`)
  } catch (e) {
    row.enabled = v ? 0 : 1
    if (!isEn) row.sub_only = oldSubOnly
    ElMessage.error(errMsg(e))
  }
}

const toggleSubOnly = async (row, v) => {
  try {
    await api.put(`/api/channels/${row.id}`, { sub_only: !!v })
    row.sub_only = v ? 1 : 0
    ElMessage.success(v
      ? `@${row.name} 已开启「仅订阅」：只转存命中订阅关键词的内容`
      : `@${row.name} 已关闭「仅订阅」：全盘转存`)
  } catch (e) {
    row.sub_only = v ? 0 : 1
    ElMessage.error(errMsg(e))
  }
}

const changeType = async (row, v) => {
  const old = row.type
  if (v === 'userbot') {
    if (!ubConnected.value) {
      alertWarning({
        title: 'Userbot 未登录',
        message: '尚未登录 Telegram Userbot，无法使用 Userbot 接入方式，已回退到「网页轮询」。如需实时监听私密频道，请先在上方完成 Userbot 登录，再修改接入方式。',
      })
      row.type = old
      return
    }
  }
  try {
    await api.put(`/api/channels/${row.id}`, { type: v })
    row.type = v
    const label = { polling: '网页轮询', userbot: 'Userbot' }
    // 服务端已白名单校验频道名，这里仅作展示层纵深防御（含引号转义）
    const esc = (s) => String(s).replace(/&/g, '&amp;').replace(/</g, '&lt;')
      .replace(/>/g, '&gt;').replace(/"/g, '&quot;').replace(/'/g, '&#39;')
    ElMessageBox.alert(
      `已将 @${esc(row.name)} 改为「${label[v]}」。<br/><br/>` +
      `新方式将在后续轮询或实时监听中自动生效；若此前尚未在「系统设置 → 转存控制」开启对应的 Telegram 接入方式，请前往开启并重启容器。`,
      '已切换频道接入方式',
      { dangerouslyUseHTMLString: true, confirmButtonText: '知道了' },
    ).catch(() => {})
  } catch (e) {
    row.type = old
    ElMessage.error(errMsg(e))
  }
}

const reset = async (row) => {
  if (!await confirmAction({
    title: `确认重置频道 @${row.name}？`,
    message: '将清除该频道已处理与去重记录，并从最新消息重新开始抓取。',
    confirmText: '确认重置',
    danger: true,
  })) return
  try {
    const { data } = await api.post(`/api/channels/${row.id}/reset`)
    ElMessage.success(`已重置 @${row.name}：清除已处理记录，从最新消息开始抓取`)
    row.msg_count = data.msg_count ?? 0
    row.fail_count = 0
    row.last_fetch_at = null
  } catch (e) { ElMessage.error(errMsg(e)) }
}

const del = async (row) => {
  if (!await confirmAction({
    title: `确认删除频道 @${row.name}？`,
    message: '删除后将停止监控该频道，相关抓取记录一并清除。',
    confirmText: '确认删除',
    danger: true,
  })) return
  try {
    await api.delete(`/api/channels/${row.id}`)
    ElMessage.success(`已删除频道 @${row.name}`)
    loadChannels()
  } catch (e) { ElMessage.error(errMsg(e)) }
}

const preview = async (row) => {
  previewCh.value = row.name
  previewChId.value = row.id
  previewMsgs.value = []
  previewVisible.value = true
  try {
    previewMsgs.value = (await api.get(`/api/channels/${row.id}/messages`)).data
  } catch (e) { ElMessage.error(errMsg(e)) }
}

const transferMsg = async (m) => {
  if (!await confirmAction({
    title: '确认转存这条频道消息？',
    message: `将立即提取消息 #${m.message_id} 中的有效链接并加入转存队列。`,
    confirmText: '确认转存',
  })) return
  transferingId.value = m.message_id
  try {
    const { data } = await api.post(`/api/channels/${previewChId.value}/messages/${m.message_id}/transfer`)
    const queued = data.result?.queued ?? data.queued
    ElMessage.success(queued ? `已将 #${m.message_id} 的链接加入转存队列` : `该消息已处理过或无有效链接`)
    previewMsgs.value = (await api.get(`/api/channels/${previewChId.value}/messages`)).data
  } catch (e) { ElMessage.error(errMsg(e)) } finally { transferingId.value = '' }
}

onMounted(() => {
  load()
  window.addEventListener('resize', onRz)
})

onUnmounted(() => {
  stopQrPoll()
  window.removeEventListener('resize', onRz)
})
</script>

<style scoped>
.account-grid { display: grid; grid-template-columns: 1fr 1fr; gap: 16px; align-items: stretch; }
.pan-scope { display: inline-flex; align-items: center; gap: 4px; min-width: 0; }
@media (max-width: 1100px) { .account-grid { grid-template-columns: 1fr; } }
/* 两张卡片撑满等高，视觉对齐 */
.account-grid > .el-card { height: 100%; }
/* 标签不换行（如「登录状态」），内容列自适应 */
.account-grid :deep(.el-descriptions__label) { white-space: nowrap; }
.qr-box { width: 200px; margin: 0 auto; cursor: pointer; background: #fff; padding: 8px; border-radius: 8px; }
.qr-box :deep(svg), .qr-box img { width: 100%; height: auto; display: block; }
.qr-err { color: var(--el-color-danger, #ef4444); font-size: var(--fs-body); margin: 4px; }
.tg-test { margin-top: 12px; display: flex; flex-direction: column; gap: 6px; }
.tg-ch { display: flex; align-items: center; gap: 6px; font-size: var(--fs-body); }
.tg-ch .ok { color: var(--el-color-success); }
.tg-ch .bad { color: var(--el-color-danger, #ef4444); }
.tg-ch-name { font-weight: 600; }
.tg-ch-sub { color: var(--el-text-color-secondary); }
.tg-ch-err { color: var(--el-color-danger, #ef4444); font-size: var(--fs-caption); }

.status-cell { display: inline-flex; align-items: center; flex-wrap: wrap; gap: 6px; }
.status-meta-tip { font-size: var(--fs-caption); color: var(--text-muted); }

/* 消息预览卡片 */
.msg-item {
  border: 1px solid var(--saas-line); border-radius: var(--r-md); padding: 12px 14px; margin-bottom: 12px;
  background: var(--glass-bg-strong); color: var(--saas-text-main);
}
.msg-head { display: flex; justify-content: space-between; align-items: center; margin-bottom: 8px; }
.msg-head-right { display: flex; align-items: center; gap: 10px; }
.health-ok { color: #16a34a; font-size: var(--fs-caption); font-weight: 600; }
.health-bad { color: #dc2626; font-size: var(--fs-caption); font-weight: 600; }
</style>
