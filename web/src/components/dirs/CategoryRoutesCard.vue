<template>
  <div>
  <!-- 分类 → 目录 映射 -->
  <el-card shadow="never" class="page-card">
    <template #header>
      <div class="toolbar routes-header-toolbar" style="margin-bottom: 0">
        <div style="display: flex; align-items: center; gap: 8px">
          <span class="title-with-soft"><SoftIcon name="folder" tone="amber" size="sm" />分类 → 目录 映射</span>
          <el-tag size="small" class="count-tag">共 {{ routes.length }} 个分类</el-tag>
        </div>
        <div class="add-cat-row">
          <el-input v-model="newCat" placeholder="新分类名" class="new-cat-input" @keyup.enter="addRoute" />
          <el-button class="add-cat-btn" @click="addRoute">添加分类</el-button>
        </div>
        <div v-if="dirtyRoutes" class="routes-dirty-row">
          <el-tag type="danger" effect="plain" size="small">● 有未保存的更改</el-tag>
          <el-button type="primary" size="small" :loading="saving" :disabled="saving" @click="saveRoutes">保存目录映射</el-button>
        </div>
        <div class="unclassified-block">
          <div class="unclassified-row">
            <span class="unclassified-label">
              <span>未分类动作</span>
              <el-tooltip :content="unclassifiedTip" placement="top" effect="dark">
                <el-icon class="info-tip-icon" :size="14" tabindex="0" aria-label="查看未分类动作说明"><InfoFilled /></el-icon>
              </el-tooltip>
              <span>：</span>
            </span>
            <el-select v-model="unclassifiedAction" class="unclassified-select" filterable allow-create
                       default-first-option @change="onUnclassifiedChange">
              <el-option label="跳过（不转存、不云下载）" value="skip" />
              <el-option label="/待整理" value="/待整理" />
            </el-select>
          </div>
        </div>
      </div>
    </template>
    <p class="page-tip">
      本页设置各分类的转存位置（分享转存 / 云下载可分目录）。资源如何被判定为某个分类，
      由频道消息自带的标签（#电影 / #剧集 等）与「匹配规则」页的正则规则共同决定；黑名单只负责拦截，不参与分类。
      云下载目录留空时跟随分享转存目录；若分享目录设为「跳过」，云下载也会跟随跳过，需要云下载时请单独选择云下载目录。
    </p>
    <el-table :data="routes" size="small" class="pc-only-table">
      <el-table-column label="分类" width="150">
        <template #default="{ row }">
          <div style="display: flex; align-items: center; gap: 6px; flex-wrap: wrap">
            <CategoryTag :category="row.category" />
            <el-tooltip v-if="amRefCount(row.category)" placement="top" effect="dark"
                        :content="`有 ${amRefCount(row.category)} 条归档规则按该分类限定认领文件；删除或改名时这些规则会同步清空/改名`">
              <el-tag size="small" type="warning" effect="plain">归档 {{ amRefCount(row.category) }}</el-tag>
            </el-tooltip>
          </div>
        </template>
      </el-table-column>
      <el-table-column label="分享转存目录" min-width="220">
        <template #default="{ row }">
          <el-button class="dir-btn" :class="{ 'dir-skip': isSkip(row.target_dir) }"
                     @click="openPicker(row, 'target')">
            <el-icon><FolderOpened /></el-icon>
            <span>{{ isSkip(row.target_dir) ? '跳过（不转存）' : (row.target_dir || '请选择目录') }}</span>
          </el-button>
        </template>
      </el-table-column>
      <el-table-column label="云下载目录" min-width="220">
        <template #default="{ row }">
          <el-button class="dir-btn" :class="{ 'dir-empty': !row.offline_dir, 'dir-skip': isSkip(row.target_dir) && !row.offline_dir }"
                     @click="openPicker(row, 'offline')">
            <el-icon><FolderOpened /></el-icon>
            <span>{{ offlineLabel(row) }}</span>
          </el-button>
        </template>
      </el-table-column>
      <el-table-column label="操作" width="76" align="center" fixed="right">
        <template #default="{ $index }">
          <div class="table-actions">
            <el-button type="danger" text size="small" @click="removeRoute($index)">删除</el-button>
          </div>
        </template>
      </el-table-column>
    </el-table>
    <div class="mobile-card-list">
      <el-empty v-if="!routes.length" :image-size="56" description="暂无分类路由" />
      <div v-for="(row, $index) in routes" :key="row.category + '-' + $index" class="m-card-item">
        <div class="m-card-head">
          <div class="m-card-title" style="display: flex; align-items: center; gap: 6px; flex-wrap: wrap">
            <CategoryTag :category="row.category" />
            <el-tag v-if="amRefCount(row.category)" size="small" type="warning" effect="plain">归档 {{ amRefCount(row.category) }}</el-tag>
          </div>
          <el-button type="danger" text size="small" @click="removeRoute($index)">删除</el-button>
        </div>
        <div style="display: flex; flex-direction: column; gap: 6px">
          <div style="display: flex; align-items: center; gap: 8px">
            <span class="m-card-meta" style="width: 56px; flex: none">分享：</span>
            <el-button class="dir-btn" style="flex: 1; min-width: 0" :class="{ 'dir-skip': isSkip(row.target_dir) }"
                       @click="openPicker(row, 'target')">
              <el-icon><FolderOpened /></el-icon>
              <span>{{ isSkip(row.target_dir) ? '跳过（不转存）' : (row.target_dir || '请选择目录') }}</span>
            </el-button>
          </div>
          <div style="display: flex; align-items: center; gap: 8px">
            <span class="m-card-meta" style="width: 56px; flex: none">云下载：</span>
            <el-button class="dir-btn" style="flex: 1; min-width: 0" :class="{ 'dir-empty': !row.offline_dir, 'dir-skip': isSkip(row.target_dir) && !row.offline_dir }"
                       @click="openPicker(row, 'offline')">
              <el-icon><FolderOpened /></el-icon>
              <span>{{ offlineLabel(row) }}</span>
            </el-button>
          </div>
        </div>
      </div>
    </div>
    <div class="tip-box" style="margin-top: 12px; display: flex; align-items: center; justify-content: space-between; gap: 8px; flex-wrap: wrap">
      <span>如需配置「分享追更」或「按文件名去重」策略，请前往「系统设置 → 转存控制」。</span>
      <el-button link type="primary" size="small" @click="$router.push('/settings?tab=transfer')">前往「系统设置 → 转存控制」→</el-button>
    </div>
    <div class="btn-row end" style="margin-top: 14px">
      <span v-if="dirtyRoutes" class="tip-text">修改需点击「保存目录映射」后生效</span>
      <el-button type="primary" :loading="saving" :disabled="!dirtyRoutes || saving" @click="saveRoutes">保存目录映射</el-button>
    </div>
  </el-card>

    <DirPicker v-model="pickerVisible" :title="pickerTitle" :allow-skip="pickerKind === 'target'"
               :allow-empty="pickerKind === 'offline'" :memory-key="`routes-${pickerKind}-${pickerRow?.category || ''}`"
               @pick="onPickDir" />
  </div>
