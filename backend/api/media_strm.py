"""媒体刮削 STRM / OpenList / Emby 联动路由与设置校验。"""

import asyncio
import time

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from backend import database as db
from backend.api.manage._common import _like_escape
from backend.core import transfer_gate
from backend.pan115 import manager as pan_mgr
from backend.worker import media_worker
from backend.worker.media_worker import strm as media_strm

router = APIRouter()


def _report_cache(key: str) -> tuple[int, object]:
    """读取当前工作区的战报缓存；仅默认工作区回退到旧版全局战报。"""
    aid = pan_mgr.resolve_account_id(None)
    rep = db.get_account_setting(aid, key, None)
    if (not isinstance(rep, dict) or not rep.get("batch_id")) and aid == db.get_default_account_id():
        rep = db.get_setting(key, None)
    return aid, rep


def _valid_http_url(url: str) -> bool:
    from urllib.parse import urlparse
    try:
        p = urlparse(str(url or "").strip())
        return p.scheme.lower() in ("http", "https") and bool(p.hostname)
    except Exception:
        return False


def _validate_safe_http_url(url: str, label: str, *, allow_loopback: bool = True) -> None:
    """拦截非法协议、链路本地云元数据 IP 及未指定地址，防止 SSRF。"""
    from ..core.url_safety import validate_outbound_http_url

    if not allow_loopback and media_strm._is_loopback_host(url):
        raise HTTPException(400, f"{label} 不允许指向本机回环地址")
    try:
        validate_outbound_http_url(url, label=label, allow_loopback=allow_loopback)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


class EmbyKeyIn(BaseModel):
    media_emby_api_key: str
    media_emby_url: str | None = None


def _validate_rel_pan_path(raw: str, label: str) -> None:
    s = str(raw or "")
    if "\x00" in s or "\\" in s:
        raise HTTPException(400, f"{label}不能包含空字符或反斜杠")
    segs = [x for x in s.split("/") if x]
    if any(x in (".", "..") for x in segs):
        raise HTTPException(400, f"{label}不能包含 . 或 .. 路径段")


