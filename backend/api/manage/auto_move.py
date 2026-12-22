"""定时自动归档分流规则、预览任务与整理账本撤销路由。"""
import asyncio
import json
import re
import time

from fastapi import APIRouter, Depends, HTTPException, Request

from ... import database as db
from ...core import logstream, transfer_gate
from ...pan115 import client as pan, manager as pan_mgr
from ...worker import jobs, scan_index
from ...worker.jobs.auto_move import _enabled_scheduled_accounts, _get_account_last_run
from ...worker.jobs.auto_move_category import norm_move_dir
from ..deps import require_explicit_account_id, require_user
from ._common import _clamp_page, _like_escape, _parse_bool

router = APIRouter()
_bg_run_tasks: set[asyncio.Task] = set()


def _is_ascii_digits(v) -> bool:
    if isinstance(v, bool):
        return False
    s = str(v or "").strip()
    return bool(s) and s.isascii() and s.isdigit()


def _route_dirs(aid: int) -> list[str]:
    """当前工作区所有分类路由的落盘目录（分享转存目录 + 云下载目录，排除 skip）。"""
    dirs: set[str] = set()
    for r in db.query("SELECT target_dir, offline_dir FROM routes WHERE account_id=?", (aid,)):
        for raw in (r["target_dir"], r["offline_dir"]):
            d = str(raw or "").strip()
            if not d or d.lower() == "skip":
                continue
            dirs.add(norm_move_dir(d))
    return sorted(d for d in dirs if d)


def _mixed_category_sources(rules: list[dict]) -> list[str]:
    """同源目录下同时存在「限定分类」与「未限定分类」启用规则的源目录列表。"""
    seen: dict[str, dict[str, bool]] = {}
    for r in rules:
        if not r.get("enabled"):
            continue
        src = norm_move_dir(r.get("source_dir", ""))
        if not src:
            continue
        flag = bool(str(r.get("category") or "").strip())
        rec = seen.setdefault(src, {"cat": False, "plain": False})
        rec["cat" if flag else "plain"] = True
    return sorted(src for src, rec in seen.items() if rec["cat"] and rec["plain"])


def workspace_label(aid: int) -> str:
    return db.account_workspace_label(aid)


def _enabled_rule_count(aid: int) -> int:
    row = db.query(
        "SELECT count(*) c FROM auto_move_rules WHERE account_id=? AND enabled=1",
        (int(aid),), one=True,
    )
    return int(row["c"]) if row else 0


def auto_disable_if_no_rules(aid: int, reason: str) -> bool:
    """当前工作区最后一条启用规则被停用/删除时，仅关闭该工作区的定时分流开关。"""
    if _enabled_rule_count(aid) > 0:
        return False
    if not bool(db.get_account_setting(aid, "auto_move_enabled", False)):
        return False
    db.set_account_setting(aid, "auto_move_enabled", False)
    logstream.warn(
        "auto_move",
        f"{workspace_label(aid)}{reason}，定时自动归档分流总开关已自动关闭",
        account_id=0,
    )
    return True