</template>

<script setup>
import { computed, nextTick, ref, watch } from 'vue'
import { ElMessage } from 'element-plus'
import { api, errMsg, saveOk } from '../../api'
import { useUnsavedGuard } from '../../composables/unsavedGuard'
import { alertWarning, confirmAction } from '../../composables/confirmDialog'
import DirPicker from '../DirPicker.vue'

const emit = defineEmits(['saved'])

// ---------- 分类转存目录 ----------
const routes = ref([])
const unclassifiedAction = ref('skip')
const amCats = ref({})
let unclassifiedSaved = 'skip'

// 说明文案跟随当前选择：跳过 / 待整理 / 用户自定义目录分别给出对应描述
const unclassifiedTip = computed(() => {
  if (unclassifiedAction.value === 'skip') {
    return '跳过未分类的 TG 频道资源（分享转存与云下载均不处理）。'
  }
  const dir = unclassifiedAction.value || '/待整理'
  return `未分类的 TG 频道资源将转存至 ${dir}（不存在时自动创建）；可手动输入路径后回车并保存。`
})

// 手动输入的未分类目录校验：必须是 / 开头的 115 网盘子目录（与后端校验一致）
const dirError = (p) => {
  if (!p || p === 'skip') return ''
  if (!p.startsWith('/')) return '目录需以 / 开头，填写 115 网盘路径，例如 /未整理'
  if (p === '/') return '不能使用网盘根目录 /，请填写一个子目录，例如 /未整理'
  if (p.includes('\\') || p.includes('\0')) return '目录不能包含反斜杠或非法字符'
  if (p.split('/').some((seg) => seg === '.' || seg === '..')) return '目录不能包含 . 或 ..'
  if (/\s/.test(p)) return '目录不能包含空格，请去掉空格后重试'
  if (p.length > 200) return '目录过长，请控制在 200 个字符以内'
  return ''
}

let savedRoutesJson = '[]'

const onUnclassifiedChange = async (val) => {
  const err = dirError(val)
  if (err) {
    await alertWarning({
      title: '目录格式有误',
      message: err,
      confirmText: '重新输入',
    })
    suppressWatch = true
    unclassifiedAction.value = unclassifiedSaved
    await nextTick()
    suppressWatch = false
    dirtyRoutes.value = JSON.stringify(routes.value) !== savedRoutesJson || unclassifiedAction.value !== unclassifiedSaved
    return
  }
  dirtyRoutes.value = JSON.stringify(routes.value) !== savedRoutesJson || unclassifiedAction.value !== unclassifiedSaved
}
const newCat = ref('')
const dirtyRoutes = ref(false)
const saving = ref(false)

