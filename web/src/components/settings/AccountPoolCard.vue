<template>
  <el-card class="pool-card">
    <template #header>
      <div class="pool-head">
        <div class="pool-title-wrap">
          <span class="pool-title">工作区与账户管理</span>
          <el-tooltip placement="top" effect="dark" content="每个工作区可绑定一个独立的 115 账号，并按工作区隔离监控频道、匹配规则、追剧订阅、媒体整理、STRM 与历史记录；实时日志流与服务级配置（TG/代理/风控/备份）为全局共享。后台按可用性协调调度，单个工作区冷却或满额时自动跳过，不影响其他工作区。">
            <el-icon class="info-tip-icon" :size="14" tabindex="0"><InfoFilled /></el-icon>
          </el-tooltip>
        </div>
        <el-button type="primary" size="small" @click="openAddDialog">+ 新建工作区</el-button>
      </div>
    </template>

    <div class="tip-box pool-tip">
      <span>当前工作区为 <strong>{{ currentAccount?.name || '默认账户' }}</strong>；点击「新建工作区」可创建独立空间（默认留在当前工作区，避免在未启用的新空间里误改配置）。未绑定的工作区可直接点「切换并登录」，切换后到下方「115 网盘」卡片扫码或导入 Cookie。</span>
    </div>

    <div class="pool-list">
      <div
        v-for="acc in accounts"
        :key="acc.id"
        class="pool-item"
        :class="{ 'is-current': acc.id === currentAccountId, 'is-disabled': !acc.enabled }"
      >
        <div class="pool-item-top">
          <div class="pool-item-main">
            <div class="pool-item-title">
              <span class="pool-dot" :class="dotClass(acc)" />
              <span class="pool-name">{{ acc.name }}</span>
              <el-tag v-if="acc.id === currentAccountId" size="small" type="primary" effect="dark">当前工作区</el-tag>
              <el-tag v-if="acc.is_default" size="small" effect="plain">默认</el-tag>
              <WorkspaceStateTag :enabled="!!acc.enabled" />
              <el-tag v-if="acc.risk?.cooling" size="small" type="warning">
                风控冷却 {{ acc.risk.cooldown_remaining_sec }}s
              </el-tag>
              <el-tag v-if="acc.cookie_ok === false" size="small" type="danger">未登录 / 失效</el-tag>
              <el-tag v-else-if="acc.cookie_ok === true" size="small" type="success">有效</el-tag>
              <el-tag v-else size="small" type="info">待检测</el-tag>
              <el-tag v-if="acc.gate_busy" size="small" type="warning" effect="plain">
                {{ activeModeLabel(acc.active_mode) }}
              </el-tag>
            </div>
            <div class="pool-item-meta">
              <span>115 账号：{{ acc.pan_name ? `${acc.pan_name}${acc.cookie_ok === false ? '（已失效）' : ''}` : (acc.cookie_ok === true ? '已登录' : acc.cookie_ok === false ? '未绑定 · 需切换到此工作区后登录' : '待检测 · 切换后自动检测') }}</span>
              <span v-if="acc.space_total > 0">
                容量：{{ fmtSize(acc.space_used) }} / {{ fmtSize(acc.space_total) }}
              </span>
            </div>
          </div>

          <div class="pool-enable-wrap">
            <span class="pool-enable-lbl">启用</span>
            <el-tooltip placement="top" effect="dark" content="关闭后将暂停该工作区的频道监听与全部自动任务，已有队列与配置会完整保留，重新启用后自动继续。">
              <el-icon class="info-tip-icon" :size="14" tabindex="0"><InfoFilled /></el-icon>
            </el-tooltip>
            <el-switch
              :model-value="acc.enabled"
              size="small"
              :loading="isBusy(acc.id)"
              :disabled="isBusy(acc.id)"
              @change="(val) => toggleEnabled(acc, val)"
            />
          </div>
        </div>

        <div class="pool-item-actions">
          <el-button
            v-if="acc.id !== currentAccountId"
            size="small"
            type="primary"
            plain
            :disabled="isBusy(acc.id)"
            @click="onSwitch(acc)"
          >
            {{ acc.cookie_ok === true ? '切换' : '切换并登录' }}
          </el-button>
          <el-button
            v-if="!acc.is_default"
            size="small"
            plain
            :loading="isBusy(acc.id)"
            :disabled="isBusy(acc.id)"
            @click="onSetDefault(acc)"
          >
            设为默认
          </el-button>
          <el-button size="small" plain :disabled="isBusy(acc.id)" @click="openRename(acc)">重命名</el-button>
          <el-button
            v-if="accounts.length > 1"
            size="small"
            type="danger"
            plain
            :loading="isBusy(acc.id)"
            :disabled="isBusy(acc.id)"
            @click="onDelete(acc)"
          >
            删除
          </el-button>
        </div>
      </div>
    </div>

    <!-- 新建工作区弹窗 -->
    <el-dialog v-model="addVisible" title="新建工作区" :width="'min(480px, calc(100vw - 36px))'" align-center destroy-on-close>
      <el-form label-position="top">
        <el-form-item label="工作区名称">
          <el-input v-model="addForm.name" placeholder="例如：备用号工作区 / 剧集专用" maxlength="40" />
        </el-form-item>

        <el-form-item>
          <template #label>
            <span class="info-tip-label">
              <span>从已有账户复制初始配置</span>
              <el-tooltip placement="top" effect="dark" content="新账户默认拥有空白独立的配置；如需快速复用现有账户的规则或工作区偏好，可在此选择来源账户。频道与追剧订阅默认不复制，避免重复转存。">
                <el-icon class="info-tip-icon" :size="14" tabindex="0"><InfoFilled /></el-icon>
              </el-tooltip>
            </span>
          </template>
          <el-select v-model="addForm.clone_from_id" clearable placeholder="不复制（从空白配置开始）" style="width: 100%">
            <el-option v-for="acc in accounts" :key="acc.id" :label="acc.name" :value="acc.id" />
          </el-select>
        </el-form-item>

        <div v-if="addForm.clone_from_id" class="feature-switches-grid" style="margin-bottom: 12px">
          <div class="feature-switch-pill" :class="{ 'is-active': addForm.clone_rules }">
            <div class="feature-meta">
              <div class="feature-name">复制转存规则</div>
              <div class="feature-hint">包含关键字分类规则、目录路由与默认保存目录</div>
            </div>
            <el-switch v-model="addForm.clone_rules" />
          </div>
          <div class="feature-switch-pill" :class="{ 'is-active': addForm.clone_blacklist }">
            <div class="feature-meta">
              <div class="feature-name">复制黑名单</div>
              <div class="feature-hint">同步屏蔽词与过滤关键词</div>
            </div>
            <el-switch v-model="addForm.clone_blacklist" />
          </div>
          <div class="feature-switch-pill" :class="{ 'is-active': addForm.clone_media_settings }">
            <div class="feature-meta">
              <div class="feature-name">复制工作区偏好</div>
              <div class="feature-hint">同步分享/云下载开关、每日限额、体积过滤、云下载实检与分流默认动作</div>
            </div>
            <el-switch v-model="addForm.clone_media_settings" />
          </div>
        </div>

        <div class="feature-switches-grid" style="margin-bottom: 12px">
          <div class="feature-switch-pill" :class="{ 'is-active': addForm.switch_after_create }">
            <div class="feature-meta">
              <div class="feature-name">创建后切换到新工作区</div>
              <div class="feature-hint">默认关闭，创建后停留在当前工作区；开启后立即切换，便于马上绑定新账号</div>
            </div>
            <el-switch v-model="addForm.switch_after_create" />
          </div>
        </div>

        <div class="tip-box">
          <span>新工作区默认处于「停用」状态，定时自动归档分流等配置相互独立。创建后请先切换到新工作区，再在下方「115 网盘」卡片绑定登录态并添加监控频道，配置就绪后再开启「启用」。</span>
        </div>
      </el-form>
      <template #footer>
        <el-button @click="addVisible = false">取消</el-button>
        <el-button type="primary" :loading="addSaving" @click="submitAdd">
          {{ addForm.switch_after_create ? '创建并切换' : '创建' }}
        </el-button>
      </template>
    </el-dialog>

    <!-- 重命名弹窗 -->
    <el-dialog v-model="renameVisible" title="重命名工作区" :width="'min(380px, calc(100vw - 36px))'" align-center destroy-on-close>
      <el-input v-model="renameValue" placeholder="请输入新的工作区名称" maxlength="40" @keyup.enter="submitRename" />
      <template #footer>
        <el-button @click="renameVisible = false">取消</el-button>
        <el-button type="primary" :loading="renameSaving" @click="submitRename">保存</el-button>
      </template>
    </el-dialog>
  </el-card>
