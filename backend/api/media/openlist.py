"""OpenList 只读联动、凭据管理与映射校验路由（挂载于 /api/media）。"""
from __future__ import annotations

import asyncio
import threading
import time

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from ... import database as db
from ... import openlist as ol

router = APIRouter()

_throttle_lock = threading.Lock()
_last_action_at: dict[str, float] = {}


def _check_throttle(key: str, min_interval: float = 5.0) -> None:
    """按工作区隔离的操作节流：同一账号重复点击会被限流，不同账号互不影响。"""
    from ...pan115 import manager as _pan_mgr
    aid = _pan_mgr.resolve_account_id(None)
    throttle_key = f"{key}:{aid}"
    now = time.monotonic()
    with _throttle_lock:
        prev = _last_action_at.get(throttle_key, 0.0)
        if now - prev < min_interval:
            raise HTTPException(429, "操作过于频繁，请稍后再试")
        _last_action_at[throttle_key] = now


class OpenListConfigIn(BaseModel):
    media_openlist_enabled: bool | None = None
    media_openlist_internal_url: str | None = None
    media_openlist_username: str | None = None
    media_openlist_timeout_seconds: int | None = None
    media_openlist_verify_tls: bool | None = None
    media_openlist_health_interval: int | None = None
    media_openlist_notify: bool | None = None


class OpenListCredIn(BaseModel):
    username: str = "admin"
    password: str
    otp_code: str = ""
    internal_url: str | None = None


class MappingCheckIn(BaseModel):
    account_id: int | None = None
    # 可选：校验表单中尚未保存的候选值；为空时回退到账户已保存映射
    storage_id: str | None = None
    fs_mount: str | None = None


def _public_config() -> dict:
    """按设置键名返回全局配置（与前端表单字段一一对应，不含任何密钥）。"""
    s = ol.get_openlist_settings()
    return {
        "media_openlist_enabled": s["enabled"],
        "media_openlist_internal_url": s["internal_url"],
        "media_openlist_username": s["username"],
        "media_openlist_timeout_seconds": s["timeout_seconds"],
        "media_openlist_verify_tls": s["verify_tls"],
        "media_openlist_health_interval": s["health_interval"],
        "media_openlist_notify": s["notify"],
    }


@router.get("/openlist/config")
def get_openlist_config():
    return _public_config()


@router.put("/openlist/config")
def save_openlist_config(body: OpenListConfigIn):
    data = body.model_dump(exclude_none=True)
    if "media_openlist_internal_url" in data:
        try:
            data["media_openlist_internal_url"] = ol.validate_internal_url(data["media_openlist_internal_url"])
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
    if "media_openlist_timeout_seconds" in data:
        t = int(data["media_openlist_timeout_seconds"])
        if t < 3 or t > 30:
            raise HTTPException(400, "请求超时须在 3 到 30 秒之间")
        data["media_openlist_timeout_seconds"] = t
    if "media_openlist_health_interval" in data:
        iv = int(data["media_openlist_health_interval"])
        if iv < 60 or iv > 3600:
            raise HTTPException(400, "巡检周期须在 60 到 3600 秒之间")
        data["media_openlist_health_interval"] = iv
    if "media_openlist_username" in data:
        u = str(data["media_openlist_username"] or "").strip()
        if not u:
            raise HTTPException(400, "管理员用户名不能为空")
        data["media_openlist_username"] = u

    for k, v in data.items():
        db.set_setting(k, v)
    ol.clear_cached_client()
    return {"ok": True, "config": _public_config()}


@router.get("/openlist/status")
def openlist_status():
    return ol.get_status()


@router.post("/openlist/probe")
async def openlist_probe():
    _check_throttle("probe", 5.0)
    return await asyncio.to_thread(ol.run_probe)


