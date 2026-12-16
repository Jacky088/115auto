"""目录整理与媒体刮削 Telegram 汇总汇报排版模块。"""
from __future__ import annotations

import posixpath

from ...pan115.client import normalize_title


def clamp_notify_text(
    text: str,
    max_len: int = 3200,
    hint: str = "…（内容较长已截断，完整记录请前往网页「记录查询」查看）",
) -> str:
    """统一控制纯文本通知长度，防止超长路径/大批量明细触发 Telegram 4096 字符上限。"""
    s = str(text or "")
    if len(s) <= max_len:
        return s
    cut = max(200, max_len - len(hint) - 2)
    return s[:cut].rstrip() + "\n" + hint


def aggregate_media_groups(done_items: list[dict]) -> list[dict]:
    """按「作品/剧集」聚合已整理或已刮削条目，供通知与最近一轮战报共用。"""
    if not done_items:
        return []
    groups: dict[tuple, dict] = {}
    for it in done_items:
        mtype = str(it.get("media_type") or "movie")
        title = str(it.get("title") or "").strip() or "未命名媒体"
        year = str(it.get("year") or "").strip()
        tmdb_id = it.get("tmdb_id")
        norm = normalize_title(title, fuzzy_t2s=True) or title.lower()
        key = (mtype, norm, year, str(tmdb_id or ""))
        g = groups.get(key)
        dpath = str(it.get("dest_path") or "").rstrip("/")
        dname = str(it.get("dest_name") or "").strip()
        item_paths = [str(p).rstrip("/") for p in (it.get("dest_paths") or []) if str(p).strip()]
        if dpath and dpath not in item_paths:
            item_paths.insert(0, dpath)
        item_cnt = max(1, int(it.get("count") or 1))
        sub_cnt = int(it.get("sub_count") or 0)
        has_nfo = bool(it.get("has_nfo"))
        has_poster = bool(it.get("has_poster"))
        has_strm = bool(it.get("has_strm"))
        if g is None:
            groups[key] = {
                "media_type": mtype,
                "title": title,
                "year": year,
                "tmdb_id": tmdb_id,
                "count": item_cnt,
                "sub_count": sub_cnt,
                "is_bdmv": bool(it.get("is_bdmv")),
                "has_nfo": has_nfo,
                "has_poster": has_poster,
                "has_strm": has_strm,
                "first_path": dpath,
                "first_name": dname,
                "paths": item_paths,
            }
        else:
            g["count"] += item_cnt
            g["sub_count"] += sub_cnt
            g["has_nfo"] = g["has_nfo"] or has_nfo
            g["has_poster"] = g["has_poster"] or has_poster
            g["has_strm"] = g["has_strm"] or has_strm
            for p in item_paths:
                if p and p not in g["paths"]:
                    g["paths"].append(p)
    out = list(groups.values())
    for g in out:
        paths = g["paths"]
        if g["media_type"] == "tv" or g["is_bdmv"] or g["count"] > 1:
            if len(paths) > 1:
                try:
                    common = posixpath.commonpath(paths)
                    g["target_disp"] = (common.rstrip("/") + "/") if common and common != "/" else (paths[0] + "/")
                except Exception:
                    g["target_disp"] = (paths[0] + "/") if paths else "/"
            else:
                g["target_disp"] = (paths[0] + "/") if paths else "/"
        else:
            fp, fn = g["first_path"], g["first_name"]
            g["target_disp"] = f"{fp}/{fn}" if fp and fn else (fp or fn or "/")
    return out


