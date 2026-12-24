"""TMDB 媒体刮削执行引擎：自动识别、暂存/提交/忽略原子事务与 Web↔TG 实时联动。"""
from __future__ import annotations

import asyncio
import json
import time
import uuid

from ... import database as db
from ...core import logstream, transfer_gate
from ...core.executors import run_ext_thread
from ...core.media_parser import ParsedMedia
from ...core.tmdb_scraper import (
    compact_candidates,
    decide_match,
)
from ...pan115.client import normalize_title
from .. import jobs
from .common import (
    MediaCancelled,
    STATUS_ZH,
    _RiskCircuitBreak,
    _check_not_cancelled,
    _get_lock,
    _interruptible_batch_rest,
    _is_risk_error,
    _pacing_sleep,
    apply_subscription_tmdb,
    get_media_settings,
    is_system_running,
)
from .reports import _build_scrape_tg_report, _placed_to_report_item, build_scrape_latest_report, build_scrape_strm_report
from .scrape_finalize import _finalize_scraped_task
from .staging import (
    commit_staged_tasks,
    ignore_task,
    schedule_commit_runner_if_idle,
    stage_task_selection,
    unstage_task_selection,
)

__all__ = [
    "STATUS_ZH",
    "_finalize_scraped_task",
    "_placed_to_report_item",
    "commit_staged_tasks",
    "execute_scrape_queue",
    "ignore_task",
    "schedule_commit_runner_if_idle",
    "stage_task_selection",
    "unstage_task_selection",
]

def _mw():
    """延迟获取 media_worker 包门面，避免循环导入并保证测试 patch 透明生效。"""
    from .. import media_worker
    return media_worker





# ---------- 模块 B：媒体刮削严格单队列引擎 ----------

async def execute_scrape_queue(
    mode: str = "scan_and_run",
    rule_ids: list[int] | None = None,
    scan_paths: list[str] | set[str] | None = None,
    trigger: str | None = None,
    account_id: int | None = None,
) -> dict:
    """模块 B：媒体刮削引擎（`scan_and_run` 扫描+刮削，或 `commit_only` 消费人工已确认队列）。"""
    from ...pan115 import manager as _pan_mgr
    aid = _pan_mgr.resolve_account_id(account_id)
    tok = _pan_mgr.current_account_id.set(aid)
    try:
        return await _execute_scrape_inner(
            aid, mode=mode, rule_ids=rule_ids, scan_paths=scan_paths, trigger=trigger,
        )
    finally:
        _pan_mgr.current_account_id.reset(tok)


