"""追剧向前补全：周播剧从中间集数开始追时（如首看即 E03），自动向前翻找
频道历史里同一剧集的早期分集（E01、E02）并补转存。

触发：用户显式发起（网页 /api/backfill/episodes 或 Bot /backfill）→ submit_backfill()
入队 → episode_backfill_loop() 向前翻页 https://t.me/s/<频道>?before=<消息ID>，
匹配「同剧且集数更早」的帖子，
正文经 resolver 解析链接后交给 pipeline.process_message（复用黑名单/分类/判重/限额），
任务带增量标记（increment=1）：已存过的集数自动跳过，不会重复转存。

链接失效的处理：同一集收集频道里能找到的全部候选链接逐个入队——
先成功的落盘，其余因增量比对自动跳过；全部无效则任务失败并注明原因，
之后分享方补发新链接时会照常走转存链路。

限制：仅支持网页轮询类型的频道（t.me/s 公开网页可翻页）；向前翻页有预算上限，
防止在超活跃频道里无限翻页；跨帖匹配要求集数标记格式一致（S01E52 / 第52集 / EP52）。
"""
import asyncio
import json
import re
import threading
import uuid

import httpx

from .. import database as db
from ..core import classifier, episode, logstream, pipeline, transfer_gate
from ..worker import jobs
from . import polling, resolver

_MAX_PAGES = 50       # 向前翻页预算（页），约覆盖上千条历史消息
_MAX_PAGES_CAP = 200  # 自适应/设置预算上限
_PAGE_SLEEP = 1.5     # 翻页间隔（秒），防限流

_queue: asyncio.Queue | None = None
_searched_min: dict[str, int] | None = None  # "账号|频道|剧名" → 已翻到的最早消息 ID
_searched_ceil: dict[str, int] | None = None  # "账号|频道|剧名" → 已搜索区间的右边界（上界消息 ID）
_PENDING_KEY = "backfill_pending"  # 待处理补全请求持久化（重启后重新入队）
_SEARCHED_KEY = "backfill_searched_min"  # 已搜索下界持久化（按账号隔离，重启不丢失）
_SEARCHED_CEIL_KEY = "backfill_searched_ceil"  # 已搜索上界持久化（避免上界未知时误跳过新历史）
_MAX_SEARCHED_ENTRIES = 1000
_persist_lock = threading.Lock()


def _searched_key(account_id, channel: str, base: str) -> str:
    aid = int(account_id) if account_id is not None else 0
    return f"{aid}|{channel}|{base}"


def _load_searched_dict(setting_key: str) -> dict[str, int]:
    try:
        raw = db.get_setting(setting_key, {}) or {}
        if isinstance(raw, str):
            raw = json.loads(raw)
        if not isinstance(raw, dict):
            return {}
        out: dict[str, int] = {}
        for k, v in raw.items():
            try:
                n = int(v)
            except (TypeError, ValueError):
                continue
            if n > 0:
                out[str(k)] = n
        return out
    except Exception as e:
        logstream.warn("backfill", f"读取补全已搜索范围失败（{setting_key}，按空记录处理）: {e}")
        return {}


def _load_searched_min() -> dict[str, int]:
    return _load_searched_dict(_SEARCHED_KEY)


def _get_searched_floor(account_id, channel: str, base: str) -> int:
    global _searched_min
    key = _searched_key(account_id, channel, base)
    with _persist_lock:
        if _searched_min is None:
            _searched_min = _load_searched_min()
        return int(_searched_min.get(key, 0))


def _get_searched_range(account_id, channel: str, base: str) -> tuple[int, int]:
    """返回 (floor, ceil)：只有当 before 落在已扫区间 [floor, ceil] 内时才可安全跳过。"""
    global _searched_min, _searched_ceil
    key = _searched_key(account_id, channel, base)
    with _persist_lock:
        if _searched_min is None:
            _searched_min = _load_searched_min()
        if _searched_ceil is None:
            _searched_ceil = _load_searched_dict(_SEARCHED_CEIL_KEY)
        return int(_searched_min.get(key, 0)), int(_searched_ceil.get(key, 0))


