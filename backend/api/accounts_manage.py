"""多 115 账户管理路由：工作区增删改查、切换默认账户、配置克隆。"""
from __future__ import annotations

import time
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from .. import config, database as db
from ..core import classifier, filters, logstream, subscribe, transfer_gate
from ..db.accounts import ACCOUNT_SETTING_KEYS, INHERIT_GLOBAL_SETTING_KEYS, _sync_default_account_settings_in_tx
from ..pan115 import client as pan, dirs as pan_dirs, manager as pan_mgr
from ..worker import queue_guard, scan_index
from ..worker.jobs import auto_move as auto_move_job
from .deps import require_user

router = APIRouter(prefix="/api")


class AccountCreateIn(BaseModel):
    name: str
    enabled: bool = False
    is_default: bool = False
    priority: int = Field(default=100, ge=0, le=9999)
    clone_from_id: int | None = None
    clone_rules: bool = False
    clone_blacklist: bool = False
    clone_media_settings: bool = False


class AccountPatchIn(BaseModel):
    name: str | None = None
    enabled: bool | None = None
    is_default: bool | None = None
    priority: int | None = Field(default=None, ge=0, le=9999)


class AccountCloneIn(BaseModel):
    source_account_id: int
    clone_rules: bool = True
    clone_blacklist: bool = True
    clone_media_settings: bool = True


def _default_id_in_tx(conn) -> int:
    r = conn.execute("SELECT id FROM accounts WHERE is_default=1 ORDER BY id ASC LIMIT 1").fetchone()
    if r:
        return int(r["id"])
    r = conn.execute("SELECT id FROM accounts ORDER BY id ASC LIMIT 1").fetchone()
    return int(r["id"]) if r else 1


def _clone_account_config_in_tx(
    conn,
    src_aid: int,
    dst_aid: int,
    *,
    clone_rules: bool = False,
    clone_blacklist: bool = False,
    clone_media_settings: bool = False,
) -> dict[str, int]:
    """在既有事务内按需从源账户复制分类规则/路由/黑名单/工作区偏好到目标账户（不复制频道/订阅）。"""
    copied = {"rules": 0, "routes": 0, "blacklist": 0, "settings": 0}
    now = time.time()
    default_aid = _default_id_in_tx(conn)

    def _read_src_setting_conn(key: str):
        r = conn.execute(
            "SELECT value FROM account_settings WHERE account_id=? AND key=?",
            (src_aid, key),
        ).fetchone()
        if r is not None:
            return r["value"]
        if src_aid == default_aid or key in INHERIT_GLOBAL_SETTING_KEYS:
            g = conn.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
            if g is not None:
                return g["value"]
        return None

    if clone_rules:
        existing_rules = {
            (r["pattern"], r["category"], r["scope"] or "full", r["channels"] or "")
            for r in conn.execute(
                "SELECT pattern, category, scope, channels FROM rules WHERE account_id=?",
                (dst_aid,),
            ).fetchall()
        }
        rows = conn.execute(
            "SELECT pattern, category, priority, enabled, note, scope, channels FROM rules WHERE account_id=? ORDER BY id",
            (src_aid,),
        ).fetchall()
        for r in rows:
            sig = (r["pattern"], r["category"], r["scope"] or "full", r["channels"] or "")
            if sig in existing_rules:
                continue
            conn.execute(
                "INSERT INTO rules(account_id,pattern,category,priority,enabled,note,scope,channels) "
                "VALUES(?,?,?,?,?,?,?,?)",
                (dst_aid, r["pattern"], r["category"], r["priority"], r["enabled"],
                 r["note"], r["scope"] or "full", r["channels"] or ""),
            )
            existing_rules.add(sig)
            copied["rules"] += 1

        route_rows = conn.execute(
            "SELECT category, target_dir, offline_dir FROM routes WHERE account_id=? ORDER BY category",
            (src_aid,),
        ).fetchall()
        for r in route_rows:
            conn.execute(
                "INSERT OR REPLACE INTO routes(account_id,category,target_dir,offline_dir) VALUES(?,?,?,?)",
                (dst_aid, r["category"], r["target_dir"], r["offline_dir"]),
            )
            copied["routes"] += 1

        raw_val = _read_src_setting_conn("default_target_dir")
        if raw_val is not None:
            conn.execute(
                "INSERT OR REPLACE INTO account_settings(account_id,key,value) VALUES(?,?,?)",
                (dst_aid, "default_target_dir", raw_val),
            )
            copied["settings"] += 1

    if clone_blacklist:
        rows = conn.execute(
            "SELECT type, value, note FROM blacklist WHERE account_id=? ORDER BY id",
            (src_aid,),
        ).fetchall()
        for r in rows:
            cur = conn.execute(
                "INSERT OR IGNORE INTO blacklist(account_id,type,value,note,created_at) VALUES(?,?,?,?,?)",
                (dst_aid, r["type"], r["value"], r["note"], now),
            )
            if cur.rowcount and cur.rowcount > 0:
                copied["blacklist"] += 1

    if clone_media_settings:
        for key in (
            "unclassified_action",
            "daily_limit",
            "min_size_gb",
            "offline_min_valid_mb",
            "enable_share_transfer",
            "enable_offline_download",
        ):
            raw_val = _read_src_setting_conn(key)
            if raw_val is not None:
                conn.execute(
                    "INSERT OR REPLACE INTO account_settings(account_id,key,value) VALUES(?,?,?)",
                    (dst_aid, key, raw_val),
                )
                if dst_aid == default_aid and key in ACCOUNT_SETTING_KEYS:
                    conn.execute(
                        "INSERT OR REPLACE INTO settings(key,value) VALUES(?,?)",
                        (key, raw_val),
                    )
                copied["settings"] += 1

    if dst_aid == default_aid and (clone_media_settings or clone_rules):
        _sync_default_account_settings_in_tx(conn, dst_aid)
    return copied


