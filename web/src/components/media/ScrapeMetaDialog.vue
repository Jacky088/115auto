<template>
  <el-dialog
    :model-value="modelValue"
    class="media-dialog"
    title="本地元数据与 STRM 详情（仅保存在本机，不上传 115）"
    width="min(760px, calc(100vw - 36px))"
    align-center
    @update:model-value="$emit('update:modelValue', $event)"
  >
    <div v-if="data" class="meta-view">
      <div class="mb12" style="font-size:12px;color:var(--text-muted)">
        存储位置：<code>{{ data.meta_dir }}</code>
      </div>
      <div v-if="data.has_poster || data.has_fanart" class="meta-imgs mb12">
        <img v-if="data.has_poster" :src="`/api/media/poster/local?task_id=${taskId}&file=poster.jpg&${aidQuery}${verQuery}`" class="meta-poster" />
        <img v-if="data.has_fanart" :src="`/api/media/poster/local?task_id=${taskId}&file=fanart.jpg&${aidQuery}${verQuery}`" class="meta-fanart" />
      </div>
      <el-collapse v-if="data.strms && data.strms.length" class="mb12">
        <el-collapse-item :title="`STRM 直链文件（${data.strms.length} 个）`">
          <div v-for="s in data.strms" :key="s.path" style="font-size:12px;margin-bottom:6px;word-break:break-all">
            <div><b>{{ s.path }}</b></div>
            <code>{{ s.url }}</code>
          </div>
        </el-collapse-item>
      </el-collapse>
      <el-collapse v-if="data.nfos && data.nfos.length">
        <el-collapse-item v-for="n in data.nfos" :key="n.path" :title="n.path">
          <pre class="nfo-code">{{ n.content }}</pre>
        </el-collapse-item>
      </el-collapse>
    </div>
  </el-dialog>
</template>

<script setup>
import { computed } from 'vue'
import { useAccountStore } from '../../composables/accountStore'

const props = defineProps({
  modelValue: Boolean,
  taskId: { type: Number, default: 0 },
  data: { type: Object, default: null },
})
defineEmits(['update:modelValue'])

// <img> 请求无法携带 X-Account-Id 请求头，通过查询参数 account_id 让后端按当前工作区校验归属
const { currentAccountId } = useAccountStore()
const aidQuery = computed(() => `account_id=${Number(currentAccountId.value || 1)}`)
const verQuery = computed(() => (props.data?.poster_ver ? `&v=${props.data.poster_ver}` : ''))
</script>