def _remember_searched_floor(account_id, channel: str, base: str,
                             message_id: int, floor: int) -> None:
    """记录已搜索到的最早消息 ID（按账号隔离并持久化，重启后仍可跳过已扫描历史）。

    同时维护对应上界（_searched_ceil）：仅在区间连续重叠时合并扩展，
    避免从更新的集数发起补全时误跳过中间尚未扫描的区间。
    """
    global _searched_min, _searched_ceil
    key = _searched_key(account_id, channel, base)
    floor_i = int(floor)
    ceil_i = int(message_id)
    with _persist_lock:
        if _searched_min is None:
            _searched_min = _load_searched_min()
        if _searched_ceil is None:
            _searched_ceil = _load_searched_dict(_SEARCHED_CEIL_KEY)
        prev_min = int(_searched_min.get(key, 0))
        prev_ceil = int(_searched_ceil.get(key, 0))
        new_min = min(prev_min, floor_i) if prev_min > 0 else floor_i
        # 仅当新旧区间重叠/相邻时扩展上界；否则保留能覆盖更宽区间的一段
        if prev_min > 0 and prev_ceil > 0:
            if floor_i <= prev_ceil and ceil_i >= prev_min:
                new_ceil = max(prev_ceil, ceil_i)
            elif (ceil_i - floor_i) >= (prev_ceil - prev_min):
                new_min, new_ceil = floor_i, ceil_i
            else:
                new_min, new_ceil = prev_min, prev_ceil
        else:
            new_ceil = ceil_i
        changed_min = _searched_min.get(key) != new_min
        changed_ceil = _searched_ceil.get(key) != new_ceil
        if not changed_min and not changed_ceil:
            return
        _searched_min[key] = new_min
        _searched_ceil[key] = new_ceil
        while len(_searched_min) > _MAX_SEARCHED_ENTRIES:
            old_k = next(iter(_searched_min))
            _searched_min.pop(old_k, None)
            _searched_ceil.pop(old_k, None)
        try:
            if changed_min:
                db.set_setting(_SEARCHED_KEY, dict(_searched_min))
            if changed_ceil:
                db.set_setting(_SEARCHED_CEIL_KEY, dict(_searched_ceil))
        except Exception as e:
            logstream.warn("backfill", f"保存补全已搜索范围失败（重启后可能重扫历史）: {e}")


def _page_budget(cur_ep: int) -> int:
    """向前翻页预算：默认 50 页，集数越多自动放宽（上限 200）；支持设置覆盖。"""
    try:
        override = int(db.get_setting("backfill_max_pages", 0) or 0)
    except (TypeError, ValueError):
        override = 0
    if 5 <= override <= _MAX_PAGES_CAP:
        return override
    return max(_MAX_PAGES, min(_MAX_PAGES_CAP, int(cur_ep or 0) * 2))


def _persist_add(req: dict) -> None:
    """补全请求落库：重启后不丢失用户显式发起的补全。"""
    try:
        with _persist_lock:
            pending = db.get_setting(_PENDING_KEY, []) or []
            pending.append(req)
            db.set_setting(_PENDING_KEY, pending)
    except Exception as e:
        # 只影响「重启后自动恢复」，当前请求仍会正常执行；记日志便于排查为何重启后丢失
        logstream.warn("backfill", f"补全请求持久化失败（重启后不会自动恢复）: {e}")


def _persist_done(req: dict) -> None:
    """从持久化里移除已完成的补全请求。

    按请求唯一 uid 删除：同一请求被重复提交（双击/重试）会产生两条同值记录，
    按值相等删除会把未处理的另一条一并删掉（重启后丢失）。旧版请求没有 uid，
    回退按值比较以兼容升级前的存量数据。"""
    try:
        with _persist_lock:
            pending = db.get_setting(_PENDING_KEY, []) or []
            uid = req.get("uid")
            if uid:
                pending = [p for p in pending if p.get("uid") != uid]
            else:
                pending = [p for p in pending if p != req]
            db.set_setting(_PENDING_KEY, pending)
    except Exception as e:
        logstream.warn("backfill", f"补全请求落库清理失败（重启后可能重复处理）: {e}")

