"""刮削任务列表、人工核对暂存、批量操作、提交与 TMDB 手动搜索路由。"""
from __future__ import annotations

import asyncio
import json
import time

from fastapi import APIRouter, HTTPException

from ... import database as db
from ...core import logstream, tmdb_scraper
from ...core.executors import run_ext_thread
from ...worker import media_worker
from .models import BatchApplyTmdbIn, BatchStageIn, CommitIn, RebindTaskIn, SelectTaskIn

router = APIRouter()

_TASK_STATUS_ZH = {
    "done": "已完成", "need_confirm": "待确认", "staged": "待提交执行",
    "replaced": "已淘汰/替换", "failed": "失败", "skipped": "已跳过",
    "ignored": "已忽略", "queued": "排队中", "running": "执行中",
}

# TMDB 手动搜索节流（进程内）：防止高频刷接口触发 TMDB 限流
_last_tmdb_search_at: float = 0.0
_TMDB_SEARCH_MIN_INTERVAL = 0.6


def _resolve_aid() -> int:
    from ...pan115 import manager as _pan_mgr
    return _pan_mgr.resolve_account_id(None)


def _owned_task(task_id: int) -> dict:
    """读取当前工作区名下的任务；跨工作区传入 task_id 时按不存在处理。"""
    row = db.query(
        "SELECT * FROM media_tasks WHERE id=? AND account_id=?",
        (int(task_id), _resolve_aid()),
        one=True,
    )
    if not row:
        raise HTTPException(404, "任务不存在")
    return dict(row)


_TASK_SUMMARY_COLS = (
    "id, account_id, task_kind, rule_id, media_type, source_dir, source_cid, file_id, "
    "orig_name, orig_path, target_path, target_name, status, confidence, "
    "selected_tmdb_id, selected_kind, selected_title, selected_year, selected_poster, "
    "select_source, tg_chat_id, tg_message_id, tg_batch_id, local_meta_dir, error, "
    "attempts, batch_id, created_at, updated_at, finished_at"
)


@router.get("/tasks")
def list_tasks(
    status: str = "all",
    task_kind: str = "all",
    limit: int = 120,
    offset: int = 0,
    page: int = 0,
    page_size: int = 0,
    summary: bool = False,
    include_total: bool = False,
):
    """任务列表。

    默认返回完整任务数组（兼容现有前端）；可选 page/page_size 分页、offset 偏移、
    summary=true 仅查轻量列（SQL 层不读取大 JSON），include_total=true 时返回 {items, total, page, page_size}。
    """
    from ...pan115 import manager as _pan_mgr
    aid = _pan_mgr.resolve_account_id(None)
    where = ["account_id=?"]
    params: list = [aid]
    if task_kind in ("scrape", "organize"):
        where.append("task_kind=?")
        params.append(task_kind)
    if status == "pending_group":
        where.append("status IN ('need_confirm','staged','queued','running')")
    elif status == "commit_group":
        where.append("status IN ('staged','queued','running')")
    elif status != "all" and status:
        where.append("status=?")
        params.append(status)

    where_sql = " AND ".join(where)
    lim = max(1, min(500, int(limit or 120)))
    off = max(0, int(offset or 0))
    pg = int(page or 0)
    ps = lim
    if pg > 0:
        ps = max(1, min(200, int(page_size or lim or 50)))
        lim = ps
        off = (pg - 1) * ps
    cols = _TASK_SUMMARY_COLS if summary else "*"
    order_sql = (
        "ORDER BY CASE status WHEN 'staged' THEN 0 WHEN 'need_confirm' THEN 1 "
        "WHEN 'queued' THEN 2 WHEN 'running' THEN 3 ELSE 4 END, id DESC LIMIT ? OFFSET ?"
    )
    sql = f"SELECT {cols} FROM media_tasks WHERE {where_sql} {order_sql}"
    rows = db.query(sql, (*params, lim, off))
    total = 0
    if include_total:
        trow = db.query(f"SELECT count(*) c FROM media_tasks WHERE {where_sql}", tuple(params), one=True)
        total = int(trow["c"] if trow else 0)
    out = []
    for row in rows:
        d = dict(row)
        if summary:
            out.append(d)
            continue
        try:
            d["parsed"] = json.loads(d.pop("parsed_json", "{}") or "{}")
        except Exception:
            d["parsed"] = {}
        try:
            d["candidates"] = json.loads(d.pop("candidates_json", "[]") or "[]")
        except Exception:
            d["candidates"] = []
        out.append(d)
    if include_total:
        return {"items": out, "total": total, "page": pg if pg > 0 else 1, "page_size": ps}
    return out


