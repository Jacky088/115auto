"""外挂字幕与视频主文件的配对匹配（从 media_parser 拆分的字幕子模块）。"""
from __future__ import annotations

import os
import re

from ..pan115.client import normalize_title, strip_duplicate_suffix
from .media_patterns import SUBTITLE_EXTENSIONS, _SUB_LANG_TOKENS

__all__ = ["match_subtitle_for_video"]


def match_subtitle_for_video(video_name: str, sub_names: list[str]) -> list[tuple[str, str]]:
    """在同一目录内匹配与视频主文件配套的外挂字幕，返回 [(原字幕文件名, 语言后缀如 '.chs')]。"""
    # 延迟导入避免与 media_parser 互相导入时的循环依赖
    from .media_parser import parse_media_filename

    v_clean, _ = strip_duplicate_suffix(video_name)
    v_stem = os.path.splitext(v_clean)[0]
    if not v_stem:
        return []
    v_norm = normalize_title(v_stem, fuzzy_t2s=True)
    v_parsed = parse_media_filename(v_clean)
    matched: list[tuple[str, str]] = []
    for sn in sub_names:
        s_clean, _ = strip_duplicate_suffix(sn)
        s_root, s_ext = os.path.splitext(s_clean)
        if s_ext.lower() not in SUBTITLE_EXTENSIONS:
            continue
        lang_tag = ""
        is_hit = False
        # 方式 1：原前缀直接匹配（兼容带语言标签 `片名.S01E01.chs.ass`）
        if s_root == v_stem:
            is_hit = True
        elif s_root.lower().startswith(v_stem.lower() + "."):
            is_hit = True
            suffix = s_root[len(v_stem) + 1:].strip(".")
            parts = [p for p in suffix.split(".") if p]
            lang_parts = [p for p in parts if p.lower() in _SUB_LANG_TOKENS or len(p) <= 10]
            if lang_parts:
                lang_tag = "." + ".".join(lang_parts[:2])
        else:
            # 方式 2：归一化比对（忽略点号/下划线/空格差异）。
            # 前缀命中时若尾部紧跟数字，必须与视频集数一致（含零填充差异）才放行，
            # 防止 E2 的视频误配 E21 的字幕（如「番名 2」vs「番名 21」）
            s_norm = normalize_title(s_root, fuzzy_t2s=True)
            is_hit = s_norm == v_norm and bool(v_norm)
            if not is_hit and v_norm and s_norm.startswith(v_norm):
                tail = s_norm[len(v_norm):]
                if not tail[:1].isdigit():
                    is_hit = True
                else:
                    tail_num = re.match(r"\d+", tail)
                    if (v_parsed.episode is not None and tail_num
                            and int(tail_num.group(0)) == int(v_parsed.episode)):
                        is_hit = True
            if not is_hit and v_parsed.media_type == "tv" and v_parsed.episode is not None:
                # 方式 3：同目录按季/集号兜底配对（解决 `狂飙.S01E01.2160p.mkv` 与 `狂飙.S01E01.chs.ass`）
                s_parsed = parse_media_filename(s_clean)
                if (
                    s_parsed.episode == v_parsed.episode
                    and (s_parsed.season if s_parsed.season is not None else 1)
                    == (v_parsed.season if v_parsed.season is not None else 1)
                ):
                    vn_t = normalize_title(v_parsed.title, fuzzy_t2s=True)
                    sn_t = normalize_title(s_parsed.title, fuzzy_t2s=True)
                    if not sn_t or not vn_t or sn_t == vn_t or sn_t in vn_t or vn_t in sn_t:
                        is_hit = True
            if is_hit and "." in s_root:
                parts = [x.strip() for x in s_root.split(".") if x.strip()]
                lang_parts: list[str] = []
                for tok in reversed(parts[1:]):
                    if tok.lower() in _SUB_LANG_TOKENS:
                        lang_parts.insert(0, tok)
                    else:
                        break
                if lang_parts:
                    lang_tag = "." + ".".join(lang_parts)
        if is_hit:
            matched.append((sn, lang_tag))
    return matched
