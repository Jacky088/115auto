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


def best_score(entry_name: str, names) -> int:
    """计算单个目录条目名与候选标题集合的最高匹配分（100=完全相等，80-95=键在条目中，60-75=条目在键中）。"""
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
    return best


def pick_dest_entry(entries: list[dict], names) -> dict | None:
    """在目标目录条目中挑选与给定标题最匹配的唯一条目；无把握时返回 None。"""
    keys = title_keys(*names)
    if not keys or not entries:
        return None
    scored: list[tuple[int, dict]] = []
    for e in entries:
        if not isinstance(e, dict):
            continue
        score = best_score(str(e.get("name") or ""), keys)
        if score > 0:
            scored.append((score, e))
    if not scored:
        return None
    scored.sort(key=lambda x: x[0], reverse=True)
    if len(scored) > 1 and scored[0][0] == scored[1][0]:
        return None
    return scored[0][1]


__all__ = ["best_score", "pick_dest_entry", "title_keys"]