@router.post("/tasks/{task_id}/select")
async def select_task_candidate(task_id: int, body: SelectTaskIn):
    aid = _resolve_aid()
    await asyncio.to_thread(_owned_task, task_id)
    if body.cand_idx is not None:
        res = await asyncio.to_thread(media_worker.stage_task_selection, task_id, body.cand_idx, None, "web", account_id=aid)
    elif body.tmdb_id:
        api_key = str(await asyncio.to_thread(db.get_setting, "tmdb_api_key", "") or "").strip()
        if not api_key:
            raise HTTPException(400, "未配置 TMDB API Key")
        kind = "tv" if body.kind == "tv" else "movie"
        det = await run_ext_thread(tmdb_scraper.get_tmdb_detail, kind, int(body.tmdb_id), api_key)
        if not det:
            raise HTTPException(404, f"TMDB 未查询到对应的{'电视剧' if kind == 'tv' else '电影'}（ID：{body.tmdb_id}）")
        title = str(det.get("name") or det.get("title") or "").strip()
        dt = str(det.get("first_air_date") or det.get("release_date") or "").strip()
        manual_cand = {
            "tmdb_id": int(det["id"]),
            "kind": kind,
            "title": title,
            "year": dt[:4] if len(dt) >= 4 else "",
            "poster_path": str(det.get("poster_path") or ""),
        }
        res = await asyncio.to_thread(media_worker.stage_task_selection, task_id, None, manual_cand, "web", account_id=aid)
    else:
        raise HTTPException(400, "请指定候选序号或 TMDB ID")

    if not res["ok"]:
        raise HTTPException(409 if res.get("code") == "locked_status" else 400, res["msg"])
    return res


@router.post("/tasks/{task_id}/unstage")
async def unstage_task(task_id: int):
    aid = _resolve_aid()
    await asyncio.to_thread(_owned_task, task_id)
    res = await asyncio.to_thread(media_worker.unstage_task_selection, task_id, "web", account_id=aid)
    if not res["ok"]:
        raise HTTPException(409, res["msg"])
    return res


@router.post("/tasks/{task_id}/ignore")
async def ignore_task(task_id: int):
    aid = _resolve_aid()
    await asyncio.to_thread(_owned_task, task_id)
    res = await asyncio.to_thread(media_worker.ignore_task, task_id, "web", account_id=aid)
    if not res["ok"]:
        raise HTTPException(409, res["msg"])
    return res


@router.post("/tasks/{task_id}/retry")
async def retry_task(task_id: int):
    """重试失败的刮削任务：已有选定 TMDB 则重新入队执行，否则退回待确认或清除。"""
    if not await asyncio.to_thread(media_worker.is_system_running):
        raise HTTPException(400, "系统处于停止状态，请先点击顶栏「开始运行」")
    if not await asyncio.to_thread(lambda: bool(db.get_setting("media_scrape_enabled", False))):
        raise HTTPException(400, "「媒体刮削」功能总开关已关闭，请先在「策略与设置」中开启")
    row = await asyncio.to_thread(_owned_task, task_id)
    r = dict(row)
    if str(r.get("task_kind") or "scrape") != "scrape":
        raise HTTPException(409, "仅支持对媒体刮削任务执行重试")
    if r.get("status") != "failed":
        st_zh = _TASK_STATUS_ZH.get(str(r.get("status") or ""), "未知状态")
        raise HTTPException(409, f"当前状态为「{st_zh}」，仅失败任务可重试")
    now = time.time()
    if r.get("selected_tmdb_id"):
        from ...pan115 import client as _pan
        cd = await asyncio.to_thread(_pan.risk_cooldown_remaining, int(r.get("account_id") or _resolve_aid()))
        if cd > 0:
            raise HTTPException(409, f"115 风控冷却中（剩余 {cd} 秒），请冷却结束后再重试")
        changed = await asyncio.to_thread(
            db.execute,
            "UPDATE media_tasks SET status='queued', error='', updated_at=? WHERE id=? AND task_kind='scrape' AND status='failed'",
            (now, task_id),
        )
        if not changed:
            raise HTTPException(409, "任务状态已变化，请刷新后重试")
        media_worker.schedule_commit_runner_if_idle(account_id=int(r.get("account_id") or _resolve_aid()))
        return {"ok": True, "msg": f"任务 #{task_id} 已重新加入提交队列"}
    try:
        cands = json.loads(r.get("candidates_json") or "[]")
        if not isinstance(cands, list):
            cands = []
    except (ValueError, TypeError):
        cands = []
    if cands:
        changed = await asyncio.to_thread(
            db.execute,
            "UPDATE media_tasks SET status='need_confirm', error='', updated_at=? WHERE id=? AND account_id=? AND task_kind='scrape' AND status='failed'",
            (now, task_id, int(r.get("account_id") or _resolve_aid())),
        )
        if not changed:
            raise HTTPException(409, "任务状态已变化，请刷新后重试")
        return {"ok": True, "msg": f"任务 #{task_id} 已退回待确认列表"}
    res = await media_worker.retry_recall_failed_task(r)
    if not res.get("ok"):
        raise HTTPException(int(res.get("code") or 400), res.get("msg") or "重试失败")
    return res


