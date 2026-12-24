"""115 媒体目录扫描与文件移动/重命名/字幕随动/空目录清理执行层。"""
from __future__ import annotations

import json
import os
import posixpath
import random
import time

from ... import database as db
from ...core import logstream, transfer_gate
from ...core.media_parser import (
    ParsedMedia,
    SUBTITLE_EXTENSIONS,
    VIDEO_EXTENSIONS,
    match_subtitle_for_video,
    parse_media_context,
    parse_media_filename,
    resolution_rank,
    sanitize_filename,
)
from ...pan115 import manager as _pan_mgr
from ...pan115.client import strip_duplicate_suffix
from .. import scan_index
from .common import (
    _is_risk_error,
    _load_db_transfer_hints,
    _match_hint_for_parsed,
    _should_skip_extra,
    _split_rel_and_name,
)

def _mw():
    """延迟获取 media_worker 包门面，避免循环导入并保证测试 patch 透明生效。"""
    from .. import media_worker
    return media_worker


def _scan_rules_sync(
    rule_ids: list[int] | None,
    mode_col: str,
    settings: dict,
    include_tmdb_hint_only: bool = False,
    stats_out: dict | None = None,
    ctx=None,
    scan_paths: list[str] | set[str] | None = None,
) -> tuple[list[dict], list[dict]]:
    """同步扫描启用中的 `media_rules` 在 115 上的媒体条目，在 `run_pan_thread` 中调用。

    返回 `(rules, items)`；每个 item 已完成三层 `parse_media_context` 与配套字幕配对。
    stats_out 传入 dict 时累计扫描层跳过计数（非视频/类型互斥/花絮广告过滤/跨规则去重），
    供预览接口向用户解释「为什么某些文件不在清单里」。
    ctx 由异步预览任务传入：目录列表走扫描索引（TTL 内 0 请求、增量提前停止、预算截断）；
    ctx=None 时保持原有 client.walk_media_tree 实时全量扫描。
    """
    aid = _pan_mgr.resolve_account_id(settings.get("account_id") if isinstance(settings, dict) else None)
    sql = f"SELECT * FROM media_rules WHERE account_id=? AND enabled=1 AND {mode_col}=1"
    params: list = [aid]
    if rule_ids:
        placeholders = ",".join("?" for _ in rule_ids)
        sql += f" AND id IN ({placeholders})"
        params.extend(int(x) for x in rule_ids)
    sql += " ORDER BY id ASC"
    rules = [dict(r) for r in db.query(sql, tuple(params))]
    if not rules:
        return [], []

    hints_by_title, _ = _load_db_transfer_hints(account_id=aid)
    items: list[dict] = []
    seen_file_ids: set[str] = set()
    blocked: list[dict] = []

    for rule in rules:
        src_dir = "/" + str(rule["source_dir"] or "").strip("/")
        dest_root = "/" + str(rule.get("target_dir") or src_dir).strip("/")
        rmt = str(rule.get("media_type") or "auto").strip().lower()
        ok_root, root_msg = scan_index.validate_scan_root(src_dir)
        if not ok_root:
            blocked.append({"rule_id": int(rule["id"]), "source_dir": src_dir, "msg": root_msg})
            logstream.warn(mode_col.split("_")[0], f"规则「{rule.get('name') or src_dir}」{root_msg}")
            continue
        try:
            scan_targets: list[str] = [src_dir]
            if scan_paths:
                sub_hits = []
                for sp in scan_paths:
                    sp_clean = "/" + str(sp or "").strip("/")
                    if sp_clean == src_dir:
                        sub_hits = [src_dir]
                        break
                    if sp_clean.startswith(src_dir + "/"):
                        sub_hits.append(sp_clean)
                if not sub_hits:
                    # 增量路径未落在当前规则源目录下时跳过本规则，避免静默回退全量扫描并误扩 GC 范围
                    continue
                scan_targets = sorted(set(sub_hits))

            merged_bdmv: list[dict] = []
            merged_files: list[dict] = []
            merged_dirs: list[dict] = []
            scan_ok_for_rule = True
            for tgt_dir in scan_targets:
                tgt_cid = _mw().client.resolve_dir_cid(tgt_dir)
                if not tgt_cid:
                    logstream.warn("organize" if mode_col == "organize_enabled" else "scrape",
                                   f"规则「{rule.get('name') or tgt_dir}」目录在 115 上不存在，跳过")
                    scan_ok_for_rule = False
                    continue
                if ctx is not None:
                    sub_tree = scan_index.walk_media_tree(int(tgt_cid), tgt_dir, max_depth=4, ctx=ctx)
                    if sub_tree.get("truncated"):
                        ctx.truncated = True
                        scan_ok_for_rule = False
                else:
                    sub_tree = _mw().client.walk_media_tree(int(tgt_cid), tgt_dir, max_depth=4)
                    if sub_tree.get("truncated"):
                        scan_ok_for_rule = False
                        if stats_out is not None:
                            stats_out["truncated"] = True
                        logstream.warn(
                            "organize" if mode_col == "organize_enabled" else "scrape",
                            f"规则「{rule.get('name') or tgt_dir}」目录遍历达到上限或风控截断，结果可能不完整",
                        )
                merged_bdmv.extend(sub_tree.get("bdmv_dirs") or [])
                merged_files.extend(sub_tree.get("files") or [])
                merged_dirs.extend(sub_tree.get("dirs") or [])
            tree = {"bdmv_dirs": merged_bdmv, "files": merged_files, "dirs": merged_dirs}
            src_cid = _mw().client.resolve_dir_cid(src_dir) or 0
            if scan_ok_for_rule and stats_out is not None:
                stats_out.setdefault("scanned_ok_rules", set()).add(int(rule["id"]))
                stats_out.setdefault("scanned_ok_paths", set()).update(scan_targets)
        except Exception as e:
            if _is_risk_error(e):
                raise
            logstream.warn("organize" if mode_col == "organize_enabled" else "scrape",
                           f"扫描规则目录 {src_dir} 失败: {e}")
            continue

        # 记录未经过滤的原始存活文件 ID（供原地/增量 meta_gc 对账，避免被扩展名/体积/类型过滤的文件误删元数据）
        if stats_out is not None:
            raw_ids = stats_out.setdefault("scanned_live_ids", set())
            for b0 in tree.get("bdmv_dirs") or []:
                if b0.get("id"):
                    raw_ids.add(str(b0["id"]))
            for f0 in tree.get("files") or []:
                if f0.get("id"):
                    raw_ids.add(str(f0["id"]))

        # 统计同父目录下集数情况，用于 TMDB 物理对账与季度识别
        dir_stats: dict[str, dict] = {}
        raw_entries: list[dict] = []

        # 1) BDMV / VIDEO_TS 原盘目录
        for b in tree.get("bdmv_dirs") or []:
            bid = str(b["id"])
            if bid in seen_file_ids:
                continue
            pm = parse_media_context(b["name"], parent_dirs=b.get("parent_dirs") or [], is_dir=True)
            pm.is_bdmv = True
            hint = _match_hint_for_parsed(pm, b.get("parent_dirs") or [], hints_by_title)
            if hint:
                pm = parse_media_context(b["name"], parent_dirs=b.get("parent_dirs") or [], db_hint=hint, is_dir=True)
                pm.is_bdmv = True

            # 规则类型精准互斥过滤：剧集规则严格跳过电影原盘，电影规则严格跳过剧集原盘
            if rmt == "tv" and pm.media_type != "tv":
                if stats_out is not None:
                    stats_out["media_type_skip"] = stats_out.get("media_type_skip", 0) + 1
                continue
            if rmt == "movie" and pm.media_type != "movie":
                if stats_out is not None:
                    stats_out["media_type_skip"] = stats_out.get("media_type_skip", 0) + 1
                continue

            seen_file_ids.add(bid)
            raw_entries.append({
                "rule_id": int(rule["id"]),
                "rule_name": rule.get("name") or src_dir,
                "rule_media_type": rule.get("media_type") or "auto",
                "source_dir": src_dir,
                "dest_root": dest_root,
                "source_cid": str(src_cid),
                "file_id": str(b["id"]),
                "parent_cid": str(b.get("parent_cid") or ""),
                "orig_name": b["name"],
                "orig_path": b["path"],
                "dir_path": posixpath.dirname(b["path"]),
                "parent_dirs": b.get("parent_dirs") or [],
                "size": 0,
                "sha1": "",
                "is_bdmv": True,
                "parsed": pm,
                "subtitles": [],
                "descendant_dir_cids": [str(b.get("parent_cid") or "")] if b.get("parent_cid") else [],
            })

        # 2) 普通视频文件 + 同目录外挂字幕配对
        for f in tree.get("files") or []:
            fid = str(f["id"])
            if fid in seen_file_ids:
                if stats_out is not None:
                    stats_out["dedup_seen"] = stats_out.get("dedup_seen", 0) + 1
                continue
            fname = f["name"]
            _, ext = os.path.splitext(strip_duplicate_suffix(fname)[0])
            if ext.lower() not in VIDEO_EXTENSIONS:
                if stats_out is not None:
                    stats_out["non_video"] = stats_out.get("non_video", 0) + 1
                continue
            pdirs = f.get("parent_dirs") or []
            pm = parse_media_context(fname, parent_dirs=pdirs, is_dir=False)
            hint = _match_hint_for_parsed(pm, pdirs, hints_by_title)
            if hint:
                pm = parse_media_context(fname, parent_dirs=pdirs, db_hint=hint, is_dir=False)

            # 规则类型精准互斥过滤：剧集规则严格跳过电影（留给电影规则），电影规则严格跳过剧集（留给剧集规则）
            if rmt == "tv" and pm.media_type != "tv":
                if stats_out is not None:
                    stats_out["media_type_skip"] = stats_out.get("media_type_skip", 0) + 1
                continue
            if rmt == "movie" and pm.media_type != "movie":
                if stats_out is not None:
                    stats_out["media_type_skip"] = stats_out.get("media_type_skip", 0) + 1
                continue

            if _should_skip_extra(fname, int(f.get("size") or 0), pm, settings):
                if stats_out is not None:
                    stats_out["extra_skip"] = stats_out.get("extra_skip", 0) + 1
                continue

            seen_file_ids.add(fid)

            siblings = f.get("sibling_entries") or []
            sub_names = [s["name"] for s in siblings if os.path.splitext(strip_duplicate_suffix(s["name"])[0])[1].lower() in SUBTITLE_EXTENSIONS]
            sub_by_name = {s["name"]: s for s in siblings}
            matched_subs = []
            if settings.get("media_move_subtitles", True) and sub_names:
                for sub_fn, lang_tag in match_subtitle_for_video(fname, sub_names):
                    s_entry = sub_by_name.get(sub_fn)
                    if s_entry:
                        seen_file_ids.add(str(s_entry["id"]))
                        matched_subs.append({
                            "id": str(s_entry["id"]),
                            "name": sub_fn,
                            "size": int(s_entry.get("size") or 0),
                            "sha1": s_entry.get("sha1") or "",
                            "pick_code": str(s_entry.get("pick_code") or ""),
                            "lang_tag": lang_tag,
                            "ext": os.path.splitext(strip_duplicate_suffix(sub_fn)[0])[1].lower(),
                        })

            dp = f.get("dir_path") or src_dir
            st = dir_stats.setdefault(dp, {"video_count": 0, "max_ep": 0})
            st["video_count"] += 1
            if pm.episode and pm.episode > st["max_ep"]:
                st["max_ep"] = pm.episode

            raw_entries.append({
                "rule_id": int(rule["id"]),
                "rule_name": rule.get("name") or src_dir,
                "rule_media_type": rule.get("media_type") or "auto",
                "source_dir": src_dir,
                "dest_root": dest_root,
                "source_cid": str(src_cid),
                "file_id": str(f["id"]),
                "parent_cid": str(f.get("parent_cid") or ""),
                "orig_name": fname,
                "orig_path": f"{dp.rstrip('/')}/{fname}",
                "dir_path": dp,
                "parent_dirs": pdirs,
                "size": int(f.get("size") or 0),
                "sha1": f.get("sha1") or "",
                "pick_code": str(f.get("pick_code") or ""),
                "is_bdmv": False,
                "parsed": pm,
                "subtitles": matched_subs,
            })

        # 补充 ep_stats（如果 parent_dir 是 Season XX，则尽量累计上一级剧集内全部分散视频，准确识别多季剧）
        for it in raw_entries:
            it["ep_stats"] = dict(dir_stats.get(it["dir_path"], {"video_count": 1, "max_ep": it["parsed"].episode or 0}))
            items.append(it)

    # 默认跳过已执行整理过的文件（organized_records 未撤销），避免重复预览同一批内容
    items, excluded = scan_index.exclude_organized(items)
    if stats_out is not None:
        if excluded:
            stats_out["organized_skipped"] = excluded
        if blocked:
            stats_out["blocked_rules"] = blocked
        if ctx is not None and ctx.truncated:
            stats_out["truncated"] = True
    return rules, items


