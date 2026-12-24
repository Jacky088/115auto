"""目录树遍历与基于扫描索引的重复文件 SQL 分组子模块。"""
from __future__ import annotations

from collections import deque

from .. import database as db
from ..core import logstream

_SKIP_DIR_NAMES = {"@eadir", ".ds_store", "__macosx", "_待清理旧版", "_待清理重复", "bdmv", "certificate", "video_ts"}


def _si():
    """延迟获取 scan_index 门面，避免循环导入并确保单测 patch 生效。"""
    from . import scan_index
    return scan_index


def walk_files(root_cid: int, root_path: str, include_subdirs: bool = True,
               max_depth: int = 8, ctx=None,
               collect: bool = True) -> tuple[list[dict], int]:
    """遍历目录下的文件条目，返回 (文件清单, 是否因预算截断)。

    文件项：{file_id, file_name, file_path, sha1, size, uptime}。
    """
    si = _si()
    root = "/" + str(root_path or "").strip("/")
    files: list[dict] = []
    queue: deque[tuple[int, str, int]] = deque([(int(root_cid), root, 0)])
    truncated = 0
    while queue:
        if ctx is not None:
            if not ctx.can_continue():
                truncated = 1
                break
            if not ctx.begin_dir():
                truncated = 1
                break
            ctx.set_phase("scanning", f"正在扫描 {queue[0][1]}")
        cid, cur_path, depth = queue.popleft()
        try:
            entries = si.list_dir_cached(cid, cur_path, ctx)
        except si.ScanCancelled:
            raise
        except Exception as e:
            if si.client._hits_risk_keyword(str(e).lower()):
                raise
            logstream.warn("scan", f"扫描目录 {cur_path} 失败: {e}")
            truncated = 1  # 有目录失败：按部分结果返回，提示用户可续扫
            continue
        for e in entries:
            name = str(e.get("name") or "").strip()
            if not name:
                continue
            if e.get("is_dir"):
                if not include_subdirs or depth >= max_depth:
                    continue
                if name.lower() in _SKIP_DIR_NAMES:
                    continue
                try:
                    sub_cid = int(str(e["id"]))
                except (TypeError, ValueError):
                    continue
                queue.append((sub_cid, f"{cur_path.rstrip('/')}/{name}", depth + 1))
                continue
            if collect:
                files.append({
                    "file_id": str(e.get("id") or ""),
                    "file_name": name,
                    "file_path": f"{cur_path.rstrip('/')}/{name}",
                    "sha1": str(e.get("sha1") or "").strip(),
                    "size": int(e.get("size") or 0),
                    "uptime": float(e.get("uptime") or 0),
                })
    return files, truncated


def walk_media_tree(root_cid: int, root_path: str, max_depth: int = 4,
                    ctx=None) -> dict:
    """与 client.walk_media_tree 同结构，但目录列表走扫描索引（BDMV 原盘整体保护不变）。"""
    si = _si()
    norm_root = "/" + str(root_path or "").strip("/")
    queue_dirs: deque[tuple[int, str, list[str], int]] = deque(
        [(int(root_cid), norm_root, [], 0)])
    files_out: list[dict] = []
    bdmv_out: list[dict] = []
    dirs_out: list[dict] = []
    truncated = False

    while queue_dirs:
        if ctx is not None:
            if not ctx.can_continue() or not ctx.begin_dir():
                truncated = True
                break
            ctx.set_phase("scanning", f"正在扫描 {queue_dirs[0][1]}")
        cur_cid, cur_path, rel_parents, depth = queue_dirs.popleft()
        if depth > max_depth:
            continue
        try:
            entries = si.list_dir_cached(cur_cid, cur_path, ctx)
        except si.ScanCancelled:
            raise
        except Exception as e:
            if si.client._hits_risk_keyword(str(e).lower()):
                raise
            logstream.warn("scan", f"扫描媒体目录 {cur_path} 失败: {e}")
            truncated = True
            continue
        dir_names_lower = {str(e.get("name") or "").lower() for e in entries if e.get("is_dir")}
        if depth > 0 and ("bdmv" in dir_names_lower or "certificate" in dir_names_lower
                          or "video_ts" in dir_names_lower):
            bdmv_out.append({
                "id": str(cur_cid),
                "name": rel_parents[-1],
                "path": cur_path,
                "parent_dirs": rel_parents[:-1],
                "parent_cid": "",
                "is_bdmv": True,
            })
            continue

        sibling_names = [e["name"] for e in entries if not e.get("is_dir")]
        sibling_file_entries = [x for x in entries if not x.get("is_dir")]
        for e in entries:
            if e.get("is_dir"):
                if str(e["name"]).lower() in _SKIP_DIR_NAMES:
                    continue
                sub_path = f"{cur_path.rstrip('/')}/{e['name']}"
                dirs_out.append({
                    "id": str(e["id"]),
                    "name": e["name"],
                    "path": sub_path,
                    "parent_cid": str(cur_cid),
                    "depth": depth + 1,
                })
                if depth + 1 <= max_depth:
                    try:
                        sub_cid = int(str(e["id"]))
                    except (TypeError, ValueError):
                        sub_cid = 0
                    if sub_cid:
                        queue_dirs.append((sub_cid, sub_path,
                                           rel_parents + [e["name"]], depth + 1))
            else:
                files_out.append({
                    "id": str(e["id"]),
                    "name": e["name"],
                    "size": int(e.get("size") or 0),
                    "sha1": e.get("sha1") or "",
                    "pick_code": str(e.get("pick_code") or ""),
                    "uptime": float(e.get("uptime") or 0),
                    "parent_cid": str(cur_cid),
                    "dir_path": cur_path,
                    "parent_dirs": list(rel_parents),
                    "sibling_names": sibling_names,
                    "sibling_entries": sibling_file_entries,
                })
        if ctx is not None:
            ctx.add_files(len(sibling_file_entries))

    dir_parent_map = {d["path"]: d["parent_cid"] for d in dirs_out}
    for b in bdmv_out:
        b["parent_cid"] = dir_parent_map.get(b["path"], "")

    return {"files": files_out, "bdmv_dirs": bdmv_out, "dirs": dirs_out, "truncated": truncated}


