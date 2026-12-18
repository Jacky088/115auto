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

def _jobs():
    """延迟获取 jobs 包门面，避免循环导入并保证测试 patch 透明生效。"""
    from .. import jobs
    return jobs


_auto_move_lock: asyncio.Lock | None = None
_auto_move_locks: dict[int, asyncio.Lock] = {}
_last_auto_move_result: dict = {}


def _get_auto_move_lock(account_id: int | None = None) -> asyncio.Lock:
    aid = pan_mgr.resolve_account_id(account_id)
    lk = _auto_move_locks.get(aid)
    if lk is None:
        lk = asyncio.Lock()
        _auto_move_locks[aid] = lk
    return lk


def get_last_auto_move_result() -> dict:
    return _last_auto_move_result


def compute_next_runs() -> list[str]:
    """计算未来 48 小时（2 天）内预计的移动整理触发时间点列表。"""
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

        # 遍历今天、明天、后天、大后天（覆盖未来 48 小时）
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


async def execute_auto_move(
    trigger: str = "scheduled",
    include_ids: list[str] | None = None,
    account_id: int | None = None,
) -> dict:
    """按 auto_move_rules 顺序排队执行文件移动整理；定时模式自动跨所有已启用账户并线独立执行。"""
    if account_id is None and trigger == "scheduled":
        aids = await asyncio.to_thread(_enabled_scheduled_accounts)
        if not aids:
            return {
                "ok": True, "skipped": True, "total_rules": 0, "total_moved": 0,
                "accounts": [], "msg": "所有工作区的定时自动归档分流均未开启",
            }
        if len(aids) > 1:
            results = await asyncio.gather(
                *(_execute_auto_move_for_account(aid, trigger, include_ids) for aid in aids),
                return_exceptions=True,
            )
            ok_results = [r for r in results if isinstance(r, dict)]
            return {
                "ok": any(r.get("ok") for r in ok_results),
                "total_rules": sum(int(r.get("total_rules") or 0) for r in ok_results),
                "total_moved": sum(int(r.get("total_moved") or 0) for r in ok_results),
                "accounts": results,
            }
        return await _execute_auto_move_for_account(aids[0], trigger, include_ids)
    return await _execute_auto_move_for_account(pan_mgr.resolve_account_id(account_id), trigger, include_ids)


async def _execute_auto_move_for_account(
    aid: int,
    trigger: str = "scheduled",
    include_ids: list[str] | None = None,
) -> dict:
    global _last_auto_move_result
    tok = pan_mgr.current_account_id.set(aid)
    try:
        return await _execute_auto_move_inner(aid, trigger, include_ids)
    finally:
        pan_mgr.current_account_id.reset(tok)


