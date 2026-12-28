<template>
  <el-dialog
    :model-value="modelValue"
    title="从 WebDAV 浏览并恢复历史备份"
    :width="'min(720px, calc(100vw - 48px))'"
    align-center
    :close-on-click-modal="!restoringFile"
    :close-on-press-escape="!restoringFile"
    :show-close="!restoringFile"
    @update:model-value="$emit('update:modelValue', $event)"
  >
    <div v-loading="loading" class="webdav-restore-dialog">
      <div class="dialog-tip-row">
        <span>远端目录：<code>{{ rootDir }}</code>（定时 <code>auto/</code> · 迁移 <code>manual/</code>）</span>
        <div class="dialog-controls">
          <el-radio-group v-model="filterKind" size="small" class="bundle-capsule-radios">
            <el-radio-button value="all">全部 ({{ backups.length }})</el-radio-button>
            <el-radio-button value="auto">定时备份 ({{ autoCount }})</el-radio-button>
            <el-radio-button value="migration">手动迁移 ({{ manualCount }})</el-radio-button>
          </el-radio-group>
          <el-button size="small" :loading="loading" @click="loadList">刷新列表</el-button>
        </div>
      </div>

      <div v-if="crossEntryTip" class="tip-box is-warn" style="margin-top: 10px">
        {{ crossEntryTip }}
      </div>

      <div v-if="loadError" class="tip-box is-warn dav-list-error">
        <span>{{ loadError }}</span>
        <el-button size="small" type="danger" plain @click="loadList">重试</el-button>
      </div>

      <el-table :data="filteredBackups" size="small" stripe max-height="360" style="margin-top: 12px" class="pc-only-table">
        <template #empty>
          <el-empty
            :image-size="60"
            :description="loadError ? '备份列表读取失败，请按上方提示检查 WebDAV 配置' : '远端目录暂无符合筛选条件的 .zip 备份包'"
          />
        </template>
        <el-table-column label="类型" width="96">
          <template #default="{ row }">
            <el-tag
              :type="row.kind === 'auto' ? 'success' : 'primary'"
              size="small"
              effect="plain"
            >
              {{ row.kind === 'auto' ? '定时备份' : '手动迁移' }}
            </el-tag>
          </template>
        </el-table-column>
        <el-table-column label="目录" width="88">
          <template #default="{ row }">
            <span class="dav-folder-cell">{{ row.folder ? `${row.folder}/` : '根目录' }}</span>
          </template>
        </el-table-column>
        <el-table-column prop="name" label="迁移包文件" min-width="230" show-overflow-tooltip />
        <el-table-column label="大小" width="100">
          <template #default="{ row }">{{ fmtSize(row.size) }}</template>
        </el-table-column>
        <el-table-column label="更新时间" width="160">
          <template #default="{ row }">{{ row.mtime ? fmtTime(row.mtime) : '-' }}</template>
        </el-table-column>
        <el-table-column label="操作" width="132" align="center" fixed="right">
          <template #default="{ row }">
            <div class="table-actions">
              <el-button
                type="danger"
                plain
                size="small"
                :loading="restoringFile === rowKey(row)"
                :disabled="!!restoringFile || !!deletingFile"
                @click="restoreItem(row)"
              >
                恢复
              </el-button>
              <el-button
                type="danger"
                text
                size="small"
                :loading="deletingFile === rowKey(row)"
                :disabled="!!restoringFile || !!deletingFile"
                @click="deleteItem(row)"
              >
                删除
              </el-button>
            </div>
          </template>
        </el-table-column>
      </el-table>

      <div class="mobile-card-list" style="margin-top: 12px; max-height: 360px; overflow-y: auto">
        <el-empty v-if="!filteredBackups.length" :image-size="56" :description="loadError ? '备份列表读取失败' : '远端目录暂无符合筛选条件的 .zip 备份包'" />
        <div v-for="row in filteredBackups" :key="rowKey(row)" class="m-card-item">
          <div class="m-card-head">
            <div class="m-card-title">{{ row.name }}</div>
            <el-tag :type="row.kind === 'auto' ? 'success' : 'primary'" size="small" effect="plain">
              {{ row.kind === 'auto' ? '定时备份' : '手动迁移' }}
            </el-tag>
          </div>
          <div class="m-card-meta">
            <span>{{ row.folder ? `${row.folder}/` : '根目录' }}</span>
            <span>{{ fmtSize(row.size) }}</span>
            <span>{{ row.mtime ? fmtTime(row.mtime) : '-' }}</span>
          </div>
          <div class="m-card-actions">
            <el-button type="danger" plain size="small" :loading="restoringFile === rowKey(row)" :disabled="!!restoringFile || !!deletingFile" @click="restoreItem(row)">恢复</el-button>
            <el-button type="danger" text size="small" :loading="deletingFile === rowKey(row)" :disabled="!!restoringFile || !!deletingFile" @click="deleteItem(row)">删除</el-button>
          </div>
        </div>
      </div>

      <div class="tip-box is-warn" style="margin-top: 12px">
        恢复将整库覆盖当前运行库，自动迁移媒体元数据并保持系统停止；恢复前建议先在本地留存备份。
      </div>
    </div>
  </el-dialog>