def _collect_target_live_ids_sync(rules: list[dict], ok_rule_ids: set[int]) -> tuple[set[str], set[int]]:
    """对非原地刮削规则（target_dir != source_dir）额外扫描目标影视库目录，收集存活 file_id 以支持 1:1 孤儿清理。"""
    live_ids: set[str] = set()
    reconciled_rids: set[int] = set()
    for rule in rules or []:
        rid = int(rule["id"])
        if rid not in ok_rule_ids:
            continue
        src_dir = "/" + str(rule["source_dir"] or "").strip("/")
        tgt_dir = "/" + str(rule.get("target_dir") or src_dir).strip("/")
        if tgt_dir == src_dir:
            reconciled_rids.add(rid)
            continue
        try:
            tgt_cid = _mw().client.resolve_dir_cid(tgt_dir)
            if not tgt_cid:
                continue
            tree = _mw().client.walk_media_tree(int(tgt_cid), tgt_dir, max_depth=4)
            if tree.get("truncated"):
                logstream.warn("scrape", f"对账目标影视库目录 {tgt_dir} 扫描达到上限或风控截断，已跳过孤儿清理防误删")
                continue
            for b in tree.get("bdmv_dirs") or []:
                if b.get("id"):
                    live_ids.add(str(b["id"]))
            for v in tree.get("files") or []:
                if v.get("id"):
                    live_ids.add(str(v["id"]))
            reconciled_rids.add(rid)
        except Exception as e:
            logstream.warn("scrape", f"对账目标影视库目录 {tgt_dir} 失败，已跳过清理防误删: {e}")
    return live_ids, reconciled_rids


