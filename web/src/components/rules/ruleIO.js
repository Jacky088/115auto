import { ElMessage } from 'element-plus'
import { alertWarning } from '../../composables/confirmDialog'

export const RULE_TEMPLATES = [
  { label: '微短剧 / 短剧', pattern: '(短剧|微短剧|精品短剧)', category: '电视剧', note: '短剧识别' },
  { label: '字幕组标签（示例）', pattern: '^\\[某字幕组\\]', category: '动漫', note: '指定字幕组归动漫' },
  { label: '4K / 杜比视界电影', pattern: '(2160p|4K).*(DV|Dolby|REMUX)', category: '电影', note: '高规格电影' },
  { label: '纪录片厂牌', pattern: '(BBC|NHK|Discovery|国家地理)', category: '纪录片', note: '纪录片厂牌' },
]

export const normChan = (c) => String(c || '').trim().replace(/^@/, '').toLowerCase()
export const normChannels = (arr) => [...new Set(
  (Array.isArray(arr) ? arr : []).map(normChan).filter(Boolean),
)].sort()
export const ruleKey = (r) => [
  String(r.pattern || '').trim().toLowerCase(),
  r.scope === 'headline' ? 'headline' : 'full',
  normChannels(r.channels).join(','),
  String(r.category || '').trim(),
].join('|')

export function exportRulesJson(rules) {
  if (!rules.length) {
    alertWarning({ title: '暂无可导出的规则', message: '当前规则列表为空，请先添加规则' })
    return
  }
  const payload = rules.map((r) => ({
    pattern: r.pattern || '',
    category: r.category || '',
    priority: Number(r.priority) || 100,
    enabled: r.enabled ? 1 : 0,
    note: r.note || '',
    scope: r.scope === 'headline' ? 'headline' : 'full',
    channels: Array.isArray(r.channels) ? r.channels : [],
  }))
  try {
    const blob = new Blob([JSON.stringify({ version: 1, exported_at: new Date().toISOString(), rules: payload }, null, 2)],
      { type: 'application/json' })
    const url = URL.createObjectURL(blob)
    const a = document.createElement('a')
    const d = new Date()
    const stamp = `${d.getFullYear()}${String(d.getMonth() + 1).padStart(2, '0')}${String(d.getDate()).padStart(2, '0')}`
    a.href = url
    a.download = `115autosave-rules-${stamp}.json`
    document.body.appendChild(a)
    a.click()
    a.remove()
    URL.revokeObjectURL(url)
    ElMessage.success(`已导出 ${payload.length} 条规则`)
  } catch (e) {
    alertWarning({ title: '导出失败', message: String(e?.message || e) })
  }
}

export async function parseAndImportRulesFile(file, existingRules, validatePatterns, nextKey) {
  try {
    const text = await file.text()
    const parsed = JSON.parse(text)
    const list = Array.isArray(parsed) ? parsed : (Array.isArray(parsed?.rules) ? parsed.rules : null)
    if (!list) {
      alertWarning({ title: '导入文件格式不正确', message: '请选择由「导出规则」生成的 JSON 文件（需包含 rules 数组）' })
      return []
    }
    const existing = new Set(existingRules.map(ruleKey))
    const pending = []
    let skippedDup = 0
    for (const item of list) {
      const pattern = String(item?.pattern || '').trim()
      const category = String(item?.category || '').trim()
      if (!pattern || !category) { skippedDup += 1; continue }
      const scope = item?.scope === 'headline' ? 'headline' : 'full'
      const chans = normChannels(item?.channels)
      const key = ruleKey({ pattern, category, scope, channels: chans })
      if (existing.has(key)) { skippedDup += 1; continue }
      existing.add(key)
      pending.push({ pattern, category, scope, channels: chans, raw: item })
    }
    let invalidIdx = new Set()
    if (pending.length) {
      const results = await validatePatterns(pending.map((p) => p.pattern))
      invalidIdx = new Set(results.filter((r) => r.error).map((r) => r.index))
    }
    let maxPri = existingRules.reduce((m, r) => Math.max(m, Number(r.priority) || 0), 0)
    const toAdd = []
    let skippedInvalid = 0
    pending.forEach((p, idx) => {
      if (invalidIdx.has(idx)) { skippedInvalid += 1; return }
      const rawPri = Number(p.raw?.priority)
      let prio
      if (Number.isInteger(rawPri) && rawPri >= 1 && rawPri <= 9999) {
        prio = rawPri
      } else {
        maxPri = maxPri ? maxPri + 10 : 50
        prio = maxPri
      }
      maxPri = Math.max(maxPri, prio)
      toAdd.push({
        _key: nextKey(),
        pattern: p.pattern,
        category: p.category,
        priority: prio,
        enabled: p.raw?.enabled === 0 || p.raw?.enabled === false ? 0 : 1,
        note: String(p.raw?.note || '').slice(0, 120),
        scope: p.scope,
        channels: p.channels,
      })
    })
    const skippedParts = []
    if (skippedDup) skippedParts.push(`${skippedDup} 条重复或缺少字段`)
    if (skippedInvalid) skippedParts.push(`${skippedInvalid} 条正则未通过校验`)
    ElMessage.success(`已导入 ${toAdd.length} 条规则${skippedParts.length ? `（跳过 ${skippedParts.join('、')}）` : ''}，请检查后保存规则`)
    return toAdd
  } catch (e) {
    alertWarning({ title: '导入失败', message: `无法解析 JSON 文件：${String(e?.message || e)}` })
    return []
  }
}
