"""多 115 账户管理路由：工作区增删改查、切换默认账户、配置克隆。"""
from __future__ import annotations

import time
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from .. import database as db
from ..core import classifier, filters, logstream, transfer_gate
from ..pan115 import client as pan, manager as pan_mgr
from .deps import require_user

router = APIRouter(prefix="/api")


class AccountCreateIn(BaseModel):
    name: str
    enabled: bool = False
    is_default: bool = False
    priority: int = 100
    clone_from_id: int | None = None
    clone_rules: bool = False
    clone_blacklist: bool = False
    clone_media_settings: bool = False


class AccountPatchIn(BaseModel):
    name: str | None = None
    enabled: bool | None = None
    is_default: bool | None = None
    priority: int | None = None


class AccountCloneIn(BaseModel):
    source_account_id: int
    clone_rules: bool = True
    clone_blacklist: bool = True
    clone_media_settings: bool = True


def _clone_account_config(
    src_aid: int,
    dst_aid: int,
    *,
    clone_rules: bool = False,
    clone_blacklist: bool = False,
    clone_media_settings: bool = False,
) -> dict[str, int]:
    """按需从源账户原子复制分类规则/路由/黑名单/工作区偏好到目标账户（不复制频道/订阅）。"""
    copied = {"rules": 0, "routes": 0, "blacklist": 0, "settings": 0}
    now = time.time()

    def _read_src_setting_conn(conn, key: str):
        r = conn.execute(
            "SELECT value FROM account_settings WHERE account_id=? AND key=?",
            (src_aid, key),
        ).fetchone()
        if r is not None:
            return r["value"]
        if src_aid == db.get_default_account_id():
            g = conn.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
            if g is not None:
                return g["value"]
        return None

    with db.transaction() as conn:
        if clone_rules:
            rows = conn.execute(
                "SELECT pattern, category, priority, enabled, note FROM rules WHERE account_id=? ORDER BY id",
                (src_aid,),
            ).fetchall()
            for r in rows:
                conn.execute(
                    "INSERT INTO rules(account_id,pattern,category,priority,enabled,note) VALUES(?,?,?,?,?,?)",
                    (dst_aid, r["pattern"], r["category"], r["priority"], r["enabled"], r["note"]),
                )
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

            raw_val = _read_src_setting_conn(conn, "default_target_dir")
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
                conn.execute(
                    "INSERT OR IGNORE INTO blacklist(account_id,type,value,note,created_at) VALUES(?,?,?,?,?)",
                    (dst_aid, r["type"], r["value"], r["note"], now),
                )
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
                raw_val = _read_src_setting_conn(conn, key)
                if raw_val is not None:
                    conn.execute(
                        "INSERT OR REPLACE INTO account_settings(account_id,key,value) VALUES(?,?,?)",
                        (dst_aid, key, raw_val),
                    )
                    copied["settings"] += 1

    if clone_rules:
        classifier.invalidate(dst_aid)
    if clone_blacklist:
        filters.invalidate(dst_aid)
    return copied


def _enrich_account(acc: dict) -> dict:
    aid = int(acc["id"])
    risk = pan.risk_status(account_id=aid)
    gate = transfer_gate.get_exclusive_status(account_id=aid)
    rt = pan_mgr.get_runtime(aid)
    cookie_ok = None
    pan_name = ""
    with rt.cache_lock:
        if rt.login_cache is not None:
            cached = rt.login_cache[1] or {}
            if cached.get("ok") is not None:
                cookie_ok = bool(cached.get("ok"))
            pan_name = str(cached.get("name") or "").strip()
        sp = rt.space_cache[1] if rt.space_cache is not None else {}
    if cookie_ok is None:
        cookie_ok = db.get_account_setting(aid, "cookie_ok", None)
        if cookie_ok is None and aid == db.get_default_account_id():
            cookie_ok = db.get_setting("cookie_ok", None)
    if not pan_name:
        pan_name = str(db.get_account_setting(aid, "pan_name", "") or "").strip()
    return {
        **acc,
        "enabled": bool(acc.get("enabled", 1)),
        "is_default": bool(acc.get("is_default", 0)),
        "cookie_ok": cookie_ok,
        "pan_name": pan_name,
        "space_total": int((sp or {}).get("total") or 0),
        "space_used": int((sp or {}).get("use") or 0),
        "risk": risk,
        "gate_busy": bool(gate.get("busy")),
        "active_mode": gate.get("active_mode", "none"),
    }


@router.get("/accounts")
def list_accounts(_=Depends(require_user)):
    rows = db.list_accounts(enabled_only=False)
    return {
        "accounts": [_enrich_account(r) for r in rows],
        "default_account_id": db.get_default_account_id(),
    }


