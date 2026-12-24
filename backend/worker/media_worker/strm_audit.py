"""STRM 待重建标记与纯本地 `.strm` 一致性抽样检测（零网络 / 零 115 请求）。"""
from __future__ import annotations

import re
import time
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from ... import database as db
from ...pan115 import manager as _pan_mgr

_GW_PATH_RE = re.compile(r"^/api/strm/play/(\d+)/([A-Za-z0-9]{6,64})(?:/|$)")
REBUILD_FLAG_KEY = "media_strm_rebuild_needed"


def has_existing_strm_history(account_id: int | None = None) -> bool:
    """判断当前工作区是否已有历史 `.strm` 记录（空库变更不误报）。"""
    aid = _pan_mgr.resolve_account_id(account_id)
    r_idx = db.query("SELECT 1 FROM media_strm_index WHERE account_id=? LIMIT 1", (aid,), one=True)
    if r_idx:
        return True
    r_log = db.query(
        "SELECT 1 FROM media_strm_logs WHERE account_id=? AND action IN ('generate','rebuild') LIMIT 1",
        (aid,),
        one=True,
    )
    if r_log:
        return True
    rep = db.get_account_setting(aid, "media_strm_last_report", None)
    return isinstance(rep, dict) and int(rep.get("files_written") or 0) > 0


def get_strm_rebuild_needed(account_id: int | None = None) -> dict | None:
    aid = _pan_mgr.resolve_account_id(account_id)
    val = db.get_account_setting(aid, REBUILD_FLAG_KEY, None)
    if isinstance(val, dict) and val.get("reason"):
        return val
    return None


def mark_strm_rebuild_needed(
    account_id: int | None,
    reason: str,
    label: str,
    *,
    force: bool = False,
) -> dict | None:
    aid = _pan_mgr.resolve_account_id(account_id)
    if not force and not has_existing_strm_history(aid):
        return None
    payload = {
        "reason": str(reason)[:48],
        "label": str(label)[:160],
        "at": time.time(),
    }
    db.set_account_setting(aid, REBUILD_FLAG_KEY, payload)
    return payload


def clear_strm_rebuild_needed(account_id: int | None = None) -> None:
    aid = _pan_mgr.resolve_account_id(account_id)
    if get_strm_rebuild_needed(aid) is not None:
        db.set_account_setting(aid, REBUILD_FLAG_KEY, None)


def detect_strm_config_change(old_settings: dict, new_data: dict) -> tuple[str, str] | None:
    """比较保存前后的关键 STRM 模板参数；有实质变更时返回 `(reason, label)`。"""
    from . import strm

    old_mode = strm.resolve_strm_mode(old_settings)
    eff_new = dict(old_settings)
    eff_new.update(new_data)
    new_mode = strm.resolve_strm_mode(eff_new)

    if "media_strm_mode" in new_data and new_mode != old_mode:
        target_name = "内置 302 网关模式" if new_mode == "gateway" else "OpenList /d/ 兼容模式"
        return ("mode_switch", f"播放模式已切换为「{target_name}」")

    if new_mode == "gateway":
        old_gw = strm.normalize_gateway_url(old_settings.get("media_strm_gateway_url") or "")
        new_gw = strm.normalize_gateway_url(eff_new.get("media_strm_gateway_url") or "")
        if "media_strm_gateway_url" in new_data and new_gw != old_gw and old_gw:
            return ("url_changed", "内置 302 网关外部访问地址已变更")
    else:
        old_ol = strm.normalize_openlist_url(old_settings.get("media_strm_openlist_url") or "")
        new_ol = strm.normalize_openlist_url(eff_new.get("media_strm_openlist_url") or "")
        if "media_strm_openlist_url" in new_data and new_ol != old_ol and old_ol:
            return ("url_changed", "OpenList 公网地址已变更")
        old_mt = strm.normalize_mount_prefix(old_settings.get("media_strm_openlist_mount") or "")
        new_mt = strm.normalize_mount_prefix(eff_new.get("media_strm_openlist_mount") or "")
        if "media_strm_openlist_mount" in new_data and new_mt != old_mt and old_mt:
            return ("mount_changed", "OpenList 挂载路径前缀已变更")
        old_pr = strm.normalize_pan_root(old_settings.get("media_strm_pan_root") or "")
        new_pr = strm.normalize_pan_root(eff_new.get("media_strm_pan_root") or "")
        if "media_strm_pan_root" in new_data and new_pr != old_pr:
            return ("pan_root_changed", "115 根路径剥离规则已变更")

    return None


def _read_first_line(p: Path) -> str:
    try:
        with p.open("r", encoding="utf-8", errors="ignore") as f:
            for line in f:
                s = line.strip()
                if s:
                    return s
        return ""
    except OSError:
        return ""


