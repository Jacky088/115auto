"""本地 `.strm` 生成、OpenList 302 校验与 Emby 媒体库联动模块。"""

import asyncio
import json
import os
import posixpath
import re
import time
from pathlib import Path
from urllib.parse import quote

import httpx  # noqa: F401  (供 strm_check 与单测 patch 透传)

from ... import config, database as db
from ...core import logstream, transfer_gate
from ...core.tmdb_scraper import sanitize_filename
from ...pan115 import manager as _pan_mgr
from ...pan115.auto_move_utils import parse_season_number
from .common import _get_lock, get_media_settings, is_system_running
from .strm_check import (  # noqa: E402, F401
    _find_sample_strm,
    _is_loopback_host,
    _redact_redirect_location,
    check_strm_pipeline,
    redact_url_host,
)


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
                _redact_strm_sig(str(strm_url or ""))[:1000],
                str(emby_status or "")[:80],
                str(detail or "")[:300],
                time.time(),
            ),
        )
        if prune:
            _prune_strm_logs(aid)
    except Exception:
        pass


def _redact_strm_sig(url: str) -> str:
    from . import strm_index
    return strm_index.redact_strm_url_sig(url)


def normalize_openlist_url(raw: str) -> str:
    return str(raw or "").strip().rstrip("/")


def normalize_gateway_url(raw: str) -> str:
    return str(raw or "").strip().rstrip("/")


def resolve_strm_mode(settings: dict) -> str:
    """解析当前生效模式：`gateway`（内置 302 网关）或 `openlist`（/d/ 兼容）。

    兼容性兜底：调用方未显式传入 `media_strm_mode` 且仅配置了 OpenList `/d/` 参数时，自动按 `openlist` 处理。
    """
    raw = str(settings.get("media_strm_mode") or "").strip().lower()
    if raw in ("gateway", "openlist"):
        return raw
    if normalize_openlist_url(settings.get("media_strm_openlist_url") or "") and normalize_mount_prefix(settings.get("media_strm_openlist_mount") or "") and not normalize_gateway_url(settings.get("media_strm_gateway_url") or ""):
        return "openlist"
    return "gateway"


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
    mode = resolve_strm_mode(settings)
    if mode == "gateway":
        gw = normalize_gateway_url(settings.get("media_strm_gateway_url") or "")
        if not gw:
            return "尚未配置内置 302 网关外部访问地址，请先在「STRM 直链与 Emby 联动」中填写并保存"
        region = str(settings.get("media_strm_deploy_region") or db.get_setting("media_strm_deploy_region", "domestic") or "domestic").strip().lower()
        channel = str(settings.get("media_strm_link_channel") or "p115_cookie").strip().lower()
        if region == "overseas":
            if channel == "p115_cookie":
                return "海外隔离模式下禁止使用 Cookie 302 取链，请先将取链通道切换为「OpenList 内网代取」"
            if channel == "openlist":
                from ... import openlist as ol
                ol_cfg = ol.get_openlist_settings()
                if not ol_cfg.get("enabled") or not ol.read_admin_password():
                    return "海外隔离模式需先启用 OpenList 服务并配置内网管理员凭据（保护主 Cookie，严禁回退）"
                if not str(settings.get("media_openlist_fs_mount") or "").strip():
                    return "当前工作区尚未绑定 OpenList 存储挂载映射，请先完成映射校验后再生成 STRM"
        return ""
    if not normalize_openlist_url(settings.get("media_strm_openlist_url") or ""):
        return "尚未配置 OpenList 访问地址，请先在「STRM 直链与 Emby 联动」中填写并保存"
    if not normalize_mount_prefix(settings.get("media_strm_openlist_mount") or ""):
        return "尚未配置 OpenList 挂载前缀，请先在「STRM 直链与 Emby 联动」中填写并保存"
    return ""


