"""日志流：写 SQLite + 内存缓冲 + asyncio 广播给 WebSocket 客户端。"""
import asyncio
import itertools
import re
import threading
import time
import uuid
from collections import deque
from queue import Full, Queue

from .. import database as db

BOOT_ID = uuid.uuid4().hex[:8]
_buf: deque = deque(maxlen=500)
_buf_lock = threading.Lock()
_seq = itertools.count(1)  # 全局递增序号：前端据此对「重连补发」去重，避免日志重复显示
_subscribers: set[asyncio.Queue] = set()
_loop: asyncio.AbstractEventLoop | None = None  # WebSocket 所在事件循环（日志可能来自工作线程）
# 单工作线程串行写日志 DB：事件循环线程调用 log() 时不再同步等 SQLite 写锁
# （线程池长事务持锁时会把事件循环卡住 → WS 心跳超时「未连接」+ 页面请求排队）。
# 用有界队列 + 专用线程（而非 ThreadPoolExecutor）：DB 卡顿时满了就丢新日志，
# 不让待写队列无限堆积吃内存。
_log_q: Queue = Queue(maxsize=2000)


_log_thread: threading.Thread | None = None
_log_thread_lock = threading.Lock()
_dropped_count = 0
_write_error_count = 0


def _log_worker():
    global _write_error_count
    while True:
        fn = _log_q.get()
        try:
            fn()
        except Exception as e:
            _write_error_count += 1
            try:
                import sys
                sys.stderr.write(f"[logwrite] 写入日志失败: {type(e).__name__}: {e}\n")
            except Exception:
                pass
        finally:
            _log_q.task_done()


def _submit_log(fn) -> None:
    global _dropped_count
    with _log_thread_lock:
        if _log_thread is None or not _log_thread.is_alive():
            _start_log_worker()
    try:
        _log_q.put_nowait(fn)
    except Full:
        _dropped_count += 1  # 队列满（DB 长时间卡死）：丢弃这条日志并计数


def _start_log_worker():
    global _log_thread
    _log_thread = threading.Thread(target=_log_worker, name="logwrite", daemon=True)
    _log_thread.start()


def _push(q: asyncio.Queue, entry: dict):
    try:
        q.put_nowait(entry)
    except asyncio.QueueFull:
        pass  # 客户端消费太慢：丢弃这一条实时日志，保留订阅（不能因此永久退订）
    except Exception:
        with _buf_lock:
            _subscribers.discard(q)


# 纵深防御：日志统一出口处的凭据特征脱敏。异常串可能内嵌带凭据的请求上下文
#（p115client/httpx/OpenList/代理等错误 repr），在唯一出口统一抹掉，
# 任何未来调用点泄露凭据都会被这里兜住（WS 日志流 + SQLite logs 表同源）。
_SECRET_QUOTED_RE = re.compile(
    r"((?:UID|CID|SEID|KID|api[_-]?hash|api[_-]?key|X-Emby-Token|authorization|access_token|refresh_token|token|password|passwd|secret|cookie|sa_auth|sa_poster|webdav_pass|sig|signature|sign|tg_phone|phone_code_hash|phone_code|phone)['\"]?\s*[=:]\s*)(['\"])(?:\\.|(?!\2).)*\2",
    re.IGNORECASE,
)
_SECRET_RE = re.compile(
    r"((?:UID|CID|SEID|KID|api[_-]?hash|api[_-]?key|X-Emby-Token|authorization|access_token|refresh_token|token|password|passwd|secret|cookie|sa_auth|sa_poster|webdav_pass|sig|signature|sign|tg_phone|phone_code_hash|phone_code|phone)['\"]?\s*[=:]\s*)[^;\"'\s&,]+",
    re.IGNORECASE,
)
_COOKIE_HDR_RE = re.compile(r"((?:Set-)?Cookie\s*:\s*)([^\r\n\"']+)", re.IGNORECASE)
_COOKIE_PAIR_RE = re.compile(r"([A-Za-z0-9_\-]+)=([^;\s\"']+)")
_URL_CREDS_RE = re.compile(r"([a-zA-Z][a-zA-Z0-9+.\-]*://[^:/@\s]+:)[^\s]+(@)")
_BEARER_RE = re.compile(r"((?:Bearer|Basic)\s+)[A-Za-z0-9._\-+/=]+", re.IGNORECASE)
_TG_BOT_PATH_RE = re.compile(r"(/bot\d+:)[^/\s\"']+")
_NOTIFY_URL_PATH_RE = re.compile(
    r"(https?://(?:api\.day\.app|ntfy\.sh|open\.feishu\.cn/open-apis/bot/v2/hook)/)[^\s\"'?#]+",
    re.IGNORECASE,
)
_WEBHOOK_KEY_RE = re.compile(r"([?&](?:key|access_token|token)=)[^&\s\"'#]+", re.IGNORECASE)
_RAW_JWT_RE = re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\b")