</template>

<script setup>
import { reactive, ref } from 'vue'
import { InfoFilled } from '@element-plus/icons-vue'
import { api, errMsg, fmtSize, saveOk } from '../../api'
import { useAccountStore } from '../../composables/accountStore'
import { alertWarning, confirmAction } from '../../composables/confirmDialog'
import { confirmDiscardIfDirty } from '../../composables/unsavedGuard'
import WorkspaceStateTag from '../WorkspaceStateTag.vue'

const emit = defineEmits(['switched', 'login-requested'])

const {
  accounts,
  currentAccountId,
  currentAccount,
  loadAccounts,
  switchAccount,
} = useAccountStore()

const busyIds = reactive(new Set())
const isBusy = (id) => busyIds.has(id)

const ACTIVE_MODE_LABELS = {
  auto_move: '自动归档中',
  organize: '整理中',
  scrape: '刮削中',
  strm: '生成 STRM 中',
  dedupe: '去重中',
}
const activeModeLabel = (mode) => ACTIVE_MODE_LABELS[mode] || '转存中'

const dotClass = (acc) => {
  if (!acc?.enabled) return 'is-muted'
  if (acc?.risk?.cooling) return 'is-warn'
  if (acc?.cookie_ok === false) return 'is-danger'
  if (acc?.cookie_ok === true) return 'is-ok'
  return 'is-muted'
}

