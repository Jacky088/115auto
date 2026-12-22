import { ElMessage } from 'element-plus'

/**
 * 复制文本到剪贴板：HTTPS 下优先 navigator.clipboard，局域网 HTTP 环境回退 execCommand。
 */
export async function copyText(text) {
  const val = String(text ?? '')
  try {
    if (navigator?.clipboard?.writeText) {
      await navigator.clipboard.writeText(val)
      ElMessage.success('已复制到剪贴板')
      return true
    }
  } catch {
    // 回退至 textarea + execCommand
  }
  try {
    const ta = document.createElement('textarea')
    ta.value = val
    ta.setAttribute('readonly', '')
    ta.style.position = 'fixed'
    ta.style.left = '-9999px'
    ta.style.opacity = '0'
    document.body.appendChild(ta)
    ta.select()
    const ok = document.execCommand('copy')
    document.body.removeChild(ta)
    if (ok) {
      ElMessage.success('已复制到剪贴板')
      return true
    }
  } catch {
    // ignore
  }
  ElMessage.warning('复制失败，请手动选择复制')
  return false
}

/**
 * 校验 115 文件/目录名称，与后端 _validate_entry_name 口径一致。
 * 返回空字符串表示合法，否则返回中文错误提示。
 */
export function validateEntryName(raw, label = '名称') {
  const name = String(raw ?? '').trim()
  if (!name) return `请输入${label}`
  if (name === '.' || name === '..') return `${label}不能为 . 或 ..`
  if (/[/\\<>"]/.test(name)) return `${label}不能包含 /、\\、<、> 或 "`
  if (Array.from(name).some((ch) => ch.charCodeAt(0) < 0x20)) {
    return `${label}不能包含换行或控制字符`
  }
  if (new TextEncoder().encode(name).length > 255) {
    return `${label}不能超过 255 字节（UTF-8 编码）`
  }
  return ''
}
