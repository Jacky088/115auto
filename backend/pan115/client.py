"""p115client 封装：登录态/容量缓存、风控自适应限速、目录遍历与读写、分享转存与云下载。

注意：所有网络调用是同步阻塞的，调用方（转存 worker）需放到线程池执行。
扫码登录与 Cookie 导入位于 `auth.py`，定时文件整理匹配引擎位于 `auto_move.py`，
本模块末尾保留全部既有符号重导出以维持 100% 向后兼容。
"""
import asyncio
import contextvars
import functools
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import httpx  # noqa: F401  check_login 的网络异常分类依赖（缺失时 isinstance 抛 NameError）
try:
    from urllib3_future.exceptions import HTTPError as _Urllib3HTTPError
except Exception:  # pragma: no cover
    _Urllib3HTTPError = None

_NET_EXC_TYPES = (
    (httpx.HTTPError, ConnectionError, TimeoutError, OSError, _Urllib3HTTPError)
    if _Urllib3HTTPError is not None
    else (httpx.HTTPError, ConnectionError, TimeoutError, OSError)
)

from .. import database as db
from . import manager as _mgr

_lock = threading.Lock()
_client = None  # 兼容旧单测直接 patch _client 的兜底引用

# ---- 115 风控自适应限速（已迁移至 pan115/manager.py 按 account_id 独立维护） ----
_RISK_KEYWORDS = _mgr._RISK_KEYWORDS
_RISK_WORD_RE = _mgr._RISK_WORD_RE
_PACE_STEPS = _mgr._PACE_STEPS
_COOLDOWN_STEPS = _mgr._COOLDOWN_STEPS


def _hits_risk_keyword(s: str) -> bool:
    return _mgr.hits_risk_keyword(s)


def note_115_error(err: str, account_id: int | None = None):
    """转存相关接口报错后调用：命中风控征兆词则升级对应账户退避档位并启动指数冷却。"""
    _mgr.get_runtime(account_id).note_error(err)


def note_115_ok(account_id: int | None = None):
    """一次完整成功后调用：逐级恢复对应账户到正常节奏并解除冷却。"""
    _mgr.get_runtime(account_id).note_ok()


def pace_factor(account_id: int | None = None) -> int:
    """当前账户应使用的间隔倍数（1 = 正常）。"""
    return _mgr.get_runtime(account_id).pace_factor()


def risk_cooldown_remaining(account_id: int | None = None) -> int:
    """当前账户仍需等待的风控冷却剩余秒数（0 表示无冷却）。"""
    return _mgr.get_runtime(account_id).risk_cooldown_remaining()


def risk_status(account_id: int | None = None) -> dict:
    """返回指定账户的 115 风控退避与冷却状态，供仪表盘看板展示。"""
    return _mgr.get_runtime(account_id).risk_status()


def probe_and_recover_risk(account_id: int | None = None) -> dict:
    """手动探测指定账户 115 接口健康度：若恢复正常则清零冷却并重置风控档位。"""
    from ..core import logstream
    rt = _mgr.get_runtime(account_id)
    st = check_login(force=True, account_id=rt.account_id)
    if st.get("ok"):
        rt.clear_risk()
        logstream.info("115", f"手动探测 115 接口正常（账户 #{rt.account_id}），已解除风控冷却并恢复标准转存节奏")
        return {"ok": True, "risk": rt.risk_status(), "msg": "115 接口探测正常，已退出风控冷却"}
    err = st.get("err") or "115 接口暂未恢复"
    if _hits_risk_keyword(err.lower()):
        rt.note_error(err)
    return {"ok": False, "risk": rt.risk_status(), "msg": f"探测未通过：{err[:120]}"}


# ---- 进程级 115 后台/写接口串行队列与最小冷却间隔 ----
# 所有后台重操作与写操作（转存、云下载提交/核对、目录遍历/新建/移动、自动整理、
# 网页文件写操作）统一经 pan_call 串行化，避免并发撞车触发 115 风控。
# 轻量交互只读与带锁缓存接口（check_login、space_info、validate_cookie、扫码登录、
# 网页网盘只读浏览/搜索）放行不进此锁，避免被后台长任务堵死超时。
_api_lock = threading.RLock()
_last_api_at = -1000.0
_MIN_API_GAP = 0.25  # 任意两次串行 115 请求间的最小间隔（秒）
_MAX_API_GAP = 2.0   # 含风控退避倍数后的单步上限（须 ≥ _MIN_API_GAP × 8 档，否则最高退避档被截断失效）