def _format_media_detail_lines(done_items: list[dict], max_groups: int = 5) -> list[str]:
    """按「作品/剧集」聚合已整理或已刮削条目，生成适合纯文本 TG 通知的精简明细列表。"""
    group_list = aggregate_media_groups(done_items)
    if not group_list:
        return []
    if len(group_list) > 30:
        total_cnt = sum(g["count"] for g in group_list)
        return [f"ℹ️ 本次批量共 {len(group_list)} 部作品（{total_cnt} 项），结果较多仅展示汇总统计，完整明细请前往网页「记录查询」查看"]

    lines: list[str] = []
    for idx, g in enumerate(group_list[:max_groups], 1):
        icon = "📺" if g["media_type"] == "tv" else "🎬"
        yr_part = f" ({g['year']})" if g["year"] else ""
        tmdb_part = f" ｜ TMDB ID：{g['tmdb_id']}" if g["tmdb_id"] else ""
        unit = "集" if g["media_type"] == "tv" else ("套" if g["is_bdmv"] else "部")
        sub_part = f"，含 {g['sub_count']} 个字幕" if g["sub_count"] > 0 else ""
        meta_tags = []
        if g["has_nfo"]:
            meta_tags.append("NFO")
        if g["has_poster"]:
            meta_tags.append("海报")
        if g.get("has_strm"):
            meta_tags.append("STRM")
        meta_part = f"｜{' + '.join(meta_tags)}" if meta_tags else ""

        lines.append(f"{idx}. {icon} {g['title']}{yr_part}{tmdb_part}（{g['count']} {unit}{sub_part}{meta_part}）")
        lines.append(f"   ↳ {g['target_disp']}")

    if len(group_list) > max_groups:
        rem_groups = group_list[max_groups:]
        rem_count = sum(g["count"] for g in rem_groups)
        lines.append(f"… 其余 {rem_count} 项（{len(rem_groups)} 部作品）请前往网页「记录查询」查看")

    return lines


_format_organize_detail_lines = _format_media_detail_lines


def _build_organize_tg_report(
    *,
    outcome: str,
    trigger: str,
    batch_id: str,
    elapsed_sec: int,
    rule_cnt: int,
    total_candidates: int,
    done_cnt: int,
    skip_cnt: int,
    fail_cnt: int,
    removed_dirs: int,
    done_items: list[dict],
    scan_stats: dict | None = None,
    fail_items: list[tuple[str, str]],
    error_msg: str = "",
    system_running: bool = True,
) -> str | None:
    """构造「目录整理」纯文本 TG 通知；定时任务 0 移动 0 失败时静默返回 None。"""
    if trigger != "manual" and outcome == "done" and done_cnt == 0 and fail_cnt == 0:
        return None

    trig_zh = "手动执行" if trigger == "manual" else "定时计划执行"
    dur_zh = f"（耗时 {max(0, int(elapsed_sec))}s）"
    resume_line = (
        "▶️ 主程序转存与云下载已恢复运行"
        if system_running
        else "ℹ️ 系统当前处于停止状态，未执行部分保留原状"
    )

    if outcome == "risk_aborted":
        head = "🛑 115 目录整理触发风控熔断"
    elif outcome == "cancelled":
        head = "⏸ 115 目录整理已安全中断"
    elif outcome == "error":
        head = "❌ 115 目录整理执行异常"
    elif fail_cnt > 0 and done_cnt > 0:
        head = "⚠️ 115 目录整理部分完成（含异常）"
    elif fail_cnt > 0:
        head = "❌ 115 目录整理执行失败"
    elif done_cnt == 0:
        head = "📁 115 目录整理完成（无需变动）"
    else:
        head = "📁 115 目录整理完成"

    if outcome == "done" and done_cnt == 0 and fail_cnt == 0:
        scope_txt = (
            "暂无已启用的整理规则"
            if rule_cnt == 0
            else f"{rule_cnt} 条规则，共检查 {total_candidates} 项（均已符合命名规范或已跳过）"
        )
        return "\n".join([
            head,
            "",
            f"• 触发方式：{trig_zh}{dur_zh}",
            f"• 扫描范围：{scope_txt}",
            resume_line,
        ])

    scan_filter_parts = []
    for key, label in (("non_video", "非视频"), ("media_type_skip", "类型互斥"),
                       ("extra_skip", "花絮/广告/微小体积"), ("dedup_seen", "其他规则已认领")):
        v = int((scan_stats or {}).get(key) or 0)
        if v > 0:
            scan_filter_parts.append(f"{label} {v}")

    lines = [
        head,
        "",
        f"• 触发方式：{trig_zh}{dur_zh}",
        f"• 整理统计：成功 {done_cnt} 项｜跳过 {skip_cnt} 项｜失败 {fail_cnt} 项",
    ]
    if scan_filter_parts:
        lines.append(f"• 扫描过滤：{'｜'.join(scan_filter_parts)}（不计入整理统计）")
    if removed_dirs > 0:
        lines.append(f"• 空目录清理：已清理 {removed_dirs} 个搬空目录")
    if error_msg and outcome in ("risk_aborted", "cancelled", "error"):
        lines.append(f"• 中止原因：{str(error_msg)[:180]}")

    detail_lines = _format_media_detail_lines(done_items, max_groups=5)
    if detail_lines:
        lines.append("")
        lines.append("整理明细：")
        lines.extend(detail_lines)

    if fail_items:
        lines.append("")
        lines.append("失败摘要（仅显示前 5 条）：")
        for fname, err_txt in fail_items[:5]:
            lines.append(f"• {fname}：{str(err_txt or '未知错误')[:120]}")
        if len(fail_items) > 5:
            lines.append(f"• … 其余 {len(fail_items) - 5} 项请前往网页「记录查询」查看")

    lines.append("")
    lines.append(resume_line)
    if done_cnt > 0:
        lines.append(f"📌 批次：{batch_id}（可在网页「记录查询 → 整理记录」按批次撤销）")

    return clamp_notify_text("\n".join(lines))


