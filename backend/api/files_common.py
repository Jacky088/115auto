"""网盘文件 API 公共层：缓存、参数校验、115 调用与响应归一（从 files 拆分的子模块）。"""
import html
import re
import threading
import time

from fastapi import HTTPException
from p115pickcode import to_id as _pickcode_to_id

from ..pan115 import client as pan, manager as pan_mgr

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
_stat_cache: dict[tuple[int, int], tuple[float, dict]] = {}
_name_cache: dict[tuple[int, int], tuple[float, str]] = {}
_counts_cache: dict[tuple[int, int, int], tuple[float, int, int, int]] = {}  # (aid, cid, file_type) -> (expire_at, f_count, n_count, total)
_list_cache: dict[tuple, tuple[float, dict]] = {}
_stat_call_lock = threading.Lock()  # 兼容旧测试/引用保留


def _prune_or_evict(cache: dict, max_entries: int, now: float) -> None:
    """优先清理过期条目，仍超上限时仅驱逐最早过期的一批（绝不清空全部工作区）。"""
    expired = [k for k, v in cache.items() if v[0] <= now]
    for k in expired:
        cache.pop(k, None)
    if len(cache) >= max_entries:
        drop_n = max(1, len(cache) - max_entries + 1)
        for k in sorted(cache, key=lambda key: cache[key][0])[:drop_n]:
            cache.pop(k, None)


def _clear_stat_cache(account_id: int | None = None):
    with _stat_cache_lock:
        if account_id is None:
            _stat_cache.clear()
            _name_cache.clear()
            _counts_cache.clear()
            _list_cache.clear()
            return
        aid = int(account_id)
        for cache in (_stat_cache, _name_cache, _counts_cache, _list_cache):
            for k in [key for key in cache if key and key[0] == aid]:
                cache.pop(k, None)


def _get_counts_cache(cid: int, file_type: int = 0) -> tuple[int, int, int] | None:
    key = (pan_mgr.resolve_account_id(None), cid, int(file_type or 0))
    now = time.monotonic()
    with _stat_cache_lock:
        item = _counts_cache.get(key)
        if item and item[0] > now:
            return item[1], item[2], item[3]
    return None


def _set_counts_cache(cid: int, f_count: int, n_count: int, total: int, file_type: int = 0):
    key = (pan_mgr.resolve_account_id(None), cid, int(file_type or 0))
    now = time.monotonic()
    with _stat_cache_lock:
        if len(_counts_cache) >= _STAT_MAX_ENTRIES:
            _prune_or_evict(_counts_cache, _STAT_MAX_ENTRIES, now)
        _counts_cache[key] = (now + _STAT_TTL, f_count, n_count, total)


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
    is_dir = pan._is_dir_item(f)
    if (not is_dir and f.get("fc") is None and f.get("file_category") is None
            and f.get("is_dir") is None and f.get("fid") in (0, "0")):
        is_dir = True
    pick_code = f.get("pick_code") or f.get("pc") or ""
    # 网页接口的目录项通常只有 cid（且 fid 可能为 "0" 占位），忽略空与 "0"
    raw_id = None
    for k in ("fid", "file_id"):
        v = f.get(k)
        if v not in (None, "", 0, "0"):
            raw_id = v
            break
    if raw_id is None and is_dir:
        v = f.get("cid")
        if v not in (None, "", 0, "0"):
            raw_id = v
    raw_parent = (
        f.get("pid") if f.get("pid") is not None
        else f.get("parent_id") if f.get("parent_id") is not None
        else (f.get("cid") if (not is_dir and f.get("cid") is not None) else "")
    )
    raw_name = f.get("file_name") or f.get("fn") or f.get("n") or ""
    return {
        # 数值 id 优先（fid/file_id/cid），缺失时从 pick_code 解码还原，最后才兜底 pick_code 字符串
        "id": str(raw_id or _numeric_id(f, pick_code) or pick_code),
        "name": html.unescape(str(raw_name)),
        "is_dir": is_dir,
        "size": _int(f.get("file_size") or f.get("fs") or f.get("s")),
        "mtime": _int(f.get("update_time") or f.get("user_utime")
                      or f.get("user_ptime") or f.get("t")),
        "ctime": _int(f.get("user_ptime") or f.get("tp") or f.get("create_time")),
        "parent_id": str(raw_parent),
        "pick_code": pick_code,
        "sha1": f.get("sha1") or f.get("sha") or "",
    }


def _name(p: dict) -> str:
    return html.unescape(str(p.get("name") or p.get("n") or p.get("file_name") or p.get("fn") or ""))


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
                # 115 webapi fs_files 固定返回 [name, cid]；纯数字目录名（如「2024」）必须以 b 为 id、a 为名称
                nodes.append({"id": _int(b), "pid": -1, "name": a})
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


_RISK_ERRNOS = frozenset({"405", "429", "990001"})
_AUTH_EXPIRED_ERRNOS = frozenset({"99", "990002", "990003"})
_AUTH_EXPIRED_KEYWORDS = ("请重新登录", "未登录", "登录已过期", "cookie")


def _status_for_115_error(clean_msg: str, errno: str) -> int:
    err_s = str(errno or "").strip()
    low = (clean_msg or "").lower()
    if err_s in _RISK_ERRNOS or pan_mgr.hits_risk_keyword(f"{low} {err_s}"):
        return 429
    if err_s in _AUTH_EXPIRED_ERRNOS or any(k in low for k in _AUTH_EXPIRED_KEYWORDS):
        try:
            pan_mgr.get_runtime(None).invalidate_caches()
        except Exception:
            pass
        return 401
    return 400


