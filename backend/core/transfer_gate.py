"""转存与整理/刮削互斥协调门闸（Transfer Gate）：
支持按 account_id 独立门闸实例（跨账户并线，单账户内部严格排空 + 四向互斥独占）：
1. 排空阶段 (DRAINING)：记下进入时刻的转存水线 cutoff_id，停止接收新补全任务，
   让转存工作器与云下载核对消化 cutoff_id 之前已入队的全部在途任务直到终态；
2. 独占阶段 (ORGANIZING)：active_mode 锁定为 'auto_move' | 'organize' | 'scrape' | 'strm' | 'dedupe' 之一，
   该账户的转存/云下载工作器挂起，独占模块严格 FIFO 串行访问 115；
3. 恢复阶段 (IDLE)：释放独占锁与工作器门闸，恢复转存与云下载消费。
"""
import asyncio
import threading
import time

from . import logstream
from .. import database as db
from ..pan115 import manager as _pan_mgr

_MODE_LABELS = {
    "none": "空闲",
    "auto_move": "自动归档分流",
    "organize": "目录整理",
    "scrape": "媒体刮削",
    "strm": "STRM 生成",
    "dedupe": "重复清理",
    "dest_backfill": "补全落盘记录",
}

# 兼容旧单测直接读写模块级属性（映射到默认账户门闸）
_state: str = "idle"
_active_mode: str = "none"
_cutoff_id: int | None = None
_cancel_requested: bool = False
_transfer_active: bool = False
_media_progress: dict = {}
_intake_event: asyncio.Event | None = None
_worker_event: asyncio.Event | None = None


class AccountGate:
    """单个 115 账户的独立排空与独占协调门闸。"""

    def __init__(self, account_id: int, *, is_legacy_default: bool = False) -> None:
        self.account_id = int(account_id)
        self.is_legacy_default = is_legacy_default
        self.state: str = "idle"
        self.active_mode: str = "none"
        self.cutoff_id: int | None = None
        self.cancel_requested: bool = False
        self.transfer_active: bool = False
        self.mode_lock = threading.Lock()
        self.media_progress: dict = _media_progress if is_legacy_default else {}
        self.intake_event: asyncio.Event | None = None
        self.worker_event: asyncio.Event | None = None

    def get_intake_event(self) -> asyncio.Event:
        if self.intake_event is None:
            self.intake_event = asyncio.Event()
            self.intake_event.set()
        return self.intake_event

    def get_worker_event(self) -> asyncio.Event:
        if self.worker_event is None:
            self.worker_event = asyncio.Event()
            self.worker_event.set()
        return self.worker_event

    def _effective_state(self) -> str:
        if self.is_legacy_default and _state != "idle" and self.state == "idle":
            return _state
        return self.state

    def is_exclusive_busy(self) -> bool:
        return self.active_mode != "none" or self._effective_state() != "idle"

    def set_media_progress(self, info: dict | None) -> None:
        if info:
            d = dict(info)
            d.setdefault("updated_at", time.time())
            self.media_progress.clear()
            self.media_progress.update(d)
        else:
            self.media_progress.clear()

    def try_begin_exclusive(self, mode: str, require_running: bool = True) -> tuple[bool, str]:
        global _cancel_requested
        if mode not in ("auto_move", "organize", "scrape", "strm", "dedupe", "dest_backfill"):
            return False, f"无效的独占模式: {mode}"
        if require_running and str(db.get_setting("running", False)).lower() != "true":
            return False, "系统处于停止状态，请先在顶栏点击「开始运行」启动系统"
        with self.mode_lock:
            if self.active_mode != "none" or self._effective_state() != "idle":
                cur = _MODE_LABELS.get(self.active_mode, self.active_mode)
                return False, f"当前「{cur}」正在排队或执行中，同一时刻仅允许运行一个互斥任务"
            self.active_mode = mode
            self.state = "draining"
            self.cancel_requested = False
            if self.is_legacy_default:
                _cancel_requested = False
            now = time.time()
            self.set_media_progress({"mode": mode, "phase": "draining", "started_at": now, "updated_at": now})
            return True, ""

    def reset_on_drain_abort(self) -> None:
        with self.mode_lock:
            self.state = "idle"
            self.active_mode = "none"
            self.cutoff_id = None
            self.media_progress.pop("drain_started_at", None)
            self.get_intake_event().set()

    def resume_all(self) -> None:
        global _state, _active_mode, _cutoff_id, _cancel_requested
        prev_mode = self.active_mode
        log_mod = "transfer" if prev_mode == "dest_backfill" else (
            prev_mode if prev_mode in ("organize", "scrape", "strm", "dedupe") else "auto_move"
        )
        with self.mode_lock:
            self.state = "idle"
            self.active_mode = "none"
            self.cutoff_id = None
            self.cancel_requested = False
            self.media_progress.clear()
            if self.is_legacy_default:
                _state = "idle"
                _active_mode = "none"
                _cutoff_id = None
                _cancel_requested = False
        self.get_worker_event().set()
        self.get_intake_event().set()
        if prev_mode == "dest_backfill":
            logstream.info(log_mod, "▶️ 补全落盘记录已结束，已恢复互斥门闸。")
        else:
            logstream.info(log_mod, "▶️ 整理/刮削独占任务已结束，已恢复新任务接收与转存工作器。")

    def reset_for_tests(self) -> None:
        with self.mode_lock:
            self.state = "idle"
            self.active_mode = "none"
            self.cutoff_id = None
            self.cancel_requested = False
            self.transfer_active = False
            self.media_progress.clear()
        if self.intake_event is not None:
            self.intake_event.set()
        if self.worker_event is not None:
            self.worker_event.set()
        self.intake_event = None
        self.worker_event = None