_YEAR_PAREN = re.compile(r"[（(]\s*\d{4}\s*[）)]\s*")
_URL_RE = re.compile(r"https?://\S+|t\.me/\S+", re.IGNORECASE)
_YEAR_TOKEN = re.compile(r"(?<=[\.\s\-_（(【\[])(?:19|20)\d{2}(?=[\.\s\-_）)】\]]|$)")
_SEASON_MARK_RE = re.compile(
    r"(?<![0-9A-Za-z])[Ss]0*\d{1,2}(?![0-9A-Za-z])"
    r"|(?<![0-9A-Za-z])season[\s\.\-_]*0*\d{1,2}(?![0-9A-Za-z])"
    r"|第\s*[零一二三四五六七八九十百两\d]+\s*季",
    re.IGNORECASE,
)
# 发布规格/字幕组常见标记：同剧不同帖子写法不同，匹配剧名时剥离
_RELEASE_TAG_RE = re.compile(
    r"(?<![0-9A-Za-z])(?:"
    r"2160p|1080[pi]|720p|480p|4k|uhd|"
    r"web-?dl|webrip|blu-?ray|bdrip|bdmv|remux|hdtv|dvdrip|hdrip|"
    r"h\.?26[45]|x26[45]|hevc|avc|10bit|hdr10\+?|hdr|"
    r"aac|ac3|eac3|dts(?:-hd)?|flac|ddp\d?(?:\.\d)?|"
    r"中字|中英双字|中英字幕|双字|简繁字幕|简体字幕|繁体字幕|中文字幕|字幕|国语|粤语|双语"
    r")(?![0-9A-Za-z])",
    re.IGNORECASE,
)
_BASE_KEEP_RE = re.compile(r"[^0-9a-z\u4e00-\u9fff\u3040-\u30ff\uac00-\ud7af]")


def parse_episode(title: str) -> tuple[int | None, int | None]:
    """从标题解析 (季, 集)。识别不出返回 (None, None)。

    与转存通知/订阅追更共用 backend/core/episode.py 的解析口径，
    支持 S01E05、EP12、第5集、5集、第3期 等写法。
    """
    season, ep, _kind = episode.parse(title)
    return season, ep


def base_title(title: str) -> str:
    """去掉集数/季标记、年份与发布规格后的「剧名」（小写去标点归一化）。

    用于跨帖匹配同一剧集：同剧不同集、不同发布规格（2160p/1080p/WEB-DL/H265/中字）、
    合集标记（全39集）、年份括号（2026）与分隔符差异剥离后应完全一致。
    """
    t = _URL_RE.sub(" ", title or "")
    t = episode.strip_markers(t)
    t = _SEASON_MARK_RE.sub(" ", t)
    t = _RELEASE_TAG_RE.sub(" ", t)
    t = _YEAR_PAREN.sub(" ", t)
    t = _YEAR_TOKEN.sub(" ", t)
    t = t.strip(" 　-—_|·：:，,。.")
    return _BASE_KEEP_RE.sub("", t.lower())


def should_backfill(title: str):
    """成功任务是否需要向前补全。

    返回 (剧名, 季|None, 当前集)；集数未识别、或就是第 1 集（无需向前）时返回 None。
    """
    season, ep = parse_episode(title)
    if ep is None or ep <= 1:
        return None
    return base_title(title), season, ep