</template>

<script setup>
import { computed, ref, watch } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { api, errMsg, fmtSize, fmtTime, saveOk } from '../../api'
import { alertWarning, confirmAction } from '../../composables/confirmDialog'

const props = defineProps({
  modelValue: { type: Boolean, default: false },
  rootDir: { type: String, default: '/115AutoSave_Backup' },
  initialFilter: { type: String, default: 'all' },
  restoreCredentials: { type: Boolean, default: false },
  restoreMeta: { type: Boolean, default: true },
})

const emit = defineEmits(['update:modelValue', 'clear-dirty'])

const rowKey = (row) => `${row?.folder || ''}/${row?.name || ''}`

const loading = ref(false)
const loadError = ref('')
const backups = ref([])
const restoringFile = ref('')
const deletingFile = ref('')
const filterKind = ref('all')

const autoCount = computed(() => backups.value.filter((b) => b.kind === 'auto').length)
const manualCount = computed(() => backups.value.filter((b) => b.kind === 'migration').length)

const crossEntryTip = computed(() => {
  if (props.initialFilter === 'auto' && filterKind.value !== 'auto') {
    return '当前从「定时自动备份」入口打开：请注意区分「定时备份（auto/，瘦身库+仅.nfo）」与「手动迁移（manual/）」，恢复前请核对类型列。'
  }
  if (props.initialFilter === 'migration' && filterKind.value !== 'migration') {
    return '当前从「整机迁移包」入口打开：定时备份（auto/）仅包含瘦身数据库与 .nfo（不含海报大图与敏感凭据），请核对后再恢复。'
  }
  return ''
})

const filteredBackups = computed(() => {
  if (filterKind.value === 'all') return backups.value
  return backups.value.filter((b) => b.kind === filterKind.value)
})

const loadList = async () => {
  loading.value = true
  loadError.value = ''
  try {
    // WebDAV 目录遍历（PROPFIND）在大目录/慢网盘上可能超过默认 30s，单独放宽
    const { data } = await api.get('/api/backup/webdav/list', { timeout: 60000 })
    backups.value = Array.isArray(data) ? data : []
  } catch (e) {
    backups.value = []
    loadError.value = errMsg(e, '获取 WebDAV 备份列表失败')
  } finally {
    loading.value = false
  }
}

watch(() => props.modelValue, (val) => {
  if (val) {
    filterKind.value = props.initialFilter || 'all'
    loadList()
  }
})

const deleteItem = async (row) => {
  if (!row?.name || restoringFile.value || deletingFile.value) return
  const confirmed = await confirmAction({
    title: '删除 WebDAV 备份文件？',
    message: (
      `确定要永久删除 WebDAV 远端备份文件？\n\n` +
      `文件名：${row.name}\n` +
      `文件大小：${fmtSize(row.size)}\n\n` +
      `删除后远端存储将无法找回此文件。`
    ),
    confirmText: '确认删除',
    cancelText: '取消',
    danger: true,
  })
  if (!confirmed) return
  deletingFile.value = rowKey(row)
  try {
    await api.delete(`/api/backup/webdav/file?filename=${encodeURIComponent(row.name)}`)
    saveOk('备份已删除', row.name)
    await loadList()
  } catch (e) {
    ElMessage.error(errMsg(e, '删除 WebDAV 备份失败'))
  } finally {
    deletingFile.value = ''
  }
}

