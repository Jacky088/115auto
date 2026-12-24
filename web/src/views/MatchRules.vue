<template>
  <div>
    <!-- 匹配规则 -->
    <el-card shadow="never" class="page-card">
      <template #header>
        <div class="toolbar" style="margin-bottom: 0">
          <div style="display: flex; align-items: center; gap: 8px">
            <span>匹配规则</span>
            <el-tag size="small" class="count-tag">共 {{ rules.length }} 条规则</el-tag>
          </div>
          <el-tag v-if="dirtyRules" type="danger" effect="plain" size="small">● 有未保存的更改</el-tag>
          <el-button v-if="dirtyRules" size="small" :loading="cancelingRules" @click="cancelRules">取消</el-button>
          <el-button v-if="dirtyRules" type="primary" size="small" :loading="savingRules" :disabled="cancelingRules || savingRules" @click="saveRules">保存规则</el-button>
          <el-button @click="renumberRules">重整序号</el-button>
          <el-button @click="resetRules">恢复默认</el-button>
          <el-button type="primary" plain @click="helpVisible = true">使用帮助</el-button>
          <el-dropdown @command="insertTemplate">
            <el-button>
              常用模板 <el-icon style="margin-left: 4px"><ArrowDown /></el-icon>
            </el-button>
            <template #dropdown>
              <el-dropdown-menu>
                <el-dropdown-item v-for="(tpl, idx) in RULE_TEMPLATES" :key="idx" :command="tpl">
                  {{ tpl.label }}（{{ tpl.category }}）
                </el-dropdown-item>
              </el-dropdown-menu>
            </template>
          </el-dropdown>
          <el-button type="primary" @click="addRule()">添加规则</el-button>
        </div>
      </template>

      <div class="rules-filter-row">
        <el-select v-model="catFilter" style="width: 140px">
          <el-option label="全部分类" value="" />
          <el-option v-for="c in ruleCategories" :key="c" :label="c" :value="c" />
        </el-select>
        <el-input
          v-model="ruleSearch"
          clearable
          placeholder="搜索正则或说明…"
          style="width: 200px; max-width: 100%"
        />
        <el-button size="small" @click="setAllEnabled(1)">全部启用</el-button>
        <el-button size="small" @click="setAllEnabled(0)">全部停用</el-button>
        <el-button size="small" @click="exportRules">导出规则</el-button>
        <el-button size="small" @click="importInput?.click()">导入规则</el-button>
        <input
          ref="importInput"
          type="file"
          accept=".json,application/json"
          style="display: none"
          @change="onImportFile"
        />
        <span class="tip" style="margin-left: auto">
          判定顺序：#标签 → 限定频道规则 → 类型字段（强信号）→ 通用正则 → 类型字段（泛题材词兜底）；数字越小越先匹配
        </span>
      </div>

      <el-table :data="filteredRules" size="small" class="pc-only-table">
        <el-table-column label="优先级" width="126">
          <template #default="{ row }">
            <el-input-number
              v-model="row.priority"
              :min="1"
              :max="9999"
              :step="1"
              :step-strictly="true"
              :precision="0"
              style="width: 108px"
            />
            <div v-if="priorityWarn(row)" class="regex-err">{{ priorityWarn(row) }}</div>
          </template>
        </el-table-column>
        <el-table-column label="正则" min-width="220">
          <template #default="{ row }">
            <el-input v-model="row.pattern" class="mono" placeholder="正则表达式" @blur="checkPattern(row)" />
            <div v-if="patternErrors[row._key]" class="regex-err">{{ patternErrors[row._key] }}</div>
          </template>
        </el-table-column>
        <el-table-column label="匹配范围" width="118">
          <template #default="{ row }">
            <el-select v-model="row.scope">
              <el-option label="整条消息" value="full" />
              <el-option label="仅标题行" value="headline" />
            </el-select>
          </template>
        </el-table-column>
        <el-table-column label="分类" width="148">
          <template #default="{ row }">
            <el-select v-model="row.category" filterable allow-create>
              <el-option v-for="r in routes" :key="r.category" :label="r.category" :value="r.category" />
            </el-select>
            <div v-if="categoryWarn(row)" class="regex-err">{{ categoryWarn(row) }}</div>
          </template>
        </el-table-column>
        <el-table-column label="限定频道" width="190">
          <template #default="{ row }">
            <el-select
              v-model="row.channels"
              multiple
              filterable
              allow-create
              default-first-option
              collapse-tags
              collapse-tags-tooltip
              placeholder="全部频道"
            >
              <el-option v-for="c in channelOptions" :key="c" :label="c" :value="c" />
            </el-select>
            <div v-if="channelWarn(row)" class="regex-err">{{ channelWarn(row) }}</div>
          </template>
        </el-table-column>
        <el-table-column label="说明" min-width="120">
          <template #default="{ row }">
            <el-input v-model="row.note" maxlength="120" placeholder="可选中文说明" />
          </template>
        </el-table-column>
        <el-table-column label="启用" width="64">
          <template #default="{ row }">
            <el-switch v-model="row.enabled" :active-value="1" :inactive-value="0" />
          </template>
        </el-table-column>
        <el-table-column label="操作" width="186" fixed="right">
          <template #default="{ row }">
            <div class="table-actions">
              <el-button text size="small" :disabled="Boolean(catFilter || ruleSearch) || isFirst(row)" @click="moveRule(row, -1)">上移</el-button>
              <el-button text size="small" :disabled="Boolean(catFilter || ruleSearch) || isLast(row)" @click="moveRule(row, 1)">下移</el-button>
              <el-button type="danger" text @click="removeRule(row)">删除</el-button>
            </div>
          </template>
        </el-table-column>
        <template #empty>
          <el-empty :image-size="60" description="暂无匹配的规则">
            <el-button v-if="catFilter || ruleSearch" size="small" @click="catFilter = ''; ruleSearch = ''">清空筛选</el-button>
            <el-button v-else type="primary" size="small" @click="addRule()">添加第一条规则</el-button>
          </el-empty>
        </template>
      </el-table>

      <div class="mobile-card-list">
        <el-empty v-if="!filteredRules.length" :image-size="56" description="暂无匹配的规则">
          <el-button v-if="catFilter || ruleSearch" size="small" @click="catFilter = ''; ruleSearch = ''">清空筛选</el-button>
          <el-button v-else type="primary" size="small" @click="addRule()">添加第一条规则</el-button>
        </el-empty>
        <div v-for="row in filteredRules" :key="row._key" class="m-card-item">
          <div class="m-card-head">
            <div style="display: flex; align-items: center; gap: 8px; flex: 1; min-width: 0">
              <span class="m-card-meta" style="flex: none">优先级</span>
              <el-input-number v-model="row.priority" :min="1" :max="9999" :step="1" :step-strictly="true" :precision="0" style="width: 112px" />
            </div>
            <el-switch v-model="row.enabled" :active-value="1" :inactive-value="0" />
          </div>
          <div v-if="priorityWarn(row)" class="regex-err">{{ priorityWarn(row) }}</div>
          <el-input v-model="row.pattern" class="mono" placeholder="正则表达式" @blur="checkPattern(row)" />
          <div v-if="patternErrors[row._key]" class="regex-err">{{ patternErrors[row._key] }}</div>
          <div style="display: grid; grid-template-columns: 1fr 1fr; gap: 8px">
            <el-select v-model="row.scope" style="width: 100%">
              <el-option label="整条消息" value="full" />
              <el-option label="仅标题行" value="headline" />
            </el-select>
            <el-select v-model="row.category" filterable allow-create style="width: 100%">
              <el-option v-for="r in routes" :key="r.category" :label="r.category" :value="r.category" />
            </el-select>
          </div>
          <div v-if="categoryWarn(row)" class="regex-err">{{ categoryWarn(row) }}</div>
          <el-select v-model="row.channels" multiple filterable allow-create default-first-option collapse-tags collapse-tags-tooltip placeholder="限定频道（留空=全部）" style="width: 100%">
            <el-option v-for="c in channelOptions" :key="c" :label="c" :value="c" />
          </el-select>
          <div v-if="channelWarn(row)" class="regex-err">{{ channelWarn(row) }}</div>
          <el-input v-model="row.note" maxlength="120" placeholder="可选中文说明" />
          <div class="m-card-actions">
            <el-button text size="small" :disabled="Boolean(catFilter || ruleSearch) || isFirst(row)" @click="moveRule(row, -1)">上移</el-button>
            <el-button text size="small" :disabled="Boolean(catFilter || ruleSearch) || isLast(row)" @click="moveRule(row, 1)">下移</el-button>
            <el-button type="danger" text size="small" @click="removeRule(row)">删除</el-button>
          </div>
        </div>
      </div>

      <div class="btn-row end" style="margin-top: 14px">
        <span v-if="dirtyRules" class="tip-text">修改需点击「保存规则」后生效</span>
        <el-button :disabled="!dirtyRules" :loading="cancelingRules" @click="cancelRules">取消更改</el-button>
        <el-button type="primary" :disabled="!dirtyRules || cancelingRules || savingRules" :loading="savingRules" @click="saveRules">保存规则</el-button>
      </div>
    </el-card>

    <RuleSandboxCard @create-rule="createRuleFromText" @add-blacklist="addBlacklistFromText" />
    <TypeFieldCard :categories="ruleCategories" />
    <BlacklistCard ref="blacklistCardRef" />

    <!-- 使用帮助 -->
    <RuleHelpDialog v-model="helpVisible" />

    <SaveDock
      :visible="dirtyRules"
      hint="规则有未保存的更改"
      button-text="保存规则"
      :canceling="cancelingRules"
      @save="saveRules"
      @cancel="cancelRules"
    />
  </div>
