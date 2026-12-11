"""WebDAV 云端备份 API：配置管理/连通性测试/远端备份列表/即时整机备份上传/远端恢复拉取。"""
from __future__ import annotations

import asyncio
import shutil
import tempfile
import time
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from pydantic import BaseModel, Field

from ... import auth, database as db
from ...core import migration_bundle, webdav
from ...core.executors import run_ext_thread
from ..deps import require_user
from ._common import _client_ip, _set_auth_cookie, _set_poster_cookie, _web_username

router = APIRouter(prefix="/backup/webdav")


def _safe_backup_filename(filename: str) -> str:
    """校验远端备份文件名：仅接受本系统生成的 autosave_*.zip，阻断路径穿越。"""
    fn = str(filename or "").strip()
    if (not fn.startswith("autosave_") or not fn.lower().endswith(".zip")
            or "/" in fn or "\\" in fn or ".." in fn):
        raise HTTPException(400, "非法的备份文件名")
    return fn


def _validate_webdav_url(url: str) -> None:
    """校验 WebDAV 地址协议并拦截回环与链路本地元数据地址（含 DNS 解析校验，允许局域网 NAS）。"""
    import ipaddress
    import socket
    from urllib.parse import urlparse

    p = urlparse(str(url or "").strip())
    if p.scheme.lower() not in ("http", "https") or not p.hostname:
        raise HTTPException(400, "WebDAV 服务地址须为有效的 http:// 或 https:// URL")
    host = p.hostname.strip().lower()
    if host in ("localhost", "0.0.0.0") or host.endswith(".localhost"):
        raise HTTPException(400, "WebDAV 服务地址不允许指向本机回环地址")

    def _check_ip(ip_str: str) -> None:
        ip = ipaddress.ip_address(ip_str)
        if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped:
            ip = ip.ipv4_mapped
        if ip.is_loopback or ip.is_link_local or ip.is_unspecified:
            raise HTTPException(400, "WebDAV 服务地址不允许指向回环或链路本地元数据地址")

    try:
        _check_ip(host)
    except ValueError:
        try:
            infos = socket.getaddrinfo(host, None)
        except OSError:
            return
        for info in infos:
            addr = info[4][0].split("%", 1)[0]
            try:
                _check_ip(addr)
            except ValueError:
                continue


@router.get("/config")
def get_config(_=Depends(require_user)):
    """获取当前 WebDAV 备份配置（密码脱敏）。"""
    return webdav.get_webdav_config()


def _norm_webdav_root_dir(raw: str) -> str:
    s = str(raw or "/115AutoSave_Backup").strip() or "/115AutoSave_Backup"
    if "\x00" in s or "\\" in s:
        raise HTTPException(400, "远端备份目录包含非法字符")
    segs = [x for x in s.split("/") if x]
    if any(x in (".", "..") for x in segs):
        raise HTTPException(400, "远端备份目录不能包含 . 或 .. 路径段")
    return "/" + "/".join(segs) if segs else "/115AutoSave_Backup"


@router.post("/config")
def save_config(body: dict, _=Depends(require_user)):
    """保存 WebDAV 备份配置（添加或更换必须先测试成功）。"""
    url = str(body.get("url") or "").strip()
    username = str(body.get("username") or "").strip()
    password = body.get("password")
    root_dir = _norm_webdav_root_dir(body.get("root_dir"))
    raw_keep = body.get("keep_count")
    try:
        keep_count = 10 if (raw_keep is None or raw_keep == "") else int(raw_keep)
    except (TypeError, ValueError):
        raise HTTPException(400, "保留份数必须是整数")
    if not (1 <= keep_count <= 100):
        raise HTTPException(400, "保留份数必须在 1 ~ 100 之间")
    auto_backup = bool(body.get("auto_backup_enabled", False))

    if not url or not username:
        raise HTTPException(400, "WebDAV 服务地址与用户名不能为空")
    _validate_webdav_url(url)

    last_ok = bool(db.get_setting("webdav_last_test_ok", False))
    tested_url = str(db.get_setting("webdav_tested_url", "") or "")
    tested_user = str(db.get_setting("webdav_tested_user", "") or "")

    clean_url = url.rstrip("/")
    if not last_ok or clean_url != tested_url.rstrip("/") or username != tested_user:
        raise HTTPException(400, "WebDAV 配置必须先点击「测试连接」验证通过后方可保存（更换配置同理）")

    return webdav.save_webdav_config(
        url=url,
        username=username,
        password=password,
        root_dir=root_dir,
        keep_count=keep_count,
        auto_backup_enabled=auto_backup,
    )


class WebDAVKeepCountBody(BaseModel):
    keep_count: int = Field(..., ge=1, le=100, description="定时备份保留份数（1~100）")