def strm_mapping_warning(settings: dict, service_enabled: bool) -> str:
    """OpenList 服务已启用但账户未映射时返回非阻断提示（不阻止 OpenList 兼容模式 STRM 生成）。"""
    if not service_enabled or resolve_strm_mode(settings) == "gateway":
        return ""
    st_id = str(settings.get("media_openlist_storage_id") or "").strip()
    fs_m = str(settings.get("media_openlist_fs_mount") or "").strip()
    if st_id or fs_m:
        return ""
    return (
        "当前账户尚未完成 OpenList 挂载映射，建议先到「媒体中心 → 策略与设置」"
        "执行映射校验；本次仍会按已保存的 STRM 地址生成。"
    )


def build_gateway_strm_url(account_id: int, pick_code: str, filename: str, settings: dict) -> str:
    """构造内置 302 网关签名地址（`filename` 仅作后缀语义提示，不参与 HMAC 计算）。"""
    from . import strm_index
    base = normalize_gateway_url(settings.get("media_strm_gateway_url") or "")
    pc = str(pick_code or "").strip()
    clean_name = str(filename or "video.mkv").replace("/", "_").replace("\\", "_").strip() or "video.mkv"
    enc_name = quote(clean_name, safe="")
    sig = strm_index.sign_strm_play(account_id, pc)
    return f"{base}/api/strm/play/{int(account_id)}/{pc}/{enc_name}?sig={sig}"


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
    stats_out: dict | None = None,
    cancel_cb=None,
) -> list[str]:
    """在本地元数据目录同级位置写出 `.strm` 文件（兼容内置 302 网关与 OpenList `/d/` 双模式）。"""
    if not settings.get("media_strm_enabled"):
        return []
    mode = resolve_strm_mode(settings)
    aid = _pan_mgr.resolve_account_id(settings.get("account_id"))
    if mode == "gateway":
        if not normalize_gateway_url(settings.get("media_strm_gateway_url") or ""):
            return []
    else:
        if not normalize_openlist_url(settings.get("media_strm_openlist_url") or "") or not normalize_mount_prefix(settings.get("media_strm_openlist_mount") or ""):
            return []

    from . import strm_index, strm_sync
    meta_dir.mkdir(parents=True, exist_ok=True)
    meta_root_resolved = meta_dir.resolve()
    items = placed_items or []
    sync_subs = (mode == "gateway") and bool(settings.get("media_strm_sync_subtitles", True))
    if mode == "gateway":
        items = strm_index.enrich_items_pick_code_and_subs(
            items,
            account_id=aid,
            sync_subtitles=sync_subs,
            dir_cache=stats_out.get("_dir_cache") if isinstance(stats_out, dict) else None,
            cancel_cb=cancel_cb,
        )

    written: list[str] = []
    unchanged = 0
    skipped_no_pick_code = 0
    for item in items:
        if cancel_cb and cancel_cb():
            break
        dest_path = str(item.get("dest_path") or "").strip().rstrip("/")
        dest_name = str(item.get("dest_name") or "").strip()
        if not dest_path or not dest_name:
            continue
        pan_full = f"{dest_path}/{dest_name}" if dest_path != "/" else f"/{dest_name}"
        pc = str(item.get("pick_code") or "").strip()
        if mode == "gateway":
            if not strm_index.is_valid_pick_code(pc):
                skipped_no_pick_code += 1
                logstream.warn("strm", f"跳过生成 .strm（缺少有效 pick_code）：{dest_name}", account_id=aid)
                continue
            url = build_gateway_strm_url(aid, pc, dest_name, settings)
        else:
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

        synced_subs: list[str] = []
        if sync_subs and item.get("subtitles"):
            synced_subs = strm_sync.sync_subtitles_for_item(
                account_id=aid,
                target_dir=strm_path.parent,
                video_stem=safe_stem,
                subtitles=list(item.get("subtitles") or []),
                settings=settings,
                video_pan_dir=dest_path,
            )

        if mode == "gateway" or pc:
            try:
                strm_index.upsert_strm_index(
                    account_id=aid,
                    task_id=int(item.get("task_id") or 0),
                    file_id=str(item.get("file_id") or ""),
                    pick_code=pc,
                    sha1=str(item.get("sha1") or ""),
                    size=int(item.get("size") or 0),
                    pan_path=pan_full,
                    local_meta_dir=str(meta_root_resolved),
                    local_strm_path=str(strm_path),
                    local_sub_paths=synced_subs if sync_subs else None,
                )
            except Exception as ie:
                logstream.warn("strm", f"写入 STRM 索引失败（{dest_name}）：{ie}", account_id=aid)

        content = url + "\n"
        try:
            if strm_path.exists() and strm_path.read_text(encoding="utf-8") == content:
                unchanged += 1
                continue
        except OSError:
            pass
        strm_path.write_text(content, encoding="utf-8")
        written.append(str(strm_path))
        log_title = str(item.get("title") or "").strip() or meta_dir.name
        record_strm_log(action, log_title, str(strm_path), url, detail=dest_name,
                        account_id=aid, prune=False)
    if stats_out is not None:
        stats_out["unchanged"] = int(stats_out.get("unchanged") or 0) + unchanged
        stats_out["skipped_no_pick_code"] = int(stats_out.get("skipped_no_pick_code") or 0) + skipped_no_pick_code
    if written:
        _prune_strm_logs(aid)
        logstream.info("strm", f"🎞 已写入 {len(written)} 个 .strm 文件：{meta_dir.name}", account_id=aid)
    return written


