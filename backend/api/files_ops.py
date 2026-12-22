"""网盘文件写操作（新建/重命名/删除/移动/复制）与回收站路由子模块。"""
from __future__ import annotations

import html
import json
import time

from fastapi import APIRouter, Depends, HTTPException, Query

from ..pan115 import client as pan, manager as pan_mgr
from .deps import require_user

router = APIRouter()

_ALLOWED_CONFLICT_POLICIES = frozenset({"keep_both", "merge", "replace"})


def _touch_scan_cids(cids: list[int], aid: int) -> None:
    try:
        from ..worker import scan_index
        scan_index.mark_dirty_for_cids(cids, account_id=aid)
    except Exception:
        pass


def _touch_scan_entries(file_ids: list[str], aid: int, include_subtree: bool = False) -> None:
    try:
        from ..worker import scan_index
        scan_index.mark_dirty_for_file_ids(file_ids, account_id=aid, include_subtree=include_subtree)
    except Exception:
        pass


def _verify_target_and_ancestors(f, client, ids: list[str], target: int, action_label: str) -> None:
    """校验目标目录存在且并非源目录本身或其子孙目录（防止孤儿节点与循环移动）。"""
    if str(target) in ids:
        raise HTTPException(400, f"不能将目录{action_label}到其自身内部")
    if target <= 0:
        return
    try:
        raw = pan.read_call(client.fs_category_get, {"cid": target})
    except Exception as e:
        clean_err = pan.Pan115Error._scrub(str(e))
        pan.note_115_error(clean_err)
        raise HTTPException(400, f"校验目标目录失败: {clean_err[:150]}")
    checked = f._check_category_resp(raw, "校验目标目录")
    info = checked.get("data") if isinstance(checked.get("data"), dict) else checked
    ancestors = {str(target)}
    for p in (info.get("paths") or []):
        if isinstance(p, dict):
            pid = p.get("file_id") if p.get("file_id") is not None else p.get("cid")
            if pid not in (None, "", 0, "0"):
                ancestors.add(str(f._int(pid, 0)))
    hit = next((sid for sid in ids if sid in ancestors), None)
    if hit:
        raise HTTPException(400, f"不能将目录{action_label}到其自身或其子目录内部")


def _f():
    """延迟获取 api.files 门面，共享缓存与测试 patch 钩子。"""
    from . import files
    return files


@router.get("/name")
async def get_item_name(
    cid: int = Query(..., ge=0),
    _=Depends(require_user),
):
    """按 ID 轻量查询单个目录/文件名称（走 fs_file_skim，不统计目录大小，带 5 分钟缓存）。"""
    return await pan.run_pan_thread(_get_item_name_sync, cid)


def _get_item_name_sync(cid: int):
    f = _f()
    if cid == 0:
        return {"cid": "0", "name": "根目录", "cached": True}
    now = time.monotonic()
    nkey = (pan_mgr.resolve_account_id(None), cid)
    with f._stat_cache_lock:
        hit = f._name_cache.get(nkey)
        if hit and hit[0] > now:
            return {"cid": str(cid), "name": hit[1], "cached": True}

    client = f._client()
    resp = f._call_read("查询名称", client.fs_file_skim, cid)
    rows = resp.get("data")
    name = ""
    if isinstance(rows, list) and rows and isinstance(rows[0], dict):
        name = html.unescape(str(rows[0].get("file_name") or rows[0].get("fn") or rows[0].get("n") or "")).strip()
    elif isinstance(rows, dict):
        name = html.unescape(str(rows.get("file_name") or rows.get("fn") or rows.get("n") or "")).strip()
    with f._stat_cache_lock:
        if len(f._name_cache) >= f._STAT_MAX_ENTRIES:
            oldest_cid = min(f._name_cache, key=lambda k: f._name_cache[k][0])
            f._name_cache.pop(oldest_cid, None)
        if name:
            f._name_cache[nkey] = (time.monotonic() + f._STAT_TTL, name)
    return {"cid": str(cid), "name": name, "cached": False}