def validate_and_normalize_strm_settings(data: dict, account_id: int | None = None) -> list[str]:
    """规范化并强校验 STRM / OpenList / Emby 联动参数，返回非阻断提醒列表。"""
    warnings: list[str] = []
    aid = pan_mgr.resolve_account_id(account_id)
    if "media_strm_openlist_url" in data:
        data["media_strm_openlist_url"] = media_strm.normalize_openlist_url(data["media_strm_openlist_url"] or "")
    if "media_strm_openlist_mount" in data:
        _validate_rel_pan_path(data["media_strm_openlist_mount"] or "", "OpenList 挂载路径")
        data["media_strm_openlist_mount"] = media_strm.normalize_mount_prefix(data["media_strm_openlist_mount"] or "")
    if "media_strm_pan_root" in data:
        _validate_rel_pan_path(data["media_strm_pan_root"] or "", "115 根路径剥离")
        data["media_strm_pan_root"] = media_strm.normalize_pan_root(data["media_strm_pan_root"] or "")
    if "media_openlist_fs_mount" in data:
        from .. import openlist as ol
        try:
            data["media_openlist_fs_mount"] = ol.normalize_fs_mount(data["media_openlist_fs_mount"] or "")
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
    if "media_emby_url" in data:
        data["media_emby_url"] = str(data["media_emby_url"] or "").strip().rstrip("/")
    if "media_emby_api_key" in data:
        cleaned_key = str(data["media_emby_api_key"] or "").strip()
        if cleaned_key:
            data["media_emby_api_key"] = cleaned_key
        else:
            data.pop("media_emby_api_key", None)

    eff_strm_on = bool(data.get("media_strm_enabled", db.get_account_setting(aid, "media_strm_enabled", False)))
    stored_mode = db.get_account_setting(aid, "media_strm_mode", "")
    eff_ol_url_pre = str(data.get("media_strm_openlist_url", db.get_account_setting(aid, "media_strm_openlist_url", "")) or "").strip()
    eff_ol_mount_pre = str(data.get("media_strm_openlist_mount", db.get_account_setting(aid, "media_strm_openlist_mount", "")) or "").strip()
    eff_gw_url_pre = str(data.get("media_strm_gateway_url", db.get_account_setting(aid, "media_strm_gateway_url", "")) or "").strip()
    if "media_strm_mode" in data:
        eff_mode = str(data["media_strm_mode"] or "").strip().lower()
    elif stored_mode in ("gateway", "openlist"):
        eff_mode = str(stored_mode)
    elif (eff_ol_url_pre or eff_ol_mount_pre) and not eff_gw_url_pre:
        eff_mode = "openlist"
    else:
        eff_mode = "gateway"
    if eff_mode not in ("gateway", "openlist"):
        raise HTTPException(400, "STRM 模式只能为 gateway 或 openlist")
    if "media_strm_gateway_url" in data:
        data["media_strm_gateway_url"] = media_strm.normalize_gateway_url(data["media_strm_gateway_url"] or "")
    if "media_strm_cache_ttl_min" in data:
        data["media_strm_cache_ttl_min"] = max(10, min(45, int(data["media_strm_cache_ttl_min"])))
    if "media_strm_acl_selected_presets" in data:
        from ..pan115 import direct_link_presets as _dlp
        clean_pids: list[str] = []
        seen_pids: set[str] = set()
        for raw_pid in (data["media_strm_acl_selected_presets"] or [])[:100]:
            pid = str(raw_pid or "").strip()
            if pid in _dlp.VALID_PRESET_IDS and pid not in seen_pids:
                seen_pids.add(pid)
                clean_pids.append(pid)
        data["media_strm_acl_selected_presets"] = clean_pids
    if "media_strm_acl_rules" in data:
        cleaned_rules: list[dict] = []
        for item in (data["media_strm_acl_rules"] or [])[:200]:
            if not isinstance(item, dict):
                continue
            pat = str(item.get("pattern") or "").strip()[:120]
            if not pat:
                continue
            cleaned_rules.append({
                "pattern": pat,
                "note": str(item.get("note") or "").strip()[:80],
                "enabled": bool(item.get("enabled", True)),
            })
        data["media_strm_acl_rules"] = cleaned_rules

    eff_region = str(data.get("media_strm_deploy_region", db.get_setting("media_strm_deploy_region", "domestic")) or "domestic").strip().lower()
    if eff_region not in ("domestic", "overseas"):
        raise HTTPException(400, "部署网络环境只能为 domestic 或 overseas")
    eff_channel = str(data.get("media_strm_link_channel", db.get_account_setting(aid, "media_strm_link_channel", "p115_cookie")) or "p115_cookie").strip().lower()
    if eff_channel not in ("p115_cookie", "openlist", "p115_open"):
        raise HTTPException(400, "无效的取链通道")
    if eff_region == "overseas" and eff_mode == "gateway" and eff_channel == "p115_cookie":
        # 切换全局海外隔离时不允许静默保留 Cookie 302 组合
        raise HTTPException(400, "海外隔离模式下严禁使用「p115 Cookie 直取」作为 302 通道，请改为「OpenList 内网代取」")

    eff_allow_lb = bool(data.get("media_strm_gateway_allow_loopback", db.get_account_setting(aid, "media_strm_gateway_allow_loopback", False)))
    eff_gw_url = str(data.get("media_strm_gateway_url", db.get_account_setting(aid, "media_strm_gateway_url", "")) or "").strip()
    if eff_mode == "gateway" and (eff_strm_on or eff_gw_url):
        if not _valid_http_url(eff_gw_url):
            raise HTTPException(400, "内置 302 网关外部访问地址须为以 http:// 或 https:// 开头的有效 URL")
        if not eff_allow_lb and media_strm._is_loopback_host(eff_gw_url):
            raise HTTPException(400, "网关地址不能填写 127.0.0.1 或 localhost（如仅同机 Docker 内网 Emby 拉取请开启「允许本机回环」）")
        _validate_safe_http_url(eff_gw_url, "内置 302 网关地址", allow_loopback=eff_allow_lb)
    if eff_mode == "gateway" and eff_strm_on and eff_region == "overseas" and eff_channel == "openlist":
        from .. import openlist as ol
        ol_cfg = ol.get_openlist_settings()
        if not ol_cfg.get("enabled") or not ol.read_admin_password():
            raise HTTPException(400, "海外隔离模式下开启内置 302 前，请先启用 OpenList 服务并配置管理员凭据")
        eff_fs_mount = str(data.get("media_openlist_fs_mount", db.get_account_setting(aid, "media_openlist_fs_mount", "")) or "").strip()
        if not eff_fs_mount:
            raise HTTPException(400, "海外隔离模式下开启内置 302 前，必须先绑定当前工作区的 OpenList 存储挂载映射")

    eff_ol_url = str(data.get("media_strm_openlist_url", db.get_account_setting(aid, "media_strm_openlist_url", "")) or "").strip()
    eff_ol_mount = str(data.get("media_strm_openlist_mount", db.get_account_setting(aid, "media_strm_openlist_mount", "")) or "").strip()
    if (eff_mode == "openlist" and eff_strm_on) or eff_ol_url:
        if not _valid_http_url(eff_ol_url):
            raise HTTPException(400, "OpenList 公网地址须为以 http:// 或 https:// 开头的有效 URL")
        if media_strm._is_loopback_host(eff_ol_url):
            raise HTTPException(400, "OpenList 地址不能填写 127.0.0.1 或 localhost，否则手机/电视播放器 302 后无法访问")
        _validate_safe_http_url(eff_ol_url, "OpenList 地址", allow_loopback=False)
    if eff_mode == "openlist" and eff_strm_on and not eff_ol_mount:
        raise HTTPException(400, "开启 OpenList 兼容模式 .strm 生成时，必须填写 OpenList 挂载路径前缀（如 /d/115媒体库）")

    eff_emby_refresh = bool(data.get("media_emby_auto_refresh", db.get_account_setting(aid, "media_emby_auto_refresh", False)))
    eff_emby_url = str(data.get("media_emby_url", db.get_account_setting(aid, "media_emby_url", "")) or "").strip()
    eff_emby_key = str(data.get("media_emby_api_key", db.get_account_setting(aid, "media_emby_api_key", "")) or "").strip()
    if eff_emby_refresh or eff_emby_url:
        if not _valid_http_url(eff_emby_url):
            raise HTTPException(400, "请填写有效的 Emby 服务地址（以 http:// 或 https:// 开头）")
        _validate_safe_http_url(eff_emby_url, "Emby 服务地址", allow_loopback=True)
        if not eff_emby_key:
            raise HTTPException(400, "Emby API Key 为必填项，请先填写并保存 Emby API Key")
    if eff_region == "overseas":
        for other in db.list_accounts(enabled_only=True):
            o_aid = int(other["id"])
            if o_aid == aid:
                continue
            o_mode = str(db.get_account_setting(o_aid, "media_strm_mode", "gateway") or "gateway").strip().lower()
            o_ch = str(db.get_account_setting(o_aid, "media_strm_link_channel", "p115_cookie") or "p115_cookie").strip().lower()
            if o_mode == "gateway" and o_ch == "p115_cookie":
                warnings.append(f"工作区「{other.get('name') or o_aid}」仍为 Cookie 通道；海外隔离运行时已强制阻断，请前往该工作区改用 OpenList 内网代取")
    return warnings


