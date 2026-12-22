"""定时自动归档分流调度、只读预览、独占串行执行、台账撤销与后台循环。"""
import asyncio
import datetime
import json
import re
import time
import uuid

from ... import database as db
from ...core import logstream, transfer_gate
from ...pan115 import client as pan, manager as pan_mgr
from .. import scan_index
from .auto_move_category import (
    build_transfer_category_context,
    claimed_categories_by_source,
    norm_move_dir,
    rule_category_args,
)
from ..media_worker.reports import clamp_notify_text

def _jobs():
    """延迟获取 jobs 包门面，避免循环导入并保证测试 patch 透明生效。"""
    from .. import jobs
    return jobs


_auto_move_lock: asyncio.Lock | None = None
_auto_move_locks: dict[int, asyncio.Lock] = {}
_last_auto_move_result: dict = {}
_last_auto_move_results: dict[int, dict] = {}


def _get_auto_move_lock(account_id: int | None = None) -> asyncio.Lock:
    aid = pan_mgr.resolve_account_id(account_id)
    lk = _auto_move_locks.get(aid)
    if lk is None:
        lk = asyncio.Lock()
        _auto_move_locks[aid] = lk
    return lk


def _record_auto_move_result(aid: int, res: dict) -> None:
    global _last_auto_move_result
    _last_auto_move_results[int(aid)] = res
    if int(aid) == pan_mgr.default_account_id():
        _last_auto_move_result = res


def get_last_auto_move_result(account_id: int | None = None) -> dict:
    aid = pan_mgr.resolve_account_id(account_id)
    if aid in _last_auto_move_results:
        return _last_auto_move_results[aid]
    if account_id is None and pan_mgr.current_account_id.get() is None:
        return _last_auto_move_result
    return {}


def clear_auto_move_runtime(account_id: int) -> None:
    """删除工作区时清理该账户的自动归档分流锁与最近结果缓存。"""
    global _last_auto_move_result
    aid = int(account_id)
    _auto_move_locks.pop(aid, None)
    _last_auto_move_results.pop(aid, None)
    if _last_auto_move_result and _last_auto_move_result.get("account_id") == aid:
        _last_auto_move_result = {}


def compute_next_runs(account_id: int | None = None) -> list[str]:
    """计算未来 48 小时（2 天）内预计的移动整理触发时间点列表（按账户读取 last_run）。"""
    sched_type = str(db.get_setting("auto_move_schedule_type", "interval") or "interval")
    now = time.time()
    next_times = []

    if sched_type == "fixed_times":
        fixed_times_raw = db.get_setting("auto_move_fixed_times", '["06:00", "12:00", "18:00"]')
        try:
            if isinstance(fixed_times_raw, str):
                fixed_times = json.loads(fixed_times_raw)
            elif isinstance(fixed_times_raw, list):
                fixed_times = fixed_times_raw
            else:
                fixed_times = []
        except Exception:
            fixed_times = []

        valid_times = []
        for item in fixed_times:
            m = re.match(r"^([01]?\d|2[0-3]):([0-5]\d)$", str(item).strip())
            if m:
                valid_times.append(f"{int(m.group(1)):02d}:{int(m.group(2)):02d}")
        valid_times = sorted(set(valid_times))
        if not valid_times:
            return []

        today = datetime.date.today()
        for day_offset in range(4):
            d = today + datetime.timedelta(days=day_offset)
            d_str = d.strftime("%Y-%m-%d")
            for t_str in valid_times:
                dt_str = f"{d_str} {t_str}"
                try:
                    t_struct = time.strptime(dt_str, "%Y-%m-%d %H:%M")
                    ts = time.mktime(t_struct)
                    if now < ts <= now + 48 * 3600:
                        next_times.append(ts)
                except Exception:
                    pass
    else:
        interval_hours = max(float(db.get_setting("auto_move_interval_hours", 6) or 6), 1.0)
        interval_sec = interval_hours * 3600
        if account_id is not None:
            last_run = _get_account_last_run(int(account_id))
        else:
            last_run = float(db.get_setting("auto_move_last_run", 0) or 0)

        if last_run <= 0:
            base_t = now
        else:
            base_t = last_run
            while base_t + interval_sec <= now:
                base_t += interval_sec

        cur_t = base_t + interval_sec if base_t <= now else base_t
        while cur_t <= now + 48 * 3600:
            next_times.append(cur_t)
            cur_t += interval_sec

    next_times.sort()

    results = []
    today_str = time.strftime("%Y-%m-%d")
    tomorrow_str = (datetime.date.today() + datetime.timedelta(days=1)).strftime("%Y-%m-%d")
    day_after_str = (datetime.date.today() + datetime.timedelta(days=2)).strftime("%Y-%m-%d")

    for ts in next_times:
        d_part = time.strftime("%Y-%m-%d", time.localtime(ts))
        hm_part = time.strftime("%H:%M", time.localtime(ts))
        if d_part == today_str:
            prefix = "今天"
        elif d_part == tomorrow_str:
            prefix = "明天"
        elif d_part == day_after_str:
            prefix = "后天"
        else:
            prefix = time.strftime("%m月%d日", time.localtime(ts))
        results.append(f"{prefix} {hm_part}")
    return results


