"""OpenList 严格只读 HTTP 客户端：仅允许 ping / login / storage_list / fs_list / fs_get / probe_direct_link。"""
from __future__ import annotations

import threading
import time
from typing import Any
from urllib.parse import quote

import httpx

from .. import config, database as db
from ..core.url_safety import validate_outbound_http_url


class OpenListError(RuntimeError):
    """OpenList 调用异常。"""


class OpenListAuthError(OpenListError):
    """账号或密码错误 / Token 失效。"""


class OpenListNeed2FA(OpenListError):
    """OpenList 管理员开启了两步验证。"""


def read_admin_password() -> str:
    """按需读取 0600 凭据文件中的管理员密码。"""
    p = config.OPENLIST_ADMIN_FILE
    if not p.exists():
        return ""
    try:
        return p.read_text(encoding="utf-8").strip()
    except OSError:
        return ""


def write_admin_password(password: str) -> None:
    """将管理员密码以 0600 权限落盘，绝不写入数据库或日志。

    注意：Windows 上 `os.chmod` 对文件 ACL 近似无效果（见 config.secure_file），
    裸跑 Windows 部署请自行收紧 data/ 目录权限，或使用 Docker（Linux 权限模型）。"""
    p = config.OPENLIST_ADMIN_FILE
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(str(password or ""), encoding="utf-8")
    config.secure_file(p)
    clear_cached_client()


def clear_admin_password() -> None:
    """清除本地密码文件并重置客户端缓存。"""
    try:
        config.OPENLIST_ADMIN_FILE.unlink(missing_ok=True)
    except OSError:
        pass
    clear_cached_client()


_bad_setting_warned: set[str] = set()


def _warn_bad_setting(key: str, value: Any) -> None:
    """配置值损坏时只告警一次，避免巡检循环反复刷日志。"""
    if not key or key in _bad_setting_warned:
        return
    _bad_setting_warned.add(key)
    try:
        from ..core import logstream
        logstream.warn("openlist", f"OpenList 配置项 {key} 的值无效（{value!r}），已回退默认值")
    except Exception:
        pass


def _as_int(value: Any, default: int, lo: int, hi: int, *, key: str = "") -> int:
    try:
        n = int(value)
    except (TypeError, ValueError):
        _warn_bad_setting(key, value)
        n = default
    return max(lo, min(hi, n))


def _as_bool(value: Any, default: bool = False, *, key: str = "") -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    s = str(value).strip().lower()
    if s in ("1", "true", "yes", "on"):
        return True
    if s in ("0", "false", "no", "off", ""):
        return False
    _warn_bad_setting(key, value)
    return default


def get_openlist_settings() -> dict[str, Any]:
    """直接读取全局 OpenList 配置（不走账户继承）。"""
    return {
        "enabled": _as_bool(
            db.get_setting("media_openlist_enabled", False),
            False,
            key="media_openlist_enabled",
        ),
        "internal_url": str(db.get_setting("media_openlist_internal_url", "http://openlist:5244") or "").strip().rstrip("/"),
        "username": str(db.get_setting("media_openlist_username", "admin") or "admin").strip(),
        "timeout_seconds": _as_int(
            db.get_setting("media_openlist_timeout_seconds", 8),
            8, 3, 30,
            key="media_openlist_timeout_seconds",
        ),
        "verify_tls": _as_bool(
            db.get_setting("media_openlist_verify_tls", True),
            True,
            key="media_openlist_verify_tls",
        ),
        "health_interval": _as_int(
            db.get_setting("media_openlist_health_interval", 300),
            300, 60, 3600,
            key="media_openlist_health_interval",
        ),
        "notify": _as_bool(
            db.get_setting("media_openlist_notify", False),
            False,
            key="media_openlist_notify",
        ),
    }


def validate_internal_url(url: str) -> str:
    """校验 OpenList 内网地址：拦截非法协议与链路本地元数据 IP，允许回环与容器服务名。"""
    return validate_outbound_http_url(
        str(url or "").strip().rstrip("/"),
        label="OpenList 内部地址",
        allow_loopback=True,
        allow_unresolved=True,  # 容器服务名（如 openlist:5244）仅在 Docker 网络内可解析
    ).rstrip("/")


def _sanitize_storage(item: dict[str, Any]) -> dict[str, Any]:
    """剥离 addition 等含 refresh_token/access_token 的敏感字段。"""
    return {
        "id": str(item.get("id") or ""),
        "mount_path": str(item.get("mount_path") or ""),
        "driver": str(item.get("driver") or ""),
        "status": str(item.get("status") or ""),
        "remark": str(item.get("remark") or ""),
        "web_proxy": bool(item.get("web_proxy", False)),
        "disabled": bool(item.get("disabled", False)),
    }


