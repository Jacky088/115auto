import { onBeforeUnmount, onMounted } from 'vue'

function isEditableTarget(target) {
  if (!target || !(target instanceof HTMLElement)) return false
  const tag = target.tagName
  if (tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT') return true
  return target.isContentEditable
}

function hasOpenModal() {
  if (typeof document === 'undefined') return false
  const overlays = document.querySelectorAll('.el-overlay')
  for (const el of overlays) {
    if (window.getComputedStyle(el).display !== 'none') return true
  }
  return false
}

/**
 * 网盘文件页快捷键：F2 重命名、Delete 删除、Ctrl+C/X/V 网盘剪贴板、
 * Ctrl+A 全选当前页、Esc 取消选择、Backspace / Alt+← 返回上一级。
 * 输入框聚焦、存在选中文本或弹窗打开时自动退让，不干扰浏览器原生操作。
 */
export function useFileShortcuts({
  selected,
  clipboard,
  isSearching,
  busy,
  onRename,
  onDelete,
  onCopy,
  onCut,
  onPaste,
  onCloseContextMenu,
  onUp,
  canGoUp,
  onSelectAll,
  onEscape,
}) {
  const onKeydown = (e) => {
    if (e.defaultPrevented) return
    if (isEditableTarget(e.target) || hasOpenModal()) return

    if (e.key === 'Escape') {
      if (selected.value.length > 0) {
        e.preventDefault()
        onCloseContextMenu?.()
        onEscape?.()
      }
      return
    }

    const plainBack = e.key === 'Backspace' && !e.ctrlKey && !e.metaKey && !e.altKey && !e.shiftKey
    const altLeft = e.altKey && e.key === 'ArrowLeft' && !e.ctrlKey && !e.metaKey && !e.shiftKey
    if (plainBack || altLeft) {
      if (canGoUp?.()) {
        e.preventDefault()
        onCloseContextMenu?.()
        onUp?.()
      }
      return
    }

    if (e.key === 'F2' && !e.ctrlKey && !e.metaKey && !e.altKey) {
      if (selected.value.length === 1 && !busy.value) {
        e.preventDefault()
        onCloseContextMenu?.()
        onRename?.(selected.value[0])
      }
      return
    }

    if (e.key === 'Delete' && !e.ctrlKey && !e.metaKey && !e.altKey) {
      if (selected.value.length > 0 && !busy.value) {
        e.preventDefault()
        onCloseContextMenu?.()
        onDelete?.()
      }
      return
    }

    const mod = e.ctrlKey || e.metaKey
    if (!mod || e.altKey || e.shiftKey) return
    const key = e.key.toLowerCase()

    if (key === 'a') {
      if (onSelectAll) {
        e.preventDefault()
        onCloseContextMenu?.()
        onSelectAll()
      }
      return
    }

    if (key === 'c') {
      const textSel = typeof window !== 'undefined' ? String(window.getSelection?.() || '') : ''
      if (textSel) return
      if (selected.value.length > 0 && !busy.value) {
        e.preventDefault()
        onCloseContextMenu?.()
        onCopy?.()
      }
      return
    }

    if (key === 'x') {
      const textSel = typeof window !== 'undefined' ? String(window.getSelection?.() || '') : ''
      if (textSel) return
      if (selected.value.length > 0 && !busy.value) {
        e.preventDefault()
        onCloseContextMenu?.()
        onCut?.()
      }
      return
    }

    if (key === 'v') {
      if (!isSearching.value && clipboard?.value && !busy.value) {
        e.preventDefault()
        onCloseContextMenu?.()
        onPaste?.()
      }
    }
  }

  onMounted(() => window.addEventListener('keydown', onKeydown))
  onBeforeUnmount(() => window.removeEventListener('keydown', onKeydown))
}
