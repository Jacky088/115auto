<template>
  <el-dialog
    v-model="visible"
    :title="isOffline ? '改判云下载记录' : '改判分享记录'"
    width="min(520px, calc(100vw - 48px))"
    align-center
    destroy-on-close
    :close-on-click-modal="!submitting"
    :close-on-press-escape="!submitting"
    :show-close="!submitting"
  >
    <div v-loading="loadingPreview" class="rc-body">
      <div class="rc-target">
        <div class="rc-name">{{ recordName }}</div>
        <div class="rc-sub">
          当前：<strong>{{ preview.old_category || '未分类' }}</strong> → <code>{{ preview.old_target_dir || '-' }}</code>
          <template v-if="preview.affected_count > 1">
            · 将同步更新 {{ preview.affected_count }} 条{{ linkLabel }}记录
          </template>
        </div>
      </div>

      <div class="seg-group rc-mode-switch" role="tablist" aria-label="改判方式">
        <button
          type="button"
          class="seg-btn"
          :class="{ active: mode === 'rule' }"
          @click="mode = 'rule'"
        >按当前规则重算</button>
        <button
          type="button"
          class="seg-btn"
          :class="{ active: mode === 'manual' }"
          @click="mode = 'manual'"
        >手动指定分类</button>
      </div>

      <!-- 按当前规则重算 -->
      <div v-if="mode === 'rule'" class="rc-panel">
        <div v-if="preview.rule_error" class="tip-box is-warn">
          {{ preview.rule_error }}
        </div>
        <div v-else-if="preview.category" class="rc-compare">
          <div class="rc-compare-row">
            <span class="rc-label">重算结果</span>
            <span class="rc-val">
              <strong>{{ preview.category }}</strong> → <code>{{ preview.target_dir }}</code>
            </span>
          </div>
          <div v-if="!ruleChanged" class="tip-box">
            与当前记录完全一致，无需改判。如果只想纠正这一部作品，可切换到上方「手动指定分类」。
          </div>
        </div>
      </div>

      <!-- 手动指定分类 -->
      <div v-else class="rc-panel">
        <el-form label-position="top">
          <el-form-item label="选择新分类">
            <el-select
              v-model="selectedCategory"
              placeholder="请选择分类"
              style="width: 100%"
            >
              <el-option
                v-for="item in preview.available_categories"
                :key="item.category"
                :label="`${item.category}（→ ${item.target_dir}）`"
                :value="item.category"
              />
            </el-select>
          </el-form-item>
        </el-form>
        <div v-if="manualOption" class="rc-compare-row">
          <span class="rc-label">改判后</span>
          <span class="rc-val">
            <strong>{{ manualOption.category }}</strong> → <code>{{ manualOption.target_dir }}</code>
          </span>
        </div>
        <div v-if="manualOption && !manualChanged" class="tip-box">
          与当前分类和目标目录一致，无需改判。
        </div>
        <div v-if="!preview.available_categories.length" class="tip-box is-warn">
          当前工作区暂无可用分类映射，请先到「转存整理」配置分类目标目录。
        </div>
      </div>

      <!-- 差异化风险提示 -->
      <div v-if="hasEffectiveChange && dirWillChange" class="tip-box is-warn">
        目标目录将从 <code>{{ preview.old_target_dir || '-' }}</code> 变为 <code>{{ nextDir }}</code>。改判<strong>只改系统记录，不会自动移动网盘旧文件</strong>；建议先手动把旧文件移到新目录再改判，避免下次追更重复转存。
      </div>
      <div v-else-if="hasEffectiveChange" class="tip-box">
        落盘目录未变（均为 <code>{{ nextDir }}</code>），无需移动旧文件；仅修正分类标签，后续「分流归档」联动将按新分类搬运。
      </div>
    </div>

    <template #footer>
      <el-button :disabled="submitting" @click="visible = false">取消</el-button>
      <el-button
        type="primary"
        :loading="submitting"
        :disabled="loadingPreview || !hasEffectiveChange"
        @click="submit"
      >
        {{ mode === 'manual' ? '确认修改分类' : '确认按规则改判' }}
      </el-button>
    </template>
  </el-dialog>
</template>

<script setup>
import { computed, ref } from 'vue'
import { api, errMsg, saveOk } from '../../api'
import { alertWarning } from '../../composables/confirmDialog'

const emit = defineEmits(['done'])
const visible = ref(false)
const loadingPreview = ref(false)
const submitting = ref(false)
const mode = ref('rule')
const selectedCategory = ref('')
const currentRow = ref(null)

