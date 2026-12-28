"""115 定时文件整理（自动归档匹配、标题归一化、季目录解析与同名歧义预检）。"""
import os
import re
import time

from .. import database as db
from ..core import logstream
from ..core.episode import TOTAL_EPS_RE, extract_episode_keys, parse as parse_episode, parse_season


def _pan():
    """延迟获取 client 模块引用，避免循环导入且保证测试 patch 透明生效。"""
    from . import client
    return client


from .auto_move_exec import (
    build_dir_match_context,
    build_drama_targets,
    execute_move_batches,
    format_dest_path,
    match_drama_english_safe,
    scan_candidate_files,
)


from .auto_move_utils import (
    _AD_BRACKET_RE,
    _AUTO_MOVE_SCAN_MAX_DIRS,
    _AUTO_MOVE_SKIP_SCAN_DIRS,
    _CHINESE_CHAR_RE,
    _CN_NUM_MAP,
    _DIR_MATCH_MIN_SIZE,
    _DUP_SUFFIX_RE,
    _EXTRA_KEYWORDS,
    _GENERIC_CN_TERMS,
    _has_extra_keyword,
    _GENERIC_LIBRARY_SKIP_FOLDERS,
    _MEDIA_EXTENSIONS,
    _ROMAN_NUMS,
    _SUBTITLE_EXTENSIONS,
    _should_skip_auto_move_dir,
    _strip_ad_brackets,
    collect_library_keyword_conflicts,
    extract_chinese_subject,
    extract_target_folder_name,
    normalize_title,
    parse_season_number,
    strip_duplicate_suffix,
)