# ---------- 公共 115 文件移动重命名与冲突处理（整理与刮削复用） ----------

def _pick_unique_name(base_name: str, existing_names: set[str], is_dir: bool) -> str:
    if base_name not in existing_names:
        return base_name
    stem, ext = ("", "") if is_dir else os.path.splitext(base_name)
    if is_dir:
        stem = base_name
    for idx in range(1, 50):
        cand = f"{stem} ({idx}){ext}"
        if cand not in existing_names:
            return cand
    return f"{stem}_{int(time.time()) % 10000}{ext}"


def _move_and_rename_single_sync(
    file_id: str,
    orig_name: str,
    parent_cid: str,
    dest_cid: int,
    target_name: str,
    src_sibling_names: set[str],
    dest_existing_names: set[str],
) -> str:
    """安全执行单条目移动与重命名（防止同目录/目标目录重名碰车）。返回动作类型。"""
    same_parent = str(parent_cid) == str(dest_cid)
    need_rename = (orig_name != target_name)

    if same_parent:
        if not need_rename:
            return "noop"
        if target_name in dest_existing_names:
            raise _mw().client.Pan115Error(f"同目录存在冲突文件 {target_name}")
        _mw().client.rename_entry(file_id, target_name)
        dest_existing_names.discard(orig_name)
        dest_existing_names.add(target_name)
        return "rename"

    # 跨目录移动：若 target_name 在原目录不冲突且需改名，先改名再移动；否则先移过去再改名
    if need_rename and target_name not in src_sibling_names:
        _mw().client.rename_entry(file_id, target_name)
        src_sibling_names.discard(orig_name)
        src_sibling_names.add(target_name)
        try:
            _mw().client.move_entries([file_id], int(dest_cid))
        except Exception:
            try:
                _mw().client.rename_entry(file_id, orig_name)
            except Exception:
                pass
            raise
        dest_existing_names.add(target_name)
        return "move_rename"

    _mw().client.move_entries([file_id], int(dest_cid))
    if need_rename:
        try:
            _mw().client.rename_entry(file_id, target_name)
        except Exception:
            try:
                _mw().client.move_entries([file_id], int(parent_cid))
            except Exception:
                pass
            raise
        dest_existing_names.add(target_name)
        return "move_rename"
    dest_existing_names.add(orig_name)
    return "move"