_gates_lock = threading.Lock()
_gates: dict[int, AccountGate] = {}


def for_account(account_id: int | None = None) -> AccountGate:
    """获取指定账户的门闸实例（默认回退到当前上下文或默认账户）。"""
    aid = _pan_mgr.resolve_account_id(account_id)
    with _gates_lock:
        g = _gates.get(aid)
        if g is None:
            g = AccountGate(aid, is_legacy_default=(aid == 1))
            _gates[aid] = g
        return g


def _get_intake_event(account_id: int | None = None) -> asyncio.Event:
    return for_account(account_id).get_intake_event()


def _get_worker_event(account_id: int | None = None) -> asyncio.Event:
    return for_account(account_id).get_worker_event()


def get_gate_state(account_id: int | None = None) -> str:
    """获取当前门闸状态：idle | draining | organizing"""
    return for_account(account_id)._effective_state()


def get_active_mode(account_id: int | None = None) -> str:
    """获取当前占用的独占模块：none | auto_move | organize | scrape"""
    return for_account(account_id).active_mode


def get_active_mode_label(account_id: int | None = None) -> str:
    """获取当前占用独占模块的中文显示名（禁止向用户直接暴露内部 mode 变量）。"""
    mode = get_active_mode(account_id)
    return _MODE_LABELS.get(mode, mode)


def is_auto_move_running(account_id: int | None = None) -> bool:
    """兼容旧接口：auto_move 整理处于执行期时返回 True。"""
    g = for_account(account_id)
    return g._effective_state() == "organizing" and g.active_mode in ("auto_move", "none")


def is_organize_running(account_id: int | None = None) -> bool:
    g = for_account(account_id)
    return g.active_mode == "organize" and g._effective_state() in ("draining", "organizing")


def is_scrape_running(account_id: int | None = None) -> bool:
    g = for_account(account_id)
    return g.active_mode == "scrape" and g._effective_state() in ("draining", "organizing")


def is_exclusive_busy(account_id: int | None = None) -> bool:
    return for_account(account_id).is_exclusive_busy()


def any_exclusive_busy() -> bool:
    """检查是否存在任意工作区处于互斥写任务（排空或整理中）。"""
    with _gates_lock:
        gates = list(_gates.values())
    return any(g.is_exclusive_busy() for g in gates)


def any_transfer_active() -> bool:
    """检查是否存在任意工作区正在执行转存提交。"""
    with _gates_lock:
        gates = list(_gates.values())
    return any(g.transfer_active for g in gates)