</template>

<script setup>
import { computed, nextTick, onMounted, ref, watch } from 'vue'
import { ElMessage } from 'element-plus'
import { ArrowDown } from '@element-plus/icons-vue'
import { api, errMsg, saveOk } from '../api'
import { alertWarning, confirmAction } from '../composables/confirmDialog'
import { useUnsavedGuard } from '../composables/unsavedGuard'
import SaveDock from '../components/SaveDock.vue'
import BlacklistCard from '../components/rules/BlacklistCard.vue'
import RuleSandboxCard from '../components/rules/RuleSandboxCard.vue'
import TypeFieldCard from '../components/rules/TypeFieldCard.vue'
import RuleHelpDialog from '../components/rules/RuleHelpDialog.vue'
import {
  RULE_TEMPLATES,
  exportRulesJson,
  normChan,
  parseAndImportRulesFile,
} from '../components/rules/ruleIO'

const rules = ref([])
const routes = ref([])
const channels = ref([])
const dirtyRules = ref(false)
const helpVisible = ref(false)
const catFilter = ref('')
const ruleSearch = ref('')
const blacklistCardRef = ref(null)
const importInput = ref(null)
const patternErrors = ref({})
const savingRules = ref(false)
let suppressWatch = false
let keySeq = 0
const nextKey = () => `r${++keySeq}`

