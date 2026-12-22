<template>
  <div v-if="openlistEnabled" class="section-card">
    <div class="openlist-card-head">
      <div class="openlist-head-left">
        <span class="section-title" style="margin-bottom: 0">OpenList 挂载映射</span>
        <el-tag v-if="checkRes" :type="mappingTag.type" size="small" effect="plain">{{ mappingTag.text }}</el-tag>
        <el-tag v-if="directBadge" :type="directBadge.type" size="small" effect="plain">{{ directBadge.text }}</el-tag>
      </div>
      <div class="openlist-head-right">
        <el-button size="small" :loading="loadingStorages" @click="loadStorages">读取存储列表</el-button>
        <el-button size="small" type="primary" plain @click="openExternalOpenList">一键跳转 OpenList 管理网盘</el-button>
      </div>
    </div>

    <div class="cfg-card-body">
      <el-form-item>
        <template #label>
          <span>绑定存储<el-tooltip placement="top" effect="dark" content="选择当前工作区在 OpenList 中对应的 115 存储，选中后自动填充挂载路径"><el-icon class="info-tip-icon" :size="14" tabindex="0"><InfoFilled /></el-icon></el-tooltip>：</span>
        </template>
        <div class="openlist-mount-row">
          <el-select
            v-model="cfg.media_openlist_storage_id"
            placeholder="点击「读取存储列表」后选择对应存储"
            clearable
            class="openlist-mount-select"
            @change="onSelectStorage"
          >
            <el-option
              v-for="item in storages"
              :key="item.id"
              :label="formatStorageLabel(item)"
              :value="item.id"
            />
          </el-select>
          <el-button size="small" :loading="checking" @click="verifyMapping">校验映射</el-button>
          <el-button v-if="cfg.media_openlist_storage_id || cfg.media_openlist_fs_mount" text type="danger" size="small" @click="clearMapping">
            清空映射
          </el-button>
        </div>
      </el-form-item>

      <el-form-item label="存储挂载路径：">
        <el-input v-model="cfg.media_openlist_fs_mount" placeholder="/115-acc1" style="max-width: 320px" />
        <div class="tip-box openlist-preview-box">
          <div>播放直链前缀：<code>{{ playPrefix }}</code></div>
          <div>最终 STRM 样例：<code>{{ sampleStrmUrl }}</code></div>
        </div>
        <div class="tip-box openlist-preview-box">
          该存储的根目录须指向与本账户「115 根路径剥离」相同的媒体库目录（例如媒体库根为 <code>/影视库</code>，OpenList 中该 115 存储的根文件夹也应选 <code>/影视库</code>）；挂载路径本身可自由命名，如 <code>/115-acc1</code>。
        </div>
        <div v-if="!mountSync" class="tip-box is-warn openlist-preview-box">
          当前「STRM 挂载前缀」与所选存储映射不一致，将生成无法播放的直链。请重新选择存储自动同步，或到上方 STRM 卡片修正。
        </div>
      </el-form-item>

      <div v-if="checkRes" class="tip-box" :class="checkBoxClass">
        {{ checkRes.detail }}
      </div>
    </div>
  </div>
</template>

<script setup>
import { computed, onMounted, ref, watch } from 'vue'
import { InfoFilled } from '@element-plus/icons-vue'
import { api, errMsg, toast } from '../../api'
import { alertWarning, confirmAction } from '../../composables/confirmDialog'
import { useAccountStore } from '../../composables/accountStore'
import './openlist.css'

const props = defineProps({
  cfg: { type: Object, required: true },
})

const { currentAccountId } = useAccountStore()
const openlistEnabled = ref(false)
const storages = ref([])
const loadingStorages = ref(false)
const checking = ref(false)
const checkRes = ref(null)

const playPrefix = computed(() => {
  const m = String(props.cfg.media_openlist_fs_mount || '').trim().replace(/^\/+|\/+$/g, '')
  return m ? `/d/${m}` : '/d'
})

const sampleStrmUrl = computed(() => {
  const base = String(props.cfg.media_strm_openlist_url || '').trim().replace(/\/+$/, '') || 'https://ol.example.com'
  return `${base}${playPrefix.value}/电影/示例电影 (2024)/示例电影 (2024).mkv`
})

const mountSync = computed(() => {
  const saved = String(props.cfg.media_strm_openlist_mount || '').trim().replace(/\\/g, '/').replace(/^\/+|\/+$/g, '')
  return !saved || `/${saved}` === playPrefix.value
})

const mappingTag = computed(() => {
  const m = checkRes.value?.mapping
  if (m === 'ok' && checkRes.value?.guessed) return { type: 'warning', text: '仅按名称推测正确' }
  if (m === 'ok') return { type: 'success', text: '映射正确' }
  if (m === 'name_mismatch') return { type: 'warning', text: '挂载内容不一致' }
  if (m === 'unmapped') return { type: 'info', text: '未映射' }
  return { type: 'danger', text: '映射异常' }
})