# ---------- auto_move (定时自动归档分流) ----------
@router.get("/auto-move/rules")
def get_auto_move_rules(request: Request = None, _=Depends(require_user)):
    aid = require_explicit_account_id(request)
    rules = [dict(r) for r in db.query("SELECT * FROM auto_move_rules WHERE account_id=? ORDER BY id ASC", (aid,))]
    raw_ft = db.get_setting("auto_move_fixed_times", '["06:00", "12:00", "18:00"]')
    try:
        fixed_times = json.loads(raw_ft) if isinstance(raw_ft, str) else raw_ft
        if not isinstance(fixed_times, list):
            fixed_times = ["06:00", "12:00", "18:00"]
    except Exception:
        fixed_times = ["06:00", "12:00", "18:00"]

    return {
        "system_running": str(db.get_setting("running", False)).lower() == "true",
        "rules": rules,
        "categories": [str(r["category"]) for r in db.query(
            "SELECT DISTINCT category FROM routes WHERE account_id=? ORDER BY category", (aid,)) if r["category"]],
        "route_dirs": _route_dirs(aid),
        "mixed_sources": _mixed_category_sources(rules),
        "cloud_dirs": jobs.cloud_download_dirs(account_id=aid),
        "settings": {
            "auto_move_enabled": bool(db.get_account_setting(aid, "auto_move_enabled", False)),
            "auto_move_schedule_type": str(db.get_setting("auto_move_schedule_type", "interval") or "interval"),
            "auto_move_interval_hours": int(db.get_setting("auto_move_interval_hours", 6) or 6),
            "auto_move_fixed_times": fixed_times,
            "auto_move_scan_subdirs": bool(db.get_setting("auto_move_scan_subdirs", True)),
            "auto_move_notify": bool(db.get_setting("auto_move_notify", True)),
            "auto_move_last_run": float(_get_account_last_run(aid)),
            "auto_move_mode": str(db.get_setting("auto_move_mode", "library") or "library"),
            "auto_move_season_folder": bool(db.get_setting("auto_move_season_folder", True)),
            "auto_move_fuzzy_t2s": bool(db.get_setting("auto_move_fuzzy_t2s", True)),
            "auto_move_dedup_by_episode": bool(db.get_setting("auto_move_dedup_by_episode", True)),
            "auto_move_dir_match_root_files": bool(db.get_setting("auto_move_dir_match_root_files", False)),
        },
        "is_organizing": transfer_gate.is_auto_move_running(account_id=aid),
        "active_mode": transfer_gate.get_exclusive_status(account_id=aid).get("active_mode", "none"),
        "exclusive_busy": transfer_gate.is_exclusive_busy(account_id=aid),
        "gate_state": transfer_gate.get_gate_state(account_id=aid),
        "drain_status": transfer_gate.get_drain_status(account_id=aid),
        "next_runs": jobs.compute_next_runs(account_id=aid),
        "last_result": jobs.get_last_auto_move_result(account_id=aid),
    }


def _norm_move_dir(raw: str, label: str) -> str:
    s = str(raw or "").strip()
    if (not s or len(s) > 200 or "\x00" in s or "\\" in s or ":" in s
            or any(ord(ch) < 32 or ord(ch) == 127 for ch in s)):
        raise HTTPException(400, f"{label}不能为空、过长（≤200）或包含非法字符")
    if not s.startswith("/"):
        raise HTTPException(400, f"{label}必须以 `/` 开头")
    segs = [seg for seg in s.split("/") if seg]
    if not segs or any(seg in (".", "..") for seg in segs):
        raise HTTPException(400, f"{label}不能为根目录 `/` 或包含 `.` / `..`")
    return "/" + "/".join(segs)