def validate_media_schedule_settings(data: dict, account_id: int | None = None) -> None:
    """严格门禁校验：开启定时整理/自动增量刮削前，校验对应总开关、TMDB 与启用规则是否就绪。"""
    aid = pan_mgr.resolve_account_id(account_id)
    eff_org_on = bool(data.get("media_organize_enabled", db.get_setting("media_organize_enabled", False)))
    if not eff_org_on and "media_organize_schedule_enabled" not in data:
        data["media_organize_schedule_enabled"] = False
    check_org_sched = ("media_organize_schedule_enabled" in data) or ("media_organize_enabled" in data and eff_org_on)
    if check_org_sched and bool(data.get("media_organize_schedule_enabled", db.get_setting("media_organize_schedule_enabled", False))):
        if not eff_org_on:
            raise HTTPException(400, "开启「定时整理」前，请先开启「目录整理」功能总开关")
        org_row = db.query("SELECT count(*) c FROM media_rules WHERE account_id=? AND enabled=1 AND organize_enabled=1", (aid,), one=True)
        if int((org_row["c"] if org_row else 0) or 0) <= 0:
            raise HTTPException(400, "开启「定时整理」前，请先在「目录整理」中添加并启用至少 1 条整理规则")

    eff_scr_on = bool(data.get("media_scrape_enabled", db.get_setting("media_scrape_enabled", False)))
    if not eff_scr_on and "media_scrape_auto_on_new" not in data:
        data["media_scrape_auto_on_new"] = False
    check_scr_auto = ("media_scrape_auto_on_new" in data) or ("media_scrape_enabled" in data and eff_scr_on)
    if check_scr_auto and bool(data.get("media_scrape_auto_on_new", db.get_setting("media_scrape_auto_on_new", False))):
        if not eff_scr_on:
            raise HTTPException(400, "开启「新片/洗版自动增量刮削」前，请先开启「媒体刮削」功能总开关")
        if not str(db.get_setting("tmdb_api_key", "") or "").strip():
            raise HTTPException(400, "开启「新片/洗版自动增量刮削」前，请先在「订阅追剧」配置 TMDB API Key")
        scr_row = db.query("SELECT count(*) c FROM media_rules WHERE account_id=? AND enabled=1 AND scrape_enabled=1", (aid,), one=True)
        if int((scr_row["c"] if scr_row else 0) or 0) <= 0:
            raise HTTPException(400, "开启「新片/洗版自动增量刮削」前，请先在「媒体刮削」中添加并启用至少 1 条刮削目录")

    eff_strm_on = bool(data.get("media_strm_enabled", db.get_account_setting(aid, "media_strm_enabled", False)))
    if (not eff_strm_on or not eff_scr_on) and "media_strm_auto_on_scrape" not in data:
        data["media_strm_auto_on_scrape"] = False
    if bool(data.get("media_strm_auto_on_scrape", db.get_account_setting(aid, "media_strm_auto_on_scrape", False))):
        if not eff_strm_on:
            raise HTTPException(400, "开启「刮削后自动增量生成 STRM」前，请先开启「STRM 生成」功能总开关")
        if not eff_scr_on:
            raise HTTPException(400, "开启「刮削后自动增量生成 STRM」前，请先开启「媒体刮削」功能总开关")
        if not str(db.get_setting("tmdb_api_key", "") or "").strip():
            raise HTTPException(400, "开启「刮削后自动增量生成 STRM」前，请先在「订阅追剧」配置 TMDB API Key")
        scr_row = db.query("SELECT count(*) c FROM media_rules WHERE account_id=? AND enabled=1 AND scrape_enabled=1", (aid,), one=True)
        if int((scr_row["c"] if scr_row else 0) or 0) <= 0:
            raise HTTPException(400, "开启「刮削后自动增量生成 STRM」前，请先在「媒体刮削」中添加并启用至少 1 条刮削目录")


