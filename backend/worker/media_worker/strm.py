"""本地 `.strm` 生成、OpenList 302 校验与 Emby 媒体库联动模块。"""

import asyncio
import ipaddress
import json
import os
import re
import time
from pathlib import Path
from urllib.parse import quote, urlparse

import httpx

from ... import config, database as db
from ...core import logstream, transfer_gate
from ...core.tmdb_scraper import sanitize_filename
from ...pan115 import manager as _pan_mgr
from .common import _get_lock, get_media_settings, is_system_running


def _resolve_meta_base(custom_root: str = "") -> Path:
    base = Path(custom_root.strip()).expanduser() if (custom_root or "").strip() else config.MEDIA_META_DIR
    return base.resolve()


def _redact_api_key(text: str) -> str:
    return re.sub(r"(api_key=)[^&\s\"']+", r"\1***", str(text or ""), flags=re.I)


def _prune_strm_logs(account_id: int) -> None:
    try:
        db.execute(
            "DELETE FROM media_strm_logs WHERE account_id=? AND id NOT IN "
            "(SELECT id FROM media_strm_logs WHERE account_id=? ORDER BY id DESC LIMIT 2000)",
            (account_id, account_id),
        )
    except Exception:
        pass


def record_strm_log(
    action: str,
    title: str = "",
    strm_path: str = "",
    strm_url: str = "",
    emby_status: str = "",
    detail: str = "",
    account_id: int | None = None,
    prune: bool = True,
) -> None:
    """写入 STRM 生成/重建/替换/清理审计账本，并自动滚动保留最近 2000 条。

    批量写入（如 write_strm_files 逐文件写账本）可传 prune=False，循环结束后统一调用
    _prune_strm_logs 裁剪一次，避免每个文件都执行一次 DELETE 子查询。
    """
    aid = _pan_mgr.resolve_account_id(account_id)
    try:
        db.execute(
            "INSERT INTO media_strm_logs (account_id, action, title, strm_path, strm_url, emby_status, detail, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                aid,
                str(action or "generate")[:32],
                str(title or "")[:200],
                str(strm_path or "")[:500],
                str(strm_url or "")[:1000],
                str(emby_status or "")[:80],
                str(detail or "")[:300],
                time.time(),
            ),
        )
        if prune:
            _prune_strm_logs(aid)
    except Exception:
        pass


def _is_loopback_host(url: str) -> bool:
    try:
        host = (urlparse(url).hostname or "").strip().lower()
    except Exception:
        return False
    if not host:
        return False
    if host in ("localhost", "0.0.0.0"):
        return True
    try:
        ip = ipaddress.ip_address(host)
        if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped:
            ip = ip.ipv4_mapped
        return ip.is_loopback or ip.is_unspecified
    except ValueError:
        return False


def redact_url_host(url: str) -> str:
    """自检/日志展示脱敏：IP 字面量主机替换为 ***，域名原样保留。"""
    raw = str(url or "").strip()
    if not raw:
        return ""
    try:
        parsed = urlparse(raw)
        host = (parsed.hostname or "").strip()
        if not host:
            return raw
        ipaddress.ip_address(host)  # 域名会抛 ValueError → 原样返回
    except Exception:
        return raw
    netloc = "***"
    try:
        if parsed.port:
            netloc = f"***:{parsed.port}"
    except ValueError:
        pass
    return parsed._replace(netloc=netloc).geturl()


def normalize_openlist_url(raw: str) -> str:
    return str(raw or "").strip().rstrip("/")


def normalize_mount_prefix(raw: str) -> str:
    s = str(raw or "").strip().replace("\\", "/").strip("/")
    return f"/{s}" if s else ""


def normalize_pan_root(raw: str) -> str:
    s = str(raw or "").strip().replace("\\", "/").rstrip("/")
    if s and not s.startswith("/"):
        s = "/" + s
    return s


def check_strm_prerequisites(settings: dict) -> str:
    """返回阻止 STRM 生成的用户可读原因；空串表示前置条件已满足。"""
    if not normalize_openlist_url(settings.get("media_strm_openlist_url") or ""):
        return "尚未配置 OpenList 访问地址，请先在「STRM 直链与 Emby 联动」中填写并保存"
    if not normalize_mount_prefix(settings.get("media_strm_openlist_mount") or ""):
        return "尚未配置 OpenList 挂载前缀，请先在「STRM 直链与 Emby 联动」中填写并保存"
    return ""