def _clone_account_config(
    src_aid: int,
    dst_aid: int,
    *,
    clone_rules: bool = False,
    clone_blacklist: bool = False,
    clone_media_settings: bool = False,
) -> dict[str, int]:
    with db.transaction() as conn:
        copied = _clone_account_config_in_tx(
            conn,
            src_aid,
            dst_aid,
            clone_rules=clone_rules,
            clone_blacklist=clone_blacklist,
            clone_media_settings=clone_media_settings,
        )
    if clone_rules:
        classifier.invalidate(dst_aid)
    if clone_blacklist:
        filters.invalidate(dst_aid)
    return copied


def _enrich_account(
    acc: dict,
    *,
    default_aid: int | None = None,
    settings_map: dict[tuple[int, str], object] | None = None,
    global_cookie_ok: object = None,
) -> dict:
    aid = int(acc["id"])
    def_id = default_aid if default_aid is not None else db.get_default_account_id()
    risk = pan.risk_status(account_id=aid)
    gate = transfer_gate.get_exclusive_status(account_id=aid)
    rt = pan_mgr.get_runtime(aid)
    cookie_ok = None
    pan_name = ""
    sp: dict = {}
    with rt.cache_lock:
        if rt.login_cache is not None:
            cached = rt.login_cache[1] or {}
            if cached.get("ok") is not None:
                cookie_ok = bool(cached.get("ok"))
            pan_name = str(cached.get("name") or "").strip()
        sp = rt.space_cache[1] if rt.space_cache is not None else {}
    if cookie_ok is None:
        if settings_map is not None:
            cookie_ok = settings_map.get((aid, "cookie_ok"))
        else:
            cookie_ok = db.get_account_setting(aid, "cookie_ok", None)
        if cookie_ok is None and aid == def_id:
            cookie_ok = global_cookie_ok if settings_map is not None else db.get_setting("cookie_ok", None)
    if not pan_name:
        if settings_map is not None:
            pan_name = str(settings_map.get((aid, "pan_name")) or "").strip()
        else:
            pan_name = str(db.get_account_setting(aid, "pan_name", "") or "").strip()
    sp_total = int((sp or {}).get("total") or 0) or int(acc.get("space_total") or 0)
    sp_used = int((sp or {}).get("use") or 0) or int(acc.get("space_used") or 0)
    out = {k: v for k, v in acc.items() if k != "cookie_file"}
    out.update({
        "enabled": bool(acc.get("enabled", 1)),
        "is_default": bool(acc.get("is_default", 0)),
        "cookie_ok": cookie_ok,
        "pan_name": pan_name,
        "space_total": sp_total,
        "space_used": sp_used,
        "risk": risk,
        "gate_busy": bool(gate.get("busy")),
        "active_mode": gate.get("active_mode", "none"),
    })
    return out