# 轻量只读接口共享节流锁：check_login / space_info / 网页文件只读浏览共用，
# 避免浏览器 F5 刷新时 Layout（状态/容量）与 Files（目录列表）同一毫秒并发撞车 115。
_read_lock = threading.Lock()
_last_read_at = -1000.0
_MIN_READ_GAP = 0.20
_MAX_READ_GAP = 1.60

# 专用线程池：隔离阻塞型 115/网络后台任务，防止占满默认 asyncio 线程池
# （小核容器上默认仅 5~6 个线程）而饿死 TG 频道轮询、Userbot 与本地 SQLite 读写。
_pan_executor = ThreadPoolExecutor(max_workers=8, thread_name_prefix="pan115")


async def run_pan_thread(fn, *args, **kwargs):
    """在专用线程池中执行阻塞型 115 / 外部网络任务，避免挤占默认 asyncio.to_thread 池（保留 ContextVar 账户上下文）。"""
    loop = asyncio.get_running_loop()
    ctx = contextvars.copy_context()
    return await loop.run_in_executor(_pan_executor, functools.partial(ctx.run, fn, *args, **kwargs))


def pan_call_for(account_id: int | None, fn, *args, **kwargs):
    """指定账户的 115 后台/写请求串行入口（可重入互斥 + 最小间隔节流）。"""
    return _mgr.get_runtime(account_id).pan_call(fn, *args, **kwargs)


def pan_call(fn, *args, **kwargs):
    """当前上下文或默认账户的 115 后台/写请求串行入口。"""
    return _mgr.get_runtime(None).pan_call(fn, *args, **kwargs)


def read_call_for(account_id: int | None, fn, *args, **kwargs):
    """指定账户的 115 轻量只读请求节流入口。"""
    return _mgr.get_runtime(account_id).read_call(fn, *args, **kwargs)


def read_call(fn, *args, **kwargs):
    """当前上下文或默认账户的 115 轻量只读请求节流入口。"""
    return _mgr.get_runtime(None).read_call(fn, *args, **kwargs)

# 登录态/容量查询缓存：后台仪表盘与文件浏览会频繁调用，避免每次都打 115 接口
_cache_lock = threading.Lock()
_login_cache: tuple[float, dict] | None = None  # (过期时间, 结果)
_space_cache: tuple[float, dict] | None = None
_login_call_lock = threading.Lock()  # 缓存未命中时合并并发：同一时刻只放一个真实校验
_space_call_lock = threading.Lock()
# 兼容旧单测直接引用模块级锁与缓存变量（映射到 1 号账户运行态）
_default_rt = _mgr.get_runtime(1)
_risk_lock = _default_rt.risk_lock
_space_call_lock = _default_rt.space_call_lock
_login_call_lock = _default_rt.login_call_lock
_cache_lock = _default_rt.cache_lock
_UNSET = object()
_space_cache = _UNSET

_LOGIN_OK_TTL = 60      # 登录有效：60 秒内复用
_LOGIN_BAD_TTL = 30     # 登录失效：30 秒内复用（便于恢复后尽快识别）
_LOGIN_TRANSIENT_TTL = 3  # 临时频控/网络抖动：仅短缓存 3 秒，不误锁死后续请求
_SPACE_TTL = 300        # 容量信息: 5 分钟
# 容量查询的等锁上限：锁内是真实网络请求，若持锁线程卡住，
# 无上限等待会让调用线程（含事件循环线程）被永久挂起，因此统一限时并降级。
_SPACE_LOCK_TIMEOUT = 10.0


class Pan115Error(Exception):
    # Cookie 特征字段（p115client 部分异常会把带凭据的请求上下文带进消息）：
    # 异常统一在构造时脱敏，避免 UID/CID/SEID 值经日志 / WS 日志流 / 接口响应外泄
    _COOKIE_RE = re.compile(
        r"((?:UID|CID|SEID|KID)['\"]?\s*[=:]\s*['\"]?)[^;\"'\s&,]+",
        re.IGNORECASE,
    )

    @staticmethod
    def _scrub(text: str) -> str:
        return Pan115Error._COOKIE_RE.sub(r"\1***", str(text or ""))

    def __init__(self, *args):
        super().__init__(*(self._scrub(a) if isinstance(a, str) else a for a in args))


def _invalidate_caches(account_id: int | None = None):
    _mgr.get_runtime(account_id).invalidate_caches()


