<template>
  <el-dialog :model-value="modelValue" :title="title" :width="'min(860px, calc(100vw - 48px))'" align-center
             :close-on-click-modal="false" class="app-modal-dialog dir-picker-dialog"
             @update:model-value="emitVisible" @open="onOpen" @closed="onClosed">
    <template #header>
      <div class="app-modal-head" :class="{ 'has-sub': !!subtitle }">
        <SoftIcon :name="icon" :tone="tone" size="sm" />
        <div class="app-modal-head-titles">
          <div class="app-modal-title">{{ title }}</div>
          <div v-if="subtitle" class="app-modal-subtitle" :title="subtitle">{{ subtitle }}</div>
        </div>
      </div>
    </template>

    <!-- 未登录 115 时只提示，不展示目录 -->
    <el-alert v-if="loginErr" type="warning" show-icon :closable="false">
      <template #title>{{ loginErr }}</template>
      <div style="margin-top: 6px">
        <el-button text type="primary" @click="goAccount">去账号管理登录（可扫码或手动导入 Cookie） →</el-button>
      </div>
    </el-alert>

    <div v-else class="dp-head">
      <!-- 最近使用与记忆状态（常显，紧凑一行） -->
      <div class="dp-quick">
        <span class="dp-quick-label">
          <el-icon :size="13"><Clock /></el-icon>
          最近使用
        </span>
        <div class="dp-chips">
          <button v-for="r in recentChips" :key="r.key" type="button" class="dp-chip"
                  :class="{ 'is-current': r.key === currentKey }" :title="r.full" @click="goRecent(r)">
            {{ r.label }}
          </button>
        </div>
        <div class="dp-quick-right">
          <span v-if="remember && memorySaved" class="dp-mem-badge">已记住位置</span>
          <button v-if="hasMemoryData" type="button" class="dp-link-btn" @click="resetMemory">恢复默认</button>
        </div>
      </div>

      <!-- 导航：返回上一级 + 面包屑 + 数量 + 刷新 -->
      <div class="dp-nav">
        <button type="button" class="dp-icon-btn" :disabled="crumbs.length <= 1"
                title="返回上一级" aria-label="返回上一级" @click="goUp">
          <el-icon :size="15"><ArrowUp /></el-icon>
        </button>
        <div ref="crumbsEl" class="dp-crumbs">
          <template v-for="(p, i) in crumbs" :key="`${i}-${p.id}`">
            <span v-if="i > 0" class="dp-sep">/</span>
            <button type="button" class="dp-crumb" :class="{ current: i === crumbs.length - 1 }"
                    :title="p.name" @click="goTo(i)">{{ p.name }}</button>
          </template>
        </div>
        <span class="dp-count">{{ countText }}</span>
        <button type="button" class="dp-icon-btn" title="刷新当前目录" aria-label="刷新当前目录" @click="refreshCurrent">
          <el-icon :size="15"><Refresh /></el-icon>
        </button>
      </div>

      <!-- 搜索与排序（纯本地模糊过滤排序，不额外请求 115 接口） -->
      <div class="dp-toolbar">
        <el-input v-model="searchKeyword" placeholder="搜索当前目录（空格多词 / 跳字）..." clearable class="dp-search">
          <template #prefix><el-icon><Search /></el-icon></template>
        </el-input>
        <el-dropdown trigger="click" class="dp-sort-wrap" @command="onSortCommand">
          <button type="button" class="dp-sort-btn">
            <span>{{ sortLabel }}</span>
            <el-icon :size="12"><ArrowDown /></el-icon>
          </button>
          <template #dropdown>
            <el-dropdown-menu>
              <el-dropdown-item v-for="o in SORT_OPTIONS" :key="o.value" :command="o.value">
                <span class="dp-sort-item">
                  <span>{{ o.label }}</span>
                  <span v-if="sortBy === o.value" class="dp-sort-ck">✓</span>
                </span>
              </el-dropdown-item>
            </el-dropdown-menu>
          </template>
        </el-dropdown>
      </div>

      <div ref="listEl" v-loading="loading" class="dp-list">
        <el-alert v-if="loadErr" :title="loadErr" type="error" show-icon :closable="false" />
        <div v-else-if="!dirs.length && !loading" class="dp-empty">
          <SoftIcon name="folder" tone="amber" />
          <span>当前目录下没有子文件夹</span>
          <small>可直接确定选择此目录，或点击左下角「新建文件夹」</small>
        </div>
        <div v-else-if="!filteredDirs.length && !loading" class="dp-empty">
          <SoftIcon name="folder" tone="amber" />
          <span>未找到匹配「{{ searchKeyword.trim() }}」的文件夹</span>
          <small>试试减少关键词，或返回上一级继续浏览</small>
        </div>
        <div v-for="d in filteredDirs" :key="rowPath(d)" class="dp-row"
             :class="{ 'is-blocked': isBlocked(d.id), 'is-active': isSelected(d.id) }" role="button" tabindex="0"
             :aria-pressed="isSelected(d.id)"
             :aria-label="(isBlocked(d.id) ? '不可选择：' : '选择文件夹：') + d.name"
             @click="onRowClick(d)" @dblclick="onRowDblclick(d)"
             @keydown.enter.prevent="onRowClick(d)" @keydown.space.prevent="onRowClick(d)">
          <SoftIcon name="folder" tone="amber" size="sm" />
          <div class="dp-row-main">
            <span class="dp-name" :title="d.name">{{ d.name }}</span>
            <span v-if="d.mtime || d.ctime" class="dp-row-meta">更新于 {{ fmtTime(d.mtime || d.ctime) }}</span>
          </div>
          <span v-if="d.mtime || d.ctime" class="dp-time">{{ fmtTime(d.mtime || d.ctime) }}</span>
          <button type="button" class="dp-row-arrow" :title="'进入文件夹：' + d.name" :aria-label="'进入文件夹：' + d.name"
                  @click.stop="enter(d)">
            <span class="dp-arrow-lbl">进入</span>
            <el-icon :size="13"><ArrowRight /></el-icon>
          </button>
        </div>
      </div>

      <div v-if="folderTruncated" class="tip-box is-warn dp-trunc-tip">
        当前目录子文件夹超过 500 个，仅展示前 500 个，可前往「网盘文件」页完整浏览。
      </div>

      <!-- 当前目标位置 -->
      <div class="dp-target">
        <SoftIcon name="folder" tone="amber" size="sm" />
        <div class="dp-target-main">
          <span class="dp-target-label">{{ targetLabel }}</span>
          <span class="dp-target-path" :title="pathLabel">{{ pathLabel }}</span>
        </div>
        <label class="dp-mem-switch" title="确认后记住此位置，下次打开自动回到这里">
          <input v-model="remember" type="checkbox" @change="onRememberChange">
          <span class="dp-mem-slider"></span>
          <span class="dp-mem-text">记住此位置</span>
        </label>
      </div>
    </div>

    <template #footer>
      <div class="dp-footer">
        <div class="dp-footer-left">
          <el-button :disabled="needLogin" @click="showMkdir">
            <el-icon><FolderAdd /></el-icon>
            <span>新建文件夹</span>
          </el-button>
          <el-button v-if="allowSkip" @click="pickSpecial('skip')">跳过（不转存）</el-button>
          <el-button v-if="allowEmpty" @click="pickSpecial('')">留空（跟随分享转存目录）</el-button>
        </div>
        <div class="dp-footer-right">
          <el-button @click="emitVisible(false)">取消</el-button>
          <el-button type="primary" :disabled="needLogin" @click="confirm">{{ confirmText }}</el-button>
        </div>
      </div>
    </template>
  </el-dialog>
