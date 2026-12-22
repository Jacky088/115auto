"""自动归档「转存分类联动」辅助：文件顶层条目 → 转存分类映射与跨规则分类归属计算。

背景：自动归档规则只按「源目录 → 目标目录 + 总库/精确模式」移动文件，不看转存分类。
当多个总库（如 /电视剧 与 /动漫）存在同名剧目文件夹时，排在前面的总库规则会把同名文件
全部认领走。转存记录在成功落盘时保存了目标目录顶层条目 id（transfers.dest_ids：分享转存
由落盘反查写入，云下载完成时写入 115 任务返回的 file_id）与分类（transfers.category），
据此可把源目录里的文件反查到所属转存分类，让规则按分类精准认领。

两级反查：
- 顶层条目 id 映射（by_id）：转存记录 target_dir 与规则 source_dir 相同，文件按 _top_id 命中；
- 顶层目录名映射（by_folder）：转存记录 target_dir 是 source_dir 的直接子目录（一级父目录
  关系，例如路由转存到 /最近接收/动漫 而规则扫描 /最近接收），文件按 _top_folder_name 命中。
"""
from __future__ import annotations

import json

from ... import database as db
from ...pan115.auto_move_utils import extract_target_folder_name


def norm_move_dir(raw: str) -> str:
    """归一化网盘目录：去首尾空白、折叠连续 /，保证以 / 开头且无尾部 /。"""
    s = str(raw or "").strip()
    if not s:
        return ""
    segs = [seg for seg in s.split("/") if seg]
    return "/" + "/".join(segs) if segs else ""


def _parent_dir(norm: str) -> str:
    """归一化目录的一级父目录；顶层目录（如 /最近接收）返回空串。"""
    if not norm or "/" not in norm[1:]:
        return ""
    return norm.rsplit("/", 1)[0]


def build_transfer_category_context(account_id: int, source_dir: str) -> tuple[dict[str, str], dict[str, str]]:
    """构建 (顶层条目 id → 分类, 一级子目录名 → 分类) 映射（仅取落到源目录及其一级子目录的成功记录，新记录优先）。"""
    src = norm_move_dir(source_dir)
    if not src:
        return {}, {}
    rows = db.query(
        "SELECT dest_ids, category, target_dir FROM transfers "
        "WHERE account_id=? AND status='success' AND category<>'' "
        "ORDER BY COALESCE(finished_at, created_at) DESC, id DESC",
        (int(account_id),),
    )
    by_id: dict[str, str] = {}
    by_folder: dict[str, str] = {}
    ambiguous_folders: set[str] = set()
    for r in rows:
        td = norm_move_dir(r["target_dir"])
        cat = str(r["category"] or "").strip()
        if not cat or not td:
            continue
        same_dir = td == src
        child_dir = (not same_dir) and _parent_dir(td) == src
        if not same_dir and not child_dir:
            continue
        if child_dir:
            folder = td.rsplit("/", 1)[-1]
            if folder and folder not in ambiguous_folders:
                if folder not in by_folder:
                    by_folder[folder] = cat
                elif by_folder[folder] != cat:
                    # 同一子目录存在多种分类的历史记录时视为歧义，避免单条最新记录覆盖整个目录
                    by_folder.pop(folder, None)
                    ambiguous_folders.add(folder)
        if not same_dir or not r["dest_ids"]:
            continue
        try:
            ids = json.loads(r["dest_ids"] or "[]")
        except (TypeError, ValueError):
            continue
        if not isinstance(ids, list):
            continue
        for item in ids:
            sid = str(item or "").strip()
            if sid and sid not in by_id:
                by_id[sid] = cat
    return by_id, by_folder


def build_transfer_category_map(account_id: int, source_dir: str) -> dict[str, str]:
    """构建「顶层条目 id → 转存分类」映射（仅取落到该源目录的成功转存记录，新记录优先）。"""
    return build_transfer_category_context(account_id, source_dir)[0]


def _rule_effective_mode(rule: dict, global_mode: str) -> str:
    rm = str(rule.get("mode") or "default").strip().lower()
    return rm if rm in ("library", "exact") else (global_mode if global_mode in ("library", "exact") else "library")


def claimed_categories_by_source(rules: list[dict], cloud_dirs: list[str] | None = None,
                                 global_mode: str = "library") -> dict[str, set[str]]:
    """收集各源目录上被「有效且限定分类规则」明确认领的分类集合。

    未限定分类的规则需避开这些分类（显式分类规则优先，与规则排列顺序无关），
    防止同一源目录下混用限定/未限定规则时被排在前面的未限定规则抢走文件。

    只统计真正会执行的规则：已停用、源目录为空、精确模式提取不到关键词、
    云下载模式但源目录已不是当前云下载目录的规则不会认领任何文件，不参与排他，
    避免失效规则把某分类「占坑」后导致同源目录未限定规则也跳过该分类（两边都不动）。
    """
    claimed: dict[str, set[str]] = {}
    cd_norm = {norm_move_dir(d) for d in (cloud_dirs or [])} if cloud_dirs is not None else None
    for r in rules:
        cat = str(r.get("category") or "").strip()
        if not cat:
            continue
        if "enabled" in r and not r.get("enabled"):
            continue
        src = norm_move_dir(r.get("source_dir", ""))
        if not src:
            continue
        if r.get("dir_match"):
            if cd_norm is not None and src not in cd_norm:
                continue
        if _rule_effective_mode(r, global_mode) == "exact":
            kw = str(r.get("keyword") or "").strip() or extract_target_folder_name(str(r.get("target_dir") or ""))
            if not kw:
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
    "build_transfer_category_context",
    "build_transfer_category_map",
    "claimed_categories_by_source",
    "norm_move_dir",
    "rule_category_args",
]
