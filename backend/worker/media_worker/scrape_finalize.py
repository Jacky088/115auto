"""媒体刮削落盘与本地元数据生成子模块。"""
from __future__ import annotations

import asyncio
import json
import os
import time

from ... import database as db
from ...core import logstream
from ...core.executors import run_ext_thread
from ...core.media_parser import ParsedMedia, format_media_target
from ...core.tmdb_scraper import (
    compute_local_meta_dir,
    remap_absolute_episode,
    save_local_metadata,
)
from .common import (
    _RiskCircuitBreak,
    _check_not_cancelled,
    _interruptible_batch_rest,
    _is_risk_error,
    _pacing_sleep,
)


def _mw():
    """延迟获取 media_worker 包门面，避免循环导入并保证测试 patch 透明生效。"""
    from .. import media_worker
    return media_worker


async def _finalize_scraped_task(
    task_row: dict,
    cand_detail: dict,
    kind: str,
    settings: dict,
    batch_id: str,
    api_key: str,
    caches: tuple[dict, dict, dict, list],
) -> dict:
    """将已确认 TMDB 身份的单个（或按剧聚合的多集）任务执行 115 规范落盘 + 本地写 `.nfo` / 下载海报（零 115 上传）。"""
    dest_root_cache, subdir_cache, dir_entries_cache, moved_parent_cids = caches
    parsed_dict = json.loads(task_row.get("parsed_json") or "{}")
    pm = ParsedMedia(**{k: v for k, v in parsed_dict.items() if k in ParsedMedia.__dataclass_fields__})

    tmdb_id = int(cand_detail["id"])
    title = str(cand_detail.get("name") or cand_detail.get("title") or task_row.get("selected_title") or pm.title or "").strip()
    date_str = str(cand_detail.get("first_air_date") or cand_detail.get("release_date") or "").strip()
    year = date_str[:4] if len(date_str) >= 4 else str(task_row.get("selected_year") or pm.year or "")

    # 回查 rule 取 dest_root 与配对字幕信息
    rule = await asyncio.to_thread(db.query, "SELECT * FROM media_rules WHERE id=?", (task_row.get("rule_id") or 0,), one=True)
    dest_root = "/" + str((rule["target_dir"] if rule and rule["target_dir"] else task_row["source_dir"])).strip("/")

    tmdb_meta = {"tmdb_id": tmdb_id, "title": title, "year": year, "media_type": kind}

    grouped_snaps = parsed_dict.get("_grouped_items") or []
    if grouped_snaps:
        work_items = grouped_snaps
    else:
        fallback_snap = parsed_dict.get("_item_snapshot") or {
            "file_id": task_row["file_id"],
            "parent_cid": parsed_dict.get("_parent_cid") or task_row["source_cid"],
            "source_cid": task_row["source_cid"],
            "source_dir": task_row["source_dir"],
            "dest_root": dest_root,
            "orig_name": task_row["orig_name"],
            "orig_path": task_row["orig_path"],
            "size": int(parsed_dict.get("_size") or 0),
            "sha1": str(parsed_dict.get("_sha1") or ""),
            "pick_code": str(parsed_dict.get("_pick_code") or ""),
            "is_bdmv": bool(pm.is_bdmv),
            "subtitles": parsed_dict.get("_subtitles") or [],
            "parsed": parsed_dict,
        }
        work_items = [fallback_snap]

    season_nums: set[int] = set()
    ep_items: list[tuple[int, int, str]] = []
    first_show_folder = ""
    last_placement: dict = {"status": "done", "dest_path": "", "dest_name": "", "reason": ""}
    first_ok_placement: dict | None = None
    placed_paths: list[str] = []
    placed_strm_items: list[dict] = []
    replaced_file_ids: list[str] = []
    subtitles_moved = 0
    ok_cnt = 0
    ep_skip_cnt = 0
    ep_fail_cnt = 0
    consec_ep_risk = 0
    ep_write_ops = 0
    in_place_cnt = 0
    last_err = ""

    for g_idx, g_snap in enumerate(work_items):
        _check_not_cancelled()
        g_pdict = g_snap.get("parsed") if isinstance(g_snap.get("parsed"), dict) else parsed_dict
        g_pm = ParsedMedia(**{k: v for k, v in g_pdict.items() if k in ParsedMedia.__dataclass_fields__})
        if kind == "tv" and g_pm.episode is not None:
            mapped_s, mapped_e, mapped_end = remap_absolute_episode(
                g_pm.season, g_pm.episode, g_pm.episode_end, cand_detail
            )
            base_s = 1 if g_pm.season is None else g_pm.season
            if (mapped_s, mapped_e, mapped_end) != (base_s, g_pm.episode, g_pm.episode_end):
                g_pm = ParsedMedia(**{**g_pm.__dict__, "season": mapped_s, "episode": mapped_e, "episode_end": mapped_end})

        rel_dir, target_name = format_media_target(g_pm, settings, tmdb_meta=tmdb_meta)
        if not first_show_folder:
            first_show_folder = rel_dir.split("/")[0] if "/" in rel_dir else rel_dir

        item_payload = dict(g_snap)
        item_payload.setdefault("source_cid", task_row["source_cid"])
        item_payload.setdefault("source_dir", task_row["source_dir"])
        item_payload.setdefault("parent_cid", parsed_dict.get("_parent_cid") or task_row["source_cid"])
        item_payload.setdefault("size", int(parsed_dict.get("_size") or 0))
        item_payload.setdefault("sha1", str(parsed_dict.get("_sha1") or ""))
        item_payload.setdefault("pick_code", str(parsed_dict.get("_pick_code") or ""))
        item_payload.setdefault("is_bdmv", bool(g_pm.is_bdmv))
        item_payload.setdefault("subtitles", [])
        item_payload["parsed"] = g_pm
        item_payload["dest_root"] = dest_root

        try:
            placement = await _mw().client.run_pan_thread(
                _mw()._apply_media_placement_sync,
                item_payload, rel_dir, target_name, settings, batch_id, int(task_row["id"]), tmdb_id,
                dest_root_cache, subdir_cache, dir_entries_cache, moved_parent_cids,
            )
        except Exception as ge:
            if len(work_items) == 1:
                raise
            ep_fail_cnt += 1
            last_err = str(ge)
            logstream.warn("scrape", f"剧集分组落盘失败 {g_snap.get('orig_name', '')}: {ge}")
            if _is_risk_error(ge):
                consec_ep_risk += 1
                if consec_ep_risk >= 2:
                    if ok_cnt > 0:
                        # 已有前几集落盘成功时，保留已选 TMDB 身份，方便后续点击「重试」续跑剩余集
                        await asyncio.to_thread(
                            db.execute,
                            "UPDATE media_tasks SET selected_tmdb_id=?, selected_kind=?, selected_title=?, "
                            "selected_year=?, target_path=?, target_name=?, error=?, updated_at=? WHERE id=?",
                            (
                                tmdb_id, kind, title, year,
                                rep_place_now["dest_path"] if (rep_place_now := first_ok_placement or last_placement) else "",
                                f"{rep_place_now['dest_name']} 等{ok_cnt}集" if rep_place_now else "",
                                f"已落盘 {ok_cnt}/{len(work_items)} 集后触发 115 风控熔断，可稍后点击重试继续",
                                time.time(), task_row["id"],
                            ),
                        )
                    logstream.error("scrape", "🚨 刮削批量落盘连续触发 2 次 115 风控拦截，已立即安全熔断并恢复主程序队列！")
                    raise _RiskCircuitBreak("连续触发 115 风控限制，刮削落盘已安全熔断")
            else:
                consec_ep_risk = 0
            continue

        consec_ep_risk = 0
        last_placement = placement
        if first_ok_placement is None:
            first_ok_placement = placement
        if placement.get("replaced_file_id"):
            replaced_file_ids.append(str(placement["replaced_file_id"]))
        if placement.get("dest_path"):
            dp = str(placement["dest_path"]).rstrip("/")
            if dp and dp not in placed_paths:
                placed_paths.append(dp)
        subtitles_moved += int(placement.get("subtitles_moved") or 0)
        if placement.get("status") == "done":
            ok_cnt += 1
            ep_write_ops += 1
        elif placement.get("in_place"):
            ok_cnt += 1
            in_place_cnt += 1
        else:
            ep_skip_cnt += 1

        if kind == "tv":
            season_num = 0 if g_pm.is_special else (g_pm.season if g_pm.season is not None else 1)
            season_nums.add(season_num)
            if g_pm.episode is not None:
                ep_stem = os.path.splitext(placement.get("dest_name") or target_name)[0]
                ep_items.append((season_num, g_pm.episode, ep_stem))
        else:
            season_num = None

        if (placement.get("status") == "done" or placement.get("in_place")) and placement.get("dest_path") and not g_pm.is_bdmv:
            dname = placement.get("dest_name") or target_name
            placed_strm_items.append({
                "task_id": int(task_row["id"]),
                "file_id": str(item_payload.get("file_id") or ""),
                "pick_code": str(item_payload.get("pick_code") or ""),
                "sha1": str(item_payload.get("sha1") or ""),
                "size": int(item_payload.get("size") or 0),
                "dest_path": str(placement.get("dest_path") or ""),
                "dest_name": dname,
                "season": season_num,
                "ep_stem": os.path.splitext(dname)[0],
                "title": title,
                "subtitles": list(item_payload.get("subtitles") or []),
            })

        if g_idx + 1 < len(work_items) and placement.get("status") == "done":
            await _pacing_sleep(settings)
            await _interruptible_batch_rest(settings, ep_write_ops, "scrape")

    if len(work_items) > 1 and ok_cnt == 0 and ep_fail_cnt > 0:
        raise RuntimeError(last_err or "同剧分组落盘全部失败")

    rep_place = first_ok_placement or last_placement
    conflict_skipped_all = (ep_write_ops == 0 and in_place_cnt == 0 and rep_place.get("status") == "skipped")
    # 本地生成 .nfo 与下载海报（零 115 上传请求；仅对已移动或已在规范位置的影片落盘元数据）
    local_dir_str = ""
    has_nfo = False
    has_poster = False
    has_strm = False
    strm_auto_on = bool(settings.get("media_strm_enabled") and settings.get("media_strm_auto_on_scrape", False))
    if not conflict_skipped_all and (settings.get("media_scrape_write_local_nfo", True) or settings.get("media_scrape_download_poster", True) or strm_auto_on):
        if not first_show_folder:
            rel0, _ = format_media_target(pm, settings, tmdb_meta=tmdb_meta)
            first_show_folder = rel0.split("/")[0] if "/" in rel0 else rel0
        meta_dir = compute_local_meta_dir(first_show_folder, str(settings.get("media_local_meta_dir") or ""))
        meta_res = await run_ext_thread(
            save_local_metadata,
            meta_dir, cand_detail, kind,
            season_nums=sorted(season_nums) if kind == "tv" and season_nums else ([1] if kind == "tv" else None),
            episode_items=ep_items,
            api_key=api_key,
            write_nfo=bool(settings.get("media_scrape_write_local_nfo", True)),
            download_poster=bool(settings.get("media_scrape_download_poster", True)),
        )
        local_dir_str = meta_res.get("meta_dir", "")
        saved_meta_files = list(meta_res.get("files") or [])
        has_nfo = any(str(p).lower().endswith(".nfo") for p in saved_meta_files)
        has_poster = bool(meta_res.get("poster_local")) or any(
            str(p).lower().endswith((".jpg", ".jpeg", ".png")) for p in saved_meta_files
        )
        if strm_auto_on and placed_strm_items:
            from . import strm
            strm_prereq_err = await asyncio.to_thread(strm.check_strm_prerequisites, settings)
            if strm_prereq_err:
                logstream.warn(
                    "strm",
                    f"刮削联动写入 .strm 已跳过（前置条件未满足）：{strm_prereq_err}",
                    account_id=task_row.get("account_id"),
                )
            else:
                written_strms = await asyncio.to_thread(strm.write_strm_files, meta_dir, kind, placed_strm_items, settings)
                has_strm = bool(written_strms)
                if not local_dir_str:
                    local_dir_str = str(meta_dir)

    if replaced_file_ids:
        from . import meta_gc
        keep_stems: set[str] = {stem for _, _, stem in ep_items if stem}
        for si in placed_strm_items:
            st = str(si.get("ep_stem") or "").strip()
            if st:
                keep_stems.add(st)
        new_ep_stems = keep_stems or None
        for rfid in replaced_file_ids:
            await asyncio.to_thread(
                meta_gc.cleanup_replaced_media_task,
                rfid,
                local_dir_str,
                new_ep_stems,
                account_id=task_row.get("account_id"),
            )

    now = time.time()
    final_status = "skipped" if conflict_skipped_all else (
        "done" if rep_place["status"] in ("done", "skipped") else rep_place["status"]
    )
    dest_name_disp = rep_place["dest_name"]
    reason_disp = rep_place.get("reason", "")
    if len(work_items) > 1:
        if ok_cnt > 0:
            dest_name_disp = f"{rep_place['dest_name']} 等{ok_cnt}集"
        if ep_fail_cnt > 0 or ep_skip_cnt > 0:
            parts = [f"落盘成功 {ok_cnt} 集"]
            if ep_skip_cnt > 0:
                parts.append(f"跳过 {ep_skip_cnt} 集")
            if ep_fail_cnt > 0:
                parts.append(f"失败 {ep_fail_cnt} 集")
            reason_disp = f"共 {len(work_items)} 集：" + "，".join(parts)
        elif not reason_disp:
            reason_disp = f"同剧合并落盘共 {ok_cnt} 集"

    await asyncio.to_thread(
        db.execute,
        "UPDATE media_tasks SET status=?, media_type=?, target_path=?, target_name=?, selected_tmdb_id=?, "
        "selected_kind=?, selected_title=?, selected_year=?, local_meta_dir=?, error=?, updated_at=?, finished_at=? WHERE id=?",
        (
            final_status, kind, rep_place["dest_path"], dest_name_disp, tmdb_id, kind,
            title, year, local_dir_str, reason_disp, now, now, task_row["id"],
        ),
    )
    return {
        "status": final_status,
        "dest_path": rep_place["dest_path"],
        "dest_paths": placed_paths,
        "dest_name": dest_name_disp,
        "local_meta_dir": local_dir_str,
        "title": title,
        "year": year,
        "tmdb_id": tmdb_id,
        "kind": kind,
        "ok_count": max(1, ok_cnt) if ok_cnt else 0,
        "subtitles_moved": subtitles_moved,
        "has_nfo": has_nfo,
        "has_poster": has_poster,
        "has_strm": has_strm,
        "is_bdmv": bool(pm.is_bdmv),
    }
