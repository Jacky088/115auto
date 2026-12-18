"""本地刮削元数据（.nfo / 海报）洗版淘汰与孤儿对账清理（GC）。"""
from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import time

from ... import config, database as db


def _safe_meta_path(path_str: str, account_id: int | None = None) -> Path | None:
    """仅允许操作本地刮削元数据根目录下的子目录，绝不越界或误删根目录本身。"""
    raw = str(path_str or "").strip()
    if not raw:
        return None
    try:
        from ...pan115 import manager as _pan_mgr
        aid = _pan_mgr.resolve_account_id(account_id)
        custom = str(db.get_account_setting(aid, "media_local_meta_dir", "") or "").strip()
        root = (Path(custom).expanduser() if custom else config.MEDIA_META_DIR).resolve()
        target = Path(raw).resolve()
        if target == root or not target.is_relative_to(root):
            return None
        return target
    except Exception:
        return None


def _remove_task_meta_files(
    task_row: dict,
    new_meta_dir: str = "",
    new_ep_stems: set[str] | None = None,
) -> tuple[int, int]:
    """清理被替换或已删除旧任务对应的单集 .nfo 与无引用旧元数据目录。"""
    nfo_removed = 0
    dirs_removed = 0
    old_dir_raw = str(task_row.get("local_meta_dir") or "").strip()
    task_aid = task_row.get("account_id")
    old_dir = _safe_meta_path(old_dir_raw, account_id=task_aid)
    if not old_dir or not old_dir.exists():
        return 0, 0

    new_resolved = _safe_meta_path(new_meta_dir, account_id=task_aid)
    # 1. 若为剧集单集且新版文件名 stem 已变（或跨目录），删除旧单集 .nfo 并清理空季夹
    if str(task_row.get("media_type") or "") == "tv" and task_row.get("target_name"):
        old_stem = os.path.splitext(str(task_row["target_name"]))[0]
        if old_stem and (not new_ep_stems or old_stem not in new_ep_stems or (new_resolved and new_resolved != old_dir)):
            for season_dir in old_dir.glob("Season *"):
                if not season_dir.is_dir():
                    continue
                ep_nfo = season_dir / f"{old_stem}.nfo"
                if ep_nfo.is_file():
                    try:
                        ep_nfo.unlink()
                        nfo_removed += 1
                    except Exception:
                        pass
                ep_strm = season_dir / f"{old_stem}.strm"
                if ep_strm.is_file():
                    try:
                        ep_strm.unlink()
                        from . import strm
                        strm.record_strm_log("clean", old_dir.name, str(ep_strm), detail="洗版/1:1清理旧单集")
                    except Exception:
                        pass
                try:
                    if not any(season_dir.iterdir()):
                        season_dir.rmdir()
                except Exception:
                    pass
    elif str(task_row.get("media_type") or "") == "movie" and task_row.get("target_name"):
        old_stem = os.path.splitext(str(task_row["target_name"]))[0]
        if old_stem and (not new_ep_stems or old_stem not in new_ep_stems or (new_resolved and new_resolved != old_dir)):
            mv_strm = old_dir / f"{old_stem}.strm"
            if mv_strm.is_file():
                try:
                    mv_strm.unlink()
                    from . import strm
                    strm.record_strm_log("clean", old_dir.name, str(mv_strm), detail="电影洗版替换清理")
                except Exception:
                    pass

    # 2. 若旧目录与新目录不同，且已无任何有效任务引用该旧目录，则整目录清理
    if not new_resolved or new_resolved != old_dir:
        # 引用计数按任务所属工作区过滤，避免其他账号恰好同路径元数据目录时互相影响
        ref_aid = int(task_row.get("account_id") or 1)
        ref = db.query(
            "SELECT count(*) c FROM media_tasks WHERE id!=? AND account_id=? AND local_meta_dir=? "
            "AND status IN ('done','queued','running','staged')",
            (int(task_row["id"]), ref_aid, old_dir_raw),
            one=True,
        )
        if not ref or int(ref["c"] or 0) == 0:
            try:
                shutil.rmtree(old_dir, ignore_errors=True)
                dirs_removed += 1
            except Exception:
                pass

    return nfo_removed, dirs_removed