def request_cancel(account_id: int | None = None) -> None:
    """请求温和中止指定工作区正在运行的整理/刮削批次。"""
    global _cancel_requested
    g = for_account(account_id)
    g.cancel_requested = True
    if g.is_legacy_default:
        _cancel_requested = True


def request_cancel_all() -> None:
    """请求温和中止全部工作区正在运行的整理/刮削/分流/STRM/去重批次（全局停机用）。"""
    global _cancel_requested
    with _gates_lock:
        gates = list(_gates.values())
    for g in gates:
        g.cancel_requested = True
    _cancel_requested = True


def remove_account_gate(account_id: int) -> None:
    """清理已删除工作区对应的内存门闸对象，防止残留引用泄漏。"""
    aid = int(account_id)
    with _gates_lock:
        g = _gates.pop(aid, None)
    if g is not None:
        g.reset_for_tests()


def clear_cancel(account_id: int | None = None) -> None:
    global _cancel_requested
    g = for_account(account_id)
    g.cancel_requested = False
    if g.is_legacy_default:
        _cancel_requested = False


async def is_cancel_requested_async(account_id: int | None = None) -> bool:
    g = for_account(account_id)
    if g.cancel_requested or (g.is_legacy_default and _cancel_requested):
        return True
    val = await asyncio.to_thread(db.get_setting, "running", False)
    return str(val).lower() != "true"


def is_cancel_requested(account_id: int | None = None, *, check_running: bool = True) -> bool:
    g = for_account(account_id)
    if g.cancel_requested or (g.is_legacy_default and _cancel_requested):
        return True
    if not check_running:
        return False
    return str(db.get_setting("running", False)).lower() != "true"


def set_media_progress(info: dict | None, account_id: int | None = None) -> None:
    for_account(account_id).set_media_progress(info)


def try_begin_exclusive(mode: str, require_running: bool = True, account_id: int | None = None) -> tuple[bool, str]:
    return for_account(account_id).try_begin_exclusive(mode, require_running=require_running)


def release_exclusive(mode: str | None = None, account_id: int | None = None) -> None:
    g = for_account(account_id)
    if mode is None or g.active_mode == mode:
        g.resume_all()


def check_exclusive_watchdog(max_idle_seconds: float = 7200.0, account_id: int | None = None) -> bool:
    g = for_account(account_id)
    if not g.is_exclusive_busy():
        return False
    last_ts = float(g.media_progress.get("updated_at") or g.media_progress.get("started_at") or 0.0)
    if last_ts <= 0:
        return False
    if time.time() - last_ts > max_idle_seconds:
        cur_mode = _MODE_LABELS.get(g.active_mode, g.active_mode)
        logstream.error("system", f"🚨 看门狗检测到「{cur_mode}」超过 {int(max_idle_seconds // 60)} 分钟无进度推进，已强制复位门闸恢复主队列")
        request_cancel(account_id=g.account_id)
        g.resume_all()
        return True
    return False


def _reset_gate_on_drain_abort(account_id: int | None = None) -> None:
    for_account(account_id).reset_on_drain_abort()


def get_exclusive_status(account_id: int | None = None) -> dict:
    g = for_account(account_id)
    st = g._effective_state()
    busy = g.is_exclusive_busy()
    drain_stat = get_drain_status(account_id=g.account_id)
    mp = dict(g.media_progress)
    drain_started_at = mp.pop("drain_started_at", None)
    elapsed_sec = int(max(0, time.time() - drain_started_at)) if (st == "draining" and drain_started_at) else 0
    return {
        "account_id": g.account_id,
        "active_mode": g.active_mode,
        "mode_label": _MODE_LABELS.get(g.active_mode, "空闲"),
        "gate_state": st,
        "busy": busy,
        "exclusive_busy": busy,
        "organize_running": (g.active_mode == "organize" and busy),
        "scrape_running": (g.active_mode == "scrape" and busy),
        "strm_running": (g.active_mode == "strm" and busy),
        "auto_move_running": (g.active_mode == "auto_move" and busy),
        "cancel_requested": g.cancel_requested,
        "cutoff_id": g.cutoff_id,
        "progress": mp,
        "media_progress": mp,
        "drain_status": drain_stat,
        "drain_progress": {
            "remaining_total": int(drain_stat.get("unfinished", 0)),
            "elapsed_sec": elapsed_sec,
            **drain_stat,
        },
    }


