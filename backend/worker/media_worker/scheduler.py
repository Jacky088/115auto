"""目录整理与媒体刮削定时调度循环（间隔模式与每日固定时段，避让独占写门禁）。"""
from __future__ import annotations

import asyncio
import datetime
import json
import random
import re
import threading
import time

from ... import database as db
from ...core import logstream, transfer_gate
from .common import is_system_running

def _mw():
    """延迟获取 media_worker 包门面，避免循环导入并保证测试 patch 透明生效。"""
    from .. import media_worker
    return media_worker


def compute_media_organize_next_runs() -> list[str]:
    """计算未来 48 小时（2 天）内预计的目录整理触发时间点列表。"""
    sched_type = str(db.get_setting("media_organize_schedule_type", "interval") or "interval")
    now = time.time()
    next_times = []

    if sched_type == "fixed_times":
        fixed_times_raw = db.get_setting("media_organize_fixed_times", '["06:00", "12:00", "18:00"]')
        try:
            if isinstance(fixed_times_raw, str):
                fixed_times = json.loads(fixed_times_raw)
            elif isinstance(fixed_times_raw, list):
                fixed_times = fixed_times_raw
            else:
                fixed_times = []
        except Exception:
            fixed_times = []

        valid_times = []
        for item in fixed_times:
            m = re.match(r"^([01]?\d|2[0-3]):([0-5]\d)$", str(item).strip())
            if m:
                valid_times.append(f"{int(m.group(1)):02d}:{int(m.group(2)):02d}")
        valid_times = sorted(set(valid_times))
        if not valid_times:
            return []

        today = datetime.date.today()
        for day_offset in range(4):
            d = today + datetime.timedelta(days=day_offset)
            d_str = d.strftime("%Y-%m-%d")
            for t_str in valid_times:
                dt_str = f"{d_str} {t_str}"
                try:
                    t_struct = time.strptime(dt_str, "%Y-%m-%d %H:%M")
                    ts = time.mktime(t_struct)
                    if now < ts <= now + 48 * 3600:
                        next_times.append(ts)
                except Exception:
                    pass
    else:
        interval_hours = max(float(db.get_setting("media_organize_schedule_hours", 12) or 12), 1.0)
        interval_sec = interval_hours * 3600
        last_run = float(db.get_setting("media_organize_last_run", 0) or 0)

        if last_run <= 0:
            base_t = now
        else:
            base_t = last_run
            while base_t + interval_sec <= now:
                base_t += interval_sec

        cur_t = base_t + interval_sec if base_t <= now else base_t
        while cur_t <= now + 48 * 3600:
            next_times.append(cur_t)
            cur_t += interval_sec

    next_times.sort()

    results = []
    today_str = time.strftime("%Y-%m-%d")
    tomorrow_str = (datetime.date.today() + datetime.timedelta(days=1)).strftime("%Y-%m-%d")
    day_after_str = (datetime.date.today() + datetime.timedelta(days=2)).strftime("%Y-%m-%d")

    for ts in next_times:
        d_part = time.strftime("%Y-%m-%d", time.localtime(ts))
        hm_part = time.strftime("%H:%M", time.localtime(ts))
        if d_part == today_str:
            prefix = "今天"
        elif d_part == tomorrow_str:
            prefix = "明天"
        elif d_part == day_after_str:
            prefix = "后天"
        else:
            prefix = time.strftime("%m月%d日", time.localtime(ts))
        suffix = "" if transfer_gate.is_hm_in_schedule_window(hm_part) else "（时段外顺延）"
        results.append(f"{prefix} {hm_part}{suffix}")
    return results


_last_media_fixed_trigger_minute = ""
_pending_scheduled_organize = False
_scheduled_ready_at = 0.0