const onSwitch = async (acc) => {
  if (isBusy(acc.id)) return
  if (acc.id !== currentAccountId.value && !(await confirmDiscardIfDirty('切换工作区'))) return
  if (switchAccount(acc.id)) {
    // Layout.vue 通过 :key 重建当前路由组件，此处不再向旧实例触发重复 reload
    if (acc.cookie_ok !== true) emit('login-requested', acc)
  }
}

const toggleEnabled = async (acc, val) => {
  if (isBusy(acc.id)) return
  if (!val) {
    if (!await confirmAction({
      title: `确定停用工作区「${acc.name}」？`,
      message: '停用后将暂停该工作区的频道监听与全部自动任务（转存、定时整理、媒体刮削与 Cookie 巡检）；已有排队任务、规则与配置会完整保留，随时可重新启用恢复。',
      confirmText: '确认停用',
      danger: true,
    })) return
  }
  busyIds.add(acc.id)
  try {
    await api.patch(`/api/accounts/${acc.id}`, { enabled: !!val })
    await loadAccounts()
    saveOk(val ? `已启用工作区「${acc.name}」` : `已停用工作区「${acc.name}」`)
  } catch (e) {
    await alertWarning({
      title: val ? '暂无法启用工作区' : '操作失败',
      message: errMsg(e),
    })
  } finally {
    busyIds.delete(acc.id)
  }
}

