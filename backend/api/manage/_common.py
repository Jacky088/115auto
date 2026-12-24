"""manage 子路由公共工具：代理/IP/Cookie、分页夹紧、LIKE 转义、路径动作校验。"""
import asyncio
from contextlib import asynccontextmanager
from ipaddress import ip_address, ip_network
import threading

from fastapi import HTTPException, Request, Response

from ... import auth, config, database as db
from ..deps import AUTH_COOKIE

# 海报专用 HttpOnly Cookie：路径收窄到海报接口，避免随全部 API 请求发送；
# 浏览器 <img> 无法带 Authorization 头，靠同源 Cookie 鉴权（不再把长期 JWT 放 URL）。
POSTER_COOKIE = "sa_poster"

# 设置接口的密钥掩码：GET /api/settings 对凭据类键不再回传明文，
# 改回哨兵值；PUT 收到哨兵值表示「保持已存值不变」，防止表单整体保存把密钥冲掉
SECRET_MASK = "__SAVED__"

# 全局备份/迁移包恢复互斥锁：覆盖本地、上传、WebDAV 与 TG Bot 全部恢复入口，防止并发覆写凭据与回滚链
RESTORE_LOCK = asyncio.Lock()
RESTORE_THREAD_LOCK = threading.Lock()


def is_restore_busy() -> bool:
    return RESTORE_LOCK.locked() or RESTORE_THREAD_LOCK.locked()


@asynccontextmanager
async def restore_lock_guard():
    """跨 Web 异步接口与 TG Bot 同步线程的统一恢复互斥门闸。"""
    if is_restore_busy():
        raise HTTPException(409, "已有备份恢复任务正在执行，请等待完成后再试")
    async with RESTORE_LOCK:
        if not RESTORE_THREAD_LOCK.acquire(blocking=False):
            raise HTTPException(409, "已有备份恢复任务正在执行，请等待完成后再试")
        try:
            yield
        finally:
            RESTORE_THREAD_LOCK.release()


def _parse_bool(v) -> bool:
    if isinstance(v, str):
        return v.strip().lower() in ("1", "true", "yes", "on")
    return bool(v)


def _host_in_cidrs(host: str, items: tuple[str, ...]) -> bool:
    try:
        ip = ip_address(host)
    except ValueError:
        return False
    for item in items:
        try:
            if "/" in item:
                if ip in ip_network(item, strict=False):
                    return True
            elif ip == ip_address(item):
                return True
        except ValueError:
            continue
    return False


def _is_trusted_proxy(host: str) -> bool:
    """判断直连来源是否在可信代理列表（支持 CIDR）。"""
    return _host_in_cidrs(host, config.TRUSTED_PROXIES)


def _is_cloudflare_proxy(host: str) -> bool:
    """判断直连来源是否属于 Cloudflare 网段（仅此时采信 CF-Connecting-IP）。"""
    return bool(config.TRUST_CLOUDFLARE) and _host_in_cidrs(host, config._CLOUDFLARE_PROXIES)


def _client_ip(request: Request) -> str:
    """来源 IP：仅当直连来源是 Cloudflare 时采信 CF-Connecting-IP；命中 TRUSTED_PROXIES 时解析 XFF，
    并从右往左取第一个非可信地址；否则用 socket 地址，防止伪造请求头绕过限速。"""
    remote = request.client.host if request.client else ""
    if not _is_trusted_proxy(remote):
        return remote
    if _is_cloudflare_proxy(remote):
        cf_ip = request.headers.get("cf-connecting-ip", "").strip()
        if cf_ip:
            try:
                ip_address(cf_ip)
                if not _is_trusted_proxy(cf_ip):
                    return cf_ip
            except ValueError:
                pass
    fwd = request.headers.get("x-forwarded-for", "")
    if not fwd:
        return remote
    parts = [x.strip() for x in fwd.split(",") if x.strip()]
    for item in reversed(parts):
        if not _is_trusted_proxy(item):
            return item
    return parts[0] if parts else remote


def _is_https(request: Request) -> bool:
    """请求是否经 HTTPS 到达用户浏览器。

    反代/CDN 场景下容器内看到的是 http（request.url.scheme 恒为 http），
    必须参考 X-Forwarded-Proto；但该头可被客户端伪造，因此仅当直连来源
    命中 TRUSTED_PROXIES 白名单时才采信（与 _client_ip 的 XFF 防伪同一套信任模型）。
    公网反代部署务必设置 TRUSTED_PROXIES，否则 Cookie 不带 Secure 标记。"""
    if request.url.scheme == "https":
        return True
    proto = request.headers.get("x-forwarded-proto", "").split(",")[0].strip().lower()
    if proto != "https":
        return False
    remote = request.client.host if request.client else ""
    return _is_trusted_proxy(remote)