# 事件驱动自动增量刮削的内存态防抖队列（仅进程内保存，不落库）：
# 进程重启后未触发的防抖事件会丢失，由定时整理/手动刮削/下次转存入库兜底补齐；
# 重启恢复时不应把这里当作可靠任务队列使用。
_AUTO_SCRAPE_LOCK = threading.Lock()
_auto_scrape_first_at: float = 0.0
_auto_scrape_deadline: float = 0.0
_auto_scrape_retry_counts: dict[int, int] = {}
_auto_scrape_paths_by_account: dict[int, set[str]] = {}
_auto_scrape_accounts: set[int] = set()


def notify_new_media_for_scrape(target_path: str | list[str] | set[str] = "", old_replaced_file_id: str = "",
                                account_id: int | None = None):
    """转存、洗版、云下载或目录整理产生新影片后唤醒防抖自动刮削，并顺手清理被洗版淘汰的旧元数据。

    target_path 可为单个路径或路径集合（如整理落盘后的多个目标目录），用于把增量刮削限定到命中规则的目录。
    """
    from ...pan115 import manager as _pan_mgr
    aid = _pan_mgr.resolve_account_id(account_id)
    if old_replaced_file_id:
        try:
            from . import meta_gc
            meta_gc.cleanup_replaced_media_task(str(old_replaced_file_id))
        except Exception:
            pass
    if not bool(db.get_setting("media_scrape_auto_on_new", False)):
        return
    global _auto_scrape_first_at, _auto_scrape_deadline
    now = time.monotonic()
    raw_paths = target_path if isinstance(target_path, (list, set, tuple)) else [target_path]
    tps = [str(x or "").strip().rstrip("/") for x in raw_paths]
    tps = [x for x in tps if x]
    with _AUTO_SCRAPE_LOCK:
        if _auto_scrape_first_at <= 0.0:
            _auto_scrape_first_at = now
        _auto_scrape_deadline = min(_auto_scrape_first_at + 300.0, now + 45.0)
        _auto_scrape_accounts.add(aid)
        if tps:
            _auto_scrape_paths_by_account.setdefault(aid, set()).update(tps)


def _match_scrape_rule_ids(paths: set[str], account_id: int | None = None) -> list[int] | None:
    """将变更的 115 路径匹配到启用的刮削规则 ID 列表（无路径时返回 None 表示扫描全部启用规则）。"""
    from ...pan115 import manager as _pan_mgr
    aid = _pan_mgr.resolve_account_id(account_id)
    rows = db.query("SELECT id, source_dir, target_dir FROM media_rules WHERE account_id=? AND enabled=1 AND scrape_enabled=1", (aid,))
    if not rows:
        return []
    if not paths:
        return None
    matched: list[int] = []
    for r in rows:
        candidates = [
            str(r["source_dir"] or "").strip().rstrip("/"),
            str(r["target_dir"] or "").strip().rstrip("/"),
        ]
        hit = False
        for rdir in candidates:
            if not rdir:
                continue
            for p in paths:
                if p == rdir or p.startswith(rdir + "/") or rdir.startswith(p + "/"):
                    hit = True
                    break
            if hit:
                break
        if hit:
            matched.append(int(r["id"]))
    return matched

