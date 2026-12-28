"""定时自动归档分流只读预览与台账撤销子模块。"""
from __future__ import annotations

import asyncio
import time

from ... import database as db
from ...core import logstream, transfer_gate
from ...pan115 import client as pan
from ...pan115 import manager as pan_mgr
from .. import scan_index
from .auto_move_category import (
    build_transfer_category_context,
    claimed_categories_by_source,
    norm_move_dir,
    rule_category_args,
)


def _am():
    """延迟获取 jobs.auto_move 模块，共享锁与辅助函数并确保单测 patch 生效。"""
    from . import auto_move
    return auto_move


def _is_ascii_digits(v) -> bool:
    if isinstance(v, bool):
        return False
    s = str(v or "").strip()
    return bool(s) and s.isascii() and s.isdigit()


def _is_missing_dir_err(err_msg: str) -> bool:
    low = str(err_msg or "").lower()
    return any(k in low for k in ("不存在", "not found", "目录已被删除", "父目录"))


async def preview_auto_move(rule_ids: list[int] | None = None, ctx=None, account_id: int | None = None) -> dict:
    """整理前预览（dry_run）：按当前工作区的启用规则扫描源目录，返回「将会移动哪些文件」的计划。"""
    am = _am()
    aid = pan_mgr.resolve_account_id(account_id)
    with pan_mgr.account_scope(aid):
        return await _preview_auto_move_inner(am, aid, rule_ids=rule_ids, ctx=ctx)


