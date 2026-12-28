<template>
  <div class="section-card">
    <div class="section-title">播放客户端访问控制（防刷 / 防转码）</div>

    <div class="cfg-card-body">
      <el-form-item label="访问控制模式">
        <el-radio-group v-model="cfg.media_strm_acl_mode" size="small">
          <el-radio-button value="blacklist">黑名单模式（默认）</el-radio-button>
          <el-radio-button value="whitelist">白名单模式（严格）</el-radio-button>
        </el-radio-group>
        <div class="tip-block mt6">
          {{ isWhitelist
            ? '白名单模式下：勾选下方常见播放器/客户端即表示「允许播放」，其余未勾选或未匹配自定义规则的客户端一律返回 403（零 115 请求）。'
            : '黑名单模式下：勾选下方常见客户端即表示「禁止直连」（返回 403，零 115 请求），未勾选且未命中自定义规则的合法签名请求放行 302。' }}
        </div>
      </el-form-item>

      <el-form-item label="空 User-Agent 策略">
        <div class="feature-switches-grid" style="width: 100%">
          <div class="feature-switch-pill" :class="{ 'is-active': cfg.media_strm_acl_block_empty_ua }">
            <div class="feature-meta">
              <span class="feature-name">禁止空 User-Agent</span>
              <span class="feature-hint">拦截不携带客户端标识的脚本探测请求（无论黑/白名单模式均优先拦截）</span>
            </div>
            <el-switch v-model="cfg.media_strm_acl_block_empty_ua" />
          </div>
        </div>
      </el-form-item>

      <!-- 按分组展示预设客户端（数据来源于后端单一事实来源） -->
      <el-form-item
        v-for="group in orderedGroups"
        :key="group.key"
        :label="groupLabel(group)"
      >
        <div class="preset-group-ops mb6">
          <el-button size="small" plain @click="selectAllInGroup(group)">全选本组</el-button>
          <el-button size="small" plain @click="clearGroup(group)">清空本组</el-button>
          <span class="tip-inline">
            已勾选 {{ countSelected(group) }} / {{ group.items.length }} 项（{{ isWhitelist ? '允许' : '禁止' }}）
          </span>
        </div>
        <div class="feature-switches-grid preset-grid" style="width: 100%">
          <div
            v-for="item in group.items"
            :key="item.id"
            class="feature-switch-pill preset-pill"
            :class="{ 'is-active': isPresetSelected(item.id) }"
          >
            <div class="preset-pill-label">
              <span class="feature-name">{{ item.label }}</span>
              <el-tooltip v-if="item.desc" placement="top" effect="dark" :content="item.desc">
                <el-icon class="info-tip-icon" :size="14" tabindex="0"><InfoFilled /></el-icon>
              </el-tooltip>
            </div>
            <el-switch
              :model-value="isPresetSelected(item.id)"
              @change="(val) => togglePreset(item.id, val)"
            />
          </div>
        </div>
      </el-form-item>

      <el-form-item :label="isWhitelist ? '自定义白名单规则（超出预设）' : '自定义黑名单规则（超出预设）'">
        <div class="acl-add-row">
          <el-input v-model="newPattern" placeholder="输入 UA 子串或通配符 *（如 MyPlayer* / CustomBot）" clearable />
          <el-input v-model="newNote" placeholder="备注（可选）" clearable style="max-width: 180px" />
          <el-button type="primary" plain size="small" @click="addRule">添加</el-button>
        </div>
        <el-table v-if="rulesList.length" :data="rulesList" size="small" stripe class="mt8 pc-only-table">
          <el-table-column prop="pattern" label="匹配规则（不区分大小写）" min-width="180" show-overflow-tooltip />
          <el-table-column prop="note" label="备注" min-width="110" show-overflow-tooltip />
          <el-table-column label="启用" width="70">
            <template #default="{ row }">
              <el-switch v-model="row.enabled" size="small" />
            </template>
          </el-table-column>
          <el-table-column label="操作" width="70" align="center">
            <template #default="{ $index }">
              <div class="table-actions">
                <el-button link type="danger" size="small" @click="removeRule($index)">删除</el-button>
              </div>
            </template>
          </el-table-column>
        </el-table>
        <div v-if="rulesList.length" class="mobile-card-list mt8" style="width: 100%">
          <div v-for="(row, $index) in rulesList" :key="row.pattern + '-' + $index" class="m-card-item">
            <div class="m-card-head">
              <div class="m-card-title mono">{{ row.pattern }}</div>
              <el-switch v-model="row.enabled" size="small" />
            </div>
            <div class="m-card-actions" style="justify-content: space-between">
              <span class="m-card-meta">{{ row.note || '无备注' }}</span>
              <el-button text type="danger" size="small" @click="removeRule($index)">删除</el-button>
            </div>
          </div>
        </div>
        <div v-else class="tip-block mt6">超出上方预设的客户端可在此手动补充规则，或直接在下方观测面板一键添加。</div>
      </el-form-item>

      <el-form-item label="最近访问客户端观测">
        <div class="obs-head">
          <span class="tip-inline">用播放器实播 1 次后刷新，可看清真实 UA 并避免误封 Emby 本体（内存最多保留 100 条）</span>
          <el-button size="small" plain :loading="loadingObs" @click="loadObserved">刷新观测列表</el-button>
        </div>
        <el-table v-if="observed.length" :data="observed" size="small" stripe class="mt8 pc-only-table">
          <el-table-column prop="ua" label="User-Agent 原文" min-width="220" show-overflow-tooltip>
            <template #default="{ row }">{{ row.ua || '（空 UA）' }}</template>
          </el-table-column>
          <el-table-column prop="ip" label="IP" width="120" show-overflow-tooltip />
          <el-table-column prop="result" label="结果" width="110">
            <template #default="{ row }">
              <el-tag :type="row.result?.includes('403') || row.result?.includes('503') ? 'danger' : 'success'" size="small" effect="plain">
                {{ row.result }}
              </el-tag>
            </template>
          </el-table-column>
          <el-table-column prop="hits" label="次数" width="60" />
          <el-table-column label="快捷操作" width="110">
            <template #default="{ row }">
              <el-button
                v-if="row.ua"
                link
                :type="isWhitelist ? 'primary' : 'danger'"
                size="small"
                @click="quickAddFromObserved(row)"
              >
                {{ isWhitelist ? '允许此端' : '禁止此端' }}
              </el-button>
            </template>
          </el-table-column>
        </el-table>
        <div v-if="observed.length" class="mobile-card-list mt8" style="width: 100%">
          <div v-for="(row, idx) in observed" :key="(row.ua || 'empty') + '-' + idx" class="m-card-item">
            <div class="m-card-head">
              <div class="m-card-title mono">{{ row.ua || '（空 UA）' }}</div>
              <el-tag :type="row.result?.includes('403') || row.result?.includes('503') ? 'danger' : 'success'" size="small" effect="plain">
                {{ row.result }}
              </el-tag>
            </div>
            <div class="m-card-meta">
              <span>IP：{{ row.ip || '-' }}</span>
              <span>次数：{{ row.hits }}</span>
            </div>
            <div v-if="row.ua" class="m-card-actions">
              <el-button text :type="isWhitelist ? 'primary' : 'danger'" size="small" @click="quickAddFromObserved(row)">
                {{ isWhitelist ? '允许此端' : '禁止此端' }}
              </el-button>
            </div>
          </div>
        </div>
        <div v-else class="tip-block mt6">暂无近期访问记录。</div>
      </el-form-item>
    </div>
  </div>
