"""历史成功转存/云下载记录的落盘条目（dest_ids/dest_cid）补全。

旧版本成功记录、或云下载任务未返回 file_id 时，transfers.dest_ids 为空，
自动归档「转存分类联动」无法把这些记录对应的文件反查到分类。
本模块按记录标题/磁力 dn 名在目标目录（target_dir）的顶层条目中保守匹配，
命中唯一最相似条目时回填 dest_ids 与 dest_cid。
"""
from __future__ import annotations

import json
import re
import time
from urllib.parse import unquote

from ... import database as db
from ...core import logstream
from ...core.dest_match import pick_dest_entry
from ...pan115 import client as pan
from ...pan115 import manager as pan_mgr
from .auto_move_category import norm_move_dir


def _row_names(row: dict) -> list[str]:
    names = [str(row.get("title") or "")]
    url = str(row.get("share_url") or "")
    if url:
        m = re.search(r"[?&]dn=([^&]+)", url)
        if not m:
            m = re.search(r"[?&]dn=([^&]+)", unquote(url))
        if m:
            names.append(unquote(m.group(1)).strip())
    return [n for n in names if n]


def backfill_dest_ids(aid: int, limit: int = 200) -> dict:
    """扫描成功但无落盘条目的记录，按目标目录条目两趟匹配回填（先精确 100 分，再模糊）。"""
    aid = pan_mgr.resolve_account_id(aid)
    with pan_mgr.account_scope(aid):
        return _backfill_dest_ids_inner(aid, limit)


def _backfill_dest_ids_inner(aid: int, limit: int = 200) -> dict:
    if pan.risk_cooldown_remaining(aid) > 0:
        return {"scanned": 0, "updated": 0, "unmatched": 0, "dirs": 0, "errors": 0,
                "msg": "当前处于 115 风控冷却中，请稍后再试"}
    rows = [dict(r) for r in db.query(
        "SELECT id, kind, share_code, share_url, title, target_dir, dest_cid FROM transfers"
        " WHERE account_id=? AND status='success' AND COALESCE(dest_ids,'')=''"
        " ORDER BY id DESC LIMIT ?", (int(aid), int(limit)))]
    stats = {"scanned": len(rows), "updated": 0, "unmatched": 0, "dirs": 0, "errors": 0}
    if not rows:
        return stats
    claimed_fids: set[str] = set()
    for er in db.query(
        "SELECT dest_ids FROM transfers WHERE account_id=? AND status='success' AND COALESCE(dest_ids,'')<>''",
        (int(aid),),
    ):
        try:
            vals = json.loads(er["dest_ids"] or "[]")
            if isinstance(vals, list):
                claimed_fids.update(str(v).strip() for v in vals if str(v).strip())
        except (TypeError, ValueError):
            pass
    by_dir: dict[str, list[dict]] = {}
    for r in rows:
        td = norm_move_dir(str(r.get("target_dir") or ""))
        if td:
            by_dir.setdefault(td, []).append(r)
        else:
            stats["unmatched"] += 1
    for target_dir, group in by_dir.items():
        if pan.risk_cooldown_remaining(aid) > 0:
            stats["unmatched"] += len(group)
            break
        try:
            cid = int(pan.resolve_dir_cid(target_dir) or 0)
        except Exception as e:
            cid = 0
            logstream.warn("transfer", f"补全落盘记录：解析目录 {target_dir} 失败: {e}")
            if pan._hits_risk_keyword(str(e).lower()):
                stats["unmatched"] += len(group)
                stats["errors"] += 1
                break
        if not cid:
            stats["unmatched"] += len(group)
            stats["errors"] += 1
            continue
        try:
            entries = pan.list_entries(cid, limit=2000)
        except Exception as e:
            stats["unmatched"] += len(group)
            stats["errors"] += 1
            logstream.warn("transfer", f"补全落盘记录：列举目录 {target_dir} 失败: {e}")
            if pan._hits_risk_keyword(str(e).lower()):
                break
            continue
        if len(entries) >= 2000:
            logstream.warn("transfer", f"补全落盘记录：目录 {target_dir} 条目达到 2000 上限，可能存在未匹配条目")
        stats["dirs"] += 1
        avail_entries = [e for e in entries if str(e.get("id") or "").strip() not in claimed_fids]
        # 第一趟仅接受高置信度精确匹配（score>=95），防止较新记录模糊匹配抢走旧记录的精确文件
        pending_fuzzy: list[dict] = []
        matched_map: dict[int, dict] = {}
        from ...core.dest_match import best_score
        for r in group:
            names = _row_names(r)
            scored = [(best_score(str(e.get("name") or ""), names), e) for e in avail_entries]
            scored = [(s, e) for s, e in scored if s >= 95 and e.get("id")]
            scored.sort(key=lambda x: -x[0])
            if scored and (len(scored) == 1 or scored[0][0] > scored[1][0]):
                entry = scored[0][1]
                fid = str(entry["id"])
                matched_map[r["id"]] = (r, fid)
                avail_entries = [e for e in avail_entries if str(e.get("id") or "").strip() != fid]
            else:
                pending_fuzzy.append(r)
        for r in pending_fuzzy:
            entry = pick_dest_entry(avail_entries, _row_names(r))
            if not entry or not entry.get("id"):
                stats["unmatched"] += 1
                continue
            fid = str(entry["id"])
            matched_map[r["id"]] = (r, fid)
            avail_entries = [e for e in avail_entries if str(e.get("id") or "").strip() != fid]
        for r_item, fid in matched_map.values():
            n = db.execute(
                "UPDATE transfers SET dest_ids=?, dest_cid=CASE WHEN COALESCE(dest_cid,0)>0 THEN dest_cid ELSE ? END"
                " WHERE id=? AND account_id=? AND COALESCE(dest_ids,'')=''",
                (json.dumps([fid], ensure_ascii=False), int(cid), r_item["id"], int(aid)))
            if n:
                stats["updated"] += 1
                claimed_fids.add(fid)
            else:
                stats["unmatched"] += 1
        time.sleep(0.3 * pan.pace_factor(account_id=aid))
    return stats


__all__ = ["backfill_dest_ids"]