@router.post("/emby/key")
def save_emby_key(body: EmbyKeyIn):
    aid = pan_mgr.resolve_account_id(None)
    key = str(body.media_emby_api_key or "").strip()
    if not key:
        raise HTTPException(400, "Emby API Key 为必填项，不能为空")
    if body.media_emby_url is not None:
        url = str(body.media_emby_url or "").strip().rstrip("/")
        if url and not _valid_http_url(url):
            raise HTTPException(400, "Emby 服务地址须为有效的 http:// 或 https:// 地址")
        if url:
            _validate_safe_http_url(url, "Emby 服务地址", allow_loopback=True)
        db.set_account_setting(aid, "media_emby_url", url)
    db.set_account_setting(aid, "media_emby_api_key", key)
    return {"ok": True, "media_emby_api_key_configured": True}


@router.delete("/emby/key")
def clear_emby_key():
    aid = pan_mgr.resolve_account_id(None)
    db.set_account_setting(aid, "media_emby_api_key", "")
    if bool(db.get_account_setting(aid, "media_emby_auto_refresh", False)):
        db.set_account_setting(aid, "media_emby_auto_refresh", False)
    return {"ok": True, "media_emby_api_key_configured": False}


@router.post("/strm/rebuild")
async def rebuild_strm_files():
    if not await asyncio.to_thread(media_worker.is_system_running):
        raise HTTPException(400, "系统处于停止状态，请先在顶栏点击「开始运行」后再执行 STRM 生成")
    aid = pan_mgr.resolve_account_id(None)
    settings = await asyncio.to_thread(media_worker.get_media_settings, account_id=aid)
    if not bool(settings.get("media_strm_enabled")):
        raise HTTPException(400, "「STRM 生成」功能总开关已关闭，请先在「策略与设置」中开启")
    blocked = media_strm.check_strm_prerequisites(settings)
    if blocked:
        raise HTTPException(400, blocked)
    if transfer_gate.is_exclusive_busy(account_id=aid):
        mode_label = transfer_gate.get_active_mode_label(account_id=aid)
        raise HTTPException(409, f"当前有互斥任务（{mode_label}）正在排队或执行中，请等待结束后再执行 STRM 生成")
    ref_key = f"strm:{aid}"
    t = media_worker._ACTIVE_TASK_REF.get(ref_key)
    if t and not t.done():
        raise HTTPException(409, "STRM 生成已在执行队列中")
    media_worker._ACTIVE_TASK_REF[ref_key] = asyncio.create_task(
        media_worker.execute_strm_rebuild_queue(trigger="manual", account_id=aid)
    )
    return {"ok": True, "msg": "已发起 STRM 生成/重建：正在后台按序写入本地 .strm 文件"}


