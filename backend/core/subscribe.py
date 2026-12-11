"""订阅追剧：维护关键词订阅清单，只转存命中的内容，并跟踪每部剧的追更进度。

两种用法：
- 全量模式（默认，subscription_only=False）：所有消息照常转存，命中订阅的
  额外记录进度并推送「追剧更新」通知；
- 订阅模式（subscription_only=True）：只转存命中订阅关键词的消息，其余仅记录。

订阅支持「关键词 + 别名」：从 TMDB 订阅时会同时保存本地化名称与原始名称，
频道帖子用任一名称都能命中；追更进度按 (季, 集) 数值比较，不依赖标题写法。
"""
import json
import re
import threading
import time
import unicodedata

from .. import database as db
from ..pan115 import manager as _pan_mgr
from . import episode

# 归一化时仅保留：数字、小写字母、中日韩文字（汉字/假名/谚文）
_KEEP_RE = re.compile(r"[^0-9a-z\u4e00-\u9fff\u3040-\u30ff\uac00-\ud7af]")

MAX_KEYWORD_LEN = 100
MAX_ALIASES = 20

_subs_cache_lock = threading.Lock()
_subs_cache: dict[int, tuple[list[dict], float]] = {}
_SUBS_CACHE_TTL = 5.0


def invalidate_cache(account_id: int | None = None) -> None:
    """订阅增删改后立即清空进程内订阅缓存。"""
    with _subs_cache_lock:
        if account_id is None:
            _subs_cache.clear()
        else:
            _subs_cache.pop(_pan_mgr.resolve_account_id(account_id), None)


def _get_enabled_subs(account_id: int | None = None) -> list[dict]:
    """带 5 秒 TTL 的启用订阅缓存，降低高频消息进线时的重复读库开销。"""
    aid = _pan_mgr.resolve_account_id(account_id)
    now = time.monotonic()
    with _subs_cache_lock:
        cached = _subs_cache.get(aid)
        if cached is not None and now < cached[1]:
            return cached[0]
    fresh = [dict(r) for r in db.query("SELECT * FROM subscriptions WHERE account_id=? AND enabled=1 ORDER BY id", (aid,))]
    with _subs_cache_lock:
        _subs_cache[aid] = (fresh, time.monotonic() + _SUBS_CACHE_TTL)
    return fresh


def normalize(s: str) -> str:
    """匹配归一化：NFKC（全角→半角、连字等）→ 小写 → 去掉空格与全部标点符号。

    「Game of Thrones」「Game.of.Thrones」「game-of-thrones」「GameOfThrones」
    归一化后都是 gameofthrones；「庆余年：第三季」与「庆余年 第三季」同理。
    """
    s = unicodedata.normalize("NFKC", str(s or "")).lower()
    return _KEEP_RE.sub("", s)


def subscription_only() -> bool:
    """全局兜底开关：频道不存在（如补漏抓取）时才使用，正常以频道级 sub_only 为准。"""
    return bool(db.get_setting("subscription_only", False))


def aliases_of(sub: dict) -> list[str]:
    """读取订阅别名（兼容 JSON 数组、逗号/换行分隔与旧库空值）。"""
    raw = sub.get("aliases") or ""
    if isinstance(raw, (list, tuple)):
        vals = list(raw)
    elif isinstance(raw, str):
        try:
            parsed = json.loads(raw)
        except (ValueError, TypeError):
            parsed = None
        if isinstance(parsed, list):
            vals = parsed
        elif raw.strip():
            vals = re.split(r"[\n,，;；]", raw)
        else:
            vals = []
    else:
        vals = []
    out, seen = [], set()
    for v in vals:
        s = str(v or "").strip()
        n = normalize(s)
        if s and n and n not in seen:
            seen.add(n)
            out.append(s)
    return out


def terms_of(sub: dict) -> list[str]:
    """订阅的全部匹配词：关键词 + 别名。"""
    kw = str(sub.get("keyword") or "").strip()
    return ([kw] if kw else []) + aliases_of(sub)


def _term_hit(term: str, text_norm: str, low: str) -> bool:
    kw_norm = normalize(term)
    if not kw_norm or kw_norm not in text_norm:
        return False
    # 短英文词的误报保护：归一化域太宽，退回原文按完整单词匹配（兼容 E.T. 这类带点缩写）
    #（右侧同时排除撇号：订阅 IT 不应命中 it's）
    if len(kw_norm) < 4 and kw_norm.isascii() and kw_norm.isalpha():
        dotted = r"\.?".join(re.escape(ch) for ch in kw_norm)
        return bool(re.search(rf"(?<![0-9a-z]){dotted}(?![0-9a-z'’])", low))
    return True


def excludes_of(sub: dict) -> list[str]:
    """读取订阅排除词列表（兼容 JSON 数组、逗号/换行分隔）。"""
    return aliases_of({"aliases": sub.get("exclude_keywords") or ""})


def match_all(text: str, account_id: int | None = None) -> list[dict]:
    """返回所有命中的启用中订阅（一条消息可同时命中多个订阅）。

    匹配策略（两级 + 排除词过滤）：
    1. 归一化子串：双方去空格/标点、全角转半角、忽略大小写后做子串匹配；
    2. 短词边界保护：归一化后不足 4 个字符的纯英文短词（如 IT、Up）
       改用原文完整单词匹配，避免误命中 supernatural 这类长词；
    3. 排除词过滤：若命中任一排除词（如 花絮/预告/解说），本条订阅不触发。
    """
    if not text:
        return []
    low = str(text).lower()
    text_norm = normalize(text)
    hits = []
    for row in _get_enabled_subs(account_id=account_id):
        if any(_term_hit(t, text_norm, low) for t in terms_of(row)):
            ex = excludes_of(row)
            if ex and any(_term_hit(e, text_norm, low) for e in ex):
                continue
            hits.append(row)
    return hits