def _set_poster_cookie(response: Response, request: Request, token: str) -> None:
    """下发海报鉴权 Cookie（HttpOnly + SameSite=Lax，路径限定于 TMDB 与本地媒体海报接口）。"""
    secure_flag = _is_https(request)
    for p in ("/api/tmdb/poster", "/api/media/poster"):
        response.set_cookie(
            POSTER_COOKIE, token, max_age=auth.TOKEN_TTL,
            httponly=True, samesite="lax", path=p,
            secure=secure_flag,
        )


def _set_auth_cookie(response: Response, request: Request, token: str) -> None:
    """下发登录态 Cookie（HttpOnly + SameSite=Strict，全站路径）。

    token 不再落 localStorage：脚本读不到，登出/改密即时失效。"""
    secure_flag = _is_https(request)
    response.set_cookie(
        AUTH_COOKIE, token, max_age=auth.TOKEN_TTL,
        httponly=True, samesite="strict", path="/",
        secure=secure_flag,
    )


def _restore_password_from_request(request: Request) -> str:
    """读取恢复凭据请求携带的当前登录密码（URL 编码头，避免密码进入 URL 查询串或日志）。"""
    from urllib.parse import unquote

    return unquote(str(request.headers.get("x-restore-password", "") or ""))


def _check_restore_password(request: Request, password: str) -> None:
    """恢复含凭据迁移包前校验当前登录密码并按来源 IP 限速（与导出凭据口径一致）。"""
    ip = _client_ip(request)
    if auth.login_throttled(ip):
        raise HTTPException(429, "密码错误次数过多，请 1 分钟后再试", headers={"Retry-After": "60"})
    stored_hash = str(db.get_setting("web_password_hash", "") or "")
    if len(password) > 128 or not password or not auth.verify_password(password, stored_hash):
        auth.record_login_fail(ip)
        raise HTTPException(400, "恢复含凭据与会话的迁移包前，必须输入正确的当前登录密码")


def _issue_session_after_restore(response: Response, request: Request) -> str:
    """恢复凭据后轮换 JWT 签名密钥并吊销旧 token，再为当前会话签发新 token。"""
    auth.rotate_secret()
    auth.revoke_all_tokens()
    new_token = auth.make_token(_web_username())
    _set_poster_cookie(response, request, new_token)
    _set_auth_cookie(response, request, new_token)
    return new_token


def _like_escape(s: str) -> str:
    """LIKE 通配符转义（%/_/\），防止用户输入触发全表扫描。"""
    return s.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


# ---------- auth ----------
def _web_username() -> str:
    """当前登录用户名：优先 DB（网页可改），回退环境变量初始值。"""
    return str(db.get_setting("web_username") or config.WEB_USERNAME or "admin")



def _clamp_page(page: int, size: int, max_size: int, max_page: int = 10000) -> tuple[int, int]:
    """分页参数收紧：size 与 page 均设合理上限，防一次性拖全表或 OFFSET 整型溢出。"""
    return max(1, min(page, max_page)), max(1, min(size, max_size))



def _clean_dir_action(v) -> str:
    """未分类动作：skip，或 / 开头的 115 网盘子目录（拒绝根目录、.、..、反斜杠、空字符、控制字符、空格）。"""
    s = str(v or "").strip()
    if not s or s == "skip":
        return "skip"
    if "\x00" in s or "\\" in s or any(ord(ch) < 32 or ord(ch) == 127 for ch in s):
        raise HTTPException(400, "目录不能包含反斜杠、空字符或控制字符")
    if not s.startswith("/") or not s.strip("/"):
        raise HTTPException(400, "未分类动作需为 skip 或 / 开头的网盘目录（如 /未整理）")
    segs = [p for p in s.split("/") if p]
    if not segs or any(p in (".", "..") for p in segs) or any(ch.isspace() for ch in s):
        raise HTTPException(400, "未分类目录不能包含 .、.. 或空格（如 /未整理）")
    norm = "/" + "/".join(segs)
    if len(norm) > 200:
        raise HTTPException(400, "未分类目录过长，请控制在 200 个字符以内")
    return norm
