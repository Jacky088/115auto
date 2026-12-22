<template>
  <el-dialog
    v-model="visible"
    title="向前补全早期分集"
    :width="'min(480px, calc(100vw - 36px))'"
    align-center
    destroy-on-close
    :close-on-click-modal="!loading"
    :close-on-press-escape="!loading"
    :show-close="!loading"
  >
    <el-form label-width="96px">
      <el-form-item label="剧名关键词">
        <el-input v-model="form.keyword" maxlength="100" placeholder="用于匹配频道历史帖子的剧名" />
      </el-form-item>

      <!-- 转存记录模式：支持手动校准当前集数与频道 -->
      <template v-if="form.mode === 'transfer'">
        <el-form-item label="当前集数">
          <el-input-number v-model="form.ep" :min="1" :max="999" :precision="0" :value-on-clear="1" style="width: 130px" />
          <span class="bf-line" style="margin-left: 8px">{{ epRange }}</span>
        </el-form-item>
        <el-form-item label="频道">
          <span class="bf-line">@{{ form.channel }}</span>
        </el-form-item>
      </template>

      <!-- 订阅模式：从最近成功记录自动锚定 -->
      <template v-else>
        <el-form-item label="锚点记录">
          <span class="bf-line">将自动查找该剧最近一次成功转存，以其来源频道与消息为向前翻页起点</span>
        </el-form-item>
      </template>
    </el-form>

    <div class="bf-tip">
      向前翻找频道历史中的早期分集（默认最多 50 页，集数较多时自动放宽到最多 200 页）并优先入队，已存集数自动跳过；若早期链接失效将标记失败，后续补发新链接仍会正常转存。
    </div>

    <template #footer>
      <el-button :disabled="loading" @click="visible = false">取消</el-button>
      <el-button type="primary" :loading="loading" @click="submit">确认补全</el-button>
    </template>
  </el-dialog>
</template>

<script setup>
import { computed, ref } from 'vue'
import { ElMessage } from 'element-plus'
import { api, errMsg, saveOk } from '../api'
import { alertWarning } from '../composables/confirmDialog'

const emit = defineEmits(['done'])
const visible = ref(false)
const loading = ref(false)
let openSeq = 0
const form = ref({
  mode: 'subscription', // 'subscription' | 'transfer'
  keyword: '',
  transferId: null,
  channel: '',
  ep: 1
})

const epRange = computed(() => {
  const n = parseInt(form.value.ep, 10)
  if (!n || n <= 1) return '（需 ≥ 2 集才可向前补全）'
  return `（将向前翻找第 1~${n - 1} 集）`
})

const extractEp = (t) => {
  const clean = String(t || '').replace(/(?:[全共总]\s*\d+\s*[集话話期]|\d+\s*[集话話期]\s*全)/g, ' ')
  const mRangeS = clean.match(/(?<![0-9A-Za-z])[Ss]0*\d{1,4}[\s._-]*[Ee]0*\d{1,4}\s*[-~～]\s*[Ee]?0*(\d{1,4})(?![0-9A-Za-z])/)
  if (mRangeS) return parseInt(mRangeS[1], 10)
  const mRangeCn = clean.match(/第\s*0*\d{1,4}\s*[-~～至到]\s*0*(\d{1,4})\s*[集话話期]/)
  if (mRangeCn) return parseInt(mRangeCn[1], 10)
  const mRangeE = clean.match(/(?<![0-9A-Za-z])[Ee][Pp]?\s?0*\d{1,4}\s*[-~～]\s*(?:[Ee][Pp]?)?0*(\d{1,4})(?![0-9A-Za-z])/)
  if (mRangeE) return parseInt(mRangeE[1], 10)
  const m = clean.match(/(?<![0-9A-Za-z])[Ss]0*\d{1,4}[\s._-]*[Ee]0*(\d{1,4})(?![0-9A-Za-z])/)
    || clean.match(/第\s*0*(\d{1,4})\s*[集话話期]/)
    || clean.match(/(?<![0-9A-Za-z])[Ee][Pp]?\s?0*(\d{1,4})(?![0-9A-Za-z])/)
  return m ? parseInt(m[1], 10) : 1
}

const stripEpisode = (t) => String(t || '')
  .replace(/【.*?】|\[.*?\]/g, ' ')
  .replace(/(?:[全共总]\s*\d+\s*[集话話期]|\d+\s*[集话話期]\s*全)/g, ' ')
  .replace(/(?<![0-9A-Za-z])[Ss]\d{1,2}[\s._-]*[Ee]\d{1,4}(?:\s*[-~～]\s*[Ee]?\d{1,4})?(?![0-9A-Za-z])/g, '')
  .replace(/(?<![0-9A-Za-z])[Ee][Pp]?\s?\d{1,4}(?:\s*[-~～]\s*(?:[Ee][Pp]?)?\d{1,4})?(?![0-9A-Za-z])/g, '')
  .replace(/第\s?\d{1,4}(?:\s*[-~～至到]\s*\d{1,4})?\s?[集话話期]/g, '')
  .replace(/[（(]\d{4}[）)]?/g, '')
  .trim()

const openForTransfer = (row) => {
  openSeq += 1
  const t = row.title || ''
  const kw = (stripEpisode(t) || t).slice(0, 100)
  form.value = {
    mode: 'transfer',
    transferId: row.id,
    keyword: kw,
    channel: row.channel || '',
    ep: Math.min(999, Math.max(1, extractEp(t)))
  }
  visible.value = true
}

const openForSubscription = (row) => {
  openSeq += 1
  form.value = {
    mode: 'subscription',
    transferId: null,
    keyword: String(row.keyword || '').slice(0, 100),
    channel: '',
    ep: 1
  }
  visible.value = true
}

const submit = async () => {
  if (loading.value) return
  if (!form.value.keyword.trim()) {
    alertWarning({ title: '请完善输入', message: '请填写剧名关键词' })
    return
  }
  if (form.value.mode === 'transfer' && (!form.value.ep || form.value.ep < 2)) {
    alertWarning({ title: '集数需大于 1', message: '当前集数需 ≥ 2（第 1 集没有更早的分集可补）' })
    return
  }
  const seq = openSeq
  loading.value = true
  try {
    const payload = form.value.mode === 'transfer'
      ? {
          transfer_id: form.value.transferId,
          keyword: form.value.keyword.trim().slice(0, 100),
          current_ep: form.value.ep
        }
      : { keyword: form.value.keyword.trim().slice(0, 100) }

    const { data } = await api.post('/api/backfill/episodes', payload)
    if (seq !== openSeq) return
    saveOk('已开始向前补全', `《${data.base}》${data.episodes}，任务将优先入队`)
    visible.value = false
    emit('done')
  } catch (e) {
    if (seq === openSeq) ElMessage.error(errMsg(e))
  } finally {
    if (seq === openSeq) loading.value = false
  }
}

defineExpose({
  openForTransfer,
  openForSubscription
})
</script>

<style scoped>
.bf-tip {
  font-size: var(--fs-caption);
  line-height: 1.55;
  color: var(--saas-text-sub);
  background: var(--subcard-bg);
  border: 1px dashed rgba(37, 107, 245, 0.30);
  border-radius: var(--r-sm);
  padding: 8px 12px;
  margin-top: 10px;
}
.bf-line {
  color: var(--saas-text-main);
  font-size: var(--fs-body);
}
</style>
