"""自动归档「转存分类联动」辅助：文件顶层条目 → 转存分类映射与跨规则分类归属计算。

背景：自动归档规则只按「源目录 → 目标目录 + 总库/精确模式」移动文件，不看转存分类。
当多个总库（如 /电视剧 与 /动漫）存在同名剧目文件夹时，排在前面的总库规则会把同名文件
全部认领走。转存记录在成功落盘时保存了目标目录顶层条目 id（transfers.dest_ids：分享转存
由落盘反查写入，云下载完成时写入 115 任务返回的 file_id）与分类（transfers.category），
据此可把源目录里的文件反查到所属转存分类，让规则按分类精准认领。
"""
from __future__ import annotations

import json

from ... import database as db


def norm_move_dir(raw: str) -> str:
    """归一化网盘目录：去首尾空白并保证以 / 开头、无尾部 /。"""
    s = str(raw or "").strip()
    if not s:
        return ""
    return "/" + s.strip("/")


def build_transfer_category_map(account_id: int, source_dir: str) -> dict[str, str]:
    """构建「顶层条目 id → 转存分类」映射（仅取落到该源目录的成功转存记录，新记录优先）。"""
    src = norm_move_dir(source_dir)
    if not src:
        return {}
    rows = db.query(
        "SELECT dest_ids, category, target_dir FROM transfers "
        "WHERE account_id=? AND status='success' AND category<>'' AND dest_ids<>'' "
        "ORDER BY COALESCE(finished_at, created_at) DESC, id DESC",
        (int(account_id),),
    )
    out: dict[str, str] = {}
    for r in rows:
        if norm_move_dir(r["target_dir"]) != src:
            continue
        cat = str(r["category"] or "").strip()
        if not cat:
            continue
        try:
            ids = json.loads(r["dest_ids"] or "[]")
        except (TypeError, ValueError):
            continue
        if not isinstance(ids, list):
            continue
        for item in ids:
            sid = str(item or "").strip()
            if sid and sid not in out:
                out[sid] = cat
    return out


def claimed_categories_by_source(rules: list[dict]) -> dict[str, set[str]]:
    """收集各源目录上被「限定分类规则」明确认领的分类集合。

    未限定分类的规则需避开这些分类（显式分类规则优先，与规则排列顺序无关），
    防止同一源目录下混用限定/未限定规则时被排在前面的未限定规则抢走文件。
    """
    claimed: dict[str, set[str]] = {}
    for r in rules:
        cat = str(r.get("category") or "").strip()
        if not cat:
            continue
        src = norm_move_dir(r.get("source_dir", ""))
        if not src:
            continue
        claimed.setdefault(src, set()).add(cat)
    return claimed


def rule_category_args(rule: dict, claimed_by_source: dict[str, set[str]]) -> tuple[str, set[str]]:
    """返回单条规则的 (rule_category, exclude_categories)。"""
    cat = str(rule.get("category") or "").strip()
    if cat:
        return cat, set()
    src = norm_move_dir(rule.get("source_dir", ""))
    return "", set(claimed_by_source.get(src, set()))


__all__ = [
    "build_transfer_category_map",
    "claimed_categories_by_source",
    "norm_move_dir",
    "rule_category_args",
]