@router.get("/strm/logs")
def list_strm_logs(action: str = "", search: str = "", page: int = 1, page_size: int = 30):
    from backend.pan115 import manager as _pan_mgr
    aid = _pan_mgr.resolve_account_id(None)
    where = ["account_id=?"]
    params: list = [aid]
    if action:
        where.append("action=?")
        params.append(action)
    if search.strip():
        kw = f"%{_like_escape(search.strip()[:100])}%"
        where.append("(title LIKE ? ESCAPE '\\' OR strm_path LIKE ? ESCAPE '\\' OR strm_url LIKE ? ESCAPE '\\' OR detail LIKE ? ESCAPE '\\')")
        params.extend([kw, kw, kw, kw])
    w = " AND ".join(where)
    total = db.query(f"SELECT count(*) c FROM media_strm_logs WHERE {w}", tuple(params), one=True)["c"]
    ps = max(10, min(100, int(page_size or 30)))
    pg = max(1, int(page or 1))
    rows = db.query(
        f"SELECT * FROM media_strm_logs WHERE {w} ORDER BY id DESC LIMIT ? OFFSET ?",
        (*params, ps, (pg - 1) * ps),
    )
    return {"total": total, "items": [dict(r) for r in rows]}


@router.delete("/strm/logs")
def clear_strm_logs():
    from backend.core import transfer_gate
    from backend.pan115 import manager as _pan_mgr
    aid = _pan_mgr.resolve_account_id(None)
    if transfer_gate.is_exclusive_busy(account_id=aid) and transfer_gate.get_active_mode(account_id=aid) == "strm":
        raise HTTPException(409, "当前正在执行 STRM 生成任务，请等待完成后再清空日志")
    db.execute("DELETE FROM media_strm_logs WHERE account_id=?", (aid,))
    return {"ok": True}