def strm_mapping_warning(settings: dict, service_enabled: bool) -> str:
    """OpenList 服务已启用但账户未映射时返回非阻断提示（不阻止 STRM 生成）。"""
    if not service_enabled:
        return ""
    st_id = str(settings.get("media_openlist_storage_id") or "").strip()
    fs_m = str(settings.get("media_openlist_fs_mount") or "").strip()
    if st_id or fs_m:
        return ""
    return (
        "当前账户尚未完成 OpenList 挂载映射，建议先到「媒体中心 → 策略与设置」"
        "执行映射校验；本次仍会按已保存的 STRM 地址生成。"
    )


def build_strm_url(pan_full_path: str, settings: dict) -> str:
    """将 115 网盘完整路径映射为 URL 编码后的 OpenList `/d/` 直链地址。"""
    base = normalize_openlist_url(settings.get("media_strm_openlist_url") or "")
    mount = normalize_mount_prefix(settings.get("media_strm_openlist_mount") or "")
    pan_root = normalize_pan_root(settings.get("media_strm_pan_root") or "")

    rel = str(pan_full_path or "").strip().replace("\\", "/")
    if pan_root and (rel == pan_root or rel.startswith(pan_root + "/")):
        rel = rel[len(pan_root):]
    rel = rel.lstrip("/")
    encoded_mount = "/".join(quote(seg, safe="") for seg in mount.split("/") if seg)
    encoded_segments = [quote(seg, safe="") for seg in rel.split("/") if seg]
    suffix = "/".join(encoded_segments)
    if encoded_mount:
        return f"{base}/{encoded_mount}/{suffix}" if suffix else f"{base}/{encoded_mount}"
    return f"{base}/{suffix}" if suffix else base


def write_strm_files(
    meta_dir: Path,
    kind: str,
    placed_items: list[dict],
    settings: dict,
    action: str = "generate",
) -> list[str]:
    """在本地元数据目录同级位置写出 `.strm` 文件（与 `.nfo` 同名对齐）。"""
    if not settings.get("media_strm_enabled"):
        return []
    base = normalize_openlist_url(settings.get("media_strm_openlist_url") or "")
    mount = normalize_mount_prefix(settings.get("media_strm_openlist_mount") or "")
    if not base or not mount:
        return []

    meta_dir.mkdir(parents=True, exist_ok=True)
    meta_root_resolved = meta_dir.resolve()
    aid = _pan_mgr.resolve_account_id(settings.get("account_id"))
    written: list[str] = []
    for item in placed_items or []:
        dest_path = str(item.get("dest_path") or "").strip().rstrip("/")
        dest_name = str(item.get("dest_name") or "").strip()
        if not dest_path or not dest_name:
            continue
        pan_full = f"{dest_path}/{dest_name}" if dest_path != "/" else f"/{dest_name}"
        url = build_strm_url(pan_full, settings)
        if kind == "tv":
            sn = int(item.get("season") if item.get("season") is not None else 1)
            s_dir = meta_dir / f"Season {sn:02d}"
            s_dir.mkdir(parents=True, exist_ok=True)
            stem = str(item.get("ep_stem") or os.path.splitext(dest_name)[0])
            safe_stem = sanitize_filename(stem) or f"S{sn:02d}"
            strm_path = (s_dir / f"{safe_stem}.strm").resolve()
        else:
            stem = os.path.splitext(dest_name)[0] or dest_name
            safe_stem = sanitize_filename(stem) or "movie"
            strm_path = (meta_dir / f"{safe_stem}.strm").resolve()
        if not strm_path.is_relative_to(meta_root_resolved):
            continue
        content = url + "\n"
        try:
            if strm_path.exists() and strm_path.read_text(encoding="utf-8") == content:
                continue
        except OSError:
            pass
        strm_path.write_text(content, encoding="utf-8")
        written.append(str(strm_path))
        log_title = str(item.get("title") or "").strip() or meta_dir.name
        record_strm_log(action, log_title, str(strm_path), url, detail=dest_name,
                        account_id=aid, prune=False)
    if written:
        _prune_strm_logs(aid)
        logstream.info("strm", f"🎞 已写入 {len(written)} 个 .strm 文件：{meta_dir.name}")
    return written