@router.post("/tasks/{task_id}/rebind")
async def rebind_task(task_id: int, body: RebindTaskIn):
    """对已完成或已跳过的刮削任务执行手动 TMDB 纠偏改绑（115 改名迁移 + 重建 NFO/海报/STRM + 清理旧元数据）。"""
    await asyncio.to_thread(_owned_task, task_id)
    try:
        res = await media_worker.rebind_scraped_task(task_id, body.tmdb_id, body.kind)
    except Exception as e:
        logstream.warn("scrape", f"纠偏改绑任务 #{task_id} 异常: {e}")
        raise HTTPException(409, str(logstream._redact(str(e)))[:200] or "纠偏改绑执行失败") from e
    if not res.get("ok"):
        code = res.get("code") or ""
        status_code = 404 if code == "not_found" else (409 if code in ("busy", "bad_status") else 400)
        raise HTTPException(status_code, res.get("msg") or "纠偏改绑失败")
    return res


@router.post("/tasks/batch-stage")
async def batch_stage(body: BatchStageIn):
    aid = _resolve_aid()
    min_sc = float(body.min_score or 0)

    def _do_batch():
        rows = [dict(r) for r in db.query(
            "SELECT id, candidates_json FROM media_tasks WHERE account_id=? AND status='need_confirm' AND task_kind='scrape' ORDER BY id ASC",
            (aid,),
        )]
        ignore_ids: list[int] = []
        stage_picks: list[tuple[int, dict]] = []
        for r in rows:
            if body.mode == "ignore_all":
                ignore_ids.append(int(r["id"]))
            else:
                try:
                    cands = json.loads(r.get("candidates_json") or "[]")
                except (ValueError, TypeError):
                    cands = []
                if isinstance(cands, list) and cands and isinstance(cands[0], dict):
                    try:
                        sc = float(cands[0].get("score") or 0)
                    except (TypeError, ValueError):
                        sc = 0.0
                    if sc >= min_sc:
                        stage_picks.append((int(r["id"]), cands[0]))
        cnt = 0
        now = time.time()
        if ignore_ids or stage_picks:
            with db.transaction() as conn:
                if ignore_ids:
                    for i in range(0, len(ignore_ids), 500):
                        chunk = ignore_ids[i:i + 500]
                        ph = ",".join("?" for _ in chunk)
                        cur = conn.execute(
                            f"UPDATE media_tasks SET status='ignored', select_source='web', updated_at=?, finished_at=? "
                            f"WHERE account_id=? AND status='need_confirm' AND task_kind='scrape' AND id IN ({ph})",
                            (now, now, aid, *chunk),
                        )
                        cnt += int(cur.rowcount or 0)
                for tid, chosen in stage_picks:
                    try:
                        tmdb_id = int(chosen.get("tmdb_id") or 0)
                    except (TypeError, ValueError):
                        tmdb_id = 0
                    if not tmdb_id:
                        continue
                    cur = conn.execute(
                        "UPDATE media_tasks SET status='staged', selected_tmdb_id=?, selected_kind=?, selected_title=?, "
                        "selected_year=?, selected_poster=?, select_source='web', updated_at=? "
                        "WHERE id=? AND account_id=? AND status='need_confirm' AND task_kind='scrape'",
                        (
                            tmdb_id, str(chosen.get("kind") or "movie"), str(chosen.get("title") or ""),
                            str(chosen.get("year") or ""), str(chosen.get("poster_path") or ""),
                            now, tid, aid,
                        ),
                    )
                    if cur.rowcount:
                        cnt += 1
        return cnt

    cnt = await asyncio.to_thread(_do_batch)
    if body.mode == "ignore_all":
        msg = f"已批量忽略 {cnt} 条待确认任务，无需提交队列"
    elif cnt:
        msg = f"已暂存 {cnt} 条待确认任务（未动 115，点「提交队列」后统一生效）"
    else:
        msg = "没有符合条件的待确认任务可暂存"
    return {"ok": True, "count": cnt, "msg": msg}


