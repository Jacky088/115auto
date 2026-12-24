"""媒体状态概览、规则 CRUD 与策略设置路由。"""
from __future__ import annotations

import json
import re
import time
from pathlib import Path

from fastapi import APIRouter, HTTPException

from ... import config, database as db
from ...core import transfer_gate
from ...core.media_parser import validate_organize_template
from ...worker import media_worker
from ..media_strm import validate_and_normalize_strm_settings, validate_media_schedule_settings
from .models import MediaSettingsIn, RuleIn

_APP_BACKEND_DIR = Path(__file__).resolve().parents[2]

router = APIRouter()


@router.get("/status")
def media_status():
    from ...pan115 import manager as _pan_mgr
    aid = _pan_mgr.resolve_account_id(None)
    rows = db.query(
        "SELECT status, count(*) c FROM media_tasks WHERE account_id=? AND task_kind='scrape' GROUP BY status",
        (aid,),
    )
    counts = {r["status"]: int(r["c"]) for r in rows}
    org_rules = db.query("SELECT count(*) c FROM media_rules WHERE account_id=? AND enabled=1 AND organize_enabled=1", (aid,), one=True)["c"]
    scr_rules = db.query("SELECT count(*) c FROM media_rules WHERE account_id=? AND enabled=1 AND scrape_enabled=1", (aid,), one=True)["c"]
    rec_cnt = db.query("SELECT count(*) c FROM organized_records WHERE account_id=? AND undone=0 AND COALESCE(status,'done')='done'", (aid,), one=True)["c"]
    dedupe_rules_cnt = db.query("SELECT count(*) c FROM dedupe_rules WHERE account_id=? AND enabled=1", (aid,), one=True)["c"]
    strm_ready_cnt = db.query(
        "SELECT count(*) c FROM media_tasks WHERE account_id=? AND task_kind='scrape' AND status='done' AND local_meta_dir!='' AND target_path!=''",
        (aid,),
        one=True,
    )["c"]
    from ...worker.media_worker import strm as media_strm, strm_audit
    strm_ready = not bool(media_strm.check_strm_prerequisites(media_worker.get_media_settings(account_id=aid)))
    return {
        "running": media_worker.is_system_running(),
        "tmdb_configured": bool(str(db.get_setting("tmdb_api_key", "") or "").strip()),
        "strm_configured": strm_ready,
        "strm_rebuild_needed": strm_audit.get_strm_rebuild_needed(aid),
        "enabled": {
            "organize": bool(db.get_setting("media_organize_enabled", False)),
            "scrape": bool(db.get_setting("media_scrape_enabled", False)),
            "strm": bool(db.get_account_setting(aid, "media_strm_enabled", False)),
            "dedupe": bool(db.get_setting("media_dedupe_enabled", False)),
        },
        "gate": transfer_gate.get_exclusive_status(account_id=aid),
        "counts": {
            "need_confirm": counts.get("need_confirm", 0),
            "staged": counts.get("staged", 0),
            "queued": counts.get("queued", 0),
            "running": counts.get("running", 0),
            "done": counts.get("done", 0),
            "skipped": counts.get("skipped", 0),
            "failed": counts.get("failed", 0),
            "ignored": counts.get("ignored", 0),
            "organize_rules": int(org_rules or 0),
            "scrape_rules": int(scr_rules or 0),
            "records": int(rec_cnt or 0),
            "dedupe_rules": int(dedupe_rules_cnt or 0),
            "strm_ready": int(strm_ready_cnt or 0),
        },
        "last_run": {
            out_k: float(
                db.get_account_setting(aid, src_k, None)
                if db.get_account_setting(aid, src_k, None) is not None
                else (db.get_setting(src_k, 0) if aid == _pan_mgr.default_account_id() else 0)
                or 0
            )
            for out_k, src_k in (
                ("organize", "media_organize_last_run"),
                ("scrape", "media_scrape_last_run"),
                ("strm", "media_strm_last_run"),
                ("dedupe", "dedupe_last_run"),
                ("media_organize_last_run", "media_organize_last_run"),
                ("media_scrape_last_run", "media_scrape_last_run"),
                ("media_strm_last_run", "media_strm_last_run"),
                ("dedupe_last_run", "dedupe_last_run"),
            )
        },
        "schedule": {
            "organize_enabled": bool(db.get_setting("media_organize_schedule_enabled", False)),
            "organize_type": str(db.get_setting("media_organize_schedule_type", "interval") or "interval"),
            "organize_hours": int(db.get_setting("media_organize_schedule_hours", 12) or 12),
            "scrape_auto_on_new": bool(db.get_setting("media_scrape_auto_on_new", False)),
        },
    }