def _apply_media_placement_sync(
    item: dict,
    rel_dir: str,
    target_name: str,
    settings: dict,
    batch_id: str,
    task_id: int = 0,
    tmdb_id: int | None = None,
    dest_root_cache: dict[str, int] | None = None,
    subdir_cache: dict[tuple[int, str], int] | None = None,
    dir_entries_cache: dict[int, list[dict]] | None = None,
    moved_parent_cids: list[str] | None = None,
) -> dict:
    """在 115 网盘落盘（确保目标子目录、解决重名冲突、移动/重命名主视频与配套字幕、写 `organized_records`）。"""
    dest_root = "/" + str(item.get("dest_root") or item["source_dir"]).strip("/")
    full_dest_dir, final_name = _split_rel_and_name(dest_root, rel_dir, target_name)

    # 若原位置与目标位置及文件名已完全一致，则幂等跳过
    if (item.get("orig_path") or "").rstrip("/") == f"{full_dest_dir.rstrip('/')}/{final_name}":
        return {"status": "skipped", "in_place": True, "reason": "已在目标规范位置", "dest_path": full_dest_dir, "dest_name": final_name}

    dcache = dest_root_cache if dest_root_cache is not None else {}
    scache = subdir_cache if subdir_cache is not None else {}
    ecache = dir_entries_cache if dir_entries_cache is not None else {}

    if dest_root not in dcache:
        dcache[dest_root] = int(_mw().client.mkdirs(dest_root))
    dest_root_cid = dcache[dest_root]

    sub_key = (dest_root_cid, rel_dir.strip("/"))
    if sub_key not in scache:
        scache[sub_key] = int(_mw().client.ensure_subdir(dest_root_cid, rel_dir))
    dest_cid = scache[sub_key]

    if dest_cid not in ecache:
        ecache[dest_cid] = _mw().client.list_entries(dest_cid, limit=2000)
    dest_entries = ecache[dest_cid]
    dest_by_name = {e["name"]: e for e in dest_entries}
    dest_names = set(dest_by_name.keys())

    # 源父目录同级文件名（用于决定先 rename 还是先 move）
    parent_cid_int = int(str(item.get("parent_cid") or "0") or 0)
    if parent_cid_int and parent_cid_int not in ecache:
        try:
            ecache[parent_cid_int] = _mw().client.list_entries(parent_cid_int, limit=2000)
        except Exception:
            ecache[parent_cid_int] = []
    src_names = {e["name"] for e in ecache.get(parent_cid_int, [])}

    is_bdmv = bool(item.get("is_bdmv"))
    conflict_policy = str(settings.get("media_conflict_policy") or "skip")
    bdmv_prefer_best = bool(settings.get("media_bdmv_prefer_best", False))
    action_note = ""

    stem = final_name if is_bdmv else os.path.splitext(final_name)[0]
    existing = dest_by_name.get(final_name)
    # 开启「BDMV 蓝光原盘优先」时，跨扩展名匹配同片名目录与单视频文件
    if not existing and bdmv_prefer_best and conflict_policy == "replace_if_better":
        if not is_bdmv:
            dir_match = dest_by_name.get(stem)
            if dir_match and dir_match.get("is_dir") and str(dir_match.get("id")) != str(item.get("file_id")):
                return {
                    "status": "skipped", "in_place": False,
                    "reason": "目标已有 BDMV 蓝光原盘（已开启原盘优先，跳过）",
                    "dest_path": full_dest_dir, "dest_name": final_name,
                }
        else:
            for de in dest_entries:
                if not de.get("is_dir") and os.path.splitext(de["name"])[1].lower() in VIDEO_EXTENSIONS:
                    if os.path.splitext(de["name"])[0] == stem:
                        existing = de
                        break

    replaced_old: dict | None = None
    if existing:
        if str(existing["id"]) == str(item["file_id"]):
            return {"status": "skipped", "in_place": True, "reason": "目标文件已是当前项", "dest_path": full_dest_dir, "dest_name": final_name}

        if conflict_policy == "keep_both":
            final_name = _pick_unique_name(final_name, dest_names, is_dir=is_bdmv)
        elif conflict_policy == "replace_if_better":
            existing_is_dir = bool(existing.get("is_dir"))
            if bdmv_prefer_best and is_bdmv != existing_is_dir:
                if existing_is_dir and not is_bdmv:
                    return {
                        "status": "skipped", "in_place": False,
                        "reason": "目标已有 BDMV 蓝光原盘（已开启原盘优先，跳过）",
                        "dest_path": full_dest_dir, "dest_name": final_name,
                    }
                better = True
            else:
                old_pm = parse_media_filename(existing["name"], is_dir=existing_is_dir)
                new_pm: ParsedMedia = item["parsed"]
                old_res_str = old_pm.resolution
                old_sz = int(existing.get("size") or 0)
                new_sz = int(item.get("size") or 0)
                if not old_res_str and not existing_is_dir:
                    try:
                        old_rec = db.query(
                            "SELECT parsed_json FROM media_tasks WHERE account_id=? AND file_id=? AND status='done' ORDER BY id DESC LIMIT 1",
                            (_pan_mgr.resolve_account_id(None), str(existing.get("id") or "")),
                            one=True,
                        )
                        if old_rec and old_rec["parsed_json"]:
                            op = json.loads(str(old_rec["parsed_json"]))
                            if isinstance(op, dict) and op.get("resolution"):
                                old_res_str = str(op["resolution"])
                    except Exception:
                        pass
                if not old_res_str:
                    # 旧文件无法确认真实分辨率（如默认剧集模板不含 {res_tag}）时，禁止仅凭 new_rank > 0 覆盖
                    better = (old_sz > 0 and new_sz > int(old_sz * 1.15))
                else:
                    old_rank = resolution_rank(old_res_str)
                    new_rank = resolution_rank(new_pm.resolution)
                    better = (new_rank > old_rank) or (new_rank == old_rank and new_sz > int(old_sz * 1.15) and new_sz > 0)
            if not better:
                return {"status": "skipped", "in_place": False, "reason": f"目标已有同名且新版本画质未更优({item['parsed'].resolution or '未知'})",
                        "dest_path": full_dest_dir, "dest_name": final_name}
            archive_dir = "/" + str(settings.get("wash_archive_dir") or db.get_setting("wash_archive_dir", "") or "").strip().strip("/")
            if archive_dir == "/":
                return {"status": "skipped", "in_place": False, "reason": "目标已有同名且未配置有效的旧版归档目录，已跳过替换",
                        "dest_path": full_dest_dir, "dest_name": final_name}
            # 防御性校验：归档目录不能等于或位于目标整理目录内（否则旧版本仍在媒体库内会被 Emby 重新扫入）
            dest_norm = "/" + str(full_dest_dir or "").strip("/")
            if dest_norm != "/" and (archive_dir == dest_norm or archive_dir.startswith(dest_norm + "/")):
                return {"status": "skipped", "in_place": False, "reason": f"旧版归档目录 {archive_dir} 不能位于目标整理目录 {dest_norm} 内，已跳过替换",
                        "dest_path": full_dest_dir, "dest_name": final_name}
            arch_cid = int(_mw().client.mkdirs(archive_dir) or 0)
            if not arch_cid:
                return {"status": "skipped", "in_place": False, "reason": f"无法创建旧版归档目录 {archive_dir}，已跳过替换",
                        "dest_path": full_dest_dir, "dest_name": final_name}
            _mw().client.move_entries([str(existing["id"])], arch_cid)
            ecache.pop(arch_cid, None)
            replaced_old = existing
            dest_names.discard(existing["name"])
            dest_by_name.pop(existing["name"], None)
            # 洗版替换旧视频时，同步将旧视频在目标目录的配套外挂字幕移入归档目录，
            # 避免残留旧字幕阻挡新字幕随动或导致 Emby 挂错时间轴字幕
            archived_sub_ids: list[str] = []
            if not existing_is_dir and settings.get("media_move_subtitles", True):
                old_sub_cands = [
                    e for e in dest_entries
                    if not e.get("is_dir") and str(e.get("id") or "") != str(existing.get("id") or "")
                    and os.path.splitext(strip_duplicate_suffix(e["name"])[0])[1].lower() in SUBTITLE_EXTENSIONS
                ]
                if old_sub_cands:
                    old_sub_map = {e["name"]: e for e in old_sub_cands}
                    old_sub_ids: list[str] = []
                    for sub_fn, _ in match_subtitle_for_video(existing["name"], list(old_sub_map.keys())):
                        se = old_sub_map.get(sub_fn)
                        if se and se.get("id"):
                            old_sub_ids.append(str(se["id"]))
                            dest_names.discard(sub_fn)
                            dest_by_name.pop(sub_fn, None)
                    if old_sub_ids:
                        try:
                            _mw().client.move_entries(old_sub_ids, arch_cid)
                            archived_sub_ids = list(old_sub_ids)
                        except Exception as sub_me:
                            logstream.warn("organize", f"洗版旧字幕归档失败（不影响新版替换）: {sub_me}")
            action_note = "replace_better"
        else:
            return {"status": "skipped", "in_place": False, "reason": "目标已存在同名文件（按策略跳过）",
                    "dest_path": full_dest_dir, "dest_name": final_name}

    try:
        action = _move_and_rename_single_sync(
            file_id=str(item["file_id"]),
            orig_name=item["orig_name"],
            parent_cid=str(item["parent_cid"]),
            dest_cid=dest_cid,
            target_name=final_name,
            src_sibling_names=src_names,
            dest_existing_names=dest_names,
        )
    except Exception:
        if replaced_old is not None:
            rollback_ids = [str(replaced_old["id"])] + (archived_sub_ids if "archived_sub_ids" in locals() else [])
            try:
                _mw().client.move_entries(rollback_ids, dest_cid)
                dest_names.add(replaced_old["name"])
            except Exception as rb_err:
                logstream.error(
                    "organize",
                    f"🚨 洗版替换失败后回滚旧版「{replaced_old.get('name')}」异常，请前往归档目录人工核查: {rb_err}",
                )
            finally:
                ecache.pop(dest_cid, None)
        raise
    if action_note:
        action = action_note

    # 缓存失效目标目录条目
    ecache.pop(dest_cid, None)
    if parent_cid_int:
        ecache.pop(parent_cid_int, None)
        if moved_parent_cids is not None and str(parent_cid_int) != str(item.get("source_cid")):
            moved_parent_cids.append(str(parent_cid_int))

    aid = _pan_mgr.resolve_account_id(settings.get("account_id") if isinstance(settings, dict) else None)
    now = time.time()
    db.insert(
        "INSERT INTO organized_records(account_id,task_id,file_id,parent_cid,sha1,size,orig_path,orig_name,"
        "dest_cid,dest_path,dest_name,action,tmdb_id,batch_id,undone,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,0,?)",
        (
            aid,
            int(task_id or 0),
            str(item["file_id"]),
            str(item.get("parent_cid") or ""),
            str(item.get("sha1") or ""),
            int(item.get("size") or 0),
            str(item.get("orig_path") or ""),
            str(item["orig_name"]),
            str(dest_cid),
            full_dest_dir,
            final_name,
            action,
            int(tmdb_id) if tmdb_id else None,
            batch_id,
            now,
        ),
    )

    # 同步迁移配套外挂字幕
    sub_moved = 0
    if not is_bdmv and settings.get("media_move_subtitles", True):
        target_stem = os.path.splitext(final_name)[0]
        for sub in (item.get("subtitles") or []):
            sub_target = sanitize_filename(f"{target_stem}{sub.get('lang_tag', '')}{sub.get('ext', '')}")
            if not sub_target:
                continue
            try:
                if sub_target in dest_names:
                    logstream.info("organize", f"配套字幕 {sub['name']} 目标同名已存在（{sub_target}），跳过随动")
                    continue
                sub_action = _move_and_rename_single_sync(
                    file_id=str(sub["id"]),
                    orig_name=sub["name"],
                    parent_cid=str(item["parent_cid"]),
                    dest_cid=dest_cid,
                    target_name=sub_target,
                    src_sibling_names=src_names,
                    dest_existing_names=dest_names,
                )
                sub_moved += 1
                time.sleep(random.uniform(0.2, 0.45) * _mw().client.pace_factor())
                db.insert(
                    "INSERT INTO organized_records(account_id,task_id,file_id,parent_cid,sha1,size,orig_path,orig_name,"
                    "dest_cid,dest_path,dest_name,action,tmdb_id,batch_id,undone,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,0,?)",
                    (
                        aid,
                        int(task_id or 0),
                        str(sub["id"]),
                        str(item.get("parent_cid") or ""),
                        str(sub.get("sha1") or ""),
                        int(sub.get("size") or 0),
                        f"{posixpath.dirname(item['orig_path'])}/{sub['name']}",
                        sub["name"],
                        str(dest_cid),
                        full_dest_dir,
                        sub_target,
                        f"sub_{sub_action}",
                        int(tmdb_id) if tmdb_id else None,
                        batch_id,
                        time.time(),
                    ),
                )
            except Exception as se:
                logstream.warn("organize", f"配套字幕 {sub['name']} 随动失败（主视频已就位）: {se}")

    return {
        "status": "done",
        "action": action,
        "dest_path": full_dest_dir,
        "dest_name": final_name,
        "subtitles_moved": sub_moved,
        "replaced_file_id": str(replaced_old["id"]) if replaced_old else "",
    }


