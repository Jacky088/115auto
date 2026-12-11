"""115 文件浏览器 API：查阅/按需统计目录大小/排序筛选/新建目录/重命名/删除/移动/复制。"""
import html
import re
import threading
import time

from fastapi import APIRouter, Depends, HTTPException, Query
from p115pickcode import to_id as _pickcode_to_id

from ..pan115 import client as pan, manager as pan_mgr
from .deps import require_user

router = APIRouter(prefix="/api/files")

# 允许的服务端排序字段（严格排除「按目录总大小排序」，115 列表接口本身不支持目录大小）
_SORT_FIELD_MAP = {
    "name": "file_name",
    "mtime": "user_utime",
    "ptime": "user_ptime",
}

# 按需目录统计缓存（fs_category_get）：单目录按需查 + 5 分钟缓存 + 轻量间隔节流，防止连点触发风控
_STAT_TTL = 300.0
_STAT_MAX_ENTRIES = 500
_STAT_MIN_GAP = 0.5
_LIST_TTL = 15.0
_LIST_MAX_ENTRIES = 200
_stat_cache_lock = threading.Lock()
_stat_cache: dict[int, tuple[float, dict]] = {}
_name_cache: dict[tuple[int, int], tuple[float, str]] = {}
_counts_cache: dict[tuple[int, int], tuple[float, int, int, int]] = {}  # (aid, cid) -> (expire_at, f_count, n_count, total)
_list_cache: dict[tuple, tuple[float, dict]] = {}
_stat_call_lock = threading.Lock()
_last_stat_at = 0.0


def _clear_stat_cache():
    with _stat_cache_lock:
        _stat_cache.clear()
        _name_cache.clear()
        _counts_cache.clear()
        _list_cache.clear()


def _get_counts_cache(cid: int) -> tuple[int, int, int] | None:
    key = (pan_mgr.resolve_account_id(None), cid)
    now = time.monotonic()
    with _stat_cache_lock:
        item = _counts_cache.get(key)
        if item and item[0] > now:
            return item[1], item[2], item[3]
    return None


def _set_counts_cache(cid: int, f_count: int, n_count: int, total: int):
    key = (pan_mgr.resolve_account_id(None), cid)
    with _stat_cache_lock:
        if len(_counts_cache) > _STAT_MAX_ENTRIES:
            _counts_cache.clear()
        _counts_cache[key] = (time.monotonic() + _STAT_TTL, f_count, n_count, total)


def _int(v, default: int = 0) -> int:
    if isinstance(v, bool):
        return default
    try:
        return int(v)
    except (TypeError, ValueError):
        return default


def _opt_int(v) -> int | None:
    if v is None or v == "" or isinstance(v, bool):
        return None
    try:
        return int(v)
    except (TypeError, ValueError):
        return None


def _numeric_id(f: dict, pick_code: str) -> int:
    """从 pick_code 离线解码数值 id（pick_code 本身编码了文件/目录 id）。

    某些接口形态（如 open 列表）的返回项不带 fid/file_id 数值字段，
    导航（fs_files 的 cid 参数）必须用数值 id，因此在这里解码还原。
    """
    if not pick_code:
        return 0
    try:
        return _pickcode_to_id(pick_code)
    except Exception:
        return 0


def _item(f: dict) -> dict:
    """统一列表项结构（兼容 115 网页接口、open 接口与搜索接口的字段名）。"""
    is_dir = (bool(f.get("is_dir")) or f.get("fc") in (0, "0")
              or f.get("fid") in (0, "0")
              or f.get("file_category") in (0, "0"))
    pick_code = f.get("pick_code") or f.get("pc") or ""
    # 网页接口的目录项通常只有 cid（没有 fid/file_id），缺了它前端无法进入子目录
    raw_id = f.get("fid") or f.get("file_id") or (f.get("cid") if is_dir else None)
    return {
        # 数值 id 优先（fid/file_id/cid），缺失时从 pick_code 解码还原，最后才兜底 pick_code 字符串
        "id": str(raw_id or _numeric_id(f, pick_code) or pick_code),
        "name": f.get("file_name") or f.get("fn") or f.get("n") or "",
        "is_dir": is_dir,
        "size": _int(f.get("file_size") or f.get("fs") or f.get("s")),
        "mtime": _int(f.get("update_time") or f.get("user_utime")
                      or f.get("user_ptime") or f.get("t")),
        "ctime": _int(f.get("user_ptime") or f.get("tp") or f.get("create_time")),
        "parent_id": str(f.get("pid") if f.get("pid") is not None
                         else f.get("parent_id") if f.get("parent_id") is not None
                         else f.get("cid") if f.get("cid") is not None else ""),
        "pick_code": f.get("pick_code") or f.get("pc") or "",
        "sha1": f.get("sha1") or f.get("sha") or "",
    }


