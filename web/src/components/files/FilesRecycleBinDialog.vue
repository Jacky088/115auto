<template>
  <el-dialog
    :model-value="modelValue"
    title="115 回收站"
    :width="'min(860px, calc(100vw - 48px))'"
    align-center
    class="app-modal-dialog rb-dialog"
    @update:model-value="$emit('update:modelValue', $event)"
  >
    <template #header>
      <div class="app-modal-head">
        <SoftIcon name="trash" tone="red" size="sm" />
        <div class="app-modal-head-titles">
          <div class="app-modal-title">115 回收站</div>
        </div>
      </div>
    </template>

    <div class="rb-head">
      <div class="tip-box rb-tip">支持单个或批量还原回原目录（防误删不提供彻底清空，如需清空请前往 115 网盘网页端）。</div>
      <div class="rb-actions">
        <el-button
          type="primary"
          :disabled="!rbSelected.length"
          :loading="rbReverting"
          @click="revertRecycleItems(rbSelected)"
        >
          <el-icon><RefreshLeft /></el-icon>
          <span>还原已选 ({{ rbSelected.length }})</span>
        </el-button>
        <el-button :loading="rbLoading" @click="loadRecycleBin">刷新</el-button>
      </div>
    </div>

    <el-alert v-if="rbError" :title="rbError" type="error" show-icon :closable="false" class="load-alert" />

    <div class="rb-list-box">
      <el-table
        ref="rbTableRef"
        :data="rbItems"
        size="small"
        class="pc-only-table rb-table"
        v-loading="rbLoading"
        row-key="id"
        @selection-change="onSelectionChange"
      >
        <template #empty>
          <el-empty :image-size="56" description="回收站为空" />
        </template>
        <el-table-column type="selection" width="42" />
        <el-table-column label="名称" min-width="220">
          <template #default="{ row }">
            <div class="file-name" style="cursor: default">
              <FileTypeIcon :row="row" size="sm" />
              <span class="file-text">{{ row.name }}</span>
              <el-tag v-if="row.is_dir" size="small" type="warning" effect="plain" class="dir-tag">目录</el-tag>
            </div>
          </template>
        </el-table-column>
        <el-table-column label="原目录" width="130" show-overflow-tooltip>
          <template #default="{ row }">{{ row.parent_name || '-' }}</template>
        </el-table-column>
        <el-table-column label="大小" width="92">
          <template #default="{ row }">{{ row.is_dir ? '-' : fmtSize(row.size) }}</template>
        </el-table-column>
        <el-table-column label="删除时间" width="145">
          <template #default="{ row }">{{ row.dtime ? fmtTime(row.dtime) : '-' }}</template>
        </el-table-column>
        <el-table-column label="操作" width="108" align="center" fixed="right">
          <template #default="{ row }">
            <div class="table-actions rb-row-actions">
              <el-button v-if="row.is_dir" text type="primary" size="small" class="rb-open-btn" @click.stop="openRecycleFolder(row)">
                打开
              </el-button>
              <span v-else aria-hidden="true"></span>
              <el-button text type="primary" size="small" :loading="rbReverting" @click="revertRecycleItems([row])">
                还原
              </el-button>
            </div>
          </template>
        </el-table-column>
      </el-table>

      <div class="mobile-card-list rb-mobile-list" v-loading="rbLoading">
        <el-empty v-if="!rbItems.length" :image-size="56" description="回收站为空" />
        <div v-for="row in rbItems" :key="row.id" class="m-card-item">
          <div class="m-card-head">
            <div style="display: flex; align-items: flex-start; gap: 8px; flex: 1; min-width: 0">
              <el-checkbox
                :model-value="isRbSelected(row.id)"
                @change="() => toggleRbSelect(row)"
              />
              <FileTypeIcon :row="row" size="sm" style="margin-top: 2px" />
              <div class="m-card-title">{{ row.name }}</div>
            </div>
            <el-tag v-if="row.is_dir" size="small" type="warning" effect="plain">目录</el-tag>
          </div>
          <div class="m-card-meta">
            <span v-if="row.parent_name">原目录：{{ row.parent_name }}</span>
            <span v-if="!row.is_dir">{{ fmtSize(row.size) }}</span>
            <span v-if="row.dtime">{{ fmtTime(row.dtime) }}</span>
          </div>
          <div class="m-card-actions">
            <el-button text type="primary" size="small" :loading="rbReverting" @click="revertRecycleItems([row])">还原</el-button>
          </div>
        </div>
      </div>
    </div>

    <template #footer>
      <div class="rb-pager">
        <span class="app-modal-hint">回收站共 {{ rbTotal }} 项</span>
        <el-pagination
          layout="prev, pager, next"
          :total="rbTotal"
          :page-size="rbSize"
          :disabled="rbLoading"
          v-model:current-page="rbPage"
          @current-change="loadRecycleBin"
        />
      </div>
    </template>
  </el-dialog>