def _build_scrape_tg_report(
    *,
    mode: str,
    outcome: str,
    elapsed_sec: int,
    rule_cnt: int,
    total_candidates: int,
    auto_cnt: int,
    confirm_cnt: int,
    skip_cnt: int,
    fail_cnt: int,
    removed_dirs: int,
    auto_items: list[dict],
    pending_items: list[dict],
    fail_items: list[tuple[str, str]],
    error_msg: str = "",
    system_running: bool = True,
) -> str | None:
    """构造「媒体刮削」纯文本 TG 通知（无交互按钮；所有待确认项引导前往网页提交队列）。"""
    if mode == "commit_only" and outcome == "done" and auto_cnt == 0 and fail_cnt == 0:
        return None

    dur_zh = f"（耗时 {max(0, int(elapsed_sec))}s）"
    resume_line = (
        "▶️ 主程序转存与云下载已恢复运行"
        if system_running
        else "ℹ️ 系统当前处于停止状态，未执行部分保留原状"
    )
    is_commit = mode == "commit_only"
    subj = "刮削提交队列" if is_commit else "媒体刮削"

    if outcome == "risk_aborted":
        head = f"🛑 115 {subj}触发风控熔断"
    elif outcome == "cancelled":
        head = f"⏸ 115 {subj}已安全中断"
    elif outcome == "error":
        head = f"❌ 115 {subj}执行异常"
    elif fail_cnt > 0 and (auto_cnt > 0 or confirm_cnt > 0):
        head = f"⚠️ 115 {subj}部分完成（含异常）"
    elif fail_cnt > 0:
        head = f"❌ 115 {subj}执行失败"
    elif is_commit:
        head = "🚀 115 刮削提交队列执行完毕"
    elif auto_cnt == 0 and confirm_cnt == 0:
        head = "🎬 115 媒体刮削完成（无新增可刮削条目）"
    else:
        head = "🎬 115 媒体刮削本轮完成"

    if not is_commit and outcome == "done" and auto_cnt == 0 and confirm_cnt == 0 and fail_cnt == 0:
        if rule_cnt == 0:
            scope_txt = "暂无已启用的刮削规则"
        elif skip_cnt > 0:
            scope_txt = f"{rule_cnt} 条规则，共检查 {total_candidates} 项（其中 {skip_cnt} 项被跳过：含已在待确认/排队队列或目标冲突等）"
        else:
            scope_txt = f"{rule_cnt} 条规则，共检查 {total_candidates} 项（均已处理或无新媒体）"
        return "\n".join([
            head,
            "",
            f"• 执行耗时：{max(0, int(elapsed_sec))}s",
            f"• 扫描范围：{scope_txt}",
            resume_line,
        ])

    lines = [head, ""]
    if is_commit:
        lines.append(f"• 执行统计：成功落盘 {auto_cnt} 项｜失败 {fail_cnt} 项{dur_zh}")
    else:
        lines.append(
            f"• 刮削统计：自动落盘 {auto_cnt} 项｜跳过待确认 {confirm_cnt} 项｜已忽略/跳过 {skip_cnt} 项｜失败 {fail_cnt} 项{dur_zh}"
        )
    if removed_dirs > 0:
        lines.append(f"• 空目录清理：已清理 {removed_dirs} 个搬空目录")
    if error_msg and outcome in ("risk_aborted", "cancelled", "error"):
        lines.append(f"• 中止原因：{str(error_msg)[:180]}")

    detail_lines = _format_media_detail_lines(auto_items, max_groups=5)
    if detail_lines:
        lines.append("")
        has_local_meta = any(it.get("has_nfo") or it.get("has_poster") for it in auto_items)
        meta_suffix = "（本地已写 NFO / 海报）" if has_local_meta else ""
        sec_title = f"已确认落盘明细{meta_suffix}：" if is_commit else f"已自动匹配落盘{meta_suffix}："
        lines.append(sec_title)
        lines.extend(detail_lines)

    if not is_commit and pending_items:
        lines.append("")
        if len(pending_items) > 6:
            lines.append(f"⏳ 待确认作品（共 {len(pending_items)} 部，显示前 6 部）：")
        else:
            lines.append("⏳ 待确认作品：")
        for idx, p in enumerate(pending_items[:6], 1):
            icon = "📺" if p.get("media_type") == "tv" else "🎬"
            disp = str(p.get("title") or p.get("orig_name") or "未命名").strip()
            yr = str(p.get("year") or "").strip()
            yr_part = f" ({yr})" if yr and yr not in disp else ""
            ep_cnt = int(p.get("ep_count") or 1)
            ep_part = f"（共 {ep_cnt} 集）" if ep_cnt > 1 else ""
            top1 = p.get("top1")
            if top1:
                t1_title = str(top1.get("title") or "?")
                t1_yr = f"({top1['year']})" if top1.get("year") else ""
                t1_sc = float(top1.get("score") or 0)
                hint = f"最高候选 {t1_title}{t1_yr} · {t1_sc:.0f}分"
            else:
                hint = "未匹配到高分候选，需网页手动搜片"
            lines.append(f"{idx}. {icon} {disp}{yr_part}{ep_part}｜{hint}")
        if len(pending_items) > 6:
            lines.append(f"… 其余 {len(pending_items) - 6} 部待确认作品请前往网页「记录查询」查看")
        lines.append("👉 请到网页「媒体中心 → 媒体刮削 → 待确认」确认并提交")

    if fail_items:
        lines.append("")
        lines.append("失败摘要（仅显示前 5 条）：")
        for fname, err_txt in fail_items[:5]:
            lines.append(f"• {fname}：{str(err_txt or '未知错误')[:120]}")
        if len(fail_items) > 5:
            lines.append(f"• … 其余 {len(fail_items) - 5} 项请前往网页「记录查询」查看")

    lines.append("")
    lines.append(resume_line)

    return clamp_notify_text("\n".join(lines))