def _norm_media_dir(raw: str, label: str, allow_empty: bool = False) -> str:
    s = str(raw or "").strip()
    if not s:
        if allow_empty:
            return ""
        raise HTTPException(400, f"{label}不能为空")
    if "\x00" in s or "\\" in s:
        raise HTTPException(400, f"{label}包含非法字符")
    segs = [seg for seg in s.split("/") if seg]
    if not segs or any(seg in (".", "..") for seg in segs):
        raise HTTPException(400, f"{label}不能为根目录 `/` 或包含 `.` / `..` 路径段")
    return "/" + "/".join(segs)


def _sync_media_rule_schedules(account_id: int | None = None) -> None:
    org_cnt = (db.query(
        "SELECT count(*) c FROM media_rules mr JOIN accounts a ON a.id=mr.account_id"
        " WHERE a.enabled=1 AND mr.enabled=1 AND mr.organize_enabled=1",
        one=True,
    ) or {}).get("c", 0)
    if int(org_cnt or 0) <= 0 and db.get_setting("media_organize_schedule_enabled", False):
        db.set_setting("media_organize_schedule_enabled", False)
    scr_cnt = (db.query(
        "SELECT count(*) c FROM media_rules mr JOIN accounts a ON a.id=mr.account_id"
        " WHERE a.enabled=1 AND mr.enabled=1 AND mr.scrape_enabled=1",
        one=True,
    ) or {}).get("c", 0)
    if int(scr_cnt or 0) <= 0 and db.get_setting("media_scrape_auto_on_new", False):
        db.set_setting("media_scrape_auto_on_new", False)
    if account_id is not None:
        acc_scr = (db.query(
            "SELECT count(*) c FROM media_rules WHERE account_id=? AND enabled=1 AND scrape_enabled=1",
            (int(account_id),),
            one=True,
        ) or {}).get("c", 0)
        if int(acc_scr or 0) <= 0 and db.get_account_setting(int(account_id), "media_strm_auto_on_scrape", False):
            db.set_account_setting(int(account_id), "media_strm_auto_on_scrape", False)


@router.get("/rules")
def list_rules():
    from ...pan115 import manager as _pan_mgr
    aid = _pan_mgr.resolve_account_id(None)
    return [dict(r) for r in db.query("SELECT * FROM media_rules WHERE account_id=? ORDER BY id ASC", (aid,))]


def _rule_name(raw: str, src: str) -> str:
    """规则名称统一截断到 80 字符，避免前端超长输入写入数据库。"""
    name = (raw or "").strip()[:80]
    return name or src.rsplit("/", 1)[-1][:80]


def _has_active_media_task(aid: int) -> bool:
    """当前工作区是否有目录整理/媒体刮削任务正在执行（含门禁占用与活跃协程引用）。"""
    from ...pan115 import manager as _pan_mgr
    if transfer_gate.get_active_mode(account_id=aid) in ("organize", "scrape"):
        return True
    keys = [f"organize:{aid}", f"scrape:{aid}"]
    if aid == _pan_mgr.default_account_id():
        keys.extend(["organize", "scrape"])
    for key in keys:
        t = media_worker._ACTIVE_TASK_REF.get(key)
        if t is not None and not t.done():
            return True
    return False


@router.post("/rules")
def create_rule(body: RuleIn):
    from ...pan115 import manager as _pan_mgr
    aid = _pan_mgr.resolve_account_id(None)
    src = _norm_media_dir(body.source_dir, "源监控目录")
    tgt = _norm_media_dir(body.target_dir, "目标目录", allow_empty=True) or src
    mt = body.media_type if body.media_type in ("auto", "movie", "tv") else "auto"
    rid = db.insert(
        "INSERT INTO media_rules(account_id,name,source_dir,target_dir,media_type,organize_enabled,scrape_enabled,enabled,created_at) "
        "VALUES(?,?,?,?,?,?,?,?,?)",
        (
            aid,
            _rule_name(body.name, src),
            src, tgt, mt,
            1 if body.organize_enabled else 0,
            1 if body.scrape_enabled else 0,
            1 if body.enabled else 0,
            time.time(),
        ),
    )
    dup = db.query(
        "SELECT id FROM media_rules WHERE account_id=? AND source_dir=? AND id!=? LIMIT 1",
        (aid, src, rid),
        one=True,
    )
    out: dict = {"ok": True, "id": rid}
    if dup:
        out["warning"] = f"该源监控目录已存在其他规则（#{dup['id']}），重复扫描同一目录可能产生重复候选"
    return out