const onSetDefault = async (acc) => {
  if (isBusy(acc.id)) return
  const enableHint = acc.enabled
    ? '该工作区当前已处于启用状态。'
    : '该工作区当前为停用状态：须先通过就绪校验（已绑定有效 115 登录态且有启用频道）后方可设为默认并同步启用，否则将被拦截。'
  if (!await confirmAction({
    title: `将「${acc.name}」设为默认工作区？`,
    message: `默认工作区将作为 Telegram Bot 指令操作对象、对外 API 未指定工作区时的默认目标及新开页面默认入口。${enableHint}`,
    confirmText: '确认设为默认',
  })) return
  busyIds.add(acc.id)
  try {
    const { data } = await api.post(`/api/accounts/${acc.id}/default`)
    await loadAccounts()
    saveOk(
      `已将「${acc.name}」设为默认工作区`,
      data?.auto_enabled ? '已同步自动启用该工作区' : '',
    )
  } catch (e) {
    await alertWarning({ title: '设置失败', message: errMsg(e) })
  } finally {
    busyIds.delete(acc.id)
  }
}

const onDelete = async (acc) => {
  if (isBusy(acc.id)) return
  if (!await confirmAction({
    title: `确定永久删除工作区「${acc.name}」？`,
    message: `删除后将彻底清除工作区「${acc.name}」的 115 登录态文件，以及该工作区全部独立频道、匹配规则与分流路由、黑名单、追剧订阅、转存/自动归档/目录整理/媒体刮削/STRM/重复清理规则与历史记录、操作账本、工作区日志与本地缓存（115 网盘内已保存的文件不会被删除）。此操作不可恢复！`,
    confirmText: '确认永久删除',
    danger: true,
  })) return
  const wasCurrent = acc.id === currentAccountId.value
  busyIds.add(acc.id)
  try {
    await api.delete(`/api/accounts/${acc.id}`)
    await loadAccounts()
    saveOk(`已删除工作区「${acc.name}」`)
    if (wasCurrent && currentAccountId.value !== acc.id) {
      emit('switched', currentAccount.value)
    }
  } catch (e) {
    await alertWarning({ title: '删除失败', message: errMsg(e) })
  } finally {
    busyIds.delete(acc.id)
  }
}

// ---- 添加账户 ----
const addVisible = ref(false)
const addSaving = ref(false)
const addForm = reactive({
  name: '',
  clone_from_id: null,
  clone_rules: true,
  clone_blacklist: true,
  clone_media_settings: false,
  switch_after_create: false,
})

const openAddDialog = () => {
  addForm.name = ''
  addForm.clone_from_id = null
  addForm.clone_rules = true
  addForm.clone_blacklist = true
  addForm.clone_media_settings = false
  addForm.switch_after_create = false
  addVisible.value = true
}

const submitAdd = async () => {
  if (addSaving.value) return
  const name = addForm.name.trim()
  if (!name) {
    await alertWarning({ title: '请填写工作区名称', message: '请先输入便于识别的工作区名称（例如：115 备用号）。' })
    return
  }
  const switchAfter = !!addForm.switch_after_create
  addSaving.value = true
  try {
    const payload = {
      name,
      enabled: false,
      clone_from_id: addForm.clone_from_id || null,
      clone_rules: !!addForm.clone_rules,
      clone_blacklist: !!addForm.clone_blacklist,
      clone_media_settings: !!addForm.clone_media_settings,
    }
    const { data } = await api.post('/api/accounts', payload)
    await loadAccounts()
    addVisible.value = false
    if (switchAfter && data?.account?.id) {
      if (await confirmDiscardIfDirty('切换工作区')) {
        switchAccount(data.account.id)
        emit('login-requested', data.account)
        saveOk(`已创建并切换至「${name}」`, '默认处于停用状态，请先绑定 115 登录态并添加频道后再启用')
      } else {
        saveOk(`已创建工作区「${name}」`, '当前页面有未保存修改，已留在当前工作区')
      }
    } else {
      saveOk(`已创建工作区「${name}」`, '已留在当前工作区，可在顶部工作区列表切换')
    }
  } catch (e) {
    await alertWarning({ title: '创建失败', message: errMsg(e) })
  } finally {
    addSaving.value = false
  }
}