const restoreItem = async (row) => {
  if (!row?.name || restoringFile.value || deletingFile.value) return
  if (props.initialFilter && props.initialFilter !== 'all' && row.kind !== props.initialFilter) {
    const expectedLabel = props.initialFilter === 'auto' ? '定时备份' : '手动整机迁移包'
    const actualLabel = row.kind === 'auto'
      ? '定时备份（auto/，仅含瘦身库 + .nfo，不含海报与凭据）'
      : '手动整机迁移包（manual/）'
    const proceedCross = await confirmAction({
      title: '备份类型与当前入口不一致',
      message: (
        `你当前是从「${expectedLabel}」入口打开恢复列表，\n` +
        `但选中的备份属于「${actualLabel}」。\n\n` +
        `文件名：${row.name}\n\n` +
        `确认要继续拉取并恢复这份备份吗？`
      ),
      confirmText: '确认继续',
      cancelText: '返回重选',
      type: 'warning',
      danger: true,
    })
    if (!proceedCross) return
  }
  restoringFile.value = rowKey(row)
  try {
    // 1. 获取预览（大包需流式从 WebDAV 下载，给予 10 分钟超时上限）
    const { data: prevResp } = await api.post(
      `/api/backup/webdav/restore_preview?filename=${encodeURIComponent(row.name)}`,
      null,
      { timeout: 600000 },
    )
    const p = prevResp.preview || {}
    const c = p.counts || {}
    const hasCredFiles = Boolean(p.include_credentials || (p.credential_files || []).length)
    const willRestoreCreds = Boolean(props.restoreCredentials && hasCredFiles)
    const credNames = (p.credential_files || []).join('、')
    const credTip = hasCredFiles
      ? (willRestoreCreds
        ? `凭据与登录会话：${credNames ? `包内包含（${credNames}）` : '包内包含凭据'}，将【覆盖本机凭据与密码】；`
        : '凭据与登录会话：包内包含，当前设为【保留本机凭据（跳过覆盖）】；')
      : '凭据与登录会话：包内未包含，将保留本机当前密码与登录态；'
    const metaTip = p.has_meta
      ? (props.restoreMeta
        ? `媒体刮削资产：NFO ${p.meta_nfo_count || 0} 个、图片 ${p.meta_asset_count || 0} 个（${fmtSize(p.meta_bytes || 0)}），将【还原并自动迁移路径到本机目录】。`
        : `媒体刮削资产：包内含 ${p.meta_nfo_count || 0} NFO / ${p.meta_asset_count || 0} 图片，当前设为【跳过不还原】。`)
      : '媒体刮削资产：包内未包含。'

    const ok = await confirmAction({
      title: '从 WebDAV 恢复迁移包？',
      message: (
        `确定拉取并恢复此迁移包？\n` +
        `文件名：${row.name}（${fmtSize(row.size)}）\n` +
        `导出时间：${p.exported_at || '未知'}\n` +
        `数据库内容：设置 ${c.settings || 0} 项、频道 ${c.channels || 0} 个、规则 ${c.rules || 0} 条、路由 ${c.routes || 0} 条、订阅 ${c.subscriptions || 0} 条、转存 ${c.transfers || 0} 条、归档 ${c.auto_move_rules || 0} 条、整理刮削 ${c.media_rules || 0} 条\n` +
        `${credTip}\n${metaTip}\n\n` +
        `恢复将整体替换当前数据，系统将回到停止状态。`
      ),
      confirmText: '覆盖恢复',
      cancelText: '取消',
      type: 'warning',
      danger: true,
    })
    if (!ok) return

    let restorePassword = ''
    if (willRestoreCreds) {
      const pwRes = await ElMessageBox.prompt(
        '恢复将覆盖本机凭据与登录密码，并轮换登录密钥。请输入当前登录密码确认：',
        '安全验证',
        {
          inputType: 'password',
          confirmButtonText: '验证并恢复',
          cancelButtonText: '取消',
          inputPlaceholder: '请输入当前 Web 登录密码',
        },
      )
      restorePassword = String(pwRes?.value || '')
      if (!restorePassword) {
        alertWarning({ title: '需要登录密码', message: '请输入当前登录密码后再恢复含凭据迁移包' })
        return
      }
    }

    // 2. 执行恢复（透传用户勾选的凭据与元数据开关，10 分钟长超时）
    const q = new URLSearchParams({
      filename: row.name,
      restore_credentials: String(willRestoreCreds),
      restore_meta: String(!!props.restoreMeta),
    })
    const restoreHeaders = {}
    if (willRestoreCreds) restoreHeaders['X-Restore-Password'] = encodeURIComponent(restorePassword)
    await api.post(`/api/backup/webdav/restore_apply?${q.toString()}`, null, {
      timeout: 600000,
      headers: restoreHeaders,
    })
    try {
      await ElMessageBox.alert('WebDAV 迁移包恢复完成，页面即将刷新。', '恢复成功', { confirmButtonText: '刷新页面' })
    } catch { /* 关闭弹窗仍继续刷新 */ } finally {
      emit('clear-dirty')
      location.reload()
    }
  } catch (e) {
    if (e !== 'cancel' && e !== 'close' && e?.message !== 'cancel' && e?.message !== 'close') {
      ElMessage.error(errMsg(e, '恢复迁移包失败'))
    }
  } finally {
    restoringFile.value = ''
  }
}
</script>

<style scoped>
.webdav-restore-dialog .dialog-tip-row {
  display: flex;
  justify-content: space-between;
  align-items: center;
  font-size: 13px;
  color: var(--text-muted);
  flex-wrap: wrap;
  gap: 10px;
}

/* 远端列表读取失败提示：左侧原因（可换行）+ 右侧重试按钮 */
.dav-list-error {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  margin-top: 12px;
  overflow-wrap: anywhere;
}

.dialog-controls {
  display: flex;
  align-items: center;
  gap: 10px;
}

.row-actions {
  display: flex;
  align-items: center;
  gap: 4px;
}

.dav-folder-cell {
  font-family: var(--font-mono, monospace);
  font-size: 12px;
  color: var(--text-muted);
}

@media (max-width: 768px) {
  .webdav-restore-dialog .dialog-tip-row {
    flex-direction: column;
    align-items: flex-start;
    gap: 8px;
  }
  .dialog-controls {
    width: 100%;
    justify-content: space-between;
    flex-wrap: wrap;
    gap: 8px;
  }
}
</style>