def _build_strm_tg_report(
    *,
    outcome: str,
    elapsed_sec: int,
    tasks_ok: int,
    files_written: int,
    emby_notified: bool = False,
    error_msg: str = "",
    system_running: bool = True,
) -> str:
    """构造「STRM 生成」纯文本通知（含超大批量纯战报与长度兜底）。"""
    dur_zh = f"（耗时 {max(0, int(elapsed_sec))}s）"
    resume_line = (
        "▶️ 主程序转存与云下载已恢复运行"
        if system_running
        else "ℹ️ 系统当前处于停止状态，未执行部分保留原状"
    )
    if outcome == "cancelled":
        head = f"⏸ 115 STRM 生成已安全中断{dur_zh}"
    elif outcome == "error":
        head = f"❌ 115 STRM 生成执行异常{dur_zh}"
    else:
        head = f"🎞️ 115 STRM 生成完成{dur_zh}"

    lines = [
        head,
        "",
        f"• 成功生成 .strm 的影视目录：{int(tasks_ok)} 个｜写入 .strm：{int(files_written)} 个",
    ]
    if emby_notified:
        lines.append("• Emby 联动：已通知刷新媒体库")
    if error_msg and outcome in ("cancelled", "error"):
        lines.append(f"• 中止原因：{str(error_msg)[:180]}")
    if int(tasks_ok) > 30:
        lines.append("• ℹ️ 本次批量较大，完整明细请前往网页「记录查询 → STRM 记录」查看")
    lines.append("")
    lines.append(resume_line)
    return clamp_notify_text("\n".join(lines))


