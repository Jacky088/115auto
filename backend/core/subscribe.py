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
from . import episode, logstream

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
    """带 5 秒 TTL 的启用订阅缓存，降低高频消息进线时的重复读库开销。

    缓存时预计算每条订阅的归一化匹配词与排除词（含短英文词边界正则），
    消息进线只做子串/正则判定，避免对每条消息重复 normalize 全部关键词。
    """
    aid = _pan_mgr.resolve_account_id(account_id)
    now = time.monotonic()
    with _subs_cache_lock:
        cached = _subs_cache.get(aid)
        if cached is not None and now < cached[1]:
            return cached[0]
    fresh = []
    for r in db.query("SELECT * FROM subscriptions WHERE account_id=? AND enabled=1 ORDER BY id", (aid,)):
        row = dict(r)
        row["_terms"] = [c for c in (_compile_term(t) for t in terms_of(row)) if c]
        row["_excludes"] = [c for c in (_compile_term(t) for t in excludes_of(row)) if c]
        fresh.append(row)
    with _subs_cache_lock:
        _subs_cache[aid] = (fresh, time.monotonic() + _SUBS_CACHE_TTL)
    return fresh


def _fold_text(s: str) -> str:
    """NFKC 规范化 + 剥离拉丁变音符号（Léon → leon）+ 转小写。"""
    nfd = unicodedata.normalize("NFD", unicodedata.normalize("NFKC", str(s or "")))
    stripped = "".join(ch for ch in nfd if unicodedata.category(ch) != "Mn")
    return stripped.lower()


def normalize(s: str) -> str:
    """匹配归一化：NFKC + 去重音符号 → 小写 → 去掉空格与全部标点符号。

    「Game of Thrones」「Game.of.Thrones」「game-of-thrones」「GameOfThrones」
    归一化后都是 gameofthrones；「Léon」与「leon」同理。
    """
    return _KEEP_RE.sub("", _fold_text(s))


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


def _compile_term(term: str) -> tuple[str, str, re.Pattern | None] | None:
    """预编译匹配词：(原文, 归一化词, 短英文词边界正则|None)。"""
    raw = str(term or "").strip()
    kw_norm = normalize(raw)
    if not kw_norm:
        return None
    dotted = None
    # 短 ASCII 字母/数字词的误报保护（如 IT、Up、24、007、F1、S2）：
    # 归一化域太宽，退回折叠后原文按完整单词匹配（兼容 E.T. 带点缩写；右侧排除撇号：IT 不命中 it's）
    if len(kw_norm) < 4 and kw_norm.isascii() and kw_norm.isalnum():
        dotted = re.compile(
            rf"(?<![0-9a-z]){r'\.?'.join(re.escape(ch) for ch in kw_norm)}(?![0-9a-z'’])")
    return raw, kw_norm, dotted


def _term_match(compiled: tuple[str, str, re.Pattern | None], text_norm: str, low: str) -> bool:
    _raw, kw_norm, dotted = compiled
    if not kw_norm or kw_norm not in text_norm:
        return False
    if dotted is not None:
        return bool(dotted.search(low))
    return True


def _term_hit(term: str, text_norm: str, low: str) -> bool:
    compiled = _compile_term(term)
    return bool(compiled and _term_match(compiled, text_norm, low))


def _sub_terms(row: dict) -> list[tuple[str, str, re.Pattern | None]]:
    terms = row.get("_terms")
    if terms is None:
        terms = [c for c in (_compile_term(t) for t in terms_of(row)) if c]
    return terms


def _sub_excludes(row: dict) -> list[tuple[str, str, re.Pattern | None]]:
    ex = row.get("_excludes")
    if ex is None:
        ex = [c for c in (_compile_term(t) for t in excludes_of(row)) if c]
    return ex


def excludes_of(sub: dict) -> list[str]:
    """读取订阅排除词列表（兼容 JSON 数组、逗号/换行分隔）。"""
    return aliases_of({"aliases": sub.get("exclude_keywords") or ""})


def match_all(text: str, account_id: int | None = None) -> list[dict]:
    """返回所有命中的启用中订阅（一条消息可同时命中多个订阅）。

    匹配策略（两级 + 排除词过滤）：
    1. 归一化子串：双方去空格/标点、全角转半角、忽略大小写后做子串匹配；
    2. 短词边界保护：归一化后不足 4 个字符的纯英文短词（如 IT、Up）
       改用 NFKC+小写原文完整单词匹配，避免误命中 supernatural 这类长词；
    3. 排除词过滤：若命中任一排除词（如 花絮/预告/解说），本条订阅不触发。
    """
    if not text:
        return []
    low = _fold_text(text)
    text_norm = normalize(text)
    hits = []
    for row in _get_enabled_subs(account_id=account_id):
        if any(_term_match(c, text_norm, low) for c in _sub_terms(row)):
            ex = _sub_excludes(row)
            if ex and any(_term_match(c, text_norm, low) for c in ex):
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