def _name(p: dict) -> str:
    return p.get("name") or p.get("n") or p.get("file_name") or p.get("fn") or ""


def _parse_items(raw) -> list[dict]:
    """保留 115 服务端排序结果（fc_mix=0 已保证目录置顶），仅做字段归一。"""
    return [_item(f) for f in (raw or []) if isinstance(f, dict)]


def _breadcrumb(resp: dict, cid: int) -> list[dict]:
    """把 115 返回的 path 统一成「根目录 → 当前目录」的面包屑。

    兼容两种返回形态：
    - webapi fs_files: [["目录名", "cid"], ...]（根目录在前，末位通常是当前目录）
    - dict 形态: {"cid"/"file_id"/"fid"/"id", "pid"/"parent_id", "name"/"n"/...}
    id 解析不出来（或错位）的节点一律丢弃，避免前端出现「同名目录重复显示」
    和「点面包屑跳错目录」的问题。
    """
    if cid == 0:
        return [{"id": 0, "name": "根目录"}]

    nodes: list[dict] = []
    for p in (resp.get("path") or []):
        if isinstance(p, (list, tuple)) and len(p) >= 2:
            a, b = str(p[0] or ""), str(p[1] or "")
            # 两列里全数字的是 id、另一个是名称（不同接口顺序可能相反）
            if a.isdigit() and not b.isdigit():
                nodes.append({"id": _int(a), "pid": -1, "name": b})
            elif b.isdigit() and not a.isdigit():
                nodes.append({"id": _int(b), "pid": -1, "name": a})
            elif a.isdigit() and b.isdigit():
                nodes.append({"id": _int(a), "pid": -1, "name": b})
            else:
                continue
        elif isinstance(p, dict):
            if not any(k in p for k in ("cid", "file_id", "fid", "id")):
                continue  # 完全没有 id 字段，解析不出来，直接丢弃
            nodes.append({
                "id": _int(p.get("cid") or p.get("file_id") or p.get("fid")
                           or p.get("id") or 0),
                "pid": _int(p.get("pid") if p.get("pid") is not None else p.get("parent_id"), -1),
                "name": _name(p),
            })
    if not nodes:
        # 接口没给路径信息，交给前端沿用已知的目录名
        return []
    by_id = {str(n["id"]): n for n in nodes}

    # 1) 优先根据 pid 链回溯（仅 dict 形态带 pid），避免依赖接口返回顺序
    chain: list[dict] = []
    cur = str(cid)
    seen: set[str] = set()
    while cur not in seen:
        seen.add(cur)
        n = by_id.get(cur)
        if not n:
            break
        chain.append({"id": n["id"], "name": n["name"] or ("根目录" if n["id"] == 0 else str(n["id"]))})
        pid = n["pid"]
        if n["id"] == 0 or pid is None or pid < 0 or str(pid) == cur:
            break
        cur = str(pid)

    if chain and chain[-1]["id"] == 0 and len(chain) > 1:
        return list(reversed(chain))

    # 2) 按 115 返回顺序兜底（本来就是根目录 → 当前目录）
    ordered = list(nodes)
    if len(ordered) > 1 and ordered[-1]["id"] == 0 and ordered[0]["id"] != 0:
        ordered.reverse()  # 个别形态根目录在末位
    cleaned: list[dict] = []
    for n in ordered:
        if n["id"] == 0 and cleaned:
            continue  # 根目录（id=0）只允许出现在首位
        if cleaned and cleaned[-1]["id"] == n["id"]:
            continue  # 相邻重复节点去重
        cleaned.append({"id": n["id"], "name": n["name"] or ("根目录" if n["id"] == 0 else "")})
    if not cleaned:
        return []
    if cleaned[0]["id"] != 0:
        cleaned.insert(0, {"id": 0, "name": "根目录"})
    # 截断到当前目录；若当前目录不在列表里（或 id 解析失败被丢弃），
    # 原样返回祖先链，由前端用已知的目录名补上当前目录
    index = next((i for i, n in enumerate(cleaned) if str(n["id"]) == str(cid)), None)
    if index is not None:
        cleaned = cleaned[:index + 1]
    return cleaned


def _client():
    # pan.check_login 内部有 60s 缓存，连续翻目录不会重复请求 115
    st = pan.check_login()
    if st.get("ok") is False:
        raise HTTPException(400, "115 未登录或 Cookie 失效，请到「账号管理」重新扫码登录或导入 Cookie")
    try:
        return pan._get_client()
    except Exception as e:
        # 截断异常文本：p115client 异常可能内嵌请求参数，完整堆栈只进服务端日志
        raise HTTPException(400, f"115 客户端不可用: {pan.Pan115Error._scrub(str(e))[:150]}")