@router.post("/auto-move/rules")
def save_auto_move_rule(body: dict, request: Request = None, _=Depends(require_user)):
    aid = require_explicit_account_id(request)
    source_dir = _norm_move_dir(body.get("source_dir", ""), "源目录")
    target_dir = _norm_move_dir(body.get("target_dir", ""), "目标目录")
    if source_dir == target_dir or target_dir.startswith(source_dir + "/") or source_dir.startswith(target_dir + "/"):
        raise HTTPException(400, "源目录与目标目录不能相同或互为父子目录")

    mode = str(body.get("mode", "default")).strip().lower()
    if mode not in ("default", "library", "exact"):
        raise HTTPException(400, "整理模式只能为 default / library / exact")

    # 媒体类型守卫：movie 规则跳过带集数标识文件（剧集留给剧集规则），auto 为历史行为
    media_type = str(body.get("media_type", "auto")).strip().lower()
    if media_type not in ("auto", "movie", "tv"):
        raise HTTPException(400, "媒体类型只能为 auto / movie / tv")

    # 按父目录名匹配（云下载模式）保存校验：源目录必须是当前配置的云下载目录，
    # 防止把整目录匹配语义误用在普通目录上（结构性保证，不靠用户自觉）
    dir_match = 1 if _parse_bool(body.get("dir_match", False)) else 0
    if dir_match:
        cd_dirs = jobs.cloud_download_dirs(account_id=aid)
        if source_dir not in cd_dirs:
            raise HTTPException(
                400,
                f"源目录 {source_dir} 不是任何分类配置的云下载目录（当前：{'、'.join(cd_dirs) or '未配置'}）。"
                "请先在「转存整理」页把对应分类的云下载目录设为该目录，或修改源目录后再开启此模式。")

    raw_kw = str(body.get("keyword", "")).strip()
    if len(raw_kw) > 120 or any(ord(ch) < 32 or ord(ch) == 127 for ch in raw_kw):
        raise HTTPException(400, "关键词长度不能超过 120 个字符且不能包含控制字符")
    extracted_kw = pan.extract_target_folder_name(target_dir)
    keyword = raw_kw or extracted_kw
    if mode == "exact" and (not keyword or len(pan.normalize_title(keyword)) < 2):
        raise HTTPException(400, "精确模式下关键词归一化后不足 2 个有效字符（禁止纯标点或过短关键词），不予保存")

    allow_english = 1 if _parse_bool(body.get("allow_english", False)) else 0
    enabled = 1 if _parse_bool(body.get("enabled", True)) else 0
    # 限定转存分类（空=不限）：按转存记录的 category 认领文件，解同名剧跨库冲突
    category = str(body.get("category", "") or "").strip()
    if len(category) > 40:
        raise HTTPException(400, "转存分类名称过长（最多 40 个字符）")
    raw_rule_id = body.get("id")
    rule_id: int | None = None
    if raw_rule_id is not None and raw_rule_id != "":
        if isinstance(raw_rule_id, bool):
            raise HTTPException(400, "规则 id 必须是正整数")
        try:
            rule_id = int(raw_rule_id)
        except (TypeError, ValueError) as e:
            raise HTTPException(400, "规则 id 必须是正整数") from e
        if rule_id <= 0:
            raise HTTPException(400, "规则 id 必须是正整数")
    old_category = ""
    if rule_id is not None:
        old_row = db.query(
            "SELECT category FROM auto_move_rules WHERE id=? AND account_id=?", (rule_id, aid), one=True)
        if not old_row:
            raise HTTPException(404, "整理规则不存在或不属于当前工作区")
        old_category = str(old_row["category"] or "").strip()
    # 仅校验「新填/改动的分类」是否存在；已有规则保留原分类（即使该分类后来被改名/删除）
    # 时仍允许保存其它字段（如启停开关），避免陈旧分类把整条规则锁死无法编辑
    if category and category != old_category:
        known = {str(r["category"]) for r in db.query(
            "SELECT DISTINCT category FROM routes WHERE account_id=?", (aid,))}
        if category not in known:
            raise HTTPException(400, f"转存分类「{category}」不存在，请先在分类路由中添加该分类")
    if rule_id:
        n_upd = db.execute(
            "UPDATE auto_move_rules SET source_dir=?, target_dir=?, keyword=?, mode=?, media_type=?, category=?, dir_match=?, allow_english=?, enabled=? WHERE id=? AND account_id=?",
            (source_dir, target_dir, keyword, mode, media_type, category, dir_match, allow_english, enabled, rule_id, aid)
        )
        if not n_upd:
            raise HTTPException(404, "整理规则不存在或不属于当前工作区")
    else:
        db.execute(
            "INSERT INTO auto_move_rules(account_id, source_dir, target_dir, keyword, mode, media_type, category, dir_match, allow_english, enabled, created_at, last_run_at, last_moved_count) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,NULL,0)",
            (aid, source_dir, target_dir, keyword, mode, media_type, category, dir_match, allow_english, enabled, time.time())
        )
    mode_desc = "总库分流" if mode == "library" else ("精确匹配" if mode == "exact" else "跟随全局")
    type_desc = {"movie": "，电影库", "tv": "，剧集库"}.get(media_type, "")
    cat_desc = f"，仅分类「{category}」" if category else ""
    logstream.info("auto_move", f"已保存整理规则 [{source_dir} ➔ {target_dir} / {mode_desc}{type_desc}{cat_desc}] (关键词: {keyword or '自动'})")
    if not enabled:
        auto_disable_if_no_rules(aid, "已无启用的整理规则")
    # 非阻断提示：源目录不是任何分类的转存/云下载目录时，分类联动可能匹配不到转存记录
    warnings: list[str] = []
    route_dirs = _route_dirs(aid)
    if source_dir not in route_dirs:
        warnings.append(
            f"源目录 {source_dir} 不是任何分类的转存/云下载目录（当前：{'、'.join(route_dirs) or '未配置'}），"
            "转存/云下载记录不会落到该目录，按分类限定的规则可能匹配不到文件；请确认源目录与分类路由一致")
    if category and category not in {str(r["category"]) for r in db.query(
            "SELECT DISTINCT category FROM routes WHERE account_id=?", (aid,))}:
        warnings.append(f"转存分类「{category}」已不在分类路由中，本规则将不会认领任何文件，请重新选择分类或清空")
    warning = "；".join(warnings)
    if warning:
        logstream.warn("auto_move", f"整理规则 #{rule_id or '新'} 提示：{warning}")
    return {"ok": True, "warning": warning}


