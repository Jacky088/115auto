"""FastAPI 依赖：JWT 鉴权（Bearer 头 / HttpOnly Cookie 双通道）+ 滑动续期。"""
from fastapi import Header, HTTPException, Request, Response

from .. import auth, database as db
from ..pan115 import manager as _pan_mgr

# 登录态 HttpOnly Cookie：token 不再存 localStorage（脚本不可读），
# 与 sa_poster 的机制对齐；SameSite=Strict 同源使用，天然免疫跨站 CSRF。
AUTH_COOKIE = "sa_auth"
POSTER_COOKIE = "sa_poster"


def _is_https(request: Request | None) -> bool:
    """请求是否经 HTTPS 到达用户浏览器（反代场景参考可信来源的 X-Forwarded-Proto）。"""
    if request is None:
        return False
    if request.url.scheme == "https":
        return True
    proto = request.headers.get("x-forwarded-proto", "").split(",")[0].strip().lower()
    if proto != "https":
        return False
    from .manage import _is_trusted_proxy  # 局部导入避免循环依赖
    remote = request.client.host if request.client else ""
    return _is_trusted_proxy(remote)


def _candidate_tokens(request: Request | None, authorization: str) -> list[str]:
    """鉴权候选：优先 Bearer 头（兼容既有集成/测试），其次 HttpOnly Cookie。"""
    out = []
    if authorization.startswith("Bearer "):
        out.append(authorization[7:])
    if request is not None:
        cookie_token = str(request.cookies.get(AUTH_COOKIE) or "")
        if cookie_token:
            out.append(cookie_token)
    return out


def require_user(request: Request = None, response: Response = None,
                 authorization: str = Header(default="")) -> str:
    username = ""
    used_token = ""
    for tok in _candidate_tokens(request, authorization):
        username = auth.check_token(tok)
        if username:
            used_token = tok
            break
    if not username:
        raise HTTPException(401, "登录已过期，请重新登录")
    # 滑动续期：剩余有效期不足一半时签发新 token，经响应头 + HttpOnly Cookie 同步下发
    #（Cookie 由浏览器自动携带，前端无需保存；响应头仅为兼容外部集成保留）
    if response is not None and auth.token_renewable(used_token):
        renewed = auth.make_token(username)
        response.headers["X-Renewed-Token"] = renewed
        try:
            secure_flag = _is_https(request)
            response.set_cookie(
                AUTH_COOKIE, renewed, max_age=auth.TOKEN_TTL,
                httponly=True, samesite="strict", path="/", secure=secure_flag,
            )
            for p in ("/api/tmdb/poster", "/api/media/poster"):
                response.set_cookie(
                    POSTER_COOKIE, renewed, max_age=auth.TOKEN_TTL,
                    httponly=True, samesite="lax", path=p, secure=secure_flag,
                )
        except Exception:
            pass
    return username


def resolve_request_account_id(request: Request | None = None) -> int:
    """从请求头 X-Account-Id 或查询参数 account_id 解析工作区账户 ID（失效时回退默认账户）。"""
    raw = ""
    if request is not None:
        raw = str(
            request.headers.get("X-Account-Id")
            or request.query_params.get("account_id")
            or ""
        ).strip()
    if raw:
        try:
            aid = int(raw)
            if aid > 0 and getattr(db, "_conn", None) is not None and db.get_account(aid):
                return aid
        except (TypeError, ValueError):
            pass
    return _pan_mgr.resolve_account_id(None)


def require_explicit_account_id(request: Request = None) -> int:
    """严格解析请求绑定的工作区 ID：若显式携带了 X-Account-Id / account_id 但已不存在则抛 404，防止静默误写默认工作区。"""
    raw = ""
    if request is not None:
        raw = str(
            request.headers.get("X-Account-Id")
            or request.query_params.get("account_id")
            or ""
        ).strip()
    if raw:
        try:
            aid = int(raw)
        except (TypeError, ValueError):
            raise HTTPException(400, "无效的工作区标识（X-Account-Id）")
        if aid <= 0 or getattr(db, "_conn", None) is None or not db.get_account(aid):
            raise HTTPException(404, "目标工作区不存在或已被删除，请刷新页面后重试")
        return aid
    return _pan_mgr.resolve_account_id(None)


def require_account_id(request: Request) -> int:
    """FastAPI 依赖：返回当前请求绑定的 115 工作区账户 ID。"""
    return resolve_request_account_id(request)