const channelOptions = computed(() => {
  const set = new Set()
  channels.value.forEach((c) => { if (c?.name) set.add(normChan(c.name)) })
  rules.value.forEach((r) => (r.channels || []).forEach((c) => { if (c) set.add(normChan(c)) }))
  set.delete('')
  return [...set].sort()
})

const knownChannelSet = computed(() => {
  const set = new Set()
  channels.value.forEach((c) => { if (c?.name) set.add(normChan(c.name)) })
  set.delete('')
  return set
})

const routeCategorySet = computed(() => new Set(routes.value.map((r) => r.category).filter(Boolean)))

const ruleCategories = computed(() => {
  const set = new Set(routes.value.map((r) => r.category).filter(Boolean))
  rules.value.forEach((r) => { if (r.category) set.add(r.category) })
  return [...set]
})

const priorityCounts = computed(() => {
  const m = {}
  rules.value.forEach((r) => {
    if (!r.enabled) return
    const p = Number(r.priority)
    if (!Number.isFinite(p)) return
    m[p] = (m[p] || 0) + 1
  })
  return m
})

const priorityWarn = (row) => (
  row.enabled && (priorityCounts.value[Number(row.priority)] || 0) > 1 ? '优先级重复' : ''
)
const categoryWarn = (row) => (
  row.category && !routeCategorySet.value.has(row.category) ? '未配置目录映射，命中后将跳过' : ''
)
const unknownChannels = (row) => {
  if (!knownChannelSet.value.size) return []
  return [...new Set((row.channels || []).map(normChan).filter((c) => c && !knownChannelSet.value.has(c)))]
}
const channelWarn = (row) => {
  const unknown = unknownChannels(row)
  return unknown.length ? `含未添加频道：${unknown.join('、')}` : ''
}

const filteredRules = computed(() => {
  const q = ruleSearch.value.trim().toLowerCase()
  return rules.value.filter((r) => {
    if (catFilter.value && r.category !== catFilter.value) return false
    if (q && !String(r.pattern || '').toLowerCase().includes(q) && !String(r.note || '').toLowerCase().includes(q)) {
      return false
    }
    return true
  })
})

// 与后端保存同口径的正则校验（Python re + 长度 + 回溯风险），由 /api/rules/validate 返回原文错误
const validatePatterns = async (patterns) => {
  const out = []
  for (let i = 0; i < patterns.length; i += 500) {
    const chunk = patterns.slice(i, i + 500)
    const { data } = await api.post('/api/rules/validate', { patterns: chunk })
    for (const item of data.results || []) out.push({ ...item, index: item.index + i })
  }
  return out
}

