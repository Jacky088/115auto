<template>
  <el-dialog :model-value="modelValue" :title="title" :width="'min(600px, calc(100vw - 36px))'" align-center
             :close-on-click-modal="false" @update:model-value="emitVisible" @open="onOpen" @closed="onClosed">
    <!-- 未登录 115 时只提示，不展示目录 -->
    <el-alert v-if="loginErr" type="warning" show-icon :closable="false">
      <template #title>{{ loginErr }}</template>
      <div style="margin-top: 6px">
        <el-button text type="primary" @click="goAccount">去账号管理登录（可扫码或手动导入 Cookie） →</el-button>
      </div>
    </el-alert>

    <template v-else>
      <!-- 面包屑：点击任意层级返回 -->
      <div class="dp-crumbs">
        <el-icon :size="16" class="dp-root-icon"><FolderOpened /></el-icon>
        <button class="dp-crumb" :class="{ current: crumbs.length === 1 }" @click="goTo(0)">根目录</button>
        <template v-for="(p, i) in crumbs.slice(1)" :key="p.id">
          <span class="dp-sep">/</span>
          <button class="dp-crumb" :class="{ current: i + 1 === crumbs.length - 1 }"
                  @click="goTo(i + 1)">{{ p.name }}</button>
        </template>
      </div>

      <!-- 搜索与排序（纯本地模糊过滤排序，不额外请求 115 接口） -->
      <div class="dp-toolbar">
        <el-input v-model="searchKeyword" placeholder="模糊搜索当前目录（支持空格多词 / 跳字）..." clearable class="dp-search">
          <template #prefix><el-icon><Search /></el-icon></template>
        </el-input>
        <el-select v-model="sortBy" class="dp-sort">
          <el-option label="默认排序" value="default" />
          <el-option label="时间：最新在前" value="mtime_desc" />
          <el-option label="时间：最早在前" value="mtime_asc" />
          <el-option label="名称：A → Z" value="name_asc" />
        </el-select>
      </div>

      <div ref="listEl" v-loading="loading" class="dp-list">
        <el-alert v-if="loadErr" :title="loadErr" type="error" show-icon :closable="false" />
        <div v-else-if="!dirs.length && !loading" class="dp-empty">当前目录下没有文件夹</div>
        <div v-else-if="!filteredDirs.length && !loading" class="dp-empty">
          未找到匹配「{{ searchKeyword.trim() }}」的文件夹
        </div>
        <div v-for="d in filteredDirs" :key="rowPath(d)" class="dp-row"
             :class="{ active: selectedPath === rowPath(d) }" @click="select(d)">
          <span class="dp-radio" />
          <el-icon :size="16" class="dp-folder"><Folder /></el-icon>
          <span class="dp-name">{{ d.name }}</span>
          <span v-if="d.mtime || d.ctime" class="dp-time">{{ fmtTime(d.mtime || d.ctime) }}</span>
          <el-button text type="primary" :disabled="isBlocked(d.id)" @click.stop="enter(d)">进入</el-button>
        </div>
      </div>

      <div v-if="folderTruncated" class="tip-box is-warn dp-trunc-tip">
        当前目录子文件夹超过 500 个，仅展示前 500 个，可前往「网盘文件」页完整浏览。
      </div>
      <div class="dp-picked">将选择：<b class="dp-chosen-path">{{ pendingValue }}</b></div>
    </template>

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
          <el-button type="primary" :disabled="needLogin" @click="confirm">确定</el-button>
        </div>
      </div>
    </template>
  </el-dialog>
</template>

<script setup>
import { computed, nextTick, ref } from 'vue'
import { useRouter } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import { Search } from '@element-plus/icons-vue'
import { api, errMsg } from '../api'
import { alertWarning } from '../composables/confirmDialog'
import { validateEntryName } from './files/clipboardUtils'

const props = defineProps({
  modelValue: Boolean,
  title: { type: String, default: '选择 115 目录' },
  allowSkip: Boolean,   // 是否提供「跳过（不转存）」选项
  allowEmpty: Boolean,  // 是否提供「清空」选项（如云下载目录留空 = 跟随分享转存）
  blockedIds: { type: Array, default: () => [] },
})
const emit = defineEmits(['update:modelValue', 'pick', 'pick-node'])

const isBlocked = (id) => props.blockedIds.some((x) => String(x) === String(id))