def _fmt_bytes_gb(n: int) -> str:
    b = max(0, int(n or 0))
    if b >= 1024 ** 3:
        return f"{b / (1024 ** 3):.2f} GB"
    return f"{round(b / (1024 ** 2))} MB"


def _build_dedupe_tg_report(
    *,
    outcome: str,
    batch_id: str,
    elapsed_sec: int,
    deleted_cnt: int,
    failed_cnt: int,
    freed_bytes: int,
    deleted_items: list[dict] | None = None,
    fail_items: list[tuple[str, str]] | None = None,
    error_msg: str = "",
    system_running: bool = True,
) -> str:
    """构造「重复清理」纯文本通知（按释放空间倒序 Top 5，超大批量自动切换纯战报）。"""
    dur_zh = f"（耗时 {max(0, int(elapsed_sec))}s）"
    resume_line = (
        "▶️ 主程序转存与云下载已恢复运行"
        if system_running
        else "ℹ️ 系统当前处于停止状态，未执行部分保留原状"
    )
    if outcome == "cancelled":
        head = f"⏸ 115 重复文件清理已安全中断{dur_zh}"
    elif outcome == "risk_aborted":
        head = f"🛑 115 重复文件清理触发风控熔断{dur_zh}"
    elif outcome == "error":
        head = f"❌ 115 重复文件清理执行异常{dur_zh}"
    elif failed_cnt > 0 and deleted_cnt > 0:
        head = f"⚠️ 115 重复文件清理部分完成{dur_zh}"
    elif failed_cnt > 0:
        head = f"❌ 115 重复文件清理失败{dur_zh}"
    else:
        head = f"🧹 115 重复文件清理完成{dur_zh}"

    lines = [
        head,
        "",
        f"• 清理批次：{batch_id}｜移入回收站：{int(deleted_cnt)} 个｜释放空间：{_fmt_bytes_gb(freed_bytes)}",
    ]
    if failed_cnt > 0:
        lines.append(f"• 失败项：{int(failed_cnt)} 个")
    if error_msg and outcome in ("cancelled", "risk_aborted", "error"):
        lines.append(f"• 中止原因：{str(error_msg)[:180]}")

    items = list(deleted_items or [])
    if items:
        lines.append("")
        if len(items) > 30:
            lines.append(f"ℹ️ 本次共清理 {len(items)} 个重复文件（已移入 115 回收站，可随时还原），完整明细请前往网页「记录查询 → 清理记录」查看")
        else:
            sorted_items = sorted(items, key=lambda x: int(x.get("size") or 0), reverse=True)
            lines.append("已移入 115 回收站（按体积从大到小，可随时还原）：")
            for idx, it in enumerate(sorted_items[:5], 1):
                fname = str(it.get("file_name") or "未命名文件").strip()
                lines.append(f"{idx}. {fname}（{_fmt_bytes_gb(int(it.get('size') or 0))}）")
            if len(sorted_items) > 5:
                lines.append(f"… 其余 {len(sorted_items) - 5} 个文件已一并移入回收站，请前往网页「记录查询 → 清理记录」查看")

    if fail_items:
        lines.append("")
        lines.append("失败摘要（仅显示前 5 条）：")
        for fname, err_txt in fail_items[:5]:
            lines.append(f"• {fname}：{str(err_txt or '未知错误')[:120]}")
        if len(fail_items) > 5:
            lines.append(f"• … 其余 {len(fail_items) - 5} 项请前往网页「记录查询」查看")

    lines.append("")
    lines.append(resume_line)
    return clamp_notify_text("\n".join(lines))