@router.get("/accounts")
def list_accounts(_=Depends(require_user)):
    import json as _json
    rows = db.list_accounts(enabled_only=False)
    default_aid = db.get_default_account_id()
    settings_map: dict[tuple[int, str], object] = {}
    for srow in db.query("SELECT account_id, key, value FROM account_settings WHERE key IN ('cookie_ok','pan_name')"):
        try:
            val = _json.loads(srow["value"])
        except Exception:
            val = srow["value"]
        settings_map[(int(srow["account_id"]), str(srow["key"]))] = val
    g_ok = db.get_setting("cookie_ok", None)
    return {
        "accounts": [
            _enrich_account(r, default_aid=default_aid, settings_map=settings_map, global_cookie_ok=g_ok)
            for r in rows
        ],
        "default_account_id": default_aid,
    }


@router.post("/accounts")
def create_account(body: AccountCreateIn, _=Depends(require_user)):
    name = (body.name or "").strip()[:60]
    if not name:
        raise HTTPException(400, "请输入账户备注名")
    if body.enabled:
        raise HTTPException(
            400,
            "新建工作区默认停用，不能直接启用：请先创建，切换到该工作区绑定 115 登录态并添加至少一个监控频道后再开启启用",
        )
    if body.is_default:
        raise HTTPException(
            400,
            "新建工作区不能直接设为默认工作区：请先创建，切换到该工作区完成 115 登录与频道配置后再切换默认",
        )
    copied = None
    src_name = ""
    with db.transaction() as conn:
        dup = conn.execute("SELECT id FROM accounts WHERE LOWER(TRIM(name))=LOWER(?)", (name,)).fetchone()
        if dup:
            raise HTTPException(400, f"工作区名称「{name}」已存在，请使用其他名称")
        if body.clone_from_id:
            src_row = conn.execute("SELECT id, name FROM accounts WHERE id=?", (int(body.clone_from_id),)).fetchone()
            if not src_row:
                raise HTTPException(400, "克隆来源账户不存在")
            src_name = str(src_row["name"] or body.clone_from_id)
        now = time.time()
        cur = conn.execute(
            "INSERT INTO accounts(name,uid,cookie_file,enabled,is_default,priority,created_at) "
            "VALUES(?,?,?,?,?,?,?)",
            (name, "", "", 0, 0, int(body.priority), now),
        )
        aid = int(cur.lastrowid)
        resolved = str(db.account_cookie_path(aid))
        conn.execute("UPDATE accounts SET cookie_file=? WHERE id=?", (resolved, aid))
        conn.execute(
            "INSERT OR IGNORE INTO account_settings(account_id,key,value) VALUES(?,?,?)",
            (aid, "auto_move_enabled", "false"),
        )
        if body.clone_from_id:
            copied = _clone_account_config_in_tx(
                conn,
                int(body.clone_from_id),
                aid,
                clone_rules=body.clone_rules,
                clone_blacklist=body.clone_blacklist,
                clone_media_settings=body.clone_media_settings,
            )
    if copied is not None:
        if body.clone_rules:
            classifier.invalidate(aid)
        if body.clone_blacklist:
            filters.invalidate(aid)
    acc = db.get_account(aid) or {"id": aid, "name": name}
    detail = f"新建工作区「{name}」（默认停用，待绑定 115 登录态并添加监控频道后再启用）"
    if copied is not None:
        detail += (
            f"；已从「{src_name}」克隆配置：规则 {copied['rules']} 条 / 路由 {copied['routes']} 条"
            f" / 黑名单 {copied['blacklist']} 条 / 偏好 {copied['settings']} 项"
        )
    logstream.info("account", detail, account_id=aid)
    return {"ok": True, "account": _enrich_account(acc), "copied": copied}


def _check_account_ready_to_enable(aid: int) -> list[str]:
    """启用工作区前置校验（严格对齐主程序就绪检查）：115 已登录 + 启用中频道 +（纯 Userbot 频道时）Userbot 在线。"""
    reasons: list[str] = []
    st = pan.check_login(True, account_id=aid)
    if not st.get("ok"):
        reasons.append("115 未登录或 Cookie 失效，请先切换到该工作区并扫码登录或导入有效 Cookie")
    else:
        db.set_account_setting(aid, "cookie_ok", True)
        if st.get("name"):
            db.set_account_setting(aid, "pan_name", str(st["name"]).strip())
    rows = db.query("SELECT type, enabled FROM channels WHERE account_id=?", (aid,))
    enabled_ch = [dict(r) for r in rows if r["enabled"]]
    if not enabled_ch:
        reasons.append("尚未添加并启用至少一个监控频道")
    else:
        polling = [r for r in enabled_ch if r["type"] == "polling"]
        userbots = [r for r in enabled_ch if r["type"] == "userbot"]
        if userbots and not polling and not bool(db.get_setting("userbot_ok", False)):
            reasons.append("监控的频道均为 Userbot 频道，但全局 Userbot 未登录或已断开")
    return reasons