@router.get("/openlist/storages")
async def openlist_storages():
    cfg = ol.get_openlist_settings()
    if not cfg["enabled"]:
        raise HTTPException(400, "请先启用「OpenList 服务」")
    _check_throttle("storages", 5.0)
    try:
        items = await asyncio.to_thread(ol.get_client().storage_list)
        return {"ok": True, "items": items}
    except ol.OpenListError as exc:
        raise HTTPException(400, str(exc)) from exc


@router.post("/openlist/mapping/check")
async def openlist_mapping_check(body: MappingCheckIn):
    from ...pan115 import manager as _pan_mgr
    cfg = ol.get_openlist_settings()
    if not cfg["enabled"]:
        raise HTTPException(400, "请先启用「OpenList 服务」")
    _check_throttle("mapping_check", 5.0)
    aid = _pan_mgr.resolve_account_id(body.account_id)
    candidate_mount = body.fs_mount
    if candidate_mount is not None:
        try:
            candidate_mount = ol.normalize_fs_mount(candidate_mount)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
    res = await asyncio.to_thread(
        ol.check_account_mapping,
        aid,
        storage_id=body.storage_id,
        fs_mount=candidate_mount,
    )
    return {"ok": res.get("mapping") == "ok", "result": res}


@router.get("/openlist/credentials")
def get_openlist_credentials():
    cfg = ol.get_openlist_settings()
    st = ol.get_status()
    return {
        "configured": bool(ol.read_admin_password()),
        "username": cfg["username"],
        "need_2fa": st.get("auth") == "need_2fa",
    }


@router.post("/openlist/credentials")
async def save_openlist_credentials(body: OpenListCredIn):
    _check_throttle("credentials", 5.0)
    pwd = str(body.password or "").strip()
    if not pwd:
        raise HTTPException(400, "管理员密码不能为空")
    cfg = ol.get_openlist_settings()
    target_url = cfg["internal_url"]
    if body.internal_url is not None:
        try:
            target_url = ol.validate_internal_url(body.internal_url)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
    username = str(body.username or cfg["username"] or "admin").strip() or "admin"

    test_cli = ol.OpenListClient(
        base_url=target_url,
        username=username,
        password=pwd,
        timeout=cfg["timeout_seconds"],
        verify_tls=cfg["verify_tls"],
    )
    try:
        await asyncio.to_thread(test_cli.login, body.otp_code)
    except ol.OpenListNeed2FA as exc:
        raise HTTPException(400, f"需要两步验证码：{exc}") from exc
    except ol.OpenListError as exc:
        raise HTTPException(400, f"OpenList 登录验证失败：{exc}") from exc

    db.set_setting("media_openlist_username", username)
    if body.internal_url is not None:
        db.set_setting("media_openlist_internal_url", target_url)
    ol.write_admin_password(pwd)
    return {"ok": True, "configured": True, "username": username}


@router.delete("/openlist/credentials")
def delete_openlist_credentials():
    ol.clear_admin_password()
    return {"ok": True, "configured": False}


@router.post("/openlist/login-test")
async def test_openlist_login(body: OpenListCredIn):
    _check_throttle("login_test", 5.0)
    pwd = str(body.password or "").strip()
    if not pwd:
        raise HTTPException(400, "请输入要测试的管理员密码")
    cfg = ol.get_openlist_settings()
    target_url = cfg["internal_url"]
    if body.internal_url is not None:
        try:
            target_url = ol.validate_internal_url(body.internal_url)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
    username = str(body.username or cfg["username"] or "admin").strip() or "admin"
    test_cli = ol.OpenListClient(
        base_url=target_url,
        username=username,
        password=pwd,
        timeout=cfg["timeout_seconds"],
        verify_tls=cfg["verify_tls"],
    )
    try:
        await asyncio.to_thread(test_cli.login, body.otp_code)
        return {"ok": True, "msg": "OpenList 登录验证通过"}
    except ol.OpenListNeed2FA as exc:
        raise HTTPException(400, f"需要两步验证码：{exc}") from exc
    except ol.OpenListError as exc:
        raise HTTPException(400, f"登录失败：{exc}") from exc