@router.put("/rules/{rule_id}")
def update_rule(rule_id: int, body: RuleIn):
    from ...pan115 import manager as _pan_mgr
    aid = _pan_mgr.resolve_account_id(None)
    existing = db.query("SELECT id FROM media_rules WHERE id=? AND account_id=?", (rule_id, aid), one=True)
    if not existing:
        raise HTTPException(404, "规则不存在")
    src = _norm_media_dir(body.source_dir, "源监控目录")
    tgt = _norm_media_dir(body.target_dir, "目标目录", allow_empty=True) or src
    mt = body.media_type if body.media_type in ("auto", "movie", "tv") else "auto"
    db.execute(
        "UPDATE media_rules SET name=?, source_dir=?, target_dir=?, media_type=?, "
        "organize_enabled=?, scrape_enabled=?, enabled=? WHERE id=? AND account_id=?",
        (
            _rule_name(body.name, src),
            src, tgt, mt,
            1 if body.organize_enabled else 0,
            1 if body.scrape_enabled else 0,
            1 if body.enabled else 0,
            rule_id, aid,
        ),
    )
    _sync_media_rule_schedules(aid)
    dup = db.query(
        "SELECT id FROM media_rules WHERE account_id=? AND source_dir=? AND id!=? LIMIT 1",
        (aid, src, rule_id),
        one=True,
    )
    out: dict = {"ok": True}
    if dup:
        out["warning"] = f"该源监控目录已存在其他规则（#{dup['id']}），重复扫描同一目录可能产生重复候选"
    return out


@router.delete("/rules/{rule_id}")
def delete_rule(rule_id: int):
    from ...pan115 import manager as _pan_mgr
    aid = _pan_mgr.resolve_account_id(None)
    if _has_active_media_task(aid):
        raise HTTPException(409, "有目录整理/媒体刮削任务正在执行，请等待结束后再删除规则")
    db.execute("DELETE FROM media_rules WHERE id=? AND account_id=?", (rule_id, aid))
    _sync_media_rule_schedules(aid)
    return {"ok": True}


@router.get("/settings")
def get_settings():
    from ...pan115 import manager as _pan_mgr
    from ...worker.media_worker import strm_audit, strm_index
    aid = _pan_mgr.resolve_account_id(None)
    s = media_worker.get_media_settings(account_id=aid)
    s["tmdb_configured"] = bool(str(s.pop("tmdb_api_key", "") or "").strip())
    s["media_emby_api_key_configured"] = bool(str(s.pop("media_emby_api_key", "") or "").strip())
    s["media_strm_play_secret_configured"] = strm_index.is_play_secret_configured(aid)
    s["media_strm_deploy_region"] = str(db.get_setting("media_strm_deploy_region", "domestic") or "domestic")
    s["strm_rebuild_needed"] = strm_audit.get_strm_rebuild_needed(aid)
    s["pan115_login_risk_flag"] = db.get_setting("pan115_login_risk_flag", None)
    s["next_runs"] = media_worker.compute_media_organize_next_runs()
    return s