@router.get("/strm/audit")
async def audit_local_strm():
    """纯本地抽样检测当前工作区 `.strm` 一致性（0 网络请求、0 115 请求）。"""
    from backend.worker.media_worker import strm_audit
    aid = pan_mgr.resolve_account_id(None)
    settings = await asyncio.to_thread(media_worker.get_media_settings, account_id=aid)
    return await asyncio.to_thread(strm_audit.audit_local_strm_files, settings)


@router.get("/strm/latest-report")
def get_latest_strm_report():
    """返回最近一轮 STRM 生成战报（含 Emby 联动状态与按作品聚合的最多前 20 部摘要）。"""
    aid, rep = _report_cache("media_strm_last_report")
    if not isinstance(rep, dict) or not rep.get("batch_id"):
        row = db.query(
            "SELECT MAX(created_at) AS finished_at, COUNT(*) AS files_written "
            "FROM media_strm_logs WHERE account_id=? AND action IN ('generate','rebuild')",
            (aid,),
            one=True,
        )
        if not row or not row["finished_at"]:
            return {"empty": True}
        rep = {
            "batch_id": "latest",
            "trigger": "manual",
            "outcome": "done",
            "finished_at": float(row["finished_at"] or 0),
            "elapsed_sec": 0,
            "tasks_ok": 0,
            "files_written": int(row["files_written"] or 0),
            "emby_status": "disabled",
            "total_groups": 0,
            "groups": [],
        }
    return {"empty": False, **rep}


@router.get("/organize/latest-report")
def get_latest_organize_report():
    """返回最近一轮目录整理战报（不论手动或定时，仅取最新一轮；附带该批次当前可撤销数）。"""
    aid, rep = _report_cache("media_organize_last_report")
    if not isinstance(rep, dict) or not rep.get("batch_id"):
        row = db.query(
            "SELECT batch_id, MAX(created_at) AS finished_at, "
            "SUM(CASE WHEN COALESCE(status,'done')='done' THEN 1 ELSE 0 END) AS done, "
            "SUM(CASE WHEN status='skipped' THEN 1 ELSE 0 END) AS skipped, "
            "SUM(CASE WHEN status='failed' THEN 1 ELSE 0 END) AS failed "
            "FROM organized_records WHERE account_id=? AND (action IS NULL OR action != 'auto_move') AND batch_id != '' "
            "GROUP BY batch_id ORDER BY MAX(id) DESC LIMIT 1",
            (aid,),
            one=True,
        )
        if not row:
            return {"empty": True}
        bid = str(row["batch_id"] or "")
        rep = {
            "batch_id": bid,
            "trigger": "manual",
            "outcome": "done",
            "finished_at": float(row["finished_at"] or 0),
            "elapsed_sec": 0,
            "done": int(row["done"] or 0),
            "unorganized": 0,
            "skipped": int(row["skipped"] or 0),
            "failed": int(row["failed"] or 0),
            "removed_dirs": 0,
            "total_groups": 0,
            "groups": [],
        }
    bid = str(rep.get("batch_id") or "")
    active_cnt = 0
    undone_cnt = 0
    if bid:
        st = db.query(
            "SELECT SUM(CASE WHEN COALESCE(status,'done')='done' AND undone=0 THEN 1 ELSE 0 END) AS active_cnt, "
            "SUM(CASE WHEN COALESCE(status,'done')='done' AND undone=1 THEN 1 ELSE 0 END) AS undone_cnt "
            "FROM organized_records WHERE account_id=? AND batch_id=? AND (action IS NULL OR action != 'auto_move')",
            (aid, bid),
            one=True,
        )
        if st:
            active_cnt = int(st["active_cnt"] or 0)
            undone_cnt = int(st["undone_cnt"] or 0)
    return {
        "empty": False,
        **rep,
        "active_count": active_cnt,
        "undone_count": undone_cnt,
    }


