"""已完成/已跳过刮削任务的 TMDB 纠偏改绑执行器（115 盘内迁移 + 旧元数据清理 + 重建 NFO/海报/STRM）。"""
from __future__ import annotations

import asyncio
import json
import os
import re
import time

from ... import database as db
from ...core import logstream, transfer_gate
from ...core.tmdb_scraper import get_tmdb_detail
from .common import _get_lock, get_media_settings, is_system_running


def _mw():
    from .. import media_worker
    return media_worker


def _locate_live_files_sync(task_row: dict) -> dict[str, tuple[str, str, str]]:
    """在 115 当前目标目录下反查已落盘文件（返回 file_id -> (parent_cid, name, path)）。"""
    client = _mw().client
    tpath = str(task_row.get("target_path") or "").strip().rstrip("/")
    if not tpath:
        return {}
    found: dict[str, tuple[str, str, str]] = {}
    root_cid = client.resolve_dir_cid(tpath)
    if not root_cid:
        return {}
    entries = client.list_entries(root_cid, 500) or []
    for e in entries:
        if e.get("is_dir"):
            sub_name = str(e.get("name") or "")
            if re.match(r"^Season\s+\d+$", sub_name, re.I):
                sub_cid = str(e.get("id") or "")
                sub_path = f"{tpath}/{sub_name}"
                time.sleep(0.25 * client.pace_factor())
                for se in (client.list_entries(sub_cid, 500) or []):
                    if not se.get("is_dir") and se.get("id"):
                        sname = str(se.get("name") or "")
                        found[str(se["id"])] = (sub_cid, sname, f"{sub_path}/{sname}")
        elif e.get("id"):
            ename = str(e.get("name") or "")
            found[str(e["id"])] = (str(root_cid), ename, f"{tpath}/{ename}")
    return found