def is_draining(account_id: int | None = None) -> bool:
    return for_account(account_id)._effective_state() == "draining"


def drain_cutoff(account_id: int | None = None) -> int:
    g = for_account(account_id)
    return int(g.cutoff_id or 0) if g._effective_state() in ("draining", "organizing") else 0


def _norm_hhmm(raw: str, fallback: str) -> str:
    s = str(raw or "").strip()
    try:
        hh, mm = s.split(":")
        return f"{int(hh):02d}:{int(mm):02d}"
    except (ValueError, AttributeError):
        return fallback


def is_hm_in_schedule_window(hm: str) -> bool:
    if not db.get_setting("schedule_enabled", False):
        return True
    now = _norm_hhmm(hm, "")
    if not now:
        return True
    start = _norm_hhmm(db.get_setting("schedule_start", "22:00") or "22:00", "22:00")
    end = _norm_hhmm(db.get_setting("schedule_end", "08:00") or "08:00", "08:00")
    if not start or not end or start == end:
        return True
    if start <= end:
        return start <= now <= end
    return now >= start or now <= end


def is_in_schedule_window() -> bool:
    from datetime import datetime
    return is_hm_in_schedule_window(datetime.now().strftime("%H:%M"))


def mark_transfer_active(active: bool, account_id: int | None = None):
    global _transfer_active
    g = for_account(account_id)
    g.transfer_active = bool(active)
    if g.is_legacy_default:
        _transfer_active = bool(active)


def is_transfer_active(account_id: int | None = None) -> bool:
    return bool(for_account(account_id).transfer_active)


async def wait_intake_allowed(account_id: int | None = None):
    event = _get_intake_event(account_id)
    if not event.is_set():
        logstream.info("transfer", "📁 正在执行文件整理/排空，新消息与新转存任务暂停接收，等待整理结束...")
        await event.wait()
        logstream.info("transfer", "📁 文件整理已结束，新转存任务接收已恢复。")


async def wait_transfer_worker_allowed(account_id: int | None = None):
    event = _get_worker_event(account_id)
    if not event.is_set():
        logstream.info("transfer", "📁 文件整理正在独占移动中，转存工作器已暂停，等待整理完成...")
        await event.wait()
        logstream.info("transfer", "📁 文件整理流程已结束，转存工作器自动恢复运行。")


async def wait_any_worker_allowed(account_ids: list[int] | None = None):
    """多工作区门闸等待：仅当全部启用账户都在独占执行时挂起，任一账户释放即恢复。"""
    aids = [int(a) for a in (account_ids or [])] or [_pan_mgr.resolve_account_id(None)]
    events = [for_account(aid).get_worker_event() for aid in aids]
    if any(ev.is_set() for ev in events):
        return
    if len(events) == 1:
        await wait_transfer_worker_allowed(account_id=aids[0])
        return
    logstream.info("transfer", "📁 所有启用工作区均在执行整理/刮削独占任务，转存工作器暂挂等待...")
    waiters = [asyncio.create_task(ev.wait()) for ev in events]
    try:
        await asyncio.wait(waiters, return_when=asyncio.FIRST_COMPLETED)
    finally:
        for w in waiters:
            if not w.done():
                w.cancel()
        await asyncio.gather(*waiters, return_exceptions=True)
    logstream.info("transfer", "📁 已有工作区释放独占门闸，转存工作器恢复运行。")


def _get_unfinished_transfers_count(account_id: int | None = None) -> int:
    aid = _pan_mgr.resolve_account_id(account_id)
    row = db.query(
        "SELECT count(*) c FROM transfers WHERE account_id=? AND status IN ('queued', 'running', 'submitted')",
        (aid,),
        one=True,
    )
    return int(row["c"] if row else 0)