// 目录选择器公共状态
const pickerVisible = ref(false)
const pickerKind = ref('target')
const pickerTitle = ref('选择 115 目录')
let pickerRow = null
let suppressWatch = false

watch([routes, unclassifiedAction], () => {
  if (!suppressWatch) dirtyRoutes.value = true
}, { deep: true })

const load = async () => {
  try {
    const { data } = await api.get('/api/rules')
    suppressWatch = true
    routes.value = data.routes || []
    savedRoutesJson = JSON.stringify(routes.value)
    amCats.value = data.auto_move_categories || {}
    unclassifiedAction.value = data.unclassified_action || 'skip'
    unclassifiedSaved = unclassifiedAction.value
    await nextTick()
    suppressWatch = false
    dirtyRoutes.value = false
  } catch (e) { ElMessage.error(errMsg(e)) }
}

const isSkip = (d) => d === 'skip'
const amRefCount = (cat) => Number(amCats.value?.[cat] || 0)

const offlineLabel = (row) => {
  if (row.offline_dir) return row.offline_dir
  return isSkip(row.target_dir) ? '留空 = 跟随跳过（云下载不处理）' : '留空 = 跟随分享转存'
}

const openPicker = (row, kind) => {
  pickerRow = row
  pickerKind.value = kind
  pickerTitle.value = kind === 'offline'
    ? `为「${row.category}」选择云下载目录`
    : `为「${row.category}」选择分享转存目录`
  pickerVisible.value = true
}

const onPickDir = async (val) => {
  if (!pickerRow) return
  if (String(val || '').trim() === '/') {
    await alertWarning({
      title: '不能选择网盘根目录',
      message: '请为分类选择具体的子目录。',
    })
    return
  }
  if (pickerKind.value === 'target') pickerRow.target_dir = val
  else if (pickerKind.value === 'offline') pickerRow.offline_dir = val
}

const removeRoute = async (idx) => {
  const cat = routes.value[idx]?.category
  const refs = amRefCount(cat)
  if (!await confirmAction({
    title: '删除这条分类映射？',
    message: `删除后需点「保存目录映射」才生效；该分类资源之后将按「未分类动作」处理。`
      + (refs ? `当前有 ${refs} 条归档规则按该分类限定，保存后将自动清空这些规则的分类（回退为不限分类）。` : ''),
    confirmText: '删除',
    danger: true,
  })) return
  routes.value.splice(idx, 1)
  dirtyRoutes.value = true
}

const addRoute = () => {
  const cat = newCat.value.trim()
  if (!cat) return
  if (cat.length > 40) {
    alertWarning({ title: '分类名过长', message: '分类名最多 40 个字符' })
    return
  }
  if (/[\s/\\.]/.test(cat)) {
    alertWarning({ title: '分类名格式有误', message: '分类名不能包含空格、斜杠（/、\\）或点号（.）' })
    return
  }
  if (routes.value.some((r) => r.category === cat)) {
    newCat.value = ''
    alertWarning({ title: '分类已存在', message: `分类「${cat}」已存在，请使用其他名称` })
    return
  }
  routes.value.push({ category: cat, target_dir: `/媒体库/${cat}`, offline_dir: '' })
  newCat.value = ''
  dirtyRoutes.value = true
}

const saveRoutes = async () => {
  if (saving.value) return
  saving.value = true
  const snapshotRoutes = JSON.stringify(routes.value)
  const snapshotUncls = unclassifiedAction.value
  try {
    const { data } = await api.put('/api/rules', {
      routes: routes.value,
      unclassified_action: unclassifiedAction.value,
    })
    const unchangedDuringSave = JSON.stringify(routes.value) === snapshotRoutes && unclassifiedAction.value === snapshotUncls
    unclassifiedSaved = snapshotUncls
    if (unchangedDuringSave) {
      savedRoutesJson = snapshotRoutes
      dirtyRoutes.value = false
    }
    const sync = data?.auto_move_sync || {}
    const parts = []
    for (const x of (sync.renamed || [])) parts.push(`分类「${x.from}」改名为「${x.to}」，已同步 ${x.rules} 条归档规则`)
    for (const x of (sync.cleared || [])) parts.push(`分类「${x.category}」已删除，${x.rules} 条归档规则分类已清空`)
    if (parts.length) {
      saveOk('目录映射已保存', parts.join('；'))
    } else {
      saveOk('目录映射已保存', '分类目录更改已生效')
    }
    if (data?.warnings?.length) {
      ElMessage.warning({ message: data.warnings[0], duration: 6000 })
    }
    if (unchangedDuringSave) await load()
    emit('saved')
  } catch (e) {
    ElMessage.error(errMsg(e))
  } finally {
    saving.value = false
  }
}

useUnsavedGuard(dirtyRoutes)

defineExpose({ load })
</script>
