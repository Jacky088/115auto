<template>
  <div class="account-page" v-loading="pageLoading">
    <PageHeader
      title="账号管理"
      icon="user"
      tone="blue"
      desc="管理 115 账户、Cookie 登录状态与 Telegram 监控频道"
    />
    <div v-if="loadError" class="tip-box is-warn" style="margin-bottom: 12px; display: flex; align-items: center; justify-content: space-between; gap: 10px">
      <span>部分状态加载失败：{{ loadError }}</span>
      <el-button size="small" type="danger" plain @click="load">重试</el-button>
    </div>
    <!-- 多 115 账户池管理 -->
    <AccountPoolCard @switched="load" @login-requested="focusLoginCard" />

    <!-- 顶部账户卡片：115 网盘 与 Telegram Userbot -->
    <div class="account-grid page-card">
      <Account115Card
        :status="s115"
        :page-loading="pageLoading"
        @updated="(d) => { s115 = d }"
        @auth-updated="on115AuthUpdated"
      />
      <AccountUserbotCard :tg="tg" @updated="load" />
    </div>

    <!-- Telegram 监控频道（原频道管理并入） -->
    <el-card shadow="never" class="page-card" style="margin-top: 16px">
      <template #header>
        <div class="toolbar" style="margin-bottom: 0">
          <div style="display: flex; align-items: center; gap: 8px">
            <span class="title-with-soft"><SoftIcon name="tv" tone="blue" size="sm" /><b>Telegram 监控频道</b></span>
            <el-tag size="small" class="count-tag">共 {{ channels.length }} 个频道</el-tag>
          </div>
          <el-button type="primary" @click="addVisible = true">
            <el-icon><Plus /></el-icon>
            <span>添加频道</span>
          </el-button>
        </div>
      </template>
      <el-table :data="channels" class="pc-only-table">
        <template #empty>
          <el-empty :image-size="60" description="还没有监控频道，点击右上角「添加频道」开始添加" />
        </template>
        <el-table-column prop="name" label="频道" min-width="160">
          <template #default="{ row }">
            <div class="title-cell">
              <SoftIcon name="tv" tone="pink" size="sm" />
              <span class="mono">@{{ row.name }}</span>
            </div>
          </template>
        </el-table-column>
        <el-table-column prop="type" label="接入方式" width="200">
          <template #default="{ row }">
            <el-tooltip
              :disabled="!!row.enabled"
              content="频道已停用，请先开启「启用」开关"
              placement="top"
              effect="dark"
            >
              <span>
                <el-select :model-value="row.type" style="width: 172px"
                           :disabled="!row.enabled || isChBusy(row.id)"
                           @change="(v) => changeType(row, v)">
                  <el-option label="网页轮询" value="polling" />
                  <el-option :label="ubConnected ? 'Userbot' : 'Userbot（未连接）'" value="userbot"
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
            <el-switch :model-value="!!row.enabled" :loading="isChBusy(row.id)" :disabled="isChBusy(row.id)" @change="(v) => toggle(row, v)" />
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
              effect="dark"
            >
              <span>
                <el-switch :model-value="!!row.sub_only" :loading="isChBusy(row.id)" :disabled="!row.enabled || isChBusy(row.id)" @change="(v) => toggleSubOnly(row, v)" />
              </span>
            </el-tooltip>
          </template>
        </el-table-column>
        <el-table-column label="操作" width="188" align="center" fixed="right">
          <template #default="{ row }">
            <div class="table-actions">
              <el-button type="primary" text size="small" @click="preview(row)">预览</el-button>
              <el-button type="warning" text size="small" :disabled="isChBusy(row.id)" @click="reset(row)">重置进度</el-button>
              <el-button type="danger" text size="small" :disabled="isChBusy(row.id)" @click="del(row)">删除</el-button>
            </div>
          </template>
        </el-table-column>
      </el-table>

      <div class="mobile-card-list">
        <el-empty v-if="!channels.length" :image-size="60" description="还没有监控频道，点击右上角「添加频道」开始添加" />
        <div v-for="row in channels" :key="row.id" class="m-card-item ch-m-card">
          <div class="m-card-head ch-m-head">
            <span class="mono ch-m-name title-with-soft"><SoftIcon name="tv" tone="pink" size="sm" />@{{ row.name }}</span>
            <span :class="row.fail_count > 0 ? 'health-bad' : 'health-ok'">
              {{ row.fail_count > 0 ? `连续失败 ${row.fail_count} 轮` : '抓取正常' }}
            </span>
          </div>
          <div class="m-card-meta ch-m-meta">
            <span>消息：{{ row.msg_count }}</span>
            <span>最近：{{ row.last_fetch_at ? fmtTime(row.last_fetch_at) : '-' }}</span>
          </div>
          <div class="ch-m-controls">
            <el-select
              :model-value="row.type"
              class="ch-m-select"
              :disabled="!row.enabled || isChBusy(row.id)"
              @change="(v) => changeType(row, v)"
            >
              <el-option label="网页轮询" value="polling" />
              <el-option :label="ubConnected ? 'Userbot' : 'Userbot（未连接）'" value="userbot" :disabled="!ubConnected" />
            </el-select>
            <div class="ch-m-switches">
              <label class="ch-m-switch-item">
                <span>启用</span>
                <el-switch :model-value="!!row.enabled" size="small" :loading="isChBusy(row.id)" :disabled="isChBusy(row.id)" @change="(v) => toggle(row, v)" />
              </label>
              <label class="ch-m-switch-item">
                <span>仅订阅</span>
                <el-switch :model-value="!!row.sub_only" size="small" :loading="isChBusy(row.id)" :disabled="!row.enabled || isChBusy(row.id)" @change="(v) => toggleSubOnly(row, v)" />
              </label>
            </div>
          </div>
          <div class="m-card-actions ch-m-actions">
            <el-button size="small" type="primary" text @click="preview(row)">预览</el-button>
            <el-button size="small" type="warning" text :disabled="isChBusy(row.id)" @click="reset(row)">重置进度</el-button>
            <el-button size="small" type="danger" text :disabled="isChBusy(row.id)" @click="del(row)">删除</el-button>
          </div>
        </div>
      </div>
    </el-card>

    <!-- 添加频道对话框 -->
    <el-dialog v-model="addVisible" title="添加监控频道" :width="'min(420px, calc(100vw - 48px))'" align-center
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
            <div class="tip-box" style="margin-top: 6px">
              全盘转存：转存该频道全部资源；仅订阅：仅转存命中订阅关键词的内容。
            </div>
            <div v-if="addForm.subOnly === null" class="tip-box is-warn" style="margin-top: 6px">
              请先选择订阅模式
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
      <div v-loading="previewLoading" style="min-height: 120px">
        <el-empty v-if="!previewLoading && !previewMsgs.length" description="暂无抓取到的消息" />
        <div v-for="m in previewMsgs" :key="m.message_id" class="msg-item">
          <div class="msg-head">
            <span class="mono">#{{ m.message_id }}</span>
            <div class="msg-head-right">
              <el-tag size="small" :type="m.transfer_status ? statusTagType(m.transfer_status) : 'info'">
                {{ m.transfer_status ? (statusLabel[m.transfer_status] || m.transfer_status) : '未转存' }}
              </el-tag>
              <el-button size="small" type="primary" plain :loading="transferingId === m.message_id"
                         :disabled="!!transferingId"
                         @click="transferMsg(m)">转存此消息</el-button>
            </div>
          </div>
          <div class="msg-body" v-html="highlightLinks(m.text)"></div>
        </div>
      </div>
    </el-drawer>
  </div>
