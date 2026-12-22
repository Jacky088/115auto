"""网页端待确认暂存、撤回、忽略与提交队列原子状态机。"""
from __future__ import annotations

import asyncio
import json
import time

from ... import database as db
from ...core import transfer_gate
from .common import STATUS_ZH, is_system_running


def _mw():
    """延迟获取 media_worker 门面引用，避免子模块间循环导入并确保单测 patch 透传。"""
    from .. import media_worker
    return media_worker


def stage_task_selection(
    task_id: int,
    cand_idx: int | None = None,
    manual_cand: dict | None = None,
    source: str = "web",
    account_id: int | None = None,
) -> dict:
    """网页端原子『暂存候选』操作（只记录选定候选为 `staged`，绝不提交或动 115）。

    传入 account_id 时校验任务归属，跨工作区按「任务不存在」处理（TG 回调等无上下文入口使用）。
    """
    now = time.time()

    with db.transaction() as conn:
        if account_id is not None:
            row = conn.execute(
                "SELECT * FROM media_tasks WHERE id=? AND account_id=?",
                (int(task_id), int(account_id)),
            ).fetchone()
        else:
            row = conn.execute("SELECT * FROM media_tasks WHERE id=?", (int(task_id),)).fetchone()
        if not row:
            return {"ok": False, "code": "not_found", "msg": "该任务已不存在"}
        r = dict(row)
        status = str(r.get("status") or "")

        if status not in ("need_confirm", "staged"):
            return {
                "ok": False,
                "code": "locked_status",
                "msg": f"该条已处于「{STATUS_ZH.get(status, status)}」状态，不可再更改",
                "task": r,
            }

        if manual_cand:
            chosen = manual_cand
        else:
            cands = json.loads(r.get("candidates_json") or "[]")
            if cand_idx is None or cand_idx < 0 or cand_idx >= len(cands):
                return {"ok": False, "code": "bad_index", "msg": "候选项序号无效", "task": r}
            chosen = cands[cand_idx]

        try:
            new_tmdb_id = int(chosen.get("tmdb_id") or 0)
        except (TypeError, ValueError):
            new_tmdb_id = 0
        if not new_tmdb_id:
            return {"ok": False, "code": "bad_candidate", "msg": "候选项缺少有效的 TMDB ID", "task": r}
        conn.execute(
            "UPDATE media_tasks SET status='staged', selected_tmdb_id=?, selected_kind=?, selected_title=?, "
            "selected_year=?, selected_poster=?, select_source=?, updated_at=? WHERE id=?",
            (
                new_tmdb_id,
                str(chosen.get("kind") or "movie"),
                str(chosen.get("title") or ""),
                str(chosen.get("year") or ""),
                str(chosen.get("poster_path") or ""),
                source,
                now,
                int(task_id),
            ),
        )
        updated = dict(conn.execute("SELECT * FROM media_tasks WHERE id=?", (int(task_id),)).fetchone())

    return {"ok": True, "code": "staged", "msg": f"已暂存：{updated['selected_title']}（等待提交队列）", "task": updated}


def unstage_task_selection(task_id: int, source: str = "web", account_id: int | None = None) -> dict:
    """撤销暂存：从 `staged` 安全回退到 `need_confirm`。"""
    now = time.time()
    with db.transaction() as conn:
        if account_id is not None:
            row = conn.execute(
                "SELECT * FROM media_tasks WHERE id=? AND account_id=?",
                (int(task_id), int(account_id)),
            ).fetchone()
        else:
            row = conn.execute("SELECT * FROM media_tasks WHERE id=?", (int(task_id),)).fetchone()
        if not row:
            return {"ok": False, "code": "not_found", "msg": "该任务已不存在"}
        r = dict(row)
        if r["status"] != "staged":
            return {"ok": False, "code": "locked_status", "msg": f"当前状态为「{STATUS_ZH.get(r['status'], r['status'])}」，无法撤销暂存", "task": r}
        conn.execute(
            "UPDATE media_tasks SET status='need_confirm', selected_tmdb_id=NULL, selected_kind='', "
            "selected_title='', selected_year='', selected_poster='', select_source='', updated_at=? WHERE id=?",
            (now, int(task_id)),
        )
        updated = dict(conn.execute("SELECT * FROM media_tasks WHERE id=?", (int(task_id),)).fetchone())

    return {"ok": True, "code": "need_confirm", "msg": "已撤销暂存，恢复待确认", "task": updated}


