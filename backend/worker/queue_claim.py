"""转存队列任务领取、门控轮询与失败退避逻辑（从 queue_worker 拆分，经门面访问共享钩子）。"""
import asyncio
import time


def _qw():
    from . import queue_worker
    return queue_worker


def _fail(job: dict, err: str):
    qw = _qw()
    job_aid = int(job.get("account_id") or 1)
    attempts = job["attempts"] + 1
    if qw._is_space_error(err):
        qw.db.execute(
            "UPDATE transfers SET status='skipped', attempts=?, error=?"
            " WHERE id=? AND status='running'",
            (attempts, f"SPACE_FULL: {err}"[:500], job["id"]),
        )
        qw.db.set_account_setting(job_aid, "space_blocked", True)
        qw.db.set_account_setting(job_aid, "space_blocked_reason", str(err)[:200])
        qw.queue_guard.invalidate_space_probe(blocked=True, reason=str(err)[:200], account_id=job_aid)
        qw.logstream.warn(
            "transfer",
            f"分享 {job['share_code']} 因 115 空间不足跳过（不重试），转存队列已暂停，等待空间恢复",
            account_id=job_aid,
        )
        qw.jobs.notify_failure(
            job.get("kind", "share"),
            (qw.classifier.headline(job.get("title", "")) or job.get("title", "") or job["share_code"]),
            job.get("category", ""),
            job.get("channel", ""),
            "115 空间不足",
            retry_info="已跳过且不重试，队列已暂停，清理空间后恢复",
        )
        qw.jobs.check_space_alert("转存时 115 返回空间不足", account_id=job_aid)
        return
    if attempts >= qw.MAX_ATTEMPTS:
        qw.db.execute(
            "UPDATE transfers SET status='failed', attempts=?, error=? WHERE id=? AND status='running'",
            (attempts, err[:500], job["id"]),
        )
        qw.logstream.error("transfer", f"分享 {job['share_code']} 转存失败（已达最大重试）: {err}", account_id=job_aid)
        kind = job.get("kind", "share")
        qw.jobs.notify_failure(
            kind,
            (qw.classifier.headline(job.get("title", "")) or job.get("title", "") or job["share_code"]),
            job.get("category", ""),
            job.get("channel", ""),
            err[:200],
            retry_info=f"已自动重试 {attempts} 次，请检查链接是否有效",
        )
        qw.jobs.check_space_alert("转存失败后（若提示空间不足请及时清理）", account_id=job_aid)
    else:
        delay = qw._backoff(attempts)
        changed = qw.db.execute(
            "UPDATE transfers SET status='queued', attempts=?, error=?, next_retry_at=?"
            " WHERE id=? AND status='running'",
            (attempts, err[:500], time.time() + delay, job["id"]),
        )
        if changed == 0:
            return  # 已被看门狗重排/人工终止：不再覆盖当前状态
        qw.logstream.warn(
            "transfer",
            f"分享 {job['share_code']} 第 {attempts} 次失败，{delay} 秒后重试：{err}",
            account_id=job_aid,
        )


def _retry_scan():
    """把到期的重试任务重新置为可执行（由 fetch 领取）。"""
    _qw().db.execute(
        "UPDATE transfers SET next_retry_at=NULL WHERE status='queued' AND next_retry_at<=?",
        (time.time(),),
    )


def _eligible_account_clauses() -> tuple[str, list]:
    """构建当前可领取任务的账户过滤条件（跳过风控冷却、满额或独占整理中的账户）。"""
    qw = _qw()
    accs = qw.db.list_accounts(enabled_only=True) if getattr(qw.db, "_conn", None) is not None else []
    if not accs:
        accs = [{"id": 1}]
    clauses: list[str] = []
    params: list = []
    for a in accs:
        aid = int(a["id"])
        if bool(qw.db.get_account_setting(aid, "space_blocked", False)):
            continue
        if qw.pan.risk_cooldown_remaining(account_id=aid) > 0:
            continue
        limit = max(1, int(float(qw.db.get_account_setting(aid, "daily_limit", 50) or 50)))
        if limit > 0 and qw.db.quota_today(aid) >= limit:
            continue
        cutoff = qw.transfer_gate.drain_cutoff(account_id=aid)
        if qw.transfer_gate.is_exclusive_busy(account_id=aid) and not qw.transfer_gate.is_draining(account_id=aid):
            continue
        if cutoff:
            clauses.append("(account_id=? AND id<=?)")
            params.extend([aid, cutoff])
        else:
            clauses.append("account_id=?")
            params.append(aid)
    if not clauses:
        return "1=0", []
    return "(" + " OR ".join(clauses) + ")", params