@router.post("/auto-move/rules/batch-category")
def batch_set_auto_move_category(body: dict, request: Request = None, _=Depends(require_user)):
    """批量给某源目录下所有「未限定分类」的规则补全分类（混合规则一键对齐）。"""
    aid = require_explicit_account_id(request)
    source_dir = _norm_move_dir(body.get("source_dir", ""), "源目录")
    category = str(body.get("category") or "").strip()
    if len(category) > 40:
        raise HTTPException(400, "转存分类名称过长（最多 40 个字符）")
    if category:
        known = {str(r["category"]) for r in db.query(
            "SELECT DISTINCT category FROM routes WHERE account_id=?", (aid,))}
        if category not in known:
            raise HTTPException(400, f"转存分类「{category}」不存在，请先在分类路由中添加该分类")
    rows = db.query("SELECT id, source_dir FROM auto_move_rules WHERE account_id=? AND COALESCE(category,'')=''", (aid,))
    ids = [int(r["id"]) for r in rows if norm_move_dir(r["source_dir"]) == source_dir]
    n = 0
    if ids:
        with db.transaction() as con:
            cur = con.execute(
                f"UPDATE auto_move_rules SET category=? WHERE account_id=? AND COALESCE(category,'')=''"
                f" AND id IN ({','.join('?' for _ in ids)})", (category, aid, *ids))
            n = cur.rowcount if cur.rowcount and cur.rowcount > 0 else 0
    logstream.info(
        "auto_move",
        f"批量补全整理规则分类：源目录 {source_dir} 的 {n} 条未限定规则 → {'仅分类「' + category + '」' if category else '清空分类'}")
    return {"ok": True, "updated": n, "source_dir": source_dir, "category": category}


@router.delete("/auto-move/rules/{rule_id}")
def delete_auto_move_rule(rule_id: int, request: Request = None, _=Depends(require_user)):
    aid = require_explicit_account_id(request)
    n_del = db.execute("DELETE FROM auto_move_rules WHERE id=? AND account_id=?", (rule_id, aid))
    if not n_del:
        raise HTTPException(404, "整理规则不存在或不属于当前工作区")
    logstream.info("auto_move", f"已删除整理规则 #{rule_id}")
    auto_disable_if_no_rules(aid, "已无启用的整理规则")
    return {"ok": True}