def get_drain_status(account_id: int | None = None) -> dict:
    g = for_account(account_id)
    st = g._effective_state()
    cutoff = g.cutoff_id
    if cutoff is not None and st in ("draining", "organizing"):
        row = db.query("""
            SELECT
                SUM(CASE WHEN status='queued' AND (attempts IS NULL OR attempts=0) AND id<=? THEN 1 ELSE 0 END) as queued_count,
                SUM(CASE WHEN status='queued' AND attempts>0 AND id<=? THEN 1 ELSE 0 END) as retry_count,
                SUM(CASE WHEN status='running' AND id<=? THEN 1 ELSE 0 END) as running_count,
                SUM(CASE WHEN status='submitted' AND id<=? THEN 1 ELSE 0 END) as submitted_count
            FROM transfers WHERE account_id=? AND status IN ('queued', 'running', 'submitted')
        """, (cutoff, cutoff, cutoff, cutoff, g.account_id), one=True)
    else:
        row = db.query("""
            SELECT
                SUM(CASE WHEN status='queued' AND (attempts IS NULL OR attempts=0) THEN 1 ELSE 0 END) as queued_count,
                SUM(CASE WHEN status='queued' AND attempts>0 THEN 1 ELSE 0 END) as retry_count,
                SUM(CASE WHEN status='running' THEN 1 ELSE 0 END) as running_count,
                SUM(CASE WHEN status='submitted' THEN 1 ELSE 0 END) as submitted_count
            FROM transfers WHERE account_id=? AND status IN ('queued', 'running', 'submitted')
        """, (g.account_id,), one=True)
    q = int(row["queued_count"] or 0) if row else 0
    ret = int(row["retry_count"] or 0) if row else 0
    run = int(row["running_count"] or 0) if row else 0
    sub = int(row["submitted_count"] or 0) if row else 0
    return {
        "account_id": g.account_id,
        "gate_state": st,
        "active_mode": g.active_mode,
        "cutoff_id": cutoff,
        "unfinished": q + ret + run + sub,
        "queued": q,
        "retrying": ret,
        "running": run,
        "submitted": sub,
    }


