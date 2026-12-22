"""115 文件浏览器 API：查阅/按需统计目录大小/排序筛选/新建目录/重命名/删除/移动/复制。"""
import html
import time

from fastapi import APIRouter, Depends, HTTPException, Query

from ..pan115 import client as pan
from .deps import require_user
from .files_common import (  # noqa: F401
    _LIST_MAX_ENTRIES,
    _LIST_TTL,
    _SORT_FIELD_MAP,
    _STAT_MAX_ENTRIES,
    _STAT_MIN_GAP,
    _STAT_TTL,
    _breadcrumb,
    _call,
    _call_chunked,
    _call_impl,
    _call_read,
    _check,
    _check_category_resp,
    _check_cooldown,
    _clear_stat_cache,
    _client,
    _counts_cache,
    _get_counts_cache,
    _get_list_cache,
    _ids,
    _int,
    _item,
    _list_cache,
    _name,
    _name_cache,
    _numeric_id,
    _opt_int,
    _parse_items,
    _resp_err_msg,
    _set_counts_cache,
    _set_list_cache,
    _stat_cache,
    _stat_cache_lock,
    _stat_call_lock,
    _target,
    _validate_entry_id,
    _validate_entry_name,
)

router = APIRouter(prefix="/api/files")

_last_stat_at = 0.0


@router.get("/list")
async def list_files(
    cid: int = Query(0, ge=0),
    search: str = Query("", max_length=200),
    search_scope: str = Query("all"),
    sort: str = Query("name"),
    order: str = Query("asc"),
    file_type: int = Query(0, ge=0, le=7),
    page: int = Query(1, ge=1),
    size: int = Query(100, ge=1, le=500),
    fc: int | None = Query(None, ge=0),
    file_count: int | None = Query(None, ge=0),
    total_count: int | None = Query(None, ge=0),
    refresh: bool = Query(False),
    _=Depends(require_user),
):
    """列出目录内容（支持服务端排序、类型筛选、15 秒短缓存与当前目录/全盘搜索）。"""
    return await pan.run_pan_thread(
        _list_files_sync,
        cid=cid, search=search, search_scope=search_scope,
        sort=sort, order=order, file_type=file_type,
        page=page, size=size, fc=fc, file_count=file_count,
        total_count=total_count, refresh=refresh,
    )


def _list_files_sync(
    cid: int = 0,
    search: str = "",
    search_scope: str = "all",
    sort: str = "name",
    order: str = "asc",
    file_type: int = 0,
    page: int = 1,
    size: int = 100,
    fc: int | None = None,
    file_count: int | None = None,
    total_count: int | None = None,
    refresh: bool = False,
):
    order_col = _SORT_FIELD_MAP.get((sort or "").strip().lower(), "file_name")
    asc_flag = 0 if (order or "").strip().lower() == "desc" else 1
    scope = "dir" if (search_scope or "").strip().lower() == "dir" else "all"
    search = (search or "").strip()

    if not search:
        from ..pan115 import manager as _pan_mgr
        aid = _pan_mgr.resolve_account_id(None)
        lkey = (aid, cid, order_col, asc_flag, file_type, page, size)
        if not refresh:
            cached = _get_list_cache(lkey)
            if cached is not None:
                return cached
        client = _client()
        res = _list_files_uncached(
            client, cid, order_col, asc_flag, file_type, page, size,
            None if refresh else fc,
            None if refresh else file_count,
            None if refresh else total_count,
            refresh=refresh,
        )
        _set_list_cache(lkey, res)
        return res

    offset = (page - 1) * size
    if offset >= 10000:
        raise HTTPException(400, "115 搜索接口最多支持浏览前 10000 条结果，请缩小搜索关键词")
    client = _client()
    payload = {
        "search_value": search,
        "limit": min(size, 10000 - offset),
        "offset": offset,
        "o": order_col,
        "asc": asc_flag,
        "fc_mix": 0,
        "count_folders": 1,
    }
    if scope == "dir" and cid > 0:
        payload["cid"] = cid
    if file_type > 0:
        payload["type"] = file_type
    resp = _call_read("搜索", client.fs_search, payload)
    items = _parse_items(resp.get("data"))[:size]
    return {
        "items": items,
        "total": _int(resp.get("count"), len(items)),
        "folder_count": _opt_int(resp.get("folder_count")),
        "file_count": _opt_int(resp.get("file_count")),
        "cid": cid if scope == "dir" else -1,
        "path": [],
    }