def _get_client(account_id: int | None = None):
    if account_id is None and _client is not None:
        return _client
    rt = _mgr.get_runtime(account_id)
    with rt.lock:
        if rt.client is not None:
            return rt.client
        cookie_path = _mgr.get_cookie_path(rt.account_id)
        if not cookie_path.exists():
            raise Pan115Error("115 未登录，请到「账号管理」重新扫码登录或导入 Cookie")
        cookie = cookie_path.read_text(encoding="utf-8").strip()
        if not cookie:
            raise Pan115Error("115 Cookie 为空，请到「账号管理」重新扫码登录或导入 Cookie")
        from p115client import P115Client
        cli = P115Client(cookie)
        _orig_req = cli.request
        def _req_with_timeout(*args, **kwargs):
            kwargs.setdefault("timeout", 30)
            return _orig_req(*args, **kwargs)
        cli.request = _req_with_timeout
        rt.client = cli
        return rt.client


def reset_client(account_id: int | None = None):
    global _client
    if account_id is None:
        with _lock:
            _client = None
    _mgr.reset_runtime(account_id)


# ---------- 账号 ----------

def _space_num(v) -> int:
    """容量字段兼容：可能是数值，也可能是 {"size": N, "size_format": "..."} 对象。"""
    if isinstance(v, dict):
        v = v.get("size", 0)
    try:
        return int(v)
    except (TypeError, ValueError):
        return 0


def space_info(force: bool = False, timeout: int = 15, account_id: int | None = None) -> dict:
    """容量信息 {total, use, free, ratio}（字节）。默认复用 5 分钟缓存。"""
    rt = _mgr.get_runtime(account_id)
    use_mod_cache = (account_id is None and _space_cache is not _UNSET)
    now = time.time()
    if not force:
        if use_mod_cache:
            cached = _space_cache
        else:
            with rt.cache_lock:
                cached = rt.space_cache
        if cached and now < cached[0]:
            return cached[1]
    if force:
        acquired = rt.space_call_lock.acquire(timeout=_SPACE_LOCK_TIMEOUT)
    else:
        acquired = rt.space_call_lock.acquire(blocking=False)
    if not acquired:
        if use_mod_cache and _space_cache is not None:
            return _space_cache[1]
        if not use_mod_cache:
            with rt.cache_lock:
                if rt.space_cache is not None:
                    return rt.space_cache[1]
        if not rt.space_call_lock.acquire(timeout=_SPACE_LOCK_TIMEOUT):
            if use_mod_cache and _space_cache is not None:
                return _space_cache[1]
            if not use_mod_cache:
                with rt.cache_lock:
                    if rt.space_cache is not None:
                        return rt.space_cache[1]
            raise Pan115Error("115 容量查询排队超时，请稍后重试")
    try:
        if not force:
            if use_mod_cache:
                cached = _space_cache
            else:
                with rt.cache_lock:
                    cached = rt.space_cache
            if cached and now < cached[0]:
                return cached[1]
        client = _get_client(rt.account_id if account_id is not None else None)
        try:
            resp = rt.read_call(client.user_space_info, timeout=timeout)
        except TypeError:
            resp = rt.read_call(client.user_space_info)
        if not resp.get("state"):
            raise Pan115Error(str(resp)[:200])
        data = resp.get("data", {}) or {}
        total = _space_num(data.get("total_size") or data.get("all_total"))
        use = _space_num(data.get("use_size") or data.get("all_use"))
        free = _space_num(data.get("free_size") or data.get("all_remain")) or max(total - use, 0)
        ratio = round(use / total * 100, 1) if total else 0
        result = {"total": total, "use": use, "free": free, "ratio": ratio}
        now_ts = time.time()
        with rt.cache_lock:
            rt.space_cache = (now_ts + _SPACE_TTL, result)
        try:
            if getattr(db, "_conn", None) is not None:
                db.update_account(rt.account_id, space_total=total, space_used=use)
        except Exception:
            pass
        return result
    finally:
        rt.space_call_lock.release()


def _get_cached_login(rt: _mgr.AccountRuntime, now: float, force: bool) -> dict | None:
    if force:
        return None
    with rt.cache_lock:
        cached = rt.login_cache
    if cached and now < cached[0]:
        return cached[1]
    return None