@router.post("/tasks/batch-apply-tmdb")
async def batch_apply_tmdb(body: BatchApplyTmdbIn):
    """按解析剧名一键将同一 TMDB 条目批量套用到所有待确认的同名刮削任务。"""
    from ...core.media_parser import normalize_title

    kw = normalize_title(body.parsed_title or "", fuzzy_t2s=True)
    if not kw or int(body.tmdb_id or 0) <= 0:
        raise HTTPException(400, "请提供剧名与有效的 TMDB ID")
    api_key = str(await asyncio.to_thread(db.get_setting, "tmdb_api_key", "") or "").strip()
    if not api_key:
        raise HTTPException(400, "未配置 TMDB API Key")
    kind = "tv" if body.kind == "tv" else "movie"
    det = await run_ext_thread(tmdb_scraper.get_tmdb_detail, kind, int(body.tmdb_id), api_key)
    if not det:
        raise HTTPException(404, f"TMDB 未查询到对应的{'电视剧' if kind == 'tv' else '电影'}（ID：{body.tmdb_id}）")
    title = str(det.get("name") or det.get("title") or "").strip()
    dt = str(det.get("first_air_date") or det.get("release_date") or "").strip()
    year = dt[:4] if len(dt) >= 4 else ""
    poster = str(det.get("poster_path") or "")
    tmdb_id = int(det["id"])
    aid = _resolve_aid()

    def _do_apply():
        rows = [dict(r) for r in db.query(
            "SELECT id, parsed_json FROM media_tasks WHERE account_id=? AND status='need_confirm' AND task_kind='scrape' ORDER BY id ASC",
            (aid,),
        )]
        match_ids: list[int] = []
        for r in rows:
            try:
                parsed = json.loads(r.get("parsed_json") or "{}")
            except Exception:
                parsed = {}
            if normalize_title(str(parsed.get("title") or ""), fuzzy_t2s=True) == kw:
                match_ids.append(int(r["id"]))
        cnt = 0
        if match_ids:
            now = time.time()
            with db.transaction() as conn:
                for i in range(0, len(match_ids), 500):
                    chunk = match_ids[i:i + 500]
                    ph = ",".join("?" for _ in chunk)
                    cur = conn.execute(
                        f"UPDATE media_tasks SET status='staged', selected_tmdb_id=?, selected_kind=?, "
                        f"selected_title=?, selected_year=?, selected_poster=?, select_source='web', updated_at=? "
                        f"WHERE account_id=? AND status='need_confirm' AND task_kind='scrape' AND id IN ({ph})",
                        (tmdb_id, kind, title, year, poster, now, aid, *chunk),
                    )
                    cnt += int(cur.rowcount or 0)
        return cnt

    cnt = await asyncio.to_thread(_do_apply)
    return {"ok": True, "count": cnt, "title": title, "msg": f"已为同名「{body.parsed_title}」共 {cnt} 条任务批量套用《{title}》"}