def _match_post_eps(text: str, base: str, cur_season: int | None, cur_ep: int) -> list[int]:
    """帖子是否属于同一剧集且包含早于当前集的集数。返回匹配到的早期集数列表（兼容范围集 S01E01-E04）。"""
    head = classifier.headline(text or "")
    if not head:
        return []
    head_norm = base_title(head)
    if not head_norm:
        return []
    if (
        head_norm != base
        and not re.search(
            r"(?<![0-9A-Za-z\u4e00-\u9fff])" + re.escape(base) + r"(?![0-9A-Za-z\u4e00-\u9fff])",
            head_norm,
        )
    ):
        return []
    season, ep_st, ep_ed, _kind = episode.parse_range(head)
    if ep_st is None:
        season, ep_st, ep_ed, _kind = episode.parse_range((text or "")[:200])
    if ep_st is None or ep_ed is None:
        return []
    # 第 1 季（S01）与未标注季号的帖子（如 第01集 / EP01）视为同一季互认；S02+ 仍严格要求季号一致防混季
    eff_cur_s = 1 if cur_season is None else cur_season
    eff_post_s = 1 if season is None else season
    if eff_cur_s != eff_post_s:
        return []
    end = min(ep_ed, cur_ep - 1)
    if end < ep_st or ep_st >= cur_ep:
        return []
    return list(range(ep_st, end + 1))


def _match_post(text: str, base: str, cur_season: int | None, cur_ep: int) -> int | None:
    """帖子是否属于同一剧集且集数早于当前集。返回其集数；不匹配返回 None。

    范围集（如 S01E01-E04）返回匹配到的最大早期集数；完整集合请调用 _match_post_eps。
    """
    eps = _match_post_eps(text, base, cur_season, cur_ep)
    return eps[-1] if eps else None


async def submit_backfill(channel: str, message_id: int, title: str,
                          base: str = "", season: int | None = None,
                          ep: int | None = None,
                          anchor_category: str = "", anchor_target: str = "",
                          account_id: int | None = None) -> dict:
    """用户显式发起向前补全（网页 /api/backfill/episodes 与 Bot /backfill 共用入口）。

    剧名/集数默认从锚点标题解析，解析不出时由调用方传入（网页弹窗可手动填写）。
    anchor_category/anchor_target 为锚点任务的分类与目标目录：补全的历史分集帖
    沿用它们，避免同剧不同帖分类漂移。返回摘要；无法确定时抛 ValueError。
    """
    global _queue
    from ..pan115 import manager as pan_mgr
    aid = pan_mgr.resolve_account_id(account_id)
    title = str(title or "")
    parsed_season, parsed_ep = parse_episode(title)
    season = season if season is not None else parsed_season
    ep = ep if ep is not None else parsed_ep
    base = str(base or "").strip()
    if not base:
        base = base_title(title)
    else:
        # 手动剧名与自动解析统一口径：剥离画质/字幕/年份等发布标记，
        # 兼容用户填写「斗罗大陆 4K」这类带规格后缀的关键词
        base = base_title(base) or re.sub(r"\s+", "", base)
    if not base:
        raise ValueError("无法从标题解析剧名，请手动填写剧名关键词后再发起补全")
    if ep is None:
        raise ValueError("无法从标题解析当前集数（如 S01E52 / 第52集），请手动指定后再发起补全")
    if ep <= 1:
        raise ValueError("当前已是第 1 集，没有更早的分集需要补全")
    channel = str(channel or "").strip().lstrip("@")
    if not channel or message_id <= 0:
        raise ValueError("缺少来源频道或消息锚点，无法向前翻页")
    ch = await asyncio.to_thread(
        db.query, "SELECT type FROM channels WHERE account_id=? AND name=? COLLATE NOCASE", (aid, channel), True,
    )
    if ch and ch["type"] != "polling":
        # 发起时就明确拒绝，避免"回执成功但永远没有结果"的假成功
        raise ValueError("该频道为 Userbot 接入，暂不支持向前补全（仅网页轮询频道可翻页查找）")
    base = re.sub(r"\s+", "", base)
    if _queue is None:
        _queue = asyncio.Queue()
    req = {"uid": uuid.uuid4().hex[:12], "account_id": aid, "channel": channel, "message_id": int(message_id),
           "title": title, "base": base, "season": season, "ep": int(ep),
           "anchor_category": str(anchor_category or ""),
           "anchor_target": str(anchor_target or "")}
    await asyncio.to_thread(_persist_add, req)
    await _queue.put(req)
    episodes = (f"S{season:02d} " if season is not None else "") + f"E01~E{ep - 1:02d}"
    return {"base": base, "ep": int(ep), "episodes": episodes, "channel": channel}


