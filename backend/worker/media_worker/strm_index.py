"""STRM 本地索引（media_strm_index）、独立播放 HMAC 密钥与按父目录批量回填 `pick_code`。"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import posixpath
import re
import secrets
import threading
import time
from pathlib import Path

from ... import config, database as db
from ...core import logstream
from ...pan115 import manager as _pan_mgr

_PICK_CODE_RE = re.compile(r"^[A-Za-z0-9]{6,64}$")
_SECRET_LOCK = threading.Lock()


def is_valid_pick_code(pc: str) -> bool:
    """严格校验 pick_code 格式，防止路径注入与无效请求穿透上游。"""
    return bool(_PICK_CODE_RE.match(str(pc or "").strip()))


def secret_file_for_account(account_id: int | None = None) -> Path:
    """返回指定工作区的独立播放密钥文件路径（0600 原子存储，与 sa_auth 隔离）。"""
    aid = _pan_mgr.resolve_account_id(account_id)
    if aid == 1:
        return Path(config.STRM_PLAY_SECRET_FILE)
    sdir = Path(config.STRM_SECRETS_DIR)
    return sdir / f"account_{aid}.key"


def get_or_create_play_secret(account_id: int | None = None) -> str:
    """读取或首次生成指定工作区的 32 字节 hex 播放签名密钥。"""
    aid = _pan_mgr.resolve_account_id(account_id)
    p = secret_file_for_account(aid)
    with _SECRET_LOCK:
        if p.exists():
            try:
                val = p.read_text(encoding="utf-8").strip()
                if len(val) >= 32:
                    return val
            except OSError:
                pass
        val = secrets.token_hex(32)
        p.parent.mkdir(parents=True, exist_ok=True)
        config.secure_dir(p.parent)
        config.write_secret_file(p, val)
        return val


def is_play_secret_configured(account_id: int | None = None) -> bool:
    p = secret_file_for_account(account_id)
    try:
        return p.is_file() and len(p.read_text(encoding="utf-8").strip()) >= 32
    except OSError:
        return False


def rotate_play_secret(account_id: int | None = None) -> None:
    """轮换指定工作区的播放签名密钥（立即作废历史所有已签发的网关 `.strm` 链接）。"""
    aid = _pan_mgr.resolve_account_id(account_id)
    p = secret_file_for_account(aid)
    with _SECRET_LOCK:
        val = secrets.token_hex(32)
        p.parent.mkdir(parents=True, exist_ok=True)
        config.secure_dir(p.parent)
        config.write_secret_file(p, val)
    logstream.warn("strm", f"🔑 已轮换 STRM 播放签名密钥（工作区 #{aid}），请重新生成 .strm 文件", account_id=aid)


def sign_strm_play(account_id: int, pick_code: str, secret: str | None = None) -> str:
    """对 `account_id:pick_code` 计算 HMAC-SHA256 摘要（filename 不参与签名防重编码误判）。"""
    key = (secret if secret is not None else get_or_create_play_secret(account_id)).encode("utf-8")
    msg = f"{int(account_id)}:{str(pick_code or '').strip()}".encode("utf-8")
    return hmac.new(key, msg, hashlib.sha256).hexdigest()[:32]


def verify_strm_play_sig(account_id: int, pick_code: str, sig: str) -> bool:
    if not sig or not is_valid_pick_code(pick_code):
        return False
    expected = sign_strm_play(account_id, pick_code)
    return hmac.compare_digest(expected, str(sig).strip())


def redact_strm_url_sig(url: str) -> str:
    """审计日志/界面展示脱敏：将网关 URL 中的 `sig=` 查询参数值替换为 `***`。"""
    raw = str(url or "")
    if not raw or "sig=" not in raw:
        return raw
    return re.sub(r"([?&]sig=)[^&#\s\"']+", r"\1***", raw)


def upsert_strm_index(
    *,
    account_id: int,
    task_id: int = 0,
    file_id: str = "",
    pick_code: str = "",
    sha1: str = "",
    size: int = 0,
    pan_path: str = "",
    local_meta_dir: str = "",
    local_strm_path: str = "",
    local_sub_paths: list[str] | None = None,
    status: str = "active",
) -> None:
    """写入或更新 `media_strm_index` 记录（按 `(account_id, local_strm_path)` 或 `(account_id, file_id)` 去重）。"""
    aid = _pan_mgr.resolve_account_id(account_id)
    now = time.time()
    pc = str(pick_code or "").strip()
    fid = str(file_id or "").strip()
    sp = str(local_strm_path or "").strip()
    sub_json = json.dumps(list(local_sub_paths or []), ensure_ascii=False)
    existing = None
    if sp:
        existing = db.query(
            "SELECT id, pick_code, file_id, local_sub_paths_json FROM media_strm_index "
            "WHERE account_id=? AND local_strm_path=? LIMIT 1",
            (aid, sp),
            one=True,
        )
    if not existing and pc:
        existing = db.query(
            "SELECT id, pick_code, file_id, local_sub_paths_json FROM media_strm_index "
            "WHERE account_id=? AND pick_code=? LIMIT 1",
            (aid, pc),
            one=True,
        )
    if existing:
        eff_pc = pc or str(existing["pick_code"] or "")
        eff_fid = fid or str(existing["file_id"] or "")
        eff_sub = sub_json if local_sub_paths is not None else str(existing["local_sub_paths_json"] or "[]")
        db.execute(
            "UPDATE media_strm_index SET task_id=?, file_id=?, pick_code=?, sha1=?, size=?, pan_path=?, "
            "local_meta_dir=?, local_strm_path=?, local_sub_paths_json=?, status=?, updated_at=? WHERE id=?",
            (
                int(task_id or 0), eff_fid, eff_pc, str(sha1 or ""), int(size or 0),
                str(pan_path or ""), str(local_meta_dir or ""), sp, eff_sub, status, now, int(existing["id"]),
            ),
        )
    else:
        db.insert(
            "INSERT INTO media_strm_index(account_id,task_id,file_id,pick_code,sha1,size,pan_path,"
            "local_meta_dir,local_strm_path,local_sub_paths_json,status,updated_at) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                aid, int(task_id or 0), fid, pc, str(sha1 or ""), int(size or 0),
                str(pan_path or ""), str(local_meta_dir or ""), sp, sub_json, status, now,
            ),
        )


def lookup_index_by_pick_code(account_id: int, pick_code: str) -> dict | None:
    """按 `(account_id, pick_code)` 查询索引记录（供 OpenList 内网代取获取 `pan_path`）。"""
    row = db.query(
        "SELECT * FROM media_strm_index WHERE account_id=? AND pick_code=? AND status='active' "
        "ORDER BY updated_at DESC, id DESC LIMIT 1",
        (int(account_id), str(pick_code or "").strip()),
        one=True,
    )
    return dict(row) if row else None


def lookup_index_by_file_id(account_id: int, file_id: str) -> dict | None:
    if not file_id:
        return None
    row = db.query(
        "SELECT * FROM media_strm_index WHERE account_id=? AND file_id=? AND status='active' "
        "ORDER BY updated_at DESC, id DESC LIMIT 1",
        (int(account_id), str(file_id).strip()),
        one=True,
    )
    return dict(row) if row else None


def lookup_pick_code_from_scan(account_id: int, file_id: str = "", pan_path: str = "") -> str:
    """零网络请求：从本地 `scan_entries` / `media_strm_index` 尝试补齐 `pick_code`。"""
    aid = _pan_mgr.resolve_account_id(account_id)
    if file_id:
        r = db.query(
            "SELECT pick_code FROM media_strm_index WHERE account_id=? AND file_id=? AND pick_code!='' LIMIT 1",
            (aid, str(file_id)),
            one=True,
        )
        if r and r["pick_code"]:
            return str(r["pick_code"])
        r2 = db.query(
            "SELECT pick_code FROM scan_entries WHERE account_id=? AND file_id=? AND gone_at IS NULL AND pick_code!='' LIMIT 1",
            (aid, str(file_id)),
            one=True,
        )
        if r2 and r2["pick_code"]:
            return str(r2["pick_code"])
    if pan_path:
        norm = "/" + str(pan_path or "").strip("/")
        r3 = db.query(
            "SELECT pick_code FROM scan_entries WHERE account_id=? AND path=? AND gone_at IS NULL AND pick_code!='' LIMIT 1",
            (aid, norm),
            one=True,
        )
        if r3 and r3["pick_code"]:
            return str(r3["pick_code"])
    return ""


def delete_index_by_strm_path(account_id: int, strm_path: str) -> int:
    aid = _pan_mgr.resolve_account_id(account_id)
    if not strm_path:
        return 0
    return int(db.execute(
        "DELETE FROM media_strm_index WHERE account_id=? AND local_strm_path=?",
        (aid, str(strm_path)),
    ) or 0)


def backfill_dir_entries_map(dir_path: str, account_id: int | None = None, dir_cache: dict | None = None) -> dict[str, dict]:
    """按父目录批量调用 115 `list_entries` 获取文件名 -> 条目映射（含 `pick_code`/`sha1`/`size`/`id`）。

    用于老库切换内置 302 模式及老片补同步字幕；同目录只查一次，严禁逐文件发单请求。
    """
    from ...pan115 import client as _pan_cli
    norm = "/" + str(dir_path or "").strip("/")
    cache = dir_cache if dir_cache is not None else {}
    if norm in cache:
        return cache[norm]
    aid = _pan_mgr.resolve_account_id(account_id)
    by_name: dict[str, dict] = {}
    try:
        with _pan_mgr.account_scope(aid):
            cid = _pan_cli.resolve_dir_cid(norm)
            if cid:
                entries = _pan_cli.list_entries(int(cid), limit=2000)
                for e in entries:
                    nm = str(e.get("name") or "").strip()
                    if nm and not e.get("is_dir"):
                        by_name[nm] = {
                            "id": str(e.get("id") or ""),
                            "name": nm,
                            "size": int(e.get("size") or 0),
                            "sha1": str(e.get("sha1") or ""),
                            "pick_code": str(e.get("pick_code") or ""),
                            "dir_path": norm,
                            "pan_path": f"{norm.rstrip('/')}/{nm}",
                        }
                # 节流避风控
                time.sleep(0.25 * max(1, int(_pan_cli.pace_factor(aid))))
    except Exception as exc:
        logstream.warn("strm", f"回填目录索引失败 {norm}: {exc}", account_id=aid)
    cache[norm] = by_name
    return by_name


def enrich_items_pick_code_and_subs(
    placed_items: list[dict],
    *,
    account_id: int,
    sync_subtitles: bool,
    dir_cache: dict | None = None,
    cancel_cb=None,
) -> list[dict]:
    """为缺少 `pick_code`（或需探测同目录字幕）的条目按父目录批量补齐信息。"""
    from ...core.media_parser import SUBTITLE_EXTENSIONS, match_subtitle_for_video
    from ...pan115.auto_move_utils import strip_duplicate_suffix

    out: list[dict] = []
    for item in placed_items or []:
        if cancel_cb and cancel_cb():
            break
        it = dict(item)
        dp = str(it.get("dest_path") or "").strip().rstrip("/")
        dn = str(it.get("dest_name") or "").strip()
        if not dp or not dn:
            out.append(it)
            continue
        pan_full = f"{dp}/{dn}" if dp != "/" else f"/{dn}"
        pc = str(it.get("pick_code") or "").strip()
        if not pc:
            pc = lookup_pick_code_from_scan(account_id, str(it.get("file_id") or ""), pan_full)
        need_dir_fetch = (not pc) or (sync_subtitles and "subtitles" not in it)
        if need_dir_fetch:
            dir_map = backfill_dir_entries_map(dp, account_id=account_id, dir_cache=dir_cache)
            hit = dir_map.get(dn)
            # 文件在 115 外部改名但未移动时，按 file_id 兜底匹配同目录条目
            fid_str = str(it.get("file_id") or "").strip()
            if not hit and fid_str and dir_map:
                hit = next((e for e in dir_map.values() if str(e.get("id") or "") == fid_str), None)
                if hit and hit.get("name"):
                    dn = str(hit["name"])
                    pan_full = f"{dp}/{dn}" if dp != "/" else f"/{dn}"
            if hit:
                if not pc and hit.get("pick_code"):
                    pc = str(hit["pick_code"])
                if not it.get("file_id") and hit.get("id"):
                    it["file_id"] = str(hit["id"])
                if not it.get("sha1") and hit.get("sha1"):
                    it["sha1"] = str(hit["sha1"])
                if not it.get("size") and hit.get("size"):
                    it["size"] = int(hit["size"])
            if sync_subtitles and "subtitles" not in it and dir_map:
                sub_names = [
                    nm for nm in dir_map
                    if os.path.splitext(strip_duplicate_suffix(nm)[0])[1].lower() in SUBTITLE_EXTENSIONS
                ]
                matched: list[dict] = []
                for sub_fn, lang_tag in match_subtitle_for_video(dn, sub_names):
                    se = dir_map.get(sub_fn)
                    if se:
                        matched.append({
                            "id": str(se.get("id") or ""),
                            "name": sub_fn,
                            "size": int(se.get("size") or 0),
                            "sha1": str(se.get("sha1") or ""),
                            "pick_code": str(se.get("pick_code") or ""),
                            "pan_path": str(se.get("pan_path") or f"{posixpath.dirname(pan_full)}/{sub_fn}"),
                            "lang_tag": lang_tag,
                            "ext": os.path.splitext(strip_duplicate_suffix(sub_fn)[0])[1].lower(),
                        })
                it["subtitles"] = matched
        it["pick_code"] = pc
        it["pan_path"] = pan_full
        out.append(it)
    return out