@router.post("/mkdir")
async def mkdir(body: dict, _=Depends(require_user)):
    """新建目录。body: {pid, name}"""
    return await pan.run_pan_thread(_mkdir_sync, body)


def _guard_exclusive_write(aid: int) -> None:
    """后台独占任务运行中时拒绝网盘写操作，防止交错写入引发目录错乱与风控。"""
    from ..core import transfer_gate
    if transfer_gate.is_exclusive_busy(account_id=aid):
        raise HTTPException(
            409,
            f"当前有后台任务（{transfer_gate.get_active_mode_label(account_id=aid)}）执行中，请结束后再操作网盘文件",
        )


def _mkdir_sync(body: dict):
    f = _f()
    aid = pan_mgr.resolve_account_id(None)
    _guard_exclusive_write(aid)
    client = f._client()
    name = f._validate_entry_name(body.get("name"), "目录名")
    pid = f._target(body, key="pid", allow_missing=True)
    resp = f._call("新建目录", client.fs_mkdir, {"cname": name, "pid": pid})
    pan.clear_dir_cache(aid)
    f._clear_stat_cache(aid)
    _touch_scan_cids([pid], aid)
    raw_data = resp.get("data")
    data = raw_data if isinstance(raw_data, dict) else {}
    cid = data.get("file_id") or data.get("cid") or data.get("fid") or resp.get("cid")
    return {"ok": True, "cid": cid, "name": name}


@router.post("/rename")
async def rename(body: dict, _=Depends(require_user)):
    """重命名。body: {id, name}"""
    return await pan.run_pan_thread(_rename_sync, body)


def _rename_sync(body: dict):
    f = _f()
    aid = pan_mgr.resolve_account_id(None)
    _guard_exclusive_write(aid)
    client = f._client()
    fid = f._validate_entry_id(body.get("id"), "文件 ID")
    name = f._validate_entry_name(body.get("name"), "文件名")
    f._call("重命名", client.fs_rename, (fid, name))
    pan.clear_dir_cache(aid)
    f._clear_stat_cache(aid)
    _touch_scan_entries([fid], aid, include_subtree=True)
    return {"ok": True}


@router.post("/delete")
async def delete(body: dict, _=Depends(require_user)):
    """删除（进回收站）。body: {ids: [...]}"""
    return await pan.run_pan_thread(_delete_sync, body)


def _delete_sync(body: dict):
    f = _f()
    aid = pan_mgr.resolve_account_id(None)
    _guard_exclusive_write(aid)
    client = f._client()
    ids = f._ids(body)
    try:
        f._call_chunked("删除", client.fs_delete, ids)
    finally:
        pan.clear_dir_cache(aid)
        f._clear_stat_cache(aid)
        _touch_scan_entries(ids, aid, include_subtree=True)
    return {"ok": True, "count": len(ids)}


@router.post("/move")
async def move(body: dict, _=Depends(require_user)):
    """移动到目录。body: {ids: [...], target_cid, conflict_policy?: 'keep_both'|'merge'|'replace'}"""
    return await pan.run_pan_thread(_move_sync, body)


def _move_sync(body: dict):
    f = _f()
    aid = pan_mgr.resolve_account_id(None)
    _guard_exclusive_write(aid)
    client = f._client()
    ids, target = f._ids(body), f._target(body)
    policy = str(body.get("conflict_policy") or "keep_both").strip().lower()
    if policy not in _ALLOWED_CONFLICT_POLICIES:
        raise HTTPException(400, "conflict_policy 仅支持 keep_both / merge / replace")
    _verify_target_and_ancestors(f, client, ids, target, "移动")

    def _build_move_payload(chunk: list[str]) -> dict:
        pl = {f"fid[{idx}]": fid for idx, fid in enumerate(chunk)}
        pl["pid"] = target
        pl["conflict_policy"] = json.dumps({fid: {"action": policy} for fid in chunk})
        return pl

    try:
        f._call_chunked("移动", client.fs_move, ids, payload_builder=_build_move_payload)
    finally:
        pan.clear_dir_cache(aid)
        f._clear_stat_cache(aid)
        _touch_scan_entries(ids, aid, include_subtree=True)
        _touch_scan_cids([target], aid)
    return {"ok": True, "count": len(ids)}