@router.put("/settings")
def save_settings(body: MediaSettingsIn):
    """保存媒体中心策略设置。

    说明：前端「策略与设置」页为降低误配置成本，保存时会固定写本地 NFO、下载海报并清空自定义
    元数据目录（由后端按工作区自动隔离到 MEDIA_META_DIR/acc_{id}）；这些默认值在此不做强制覆盖，
    以保留 API 直接调用时的显式配置能力。
    """
    data = body.model_dump(exclude_none=True)
    if "media_conflict_policy" in data and data["media_conflict_policy"] not in ("skip", "replace_if_better", "keep_both"):
        raise HTTPException(400, "非法冲突处理策略")
    eff_policy = data.get("media_conflict_policy", db.get_setting("media_conflict_policy", "skip"))
    eff_arch = str(db.get_setting("wash_archive_dir", "") or "").strip()
    if eff_policy == "replace_if_better" and not eff_arch.strip("/"):
        raise HTTPException(400, "选择「高画质替换」前，请先在「系统设置 → 洗版升级」配置旧版归档目录")
    for tpl_key, tpl_kind in (("media_organize_template_movie", "movie"), ("media_organize_template_tv", "tv")):
        if tpl_key in data:
            try:
                data[tpl_key] = validate_organize_template(data[tpl_key], kind=tpl_kind)
            except ValueError as e:
                raise HTTPException(400, str(e)) from e
    if "media_extra_min_mb" in data:
        data["media_extra_min_mb"] = max(0, min(2048, int(data["media_extra_min_mb"])))
    if "media_scrape_confidence_threshold" in data:
        data["media_scrape_confidence_threshold"] = max(50, min(99, int(data["media_scrape_confidence_threshold"])))
    if "media_scrape_margin_threshold" in data:
        data["media_scrape_margin_threshold"] = max(0, min(40, int(data["media_scrape_margin_threshold"])))
    if "media_scrape_wait_seconds" in data:
        data["media_scrape_wait_seconds"] = max(0, min(600, int(data["media_scrape_wait_seconds"])))
    if "media_organize_schedule_type" in data:
        st = str(data["media_organize_schedule_type"] or "").strip()
        if st not in ("interval", "fixed_times"):
            raise HTTPException(400, "定时整理调度模式只能为 interval 或 fixed_times")
        data["media_organize_schedule_type"] = st
    if "media_organize_schedule_hours" in data:
        data["media_organize_schedule_hours"] = max(1, min(168, int(data["media_organize_schedule_hours"])))
    if "media_organize_fixed_times" in data:
        ft = data["media_organize_fixed_times"]
        if isinstance(ft, str):
            try:
                ft = json.loads(ft)
            except Exception as e:
                raise HTTPException(400, "定时整理固定时间点格式不正确") from e
        if not isinstance(ft, list):
            raise HTTPException(400, "定时整理固定时间点必须是列表")
        clean = []
        for item in ft:
            m = re.match(r"^([01]?\d|2[0-3]):([0-5]\d)$", str(item).strip())
            if not m:
                continue
            clean.append(f"{int(m.group(1)):02d}:{int(m.group(2)):02d}")
        data["media_organize_fixed_times"] = sorted(set(clean))
    if "media_op_delay_min" in data:
        data["media_op_delay_min"] = max(0.3, min(30.0, float(data["media_op_delay_min"])))
    if "media_op_delay_max" in data:
        dmin = float(data.get("media_op_delay_min", db.get_setting("media_op_delay_min", 0.8)) or 0.8)
        data["media_op_delay_max"] = max(dmin, min(60.0, float(data["media_op_delay_max"])))
    elif "media_op_delay_min" in data:
        dmax = float(db.get_setting("media_op_delay_max", 2.0) or 2.0)
        if data["media_op_delay_min"] > dmax:
            data["media_op_delay_max"] = max(data["media_op_delay_min"], min(60.0, dmax))
    eff_sched_on = bool(data.get("media_organize_schedule_enabled", db.get_setting("media_organize_schedule_enabled", False)))
    eff_sched_type = str(data.get("media_organize_schedule_type", db.get_setting("media_organize_schedule_type", "interval")) or "interval")
    if eff_sched_on and eff_sched_type == "fixed_times":
        eff_times = data.get("media_organize_fixed_times", db.get_setting("media_organize_fixed_times", []))
        if not eff_times:
            raise HTTPException(400, "定时整理为「每天固定时间点」模式时，至少需保留一个时间点")
    from ...db.accounts import ACCOUNT_SETTING_KEYS
    from ...pan115 import manager as _pan_mgr
    aid = _pan_mgr.resolve_account_id(None)
    pending_meta_dir: Path | None = None
    if "media_local_meta_dir" in data:
        raw_dir = str(data["media_local_meta_dir"] or "").strip()
        if "\x00" in raw_dir:
            raise HTTPException(400, "元数据目录包含非法空字符")
        if raw_dir:
            raw_path = Path(raw_dir).expanduser()
            if not raw_path.is_absolute():
                raise HTTPException(400, "本地元数据目录必须填写绝对路径（如 /data/media_meta_2）")
            resolved_dir = raw_path.resolve()
            data_dir_resolved = config.DATA_DIR.resolve()
            media_meta_resolved = config.MEDIA_META_DIR.resolve()
            in_default_meta = resolved_dir.is_relative_to(media_meta_resolved)
            if (
                len(resolved_dir.parts) <= 1
                or resolved_dir == media_meta_resolved
                or resolved_dir.is_relative_to(_APP_BACKEND_DIR)
                or _APP_BACKEND_DIR.is_relative_to(resolved_dir)
                or (resolved_dir.is_relative_to(data_dir_resolved) and not in_default_meta)
                or data_dir_resolved.is_relative_to(resolved_dir)
            ):
                raise HTTPException(400, "本地元数据目录不允许设为系统根目录、程序目录或系统数据目录")
            # 禁止与其他工作区的默认隔离目录或已配置自定义目录重叠（防止跨账号元数据混写或误删）
            if in_default_meta:
                rel_parts = resolved_dir.relative_to(media_meta_resolved).parts
                if aid > 1 and (not rel_parts or rel_parts[0] != f"acc_{aid}"):
                    raise HTTPException(400, f"非默认工作区若放在默认元数据目录下，必须位于 acc_{aid} 子目录内")
                for seg in rel_parts:
                    if re.fullmatch(r"acc_\d+", seg) and seg != f"acc_{aid}":
                        raise HTTPException(400, f"本地元数据目录不允许与其他工作区隔离目录（{seg}）重叠")
            for other_acc in db.list_accounts(enabled_only=False):
                other_aid = int(other_acc["id"])
                if other_aid == aid:
                    continue
                other_raw = str(db.get_account_setting(other_aid, "media_local_meta_dir", "") or "").strip()
                if not other_raw:
                    continue
                try:
                    other_res = Path(other_raw).expanduser().resolve()
                    if resolved_dir.is_relative_to(other_res) or other_res.is_relative_to(resolved_dir):
                        raise HTTPException(400, f"本地元数据目录不能与工作区「{other_acc['name']}」的元数据目录重叠")
                except HTTPException:
                    raise
                except Exception:
                    continue
            pending_meta_dir = resolved_dir
            data["media_local_meta_dir"] = str(resolved_dir)
        else:
            data["media_local_meta_dir"] = ""

    from ...worker.media_worker import strm_audit
    old_settings = media_worker.get_media_settings(account_id=aid)
    strm_warnings = validate_and_normalize_strm_settings(data, account_id=aid) or []
    validate_media_schedule_settings(data, account_id=aid)
    change_info = strm_audit.detect_strm_config_change(old_settings, data)
    if pending_meta_dir is not None:
        pending_meta_dir.mkdir(parents=True, exist_ok=True)
    with db.transaction() as conn:
        default_aid = db.get_default_account_id()
        for k, v in data.items():
            raw_v = json.dumps(v, ensure_ascii=False)
            if k in ACCOUNT_SETTING_KEYS:
                conn.execute(
                    "INSERT INTO account_settings(account_id, key, value) VALUES(?,?,?) "
                    "ON CONFLICT(account_id, key) DO UPDATE SET value=excluded.value",
                    (aid, k, raw_v),
                )
            if k not in ACCOUNT_SETTING_KEYS or aid == default_aid:
                conn.execute(
                    "INSERT INTO settings(key, value) VALUES(?,?) "
                    "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                    (k, raw_v),
                )
    rebuild_triggered = False
    if change_info is not None:
        reason, label = change_info
        marked = strm_audit.mark_strm_rebuild_needed(aid, reason, label)
        rebuild_triggered = marked is not None
    normalized = {
        k: data[k]
        for k in (
            "media_strm_gateway_url",
            "media_strm_openlist_url",
            "media_strm_openlist_mount",
            "media_strm_pan_root",
            "media_openlist_fs_mount",
            "media_emby_url",
        )
        if k in data
    }
    resp_out = {
        "ok": True,
        "next_runs": media_worker.compute_media_organize_next_runs(),
        "normalized": normalized,
        "strm_rebuild_needed": strm_audit.get_strm_rebuild_needed(aid),
        "strm_rebuild_triggered": rebuild_triggered,
    }
    if strm_warnings:
        resp_out["warnings"] = strm_warnings
    return resp_out