def _check_cooldown():
    rem = pan.risk_cooldown_remaining()
    if rem > 0:
        raise HTTPException(429, f"115 风控冷却中，请 {rem} 秒后再试")


def _resp_err_msg(resp: dict) -> tuple[str, str]:
    errno = resp.get("errno") or resp.get("errNo") or resp.get("code") or ""
    raw_msg = str(resp.get("error") or resp.get("message") or resp.get("msg") or str(resp)[:200])
    clean_msg = pan.Pan115Error._scrub(raw_msg)
    full_err = f"{clean_msg} errno={errno}".strip() if errno else clean_msg
    return clean_msg, full_err


def _check(resp, action: str) -> dict:
    if not isinstance(resp, dict):
        pan.note_115_error(f"{action}返回异常")
        raise HTTPException(400, f"{action}失败: 115 返回数据异常")
    if not resp.get("state"):
        msg, full_err = _resp_err_msg(resp)
        pan.note_115_error(full_err)
        raise HTTPException(400, f"{action}失败: {msg}")
    pan.note_115_ok()
    return resp


def _check_category_resp(resp, action: str) -> dict:
    """校验 fs_category_get 响应：115 /category/get 成功时默认不带 state 字段，失败才带 state=false 或 errno。"""
    if not isinstance(resp, dict) or not resp:
        pan.note_115_error(f"{action}返回异常")
        raise HTTPException(400, f"{action}失败: 115 返回数据异常")
    if resp.get("state") is False or resp.get("state") == 0 or _int(resp.get("errno"), 0) != 0:
        msg, full_err = _resp_err_msg(resp)
        pan.note_115_error(full_err)
        raise HTTPException(400, f"{action}失败: {msg}")
    pan.note_115_ok()
    return resp


def _call_impl(action: str, func, serialize: bool, *args, **kwargs) -> dict:
    """调用 115 接口并统一将网络/业务异常转成可读的 400 错误。
    读写操作均受风控冷却门禁保护；只读操作经 pan.read_call 共享轻量节流，不阻塞后台长任务锁。
    """
    _check_cooldown()
    max_retries = 1 if not serialize else 0
    for attempt in range(max_retries + 1):
        try:
            if serialize:
                resp = pan.pan_call(func, *args, **kwargs)
            else:
                resp = pan.read_call(func, *args, **kwargs)
            return _check(resp, action)
        except HTTPException:
            raise
        except Exception as e:
            clean_err = pan.Pan115Error._scrub(str(e))
            pan.note_115_error(clean_err)
            if attempt < max_retries and not serialize:
                time.sleep(0.5)
                continue
            raise HTTPException(400, f"{action}失败: {clean_err[:150]}")


def _call_chunked(action: str, func, ids: list[str], chunk_size: int = 30, **kwargs) -> dict:
    """批量写操作按每批 30 项分片串行提交，批间加入风控自适应间隔。"""
    last_resp: dict = {"state": True}
    for i in range(0, len(ids), chunk_size):
        chunk = ids[i:i + chunk_size]
        if i > 0:
            time.sleep(0.4 * pan.pace_factor())
        last_resp = _call(action, func, chunk, **kwargs)
    return last_resp


def _call(action: str, func, *args, **kwargs) -> dict:
    """写操作入口：经进程级串行队列门闸执行，避免与后台转存/整理并发撞车。"""
    return _call_impl(action, func, True, *args, **kwargs)


def _call_read(action: str, func, *args, **kwargs) -> dict:
    """只读浏览/搜索入口：直接放行不进后台串行锁，避免网盘文件读取被后台长任务堵死。"""
    return _call_impl(action, func, False, *args, **kwargs)


_VALID_ID_RE = re.compile(r"^[0-9A-Za-z]+$")


def _validate_entry_id(raw_id, label: str = "文件 ID") -> str:
    s = str(raw_id or "").strip()
    if not s or isinstance(raw_id, bool) or not _VALID_ID_RE.fullmatch(s):
        raise HTTPException(400, f"{label}格式不合法")
    if s == "0":
        raise HTTPException(400, "不允许直接操作根目录")
    return s