def _enabled_scheduled_accounts() -> list[int]:
    """定时模式仅调度开启了本工作区定时分流开关的账户。"""
    out: list[int] = []
    for a in (db.list_accounts(True) or []):
        aid = int(a["id"])
        if bool(db.get_account_setting(aid, "auto_move_enabled", False)):
            out.append(aid)
    return out


def _any_auto_move_enabled() -> bool:
    return bool(_enabled_scheduled_accounts())


def _parse_fixed_times(raw) -> list[str]:
    try:
        items = json.loads(raw) if isinstance(raw, str) else (list(raw) if isinstance(raw, list) else [])
    except Exception:
        items = []
    out: list[str] = []
    for item in items:
        m = re.match(r"^([01]?\d|2[0-3]):([0-5]\d)$", str(item).strip())
        if m:
            out.append(f"{int(m.group(1)):02d}:{int(m.group(2)):02d}")
    return sorted(set(out))


def _get_account_last_run(aid: int) -> float:
    val = db.get_account_setting(aid, "auto_move_last_run", None)
    if val is None or val == "":
        return float(db.get_setting("auto_move_last_run", 0) or 0)
    try:
        return float(val or 0)
    except (TypeError, ValueError):
        return 0.0


def _set_account_last_run(aid: int, ts: float, update_global: bool = False) -> None:
    db.set_account_setting(aid, "auto_move_last_run", ts)
    if update_global:
        db.set_setting("auto_move_last_run", ts)


def _shorten_sample_name(name: str, max_len: int = 38) -> str:
    """精简通知里的文件名展示：超长时保留开头与扩展名。"""
    s = str(name or "").strip()
    if len(s) <= max_len:
        return s
    dot = s.rfind(".")
    if 0 < len(s) - dot <= 6:
        ext = s[dot:]
        keep = max(8, max_len - len(ext) - 1)
        return s[:keep].rstrip("._ -") + "…" + ext
    return s[: max_len - 1].rstrip("._ -") + "…"


