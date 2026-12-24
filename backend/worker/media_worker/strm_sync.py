"""外挂字幕本地镜像同步与孤儿字幕/索引清理辅助模块。"""
from __future__ import annotations

import os
from pathlib import Path

import httpx

from ...core import logstream
from ...core.media_parser import SUBTITLE_EXTENSIONS
from ...core.tmdb_scraper import sanitize_filename
from ...pan115 import direct_link, manager as _pan_mgr
from . import strm_index

MAX_SUBTITLE_BYTES = 30 * 1024 * 1024  # 30MB 安全上限


def _cleanup_companion_subtitles(parent_dir: Path, stem: str) -> int:
    """删除与指定视频 stem 匹配的本地外挂字幕（保留 `.zh.ass` 等语言后缀）。"""
    if not stem or not parent_dir.is_dir():
        return 0
    removed = 0
    prefix_exact = stem.lower()
    for p in list(parent_dir.iterdir()):
        if not p.is_file():
            continue
        ext = p.suffix.lower()
        if ext not in SUBTITLE_EXTENSIONS:
            continue
        name_low = p.name.lower()
        base_no_ext = name_low[:-len(ext)]
        # 匹配 stem.ext 或 stem.lang.ext（如 .zh.ass / .chi.srt）
        if base_no_ext == prefix_exact or base_no_ext.startswith(prefix_exact + "."):
            try:
                p.unlink()
                removed += 1
            except OSError:
                pass
    return removed


def cleanup_strm_and_companions(strm_path: Path, account_id: int | None = None) -> int:
    """删除 `.strm` 文件时同步清理同 stem 本地外挂字幕及 `media_strm_index` 记录。"""
    aid = _pan_mgr.resolve_account_id(account_id)
    removed = 0
    try:
        if strm_path.is_file():
            strm_path.unlink()
            removed += 1
    except OSError:
        pass
    removed += _cleanup_companion_subtitles(strm_path.parent, strm_path.stem)
    try:
        strm_index.delete_index_by_strm_path(aid, str(strm_path.resolve()))
    except Exception:
        pass
    return removed


def _download_subtitle_atomic(url: str, target_path: Path, ua: str, expected_size: int = 0) -> bool:
    """低频原子下载单个字幕文件：携带与取链完全一致的 UA、30MB 上限、先写 `.tmp` 再替换。"""
    if expected_size > MAX_SUBTITLE_BYTES:
        return False
    tmp_path = target_path.with_name(f".{target_path.name}.{os.getpid()}.tmp")
    headers = {"User-Agent": ua or direct_link.DEFAULT_DESKTOP_UA}
    total = 0
    try:
        target_path.parent.mkdir(parents=True, exist_ok=True)
        with httpx.Client(timeout=20.0, follow_redirects=True) as client:
            with client.stream("GET", url, headers=headers) as resp:
                if resp.status_code != 200:
                    raise RuntimeError(f"HTTP {resp.status_code}")
                cl = resp.headers.get("content-length", "")
                if cl.isdigit() and int(cl) > MAX_SUBTITLE_BYTES:
                    raise RuntimeError("字幕超过 30MB 上限")
                with open(tmp_path, "wb") as fh:
                    for chunk in resp.iter_bytes(65536):
                        if not chunk:
                            continue
                        total += len(chunk)
                        if total > MAX_SUBTITLE_BYTES:
                            raise RuntimeError("字幕流超过 30MB 上限")
                        fh.write(chunk)
        if total == 0:
            tmp_path.unlink(missing_ok=True)
            return False
        os.replace(tmp_path, target_path)
        return True
    except Exception:
        try:
            tmp_path.unlink(missing_ok=True)
        except OSError:
            pass
        raise


def sync_subtitles_for_item(
    *,
    account_id: int,
    target_dir: Path,
    video_stem: str,
    subtitles: list[dict],
    settings: dict,
    video_pan_dir: str = "",
) -> list[str]:
    """将云端配套外挂字幕同步到 `.strm` 同级目录（严格走统一取链入口 `resolve_play_url`）。

    海外隔离模式下同样只走 OpenList 内网 `fs_get`，失败跳过并告警，绝不回退 Cookie。
    """
    if not bool(settings.get("media_strm_sync_subtitles", True)) or not subtitles:
        return []
    safe_stem = sanitize_filename(video_stem) or "video"
    synced_paths: list[str] = []
    target_root = target_dir.resolve()
    for sub in subtitles:
        if not isinstance(sub, dict):
            continue
        sub_name = str(sub.get("name") or "").strip()
        sub_ext = str(sub.get("ext") or os.path.splitext(sub_name)[1]).lower()
        if sub_ext not in SUBTITLE_EXTENSIONS:
            continue
        lang_tag = str(sub.get("lang_tag") or "")
        sub_size = int(sub.get("size") or 0)
        if sub_size > MAX_SUBTITLE_BYTES:
            logstream.warn("strm", f"跳过超大外挂字幕（>{MAX_SUBTITLE_BYTES // (1024 * 1024)}MB）：{sub_name}", account_id=account_id)
            continue
        local_name = sanitize_filename(f"{safe_stem}{lang_tag}{sub_ext}")
        if not local_name:
            continue
        dest = (target_dir / local_name).resolve()
        if not dest.is_relative_to(target_root):
            continue
        # 本地已存在且大小一致则跳过重复下载
        try:
            if dest.is_file() and sub_size > 0 and dest.stat().st_size == sub_size:
                synced_paths.append(str(dest))
                continue
        except OSError:
            pass

        sub_pc = str(sub.get("pick_code") or "").strip()
        sub_pan_path = str(sub.get("pan_path") or "").strip()
        if not sub_pan_path and video_pan_dir and sub_name:
            sub_pan_path = f"{video_pan_dir.rstrip('/')}/{sub_name}"
        if not sub_pc and not sub_pan_path:
            continue
        try:
            resolved = direct_link.resolve_play_url(
                account_id=account_id,
                pick_code=sub_pc,
                raw_ua=direct_link.DEFAULT_DESKTOP_UA,
                settings=settings,
                pan_path_hint=sub_pan_path,
                is_probe=False,
            )
            ok = _download_subtitle_atomic(
                resolved.url,
                dest,
                ua=resolved.ua or direct_link.DEFAULT_DESKTOP_UA,
                expected_size=sub_size,
            )
            if ok:
                synced_paths.append(str(dest))
        except direct_link.DirectLinkError as exc:
            logstream.warn("strm", f"同步外挂字幕跳过（{sub_name}）：{exc}", account_id=account_id)
        except Exception as exc:
            logstream.warn("strm", f"下载外挂字幕失败（{sub_name}）：{exc}", account_id=account_id)
    return synced_paths