def _progress_of(sub: dict) -> tuple[int | None, int | None, str]:
    """读取订阅当前进度 (季, 集, 展示串)，兼容旧库只有字符串 last_ep 的情况。"""
    old_display = str(sub.get("last_ep") or "")
    old_season = sub.get("last_season")
    old_ep = sub.get("last_episode")
    if old_ep is None and old_display:
        # 旧库迁移后 last_ep 仍在、结构化列为 NULL：回退解析旧字符串，
        # 否则同一集会被当成新集重复通知、旧集重发也会被误判为新内容
        s2, e2, _kind = episode.parse(old_display)
        if e2 is not None:
            old_season, old_ep = s2, e2
    return (
        int(old_season) if old_season is not None else None,
        int(old_ep) if old_ep is not None else None,
        old_display,
    )


def _legacy_numbers(sub: dict) -> tuple[int | None, int | None]:
    """把旧版的字符串 last_ep 解析成 (季, 集)，用于平滑升级。"""
    s, e, _display = _progress_of(sub)
    return s, e


def _is_new_episode(old_season: int | None, old_ep: int | None,
                    old_display: str, season: int | None, ep: int | None) -> bool:
    """判断本次命中是否比已有进度更新（不写库，供进度记录与测试接口共用）。"""
    if ep is None:
        return old_ep is None and not old_display
    if old_ep is None:
        return True
    if season is not None and old_season is not None:
        # 只判「更新」不判「不同」：旧集重发不算新内容（同时防进度倒退）
        return (int(season), int(ep)) > (int(old_season), int(old_ep))
    if season is not None:
        # 旧记录没有季信息：季号 > 1 或集号前进才算新集，避免「第12集」被误判为可回退到 S01E01
        return int(season) > 1 or int(ep) > int(old_ep)
    return int(ep) > int(old_ep)


def _is_older_episode(old_season: int | None, old_ep: int | None,
                      season: int | None, ep: int | None) -> bool:
    """本次命中是否为严格更早的旧集（向前补全/旧帖重发不应刷新「最近命中」）。"""
    if ep is None or old_ep is None:
        return False
    if season is not None and old_season is not None:
        return (int(season), int(ep)) < (int(old_season), int(old_ep))
    if season is None:
        return int(ep) < int(old_ep)
    return False


def record_progress(sub: dict, title: str, season: int | None = None,
                    ep: int | None = None, kind: str = "ep",
                    defer_disable: bool = False) -> bool:
    """记录命中进度，返回是否为新的一集（可发追更通知）。

    同一集的不同写法（S01E05 / s1e5 / 第5集 / 5集）视为同一集，不重复通知；
    无集数标识的内容只在首次命中时通知（首次写入 last_episode=0 作为哨兵）。
    进度只前进不回退：旧集重发（S01E03 晚于 S02E05 到达）不推送、不倒退进度，
    也不刷新「最近命中」时间/标题（向前补全旧集不应顶掉当前追更记录）；
    进度取自数据库最新值（而非调用方传入的快照），并发命中同一订阅时以后到者
    与库中值单调比较，后写的旧集不会覆盖已推进的进度。

    defer_disable=True 时电影订阅不在入队阶段自动停用，由转存成功回调
    disable_movie_on_success 处理，避免转存失败也消耗掉订阅。
    """
    old_season, old_ep, old_display = _progress_of(sub)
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
        old_season, old_ep, old_display = _progress_of(dict(row))

    is_new = _is_new_episode(old_season, old_ep, old_display, season, ep)
    is_older = _is_older_episode(old_season, old_ep, season, ep)
    if not is_new:
        # 旧集重发/向前补全历史集/无集数重复命中：绝不回退追更进度，
        # 严格更早的旧集也不刷新「最近命中」展示字段（避免顶掉当前追更记录）
        if not is_older:
            db.execute(
                "UPDATE subscriptions SET last_title=?, last_match_at=? WHERE id=?",
                ((title or "")[:200], time.time(), sub["id"]))
        return False
    next_season = (season if season is not None else old_season) if ep is not None else old_season
    display = episode.canonical(next_season, ep, kind) if ep is not None else old_display
    # 无集数内容首次命中写入 0 作为哨兵（last_ep 仍为空串，展示不受影响），
    # 避免同一条无集数消息每次命中都重复推送「追剧更新」
    next_ep = ep if ep is not None else (old_ep if old_ep is not None else 0)
    changed = db.execute(
        "UPDATE subscriptions SET last_ep=?, last_season=?, last_episode=?, last_title=?,"
        " last_match_at=? WHERE id=? AND last_ep IS ? AND last_season IS ? AND last_episode IS ?",
        (display, next_season, next_ep, (title or "")[:200], time.time(), sub["id"],
         cas_display, cas_season, cas_episode))
    if changed and not defer_disable and str(sub.get("kind") or "") == "movie":
        auto_dis = sub.get("auto_disable_movie")
        if auto_dis is None or int(auto_dis) == 1:
            db.execute("UPDATE subscriptions SET enabled=0 WHERE id=?", (sub["id"],))
            invalidate_cache(sub.get("account_id"))
    return bool(changed)


