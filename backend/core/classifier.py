"""分类引擎：DB 规则（正则，按 priority 升序）匹配消息标题，首条命中生效。"""
import json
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

# ---------- 类型字段推断（如「类型: 动画, 动作冒险」） ----------
# 频道信息块里的「类型」字段通常不带 #，标签正则识别不到。映射按列表顺序判定：
# 排在前面的分类优先——动漫必须排在电视剧之前，否则「动画, 动作冒险」会被
# 泛题材词「动作冒险」抢成电视剧。
DEFAULT_TYPE_WORD_MAP: list[dict] = [
    {"category": "动漫", "words": [
        "动画", "動畫", "动漫", "動漫", "番剧", "番劇", "国漫", "日漫", "美漫",
        "泡面番", "anime", "animation"]},
    {"category": "纪录片", "words": [
        "纪录", "紀錄", "纪录片", "紀錄片", "纪实", "紀實", "documentary"]},
    {"category": "综艺", "words": ["综艺", "綜藝", "真人秀", "脱口秀", "脫口秀", "reality"]},
    {"category": "少儿", "words": ["少儿", "少兒", "儿童", "兒童", "亲子", "親子", "kids"]},
    {"category": "电视剧", "words": [
        "剧情", "劇情", "连续剧", "連續劇", "电视剧", "電視劇", "国产剧", "欧美剧",
        "日剧", "韩剧", "泰剧", "港剧", "台剧", "短剧", "爱情", "悬疑", "懸疑",
        "犯罪", "古装", "古裝", "家庭", "历史", "歷史", "战争", "戰爭", "谍战",
        "武侠", "武俠", "都市", "年代", "喜剧", "喜劇", "青春", "奇幻", "科幻",
        "恐怖", "惊悚", "驚悚", "动作", "動作", "冒险", "冒險", "drama"]},
]
_TYPE_FIELD_RE = re.compile(r"^(类型|類型|分类|分類|题材|題材|标签|標籤)\s*[:：]\s*(.+)$")
_TYPE_SPLIT_RE = re.compile(r"[,，、/|｜;；·\s]+")
_EMPHASIS_RE = re.compile(r"[*_`~]")
_type_map_cache: tuple[list[dict] | None, float] = (None, 0.0)


def _strip_type_line(raw: str) -> str:
    """去掉字段行首的 emoji/项目符号与 Markdown 强调符号，便于匹配「类型: …」。"""
    s = _EMPHASIS_RE.sub("", str(raw or "").strip())
    return _DECOR_RE.sub("", s).strip()


def parse_type_field(text: str) -> list[str]:
    """解析消息中的「类型: 动画, 动作冒险」字段，返回拆分后的类型词列表。

    只认字段行本身（容忍 emoji 前缀、加粗、全角冒号、中英文分隔符），不扫正文，
    避免简介里「改编自同名动画」之类的文字误命中。未找到字段返回 []。
    """
    for raw in (text or "").splitlines():
        s = _strip_type_line(raw)
        m = _TYPE_FIELD_RE.match(s)
        if not m:
            continue
        words: list[str] = []
        for tok in _TYPE_SPLIT_RE.split(m.group(2)):
            t = _EMPHASIS_RE.sub("", tok).strip()
            if t and t.lower() not in {w.lower() for w in words}:
                words.append(t[:30])
        if words:
            return words[:30]
    return []


def normalize_type_word_map(raw) -> list[dict]:
    """校验并归一化类型词映射为 [{"category": str, "words": [str]}]。

    空/None 返回 []（调用方回落到内置默认映射）；格式非法抛 ValueError。
    """
    if raw is None:
        return []
    if isinstance(raw, str):
        s = raw.strip()
        if not s:
            return []
        try:
            raw = json.loads(s)
        except Exception as e:
            raise ValueError("类型词映射不是合法 JSON") from e
    if not isinstance(raw, list):
        raise ValueError("类型词映射必须是数组（每项含分类与类型词）")
    if len(raw) > 50:
        raise ValueError("类型词映射最多 50 个分类")
    out: list[dict] = []
    seen_cats: set[str] = set()
    for i, item in enumerate(raw):
        if not isinstance(item, dict):
            raise ValueError(f"类型词映射第 {i + 1} 项格式不正确")
        cat = str(item.get("category") or "").strip()
        if not cat:
            raise ValueError(f"类型词映射第 {i + 1} 项的分类不能为空")
        if len(cat) > 20:
            raise ValueError(f"类型词映射第 {i + 1} 项的分类名不能超过 20 个字符")
        if cat in seen_cats:
            raise ValueError(f"类型词映射中存在重复分类「{cat}」")
        seen_cats.add(cat)
        words_raw = item.get("words")
        if isinstance(words_raw, str):
            words_iter = re.split(r"[,，、/|｜;；\s]+", words_raw)
        elif isinstance(words_raw, (list, tuple)):
            words_iter = [str(x) for x in words_raw]
        elif words_raw is None:
            words_iter = []
        else:
            raise ValueError(f"类型词映射「{cat}」的类型词格式不正确")
        words: list[str] = []
        seen_words: set[str] = set()
        for w in words_iter:
            t = str(w or "").strip()
            if not t:
                continue
            if len(t) > 30:
                raise ValueError(f"类型词映射「{cat}」中的词超过 30 个字符")
            key = t.lower()
            if key in seen_words:
                continue
            seen_words.add(key)
            words.append(t)
        if len(words) > 200:
            raise ValueError(f"类型词映射「{cat}」最多 200 个类型词")
        if not words:
            raise ValueError(f"类型词映射「{cat}」至少填写一个类型词")
        out.append({"category": cat, "words": words})
    return out


