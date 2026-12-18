"""TMDB 本地 NFO 元数据与海报持久化生成模块。"""
from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from pathlib import Path
from xml.dom import minidom

from .. import config
from .media_parser import sanitize_filename

_XML_CTRL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


def _ts():
    """延迟获取 tmdb_scraper 门面，避免循环导入并确保单测 patch 生效。"""
    from . import tmdb_scraper
    return tmdb_scraper


def compute_local_meta_dir(show_rel_dir: str, custom_root: str = "") -> Path:
    """安全解析本地 `.nfo`/海报持久化存储目录（防止路径穿越）。"""
    base = Path(custom_root.strip()).expanduser() if (custom_root or "").strip() else config.MEDIA_META_DIR
    base = base.resolve()
    base.mkdir(parents=True, exist_ok=True)
    safe_segs = [sanitize_filename(seg) for seg in (show_rel_dir or "").replace("\\", "/").split("/") if seg.strip() and seg not in (".", "..")]
    target = base.joinpath(*safe_segs) if safe_segs else base / "unsorted"
    resolved = target.resolve()
    if not resolved.is_relative_to(base):
        resolved = base / sanitize_filename(show_rel_dir or "unsorted")
    resolved.mkdir(parents=True, exist_ok=True)
    return resolved


def _pretty_xml(root: ET.Element) -> str:
    raw = ET.tostring(root, encoding="utf-8")
    parsed = minidom.parseString(raw)
    return parsed.toprettyxml(indent="  ", encoding="utf-8").decode("utf-8")


def _add_el(parent: ET.Element, tag: str, text: str | int | float | None) -> ET.Element:
    el = ET.SubElement(parent, tag)
    if text is not None:
        cleaned = _XML_CTRL_RE.sub("", str(text))
        if cleaned != "":
            el.text = cleaned
    return el


def build_movie_nfo(detail: dict) -> str:
    root = ET.Element("movie")
    _add_el(root, "title", detail.get("title") or detail.get("name"))
    _add_el(root, "originaltitle", detail.get("original_title") or detail.get("original_name"))
    _add_el(root, "plot", detail.get("overview"))
    _add_el(root, "outline", (detail.get("overview") or "")[:160])
    rel = str(detail.get("release_date") or "")
    _add_el(root, "premiered", rel)
    _add_el(root, "year", rel[:4] if len(rel) >= 4 else "")
    _add_el(root, "rating", round(float(detail.get("vote_average") or 0), 1))
    _add_el(root, "votes", detail.get("vote_count") or 0)
    _add_el(root, "tmdbid", detail.get("id"))
    ext_ids = detail.get("external_ids") or {}
    if ext_ids.get("imdb_id") or detail.get("imdb_id"):
        _add_el(root, "imdbid", ext_ids.get("imdb_id") or detail.get("imdb_id"))
    uid = _add_el(root, "uniqueid", detail.get("id"))
    uid.set("type", "tmdb")
    uid.set("default", "true")
    for g in (detail.get("genres") or []):
        if g.get("name"):
            _add_el(root, "genre", g["name"])
    for c in ((detail.get("credits") or {}).get("cast") or [])[:10]:
        if c.get("name"):
            ac = ET.SubElement(root, "actor")
            _add_el(ac, "name", c["name"])
            _add_el(ac, "role", c.get("character") or "")
    return _pretty_xml(root)


def build_tvshow_nfo(detail: dict) -> str:
    root = ET.Element("tvshow")
    _add_el(root, "title", detail.get("name") or detail.get("title"))
    _add_el(root, "originaltitle", detail.get("original_name") or detail.get("original_title"))
    _add_el(root, "plot", detail.get("overview"))
    rel = str(detail.get("first_air_date") or "")
    _add_el(root, "premiered", rel)
    _add_el(root, "year", rel[:4] if len(rel) >= 4 else "")
    _add_el(root, "status", detail.get("status") or "")
    _add_el(root, "rating", round(float(detail.get("vote_average") or 0), 1))
    _add_el(root, "tmdbid", detail.get("id"))
    uid = _add_el(root, "uniqueid", detail.get("id"))
    uid.set("type", "tmdb")
    uid.set("default", "true")
    for g in (detail.get("genres") or []):
        if g.get("name"):
            _add_el(root, "genre", g["name"])
    for c in ((detail.get("credits") or {}).get("cast") or [])[:10]:
        if c.get("name"):
            ac = ET.SubElement(root, "actor")
            _add_el(ac, "name", c["name"])
            _add_el(ac, "role", c.get("character") or "")
    return _pretty_xml(root)


def build_season_nfo(tv_detail: dict, season_num: int) -> str:
    root = ET.Element("season")
    s_info = next(
        (s for s in (tv_detail.get("seasons") or []) if int(s.get("season_number") or 0) == season_num),
        {},
    )
    _add_el(root, "seasonnumber", season_num)
    _add_el(root, "title", s_info.get("name") or f"第 {season_num} 季")
    _add_el(root, "plot", s_info.get("overview") or "")
    ad = str(s_info.get("air_date") or "")
    _add_el(root, "premiered", ad)
    _add_el(root, "year", ad[:4] if len(ad) >= 4 else "")
    return _pretty_xml(root)