@router.put("/auto-move/settings")
def update_auto_move_settings(body: dict, request: Request = None, _=Depends(require_user)):
    aid = require_explicit_account_id(request)
    # 全部参数先校验完再统一落库，避免返回 400 时部分字段已被写入
    pending_global: dict = {}
    new_enabled: bool | None = None

    if "auto_move_schedule_type" in body:
        st = str(body["auto_move_schedule_type"] or "").strip()
        if st not in ("interval", "fixed_times"):
            raise HTTPException(400, "调度模式只能为 interval 或 fixed_times")
        pending_global["auto_move_schedule_type"] = st
        target_sched_type = st
    else:
        target_sched_type = str(db.get_setting("auto_move_schedule_type", "interval") or "interval").strip()

    if "auto_move_interval_hours" in body:
        raw_h = body["auto_move_interval_hours"]
        if isinstance(raw_h, bool):
            raise HTTPException(400, "auto_move_interval_hours 必须是整数")
        try:
            hours = 6 if (raw_h is None or raw_h == "") else int(raw_h)
        except (ValueError, TypeError) as e:
            raise HTTPException(400, "auto_move_interval_hours 必须是整数") from e
        if not (1 <= hours <= 168):
            raise HTTPException(400, "整理间隔必须在 1 ~ 168 小时之间")
        pending_global["auto_move_interval_hours"] = hours

    parsed_fixed_times: list[str]
    if "auto_move_fixed_times" in body:
        ft = body["auto_move_fixed_times"]
        if isinstance(ft, str):
            try:
                ft = json.loads(ft)
            except Exception as e:
                raise HTTPException(400, "固定时间点格式不正确") from e
        if not isinstance(ft, list):
            raise HTTPException(400, "固定时间点必须是列表")
        clean_ft = []
        for item in ft:
            m = re.match(r"^([01]?\d|2[0-3]):([0-5]\d)$", str(item).strip())
            if not m:
                raise HTTPException(400, f"固定时间点格式无效: {item}")
            clean_ft.append(f"{int(m.group(1)):02d}:{int(m.group(2)):02d}")
        parsed_fixed_times = sorted(set(clean_ft))
        pending_global["auto_move_fixed_times"] = json.dumps(parsed_fixed_times)
    else:
        ft_raw = db.get_setting("auto_move_fixed_times", '["06:00", "12:00", "18:00"]')
        try:
            raw_list = json.loads(ft_raw) if isinstance(ft_raw, str) else list(ft_raw)
        except Exception:
            raw_list = []
        parsed_fixed_times = [
            f"{int(m.group(1)):02d}:{int(m.group(2)):02d}"
            for item in raw_list
            if (m := re.match(r"^([01]?\d|2[0-3]):([0-5]\d)$", str(item).strip()))
        ]

    if "auto_move_mode" in body:
        mm = str(body["auto_move_mode"] or "").strip()
        if mm not in ("library", "exact"):
            raise HTTPException(400, "整理模式只能为 library 或 exact")
        pending_global["auto_move_mode"] = mm

    for bool_key in (
        "auto_move_scan_subdirs",
        "auto_move_notify",
        "auto_move_season_folder",
        "auto_move_fuzzy_t2s",
        "auto_move_dedup_by_episode",
        "auto_move_dir_match_root_files",
    ):
        if bool_key in body:
            pending_global[bool_key] = _parse_bool(body[bool_key])

    if "auto_move_enabled" in body:
        new_enabled = _parse_bool(body["auto_move_enabled"])
        target_enabled = new_enabled
    else:
        target_enabled = bool(db.get_account_setting(aid, "auto_move_enabled", False))

    other_enabled = any(a != aid for a in _enabled_scheduled_accounts())
    if target_enabled or other_enabled:
        if target_sched_type == "fixed_times" and not parsed_fixed_times:
            raise HTTPException(400, "每天固定时间点列表为空，请至少添加一个执行时段！")
    if target_enabled and _enabled_rule_count(aid) == 0:
        raise HTTPException(400, "当前工作区没有启用的整理规则，请至少添加并启用一条整理规则后再开启总开关！")

    if new_enabled is not None:
        old_enabled = bool(db.get_account_setting(aid, "auto_move_enabled", False))
        db.set_account_setting(aid, "auto_move_enabled", new_enabled)
        if new_enabled != old_enabled:
            verb = "开启" if new_enabled else "关闭"
            logstream.log(
                "info" if new_enabled else "warn", "auto_move",
                f"{workspace_label(aid)}定时自动归档分流总开关已{verb}",
            )
    for k, v in pending_global.items():
        db.set_setting(k, v)
    return {"ok": True, "next_runs": jobs.compute_next_runs(account_id=aid)}