def _infer_grouped_tv_items(task_row: dict, meta_dir: Path, account_id: int | None = None) -> list[dict]:
    """为历史合并剧集任务还原单集 `.strm` 映射（优先从 organized_records 取真实目标文件名与扩展名）。"""
    aid = _pan_mgr.resolve_account_id(account_id if account_id is not None else task_row.get("account_id"))
    target_path = str(task_row.get("target_path") or "").strip().rstrip("/")
    ext_by_stem: dict[str, str] = {}
    dest_by_fid: dict[str, tuple[str, str]] = {}
    dest_by_orig: dict[str, tuple[str, str]] = {}
    default_ext = ".mkv"
    try:
        parsed = json.loads(str(task_row.get("parsed_json") or "{}"))
        raw_items = parsed.get("_grouped_items") if isinstance(parsed, dict) else []
        fids: list[str] = []
        for it in raw_items if isinstance(raw_items, list) else []:
            fid = str(it.get("file_id") or "").strip()
            if fid:
                fids.append(fid)
            oname = str(it.get("orig_name") or "")
            _, ext = os.path.splitext(oname)
            if ext:
                default_ext = ext
                ext_by_stem[os.path.splitext(oname)[0]] = ext
        if fids:
            ph = ",".join("?" for _ in fids)
            rec_rows = db.query(
                f"SELECT file_id, orig_name, dest_path, dest_name FROM organized_records "
                f"WHERE account_id=? AND file_id IN ({ph}) AND COALESCE(status,'done')='done' AND undone=0",
                (aid, *fids),
            )
            for rr in rec_rows:
                dn = str(rr["dest_name"] or "").strip()
                if not dn:
                    continue
                dp = str(rr["dest_path"] or "").strip().rstrip("/")
                if rr["file_id"]:
                    dest_by_fid[str(rr["file_id"])] = (dp, dn)
                if rr["orig_name"]:
                    dest_by_orig[str(rr["orig_name"])] = (dp, dn)
    except Exception:
        raw_items = []

    # target_path 可能是 .../Show/Season 01 或 .../Show
    base_tpath = re.sub(r"/[^/]+$", "", target_path) if parse_season_number(posixpath.basename(target_path)) is not None else target_path

    # 优先按真实落盘记录（organized_records）精确还原每一集的目录与扩展名
    real_placed: list[dict] = []
    seen_stems: set[tuple[int, str]] = set()
    for it in (raw_items if isinstance(raw_items, list) else []):
        fid = str(it.get("file_id") or "").strip()
        oname = str(it.get("orig_name") or "")
        hit = dest_by_fid.get(fid) or dest_by_orig.get(oname)
        if not hit:
            continue
        rec_dp, dn = hit
        _, ext = os.path.splitext(dn)
        stem = os.path.splitext(dn)[0]
        if ext:
            ext_by_stem[stem] = ext
        sn = int(it.get("season") if it.get("season") is not None else 1)
        eff_dp = rec_dp or (f"{base_tpath}/Season {sn:02d}" if base_tpath else f"/Season {sn:02d}")
        if (sn, stem) not in seen_stems:
            seen_stems.add((sn, stem))
            real_placed.append({
                "task_id": int(task_row.get("id") or 0),
                "file_id": fid,
                "dest_path": eff_dp,
                "dest_name": dn,
                "season": sn,
                "ep_stem": stem,
                "title": str(task_row.get("selected_title") or ""),
            })

    out: list[dict] = []
    for s_dir in sorted(meta_dir.glob("Season *")):
        if not s_dir.is_dir():
            continue
        sn = parse_season_number(s_dir.name)
        if sn is None:
            m = re.match(r"Season\s+(\d+)", s_dir.name, re.I)
            sn = int(m.group(1)) if m else 1
        season_dest_path = f"{base_tpath}/{s_dir.name}" if base_tpath else f"/{s_dir.name}"
        for nfo in sorted(s_dir.glob("*.nfo")):
            if nfo.name.lower() == "season.nfo":
                continue
            stem = nfo.stem
            if (sn, stem) in seen_stems:
                continue
            ext = ext_by_stem.get(stem, default_ext)
            out.append({
                "dest_path": season_dest_path,
                "dest_name": f"{stem}{ext}",
                "season": sn,
                "ep_stem": stem,
                "title": str(task_row.get("selected_title") or ""),
            })
    return real_placed + out


