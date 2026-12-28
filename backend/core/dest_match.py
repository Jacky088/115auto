"""落盘顶层条目匹配：按标题/文件名在目标目录条目中定位对应的顶层条目。

用于两处：
- 云下载完成时 115 任务未返回 file_id 的兜底定位（取目标目录中的文件/文件夹条目 id）；
- 历史成功记录补全 dest_ids（旧记录无落盘条目，导致自动归档分类联动无法反查）。
匹配采取保守策略：最高分并列（多个条目同样像）时放弃，避免张冠李戴。
"""
from __future__ import annotations

import re

_NON_WORD_RE = re.compile(r"[^\w\u4e00-\u9fa5]+")
_CN_RE = re.compile(r"[\u4e00-\u9fa5]+")
_EP_SXXEXX_RE = re.compile(r"(?:^|[^a-z0-9])s(\d{1,2})[\s._-]*e(\d{1,3})(?![0-9])", re.I)
_EP_CN_RE = re.compile(r"第\s*(\d{1,3})\s*[集话話期]")
_EP_BARE_RE = re.compile(r"(?:^|[^a-z0-9])(?:ep|e)[\s._-]*(\d{1,3})(?![0-9])", re.I)


def _clean(s: str) -> str:
    return _NON_WORD_RE.sub("", str(s or "").lower())


def title_keys(*names: str) -> list[str]:
    """从标题/文件名提取匹配键：完整清洗串 + 最长中文主体。"""
    keys: list[str] = []
    for n in names:
        raw = str(n or "").strip()
        if not raw:
            continue
        full = _clean(raw)
        if len(full) >= 3 and full not in keys:
            keys.append(full)
        cn_chunks = _CN_RE.findall(raw)
        if cn_chunks:
            subj = _clean(max(cn_chunks, key=len))
            if len(subj) >= 2 and subj not in keys:
                keys.append(subj)
    return keys


def episode_signatures(s: str) -> set[tuple[int | None, int]]:
    """提取集号标识：(季号或 None, 集号)。支持 S01E26 / 第26集 / E26 / EP26。"""
    raw = str(s or "")
    out: set[tuple[int | None, int]] = set()
    for m in _EP_SXXEXX_RE.finditer(raw):
        out.add((int(m.group(1)), int(m.group(2))))
    for m in _EP_CN_RE.finditer(raw):
        out.add((None, int(m.group(1))))
    for m in _EP_BARE_RE.finditer(raw):
        out.add((None, int(m.group(1))))
    return out


def _episode_relation(title_sigs: set[tuple[int | None, int]],
                      entry_sigs: set[tuple[int | None, int]]) -> int:
    """1=集号匹配；-1=双方都有集号且互不兼容；0=任一方无集号（交由标题相似度判断）。"""
    if not title_sigs or not entry_sigs:
        return 0
    # 双方都识别出明确季号时以 (季, 集) 为准，避免「S02E01 标题」被条目附带的「第1集」误放行
    t_known = {(s, e) for s, e in title_sigs if s is not None}
    e_known = {(s, e) for s, e in entry_sigs if s is not None}
    if t_known and e_known:
        return 1 if (t_known & e_known) else -1
    for ts, te in title_sigs:
        for es, ee in entry_sigs:
            if te == ee and (ts is None or es is None or ts == es):
                return 1
    return -1


def best_score(entry_name: str, names) -> int:
    """计算单个目录条目名与候选标题集合的最高匹配分（100=完全相等，80-95=键在条目中，60-75=条目在键中）。

    额外做集号校验：双方都带集号时，集号不兼容直接判 0 分；集号一致则加权，避免同剧多集
    在「补全落盘记录」时因中文主体相同而并列放弃（如 新聊斋 S01E25 与 S01E26）。
    """
    keys = title_keys(*names)
    ec = _clean(str(entry_name or ""))
    if not keys or not ec:
        return 0
    best = 0
    for k in keys:
        if ec == k:
            best = max(best, 100)
        elif len(k) >= 3 and k in ec:
            best = max(best, 80 + min(len(k), 15))
        elif len(ec) >= 3 and ec in k:
            best = max(best, 60 + min(len(ec), 15))
    if not best:
        return 0
    title_sigs: set[tuple[int | None, int]] = set()
    for n in (names or ()):
        title_sigs |= episode_signatures(n)
    rel = _episode_relation(title_sigs, episode_signatures(entry_name))
    if rel < 0:
        return 0
    if rel > 0:
        best += 30
    return best


def pick_dest_entry(entries: list[dict], names) -> dict | None:
    """在目标目录条目中挑选与给定标题最匹配的唯一条目；无把握时返回 None。"""
    if not title_keys(*names) or not entries:
        return None
    scored: list[tuple[int, dict]] = []
    for e in entries:
        if not isinstance(e, dict):
            continue
        score = best_score(str(e.get("name") or ""), names)
        if score > 0:
            scored.append((score, e))
    if not scored:
        return None
    scored.sort(key=lambda x: x[0], reverse=True)
    if len(scored) > 1 and scored[0][0] == scored[1][0]:
        return None
    return scored[0][1]


__all__ = ["best_score", "episode_signatures", "pick_dest_entry", "title_keys"]