async def _execute_auto_move_inner(
    aid: int,
    trigger: str = "scheduled",
    include_ids: list[str] | None = None,
) -> dict:
    global _last_auto_move_result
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

    lock = _get_auto_move_lock(aid)
    if lock.locked():
        return {"ok": False, "msg": "整理任务正在执行中，请勿重复发起"}

    async with lock:
        rules = [dict(r) for r in await asyncio.to_thread(
            db.query, "SELECT * FROM auto_move_rules WHERE account_id=? AND enabled=1 ORDER BY id ASC", (aid,))]
        if not rules:
            res = {"ok": True, "account_id": aid, "total_rules": 0, "total_moved": 0, "details": []}
            _last_auto_move_result = res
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

            # 账本保留策略：90 天前的整理记录自动清理（低频数据，随执行顺手清理）
            await asyncio.to_thread(
                db.execute,
                "DELETE FROM organized_records WHERE action='auto_move' AND created_at < ?",
                (time.time() - 90 * 86400,))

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
            claimed_by_source = claimed_categories_by_source(rules, cloud_dirs=cd_dirs, global_mode=global_mode)
            cat_maps: dict[str, tuple[dict[str, str], dict[str, str]]] = {}

            # 跨规则同名歧义预检：≥2 个总库规则时，收集被多库共有的剧名关键词。
            # 复用 scan_cache——预检列过的库根目录，移动阶段零重复请求
            lib_targets = []
            for r in rules:
                rm = r.get("mode") or "default"
                em = rm if rm in ("library", "exact") else global_mode
                if em == "library" and r.get("target_dir", "").strip():
                    lib_targets.append(r["target_dir"].strip())
            lib_targets = list(dict.fromkeys(lib_targets))  # 同一总库被多条规则指向只算一个
            ambiguous_kws: set[str] = set()
            if len(lib_targets) >= 2:
                ambiguous_kws = await pan.run_pan_thread(
                    pan.collect_library_keyword_conflicts, lib_targets, fuzzy_t2s, scan_cache)
                if ambiguous_kws:
                    logstream.info(
                        "auto_move",
                        f"同名歧义预检：{len(lib_targets)} 个总库存在同名剧名 "
                        f"{sorted(ambiguous_kws)[:5]}，无集数标识的裸文件名将留源目录交用户手动处理")

            # 云下载目录模式运行时兜底：配置漂移（路由里的云下载目录后来改了）则跳过并告警
            for r in rules:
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
                        cat_maps[src_key] = build_transfer_category_context(aid, s_dir)
                    cat_map, folder_map = cat_maps[src_key]

                if effective_mode == "exact" and not kw:
                    msg = f"规则 #{r['id']} 目标目录「{t_dir}」未能提取有效文件夹名称，跳过"
                    logstream.warn("auto_move", msg)
                    details.append({"id": r["id"], "source_dir": s_dir, "target_dir": t_dir,
                                    "keyword": "", "mode": effective_mode, "moved": 0, "error": "目标文件夹名为空，跳过执行"})
                    continue

                # 按父目录名匹配（云下载模式）的运行时校验：源目录必须仍是配置的云下载目录
                if r.get("dir_match") and s_dir not in cd_dirs:
                    msg = (f"规则 #{r['id']} 源目录 {s_dir} 不是当前配置的云下载目录"
                           f"（{'、'.join(cd_dirs) or '未配置'}），云下载模式未生效，本轮跳过。"
                           "请检查规则配置或更新分类路由的云下载目录")
                    logstream.warn("auto_move", msg)
                    details.append({"id": r["id"], "source_dir": s_dir, "target_dir": t_dir,
                                    "keyword": kw, "mode": effective_mode, "moved": 0,
                                    "error": "源目录不是云下载目录，云下载模式未生效"})
                    continue

                try:
                    moved_items: list = []
                    moved_skip: dict = {}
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
                    await asyncio.to_thread(
                        db.execute,
                        "UPDATE auto_move_rules SET last_run_at=?, last_moved_count=? WHERE id=?",
                        (time.time(), moved_count, r["id"]),
                    )
                    # 整理账本：成功移动的文件逐条落记录（撤销与「整理记录」页的数据源）。
                    # 只在移动成功后落账；账本写入失败不回滚移动，只记警告（移动已实际发生）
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
                except Exception as e:
                    err_str = str(e)
                    logstream.warn("auto_move", f"规则 #{r['id']} [{s_dir} ➔ {t_dir}] 执行异常: {err_str}")
                    details.append({"id": r["id"], "source_dir": s_dir, "target_dir": t_dir,
                                    "keyword": kw, "moved": 0, "error": err_str})
                    if pan._hits_risk_keyword(err_str.lower()):
                        risk_aborted = True
                        logstream.error("auto_move", f"⚠️ 检测到 115 风控限制信号，自动熔断停止后续移动操作: {err_str}")
                        await pan.run_pan_thread(
                            _jobs().notify,
                            f"⚠️ 【115 风控拦截】定时自动归档分流时检测到 115 限制信号（{err_str[:100]}），已紧急熔断停止后续移动操作，请检查账号状态！"
                        )
                        break

                # 规则与规则之间的排队间隔，自适应风控防封号
                pace = pan.pace_factor(account_id=aid)
                await asyncio.sleep(1.5 * pace)

            total_moved = sum(d.get("moved", 0) for d in details)
            await asyncio.to_thread(db.set_setting, "auto_move_last_run", time.time())

            # 移动完成推送通知。触发门槛：有移动/手动执行/风控熔断，或出现同名歧义——
            # 歧义=需要用户手动判断的信号（两库同名且无集数标识），必须提醒
            amb_total = sum(int((d.get("skips") or {}).get("ambiguous") or 0) for d in details)
            if await asyncio.to_thread(db.get_setting, "auto_move_notify", True) and (
                    total_moved > 0 or trigger == "manual" or risk_aborted or amb_total > 0):
                trig_desc = "手动排队执行" if trigger == "manual" else "定时计划执行"
                now_str = time.strftime("%Y-%m-%d %H:%M:%S")
                elapsed_sec = max(0, int(time.monotonic() - _t_start))
                done_errors = [d for d in details if d.get("error")]
                if risk_aborted:
                    title = f"🛑 115 自动归档分流触发风控熔断（耗时 {elapsed_sec}s）"
                elif done_errors or len(details) < len(rules):
                    title = f"⚠️ 115 自动归档分流部分完成（耗时 {elapsed_sec}s）"
                else:
                    title = f"📁 115 自动归档分流完成（耗时 {elapsed_sec}s）"
                lines = [
                    title,
                    f"• 触发方式：{trig_desc}",
                    f"• 完成时间：{now_str}",
                    f"• 规则统计：启用 {len(rules)} 条，实际执行 {len(details)} 条，成功移动 {total_moved} 个文件",
                ]
                if amb_total > 0:
                    lines.append(f"⚠️ 有 {amb_total} 个文件因两库同名且无集数标识未自动处理"
                                 "（留在源目录），请手动判断归档")
                if risk_aborted:
                    lines.append("⚠️ 注意：任务因触发 115 接口风控而提前中断，部分规则未执行")
                lines.append("")
                lines.append("明细：")
                for d in details:
                    sk = d.get("skips") or {}
                    skip_parts = []
                    if sk.get("ep"):
                        skip_parts.append(f"按季集防重跳过 {sk['ep']}")
                    if sk.get("ambiguous"):
                        skip_parts.append(f"同名歧义跳过 {sk['ambiguous']}")
                    if sk.get("movie"):
                        skip_parts.append(f"电影库守卫跳过 {sk['movie']}")
                    if sk.get("junk"):
                        skip_parts.append(f"垃圾过滤 {sk['junk']}")
                    if sk.get("dedup"):
                        skip_parts.append(f"同名同内容查重 {sk['dedup']}")
                    if sk.get("category"):
                        skip_parts.append(f"分类条件跳过 {sk['category']}")
                    skip_txt = ("；" + "、".join(skip_parts)) if skip_parts else ""
                    cat_part = f"，分类: {d['category']}" if d.get("category") else ""
                    if d.get("error"):
                        lines.append(f"• {d['target_dir']}：❌ 执行失败（{d['error'][:50]}）")
                    elif d.get("moved", 0) > 0:
                        samples = "、".join(d.get("sample_names", [])[:2])
                        extra = f"（如 {samples} 等）" if samples else ""
                        lines.append(f"• {d['target_dir']}（关键词: {d['keyword']}{cat_part}）："
                                     f"移动 {d['moved']} 个文件{extra}{skip_txt}")
                    elif skip_parts:
                        lines.append(f"• {d['target_dir']}（关键词: {d['keyword']}{cat_part}）："
                                     f"无新移动（{'、'.join(skip_parts)}）")
                    else:
                        lines.append(f"• {d['target_dir']}（关键词: {d['keyword']}{cat_part}）：无新文件")
                lines.append("")
                # 提示行按规则形态区分：云下载模式按任务目录名匹配，与普通规则口径不同
                if any(r.get("dir_match") for r in rules):
                    lines.append("💡 文件夹均保持原地，仅移动匹配的正片文件（云下载模式按任务目录名匹配）")
                else:
                    lines.append("💡 文件夹均保持原地，仅移动匹配的正片文件")
                full_msg = chr(10).join(lines)
                await pan.run_pan_thread(_jobs().notify, full_msg)

            res = {"ok": True, "total_rules": len(rules), "total_moved": total_moved, "details": details}
            _last_auto_move_result = res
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
        if not od or od.lower() == "skip":
            od = str(r["target_dir"] or "").strip()
        if not od or od.lower() == "skip":
            continue
        dirs.add("/" + od.strip("/"))
    return sorted(dirs)