async def rebind_scraped_task(task_id: int, tmdb_id: int, kind: str = "movie") -> dict:
    """对已完成或已跳过的刮削任务执行手动 TMDB 纠偏改绑。"""
    from ...pan115 import manager as _pan_mgr

    if not is_system_running():
        return {"ok": False, "code": "stopped", "msg": "系统处于停止状态，请先点击顶栏「开始运行」"}
    if not await asyncio.to_thread(lambda: bool(db.get_setting("media_scrape_enabled", False))):
        return {"ok": False, "code": "disabled", "msg": "「媒体刮削」功能总开关已关闭，请先在「策略与设置」中开启"}
    if kind not in ("movie", "tv"):
        return {"ok": False, "code": "bad_kind", "msg": "媒体类型必须为 movie 或 tv"}

    pre_row = await asyncio.to_thread(db.query, "SELECT account_id FROM media_tasks WHERE id=?", (int(task_id),), True)
    if not pre_row:
        return {"ok": False, "code": "not_found", "msg": "该刮削任务不存在"}
    aid = int(pre_row["account_id"] or 1)

    settings = await asyncio.to_thread(get_media_settings, aid)
    api_key = str(settings.get("tmdb_api_key") or "").strip()
    if not api_key:
        return {"ok": False, "code": "no_tmdb_key", "msg": "请先在「订阅追剧」配置 TMDB API Key"}

    cand_detail = await asyncio.to_thread(get_tmdb_detail, kind, int(tmdb_id), api_key)
    if not cand_detail or not cand_detail.get("id"):
        return {"ok": False, "code": "tmdb_not_found", "msg": f"未在 TMDB 找到对应条目 ({kind}:{tmdb_id})"}

    ok, busy_msg = transfer_gate.try_begin_exclusive("scrape", account_id=aid)
    if not ok:
        return {"ok": False, "code": "busy", "msg": busy_msg or "当前有互斥任务执行中，请稍后再试"}
    tok = _pan_mgr.current_account_id.set(aid)
    try:
        async with _get_lock("scrape", aid):
            row = await asyncio.to_thread(db.query, "SELECT * FROM media_tasks WHERE id=?", (int(task_id),), True)
            if not row:
                return {"ok": False, "code": "not_found", "msg": "该刮削任务不存在"}
            task_row = dict(row)
            if str(task_row.get("task_kind") or "scrape") != "scrape":
                return {"ok": False, "code": "bad_task", "msg": "仅支持对媒体刮削任务执行纠偏改绑"}
            if str(task_row.get("status") or "") not in ("done", "skipped"):
                return {"ok": False, "code": "bad_status", "msg": "当前状态请直接点击候选或手动搜索暂存"}
            transfer_gate.clear_cancel(account_id=aid)
            drained = await transfer_gate.prepare_and_drain_transfers(max_wait_seconds=15.0, mode="scrape", account_id=aid)
            if drained is False:
                return {"ok": False, "code": "busy", "msg": "等待主程序队列停稳超时或被中断"}
            live_map = await _mw().client.run_pan_thread(_locate_live_files_sync, task_row)
            work_task = dict(task_row)
            try:
                pdict = json.loads(str(work_task.get("parsed_json") or "{}"))
                if not isinstance(pdict, dict):
                    pdict = {}
            except Exception:
                pdict = {}

            fid_main = str(work_task.get("file_id") or "")
            if fid_main in live_map:
                pcid, cur_name, cur_path = live_map[fid_main]
                pdict["_parent_cid"] = pcid
                work_task["orig_name"] = cur_name
                work_task["orig_path"] = cur_path
            elif work_task.get("target_path") and work_task.get("target_name") and not re.search(r"\s+等\d+集$", str(work_task["target_name"])):
                cur_name = str(work_task["target_name"])
                work_task["orig_name"] = cur_name
                work_task["orig_path"] = f"{str(work_task['target_path']).rstrip('/')}/{cur_name}"

            grouped = pdict.get("_grouped_items")
            if isinstance(grouped, list) and live_map:
                for g in grouped:
                    gfid = str(g.get("file_id") or "")
                    if gfid in live_map:
                        pcid, cur_name, cur_path = live_map[gfid]
                        g["parent_cid"] = pcid
                        g["orig_name"] = cur_name
                        g["orig_path"] = cur_path

            work_task["parsed_json"] = json.dumps(pdict, ensure_ascii=False)
            old_meta_dir = str(task_row.get("local_meta_dir") or "").strip()
            old_target_name = str(task_row.get("target_name") or "").strip()
            batch_id = f"rebind_{int(time.time())}"

            moved_parent_cids: list[str] = []
            placed = await _mw()._finalize_scraped_task(
                work_task, cand_detail, kind, settings, batch_id, api_key, ({}, {}, {}, moved_parent_cids),
            )
            if settings.get("media_clean_empty_dirs", True) and moved_parent_cids:
                await _mw().client.run_pan_thread(_mw()._clean_empty_dirs_sync, moved_parent_cids, set())

            new_meta_dir = str(placed.get("local_meta_dir") or "").strip()
            if old_meta_dir and old_meta_dir != new_meta_dir:
                from . import meta_gc
                await asyncio.to_thread(
                    meta_gc._remove_task_meta_files,
                    {
                        "id": int(task_id),
                        "account_id": aid,
                        "media_type": str(task_row.get("media_type") or ""),
                        "target_name": old_target_name,
                        "local_meta_dir": old_meta_dir,
                    },
                    new_meta_dir,
                )

            if settings.get("media_emby_auto_refresh"):
                from . import strm
                await asyncio.to_thread(strm.notify_emby_refresh, settings)

            logstream.info("scrape", f"✏️ 已手动纠偏改绑：{task_row.get('selected_title') or os.path.basename(work_task['orig_path'])} → {placed.get('title')}")
            return {"ok": True, "msg": f"已纠偏改绑为「{placed.get('title')}」", "task": placed}
    finally:
        _pan_mgr.current_account_id.reset(tok)
        transfer_gate.clear_cancel(account_id=aid)
        transfer_gate.resume_all(account_id=aid)
        if _mw().has_commit_wakeup(aid):
            _mw().schedule_commit_runner_if_idle(account_id=aid)