def _list_files_uncached(
    client, cid: int, order_col: str, asc_flag: int, file_type: int,
    page: int, size: int, fc: int | None, file_count: int | None, total_count: int | None,
    refresh: bool = False,
) -> dict:
    """常规目录浏览（无缓存直查 115，含两阶段分页算法）。"""

    # 常规全目录/文件浏览（fc_mix=0 目录置顶模式）：
    # 115 的 fs_files 接口中，limit/offset 仅对文件生效，文件夹会作为置顶项全量返回。
    # 为保证单页展示条数严格不超过 size、且翻页无空页或错位，采用复合两阶段分页算法。
    cached_counts = None if refresh else _get_counts_cache(cid, file_type)
    if not refresh and fc is not None and file_count is not None:
        known_f = fc
        known_n = file_count
        known_tot = total_count if total_count is not None else (known_f + known_n)
    elif cached_counts:
        known_f, known_n, known_tot = cached_counts
    else:
        known_f, known_n, known_tot = None, None, None

    # 第一页或未掌握目录统计时：发起首轮读取并建立统计缓存
    if page == 1 or known_f is None:
        payload = {
            "cid": cid,
            "limit": size,
            "offset": 0,
            "o": order_col,
            "asc": asc_flag,
            "show_dir": 1,
            "fc_mix": 0,
            "custom_order": 1,
            "count_folders": 1,
        }
        if file_type > 0:
            payload["type"] = file_type
            payload["cur"] = 1
        resp = _call_read("读取目录", client.fs_files, payload)
        raw_items = _parse_items(resp.get("data"))
        folders = [x for x in raw_items if x["is_dir"]]
        files = [x for x in raw_items if not x["is_dir"]]

        resp_f = _opt_int(resp.get("folder_count"))
        cur_f = resp_f if resp_f is not None else len(folders)
        resp_tot = _opt_int(resp.get("count"))
        resp_n = _opt_int(resp.get("file_count"))
        if resp_n is not None:
            cur_n = resp_n
        elif resp_tot is not None:
            cur_n = max(len(files), resp_tot - cur_f)
        else:
            cur_n = len(files)
        cur_tot = resp_tot if resp_tot is not None else (cur_f + cur_n)
        _set_counts_cache(cid, cur_f, cur_n, cur_tot, file_type)

        if page == 1:
            folder_need = min(cur_f, size)
            file_need = max(0, size - folder_need)
            items = folders[:folder_need] + files[:file_need]
            return {
                "items": items,
                "total": cur_tot,
                "folder_count": _opt_int(resp.get("folder_count")),
                "file_count": _opt_int(resp.get("file_count")),
                "cid": cid,
                "path": _breadcrumb(resp, cid),
            }

        known_f, known_n, known_tot = cur_f, cur_n, cur_tot

    # page > 1 且已知目录与文件数：精确计算本页需跨越的文件夹与文件切片区间
    start = (page - 1) * size
    end = min(known_tot, page * size)
    if start >= known_tot:
        return {
            "items": [],
            "total": known_tot,
            "folder_count": known_f,
            "file_count": known_n,
            "cid": cid,
            "path": [],
        }

    f_start = max(0, min(known_f, start))
    f_end = max(0, min(known_f, end))
    f_need = f_end - f_start

    n_start = max(0, min(known_n, start - known_f))
    n_end = max(0, min(known_n, end - known_f))
    n_need = n_end - n_start

    if f_need == 0 and n_need <= 0:
        return {
            "items": [],
            "total": known_tot,
            "folder_count": known_f,
            "file_count": known_n,
            "cid": cid,
            "path": [],
        }

    if f_need == 0:
        # 纯文件页：明确 show_dir=0，传精准的文件 offset 与 limit，115 不会返回多余置顶文件夹
        payload = {
            "cid": cid,
            "limit": n_need,
            "offset": n_start,
            "o": order_col,
            "asc": asc_flag,
            "show_dir": 0,
            "fc_mix": 0,
            "custom_order": 1,
            "count_folders": 1,
        }
        if file_type > 0:
            payload["type"] = file_type
            payload["cur"] = 1
        resp = _call_read("读取目录", client.fs_files, payload)
        file_items = _parse_items(resp.get("data"))[:n_need]
        return {
            "items": file_items,
            "total": known_tot,
            "folder_count": known_f,
            "file_count": known_n,
            "cid": cid,
            "path": _breadcrumb(resp, cid),
        }

    # 跨文件夹页：show_dir=1 获取文件夹列表，并按文件偏移量获取文件
    payload = {
        "cid": cid,
        "limit": max(1, n_need),
        "offset": n_start,
        "o": order_col,
        "asc": asc_flag,
        "show_dir": 1,
        "fc_mix": 0,
        "custom_order": 1,
        "count_folders": 1,
    }
    if file_type > 0:
        payload["type"] = file_type
        payload["cur"] = 1
    resp = _call_read("读取目录", client.fs_files, payload)
    raw_items = _parse_items(resp.get("data"))
    folders = [x for x in raw_items if x["is_dir"]]
    files = [x for x in raw_items if not x["is_dir"]]
    items = folders[f_start:f_end] + files[:n_need]
    return {
        "items": items,
        "total": known_tot,
        "folder_count": known_f,
        "file_count": known_n,
        "cid": cid,
        "path": _breadcrumb(resp, cid),
    }


