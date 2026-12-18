"""自动归档分流的扫描、目录级匹配与批量移动执行（从 auto_move 拆分的执行子模块）。"""
from __future__ import annotations

import time

from ..core import logstream
from ..core.episode import parse as parse_episode
from .auto_move_utils import (
    _AUTO_MOVE_SCAN_MAX_DIRS,
    _CHINESE_CHAR_RE,
    _GENERIC_LIBRARY_SKIP_FOLDERS,
    _should_skip_auto_move_dir,
    _strip_ad_brackets,
    extract_chinese_subject,
    extract_target_folder_name,
    normalize_title,
    parse_season_number,
)


def _pan():
    """延迟获取 client 模块引用，避免循环导入且保证测试 patch 透明生效。"""
    from . import client
    return client


def scan_candidate_files(source_cid: int, scan_subdirs: bool, max_depth: int, cached_list_entries) -> list[dict]:
    """受控 BFS 扫描源目录（默认最多穿透 2 层：源目录 -> 剧名目录 -> Season X，并设总目录请求配额防风控）。"""
    effective_depth = 0 if not scan_subdirs else max(1, min(int(max_depth or 2), 3))
    candidate_files: list[dict] = []
    # 队列元素: (cid, 深度, 紧邻父目录名, 顶级任务目录名, 顶级条目 id)
    # 顶级任务目录名供云下载目录模式按目录名匹配；顶级条目 id 供「转存分类联动」反查所属转存记录
    scan_queue: list[tuple[int, int, str, str, str]] = [(source_cid, 0, "", "", "")]
    visited_scan_cids: set[int] = set()
    scanned_subdirs = 0

    while scan_queue:
        cur_cid, cur_depth, cur_folder_name, cur_top_name, cur_top_id = scan_queue.pop(0)
        if cur_cid in visited_scan_cids:
            continue
        visited_scan_cids.add(cur_cid)
        try:
            cur_entries = cached_list_entries(
                cur_cid,
                limit=2000 if cur_depth == 0 else 1000,
                sleep_sec=0.2 if cur_depth == 0 else 0.25,
            )
        except Exception as e:
            if cur_depth == 0 or _pan()._hits_risk_keyword(str(e).lower()):
                raise
            logstream.warn("auto_move", f"跳过不可读子目录 {cur_folder_name or cur_cid}: {e}")
            continue

        # BDMV / VIDEO_TS 原盘目录保护：不拆散枚举内部流文件
        if cur_depth > 0:
            dir_names_low = {
                str(x.get("name") or "").strip().lower()
                for x in cur_entries if x.get("is_dir")
            }
            if dir_names_low & {"bdmv", "certificate", "video_ts"}:
                continue

        for e in cur_entries:
            if not e.get("is_dir"):
                candidate_files.append({
                    **e,
                    "_parent_cid": cur_cid,
                    "_parent_folder_name": cur_folder_name,
                    "_top_folder_name": cur_top_name,
                    "_top_id": cur_top_id or str(e.get("id") or ""),
                })
            elif cur_depth < effective_depth and scanned_subdirs < _pan()._AUTO_MOVE_SCAN_MAX_DIRS:
                dname = str(e.get("name") or "").strip()
                if _should_skip_auto_move_dir(dname):
                    continue
                try:
                    sub_cid = int(str(e["id"]))
                except (TypeError, ValueError):
                    continue
                if sub_cid in visited_scan_cids:
                    continue
                scanned_subdirs += 1
                # 深度 1 的目录自己就是"顶级任务目录"；更深层继承顶级名与顶级条目 id
                scan_queue.append((sub_cid, cur_depth + 1, dname,
                                   dname if cur_depth == 0 else cur_top_name,
                                   str(e["id"]) if cur_depth == 0 else cur_top_id))

    return candidate_files


def build_drama_targets(mode: str, target_cid: int, target_dir: str, kw: str,
                        cached_list_entries, allow_english: bool, fuzzy_t2s: bool) -> list[dict]:
    """构建剧目映射：总库智能分流模式列出目标总库一级子文件夹，精确匹配模式仅取目标目录本身。"""
    import os

    if mode == "library":
        # 总库智能分流模式：列出目标总库下的一级子文件夹构建剧目映射
        root_targets = cached_list_entries(target_cid, limit=2000, sleep_sec=0.2)
        sub_dramas = [e for e in root_targets if e.get("is_dir")]
        drama_targets: list[dict] = []
        for sd in sub_dramas:
            sd_name = sd.get("name", "").strip()
            if not sd_name or sd_name.lower() in _GENERIC_LIBRARY_SKIP_FOLDERS:
                continue
            if parse_season_number(sd_name) is not None:
                continue  # 排除裸露的季目录
            if not allow_english and not _CHINESE_CHAR_RE.search(sd_name):
                continue  # 默认必须包含中文汉字；开启 allow_english 后允许英文剧集/电影目录
            sd_kw = extract_target_folder_name(sd_name)
            sd_norm_kw = normalize_title(sd_kw, fuzzy_t2s=fuzzy_t2s)
            if len(sd_norm_kw) < 2:
                continue  # 剧名关键词过短跳过，避免单字严重误匹配
            sd_cn = extract_chinese_subject(sd_kw)
            sd_norm_cn = normalize_title(sd_cn, fuzzy_t2s=fuzzy_t2s) if sd_cn else ""
            drama_targets.append({
                "cid": int(str(sd["id"])),
                "name": sd_name,
                "kw": sd_kw,
                "norm_kw": sd_norm_kw,
                "norm_cn_kw": sd_norm_cn,
            })
        # 按关键词长度降序排序，长剧名优先匹配（如「流浪地球2」优先于「流浪地球」）
        drama_targets.sort(key=lambda x: len(x["norm_kw"]), reverse=True)
        if not drama_targets:
            logstream.info("auto_move", f"总库「{target_dir}」下暂未发现包含中文的剧集子文件夹，跳过本次分流")
        return drama_targets

    # 一对一精确匹配模式
    norm_kw = normalize_title(kw, fuzzy_t2s=fuzzy_t2s)
    cn_subj = extract_chinese_subject(kw)
    norm_cn_subj = normalize_title(cn_subj, fuzzy_t2s=fuzzy_t2s) if cn_subj else ""
    return [{
        "cid": target_cid,
        "name": os.path.basename(target_dir.rstrip("/")),
        "kw": kw,
        "norm_kw": norm_kw,
        "norm_cn_kw": norm_cn_subj,
    }]


