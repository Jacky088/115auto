"""黑名单过滤：频道 / 关键词 / 文件名正则 / 体积下限 / 放行词，命中写 blacklist_hits。"""
import re
import time

from .. import database as db
from ..pan115 import manager as _pan_mgr

_cache_by_acc: dict[int, tuple[dict, float]] = {}
_LEGACY_CACHE_SENTINEL = object()
_cache = _LEGACY_CACHE_SENTINEL
_CACHE_TTL = 5.0


def _blacklist(account_id: int | None = None) -> dict:
    global _cache
    if _cache is not _LEGACY_CACHE_SENTINEL:
        _cache_by_acc.clear()
        _cache = _LEGACY_CACHE_SENTINEL
    aid = _pan_mgr.resolve_account_id(account_id)
    now = time.time()
    cached = _cache_by_acc.get(aid)
    if cached is None or now - cached[1] > _CACHE_TTL:
        rows = db.query("SELECT * FROM blacklist WHERE account_id=?", (aid,))
        data: dict[str, list] = {"channel": [], "keyword": [], "file_pattern": [], "allow": []}
        for r in rows:
            t = r["type"]
            if t == "file_pattern":
                try:
                    data[t].append((r["value"], re.compile(r["value"], re.IGNORECASE)))
                except re.error:
                    continue
            elif t in data:
                data[t].append(r["value"])
        _cache_by_acc[aid] = (data, now)
        return data
    return cached[0]


def invalidate(account_id: int | None = None):
    """黑名单变更后立即失效缓存（否则最多 5 秒内仍用旧名单）。"""
    if account_id is None:
        _cache_by_acc.clear()
    else:
        _cache_by_acc.pop(_pan_mgr.resolve_account_id(account_id), None)


def _norm_channel(s: str) -> str:
    """频道名归一化：统一去掉 @ 前缀再比较。用户添加黑名单时常写成 @xxx，
    而库内频道名不带 @——不归一化会让 @xxx 条目永远匹配不到（静默失效）。"""
    return (s or "").strip().lstrip("@").lower()


def match_allow(text: str, account_id: int | None = None) -> str:
    """消息级放行词：标题/正文包含任一放行词则跳过频道/关键词黑名单。

    返回命中的放行词（未命中返回空串）；文件级黑名单与体积下限仍照常生效。
    """
    low = (text or "")[:4000].lower()
    if not low:
        return ""
    for kw in _blacklist(account_id)["allow"]:
        hit = kw.strip().lower() if kw else ""
        if hit and hit in low:
            return kw
    return ""


def _channel_entry_hits(entry: str, ch_norm: str) -> bool:
    """频道黑名单条目匹配：默认子串匹配；以 = 开头表示精确匹配（=频道名）。"""
    raw = str(entry or "").strip()
    if not raw:
        return False
    if raw.startswith("="):
        return _norm_channel(raw[1:]) == ch_norm
    return _norm_channel(raw) in ch_norm


def check_message(text: str, channel: str | None = None, account_id: int | None = None) -> tuple[bool, str, str]:
    """消息级检查：放行词 → 频道黑名单 → 标题关键词。返回 (blocked, rule_type, rule_value)。"""
    if match_allow(text, account_id=account_id):
        return False, "", ""
    bl = _blacklist(account_id)
    if channel:
        ch_norm = _norm_channel(channel)
        for ch in bl["channel"]:
            if _channel_entry_hits(ch, ch_norm):
                return True, "channel", ch
    text = (text or "")[:4000]  # 与 classifier 同口径：截断超长文本再匹配
    low = text.lower()          # 只转一次小写：关键词可能上百条，避免每条重复转换
    for kw in bl["keyword"]:
        hit = kw.strip().lower() if kw else ""
        if hit and hit in low:  # 空白条目直接跳过，避免误拦所有消息
            return True, "keyword", kw
    return False, "", ""


def check_files(file_names: list[str], total_size: int, account_id: int | None = None) -> tuple[bool, str, str]:
    """分享内容检查：文件名正则 + 体积下限。返回 (blocked, rule_type, rule_value)。"""
    aid = _pan_mgr.resolve_account_id(account_id)
    pats = _blacklist(aid)["file_pattern"]
    for name in file_names:
        for pat, rx in pats:
            if rx.search(name):
                return True, "file_pattern", pat
    try:
        min_size_gb = float(db.get_account_setting(aid, "min_size_gb", 0.2) or 0)
    except (TypeError, ValueError):
        min_size_gb = 0.2
    if min_size_gb > 0 and total_size > 0 and total_size < min_size_gb * (1 << 30):
        return True, "min_size", f"{min_size_gb}GB"
    return False, "", ""


def record_hit(channel, message_id, text, share_code, rule_type, rule_value, stage, account_id: int | None = None):
    aid = _pan_mgr.resolve_account_id(account_id)
    db.execute(
        "INSERT INTO blacklist_hits(account_id,channel,message_id,text,share_code,rule_type,rule_value,stage,created_at)"
        " VALUES(?,?,?,?,?,?,?,?,?)",
        (aid, channel, message_id, (text or "")[:2000], share_code or "", rule_type, rule_value, stage, time.time()),
    )