@router.get("/records/paged")
def list_organize_records_paged(
    undone: str = "all",
    status: str = "",
    search: str = "",
    page: int = 1,
    page_size: int = 30,
):
    aid = pan_mgr.resolve_account_id(None)
    where = ["account_id=?", "(action IS NULL OR action != 'auto_move')"]
    params: list = [aid]
    st_val = str(status or "").strip()
    if st_val == "done":
        where.append("COALESCE(status,'done')='done' AND undone=0")
    elif st_val == "skipped":
        where.append("status='skipped'")
    elif st_val == "failed":
        where.append("status='failed'")
    elif st_val == "undone":
        where.append("undone=1")
    elif st_val:
        raise HTTPException(400, f"无效的状态筛选值: {st_val}")
    if undone in ("0", "1") and st_val not in ("done", "undone"):
        where.append("undone=?")
        params.append(int(undone))
    if search.strip():
        kw = f"%{_like_escape(search.strip()[:100])}%"
        where.append("(orig_name LIKE ? ESCAPE '\\' OR orig_path LIKE ? ESCAPE '\\' OR dest_path LIKE ? ESCAPE '\\' OR dest_name LIKE ? ESCAPE '\\' OR note LIKE ? ESCAPE '\\')")
        params.extend([kw, kw, kw, kw, kw])
    w = " AND ".join(where)
    total = db.query(f"SELECT count(*) c FROM organized_records WHERE {w}", tuple(params), one=True)["c"]
    ps = max(10, min(100, int(page_size or 30)))
    pg = max(1, int(page or 1))
    rows = db.query(
        f"SELECT * FROM organized_records WHERE {w} ORDER BY id DESC LIMIT ? OFFSET ?",
        (*params, ps, (pg - 1) * ps),
    )
    return {"total": total, "items": [dict(r) for r in rows]}


@router.get("/scrape/latest-report")
def get_latest_scrape_report():
    """返回最近一轮媒体刮削战报（不论手动、自动增量还是队列提交，仅取最新一轮）。"""
    aid, rep = _report_cache("media_scrape_last_report")
    if not isinstance(rep, dict) or not rep.get("batch_id"):
        row = db.query(
            "SELECT MAX(COALESCE(finished_at, updated_at, created_at)) AS finished_at, "
            "SUM(CASE WHEN status='done' THEN 1 ELSE 0 END) AS done_cnt, "
            "SUM(CASE WHEN status='need_confirm' THEN 1 ELSE 0 END) AS confirm_cnt, "
            "SUM(CASE WHEN status='skipped' THEN 1 ELSE 0 END) AS skip_cnt, "
            "SUM(CASE WHEN status='failed' THEN 1 ELSE 0 END) AS fail_cnt "
            "FROM media_tasks WHERE account_id=? AND task_kind='scrape' AND status IN ('done','need_confirm','skipped','failed')",
            (aid,),
            one=True,
        )
        if not row or not row["finished_at"]:
            return {"empty": True}
        rep = {
            "batch_id": "latest",
            "trigger": "manual",
            "mode": "scan_and_run",
            "outcome": "done",
            "finished_at": float(row["finished_at"] or 0),
            "elapsed_sec": 0,
            "done": int(row["done_cnt"] or 0),
            "need_confirm": int(row["confirm_cnt"] or 0),
            "skipped": int(row["skip_cnt"] or 0),
            "failed": int(row["fail_cnt"] or 0),
            "unscraped": int(row["skip_cnt"] or 0) + int(row["fail_cnt"] or 0),
            "removed_dirs": 0,
            "total_groups": 0,
            "groups": [],
        }
    return {"empty": False, **rep}