def match(text: str) -> dict | None:
    """兼容旧调用：返回第一条命中的订阅。主流程请用 match_all。"""
    hits = match_all(text)
    return hits[0] if hits else None


def find_conflict(keyword: str, aliases=None, exclude_id: int | None = None,
                  account_id: int | None = None) -> dict | None:
    """按归一化口径检查重复订阅（关键词与别名交叉比对）。"""
    aid = _pan_mgr.resolve_account_id(account_id)
    incoming = {normalize(x) for x in [keyword, *(aliases or [])] if normalize(x)}
    if not incoming:
        return None
    for r in db.query("SELECT * FROM subscriptions WHERE account_id=? ORDER BY id", (aid,)):
        if exclude_id and r["id"] == exclude_id:
            continue
        row = dict(r)
        if incoming & {normalize(x) for x in terms_of(row) if normalize(x)}:
            return row
    return None


def _legacy_numbers(sub: dict) -> tuple[int | None, int | None]:
    """把旧版的字符串 last_ep 解析成 (季, 集)，用于平滑升级。"""
    if sub.get("last_episode") is not None:
        return sub.get("last_season"), sub.get("last_episode")
    old = str(sub.get("last_ep") or "")
    if not old:
        return None, None
    season, ep, _kind = episode.parse(old)
    return season, ep


def record_progress(sub: dict, title: str, season: int | None = None,
                    ep: int | None = None, kind: str = "ep") -> bool:
    """记录命中进度，返回是否为新的一集（可发追更通知）。

    同一集的不同写法（S01E05 / s1e5 / 第5集 / 5集）视为同一集，不重复通知；
    无集数标识的内容只在首次命中时通知。
    进度只前进不回退：旧集重发（S01E03 晚于 S02E05 到达）不推送、不倒退进度；
    进度取自数据库最新值（而非调用方传入的快照），并发命中同一订阅时以后到者
    与库中值单调比较，后写的旧集不会覆盖已推进的进度。
    """
    old_season, old_ep = _legacy_numbers(sub)
    old_display = str(sub.get("last_ep") or "")
    # 重新读取库中最新进度：调用方持有的 sub 可能是并发处理前的旧快照。
    # cas_* 记录读取时的原始列值，写入时做 CAS（compare-and-swap）守卫：
    # 并发线程在此期间推进过进度则写入失败（rowcount=0），按「非新集」降级，
    # 从根上消除「读-判-写」竞态导致的进度回退与重复通知。
    cas_display = sub.get("last_ep")
    cas_season = sub.get("last_season")
    cas_episode = sub.get("last_episode")
    row = db.query(
        "SELECT last_ep, last_season, last_episode FROM subscriptions WHERE id=?",
        (sub["id"],), one=True)
    if row is not None:
        cas_display, cas_season, cas_episode = row["last_ep"], row["last_season"], row["last_episode"]
        old_display = str(row["last_ep"] or "")
        old_season = int(row["last_season"]) if row["last_season"] is not None else None
        old_ep = int(row["last_episode"]) if row["last_episode"] is not None else None

    if ep is None:
        is_new = old_ep is None and not old_display
    elif old_ep is None:
        is_new = True
    elif season is not None and old_season is not None:
        # 只判「更新」不判「不同」：旧集重发不算新内容（同时防进度倒退）
        is_new = (int(season), int(ep)) > (int(old_season), int(old_ep))
    elif season is not None:
        # 旧记录没有季信息：按新集处理（最多重复一次通知，避免漏报）
        is_new = True
    else:
        is_new = int(ep) > int(old_ep)

    display = episode.canonical(season, ep, kind) if ep is not None else old_display
    if not is_new:
        # 旧集重发/无集数重复命中：只刷新展示字段，绝不回退追更进度（S01E03 晚于
        # S02E05 到达时 last_episode 不得被覆盖回 3，否则后续新集会重复推送）
        db.execute(
            "UPDATE subscriptions SET last_title=?, last_match_at=? WHERE id=?",
            ((title or "")[:200], time.time(), sub["id"]))
        return False
    next_season = (season if season is not None else old_season) if ep is not None else old_season
    changed = db.execute(
        "UPDATE subscriptions SET last_ep=?, last_season=?, last_episode=?, last_title=?,"
        " last_match_at=? WHERE id=? AND last_ep IS ? AND last_season IS ? AND last_episode IS ?",
        (display,
         next_season,
         ep if ep is not None else old_ep,
         (title or "")[:200], time.time(), sub["id"],
         cas_display, cas_season, cas_episode))
    if changed and str(sub.get("kind") or "") == "movie":
        auto_dis = sub.get("auto_disable_movie")
        if auto_dis is None or int(auto_dis) == 1:
            db.execute("UPDATE subscriptions SET enabled=0 WHERE id=?", (sub["id"],))
            invalidate_cache()
    return bool(changed)


def touch_match(sub: dict, title: str) -> None:
    """只更新「最近命中」展示字段，不推进追更进度（用于被跳过/未转存的命中）。"""
    db.execute(
        "UPDATE subscriptions SET last_title=?, last_match_at=? WHERE id=?",
        ((title or "")[:200], time.time(), sub["id"]))
