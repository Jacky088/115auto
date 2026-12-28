<template>
  <el-card shadow="never" class="page-card">
    <template #header>
      <div class="toolbar" style="margin-bottom: 0">
        <div style="display: flex; align-items: center; gap: 8px">
          <span>类型字段映射</span>
          <el-tag size="small" class="count-tag">共 {{ rows.length }} 个分类</el-tag>
          <el-tag v-if="customized" size="small" type="info">已自定义</el-tag>
          <el-tag v-else size="small" type="info" effect="plain">内置默认</el-tag>
          <el-tooltip
            content="识别消息中的「类型: 动画, 动作冒险」字段并按下方顺序推断分类；强信号词（动画/纪录片/综艺/少儿/剧种词）优先于通用正则，泛题材词（剧情/犯罪/动作等）仅作通用正则未命中后的兜底。#标签 与限定频道规则仍优先于类型字段。"
            placement="top"
            effect="dark"
          >
            <el-icon class="info-tip-icon" :size="14" tabindex="0" aria-label="查看类型字段映射说明"><InfoFilled /></el-icon>
          </el-tooltip>
        </div>
        <el-tag v-if="dirty" type="danger" effect="plain" size="small">● 有未保存的更改</el-tag>
        <el-button v-if="dirty" size="small" :disabled="saving" @click="load">取消</el-button>
        <el-button v-if="dirty" type="primary" size="small" :loading="saving" :disabled="saving" @click="save">保存映射</el-button>
        <el-button :loading="resetting" :disabled="saving" @click="resetDefault">恢复默认</el-button>
        <el-button type="primary" plain @click="addRow">添加分类</el-button>
      </div>
    </template>

    <div class="feature-switches-grid" style="margin-bottom: 10px">
      <div class="feature-switch-pill" :class="{ 'is-active': enabled }">
        <div class="feature-meta">
          <span class="feature-name">启用类型字段推断</span>
          <span class="feature-hint">消息带「类型: …」字段时自动推断分类；关闭后仅按 #标签、限定频道规则与正则规则判定</span>
        </div>
        <el-switch v-model="enabled" />
      </div>
    </div>

    <p class="tip-box">
      从上到下依次判定，命中即采用：每个分类可填多个类型词（逗号或空格分隔），类型词优先整词相等匹配、再按子串包含兜底（如 类型: 动画, 动作冒险 → 动漫）。只匹配字段行本身，不扫描简介正文；动画/纪录片/综艺/少儿/剧种词等强信号优先于通用正则，剧情/犯罪/动作等泛题材词仅作通用正则未命中后的兜底；均未命中时继续按正则规则匹配。
    </p>
    <p v-if="warnings.length" class="tip-box is-warn">
      映射提示：<span v-for="(w, i) in warnings" :key="i">{{ w }}{{ i < warnings.length - 1 ? '；' : '' }}</span>
    </p>
    <p v-if="!enabled" class="tip-box is-warn">
      类型字段推断已关闭：消息中的「类型: …」字段不再参与分类，下方映射仅保留配置不生效。
    </p>

    <el-table :data="rows" size="small" class="pc-only-table" empty-text="暂无映射（将使用内置默认映射）">
      <el-table-column label="顺序" width="64">
        <template #default="{ $index }">{{ $index + 1 }}</template>
      </el-table-column>
      <el-table-column label="分类" width="180">
        <template #default="{ row }">
          <el-select v-model="row.category" filterable allow-create default-first-option placeholder="选择或输入分类">
            <el-option v-for="c in categories" :key="c" :label="c" :value="c" />
          </el-select>
        </template>
      </el-table-column>
      <el-table-column label="类型词（逗号分隔）" min-width="300">
        <template #default="{ row }">
          <el-input v-model="row.wordsText" placeholder="如：动画, 动漫, 番剧, 国漫" />
        </template>
      </el-table-column>
      <el-table-column label="操作" width="164" align="center" fixed="right">
        <template #default="{ $index }">
          <div class="table-actions">
            <el-button text size="small" :disabled="$index === 0" @click="moveRow($index, -1)">上移</el-button>
            <el-button text size="small" :disabled="$index === rows.length - 1" @click="moveRow($index, 1)">下移</el-button>
            <el-button type="danger" text size="small" @click="removeRow($index)">删除</el-button>
          </div>
        </template>
      </el-table-column>
    </el-table>
    <div class="mobile-card-list">
      <el-empty v-if="!rows.length" :image-size="56" description="暂无映射（将使用内置默认映射）" />
      <div v-for="(row, $index) in rows" :key="$index" class="m-card-item">
        <div class="m-card-head">
          <el-tag size="small" effect="plain">#{{ $index + 1 }}</el-tag>
          <el-select v-model="row.category" filterable allow-create default-first-option placeholder="选择或输入分类" style="flex: 1; min-width: 0">
            <el-option v-for="c in categories" :key="c" :label="c" :value="c" />
          </el-select>
        </div>
        <el-input v-model="row.wordsText" placeholder="类型词（逗号分隔）：如 动画, 动漫" />
        <div class="m-card-actions">
          <el-button text size="small" :disabled="$index === 0" @click="moveRow($index, -1)">上移</el-button>
          <el-button text size="small" :disabled="$index === rows.length - 1" @click="moveRow($index, 1)">下移</el-button>
          <el-button type="danger" text size="small" @click="removeRow($index)">删除</el-button>
        </div>
      </div>
    </div>

    <div class="btn-row end" style="margin-top: 14px">
      <span v-if="dirty" style="font-size: var(--fs-caption); color: var(--el-color-warning)">修改需点击「保存映射」后生效</span>
      <el-button :disabled="!dirty" :loading="saving" @click="load">取消更改</el-button>
      <el-button type="primary" :disabled="!dirty || saving" :loading="saving" @click="save">保存映射</el-button>
    </div>
  </el-card>