const setPatternError = (key, err) => {
  const next = { ...patternErrors.value }
  if (err) next[key] = err
  else delete next[key]
  patternErrors.value = next
}

const checkPattern = async (row) => {
  if (!row?._key) return
  const s = String(row.pattern || '').trim()
  if (!s) { setPatternError(row._key, ''); return }
  try {
    const results = await validatePatterns([s])
    if (rules.value.includes(row)) setPatternError(row._key, results[0]?.error || '')
  } catch {
    // 单行校验失败不打断编辑，保存时会统一校验兜底
  }
}

watch(rules, () => {
  if (!suppressWatch) dirtyRules.value = true
}, { deep: true })

const loadRules = async () => {
  try {
    const { data } = await api.get('/api/rules')
    suppressWatch = true
    const errs = {}
    rules.value = (data.rules || []).map((r) => {
      const key = nextKey()
      if (r.pattern_error) errs[key] = r.pattern_error
      return {
        ...r,
        _key: key,
        note: r.note || '',
        scope: r.scope === 'headline' ? 'headline' : 'full',
        channels: Array.isArray(r.channels) ? r.channels : [],
      }
    })
    patternErrors.value = errs
    routes.value = data.routes || []
    await nextTick()
    suppressWatch = false
    dirtyRules.value = false
  } catch (e) { alertWarning({ title: '规则加载失败', message: errMsg(e) }) }
}

const loadChannels = async () => {
  try {
    channels.value = (await api.get('/api/channels')).data || []
  } catch { channels.value = [] }
}

const isFirst = (row) => rules.value.indexOf(row) <= 0
const isLast = (row) => {
  const idx = rules.value.indexOf(row)
  return idx < 0 || idx >= rules.value.length - 1
}

const moveRule = (row, delta) => {
  const idx = rules.value.indexOf(row)
  const target = idx + delta
  if (idx < 0 || target < 0 || target >= rules.value.length) return
  const list = [...rules.value]
  const a = list[idx]
  const b = list[target]
  ;[list[idx], list[target]] = [b, a]
  // 只交换这两条的优先级，保留其他规则的自定义间隔；两者相等时让上移者更小
  const pa = Number(a.priority) || 0
  const pb = Number(b.priority) || 0
  if (pa === pb) {
    b.priority = Math.max(1, pa - 1)
    a.priority = Math.min(9999, pa + 1)
  } else {
    a.priority = pb
    b.priority = pa
  }
  rules.value = list
  dirtyRules.value = true
}

const renumberRules = () => {
  const list = [...rules.value].sort((a, b) => (Number(a.priority) || 0) - (Number(b.priority) || 0))
  list.forEach((r, i) => { r.priority = (i + 1) * 10 })
  rules.value = list
  dirtyRules.value = true
  ElMessage.success('已按优先级重排并整理为 10 间隔序号（记得保存规则）')
}

const removeRule = async (row) => {
  if (!await confirmAction({
    title: '删除这条规则？',
    message: '删除后将把该规则从当前规则列表移除，需点击「保存规则」后才会生效。',
    confirmText: '删除',
    danger: true,
  })) return
  const idx = rules.value.indexOf(row)
  if (idx >= 0) rules.value.splice(idx, 1)
  dirtyRules.value = true
}

const addRule = (preset = {}) => {
  const maxPri = rules.value.reduce((m, r) => Math.max(m, Number(r.priority) || 0), 0)
  rules.value.push({
    _key: nextKey(),
    pattern: preset.pattern || '',
    category: preset.category || '',
    note: preset.note || '',
    priority: maxPri ? maxPri + 10 : 50,
    enabled: 1,
    scope: preset.scope === 'headline' ? 'headline' : 'full',
    channels: Array.isArray(preset.channels) ? [...preset.channels] : [],
  })
  dirtyRules.value = true
}

const setAllEnabled = (val) => {
  if (!rules.value.length) return
  rules.value.forEach((r) => { r.enabled = val })
  dirtyRules.value = true
  ElMessage.success(val ? '已全部启用（记得保存规则）' : '已全部停用（记得保存规则）')
}

const exportRules = () => exportRulesJson(rules.value)

const onImportFile = async (ev) => {
  const file = ev.target?.files?.[0]
  if (ev.target) ev.target.value = ''
  if (!file) return
  const toAdd = await parseAndImportRulesFile(file, rules.value, validatePatterns, nextKey)
  if (toAdd.length) {
    rules.value.push(...toAdd)
    dirtyRules.value = true
  }
}