@router.post("/tasks/commit")
async def commit_tasks(body: CommitIn | None = None):
    if not await asyncio.to_thread(lambda: bool(db.get_setting("media_scrape_enabled", False))):
        raise HTTPException(400, "「媒体刮削」功能总开关已关闭，请先在「策略与设置」中开启")
    res = await asyncio.to_thread(
        media_worker.commit_staged_tasks,
        body.task_ids if body else None,
        body.tg_batch_id if body else "",
        "web",
        account_id=_resolve_aid(),
    )
    if not res["ok"]:
        code = 409 if res.get("code") in ("mutex_busy", "risk_cooldown", "no_tmdb_key") else 400
        raise HTTPException(code, res["msg"])
    media_worker.schedule_commit_runner_if_idle(account_id=_resolve_aid())
    return res


@router.delete("/tasks/clear")
def clear_finished_tasks(scope: str = "finished"):
    """清理本工作区刮削任务历史记录（仅 task_kind='scrape'，不影响目录整理任务账本）。"""
    aid = _resolve_aid()
    if scope == "failed":
        n = db.execute(
            "DELETE FROM media_tasks WHERE account_id=? AND task_kind='scrape' AND status='failed'",
            (aid,),
        )
    elif scope == "all_history":
        n = db.execute(
            "DELETE FROM media_tasks WHERE account_id=? AND task_kind='scrape' AND status IN ('done','skipped','failed','ignored')",
            (aid,),
        )
    elif scope == "finished":
        n = db.execute(
            "DELETE FROM media_tasks WHERE account_id=? AND task_kind='scrape' AND status IN ('done','skipped','ignored')",
            (aid,),
        )
    else:
        raise HTTPException(400, f"无效的清理范围: {scope}（仅支持 finished / failed / all_history）")
    return {"ok": True, "deleted": n}


@router.get("/tmdb/search")
async def search_tmdb_manual(q: str, kind: str = "multi", year: str = ""):
    global _last_tmdb_search_at
    kw = (q or "").strip()[:100]
    if not kw:
        return []
    now = time.monotonic()
    if now - _last_tmdb_search_at < _TMDB_SEARCH_MIN_INTERVAL:
        raise HTTPException(429, "搜索过于频繁，请稍后再试")
    _last_tmdb_search_at = now
    api_key = str(await asyncio.to_thread(db.get_setting, "tmdb_api_key", "") or "").strip()
    if not api_key:
        raise HTTPException(400, "未配置 TMDB API Key")
    k = kind if kind in ("multi", "tv", "movie") else "multi"
    params = {"api_key": api_key, "query": kw, "language": "zh-CN", "include_adult": "false", "page": 1}
    yr_clean = year.strip()
    if yr_clean and k in ("tv", "movie"):
        import re as _re
        if _re.fullmatch(r"(19|20)\d{2}", yr_clean):
            params["year" if k == "movie" else "first_air_date_year"] = yr_clean
    try:
        resp = await run_ext_thread(tmdb_scraper.tmdb_get, f"/search/{k}", params)
    except Exception as e:
        # 异常文本可能内嵌带 api_key 的完整 URL，不回显给前端；详情只进服务端日志
        logstream.warn("scrape", f"TMDB 搜索网络异常（{kw[:40]}）: {logstream.exc(e)}")
        raise HTTPException(502, "TMDB 网络请求失败，请稍后重试或检查网络/代理") from e
    if resp.status_code != 200:
        raise HTTPException(502, f"TMDB 查询失败: HTTP {resp.status_code}")
    try:
        results = resp.json().get("results") or []
    except Exception as e:
        raise HTTPException(502, "TMDB 返回内容解析失败，请检查网络或代理") from e
    out = []
    for item in results:
        mt = item.get("media_type") or k
        if mt not in ("tv", "movie") or not item.get("id"):
            continue
        dt = str(item.get("first_air_date") or item.get("release_date") or "")
        out.append({
            "tmdb_id": int(item["id"]),
            "kind": mt,
            "title": str(item.get("name") or item.get("title") or "").strip(),
            "original_title": str(item.get("original_name") or item.get("original_title") or "").strip(),
            "year": dt[:4] if len(dt) >= 4 else "",
            "poster_path": str(item.get("poster_path") or ""),
            "overview": str(item.get("overview") or "")[:180],
            "rating": round(float(item.get("vote_average") or 0), 1),
        })
        if len(out) >= 12:
            break
    return out