def _is_transient_login_err(resp: dict) -> bool:
    """区分「115 临时频控/网关抖动」与「明确登录失效」，避免偶发错误锁死接口 30 秒。"""
    raw = str(resp or "").lower()
    if _hits_risk_keyword(raw):
        return True
    try:
        errno = int(resp.get("errno") or resp.get("code") or 0)
    except (TypeError, ValueError):
        errno = 0
    if errno in (405, 429, 500, 502, 503, 504, 990001):
        return True
    return any(k in raw for k in ("系统繁忙", "请稍后", "timeout", "timed out", "temporarily"))


def check_login(force: bool = False, account_id: int | None = None) -> dict:
    """校验 cookie，返回 {ok, name, err, latency_ms, checked_at}。
    常规调用成功缓存 60s、失败缓存 30s；force=True 跳过缓存实时检测。
    """
    rt = _mgr.get_runtime(account_id)
    now = time.time()
    hit = _get_cached_login(rt, now, force)
    if hit:
        return hit

    with rt.login_call_lock:
        now = time.time()
        hit = _get_cached_login(rt, now, force)
        if hit:
            return hit

        t0 = time.monotonic()
        try:
            client = _get_client(rt.account_id if account_id is not None else None)
            try:
                resp = rt.read_call(client.user_my_info, timeout=12)
            except TypeError:
                resp = rt.read_call(client.user_my_info)
            if resp.get("state"):
                data = resp.get("data", {})
                pan_name = str(data.get("user_name", "") or data.get("uname", "") or "").strip()
                uid_val = str(data.get("user_id") or "").strip()
                if db.get_account(rt.account_id):
                    db.set_account_setting(rt.account_id, "cookie_ok", True)
                    upd: dict = {"cookie_ok": 1}
                    if pan_name:
                        db.set_account_setting(rt.account_id, "pan_name", pan_name)
                    if uid_val:
                        dup = db.query(
                            "SELECT id, name FROM accounts WHERE uid=? AND id!=?",
                            (uid_val, rt.account_id),
                            one=True,
                        )
                        if dup:
                            from ..core import logstream
                            logstream.warn(
                                "115",
                                f"检测到工作区 #{rt.account_id} 与工作区「{dup['name']}」疑似绑定同一 115 账号（{uid_val}）",
                                account_id=rt.account_id,
                            )
                        else:
                            upd["uid"] = uid_val
                    db.update_account(rt.account_id, **upd)
                result = {"ok": True, "name": pan_name}
                ttl = _LOGIN_OK_TTL
            elif _is_transient_login_err(resp):
                result = {"ok": None, "err": f"115 接口临时繁忙: {Pan115Error._scrub(str(resp)[:160])}", "transient": True}
                ttl = _LOGIN_TRANSIENT_TTL
            else:
                if db.get_account(rt.account_id):
                    db.set_account_setting(rt.account_id, "cookie_ok", False)
                    db.update_account(rt.account_id, cookie_ok=0)
                result = {"ok": False, "err": Pan115Error._scrub(str(resp)[:200])}
                ttl = _LOGIN_BAD_TTL
        except Exception as e:
            if isinstance(e, (*_NET_EXC_TYPES, ValueError)):
                result = {"ok": None, "err": f"网络或响应异常，无法确认 Cookie 状态: {Pan115Error._scrub(str(e)[:180])}", "network": True}
                ttl = _LOGIN_TRANSIENT_TTL
            else:
                if db.get_account(rt.account_id):
                    db.set_account_setting(rt.account_id, "cookie_ok", False)
                    db.update_account(rt.account_id, cookie_ok=0)
                result = {"ok": False, "err": Pan115Error._scrub(str(e)[:200])}
                ttl = _LOGIN_BAD_TTL

        latency = round((time.monotonic() - t0) * 1000)
        result["latency_ms"] = latency
        result["checked_at"] = time.time()
        result["account_id"] = rt.account_id

        with rt.cache_lock:
            rt.login_cache = (time.time() + ttl, result)
        return result


# ---------- 文件系统 ----------

def _file_id(f: dict) -> str:
    """115 各接口的 id 字段兼容：网页接口 file_id / open 接口 fid / 分享或目录 cid。"""
    for k in ("fid", "file_id", "cid", "id"):
        v = f.get(k)
        if v is not None and str(v) not in ("", "0"):
            return str(v)
    return str(f.get("pick_code") or f.get("pc") or "")


def _file_name(f: dict) -> str:
    return str(f.get("file_name") or f.get("fn") or f.get("n") or f.get("name") or "")