def rebuild_all_strm(settings: dict, progress_cb=None, cancel_cb=None, account_id: int | None = None) -> dict:
    """依据已刮削完成记录批量补全或重写本地 `.strm` 文件（网关模式支持按父目录批量回填 `pick_code`）。"""
    aid = _pan_mgr.resolve_account_id(account_id if account_id is not None else settings.get("account_id"))
    blocked = check_strm_prerequisites(settings)
    if blocked:
        raise ValueError(blocked)

    rows = db.query(
        "SELECT id, file_id, media_type, target_path, target_name, selected_title, selected_year, selected_tmdb_id, "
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
    files_unchanged = 0
    skipped_outside = 0
    skipped_no_pick_code = 0
    groups_map: dict[str, dict] = {}
    dir_cache: dict[str, dict] = {}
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
                skipped_outside += 1
                continue
        except Exception:
            skipped_outside += 1
            continue

        kind = str(row.get("media_type") or "movie")
        p_obj: dict = {}
        try:
            raw_p = json.loads(str(row.get("parsed_json") or "{}"))
            if isinstance(raw_p, dict):
                p_obj = raw_p
                if p_obj.get("is_bdmv"):
                    continue
        except Exception:
            pass
        tname = str(row.get("target_name") or "").strip()
        tpath = str(row.get("target_path") or "").strip().rstrip("/")
        placed: list[dict] = []
        has_grouped = bool(p_obj.get("_grouped_items"))
        if kind == "tv" and (re.search(r"\s+等\d+集$", tname) or has_grouped):
            placed = _infer_grouped_tv_items(row, meta_dir, account_id=aid)
        elif tname:
            clean_name = re.sub(r"\s+等\d+集$", "", tname)
            base_sn = parse_season_number(posixpath.basename(tpath)) if tpath else None
            sn = base_sn if base_sn is not None else 1
            placed = [{
                "task_id": int(row.get("id") or 0),
                "file_id": str(row.get("file_id") or ""),
                "pick_code": str(p_obj.get("_pick_code") or ""),
                "sha1": str(p_obj.get("_sha1") or ""),
                "size": int(p_obj.get("_size") or 0),
                "dest_path": tpath,
                "dest_name": clean_name,
                "season": sn,
                "ep_stem": os.path.splitext(clean_name)[0],
                "title": str(row.get("selected_title") or ""),
            }]

        w_stats: dict = {"_dir_cache": dir_cache}
        written = write_strm_files(meta_dir, kind, placed, local_settings, action="rebuild", stats_out=w_stats, cancel_cb=cancel_cb)
        files_unchanged += int(w_stats.get("unchanged") or 0)
        skipped_no_pick_code += int(w_stats.get("skipped_no_pick_code") or 0)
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
    if skipped_outside:
        logstream.warn(
            "strm",
            f"跳过 {skipped_outside} 个不在当前本地元数据根目录（{meta_base}）下的历史刮削任务",
            account_id=aid,
        )
    if cancelled:
        logstream.warn("strm", f"⏸ STRM 生成已安全中断：中断前共扫描 {min(idx, total)} 个任务，写入 {files_written} 个（已最新 {files_unchanged} 个，缺 pick_code 跳过 {skipped_no_pick_code} 个）", account_id=aid)
    else:
        from . import strm_audit
        strm_audit.clear_strm_rebuild_needed(aid)
        skip_note = f"，缺 pick_code 跳过 {skipped_no_pick_code} 个" if skipped_no_pick_code else ""
        if files_written == 0 and files_unchanged > 0 and not skipped_no_pick_code:
            logstream.info("strm", f"🔄 STRM 检查完成：共检查 {total} 个任务，全部 {files_unchanged} 个 .strm 已是最新无需改写", account_id=aid)
        else:
            logstream.info("strm", f"🔄 批量重建 .strm 完成：共扫描 {total} 个任务，生成 {tasks_ok} 个影视目录、写入 {files_written} 个（已最新 {files_unchanged} 个{skip_note}）", account_id=aid)
    return {
        "ok": not cancelled,
        "cancelled": cancelled,
        "tasks": tasks_ok,
        "files": files_written,
        "unchanged": files_unchanged,
        "skipped_outside": skipped_outside,
        "skipped_no_pick_code": skipped_no_pick_code,
        "total_groups": len(groups_list),
        "groups": groups_list[:20],
    }


async def execute_strm_rebuild_queue(trigger: str = "manual", account_id: int | None = None) -> dict:
    """后台独占排队执行 STRM 批量生成/重建，实时上报进度并支持安全中断。"""
    aid = _pan_mgr.resolve_account_id(account_id)
    with _pan_mgr.account_scope(aid):
        return await _execute_strm_queue_scoped(aid, trigger)


async def _execute_strm_queue_scoped(aid: int, trigger: str) -> dict:
    if not await asyncio.to_thread(is_system_running):
        return {"ok": False, "msg": "系统处于停止状态，请先在顶栏点击「开始运行」启动系统"}
    settings = await asyncio.to_thread(get_media_settings, aid)
    if not bool(settings.get("media_strm_enabled")):
        return {"ok": False, "msg": "「STRM 生成」总开关已关闭，请先在「策略与设置」中开启"}
    blocked = check_strm_prerequisites(settings)
    if blocked:
        return {"ok": False, "msg": blocked}
    from ... import openlist as ol
    warnings: list[str] = []
    ol_cfg = await asyncio.to_thread(ol.get_openlist_settings)
    warn_text = strm_mapping_warning(settings, bool(ol_cfg.get("enabled")))
    if warn_text:
        warnings.append(warn_text)
        logstream.warn("strm", warn_text, account_id=aid)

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
    files_unchanged = 0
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
            }, account_id=aid)
            drained = await transfer_gate.prepare_and_drain_transfers(mode="strm", account_id=aid)
            if drained is False:
                outcome = "cancelled"
                outcome_msg = "STRM 生成已在排队阶段取消"
                return {"ok": False, "cancelled": True, "msg": outcome_msg}

            transfer_gate.set_media_progress({
                "mode": "strm", "phase": "processing", "current": 0, "total": 0,
                "label": "正在统计已刮削媒体目录...",
            }, account_id=aid)

            def _on_progress(cur: int, total: int, label: str):
                transfer_gate.set_media_progress({
                    "mode": "strm", "phase": "processing",
                    "current": cur, "total": total,
                    "label": f"[{cur}/{total}] {label}",
                }, account_id=aid)

            res = await asyncio.to_thread(
                rebuild_all_strm, settings, _on_progress, lambda: transfer_gate.is_cancel_requested(account_id=aid), aid
            )
            tasks_ok = int(res.get("tasks") or 0)
            files_written = int(res.get("files") or 0)
            files_unchanged = int(res.get("unchanged") or 0)
            if res.get("cancelled"):
                outcome = "cancelled"
            if (files_written > 0 or (trigger == "manual" and files_unchanged > 0)) and settings.get("media_emby_auto_refresh"):
                changed_dirs = [str(g.get("meta_dir") or "") for g in (res.get("groups") or []) if g.get("meta_dir")]
                emby_res = await asyncio.to_thread(notify_emby_refresh, settings, changed_dirs)
                emby_notified = bool(emby_res.get("ok"))
                emby_status = "notified" if emby_notified else ("skipped" if emby_res.get("skipped") else "failed")
            elif settings.get("media_emby_auto_refresh"):
                emby_status = "idle"
            now_ts = time.time()
            await asyncio.to_thread(db.set_account_setting, aid, "media_strm_last_run", now_ts)
            if aid == _pan_mgr.default_account_id():
                await asyncio.to_thread(db.set_setting, "media_strm_last_run", now_ts)
            result_payload = res
    except ValueError as e:
        outcome = "error"
        outcome_msg = str(e)
        logstream.warn("strm", f"STRM 生成参数校验失败: {e}", account_id=aid)
        result_payload = {"ok": False, "msg": outcome_msg}
    except Exception as e:
        outcome = "error"
        outcome_msg = str(e)
        logstream.error("strm", f"STRM 生成异常: {logstream.exc(e)}", account_id=aid)
        result_payload = {"ok": False, "msg": outcome_msg}
    finally:
        if _mw._ACTIVE_TASK_REF.get(f"strm:{aid}") is asyncio.current_task():
            _mw._ACTIVE_TASK_REF[f"strm:{aid}"] = None
        if _mw._ACTIVE_TASK_REF.get("strm") is asyncio.current_task():
            _mw._ACTIVE_TASK_REF["strm"] = None
        transfer_gate.clear_cancel(account_id=aid)
        transfer_gate.resume_all(account_id=aid)

    import uuid
    if res.get("skipped_outside"):
        warnings.append(f"已跳过 {res['skipped_outside']} 个不在当前本地元数据根目录下的历史刮削任务")
    skipped_no_pc = int(res.get("skipped_no_pick_code") or 0)
    if skipped_no_pc:
        warnings.append(f"有 {skipped_no_pc} 个文件因缺少有效 pick_code 被跳过，请确认是否已在 115 删除或移出原目录（详见系统日志）")
    elapsed_sec = int(round(time.monotonic() - started_at))
    latest_report = {
        "batch_id": f"strm_{uuid.uuid4().hex[:8]}",
        "trigger": trigger,
        "outcome": outcome,
        "finished_at": time.time(),
        "elapsed_sec": elapsed_sec,
        "tasks_ok": tasks_ok,
        "files_written": files_written,
        "files_unchanged": files_unchanged,
        "skipped_no_pick_code": skipped_no_pc,
        "emby_status": emby_status,
        "total_groups": int(res.get("total_groups") or 0),
        "groups": list(res.get("groups") or [])[:20],
        "warnings": warnings,
    }
    await asyncio.to_thread(db.set_account_setting, aid, "media_strm_last_report", latest_report)

    if bool(settings.get("media_strm_notify", True)) and (trigger == "manual" or files_written > 0 or outcome != "done"):
        sys_run = await asyncio.to_thread(is_system_running)
        tg_text = _build_strm_tg_report(
            outcome=outcome,
            elapsed_sec=elapsed_sec,
            tasks_ok=tasks_ok,
            files_written=files_written,
            files_unchanged=files_unchanged,
            emby_notified=emby_notified,
            error_msg=outcome_msg,
            system_running=sys_run,
        )
        if tg_text:
            jobs.enqueue_tg_message(tg_text, gap_sec=1.0)
    if warnings:
        result_payload = {**result_payload, "warnings": warnings}
    return result_payload


