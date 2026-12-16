"""媒体整理命名模板校验与安全渲染（从 media_parser 拆分的模板渲染子模块）。"""
from __future__ import annotations

import re
from typing import TYPE_CHECKING

from .media_patterns import (
    DEFAULT_MOVIE_TEMPLATE,
    DEFAULT_TV_TEMPLATE,
    _ALLOWED_TEMPLATE_FIELDS_MOVIE,
    _ALLOWED_TEMPLATE_FIELDS_TV,
    _FMT,
    _PLAIN_FIELD_RE,
)

if TYPE_CHECKING:
    from .media_parser import ParsedMedia

__all__ = ["format_media_target", "validate_organize_template"]


def validate_organize_template(template: str, kind: str = "movie") -> str:
    """校验命名模板仅包含白名单纯占位符（禁止属性访问、下标切片与格式说明符注入）。"""
    tpl = str(template or "").strip()
    if not tpl:
        return ""
    if len(tpl) > 400:
        raise ValueError("命名模板长度不能超过 400 字符")
    allowed = _ALLOWED_TEMPLATE_FIELDS_TV if kind == "tv" else _ALLOWED_TEMPLATE_FIELDS_MOVIE
    try:
        tokens = list(_FMT.parse(tpl))
    except ValueError as e:
        raise ValueError(f"命名模板花括号语法无效: {e}") from e

    for _, field_name, format_spec, conversion in tokens:
        if field_name is None:
            continue
        if conversion:
            raise ValueError(f"命名模板不支持转换标记 !{conversion}")
        if format_spec:
            raise ValueError(f"命名模板不支持自定义格式说明符 :{format_spec}")
        if not _PLAIN_FIELD_RE.fullmatch(field_name) or field_name not in allowed:
            raise ValueError(f"命名模板包含不支持或非法占位符 {{{field_name}}}")
    return tpl


def _render_safe_template(
    tpl: str,
    mapping: dict[str, str],
    kind: str,
    fallback_tpl: str,
) -> str:
    """逐段替换白名单占位符（绕开 `str.format_map` 属性/下标求值，异常时回退默认模板）。"""
    try:
        safe_tpl = validate_organize_template(tpl, kind=kind) or fallback_tpl
    except ValueError:
        safe_tpl = fallback_tpl

    tpl_clean = re.sub(r"\s*\(\{year\}\)", "{year_tag}", safe_tpl)
    out: list[str] = []
    for literal_text, field_name, _, _ in _FMT.parse(tpl_clean):
        if literal_text:
            out.append(literal_text)
        if field_name is not None:
            out.append(str(mapping.get(field_name, "")))
    return "".join(out)


def format_media_target(
    parsed: "ParsedMedia",
    settings: dict,
    tmdb_meta: dict | None = None,
) -> tuple[str, str]:
    """根据标准命名模板与（可选）TMDB 权威元数据生成 `(相对目录路径, 规范文件名)`。

    例：(`狂飙 (2023) [tmdbid=215403]/Season 01`, `狂飙 - S01E01.mkv`)
    """
    # 延迟导入避免 media_parser 与本模块互相导入时的循环依赖
    from .media_parser import sanitize_filename

    title = (tmdb_meta or {}).get("title") or parsed.title or "未命名媒体"
    year = str((tmdb_meta or {}).get("year") or parsed.year or "").strip()
    tmdb_id = (tmdb_meta or {}).get("tmdb_id") or parsed.tmdb_id
    media_type = (tmdb_meta or {}).get("media_type") or parsed.media_type or "movie"
    append_tmdb = bool(settings.get("media_append_tmdb_tag", True))

    safe_title = sanitize_filename(title)
    year_seg = f" ({year})" if year else ""
    tmdb_seg = f" [tmdbid={tmdb_id}]" if (append_tmdb and tmdb_id) else ""
    res_seg = f" - {parsed.resolution}" if parsed.resolution else ""
    part_seg = f" - {parsed.part}" if parsed.part else ""

    if media_type == "tv":
        season = 0 if parsed.is_special else (parsed.season if parsed.season is not None else 1)
        ep = parsed.episode if parsed.episode is not None else 1
        s00 = f"{season:02d}"
        if parsed.episode_end and parsed.episode_end > ep:
            e00 = f"{ep:02d}-E{parsed.episode_end:02d}"
        else:
            e00 = f"{ep:02d}"
        default_tpl = DEFAULT_TV_TEMPLATE
        tpl = str(settings.get("media_organize_template_tv") or default_tpl)
        mapping = {
            "title": safe_title,
            "year": year,
            "year_tag": year_seg,
            "tmdb_id": str(tmdb_id or ""),
            "tmdb_tag": tmdb_seg,
            "season": str(season),
            "season_00": s00,
            "episode": str(ep),
            "episode_00": e00,
            "part_tag": part_seg,
            "res_tag": res_seg,
            "resolution": parsed.resolution,
            "ext": parsed.ext,
        }
    else:
        default_tpl = DEFAULT_MOVIE_TEMPLATE
        tpl = str(settings.get("media_organize_template_movie") or default_tpl)
        mapping = {
            "title": safe_title,
            "year": year,
            "year_tag": year_seg,
            "tmdb_id": str(tmdb_id or ""),
            "tmdb_tag": tmdb_seg,
            "part_tag": part_seg,
            "res_tag": res_seg,
            "resolution": parsed.resolution,
            "ext": parsed.ext,
        }

    rendered = _render_safe_template(tpl, mapping, "tv" if media_type == "tv" else "movie", default_tpl)
    rendered = re.sub(r"\s{2,}", " ", rendered).strip("/")
    parts = [p for seg in rendered.split("/") if (p := sanitize_filename(seg))]
    if len(parts) >= 2:
        rel_dir = "/".join(parts[:-1])
        fname = parts[-1]
    else:
        rel_dir = sanitize_filename(f"{safe_title}{year_seg}{tmdb_seg}".strip()) or "unsorted"
        fname = parts[0] if parts else sanitize_filename(f"{safe_title or 'media'}{parsed.ext}")
    return rel_dir, fname
