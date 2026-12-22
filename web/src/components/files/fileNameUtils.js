/**
 * 网盘文件重命名辅助：拆分/锁定扩展名、粘贴防重后缀与扩展名变更检测。
 */

const VALID_EXT_RE = /^\.[A-Za-z0-9]{1,15}$/

/**
 * 将文件名拆分为「主文件名 + 扩展名」。
 * - 文件夹、无扩展名文件、`.` 开头的隐藏文件、中文句点/非标准后缀均不拆分。
 */
export function splitFileName(fullName, isDir = false) {
  const raw = String(fullName || '')
  if (isDir || !raw.trim()) {
    return { hasExt: false, base: raw, ext: '' }
  }
  const trimmedEnd = raw.trimEnd()
  const dot = trimmedEnd.lastIndexOf('.')
  if (dot <= 0 || dot >= trimmedEnd.length - 1) {
    return { hasExt: false, base: raw, ext: '' }
  }
  const ext = trimmedEnd.slice(dot)
  if (!VALID_EXT_RE.test(ext)) {
    return { hasExt: false, base: raw, ext: '' }
  }
  return {
    hasExt: true,
    base: trimmedEnd.slice(0, dot),
    ext,
  }
}

/**
 * 组合重命名最终名称：
 * - 锁定扩展名模式下，若用户误把带同扩展名的完整文件名粘贴进主名输入框，自动去重避免出现 `.mkv.mkv`。
 */
export function composeRenamedName({ base, fullName, origExt, lockExt }) {
  if (!lockExt || !origExt) {
    return {
      name: String(fullName || '').trim(),
      deduped: false,
    }
  }
  const trimmedBase = String(base || '').trim()
  if (!trimmedBase) {
    return { name: '', deduped: false }
  }
  if (trimmedBase.toLowerCase().endsWith(origExt.toLowerCase())) {
    const stripped = trimmedBase.slice(0, -origExt.length).trim()
    if (stripped) {
      return { name: `${stripped}${origExt}`, deduped: true }
    }
  }
  return {
    name: `${trimmedBase}${origExt}`,
    deduped: false,
  }
}

/**
 * 检测普通文件的扩展名是否发生变化（忽略大小写差异；文件夹与原本无扩展名的文件返回 false）。
 */
export function hasExtensionChanged(origName, newName, isDir = false) {
  if (isDir) return false
  const oldSplit = splitFileName(origName, false)
  if (!oldSplit.hasExt) return false
  const newSplit = splitFileName(newName, false)
  if (!newSplit.hasExt) return true
  return oldSplit.ext.toLowerCase() !== newSplit.ext.toLowerCase()
}