@router.patch("/accounts/{account_id}")
def patch_account(account_id: int, body: AccountPatchIn, _=Depends(require_user)):
    acc = db.get_account(account_id)
    if not acc:
        raise HTTPException(404, "账户不存在")
    before = dict(acc)
    aid = int(account_id)
    fields: dict = {}
    if body.name is not None:
        clean = body.name.strip()[:60]
        if not clean:
            raise HTTPException(400, "账户备注名不能为空")
        dup = db.query(
            "SELECT id FROM accounts WHERE LOWER(TRIM(name))=LOWER(?) AND id!=?",
            (clean, aid),
            one=True,
        )
        if dup:
            raise HTTPException(400, f"工作区名称「{clean}」已存在，请使用其他名称")
        fields["name"] = clean
    if body.priority is not None:
        fields["priority"] = int(body.priority)
    if body.is_default and body.enabled is False:
        raise HTTPException(400, "默认工作区必须保持启用状态，不能同时设为默认并停用")
    if body.enabled is False and bool(before.get("is_default")):
        raise HTTPException(400, "不能直接停用当前默认工作区，请先将其他就绪工作区设为默认")
    checked_ready = False
    if body.enabled is not None:
        if body.enabled and not bool(acc.get("enabled")):
            reasons = _check_account_ready_to_enable(aid)
            checked_ready = True
            if reasons:
                raise HTTPException(400, "暂无法启用工作区：" + "；".join(reasons))
        fields["enabled"] = 1 if body.enabled else 0
    if body.is_default:
        if not bool(acc.get("enabled")) and not checked_ready:
            reasons = _check_account_ready_to_enable(aid)
            if reasons:
                raise HTTPException(400, "暂无法设为默认工作区：" + "；".join(reasons))
        if not bool(acc.get("enabled")):
            fields["enabled"] = 1
        fields["is_default"] = 1
    acc = db.update_account(aid, **fields)
    if not acc:
        raise HTTPException(404, "账户不存在")
    if "name" in fields and fields["name"] != str(before.get("name") or ""):
        logstream.info(
            "account",
            f"工作区重命名：「{before.get('name')}」→「{fields['name']}」",
            account_id=aid,
        )
    if "enabled" in fields and bool(acc.get("enabled")) != bool(before.get("enabled")):
        if bool(acc.get("enabled")):
            logstream.info("account", "工作区已启用，开始参与转存与定时任务", account_id=aid)
        else:
            logstream.warn("account", "工作区已停用，暂停该工作区的转存与定时任务", account_id=aid)
    if fields.get("is_default") and not bool(before.get("is_default")):
        logstream.info("account", f"默认工作区已切换为「{acc.get('name')}」", account_id=aid)
    return {"ok": True, "account": _enrich_account(acc)}


@router.post("/accounts/{account_id}/default")
def set_default_account(account_id: int, _=Depends(require_user)):
    before = db.get_account(account_id)
    if not before:
        raise HTTPException(404, "账户不存在")
    auto_enabled = False
    if not bool(before.get("enabled")):
        # 设默认必须先通过就绪校验：禁止把未登录 / 无启用频道的工作区提升为默认
        reasons = _check_account_ready_to_enable(int(account_id))
        if reasons:
            raise HTTPException(400, "暂无法设为默认工作区：" + "；".join(reasons))
        auto_enabled = True
    acc = db.set_default_account(account_id)
    if not acc:
        raise HTTPException(404, "账户不存在")
    extra = "（已同步启用该工作区）" if auto_enabled else ""
    logstream.info(
        "account",
        f"默认工作区已切换为「{acc.get('name')}」{extra}",
        account_id=int(account_id),
    )
    return {"ok": True, "account": _enrich_account(acc), "auto_enabled": auto_enabled}