class OpenListClient:
    """OpenList 同步只读客户端（单锁限频 + 指数退避 + 401 单次重登）。"""

    def __init__(
        self,
        base_url: str,
        username: str = "admin",
        password: str = "",
        timeout: int = 8,
        verify_tls: bool = True,
        min_interval: float = 1.0,
    ) -> None:
        self.base_url = validate_internal_url(base_url)
        self.username = str(username or "admin").strip()
        self._password = str(password or "")
        self.timeout = max(3, min(30, int(timeout or 8)))
        self.verify_tls = bool(verify_tls)
        self.min_interval = max(0.05, min(5.0, float(min_interval if min_interval is not None else 1.0)))
        self._lock = threading.Lock()
        self._io_lock = threading.Lock()  # 串行化共享 httpx.Client 的网络 I/O，避免多线程连接池竞争
        self._token = ""
        self._token_at = 0.0
        self._token_ttl = 3600.0
        self._last_call_at = 0.0
        self._fail_streak = 0
        self._backoff_until = 0.0
        self._client = httpx.Client(timeout=self.timeout, verify=self.verify_tls)

    def _close(self) -> None:
        try:
            self._client.close()
        except Exception:
            pass

    @property
    def degraded(self) -> bool:
        return self._fail_streak >= 5

    def _throttle_and_backoff(self) -> None:
        """限频与退避等待：锁内只计算并预占时间片，实际 sleep 在锁外执行。

        这样等待中的线程不会阻塞其他线程读取 token / 记录状态；预占 `_last_call_at`
        可保证并发调用仍按最小间隔串行发出，不会同时穿透限频。
        """
        now = time.monotonic()
        with self._lock:
            backoff_wait = max(0.0, self._backoff_until - now)
            interval_wait = max(0.0, self.min_interval - (now - self._last_call_at))
            wait = max(min(2.0, backoff_wait), interval_wait)
            self._last_call_at = now + wait
        if wait > 0:
            time.sleep(wait)

    def _record_ok(self) -> None:
        self._fail_streak = 0
        self._backoff_until = 0.0

    def _record_fail(self) -> None:
        self._fail_streak += 1
        delay = min(60.0, float(2 ** max(0, self._fail_streak - 1)))
        self._backoff_until = time.monotonic() + delay

    def _http_call(
        self,
        method: str,
        path: str,
        *,
        json_body: dict | None = None,
        token: str = "",
    ) -> dict[str, Any]:
        headers = {"Authorization": token} if token else {}
        url = f"{self.base_url}{path}"
        with self._io_lock:
            resp = self._client.request(method, url, json=json_body, headers=headers)
        if resp.status_code == 401:
            raise OpenListAuthError("OpenList 认证失效（401）")
        if resp.status_code >= 500:
            raise OpenListError(f"OpenList 服务端异常（HTTP {resp.status_code}）")
        try:
            payload = resp.json()
        except Exception as exc:
            raise OpenListError(f"OpenList 响应非 JSON（HTTP {resp.status_code}）") from exc
        code = int(payload.get("code", resp.status_code))
        msg = str(payload.get("message") or "")
        if code == 401:
            raise OpenListAuthError(msg or "OpenList 认证失效")
        if code == 402 or "2fa" in msg.lower() or "otp" in msg.lower():
            raise OpenListNeed2FA(msg or "OpenList 需要两步验证码")
        if code >= 400:
            raise OpenListError(msg or f"OpenList 请求失败（code={code}）")
        return payload

    def ping(self) -> str:
        """检查 OpenList `/ping` 连通性。"""
        self._throttle_and_backoff()
        try:
            with self._io_lock:
                r = self._client.get(f"{self.base_url}/ping")
            if r.status_code != 200:
                raise OpenListError(f"OpenList /ping 返回 HTTP {r.status_code}")
            with self._lock:
                self._record_ok()
            return r.text.strip() or "pong"
        except Exception as exc:
            with self._lock:
                self._record_fail()
            if isinstance(exc, OpenListError):
                raise
            raise OpenListError(f"无法连接 OpenList：{exc}") from exc

    def login(self, otp_code: str = "") -> str:
        """登录 OpenList 换取 JWT Token。"""
        if not self._password:
            raise OpenListAuthError("尚未配置 OpenList 管理员密码")
        self._throttle_and_backoff()
        body: dict[str, Any] = {"username": self.username, "password": self._password}
        if otp_code:
            body["otp_code"] = str(otp_code).strip()
        try:
            payload = self._http_call("POST", "/api/auth/login", json_body=body)
            tok = str((payload.get("data") or {}).get("token") or "")
            if not tok:
                raise OpenListAuthError("OpenList 登录未返回 token")
            with self._lock:
                self._token = tok
                self._token_at = time.monotonic()
                self._record_ok()
            return tok
        except (OpenListAuthError, OpenListNeed2FA):
            with self._lock:
                self._token = ""
            raise
        except Exception as exc:
            with self._lock:
                self._record_fail()
            if isinstance(exc, OpenListError):
                raise
            raise OpenListError(f"OpenList 登录请求失败：{exc}") from exc

    def _authed_call(self, method: str, path: str, *, json_body: dict | None = None) -> dict[str, Any]:
        with self._lock:
            need_login = (not self._token) or (time.monotonic() - self._token_at) >= self._token_ttl
        if need_login:
            self.login()
        for attempt in range(2):
            self._throttle_and_backoff()
            with self._lock:
                tok = self._token
            try:
                res = self._http_call(method, path, json_body=json_body, token=tok)
                with self._lock:
                    self._record_ok()
                return res
            except OpenListAuthError:
                if attempt == 0:
                    self.login()
                    continue
                raise
            except Exception as exc:
                with self._lock:
                    self._record_fail()
                if isinstance(exc, OpenListError):
                    raise
                raise OpenListError(f"请求 OpenList 失败：{exc}") from exc
        raise OpenListAuthError("OpenList 认证失效")

    def storage_list(self) -> list[dict[str, Any]]:
        """获取所有存储列表（已剥离 addition 敏感字段）。"""
        payload = self._authed_call("GET", "/api/admin/storage/list?page=1&per_page=100")
        content = (payload.get("data") or {}).get("content") or []
        return [_sanitize_storage(item) for item in content if isinstance(item, dict)]

    def fs_list(self, path: str, page: int = 1, per_page: int = 50, refresh: bool = False) -> dict[str, Any]:
        """只读列目录。"""
        payload = self._authed_call(
            "POST",
            "/api/fs/list",
            json_body={"path": path, "page": page, "per_page": per_page, "refresh": bool(refresh)},
        )
        data = payload.get("data") or {}
        return {"total": int(data.get("total") or 0), "content": list(data.get("content") or [])}

    def fs_get(self, path: str) -> dict[str, Any]:
        """只读获取文件/目录元数据。"""
        payload = self._authed_call("POST", "/api/fs/get", json_body={"path": path})
        return dict(payload.get("data") or {})

    def probe_direct_link(self, virtual_path: str) -> str:
        """内网探测 `/d/<path>` 直链响应：返回 302 / proxy_200 / forbidden / unknown。"""
        rel = str(virtual_path or "").strip().lstrip("/")
        encoded = "/".join(quote(seg, safe="") for seg in rel.split("/") if seg)
        url = f"{self.base_url}/d/{encoded}"
        self._throttle_and_backoff()
        try:
            with self._io_lock:
                r = self._client.head(url)
                if r.status_code == 405:
                    with self._client.stream("GET", url) as rg:
                        r = rg
            if r.status_code in (301, 302, 303, 307, 308) and r.headers.get("location"):
                return "302"
            if r.status_code == 200:
                return "proxy_200"
            if r.status_code in (401, 403):
                return "forbidden"
            return "unknown"
        except Exception:
            return "unknown"


_cached_lock = threading.Lock()
_cached_client: OpenListClient | None = None
_cached_sig: tuple[Any, ...] | None = None


def clear_cached_client() -> None:
    global _cached_client, _cached_sig
    with _cached_lock:
        old = _cached_client
        _cached_client = None
        _cached_sig = None
    if old is not None:
        old._close()


def get_client() -> OpenListClient:
    """按当前全局配置返回复用客户端实例。"""
    global _cached_client, _cached_sig
    cfg = get_openlist_settings()
    pwd = read_admin_password()
    sig = (cfg["internal_url"], cfg["username"], pwd, cfg["timeout_seconds"], cfg["verify_tls"])
    old: OpenListClient | None = None
    with _cached_lock:
        if _cached_client is None or _cached_sig != sig:
            old = _cached_client
            _cached_client = OpenListClient(
                base_url=cfg["internal_url"],
                username=cfg["username"],
                password=pwd,
                timeout=cfg["timeout_seconds"],
                verify_tls=cfg["verify_tls"],
            )
            _cached_sig = sig
        result = _cached_client
    if old is not None:
        old._close()
    return result
