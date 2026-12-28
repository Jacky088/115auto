// 全屏防风控扫描冻结遮罩（全局单例）：转存分流、媒体整理、重复清理预览与历史落盘补全共用。
// 采用 Aurora Glass 居中进度卡片，纯原生 DOM + textContent 安全赋值（无 XSS 风险、零额外 Vue 实例开销）。
// 遮罩期间锁定页面交互：焦点移出输入框、捕获阶段拦截除 Esc（仅可取消时放行）外的按键及滚动。
let state = null
let guard = null

export const SCAN_LOADING_TEXT = '正在扫描文件，请勿进行其他操作……（按 Esc 可取消扫描）'

function installGuard(allowEscape) {
  if (guard) removeGuard()
  const keys = (e) => {
    if (allowEscape && e.key === 'Escape') return
    e.preventDefault()
    e.stopPropagation()
  }
  const scroll = (e) => {
    e.preventDefault()
  }
  guard = { keys, scroll }
  // 捕获阶段拦截，先于业务组件的冒泡监听执行，避免扫描期间误触其他操作
  window.addEventListener('keydown', keys, true)
  window.addEventListener('wheel', scroll, { capture: true, passive: false })
  window.addEventListener('touchmove', scroll, { capture: true, passive: false })
}

function removeGuard() {
  if (!guard) return
  window.removeEventListener('keydown', guard.keys, true)
  window.removeEventListener('wheel', guard.scroll, true)
  window.removeEventListener('touchmove', guard.scroll, true)
  guard = null
}

function el(tag, className, text) {
  const node = document.createElement(tag)
  if (className) node.className = className
  if (text != null) node.textContent = text
  return node
}

function normalizeOpts(input) {
  if (typeof input === 'string') {
    const clean = input.replace(/[（(]按\s*Esc\s*可取消扫描[)）]/g, '').trim()
    return {
      title: '正在扫描文件',
      desc: clean || '扫描期间请勿进行其他操作',
      cancelable: true,
      onCancel: null,
    }
  }
  const opts = input || {}
  return {
    title: opts.title || '正在扫描文件',
    desc: opts.desc || '扫描期间请勿进行其他操作',
    cancelable: opts.cancelable !== false,
    onCancel: typeof opts.onCancel === 'function' ? opts.onCancel : null,
  }
}

export function showScanLoading(input = SCAN_LOADING_TEXT) {
  closeScanLoading()
  const opts = normalizeOpts(input)
  try {
    document.activeElement?.blur?.()
  } catch {
    // 忽略：极端情况下 blur 不可用不影响遮罩
  }

  const root = el('div', 'scan-overlay')
  root.setAttribute('role', 'dialog')
  root.setAttribute('aria-modal', 'true')
  root.setAttribute('aria-busy', 'true')

  const card = el('div', 'scan-card')
  const spinWrap = el('div', 'scan-spinner-wrap')
  spinWrap.appendChild(el('div', 'scan-spinner'))
  const titleEl = el('div', 'scan-title', opts.title)
  const descEl = el('div', 'scan-desc', opts.desc)

  const metricsEl = el('div', 'scan-metrics')
  metricsEl.style.display = 'none'
  const mkMetric = (label) => {
    const box = el('div', 'scan-metric')
    const val = el('div', 'scan-metric-val', '-')
    box.appendChild(val)
    box.appendChild(el('div', 'scan-metric-lbl', label))
    metricsEl.appendChild(box)
    return val
  }
  const dirsVal = mkMetric('目录数')
  const reqVal = mkMetric('请求数')
  const elapsedVal = mkMetric('已耗时')

  const actionsEl = el('div', 'scan-actions')
  let cancelBtn = null
  if (opts.cancelable && opts.onCancel) {
    cancelBtn = el('button', 'scan-cancel-btn', '取消扫描')
    cancelBtn.type = 'button'
    cancelBtn.addEventListener('click', () => {
      if (cancelBtn.disabled) return
      opts.onCancel()
    })
    actionsEl.appendChild(cancelBtn)
    actionsEl.appendChild(el('div', 'scan-foot-hint scan-esc-hint', '桌面端按 Esc 也可取消，完成后自动解除锁定'))
  } else {
    actionsEl.appendChild(el('div', 'scan-foot-hint', '扫描期间已锁定操作，完成后自动解除'))
  }

  card.appendChild(spinWrap)
  card.appendChild(titleEl)
  card.appendChild(descEl)
  card.appendChild(metricsEl)
  card.appendChild(actionsEl)
  root.appendChild(card)
  document.body.appendChild(root)

  const update = (patch = {}) => {
    if (!state || state.root !== root) return
    if (patch.title != null) titleEl.textContent = String(patch.title)
    if (patch.desc != null) descEl.textContent = String(patch.desc)
    const hasMetrics = patch.dirs != null || patch.requests != null || patch.elapsed != null
    if (hasMetrics) {
      metricsEl.style.display = ''
      if (patch.dirs != null) dirsVal.textContent = String(patch.dirs)
      if (patch.requests != null) reqVal.textContent = String(patch.requests)
      if (patch.elapsed != null) elapsedVal.textContent = String(patch.elapsed)
    }
    if (patch.cancelling != null) {
      const flag = Boolean(patch.cancelling)
      root.classList.toggle('is-cancelling', flag)
      if (cancelBtn) {
        cancelBtn.disabled = flag
        cancelBtn.textContent = flag ? '正在取消扫描…' : '取消扫描'
      }
    }
  }

  const handle = {
    update,
    setText(text) {
      update({ desc: text })
    },
    close: closeScanLoading,
  }

  state = { root, handle }
  installGuard(opts.cancelable)
  return handle
}

export function closeScanLoading() {
  removeGuard()
  if (state) {
    state.root.remove()
    state = null
  }
}