</template>

<script setup>
import { computed, onMounted, ref } from 'vue'
import { InfoFilled } from '@element-plus/icons-vue'
import { api, errMsg, toast } from '../../api'
import { alertWarning } from '../../composables/confirmDialog'

const props = defineProps({
  cfg: { type: Object, required: true },
})
const emit = defineEmits(['rules-synced'])

const newPattern = ref('')
const newNote = ref('')
const observed = ref([])
const loadingObs = ref(false)
const presetGroups = ref([])
const defaultDownloaderIds = ref([])

const isWhitelist = computed(() => (props.cfg.media_strm_acl_mode || 'blacklist') === 'whitelist')

// 白名单模式优先把「常见播放器」置顶，黑名单模式优先把「下载器与脚本」置顶
const orderedGroups = computed(() => {
  const order = isWhitelist.value
    ? ['players', 'system', 'downloaders']
    : ['downloaders', 'system', 'players']
  return [...presetGroups.value].sort((a, b) => order.indexOf(a.key) - order.indexOf(b.key))
})

function groupLabel(group) {
  const act = isWhitelist.value ? '允许' : '禁止'
  return `${group.title}（勾选即${act}）`
}

const selectedSet = computed(() => {
  const set = new Set(Array.isArray(props.cfg.media_strm_acl_selected_presets) ? props.cfg.media_strm_acl_selected_presets : [])
  // 兼容旧布尔开关：仅在黑名单模式下展开反映为已选，用户拨掉任一项时自动切为细粒度列表
  if (!isWhitelist.value) {
    if (props.cfg.media_strm_acl_preset_downloaders) {
      for (const id of defaultDownloaderIds.value) set.add(id)
    }
    if (props.cfg.media_strm_acl_preset_browsers) set.add('sys_browsers')
    if (props.cfg.media_strm_acl_preset_probes) set.add('sys_probes')
  }
  return set
})