def type_field_enabled() -> bool:
    return bool(db.get_setting("type_field_classify_enabled", True))


def _type_map() -> list[dict]:
    """当前生效的类型词映射（5 秒缓存；未配置或配置非法时回落内置默认）。"""
    global _type_map_cache
    import time
    now = time.time()
    cached, ts = _type_map_cache
    if cached is not None and now - ts <= _CACHE_TTL:
        return cached
    try:
        parsed = normalize_type_word_map(db.get_setting("type_word_map", None))
    except ValueError:
        parsed = []
    m = parsed or DEFAULT_TYPE_WORD_MAP
    _type_map_cache = (m, now)
    return m


def _map_type_words(words: list[str]) -> tuple[str, str]:
    """按映射顺序把类型词映射为分类，返回 (分类, 命中的类型词)。"""
    if not words:
        return "", ""
    toks = [w.lower() for w in words]
    for entry in _type_map():
        cat = str(entry.get("category") or "").strip()
        if not cat:
            continue
        for w in entry.get("words") or []:
            wl = str(w).strip().lower()
            if not wl:
                continue
            for t in toks:
                if wl in t:
                    return cat, str(w)
    return "", ""


def _type_category(text: str) -> tuple[str, str, list[str]]:
    """返回 (类型字段分类, 命中词, 解析出的类型词列表)；关闭开关时分类为空。"""
    words = parse_type_field(text)
    if not words or not type_field_enabled():
        return "", "", words
    cat, word = _map_type_words(words)
    return cat, word, words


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
    """返回频道标签对应的分类（别名表命中即生效，不要求该分类已在目录映射中存在）。

    分类没有配置目录映射时，后续目录路由阶段会明确判为跳过并记录原因，
    而不是悄悄回退到正则、被兜底规则（年份/画质/「电影」）抢走分类。
    """
    for m in _TAG_RE.finditer(text):
        cat = _TAG_ALIASES.get(m.group(1))
        if cat:
            return cat, "#" + m.group(1)
    return "", ""


def _parse_channels(raw) -> set[str]:
    """解析规则限定频道：支持 JSON 数组 / 列表 / 逗号分隔串，统一去 @ 并小写。"""
    if isinstance(raw, (list, tuple)):
        items = raw
    else:
        s = str(raw or "").strip()
        if not s:
            return set()
        try:
            parsed = json.loads(s)
            items = parsed if isinstance(parsed, list) else [s]
        except Exception:
            items = s.split(",")
    return {str(x).strip().lstrip("@").lower() for x in items if str(x).strip()}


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
            keys = r.keys()
            scope = str((r["scope"] if "scope" in keys else "") or "full").strip().lower()
            d["_scope"] = "headline" if scope == "headline" else "full"
            d["_channels"] = _parse_channels(r["channels"] if "channels" in keys else "")
            compiled_rows.append(d)
        _cache_by_acc[aid] = (compiled_rows, now)
        return compiled_rows
    return cached[0]


def invalidate(account_id: int | None = None):
    """规则/路由/类型词映射变更后立即失效缓存（否则最多 5 秒内仍用旧规则）。"""
    global _type_map_cache
    _type_map_cache = (None, 0.0)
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


def _norm_channel(channel: str | None) -> str:
    return str(channel or "").strip().lstrip("@").lower()