def cleanup_replaced_media_task(
    old_file_id: str,
    new_meta_dir: str = "",
    new_ep_stems: set[str] | None = None,
) -> dict:
    """洗版主动替换旧文件后，淘汰旧 file_id 的已完成任务并清理残留本地元数据。"""
    fid = str(old_file_id or "").strip()
    if not fid:
        return {"tasks_marked": 0, "nfo_removed": 0, "dirs_removed": 0}
    rows = [
        dict(r)
        for r in db.query(
            # 115 file_id 全局唯一，这里按 file_id 跨任务匹配即可定位被替换的旧任务
            "SELECT * FROM media_tasks WHERE task_kind='scrape' AND status='done' AND file_id=?",
            (fid,),
        )
    ]
    if not rows:
        return {"tasks_marked": 0, "nfo_removed": 0, "dirs_removed": 0}

    now = time.time()
    marked = 0
    nfo_rm = 0
    dir_rm = 0
    for r in rows:
        db.execute(
            "UPDATE media_tasks SET status='replaced', updated_at=? WHERE id=?",
            (now, r["id"]),
        )
        marked += 1
        nr, dr = _remove_task_meta_files(r, new_meta_dir=new_meta_dir, new_ep_stems=new_ep_stems)
        nfo_rm += nr
        dir_rm += dr
    return {"tasks_marked": marked, "nfo_removed": nfo_rm, "dirs_removed": dir_rm}


def _remove_single_episode_meta(old_dir: Path, ep_stem: str) -> int:
    """精确清理剧集单集对应的 `.nfo` 与 `.strm`，并顺手移除空季文件夹。"""
    removed = 0
    if not ep_stem or not old_dir.exists():
        return 0
    for season_dir in old_dir.glob("Season *"):
        if not season_dir.is_dir():
            continue
        ep_nfo = season_dir / f"{ep_stem}.nfo"
        if ep_nfo.is_file():
            try:
                ep_nfo.unlink()
                removed += 1
            except Exception:
                pass
        ep_strm = season_dir / f"{ep_stem}.strm"
        if ep_strm.is_file():
            try:
                ep_strm.unlink()
                from . import strm
                strm.record_strm_log("clean", old_dir.name, str(ep_strm), detail="1:1对账清理缺失单集")
            except Exception:
                pass
        try:
            if not any(season_dir.iterdir()):
                season_dir.rmdir()
        except Exception:
            pass
    return removed


def _row_in_scope(row: dict, scope_paths: set[str] | None) -> bool:
    if not scope_paths:
        return True
    candidates = [
        str(row.get("target_path") or "").strip().rstrip("/"),
        str(row.get("orig_path") or "").strip().rstrip("/"),
    ]
    for cp in candidates:
        if not cp:
            continue
        for sp in scope_paths:
            sp_clean = str(sp or "").strip().rstrip("/")
            if sp_clean and (cp == sp_clean or cp.startswith(sp_clean + "/")):
                return True
    return False