def _format_auto_move_notify(title: str, trig_desc: str, now_str: str,
                             rules_count: int, details: list[dict],
                             total_moved: int, amb_total: int,
                             risk_aborted: bool, has_dir_match: bool) -> str:
    del now_str, has_dir_match  # 保留参数签名兼容调用方；TG 自带发送时间
    exec_part = f"（已执行 {len(details)} 条）" if len(details) < rules_count else ""
    lines = [
        title,
        f"{trig_desc} · {rules_count} 条规则{exec_part} · 移动 {total_moved} 个文件",
    ]
    if amb_total > 0:
        lines.append(f"⚠️ {amb_total} 个文件因两库同名无集数标识已留源目录，请手动处理")
    if risk_aborted:
        lines.append("⚠️ 触发 115 风控，已提前停止后续规则，请检查账号状态")

    # 遵守通知截断规范：优先异常项，其次有移动/歧义的规则；其余无变动规则折叠为一行
    err_details = [d for d in details if d.get("error")]
    active_details = [
        d for d in details
        if not d.get("error") and (d.get("moved", 0) > 0 or int((d.get("skips") or {}).get("ambiguous") or 0) > 0)
    ]
    idle_details = [
        d for d in details
        if not d.get("error") and d.get("moved", 0) <= 0 and int((d.get("skips") or {}).get("ambiguous") or 0) <= 0
    ]
    battle_mode = len(details) > 30
    ordered = err_details[:5] if battle_mode else (err_details + active_details)[:5]

    if ordered:
        lines.append("")
        lines.append("异常摘要：" if battle_mode else "明细：")
        for d in ordered:
            src = str(d.get("source_dir") or "/").strip() or "/"
            dst = str(d.get("target_dir") or "/").strip() or "/"
            route_lbl = f"{src} → {dst}"
            # 总库模式不展示兜底提取的目标文件夹名，避免出现「关键词: 电视剧」等冗余信息
            if d.get("mode") == "exact" and d.get("keyword"):
                route_lbl += f"（关键词: {d['keyword']}）"
            sk = d.get("skips") or {}
            skip_parts = []
            if sk.get("ep"):
                skip_parts.append(f"防重跳过 {sk['ep']}")
            if sk.get("ambiguous"):
                skip_parts.append(f"同名歧义 {sk['ambiguous']}")
            if sk.get("junk"):
                skip_parts.append(f"过滤 {sk['junk']}")
            if sk.get("dedup"):
                skip_parts.append(f"查重跳过 {sk['dedup']}")
            skip_txt = ("；" + "、".join(skip_parts)) if skip_parts else ""

            if d.get("error"):
                lines.append(f"• {route_lbl}：❌ {str(d['error'])[:80]}")
            elif d.get("moved", 0) > 0:
                raw_samples = [str(x) for x in (d.get("sample_names") or [])[:2] if str(x).strip()]
                short_samples = [_shorten_sample_name(x) for x in raw_samples]
                moved_n = int(d.get("moved") or 0)
                if short_samples:
                    more = " 等" if moved_n > len(short_samples) else ""
                    lines.append(f"• {route_lbl}：移动 {moved_n} 个{skip_txt}")
                    lines.append(f"  └ {'、'.join(short_samples)}{more}")
                else:
                    lines.append(f"• {route_lbl}：移动 {moved_n} 个{skip_txt}")
            else:
                lines.append(f"• {route_lbl}：未自动移动（{'、'.join(skip_parts)}）")

        shown_active_err = len(err_details) if battle_mode else len(err_details) + len(active_details)
        rest = shown_active_err - len(ordered)
        if rest > 0:
            lines.append(f"… 其余 {rest} 项请前往网页「记录查询」查看")

    if idle_details:
        idle_ep = sum(int((d.get("skips") or {}).get("ep") or 0) for d in idle_details)
        idle_dedup = sum(int((d.get("skips") or {}).get("dedup") or 0) for d in idle_details)
        note_parts = []
        if idle_ep:
            note_parts.append(f"防重跳过 {idle_ep}")
        if idle_dedup:
            note_parts.append(f"查重跳过 {idle_dedup}")
        note = f"（{'、'.join(note_parts)}）" if note_parts else ""
        if not ordered:
            lines.append("")
        lines.append(f"• 其余 {len(idle_details)} 条规则无新移动{note}")

    lines.append("")
    if str(db.get_setting("running", False)).lower() == "true":
        lines.append("▶️ 转存与云下载已恢复")
    else:
        lines.append("ℹ️ 系统当前处于停止状态")
    return clamp_notify_text("\n".join(lines), max_len=3200)


async def execute_auto_move(
    trigger: str = "scheduled",
    include_ids: list[str] | None = None,
    account_id: int | None = None,
    rule_ids: list[int] | None = None,
) -> dict:
    """按 auto_move_rules 顺序排队执行文件移动整理；定时模式自动跨所有已启用账户独立执行。"""
    if account_id is None and trigger == "scheduled":
        aids = await asyncio.to_thread(_enabled_scheduled_accounts)
        if not aids:
            return {
                "ok": True, "skipped": True, "total_rules": 0, "total_moved": 0,
                "accounts": [], "msg": "所有工作区的定时自动归档分流均未开启",
            }
        if len(aids) > 1:
            results = await asyncio.gather(
                *(_execute_auto_move_for_account(aid, trigger, include_ids, rule_ids) for aid in aids),
                return_exceptions=True,
            )
            clean_results = []
            for aid, r in zip(aids, results):
                if isinstance(r, BaseException):
                    logstream.error("auto_move", f"工作区 #{aid} 自动归档异常: {r}", account_id=aid)
                    clean_results.append({"ok": False, "account_id": aid, "error": str(r)})
                elif isinstance(r, dict):
                    clean_results.append(r)
            return {
                "ok": any(r.get("ok") for r in clean_results),
                "total_rules": sum(int(r.get("total_rules") or 0) for r in clean_results),
                "total_moved": sum(int(r.get("total_moved") or 0) for r in clean_results),
                "accounts": clean_results,
            }
        return await _execute_auto_move_for_account(aids[0], trigger, include_ids, rule_ids)
    return await _execute_auto_move_for_account(pan_mgr.resolve_account_id(account_id), trigger, include_ids, rule_ids)