@router.post("/accounts")
def create_account(body: AccountCreateIn, _=Depends(require_user)):
    name = (body.name or "").strip()[:60]
    if not name:
        raise HTTPException(400, "请输入账户备注名")
    dup = db.query("SELECT id FROM accounts WHERE LOWER(TRIM(name))=LOWER(?)", (name,), one=True)
    if dup:
        raise HTTPException(400, f"工作区名称「{name}」已存在，请使用其他名称")
    if body.clone_from_id and not db.get_account(body.clone_from_id):
        raise HTTPException(400, "克隆来源账户不存在")
    if body.enabled:
        # 新工作区在创建前不可能已有登录态与频道，直接启用必然不可用；
        # 与 PATCH 启用校验保持一致，禁止绕过就绪检查。
        raise HTTPException(
            400,
            "新建工作区默认停用，不能直接启用：请先创建，切换到该工作区绑定 115 登录态并添加至少一个监控频道后再开启启用",
        )
    acc = db.create_account(
        name,
        enabled=body.enabled,
        is_default=body.is_default,
        priority=body.priority,
    )
    aid = int(acc["id"])
    copied = None
    if body.clone_from_id:
        copied = _clone_account_config(
            int(body.clone_from_id),
            aid,
            clone_rules=body.clone_rules,
            clone_blacklist=body.clone_blacklist,
            clone_media_settings=body.clone_media_settings,
        )
    detail = f"新建工作区「{name}」（默认停用，待绑定 115 登录态并添加监控频道后再启用）"
    if copied is not None:
        src_name = str((db.get_account(int(body.clone_from_id)) or {}).get("name") or body.clone_from_id)
        detail += (
            f"；已从「{src_name}」克隆配置：规则 {copied['rules']} 条 / 路由 {copied['routes']} 条"
            f" / 黑名单 {copied['blacklist']} 条 / 偏好 {copied['settings']} 项"
        )
    logstream.info("account", detail, account_id=aid)
    return {"ok": True, "account": _enrich_account(acc), "copied": copied}


def _check_account_ready_to_enable(aid: int) -> list[str]:
    """启用工作区前置校验（严格对齐主程序就绪检查）：115 已登录 + 启用中频道 +（纯 Userbot 频道时）Userbot 在线。"""
    reasons: list[str] = []
    st = pan.check_login(False, account_id=aid)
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
    fields = {}
    if body.name is not None:
        clean = body.name.strip()[:60]
        if not clean:
            raise HTTPException(400, "账户备注名不能为空")
        dup = db.query(
            "SELECT id FROM accounts WHERE LOWER(TRIM(name))=LOWER(?) AND id!=?",
            (clean, int(account_id)),
            one=True,
        )
        if dup:
            raise HTTPException(400, f"工作区名称「{clean}」已存在，请使用其他名称")
        fields["name"] = clean
    if body.enabled is not None:
        if body.enabled and not bool(acc.get("enabled")):
            reasons = _check_account_ready_to_enable(int(account_id))
            if reasons:
                raise HTTPException(400, "暂无法启用工作区：" + "；".join(reasons))
        fields["enabled"] = 1 if body.enabled else 0
    if body.priority is not None:
        fields["priority"] = int(body.priority)
    if body.is_default:
        fields["is_default"] = 1
        if not bool(acc.get("enabled")):
            reasons = _check_account_ready_to_enable(int(account_id))
            if not reasons:
                fields["enabled"] = 1
    acc = db.update_account(account_id, **fields)
    aid = int(account_id)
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
    acc = db.set_default_account(account_id)
    extra = "" if bool(before.get("enabled")) else "（已自动启用该工作区）"
    logstream.info(
        "account",
        f"默认工作区已切换为「{acc.get('name')}」{extra}",
        account_id=int(account_id),
    )
    return {"ok": True, "account": _enrich_account(acc)}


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
    try:
        ok = db.delete_account(account_id)
    except ValueError as e:
        raise HTTPException(400, str(e))
    pan_mgr.reset_runtime(account_id)
    cookie_path = Path(str(acc.get("cookie_file") or ""))
    if account_id != 1 and cookie_path.exists():
        try:
            cookie_path.unlink()
        except OSError:
            pass
    name = str(acc.get("name") or f"工作区#{account_id}")
    logstream.info(
        "account",
        f"已删除工作区「{name}」，该工作区的配置与登录态已清理",
        account_id=int(account_id),
    )
    return {"ok": ok, "default_account_id": db.get_default_account_id()}