def disable_movie_on_success(sub_id: int, account_id: int | None = None) -> bool:
    """电影订阅在关联转存任务真实成功后自动停用（失败不消耗订阅）。"""
    if not sub_id:
        return False
    if account_id is not None:
        row = db.query(
            "SELECT keyword, kind, enabled, auto_disable_movie FROM subscriptions WHERE id=? AND account_id=?",
            (int(sub_id), int(account_id)), one=True)
    else:
        row = db.query(
            "SELECT keyword, kind, enabled, auto_disable_movie FROM subscriptions WHERE id=?",
            (int(sub_id),), one=True)
    if not row:
        return False
    if str(row["kind"] or "") != "movie":
        return False
    auto_dis = row["auto_disable_movie"]
    if auto_dis is not None and int(auto_dis) != 1:
        return False
    if not row["enabled"]:
        return False
    if account_id is not None:
        changed = db.execute(
            "UPDATE subscriptions SET enabled=0 WHERE id=? AND account_id=? AND enabled=1",
            (int(sub_id), int(account_id)))
    else:
        changed = db.execute("UPDATE subscriptions SET enabled=0 WHERE id=? AND enabled=1", (int(sub_id),))
    if changed:
        invalidate_cache(account_id)
        logstream.info("subscribe", f"电影订阅「{row['keyword']}」转存成功，已自动停用")
    return bool(changed)


def explain_matches(text: str, account_id: int | None = None) -> dict:
    """匹配测试：返回命中/被排除的订阅与进度判断，不写库、不发通知。

    仅返回关键词或别名命中的订阅（含被排除词拦下的条目），供网页测试框展示。
    """
    from . import classifier
    low = _fold_text(text or "")
    text_norm = normalize(text)
    head = classifier.headline(text or "")
    season, ep, kind = episode.parse(head) if head else (None, None, "ep")
    if ep is None:
        season, ep, kind = episode.parse((text or "")[:200])
    items = []
    for row in _get_enabled_subs(account_id=account_id):
        matched_term = ""
        for raw, kw_norm, dotted in _sub_terms(row):
            if _term_match((raw, kw_norm, dotted), text_norm, low):
                matched_term = raw
                break
        if not matched_term:
            continue
        excluded_by = ""
        for raw, kw_norm, dotted in _sub_excludes(row):
            if _term_match((raw, kw_norm, dotted), text_norm, low):
                excluded_by = raw
                break
        old_season, old_ep, old_display = _progress_of(row)
        items.append({
            "id": row["id"],
            "keyword": row.get("keyword") or "",
            "kind": row.get("kind") or "",
            "matched": not excluded_by,
            "matched_term": matched_term,
            "excluded_by": excluded_by,
            "is_new": _is_new_episode(old_season, old_ep, old_display, season, ep),
            "last_ep": old_display,
            "last_season": old_season,
            "last_episode": old_ep,
            "min_quality": row.get("min_quality") or "",
        })
    ep_key = (episode.canonical(season if season is not None else 1, ep, kind)
              if ep is not None else "")
    return {
        "season": season,
        "episode": ep,
        "kind": kind,
        "ep_key": ep_key,
        "items": items,
    }


def touch_match(sub: dict, title: str) -> None:
    """只更新「最近命中」展示字段，不推进追更进度（用于被跳过/未转存的命中）。"""
    db.execute(
        "UPDATE subscriptions SET last_title=?, last_match_at=? WHERE id=?",
        ((title or "")[:200], time.time(), sub["id"]))