const router = useRouter()
const loginErr = ref('')
const loading = ref(false)
const loadErr = ref('')
const folderTruncated = ref(false)
const crumbs = ref([{ id: 0, name: '根目录' }])
const dirs = ref([])
const searchKeyword = ref('')
const sortBy = ref('default')
const selectedPath = ref('')
const selectedNode = ref(null)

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
  let list = kw
    ? dirs.value.filter((d) => _fuzzyMatch(d.name, kw))
    : dirs.value.slice()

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
// 根目录表示为 /；其余按面包屑逐级拼接
const currentPath = computed(() =>
  crumbs.value.length <= 1 ? '/' : '/' + crumbs.value.slice(1).map((p) => p.name).join('/'))
// 行的唯一标识 = 该行的完整路径（同目录内文件夹名必不重复，不依赖 115 返回的 id）
const rowPath = (d) => (currentPath.value === '/' ? '' : currentPath.value) + '/' + d.name
// 确定/展示用：勾选了某行用勾选的目录，否则用当前浏览的目录
const pendingValue = computed(() => selectedPath.value || currentPath.value)

const emitVisible = (v) => emit('update:modelValue', v)
const goAccount = () => { emitVisible(false); router.push('/account') }

const onOpen = () => {
  loginErr.value = ''
  loadErr.value = ''
  searchKeyword.value = ''
  sortBy.value = 'default'
  selectedPath.value = ''
  selectedNode.value = null
  crumbs.value = [{ id: 0, name: '根目录' }]
  load(0)
}

const _isLoginErr = (msg) => /未登录|Cookie|登录已失效|登录已过期/.test(String(msg || ''))
const listEl = ref(null)
let loadSeq = 0
let mkdirBusy = false
const onClosed = () => {
  loadSeq += 1
  loading.value = false
}
const load = async (cid = 0) => {
  const seq = ++loadSeq
  loading.value = true
  loadErr.value = ''
  // 立即清空旧列表：v-loading 遮罩只覆盖滚动容器顶部区域，
  // 若保留旧行，滚动/超高部分的旧目录会露出来且仍可点击（与新列表混淆）
  dirs.value = []
  try {
    const { data } = await api.get('/api/files/list', { params: { cid, size: 500 } })
    if (seq !== loadSeq) return  // 快速进入子目录时丢弃过期响应，防止列表与面包屑错位
    dirs.value = (data.items || []).filter((i) => i.is_dir)
    folderTruncated.value = Boolean(
      (data.folder_count != null && Number(data.folder_count) > dirs.value.length)
      || dirs.value.length >= 500,
    )
    // 加载成功即清除登录错误：瞬时故障（如 30s 负缓存窗口）不应永久禁用「新建文件夹/确定」
    loginErr.value = ''
    nextTick(() => { if (listEl.value) listEl.value.scrollTop = 0 })  // 新列表从顶部开始展示
  } catch (e) {
    if (seq !== loadSeq) return
    dirs.value = []
    const msg = errMsg(e)
    if (_isLoginErr(msg)) loginErr.value = msg
    else loadErr.value = msg
  } finally {
    if (seq === loadSeq) loading.value = false
  }
}

const _resetPick = () => { selectedPath.value = ''; selectedNode.value = null }

const select = (d) => {
  if (isBlocked(d.id)) {
    alertWarning({ title: '目录不可选择', message: '不能选择待移动的源目录或其子目录。' })
    return
  }
  selectedPath.value = rowPath(d)
  selectedNode.value = {
    cid: String(d.id),
    name: d.name,
    path: selectedPath.value,
    ancestorIds: [...crumbs.value.map((c) => String(c.id)), String(d.id)],
  }
}
const enter = (d) => {
  if (isBlocked(d.id)) {
    alertWarning({ title: '目录不可进入', message: '不能进入待移动的源目录。' })
    return
  }
  crumbs.value = [...crumbs.value, { id: d.id, name: d.name }]
  searchKeyword.value = ''
  _resetPick()
  load(d.id)
}
const goTo = (i) => {
  if (i === crumbs.value.length - 1) return
  crumbs.value = crumbs.value.slice(0, i + 1)
  searchKeyword.value = ''
  _resetPick()
  load(crumbs.value[i].id)
}