@router.post("/auto-move/run")
async def run_auto_move_now(body: dict | None = None, request: Request = None, _=Depends(require_user)):
    include_ids: list[str] | None = None
    raw_ids = (body or {}).get("include_ids")
    if raw_ids is not None:
        if not isinstance(raw_ids, list) or len(raw_ids) > 5000:
            raise HTTPException(400, "include_ids 必须为文件 ID 数组（上限 5000 项）")
        include_ids = [
            str(x).strip() for x in raw_ids
            if not isinstance(x, bool) and isinstance(x, (str, int)) and str(x).strip()
        ]
        if not include_ids:
            raise HTTPException(400, "请至少选择一个需要执行分流整理的文件")
    rule_ids: list[int] | None = None
    raw_rids = (body or {}).get("rule_ids")
    if raw_rids is not None:
        if not isinstance(raw_rids, list):
            raise HTTPException(400, "rule_ids 必须是整数数组")
        rule_ids = []
        for x in raw_rids:
            if isinstance(x, bool):
                raise HTTPException(400, "rule_ids 必须只包含正整数")
            try:
                rv = int(x)
            except (TypeError, ValueError) as e:
                raise HTTPException(400, "rule_ids 必须只包含正整数") from e
            if rv <= 0:
                raise HTTPException(400, "rule_ids 必须只包含正整数")
            rule_ids.append(rv)
    if not (str(await asyncio.to_thread(db.get_setting, "running", False)).lower() == "true"):
        raise HTTPException(400, "系统处于停止状态，请先在顶栏点击「开始运行」启动系统后再执行！")

    aid = require_explicit_account_id(request)
    if not bool(await asyncio.to_thread(db.get_account_setting, aid, "auto_move_enabled", False)):
        raise HTTPException(400, "当前工作区的定时自动归档分流功能未开启，请先打开功能总开关后再执行！")
    cool = pan.risk_cooldown_remaining(aid)
    if cool > 0:
        raise HTTPException(429, f"当前处于 115 风控冷却期（剩余约 {int(cool)} 秒），请稍后再执行")

    excl = transfer_gate.get_exclusive_status(account_id=aid)
    active_mode = excl.get("active_mode", "none")
    if excl.get("exclusive_busy") and active_mode in ("organize", "scrape", "strm", "dedupe"):
        mode_cn = {"organize": "目录整理", "scrape": "媒体刮削", "strm": "STRM 生成", "dedupe": "重复清理"}.get(active_mode, "独占任务")
        raise HTTPException(
            409,
            f"当前正在执行「{mode_cn}」，同一时刻仅允许运行一个互斥任务，请等待其完成或安全中断后再执行定时自动归档分流！",
        )

    lock = jobs._get_auto_move_lock(aid)
    if lock.locked() or excl.get("exclusive_busy") or transfer_gate.get_gate_state(account_id=aid) != "idle":
        return {
            "ok": True,
            "already_running": True,
            "gate_state": transfer_gate.get_gate_state(account_id=aid),
            "drain_status": transfer_gate.get_drain_status(account_id=aid),
            "msg": "整理任务已在排队执行中，正在等待队列终点并执行移动..."
        }

    # 持有任务强引用并记录未捕获异常，防止任务被 GC 或静默失败
    async def _run_bg():
        try:
            r = await jobs.execute_auto_move(
                trigger="manual", include_ids=include_ids, account_id=aid, rule_ids=rule_ids)
            if isinstance(r, dict) and not r.get("ok") and r.get("msg"):
                logstream.warn("auto_move", f"手动触发整理未完成：{r['msg']}", account_id=aid)
        except Exception as exc:
            logstream.error("auto_move", f"手动触发整理异常：{exc}", account_id=aid)

    task = asyncio.create_task(_run_bg())
    _bg_run_tasks.add(task)
    task.add_done_callback(_bg_run_tasks.discard)
    return {
        "ok": True,
        "started": True,
        "gate_state": transfer_gate.get_gate_state(account_id=aid),
        "drain_status": transfer_gate.get_drain_status(account_id=aid),
        "msg": "已触发排队整理：系统正在等待现有转存/云下载及重试全部完成，完成后将自动开启移动归档。"
    }