@router.post("/copy")
async def copy_files(body: dict, _=Depends(require_user)):
    """复制到目录。body: {ids: [...], target_cid}"""
    return await pan.run_pan_thread(_copy_files_sync, body)


def _copy_files_sync(body: dict):
    f = _f()
    aid = pan_mgr.resolve_account_id(None)
    _guard_exclusive_write(aid)
    client = f._client()
    ids, target = f._ids(body), f._target(body)
    _verify_target_and_ancestors(f, client, ids, target, "复制")
    try:
        f._call_chunked("复制", client.fs_copy, ids, pid=target)
    finally:
        pan.clear_dir_cache(aid)
        f._clear_stat_cache(aid)
        _touch_scan_entries(ids, aid)
        _touch_scan_cids([target], aid)
    return {"ok": True, "count": len(ids)}


def _rb_item(it: dict) -> dict:
    """统一回收站条目结构。"""
    f = _f()
    is_dir = (str(it.get("type") or "") == "2"
              or str(it.get("ico") or "").lower() == "folder"
              or it.get("fc") in (0, "0"))
    return {
        "id": str(it.get("id") or it.get("rid") or ""),
        "name": html.unescape(str(it.get("file_name") or it.get("fn") or it.get("n") or "")).strip(),
        "is_dir": is_dir,
        "size": f._int(it.get("file_size") or it.get("fs") or it.get("s"), 0),
        "dtime": f._int(it.get("dtime") or it.get("delete_time") or it.get("t"), 0),
        "parent_name": html.unescape(str(it.get("parent_name") or "")).strip(),
        "parent_id": str(it.get("cid") if it.get("cid") is not None else ""),
    }


@router.get("/recyclebin")
async def list_recyclebin(
    page: int = Query(1, ge=1),
    size: int = Query(50, ge=1, le=200),
    _=Depends(require_user),
):
    """分页查看 115 回收站（按删除时间倒序，只读不触发清空）。"""
    return await pan.run_pan_thread(_list_recyclebin_sync, page, size)


def _list_recyclebin_sync(page: int, size: int):
    f = _f()
    client = f._client()
    resp = f._call_read(
        "读取回收站",
        client.recyclebin_list,
        {"limit": size, "offset": (page - 1) * size, "o": "dtime", "asc": 0},
    )
    raw = resp.get("data")
    if isinstance(raw, dict):
        rows = list(raw.values())
    elif isinstance(raw, list):
        rows = raw
    else:
        rows = []
    items = [_rb_item(x) for x in rows if isinstance(x, dict)]
    items = [x for x in items if x["id"]][:size]
    return {"items": items, "total": f._int(resp.get("count"), len(items))}


@router.post("/recyclebin/revert")
async def revert_recyclebin(body: dict, _=Depends(require_user)):
    """从 115 回收站还原选中的条目回原目录。body: {ids: [...]}"""
    return await pan.run_pan_thread(_revert_recyclebin_sync, body)


def _revert_recyclebin_sync(body: dict):
    f = _f()
    aid = pan_mgr.resolve_account_id(None)
    _guard_exclusive_write(aid)
    client = f._client()
    ids = f._ids(body, max_items=100)
    try:
        f._call_chunked("还原文件", client.recyclebin_revert, ids)
    finally:
        pan.clear_dir_cache(aid)
        f._clear_stat_cache(aid)
        # 回收站还原的 ids 为 rid，无法从 scan_entries 反查，直接标脏当前工作区扫描索引
        try:
            from ..worker import scan_index
            scan_index.mark_all_dirty(account_id=aid)
        except Exception:
            pass
    return {"ok": True, "count": len(ids)}