const insertTemplate = (tpl) => addRule(tpl)
const createRuleFromText = (text) => {
  const firstLine = String(text || '').split(/\r?\n/).find((l) => l.trim()) || ''
  const escaped = firstLine.trim().slice(0, 40).replace(/[.*+?^${}()|[\]\\]/g, '\\$&')
  addRule({ pattern: escaped, note: '由测试沙盒生成' })
  ElMessage.success('已添加到规则列表末尾，请补充分类并保存')
}
const addBlacklistFromText = (text) => blacklistCardRef.value?.prefillKeyword(text)

const cancelingRules = ref(false)

const cancelRules = async () => {
  const ok = await confirmAction({
    title: '放弃未保存的规则更改？',
    message: '将丢弃当前在匹配规则页中尚未保存的所有修改，并还原为上次已保存的规则。',
    confirmText: '放弃更改',
    cancelText: '继续编辑',
    type: 'warning',
    danger: true,
  })
  if (!ok) return
  cancelingRules.value = true
  try {
    await loadRules()
    saveOk('已取消更改', '已还原为上次保存的匹配规则')
  } finally {
    cancelingRules.value = false
  }
}

const saveRules = async () => {
  for (let i = 0; i < rules.value.length; i++) {
    const r = rules.value[i]
    const p = Number(r.priority)
    if (!Number.isInteger(p) || p < 1 || p > 9999) {
      alertWarning({ title: '规则配置无效', message: `第 ${i + 1} 条规则的优先级必须是 1 ~ 9999 之间的整数` })
      return
    }
    if (!r.pattern?.trim() || !r.category?.trim()) {
      alertWarning({ title: '规则配置无效', message: `第 ${i + 1} 条规则的正则与分类不能为空` })
      return
    }
  }
  savingRules.value = true
  try {
    const results = await validatePatterns(rules.value.map((r) => String(r.pattern || '').trim()))
    const errs = {}
    let firstErr = ''
    results.forEach((res, idx) => {
      if (!res.error) return
      const row = rules.value[idx]
      if (row?._key) errs[row._key] = res.error
      if (!firstErr) firstErr = `第 ${idx + 1} 条规则的${res.error}`
    })
    if (Object.keys(errs).length) {
      patternErrors.value = { ...patternErrors.value, ...errs }
      alertWarning({ title: '规则配置无效', message: firstErr })
      return
    }
    const payload = rules.value.map((r) => ({
      pattern: String(r.pattern || '').trim(),
      category: String(r.category || '').trim(),
      priority: Number(r.priority),
      enabled: r.enabled ? 1 : 0,
      note: r.note || '',
      scope: r.scope === 'headline' ? 'headline' : 'full',
      channels: Array.isArray(r.channels) ? r.channels : [],
    }))
    const { data } = await api.put('/api/rules', { rules: payload })
    const nextErrs = { ...patternErrors.value }
    for (const r of rules.value) if (r._key) delete nextErrs[r._key]
    patternErrors.value = nextErrs
    dirtyRules.value = false
    saveOk('规则已保存', '匹配规则更改已生效')
    const warnings = Array.isArray(data?.warnings) ? data.warnings : []
    if (warnings.length) {
      await alertWarning({
        title: `规则已保存，但有 ${warnings.length} 条提示`,
        message: warnings.slice(0, 8).join('；') + (warnings.length > 8 ? `；等共 ${warnings.length} 条` : ''),
      })
    }
  } catch (e) { alertWarning({ title: '规则保存失败', message: errMsg(e) }) } finally { savingRules.value = false }
}

const resetRules = async () => {
  if (!await confirmAction({
    title: '恢复默认规则？',
    message: '自定义规则将被覆盖，目录映射保留。',
    confirmText: '恢复默认',
    danger: true,
  })) return
  try {
    const { data } = await api.post('/api/rules/reset')
    await loadRules()
    saveOk('已恢复默认', `已载入 ${data.count} 条最新内置规则，缺失的默认分类目录已补齐`)
  } catch (e) { alertWarning({ title: '恢复默认规则失败', message: errMsg(e) }) }
}

useUnsavedGuard(dirtyRules)
onMounted(() => {
  loadRules()
  loadChannels()
})
</script>

<style scoped>
.rules-filter-row { display: flex; align-items: center; gap: 10px; flex-wrap: wrap; margin-bottom: 10px; }
.tip { color: var(--saas-text-sub); font-size: var(--fs-caption); }
.tip-text { color: var(--el-color-warning); font-size: var(--fs-caption); }
.regex-err { color: var(--el-color-danger); font-size: var(--fs-caption); margin-top: 3px; }
</style>