@router.patch("/keep_count")
def update_keep_count(body: WebDAVKeepCountBody, _=Depends(require_user)):
    """无需重新测试连接，单独更新 WebDAV 定时备份自动清理保留份数（1~100）。"""
    if not webdav.is_configured():
        raise HTTPException(400, "尚未配置有效的 WebDAV 服务器")
    val = int(body.keep_count)
    db.set_setting("webdav_keep_count", val)
    return {"ok": True, "keep_count": val}


@router.delete("/config")
def delete_config(_=Depends(require_user)):
    """清除已保存的 WebDAV 配置与凭据。"""
    return webdav.clear_webdav_config()


@router.post("/test")
async def test_connection(body: dict, _=Depends(require_user)):
    """测试 WebDAV 连通性与读写删权限（带耗时统计）。"""
    url = str(body.get("url") or "").strip()
    username = str(body.get("username") or "").strip()
    raw_pwd = str(body.get("password") or "")
    root_dir = _norm_webdav_root_dir(body.get("root_dir"))

    if not raw_pwd or raw_pwd == "******":
        # 仅当测试地址与已保存 WebDAV 地址一致时才复用已保存密码，防止向未验证的新地址泄露凭据
        saved_url = str(await asyncio.to_thread(db.get_setting, "webdav_url", "") or "").strip()
        if saved_url and url.rstrip("/") == saved_url.rstrip("/"):
            raw_pwd = str(await asyncio.to_thread(db.get_setting, "webdav_password", "") or "")
        else:
            raw_pwd = ""

    if not url or not username or not raw_pwd:
        raise HTTPException(400, "请完整填写 WebDAV 地址、用户名与应用密码后再进行测试")
    _validate_webdav_url(url)

    client = webdav.WebDAVClient(
        base_url=url,
        username=username,
        password=raw_pwd,
        root_dir=root_dir,
    )
    res = await run_ext_thread(client.test_connection)
    now_ts = time.time()
    res["tested_at"] = now_ts
    if res.get("ok"):
        await asyncio.to_thread(db.set_setting, "webdav_last_test_ok", True)
        await asyncio.to_thread(db.set_setting, "webdav_tested_url", url.rstrip("/"))
        await asyncio.to_thread(db.set_setting, "webdav_tested_user", username)
        await asyncio.to_thread(db.set_setting, "webdav_last_test_at", now_ts)
        await asyncio.to_thread(db.set_setting, "webdav_last_test_ms", res.get("elapsed_ms") or 0)
    else:
        saved_url = str(await asyncio.to_thread(db.get_setting, "webdav_url", "") or "").strip().rstrip("/")
        saved_user = str(await asyncio.to_thread(db.get_setting, "webdav_username", "") or "").strip()
        if (not saved_url) or (url.rstrip("/") == saved_url and username == saved_user):
            await asyncio.to_thread(db.set_setting, "webdav_last_test_ok", False)
            await asyncio.to_thread(db.set_setting, "webdav_tested_url", "")
            await asyncio.to_thread(db.set_setting, "webdav_tested_user", "")
    return res


@router.post("/export_now")
async def export_to_webdav(request: Request, body: dict | None = None, _=Depends(require_user)):
    """立即生成一份整机迁移包并直接流式上传至已配置的 WebDAV。"""
    client = webdav.create_configured_client()
    if not client:
        raise HTTPException(400, "尚未配置有效的 WebDAV 服务器或未保存应用密码")

    last_test_ok = bool(await asyncio.to_thread(db.get_setting, "webdav_last_test_ok", False))
    if not last_test_ok:
        raise HTTPException(400, "请先在上方点击「测试连接」并成功通过后，再执行 WebDAV 上传")

    payload = body or {}
    meta_mode = str(payload.get("meta_mode") or "nfo")
    slim_db = bool(payload.get("slim_db", True))
    include_credentials = bool(payload.get("include_credentials", False))

    if include_credentials:
        ip = _client_ip(request)
        if auth.login_throttled(ip):
            raise HTTPException(429, "密码错误次数过多，请 1 分钟后再试", headers={"Retry-After": "60"})
        pwd = str(payload.get("password") or "")
        stored_hash = str(await asyncio.to_thread(db.get_setting, "web_password_hash", "") or "")
        if not pwd or not auth.verify_password(pwd, stored_hash):
            auth.record_login_fail(ip)
            raise HTTPException(400, "导出含凭据与会话的迁移包前，必须输入正确的当前登录密码")

    def _do_build_and_upload():
        work_dir = None
        try:
            work_dir, zip_path, fname, _ = migration_bundle.build_migration_bundle(
                include_credentials=include_credentials,
                meta_mode=meta_mode,
                slim_db=slim_db,
                bundle_type="migration",
            )
            up_res = client.upload_file(zip_path, fname, kind="migration")
            return {
                "ok": True,
                "filename": fname,
                "bytes": up_res["bytes"],
                "elapsed_sec": up_res["elapsed_sec"],
                "pruned": 0,
            }
        finally:
            if work_dir and Path(work_dir).exists():
                shutil.rmtree(work_dir, ignore_errors=True)

    try:
        res = await run_ext_thread(_do_build_and_upload)
        await asyncio.to_thread(db.set_setting, "webdav_last_backup_at", time.time())
        await asyncio.to_thread(db.set_setting, "webdav_last_backup_status", f"成功 ({res['filename']})")
        return res
    except Exception as e:
        await asyncio.to_thread(db.set_setting, "webdav_last_backup_status", f"失败: {str(e)[:100]}")
        raise HTTPException(500, f"整机备份上传 WebDAV 失败: {str(e)[:200]}")


