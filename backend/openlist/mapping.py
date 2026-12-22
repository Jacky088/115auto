"""账户与 OpenList storage 显式映射与只读校验。"""
from __future__ import annotations

from typing import Any
from urllib.parse import unquote, urlparse

from .. import database as db
from .client import OpenListClient, OpenListError, get_client


def normalize_fs_mount(raw: str) -> str:
    """规范化 OpenList storage 挂载路径（如 /115-acc1），空串代表未绑定。"""
    s = str(raw or "").strip()
    if not s:
        return ""
    if "\x00" in s or "\\" in s:
        raise ValueError("挂载路径不能包含空字符或反斜杠")
    segs = [x for x in s.split("/") if x]
    if any(x in (".", "..") for x in segs):
        raise ValueError("挂载路径不能包含 . 或 .. 路径段")
    return "/" + "/".join(segs) if segs else "/"


def derive_play_mount(fs_mount: str) -> str:
    """由 storage 挂载路径推导默认播放前缀 `/d<fs_mount>`。"""
    norm = normalize_fs_mount(fs_mount)
    if not norm or norm == "/":
        return "/d"
    return f"/d{norm}"


def _norm_play_mount(raw: str) -> str:
    """规范化账户已保存的播放前缀（与 STRM 生成侧口径一致）。"""
    s = str(raw or "").strip().replace("\\", "/").strip("/")
    return f"/{s}" if s else ""


def _attach_play_mount(res: dict[str, Any], mount: str, account_id: int) -> dict[str, Any]:
    """补充播放前缀与“已保存前缀是否与映射一致”的判定。"""
    play = derive_play_mount(mount)
    saved = _norm_play_mount(db.get_account_setting(account_id, "media_strm_openlist_mount", ""))
    res["play_mount"] = play
    res["play_mount_ok"] = (not saved) or saved == play
    return res


def is_115_driver(driver: str) -> bool:
    """判断 OpenList 存储驱动是否为 115 系列（115 开放平台 / 115 Cloud 等）。"""
    return "115" in str(driver or "").strip().lower()


def _has_nested_conflict(target_mount: str, storages: list[dict[str, Any]]) -> bool:
    t = target_mount.rstrip("/")
    if not t:
        return False
    for st in storages:
        other = str(st.get("mount_path") or "").rstrip("/")
        if not other or other == t:
            continue
        if t.startswith(other + "/") or other.startswith(t + "/"):
            return True
    return False


def _extract_rel_path_from_strm_url(url: str, saved_mount: str = "", fs_mount: str = "") -> str:
    """从 `.strm` 直链 URL 中还原相对 OpenList 存储根的路径（兼容 `/d/115` 与自定义无 `/d/` 前缀）。"""
    raw = str(url or "").strip()
    if not raw:
        return ""
    try:
        path = "/" + unquote(urlparse(raw).path or "").lstrip("/")
    except Exception:
        return ""
    for prefix in (saved_mount, fs_mount):
        norm_p = "/" + str(prefix or "").strip("/")
        if norm_p != "/" and (path == norm_p or path.startswith(norm_p + "/")):
            return path[len(norm_p):].lstrip("/")
    if "/d/" in path:
        tail = path.split("/d/", 1)[1]
        parts = tail.split("/", 1)
        return parts[1].lstrip("/") if len(parts) > 1 else ""
    return ""


def _latest_strm_rel_path(account_id: int, pan_root: str = "") -> str:
    """读取账户最近一条 STRM 记录，并从直链 URL 还原相对存储根的路径。

    注意：``media_strm_logs.strm_path`` 记录的是本地 ``.strm`` 文件绝对路径，
    不能直接当作 OpenList 虚拟路径；真正可用的相对路径需从 ``strm_url`` 剥离已配置的
    挂载前缀（支持 `/d/115` 与自定义无 `/d/` 前缀）。
    """
    try:
        rows = [
            dict(r)
            for r in db.query(
                "SELECT action, strm_url FROM media_strm_logs"
                " WHERE account_id=? ORDER BY id DESC LIMIT 10",
                (account_id,),
            )
        ]
    except Exception:
        return ""
    saved_mount = _norm_play_mount(
        db.get_account_setting(account_id, "media_strm_openlist_mount", "")
    )
    saved_fs = str(db.get_account_setting(account_id, "media_openlist_fs_mount", "") or "").strip()
    for row in rows:
        if str(row.get("action") or "") in ("delete", "clean"):
            continue
        rel = _extract_rel_path_from_strm_url(str(row.get("strm_url") or ""), saved_mount, saved_fs)
        if rel:
            return rel
    return ""


def _top_names_from_pan115(account_id: int, pan_root: str) -> set[str] | None:
    """仅在无历史 STRM 时尝试拉取 pan_root 顶层名称做重叠兜底。

    返回 None 表示当前无法读取（未登录 / 目录不存在 / 请求异常），
    与“目录为空”区分开，避免把探测失败误判成映射错误。
    """
    try:
        from ..pan115 import dirs as pan_dirs
        from ..pan115 import entries as pan_entries
        from ..pan115 import manager as pan_mgr
        if not pan_mgr.get_cookie_path(account_id).exists():
            return None
        target = pan_root or "/"
        with pan_mgr.account_scope(account_id):
            cid = pan_dirs.resolve_dir_cid(target) if target != "/" else 0
            if target != "/" and cid == 0:
                return None
            return set(pan_entries.list_file_names(cid, limit=20))
    except Exception:
        return None