def _check(resp, action: str) -> dict:
    if not isinstance(resp, dict):
        pan.note_115_error(f"{action}返回异常")
        raise HTTPException(400, f"{action}失败: 115 返回数据异常")
    if not resp.get("state"):
        errno = str(resp.get("errno") or resp.get("errNo") or resp.get("code") or "")
        msg, full_err = _resp_err_msg(resp)
        pan.note_115_error(full_err)
        raise HTTPException(_status_for_115_error(msg, errno), f"{action}失败: {msg}")
    pan.note_115_ok()
    return resp


def _check_category_resp(resp, action: str) -> dict:
    """校验 fs_category_get 响应：115 /category/get 成功时默认不带 state 字段，失败才带 state=false 或 errno。"""
    if not isinstance(resp, dict) or not resp:
        pan.note_115_error(f"{action}返回异常")
        raise HTTPException(400, f"{action}失败: 115 返回数据异常")
    if resp.get("state") is False or resp.get("state") == 0 or _int(resp.get("errno"), 0) != 0:
        errno = str(resp.get("errno") or resp.get("errNo") or resp.get("code") or "")
        msg, full_err = _resp_err_msg(resp)
        pan.note_115_error(full_err)
        raise HTTPException(_status_for_115_error(msg, errno), f"{action}失败: {msg}")
    pan.note_115_ok()
    return resp


def _call_impl(action: str, func, serialize: bool, *args, **kwargs) -> dict:
    """调用 115 接口并统一将网络/业务异常转成可读的 HTTP 错误。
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
            is_risk = pan_mgr.hits_risk_keyword(clean_err.lower())
            if attempt < max_retries and not serialize and not is_risk and pan.risk_cooldown_remaining() == 0:
                time.sleep(0.5)
                continue
            status = 429 if is_risk else 400
            raise HTTPException(status, f"{action}失败: {clean_err[:150]}")


def _call_chunked(action: str, func, ids: list[str], chunk_size: int = 30,
                  payload_builder=None, **kwargs) -> dict:
    """批量写操作按每批 30 项分片串行提交，批间加入风控自适应间隔。

    若中途分片失败，在错误消息中明确告知已完成条数与剩余条数，防止重试导致重复操作。
    """
    last_resp: dict = {"state": True}
    completed = 0
    total = len(ids)
    for i in range(0, total, chunk_size):
        chunk = ids[i:i + chunk_size]
        if i > 0:
            time.sleep(0.4 * pan.pace_factor())
        try:
            arg = payload_builder(chunk) if payload_builder is not None else chunk
            last_resp = _call(action, func, arg, **kwargs)
            completed += len(chunk)
        except HTTPException as exc:
            if completed > 0:
                remaining = total - completed
                raise HTTPException(
                    exc.status_code,
                    f"{exc.detail}（部分完成：已完成 {completed}/{total} 项，剩余 {remaining} 项未执行，请刷新核对后再决定是否重试）",
                )
            raise
    return last_resp


def _call(action: str, func, *args, **kwargs) -> dict:
    """写操作入口：经进程级串行队列门闸执行，避免与后台转存/整理并发撞车。"""
    return _call_impl(action, func, True, *args, **kwargs)


def _call_read(action: str, func, *args, **kwargs) -> dict:
    """只读浏览/搜索入口：直接放行不进后台串行锁，避免网盘文件读取被后台长任务堵死。"""
    return _call_impl(action, func, False, *args, **kwargs)


_VALID_ID_RE = re.compile(r"^[0-9]+$")


def _validate_entry_id(raw_id, label: str = "文件 ID") -> str:
    if isinstance(raw_id, bool) or raw_id is None:
        raise HTTPException(400, f"{label}格式不合法")
    s = str(raw_id).strip()
    if not s or not _VALID_ID_RE.fullmatch(s):
        raise HTTPException(400, f"{label}格式不合法")
    norm = str(int(s))
    if norm == "0":
        raise HTTPException(400, "不允许直接操作根目录")
    return norm


def _validate_entry_name(raw_name, label: str = "名称") -> str:
    name = raw_name.strip() if isinstance(raw_name, str) else ""
    if not name:
        raise HTTPException(400, f"{label}不能为空")
    if name in (".", ".."):
        raise HTTPException(400, f"{label}不能为 . 或 ..")
    if any(ch in name for ch in ("/", "\\", "<", ">", '"', "\t", "\x00", "\r", "\n")) or any(ord(ch) < 0x20 for ch in name):
        raise HTTPException(400, f"{label}不能包含 /、\\、<、>、\" 或控制字符")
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
    if isinstance(raw, (bool, float)):
        raise HTTPException(400, "目标目录不合法")
    if isinstance(raw, str):
        s = raw.strip()
        if not s.isdigit():
            raise HTTPException(400, "目标目录不合法")
        return int(s)
    if isinstance(raw, int) and raw >= 0:
        return raw
    raise HTTPException(400, "目标目录不合法")


def _get_list_cache(key: tuple) -> dict | None:
    now = time.monotonic()
    with _stat_cache_lock:
        hit = _list_cache.get(key)
        if hit and hit[0] > now:
            return hit[1]
    return None


def _set_list_cache(key: tuple, data: dict) -> None:
    now = time.monotonic()
    with _stat_cache_lock:
        if len(_list_cache) >= _LIST_MAX_ENTRIES:
            _prune_or_evict(_list_cache, _LIST_MAX_ENTRIES, now)
        _list_cache[key] = (now + _LIST_TTL, data)