@router.get("/list")
async def list_webdav_backups(_=Depends(require_user)):
    """获取远端 WebDAV 备份目录下的迁移包列表（失败原因原样透出，便于用户排查）。"""
    client = webdav.create_configured_client()
    if not client:
        raise HTTPException(400, "尚未配置有效的 WebDAV 服务器：缺少服务地址/用户名/应用密码，请重新填写并测试连接")
    try:
        return await run_ext_thread(client.list_backups)
    except Exception as e:
        raise HTTPException(502, f"读取 WebDAV 备份列表失败：{str(e)[:200]}") from e


@router.post("/restore_preview")
async def restore_preview_from_webdav(
    filename: str = Query(..., description="远端备份文件名"),
    _=Depends(require_user),
):
    """从 WebDAV 下载指定的备份文件并解析结构供确认。"""
    fn = _safe_backup_filename(filename)
    client = webdav.create_configured_client()
    if not client:
        raise HTTPException(400, "尚未配置有效的 WebDAV 服务器")

    work_dir = Path(tempfile.mkdtemp(dir=migration_bundle.tmp_backup_root(), prefix="dav_prev_"))
    local_zip = work_dir / fn

    def _download_and_inspect():
        client.download_file(fn, local_zip)
        return migration_bundle.inspect_migration_bundle(local_zip, work_dir / "stage")

    try:
        info = await run_ext_thread(_download_and_inspect)
        if isinstance(info, dict):
            info.pop("staged_db", None)
            info.pop("manifest", None)
        return {"ok": True, "filename": fn, "preview": info}
    except ValueError as e:
        raise HTTPException(400, f"解析迁移包失败：{e}") from e
    finally:
        shutil.rmtree(work_dir, ignore_errors=True)


@router.post("/restore_apply")
async def restore_apply_from_webdav(
    request: Request,
    response: Response,
    filename: str = Query(..., description="远端备份文件名"),
    restore_credentials: bool = Query(False),
    restore_meta: bool = Query(True),
    _=Depends(require_user),
):
    """从 WebDAV 下载指定的备份文件并原子恢复到本地系统。"""
    fn = _safe_backup_filename(filename)
    client = webdav.create_configured_client()
    if not client:
        raise HTTPException(400, "尚未配置有效的 WebDAV 服务器")

    try:
        await asyncio.to_thread(db.ensure_restore_idle_guard)
    except ValueError as e:
        raise HTTPException(400, str(e)) from e

    work_dir = Path(tempfile.mkdtemp(dir=migration_bundle.tmp_backup_root(), prefix="dav_rest_"))
    local_zip = work_dir / fn

    try:
        await run_ext_thread(client.download_file, fn, local_zip)
        res = await migration_bundle.apply_migration_bundle(
            local_zip,
            restore_credentials=restore_credentials,
            restore_meta=restore_meta,
        )
        out = {"ok": True, **res}
        if res.get("restored_credentials"):
            new_token = auth.make_token(_web_username())
            _set_poster_cookie(response, request, new_token)
            _set_auth_cookie(response, request, new_token)
            out["token"] = new_token
        return out
    except ValueError as e:
        raise HTTPException(400, f"恢复迁移包失败：{e}") from e
    finally:
        shutil.rmtree(work_dir, ignore_errors=True)


@router.delete("/file")
async def delete_backup_file(
    filename: str = Query(..., description="要删除的远端备份文件名"),
    _=Depends(require_user),
):
    """删除 WebDAV 远端指定的备份文件（带文件名合法性校验）。"""
    fn = _safe_backup_filename(filename)

    client = webdav.create_configured_client()
    if not client:
        raise HTTPException(400, "尚未配置有效的 WebDAV 服务器或未保存应用密码")

    try:
        await run_ext_thread(client.delete_file, fn)
        return {"ok": True, "message": f"备份文件 {fn} 已成功删除"}
    except Exception as e:
        raise HTTPException(500, f"删除 WebDAV 备份文件失败: {str(e)[:100]}")
