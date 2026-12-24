"""内置 302 播放网关公开路由与客户端访问控制（ACL）/ 观测 / 密钥管理路由。

挂载方式（严格隔离）：
- `play_router`：直接挂在 `backend/main.py`（无 `require_user`，靠独立 HMAC 签名与 ACL 鉴权）；
- `manage_router`：挂在 `backend/api/media/__init__.py`（受 `require_user` 登录态保护）。
"""
from __future__ import annotations

import asyncio
from typing import Any

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import JSONResponse, RedirectResponse
from pydantic import BaseModel

from .. import database as db
from ..pan115 import direct_link, manager as pan_mgr
from ..worker.media_worker import get_media_settings, strm_index
from .manage._common import _client_ip

play_router = APIRouter()
manage_router = APIRouter()


def _validate_account_enabled(account_id: int) -> bool:
    acc = db.get_account(int(account_id))
    return bool(acc and int(acc.get("enabled") or 0) == 1)


@play_router.api_route("/api/strm/play/{account_id}/{pick_code}/{filename}", methods=["GET", "HEAD"])
async def strm_play_redirect(
    account_id: int,
    pick_code: str,
    filename: str,
    request: Request,
    sig: str = Query(default="", max_length=128),
):
    """内置 302 播放网关：严禁依赖中间件默认 `current_account_id`，严格绑定路径 `account_id`。"""
    if "/" in filename or "\\" in filename or "\x00" in filename:
        return JSONResponse({"detail": "非法文件名"}, status_code=400, headers={"Cache-Control": "private, no-store"})
    if not await asyncio.to_thread(_validate_account_enabled, account_id):
        return JSONResponse({"detail": "工作区不存在或已停用"}, status_code=404, headers={"Cache-Control": "private, no-store"})
    if not strm_index.is_valid_pick_code(pick_code):
        return JSONResponse({"detail": "无效的 pick_code"}, status_code=400, headers={"Cache-Control": "private, no-store"})

    client_ip = _client_ip(request)
    raw_ua = request.headers.get("user-agent", "")

    if not direct_link.check_rate_limit(client_ip, pick_code):
        return JSONResponse({"detail": "请求过于频繁，请稍后重试"}, status_code=429, headers={"Cache-Control": "private, no-store"})

    # 1. HMAC 签名校验（零上游请求）
    if not await asyncio.to_thread(strm_index.verify_strm_play_sig, account_id, pick_code, sig):
        direct_link.record_observed_client(account_id, raw_ua, client_ip, "签名无效 403")
        return JSONResponse({"detail": "播放签名无效或已过期"}, status_code=403, headers={"Cache-Control": "private, no-store"})

    with pan_mgr.account_scope(account_id):
        settings = await asyncio.to_thread(get_media_settings, account_id)

        # 2. 客户端 UA 黑/白名单校验（零上游请求）
        allowed, acl_reason = direct_link.evaluate_client_acl(raw_ua, settings)
        if not allowed:
            direct_link._inc_stat("acl_blocked")
            direct_link.record_observed_client(account_id, raw_ua, client_ip, "规则拦截 403", acl_reason)
            return JSONResponse(
                {"detail": f"当前客户端已被禁止直连播放：{acl_reason}"},
                status_code=403,
                headers={"Cache-Control": "private, no-store"},
            )

        # 3. 独立线程/客户端取链 + LRU 缓存 + 单飞锁（严格零静默回退 Cookie）
        is_probe = direct_link.is_probe_request(request.method, direct_link.normalize_ua(raw_ua))
        try:
            resolved = await direct_link.resolve_play_url_async(
                account_id=account_id,
                pick_code=pick_code,
                raw_ua=raw_ua,
                settings=settings,
                is_probe=is_probe,
            )
        except direct_link.DirectLinkError as exc:
            direct_link.record_observed_client(account_id, raw_ua, client_ip, f"取链阻断 {exc.status_code}", str(exc)[:80])
            return JSONResponse(
                {"detail": str(exc)},
                status_code=exc.status_code,
                headers={"Cache-Control": "private, no-store"},
            )

    direct_link.record_observed_client(
        account_id,
        raw_ua,
        client_ip,
        "缓存复用 302" if resolved.cached else "放行 302",
        resolved.channel,
    )
    return RedirectResponse(
        url=resolved.url,
        status_code=302,
        headers={
            "Cache-Control": "private, no-store",
            "Referrer-Policy": "no-referrer",
        },
    )


# ---------------- 管理接口（挂载于 /api/media，受 require_user 保护） ----------------

class AclQuickRuleIn(BaseModel):
    pattern: str
    note: str = ""
    mode: str = "blacklist"  # blacklist | whitelist


@manage_router.get("/strm/gateway/presets")
def get_acl_presets():
    from ..pan115 import direct_link_presets
    return {"ok": True, **direct_link_presets.list_client_presets()}


@manage_router.get("/strm/gateway/stats")
def get_strm_gateway_stats():
    aid = pan_mgr.resolve_account_id(None)
    return {
        "ok": True,
        "account_id": aid,
        "deploy_region": str(db.get_setting("media_strm_deploy_region", "domestic") or "domestic"),
        "login_risk_flag": db.get_setting("pan115_login_risk_flag", None),
        "secret_configured": strm_index.is_play_secret_configured(aid),
        "stats": direct_link.get_gateway_stats(),
    }


@manage_router.get("/strm/gateway/clients")
def get_observed_clients():
    aid = pan_mgr.resolve_account_id(None)
    return {
        "ok": True,
        "account_id": aid,
        "items": direct_link.list_observed_clients(aid),
    }


@manage_router.post("/strm/gateway/secret/rotate")
def rotate_strm_secret():
    from ..worker.media_worker import strm_audit
    aid = pan_mgr.resolve_account_id(None)
    strm_index.rotate_play_secret(aid)
    direct_link.reset_account_state(aid)
    rebuild_flag = strm_audit.mark_strm_rebuild_needed(
        aid, "secret_rotated", "播放签名密钥已轮换，历史 .strm 链接已失效",
    )
    return {
        "ok": True,
        "secret_configured": True,
        "strm_rebuild_needed": rebuild_flag,
        "msg": "播放签名密钥已轮换，历史 .strm 链接已立即失效，请重新生成/重建 STRM",
    }


@manage_router.post("/strm/gateway/acl/quick-add")
def quick_add_acl_rule(body: AclQuickRuleIn):
    aid = pan_mgr.resolve_account_id(None)
    pat = direct_link.normalize_ua(body.pattern)
    if not pat:
        raise HTTPException(400, "匹配规则不能为空")
    note = str(body.note or "").strip()[:80]
    raw_rules: Any = db.get_account_setting(aid, "media_strm_acl_rules", [])
    rules = list(raw_rules) if isinstance(raw_rules, list) else []
    exists = any(
        isinstance(r, dict) and str(r.get("pattern") or "").strip().lower() == pat.lower()
        for r in rules
    )
    if not exists:
        rules.append({"pattern": pat, "note": note, "enabled": True})
    db.set_account_setting(aid, "media_strm_acl_rules", rules)
    if body.mode in ("blacklist", "whitelist"):
        db.set_account_setting(aid, "media_strm_acl_mode", body.mode)
    return {"ok": True, "rules": rules}