def _infer_grouped_tv_items(task_row: dict, meta_dir: Path) -> list[dict]:
    """为历史合并剧集任务从已有 Season 目录与分组快照中还原单集 `.strm` 映射。"""
    target_path = str(task_row.get("target_path") or "").strip().rstrip("/")
    ext_by_stem: dict[str, str] = {}
    default_ext = ".mkv"
    try:
        parsed = json.loads(str(task_row.get("parsed_json") or "{}"))
        raw_items = parsed.get("_grouped_items") if isinstance(parsed, dict) else []
        for it in raw_items if isinstance(raw_items, list) else []:
            oname = str(it.get("orig_name") or "")
            _, ext = os.path.splitext(oname)
            if ext:
                default_ext = ext
                ext_by_stem[os.path.splitext(oname)[0]] = ext
    except Exception:
        pass

    out: list[dict] = []
    for s_dir in sorted(meta_dir.glob("Season *")):
        if not s_dir.is_dir():
            continue
        m = re.match(r"Season\s+(\d+)", s_dir.name, re.I)
        sn = int(m.group(1)) if m else 1
        # target_path 可能是 .../Show/Season 01 或 .../Show
        if re.search(r"/Season\s+\d+$", target_path, re.I):
            season_dest_path = re.sub(r"/Season\s+\d+$", f"/{s_dir.name}", target_path, flags=re.I)
        else:
            season_dest_path = f"{target_path}/{s_dir.name}" if target_path else f"/{s_dir.name}"
        for nfo in sorted(s_dir.glob("*.nfo")):
            if nfo.name.lower() == "season.nfo":
                continue
            stem = nfo.stem
            ext = ext_by_stem.get(stem, default_ext)
            out.append({
                "dest_path": season_dest_path,
                "dest_name": f"{stem}{ext}",
                "season": sn,
                "ep_stem": stem,
            })
    return out


def rebuild_all_strm(settings: dict, progress_cb=None, cancel_cb=None, account_id: int | None = None) -> dict:
    """依据已刮削完成记录批量补全或重写本地 `.strm` 文件（零 TMDB / 零 115 请求）。"""
    aid = _pan_mgr.resolve_account_id(account_id if account_id is not None else settings.get("account_id"))
    base = normalize_openlist_url(settings.get("media_strm_openlist_url") or "")
    mount = normalize_mount_prefix(settings.get("media_strm_openlist_mount") or "")
    if not base or not mount:
        raise ValueError("请先配置并保存 OpenList 公网地址与挂载路径前缀")

    rows = db.query(
        "SELECT id, media_type, target_path, target_name, selected_title, selected_year, selected_tmdb_id, "
        "local_meta_dir, parsed_json "
        "FROM media_tasks WHERE account_id=? AND status='done' AND local_meta_dir!='' AND target_path!=''",
        (aid,),
    )
    meta_base = _resolve_meta_base(str(settings.get("media_local_meta_dir") or "").strip())
    local_settings = dict(settings)
    local_settings["media_strm_enabled"] = True

    total = len(rows)
    tasks_ok = 0
    files_written = 0
    groups_map: dict[str, dict] = {}
    cancelled = False
    for idx, raw_row in enumerate(rows, 1):
        if cancel_cb and cancel_cb():
            cancelled = True
            break
        row = dict(raw_row)
        raw_meta = str(row.get("local_meta_dir") or "").strip()
        label = str(row.get("target_name") or Path(raw_meta).name or f"任务 #{row.get('id')}").strip()
        if progress_cb:
            progress_cb(idx, total, label)
        if not raw_meta:
            continue
        try:
            meta_dir = Path(raw_meta).resolve()
            if meta_dir == meta_base or not meta_dir.is_relative_to(meta_base):
                continue
        except Exception:
            continue

        kind = str(row.get("media_type") or "movie")
        try:
            p_obj = json.loads(str(row.get("parsed_json") or "{}"))
            if isinstance(p_obj, dict) and p_obj.get("is_bdmv"):
                continue
        except Exception:
            pass
        tname = str(row.get("target_name") or "").strip()
        tpath = str(row.get("target_path") or "").strip().rstrip("/")
        placed: list[dict] = []
        if kind == "tv" and re.search(r"\s+等\d+集$", tname):
            placed = _infer_grouped_tv_items(row, meta_dir)
        elif tname:
            clean_name = re.sub(r"\s+等\d+集$", "", tname)
            sn = 1
            m_sn = re.search(r"/Season\s+(\d+)$", tpath, re.I)
            if m_sn:
                sn = int(m_sn.group(1))
            placed = [{
                "dest_path": tpath,
                "dest_name": clean_name,
                "season": sn,
                "ep_stem": os.path.splitext(clean_name)[0],
                "title": str(row.get("selected_title") or ""),
            }]

        written = write_strm_files(meta_dir, kind, placed, local_settings, action="rebuild")
        if written:
            tasks_ok += 1
            files_written += len(written)
            gkey = str(meta_dir)
            g = groups_map.get(gkey)
            if g is None:
                groups_map[gkey] = {
                    "media_type": kind,
                    "title": str(row.get("selected_title") or Path(raw_meta).name or tname or "未命名媒体"),
                    "year": str(row.get("selected_year") or ""),
                    "tmdb_id": row.get("selected_tmdb_id"),
                    "count": len(written),
                    "meta_dir": gkey,
                }
            else:
                g["count"] += len(written)

    groups_list = list(groups_map.values())
    if cancelled:
        logstream.warn("strm", f"⏸ STRM 生成已安全中断：中断前共扫描 {min(idx, total)} 个任务，成功生成 {tasks_ok} 个影视目录、写入 {files_written} 个 .strm 文件")
    else:
        logstream.info("strm", f"🔄 批量重建 .strm 完成：共扫描 {total} 个任务，成功生成 {tasks_ok} 个影视目录、写入 {files_written} 个 .strm 文件")
    return {
        "ok": not cancelled,
        "cancelled": cancelled,
        "tasks": tasks_ok,
        "files": files_written,
        "total_groups": len(groups_list),
        "groups": groups_list[:20],
    }


