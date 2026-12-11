"""分类引擎：DB 规则（正则，按 priority 升序）匹配消息标题，首条命中生效。"""
import re

from .. import database as db
from ..pan115 import manager as _pan_mgr

_cache_by_acc: dict[int, tuple[list[dict], float]] = {}
_LEGACY_CACHE_SENTINEL = object()
_cache = _LEGACY_CACHE_SENTINEL
_CACHE_TTL = 5.0

# 频道消息自带的分类标签（如 #电影 / #剧集）优先于正则规则：
# 标签是频道维护者的显式标注，比标题里的年份/画质等特征更可靠。
_TAG_ALIASES = {
    "电影": "电影", "影片": "电影", "影版": "电影",
    "剧集": "电视剧", "电视剧": "电视剧", "连续剧": "电视剧",
    "美剧": "电视剧", "日剧": "电视剧", "韩剧": "电视剧", "泰剧": "电视剧",
    "港剧": "电视剧", "台剧": "电视剧", "国剧": "电视剧", "网剧": "电视剧", "短剧": "电视剧",
    "动漫": "动漫", "动画": "动漫", "番剧": "动漫",
    "国漫": "动漫", "日漫": "动漫", "美漫": "动漫",
    "综艺": "综艺", "真人秀": "综艺", "脱口秀": "综艺",
    "纪录": "纪录片", "纪录片": "纪录片", "纪实": "纪录片",
    "少儿": "少儿", "儿童": "少儿", "亲子": "少儿",
}
_TAG_RE = re.compile(r"#([\u4e00-\u9fa5A-Za-z0-9]{1,10})")
# 行首装饰符号（emoji、竖线、破折号等）
_DECOR_RE = re.compile(r"^[\W_]+")


def headline(text: str, limit: int = 120) -> str:
    """从频道消息中提取展示名称：跳过纯表情/符号行与链接行，取首个有效行。

    频道帖子通常是「📺 / 名称 (年份) / 简中 1080P ...」的多行结构，
    通知应显示名称本身，而不是 115 分享里的文件夹名（如 Season 04）。
    """
    for raw in (text or "").splitlines():
        s = raw.strip()
        if not s:
            continue
        low = s.lower()
        if low.startswith(("http://", "https://", "magnet:", "ed2k:", "ftp://", "tg://")):
            continue
        s = _DECOR_RE.sub("", s).strip().lstrip("#").strip()
        if not s:
            continue
        return s[:limit]
    return ""


_routes_cache: dict[int, tuple[set[str], float]] = {}


def _check_legacy_cache_reset():
    global _cache
    if _cache is not _LEGACY_CACHE_SENTINEL:
        _cache_by_acc.clear()
        _routes_cache.clear()
        _cache = _LEGACY_CACHE_SENTINEL


def _known_categories(account_id: int | None = None) -> set[str]:
    """路由表里的分类名（5 秒缓存）：标签匹配每个频道消息都要查路由，高频下纯性能损耗。"""
    import time
    _check_legacy_cache_reset()
    aid = _pan_mgr.resolve_account_id(account_id)
    now = time.time()
    cached = _routes_cache.get(aid)
    if cached is None or now - cached[1] > _CACHE_TTL:
        cats = {r["category"] for r in db.query("SELECT category FROM routes WHERE account_id=?", (aid,))}
        _routes_cache[aid] = (cats, now)
        return cats
    return cached[0]


def _tag_category(text: str, account_id: int | None = None) -> tuple[str, str]:
    """返回频道标签对应的分类（仅当该分类存在于路由表时生效）。"""
    known = _known_categories(account_id)
    for m in _TAG_RE.finditer(text):
        cat = _TAG_ALIASES.get(m.group(1))
        if cat and cat in known:
            return cat, "#" + m.group(1)
    return "", ""


def _rules(account_id: int | None = None) -> list[dict]:
    import time
    _check_legacy_cache_reset()
    aid = _pan_mgr.resolve_account_id(account_id)
    now = time.time()
    cached = _cache_by_acc.get(aid)
    if cached is None or now - cached[1] > _CACHE_TTL:
        rows = db.query("SELECT * FROM rules WHERE account_id=? AND enabled=1 ORDER BY priority ASC, id ASC", (aid,))
        compiled_rows = []
        for r in rows:
            pat = (r["pattern"] or "").strip()
            if not pat:
                continue
            try:
                cp = re.compile(pat, re.IGNORECASE)
            except re.error:
                continue
            d = dict(r)
            d["_compiled"] = cp
            compiled_rows.append(d)
        _cache_by_acc[aid] = (compiled_rows, now)
        return compiled_rows
    return cached[0]


def invalidate(account_id: int | None = None):
    """规则/路由变更后立即失效缓存（否则最多 5 秒内仍用旧规则）。"""
    if account_id is None:
        _cache_by_acc.clear()
        _routes_cache.clear()
    else:
        aid = _pan_mgr.resolve_account_id(account_id)
        _cache_by_acc.pop(aid, None)
        _routes_cache.pop(aid, None)