async def _execute_auto_move_for_account(
    aid: int,
    trigger: str = "scheduled",
    include_ids: list[str] | None = None,
    rule_ids: list[int] | None = None,
) -> dict:
    tok = pan_mgr.current_account_id.set(aid)
    try:
        return await _execute_auto_move_inner(aid, trigger, include_ids, rule_ids)
    finally:
        pan_mgr.current_account_id.reset(tok)


async def _execute_auto_move_inner(
    aid: int,
    trigger: str = "scheduled",
    include_ids: list[str] | None = None,
    rule_ids: list[int] | None = None,
) -> dict:
    _t_start = time.monotonic()

    def _preflight_cfg():
        return (
            str(db.get_setting("running", False)).lower() == "true",
            bool(db.get_account_setting(aid, "auto_move_enabled", False)),
        )

    is_running, am_enabled = await asyncio.to_thread(_preflight_cfg)
    if not is_running:
        msg = "系统处于停止状态，定时自动归档分流取消执行"
        logstream.warn("auto_move", msg)
        return {"ok": False, "msg": msg}
    if not am_enabled:
        msg = "当前工作区的定时自动归档分流功能未开启，请先打开功能总开关后再执行！"
        logstream.warn("auto_move", msg)
        return {"ok": False, "msg": msg}
    if trigger == "scheduled" and not await asyncio.to_thread(transfer_gate.is_in_schedule_window):
        msg = "当前不在允许执行时段（防风控静默时段内），定时自动归档分流暂停执行"
        logstream.warn("auto_move", msg)
        return {"ok": False, "msg": msg}
    cool = pan.risk_cooldown_remaining(aid)
    if cool > 0:
        msg = f"当前处于 115 风控冷却期（剩余约 {int(cool)} 秒），定时自动归档分流暂缓执行"
        logstream.warn("auto_move", msg)
        return {"ok": False, "msg": msg}

    lock = _get_auto_move_lock(aid)
    if lock.locked():
        return {"ok": False, "msg": "整理任务正在执行中，请勿重复发起"}

    async with lock:
        rules = [dict(r) for r in await asyncio.to_thread(
            db.query, "SELECT * FROM auto_move_rules WHERE account_id=? AND enabled=1 ORDER BY id ASC", (aid,))]
        if not rules:
            if trigger == "scheduled":
                await asyncio.to_thread(_set_account_last_run, aid, time.time(), False)
            res = {"ok": True, "account_id": aid, "total_rules": 0, "total_moved": 0, "details": []}
            _record_auto_move_result(aid, res)
            return res

        ok_gate, busy_msg = transfer_gate.try_begin_exclusive("auto_move")
        if not ok_gate:
            return {"ok": False, "msg": busy_msg}
        try:
            drained = await transfer_gate.prepare_and_drain_transfers(mode="auto_move")
            if drained is False or transfer_gate.is_cancel_requested():
                return {"ok": False, "cancelled": True, "msg": "排队等待期间已取消"}
            details = []
            # 整理账本批次号：一次执行 = 一个批次，撤销与追溯都以它为键
            batch_id = uuid.uuid4().hex[:12]

            # 账本保留策略：仅清理当前工作区 90 天前的整理记录（避免跨工作区误删）
            await asyncio.to_thread(
                db.execute,
                "DELETE FROM organized_records WHERE account_id=? AND action='auto_move' AND created_at < ?",
                (aid, time.time() - 90 * 86400))

            def _load_move_opts():
                return (
                    bool(db.get_setting("auto_move_scan_subdirs", True)),
                    db.get_setting("auto_move_mode", "library"),
                    bool(db.get_setting("auto_move_season_folder", True)),
                    bool(db.get_setting("auto_move_fuzzy_t2s", True)),
                    bool(db.get_setting("auto_move_dedup_by_episode", True)),
                    bool(db.get_setting("auto_move_dir_match_root_files", False)),
                )

            (scan_subdirs, global_mode, season_folder, fuzzy_t2s, dedup_by_episode,
             dir_match_root_files) = await asyncio.to_thread(_load_move_opts)
            wanted_ids = {str(x) for x in include_ids} if include_ids is not None else None
            risk_aborted = False
            scan_cache: dict = {}
            # 云下载目录模式运行时兜底：配置漂移（路由里的云下载目录后来改了）则跳过并告警
            cd_dirs = await asyncio.to_thread(cloud_download_dirs)
            # 转存分类联动：限定分类规则按文件所属转存记录分类认领；未限定规则避开已被有效规则认领的分类
            # 跨规则分类认领与同名歧义预检始终基于全部启用规则计算，再按可选 rule_ids 过滤实际执行子集
            all_enabled_rules = list(rules)
            if rule_ids is not None:
                want_rids = {int(x) for x in rule_ids if not isinstance(x, bool) and str(x).isdigit()}
                rules = [r for r in all_enabled_rules if int(r["id"]) in want_rids]
                if not rules:
                    res = {"ok": True, "account_id": aid, "total_rules": 0, "total_moved": 0, "details": []}
                    _record_auto_move_result(aid, res)
                    return res
            claimed_by_source = claimed_categories_by_source(all_enabled_rules, cloud_dirs=cd_dirs, global_mode=global_mode)
            cat_maps: dict[str, tuple[dict[str, str], dict[str, str]]] = {}

            lib_targets = []
            for r in all_enabled_rules:
                rm = r.get("mode") or "default"
                em = rm if rm in ("library", "exact") else global_mode
                if em == "library" and r.get("target_dir", "").strip():
                    lib_targets.append(norm_move_dir(r["target_dir"].strip()))
            lib_targets = list(dict.fromkeys(lib_targets))
            ambiguous_kws: set[str] = set()
            any_allow_en = any(
                bool(r.get("allow_english"))
                for r in all_enabled_rules
                if (r.get("mode") if r.get("mode") in ("library", "exact") else global_mode) == "library"
            )
            if len(lib_targets) >= 2:
                try:
                    ambiguous_kws = await pan.run_pan_thread(
                        pan.collect_library_keyword_conflicts, lib_targets, fuzzy_t2s, scan_cache, False, any_allow_en)
                except Exception as ce:
                    logstream.error("auto_move", f"同名歧义预检失败: {ce}")
                    if pan._hits_risk_keyword(str(ce).lower()):
                        risk_aborted = True
                        res = {
                            "ok": False, "cancelled": False, "risk_aborted": True,
                            "account_id": aid, "total_rules": len(rules), "total_moved": 0,
                            "details": [{"id": 0, "source_dir": "/", "target_dir": "/", "moved": 0, "error": str(ce)}],
                        }
                        _record_auto_move_result(aid, res)
                        if await asyncio.to_thread(db.get_setting, "auto_move_notify", True):
                            await pan.run_pan_thread(
                                _jobs().notify,
                                f"🛑 115 自动归档分流触发风控熔断\n同名歧义预检异常：{str(ce)[:120]}\n已停止执行，请检查账号状态",
                            )
                        return res
                if ambiguous_kws:
                    logstream.info(
                        "auto_move",
                        f"同名歧义预检：{len(lib_targets)} 个总库存在同名剧名 "
                        f"{sorted(ambiguous_kws)[:5]}，无集数标识的裸文件名将留源目录交用户手动处理")

            # 云下载目录模式运行时兜底：配置漂移（路由里的云下载目录后来改了）则跳过并告警
            cancelled_mid = False
            for r in rules:
                if transfer_gate.is_cancel_requested():
                    cancelled_mid = True
                    logstream.warn("auto_move", "收到安全取消信号，已停止执行剩余归档规则")
                    break
                s_dir = r.get("source_dir", "").strip()
                t_dir = r.get("target_dir", "").strip()
                ok_root, root_err = scan_index.validate_scan_root(s_dir)
                if not ok_root:
                    msg = f"规则 #{r['id']} 源目录「{s_dir or '/'}」不安全（{root_err}），跳过执行"
                    logstream.warn("auto_move", msg)
                    details.append({"id": r["id"], "source_dir": s_dir, "target_dir": t_dir,
                                    "keyword": "", "mode": r.get("mode") or global_mode, "moved": 0, "error": root_err})
                    continue
                rule_mode = r.get("mode") or "default"
                effective_mode = rule_mode if rule_mode in ("library", "exact") else global_mode
                kw = (r.get("keyword", "") or pan.extract_target_folder_name(t_dir)).strip()
                rule_cat, exclude_cats = rule_category_args(r, claimed_by_source)
                cat_map: dict[str, str] = {}
                folder_map: dict[str, str] = {}
                if rule_cat or exclude_cats:
                    src_key = norm_move_dir(s_dir)
                    if src_key not in cat_maps:
                        cat_maps[src_key] = await asyncio.to_thread(build_transfer_category_context, aid, s_dir)
                    cat_map, folder_map = cat_maps[src_key]

                if effective_mode == "exact" and not kw:
                    msg = f"规则 #{r['id']} 目标目录「{t_dir}」未能提取有效文件夹名称，跳过"
                    logstream.warn("auto_move", msg)
                    details.append({"id": r["id"], "source_dir": s_dir, "target_dir": t_dir,
                                    "keyword": "", "mode": effective_mode, "moved": 0, "error": "目标文件夹名为空，跳过执行"})
                    continue

                # 按父目录名匹配（云下载模式）的运行时校验：源目录必须仍是配置的云下载目录
                if r.get("dir_match") and norm_move_dir(s_dir) not in cd_dirs:
                    msg = (f"规则 #{r['id']} 源目录 {s_dir} 不是当前配置的云下载目录"
                           f"（{'、'.join(cd_dirs) or '未配置'}），云下载模式未生效，本轮跳过。"
                           "请检查规则配置或更新分类路由的云下载目录")
                    logstream.warn("auto_move", msg)
                    details.append({"id": r["id"], "source_dir": s_dir, "target_dir": t_dir,
                                    "keyword": kw, "mode": effective_mode, "moved": 0,
                                    "error": "源目录不是云下载目录，云下载模式未生效"})
                    continue

                moved_items: list = []
                moved_skip: dict = {}
                moved_count = 0
                sample_names: list[str] = []
                rule_err = ""
                try:
                    moved_count, sample_names = await pan.run_pan_thread(
                        pan.move_matched_files_for_rule,
                        s_dir, t_dir, kw,
                        scan_subdirs=scan_subdirs,
                        mode=effective_mode,
                        season_folder=season_folder,
                        fuzzy_t2s=fuzzy_t2s,
                        dedup_by_episode=dedup_by_episode,
                        max_depth=2,
                        scan_cache=scan_cache,
                        moved_out=moved_items,
                        rule_media_type=str(r.get("media_type") or "auto"),
                        ambiguous_kws=ambiguous_kws,
                        match_by_dir=bool(r.get("dir_match")),
                        allow_english=bool(r.get("allow_english")),
                        rule_category=rule_cat,
                        category_by_top_id=cat_map,
                        category_by_folder=folder_map,
                        exclude_categories=exclude_cats,
                        dir_match_root_files=dir_match_root_files,
                        skip_stats_out=moved_skip,
                        include_ids=wanted_ids,
                    )
                except Exception as e:
                    rule_err = str(e)
                    logstream.warn("auto_move", f"规则 #{r['id']} [{s_dir} ➔ {t_dir}] 执行异常: {rule_err}")
                finally:
                    # 即使后续批次异常中断，前序批次已成功移动的文件也必须落账，确保可追溯/可撤销
                    actual_moved = len(moved_items) if moved_items else moved_count
                    if not rule_err or actual_moved > 0:
                        await asyncio.to_thread(
                            db.execute,
                            "UPDATE auto_move_rules SET last_run_at=?, last_moved_count=? WHERE id=? AND account_id=?",
                            (time.time(), actual_moved, r["id"], aid),
                        )
                    if moved_items:
                        def _write_ledger(items=moved_items, rid=r["id"], bid=batch_id, cat=rule_cat):
                            now = time.time()
                            with db.transaction() as con:
                                for it in items:
                                    con.execute(
                                        "INSERT INTO organized_records(account_id,task_id,file_id,parent_cid,size,"
                                        "orig_path,orig_name,dest_cid,dest_path,dest_name,action,category,"
                                        "batch_id,undone,undo_note,created_at) "
                                        "VALUES(?,?,?,?,?,?,?,?,?,?,'auto_move',?,?,0,'',?)",
                                        (aid, int(rid), str(it["id"]), str(it.get("from_cid") or ""),
                                         int(it.get("size") or 0), str(it.get("from_path") or ""),
                                         str(it["name"]), str(it.get("dest_cid") or ""),
                                         str(it.get("dest_path") or ""), str(it["name"]),
                                         cat, bid, now))
                        try:
                            await asyncio.to_thread(_write_ledger)
                        except Exception as le:
                            logstream.warn("auto_move", f"整理账本写入失败（移动已生效）: {le}")

                if rule_err:
                    details.append({"id": r["id"], "source_dir": s_dir, "target_dir": t_dir,
                                    "keyword": kw, "mode": effective_mode, "category": rule_cat,
                                    "moved": len(moved_items), "sample_names": [x["name"] for x in moved_items[:2]],
                                    "skips": moved_skip, "error": rule_err})
                    if pan._hits_risk_keyword(rule_err.lower()):
                        risk_aborted = True
                        logstream.error("auto_move", f"⚠️ 检测到 115 风控限制信号，自动熔断停止后续移动操作: {rule_err}")
                        break
                else:
                    mode_label = "总库分流" if effective_mode == "library" else f"精确匹配({kw})"
                    details.append({
                        "id": r["id"], "source_dir": s_dir, "target_dir": t_dir,
                        "keyword": kw, "mode": effective_mode, "category": rule_cat,
                        "moved": moved_count, "sample_names": sample_names,
                        "skips": moved_skip,
                    })
                    if moved_count > 0:
                        logstream.info("auto_move",
                                       f"整理完成 [{s_dir} ➔ {t_dir} / {mode_label}]：成功移动 {moved_count} 个文件")
                    else:
                        logstream.info("auto_move",
                                       f"整理扫描 [{s_dir} ➔ {t_dir} / {mode_label}]：无新文件需要移动")

                if transfer_gate.is_cancel_requested():
                    cancelled_mid = True
                    logstream.warn("auto_move", "收到安全取消信号，已停止执行剩余归档规则")
                    break
                # 规则与规则之间的排队间隔，自适应风控防封号
                pace = pan.pace_factor(account_id=aid)
                await asyncio.sleep(1.5 * pace)

            total_moved = sum(d.get("moved", 0) for d in details)
            done_errors = [d for d in details if d.get("error")]
            if trigger == "scheduled" and not risk_aborted and not cancelled_mid and not done_errors:
                await asyncio.to_thread(_set_account_last_run, aid, time.time(), False)

            # 移动完成推送通知：有移动 / 手动执行 / 风控熔断 / 同名歧义 / 取消 / 规则报错均提醒
            amb_total = sum(int((d.get("skips") or {}).get("ambiguous") or 0) for d in details)
            if await asyncio.to_thread(db.get_setting, "auto_move_notify", True) and (
                    total_moved > 0 or trigger == "manual" or risk_aborted or amb_total > 0 or cancelled_mid or bool(done_errors)):
                trig_desc = "手动排队执行" if trigger == "manual" else "定时计划执行"
                now_str = time.strftime("%Y-%m-%d %H:%M:%S")
                elapsed_sec = max(0, int(time.monotonic() - _t_start))
                if risk_aborted:
                    title = f"🛑 115 自动归档分流触发风控熔断（耗时 {elapsed_sec}s）"
                elif cancelled_mid:
                    title = f"⏹️ 115 自动归档分流安全中断（耗时 {elapsed_sec}s）"
                elif done_errors or len(details) < len(rules):
                    title = f"⚠️ 115 自动归档分流部分完成（耗时 {elapsed_sec}s）"
                else:
                    title = f"📁 115 自动归档分流完成（耗时 {elapsed_sec}s）"
                full_msg = _format_auto_move_notify(
                    title, trig_desc, now_str, len(rules), details,
                    total_moved, amb_total, risk_aborted,
                    any(r.get("dir_match") for r in rules),
                )
                await pan.run_pan_thread(_jobs().notify, full_msg)

            res = {
                "ok": not cancelled_mid,
                "cancelled": cancelled_mid,
                "risk_aborted": risk_aborted,
                "account_id": aid,
                "total_rules": len(rules),
                "total_moved": total_moved,
                "details": details,
            }
            _record_auto_move_result(aid, res)
            return res
        finally:
            # 整理完成或异常中止，停止移动任务并恢复新任务接收与转存工作器
            transfer_gate.resume_all()