def audit_local_strm_files(settings: dict, max_files: int = 300) -> dict:
    """纯本地抽样检测 `.strm` 一致性（0 网络请求、0 115 请求）。

    检测项目：
    - 是否存在 `gateway` 与 `openlist` 两种模式混存；
    - 是否存在与当前已保存模式、域名、挂载前缀不符的旧链接；
    - 网关模式下本地 HMAC 验签是否失效（如轮换密钥/跨机恢复未同步密钥）；
    - 是否存在空文件或非 http(s) 异常内容。
    """
    from . import strm, strm_index

    aid = _pan_mgr.resolve_account_id(settings.get("account_id"))
    mode = strm.resolve_strm_mode(settings)
    meta_root = strm._resolve_meta_base(str(settings.get("media_local_meta_dir") or "").strip())
    gw_base = strm.normalize_gateway_url(settings.get("media_strm_gateway_url") or "")
    ol_base = strm.normalize_openlist_url(settings.get("media_strm_openlist_url") or "")
    ol_mount = strm.normalize_mount_prefix(settings.get("media_strm_openlist_mount") or "")

    scanned = 0
    truncated = False
    gateway_count = 0
    openlist_count = 0
    wrong_mode_count = 0
    wrong_host_count = 0
    bad_sig_count = 0
    invalid_count = 0
    samples: list[dict] = []

    def _add_sample(path: Path, issue: str) -> None:
        if len(samples) < 5:
            try:
                rel = str(path.relative_to(meta_root))
            except Exception:
                rel = path.name
            samples.append({"file": rel, "issue": issue})

    if meta_root.exists():
        for p in meta_root.rglob("*.strm"):
            if not p.is_file():
                continue
            if scanned >= max_files:
                truncated = True
                break
            scanned += 1
            raw = _read_first_line(p)
            if not raw:
                invalid_count += 1
                _add_sample(p, "空文件")
                continue
            try:
                parsed = urlparse(raw)
            except Exception:
                invalid_count += 1
                _add_sample(p, "URL 格式异常")
                continue
            if parsed.scheme.lower() not in ("http", "https") or not parsed.hostname:
                invalid_count += 1
                _add_sample(p, "非有效 http(s) 地址")
                continue

            m_gw = _GW_PATH_RE.match(parsed.path or "")
            if m_gw:
                gateway_count += 1
                url_aid = int(m_gw.group(1))
                pc = m_gw.group(2)
                sig = (parse_qs(parsed.query or "").get("sig") or [""])[0]
                if mode != "gateway":
                    wrong_mode_count += 1
                    _add_sample(p, "仍为旧网关链接（当前为 OpenList 模式）")
                elif url_aid != aid:
                    wrong_host_count += 1
                    _add_sample(p, f"工作区 ID 不匹配（#{url_aid} ≠ #{aid}）")
                elif gw_base and not raw.startswith(gw_base + "/"):
                    wrong_host_count += 1
                    _add_sample(p, "网关域名/地址与当前配置不一致")
                elif not strm_index.verify_strm_play_sig(aid, pc, sig):
                    bad_sig_count += 1
                    _add_sample(p, "播放签名已失效（密钥已轮换或未同步）")
            else:
                openlist_count += 1
                if mode == "gateway":
                    wrong_mode_count += 1
                    _add_sample(p, "仍为旧 OpenList 链接（当前为内置 302 网关模式）")
                else:
                    expected_prefix = f"{ol_base}{ol_mount}" if (ol_base and ol_mount) else ol_base
                    if expected_prefix and not raw.startswith(expected_prefix.rstrip("/") + "/"):
                        wrong_host_count += 1
                        _add_sample(p, "OpenList 地址或挂载前缀与当前配置不一致")

    mixed_modes = gateway_count > 0 and openlist_count > 0
    total_issues = wrong_mode_count + wrong_host_count + bad_sig_count + invalid_count
    parts: list[str] = []
    if mixed_modes:
        parts.append(f"新旧模式混存（网关 {gateway_count} 个 / OpenList {openlist_count} 个）")
    elif wrong_mode_count:
        parts.append(f"{wrong_mode_count} 个与当前模式不符")
    if wrong_host_count:
        parts.append(f"{wrong_host_count} 个地址或前缀不匹配")
    if bad_sig_count:
        parts.append(f"{bad_sig_count} 个签名失效")
    if invalid_count:
        parts.append(f"{invalid_count} 个空或异常文件")

    summary = (
        f"抽样检查 {scanned} 个 .strm{'（已截断）' if truncated else ''}："
        + ("；".join(parts) if parts else "全部与当前配置一致")
    )
    return {
        "ok": total_issues == 0,
        "scanned": scanned,
        "truncated": truncated,
        "total_issues": total_issues,
        "mixed_modes": mixed_modes,
        "gateway_count": gateway_count,
        "openlist_count": openlist_count,
        "wrong_mode_count": wrong_mode_count,
        "wrong_host_count": wrong_host_count,
        "bad_sig_count": bad_sig_count,
        "invalid_count": invalid_count,
        "summary": summary,
        "samples": samples,
    }