def build_dir_match_context(candidate_files: list[dict], drama_targets: list[dict],
                            match_by_dir: bool, fuzzy_t2s: bool) -> dict:
    """云下载目录模式预计算：按顶级任务目录名分组，剥广告括号后做目录级两级匹配。"""
    dir_ctx: dict[str, dict] = {}
    if not match_by_dir:
        return dir_ctx
    dir_groups: dict[str, list[dict]] = {}
    for f in candidate_files:
        top = str(f.get("_top_folder_name") or "")
        if top:
            dir_groups.setdefault(top, []).append(f)
    for top_name, group in dir_groups.items():
        cleaned = _strip_ad_brackets(top_name)
        has_marker = parse_episode(cleaned)[1] is not None
        if not has_marker:
            has_marker = any(
                parse_episode(str(x.get("name") or ""))[1] is not None for x in group)
        dir_norm = normalize_title(cleaned, fuzzy_t2s=fuzzy_t2s)
        md = None
        for dt in drama_targets:
            if dt["norm_kw"] in dir_norm:
                md = dt
                break
        if md is None:
            cn_subject = extract_chinese_subject(cleaned)
            if cn_subject:
                ncs = normalize_title(cn_subject, fuzzy_t2s=fuzzy_t2s)
                for dt in drama_targets:
                    if dt.get("norm_cn_kw") and len(dt["norm_cn_kw"]) >= 2 \
                            and dt["norm_cn_kw"] in ncs:
                        md = dt
                        break
        dir_ctx[top_name] = {"drama": md, "has_marker": has_marker, "cleaned": cleaned}
    return dir_ctx


def execute_move_batches(files_to_move: list[dict], target_dir: str, src_root: str,
                         *, moved_out: list | None = None,
                         entries_cache: dict | None = None) -> tuple[int, list[str]]:
    """按目标目录分组分批执行 fs_move（每批最多 30 个），返回 (移动数, 样例文件名列表)。"""
    client = _pan()._get_client()
    by_dest: dict[int, list[dict]] = {}
    for item in files_to_move:
        by_dest.setdefault(item["dest_cid"], []).append(item)

    moved_count = 0
    sample_names: list[str] = []

    for dest_cid, items in by_dest.items():
        for i in range(0, len(items), 30):
            batch = items[i:i + 30]
            ids = [x["id"] for x in batch if x.get("id")]
            if not ids:
                continue
            time.sleep(0.5 * _pan().pace_factor())
            try:
                resp = _pan().pan_call(client.fs_move, ids, pid=dest_cid)
                if not resp.get("state"):
                    err = str(resp.get("error") or resp.get("msg") or "").strip()
                    errno = resp.get("errno") or resp.get("errNo") or resp.get("code") or ""
                    msg = f"{err} (errno={errno})".strip() if errno else (err or str(resp)[:200])
                    raise _pan().Pan115Error(f"移动文件被 115 拒绝: {msg}")
                moved_count += len(ids)
                sample_names.extend([x["name"] for x in batch][:2])
                _pan().note_115_ok()
                # 移动成功才落明细：供上层写整理账本（撤销依据），失败批次不产生记录
                if moved_out is not None:
                    for x in batch:
                        from_folder = str(x.get("from_folder") or "")
                        season_name = str(x.get("season_name") or "")
                        moved_out.append({
                            "id": x["id"],
                            "name": x["name"],
                            "from_cid": x["parent_cid"],
                            "from_path": f"{src_root}/{from_folder}" if from_folder else (src_root or "/"),
                            "dest_cid": x["dest_cid"],
                            "dest_path": (target_dir or "").rstrip("/") + "/" + str(x["drama_name"])
                                         + (f"/{season_name}" if season_name else ""),
                            "drama": x["drama_name"],
                            "season": season_name,
                            "size": int(x.get("size") or 0),
                        })
                if entries_cache is not None:
                    entries_cache.pop(dest_cid, None)
                    for x in batch:
                        if x.get("parent_cid") is not None:
                            entries_cache.pop(int(x["parent_cid"]), None)
            except Exception as e:
                _pan().note_115_error(str(e))
                raise

    return moved_count, sample_names


__all__ = [
    "_AUTO_MOVE_SCAN_MAX_DIRS",
    "build_dir_match_context",
    "execute_move_batches",
    "scan_candidate_files",
]