async def _preview_auto_move_inner(am, aid: int, rule_ids: list[int] | None = None, ctx=None) -> dict:

    def _preflight():
        return (str(db.get_setting("running", False)).lower() == "true",
                bool(db.get_account_setting(aid, "auto_move_enabled", False)))

    is_running, am_enabled = await asyncio.to_thread(_preflight)
    if not is_running:
        return {"ok": False, "msg": "系统处于停止状态，请先在顶栏点击「开始运行」后再预览"}
    if not am_enabled:
        return {"ok": False, "msg": "当前工作区的定时自动归档分流功能未开启，请先打开功能总开关"}
    cool = pan.risk_cooldown_remaining(aid)
    if cool > 0:
        return {"ok": False, "msg": f"当前处于 115 风控冷却期（剩余约 {int(cool)} 秒），请稍后再预览"}
    if transfer_gate.is_exclusive_busy(account_id=aid):
        return {"ok": False, "msg": f"当前有互斥任务（{transfer_gate.get_active_mode_label(account_id=aid)}）执行中，请待结束后再预览"}

    lock = am._get_auto_move_lock(aid)
    if lock.locked():
        return {"ok": False, "msg": "整理任务正在执行中，请稍后再预览"}

    async with lock:
        all_enabled_rules = [dict(r) for r in await asyncio.to_thread(
            db.query, "SELECT * FROM auto_move_rules WHERE account_id=? AND enabled=1 ORDER BY id ASC", (aid,))]
        rules = list(all_enabled_rules)
        if rule_ids:
            want = {int(x) for x in rule_ids if _is_ascii_digits(x)}
            rules = [r for r in rules if r["id"] in want]
        if not rules:
            return {"ok": True, "total_planned": 0, "rules": []}

        def _load_move_opts():
            return (
                bool(db.get_setting("auto_move_scan_subdirs", True)),
                db.get_setting("auto_move_mode", "library"),
                bool(db.get_setting("auto_move_season_folder", True)),
                bool(db.get_setting("auto_move_fuzzy_t2s", True)),
                bool(db.get_setting("auto_move_dedup_by_episode", True)),
                bool(db.get_setting("auto_move_dir_match_root_files", False)),
            )

        (scan_subdirs, global_mode, season_folder, fuzzy_t2s, dedup_by_episode,
         dir_match_root_files) = await asyncio.to_thread(_load_move_opts)
        scan_cache: dict = {}
        cd_dirs = await asyncio.to_thread(am.cloud_download_dirs, aid)
        # 转存分类联动：与正式执行同口径（始终基于全部启用规则计算显式分类认领）
        claimed_by_source = claimed_categories_by_source(
            all_enabled_rules, cloud_dirs=cd_dirs, global_mode=global_mode)
        cat_maps: dict[str, tuple[dict[str, str], dict[str, str]]] = {}

        # 跨规则同名歧义预检（始终基于全部启用规则，与正式执行同口径）
        lib_targets = []
        for r in all_enabled_rules:
            rm = r.get("mode") or "default"
            em = rm if rm in ("library", "exact") else global_mode
            if em == "library" and r.get("target_dir", "").strip():
                lib_targets.append(r["target_dir"].strip())
        lib_targets = [norm_move_dir(t) for t in lib_targets]
        lib_targets = list(dict.fromkeys(lib_targets))  # 同一总库被多条规则指向只算一个
        ambiguous_kws: set[str] = set()
        truncated = False
        out_rules: list[dict] = []
        total_planned = 0
        risk_aborted = False
        seen_planned_ids: set[str] = set()
        any_allow_en = any(
            bool(r.get("allow_english"))
            for r in all_enabled_rules
            if (r.get("mode") if r.get("mode") in ("library", "exact") else global_mode) == "library"
        )
        if len(lib_targets) >= 2:
            if ctx is not None:
                if not await asyncio.to_thread(ctx.can_continue) or not ctx.begin_dir():
                    truncated = True
            if not truncated:
                ambiguous_kws = await pan.run_pan_thread(
                    pan.collect_library_keyword_conflicts, lib_targets, fuzzy_t2s, scan_cache, False, any_allow_en)

        for r in rules:
            if truncated:
                break
            if ctx is not None:
                if not await asyncio.to_thread(ctx.can_continue) or not ctx.begin_dir():
                    truncated = True
                    break
            if transfer_gate.is_cancel_requested():
                truncated = True
                break
            s_dir = r.get("source_dir", "").strip()
            t_dir = r.get("target_dir", "").strip()
            rule_mode = r.get("mode") or "default"
            effective_mode = rule_mode if rule_mode in ("library", "exact") else global_mode
            kw = (r.get("keyword", "") or pan.extract_target_folder_name(t_dir)).strip()
            rule_cat, exclude_cats = rule_category_args(r, claimed_by_source)
            cat_map: dict[str, str] = {}
            folder_map: dict[str, str] = {}
            if rule_cat or exclude_cats:
                src_key = norm_move_dir(s_dir)
                if src_key not in cat_maps:
                    cat_maps[src_key] = await asyncio.to_thread(build_transfer_category_context, aid, s_dir)
                cat_map, folder_map = cat_maps[src_key]
            entry = {"rule_id": r["id"], "source_dir": s_dir, "target_dir": t_dir,
                     "mode": effective_mode, "keyword": kw, "rule_category": rule_cat,
                     "planned": [], "skip_ep": 0, "skip_ep_samples": [],
                     "skip_movie": 0, "skip_ambiguous": 0, "skip_ambiguous_samples": [],
                     "skip_junk": 0, "skip_dedup": 0,
                     "skip_category": 0, "skip_category_unknown": 0,
                     "skip_category_other": 0, "skip_category_claimed": 0,
                     "skip_category_samples": [], "error": ""}

            ok_root, root_msg = scan_index.validate_scan_root(s_dir)
            if not ok_root:
                entry["error"] = root_msg
                out_rules.append(entry)
                continue
            if ctx is not None:
                ctx.set_phase("scanning", f"正在扫描 {s_dir} → {t_dir}")
            if effective_mode == "exact" and not kw:
                entry["error"] = "目标文件夹名为空，无法提取匹配关键词"
                out_rules.append(entry)
                continue
            if r.get("dir_match") and norm_move_dir(s_dir) not in cd_dirs:
                entry["error"] = (f"源目录 {s_dir} 不是当前配置的云下载目录"
                                  f"（{'、'.join(cd_dirs) or '未配置'}），云下载模式未生效")
                out_rules.append(entry)
                continue
            try:
                planned_cnt, plan = await pan.run_pan_thread(
                    pan.move_matched_files_for_rule,
                    s_dir, t_dir, kw,
                    scan_subdirs=scan_subdirs,
                    mode=effective_mode,
                    season_folder=season_folder,
                    fuzzy_t2s=fuzzy_t2s,
                    dedup_by_episode=dedup_by_episode,
                    max_depth=2,
                    scan_cache=scan_cache,
                    dry_run=True,
                    rule_media_type=str(r.get("media_type") or "auto"),
                    ambiguous_kws=ambiguous_kws,
                    match_by_dir=bool(r.get("dir_match")),
                    allow_english=bool(r.get("allow_english")),
                    rule_category=rule_cat,
                    category_by_top_id=cat_map,
                    category_by_folder=folder_map,
                    exclude_categories=exclude_cats,
                    dir_match_root_files=dir_match_root_files,
                )
                if isinstance(plan, dict):
                    raw_planned = plan.get("items", [])
                    dedup_planned = []
                    for it in raw_planned:
                        fid = str(it.get("id") or "")
                        if fid and fid in seen_planned_ids:
                            continue
                        if fid:
                            seen_planned_ids.add(fid)
                        dedup_planned.append(it)
                    entry["planned"] = dedup_planned
                    entry["skip_ep"] = int(plan.get("skip_ep") or 0)
                    entry["skip_ep_samples"] = list(plan.get("skip_ep_samples") or [])
                    entry["skip_movie"] = int(plan.get("skip_movie") or 0)
                    entry["skip_ambiguous"] = int(plan.get("skip_ambiguous") or 0)
                    entry["skip_ambiguous_samples"] = list(plan.get("skip_ambiguous_samples") or [])
                    entry["skip_junk"] = int(plan.get("skip_junk") or 0)
                    entry["skip_dedup"] = int(plan.get("skip_dedup") or 0)
                    entry["skip_category"] = int(plan.get("skip_category") or 0)
                    entry["skip_category_unknown"] = int(plan.get("skip_category_unknown") or 0)
                    entry["skip_category_other"] = int(plan.get("skip_category_other") or 0)
                    entry["skip_category_claimed"] = int(plan.get("skip_category_claimed") or 0)
                    entry["skip_category_samples"] = list(plan.get("skip_category_samples") or [])
                total_planned += len(entry["planned"])
                log_parts = [f"计划移动 {len(entry['planned'])} 个文件"]
                if entry["skip_ep"]:
                    log_parts.append(f"按季集防重将跳过 {entry['skip_ep']} 个")
                if entry["skip_movie"]:
                    log_parts.append(f"电影库守卫跳过 {entry['skip_movie']} 个")
                if entry["skip_ambiguous"]:
                    log_parts.append(f"同名歧义跳过 {entry['skip_ambiguous']} 个"
                                     f"（{'、'.join(entry['skip_ambiguous_samples'][:2])}）")
                if entry["skip_junk"]:
                    log_parts.append(f"垃圾过滤跳过 {entry['skip_junk']} 个")
                if entry["skip_dedup"]:
                    log_parts.append(f"同名/同内容查重跳过 {entry['skip_dedup']} 个")
                if entry["skip_category"]:
                    cat_detail = []
                    if entry["skip_category_unknown"]:
                        cat_detail.append(f"未知分类 {entry['skip_category_unknown']} 个")
                    if entry["skip_category_other"]:
                        cat_detail.append(f"其他分类 {entry['skip_category_other']} 个")
                    if entry["skip_category_claimed"]:
                        cat_detail.append(f"被同源规则认领 {entry['skip_category_claimed']} 个")
                    suffix = f"（{'，'.join(cat_detail)}）" if cat_detail else ""
                    log_parts.append(f"转存分类条件跳过 {entry['skip_category']} 个{suffix}")
                logstream.info("auto_move", f"预览 [{s_dir} ➔ {t_dir}]：" + "，".join(log_parts))
            except Exception as e:
                entry["error"] = str(e)[:200]
                logstream.warn("auto_move", f"预览规则 #{r['id']} [{s_dir} ➔ {t_dir}] 异常: {e}")
                if pan._hits_risk_keyword(str(e).lower()):
                    risk_aborted = True
                    out_rules.append(entry)
                    break
            out_rules.append(entry)
            await asyncio.sleep(0.3)

        if risk_aborted:
            logstream.error("auto_move", "⚠️ 预览过程触发 115 风控信号，已中止剩余规则的预览")
        if truncated and ctx is not None:
            ctx.truncated = True
        return {"ok": True, "total_planned": total_planned, "rules": out_rules,
                "risk_aborted": risk_aborted, "truncated": truncated}


