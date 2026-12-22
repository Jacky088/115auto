"""多 115 账户运行时管理器：按 account_id 隔离客户端实例、Cookie、风控状态、缓存与串行队列。"""
from __future__ import annotations

import contextlib
import contextvars
import re
import threading
import time
from pathlib import Path
from typing import Any

from .. import config

# 当前异步/线程上下文绑定的账户 ID（显式传参优先；未传时可由上下文或默认账户兜底）
current_account_id: contextvars.ContextVar[int | None] = contextvars.ContextVar(
    "pan115_current_account_id",
    default=None,
)

_RISK_KEYWORDS = ("频繁", "风控", "验证码", "ip登录异常", "too many")
_RISK_WORD_RE = re.compile(r"(?<![0-9a-z])(?:limit|405|429|990001)(?![0-9a-z])")
_PACE_STEPS = (1, 2, 3, 5, 8)
_COOLDOWN_STEPS = (0, 60, 180, 600, 1800)

_MIN_API_GAP = 0.25
_MAX_API_GAP = 2.0
_MIN_READ_GAP = 0.20
_MAX_READ_GAP = 1.60

# 同出口 IP 全局约束：
# - _global_api_lock（可重入）：所有写/后台 pan_call 全局真串行，防止多账号并发撞击 115；
# - _global_req_sem(2)：由 4 收紧为 2，既保证慢写不冻结轻量 UI 只读，又把瞬时并发压到最低。
_global_api_lock = threading.RLock()
_global_req_sem = threading.Semaphore(2)
_global_stagger_lock = threading.Lock()
_last_global_req_at = -1000.0
_GLOBAL_MIN_GAP = 0.05


def hits_risk_keyword(s: str) -> bool:
    return any(k in s for k in _RISK_KEYWORDS) or bool(_RISK_WORD_RE.search(s))


def resolve_account_id(account_id: int | None = None) -> int:
    """解析目标 account_id：显式参数 > ContextVar > 数据库默认账户 > 1。"""
    if account_id is not None:
        return int(account_id)
    ctx_aid = current_account_id.get()
    if ctx_aid is not None:
        return int(ctx_aid)
    return default_account_id()


def default_account_id() -> int:
    """返回数据库默认账户 ID（未初始化时回退 1）。"""
    try:
        from .. import database as db
        if getattr(db, "_conn", None) is not None:
            return int(db.get_default_account_id())
    except Exception:
        pass
    return 1


@contextlib.contextmanager
def account_scope(account_id: int | None):
    """临时将当前异步/线程上下文绑定到指定 account_id。"""
    aid = resolve_account_id(account_id)
    tok = current_account_id.set(aid)
    try:
        yield aid
    finally:
        current_account_id.reset(tok)


def get_cookie_path(account_id: int) -> Path:
    """获取指定账户的 Cookie 文件路径（1 号账户兼容旧版 DATA_DIR/115_cookie.txt）。"""
    aid = int(account_id)
    try:
        from .. import database as db
        if getattr(db, "_conn", None) is not None:
            acc = db.get_account(aid)
            if acc and acc.get("cookie_file"):
                return Path(str(acc["cookie_file"]))
            return db.account_cookie_path(aid)
    except Exception:
        pass
    if aid == 1:
        return Path(config.COOKIE_FILE)
    cookies_dir = Path(config.DATA_DIR) / "cookies"
    cookies_dir.mkdir(parents=True, exist_ok=True)
    config.secure_dir(cookies_dir)
    return cookies_dir / f"account_{aid}.txt"