const emptyPreview = () => ({
  kind: 'share',
  old_category: '',
  old_target_dir: '',
  category: '',
  target_dir: '',
  matched: '',
  rule_error: '',
  affected_count: 1,
  available_categories: [],
})

const preview = ref(emptyPreview())
const isOffline = computed(() => (currentRow.value?.kind || preview.value.kind) === 'offline')
const linkLabel = computed(() => (isOffline.value ? '同链接' : '同分享'))
const recordName = computed(() => currentRow.value?.title || currentRow.value?.share_code || '')

const manualOption = computed(() => (
  preview.value.available_categories.find((x) => x.category === selectedCategory.value) || null
))

const ruleChanged = computed(() => (
  !preview.value.rule_error
  && Boolean(preview.value.category)
  && (preview.value.category !== preview.value.old_category
    || preview.value.target_dir !== preview.value.old_target_dir)
))

const manualChanged = computed(() => (
  Boolean(manualOption.value)
  && (manualOption.value.category !== preview.value.old_category
    || manualOption.value.target_dir !== preview.value.old_target_dir)
))

const hasEffectiveChange = computed(() => (
  mode.value === 'manual' ? manualChanged.value : ruleChanged.value
))

const nextDir = computed(() => (
  mode.value === 'manual' ? (manualOption.value?.target_dir || '') : preview.value.target_dir
))

const dirWillChange = computed(() => (
  Boolean(nextDir.value) && nextDir.value !== preview.value.old_target_dir
))

const open = async (row) => {
  currentRow.value = row
  preview.value = emptyPreview()
  mode.value = 'rule'
  selectedCategory.value = row?.category || ''
  visible.value = true
  loadingPreview.value = true
  try {
    const { data } = await api.post(`/api/transfers/${row.id}/reclassify`, { preview: true })
    preview.value = {
      ...emptyPreview(),
      ...data,
      available_categories: Array.isArray(data.available_categories) ? data.available_categories : [],
    }
    const hasCurrent = preview.value.available_categories.some((x) => x.category === data.old_category)
    selectedCategory.value = hasCurrent
      ? data.old_category
      : (preview.value.available_categories[0]?.category || '')
    // 若当前规则与记录一致或报错，保留在重算视图让用户一眼看清原因并自由切换
  } catch (e) {
    visible.value = false
    alertWarning({ title: '无法改判', message: errMsg(e) })
  } finally {
    loadingPreview.value = false
  }
}

const submit = async () => {
  if (submitting.value || !currentRow.value || !hasEffectiveChange.value) return
  submitting.value = true
  try {
    const body = mode.value === 'manual' ? { category: selectedCategory.value } : {}
    const { data } = await api.post(`/api/transfers/${currentRow.value.id}/reclassify`, body)
    const verb = mode.value === 'manual' ? '已手动改判' : '已按当前规则改判'
    saveOk(verb, `「${data.category}」→ ${data.target_dir}（${data.affected} 条${linkLabel.value}记录已更新）`)
    visible.value = false
    emit('done')
  } catch (e) {
    alertWarning({ title: '改判失败', message: errMsg(e) })
  } finally {
    submitting.value = false
  }
}

defineExpose({ open })
</script>

<style scoped>
.rc-body {
  display: flex;
  flex-direction: column;
  gap: 12px;
}
.rc-target {
  padding: 10px 12px;
  border-radius: var(--r-md);
  background: var(--subcard-bg);
  border: 1px solid var(--glass-border);
}
.rc-name {
  font-size: var(--fs-body);
  font-weight: 600;
  color: var(--saas-text-main);
  word-break: break-all;
}
.rc-sub {
  margin-top: 4px;
  font-size: var(--fs-caption);
  color: var(--text-muted);
  line-height: 1.5;
}
.rc-mode-switch {
  display: inline-flex;
  align-self: flex-start;
}
.rc-panel {
  display: flex;
  flex-direction: column;
  gap: 8px;
}
.rc-compare {
  display: flex;
  flex-direction: column;
  gap: 8px;
}
.rc-compare-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  padding: 8px 12px;
  border-radius: var(--r-sm);
  background: var(--el-fill-color-lighter);
  font-size: var(--fs-caption);
}
.rc-label {
  color: var(--text-muted);
  flex: none;
}
.rc-val {
  color: var(--saas-text-main);
  word-break: break-all;
  text-align: right;
}
.rc-body code {
  font-family: var(--font-family-mono, monospace);
  font-size: 12px;
}
</style>