@router.post("/auto-move/preview")
async def preview_auto_move_now(body: dict | None = None, request: Request = None, _=Depends(require_user)):
    """整理前预览（dry_run）：返回各启用规则「将会移动哪些文件」的计划，不做任何移动。"""
    raw_rule_ids = (body or {}).get("rule_ids")
    rule_ids: list[int] | None = None
    if raw_rule_ids is not None:
        if not isinstance(raw_rule_ids, list):
            raise HTTPException(400, "rule_ids 必须是数组")
        rule_ids = []
        for x in raw_rule_ids:
            if isinstance(x, bool):
                raise HTTPException(400, "rule_ids 必须只包含整数")
            try:
                rule_ids.append(int(x))
            except (TypeError, ValueError) as e:
                raise HTTPException(400, "rule_ids 必须只包含整数") from e
    aid = require_explicit_account_id(request)
    res = await jobs.preview_auto_move(rule_ids, account_id=aid)
    if not res.get("ok"):
        msg = res.get("msg", "预览失败")
        code = 409 if any(k in msg for k in ("互斥", "正在执行", "冷却")) else 400
        raise HTTPException(code, msg)
    return res


@router.post("/auto-move/preview/start")
async def preview_auto_move_start(body: dict | None = None, request: Request = None, _=Depends(require_user)):
    """异步预览：立即返回 job_id，前端轮询 /auto-move/preview/status 显示进度。"""
    raw_rule_ids = (body or {}).get("rule_ids")
    rule_ids: list[int] | None = None
    if raw_rule_ids is not None:
        if not isinstance(raw_rule_ids, list):
            raise HTTPException(400, "rule_ids 必须是数组")
        rule_ids = []
        for x in raw_rule_ids:
            if isinstance(x, bool):
                raise HTTPException(400, "rule_ids 必须只包含整数")
            try:
                rule_ids.append(int(x))
            except (TypeError, ValueError) as e:
                raise HTTPException(400, "rule_ids 必须只包含整数") from e
    if str(await asyncio.to_thread(db.get_setting, "running", False)).lower() != "true":
        raise HTTPException(400, "系统处于停止状态，请先在顶栏点击「开始运行」后再预览")
    aid = require_explicit_account_id(request)
    if not bool(await asyncio.to_thread(db.get_account_setting, aid, "auto_move_enabled", False)):
        raise HTTPException(400, "当前工作区的定时自动归档分流功能未开启，请先打开功能总开关")
    sql = "SELECT source_dir FROM auto_move_rules WHERE account_id=? AND enabled=1"
    params: list = [aid]
    want_ids = [int(x) for x in rule_ids if _is_ascii_digits(x)] if rule_ids else []
    if rule_ids and not want_ids:
        raise HTTPException(400, "rule_ids 中不包含有效的规则 ID")
    if want_ids:
        sql += " AND id IN (" + ",".join("?" for _ in want_ids) + ")"
        params.extend(want_ids)
    paths = [r["source_dir"] for r in await asyncio.to_thread(db.query, sql, tuple(params))]
    guard = await asyncio.to_thread(scan_index.scope_guard, paths, bool((body or {}).get("confirm_large")))
    if guard:
        return guard
    res = scan_index.start_job(
        "auto_move_preview", lambda ctx: jobs.preview_auto_move(want_ids or None, ctx, account_id=aid),
        account_id=aid)
    if not res.get("ok"):
        raise HTTPException(409, res.get("msg") or "扫描任务发起失败")
    return res


@router.get("/auto-move/preview/status")
async def preview_auto_move_status(job_id: str, request: Request = None, _=Depends(require_user)):
    aid = require_explicit_account_id(request)
    return scan_index.job_status(job_id, account_id=aid)


@router.post("/auto-move/preview/cancel")
async def preview_auto_move_cancel(body: dict | None = None, request: Request = None, _=Depends(require_user)):
    aid = require_explicit_account_id(request)
    return scan_index.cancel_job(str((body or {}).get("job_id") or ""), account_id=aid)