def _rule_hits(rule: dict, text: str, hl_box: list) -> bool:
    """单条规则是否命中；headline 范围按需计算标题首行并缓存到 hl_box。"""
    cp = rule.get("_compiled")
    if cp is None:
        return False
    if rule.get("_scope") == "headline":
        if hl_box[0] is None:
            hl_box[0] = headline(text) or ""
        return bool(hl_box[0] and cp.search(hl_box[0]))
    return bool(cp.search(text))


def _classify_detail(text: str, account_id: int | None = None,
                     channel: str | None = None) -> tuple[str, str, str, int | None]:
    """返回 (category, matched_pattern, match_source, match_priority)。

    判定顺序：#标签 → 限定频道规则（人工精确覆盖）→ 类型字段推断 → 通用正则规则。
    规则可按 scope 选择匹配范围：full=整条消息（默认）；headline=仅标题首个有效行。
    规则配置了 channels 时只对指定频道生效（去 @、忽略大小写）。
    """
    if not text:
        return "", "", "", None
    text = text[:MAX_MATCH_LEN]
    cat, tag = _tag_category(text, account_id=account_id)
    if cat:
        return cat, tag, "tag", None
    ch_norm = _norm_channel(channel)
    rules = _rules(account_id=account_id)
    hl_box: list = [None]
    # ① 限定频道规则：人工针对频道做的精确覆盖，优先于类型字段推断
    for rule in rules:
        chans = rule.get("_channels") or set()
        if not chans or ch_norm not in chans:
            continue
        if _rule_hits(rule, text, hl_box):
            return rule["category"], rule["pattern"], "rule", rule.get("priority")
    # ② 类型字段推断（如「类型: 动画, 动作冒险」→ 动漫）
    t_cat, t_word, _ = _type_category(text)
    if t_cat:
        return t_cat, t_word, "type_field", None
    # ③ 通用正则规则
    for rule in rules:
        if rule.get("_channels"):
            continue
        if _rule_hits(rule, text, hl_box):
            return rule["category"], rule["pattern"], "rule", rule.get("priority")
    return "", "", "", None


def classify(text: str, account_id: int | None = None,
             channel: str | None = None) -> tuple[str, str]:
    """返回 (category, matched_pattern)。未命中返回 ("", "")。

    优先采用频道消息里的显式标签（#电影/#剧集/#动漫…），其次才按规则匹配标题。
    """
    cat, pat, _, _ = _classify_detail(text, account_id=account_id, channel=channel)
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
    category, pattern, match_source, match_priority = _classify_detail(text, account_id=aid, channel=ch)
    type_words = parse_type_field(text)
    type_enabled = type_field_enabled()
    type_cat, type_word = _map_type_words(type_words) if (type_words and type_enabled) else ("", "")
    blocked, rule_type, rule_value = filters.check_message(text, channel=ch, account_id=aid)
    allow_matched = filters.match_allow(text, account_id=aid)
    unclassified_action = db.get_account_setting(aid, "unclassified_action", "skip")
    tag_route_missing = bool(match_source == "tag" and category and category not in _known_categories(aid))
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
    target_kind = "offline" if "offline" in kinds else ("share" if kinds else "")
    skip_reason = ""
    if not blocked and skipped:
        if sub_only_skipped:
            skip_reason = "仅订阅频道未命中订阅关键词，不入队"
        elif not category:
            skip_reason = "未分类，且「未分类动作」设为跳过"
        else:
            route_row = db.query(
                "SELECT target_dir, offline_dir FROM routes WHERE account_id=? AND category=?",
                (aid, category), one=True)
            if route_row is None:
                skip_reason = f"分类「{category}」未配置目录映射（请到「转存整理」添加或修改标签）"
            elif target_kind == "offline":
                skip_reason = f"分类「{category}」的云下载目录设为跳过"
            else:
                skip_reason = f"分类「{category}」的分享转存目录设为跳过"
    return {
        "text": text,
        "channel": ch or "",
        "category": category,
        "matched_rule": pattern,
        "match_source": match_source,
        "match_priority": match_priority,
        "type_words": type_words,
        "type_category": type_cat,
        "type_word": type_word,
        "type_field_enabled": type_enabled,
        "tag_route_missing": tag_route_missing,
        "blocked": blocked,
        "block_rule_type": rule_type,
        "block_rule_value": rule_value,
        "allow_matched": allow_matched,
        "target_dir": target,
        "target_kind": target_kind,
        "offline_target_dir": offline_target,
        "skipped": skipped,
        "skip_reason": skip_reason,
        "sub_only_skipped": sub_only_skipped,
        "disabled_kinds": disabled_kinds,
        "matched_subscriptions": matched_subs,
        "extracted_links": len(links),
        "share_links": share_cnt,
        "offline_links": offline_cnt,
    }