const showMkdir = async () => {
  if (mkdirBusy) return
  let name
  try {
    const r = await ElMessageBox.prompt(
      `将在「${currentPath.value}」下创建文件夹`, '新建文件夹',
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
    await load(targetCid)
    // 创建成功后自动勾选新文件夹，方便直接确定
    if (props.modelValue && currentCid.value === targetCid && data?.cid != null && String(data.cid) !== '0') {
      selectedPath.value = rowPath({ name })
      selectedNode.value = {
        cid: String(data.cid),
        name,
        path: selectedPath.value,
        ancestorIds: [...crumbs.value.map((c) => String(c.id)), String(data.cid)],
      }
    }
  } catch (e) {
    if (props.modelValue) ElMessage.error(errMsg(e))
  } finally {
    mkdirBusy = false
  }
}

const pickSpecial = (val) => { emit('pick', val); emitVisible(false) }
const confirm = () => {
  const cur = crumbs.value[crumbs.value.length - 1]
  const node = selectedNode.value || {
    cid: String(cur?.id ?? '0'),
    name: cur?.name || '根目录',
    path: currentPath.value,
    ancestorIds: crumbs.value.map((c) => String(c.id)),
  }
  emit('pick', pendingValue.value)
  emit('pick-node', node)
  emitVisible(false)
}

// 按钮禁用条件：仅当「当前确实因未登录而看不到任何目录」时才禁用。
// 浏览正常（哪怕曾出现过瞬时登录错误）时一律可点，点击失败会有具体报错提示。
const needLogin = computed(() => !!loginErr.value && !dirs.value.length)
</script>

<style scoped>
.dp-crumbs {
  display: flex; align-items: center; flex-wrap: wrap; gap: 4px;
  padding: 8px 12px; background: var(--glass-bg-strong, rgba(245, 247, 250, .85));
  border: 1px solid var(--saas-line); border-radius: 8px; font-size: var(--fs-body);
}
.dp-root-icon { color: #f0a020; margin-right: 4px; }
.dp-crumb {
  border: none; background: none; cursor: pointer; color: var(--el-color-primary);
  padding: 2px 4px; font-size: var(--fs-body); max-width: 180px;
  overflow: hidden; text-overflow: ellipsis; white-space: nowrap; border-radius: 4px;
}
.dp-crumb:hover { background: var(--saas-hover); color: var(--el-color-primary); }
.dp-crumb.current { color: var(--saas-text-main); font-weight: 600; cursor: default; }
.dp-sep { color: var(--saas-text-sub); }
.dp-toolbar {
  display: flex; align-items: center; flex-wrap: wrap; gap: 8px; margin-top: 10px;
}
.dp-search { flex: 1; min-width: 160px; }
.dp-sort { width: 158px; flex: none; max-width: 100%; }
.dp-list {
  margin-top: 8px; max-height: 320px; overflow-y: auto;
  border: 1px solid var(--saas-line); border-radius: 8px; min-height: 140px;
  background: var(--glass-bg, transparent);
}
.dp-row {
  display: flex; align-items: center; gap: 8px; padding: 8px 12px;
  cursor: pointer; border-bottom: 1px solid var(--saas-line); font-size: var(--fs-body);
  color: var(--saas-text-main); transition: all .15s ease;
}
.dp-row:last-child { border-bottom: none; }
.dp-row:hover { background: var(--saas-hover); color: var(--el-color-primary); }
.dp-row.active { background: rgba(37, 107, 245, .14); }
.dp-radio { width: 14px; height: 14px; border: 1px solid var(--saas-line); border-radius: 50%; flex: none; position: relative; }
.dp-row.active .dp-radio { border-color: var(--el-color-primary); }
.dp-row.active .dp-radio::after {
  content: ''; position: absolute; inset: 3px; background: var(--el-color-primary); border-radius: 50%;
}
.dp-folder { color: #f0a020; flex: none; }
.dp-name { flex: 1; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.dp-time {
  flex: none; font-size: var(--fs-caption, 12px); color: var(--saas-text-sub);
  font-variant-numeric: tabular-nums;
}
.dp-empty { padding: 40px 0; text-align: center; color: var(--saas-text-sub); font-size: var(--fs-body); }
.dp-picked { margin-top: 10px; font-size: var(--fs-body); color: var(--saas-text-sub); }
.dp-trunc-tip { margin-top: 8px; }
.dp-footer { display: flex; justify-content: space-between; align-items: center; width: 100%; gap: 12px; flex-wrap: wrap; }
.dp-footer-left,
.dp-footer-right { display: flex; align-items: center; gap: 10px; flex-wrap: wrap; }
</style>