def _fetch_next():
    """领取下一个转存任务：优先级高的先跑，跨账户自动跳过冷却/满额/独占中的账户。"""
    qw = _qw()
    qw._retry_scan()
    acc_sql, acc_params = _eligible_account_clauses()
    return qw.db.query(
        f"SELECT * FROM transfers WHERE status='queued' AND {acc_sql}"
        " AND (next_retry_at IS NULL OR next_retry_at<=?)"
        " ORDER BY priority DESC, id ASC LIMIT 1",
        (*acc_params, time.time()),
        one=True,
    )


async def _heartbeat(job_id: int):
    """长任务心跳：每 60 秒刷新 running_at 与工作器心跳，防大任务被看门狗误判。"""
    qw = _qw()
    while True:
        await asyncio.sleep(60)
        qw.mark_worker_alive()
        await asyncio.to_thread(
            qw.db.execute,
            "UPDATE transfers SET running_at=? WHERE id=? AND status='running'",
            (time.time(), job_id),
        )


def _in_schedule_window() -> bool:
    """定时计划：开启后仅允许时段内转存与云下载（由 transfer_gate 统一判定）。"""
    return _qw().transfer_gate.is_in_schedule_window()


def _poll_worker_gates():
    """在线程池中集中读取工作器调度所需的设置与额度状态，避免事件循环争抢 SQLite 锁。"""
    qw = _qw()
    running = bool(qw.db.get_setting("running", False))
    paused = bool(qw.db.get_setting("paused", False))
    sched_on = bool(qw.db.get_setting("schedule_enabled", False))
    in_win = qw._in_schedule_window()
    jitter_min = int(float(qw.db.get_setting("schedule_jitter_min", 5) or 0))
    accs = qw.db.list_accounts(enabled_only=True) if getattr(qw.db, "_conn", None) is not None else [{"id": 1}]
    if not accs:
        accs = [{"id": 1}]
    all_quota_full = True
    min_limit = None
    for a in accs:
        aid = int(a["id"])
        lim = max(1, int(float(qw.db.get_account_setting(aid, "daily_limit", 50) or 50)))
        q = qw.db.quota_today(aid) if lim > 0 else 0
        min_limit = lim if min_limit is None else min(min_limit, lim)
        if lim <= 0 or q < lim:
            all_quota_full = False
    limit = min_limit if min_limit is not None else 50
    quota = limit if all_quota_full else 0
    waiting = (
        qw.db.query("SELECT count(*) c FROM transfers WHERE status='queued'", one=True)["c"]
        if all_quota_full else 0
    )
    space_blocked, space_reason = qw.queue_guard.poll_all_space_gates(accs)
    return (running, paused, sched_on, in_win, jitter_min, limit, quota, waiting, space_blocked, space_reason)


def _claim_next_job():
    """扫描重试并发原子抢占下一个可执行任务；已禁用类型则直接跳过并返回哨兵值。"""
    qw = _qw()
    qw._retry_scan()
    job = qw._fetch_next()
    if not job:
        return None
    job = dict(job)
    if qw.skip_if_disabled(job):
        return "skipped"
    changed = qw.db.execute(
        "UPDATE transfers SET status='running', running_at=?, error='', next_retry_at=NULL"
        " WHERE id=? AND status='queued'",
        (time.time(), job["id"]),
    )
    if changed == 0:
        return "race"
    job["status"] = "running"
    return job