class AccountRuntime:
    """单个 115 账户的独立运行态：客户端单例、风控退避、读写节流与状态缓存。"""

    def __init__(self, account_id: int) -> None:
        self.account_id = int(account_id)
        self.lock = threading.Lock()
        self.client: Any = None

        self.risk_lock = threading.Lock()
        self.consec_risk = 0
        self.risk_cooldown_until = 0.0
        self.last_risk_err = ""
        self.last_risk_at = 0.0

        self.api_lock = threading.RLock()
        self.last_api_at = -1000.0
        self.read_lock = threading.Lock()
        self.last_read_at = -1000.0
        self.stat_lock = threading.Lock()
        self.last_stat_at = -1000.0

        self.cache_lock = threading.Lock()
        self.login_cache: tuple[float, dict] | None = None
        self.space_cache: tuple[float, dict] | None = None
        self.login_call_lock = threading.Lock()
        self.space_call_lock = threading.Lock()

    def invalidate_caches(self) -> None:
        with self.cache_lock:
            self.login_cache = None
            self.space_cache = None

    def reset_client(self) -> None:
        with self.lock:
            self.client = None
        self.invalidate_caches()

    def note_error(self, err: str) -> None:
        s = (err or "").lower()
        with self.risk_lock:
            if hits_risk_keyword(s):
                self.consec_risk = min(self.consec_risk + 1, len(_PACE_STEPS) - 1)
                now = time.time()
                self.last_risk_at = now
                self.last_risk_err = (err or "").strip()[:160]
                cd = _COOLDOWN_STEPS[self.consec_risk]
                if cd > 0:
                    self.risk_cooldown_until = max(self.risk_cooldown_until, now + cd)

    def note_ok(self) -> None:
        with self.risk_lock:
            if self.consec_risk > 0:
                self.consec_risk -= 1
            if self.consec_risk == 0:
                self.risk_cooldown_until = 0.0

    def clear_risk(self) -> None:
        with self.risk_lock:
            self.consec_risk = 0
            self.risk_cooldown_until = 0.0

    def pace_factor(self) -> int:
        with self.risk_lock:
            return _PACE_STEPS[self.consec_risk]

    def risk_cooldown_remaining(self) -> int:
        with self.risk_lock:
            rem = self.risk_cooldown_until - time.time()
            return max(0, int(rem))

    def risk_status(self) -> dict[str, Any]:
        with self.risk_lock:
            now = time.time()
            rem = max(0, int(self.risk_cooldown_until - now))
            return {
                "account_id": self.account_id,
                "level": self.consec_risk,
                "max_level": len(_PACE_STEPS) - 1,
                "pace_factor": _PACE_STEPS[self.consec_risk],
                "cooling": rem > 0,
                "cooldown_remaining_sec": rem,
                "cooldown_until": self.risk_cooldown_until if rem > 0 else 0.0,
                "last_error": self.last_risk_err,
                "last_risk_at": self.last_risk_at,
            }

    def pan_call(self, fn, *args, **kwargs):
        with _global_api_lock:
            with self.api_lock:
                gap = min(_MAX_API_GAP, _MIN_API_GAP * self.pace_factor())
                wait = (self.last_api_at + gap) - time.monotonic()
                if wait > 0:
                    time.sleep(wait)
                with _global_req_sem:
                    _stagger_global()
                    try:
                        return fn(*args, **kwargs)
                    finally:
                        self.last_api_at = time.monotonic()

    def read_call(self, fn, *args, **kwargs):
        # 仅持锁预约下次限流时间槽，释放锁后再休眠与执行 HTTP I/O，防止单个慢读冻结同账号全部读取
        with self.read_lock:
            gap = min(_MAX_READ_GAP, _MIN_READ_GAP * self.pace_factor())
            now = time.monotonic()
            scheduled = max(now, self.last_read_at + gap)
            self.last_read_at = scheduled
            wait = scheduled - now
        if wait > 0:
            time.sleep(wait)
        with _global_req_sem:
            _stagger_global()
            return fn(*args, **kwargs)


def _stagger_global() -> None:
    global _last_global_req_at
    with _global_stagger_lock:
        wait = (_last_global_req_at + _GLOBAL_MIN_GAP) - time.monotonic()
        if wait > 0:
            time.sleep(wait)
        _last_global_req_at = time.monotonic()


_runtimes_lock = threading.Lock()
_runtimes: dict[int, AccountRuntime] = {}


def get_runtime(account_id: int | None = None) -> AccountRuntime:
    aid = resolve_account_id(account_id)
    with _runtimes_lock:
        rt = _runtimes.get(aid)
        if rt is None:
            rt = AccountRuntime(aid)
            _runtimes[aid] = rt
        return rt


def reset_runtime(account_id: int | None = None) -> None:
    aid = resolve_account_id(account_id)
    with _runtimes_lock:
        rt = _runtimes.get(aid)
    if rt is not None:
        rt.reset_client()


def remove_runtime(account_id: int) -> None:
    """彻底移除指定账户的运行态（客户端、缓存、风控态），用于删除工作区后的资源收口。"""
    aid = int(account_id)
    with _runtimes_lock:
        rt = _runtimes.pop(aid, None)
    if rt is not None:
        rt.reset_client()


def reset_all_runtimes() -> None:
    with _runtimes_lock:
        rts = list(_runtimes.values())
    for rt in rts:
        rt.reset_client()
