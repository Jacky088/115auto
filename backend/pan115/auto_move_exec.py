"""自动归档分流的扫描、目录级匹配与批量移动执行（从 auto_move 拆分的执行子模块）。"""
from __future__ import annotations

import re
import time

from ..core import logstream
from ..core.episode import parse as parse_episode
from .auto_move_utils import (
    _AUTO_MOVE_SCAN_MAX_DIRS,
    _CHINESE_CHAR_RE,
    _COMMON_TECH_SHORT_WORDS,
    _DIR_MATCH_MIN_SIZE,
    _GENERIC_LIBRARY_SKIP_FOLDERS,
    _MEDIA_EXTENSIONS,
    _SUBTITLE_EXTENSIONS,
    _has_extra_keyword,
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
    # 队列元素: (cid, 深度, 相对源目录路径, 紧邻父目录名, 顶级任务目录名, 顶级条目 id)
    # 顶级任务目录名供云下载目录模式按目录名匹配；顶级条目 id 供「转存分类联动」反查所属转存记录
    scan_queue: list[tuple[int, int, str, str, str, str]] = [(source_cid, 0, "", "", "", "")]
    visited_scan_cids: set[int] = set()
    scanned_subdirs = 0
    hit_dir_cap = False

    while scan_queue:
        cur_cid, cur_depth, cur_rel_folder, cur_folder_name, cur_top_name, cur_top_id = scan_queue.pop(0)
        if cur_cid in visited_scan_cids:
            continue
        visited_scan_cids.add(cur_cid)
        cur_limit = 2000 if cur_depth == 0 else 1000
        try:
            cur_entries = cached_list_entries(
                cur_cid,
                limit=cur_limit,
                sleep_sec=0.2 if cur_depth == 0 else 0.25,
            )
        except Exception as e:
            if cur_depth == 0 or _pan()._hits_risk_keyword(str(e).lower()):
                if _pan()._hits_risk_keyword(str(e).lower()):
                    _pan().note_115_error(str(e))
                raise
            logstream.warn("auto_move", f"跳过不可读子目录 {cur_folder_name or cur_cid}: {e}")
            continue

        if len(cur_entries) >= cur_limit:
            logstream.warn(
                "auto_move",
                f"源目录「{cur_rel_folder or '/'}」条目数达到扫描上限（{cur_limit}），可能存在未扫描到的文件",
            )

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
                    "_rel_folder": cur_rel_folder,
                    "_top_folder_name": cur_top_name,
                    "_top_id": cur_top_id or str(e.get("id") or ""),
                })
            elif cur_depth < effective_depth:
                if scanned_subdirs >= _pan()._AUTO_MOVE_SCAN_MAX_DIRS:
                    hit_dir_cap = True
                    continue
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
                next_rel = f"{cur_rel_folder}/{dname}" if cur_rel_folder else dname
                # 深度 1 的目录自己就是"顶级任务目录"；更深层继承顶级名与顶级条目 id
                scan_queue.append((sub_cid, cur_depth + 1, next_rel, dname,
                                   dname if cur_depth == 0 else cur_top_name,
                                   str(e["id"]) if cur_depth == 0 else cur_top_id))

    if hit_dir_cap:
        logstream.warn(
            "auto_move",
            f"子目录扫描数达到单规则上限（{_pan()._AUTO_MOVE_SCAN_MAX_DIRS}），其余深层子目录本轮跳过",
        )
    return candidate_files


