<template>
  <el-dialog
    :model-value="modelValue"
    title="115 回收站"
    :width="'min(780px, calc(100vw - 36px))'"
    align-center
    @update:model-value="$emit('update:modelValue', $event)"
  >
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

    <el-table
      ref="rbTableRef"
      :data="rbItems"
      size="small"
      class="pc-only-table"
      v-loading="rbLoading"
      row-key="id"
      max-height="420"
      @selection-change="onSelectionChange"
    >
      <template #empty>
        <el-empty :image-size="56" description="回收站为空" />
      </template>
      <el-table-column type="selection" width="42" />
      <el-table-column label="名称" min-width="220">
        <template #default="{ row }">
          <div class="file-name" style="cursor: default">
            <el-icon :size="16" :class="rowIconClass(row)">
              <component :is="rowIconName(row)" />
            </el-icon>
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
      <el-table-column label="操作" width="84" fixed="right">
        <template #default="{ row }">
          <el-button text type="primary" :loading="rbReverting" @click="revertRecycleItems([row])">
            还原
          </el-button>
        </template>
      </el-table-column>
    </el-table>

    <div class="mobile-card-list" v-loading="rbLoading" style="max-height: 420px; overflow-y: auto">
      <el-empty v-if="!rbItems.length" :image-size="56" description="回收站为空" />
      <div v-for="row in rbItems" :key="row.id" class="m-card-item">
        <div class="m-card-head">
          <div style="display: flex; align-items: flex-start; gap: 8px; flex: 1; min-width: 0">
            <el-checkbox
              :model-value="isRbSelected(row.id)"
              @change="() => toggleRbSelect(row)"
            />
            <el-icon :size="16" :class="rowIconClass(row)" style="margin-top: 2px">
              <component :is="rowIconName(row)" />
            </el-icon>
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

    <div class="pager">
      <span class="hint">回收站共 {{ rbTotal }} 项</span>
      <el-pagination
        layout="prev, pager, next"
        :total="rbTotal"
        :page-size="rbSize"
        :disabled="rbLoading"
        v-model:current-page="rbPage"
        @current-change="loadRecycleBin"
      />
    </div>
  </el-dialog>
</template>

<script setup>
import { ref, watch } from 'vue'
import { ElMessage } from 'element-plus'
import { RefreshLeft } from '@element-plus/icons-vue'
import { api, errMsg, fmtSize, fmtTime, saveOk } from '../../api'
import { confirmAction } from '../../composables/confirmDialog'
import { rowIconClass, rowIconName } from './fileIcons'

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