async def execute_strm_rebuild_queue(trigger: str = "manual", account_id: int | None = None) -> dict:
    """后台独占排队执行 STRM 批量生成/重建，实时上报进度并支持安全中断。"""
    if not is_system_running():
        return {"ok": False, "msg": "系统处于停止状态，请先在顶栏点击「开始运行」启动系统"}
    aid = _pan_mgr.resolve_account_id(account_id)
    settings = await asyncio.to_thread(get_media_settings, aid)
    if not bool(settings.get("media_strm_enabled")):
        return {"ok": False, "msg": "「STRM 生成」总开关已关闭，请先在「策略与设置」中开启"}
    blocked = check_strm_prerequisites(settings)
    if blocked:
        return {"ok": False, "msg": blocked}
    from ... import openlist as ol
    warnings: list[str] = []
    warn_text = strm_mapping_warning(settings, bool(ol.get_openlist_settings().get("enabled")))
    if warn_text:
        warnings.append(warn_text)
        logstream.warn("strm", warn_text)

    lock = _get_lock("strm", aid)
    if lock.locked():
        return {"ok": False, "msg": "STRM 生成已在执行中"}

    ok, busy_msg = transfer_gate.try_begin_exclusive("strm", account_id=aid)
    if not ok:
        return {"ok": False, "msg": busy_msg}

    from .. import jobs, media_worker as _mw
    from .reports import _build_strm_tg_report

    started_at = time.monotonic()
    outcome = "done"
    outcome_msg = ""
    tasks_ok = 0
    files_written = 0
    emby_notified = False
    emby_status = "disabled"
    res: dict = {}
    result_payload: dict
    try:
        async with lock:
            transfer_gate.clear_cancel(account_id=aid)
            transfer_gate.set_media_progress({
                "mode": "strm", "phase": "draining", "current": 0, "total": 0,
                "label": "等待转存队列消化",
            })
            drained = await transfer_gate.prepare_and_drain_transfers(mode="strm", account_id=aid)
            if drained is False:
                outcome = "cancelled"
                outcome_msg = "STRM 生成已在排队阶段取消"
                return {"ok": False, "cancelled": True, "msg": outcome_msg}

            transfer_gate.set_media_progress({
                "mode": "strm", "phase": "processing", "current": 0, "total": 0,
                "label": "正在统计已刮削媒体目录...",
            })

            def _on_progress(cur: int, total: int, label: str):
                transfer_gate.set_media_progress({
                    "mode": "strm", "phase": "processing",
                    "current": cur, "total": total,
                    "label": f"[{cur}/{total}] {label}",
                })

            res = await asyncio.to_thread(
                rebuild_all_strm, settings, _on_progress, lambda: transfer_gate.is_cancel_requested(account_id=aid)
            )
            tasks_ok = int(res.get("tasks") or 0)
            files_written = int(res.get("files") or 0)
            if res.get("cancelled"):
                outcome = "cancelled"
            if files_written > 0 and settings.get("media_emby_auto_refresh"):
                emby_res = await asyncio.to_thread(notify_emby_refresh, settings)
                emby_notified = bool(emby_res.get("ok"))
                emby_status = "notified" if emby_notified else ("skipped" if emby_res.get("skipped") else "failed")
            elif settings.get("media_emby_auto_refresh"):
                emby_status = "idle"
            await asyncio.to_thread(db.set_setting, "media_strm_last_run", time.time())
            result_payload = res
    except ValueError as e:
        outcome = "error"
        outcome_msg = str(e)
        logstream.warn("strm", f"STRM 生成参数校验失败: {e}")
        result_payload = {"ok": False, "msg": outcome_msg}
    except Exception as e:
        outcome = "error"
        outcome_msg = str(e)
        logstream.error("strm", f"STRM 生成异常: {logstream.exc(e)}")
        result_payload = {"ok": False, "msg": outcome_msg}
    finally:
        if _mw._ACTIVE_TASK_REF.get(f"strm:{aid}") is asyncio.current_task():
            _mw._ACTIVE_TASK_REF[f"strm:{aid}"] = None
        if _mw._ACTIVE_TASK_REF.get("strm") is asyncio.current_task():
            _mw._ACTIVE_TASK_REF["strm"] = None
        transfer_gate.clear_cancel(account_id=aid)
        transfer_gate.resume_all(account_id=aid)

    import uuid
    elapsed_sec = int(round(time.monotonic() - started_at))
    latest_report = {
        "batch_id": f"strm_{uuid.uuid4().hex[:8]}",
        "trigger": trigger,
        "outcome": outcome,
        "finished_at": time.time(),
        "elapsed_sec": elapsed_sec,
        "tasks_ok": tasks_ok,
        "files_written": files_written,
        "emby_status": emby_status,
        "total_groups": int(res.get("total_groups") or 0),
        "groups": list(res.get("groups") or [])[:20],
        "warnings": warnings,
    }
    await asyncio.to_thread(db.set_account_setting, aid, "media_strm_last_report", latest_report)

    if bool(settings.get("media_strm_notify", True)):
        tg_text = _build_strm_tg_report(
            outcome=outcome,
            elapsed_sec=elapsed_sec,
            tasks_ok=tasks_ok,
            files_written=files_written,
            emby_notified=emby_notified,
            error_msg=outcome_msg,
            system_running=is_system_running(),
        )
        if tg_text:
            jobs.enqueue_tg_message(tg_text, gap_sec=1.0)
    if warnings:
        result_payload = {**result_payload, "warnings": warnings}
    return result_payload