@router.get("/stat")
async def stat_dir(
    cid: int = Query(..., gt=0),
    refresh: bool = Query(False),
    _=Depends(require_user),
):
    """按需统计单个目录的总大小、文件数与子目录数（带 5 分钟缓存与轻量间隔节流）。"""
    return await pan.run_pan_thread(_stat_dir_sync, cid=cid, refresh=refresh)


def _stat_dir_sync(cid: int, refresh: bool = False):
    from ..pan115 import manager as _pan_mgr
    rt = _pan_mgr.get_runtime(None)
    skey = (rt.account_id, cid)
    now = time.monotonic()
    if not refresh:
        with _stat_cache_lock:
            hit = _stat_cache.get(skey)
            if hit and hit[0] > now:
                return {**hit[1], "cached": True}

    client = _client()
    _check_cooldown()
    with rt.stat_lock:
        # 复查缓存：防止同目录并发点击重复打 115
        now = time.monotonic()
        if not refresh:
            with _stat_cache_lock:
                hit = _stat_cache.get(skey)
                if hit and hit[0] > now:
                    return {**hit[1], "cached": True}
        base_last = max(rt.last_stat_at, _last_stat_at) if rt.account_id == _pan_mgr.default_account_id() else rt.last_stat_at
        wait = (base_last + (_STAT_MIN_GAP * pan.pace_factor())) - time.monotonic()
        if wait > 0:
            time.sleep(wait)
        try:
            resp = pan.read_call(client.fs_category_get, {"cid": cid})
        except Exception as e:
            clean_err = pan.Pan115Error._scrub(str(e))
            pan.note_115_error(clean_err)
            raise HTTPException(429 if _pan_mgr.hits_risk_keyword(clean_err.lower()) else 400,
                                f"统计目录失败: {clean_err[:150]}")
        finally:
            rt.last_stat_at = time.monotonic()

    checked = _check_category_resp(resp, "统计目录")
    info = checked.get("data") if isinstance(checked.get("data"), dict) else checked
    size_bytes = _int(info.get("size_byte") if info.get("size_byte") is not None else info.get("size"), 0)
    raw_size_text = str(info.get("size") or "").strip()

    # 从 paths 提取上级目录名与完整路径（搜索模式下可零额外请求补全上级名称与路径）
    parent_name = ""
    full_path = ""
    raw_paths = info.get("paths")
    if isinstance(raw_paths, list) and raw_paths:
        segs: list[str] = []
        last_id = 0
        last_name = ""
        for p in raw_paths:
            if not isinstance(p, dict):
                continue
            pid = _int(p.get("file_id") if p.get("file_id") is not None else p.get("cid"), 0)
            pname = html.unescape(str(p.get("file_name") or p.get("name") or "")).strip()
            last_id, last_name = pid, pname
            if pid != 0 and pname:
                segs.append(pname)
        parent_name = "根目录" if last_id == 0 else last_name
        item_name = html.unescape(str(info.get("file_name") or "")).strip()
        if item_name:
            full_path = "/" + "/".join([*segs, item_name])

    result = {
        "cid": str(cid),
        "size": size_bytes,
        "size_text": raw_size_text if not raw_size_text.isdigit() else "",
        "file_count": _int(info.get("count"), 0),
        "folder_count": _int(info.get("folder_count"), 0),
        "parent_name": parent_name,
        "full_path": full_path,
    }
    with _stat_cache_lock:
        if len(_stat_cache) >= _STAT_MAX_ENTRIES:
            oldest_cid = min(_stat_cache, key=lambda k: _stat_cache[k][0])
            _stat_cache.pop(oldest_cid, None)
        _stat_cache[skey] = (time.monotonic() + _STAT_TTL, result)
    return {**result, "cached": False}


from .files_ops import (  # noqa: E402, F401
    _rb_item,
    copy_files,
    delete,
    get_item_name,
    list_recyclebin,
    mkdir,
    move,
    rename,
    revert_recyclebin,
    router as _files_ops_router,
)

router.include_router(_files_ops_router)