# 单次参与正则匹配的最大文本长度：频道正文（≤4KB）足够，telegra.ph 解析回灌的长文
# 截断后再匹配——分类特征（标签/年份/集数/画质）都在开头，截断不影响结果，
# 同时避免超长输入放大坏规则的回溯耗时
MAX_MATCH_LEN = 4000


def _classify_detail(text: str, account_id: int | None = None) -> tuple[str, str, str, int | None]:
    """返回 (category, matched_pattern, match_source, match_priority)。"""
    if not text:
        return "", "", "", None
    text = text[:MAX_MATCH_LEN]
    cat, tag = _tag_category(text, account_id=account_id)
    if cat:
        return cat, tag, "tag", None
    for rule in _rules(account_id=account_id):
        cp = rule.get("_compiled")
        if cp is not None and cp.search(text):
            return rule["category"], rule["pattern"], "rule", rule.get("priority")
    return "", "", "", None


def classify(text: str, account_id: int | None = None) -> tuple[str, str]:
    """返回 (category, matched_pattern)。未命中返回 ("", "")。

    优先采用频道消息里的显式标签（#电影/#剧集/#动漫…），其次才按规则匹配标题。
    """
    cat, pat, _, _ = _classify_detail(text, account_id=account_id)
    return cat, pat


def resolve_target(category: str, kind: str = "share", account_id: int | None = None) -> str:
    """分类 → 115 目录。kind: share 分享转存 | offline 云下载。
    云下载优先用 offline_dir，留空回退 target_dir；'skip' 或无路由返回 ''（不处理）。"""
    if not category:
        return ""
    aid = _pan_mgr.resolve_account_id(account_id)
    row = db.query("SELECT target_dir, offline_dir FROM routes WHERE account_id=? AND category=?", (aid, category), one=True)
    if not row:
        return ""
    d = row["target_dir"]
    if kind == "offline":
        d = row["offline_dir"] or row["target_dir"]
    return "" if (not d or d == "skip") else d


def test_text(text: str, channel: str | None = None, account_id: int | None = None) -> dict:
    """规则测试器：完整模拟一条标题的处理结果（含频道黑名单、订阅命中、链接提取与目标目录）。"""
    from . import extractor, filters, subscribe
    aid = _pan_mgr.resolve_account_id(account_id)
    ch = (channel or "").strip() or None
    category, pattern, match_source, match_priority = _classify_detail(text, account_id=aid)
    blocked, rule_type, rule_value = filters.check_message(text, channel=ch, account_id=aid)
    unclassified_action = db.get_account_setting(aid, "unclassified_action", "skip")
    if not category:
        target = "" if unclassified_action == "skip" else str(unclassified_action)
        skipped = unclassified_action == "skip"
    else:
        target = resolve_target(category, account_id=aid)
        skipped = target == ""
    # 消息中出现的、当前被功能开关关闭的链接类型
    disabled_kinds = []
    links = extractor.extract(text)
    kinds = {l.get("kind", "share") for l in links}
    if "share" in kinds and not db.get_account_setting(aid, "enable_share_transfer", True):
        disabled_kinds.append("分享转存")
    if "offline" in kinds and not db.get_account_setting(aid, "enable_offline_download", True):
        disabled_kinds.append("云下载")
    # 云下载目标（消息含 ED2K/磁力时显示；未分类时跟随 unclassified_action）
    if category:
        offline_target = resolve_target(category, kind="offline", account_id=aid)
    else:
        offline_target = "" if unclassified_action == "skip" else str(unclassified_action)
    matched_subs = [s["keyword"] for s in subscribe.match_all(text, account_id=aid) if s.get("keyword")]
    sub_only = bool(db.get_setting("subscription_only", False))
    if ch:
        ch_row = db.query("SELECT sub_only FROM channels WHERE account_id=? AND name=?", (aid, ch), one=True)
        if ch_row and ch_row["sub_only"] is not None:
            sub_only = bool(int(ch_row["sub_only"]))
    sub_only_skipped = bool(sub_only and not matched_subs)
    if sub_only_skipped:
        skipped = True
    share_cnt = sum(1 for l in links if l.get("kind", "share") != "offline")
    offline_cnt = sum(1 for l in links if l.get("kind", "share") == "offline")
    return {
        "text": text,
        "channel": ch or "",
        "category": category,
        "matched_rule": pattern,
        "match_source": match_source,
        "match_priority": match_priority,
        "blocked": blocked,
        "block_rule_type": rule_type,
        "block_rule_value": rule_value,
        "target_dir": target,
        "target_kind": "offline" if "offline" in kinds else ("share" if kinds else ""),
        "offline_target_dir": offline_target,
        "skipped": skipped,
        "sub_only_skipped": sub_only_skipped,
        "disabled_kinds": disabled_kinds,
        "matched_subscriptions": matched_subs,
        "extracted_links": len(links),
        "share_links": share_cnt,
        "offline_links": offline_cnt,
    }