def cloud_download_dirs(account_id: int | None = None) -> list[str]:
    """当前账户配置的云下载目录集合（归一化为 /开头）。

    权威来源=分类路由：每个分类取 offline_dir，未设置时回落该分类的 target_dir；
    空值与 'skip' 排除。供「按父目录名匹配」规则的保存校验与运行时兜底校验使用。
    """
    aid = pan_mgr.resolve_account_id(account_id)
    dirs = set()
    for r in db.query("SELECT target_dir, offline_dir FROM routes WHERE account_id=?", (aid,)):
        od = str(r["offline_dir"] or "").strip()
        if od.lower() == "skip":
            continue
        if not od:
            od = str(r["target_dir"] or "").strip()
        if not od or od.lower() == "skip":
            continue
        norm = norm_move_dir(od)
        if norm:
            dirs.add(norm)
    return sorted(dirs)


from .auto_move_ops import (  # noqa: E402, F401
    _undo_auto_move_sync,
    preview_auto_move,
    undo_auto_move_records,
)


async def auto_move_loop():
    """定时自动归档分流异步循环：按账户独立管理固定时间点待触发槽位并异步派发，避免单账户忙碌阻塞或重复触发。"""
    last_fixed_trigger_minute = ""
    pending_fixed_slots: dict[int, str] = {}
    running_tasks: dict[int, asyncio.Task] = {}
    window_warned = False
    while True:
        try:
            await asyncio.sleep(30)  # 每 30 秒巡检一次
            for done_aid in [a for a, t in running_tasks.items() if t.done()]:
                t = running_tasks.pop(done_aid)
                exc = t.exception() if not t.cancelled() else None
                if exc is not None:
                    logstream.error("auto_move", f"工作区 #{done_aid} 定时整理异常: {exc}", account_id=done_aid)

            def _poll_auto_move_state():
                enabled_aids = _enabled_scheduled_accounts()
                if not enabled_aids:
                    return None
                if str(db.get_setting("running", False)).lower() != "true":
                    return None
                return (
                    enabled_aids,
                    str(db.get_setting("auto_move_schedule_type", "interval") or "interval"),
                    db.get_setting("auto_move_fixed_times", '["06:00", "12:00", "18:00"]'),
                    max(float(db.get_setting("auto_move_interval_hours", 6) or 6), 1.0),
                    {a: _get_account_last_run(a) for a in enabled_aids},
                    transfer_gate.is_in_schedule_window(),
                )

            cfg = await asyncio.to_thread(_poll_auto_move_state)
            if not cfg:
                pending_fixed_slots.clear()
                window_warned = False
                continue

            enabled_aids, sched_type, fixed_times_raw, interval_hours, last_runs, in_win = cfg
            enabled_set = set(enabled_aids)
            for stale_aid in [a for a in pending_fixed_slots if a not in enabled_set]:
                pending_fixed_slots.pop(stale_aid, None)
            now = time.time()
            due_aids: list[int] = []

            if sched_type == "fixed_times":
                fixed_times = _parse_fixed_times(fixed_times_raw)
                cur_hm = time.strftime("%H:%M")
                cur_min_key = time.strftime("%Y-%m-%d %H:%M")
                if cur_hm in fixed_times and cur_min_key != last_fixed_trigger_minute:
                    last_fixed_trigger_minute = cur_min_key
                    for a in enabled_aids:
                        pending_fixed_slots[a] = cur_min_key
                due_aids = [a for a in enabled_aids if a in pending_fixed_slots]
            else:
                pending_fixed_slots.clear()
                due_aids = [
                    a for a in enabled_aids
                    if last_runs.get(a, 0.0) == 0 or (now - last_runs.get(a, 0.0) >= interval_hours * 3600)
                ]

            if due_aids:
                runnable_aids = [
                    a for a in due_aids
                    if a not in running_tasks
                    and not transfer_gate.is_exclusive_busy(account_id=a)
                    and not _get_auto_move_lock(a).locked()
                    and pan.risk_cooldown_remaining(a) <= 0
                ]
                if not runnable_aids:
                    continue
                if not in_win:
                    if not window_warned:
                        logstream.info("auto_move", "⏰ 当前不在允许执行时段（防风控静默时段内），定时自动归档分流暂停触发，将在进入允许时段后自动执行")
                        window_warned = True
                    continue
                window_warned = False
                for a in runnable_aids:
                    pending_fixed_slots.pop(a, None)
                    running_tasks[a] = asyncio.create_task(
                        _execute_auto_move_for_account(a, trigger="scheduled")
                    )
            else:
                window_warned = False
        except asyncio.CancelledError:
            for t in running_tasks.values():
                t.cancel()
            break
        except Exception as e:
            logstream.warn("auto_move", f"定时整理循环异常: {e}")