def build_drama_targets(mode: str, target_cid: int, target_dir: str, kw: str,
                        cached_list_entries, allow_english: bool, fuzzy_t2s: bool) -> list[dict]:
    """构建剧目映射：总库智能分流模式列出目标总库一级子文件夹，精确匹配模式仅取目标目录本身。"""
    import os

    if mode == "library":
        # 总库智能分流模式：列出目标总库下的一级子文件夹构建剧目映射
        root_targets = cached_list_entries(target_cid, limit=2000, sleep_sec=0.2)
        if len(root_targets) >= 2000:
            logstream.warn("auto_move", f"总库「{target_dir}」一级目录达到扫描上限（2000），可能存在未纳管剧目")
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
            if not _CHINESE_CHAR_RE.search(sd_kw) and sd_norm_kw in _COMMON_TECH_SHORT_WORDS:
                continue
            try:
                sd_cid = int(str(sd["id"]))
            except (TypeError, ValueError):
                continue
            sd_cn = extract_chinese_subject(sd_kw)
            sd_norm_cn = normalize_title(sd_cn, fuzzy_t2s=fuzzy_t2s) if sd_cn else ""
            drama_targets.append({
                "cid": sd_cid,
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
    if len(norm_kw) < 2:
        raise ValueError(f"精确匹配关键词「{kw}」归一化后不足 2 个有效字符，拒绝执行以防误扫全目录")
    cn_subj = extract_chinese_subject(kw)
    norm_cn_subj = normalize_title(cn_subj, fuzzy_t2s=fuzzy_t2s) if cn_subj else ""
    return [{
        "cid": target_cid,
        "name": os.path.basename(target_dir.rstrip("/")),
        "kw": kw,
        "norm_kw": norm_kw,
        "norm_cn_kw": norm_cn_subj,
        "is_exact": True,
    }]


def match_drama_english_safe(dt: dict, stem_lower: str, norm_stem: str) -> bool:
    """对纯英文关键词施加词边界匹配（无论长度），防止 Rain 命中 Brain/Train、MKV 命中扩展名。"""
    kw_n = dt.get("norm_kw") or ""
    if len(kw_n) < 2:
        return False
    if not _CHINESE_CHAR_RE.search(dt.get("kw") or ""):
        if kw_n in _COMMON_TECH_SHORT_WORDS:
            return False
        raw_kw = re.sub(r"[\s.\-_]+", r"[\\s.\\-_]*", re.escape(str(dt.get("kw") or "").strip().lower()))
        if not raw_kw:
            return False
        return bool(re.search(rf"(?<![0-9a-z]){raw_kw}(?![0-9a-z])", stem_lower))
    return kw_n in norm_stem


def build_dir_match_context(candidate_files: list[dict], drama_targets: list[dict],
                            match_by_dir: bool, fuzzy_t2s: bool) -> dict:
    """云下载目录模式预计算：按顶级任务目录（优先 id）分组，剥广告括号后做目录级两级匹配。"""
    import os

    dir_ctx: dict[str, dict] = {}
    if not match_by_dir:
        return dir_ctx
    cn_sorted_targets = sorted(
        (dt for dt in drama_targets if dt.get("norm_cn_kw") and len(dt["norm_cn_kw"]) >= 2),
        key=lambda x: len(x["norm_cn_kw"]),
        reverse=True,
    )
    dir_groups: dict[str, tuple[str, list[dict]]] = {}
    for f in candidate_files:
        top_name = str(f.get("_top_folder_name") or "")
        if not top_name:
            continue
        gkey = str(f.get("_top_id") or top_name)
        if gkey not in dir_groups:
            dir_groups[gkey] = (top_name, [])
        dir_groups[gkey][1].append(f)
    for gkey, (top_name, group) in dir_groups.items():
        cleaned = _strip_ad_brackets(top_name)
        cleaned_lower = cleaned.lower()
        has_marker = parse_episode(cleaned)[1] is not None
        if not has_marker:
            # 仅对通过扩展名、非字幕、非花絮/广告体积过滤的正片文件检测集数标记
            for x in group:
                xn = str(x.get("name") or "")
                xext = os.path.splitext(xn)[1].lower()
                if xext not in _MEDIA_EXTENSIONS or xext in _SUBTITLE_EXTENSIONS:
                    continue
                xlow = xn.lower()
                if _has_extra_keyword(xlow) or re.search(r"www\.|http", xlow):
                    continue
                xsize = int(x.get("size", x.get("s", 0)) or 0)
                if 0 < xsize < _DIR_MATCH_MIN_SIZE:
                    continue
                if parse_episode(xn)[1] is not None:
                    has_marker = True
                    break
        dir_norm = normalize_title(cleaned, fuzzy_t2s=fuzzy_t2s)
        md = None
        matched_by_cn = False
        for dt in drama_targets:
            if match_drama_english_safe(dt, cleaned_lower, dir_norm):
                md = dt
                break
        if md is None:
            for dt in cn_sorted_targets:
                if dt["norm_cn_kw"] in dir_norm:
                    md = dt
                    matched_by_cn = True
                    break
        dir_ctx[gkey] = {"drama": md, "matched_by_cn": matched_by_cn, "has_marker": has_marker, "cleaned": cleaned}
    return dir_ctx


def format_dest_path(target_dir: str, drama_name: str, season_name: str, is_exact: bool = False) -> str:
    """拼接移动后的目标路径（精确模式 target_dir 已含末级剧名，不重复拼接）。"""
    base = (target_dir or "").rstrip("/")
    if not is_exact and drama_name:
        base = f"{base}/{drama_name}"
    if season_name:
        base = f"{base}/{season_name}"
    return base or "/"


def execute_move_batches(files_to_move: list[dict], target_dir: str, src_root: str,
                         *, moved_out: list | None = None,
                         entries_cache: dict | None = None,
                         is_exact: bool = False) -> tuple[int, list[str]]:
    """按目标目录分组分批执行 fs_move（每批最多 30 个），返回 (移动数, 样例文件名列表)。"""
    from ..core import transfer_gate
    from . import entries as pan_entries

    client = _pan()._get_client()
    by_dest: dict[int, list[dict]] = {}
    for item in files_to_move:
        by_dest.setdefault(item["dest_cid"], []).append(item)

    moved_count = 0
    sample_names: list[str] = []
    moved_ids_all: list[str] = []
    touched_cids: set[int] = set()

    try:
        for dest_cid, items in by_dest.items():
            for i in range(0, len(items), 30):
                if transfer_gate.is_cancel_requested(check_running=False):
                    logstream.warn("auto_move", "收到安全取消信号，已停止后续分批移动")
                    return moved_count, sample_names
                batch = items[i:i + 30]
                ids = [x["id"] for x in batch if x.get("id")]
                if not ids:
                    continue
                time.sleep(0.5 * _pan().pace_factor())
                try:
                    resp = _pan().pan_call(client.fs_move, ids, pid=dest_cid)
                    if resp is None or not hasattr(resp, "get") or not resp.get("state"):
                        err = str((resp.get("error") or resp.get("msg") or "") if hasattr(resp, "get") else "").strip()
                        errno = (resp.get("errno") or resp.get("errNo") or resp.get("code") or "") if hasattr(resp, "get") else ""
                        msg = f"{err} (errno={errno})".strip() if errno else (err or str(resp)[:200])
                        raise _pan().Pan115Error(f"移动文件被 115 拒绝: {msg}")
                    moved_count += len(ids)
                    moved_ids_all.extend(str(fid) for fid in ids)
                    touched_cids.add(int(dest_cid))
                    sample_names.extend([x["name"] for x in batch][:2])
                    _pan().note_115_ok()
                    # 移动成功才落明细：供上层写整理账本（撤销依据），失败批次不产生记录
                    if moved_out is not None:
                        for x in batch:
                            from_folder = str(x.get("from_folder") or "").strip("/")
                            season_name = str(x.get("season_name") or "")
                            item_exact = bool(x.get("is_exact", is_exact))
                            moved_out.append({
                                "id": x["id"],
                                "name": x["name"],
                                "from_cid": x["parent_cid"],
                                "from_path": f"{src_root}/{from_folder}" if from_folder else (src_root or "/"),
                                "dest_cid": x["dest_cid"],
                                "dest_path": format_dest_path(target_dir, str(x["drama_name"]), season_name, item_exact),
                                "drama": x["drama_name"],
                                "season": season_name,
                                "size": int(x.get("size") or 0),
                            })
                    if entries_cache is not None:
                        entries_cache.pop(dest_cid, None)
                        for x in batch:
                            if x.get("parent_cid") is not None:
                                pcid = int(x["parent_cid"])
                                entries_cache.pop(pcid, None)
                                touched_cids.add(pcid)
                except Exception as e:
                    # 请求可能已在 115 服务端生效但客户端超时，主动失效相关目录缓存防后续规则读到脏状态
                    if entries_cache is not None:
                        entries_cache.pop(dest_cid, None)
                        for x in batch:
                            if x.get("parent_cid") is not None:
                                try:
                                    entries_cache.pop(int(x["parent_cid"]), None)
                                except (TypeError, ValueError):
                                    pass
                    _pan().note_115_error(str(e))
                    raise
    finally:
        if moved_ids_all:
            pan_entries._clear_all_file_caches()
            pan_entries._touch_scan_index(moved_ids_all)
            if touched_cids:
                try:
                    from ..worker import scan_index
                    scan_index.mark_dirty_for_cids(list(touched_cids))
                except Exception:
                    pass

    return moved_count, sample_names


__all__ = [
    "_AUTO_MOVE_SCAN_MAX_DIRS",
    "build_dir_match_context",
    "execute_move_batches",
    "format_dest_path",
    "scan_candidate_files",
]
