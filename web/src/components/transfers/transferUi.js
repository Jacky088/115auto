/** 转存/云下载记录的图标与状态语义映射（全站统一柔彩方标 + 状态胶囊）。 */
export function transferKindMeta(row) {
  if (row?.kind === 'offline') return { label: '云下载', icon: 'archive', tone: 'amber' }
  if (Number(row?.priority) > 0) return { label: '补全', icon: 'check-list', tone: 'red' }
  if (row?.increment) return { label: '追更', icon: 'refresh', tone: 'purple' }
  return { label: '分享', icon: 'video', tone: 'blue' }
}

export function transferStatusTone(status) {
  if (status === 'success') return 'green'
  if (status === 'failed' || status === 'blocked') return 'red'
  if (['queued', 'running', 'submitted', 'retrying'].includes(status)) return 'amber'
  if (status === 'duplicate' || status === 'skipped') return 'gray'
  return 'blue'
}