def _clean_empty_dirs_sync(candidate_cids: list[str], protect_cids: set[str]) -> int:
    """在批末安全清理已搬空的子目录（绝不删除规则根目录自身，收集后统一 30 项分批删）。

    说明：目录列表与批量删除之间存在时间窗，若期间有并发转存重新写入文件，
    删除请求可能因目录非空失败（整体捕获并仅告警，不影响整理结果），属可接受的最终一致。
    """
    empty_cids: list[str] = []
    seen: set[str] = set()
    for cid in candidate_cids:
        if transfer_gate.is_cancel_requested() or _mw().client.risk_cooldown_remaining() > 0:
            break
        scid = str(cid or "").strip()
        if not scid or scid in seen or scid in protect_cids:
            continue
        seen.add(scid)
        try:
            if len(seen) > 1:
                time.sleep(random.uniform(0.15, 0.35) * _mw().client.pace_factor())
            entries = _mw().client.list_entries(int(scid), limit=50)
            if not entries:
                empty_cids.append(scid)
        except Exception as e:
            if _is_risk_error(e):
                logstream.warn("organize", f"清理空目录探测触发 115 风控，安全中止: {e}")
                break
            logstream.warn("organize", f"清理空目录 {scid} 失败（不影响整理结果）: {e}")
    if empty_cids and not transfer_gate.is_cancel_requested() and _mw().client.risk_cooldown_remaining() <= 0:
        try:
            _mw().client.delete_entries(empty_cids)
            return len(empty_cids)
        except Exception as e:
            logstream.warn("organize", f"批量清理 {len(empty_cids)} 个空目录失败（不影响整理结果）: {e}")
    return 0