@router.get("/scrape/records")
def list_scrape_records(status: str = "", search: str = "", page: int = 1, page_size: int = 30):
    aid = pan_mgr.resolve_account_id(None)
    where = ["account_id=?", "task_kind='scrape'"]
    params: list = [aid]
    if status:
        where.append("status=?")
        params.append(status)
    if search.strip():
        kw = f"%{_like_escape(search.strip()[:100])}%"
        where.append("(orig_name LIKE ? ESCAPE '\\' OR selected_title LIKE ? ESCAPE '\\' OR target_path LIKE ? ESCAPE '\\' OR target_name LIKE ? ESCAPE '\\' OR error LIKE ? ESCAPE '\\')")
        params.extend([kw, kw, kw, kw, kw])
    w = " AND ".join(where)
    total = db.query(f"SELECT count(*) c FROM media_tasks WHERE {w}", tuple(params), one=True)["c"]
    ps = max(10, min(100, int(page_size or 30)))
    pg = max(1, int(page or 1))
    rows = db.query(
        f"SELECT id, status, media_type, orig_name, orig_path, target_path, target_name, "
        f"selected_tmdb_id, selected_kind, selected_title, selected_year, select_source, "
        f"local_meta_dir, error, created_at, updated_at, finished_at "
        f"FROM media_tasks WHERE {w} ORDER BY id DESC LIMIT ? OFFSET ?",
        (*params, ps, (pg - 1) * ps),
    )
    return {"total": total, "items": [dict(r) for r in rows]}


_last_strm_check_at: dict[int, float] = {}


@router.post("/strm/check")
async def check_strm_pipeline(body: dict | None = None):
    aid = pan_mgr.resolve_account_id(None)
    now = time.monotonic()
    if now - _last_strm_check_at.get(aid, 0.0) < 3.0:
        raise HTTPException(429, "自检操作过于频繁，请 3 秒后再试")
    _last_strm_check_at[aid] = now
    settings = await asyncio.to_thread(media_worker.get_media_settings, account_id=aid)
    override_strm = False
    if isinstance(body, dict):
        saved_emby_url = str(settings.get("media_emby_url") or "").strip().rstrip("/")
        override_emby_url = str(body.get("media_emby_url") or "").strip().rstrip("/")
        override_emby_key = str(body.get("media_emby_api_key") or "").strip()
        url_checks: list[tuple[str, str, bool]] = []
        for k in ("media_strm_openlist_url", "media_emby_url"):
            if k in body and str(body[k] or "").strip():
                url_checks.append((
                    str(body[k]),
                    "OpenList 地址" if k == "media_strm_openlist_url" else "Emby 服务地址",
                    k != "media_strm_openlist_url",
                ))
        if url_checks:
            def _run_url_checks():
                for raw_u, lbl, allow_lb in url_checks:
                    _validate_safe_http_url(raw_u, lbl, allow_loopback=allow_lb)
            await asyncio.to_thread(_run_url_checks)
        # 防止覆盖 Emby 地址但未传 Key 时把已保存的 Emby Key 发送到任意目标
        if override_emby_url and override_emby_url != saved_emby_url and not override_emby_key:
            settings["media_emby_api_key"] = ""
            settings["_emby_url_changed_no_key"] = True
        for k in (
            "media_strm_deploy_region",
            "media_strm_mode",
            "media_strm_gateway_url",
            "media_strm_gateway_allow_loopback",
            "media_strm_link_channel",
            "media_strm_openlist_url",
            "media_strm_openlist_mount",
            "media_strm_pan_root",
            "media_openlist_fs_mount",
            "media_strm_acl_mode",
            "media_strm_acl_block_empty_ua",
            "media_strm_acl_preset_downloaders",
            "media_strm_acl_preset_browsers",
            "media_strm_acl_preset_probes",
            "media_strm_acl_selected_presets",
            "media_strm_acl_rules",
            "media_emby_url",
            "media_emby_api_key",
        ):
            if k == "media_strm_pan_root":
                if k in body and body[k] is not None:
                    settings[k] = str(body[k] or "").strip()
                    override_strm = True
            elif k in ("media_strm_gateway_allow_loopback", "media_strm_acl_block_empty_ua", "media_strm_acl_preset_downloaders", "media_strm_acl_preset_browsers", "media_strm_acl_preset_probes", "media_strm_acl_selected_presets", "media_strm_acl_rules"):
                if k in body and body[k] is not None:
                    settings[k] = body[k]
            elif k in body and str(body[k] or "").strip():
                settings[k] = body[k]
                if k in ("media_strm_openlist_url", "media_strm_openlist_mount"):
                    override_strm = True
    if override_strm:
        settings["_override_strm_keys"] = True
    return await asyncio.to_thread(media_strm.check_strm_pipeline, settings)
