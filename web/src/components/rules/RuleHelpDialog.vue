<template>
  <el-dialog
    :model-value="modelValue"
    title="匹配规则使用帮助"
    :width="'min(780px, calc(100vw - 36px))'"
    align-center
    @update:model-value="emit('update:modelValue', $event)"
  >
    <div class="help-body">
      <h4>一、工作原理</h4>
      <ol>
        <li><b>消息去重 &amp; 黑名单</b>：同一消息只处理一次；命中频道/关键词黑名单直接拦截；若消息命中「放行词」则跳过频道/关键词黑名单（文件名正则与体积下限仍生效）；</li>
        <li><b>分类判定</b>：消息自带标签（#电影 / #剧集 等）优先，标签命中即采用该分类（即使该分类尚未配置目录映射，也不会回退到正则；链接里的 # 不算标签）；无标签时依次按「限定频道规则 → 类型字段强信号 → 通用正则规则（按优先级从小到大，<b>首条命中生效</b>）→ 类型字段泛题材词兜底」判定；</li>
        <li><b>类型字段</b>：识别消息中的「类型: 动画, 动作冒险」等字段行（兼容 emoji 前缀、加粗与全角冒号），按「类型字段映射」卡片顺序推断分类（如 动画 → 动漫）；只匹配字段行本身，不扫简介正文；动画/纪录片/综艺/少儿/剧种词等强信号优先于通用正则，剧情/犯罪/动作等泛题材词仅作正则未命中后的兜底；可在该卡片关闭推断或增删映射；</li>
        <li><b>匹配范围</b>：「整条消息」匹配标题与正文（默认）；「仅标题行」只匹配消息首个有效行，适合容易在简介里误命中的兜底规则；</li>
        <li><b>限定频道</b>：留空=全部频道生效；选择后仅对指定频道（忽略 @ 与大小写）生效；限定频道规则会优先于类型字段与通用规则，可用于人工精确覆盖（如某频道「类型: 动画」实际是动画电影）；</li>
        <li><b>目录路由</b>：按分类查找「转存整理」页配置（分享转存与云下载独立配置）；分类未配置映射或设为跳过时，任务会以「跳过」记录并写明原因。</li>
      </ol>
      <h4>二、常用正则参考</h4>
      <el-table :data="REGEX_TIPS" size="small" border>
        <el-table-column prop="frag" label="正则片段" width="180">
          <template #default="{ row }"><code>{{ row.frag }}</code></template>
        </el-table-column>
        <el-table-column prop="meaning" label="含义" />
        <el-table-column prop="demo" label="示例" width="200" />
      </el-table>
    </div>
    <template #footer>
      <el-button type="primary" @click="emit('update:modelValue', false)">我知道了</el-button>
    </template>
  </el-dialog>
</template>

<script setup>
const REGEX_TIPS = [
  { frag: '第\\d+集', meaning: '"第"+若干数字+"集"', demo: '第25集' },
  { frag: '[Ss]\\d{2}[Ee]\\d{2}', meaning: '季集格式', demo: 'S01E05' },
  { frag: '\\[组名\\]', meaning: '方括号字面量（[]需转义）', demo: '[某字幕组]' },
  { frag: 'a|b', meaning: '或', demo: '短剧|微短剧' },
]

defineProps({
  modelValue: { type: Boolean, default: false },
})

const emit = defineEmits(['update:modelValue'])
</script>