def ignore_task(task_id: int, source: str = "web", account_id: int | None = None) -> dict:
    """将待确认或已暂存条目置为 `ignored`。"""
    now = time.time()
    with db.transaction() as conn:
        if account_id is not None:
            row = conn.execute(
                "SELECT * FROM media_tasks WHERE id=? AND account_id=?",
                (int(task_id), int(account_id)),
            ).fetchone()
        else:
            row = conn.execute("SELECT * FROM media_tasks WHERE id=?", (int(task_id),)).fetchone()
        if not row:
            return {"ok": False, "code": "not_found", "msg": "该任务已不存在"}
        r = dict(row)
        if r["status"] not in ("need_confirm", "staged"):
            return {"ok": False, "code": "locked_status", "msg": f"该条已处于「{STATUS_ZH.get(r['status'], r['status'])}」状态", "task": r}
        conn.execute(
            "UPDATE media_tasks SET status='ignored', select_source=?, updated_at=?, finished_at=? WHERE id=?",
            (source, now, now, int(task_id)),
        )
        updated = dict(conn.execute("SELECT * FROM media_tasks WHERE id=?", (int(task_id),)).fetchone())

    return {"ok": True, "code": "ignored", "msg": "已忽略此条目", "task": updated}


def _commit_precheck_sync(aid: int) -> dict | None:
    """同步预检系统运行态与 115 风控冷却（供提交队列前统一拦截，避免任务卡死 queued）。"""
    from ...pan115 import client as _pan
    if not is_system_running():
        return {"ok": False, "code": "system_stopped", "msg": "系统处于停止状态，请先在顶栏点击「开始运行」后再提交执行！已为您保留已选条目。"}
    cd = _pan.risk_cooldown_remaining(account_id=aid)
    if cd > 0:
        return {"ok": False, "code": "risk_cooldown", "msg": f"115 风控冷却中（剩余 {cd} 秒），请冷却结束后再提交队列！已为您保留已选条目。"}
    return None


def commit_staged_tasks(
    task_ids: list[int] | None = None,
    tg_batch_id: str = "",
    source: str = "web",
    account_id: int | None = None,
) -> dict:
    """统一『🚀 提交队列』按钮逻辑：受顶部 running 开关、风控冷却、TMDB 配置与四方互斥保护，将 `staged -> queued` 并唤醒串行刮削执行。"""
    from ...pan115 import manager as _pan_mgr
    aid = _pan_mgr.resolve_account_id(account_id)
    pre_err = _commit_precheck_sync(aid)
    if pre_err is not None:
        return pre_err

    active_mode = transfer_gate.get_active_mode(account_id=aid)
    if active_mode in ("organize", "auto_move", "strm", "dedupe") or (
        transfer_gate.is_exclusive_busy(account_id=aid) and active_mode != "scrape"
    ):
        mode_zh = {
            "organize": "目录整理",
            "auto_move": "自动归档分流",
            "strm": "STRM 生成",
            "dedupe": "重复清理",
        }.get(active_mode, active_mode or "独占任务")
        return {"ok": False, "code": "mutex_busy", "msg": f"当前正在执行【{mode_zh}】，互斥保护下无法同时启动媒体刮削，请待结束后再提交"}

    now = time.time()
    committed_rows: list[dict] = []

    with db.transaction() as conn:
        sql = "SELECT * FROM media_tasks WHERE account_id=? AND status='staged' AND task_kind='scrape'"
        params: list = [aid]
        if task_ids:
            placeholders = ",".join("?" for _ in task_ids)
            sql += f" AND id IN ({placeholders})"
            params.extend(int(x) for x in task_ids)
        elif tg_batch_id:
            sql += " AND tg_batch_id=?"
            params.append(str(tg_batch_id))
        sql += " ORDER BY id ASC"
        rows = [dict(r) for r in conn.execute(sql, tuple(params)).fetchall()]
        if not rows:
            return {"ok": False, "code": "empty", "msg": "暂无「已选待提交」条目，请先点选至少一部影视候选"}

        ids_to_commit = [int(r["id"]) for r in rows]
        ph = ",".join("?" for _ in ids_to_commit)
        conn.execute(
            f"UPDATE media_tasks SET status='queued', updated_at=? WHERE id IN ({ph}) AND status='staged'",
            tuple([now] + ids_to_commit),
        )
        committed_rows = [dict(r) for r in conn.execute(f"SELECT * FROM media_tasks WHERE id IN ({ph})", tuple(ids_to_commit)).fetchall()]

    return {
        "ok": True,
        "code": "committed",
        "committed_count": len(committed_rows),
        "committed_ids": [int(r["id"]) for r in committed_rows],
        "msg": f"已提交 {len(committed_rows)} 条进入顺序执行队列（受防风控队列串行调度）",
    }


def schedule_commit_runner_if_idle(account_id: int | None = None) -> bool:
    """提交队列后，若当前刮削循环未运行且门禁空闲，则在当前事件循环中拉起 `commit_only` 消费循环。"""
    from ...pan115 import manager as _pan_mgr
    aid = _pan_mgr.resolve_account_id(account_id)
    ref_key = f"scrape:{aid}"
    t = _mw()._ACTIVE_TASK_REF.get(ref_key)
    if t and not t.done():
        _mw().request_commit_wakeup(aid)
        return False
    if transfer_gate.is_exclusive_busy(account_id=aid):
        if transfer_gate.get_active_mode(account_id=aid) == "scrape":
            _mw().request_commit_wakeup(aid)
        return False
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return False
    _mw().consume_commit_wakeup(aid)
    from .scrape import execute_scrape_queue
    task = loop.create_task(execute_scrape_queue(mode="commit_only", account_id=aid))
    _mw()._ACTIVE_TASK_REF[ref_key] = task
    if aid == _pan_mgr.default_account_id():
        _mw()._ACTIVE_TASK_REF["scrape"] = task
    return True