def _undo_auto_move_sync(records: list[dict]) -> dict:
    """同步撤销整理账本记录：把文件从账本目标目录按目标 CID 批量移回源目录（经 pan_call 串行节流）。"""
    undone = 0
    failed = 0
    skipped: list[dict] = []
    risk_aborted = False

    def _dir_ids(cid: int) -> set[str] | None:
        try:
            return {str(e["id"]) for e in pan.list_entries(cid, limit=10000)}
        except Exception as e:
            if pan._hits_risk_keyword(str(e).lower()):
                raise
            return None

    dest_cache: dict[int, set[str] | None] = {}
    src_cache: dict[int, set[str] | None] = {}
    # 按目标目录 CID 分组批量移回，降低 API 调用频次与风控风险
    pending_by_dest: dict[int, list[tuple[dict, int, str, int]]] = {}

    for rec in records:
        if transfer_gate.is_cancel_requested(check_running=False):
            skipped.append({"name": str(rec.get("orig_name") or ""), "reason": "收到安全取消信号"})
            continue
        fid = str(rec["file_id"] or "")
        name = str(rec["orig_name"] or "")
        acc_id = int(rec.get("account_id") or 1)
        try:
            dest_cid = int(str(rec.get("dest_cid") or 0) or 0)
            from_cid = int(str(rec.get("parent_cid") or 0) or 0)
            orig_path = str(rec.get("orig_path") or "")
            if not fid or dest_cid <= 0:
                raise RuntimeError("账本记录缺少文件 id 或目标目录")

            if dest_cid not in dest_cache:
                dest_cache[dest_cid] = _dir_ids(dest_cid)
            if dest_cache[dest_cid] is None:
                failed += 1
                logstream.warn("auto_move", f"撤销记录 #{rec['id']}({name}) 失败：目标目录列举失败（网络或风控异常）")
                continue
            in_dest = fid in dest_cache[dest_cid]

            if not in_dest:
                if from_cid > 0:
                    if from_cid not in src_cache:
                        src_cache[from_cid] = _dir_ids(from_cid)
                    if src_cache[from_cid] is None:
                        failed += 1
                        logstream.warn("auto_move", f"撤销记录 #{rec['id']}({name}) 失败：源目录列举失败（网络或风控异常）")
                        continue
                    if fid in src_cache[from_cid]:
                        db.execute("UPDATE organized_records SET undone=1, undo_note=? WHERE id=? AND account_id=?",
                                   ("文件已在原位置", rec["id"], acc_id))
                        undone += 1
                        continue
                db.execute("UPDATE organized_records SET undo_note=? WHERE id=? AND account_id=? AND undone=0",
                           ("位置已变化（文件已不在记录的目标目录），请人工核对", rec["id"], acc_id))
                skipped.append({"name": name, "reason": "位置已变化，请人工核对"})
                continue

            target_from_cid = from_cid
            if target_from_cid <= 0 or target_from_cid == dest_cid:
                target_from_cid = pan.mkdirs(orig_path) if orig_path else 0
            if target_from_cid <= 0 or target_from_cid == dest_cid:
                db.execute("UPDATE organized_records SET undo_note=? WHERE id=? AND account_id=? AND undone=0",
                           ("源目录不可用，无法移回，请人工核对", rec["id"], acc_id))
                skipped.append({"name": name, "reason": "源目录不可用"})
                continue

            pending_by_dest.setdefault(target_from_cid, []).append((rec, dest_cid, orig_path, acc_id))
        except Exception as e:
            failed += 1
            logstream.warn("auto_move", f"撤销记录 #{rec['id']}({name}) 失败: {e}")
            if pan._hits_risk_keyword(str(e).lower()):
                risk_aborted = True
                logstream.error("auto_move", f"⚠️ 撤销过程检测到 115 风控信号，立即停止后续操作: {e}")
                break

    if not risk_aborted:
        for target_from_cid, batch_all in pending_by_dest.items():
            if risk_aborted:
                break
            for i in range(0, len(batch_all), 30):
                if transfer_gate.is_cancel_requested(check_running=False):
                    skipped.append({"name": "", "reason": "收到安全取消信号"})
                    break
                chunk = batch_all[i:i + 30]
                fids = [str(r["file_id"]) for r, _dc, _op, _aid in chunk]
                try:
                    pan.move_entries(fids, target_from_cid)
                    for r, dc, _op, acc_id in chunk:
                        db.execute("UPDATE organized_records SET undone=1, undo_note='' WHERE id=? AND account_id=?",
                                   (r["id"], acc_id))
                        if dest_cache.get(dc) is not None:
                            dest_cache[dc].discard(str(r["file_id"]))
                    undone += len(chunk)
                    time.sleep(0.6 * pan.pace_factor())
                except Exception as e:
                    err_str = str(e)
                    if pan._hits_risk_keyword(err_str.lower()):
                        failed += len(chunk)
                        risk_aborted = True
                        logstream.error("auto_move", f"⚠️ 撤销移动检测到 115 风控信号，立即停止: {err_str}")
                        break
                    # 仅在明确提示父目录不存在时才尝试重建原路径并单条重试，避免网络/限流放大 3 倍请求
                    if _is_missing_dir_err(err_str):
                        for r, dc, op, acc_id in chunk:
                            try:
                                rebuilt = pan.mkdirs(op) if op else 0
                                if not rebuilt or rebuilt == dc:
                                    raise RuntimeError("无法重建源目录")
                                pan.move_entries([str(r["file_id"])], rebuilt)
                                db.execute("UPDATE organized_records SET undone=1, undo_note='' WHERE id=? AND account_id=?",
                                           (r["id"], acc_id))
                                if dest_cache.get(dc) is not None:
                                    dest_cache[dc].discard(str(r["file_id"]))
                                undone += 1
                            except Exception as e2:
                                failed += 1
                                logstream.warn("auto_move", f"撤销记录 #{r['id']}({r.get('orig_name')}) 失败: {e2}")
                                if pan._hits_risk_keyword(str(e2).lower()):
                                    risk_aborted = True
                                    break
                    else:
                        failed += len(chunk)
                        logstream.warn("auto_move", f"批量撤销移动到目录 {target_from_cid} 失败（{len(chunk)} 项）: {err_str}")
    return {"undone": undone, "failed": failed, "skipped": skipped, "risk_aborted": risk_aborted}