@router.post("/accounts/{account_id}/clone-config")
def clone_config(account_id: int, body: AccountCloneIn, _=Depends(require_user)):
    src = db.get_account(body.source_account_id)
    dst = db.get_account(account_id)
    if not dst or not src:
        raise HTTPException(404, "源账户或目标账户不存在")
    if int(account_id) == int(body.source_account_id):
        raise HTTPException(400, "源账户与目标账户不能相同")
    copied = _clone_account_config(
        int(body.source_account_id),
        int(account_id),
        clone_rules=body.clone_rules,
        clone_blacklist=body.clone_blacklist,
        clone_media_settings=body.clone_media_settings,
    )
    logstream.info(
        "account",
        f"已将「{src.get('name')}」的配置克隆到「{dst.get('name')}」："
        f"规则 {copied['rules']} 条 / 路由 {copied['routes']} 条"
        f" / 黑名单 {copied['blacklist']} 条 / 偏好 {copied['settings']} 项",
        account_id=int(account_id),
    )
    return {"ok": True, "copied": copied}


@router.delete("/accounts/{account_id}")
def delete_account(account_id: int, _=Depends(require_user)):
    acc = db.get_account(account_id)
    if not acc:
        raise HTTPException(404, "账户不存在")
    aid = int(account_id)
    name = str(acc.get("name") or f"工作区#{aid}")
    # 删除前并发任务守卫：防止工作区仍在转存、云下载、整理或扫描时删库导致半成品状态与孤儿写回
    if transfer_gate.is_transfer_active(account_id=aid):
        raise HTTPException(409, f"工作区「{name}」正在执行转存任务，请等待当前任务完成后再删除")
    if transfer_gate.is_exclusive_busy(account_id=aid):
        mode_label = transfer_gate.get_active_mode_label(account_id=aid) or "互斥整理"
        raise HTTPException(409, f"工作区「{name}」正在执行「{mode_label}」，请等待结束或先停止后再删除")
    if scan_index.has_running_job(aid):
        raise HTTPException(409, f"工作区「{name}」正在执行目录扫描任务，请等待结束或取消后再删除")
    active_tx = db.query(
        "SELECT status FROM transfers WHERE account_id=? AND status IN ('running','submitted') LIMIT 1",
        (aid,),
        one=True,
    )
    if active_tx:
        st_label = "云下载" if active_tx["status"] == "submitted" else "转存"
        raise HTTPException(409, f"工作区「{name}」仍有进行中的{st_label}任务，请等待完成或停止后再删除")

    try:
        ok = db.delete_account(aid)
    except ValueError as e:
        raise HTTPException(400, str(e))
    # 级联清理该工作区全部内存运行态、门闸、目录缓存、空间探针、扫描注册与规则缓存
    pan_mgr.remove_runtime(aid)
    transfer_gate.remove_account_gate(aid)
    pan_dirs.clear_dir_cache(aid)
    try:
        from .account import _invalidate_force_status
        _invalidate_force_status(aid)
    except Exception:
        pass
    try:
        from .manage.system import _clear_dashboard_cache, _last_probe_by_acc, _probe_lock
        _clear_dashboard_cache(aid)
        with _probe_lock:
            _last_probe_by_acc.pop(aid, None)
    except Exception:
        pass
    try:
        from .files_common import _clear_stat_cache
        _clear_stat_cache(aid)
    except Exception:
        pass
    queue_guard.clear_account_caches(aid)
    scan_index.clear_account_jobs(aid)
    auto_move_job.clear_auto_move_runtime(aid)
    classifier.invalidate(aid)
    filters.invalidate(aid)
    subscribe.invalidate_cache(aid)
    raw_cookie = str(acc.get("cookie_file") or "").strip()
    if raw_cookie:
        try:
            cp = Path(raw_cookie)
            if not cp.is_symlink() and cp.suffix.lower() == ".txt":
                resolved = cp.resolve()
                allowed_roots = (Path(config.DATA_DIR).resolve(), (Path(config.DATA_DIR) / "cookies").resolve())
                is_legacy = resolved == Path(config.COOKIE_FILE).resolve()
                in_cookies = allowed_roots[1] in resolved.parents
                if (is_legacy or in_cookies) and resolved.exists():
                    resolved.unlink(missing_ok=True)
        except OSError:
            pass
    logstream.info(
        "account",
        f"已删除工作区 #{aid}「{name}」，该工作区的配置与登录态已清理",
        account_id=aid,
    )
    return {"ok": ok, "default_account_id": db.get_default_account_id()}