def _placed_to_report_item(placed: dict, fallback_orig: str) -> dict:
    """将 `_finalize_scraped_task` 返回结构转换为 `_format_media_detail_lines` 条目。"""
    return {
        "media_type": str(placed.get("kind") or "movie"),
        "title": str(placed.get("title") or fallback_orig or "未命名媒体"),
        "year": str(placed.get("year") or ""),
        "tmdb_id": placed.get("tmdb_id"),
        "count": max(1, int(placed.get("ok_count") or 1)),
        "sub_count": int(placed.get("subtitles_moved") or 0),
        "is_bdmv": bool(placed.get("is_bdmv")),
        "has_nfo": bool(placed.get("has_nfo")),
        "has_poster": bool(placed.get("has_poster")),
        "has_strm": bool(placed.get("has_strm")),
        "dest_path": str(placed.get("dest_path") or ""),
        "dest_paths": list(placed.get("dest_paths") or []),
        "dest_name": str(placed.get("dest_name") or ""),
    }


def build_scrape_latest_report(
    *,
    batch_id: str,
    trigger: str,
    mode: str,
    outcome: str,
    elapsed_sec: int,
    auto_cnt: int,
    confirm_cnt: int,
    skip_cnt: int,
    fail_cnt: int,
    removed_dirs: int,
    auto_items: list[dict],
) -> dict:
    """构建最近一轮媒体刮削战报摘要（按作品聚合，最多保留前 20 部）。"""
    import time

    all_groups = aggregate_media_groups(auto_items)
    return {
        "batch_id": batch_id,
        "trigger": trigger,
        "mode": mode,
        "outcome": outcome,
        "finished_at": time.time(),
        "elapsed_sec": elapsed_sec,
        "done": auto_cnt,
        "need_confirm": confirm_cnt,
        "skipped": skip_cnt,
        "failed": fail_cnt,
        "unscraped": skip_cnt + fail_cnt,
        "removed_dirs": removed_dirs,
        "total_groups": len(all_groups),
        "groups": [
            {
                "media_type": g["media_type"],
                "title": g["title"],
                "year": g["year"],
                "tmdb_id": g.get("tmdb_id"),
                "count": g["count"],
                "sub_count": g["sub_count"],
                "is_bdmv": g["is_bdmv"],
                "has_nfo": g["has_nfo"],
                "has_poster": g["has_poster"],
                "has_strm": g["has_strm"],
                "target_disp": g["target_disp"],
            }
            for g in all_groups[:20]
        ],
    }


def build_scrape_strm_report(auto_items: list[dict], elapsed_sec: int, emby_status: str) -> dict | None:
    """当媒体刮削顺带增量生成了 `.strm` 时，同步生成最近一轮 STRM 战报。"""
    import time
    import uuid

    strm_items = [it for it in (auto_items or []) if it.get("has_strm")]
    if not strm_items:
        return None
    all_groups = aggregate_media_groups(strm_items)
    files_written = sum(int(g.get("count") or 1) for g in all_groups)
    return {
        "batch_id": f"strm_{uuid.uuid4().hex[:8]}",
        "trigger": "scrape",
        "outcome": "done",
        "finished_at": time.time(),
        "elapsed_sec": elapsed_sec,
        "tasks_ok": len(all_groups),
        "files_written": files_written,
        "emby_status": emby_status,
        "total_groups": len(all_groups),
        "groups": [
            {
                "media_type": g["media_type"],
                "title": g["title"],
                "year": g["year"],
                "tmdb_id": g.get("tmdb_id"),
                "count": g["count"],
                "meta_dir": g["target_disp"],
            }
            for g in all_groups[:20]
        ],
    }