// ---- 重命名 ----
const renameVisible = ref(false)
const renameSaving = ref(false)
const renameTarget = ref(null)
const renameValue = ref('')

const openRename = (acc) => {
  renameTarget.value = acc
  renameValue.value = acc.name
  renameVisible.value = true
}

const submitRename = async () => {
  if (renameSaving.value) return
  const name = renameValue.value.trim()
  if (!name) {
    await alertWarning({ title: '请填写工作区名称', message: '工作区名称不能为空。' })
    return
  }
  if (!renameTarget.value) return
  renameSaving.value = true
  try {
    await api.patch(`/api/accounts/${renameTarget.value.id}`, { name })
    await loadAccounts()
    renameVisible.value = false
    saveOk('已更新工作区名称')
  } catch (e) {
    await alertWarning({ title: '重命名失败', message: errMsg(e) })
  } finally {
    renameSaving.value = false
  }
}
</script>

<style scoped>
.pool-card { margin-bottom: 16px; }
.pool-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
}
.pool-title-wrap {
  display: flex;
  align-items: center;
  gap: 6px;
}
.pool-title { font-weight: 600; font-size: 15px; }
.pool-tip { margin-bottom: 12px; }
.pool-list {
  display: flex;
  flex-direction: column;
  gap: 10px;
}
.pool-item {
  display: flex;
  flex-direction: column;
  gap: 10px;
  padding: 12px 14px;
  border-radius: var(--r-md, 10px);
  border: 1px solid var(--glass-border);
  background: var(--saas-card-soft, rgba(255, 255, 255, 0.03));
  transition: border-color 0.15s ease, background 0.15s ease;
}
.pool-item-top {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 10px;
}
.pool-item.is-current {
  border-color: var(--el-color-primary);
  background: rgba(37, 107, 245, 0.06);
}
.pool-item.is-disabled { opacity: 0.72; }
.pool-item-main {
  display: flex;
  flex-direction: column;
  gap: 5px;
  min-width: 0;
  flex: 1;
}
.pool-item-title {
  display: flex;
  align-items: center;
  gap: 6px 8px;
  flex-wrap: wrap;
}
.pool-dot {
  width: 8px;
  height: 8px;
  border-radius: 50%;
  flex-shrink: 0;
  background: #94a3b8;
}
.pool-dot.is-ok { background: #10b981; }
.pool-dot.is-warn { background: #f59e0b; }
.pool-dot.is-danger { background: #ef4444; }
.pool-dot.is-muted { background: #94a3b8; }
.pool-name { font-weight: 600; font-size: 14px; overflow-wrap: anywhere; }
.pool-item-meta {
  display: flex;
  gap: 4px 16px;
  font-size: 12px;
  color: var(--text-muted);
  flex-wrap: wrap;
}
.pool-item-actions {
  display: flex;
  align-items: center;
  justify-content: flex-end;
  gap: 8px;
  flex-wrap: wrap;
  padding-top: 9px;
  border-top: 1px dashed var(--saas-line);
}
.pool-item-actions > .el-button + .el-button { margin-left: 0; }
.pool-enable-wrap {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  flex: none;
  padding-top: 1px;
}
.pool-enable-lbl {
  font-size: 12px;
  color: var(--text-muted);
  white-space: nowrap;
}
@media (max-width: 768px) {
  .pool-item { padding: 12px; gap: 9px; }
  .pool-item-actions {
    justify-content: flex-start;
    gap: 6px;
  }
  .pool-item-actions > .el-button {
    flex: 1 0 auto;
    min-width: 0;
    padding: 0 10px;
    font-size: 12.5px;
  }
}
</style>