async def prepare_and_drain_transfers(
    max_wait_seconds: float = 3600.0,
    mode: str = "auto_move",
    account_id: int | None = None,
):
    g = for_account(account_id)
    intake = g.get_intake_event()
    intake.clear()
    with g.mode_lock:
        if g.active_mode == "none":
            g.active_mode = mode
        g.state = "draining"
        row = db.query("SELECT COALESCE(MAX(id), 0) m FROM transfers WHERE account_id=?", (g.account_id,), one=True)
        g.cutoff_id = int(row["m"] or 0) if row else 0

    mode_name = _MODE_LABELS.get(g.active_mode, "文件整理")
    log_mod = g.active_mode if g.active_mode in ("organize", "scrape", "strm", "dedupe") else "auto_move"
    start_time = time.time()
    last_log_time = 0.0

    def _drain_snapshot():
        stat = get_drain_status(account_id=g.account_id)
        limit = max(1, int(float(db.get_account_setting(g.account_id, "daily_limit", 50))))
        quota_row = db.query(
            "SELECT count FROM daily_quota WHERE account_id=? AND day=date('now','localtime')",
            (g.account_id,),
            one=True,
        )
        used = int(quota_row["count"]) if quota_row else 0
        quota_exhausted = (limit > 0 and used >= limit)
        running_flag = (str(db.get_setting("running", False)).lower() == "true")
        return stat, limit, quota_exhausted, running_flag

    started_with_running = await asyncio.to_thread(
        lambda: str(db.get_setting("running", False)).lower() == "true"
    )
    g.media_progress["drain_started_at"] = start_time

    def _check_abort(running_flag: bool) -> bool:
        if g.cancel_requested:
            return True
        if started_with_running and not running_flag:
            request_cancel(account_id=g.account_id)
            return True
        return False

    while True:
        drain_stat, limit, quota_exhausted, running_flag = await asyncio.to_thread(_drain_snapshot)
        if _check_abort(running_flag):
            logstream.info(log_mod, f"⏹ 收到中断/停止信号，已放弃本次{mode_name}排空等待（主转存队列保持运行）。")
            g.reset_on_drain_abort()
            return False

        unfinished = drain_stat["unfinished"]
        q, ret, run, sub = drain_stat["queued"], drain_stat["retrying"], drain_stat["running"], drain_stat["submitted"]

        if quota_exhausted:
            if run == 0 and sub == 0 and not g.transfer_active:
                logstream.info(log_mod, f"今日转存已达每日限额（{limit} 条），在途转存与云下载已全部落盘，开始{mode_name}。")
                break
        else:
            if unfinished == 0 and not g.transfer_active:
                logstream.info(log_mod, f"📁 现有转存队列（水线 #{g.cutoff_id}）已全部到达终态，开始独占{mode_name}。")
                break
            now_t = time.time()
            sched_closed = bool(db.get_setting("schedule_enabled", False)) and not is_in_schedule_window()
            paused = bool(db.get_setting("paused", False))
            if (sched_closed or paused) and (now_t - start_time >= 30.0):
                if run == 0 and sub == 0 and not g.transfer_active:
                    reason = "转存已暂停" if paused else "当前不在允许转存时段"
                    logstream.info(log_mod, f"转存工作器当前无在途任务（{reason}），排队任务安全留存，开始独占{mode_name}。")
                    break

        now = time.time()
        if now - start_time > max_wait_seconds:
            logstream.warn(log_mod, f"转存队列排空等待超时（>{int(max_wait_seconds)}s），按计划开始{mode_name}。")
            break

        if now - last_log_time >= 10.0:
            parts = []
            if run > 0:
                parts.append(f"{run} 个转存中")
            if sub > 0:
                parts.append(f"{sub} 个云下载中")
            if ret > 0:
                parts.append(f"{ret} 个重试等待中")
            if q > 0:
                parts.append(f"{q} 个排队中")
            detail_desc = "，".join(parts) if parts else f"{unfinished} 个任务"
            logstream.info(log_mod, f"📁 等待现有转存/云下载队列终态：剩余 {detail_desc}，全部完成后将开启{mode_name}...")
            last_log_time = now

        await asyncio.sleep(min(0.5, max(0.05, max_wait_seconds / 4)))
        if g.cancel_requested:
            logstream.info(log_mod, f"⏹ 收到中断信号，已立即退出{mode_name}排空等待（主转存队列保持运行）。")
            g.reset_on_drain_abort()
            return False

    g.media_progress.pop("drain_started_at", None)
    worker = g.get_worker_event()
    worker.clear()
    if g.transfer_active:
        grace_limit = min(120.0, max(5.0, max_wait_seconds))
        grace_start = time.time()
        logstream.warn(log_mod, f"转存队列排空已达收口点，等待最后一笔在途转存线程退出后开始{mode_name}...")
        while g.transfer_active and (time.time() - grace_start < grace_limit):
            await asyncio.sleep(0.5)
    with g.mode_lock:
        g.state = "organizing"
    g.set_media_progress({**g.media_progress, "phase": "running", "exclusive_at": time.time()})
    logstream.info(log_mod, f"⏸️ 转存/云下载工作器已挂起，开始独占执行{mode_name}（严格队列串行，防 115 风控）。")


def resume_all(account_id: int | None = None):
    for_account(account_id).resume_all()


async def pause_transfers_for_auto_move(timeout: float = 120.0, account_id: int | None = None):
    await prepare_and_drain_transfers(max_wait_seconds=timeout, mode="auto_move", account_id=account_id)


def resume_transfers_after_auto_move(account_id: int | None = None):
    resume_all(account_id=account_id)


def reset_for_tests():
    """测试用重置函数：复位所有账户门闸与模块级兼容状态。"""
    global _state, _active_mode, _cutoff_id, _cancel_requested, _transfer_active
    global _intake_event, _worker_event
    with _gates_lock:
        gates = list(_gates.values())
    for g in gates:
        g.reset_for_tests()
    _state = "idle"
    _active_mode = "none"
    _cutoff_id = None
    _cancel_requested = False
    _transfer_active = False
    _media_progress.clear()
    _intake_event = None
    _worker_event = None