async def retry_recall_failed_task(task_row: dict) -> dict:
    """无候选的失败项点重试时，直接重跑 TMDB 召回（含订阅 tmdb_id 联动）并推进队列或退回待确认。"""
    from ...core.executors import run_ext_thread
    from ...core.media_parser import ParsedMedia, parse_media_filename
    from ...core.tmdb_scraper import compact_candidates, decide_match
    from .common import apply_subscription_tmdb, get_media_settings

    from ...pan115 import client as _pan, manager as _pan_mgr

    aid = int(task_row.get("account_id") or 1)
    if not await asyncio.to_thread(is_system_running):
        return {"ok": False, "code": 400, "msg": "系统处于停止状态，请先点击顶栏「开始运行」"}
    if not await asyncio.to_thread(lambda: bool(db.get_setting("media_scrape_enabled", False))):
        return {"ok": False, "code": 400, "msg": "「媒体刮削」功能总开关已关闭，请先在「策略与设置」中开启"}
    cd = await asyncio.to_thread(_pan.risk_cooldown_remaining, aid)
    if cd > 0:
        return {"ok": False, "code": 409, "msg": f"115 风控冷却中（剩余 {cd} 秒），请稍后再重试"}

    tid = int(task_row["id"])
    settings = await asyncio.to_thread(get_media_settings, aid)
    api_key = str(settings.get("tmdb_api_key") or "").strip()
    if not api_key:
        return {"ok": False, "code": 400, "msg": "未配置 TMDB API Key，请先在「订阅追剧」填写个人 API Key"}

    raw_p = {}
    try:
        raw_p = json.loads(task_row.get("parsed_json") or "{}")
    except Exception:
        raw_p = {}
    pm = parse_media_filename(str(task_row.get("orig_name") or ""), is_dir=bool(raw_p.get("is_bdmv")))
    for k in ("title", "alt_title", "year", "media_type", "season", "episode", "episode_end", "part", "tmdb_id"):
        if k in raw_p and raw_p[k] not in (None, ""):
            setattr(pm, k, raw_p[k])
    if raw_p.get("is_special"):
        pm.is_special = True
    if raw_p.get("is_bdmv"):
        pm.is_bdmv = True
    if not isinstance(pm, ParsedMedia):
        pm = parse_media_filename(str(task_row.get("orig_name") or ""))

    type_hint = str(task_row.get("media_type") or "auto")
    with _pan_mgr.account_scope(aid):
        await asyncio.to_thread(apply_subscription_tmdb, pm, type_hint, account_id=aid)
    scored = await run_ext_thread(_mw().recall_and_score, pm, api_key, type_hint, None)
    conf_th = float(settings.get("media_scrape_confidence_threshold", 85) or 85)
    margin_th = float(settings.get("media_scrape_margin_threshold", 12) or 12)
    decision, scored = decide_match(scored, conf_th, margin_th)
    compact = compact_candidates(scored)
    top1 = compact[0] if compact else None
    now = time.time()
    cjson = json.dumps(compact, ensure_ascii=False)
    conf = float(top1.get("score") or 0) if top1 else 0.0

    if decision == "auto" and top1:
        changed = await asyncio.to_thread(
            db.execute,
            "UPDATE media_tasks SET status='queued', selected_tmdb_id=?, selected_kind=?, "
            "selected_title=?, selected_year=?, confidence=?, candidates_json=?, error='', updated_at=? "
            "WHERE id=? AND account_id=? AND task_kind='scrape' AND status='failed'",
            (int(top1["tmdb_id"]), top1["kind"], top1["title"], str(top1.get("year") or ""), conf, cjson, now, tid, aid),
        )
        if not changed:
            return {"ok": False, "code": 409, "msg": "任务状态已变化，请刷新后重试"}
        schedule_commit_runner_if_idle(account_id=aid)
        return {"ok": True, "msg": f"任务 #{tid} 已重新匹配「{top1['title']}」并加入提交队列"}

    changed = await asyncio.to_thread(
        db.execute,
        "UPDATE media_tasks SET status='need_confirm', confidence=?, candidates_json=?, error='', updated_at=? "
        "WHERE id=? AND account_id=? AND task_kind='scrape' AND status='failed'",
        (conf, cjson, now, tid, aid),
    )
    if not changed:
        return {"ok": False, "code": 409, "msg": "任务状态已变化，请刷新后重试"}
    return {"ok": True, "msg": f"任务 #{tid} 已重新匹配 TMDB，请前往「待确认」选片"}