async def _execute_scrape_inner(
    aid: int,
    *,
    mode: str = "scan_and_run",
    rule_ids: list[int] | None = None,
    scan_paths: list[str] | set[str] | None = None,
    trigger: str | None = None,
) -> dict:
    if not await asyncio.to_thread(is_system_running):
        return {"ok": False, "msg": "系统处于停止状态，请先在顶栏点击「开始运行」启动系统"}
    if not await asyncio.to_thread(lambda: bool(db.get_setting("media_scrape_enabled", False))):
        return {"ok": False, "msg": "「媒体刮削」总开关已关闭，请先在「策略与设置」中开启"}
    cd = _mw().client.risk_cooldown_remaining(account_id=aid)
    if cd > 0:
        if mode == "commit_only":
            logstream.warn("scrape", f"刮削提交队列暂缓执行：115 风控冷却中（剩余 {cd}s）")
        return {"ok": False, "risk_aborted": True, "msg": f"115 风控冷却中，请 {cd} 秒后再试"}

    settings = await asyncio.to_thread(get_media_settings, aid)
    api_key = str(settings.get("tmdb_api_key") or "").strip()
    if not api_key:
        if mode == "commit_only":
            # 缺少 TMDB Key 无法执行时，把已排队任务安全退回 staged，避免永久滞留在 queued
            await asyncio.to_thread(
                db.execute,
                "UPDATE media_tasks SET status='staged', error='未配置 TMDB API Key，已退回已选待提交', updated_at=? "
                "WHERE account_id=? AND task_kind='scrape' AND status='queued'",
                (time.time(), aid),
            )
            logstream.warn("scrape", "刮削提交队列未执行：未配置 TMDB API Key，已将排队任务退回「已选待提交」")
        return {"ok": False, "msg": "请先在「订阅追剧」填写有效的 TMDB API Key 再运行媒体刮削"}

    try:
        conf_th = float(settings.get("media_scrape_confidence_threshold", 85) or 85)
    except (TypeError, ValueError):
        conf_th = 85.0
    try:
        margin_th = float(settings.get("media_scrape_margin_threshold", 12) or 12)
    except (TypeError, ValueError):
        margin_th = 12.0

    lock = _get_lock("scrape", aid)
    if lock.locked():
        return {"ok": False, "msg": "媒体刮削任务正在执行中，请勿重复发起"}

    ok, busy_msg = transfer_gate.try_begin_exclusive("scrape", account_id=aid)
    if not ok:
        return {"ok": False, "msg": busy_msg}

    started_at = time.monotonic()
    run_batch_id = f"scr_{uuid.uuid4().hex[:10]}"
    auto_cnt = 0
    confirm_cnt = 0
    fail_cnt = 0
    skip_cnt = 0
    rule_cnt = 0
    total = 0
    removed_dirs = 0
    auto_items: list[dict] = []
    changed_meta_dirs: list[str] = []
    pending_map: dict[int, dict] = {}
    fail_items: list[tuple[str, str]] = []
    outcome = "done"
    outcome_msg = ""
    result_payload: dict = {}
    rerun_committed = False

    try:
        async with lock:
            transfer_gate.clear_cancel(account_id=aid)
            transfer_gate.set_media_progress({"mode": "scrape", "phase": "draining", "current": 0, "total": 0, "label": "等待转存队列消化"}, account_id=aid)
            drained = await transfer_gate.prepare_and_drain_transfers(mode="scrape", account_id=aid)
            if drained is False:
                raise MediaCancelled("排空阶段收到中断或停止信号，媒体刮削安全中止")
            await asyncio.to_thread(_check_not_cancelled)

            # 刮削联动生成 STRM：整批仅做一次前置校验，避免海外隔离/未配地址时逐集重复刷屏告警
            if settings.get("media_strm_enabled") and settings.get("media_strm_auto_on_scrape"):
                from . import strm
                strm_prereq_err = await asyncio.to_thread(strm.check_strm_prerequisites, settings)
                if strm_prereq_err:
                    logstream.warn("strm", f"刮削联动写入 .strm 已跳过（前置条件未满足）：{strm_prereq_err}", account_id=aid)
                    settings = {**settings, "media_strm_auto_on_scrape": False}

            dest_root_cache: dict[str, int] = {}
            subdir_cache: dict[tuple[int, str], int] = {}
            dir_entries_cache: dict[int, list[dict]] = {}
            moved_parent_cids: list[str] = []
            caches = (dest_root_cache, subdir_cache, dir_entries_cache, moved_parent_cids)
            protect_cids: set[str] = set()
            consec_risk = 0
            write_ops = 0

            no_rules_exit = False
            scan_stats: dict = {}
            if mode == "scan_and_run":
                transfer_gate.set_media_progress({"mode": "scrape", "phase": "scanning", "current": 0, "total": 0, "label": "扫描待刮削媒体目录"})
                # 正式刮削执行使用实时扫描（ctx=None，不做索引预算截断），避免漏扫目录造成元数据缺失；
                # 预览/试算接口才会走索引加速与请求预算限制。
                rules, items = await _mw().client.run_pan_thread(
                    _mw()._scan_rules_sync, rule_ids, "scrape_enabled", settings, False, scan_stats, None, scan_paths,
                )
                rule_cnt = len(rules)
                if not rules:
                    no_rules_exit = True
                    result_payload = {"ok": True, "batch_id": run_batch_id, "auto": 0, "need_confirm": 0, "failed": 0, "skipped": 0, "msg": "没有启用的刮削规则"}
                else:
                    total = len(items)
                    logstream.info("scrape", f"▶ 开始媒体刮削（扫描 {len(rules)} 条规则，候选 {total} 项）")
                    show_decision_cache: dict[tuple, tuple[str, list[dict]]] = {}
                    show_confirm_tid: dict[tuple, int] = {}

                    pending_rows = await asyncio.to_thread(
                        db.query,
                        "SELECT id, rule_id, media_type, file_id, status, parsed_json FROM media_tasks "
                        "WHERE account_id=? AND task_kind='scrape' AND status IN ('need_confirm','staged','queued') ORDER BY id ASC",
                        (aid,),
                    )
                    pending_file_ids: set[str] = set()
                    for pr in pending_rows:
                        if pr["file_id"]:
                            pending_file_ids.add(str(pr["file_id"]))
                        try:
                            pj = json.loads(pr["parsed_json"] or "{}")
                            for gi in (pj.get("_grouped_items") or []):
                                if gi.get("file_id"):
                                    pending_file_ids.add(str(gi["file_id"]))
                            if (
                                pr["status"] == "need_confirm"
                                and pr["media_type"] == "tv"
                                and pj.get("title")
                                and not pj.get("tmdb_id")
                                and "_grouped_items" in pj
                            ):
                                gkey = (
                                    int(pr["rule_id"] or 0),
                                    normalize_title(str(pj["title"]), fuzzy_t2s=True),
                                    str(pj.get("year") or ""),
                                )
                                show_confirm_tid.setdefault(gkey, int(pr["id"]))
                        except Exception:
                            pass

                    for idx, it in enumerate(items, 1):
                        await asyncio.to_thread(_check_not_cancelled)
                        if trigger in ("schedule", "auto_schedule") and not await asyncio.to_thread(transfer_gate.is_in_schedule_window):
                            raise MediaCancelled("已进入全局防风控静默时段，自动刮削安全暂停")
                        pm: ParsedMedia = it["parsed"]
                        protect_cids.add(str(it.get("source_cid") or ""))
                        transfer_gate.set_media_progress({
                            "mode": "scrape", "phase": "running",
                            "current": idx, "total": total, "label": f"正在匹配: {it['orig_name']}",
                        })

                        # 如果同一 file_id 已处于待确认/暂存/排队（含剧集聚合分组内），避免重复生成孤立条目
                        if str(it["file_id"]) in pending_file_ids:
                            skip_cnt += 1
                            continue

                        show_group_key = None
                        if pm.media_type == "tv" and pm.title and not pm.tmdb_id:
                            show_group_key = (int(it["rule_id"]), normalize_title(pm.title, fuzzy_t2s=True), str(pm.year or ""))

                        item_snap = {
                            "file_id": it["file_id"],
                            "parent_cid": it["parent_cid"],
                            "source_cid": it["source_cid"],
                            "source_dir": it["source_dir"],
                            "dest_root": it.get("dest_root") or "",
                            "orig_name": it["orig_name"],
                            "orig_path": it["orig_path"],
                            "size": it["size"],
                            "sha1": it["sha1"],
                            "pick_code": str(it.get("pick_code") or ""),
                            "is_bdmv": bool(pm.is_bdmv),
                            "subtitles": it["subtitles"],
                            "parsed": pm.to_dict(),
                        }

                        if show_group_key and show_group_key in show_confirm_tid:
                            grp_tid = show_confirm_tid[show_group_key]
                            grp_row = await asyncio.to_thread(
                                db.query,
                                "SELECT parsed_json FROM media_tasks WHERE id=? AND status='need_confirm'",
                                (grp_tid,), one=True,
                            )
                            if grp_row:
                                grp_p = json.loads(grp_row["parsed_json"] or "{}")
                                grp_items = list(grp_p.get("_grouped_items") or [])
                                grp_items.append(item_snap)
                                grp_p["_grouped_items"] = grp_items
                                changed = await asyncio.to_thread(
                                    db.execute,
                                    "UPDATE media_tasks SET parsed_json=?, updated_at=? WHERE id=? AND status='need_confirm'",
                                    (json.dumps(grp_p, ensure_ascii=False), time.time(), grp_tid),
                                )
                                if changed:
                                    pending_file_ids.add(str(it["file_id"]))
                                    if grp_tid in pending_map:
                                        pending_map[grp_tid]["ep_count"] = len(grp_items)
                                    continue

                        parsed_snap = pm.to_dict()
                        parsed_snap["_parent_cid"] = it["parent_cid"]
                        parsed_snap["_size"] = it["size"]
                        parsed_snap["_sha1"] = it["sha1"]
                        parsed_snap["_pick_code"] = str(it.get("pick_code") or "")
                        parsed_snap["_subtitles"] = it["subtitles"]
                        if show_group_key:
                            parsed_snap["_grouped_items"] = [item_snap]
                        now = time.time()

                        tid = await asyncio.to_thread(
                            db.insert,
                            "INSERT INTO media_tasks(account_id,task_kind,rule_id,media_type,source_dir,source_cid,file_id,orig_name,orig_path,"
                            "parsed_json,status,batch_id,created_at,updated_at) VALUES(?,'scrape',?,?,?,?,?,?,?,?,?,?,?,?)",
                            (aid, it["rule_id"], pm.media_type, it["source_dir"], it["source_cid"], it["file_id"],
                             it["orig_name"], it["orig_path"], json.dumps(parsed_snap, ensure_ascii=False),
                             "running", run_batch_id, now, now),
                        )

                        # 同剧集同标题缓存一次 TMDB 候选打分，减少网络请求同时全剧保持同一识别基准
                        try:
                            cache_key = None
                            if pm.media_type == "tv" and pm.title and not pm.tmdb_id:
                                cache_key = (normalize_title(pm.title, fuzzy_t2s=True), pm.year, it["rule_media_type"])

                            if cache_key and cache_key in show_decision_cache:
                                decision, scored = show_decision_cache[cache_key]
                            else:
                                await asyncio.to_thread(apply_subscription_tmdb, pm, it["rule_media_type"])
                                scored = await run_ext_thread(_mw().recall_and_score, pm, api_key, it["rule_media_type"], it.get("ep_stats"))
                                decision, scored = decide_match(scored, conf_th, margin_th)
                                if cache_key and scored:
                                    show_decision_cache[cache_key] = (decision, scored)
                        except Exception as te:
                            # TMDB 网络异常不能逃逸逐项保护：否则条目永久卡 running、
                            # 下一轮扫描还会为同一文件重复建任务
                            fail_cnt += 1
                            fail_items.append((it["orig_name"], str(te)))
                            await asyncio.to_thread(
                                db.execute,
                                "UPDATE media_tasks SET status='failed', error=?, updated_at=?, finished_at=? WHERE id=?",
                                (str(te)[:400], time.time(), time.time(), tid),
                            )
                            continue

                        compact = compact_candidates(scored)
                        top1 = compact[0] if compact else None

                        if decision == "auto" and top1:
                            try:
                                detail = (scored[0].get("detail") if scored else None) or await run_ext_thread(
                                    _mw().get_tmdb_detail, top1["kind"], int(top1["tmdb_id"]), api_key
                                )
                            except Exception as te:
                                fail_cnt += 1
                                fail_items.append((it["orig_name"], str(te)))
                                await asyncio.to_thread(
                                    db.execute,
                                    "UPDATE media_tasks SET status='failed', error=?, updated_at=?, finished_at=? WHERE id=?",
                                    (str(te)[:400], time.time(), time.time(), tid),
                                )
                                continue
                            if detail:
                                task_row = await asyncio.to_thread(db.query, "SELECT * FROM media_tasks WHERE id=?", (tid,), one=True)
                                try:
                                    placed = await _finalize_scraped_task(dict(task_row), detail, top1["kind"], settings, run_batch_id, api_key, caches)
                                    consec_risk = 0
                                    if placed.get("status") == "skipped":
                                        skip_cnt += 1
                                    else:
                                        auto_cnt += 1
                                        write_ops += 1
                                        auto_items.append(_placed_to_report_item(placed, it["orig_name"]))
                                        _md = str(placed.get("local_meta_dir") or "").strip()
                                        if _md and _md not in changed_meta_dirs:
                                            changed_meta_dirs.append(_md)
                                    await asyncio.to_thread(
                                        db.execute,
                                        "UPDATE media_tasks SET confidence=?, candidates_json=? WHERE id=?",
                                        (float(top1.get("score") or 0), json.dumps(compact, ensure_ascii=False), tid),
                                    )
                                    if idx < total and placed.get("status") != "skipped":
                                        await _pacing_sleep(settings)
                                        await _interruptible_batch_rest(settings, write_ops, "scrape")
                                    continue
                                except _RiskCircuitBreak:
                                    fail_cnt += 1
                                    fail_items.append((it["orig_name"], "触发 115 风控熔断"))
                                    await asyncio.to_thread(
                                        db.execute,
                                        "UPDATE media_tasks SET status='failed', error='触发 115 风控熔断', updated_at=?, finished_at=? WHERE id=?",
                                        (time.time(), time.time(), tid),
                                    )
                                    raise
                                except MediaCancelled:
                                    await asyncio.to_thread(
                                        db.execute,
                                        "UPDATE media_tasks SET status='failed', error='已安全中断', updated_at=?, finished_at=? WHERE id=?",
                                        (time.time(), time.time(), tid),
                                    )
                                    raise
                                except Exception as fe:
                                    fail_cnt += 1
                                    fail_items.append((it["orig_name"], str(fe)))
                                    await asyncio.to_thread(
                                        db.execute,
                                        "UPDATE media_tasks SET status='failed', error=?, updated_at=?, finished_at=? WHERE id=?",
                                        (str(fe)[:400], time.time(), time.time(), tid),
                                    )
                                    if _is_risk_error(fe):
                                        consec_risk += 1
                                        if consec_risk >= 2 or _mw().client.risk_cooldown_remaining() > 0:
                                            logstream.error("scrape", "🚨 媒体刮削触发 115 风控拦截，已立即安全熔断并恢复主程序队列！")
                                            raise _RiskCircuitBreak("触发 115 风控限制，媒体刮削已安全熔断")
                                    else:
                                        consec_risk = 0
                                    continue

                        # 默认 0 秒直接跳过：立即挂起为 need_confirm 并附带 Top 候选，交网页「待确认列表」处理
                        confirm_cnt += 1
                        pending_file_ids.add(str(it["file_id"]))
                        if show_group_key:
                            show_confirm_tid[show_group_key] = tid
                        pending_map[tid] = {
                            "title": pm.title or it["orig_name"],
                            "year": str(pm.year or ""),
                            "orig_name": it["orig_name"],
                            "media_type": "tv" if pm.media_type == "tv" else "movie",
                            "ep_count": 1,
                            "top1": top1,
                        }
                        await asyncio.to_thread(
                            db.execute,
                            "UPDATE media_tasks SET status='need_confirm', confidence=?, candidates_json=?, "
                            "updated_at=? WHERE id=?",
                            (
                                float(top1.get("score") or 0) if top1 else 0.0,
                                json.dumps(compact, ensure_ascii=False),
                                time.time(),
                                tid,
                            ),
                        )
                        if compact and await asyncio.to_thread(db.get_setting, "media_scrape_tg_confirm", False):
                            from .. import jobs as _jobs_pkg
                            rows_kb = [
                                [{"text": f"{i + 1}. {c.get('title') or ''} ({c.get('year') or '-'})"[:48],
                                  "callback_data": f"m:pick:{tid}:{i}"}]
                                for i, c in enumerate(compact[:3])
                            ]
                            rows_kb.append([{"text": "⏭ 跳过忽略", "callback_data": f"m:skip:{tid}"}])
                            _jobs_pkg.enqueue_tg_message(
                                f"🎬 刮削待确认 #{tid}\n"
                                f"{it['orig_name']}\n"
                                f"解析：{pm.title or it['orig_name']}" + (f" ({pm.year})" if pm.year else "") + "\n"
                                "点下方按钮确认匹配：",
                                reply_markup={"inline_keyboard": rows_kb},
                            )

            # 消费全部状态为 queued 的待执行刮削任务（含人工提交队列与重启恢复队列）
            if not no_rules_exit:
                q_cnt_row = await asyncio.to_thread(
                    db.query,
                    "SELECT count(*) c FROM media_tasks WHERE account_id=? AND task_kind='scrape' AND status='queued'",
                    (aid,),
                    one=True,
                )
                total_queued = int(q_cnt_row["c"]) if q_cnt_row else 0
                commit_idx = 0
                while True:
                    await asyncio.to_thread(_check_not_cancelled)
                    _mw().consume_commit_wakeup(aid)
                    q_row = await asyncio.to_thread(
                        db.query,
                        "SELECT * FROM media_tasks WHERE account_id=? AND task_kind='scrape' AND status='queued' ORDER BY id ASC LIMIT 1",
                        (aid,),
                        one=True,
                    )
                    if not q_row:
                        break
                    commit_idx += 1
                    qr = dict(q_row)
                    protect_cids.add(str(qr.get("source_cid") or ""))
                    await asyncio.to_thread(db.execute, "UPDATE media_tasks SET status='running', updated_at=? WHERE id=?", (time.time(), qr["id"]))
                    transfer_gate.set_media_progress({
                        "mode": "scrape", "phase": "running",
                        "current": commit_idx, "total": max(total_queued, commit_idx),
                        "label": f"执行已确认: {qr.get('selected_title') or qr['orig_name']}",
                    })
                    try:
                        sel_id = int(qr.get("selected_tmdb_id") or 0)
                        sel_kind = str(qr.get("selected_kind") or qr.get("media_type") or "movie")
                        if not sel_id:
                            raise RuntimeError("未指定有效 TMDB ID")
                        det = await run_ext_thread(_mw().get_tmdb_detail, sel_kind, sel_id, api_key)
                        if not det:
                            raise RuntimeError(f"拉取 TMDB/{sel_kind}/{sel_id} 详情失败")
                        placed = await _finalize_scraped_task(qr, det, sel_kind, settings, run_batch_id, api_key, caches)
                        consec_risk = 0
                        if placed.get("status") == "skipped":
                            skip_cnt += 1
                        else:
                            auto_cnt += 1
                            write_ops += 1
                            auto_items.append(_placed_to_report_item(placed, str(qr.get("orig_name") or "")))
                            _md = str(placed.get("local_meta_dir") or "").strip()
                            if _md and _md not in changed_meta_dirs:
                                changed_meta_dirs.append(_md)
                            await _pacing_sleep(settings)
                            await _interruptible_batch_rest(settings, write_ops, "scrape")
                    except _RiskCircuitBreak:
                        fail_cnt += 1
                        fail_items.append((str(qr.get("selected_title") or qr.get("orig_name") or ""), "触发 115 风控熔断"))
                        await asyncio.to_thread(db.execute, "UPDATE media_tasks SET status='queued', updated_at=? WHERE id=?", (time.time(), qr["id"]))
                        raise
                    except MediaCancelled:
                        await asyncio.to_thread(db.execute, "UPDATE media_tasks SET status='queued', updated_at=? WHERE id=?", (time.time(), qr["id"]))
                        raise
                    except Exception as qe:
                        fail_cnt += 1
                        fail_items.append((str(qr.get("selected_title") or qr.get("orig_name") or ""), str(qe)))
                        await asyncio.to_thread(
                            db.execute,
                            "UPDATE media_tasks SET status='failed', error=?, updated_at=?, finished_at=? WHERE id=?",
                            (str(qe)[:400], time.time(), time.time(), qr["id"]),
                        )
                        if _is_risk_error(qe):
                            consec_risk += 1
                            if consec_risk >= 2 or _mw().client.risk_cooldown_remaining() > 0:
                                logstream.error("scrape", "🚨 刮削已提交队列触发 115 风控拦截，已安全熔断并恢复主程序！")
                                raise _RiskCircuitBreak("触发 115 风控限制，刮削队列已安全熔断")
                        else:
                            consec_risk = 0

                if settings.get("media_clean_empty_dirs", True) and moved_parent_cids:
                    await _pacing_sleep(settings)
                    removed_dirs = await _mw().client.run_pan_thread(_mw()._clean_empty_dirs_sync, moved_parent_cids, protect_cids)
                    if removed_dirs:
                        logstream.info("scrape", f"🧹 已清理 {removed_dirs} 个已搬空的旧目录")

                gc_changed = False
                if mode == "scan_and_run" and rules:
                    from . import meta_gc
                    gc_changed = await meta_gc.reconcile_after_scrape(_mw(), rules, items, scan_stats, scan_paths, account_id=aid)

                if mode != "commit_only":
                    from ...pan115 import manager as _pan_mgr
                    now_sr = time.time()
                    await asyncio.to_thread(db.set_account_setting, aid, "media_scrape_last_run", now_sr)
                    if aid == _pan_mgr.default_account_id():
                        await asyncio.to_thread(db.set_setting, "media_scrape_last_run", now_sr)
                emby_status = "disabled"
                if settings.get("media_emby_auto_refresh"):
                    if auto_cnt > 0 or gc_changed:
                        from . import strm
                        # 有 GC 删除旧目录时走全库刷新确保移除旧条目；常规增量刮削优先局部刷新
                        target_dirs = None if gc_changed else (changed_meta_dirs or None)
                        emby_res = await asyncio.to_thread(strm.notify_emby_refresh, settings, target_dirs)
                        emby_status = "notified" if emby_res.get("ok") else ("skipped" if emby_res.get("skipped") else "failed")
                    else:
                        emby_status = "skipped"
                strm_rep = build_scrape_strm_report(auto_items, int(round(time.monotonic() - started_at)), emby_status)
                if strm_rep:
                    await asyncio.to_thread(db.set_account_setting, aid, "media_strm_last_report", strm_rep)
                logstream.info("scrape", f"✅ 媒体刮削批次结束（mode={mode}）：完成 {auto_cnt}，待确认 {confirm_cnt}，失败 {fail_cnt}")
                result_payload = {
                    "ok": True,
                    "mode": mode,
                    "batch_id": run_batch_id,
                    "auto": auto_cnt,
                    "need_confirm": confirm_cnt,
                    "failed": fail_cnt,
                    "skipped": skip_cnt,
                }

    except _RiskCircuitBreak as rc:
        outcome = "risk_aborted"
        outcome_msg = str(rc)
        logstream.error("scrape", f"🛑 {rc}")
        result_payload = {"ok": False, "mode": mode, "risk_aborted": True, "msg": str(rc), "auto": auto_cnt, "need_confirm": confirm_cnt, "failed": fail_cnt}
    except MediaCancelled as mc:
        outcome = "cancelled"
        outcome_msg = str(mc)
        logstream.warn("scrape", f"⏸ {mc}")
        result_payload = {"ok": False, "mode": mode, "cancelled": True, "msg": str(mc), "auto": auto_cnt, "need_confirm": confirm_cnt, "failed": fail_cnt}
    except Exception as e:
        outcome = "error"
        outcome_msg = str(e)
        logstream.error("scrape", f"媒体刮削异常: {logstream.exc(e)}")
        result_payload = {"ok": False, "mode": mode, "msg": str(e)}
    finally:
        # 主程序转存与云下载先于通知立即恢复运行（同步调用防门闸复位竞态，口径同 organize）
        transfer_gate.clear_cancel(account_id=aid)
        transfer_gate.resume_all(account_id=aid)
        sys_run_now = is_system_running()
        rerun_committed = bool(_mw().consume_commit_wakeup(aid) and outcome == "done" and sys_run_now)
        if _mw()._ACTIVE_TASK_REF.get(f"scrape:{aid}") is asyncio.current_task():
            _mw()._ACTIVE_TASK_REF[f"scrape:{aid}"] = None
        if _mw()._ACTIVE_TASK_REF.get("scrape") is asyncio.current_task():
            _mw()._ACTIVE_TASK_REF["scrape"] = None

    elapsed_sec = int(round(time.monotonic() - started_at))
    effective_trigger = trigger or (
        "commit" if mode == "commit_only" else ("auto" if scan_paths else "manual")
    )
    latest_report = build_scrape_latest_report(
        batch_id=run_batch_id,
        trigger=effective_trigger,
        mode=mode,
        outcome=outcome,
        elapsed_sec=elapsed_sec,
        auto_cnt=auto_cnt,
        confirm_cnt=confirm_cnt,
        skip_cnt=skip_cnt,
        fail_cnt=fail_cnt,
        removed_dirs=removed_dirs,
        auto_items=auto_items,
    )
    await asyncio.to_thread(db.set_account_setting, aid, "media_scrape_last_report", latest_report)

    tg_text = _build_scrape_tg_report(
        mode=mode,
        outcome=outcome,
        elapsed_sec=elapsed_sec,
        rule_cnt=rule_cnt,
        total_candidates=total,
        auto_cnt=auto_cnt,
        confirm_cnt=confirm_cnt,
        skip_cnt=skip_cnt,
        fail_cnt=fail_cnt,
        removed_dirs=removed_dirs,
        auto_items=auto_items,
        pending_items=list(pending_map.values()),
        fail_items=fail_items,
        error_msg=outcome_msg,
        system_running=sys_run_now,
    )
    if tg_text and bool(settings.get("media_scrape_notify", True)):
        jobs.enqueue_tg_message(tg_text, gap_sec=1.0)

    if rerun_committed:
        try:
            asyncio.get_running_loop().call_soon(_mw().schedule_commit_runner_if_idle, aid)
        except RuntimeError:
            pass

    return result_payload