def _map_local_dir_to_emby(local_dir: str, settings: dict) -> str:
    lp = str(settings.get("media_strm_emby_local_prefix") or "").strip().rstrip("/")
    cp = str(settings.get("media_strm_emby_container_prefix") or "").strip().rstrip("/")
    if not lp or not cp:
        return ""
    norm_d = str(local_dir or "").strip().replace("\\", "/")
    norm_lp = lp.replace("\\", "/")
    if norm_d == norm_lp or norm_d.startswith(norm_lp + "/"):
        rel = norm_d[len(norm_lp):].lstrip("/")
        return f"{cp}/{rel}" if rel else cp
    return ""


def notify_emby_refresh(settings: dict, changed_dirs: list[str] | None = None) -> dict:
    """通知 Emby 刷新媒体库：配置了路径映射且目录 <= 20 个时优先精准局部刷新，否则回退全库刷新。"""
    emby_url = str(settings.get("media_emby_url") or "").strip().rstrip("/")
    api_key = str(settings.get("media_emby_api_key") or "").strip()
    aid = _pan_mgr.resolve_account_id(settings.get("account_id"))
    if not emby_url or not api_key:
        return {"ok": False, "skipped": True, "msg": "未配置 Emby 地址或 API Key"}
    mapped: list[str] = []
    for d in (changed_dirs or []):
        mp = _map_local_dir_to_emby(d, settings)
        if mp and mp not in mapped:
            mapped.append(mp)
    try:
        if mapped and len(mapped) <= 20:
            payload = {"Updates": [{"Path": p, "UpdateType": "Created"} for p in mapped]}
            rp = httpx.post(
                f"{emby_url}/emby/Library/Media/Updated",
                json=payload,
                headers={"X-Emby-Token": api_key},
                timeout=8.0,
            )
            if rp.status_code in (200, 204):
                logstream.info("strm", f"📺 已精准通知 Emby 局部刷新 {len(mapped)} 个媒体目录", account_id=aid)
                return {"ok": True, "partial": True, "count": len(mapped)}
        # 优先使用请求头传递 API Key，避免出现在 URL/访问日志/代理日志中
        resp = httpx.post(
            f"{emby_url}/emby/Library/Refresh",
            headers={"X-Emby-Token": api_key},
            timeout=8.0,
        )
        if resp.status_code in (200, 204):
            logstream.info("strm", "📺 已自动通知 Emby 刷新媒体库", account_id=aid)
            return {"ok": True}
        msg = f"Emby 返回状态码 {resp.status_code}"
        logstream.warn("strm", f"通知 Emby 刷新失败：{msg}", account_id=aid)
        return {"ok": False, "msg": msg}
    except Exception as e:
        safe_err = _redact_api_key(str(e))
        logstream.warn("strm", f"通知 Emby 刷新异常：{safe_err}", account_id=aid)
        return {"ok": False, "msg": safe_err}