def _is_dir_item(f: dict) -> bool:
    """目录判定：fc/file_category == 0（网页接口），或 open 接口的 is_dir。

    注意不能写成 ``f.get("fc") or f.get("file_category")``：fc 为整数 0 时是 falsy，
    会被错误地取到 None，从而把目录当成文件。
    """
    for k in ("fc", "file_category"):
        if f.get(k) is not None:
            return str(f.get(k)) == "0"
    raw_is_dir = f.get("is_dir")
    if raw_is_dir is not None:
        if isinstance(raw_is_dir, str):
            return raw_is_dir.strip().lower() in ("1", "true", "yes", "y")
        return bool(raw_is_dir)
    return False


def _to_int(v, default: int = 0) -> int:
    try:
        return int(v)
    except (TypeError, ValueError):
        return default


from .dirs import (  # noqa: F401
    _dir_cache,
    _dir_cache_get,
    _dir_cache_lock,
    _dir_cache_put,
    _list_dir,
    clear_dir_cache,
    ensure_subdir,
    mkdirs,
    resolve_dir_cid,
)


# ---------- 分享 ----------
from .share import (  # noqa: F401
    receive,
    share_snap_all,
)


def offline_download(url: str, cid: int) -> dict:
    """提交云下载任务（ED2K/磁力/HTTP），保存到目录 cid。"""
    client = _get_client()
    resp = pan_call(client.clouddownload_task_add_url, {"url": url, "wp_path_id": cid})
    if not resp.get("state"):
        errno = resp.get("errno") or resp.get("errNo") or resp.get("code") or ""
        msg = resp.get("error", "") or resp.get("message", "") or str(resp)[:200]
        full_err = f"{msg} errno={errno}".strip() if errno else msg
        note_115_error(full_err)
        if "目录" in msg or "cid" in msg.lower() or "wp_path" in msg.lower():
            clear_dir_cache()
        raise Pan115Error(f"云下载任务提交失败: {msg}")
    return resp


def task_list_all(max_pages: int = 20) -> list[dict]:
    """拉取 115 云下载任务列表（含 url/name/percentDone/status/info_hash/file_id 字段）。

    全量分页（每页 50，最多 20 页 = 1000 条），显式传递 stat=0 以拉取全部任务（包含下载中与已完成）。
    任一页接口失败都会抛出 Pan115Error（而不是返回不完整/空列表），
    调用方据此跳过本轮判定，避免把「接口异常」误判成「任务不存在 → 下载失败」。
    """
    client = _get_client()
    out: list[dict] = []
    for page in range(1, max_pages + 1):
        try:
            resp = pan_call(client.clouddownload_task_list,
                            {"page": page, "page_size": 50, "stat": 0})
        except Exception as e:
            note_115_error(str(e))
            raise Pan115Error(f"拉取云下载任务列表失败: {e}")
        if not resp.get("state"):
            errno = resp.get("errno") or resp.get("errNo") or resp.get("code") or ""
            msg = resp.get("error", "") or resp.get("message", "") or str(resp)[:200]
            note_115_error(f"{msg} errno={errno}".strip() if errno else msg)
            raise Pan115Error(f"拉取云下载任务列表失败: {msg}")
        tasks = resp.get("tasks") or []
        out.extend(tasks)
        total = resp.get("total") or resp.get("count")
        if not tasks or len(tasks) < 50:
            break
        if total and len(out) >= int(total):
            break
        time.sleep(0.3)
    return out


