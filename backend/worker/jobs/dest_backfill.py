"""历史成功转存/云下载记录的落盘条目（dest_ids/dest_cid）补全。

旧版本成功记录、或云下载任务未返回 file_id 时，transfers.dest_ids 为空，
自动归档「转存分类联动」无法把这些记录对应的文件反查到分类。
本模块按记录标题/磁力 dn 名在目标目录（target_dir）的顶层条目中保守匹配，
命中唯一最相似条目时回填 dest_ids 与 dest_cid。
"""
from __future__ import annotations

import json
import re
from urllib.parse import unquote

from ... import database as db
from ...core import logstream
from ...core.dest_match import pick_dest_entry
from ...pan115 import client as pan
from ...pan115 import manager as pan_mgr


def _row_names(row: dict) -> list[str]:
    names = [str(row.get("title") or "")]
    url = str(row.get("share_url") or "")
    if url:
        m = re.search(r"dn=([^&]+)", unquote(url))
        if m:
            names.append(unquote(m.group(1)).strip())
    return [n for n in names if n]


def backfill_dest_ids(aid: int, limit: int = 200) -> dict:
    """扫描成功但无落盘条目的记录，按目标目录条目匹配回填。返回统计字典。"""
    aid = pan_mgr.resolve_account_id(aid)
    rows = [dict(r) for r in db.query(
        "SELECT id, kind, share_code, share_url, title, target_dir, dest_cid FROM transfers"
        " WHERE account_id=? AND status='success' AND COALESCE(dest_ids,'')=''"
        " ORDER BY id DESC LIMIT ?", (int(aid), int(limit)))]
    stats = {"scanned": len(rows), "updated": 0, "unmatched": 0, "dirs": 0, "errors": 0}
    if not rows:
        return stats
    by_dir: dict[str, list[dict]] = {}
    for r in rows:
        td = str(r.get("target_dir") or "").strip()
        if td:
            by_dir.setdefault(td, []).append(r)
        else:
            stats["unmatched"] += 1
    for target_dir, group in by_dir.items():
        try:
            cid = int(pan.resolve_dir_cid(target_dir) or 0)
        except Exception as e:
            cid = 0
            logstream.warn("transfer", f"补全落盘记录：解析目录 {target_dir} 失败: {e}")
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
            continue
        stats["dirs"] += 1
        for r in group:
            entry = pick_dest_entry(entries, _row_names(r))
            if not entry or not entry.get("id"):
                stats["unmatched"] += 1
                continue
            fid = str(entry["id"])
            n = db.execute(
                "UPDATE transfers SET dest_ids=?, dest_cid=CASE WHEN COALESCE(dest_cid,0)>0 THEN dest_cid ELSE ? END"
                " WHERE id=? AND account_id=? AND COALESCE(dest_ids,'')=''",
                (json.dumps([fid], ensure_ascii=False), int(cid), r["id"], int(aid)))
            if n:
                stats["updated"] += 1
            else:
                stats["unmatched"] += 1
    return stats


__all__ = ["backfill_dest_ids"]