</template>

<script setup>
import { computed, nextTick, onMounted, onUnmounted, reactive, ref } from 'vue'
import { ElMessage } from 'element-plus'
import { Plus, InfoFilled } from '@element-plus/icons-vue'
import { api, errMsg, fmtTime, highlightLinks, statusLabel, statusTagType } from '../api'
import { alertWarning, confirmAction } from '../composables/confirmDialog'
import { useAccountStore } from '../composables/accountStore'
import AccountPoolCard from '../components/settings/AccountPoolCard.vue'
import Account115Card from '../components/account/Account115Card.vue'
import AccountUserbotCard from '../components/account/AccountUserbotCard.vue'

const s115 = ref({})
const tg = ref({})
const channels = ref([])
const pageLoading = ref(true)
const loadError = ref('')
const busyChIds = reactive(new Set())
const isChBusy = (id) => busyChIds.has(id)
let loadSeq = 0
let previewSeq = 0
const previewLoading = ref(false)

const addVisible = ref(false)
const addForm = reactive({ name: '', type: 'polling', subOnly: null })
const adding = ref(false)
const previewVisible = ref(false)
const previewCh = ref('')
const previewChId = ref('')
const previewMsgs = ref([])
const transferingId = ref('')
const drawerSize = ref(window.innerWidth <= 768 ? '94%' : '600px')
const onRz = () => { drawerSize.value = window.innerWidth <= 768 ? '94%' : '600px' }