async def undo_auto_move_records(record_id: int = 0, batch_id: str = "",
                                 stop_rule_ids: list[int] | None = None) -> dict:
    """撤销整理记录（单条或整批），可选同时停用涉及的规则。"""
    am = _am()
    from ...pan115 import manager as pan_mgr
    aid = pan_mgr.resolve_account_id(None)
    cool = pan.risk_cooldown_remaining(aid)
    if cool > 0:
        return {"ok": False, "msg": f"当前处于 115 风控冷却期（剩余约 {int(cool)} 秒），请稍后再撤销"}
    if transfer_gate.is_exclusive_busy(account_id=aid):
        return {"ok": False, "msg": f"当前有互斥任务（{transfer_gate.get_active_mode_label(account_id=aid)}）执行中，请待结束后再撤销"}
    if not record_id and not batch_id:
        return {"ok": False, "msg": "请指定要撤销的记录或批次"}

    lock = am._get_auto_move_lock(aid)
    if lock.locked():
        return {"ok": False, "msg": "定时整理或撤销操作正在执行中，请稍后再试"}

    async with lock:
        ok, busy_msg = transfer_gate.try_begin_exclusive("auto_move", require_running=False, account_id=aid)
        if not ok:
            return {"ok": False, "msg": busy_msg or "当前有互斥任务执行中，请待结束后再撤销"}
        try:
            drained = await transfer_gate.prepare_and_drain_transfers(mode="auto_move", account_id=aid)
            if drained is False or transfer_gate.is_cancel_requested(check_running=False):
                return {"ok": False, "msg": "排队等待期间已取消"}
            if record_id:
                rows = [dict(r) for r in await asyncio.to_thread(
                    db.query, "SELECT * FROM organized_records WHERE account_id=? AND id=? AND action='auto_move' AND undone=0",
                    (aid, int(record_id)))]
            else:
                rows = [dict(r) for r in await asyncio.to_thread(
                    db.query, "SELECT * FROM organized_records WHERE account_id=? AND batch_id=? AND action='auto_move' AND undone=0"
                              " ORDER BY id DESC", (aid, batch_id))]
            if not rows:
                return {"ok": False, "msg": "没有可撤销的记录（可能已撤销或不存在）"}

            involved = {int(r["task_id"] or 0) for r in rows if r["task_id"]}
            stop_ids = [int(x) for x in (stop_rule_ids or []) if _is_ascii_digits(x) and int(x) in involved]

            with pan_mgr.account_scope(aid):
                res = await pan.run_pan_thread(_undo_auto_move_sync, rows)

            def _disable_rules_sync() -> list[int]:
                out: list[int] = []
                # 仅在未因取消信号中断、且确有撤销或位置已变化跳过时才停用规则
                non_cancel_skips = [
                    s for s in (res.get("skipped") or [])
                    if "安全取消" not in str(s.get("reason") if isinstance(s, dict) else s)
                ]
                cancel_hit = len(non_cancel_skips) != len(res.get("skipped") or [])
                if not cancel_hit and (res["undone"] > 0 or non_cancel_skips) and stop_ids:
                    for rid in stop_ids:
                        db.execute("UPDATE auto_move_rules SET enabled=0 WHERE id=? AND account_id=?", (rid, aid))
                        out.append(rid)
                    rem = db.query(
                        "SELECT count(*) c FROM auto_move_rules WHERE account_id=? AND enabled=1",
                        (aid,), one=True,
                    )
                    if not rem or int(rem["c"]) == 0:
                        if bool(db.get_account_setting(aid, "auto_move_enabled", False)):
                            db.set_account_setting(aid, "auto_move_enabled", False)
                            logstream.warn(
                                "auto_move",
                                f"{db.account_workspace_label(aid)}已无启用的整理规则，"
                                "定时自动归档分流总开关已自动关闭",
                                account_id=0,
                            )
                return out

            disabled_rules = await asyncio.to_thread(_disable_rules_sync)

            logstream.info("auto_move",
                           f"撤销整理：恢复 {res['undone']} 条（失败 {res['failed']}，"
                           f"跳过 {len(res['skipped'])}），停用规则 {disabled_rules or '无'}")
            return {"ok": res["undone"] > 0 or bool(disabled_rules), "undone": res["undone"],
                    "failed": res["failed"], "skipped": res["skipped"],
                    "disabled_rules": disabled_rules}
        finally:
            transfer_gate.clear_cancel(account_id=aid)
            transfer_gate.resume_all(account_id=aid)