def list_entries(cid: int, limit: int = 2000, known_ids: set[str] | None = None,
                 state: dict | None = None, before_request=None) -> list[dict]:
    """列出目录内全部条目 [{id, name, is_dir, size, sha1, uptime}]。

    known_ids / state / before_request 供扫描索引做增量与预算控制（可选，缺省行为与旧版一致）：
    - known_ids：索引里已存在的 file_id 集合；整页 file_id 全部已知即提前停止
      （目录按 user_ptime 新→旧返回，更旧的页视为未变，省下大量请求）；
    - state：回填 {"complete": bool, "requests": n}，complete=False 表示因预算/上限未扫完；
    - before_request：每页请求前的回调（扫描节流/预算/取消），返回 False 时停止翻页。
    """
    client = _get_client()
    out: list[dict] = []
    offset = 0
    requests = 0
    complete = True
    early_stopped = False  # 整页已知提前停止：更旧的页未被观察，不能据此判定条目消失
    page_size = 1150  # 115 单页上限
    while offset < limit:
        if before_request is not None and not before_request():
            complete = False
            break
        req_limit = min(page_size, limit - offset)
        resp = pan_call(client.fs_files, {"cid": cid, "limit": req_limit,
                                          "offset": offset, "o": "user_ptime", "asc": 0,
                                          "show_dir": 1})
        requests += 1
        if not resp.get("state"):
            msg = str(resp.get("error") or resp.get("errno") or str(resp)[:200])
            note_115_error(msg)
            raise Pan115Error(f"列目录失败: {msg}")
        data = resp.get("data") or []
        page_ids: list[str] = []
        for f in data:
            if not isinstance(f, dict):
                continue
            name = _file_name(f)
            if not name:
                continue
            fid = _file_id(f)
            page_ids.append(str(fid))
            f_size = _to_int(f.get("s") or f.get("fs") or f.get("file_size"), 0)
            out.append({
                "id": fid,
                "name": name,
                "is_dir": _is_dir_item(f),
                "size": f_size,
                "sha1": str(f.get("sha") or f.get("sha1") or ""),
                "pick_code": str(f.get("pc") or f.get("pick_code") or ""),
                "uptime": float(_to_int(f.get("user_ptime") or f.get("upt"), 0)),
            })
        if not data:
            break
        offset += len(data)
        if known_ids and page_ids and len(page_ids) == len(data) \
                and all(pid in known_ids for pid in page_ids):
            # 本页全部已知：按更新时间倒序，更旧的页无需再翻。
            # 若本页已装满，说明还有更旧的页未观察，此时不能做“消失”标记。
            if len(data) >= req_limit:
                early_stopped = True
            break
        if offset >= limit:
            complete = False  # 达到单目录上限，目录可能还有更旧条目
            break
        if offset < limit:
            time.sleep(0.4 * pace_factor())
    if state is not None:
        state["complete"] = complete
        state["early_stopped"] = early_stopped
        state["requests"] = requests
    if requests:
        note_115_ok()  # 完整成功后逐级恢复限速档位
    return out



from .tree import (  # noqa: F401
    _EP_CN_RE,
    _EP_SEASON_RE,
    organize_seasons,
    walk_media_tree,
)


from .entries import (  # noqa: E402, F401
    _touch_scan_index,
    _unwrap_write_resp,
    copy_files_to,
    delete_entries,
    list_file_names,
    move_entries,
    rename_entry,
    search_file,
)


# ---------- 向后兼容门面重导出（auth / auto_move） ----------
from .auth import (  # noqa: E402, F401
    _LOGIN_RISK_HINT,
    _QR_LOGIN_APPS,
    _finish_lock,
    _login_err_hint,
    _norm_qr_app,
    import_cookie,
    qrcode_create,
    qrcode_finish,
    qrcode_poll,
    validate_cookie,
)
from .auto_move import (  # noqa: E402, F401
    _AD_BRACKET_RE,
    _AUTO_MOVE_SCAN_MAX_DIRS,
    _AUTO_MOVE_SKIP_SCAN_DIRS,
    _CHINESE_CHAR_RE,
    _CN_NUM_MAP,
    _DIR_MATCH_MIN_SIZE,
    _DUP_SUFFIX_RE,
    _EXTRA_KEYWORDS,
    _GENERIC_CN_TERMS,
    _GENERIC_LIBRARY_SKIP_FOLDERS,
    _MEDIA_EXTENSIONS,
    _ROMAN_NUMS,
    _should_skip_auto_move_dir,
    _strip_ad_brackets,
    collect_library_keyword_conflicts,
    extract_chinese_subject,
    extract_target_folder_name,
    move_matched_files_for_rule,
    normalize_title,
    parse_season_number,
    strip_duplicate_suffix,
)


import sys as _sys  # noqa: E402
import types as _types  # noqa: E402


class _CompatClientModule(_types.ModuleType):
    @property
    def _consec_risk(self) -> int:
        return _mgr.get_runtime(None).consec_risk

    @_consec_risk.setter
    def _consec_risk(self, val: int) -> None:
        _mgr.get_runtime(None).consec_risk = int(val)

    @property
    def _risk_cooldown_until(self) -> float:
        return _mgr.get_runtime(None).risk_cooldown_until

    @_risk_cooldown_until.setter
    def _risk_cooldown_until(self, val: float) -> None:
        _mgr.get_runtime(None).risk_cooldown_until = float(val)


_sys.modules[__name__].__class__ = _CompatClientModule