function isPresetSelected(id) {
  return selectedSet.value.has(id)
}

function countSelected(group) {
  return group.items.filter((it) => isPresetSelected(it.id)).length
}

function _commitSelectedSet(nextSet) {
  props.cfg.media_strm_acl_selected_presets = Array.from(nextSet)
  // 切入细粒度列表后统一清零旧布尔总开关，保持配置语义干净
  props.cfg.media_strm_acl_preset_downloaders = false
  props.cfg.media_strm_acl_preset_browsers = false
  props.cfg.media_strm_acl_preset_probes = false
}

function togglePreset(id, enabled) {
  const next = new Set(selectedSet.value)
  if (enabled) next.add(id)
  else next.delete(id)
  _commitSelectedSet(next)
}

function selectAllInGroup(group) {
  const next = new Set(selectedSet.value)
  for (const it of group.items) next.add(it.id)
  _commitSelectedSet(next)
}

function clearGroup(group) {
  const next = new Set(selectedSet.value)
  for (const it of group.items) next.delete(it.id)
  _commitSelectedSet(next)
}

const rulesList = computed(() => {
  if (!Array.isArray(props.cfg.media_strm_acl_rules)) return []
  return props.cfg.media_strm_acl_rules
})

async function addRule() {
  const pat = newPattern.value.trim()
  if (!pat) {
    await alertWarning({ title: '缺少匹配规则', message: '请先输入客户端 User-Agent 子串或通配符规则。' })
    return
  }
  const cur = Array.isArray(props.cfg.media_strm_acl_rules) ? [...props.cfg.media_strm_acl_rules] : []
  if (!cur.some((r) => String(r?.pattern || '').toLowerCase() === pat.toLowerCase())) {
    cur.push({ pattern: pat, note: newNote.value.trim(), enabled: true })
    props.cfg.media_strm_acl_rules = cur
  }
  newPattern.value = ''
  newNote.value = ''
}

function removeRule(idx) {
  const cur = Array.isArray(props.cfg.media_strm_acl_rules) ? [...props.cfg.media_strm_acl_rules] : []
  cur.splice(idx, 1)
  props.cfg.media_strm_acl_rules = cur
}

async function loadPresets() {
  try {
    const { data } = await api.get('/api/media/strm/gateway/presets')
    presetGroups.value = Array.isArray(data?.groups) ? data.groups : []
    defaultDownloaderIds.value = Array.isArray(data?.default_downloader_ids) ? data.default_downloader_ids : []
  } catch {
    // 忽略未就绪状态
  }
}

async function loadObserved() {
  loadingObs.value = true
  try {
    const { data } = await api.get('/api/media/strm/gateway/clients')
    observed.value = Array.isArray(data?.items) ? data.items : []
  } catch (e) {
    toast.error(errMsg(e))
  } finally {
    loadingObs.value = false
  }
}

async function quickAddFromObserved(row) {
  const mode = props.cfg.media_strm_acl_mode || 'blacklist'
  try {
    const { data } = await api.post('/api/media/strm/gateway/acl/quick-add', {
      pattern: row.ua,
      note: '来自观测面板',
      mode,
    })
    if (Array.isArray(data?.rules)) {
      emit('rules-synced', { rules: data.rules, mode })
    }
    toast.success(mode === 'whitelist' ? '已加入白名单并即时生效' : '已加入黑名单并即时生效')
  } catch (e) {
    toast.error(errMsg(e))
  }
}

onMounted(() => {
  loadPresets()
  loadObserved()
})
</script>

<style scoped>
.mt6 { margin-top: 6px; }
.mt8 { margin-top: 8px; }
.mb6 { margin-bottom: 6px; }
.preset-group-ops { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; width: 100%; }
.preset-grid { grid-template-columns: repeat(auto-fill, minmax(195px, 1fr)); }
.preset-pill { padding: 8px 12px; min-height: 42px; align-items: center; }
.preset-pill-label {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  min-width: 0;
  flex: 1;
}
.preset-pill-label .feature-name {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.acl-add-row { display: flex; gap: 8px; width: 100%; flex-wrap: wrap; align-items: center; }
.acl-add-row .el-input { flex: 1; min-width: 160px; }
.obs-head { display: flex; justify-content: space-between; align-items: center; gap: 10px; width: 100%; flex-wrap: wrap; }
</style>