</template>

<script setup>
import { computed, nextTick, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import { Search } from '@element-plus/icons-vue'
import { api, errMsg } from '../api'
import { alertWarning } from '../composables/confirmDialog'
import { validateEntryName } from './files/clipboardUtils'
import { loadDirPickerMemory, saveDirPickerMemory, clearDirPickerMemory } from '../composables/dirPickerMemory'

const SORT_OPTIONS = [
  { value: 'default', label: '默认排序' },
  { value: 'mtime_desc', label: '时间：最新在前' },
  { value: 'mtime_asc', label: '时间：最早在前' },
  { value: 'name_asc', label: '名称：A → Z' },
]
const SORT_VALUES = SORT_OPTIONS.map((o) => o.value)
const ROOT_CRUMB = { id: 0, name: '根目录' }

const props = defineProps({
  modelValue: Boolean,
  title: { type: String, default: '选择 115 目录' },
  subtitle: { type: String, default: '' },
  icon: { type: String, default: 'folder' },
  tone: { type: String, default: 'amber' },
  confirmText: { type: String, default: '确定' },
  targetLabel: { type: String, default: '将选择' },
  memoryKey: { type: String, default: 'default' },
  allowSkip: Boolean,   // 是否提供「跳过（不转存）」选项
  allowEmpty: Boolean,  // 是否提供「留空」选项（如云下载目录留空 = 跟随分享转存）
  blockedIds: { type: Array, default: () => [] },
})
const emit = defineEmits(['update:modelValue', 'pick', 'pick-node'])

const isBlocked = (id) => props.blockedIds.some((x) => String(x) === String(id))

const router = useRouter()
const loginErr = ref('')
const loading = ref(false)
const loadErr = ref('')
const folderTruncated = ref(false)
const crumbs = ref([{ ...ROOT_CRUMB }])
const dirs = ref([])
const searchKeyword = ref('')
const sortBy = ref('default')
const selectedNode = ref(null)
const recentPaths = ref([])
const remember = ref(true)
const memorySaved = ref(false)

const crumbsEl = ref(null)
const listEl = ref(null)
let loadSeq = 0
let mkdirBusy = false
let restoringMemory = false

const sortLabel = computed(() => (SORT_OPTIONS.find((o) => o.value === sortBy.value) || SORT_OPTIONS[0]).label)
const countText = computed(() => (
  searchKeyword.value.trim()
    ? `匹配 ${filteredDirs.value.length} / 共 ${dirs.value.length} 个`
    : `共 ${dirs.value.length} 个文件夹`
))

const _subseqMatch = (target, tok) => {
  let ti = 0
  for (let i = 0; i < target.length && ti < tok.length; i += 1) {
    if (target[i] === tok[ti]) ti += 1
  }
  return ti === tok.length
}

const _fuzzyMatch = (name, query) => {
  const target = String(name || '').toLowerCase()
  const tokens = String(query || '').trim().toLowerCase().split(/\s+/).filter(Boolean)
  if (!tokens.length) return true
  return tokens.every((tok) => target.includes(tok) || _subseqMatch(target, tok))
}

const filteredDirs = computed(() => {
  const kw = searchKeyword.value.trim()
  let list = kw ? dirs.value.filter((d) => _fuzzyMatch(d.name, kw)) : dirs.value.slice()
  if (sortBy.value === 'mtime_desc') {
    list.sort((a, b) => (Number(b.mtime || b.ctime || 0) - Number(a.mtime || a.ctime || 0)))
  } else if (sortBy.value === 'mtime_asc') {
    list.sort((a, b) => (Number(a.mtime || a.ctime || 0) - Number(b.mtime || b.ctime || 0)))
  } else if (sortBy.value === 'name_asc') {
    list.sort((a, b) => String(a.name || '').localeCompare(String(b.name || ''), 'zh-CN'))
  }
  return list
})

const fmtTime = (ts) => {
  const n = Number(ts || 0)
  if (!n) return ''
  const d = new Date(n * 1000)
  if (Number.isNaN(d.getTime())) return ''
  const pad = (x) => String(x).padStart(2, '0')
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}`
}

const currentCid = computed(() => crumbs.value[crumbs.value.length - 1].id)
// 根目录表示为 /；其余按面包屑逐级拼接（与既有 emit('pick') 路径格式保持一致）
const currentPath = computed(() =>
  crumbs.value.length <= 1 ? '/' : '/' + crumbs.value.slice(1).map((p) => p.name).join('/'))
// 当前选中项（单击行选中，不额外请求列表；双击或点箭头进入）
const isSelected = (id) => !!selectedNode.value && String(selectedNode.value.cid) === String(id)
const pendingNode = computed(() => {
  if (selectedNode.value) return selectedNode.value
  const cur = crumbs.value[crumbs.value.length - 1]
  return {
    cid: String(cur?.id ?? '0'),
    name: cur?.name || '根目录',
    path: currentPath.value,
    ancestorIds: crumbs.value.map((c) => String(c.id)),
  }
})
const pendingPath = computed(() => pendingNode.value?.path || currentPath.value)
// 目标条展示用的友好路径（含已选中的子文件夹）
const pathLabel = computed(() => {
  const names = crumbs.value.map((p) => p.name)
  if (selectedNode.value) names.push(selectedNode.value.name)
  return names.join(' / ')
})
const currentKey = computed(() => pathLabel.value.replace(/ \/ /g, '/'))
// 行的唯一标识 = 该行的完整路径（同目录内文件夹名必不重复，不依赖 115 返回的 id）
const rowPath = (d) => (currentPath.value === '/' ? '' : currentPath.value) + '/' + d.name

const recentChips = computed(() => {
  const seen = new Set()
  const list = []
  const push = (names, ids) => {
    if (!Array.isArray(names) || !names.length || !Array.isArray(ids) || ids.length !== names.length) return
    const key = names.join('/')
    if (seen.has(key)) return
    seen.add(key)
    list.push({
      key,
      names: [...names],
      ids: [...ids],
      full: names.join(' / '),
      label: names.length > 1 ? names.slice(-2).join('/') : names[0],
    })
  }
  push(['根目录'], ['0'])
  for (const r of recentPaths.value) push(r.names, r.ids)
  return list.slice(0, 4)
})

const hasMemoryData = computed(() => remember.value && (memorySaved.value || recentPaths.value.length > 0))

const emitVisible = (v) => emit('update:modelValue', v)
const goAccount = () => { emitVisible(false); router.push('/account') }

const safeSort = (v) => (SORT_VALUES.includes(v) ? v : 'default')
const pendingTrail = () => {
  const names = crumbs.value.map((c) => c.name)
  const ids = crumbs.value.map((c) => String(c.id))
  if (selectedNode.value) {
    names.push(selectedNode.value.name)
    ids.push(String(selectedNode.value.cid))
  }
  return { names, ids }
}

const pushRecentPending = () => {
  const { names, ids } = pendingTrail()
  if (names.length <= 1) return
  const key = names.join('/')
  recentPaths.value = [{ names, ids }, ...recentPaths.value.filter((r) => r.names.join('/') !== key)].slice(0, 4)
}

const persistMemory = () => {
  if (!remember.value) return
  const { names, ids } = pendingTrail()
  saveDirPickerMemory(props.memoryKey, { remember: true, sortBy: sortBy.value, names, ids, recent: recentPaths.value })
  memorySaved.value = true
}

const persistSort = () => {
  if (!remember.value) return
  const saved = loadDirPickerMemory(props.memoryKey)
  saveDirPickerMemory(props.memoryKey, { ...saved, remember: true, sortBy: sortBy.value })
  if (saved.names.length) memorySaved.value = true
}

const _isLoginErr = (msg) => /未登录|Cookie|登录已失效|登录已过期/.test(String(msg || ''))

const load = async (cid = 0) => {
  const seq = ++loadSeq
  loading.value = true
  loadErr.value = ''
  // 立即清空旧列表：避免 v-loading 遮罩外露出的旧目录仍可点击
  dirs.value = []
  try {
    const { data } = await api.get('/api/files/list', { params: { cid, size: 500 } })
    if (seq !== loadSeq) return
    restoringMemory = false
    dirs.value = (data.items || []).filter((i) => i.is_dir)
    folderTruncated.value = Boolean(
      (data.folder_count != null && Number(data.folder_count) > dirs.value.length)
      || dirs.value.length >= 500,
    )
    loginErr.value = ''
    nextTick(() => { if (listEl.value) listEl.value.scrollTop = 0 })
  } catch (e) {
    if (seq !== loadSeq) return
    dirs.value = []
    const msg = errMsg(e)
    if (_isLoginErr(msg)) {
      restoringMemory = false
      loginErr.value = msg
    } else if (restoringMemory && crumbs.value.length > 1) {
      // 记忆目录已失效：回退根目录并清除失效位置（仅此罕见情况多 1 次列表请求）
      restoringMemory = false
      crumbs.value = [{ ...ROOT_CRUMB }]
      memorySaved.value = false
      const saved = loadDirPickerMemory(props.memoryKey)
      saveDirPickerMemory(props.memoryKey, { ...saved, names: [], ids: [] })
      ElMessage.warning('上次使用目录不可用，已返回根目录')
      load(0)
      return
    } else {
      restoringMemory = false
      loadErr.value = msg
    }
  } finally {
    if (seq === loadSeq) loading.value = false
  }
}

const onOpen = () => {
  loginErr.value = ''
  loadErr.value = ''
  folderTruncated.value = false
  searchKeyword.value = ''
  dirs.value = []
  selectedNode.value = null
  restoringMemory = false
  const saved = loadDirPickerMemory(props.memoryKey)
  remember.value = saved.remember !== false
  sortBy.value = safeSort(saved.sortBy)
  recentPaths.value = saved.recent || []
  memorySaved.value = false
  crumbs.value = [{ ...ROOT_CRUMB }]
  const lastSavedId = saved.ids[saved.ids.length - 1]
  const canRestore = remember.value && saved.names.length && saved.names.length === saved.ids.length && !isBlocked(lastSavedId)
  if (canRestore) {
    crumbs.value = saved.names.map((name, i) => ({ id: saved.ids[i], name }))
    memorySaved.value = true
    restoringMemory = saved.names.length > 1
    load(lastSavedId)
  } else {
    // 记忆目录恰好是当前待移动的源目录时不能自动进入，清除该位置后回到根目录
    if (saved.names.length && isBlocked(lastSavedId)) {
      saveDirPickerMemory(props.memoryKey, { ...saved, names: [], ids: [] })
    }
    load(0)
  }
}

const onClosed = () => {
  loadSeq += 1
  loading.value = false
  restoringMemory = false
}

const goTo = (i) => {
  if (i < 0 || i >= crumbs.value.length - 1) return
  crumbs.value = crumbs.value.slice(0, i + 1)
  selectedNode.value = null
  searchKeyword.value = ''
  load(crumbs.value[i].id)
}
const goUp = () => { if (crumbs.value.length > 1) goTo(crumbs.value.length - 2) }
const refreshCurrent = () => { if (loading.value) return; selectedNode.value = null; load(currentCid.value) }

const goRecent = (r) => {
  const lastId = r.ids[r.ids.length - 1]
  if (isBlocked(lastId)) {
    alertWarning({ title: '目录不可进入', message: '不能进入待移动的源目录。' })
    return
  }
  if (r.key === currentKey.value) {
    searchKeyword.value = ''
    return
  }
  crumbs.value = r.names.map((name, i) => ({ id: r.ids[i], name }))
  selectedNode.value = null
  searchKeyword.value = ''
  load(lastId)
}

const isTouchLayout = () => (
  typeof window !== 'undefined'
  && (window.innerWidth <= 768 || Boolean(window.matchMedia?.('(hover: none)')?.matches))
)

// 桌面端单击选中（不加载子目录），双击 / 箭头进入；移动端单击直接进入，与文件列表操作保持一致
const onRowClick = (d) => {
  if (isTouchLayout()) {
    enter(d)
    return
  }
  select(d)
}
const onRowDblclick = (d) => {
  if (isTouchLayout()) return
  enter(d)
}

const select = (d) => {
  if (isBlocked(d.id)) {
    alertWarning({ title: '目录不可选择', message: '不能选择待移动的源目录或其子目录。' })
    return
  }
  if (isSelected(d.id)) {
    selectedNode.value = null
    return
  }
  const base = currentPath.value === '/' ? '' : currentPath.value
  selectedNode.value = {
    cid: String(d.id),
    name: d.name,
    path: base + '/' + d.name,
    ancestorIds: [...crumbs.value.map((c) => String(c.id)), String(d.id)],
  }
}

const enter = (d) => {
  if (isBlocked(d.id)) {
    alertWarning({ title: '目录不可进入', message: '不能进入待移动的源目录。' })
    return
  }
  crumbs.value = [...crumbs.value, { id: d.id, name: d.name }]
  selectedNode.value = null
  searchKeyword.value = ''
  load(d.id)
}

const onRememberChange = () => {
  if (remember.value) {
    pushRecentPending()
    persistMemory()
  } else {
    recentPaths.value = []
    memorySaved.value = false
    clearDirPickerMemory(props.memoryKey)
  }
}

const resetMemory = () => {
  clearDirPickerMemory(props.memoryKey)
  remember.value = true
  memorySaved.value = false
  recentPaths.value = []
  sortBy.value = 'default'
  searchKeyword.value = ''
  selectedNode.value = null
  if (crumbs.value.length <= 1 && String(currentCid.value) === '0') {
    loadErr.value = ''
    return
  }
  crumbs.value = [{ ...ROOT_CRUMB }]
  load(0)
}

const onSortCommand = (v) => {
  sortBy.value = safeSort(String(v))
  persistSort()
}

watch(
  () => crumbs.value.map((c) => c.id).join('/'),
  () => {
    nextTick(() => { if (crumbsEl.value) crumbsEl.value.scrollLeft = crumbsEl.value.scrollWidth })
  },
)

const showMkdir = async () => {
  if (mkdirBusy) return
  let name
  try {
    const r = await ElMessageBox.prompt(
      `将在「${pathLabel.value}」下创建文件夹`, '新建文件夹',
      {
        confirmButtonText: '创建',
        cancelButtonText: '取消',
        inputValidator: (v) => {
          const err = validateEntryName(v, '文件夹名称')
          return err || true
        },
      },
    )
    name = (r.value || '').trim()
  } catch { return } // 取消
  if (!name) return
  const targetCid = currentCid.value
  mkdirBusy = true
  try {
    const { data } = await api.post('/api/files/mkdir', { pid: targetCid, name })
    if (!props.modelValue) return
    ElMessage.success(`「${name}」已创建`)
    if (currentCid.value !== targetCid) return
    const newId = data?.cid
    if (newId != null && String(newId) !== '0') {
      // 新文件夹必为空：直接进入无需再请求列表，目标即新建文件夹
      crumbs.value = [...crumbs.value, { id: String(newId), name }]
      selectedNode.value = null
      dirs.value = []
      folderTruncated.value = false
      searchKeyword.value = ''
      loadErr.value = ''
    } else {
      await load(targetCid)
    }
  } catch (e) {
    if (props.modelValue) ElMessage.error(errMsg(e))
  } finally {
    mkdirBusy = false
  }
}

const pickSpecial = (val) => { emit('pick', val); emitVisible(false) }
const confirm = () => {
  const node = { ...pendingNode.value }
  if (remember.value) {
    pushRecentPending()
    persistMemory()
  }
  emit('pick', pendingPath.value)
  emit('pick-node', node)
  emitVisible(false)
}

// 按钮禁用条件：仅当「当前确实因未登录而看不到任何目录」时才禁用。
const needLogin = computed(() => !!loginErr.value && !dirs.value.length)
</script>

<style src="./dir-picker.css"></style>