def build_episode_nfo(ep_info: dict, season_num: int, ep_num: int) -> str:
    root = ET.Element("episodedetails")
    _add_el(root, "title", ep_info.get("name") or f"第 {ep_num} 集")
    _add_el(root, "season", season_num)
    _add_el(root, "episode", ep_num)
    _add_el(root, "plot", ep_info.get("overview") or "")
    _add_el(root, "aired", ep_info.get("air_date") or "")
    _add_el(root, "rating", round(float(ep_info.get("vote_average") or 0), 1))
    if ep_info.get("id"):
        uid = _add_el(root, "uniqueid", ep_info["id"])
        uid.set("type", "tmdb")
        uid.set("default", "true")
    return _pretty_xml(root)


def save_local_metadata(
    meta_root_dir: Path,
    detail: dict,
    kind: str,
    season_nums: list[int] | None = None,
    episode_items: list[tuple[int, int, str]] | None = None,
    api_key: str = "",
    write_nfo: bool = True,
    download_poster: bool = True,
) -> dict:
    """将权威 `.nfo` 与海报/背景图仅写入本地持久化目录（零 115 上传请求）。"""
    saved_files: list[str] = []
    meta_root_dir.mkdir(parents=True, exist_ok=True)

    if write_nfo:
        if kind == "movie":
            import shutil
            stale_tv = meta_root_dir / "tvshow.nfo"
            if stale_tv.is_file():
                stale_tv.unlink(missing_ok=True)
            for sdir in meta_root_dir.glob("Season *"):
                if sdir.is_dir():
                    shutil.rmtree(sdir, ignore_errors=True)
            nfo_path = meta_root_dir / "movie.nfo"
            nfo_path.write_text(build_movie_nfo(detail), encoding="utf-8")
            saved_files.append(str(nfo_path))
        else:
            stale_mv = meta_root_dir / "movie.nfo"
            if stale_mv.is_file():
                stale_mv.unlink(missing_ok=True)
            tv_nfo = meta_root_dir / "tvshow.nfo"
            tv_nfo.write_text(build_tvshow_nfo(detail), encoding="utf-8")
            saved_files.append(str(tv_nfo))

            tv_id = int(detail.get("id") or 0)
            season_ep_map: dict[int, dict[int, dict]] = {}
            for sn in sorted(set(season_nums or [1])):
                s_dir = meta_root_dir / f"Season {sn:02d}"
                s_dir.mkdir(parents=True, exist_ok=True)
                s_nfo = s_dir / "season.nfo"
                s_nfo.write_text(build_season_nfo(detail, sn), encoding="utf-8")
                saved_files.append(str(s_nfo))
                if tv_id and api_key:
                    eps = _ts().get_tv_season_episodes(tv_id, sn, api_key)
                    season_ep_map[sn] = {int(e.get("episode_number") or 0): e for e in eps if e.get("episode_number")}

            for sn, epn, ep_stem in (episode_items or []):
                s_dir = meta_root_dir / f"Season {sn:02d}"
                s_dir.mkdir(parents=True, exist_ok=True)
                ep_info = season_ep_map.get(sn, {}).get(epn, {"episode_number": epn})
                safe_ep_stem = sanitize_filename(ep_stem) or f"S{sn:02d}E{epn:02d}"
                ep_nfo_path = s_dir / f"{safe_ep_stem}.nfo"
                ep_nfo_path.write_text(build_episode_nfo(ep_info, sn, epn), encoding="utf-8")
                saved_files.append(str(ep_nfo_path))

    poster_rel = ""
    if download_poster:
        pp = str(detail.get("poster_path") or "").strip()
        bp = str(detail.get("backdrop_path") or "").strip()

        def _img_cached(img_path: Path, src_rel: str, sidecar: Path) -> bool:
            """图片已存在且来源路径未变化时跳过重复下载（.src 边车文件记录来源路径）。"""
            try:
                if not img_path.is_file() or img_path.stat().st_size <= 0:
                    return False
                return sidecar.is_file() and sidecar.read_text(encoding="utf-8").strip() == src_rel
            except OSError:
                return False

        if pp:
            p_file = meta_root_dir / "poster.jpg"
            p_src = meta_root_dir / ".poster.src"
            if not _img_cached(p_file, pp, p_src):
                img_bytes = _ts().tmdb_download_image(pp, size="w500")
                if img_bytes:
                    p_file.write_bytes(img_bytes)
                    try:
                        p_src.write_text(pp, encoding="utf-8")
                    except OSError:
                        pass
            if p_file.exists() and p_file.stat().st_size > 0:
                saved_files.append(str(p_file))
                poster_rel = str(p_file)
        if bp:
            b_file = meta_root_dir / "fanart.jpg"
            b_src = meta_root_dir / ".fanart.src"
            if not _img_cached(b_file, bp, b_src):
                bg_bytes = _ts().tmdb_download_image(bp, size="w780")
                if bg_bytes:
                    b_file.write_bytes(bg_bytes)
                    try:
                        b_src.write_text(bp, encoding="utf-8")
                    except OSError:
                        pass
            if b_file.exists() and b_file.stat().st_size > 0:
                saved_files.append(str(b_file))

    return {"meta_dir": str(meta_root_dir), "files": saved_files, "poster_local": poster_rel}