@router.get("/auto-move/records")
def list_auto_move_records(rule_id: int = 0, undone: str = "all", batch_id: str = "",
                           keyword: str = "", category: str = "", page: int = 1, size: int = 50,
                           request: Request = None, _=Depends(require_user)):
    """整理账本（定时自动归档分流的移动记录）：平铺分页 + 批次列表。"""
    aid = require_explicit_account_id(request)
    where, params = ["account_id=? AND action='auto_move'"], [aid]
    if rule_id > 0:
        where.append("task_id=?")
        params.append(int(rule_id))
    if undone in ("0", "1"):
        where.append("undone=?")
        params.append(int(undone))
    elif undone == "note":
        where.append("undone=0 AND COALESCE(undo_note,'')<>''")
    if batch_id:
        where.append("batch_id=?")
        params.append(batch_id.strip()[:64])
    if category.strip():
        where.append("category=?")
        params.append(category.strip()[:40])
    if keyword.strip():
        esc = _like_escape(keyword.strip()[:100])
        where.append("(orig_name LIKE ? ESCAPE '\\' OR dest_path LIKE ? ESCAPE '\\')")
        params += [f"%{esc}%", f"%{esc}%"]
    page_n, size_n = _clamp_page(page, size, 200)
    w = " AND ".join(where)
    total = db.query(f"SELECT count(*) c FROM organized_records WHERE {w}", tuple(params), one=True)["c"]
    rows = db.query(
        f"SELECT * FROM organized_records WHERE {w} ORDER BY id DESC LIMIT ? OFFSET ?",
        tuple(params + [size_n, (page_n - 1) * size_n]))
    rule_rows = db.query("SELECT id, source_dir, target_dir, keyword, mode, category FROM auto_move_rules WHERE account_id=?", (aid,))
    rule_map = {r["id"]: r for r in (dict(x) for x in rule_rows)}
    items = []
    for r in rows:
        d = dict(r)
        rr = rule_map.get(int(d["task_id"] or 0))
        d["rule_label"] = (f"{rr['source_dir']} ➔ {rr['target_dir']}" if rr else "规则已删除")
        if not d.get("category") and rr:
            d["category"] = str(rr.get("category") or "")
        items.append(d)
    cats = [str(r["category"]) for r in db.query(
        "SELECT DISTINCT category FROM organized_records WHERE account_id=? AND action='auto_move'"
        " AND COALESCE(category,'')<>'' ORDER BY category", (aid,)) if r["category"]]
    batches = [dict(b) for b in db.query(
        "SELECT batch_id, count(*) c, min(created_at) t0, max(created_at) t1,"
        " sum(CASE WHEN undone=0 THEN 1 ELSE 0 END) alive,"
        " GROUP_CONCAT(DISTINCT task_id) rule_ids"
        " FROM organized_records WHERE account_id=? AND action='auto_move' AND COALESCE(batch_id,'') != ''"
        " GROUP BY batch_id ORDER BY t0 DESC LIMIT 60",
        (aid,))]
    return {"total": total, "items": items, "page": page_n, "size": size_n,
            "batches": batches, "categories": cats}


@router.post("/auto-move/records/undo")
async def undo_auto_move_records(body: dict, request: Request = None, _=Depends(require_user)):
    """撤销整理记录（单条 record_id 或整批 batch_id），可选 stop_rule_ids 同时停用涉及规则。

    撤销会把文件移回源目录；若不停用规则，下一轮定时整理命中后会再次移走——
    前端在确认弹窗中向用户说明该后果并由用户勾选是否停用。
    """
    aid = require_explicit_account_id(request)
    raw_rec = body.get("record_id")
    record_id = 0
    if raw_rec is not None and raw_rec != "":
        if isinstance(raw_rec, bool):
            raise HTTPException(400, "record_id 必须是非负整数")
        try:
            record_id = int(raw_rec)
        except (ValueError, TypeError) as e:
            raise HTTPException(400, "record_id 必须是整数") from e
        if record_id < 0:
            raise HTTPException(400, "record_id 必须是非负整数")
    batch_id = str(body.get("batch_id") or "").strip()
    stop_rule_ids = body.get("stop_rule_ids")
    if stop_rule_ids is not None and not isinstance(stop_rule_ids, list):
        raise HTTPException(400, "stop_rule_ids 必须是数组")
    with pan_mgr.account_scope(aid):
        res = await jobs.undo_auto_move_records(record_id, batch_id, stop_rule_ids)
    if not res.get("ok") and res.get("msg"):
        msg = res["msg"]
        code = 409 if any(k in msg for k in ("互斥", "正在执行", "冷却")) else 400
        raise HTTPException(code, msg)
    return res