from .auto_move_ops import (  # noqa: E402, F401
    _undo_auto_move_sync,
    preview_auto_move,
    undo_auto_move_records,
)


async def auto_move_loop():
    """定时自动归档分流异步循环：按配置的间隔或固定时间点定期检查并排队执行移动规则。"""
    last_fixed_trigger_minute = ""
    pending_fixed_trigger = False
    window_warned = False
    while True:
        try:
            await asyncio.sleep(30)  # 每 30 秒巡检一次

            def _poll_auto_move_state():
                if not _any_auto_move_enabled():
                    return None
                if str(db.get_setting("running", False)).lower() != "true":
                    return None
                return (
                    str(db.get_setting("auto_move_schedule_type", "interval") or "interval"),
                    db.get_setting("auto_move_fixed_times", '["06:00", "12:00", "18:00"]'),
                    max(float(db.get_setting("auto_move_interval_hours", 6) or 6), 1.0),
                    float(db.get_setting("auto_move_last_run", 0) or 0),
                    transfer_gate.is_in_schedule_window(),
                )

            cfg = await asyncio.to_thread(_poll_auto_move_state)
            if not cfg:
                pending_fixed_trigger = False
                window_warned = False
                continue  # 功能未开启或系统总开关停止时不执行

            sched_type, fixed_times_raw, interval_hours, last_run, in_win = cfg
            should_trigger = False
            now = time.time()

            if sched_type == "fixed_times":
                try:
                    if isinstance(fixed_times_raw, str):
                        fixed_times = json.loads(fixed_times_raw)
                    elif isinstance(fixed_times_raw, list):
                        fixed_times = fixed_times_raw
                    else:
                        fixed_times = []
                except Exception:
                    fixed_times = []

                cur_hm = time.strftime("%H:%M")
                cur_min_key = time.strftime("%Y-%m-%d %H:%M")
                if cur_hm in fixed_times and cur_min_key != last_fixed_trigger_minute:
                    last_fixed_trigger_minute = cur_min_key
                    pending_fixed_trigger = True
                should_trigger = pending_fixed_trigger
            else:
                pending_fixed_trigger = False
                if last_run == 0 or (now - last_run >= interval_hours * 3600):
                    should_trigger = True

            if should_trigger:
                if transfer_gate.is_exclusive_busy():
                    continue
                if not in_win:
                    if not window_warned:
                        logstream.info("auto_move", "⏰ 当前不在允许执行时段（防风控静默时段内），定时自动归档分流暂停触发，将在进入允许时段后自动执行")
                        window_warned = True
                    continue
                window_warned = False
                pending_fixed_trigger = False
                res = await execute_auto_move(trigger="scheduled")
                if sched_type == "interval" and not (isinstance(res, dict) and res.get("ok")):
                    await asyncio.to_thread(db.set_setting, "auto_move_last_run", time.time())
            else:
                window_warned = False
        except asyncio.CancelledError:
            break
        except Exception as e:
            logstream.warn("auto_move", f"定时整理循环异常: {e}")