def check_account_mapping(
    account_id: int,
    client: OpenListClient | None = None,
    storages: list[dict[str, Any]] | None = None,
    *,
    storage_id: str | None = None,
    fs_mount: str | None = None,
) -> dict[str, Any]:
    """校验指定账户与 OpenList storage 的映射关系（不写任何数据）。

    ``storage_id`` / ``fs_mount`` 用于校验「表单中尚未保存的候选值」；传 ``None``
    时回退读取账户已保存的映射，便于前端在保存前先做一次校验。
    """
    if storage_id is None:
        storage_id = str(
            db.get_account_setting(account_id, "media_openlist_storage_id", "") or ""
        ).strip()
    else:
        storage_id = str(storage_id or "").strip()
    if fs_mount is None:
        fs_mount = str(
            db.get_account_setting(account_id, "media_openlist_fs_mount", "") or ""
        ).strip()
    else:
        fs_mount = str(fs_mount or "").strip()
    pan_root = str(db.get_account_setting(account_id, "media_strm_pan_root", "") or "").strip()

    base_res = {
        "account_id": account_id,
        "storage_id": storage_id,
        "fs_mount": fs_mount,
        "storage_status": "unknown",
        "mapping": "unmapped",
        "direct_link": "unknown",
        "guessed": False,
        "detail": "尚未绑定 OpenList 存储",
    }
    if not storage_id and not fs_mount:
        return _attach_play_mount(base_res, fs_mount, account_id)

    cli = client or get_client()
    try:
        st_list = storages if storages is not None else cli.storage_list()
    except OpenListError as exc:
        base_res["detail"] = str(exc)
        return _attach_play_mount(base_res, fs_mount, account_id)

    matched = next((s for s in st_list if s.get("id") == storage_id), None)
    if not matched and fs_mount:
        matched = next((s for s in st_list if s.get("mount_path") == fs_mount), None)
    if not matched:
        base_res["mapping"] = "path_missing"
        base_res["detail"] = "在 OpenList 中未找到对应存储或挂载路径"
        return _attach_play_mount(base_res, fs_mount, account_id)

    eff_mount = str(matched.get("mount_path") or fs_mount)
    base_res["storage_id"] = str(matched.get("id") or storage_id)
    base_res["fs_mount"] = eff_mount
    base_res["storage_status"] = str(matched.get("status") or "unknown")
    _attach_play_mount(base_res, eff_mount, account_id)

    if not is_115_driver(str(matched.get("driver") or "")):
        base_res["mapping"] = "driver_mismatch"
        base_res["detail"] = f"该存储驱动为「{matched.get('driver')}」，不是 115 类型"
        return base_res
    if base_res["storage_status"] != "work":
        base_res["mapping"] = "storage_not_work"
        base_res["detail"] = f"存储当前状态异常（{base_res['storage_status']}），请到 OpenList 面板检查授权"
        return base_res
    if _has_nested_conflict(eff_mount, st_list):
        base_res["mapping"] = "path_missing"
        base_res["detail"] = f"挂载路径「{eff_mount}」与其他存储存在嵌套冲突"
        return base_res

    try:
        listing = cli.fs_list(eff_mount, page=1, per_page=20)
    except OpenListError as exc:
        base_res["mapping"] = "path_missing"
        base_res["detail"] = f"挂载路径「{eff_mount}」访问失败：{exc}"
        return base_res

    items = listing.get("content") or []
    if not items:
        base_res["mapping"] = "empty_mount"
        base_res["detail"] = f"挂载路径「{eff_mount}」下暂无文件，请确认挂载目录是否正确"
        return base_res

    # 一级校验：用历史 STRM 精确校验 fs/get + 直链探测
    rel_sample = _latest_strm_rel_path(account_id, pan_root)
    if rel_sample:
        sample_vpath = f"{eff_mount.rstrip('/')}/{rel_sample}"
        try:
            meta = cli.fs_get(sample_vpath)
            if not meta.get("is_dir") and int(meta.get("size") or 0) > 0:
                dl = cli.probe_direct_link(sample_vpath)
                base_res["mapping"] = "ok"
                base_res["direct_link"] = dl
                base_res["detail"] = f"映射正确（已定位到「{meta.get('name') or rel_sample}」）"
                return base_res
        except OpenListError:
            base_res["mapping"] = "path_missing"
            base_res["detail"] = f"历史 STRM 路径在 OpenList 中不存在：{sample_vpath}"
            return base_res

    # 二级校验：无历史 STRM 时用顶层名称重叠兜底
    ol_names = {str(x.get("name") or "") for x in items if isinstance(x, dict) and x.get("name")}
    p115_names = _top_names_from_pan115(account_id, pan_root)
    first_file = next((x for x in items if isinstance(x, dict) and not x.get("is_dir")), None)
    if first_file:
        base_res["direct_link"] = cli.probe_direct_link(f"{eff_mount.rstrip('/')}/{first_file.get('name')}")

    if p115_names is None:
        base_res["mapping"] = "ok"
        base_res["guessed"] = True
        base_res["detail"] = "挂载目录可访问，但当前无法读取网盘目录做名称比对，建议生成一次 STRM 后复检"
        return base_res

    if ol_names & p115_names:
        base_res["mapping"] = "ok"
        base_res["guessed"] = True
        base_res["detail"] = "仅按名称推测正确，建议生成一次 STRM 后复检"
        return base_res

    base_res["mapping"] = "name_mismatch"
    base_res["detail"] = (
        f"挂载目录内容与 115「{pan_root or '/'}」不一致："
        "该存储的根目录应指向与本账户「115 根路径剥离」相同的媒体库目录"
    )
    return base_res