def move_matched_files_for_rule(source_dir: str, target_dir: str,
                                keyword: str | None = None,
                                scan_subdirs: bool = True,
                                mode: str = "library",
                                season_folder: bool = True,
                                fuzzy_t2s: bool = True,
                                dedup_by_episode: bool | None = None,
                                max_depth: int = 2,
                                scan_cache: dict | None = None,
                                dry_run: bool = False,
                                moved_out: list | None = None,
                                rule_media_type: str = "auto",
                                ambiguous_kws: set | frozenset | None = None,
                                match_by_dir: bool = False,
                                allow_english: bool = False,
                                rule_category: str = "",
                                category_by_top_id: dict | None = None,
                                category_by_folder: dict | None = None,
                                exclude_categories: set | frozenset | None = None,
                                dir_match_root_files: bool = False,
                                skip_stats_out: dict | None = None,
                                include_ids: set[str] | None = None) -> tuple:
    """按映射规则排队移动满足条件的文件（做好 115 严格风控）：

    模式支持：
    - library（总库智能分流模式）：目标目录作为媒体总库（如 /电视剧），自动识别库内所有一级剧集子文件夹
      （如 折月亮 (2026)、繁花 (2023)），根据文件名智能归入对应剧目文件夹；若剧目下有季子目录（如 Season 1/第一季），
      且开启了 season_folder，自动分流入季目录。
    - exact（一对一精确匹配模式）：目标目录作为具体剧目目录（如 /电视剧/折月亮 (2026)），仅移动匹配此剧名的文件。
    仅接受以上两个值；规则的 "default" 由调用方（jobs.auto_move）归一化为全局模式后传入，
    其他未知值兜底按 library 处理。

    返回值按模式区分：
    - 正常模式（dry_run=False）：(移动数, 样例文件名列表)，与历史版本一致；
      若传入 moved_out 列表，成功移动的每个文件明细 dict 会追加其中
      （id/name/from_cid/from_path/dest_cid/dest_path/drama/season/size），供上层落整理账本；
      若传入 skip_stats_out dict，各层跳过计数会写入其中
      （ep=按季集防重 / movie=电影库守卫 / ambiguous=同名歧义 / junk=垃圾过滤 / dedup=同名同内容查重），
      供上层在完成通知中向用户解释「为什么有些文件没有动」。
    - dry_run=True：不做任何移动，返回 (计划数, 计划 dict)——dict 含
      items（与 moved_out 同结构的明细列表，另含 matched 命中词）/ skip_ep / skip_ep_samples /
      skip_movie / skip_ambiguous 及各自样例。
      注意 dry_run 仅使用 resolve_dir_cid() 只读解析目录，不做任何写操作。
      跳过统计中的防重计数为"若执行将会跳过"的预演结果。

    媒体类型守卫（rule_media_type）与同名歧义拦截（ambiguous_kws）：
    - rule_media_type='movie'：跳过一切带集数标识的文件（S01E01/E01/第1集/1话）——
      电影库不收剧集，重名场景下剧集留给 tv/auto 规则认领，与规则顺序无关
    - ambiguous_kws：跨规则同名预检得到的剧名关键词集合（出现在 ≥2 个总库的目录名）。
      命中这些关键词且**无集数标识**的裸文件名不自动处理（两库同名无法判别，留给用户手动判断）
    - 两者均默认关闭（'auto' / None），行为与历史版本一致

    转存分类联动（rule_category / category_by_top_id / exclude_categories）：
    - category_by_top_id：源目录顶层条目 id → 转存分类（来自成功转存记录的 dest_ids/category），
      文件按所属顶层条目反查分类，无记录/来源不明时为空；category_by_folder 为一级子目录名 → 分类
      （转存目录是规则源目录的直接子目录时兜底反查）；rule_category 仅认领分类一致的文件
      （不符或未知跳过，未知分类留在源目录防误归档；分类一致时视为已消歧，跳过 ambiguous_kws 拦截）；
      exclude_categories 为同源目录显式分类规则认领的分类，未限定规则自动避开（显式优先，与顺序无关）

    云下载目录模式（match_by_dir=True，配合规则上的 dir_match 开关）：
    中文标题只出现在「下载任务目录名」上、目录内文件多为纯英文名的场景。匹配对象从
    文件名换成任务子目录名（剥除含 www/http 的【…】广告括号段后做两级匹配），目录内
    文件继承目录的归属；集数标识取「文件名或目录名任一」。三重垃圾过滤防广告文件混入：
    文件名含 www./http、视频体积 < 10MB、扩展名白名单；源目录根部散落的文件默认不参与
    （dir_match_root_files=True 时根部单文件回落按文件名匹配）；字幕等非视频扩展不跟移
    （留给整理刮削配对）。仅推荐在云下载目录的规则上开启。

    防风控与安全原则：
    1. 只移动文件，文件夹绝不移动（is_dir == False），忽略 BDMV/花絮/字幕独立文件夹
    2. 文件名必须包含中文（_CHINESE_CHAR_RE.search(name)）
    3. 媒体扩展名白名单（_MEDIA_EXTENSIONS），过滤广告与非媒体文件
    4. 排除预告/花絮/sample 等非正片文件
    5. 源目录穿透默认最多 2 层（兼容 剧名/Season 目录），带总目录配额上限与周期缓存复用
    6. 分批 fs_move（每批最多 30 个），批次间休眠 0.5s * pace_factor()
    7. 支持按季集防重（同剧目标已存在同季同集视频时跳过）及同名/副本防撞
    8. 捕获 115 异常并检测风控关键词，一旦命中记录风控状态并抛出
    """
    if mode == "exact":
        kw = (keyword or extract_target_folder_name(target_dir)).strip()
        if not kw or len(normalize_title(kw, fuzzy_t2s=fuzzy_t2s)) < 2:
            raise ValueError(f"目标目录「{target_dir}」未包含有效文件夹名称或关键词归一化后不足 2 位，不予执行")

    norm_src = "/" + (source_dir or "").strip().strip("/")
    norm_dst = "/" + (target_dir or "").strip().strip("/")
    if norm_src == "/" or norm_dst == "/":
        raise ValueError(f"禁止将网盘根目录「/」作为源目录或目标目录（源：{source_dir}，目标：{target_dir}）")
    if norm_src == norm_dst or norm_dst.startswith(norm_src + "/") or norm_src.startswith(norm_dst + "/"):
        logstream.info("auto_move", f"源目录与目标目录存在相同或嵌套关系（{norm_src} ↔ {norm_dst}），跳过执行")
        if dry_run:
            return 0, {"items": []}
        return 0, []

    if dedup_by_episode is None:
        try:
            dedup_ep = bool(db.get_setting("auto_move_dedup_by_episode", True))
        except Exception:
            dedup_ep = True
    else:
        dedup_ep = bool(dedup_by_episode)

    # 跳过统计（提前初始化：统一出口 _result 在任何早退路径都要能带出计数）
    ep_skipped_cnt = 0
    ep_skipped_samples: list[str] = []
    movie_skip_cnt = 0
    movie_skip_samples: list[str] = []
    ambiguous_cnt = 0
    ambiguous_samples: list[str] = []
    plan_items: list[dict] = []
    dir_junk_cnt = 0
    dir_junk_samples: list[str] = []
    dedup_skip_cnt = 0
    cat_skip_cnt = 0
    cat_unknown_cnt = 0
    cat_other_cnt = 0
    cat_claimed_cnt = 0
    cat_skip_samples: list[str] = []

    def _result(count, items):
        """统一出口：dry_run 返回 (计划数, 统计 dict)，正常模式返回 (移动数, 样例名)。"""
        if skip_stats_out is not None:
            skip_stats_out.update({
                "ep": ep_skipped_cnt,
                "movie": movie_skip_cnt,
                "ambiguous": ambiguous_cnt,
                "junk": dir_junk_cnt,
                "dedup": dedup_skip_cnt,
                "category": cat_skip_cnt,
                "category_unknown": cat_unknown_cnt,
                "category_other": cat_other_cnt,
                "category_claimed": cat_claimed_cnt,
            })
        if dry_run:
            return count, {
                "items": plan_items,
                "skip_ep": ep_skipped_cnt,
                "skip_ep_samples": list(ep_skipped_samples)[:5],
                "skip_movie": movie_skip_cnt,
                "skip_movie_samples": list(movie_skip_samples)[:5],
                "skip_ambiguous": ambiguous_cnt,
                "skip_ambiguous_samples": list(ambiguous_samples)[:5],
                "skip_junk": dir_junk_cnt,
                "skip_junk_samples": list(dir_junk_samples)[:5],
                "skip_dedup": dedup_skip_cnt,
                "skip_category": cat_skip_cnt,
                "skip_category_unknown": cat_unknown_cnt,
                "skip_category_other": cat_other_cnt,
                "skip_category_claimed": cat_claimed_cnt,
                "skip_category_samples": list(cat_skip_samples)[:5],
            }
        return count, items

    if dry_run:
        target_cid = _pan().resolve_dir_cid(target_dir)
        source_cid = _pan().resolve_dir_cid(source_dir)
        if not source_cid or source_cid <= 0 or (mode == "library" and (not target_cid or target_cid <= 0)):
            return _result(0, [])
    else:
        target_cid = _pan().mkdirs(target_dir)
        if not target_cid or int(target_cid) <= 0:
            raise RuntimeError(f"无法获取或创建目标目录: {target_dir}")

        source_cid = _pan().resolve_dir_cid(source_dir)
        if not source_cid or int(source_cid) <= 0:
            logstream.warn("auto_move", f"源目录不存在或不可访问（不自动创建）: {source_dir}")
            return _result(0, [])

    if source_cid == target_cid:
        logstream.info("auto_move", f"源目录与目标目录 CID 相同（{target_cid}），无需移动")
        return _result(0, [])

    pace = _pan().pace_factor()
    entries_cache: dict = scan_cache.setdefault("dir_entries", {}) if scan_cache is not None else {}

    def cached_list_entries(cid: int, limit: int = 2000, sleep_sec: float = 0.0) -> list[dict]:
        if not cid or int(cid) <= 0:
            return []
        if cid in entries_cache:
            cached = entries_cache[cid]
            if isinstance(cached, tuple):
                c_lim, c_entries = cached
                if c_lim >= limit or len(c_entries) < c_lim:
                    return c_entries[:limit] if len(c_entries) > limit else c_entries
            elif isinstance(cached, list):
                return cached
        if sleep_sec > 0 and pace > 0:
            time.sleep(sleep_sec * pace)
        res = _pan().list_entries(cid, limit=limit)
        if scan_cache is not None:
            entries_cache[cid] = (limit, res)
        return res

    drama_targets = build_drama_targets(
        mode, target_cid, target_dir, kw if mode == "exact" else "", cached_list_entries, allow_english, fuzzy_t2s,
    )
    if not drama_targets:
        return _result(0, [])

    # 1. 受控 BFS 扫描源目录（默认最多穿透 2 层：源目录 -> 剧名目录 -> Season X，并设总目录请求配额防风控）
    candidate_files = scan_candidate_files(source_cid, scan_subdirs, max_depth, cached_list_entries)

    if not candidate_files:
        return _result(0, [])

    # 季子目录与目标文件查重缓存（原始文件名 + 剥离副本后缀规范名 + 按季集防重集合）
    drama_season_cache: dict[int, dict[int, int]] = {}
    drama_season_names: dict[int, dict[int, str]] = {}
    dest_file_cache: dict[int, set[str]] = {}
    dest_canon_cache: dict[int, set[str]] = {}
    dest_sha_cache: dict[int, set[str]] = {}
    dir_ep_cache: dict[tuple[int, str], set[tuple[int, int, str, str]]] = {}

    def _populate_dest_cache(cid: int) -> bool:
        try:
            dest_entries = cached_list_entries(cid, limit=2000)
            raw_names = {str(e.get("name") or "") for e in dest_entries if not e.get("is_dir") and e.get("name")}
            canon_names = {strip_duplicate_suffix(n)[0].lower() for n in raw_names}
            sha_set = {str(e.get("sha1") or "").upper() for e in dest_entries if not e.get("is_dir") and e.get("sha1")}
            dest_file_cache[cid] = {n.lower() for n in raw_names}
            dest_canon_cache[cid] = canon_names
            dest_sha_cache[cid] = sha_set
            return True
        except Exception as e:
            if _pan()._hits_risk_keyword(str(e).lower()):
                _pan().note_115_error(str(e))
                raise
            logstream.warn("auto_move", f"列举目标目录 {cid} 文件失败，暂跳过缓存: {e}")
            return False

    def get_dest_file_names(cid: int) -> tuple[set[str], set[str]]:
        if cid not in dest_file_cache:
            if not _populate_dest_cache(cid):
                return set(), set()
        return dest_file_cache[cid], dest_canon_cache[cid]

    def get_dest_sha1s(cid: int) -> set[str]:
        """目标目录已有文件的 sha1 集合（仅云下载目录模式使用，复用单次目录列表缓存）。"""
        if cid not in dest_sha_cache:
            if not _populate_dest_cache(cid):
                return set()
        return dest_sha_cache[cid]

    def get_dir_episode_keys(cid: int, folder_hint: str = "") -> set[tuple[int, int, str, str]]:
        ckey = (cid, folder_hint)
        if ckey not in dir_ep_cache:
            raw_names, _ = get_dest_file_names(cid)
            eps: set[tuple[int, int, str, str]] = set()
            for rname in raw_names:
                if _has_extra_keyword(rname):
                    continue
                for k in extract_episode_keys(rname, folder_hint=folder_hint):
                    eps.add(k)
            dir_ep_cache[ckey] = eps
        return dir_ep_cache[ckey]

    def get_season_subdirs(drama_cid: int) -> dict[int, int]:
        if drama_cid not in drama_season_cache:
            mapping: dict[int, int] = {}
            names_map: dict[int, str] = {}
            try:
                entries = cached_list_entries(drama_cid, limit=100, sleep_sec=0.2)
                for item in entries:
                    if item.get("is_dir"):
                        sname = item.get("name", "")
                        s_idx = parse_season_number(sname)
                        if s_idx is not None:
                            try:
                                s_cid = int(str(item["id"]))
                            except (TypeError, ValueError):
                                continue
                            if s_idx not in mapping:
                                mapping[s_idx] = s_cid
                                names_map[s_idx] = sname
            except Exception as e:
                if _pan()._hits_risk_keyword(str(e).lower()):
                    _pan().note_115_error(str(e))
                    raise
                logstream.warn("auto_move", f"列举剧集季目录 {drama_cid} 失败: {e}")
                return {}
            drama_season_cache[drama_cid] = mapping
            drama_season_names[drama_cid] = names_map
        return drama_season_cache[drama_cid]

    seen_ids: set[str] = set()
    # 聚类去重：开启按季集防重且为带集号的视频时按 (drama_cid, ep_keys) 聚类择优，否则按 (final_dest_cid, clean_name)
    candidates_by_group: dict[tuple, list[dict]] = {}

    # 云下载目录模式预计算：按顶级任务目录名分组，剥广告括号后做目录级两级匹配
    dir_ctx = build_dir_match_context(candidate_files, drama_targets, match_by_dir, fuzzy_t2s)
    cn_sorted_targets = sorted(
        (dt for dt in drama_targets if dt.get("norm_cn_kw") and len(dt["norm_cn_kw"]) >= 2),
        key=lambda x: len(x["norm_cn_kw"]),
        reverse=True,
    )

    for f in candidate_files:
        fid = str(f.get("id"))
        fname = f.get("name", "")
        if not fid or not fname or fid in seen_ids:
            continue
        # 云下载目录模式：身份由顶级任务目录名承载（目录未命中规则的目录直接整组跳过）；
        # 根部散落单文件默认跳过，开启 dir_match_root_files 后回落按文件名匹配
        dctx = None
        root_fallback = False
        if match_by_dir:
            top_name = str(f.get("_top_folder_name") or "")
            if not top_name and dir_match_root_files:
                root_fallback = True
            else:
                dctx_key = str(f.get("_top_id") or top_name)
                dctx = dir_ctx.get(dctx_key)
                if dctx is None or dctx["drama"] is None:
                    continue

        # 扩展名白名单校验
        ext = os.path.splitext(fname)[1].lower()
        if ext not in _MEDIA_EXTENSIONS:
            continue
        # 云下载目录模式：仅移动正片视频，不移动独立字幕文件
        if match_by_dir and ext in _SUBTITLE_EXTENSIONS:
            continue
        # 中文硬指标：默认必须含有汉字（纯数字、纯英文坚决不移动）；
        # 云下载目录（非根部回落）或开启 allow_english 后放开文件名中文要求
        if (not match_by_dir or root_fallback) and not allow_english and not _CHINESE_CHAR_RE.search(fname):
            continue
        # 预告/花絮非正片过滤（ASCII 关键词使用词边界，避免 extra 误伤 Extraction / Extraordinary）
        fname_lower = fname.lower()
        if _has_extra_keyword(fname_lower):
            continue

        # 转存分类联动：按文件所属顶层条目反查转存分类（一级子目录名兜底），做规则分类限定与显式规则优先隔离
        top_id = str(f.get("_top_id") or "")
        file_cat = (category_by_top_id or {}).get(top_id, "")
        if not file_cat and category_by_folder:
            file_cat = category_by_folder.get(str(f.get("_top_folder_name") or ""), "")
        cat_skip_reason = ""
        if rule_category and file_cat != rule_category:
            cat_skip_reason = "unknown" if not file_cat else "other"
        elif exclude_categories and file_cat in exclude_categories:
            cat_skip_reason = "claimed"
        if cat_skip_reason:
            cat_skip_cnt += 1
            if cat_skip_reason == "unknown":
                cat_unknown_cnt += 1
            elif cat_skip_reason == "other":
                cat_other_cnt += 1
            else:
                cat_claimed_cnt += 1
            if len(cat_skip_samples) < 5:
                cat_skip_samples.append(fname)
            continue

        # 媒体类型守卫 / 同名歧义判别都需要集数标识信息（按需解析，正则开销极低）
        ep_marker = False
        if rule_media_type == "movie" or ambiguous_kws or (match_by_dir and not root_fallback):
            ep_marker = parse_episode(fname)[1] is not None or bool(TOTAL_EPS_RE.search(fname))
            if match_by_dir and dctx and dctx["has_marker"]:
                ep_marker = True  # 文件名或任务目录名任一携带集数标识即视为剧集
        # 电影库规则：跳过一切带集数标识的文件（剧集交给 tv/auto 规则认领，与规则顺序无关）
        if rule_media_type == "movie" and ep_marker:
            movie_skip_cnt += 1
            if len(movie_skip_samples) < 5:
                movie_skip_samples.append(fname)
            continue
        # 云下载垃圾过滤：广告域名 / 微小体积（真媒体为 GB 级，防广告视频混入媒体库）
        if match_by_dir:
            fsize = int(f.get("size", f.get("s", 0)) or 0)
            if re.search(r"www\.|http", fname_lower) or 0 < fsize < _DIR_MATCH_MIN_SIZE:
                dir_junk_cnt += 1
                if len(dir_junk_samples) < 5:
                    dir_junk_samples.append(fname)
                continue

        # 软化标题比对（支持中英文混合双层匹配）；云下载模式直接继承目录级匹配结果
        matched_by_cn = False
        if match_by_dir and not root_fallback:
            matched_drama = dctx["drama"]
            matched_by_cn = bool(dctx.get("matched_by_cn"))
        else:
            fname_stem = os.path.splitext(fname)[0]
            stem_lower = fname_stem.lower()
            norm_name = normalize_title(fname_stem, fuzzy_t2s=fuzzy_t2s)
            matched_drama = None
            # 第一轮：优先精确匹配完整体关键词（纯英文无论长短均要求词边界）
            for dt in drama_targets:
                if match_drama_english_safe(dt, stem_lower, norm_name):
                    matched_drama = dt
                    break
            # 第二轮：若完整体未命中，按纯中文主体长度降序回落比对
            if not matched_drama:
                for dt in cn_sorted_targets:
                    if dt["norm_cn_kw"] in norm_name:
                        matched_drama = dt
                        matched_by_cn = True
                        break
        if not matched_drama:
            continue

        # 同名歧义拦截：命中的剧名关键词同时出现在 ≥2 个总库，且文件无集数标识
        # （如「斗罗大陆.mkv」在电影库和电视剧库都有同名目录）→ 不自动处理，留源目录交用户手动判断
        # 例外：规则限定分类与文件转存分类一致时，分类本身已完成消歧，不再拦截
        is_ambig = (
            matched_drama["norm_kw"] in ambiguous_kws
            or (matched_by_cn and matched_drama.get("norm_cn_kw") in ambiguous_kws)
        ) if ambiguous_kws else False
        if is_ambig and not ep_marker and not (rule_category and file_cat == rule_category):
            ambiguous_cnt += 1
            if len(ambiguous_samples) < 5:
                ambiguous_samples.append(fname)
            continue

        # 目标 cid 确定：若开启按季归档且剧目下有季子目录，按季落入季目录
        drama_cid = matched_drama["cid"]
        final_dest_cid = drama_cid
        seasons_map: dict[int, int] = {}
        season_name = ""
        if season_folder:
            s_num, ep_num, _ = parse_episode(fname)
            if s_num is None and ep_num is not None:
                s_num = parse_season(f.get("_parent_folder_name", ""))
                if s_num is None:
                    s_num = parse_season(f.get("_top_folder_name", ""))
                if s_num is None:
                    s_num = 1  # 电视剧单集默认第 1 季
            if s_num is not None:
                seasons_map = get_season_subdirs(drama_cid)
                if s_num in seasons_map:
                    final_dest_cid = seasons_map[s_num]
                    season_name = drama_season_names.get(drama_cid, {}).get(
                        s_num, f"Season {s_num}")

        # 若文件已经在目标目录，无需移动
        if f.get("_parent_cid") == final_dest_cid:
            continue

        # 剥离 (1)、(2)、（1）、（2）等重复转存后缀，提取基准规范名与副本编号
        clean_name, dup_idx = strip_duplicate_suffix(fname)

        # 目标目录文件名查重（大小写不敏感）：目标库已有原始文件或任一历史副本时跳过
        dest_raw_names, dest_canon_names = get_dest_file_names(final_dest_cid)
        if (fname_lower in dest_raw_names
                or clean_name.lower() in dest_raw_names
                or clean_name.lower() in dest_canon_names):
            dedup_skip_cnt += 1
            continue

        # 云下载目录模式内容级查重：目标库的同内容文件可能已被整理刮削按模板重命名，
        # 文件名对不上但 sha1 相同 → 同一部影片/同一集，跳过防止重复归档
        if match_by_dir:
            src_sha = str(f.get("sha1") or "").upper()
            if src_sha and src_sha in get_dest_sha1s(final_dest_cid):
                dedup_skip_cnt += 1
                continue

        # 按季集防重：外挂字幕不参与季集去重（避免被同集大体积视频淘汰），仅对视频生效
        is_sub_file = ext in _SUBTITLE_EXTENSIONS
        ep_folder_hint = f.get("_parent_folder_name", "") or f.get("_top_folder_name", "")
        ep_keys = extract_episode_keys(fname, folder_hint=ep_folder_hint) if (dedup_ep and not is_sub_file) else []
        if dedup_ep and ep_keys:
            existing_eps = set(get_dir_episode_keys(drama_cid, ""))
            if final_dest_cid != drama_cid:
                dest_s_hint = season_name or drama_season_names.get(drama_cid, {}).get(ep_keys[0][0], f"Season {ep_keys[0][0]}")
                existing_eps |= get_dir_episode_keys(final_dest_cid, dest_s_hint)
            elif season_folder:
                for ek_s in {k[0] for k in ep_keys}:
                    if ek_s in seasons_map:
                        s_hint = drama_season_names.get(drama_cid, {}).get(ek_s, f"Season {ek_s}")
                        existing_eps |= get_dir_episode_keys(seasons_map[ek_s], s_hint)
            if all(k in existing_eps for k in ep_keys):
                ep_skipped_cnt += 1
                if len(ep_skipped_samples) < 5:
                    ep_skipped_samples.append(fname)
                continue

        seen_ids.add(fid)
        if dedup_ep and ep_keys:
            group_key = ("ep", drama_cid, tuple(ep_keys))
        else:
            group_key = ("name", final_dest_cid, clean_name)

        candidates_by_group.setdefault(group_key, []).append({
            "id": fid,
            "name": fname,
            "clean_name": clean_name,
            "dup_idx": dup_idx,
            "size": int(f.get("size", f.get("s", 0)) or 0),
            "parent_cid": f.get("_parent_cid"),
            "from_folder": f.get("_rel_folder") or f.get("_parent_folder_name", ""),
            "dest_cid": final_dest_cid,
            "drama_cid": drama_cid,
            "drama_name": matched_drama["name"],
            "is_exact": bool(matched_drama.get("is_exact", mode == "exact")),
            "matched": matched_drama["kw"],
            "season_name": season_name if final_dest_cid != drama_cid else "",
            "ep_keys": ep_keys,
        })

    if not candidates_by_group:
        if ep_skipped_cnt > 0:
            logstream.info(
                "auto_move",
                f"按季集防重跳过 {ep_skipped_cnt} 个同季同集视频（目标已存在）：{'、'.join(ep_skipped_samples[:3])}",
            )
        return _result(0, [])

    # 择优提取：每组仅移动一份文件！
    # 优先级：dup_idx 升序（0 原版最优先，其次 (1)、(2)）；同编号时大文件优先（如 2160p 优于 1080p）
    # 范围集优先于单集遍历，防止先处理 S01E01 再处理 S01E01-E02 时两份均被移走
    files_to_move: list[dict] = []
    batch_eps_added: dict[int, set[tuple[int, int, str, str]]] = {}
    ordered_groups = sorted(
        candidates_by_group.items(),
        key=lambda kv: (-(len(kv[0][2]) if kv[0][0] == "ep" else 0), kv[0][0]),
    )
    for gkey, items in ordered_groups:
        # 两段式预览确认：先在组内过滤用户勾选 ID，避免预览后新增更大文件顶掉用户所选条目
        if include_ids is not None:
            items = [x for x in items if str(x["id"]) in include_ids]
            if not items:
                continue
        items.sort(key=lambda x: (x["dup_idx"], -x["size"]))
        best = items[0]
        if len(items) > 1 and gkey[0] == "ep":
            ep_skipped_cnt += len(items) - 1
            for extra_it in items[1:]:
                if len(ep_skipped_samples) < 5:
                    ep_skipped_samples.append(extra_it["name"])
        if gkey[0] == "ep" and best["ep_keys"]:
            d_added = batch_eps_added.setdefault(best["drama_cid"], set())
            if all(k in d_added for k in best["ep_keys"]):
                ep_skipped_cnt += 1
                if len(ep_skipped_samples) < 5:
                    ep_skipped_samples.append(best["name"])
                continue
            d_added.update(best["ep_keys"])
        files_to_move.append(best)
        dest_raw_names, dest_canon_names = get_dest_file_names(best["dest_cid"])
        dest_raw_names.add(best["name"].lower())
        dest_canon_names.add(best["clean_name"].lower())

    if ep_skipped_cnt > 0:
        logstream.info(
            "auto_move",
            f"按季集防重跳过 {ep_skipped_cnt} 个同季同集视频（目标或本批已存在）：{'、'.join(ep_skipped_samples[:3])}",
        )

    # 按目标目录分组移动（dry_run 在此返回计划，不做任何 115 写操作）
    src_root = (source_dir or "").rstrip("/")
    if not dry_run:
        if movie_skip_cnt > 0:
            logstream.info(
                "auto_move",
                f"电影库规则跳过 {movie_skip_cnt} 个带集数标识的文件（剧集交给剧集规则认领）："
                f"{'、'.join(movie_skip_samples[:3])}",
            )
        if ambiguous_cnt > 0:
            logstream.info(
                "auto_move",
                f"同名歧义跳过 {ambiguous_cnt} 个文件（多库同名且无集数标识，留源目录交用户手动判断）："
                f"{'、'.join(ambiguous_samples[:3])}",
            )
        if dir_junk_cnt > 0:
            logstream.info(
                "auto_move",
                f"云下载垃圾过滤跳过 {dir_junk_cnt} 个文件（广告域名/微小体积）："
                f"{'、'.join(dir_junk_samples[:3])}",
            )
        if cat_skip_cnt > 0:
            detail_parts = []
            if cat_unknown_cnt > 0:
                detail_parts.append(f"未知分类 {cat_unknown_cnt} 个（疑漏记落盘条目，可前往「记录查询 → 补全落盘记录」）")
            if cat_other_cnt > 0:
                detail_parts.append(f"其他分类 {cat_other_cnt} 个")
            if cat_claimed_cnt > 0:
                detail_parts.append(f"被同源分类规则认领 {cat_claimed_cnt} 个")
            detail_txt = "，".join(detail_parts) or "分类不符/未知或由同源目录的分类规则认领"
            logstream.info("auto_move", f"转存分类条件跳过 {cat_skip_cnt} 个文件（{detail_txt}）："
                          f"{'、'.join(cat_skip_samples[:3])}")
    if dry_run:
        plan_items = []
        for x in files_to_move:
            from_folder = str(x.get("from_folder") or "").strip("/")
            season_name = str(x.get("season_name") or "")
            plan_items.append({
                "id": x["id"],
                "name": x["name"],
                "from_cid": x["parent_cid"],
                "from_path": f"{src_root}/{from_folder}" if from_folder else (src_root or "/"),
                "dest_cid": x["dest_cid"],
                "dest_path": format_dest_path(target_dir, str(x["drama_name"]), season_name, bool(x.get("is_exact"))),
                "drama": x["drama_name"],
                "season": season_name,
                "matched": x.get("matched", ""),
                "size": int(x.get("size") or 0),
            })
        return _result(len(plan_items), [])

    moved_count, sample_names = execute_move_batches(
        files_to_move, target_dir, src_root,
        moved_out=moved_out, entries_cache=entries_cache, is_exact=(mode == "exact"),
    )

    return _result(moved_count, sample_names[:5])


__all__ = [
    "_AD_BRACKET_RE",
    "_AUTO_MOVE_SCAN_MAX_DIRS",
    "_AUTO_MOVE_SKIP_SCAN_DIRS",
    "_CHINESE_CHAR_RE",
    "_CN_NUM_MAP",
    "_DIR_MATCH_MIN_SIZE",
    "_DUP_SUFFIX_RE",
    "_EXTRA_KEYWORDS",
    "_GENERIC_CN_TERMS",
    "_GENERIC_LIBRARY_SKIP_FOLDERS",
    "_MEDIA_EXTENSIONS",
    "_ROMAN_NUMS",
    "_should_skip_auto_move_dir",
    "_strip_ad_brackets",
    "collect_library_keyword_conflicts",
    "extract_chinese_subject",
    "extract_target_folder_name",
    "move_matched_files_for_rule",
    "normalize_title",
    "parse_season_number",
    "strip_duplicate_suffix",
]