async def episode_backfill_loop():
    logstream.info("system", "追剧向前补全任务启动（等待网页/Bot 发起补全请求）")
    global _queue
    if _queue is None:
        _queue = asyncio.Queue()
    try:  # 重启恢复：上次未处理完的补全请求重新入队
        pending = await asyncio.to_thread(db.get_setting, _PENDING_KEY, []) or []
        for req in pending:
            await _queue.put(req)
        if pending:
            logstream.info("system", f"恢复 {len(pending)} 个待处理的向前补全请求")
    except Exception as e:
        logstream.warn("backfill", f"恢复补全队列失败（本轮从空队列开始）: {e}")
    while True:
        req = await _queue.get()
        from ..pan115 import manager as pan_mgr
        req_aid = int(req.get("account_id") or pan_mgr.default_account_id())
        try:
            with pan_mgr.account_scope(req_aid):
                # 门闸协同：处于整理排空或独占移动期时挂起等待，避免向排空中队列插入新任务
                await transfer_gate.wait_intake_allowed(account_id=req_aid)
                await _process_request(req)
        except Exception as e:
            with pan_mgr.account_scope(req_aid):
                logstream.error("backfill", f"追剧向前补全异常: {logstream.exc(e)}")
                try:
                    await asyncio.to_thread(
                        jobs.notify,
                        "❌ 追剧向前补全失败\n\n"
                        f"📺 《{req.get('base') or req.get('title') or ''}》\n"
                        f"⚠️ {str(e)[:200]}")
                except Exception:
                    pass
        finally:
            await asyncio.to_thread(_persist_done, req)


