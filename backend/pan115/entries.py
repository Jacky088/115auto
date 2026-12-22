"""115 网盘条目检索、复制与批量重命名/移动/删除子模块。"""
from __future__ import annotations

import time

from . import manager as _mgr


def _pan():
    """延迟获取 pan115.client 门面，避免循环导入并确保单测 patch 生效。"""
    from . import client
    return client


def search_file(name: str, limit: int = 20) -> list[dict]:
    """按文件名全盘搜索，返回 [{id, name, parent}]（找回误落其他目录的文件用）。"""
    c = _pan()
    client = c._get_client()
    resp = c.pan_call(client.fs_search, {"search_value": name, "limit": limit})
    if not resp.get("state"):
        msg = str(resp.get("error") or resp.get("errno") or str(resp)[:200])
        c.note_115_error(msg)
        raise c.Pan115Error(f"搜索失败: {msg}")
    c.note_115_ok()
    out: list[dict] = []
    for f in (resp.get("data") or []):
        if not isinstance(f, dict):
            continue
        fname = c._file_name(f)
        fid = c._file_id(f)
        if not fname or not fid or c._is_dir_item(f):
            continue
        parent = f.get("pid") or f.get("parent_id") or ""
        out.append({"id": str(fid), "name": fname, "parent": str(parent)})
    return out


def copy_files_to(ids: list[str], cid: int) -> dict:
    """把文件复制到目标目录（115 服务端秒复制，不动原位置，按 30 项分批节流）。"""
    c = _pan()
    clean_ids = [str(i) for i in ids if i]
    if not clean_ids:
        return {"state": True}
    client = c._get_client()
    last_resp: dict = {"state": True}
    for i in range(0, len(clean_ids), 30):
        chunk = clean_ids[i:i + 30]
        if i > 0:
            time.sleep(0.4 * c.pace_factor())
        resp = c.pan_call(client.fs_copy, chunk, pid=cid)
        if not isinstance(resp, dict) or not resp.get("state"):
            errno = (resp.get("errno") or resp.get("errNo") or resp.get("code") or "") if isinstance(resp, dict) else ""
            msg = (resp.get("error", "") or resp.get("msg", "") or str(resp)[:200]) if isinstance(resp, dict) else str(resp)[:200]
            c.note_115_error(f"{msg} errno={errno}".strip() if errno else msg)
            raise c.Pan115Error(f"复制失败: {msg}")
        c.note_115_ok()
        last_resp = resp
    return last_resp


def list_file_names(cid: int, limit: int = 500) -> set[str]:
    """列出目录内的条目名集合（文件与目录，用于转存后反查确认）。"""
    c = _pan()
    client = c._get_client()
    names: set[str] = set()
    offset = 0
    while offset < limit:
        page_size = min(500, limit - offset)
        resp = c.pan_call(client.fs_files, {"cid": cid, "limit": page_size,
                                            "offset": offset, "o": "user_ptime", "asc": 0,
                                            "show_dir": 1})
        if not resp.get("state"):
            msg = f"列目录失败: {str(resp)[:200]}"
            c.note_115_error(msg)
            raise c.Pan115Error(msg)
        data = resp.get("data") or []
        for f in data:
            if not isinstance(f, dict):
                continue
            name = c._file_name(f)
            if name:
                names.add(name)
        if not data or len(data) < page_size:
            break
        try:
            count = int(resp.get("count") or 0)
        except (TypeError, ValueError):
            count = 0
        offset += len(data)
        if count and offset >= count:
            break
        if offset < limit:
            time.sleep(0.4 * c.pace_factor())
    return names


def _unwrap_write_resp(resp: dict, action_name: str) -> dict:
    """统一校验 115 写接口响应并在风控出错时记入退避。"""
    c = _pan()
    if not isinstance(resp, dict) or not resp.get("state"):
        errno = (resp.get("errno") or resp.get("errNo") or resp.get("code") or "") if isinstance(resp, dict) else ""
        msg = (resp.get("error") or resp.get("msg") or resp.get("message") or str(resp)[:200]) if isinstance(resp, dict) else str(resp)[:200]
        c.note_115_error(f"{msg} errno={errno}".strip() if errno else str(msg))
        raise c.Pan115Error(f"{action_name}被 115 拒绝: {msg}")
    c.note_115_ok()
    return resp


def _touch_scan_index(file_ids) -> None:
    """写操作后把受影响条目所在目录标记为脏，下次预览走增量重扫（失败静默）。"""
    try:
        from ..worker import scan_index
        scan_index.mark_dirty_for_file_ids([str(x) for x in file_ids if x])
    except Exception:
        pass


def _clear_all_file_caches() -> None:
    c = _pan()
    aid = _mgr.resolve_account_id(None)
    c.clear_dir_cache(aid)
    try:
        from ..api.files_common import _clear_stat_cache
        _clear_stat_cache(aid)
    except Exception:
        pass


def rename_entry(fid: str | int, new_name: str) -> None:
    """重命名单个文件或文件夹（经 pan_call 串行并清目录缓存）。"""
    c = _pan()
    client = c._get_client()
    name = (new_name or "").strip()
    if not name or len(name.encode("utf-8")) > 255:
        raise c.Pan115Error(f"目标文件名不合法或超长: {name[:60]}")
    try:
        resp = c.pan_call(client.fs_rename, (str(fid), name))
        _unwrap_write_resp(resp, "重命名")
        _clear_all_file_caches()
        _touch_scan_index([fid])
    except c.Pan115Error:
        raise
    except Exception as e:
        c.note_115_error(str(e))
        raise


def move_entries(fids: list[str], target_cid: int) -> None:
    """批量移动文件/文件夹到目标目录 cid（每批最多 30 个，串行节流）。"""
    c = _pan()
    ids = [str(i) for i in fids if i]
    if not ids:
        return
    client = c._get_client()
    try:
        for i in range(0, len(ids), 30):
            chunk = ids[i:i + 30]
            if i > 0:
                time.sleep(0.4 * c.pace_factor())
            try:
                resp = c.pan_call(client.fs_move, chunk, pid=int(target_cid))
                _unwrap_write_resp(resp, "移动")
            except c.Pan115Error:
                raise
            except Exception as e:
                c.note_115_error(str(e))
                raise
    finally:
        _clear_all_file_caches()
        _touch_scan_index(ids)
        try:
            from ..worker import scan_index
            scan_index.mark_dirty_for_cids([int(target_cid)])
        except Exception:
            pass


def delete_entries(fids: list[str]) -> None:
    """将指定文件/空目录移入 115 回收站（按 30 项分批节流，用于洗版清理旧版或清理空目录）。"""
    c = _pan()
    ids = [str(i) for i in fids if i]
    if not ids:
        return
    client = c._get_client()
    try:
        for i in range(0, len(ids), 30):
            chunk = ids[i:i + 30]
            if i > 0:
                time.sleep(0.4 * c.pace_factor())
            try:
                resp = c.pan_call(client.fs_delete, chunk)
                _unwrap_write_resp(resp, "移入回收站")
            except c.Pan115Error:
                raise
            except Exception as e:
                c.note_115_error(str(e))
                raise
    finally:
        _clear_all_file_caches()
        _touch_scan_index(ids)