const ubConnected = computed(() => !!tg.value.connected)
const { loadAccounts } = useAccountStore()

const on115AuthUpdated = async () => {
  await load()
}

// 从工作区列表点「切换并登录」后，把视线引导到当前工作区的 115 登录卡片
const focusLoginCard = () => {
  nextTick(() => {
    document.querySelector('.account-grid')?.scrollIntoView({ behavior: 'smooth', block: 'start' })
  })
}

const load = async () => {
  const seq = ++loadSeq
  loadError.value = ''
  const failed = []
  try {
    await Promise.allSettled([
      api.get('/api/account/115/status').then((res) => { if (seq === loadSeq) s115.value = res.data }).catch((e) => failed.push(`115 状态（${errMsg(e)}）`)),
      api.get('/api/tg/userbot/status').then((res) => { if (seq === loadSeq) tg.value = res.data }).catch((e) => failed.push(`Userbot 状态（${errMsg(e)}）`)),
      api.get('/api/channels').then((res) => { if (seq === loadSeq) channels.value = res.data }).catch((e) => failed.push(`监控频道（${errMsg(e)}）`)),
      loadAccounts().catch((e) => failed.push(`工作区列表（${errMsg(e)}）`)),
    ])
    if (seq === loadSeq && failed.length) {
      loadError.value = failed.join('；')
    }
  } finally {
    if (seq === loadSeq) pageLoading.value = false
  }
}

const loadChannels = async () => {
  try {
    channels.value = (await api.get('/api/channels')).data
  } catch (e) {
    ElMessage.error(errMsg(e))
  }
}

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
  if (isChBusy(row.id)) return
  busyChIds.add(row.id)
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
  } finally {
    busyChIds.delete(row.id)
  }
}

const toggleSubOnly = async (row, v) => {
  if (isChBusy(row.id)) return
  busyChIds.add(row.id)
  try {
    await api.put(`/api/channels/${row.id}`, { sub_only: !!v })
    row.sub_only = v ? 1 : 0
    ElMessage.success(v
      ? `@${row.name} 已开启「仅订阅」：只转存命中订阅关键词的内容`
      : `@${row.name} 已关闭「仅订阅」：全盘转存`)
  } catch (e) {
    row.sub_only = v ? 0 : 1
    ElMessage.error(errMsg(e))
  } finally {
    busyChIds.delete(row.id)
  }
}

const changeType = async (row, v) => {
  if (isChBusy(row.id)) return
  const old = row.type
  if (v === 'userbot' && !ubConnected.value) {
    alertWarning({
      title: 'Userbot 未登录',
      message: '尚未登录 Telegram Userbot，无法使用 Userbot 接入方式，已回退到「网页轮询」。如需实时监听私密频道，请先在上方完成 Userbot 登录，再修改接入方式。',
    })
    row.type = old
    return
  }
  busyChIds.add(row.id)
  try {
    await api.put(`/api/channels/${row.id}`, { type: v })
    row.type = v
    const label = { polling: '网页轮询', userbot: 'Userbot' }
    await alertWarning({
      title: '已切换频道接入方式',
      message: `已将 @${row.name} 改为「${label[v]}」。\n\n新方式将在后续轮询或实时监听中自动生效；若此前尚未在「系统设置 → 转存控制」开启对应的 Telegram 接入方式，请前往开启并重启容器。`,
    })
  } catch (e) {
    row.type = old
    ElMessage.error(errMsg(e))
  } finally {
    busyChIds.delete(row.id)
  }
}

const reset = async (row) => {
  if (isChBusy(row.id)) return
  if (!await confirmAction({
    title: `确认重置频道 @${row.name}？`,
    message: '将清除该频道已处理与去重记录，并从最新消息重新开始抓取。',
    confirmText: '确认重置',
    danger: true,
  })) return
  busyChIds.add(row.id)
  try {
    const { data } = await api.post(`/api/channels/${row.id}/reset`)
    ElMessage.success(`已重置 @${row.name}：清除已处理记录，从最新消息开始抓取`)
    row.msg_count = data.msg_count ?? 0
    row.fail_count = 0
    row.last_fetch_at = null
  } catch (e) { ElMessage.error(errMsg(e)) }
  finally { busyChIds.delete(row.id) }
}