</template>

<script setup>
import { nextTick, onMounted, ref, watch } from 'vue'
import { InfoFilled } from '@element-plus/icons-vue'
import { api, errMsg, saveOk } from '../../api'
import { alertWarning, confirmAction } from '../../composables/confirmDialog'
import { useUnsavedGuard } from '../../composables/unsavedGuard'

defineProps({
  categories: { type: Array, default: () => [] },
})

const rows = ref([])
const enabled = ref(true)
const dirty = ref(false)
const saving = ref(false)
const resetting = ref(false)
const customized = ref(false)
const warnings = ref([])
let suppress = false

const toRows = (list) => (list || []).map((e) => ({
  category: String(e?.category || ''),
  wordsText: Array.isArray(e?.words) ? e.words.join(', ') : String(e?.words || ''),
}))

const load = async () => {
  try {
    const { data } = await api.get('/api/rules')
    suppress = true
    enabled.value = data.type_field_enabled !== false
    customized.value = !!data.type_word_map_customized
    warnings.value = Array.isArray(data.type_word_map_warnings) ? data.type_word_map_warnings : []
    rows.value = toRows(data.type_word_map)
    await nextTick()
    suppress = false
    dirty.value = false
  } catch (e) {
    alertWarning({ title: '类型字段映射加载失败', message: errMsg(e) })
  }
}

watch(rows, () => { if (!suppress) dirty.value = true }, { deep: true })
watch(enabled, () => { if (!suppress) dirty.value = true })

const addRow = () => {
  rows.value.push({ category: '', wordsText: '' })
}

const removeRow = async (idx) => {
  if (!await confirmAction({
    title: '删除这个分类映射？',
    message: '删除后需点击「保存映射」才会生效。',
    confirmText: '删除',
    danger: true,
  })) return
  rows.value.splice(idx, 1)
}

const moveRow = (idx, delta) => {
  const target = idx + delta
  if (target < 0 || target >= rows.value.length) return
  const list = [...rows.value]
  ;[list[idx], list[target]] = [list[target], list[idx]]
  rows.value = list
}

const buildPayload = () => {
  const out = []
  const seen = new Set()
  for (let i = 0; i < rows.value.length; i++) {
    const r = rows.value[i]
    const category = String(r.category || '').trim()
    const words = String(r.wordsText || '')
      .split(/[,，、/|｜;；\s]+/)
      .map((w) => w.trim())
      .filter(Boolean)
    if (!category) {
      alertWarning({ title: '映射配置无效', message: `第 ${i + 1} 行的分类不能为空` })
      return null
    }
    if (seen.has(category)) {
      alertWarning({ title: '映射配置无效', message: `分类「${category}」重复出现，请合并为一行` })
      return null
    }
    if (!words.length) {
      alertWarning({ title: '映射配置无效', message: `分类「${category}」至少填写一个类型词` })
      return null
    }
    seen.add(category)
    out.push({ category, words })
  }
  return out
}

const save = async () => {
  const map = buildPayload()
  if (map === null) return
  saving.value = true
  try {
    await api.put('/api/rules', { type_field_enabled: enabled.value, type_word_map: map })
    await load()
    saveOk('类型字段映射已保存', '类型字段推断配置已生效')
  } catch (e) {
    alertWarning({ title: '类型字段映射保存失败', message: errMsg(e) })
  } finally {
    saving.value = false
  }
}

const resetDefault = async () => {
  if (!await confirmAction({
    title: '恢复默认类型词映射？',
    message: '自定义的类型词映射将被清除并回落为内置默认映射（内置默认升级时自动跟随），类型字段推断开关保持不变。',
    confirmText: '恢复默认',
    danger: true,
  })) return
  resetting.value = true
  try {
    // 传空数组 = 清空自定义配置，回落到内置默认（不把默认映射写成自定义快照）
    await api.put('/api/rules', { type_field_enabled: enabled.value, type_word_map: [] })
    await load()
    saveOk('已恢复默认映射', '类型字段映射已还原为内置默认')
  } catch (e) {
    alertWarning({ title: '恢复默认映射失败', message: errMsg(e) })
  } finally {
    resetting.value = false
  }
}

useUnsavedGuard(dirty)
onMounted(load)
</script>