def _validate_entry_name(raw_name, label: str = "名称") -> str:
    name = raw_name.strip() if isinstance(raw_name, str) else ""
    if not name:
        raise HTTPException(400, f"{label}不能为空")
    if any(ch in name for ch in ("/", "\\", "\x00", "\r", "\n")):
        raise HTTPException(400, f"{label}不能包含 /、\\ 或换行等非法字符")
    if len(name.encode("utf-8")) > 255:
        raise HTTPException(400, f"{label}过长（UTF-8 编码不能超过 255 字节）")
    return name


def _ids(body: dict, max_items: int = 200) -> list[str]:
    raw = body.get("ids")
    if not isinstance(raw, list) or not raw:
        raise HTTPException(400, "未选择文件")
    ids = []
    for x in raw:
        s = _validate_entry_id(x)
        if s not in ids:
            ids.append(s)
    if not ids:
        raise HTTPException(400, "未选择文件")
    if len(ids) > max_items:
        raise HTTPException(400, f"单次最多操作 {max_items} 项，请分批操作")
    return ids


def _target(body: dict, key: str = "target_cid", *, allow_missing: bool = False) -> int:
    raw = body.get(key)
    if raw is None or (isinstance(raw, str) and raw.strip() == ""):
        if allow_missing:
            return 0
        raise HTTPException(400, "未指定目标目录")
    if isinstance(raw, bool):
        raise HTTPException(400, "目标目录不合法")
    target = _int(raw, -1)
    if target < 0:
        raise HTTPException(400, "目标目录不合法")
    return target


def _get_list_cache(key: tuple) -> dict | None:
    now = time.monotonic()
    with _stat_cache_lock:
        hit = _list_cache.get(key)
        if hit and hit[0] > now:
            return hit[1]
    return None


def _set_list_cache(key: tuple, data: dict) -> None:
    with _stat_cache_lock:
        if len(_list_cache) >= _LIST_MAX_ENTRIES:
            _list_cache.clear()
        _list_cache[key] = (time.monotonic() + _LIST_TTL, data)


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
    client = _client()
    order_col = _SORT_FIELD_MAP.get((sort or "").strip().lower(), "file_name")
    asc_flag = 0 if (order or "").strip().lower() == "desc" else 1
    scope = "dir" if (search_scope or "").strip().lower() == "dir" else "all"

    if not search:
        from ..pan115 import manager as _pan_mgr
        aid = _pan_mgr.resolve_account_id(None)
        lkey = (aid, cid, order_col, asc_flag, file_type, page, size)
        if not refresh:
            cached = _get_list_cache(lkey)
            if cached is not None:
                return cached
        res = _list_files_uncached(
            client, cid, order_col, asc_flag, file_type, page, size, fc, file_count, total_count
        )
        _set_list_cache(lkey, res)
        return res

    payload = {
        "search_value": search,
        "limit": size,
        "offset": (page - 1) * size,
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
) -> dict:
    """常规目录浏览（无缓存直查 115，含两阶段分页算法）。"""

    # 常规全目录/文件浏览（fc_mix=0 目录置顶模式）：
    # 115 的 fs_files 接口中，limit/offset 仅对文件生效，文件夹会作为置顶项全量返回。
    # 为保证单页展示条数严格不超过 size、且翻页无空页或错位，采用复合两阶段分页算法。
    cached_counts = _get_counts_cache(cid)
    if fc is not None and file_count is not None:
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
        resp_n = _opt_int(resp.get("file_count"))
        cur_n = resp_n if resp_n is not None else len(files)
        cur_tot = _int(resp.get("count"), cur_f + cur_n)
        _set_counts_cache(cid, cur_f, cur_n, cur_tot)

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
    global _last_stat_at
    from ..pan115 import manager as _pan_mgr
    skey = (_pan_mgr.resolve_account_id(None), cid)
    now = time.monotonic()
    if not refresh:
        with _stat_cache_lock:
            hit = _stat_cache.get(skey)
            if hit and hit[0] > now:
                return {**hit[1], "cached": True}

    client = _client()
    _check_cooldown()
    with _stat_call_lock:
        # 复查缓存：防止同目录并发点击重复打 115
        now = time.monotonic()
        if not refresh:
            with _stat_cache_lock:
                hit = _stat_cache.get(skey)
                if hit and hit[0] > now:
                    return {**hit[1], "cached": True}
        wait = (_last_stat_at + (_STAT_MIN_GAP * pan.pace_factor())) - time.monotonic()
        if wait > 0:
            time.sleep(wait)
        try:
            resp = pan.read_call(client.fs_category_get, {"cid": cid})
        except Exception as e:
            clean_err = pan.Pan115Error._scrub(str(e))
            pan.note_115_error(clean_err)
            raise HTTPException(400, f"统计目录失败: {clean_err[:150]}")
        finally:
            _last_stat_at = time.monotonic()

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