async def _process_request(req: dict) -> None:
    account_id = req.get("account_id")
    channel = req["channel"]
    message_id = req["message_id"]
    base = base_title(req.get("base") or "") or re.sub(r"\s+", "", str(req.get("base") or ""))
    cur_season = req["season"]
    cur_ep = req["ep"]
    anchor = ({"category": req["anchor_category"], "target_dir": req["anchor_target"]}
              if req.get("anchor_category") or req.get("anchor_target") else None)

    # Userbot 接入的频道不可翻页（t.me/s 仅公开频道）；发起时已在 submit 校验，此处兜底
    if account_id is not None:
        acc_row = await asyncio.to_thread(db.get_account, int(account_id))
        if not acc_row or not acc_row.get("enabled"):
            logstream.info("backfill", f"向前补全跳过：工作区 #{account_id} 已禁用或不存在", account_id=account_id)
            return
        ch = await asyncio.to_thread(
            db.query, "SELECT type FROM channels WHERE account_id=? AND name=? COLLATE NOCASE", (int(account_id), channel), True)
    else:
        ch = await asyncio.to_thread(db.query, "SELECT type FROM channels WHERE name=? COLLATE NOCASE", (channel,), True)
    if ch is None:
        logstream.info("backfill", f"向前补全跳过：频道 @{channel} 不在监控列表中（可能已删除）")
        await asyncio.to_thread(
            jobs.notify,
            "❌ 追剧向前补全未执行\n\n"
            f"📺 《{base}》当前已转存第 {cur_ep} 集\n"
            f"⚠️ 来源频道 @{channel} 已不在监控列表中（可能已删除），无法向前翻页查找")
        return
    if ch["type"] != "polling":
        logstream.info("backfill", f"向前补全跳过：频道 @{channel} 非网页轮询接入（暂不支持向前翻页）")
        await asyncio.to_thread(
            jobs.notify,
            "❌ 追剧向前补全未执行\n\n"
            f"📺 《{base}》当前已转存第 {cur_ep} 集\n"
            f"⚠️ 来源频道 @{channel} 为 Userbot 接入，暂不支持向前翻页查找（仅网页轮询频道可补全）")
        return

    budget = _page_budget(cur_ep)
    searched_floor, searched_ceil = await asyncio.to_thread(_get_searched_range, account_id, channel, base)
    logstream.info("backfill",
                   f"[{channel}] 《{base}》当前已转存第 {cur_ep} 集，向前翻找早期分集"
                   f"（E01~E{cur_ep - 1:02d}，预算 {budget} 页）")

    found: dict[int, list[dict]] = {}  # 集数 → 候选帖子（含全部链接，逐个尝试）
    before = message_id
    pages = 0
    aborted = False  # 翻页异常中断：本轮不推进已搜索范围（下次可重搜这段历史）
    abort_reason = ""
    lowest_visited = message_id  # 本轮实际翻到的最早位置（含空页与找齐提前停止的场景）
    async with httpx.AsyncClient(
        proxy=polling._proxy(),
        follow_redirects=True,
        headers={"User-Agent": "Mozilla/5.0"},
    ) as client:
        while pages < budget:
            if before <= 1:
                break
            try:
                resp = await client.get(f"https://t.me/s/{channel}",
                                        params={"before": before}, timeout=20)
            except Exception as e:
                logstream.warn("backfill", f"[{channel}] 向前翻页失败（停止本轮）: {e}")
                aborted = True
                abort_reason = f"翻页请求失败（{str(e)[:80]}）"
                break
            if resp.status_code != 200:
                logstream.warn("backfill", f"[{channel}] 向前翻页 HTTP {resp.status_code}（停止本轮）")
                aborted = True
                abort_reason = f"频道历史翻页返回 HTTP {resp.status_code}"
                break
            posts = await asyncio.to_thread(polling.parse_page, resp.text)
            if not posts:
                lowest_visited = min(lowest_visited, before)  # 空页也算翻到该位置（已到频道最早消息）
                break  # 已到频道最早消息
            ids = [m["id"] for m in posts]
            if max(ids) >= before:
                # 防御：服务端偶尔忽略 before 参数。不推进已搜索范围，避免死循环
                logstream.warn("backfill", f"[{channel}] 分页参数异常（before={before} 未生效），本轮终止")
                aborted = True
                abort_reason = "频道分页参数异常（before 未生效）"
                break
            pages += 1
            lowest_visited = min(lowest_visited, min(ids))
            for p in posts:
                if p["id"] >= message_id:
                    continue
                matched_eps = _match_post_eps(p["text"] or "", base, cur_season, cur_ep)
                for epn in matched_eps:
                    found.setdefault(epn, []).append(p)
            # 更早的每一集都找到了候选 → 无需继续翻
            if all(epn in found for epn in range(1, cur_ep)):
                break
            next_before = min(ids)
            # 仅当当前位置位于已搜索区间 [searched_floor, searched_ceil] 内时才跳过已扫段，
            # 防止从更新的消息 ID 发起补全时误跳过中间尚未扫描的新历史
            if (searched_floor > 0 and searched_ceil > 0
                    and before <= searched_ceil and next_before > searched_floor):
                next_before = searched_floor
            before = next_before
            await asyncio.sleep(_PAGE_SLEEP)

    # 只有自然结束（预算用尽/翻到频道头部/集数找齐）才推进已搜索范围：
    # 异常中断的历史段保持"未搜索"，之后再次发起补全时会重搜，不留下永久盲区。
    # 记录本轮实际翻到的最早位置而非"最早命中的帖 id"——否则早期因集数不匹配被
    # 跳过的分集帖会落在已搜索范围之外，再次发起补全时永久漏补
    if not aborted:
        await asyncio.to_thread(_remember_searched_floor, account_id, channel, base,
                                message_id, lowest_visited)

    if not found:
        if aborted:
            logstream.info("backfill", f"[{channel}] 《{base}》向前翻找中断：{abort_reason}")
            await asyncio.to_thread(
                jobs.notify,
                "❌ 追剧向前补全失败\n\n"
                f"📺 《{base}》当前已转存第 {cur_ep} 集\n"
                f"⚠️ {abort_reason}，本轮已中止（已搜索范围不推进，稍后可重新发起补全）")
            return
        logstream.info("backfill",
                       f"[{channel}] 《{base}》向前翻找 {pages} 页：未找到第 1~{cur_ep - 1} 集的历史分集帖"
                       "（可能超出翻页预算或频道未发过）")
        await asyncio.to_thread(
            jobs.notify,
            "🔎 追剧向前补全\n\n"
            f"📺 《{base}》当前已转存第 {cur_ep} 集\n"
            f"向前翻找 {pages} 页历史：未找到第 1~{cur_ep - 1} 集的分集帖"
            "（可能超出翻页预算，或频道从未发过这些集）")
        return

    # 逐集补全：老集数先入队；同一集的全部候选帖子都交给管道（增量标记保证
    # 先成功的落盘、其余自动跳过），链接失效的任务会失败并注明原因
    enqueued = 0
    episodes = []
    already: set[int] = set()  # 已在网盘/已处理过、无需重复转存的集数
    processed_posts: dict[tuple[str, int], dict] = {}  # 范围集帖只解析/入队一次，避免重复处理
    for epn in sorted(found):
        episodes.append(f"E{epn:02d}")
        for p in sorted(found[epn], key=lambda x: x["id"]):
            post_key = (channel.lower(), int(p["id"]))
            if post_key in processed_posts:
                r = processed_posts[post_key]
                if r.get("duplicate") or r.get("duplicates"):
                    already.add(epn)
                continue
            # 翻页耗时较长，正式入队前再次确认未进入排空/整理阶段
            await transfer_gate.wait_intake_allowed(account_id=req.get("account_id"))
            try:
                full_text = await resolver.resolve_message(p["text"] or "", p.get("buttons") or [])
            except Exception as e:
                logstream.warn("backfill", f"[{channel}] 补全帖 #{p['id']} 链接解析失败: {e}")
                processed_posts[post_key] = {}
                continue
            if not full_text:
                processed_posts[post_key] = {}
                continue
            r = await asyncio.to_thread(pipeline.process_message,
                                        channel, p["id"], full_text, False, True, 1, anchor,
                                        account_id=account_id, skip_msg_dedup=True)
            processed_posts[post_key] = r
            enqueued += r.get("queued", 0)
            # 该集此前已处理过（消息级去重命中）或分享此前已成功（判重留痕）
            # → 说明网盘里已经有这一集，汇总里单独标注，不与新增混淆
            if r.get("duplicate") or r.get("duplicates"):
                already.add(epn)

    logstream.info("backfill",
                   f"[{channel}] 《{base}》向前补全完成：翻找 {pages} 页，"
                   f"找到 {len(found)} 集的候选链接，新入队 {enqueued} 个转存任务"
                   + (f"，{len(already)} 集已存在无需重复" if already else ""))
    missing = [f"E{epn:02d}" for epn in range(1, cur_ep) if epn not in found]
    lines = ["🔎 追剧向前补全", "",
             f"📺 《{base}》当前已转存第 {cur_ep} 集",
             f"✅ 已找到早期分集：{'、'.join(episodes)}（新加入转存队列 {enqueued} 个任务；执行时会按网盘现有文件增量去重，已存在集数自动跳过）"]
    if already:
        lines.append(f"ℹ️ 已在网盘、无需重复转存："
                     f"{'、'.join(f'E{e:02d}' for e in sorted(already))}")
    if missing:
        lines.append(f"⚠️ 频道历史中未找到：{'、'.join(missing)}")
    if aborted:
        lines.append(f"⚠️ 翻页中断（{abort_reason}），结果可能不完整，可稍后重新发起补全")
    elif pages >= budget:
        lines.append(f"ℹ️ 已达翻页预算 {budget} 页，更早历史未扫描（集数较多时会自动放宽预算）")
    lines.append("💡 早期链接若已失效，对应任务会失败并注明原因；分享方补发新链接后会照常转存")
    await asyncio.to_thread(jobs.notify, "\n".join(lines))