def _redact_cookie_header(m: re.Match) -> str:
    return m.group(1) + _COOKIE_PAIR_RE.sub(r"\1=***", m.group(2))


def _redact(message: str) -> str:
    s = str(message or "")
    s = _COOKIE_HDR_RE.sub(_redact_cookie_header, s)
    s = _SECRET_QUOTED_RE.sub(r"\1\2***\2", s)
    s = _SECRET_RE.sub(r"\1***", s)
    s = _URL_CREDS_RE.sub(r"\1***\2", s)
    s = _TG_BOT_PATH_RE.sub(r"\1***", s)
    s = _NOTIFY_URL_PATH_RE.sub(r"\1***", s)
    s = _WEBHOOK_KEY_RE.sub(r"\1***", s)
    s = _RAW_JWT_RE.sub("[JWT***]", s)
    return _BEARER_RE.sub(r"\1***", s)


def log(level: str, module: str, message: str, account_id: int | None = None):
    message = _redact(message)
    # 在调用线程快照当前工作区：事件循环内的日志会转交普通线程写 DB，
    # 而 ContextVar 不会传播到 threading.Thread，必须在此刻取值后显式传入，
    # 否则异步链路产生的日志会统一落到 account_id=0（全局），无法按工作区查询。
    # account_id 显式传入时以其为准（如系统级告警固定写入 0 号全局作用域）。
    if account_id is None:
        try:
            from ..pan115.manager import current_account_id
            account_id = current_account_id.get()
        except Exception:
            account_id = None
    with _buf_lock:
        entry = {"boot_id": BOOT_ID, "seq": next(_seq), "level": level, "module": module,
                 "message": message, "ts": time.time(),
                 "account_id": int(account_id) if account_id is not None else 0}
        _buf.append(entry)
        subs = list(_subscribers)
        target = _loop
    try:
        on_loop = False
        try:
            on_loop = asyncio.get_running_loop() is not None
        except RuntimeError:
            on_loop = False
        if on_loop:
            # 事件循环线程：DB 写入交给后台线程（fire-and-forget），绝不阻塞循环本身
            _submit_log(lambda: db.add_log(level, module, message, account_id))
        else:
            db.add_log(level, module, message, account_id)
    except Exception:
        pass
    if target is None or not subs:
        return
    same_loop = on_loop and current_is_loop(target)
    for q in subs:
        if same_loop:
            # 来自事件循环且目标即本循环：直接投递（asyncio.Queue 非线程安全）
            _push(q, entry)
        else:
            # 来自线程池（如转存工作器）：切换到事件循环线程
            try:
                target.call_soon_threadsafe(_push, q, entry)
            except RuntimeError:
                with _buf_lock:
                    _subscribers.discard(q)  # 事件循环已关闭


def current_is_loop(target) -> bool:
    try:
        return asyncio.get_running_loop() is target
    except RuntimeError:
        return False


def info(module, message, account_id=None): log("info", module, message, account_id)
def warn(module, message, account_id=None): log("warn", module, message, account_id)
def error(module, message, account_id=None): log("error", module, message, account_id)


def exc(e: BaseException, tail: int = 2) -> str:
    """异常 → 带具体原因的日志文本：异常类型: 消息 + 调用栈末尾（定位问题用）。

    在 except 块里用：logstream.error("transfer", f"工作器异常: {logstream.exc(e)}")
    """
    import traceback
    body = f"{type(e).__name__}: {e}"
    try:
        frames = traceback.format_exception(type(e), e, e.__traceback__)
        if tail > 0 and len(frames) > 1:
            body += "\n" + "".join(frames[-(tail + 1):-1]).strip()
    except Exception:
        pass
    return body


def recent(n: int = 200) -> list[dict]:
    if n <= 0:
        return []
    with _buf_lock:
        return list(_buf)[-n:]


def subscribe() -> asyncio.Queue:
    global _loop
    try:
        cur_loop = asyncio.get_running_loop()
    except RuntimeError:
        cur_loop = None
    q: asyncio.Queue = asyncio.Queue(maxsize=200)
    with _buf_lock:
        if cur_loop is not None:
            _loop = cur_loop
        _subscribers.add(q)
    return q


def unsubscribe(q: asyncio.Queue):
    global _loop
    with _buf_lock:
        _subscribers.discard(q)
        if not _subscribers:
            _loop = None