const directBadge = computed(() => {
  const dl = checkRes.value?.direct_link
  if (dl === '302') return { type: 'success', text: '直链跳转正常' }
  if (dl === 'proxy_200') return { type: 'warning', text: '经服务器中转（可播放，但占用服务器带宽）' }
  if (dl === 'forbidden') return { type: 'danger', text: '需要签名或目录密码' }
  return null
})

const checkBoxClass = computed(() => {
  const m = checkRes.value?.mapping
  if (m === 'ok' && !checkRes.value?.guessed) return 'is-success'
  return 'is-warn'
})

const STORAGE_STATUS_TEXT = {
  work: '运行中',
  disabled: '已停用',
  init: '初始化中',
  failed: '异常',
  unknown: '未知',
}

function formatStorageLabel(item) {
  const remark = item.remark || item.driver || '115'
  const st = STORAGE_STATUS_TEXT[item.status] || '状态异常'
  return `${remark} · ${item.mount_path} · ${st}`
}

watch(
  () => [props.cfg.media_openlist_storage_id, props.cfg.media_openlist_fs_mount, props.cfg.media_strm_openlist_url],
  () => {
    checkRes.value = null
  },
)

async function onSelectStorage(id) {
  const hit = storages.value.find((s) => s.id === id)
  if (!hit || !hit.mount_path) return
  const prevStrmMount = String(props.cfg.media_strm_openlist_mount || '').trim().replace(/\/+$/, '')
  const normMount = String(hit.mount_path || '').trim().replace(/\/+$/, '')
  const nextStrmMount = normMount ? `/d${normMount}` : '/d'
  if (prevStrmMount && prevStrmMount !== nextStrmMount) {
    const ok = await confirmAction({
      title: '同步更新「OpenList 挂载路径」？',
      message: `当前上方 STRM 卡片已填写挂载路径「${prevStrmMount}」，是否同步替换为「${nextStrmMount}」？`,
      confirmText: '同步替换',
      cancelText: '仅更新映射',
      type: 'warning',
    })
    props.cfg.media_openlist_fs_mount = hit.mount_path
    if (ok) props.cfg.media_strm_openlist_mount = nextStrmMount
    return
  }
  props.cfg.media_openlist_fs_mount = hit.mount_path
  props.cfg.media_strm_openlist_mount = nextStrmMount
}

async function loadStorages() {
  loadingStorages.value = true
  try {
    const res = await api.openlistStorages()
    storages.value = res?.items || []
    toast.success(`已读取 ${storages.value.length} 个 OpenList 存储`)
  } catch (e) {
    alertWarning({ title: '读取存储失败', message: errMsg(e) })
  } finally {
    loadingStorages.value = false
  }
}

async function verifyMapping() {
  if (!props.cfg.media_openlist_storage_id && !props.cfg.media_openlist_fs_mount) {
    alertWarning({ title: '尚未选择存储', message: '请先选择绑定的 OpenList 存储或填写存储挂载路径后再校验。' })
    return
  }
  checking.value = true
  try {
    const res = await api.openlistCheckMapping({
      account_id: Number(currentAccountId.value || 1),
      storage_id: String(props.cfg.media_openlist_storage_id || ''),
      fs_mount: String(props.cfg.media_openlist_fs_mount || ''),
    })
    checkRes.value = res?.result || null
    if (res?.ok) toast.success('映射校验完成')
  } catch (e) {
    alertWarning({ title: '校验失败', message: errMsg(e) })
  } finally {
    checking.value = false
  }
}

async function clearMapping() {
  const ok = await confirmAction({
    title: '清空当前工作区映射',
    message: '清空后该工作区将解除与 OpenList 存储的绑定，确认继续？',
    confirmText: '确认清空',
    danger: true,
  })
  if (!ok) return
  props.cfg.media_openlist_storage_id = ''
  props.cfg.media_openlist_fs_mount = ''
  checkRes.value = null
}

function openExternalOpenList() {
  const base = String(props.cfg.media_strm_openlist_url || '').trim().replace(/\/+$/, '')
  if (!base || !/^https?:\/\//i.test(base)) {
    alertWarning({ title: '尚未配置 OpenList 访问地址', message: '请先在上方 STRM 卡片填写有效的 OpenList 公网/局域网访问地址。' })
    return
  }
  const mount = String(props.cfg.media_openlist_fs_mount || '').trim()
  const target = mount ? `${base}${mount.startsWith('/') ? mount : '/' + mount}` : base
  window.open(target, '_blank', 'noopener,noreferrer')
}

onMounted(async () => {
  try {
    const st = await api.openlistStatus()
    openlistEnabled.value = !!st?.enabled
  } catch {
    openlistEnabled.value = false
  }
})
</script>