const del = async (row) => {
  if (isChBusy(row.id)) return
  if (!await confirmAction({
    title: `确认删除频道 @${row.name}？`,
    message: '删除后将停止监控该频道，相关抓取记录一并清除。',
    confirmText: '确认删除',
    danger: true,
  })) return
  busyChIds.add(row.id)
  try {
    await api.delete(`/api/channels/${row.id}`)
    ElMessage.success(`已删除频道 @${row.name}`)
    loadChannels()
  } catch (e) { ElMessage.error(errMsg(e)) }
  finally { busyChIds.delete(row.id) }
}

const preview = async (row) => {
  const seq = ++previewSeq
  previewCh.value = row.name
  previewChId.value = row.id
  previewMsgs.value = []
  previewLoading.value = true
  previewVisible.value = true
  try {
    const { data } = await api.get(`/api/channels/${row.id}/messages`)
    if (seq === previewSeq) previewMsgs.value = data
  } catch (e) {
    if (seq === previewSeq) ElMessage.error(errMsg(e))
  } finally {
    if (seq === previewSeq) previewLoading.value = false
  }
}

const transferMsg = async (m) => {
  if (transferingId.value) return
  const chId = previewChId.value
  const reqSeq = previewSeq
  if (!await confirmAction({
    title: '确认转存这条频道消息？',
    message: `将立即提取消息 #${m.message_id} 中的有效链接并加入转存队列。`,
    confirmText: '确认转存',
  })) return
  transferingId.value = m.message_id
  try {
    const { data } = await api.post(`/api/channels/${chId}/messages/${m.message_id}/transfer`)
    const queued = data.result?.queued ?? data.queued
    ElMessage.success(queued ? `已将 #${m.message_id} 的链接加入转存队列` : `该消息已处理过或无有效链接`)
    const { data: msgs } = await api.get(`/api/channels/${chId}/messages`)
    if (reqSeq === previewSeq && previewChId.value === chId) {
      previewMsgs.value = msgs
    }
  } catch (e) { ElMessage.error(errMsg(e)) } finally { transferingId.value = '' }
}

onMounted(() => {
  load()
  window.addEventListener('resize', onRz)
})

onUnmounted(() => {
  window.removeEventListener('resize', onRz)
})
</script>

<style scoped>
.account-grid { display: grid; grid-template-columns: 1fr 1fr; gap: 16px; align-items: stretch; }
@media (max-width: 1100px) { .account-grid { grid-template-columns: 1fr; } }
/* 两张卡片撑满等高，视觉对齐 */
.account-grid > :deep(.el-card) { height: 100%; }
/* 标签不换行（如「登录状态」），内容列自适应 */
.account-grid :deep(.el-descriptions__label) { white-space: nowrap; }

/* 消息预览卡片 */
.msg-item {
  border: 1px solid var(--saas-line); border-radius: var(--r-md); padding: 12px 14px; margin-bottom: 12px;
  background: var(--glass-bg-strong); color: var(--saas-text-main);
}
.msg-head { display: flex; justify-content: space-between; align-items: center; margin-bottom: 8px; }
.msg-head-right { display: flex; align-items: center; gap: 10px; }
.msg-body { overflow-wrap: anywhere; word-break: break-word; }
.health-ok { color: #16a34a; font-size: var(--fs-caption); font-weight: 600; flex: none; }
.health-bad { color: #dc2626; font-size: var(--fs-caption); font-weight: 600; flex: none; }
.ch-m-card { gap: 8px; }
.ch-m-head { align-items: center; gap: 10px; }
.ch-m-name {
  font-weight: 600;
  color: var(--saas-text-main);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  min-width: 0;
  flex: 1;
}
.ch-m-meta { gap: 6px 14px; }
.ch-m-controls { display: flex; flex-direction: column; gap: 8px; }
.ch-m-select { width: 100%; }
.ch-m-switches {
  display: flex;
  align-items: center;
  gap: 20px;
  flex-wrap: wrap;
}
.ch-m-switch-item {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  font-size: var(--fs-caption);
  color: var(--saas-text-sub);
  user-select: none;
}
.ch-m-actions > .el-button + .el-button { margin-left: 0; }
</style>
