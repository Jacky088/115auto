import { ElMessage } from 'element-plus'
import { api } from '../api'
import { confirmAction } from './confirmDialog'
import { showScanLoading, closeScanLoading } from './scanLoading'

const sleep = (ms, signal) => new Promise((resolve) => {
  if (signal?.aborted) { resolve(); return }
  const timer = setTimeout(() => {
    if (signal) signal.removeEventListener('abort', onAbort)
    resolve()
  }, ms)
  const onAbort = () => {
    clearTimeout(timer)
    resolve()
  }
  if (signal) signal.addEventListener('abort', onAbort, { once: true })
})

const fmtElapsed = (s) => {
  const v = Math.max(0, Math.round(Number(s) || 0))
  return v >= 60 ? `${Math.floor(v / 60)}分${v % 60}秒` : `${v}秒`
}

async function startJob(base, body, headers = {}) {
  const { data } = await api.post(`${base}/start`, body, { timeout: 30000, headers })
  return data || {}
}

/**
 * 异步扫描预览：POST {base}/start → 轮询 {base}/status → 返回最终 result。
 * - 扫描在后台 job 中执行，HTTP 不会因大目录扫描超时；
 * - 若历史索引预估目录数过大：>2 万先弹确认（分批扫描），>10 万直接拒绝；
 * - 遮罩实时显示进度，按 Esc 可请求取消；组件卸载/切工作区 abort 时同步通知后端取消；
 * - 轮询失败自动重试 3 次；前端等待超时只停止等待，不取消后台任务。
 * @param {string} base 预览接口基地址，如 /api/dedupe/preview
 * @param {object} body start 请求体（rule_ids 等）
 * @param {{text?: string, timeout?: number, signal?: AbortSignal}} opts 遮罩初始文案 / 前端等待上限 / 取消信号
 */
export async function runPreviewJob(base, body = {}, opts = {}) {
  const { text = '正在扫描文件，请勿进行其他操作……（按 Esc 可取消扫描）', timeout = 900000, signal = null } = opts
  const originAccountId = sessionStorage.getItem('autosave_account_id') || ''
  const originHeaders = originAccountId ? { 'X-Account-Id': originAccountId } : {}
  const makeAborted = () => {
    const err = new Error('已退出当前页面，停止等待扫描结果')
    err.silent = true
    err.aborted = true
    return err
  }
  if (signal?.aborted) throw makeAborted()
  let started = await startJob(base, body, originHeaders)
  if (signal?.aborted) throw makeAborted()
  if (started.need_confirm) {
    const ok = await confirmAction({
      title: '扫描范围较大',
      message: started.msg,
      confirmText: '分批继续扫描',
      cancelText: '缩小目录范围',
      type: 'warning',
    })
    if (!ok) {
      const err = new Error('已取消扫描，请缩小目录范围后再试')
      err.cancelled = true
      throw err
    }
    if (signal?.aborted) throw makeAborted()
    started = await startJob(base, { ...(body || {}), confirm_large: true }, originHeaders)
    if (signal?.aborted) throw makeAborted()
  }
  if (started.reject) throw new Error(started.msg || '扫描范围超过上限，已拒绝')
  if (!started.ok || !started.job_id) throw new Error(started.msg || '扫描任务发起失败')

  const jobId = started.job_id
  let cancelRequested = false
  const sendCancel = (resetOnError = false) => {
    if (cancelRequested) return
    cancelRequested = true
    api.post(`${base}/cancel`, { job_id: jobId }, { headers: originHeaders }).catch(() => {
      if (resetOnError) cancelRequested = false
    })
  }
  const onAbort = () => sendCancel(false)
  if (signal) signal.addEventListener('abort', onAbort, { once: true })
  const cleanTitle = String(text || '')
    .replace(/[（(]按\s*Esc\s*可取消扫描[)）]/g, '')
    .replace(/，?请勿进行其他操作.*$/, '')
    .replace(/[…。]+$/, '')
    .trim() || '正在扫描文件'
  const mask = showScanLoading({
    title: cleanTitle,
    desc: '正在准备扫描任务，请勿切换页面或进行其他操作',
    cancelable: true,
    onCancel: () => sendCancel(true),
  })
  const onKey = (e) => {
    if (e.key === 'Escape') sendCancel(true)
  }
  window.addEventListener('keydown', onKey)
  const deadline = Date.now() + timeout
  let pollFailures = 0
  try {
    for (;;) {
      await sleep(1500, signal)
      if (signal?.aborted) throw makeAborted()
      let st = null
      try {
        const resp = await api.get(`${base}/status`, {
          params: { job_id: jobId }, timeout: 30000, headers: originHeaders,
        })
        st = resp.data
        pollFailures = 0
      } catch (e) {
        if (signal?.aborted) throw makeAborted()
        pollFailures += 1
        if (pollFailures >= 3) {
          throw new Error('扫描进度查询连续失败（网络或服务异常），请稍后重新点击预览查看结果', { cause: e })
        }
        mask?.update?.({
          title: '进度查询重试中',
          desc: `网络波动，正在第 ${pollFailures}/3 次重试，请稍候…`,
        })
        continue
      }
      if (!st?.ok) throw new Error(st?.msg || '扫描状态查询失败')
      mask?.update?.({
        title: cancelRequested ? '正在取消扫描…' : cleanTitle,
        desc: cancelRequested ? '正在安全中止当前扫描，请稍候…' : (st.label || '正在遍历目录，请勿进行其他操作'),
        dirs: st.dirs || 0,
        requests: st.requests || 0,
        elapsed: fmtElapsed(st.elapsed),
        cancelling: cancelRequested,
      })
      if (st.state !== 'running') {
        const result = st.result || {}
        if (st.state === 'cancelled') {
          const err = new Error(result.msg || '扫描已取消')
          err.cancelled = true
          throw err
        }
        if (st.state === 'failed' || result.ok === false) {
          throw new Error(result.msg || st.error || '扫描失败')
        }
        return result
      }
      if (Date.now() > deadline) {
        ElMessage.warning('扫描仍在后台继续，已停止等待；请稍后重新点击预览查看结果')
        const err = new Error('扫描仍在后台继续，请稍后重新点击预览')
        err.silent = true
        throw err
      }
    }
  } finally {
    if (signal) signal.removeEventListener('abort', onAbort)
    window.removeEventListener('keydown', onKey)
    closeScanLoading()
  }
}