async def media_organize_loop():
    """后台定时自动整理与刮削调度循环：
    1. 支持分别开启「定时整理」与「定时刮削」；
    2. 到达触发时间时，记录排队意图（pending）；
    3. 严格按顺序排队：整理优先执行，刮削在整理完全结束且四方门禁空闲后才执行；
    4. 若遇到转存队列或其它独占任务在运行，持续等待其到达终点，绝不并发、绝不丢弃计划。
    """
    global _last_media_fixed_trigger_minute, _pending_scheduled_organize, _scheduled_ready_at
    global _auto_scrape_first_at, _auto_scrape_deadline
    logstream.info("organize", "定时整理与刮削调度协程已启动")
    while True:
        try:
            await asyncio.sleep(15)
            # 看门狗按启用账户逐一巡检，避免多工作区时只复位默认账号而其他账号长期卡死
            wd_accs = await asyncio.to_thread(db.list_accounts, True)
            wd_aids = [int(a["id"]) for a in wd_accs] if wd_accs else [1]
            for wd_aid in (wd_aids or [1]):
                transfer_gate.check_exclusive_watchdog(account_id=wd_aid)
            if not is_system_running():
                continue

            org_enabled = bool(db.get_setting("media_organize_enabled", False)) and bool(
                db.get_setting("media_organize_schedule_enabled", False)
            )
            auto_on_new = bool(db.get_setting("media_scrape_enabled", False)) and bool(
                db.get_setting("media_scrape_auto_on_new", False)
            )
            if not org_enabled:
                _pending_scheduled_organize = False
                _scheduled_ready_at = 0.0

            if org_enabled:
                sched_type = str(db.get_setting("media_organize_schedule_type", "interval") or "interval")
                now = time.time()
                newly_triggered = False

                if sched_type == "fixed_times":
                    fixed_times_raw = db.get_setting("media_organize_fixed_times", '["06:00", "12:00", "18:00"]')
                    try:
                        if isinstance(fixed_times_raw, str):
                            fixed_times = json.loads(fixed_times_raw)
                        elif isinstance(fixed_times_raw, list):
                            fixed_times = fixed_times_raw
                        else:
                            fixed_times = []
                    except Exception:
                        fixed_times = []

                    cur_hm = time.strftime("%H:%M")
                    cur_min_key = time.strftime("%Y-%m-%d %H:%M")
                    if cur_hm in fixed_times and cur_min_key != _last_media_fixed_trigger_minute:
                        _last_media_fixed_trigger_minute = cur_min_key
                        _pending_scheduled_organize = True
                        newly_triggered = True
                else:
                    hours = max(1, min(168, int(db.get_setting("media_organize_schedule_hours", 12) or 12)))
                    last_org = float(db.get_setting("media_organize_last_run", 0) or 0)
                    if not _pending_scheduled_organize and (now - last_org >= hours * 3600):
                        _pending_scheduled_organize = True
                        newly_triggered = True

                if newly_triggered:
                    jitter_min = max(0, min(30, int(db.get_setting("schedule_jitter_min", 0) or 0))) if db.get_setting("schedule_enabled", False) else 0
                    _scheduled_ready_at = now + (random.uniform(0, jitter_min * 60) if jitter_min > 0 else 0.0)

            # 仅在派发前检查允许时段与风控冷却：时段外或全部账户冷却期内保留排队意图
            if not transfer_gate.is_in_schedule_window():
                continue
            accs = await asyncio.to_thread(db.list_accounts, True)
            aids = [int(a["id"]) for a in accs] if accs else [1]
            if aids and all(_mw().client.risk_cooldown_remaining(account_id=aid) > 0 for aid in aids):
                continue

            # 严格排队与互斥执行：
            # 1. 执行「定时整理」
            if _pending_scheduled_organize and time.time() >= _scheduled_ready_at:
                if aids and all(transfer_gate.is_exclusive_busy(account_id=aid) for aid in aids):
                    # 所有启用账户门禁正忙，保持排队等待
                    continue
                _pending_scheduled_organize = False
                logstream.info("organize", "⏰ 定时整理排队到达开启条件，开始执行...")
                org_res = await _mw().execute_organize_queue(trigger="schedule")
                if not (isinstance(org_res, dict) and org_res.get("ok")):
                    # 异常或风控熔断未推进 media_organize_last_run 时，若为间隔模式则推进冷却窗口，避免 15 秒死循环重放
                    if str(db.get_setting("media_organize_schedule_type", "interval") or "interval") == "interval":
                        await asyncio.to_thread(db.set_setting, "media_organize_last_run", time.time())
                continue

            # 2. 事件驱动防抖增量刮削（按账户独立检查独占门禁、冷却与转存队列，互不阻塞）
            if auto_on_new and _auto_scrape_deadline > 0 and time.monotonic() >= _auto_scrape_deadline:
                with _AUTO_SCRAPE_LOCK:
                    pending_by_account = {
                        aid: set(paths) for aid, paths in _auto_scrape_paths_by_account.items()
                    }
                    pending_aids = sorted(_auto_scrape_accounts) if _auto_scrape_accounts else [1]
                    _auto_scrape_paths_by_account.clear()
                    _auto_scrape_accounts.clear()
                    _auto_scrape_first_at = 0.0
                    _auto_scrape_deadline = 0.0
                matched_any = False
                deferred = False
                for target_aid in pending_aids:
                    account_paths = pending_by_account.get(target_aid, set())
                    queued_row = await asyncio.to_thread(
                        db.query,
                        "SELECT count(*) c FROM transfers WHERE account_id=? AND status IN ('queued','running')",
                        (target_aid,),
                        one=True,
                    )
                    if (
                        transfer_gate.is_exclusive_busy(account_id=target_aid)
                        or _mw().client.risk_cooldown_remaining(account_id=target_aid) > 0
                        or (queued_row and int(queued_row["c"] or 0) > 0)
                    ):
                        with _AUTO_SCRAPE_LOCK:
                            if account_paths:
                                _auto_scrape_paths_by_account.setdefault(target_aid, set()).update(account_paths)
                            _auto_scrape_accounts.add(target_aid)
                        deferred = True
                        continue
                    rule_ids = await asyncio.to_thread(_match_scrape_rule_ids, account_paths, target_aid)
                    if rule_ids is not None and len(rule_ids) == 0:
                        # 该账户没有启用的刮削规则：仅跳过它，不影响其他账户
                        continue
                    matched_any = True
                    logstream.info("scrape", f"✨ 检测到新影片/洗版入库且转存队列空闲（账户 #{target_aid}），自动启动增量媒体刮削...")
                    res = await _mw().execute_scrape_queue(
                        mode="scan_and_run", rule_ids=rule_ids,
                        scan_paths=account_paths or None, account_id=target_aid,
                    )
                    if isinstance(res, dict) and res.get("ok"):
                        with _AUTO_SCRAPE_LOCK:
                            _auto_scrape_retry_counts.pop(target_aid, None)
                        continue
                    with _AUTO_SCRAPE_LOCK:
                        retry_cnt = _auto_scrape_retry_counts.get(target_aid, 0) + 1
                    if retry_cnt >= 3:
                        with _AUTO_SCRAPE_LOCK:
                            _auto_scrape_retry_counts.pop(target_aid, None)
                        logstream.warn(
                            "scrape",
                            f"⚠️ 账户 #{target_aid} 自动增量刮削连续重试失败已达上限，暂停自动重放（可稍后手动触发）",
                        )
                        continue
                    with _AUTO_SCRAPE_LOCK:
                        _auto_scrape_retry_counts[target_aid] = retry_cnt
                    risk_hit = bool(isinstance(res, dict) and res.get("risk_aborted"))
                    cd = _mw().client.risk_cooldown_remaining(account_id=target_aid)
                    backoff = max(180.0, float(cd) + 30.0) if (risk_hit or cd > 0) else (120.0 * retry_cnt)
                    with _AUTO_SCRAPE_LOCK:
                        if account_paths:
                            _auto_scrape_paths_by_account.setdefault(target_aid, set()).update(account_paths)
                        _auto_scrape_accounts.add(target_aid)
                        if not _auto_scrape_first_at:
                            _auto_scrape_first_at = time.monotonic()
                        _auto_scrape_deadline = max(_auto_scrape_deadline, time.monotonic() + backoff)
                if deferred:
                    with _AUTO_SCRAPE_LOCK:
                        if not _auto_scrape_first_at:
                            _auto_scrape_first_at = time.monotonic()
                        if _auto_scrape_deadline <= 0:
                            _auto_scrape_deadline = time.monotonic() + 15.0
                if not matched_any:
                    logstream.info("scrape", "ℹ️ 新入库路径未命中任何启用的刮削目录规则，跳过本次自动刮削")
        except asyncio.CancelledError:
            break
        except Exception as e:
            logstream.warn("organize", f"定时整理与刮削调度检查异常: {e}")
            await asyncio.sleep(20)