def _escape_like(s: str) -> str:
    return str(s or "").replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _path_clause(prefix: str, include_subdirs: bool = True) -> tuple[str, tuple]:
    prefix = "/" + str(prefix or "").strip("/")
    if prefix == "/":
        return "1=1", ()
    esc = _escape_like(prefix)
    if include_subdirs:
        return "(path=? OR path LIKE ? ESCAPE '\\')", (prefix, esc + "/%")
    # 仅当前层：/媒体库/a.mkv 命中，/媒体库/子目录/a.mkv 不命中
    return "(path=? OR (path LIKE ? ESCAPE '\\' AND path NOT LIKE ? ESCAPE '\\'))", \
        (prefix, esc + "/%", esc + "/%/%")


def dedupe_groups(root_path: str, min_bytes: int = 0, include_subdirs: bool = True,
                  max_groups: int = 2000, max_items: int = 500) -> list[dict]:
    """在索引里按 sha1 分组找重复（仅同 sha1 且非空参与），不把全盘文件读进内存。"""
    from ..pan115 import manager as _pan_mgr
    from . import dedupe_worker
    aid = _pan_mgr.resolve_account_id(None)
    clause, params = _path_clause(root_path, include_subdirs)
    rows = db.query(
        f"SELECT sha1, COUNT(*) c, MIN(size) msize FROM scan_entries "
        f"WHERE account_id=? AND is_dir=0 AND gone_at IS NULL AND sha1!='' AND size>=? AND {clause} "
        f"GROUP BY sha1 HAVING c>1 ORDER BY (msize*(c-1)) DESC LIMIT ?",
        (aid, int(min_bytes), *params, int(max_groups)))
    raw_groups: list[dict] = []
    all_fids: list[str] = []
    for r in rows:
        items = db.query(
            f"SELECT file_id,name,path,size,sha1,uptime FROM scan_entries "
            f"WHERE account_id=? AND is_dir=0 AND gone_at IS NULL AND sha1=? AND size>=? AND {clause} "
            f"ORDER BY path ASC, file_id ASC LIMIT ?",
            (aid, r["sha1"], int(min_bytes), *params, int(max_items)))
        if len(items) < 2:
            continue
        group_items = [{
            "file_id": it["file_id"],
            "file_name": it["name"],
            "file_path": it["path"],
            "sha1": it["sha1"] or "",
            "size": int(it["size"] or 0),
            "uptime": float(it["uptime"] or 0),
        } for it in items]
        all_fids.extend(it["file_id"] for it in group_items if it["file_id"])
        size = int(r["msize"] or 0)
        raw_groups.append({
            "sha1": r["sha1"],
            "size": size,
            "freeable": size * (int(r["c"]) - 1),
            "items": group_items,
        })
    organized_fids = dedupe_worker.load_organized_file_ids(all_fids, account_id=aid)
    groups: list[dict] = []
    for g in raw_groups:
        sorted_items = dedupe_worker.prioritize_group_items(g["items"], organized_fids)
        g["items"] = sorted_items
        g["keep_id"] = sorted_items[0]["file_id"]
        groups.append(g)
    return groups


def dedupe_subtree_stats(root_path: str, min_bytes: int = 0,
                         include_subdirs: bool = True) -> dict:
    from ..pan115 import manager as _pan_mgr
    aid = _pan_mgr.resolve_account_id(None)
    clause, params = _path_clause(root_path, include_subdirs)
    row = db.query(
        f"SELECT COUNT(*) c, "
        f"SUM(CASE WHEN sha1='' THEN 1 ELSE 0 END) no_sha1, "
        f"SUM(CASE WHEN sha1!='' AND size<? THEN 1 ELSE 0 END) small "
        f"FROM scan_entries WHERE account_id=? AND is_dir=0 AND gone_at IS NULL AND {clause}",
        (int(min_bytes), aid, *params), one=True)
    return {
        "scanned": int(row["c"] or 0),
        "no_sha1": int(row["no_sha1"] or 0),
        "small_skipped": int(row["small"] or 0),
    }