def notify_emby_refresh(settings: dict) -> dict:
    """通知 Emby 刷新媒体库（失败仅记录日志，不中断刮削主流程）。"""
    emby_url = str(settings.get("media_emby_url") or "").strip().rstrip("/")
    api_key = str(settings.get("media_emby_api_key") or "").strip()
    if not emby_url or not api_key:
        return {"ok": False, "skipped": True, "msg": "未配置 Emby 地址或 API Key"}
    try:
        # 优先使用请求头传递 API Key，避免出现在 URL/访问日志/代理日志中
        resp = httpx.post(
            f"{emby_url}/emby/Library/Refresh",
            headers={"X-Emby-Token": api_key},
            timeout=8.0,
        )
        if resp.status_code in (200, 204):
            logstream.info("strm", "📺 已自动通知 Emby 刷新媒体库")
            return {"ok": True}
        msg = f"Emby 返回状态码 {resp.status_code}"
        logstream.warn("strm", f"通知 Emby 刷新失败：{msg}")
        return {"ok": False, "msg": msg}
    except Exception as e:
        safe_err = _redact_api_key(str(e))
        logstream.warn("strm", f"通知 Emby 刷新异常：{safe_err}")
        return {"ok": False, "msg": safe_err}


def _find_sample_strm(meta_root: Path, account_id: int | None = None) -> Path | None:
    if not meta_root.exists():
        return None
    # 优先取最近一次生成/重建的 .strm 审计记录（O(1)），避免大元数据目录每次自检都全量 rglob
    try:
        aid = _pan_mgr.resolve_account_id(account_id)
        rows = db.query(
            "SELECT strm_path FROM media_strm_logs WHERE account_id=? AND strm_path != '' "
            "ORDER BY id DESC LIMIT 40",
            (aid,),
        )
        root_res = meta_root.resolve()
        for r in rows:
            raw = str(r["strm_path"] or "").strip()
            if not raw:
                continue
            p = Path(raw).resolve()
            if p.suffix.lower() == ".strm" and p.is_relative_to(root_res) and p.is_file():
                return p
    except Exception:
        pass
    for p in meta_root.rglob("*.strm"):
        if p.is_file():
            return p
    return None