def gc_reconcile_live_files(
    live_file_ids: set[str],
    rule_ids: set[int],
    scope_paths: set[str] | None = None,
    account_id: int | None = None,
) -> dict:
    """以 115 目标目录当前存活文件为准做 1:1 严格对账（支持电影、单集级剧集清理与增量局部对账）。"""
    if not rule_ids:
        return {"tasks_marked": 0, "nfo_removed": 0, "dirs_removed": 0}
    from ...pan115 import manager as _pan_mgr
    aid = _pan_mgr.resolve_account_id(account_id)
    placeholders = ",".join("?" for _ in rule_ids)
    rows = [
        dict(r)
        for r in db.query(
            f"SELECT * FROM media_tasks WHERE account_id=? AND task_kind='scrape' AND status='done' AND rule_id IN ({placeholders})",
            (aid, *sorted(rule_ids)),
        )
    ]
    now = time.time()
    marked = 0
    nfo_rm = 0
    dir_rm = 0
    for r in rows:
        if not _row_in_scope(r, scope_paths):
            continue
        fid = str(r.get("file_id") or "").strip()
        try:
            pj = json.loads(r.get("parsed_json") or "{}")
            if not isinstance(pj, dict):
                pj = {}
        except Exception:
            pj = {}
        grp = pj.get("_grouped_items") or []

        if isinstance(grp, list) and len(grp) > 0:
            surviving = [gi for gi in grp if str(gi.get("file_id") or "") in live_file_ids]
            removed_items = [gi for gi in grp if str(gi.get("file_id") or "") not in live_file_ids]
            if not surviving and (not fid or fid not in live_file_ids):
                db.execute("UPDATE media_tasks SET status='replaced', updated_at=? WHERE id=?", (now, r["id"]))
                marked += 1
                nr, dr = _remove_task_meta_files(r)
                nfo_rm += nr
                dir_rm += dr
            elif removed_items and surviving:
                old_dir = _safe_meta_path(str(r.get("local_meta_dir") or ""), account_id=r.get("account_id"))
                if old_dir:
                    for ri in removed_items:
                        oname = str(ri.get("orig_name") or "")
                        stem = os.path.splitext(oname)[0]
                        if stem:
                            nfo_rm += _remove_single_episode_meta(old_dir, stem)
                pj["_grouped_items"] = surviving
                new_fid = fid if fid in live_file_ids else str(surviving[0].get("file_id") or fid)
                db.execute(
                    "UPDATE media_tasks SET file_id=?, parsed_json=?, updated_at=? WHERE id=?",
                    (new_fid, json.dumps(pj, ensure_ascii=False), now, r["id"]),
                )
            continue

        if not fid or fid in live_file_ids:
            continue
        db.execute("UPDATE media_tasks SET status='replaced', updated_at=? WHERE id=?", (now, r["id"]))
        marked += 1
        nr, dr = _remove_task_meta_files(r)
        nfo_rm += nr
        dir_rm += dr

    return {"tasks_marked": marked, "nfo_removed": nfo_rm, "dirs_removed": dir_rm}


def gc_orphan_local_metadata(live_file_ids: set[str], inplace_rule_ids: set[int], account_id: int | None = None) -> dict:
    """复用全量扫描得到的存活 file_id 集合，对账清理用户手动删改后遗留的孤儿本地元数据。"""
    return gc_reconcile_live_files(live_file_ids, inplace_rule_ids, scope_paths=None, account_id=account_id)


async def reconcile_after_scrape(mw, rules: list[dict], items: list[dict], scan_stats: dict, scan_paths, account_id: int | None = None) -> bool:
    """刮削扫描完成后执行 1:1 孤儿元数据对账（全量含非原地目标库，增量仅限成功扫描的子路径）。"""
    import asyncio
    from ...core import logstream
    from . import scanner

    ok_rids = set(scan_stats.get("scanned_ok_rules") or set())
    if not ok_rids:
        return False
    live_ids = set(scan_stats.get("scanned_live_ids") or set()) | {
        str(it["file_id"]) for it in items if it.get("file_id")
    }
    scope_paths = set(scan_stats.get("scanned_ok_paths") or set()) if scan_paths else None
    if not scan_paths:
        extra_live, reconciled_rids = await mw.client.run_pan_thread(scanner._collect_target_live_ids_sync, rules, ok_rids)
        live_ids |= extra_live
    else:
        reconciled_rids = {
            int(r["id"]) for r in rules
            if int(r["id"]) in ok_rids and (str(r.get("target_dir") or r["source_dir"]).rstrip("/") == str(r["source_dir"]).rstrip("/"))
        }
    if not reconciled_rids:
        return False
    gc_res = await asyncio.to_thread(gc_reconcile_live_files, live_ids, reconciled_rids, scope_paths, account_id)
    if gc_res["tasks_marked"] > 0 or gc_res["nfo_removed"] > 0 or gc_res["dirs_removed"] > 0:
        logstream.info(
            "scrape",
            f"🧹 已 1:1 对账清理 {gc_res['tasks_marked']} 条已删改旧记录"
            f"（移除 {gc_res['nfo_removed']} 份旧 NFO/STRM、{gc_res['dirs_removed']} 个旧元数据目录）",
        )
        return True
    return False