</template>

<script setup>
import { ref, watch } from 'vue'
import { ElMessage } from 'element-plus'
import { RefreshLeft } from '@element-plus/icons-vue'
import { api, errMsg, fmtSize, fmtTime, saveOk } from '../../api'
import { alertWarning, confirmAction } from '../../composables/confirmDialog'
import FileTypeIcon from './FileTypeIcon.vue'

const props = defineProps({
  modelValue: { type: Boolean, default: false },
})

const emit = defineEmits(['update:modelValue', 'recovered'])

const rbTableRef = ref(null)
const rbLoading = ref(false)
const rbReverting = ref(false)
const rbError = ref('')
const rbItems = ref([])
const rbTotal = ref(0)
const rbPage = ref(1)
const rbSize = ref(50)
const rbSelected = ref([])
let rbLoadSeq = 0

const onSelectionChange = (rows) => {
  rbSelected.value = rows
}

const isRbSelected = (id) => rbSelected.value.some((x) => String(x.id) === String(id))
const toggleRbSelect = (row) => {
  const key = String(row.id)
  if (isRbSelected(key)) {
    rbSelected.value = rbSelected.value.filter((x) => String(x.id) !== key)
  } else {
    rbSelected.value = [...rbSelected.value, row]
  }
}

const loadRecycleBin = async () => {
  const seq = ++rbLoadSeq
  rbLoading.value = true
  rbError.value = ''
  try {
    const { data } = await api.get('/api/files/recyclebin', {
      params: { page: rbPage.value, size: rbSize.value },
    })
    if (seq !== rbLoadSeq) return
    const nextItems = data.items || []
    const nextTotal = data.total || 0
    if (rbPage.value > 1 && nextItems.length === 0 && nextTotal > 0) {
      const targetPage = Math.max(1, Math.ceil(nextTotal / rbSize.value))
      if (targetPage < rbPage.value) {
        rbPage.value = targetPage
        loadRecycleBin()
        return
      }
    }
    rbItems.value = nextItems
    rbTotal.value = nextTotal
    rbSelected.value = []
    rbTableRef.value?.clearSelection?.()
  } catch (e) {
    if (seq !== rbLoadSeq) return
    rbItems.value = []
    rbTotal.value = 0
    rbSelected.value = []
    rbTableRef.value?.clearSelection?.()
    rbError.value = errMsg(e, '读取回收站失败')
  } finally {
    if (seq === rbLoadSeq) rbLoading.value = false
  }
}

const openRecycleFolder = (row) => {
  alertWarning({
    title: '无法直接打开回收站文件夹',
    message: `115 官方回收站暂不支持浏览文件夹「${row?.name || ''}」内部内容。如需查看里面文件，请先点击「还原」恢复回原目录，或前往 115 网盘网页端处理。`,
  })
}

const revertRecycleItems = async (rows) => {
  if (rbReverting.value || !rows || !rows.length) return
  const desc = rows.length === 1
    ? `${rows[0].is_dir ? '文件夹' : '文件'}「${String(rows[0].name || '').slice(0, 32)}」`
    : `「${String(rows[0].name || '').slice(0, 20)}」等 ${rows.length} 项内容`
  const ok = await confirmAction({
    title: `还原选中的 ${desc}？`,
    message: '将还原回删除前的原目录。',
    confirmText: '还原',
    type: 'primary',
  })
  if (!ok) return

  const ids = rows.map((r) => String(r.id)).filter(Boolean)
  rbReverting.value = true
  try {
    const { data } = await api.post('/api/files/recyclebin/revert', { ids })
    saveOk('已还原', `${data.count || ids.length} 项已恢复至原目录`)
    loadRecycleBin()
    emit('recovered')
  } catch (e) {
    ElMessage.error(errMsg(e, '还原失败'))
  } finally {
    rbReverting.value = false
  }
}

watch(() => props.modelValue, (val) => {
  if (val) {
    rbPage.value = 1
    loadRecycleBin()
  }
})
</script>