def check_strm_pipeline(settings: dict) -> dict:
    """四步自检：本地 STRM、OpenList 内网直链、OpenList 302 重定向、Emby 插件与流接口。"""
    steps: list[dict] = []
    meta_root = _resolve_meta_base(str(settings.get("media_local_meta_dir") or "").strip())
    sample_file = _find_sample_strm(meta_root, settings.get("account_id"))
    sample_url = ""

    if sample_file:
        lines = sample_file.read_text(encoding="utf-8", errors="ignore").strip().splitlines()
        sample_url = lines[0].strip() if lines else ""
        steps.append({
            "key": "local_strm",
            "title": "本地 .strm 文件",
            "ok": bool(sample_url),
            "detail": f"已检测到 {sample_file.name} -> {redact_url_host(sample_url)}" if sample_url else f"{sample_file.name} 内容为空",
        })
    else:
        openlist_url = normalize_openlist_url(settings.get("media_strm_openlist_url") or "")
        mount = normalize_mount_prefix(settings.get("media_strm_openlist_mount") or "")
        steps.append({
            "key": "local_strm",
            "title": "本地 .strm 文件",
            "ok": False,
            "detail": "暂未检测到本地 .strm 文件（请先执行一次刮削或点击「重建 STRM」）",
            "preview_url": redact_url_host(build_strm_url("/示例电影 (2024)/示例电影 (2024).mkv", settings)) if (openlist_url and mount) else "",
        })

    # 第 2 步：内网校验 OpenList 文件与直链（仅在启用 OpenList 服务时执行）
    from ... import openlist as ol
    if ol.get_openlist_settings().get("enabled"):
        steps.append(ol.probe_strm_internal(sample_url))

    # 第 3 步：校验 OpenList /d/ 是否返回 302 到 115 CDN
    if not sample_url:
        steps.append({
            "key": "openlist_302",
            "title": "OpenList /d/ 302 直链",
            "ok": False,
            "detail": "缺少可测试的 .strm 链接，跳过直链探测",
        })
    elif _is_loopback_host(sample_url):
        steps.append({
            "key": "openlist_302",
            "title": "OpenList /d/ 302 直链",
            "ok": False,
            "detail": "链接指向本机回环地址（127.0.0.1/localhost），手机/电视播放器无法访问，请改填 OpenList 公网地址",
        })
    else:
        try:
            with httpx.Client(timeout=8.0, follow_redirects=False) as client:
                r = client.head(sample_url)
                if r.status_code == 405:
                    with client.stream("GET", sample_url) as rg:
                        r = rg
                loc = str(r.headers.get("location") or "")
                if r.status_code in (301, 302, 303, 307, 308) and loc:
                    steps.append({
                        "key": "openlist_302",
                        "title": "OpenList /d/ 302 直链",
                        "ok": True,
                        "detail": f"返回 {r.status_code} 重定向（Location: {loc[:72]}...）",
                    })
                elif r.status_code == 200:
                    steps.append({
                        "key": "openlist_302",
                        "title": "OpenList /d/ 302 直链",
                        "ok": False,
                        "detail": "返回 200（说明 OpenList 开启了代理中转而非 302 重定向，请在 OpenList 存储中关闭 Web/下载代理）",
                    })
                elif r.status_code in (401, 403):
                    steps.append({
                        "key": "openlist_302",
                        "title": "OpenList /d/ 302 直链",
                        "ok": False,
                        "detail": f"返回 {r.status_code}（OpenList 开启了 /d/ 签名或目录密码，请在 OpenList 放行该目录无签访问）",
                    })
                else:
                    steps.append({
                        "key": "openlist_302",
                        "title": "OpenList /d/ 302 直链",
                        "ok": False,
                        "detail": f"返回状态码 {r.status_code}，请核对 OpenList 挂载路径与 115 根路径剥离设置",
                    })
        except Exception as e:
            steps.append({
                "key": "openlist_302",
                "title": "OpenList /d/ 302 直链",
                "ok": False,
                "detail": f"请求 OpenList 失败：{e}",
            })

    # 第 4 步：校验 Emby 插件与 302 播放响应（若已配置）
    emby_url = str(settings.get("media_emby_url") or "").strip().rstrip("/")
    emby_key = str(settings.get("media_emby_api_key") or "").strip()
    if not emby_url or not emby_key:
        steps.append({
            "key": "emby_302",
            "title": "Emby 302 插件检测",
            "ok": True,
            "skipped": True,
            "detail": "未填写 Emby 地址与 API Key，已跳过 Emby 检测（可选配置）",
        })
    else:
        try:
            with httpx.Client(timeout=8.0, follow_redirects=False) as client:
                emby_headers = {"X-Emby-Token": emby_key}
                rp = client.get(f"{emby_url}/emby/Plugins", headers=emby_headers)
                if rp.status_code != 200:
                    steps.append({
                        "key": "emby_302",
                        "title": "Emby 302 插件检测",
                        "ok": False,
                        "detail": f"Emby API 访问失败（HTTP {rp.status_code}），请核对地址与 API Key",
                    })
                else:
                    plugins = rp.json() if isinstance(rp.json(), list) else []
                    matched = [
                        str(p.get("Name") or "")
                        for p in plugins
                        if any(k in str(p.get("Name") or "").lower() for k in ("strm", "302", "redirect", "external"))
                    ]
                    ri = client.get(
                        f"{emby_url}/emby/Items",
                        params={"Recursive": "true", "IncludeItemTypes": "Movie,Episode", "Fields": "Path", "Limit": "20"},
                        headers=emby_headers,
                    )
                    strm_item = None
                    if ri.status_code == 200:
                        for it in (ri.json().get("Items") or []):
                            if str(it.get("Path") or "").lower().endswith(".strm"):
                                strm_item = it
                                break
                    stream_302_ok = False
                    stream_msg = "Emby 媒体库暂未扫入 .strm 条目"
                    if strm_item and strm_item.get("Id"):
                        rs = client.head(
                            f"{emby_url}/emby/Videos/{strm_item['Id']}/stream",
                            params={"Static": "true"},
                            headers=emby_headers,
                        )
                        if rs.status_code in (301, 302, 303, 307, 308):
                            stream_302_ok = True
                            stream_msg = f"流接口实测返回 {rs.status_code} 重定向"
                        else:
                            stream_msg = f"流接口返回 {rs.status_code}（未触发 302，可能退化为 Emby 中转，请确认已启用 302 重定向插件）"
                    plugin_msg = f"已检测到插件：{', '.join(matched)}" if matched else "未检测到 Strm/302 相关插件"
                    steps.append({
                        "key": "emby_302",
                        "title": "Emby 302 插件检测",
                        "ok": bool(matched) and (stream_302_ok or strm_item is None),
                        "detail": f"{plugin_msg}；{stream_msg}",
                    })
        except Exception as e:
            steps.append({
                "key": "emby_302",
                "title": "Emby 302 插件检测",
                "ok": False,
                "detail": f"连接 Emby 失败：{_redact_api_key(str(e))}",
            })

    return {"ok": all(s.get("ok") for s in steps), "steps": steps}
