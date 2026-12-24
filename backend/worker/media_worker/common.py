"""媒体整理与刮削公共基础设施：异常、配置读取、防风控节流、历史转存提示与过滤规则。"""
from __future__ import annotations

import asyncio
import json
import random
import time

from pathlib import Path

from ... import config, database as db
from ...core import logstream, transfer_gate
from ...core.media_parser import ParsedMedia, parse_media_filename
from ...pan115 import manager as _pan_mgr
from ...pan115.client import normalize_title

def _mw():
    """延迟获取 media_worker 包门面，避免循环导入并保证测试 patch 透明生效。"""
    from .. import media_worker
    return media_worker


STATUS_ZH = {
    "queued": "排队执行中",
    "running": "正在处理",
    "need_confirm": "待确认",
    "staged": "已选待提交",
    "done": "已完成",
    "skipped": "已跳过",
    "failed": "执行失败",
    "ignored": "已忽略",
}


class MediaCancelled(Exception):
    """收到顶栏停止指令，安全中止后续队列条目。"""


class _RiskCircuitBreak(Exception):
    """连续多次触发 115 风控征兆时安全熔断本批写入。"""


def _is_risk_error(err: Exception | str) -> bool:
    """判断异常文本是否命中 115 风控限制关键词（含词边界 405 / limit）。"""
    s = str(err or "").lower()
    if not s:
        return False
    hits_fn = getattr(_mw().client, "_hits_risk_keyword", None)
    if callable(hits_fn):
        return bool(hits_fn(s))
    kws = getattr(_mw().client, "_RISK_KEYWORDS", ("频繁", "风控", "验证码", "ip登录异常", "too many"))
    return any(str(k).lower() in s for k in kws) or "405" in s or "limit" in s


def _get_lock(name: str, account_id: int | None = None) -> asyncio.Lock:
    aid = _pan_mgr.resolve_account_id(account_id)
    key = name if aid == 1 else f"{name}:{aid}"
    lk = _mw()._TASK_LOCKS.get(key)
    if lk is None:
        lk = asyncio.Lock()
        _mw()._TASK_LOCKS[key] = lk
    return lk


def is_system_running() -> bool:
    return str(db.get_setting("running", False)).lower() == "true"


_ACCOUNT_MEDIA_KEYS = frozenset({
    "media_strm_enabled",
    "media_strm_auto_on_scrape",
    "media_strm_mode",
    "media_strm_gateway_url",
    "media_strm_gateway_allow_loopback",
    "media_strm_link_channel",
    "media_strm_cache_ttl_min",
    "media_strm_cookie_app",
    "media_strm_sync_subtitles",
    "media_strm_openlist_url",
    "media_strm_openlist_mount",
    "media_strm_pan_root",
    "media_strm_acl_mode",
    "media_strm_acl_block_empty_ua",
    "media_strm_acl_preset_downloaders",
    "media_strm_acl_preset_browsers",
    "media_strm_acl_preset_probes",
    "media_strm_acl_selected_presets",
    "media_strm_acl_rules",
    "media_openlist_storage_id",
    "media_openlist_fs_mount",
    "media_local_meta_dir",
    "media_emby_url",
    "media_emby_api_key",
    "media_emby_auto_refresh",
    "media_strm_emby_local_prefix",
    "media_strm_emby_container_prefix",
})


def _parse_setting_raw(raw):
    try:
        return json.loads(raw)
    except Exception:
        return raw


def _batch_read_settings(aid: int, keys: tuple[str, ...], defaults: dict | None = None) -> dict:
    """批量读取全局/账号设置（2 次 IN 查询替代 40+ 次逐键查询），语义与 get_setting/get_account_setting 一致。"""
    from ...db.accounts import INHERIT_GLOBAL_SETTING_KEYS
    out: dict = {}
    all_keys = list(dict.fromkeys(keys))
    account_keys = [k for k in all_keys if k in _ACCOUNT_MEDIA_KEYS]
    inherit_keys = [k for k in account_keys if k in INHERIT_GLOBAL_SETTING_KEYS]
    global_keys = list(dict.fromkeys([k for k in all_keys if k not in _ACCOUNT_MEDIA_KEYS] + inherit_keys))
    global_map: dict = {}
    if global_keys:
        ph = ",".join("?" for _ in global_keys)
        for r in db.query(f"SELECT key, value FROM settings WHERE key IN ({ph})", tuple(global_keys)):
            global_map[str(r["key"])] = _parse_setting_raw(r["value"])
    account_map: dict = {}
    if account_keys:
        ph = ",".join("?" for _ in account_keys)
        for r in db.query(
            f"SELECT key, value FROM account_settings WHERE account_id=? AND key IN ({ph})",
            (aid, *account_keys),
        ):
            account_map[str(r["key"])] = _parse_setting_raw(r["value"])
    for k in all_keys:
        default = defaults[k] if (defaults and k in defaults) else db.DEFAULT_SETTINGS.get(k)
        if k in _ACCOUNT_MEDIA_KEYS:
            if k in account_map:
                out[k] = account_map[k]
            elif k in INHERIT_GLOBAL_SETTING_KEYS and k in global_map:
                out[k] = global_map[k]
            else:
                out[k] = default
        else:
            out[k] = global_map[k] if k in global_map else default
    return out


def get_media_settings(account_id: int | None = None) -> dict:
    """读取整理刮削相关全部设置项（STRM 挂载前缀/本地路径等按 account_id 隔离）。"""
    aid = _pan_mgr.resolve_account_id(account_id)
    keys = (
        "tmdb_api_key",
        "media_organize_enabled",
        "media_scrape_enabled",
        "media_dedupe_enabled",
        "media_organize_notify",
        "media_scrape_notify",
        "media_strm_notify",
        "media_dedupe_notify",
        "media_append_tmdb_tag",
        "media_organize_template_movie",
        "media_organize_template_tv",
        "media_conflict_policy",
        "media_bdmv_prefer_best",
        "media_move_subtitles",
        "media_skip_extras",
        "media_extra_min_mb",
        "media_clean_empty_dirs",
        "media_scrape_confidence_threshold",
        "media_scrape_margin_threshold",
        "media_scrape_write_local_nfo",
        "media_scrape_download_poster",
        "media_strm_enabled",
        "media_strm_auto_on_scrape",
        "media_strm_deploy_region",
        "media_strm_mode",
        "media_strm_gateway_url",
        "media_strm_gateway_allow_loopback",
        "media_strm_link_channel",
        "media_strm_cache_ttl_min",
        "media_strm_cookie_app",
        "media_strm_sync_subtitles",
        "media_strm_openlist_url",
        "media_strm_openlist_mount",
        "media_strm_pan_root",
        "media_strm_acl_mode",
        "media_strm_acl_block_empty_ua",
        "media_strm_acl_preset_downloaders",
        "media_strm_acl_preset_browsers",
        "media_strm_acl_preset_probes",
        "media_strm_acl_selected_presets",
        "media_strm_acl_rules",
        "media_openlist_storage_id",
        "media_openlist_fs_mount",
        "media_emby_url",
        "media_emby_api_key",
        "media_emby_auto_refresh",
        "media_strm_emby_local_prefix",
        "media_strm_emby_container_prefix",
        "media_scrape_tg_confirm",
        "media_scrape_wait_seconds",
        "media_local_meta_dir",
        "media_op_delay_min",
        "media_op_delay_max",
        "media_organize_schedule_enabled",
        "media_scrape_schedule_enabled",
        "media_scrape_auto_on_new",
        "media_organize_schedule_type",
        "media_organize_schedule_hours",
        "media_organize_fixed_times",
        "wash_archive_dir",
    )
    out = _batch_read_settings(aid, keys)
    # 兼容未显式保存 media_strm_mode 的老账户/旧调用：仅有 OpenList 配置而无网关地址时回落 openlist
    if db.query(
        "SELECT 1 FROM account_settings WHERE account_id=? AND key='media_strm_mode'",
        (aid,),
        one=True,
    ) is None:
        has_ol = bool(str(out.get("media_strm_openlist_url") or "").strip()) and bool(str(out.get("media_strm_openlist_mount") or "").strip())
        has_gw = bool(str(out.get("media_strm_gateway_url") or "").strip())
        if has_ol and not has_gw:
            out["media_strm_mode"] = "openlist"
    # 多账户默认本地元数据/STRM 目录隔离：1 号账户沿用原 MEDIA_META_DIR，其余账户自动隔离到 acc_{id}
    if aid > 1 and not str(out.get("media_local_meta_dir") or "").strip():
        out["media_local_meta_dir"] = str((Path(config.MEDIA_META_DIR) / f"acc_{aid}").resolve())
    out["account_id"] = aid
    ft_raw = out.get("media_organize_fixed_times")
    if isinstance(ft_raw, str):
        try:
            out["media_organize_fixed_times"] = json.loads(ft_raw)
        except Exception:
            out["media_organize_fixed_times"] = ["06:00", "12:00", "18:00"]
    elif not isinstance(ft_raw, list):
        out["media_organize_fixed_times"] = ["06:00", "12:00", "18:00"]
    # 透出全局 115 防风控只读摘要，供「整理刮削 → 策略与设置」展示与冲突校验
    risk = _batch_read_settings(
        aid,
        ("schedule_enabled", "schedule_start", "schedule_end", "schedule_jitter_min", "batch_rest_enabled"),
        defaults={
            "schedule_enabled": False,
            "schedule_start": "22:00",
            "schedule_end": "08:00",
            "schedule_jitter_min": 0,
            "batch_rest_enabled": True,
        },
    )
    out["risk_schedule_enabled"] = bool(risk.get("schedule_enabled", False))
    out["risk_schedule_start"] = str(risk.get("schedule_start", "22:00") or "22:00")
    out["risk_schedule_end"] = str(risk.get("schedule_end", "08:00") or "08:00")
    out["risk_jitter_min"] = int(risk.get("schedule_jitter_min", 0) or 0)
    out["risk_batch_rest_enabled"] = bool(risk.get("batch_rest_enabled", True))
    return out


def _check_not_cancelled():
    if transfer_gate.is_cancel_requested() or not is_system_running():
        raise MediaCancelled("系统已停止运行，整理/刮削队列安全中断")


async def _check_not_cancelled_async() -> None:
    """协程内非阻塞检查取消状态，避免高频直调同步 SQLite 阻塞事件循环。"""
    if await transfer_gate.is_cancel_requested_async():
        raise MediaCancelled("系统已停止运行，整理/刮削队列安全中断")


async def _pacing_sleep(settings: dict) -> None:
    """防风控随机退避延时，并按步长感知取消信号。"""
    await _check_not_cancelled_async()
    try:
        dmin = max(0.2, float(settings.get("media_op_delay_min", 0.8)))
        dmax = max(dmin, float(settings.get("media_op_delay_max", 2.0)))
    except (TypeError, ValueError):
        dmin, dmax = 0.8, 2.0
    wait = random.uniform(dmin, dmax) * max(1.0, _mw().client.pace_factor())
    end = time.monotonic() + wait
    while time.monotonic() < end:
        await _check_not_cancelled_async()
        await asyncio.sleep(min(0.4, max(0.05, end - time.monotonic())))


async def _interruptible_batch_rest(
    settings: dict,
    op_counter: int,
    log_mod: str,
    every: int = 15,
    rest_sec: float = 12.0,
) -> None:
    """复用系统「拟人化连存小憩」设置：每连续写入 N 次进行可中断休眠，降低触发 115 风控概率。"""
    if not bool(db.get_setting("batch_rest_enabled", True)):
        return
    try:
        every_n = max(1, int(db.get_setting("batch_rest_count", every) or every))
    except (TypeError, ValueError):
        every_n = every
    if op_counter <= 0 or op_counter % every_n != 0:
        return
    try:
        cfg_max = float(settings.get("media_op_delay_max", 2.0) or 0)
    except (TypeError, ValueError):
        cfg_max = 2.0
    # 测试环境配置极小延迟时跳过长休眠，保持单测快速执行
    if cfg_max < 0.2:
        return
    try:
        min_cfg = float(db.get_setting("batch_rest_min_min", 0) or 0)
        max_cfg = float(db.get_setting("batch_rest_max_min", 0) or 0)
        rmin = max(1, int(min_cfg * 60)) if min_cfg > 0 else int(rest_sec)
        rmax = max(rmin, int(max_cfg * 60)) if max_cfg > 0 else max(rmin, int(rest_sec))
    except (TypeError, ValueError):
        rmin = rmax = int(rest_sec)
    actual_rest = random.uniform(rmin, rmax)
    logstream.info(log_mod, f"☕ 已连续完成 {op_counter} 次 115 写操作，礼貌休眠 {actual_rest:.0f}s 避风控...")
    end = time.monotonic() + actual_rest
    while time.monotonic() < end:
        await _check_not_cancelled_async()
        await asyncio.sleep(min(0.4, max(0.05, end - time.monotonic())))


_HINTS_CACHE: dict[int, tuple[tuple, float, dict[str, dict]]] = {}
_HINTS_CACHE_TTL = 60.0


def _hints_signature(aid: int) -> tuple:
    """用「条数 + 最大 id」作为轻量指纹：数据新增/状态变化时立即失效，避免同进程读到旧缓存。"""
    subs = db.query(
        "SELECT count(*) c, COALESCE(max(id), 0) m FROM subscriptions WHERE account_id=? AND enabled=1",
        (aid,), one=True,
    )
    trs = db.query(
        "SELECT count(*) c, COALESCE(max(id), 0) m FROM transfers WHERE account_id=? AND status='success' AND title != ''",
        (aid,), one=True,
    )
    return (
        str(getattr(db, "DB_PATH", "") or ""),
        int(subs["c"] if subs else 0), int(subs["m"] if subs else 0),
        int(trs["c"] if trs else 0), int(trs["m"] if trs else 0),
    )


def _load_db_transfer_hints(account_id: int | None = None) -> tuple[dict[str, dict], dict[str, dict]]:
    """加载当前账户的已转存记录与追更订阅作为第三层解析线索。

    返回 `(by_norm_title, by_sub_id)`，供 `parse_media_context` 快速匹配。
    结果按账号做 60s 短缓存（带条数/最大 id 指纹，新增或状态变更立即重建），
    避免批量整理/刮削时反复解析数百条记录。
    """
    aid = _pan_mgr.resolve_account_id(account_id)
    sig: tuple | None = None
    try:
        sig = _hints_signature(aid)
    except Exception:
        sig = None
    now = time.monotonic()
    if sig is not None:
        cached = _HINTS_CACHE.get(aid)
        if cached and cached[0] == sig and (now - cached[1]) < _HINTS_CACHE_TTL:
            return dict(cached[2]), {}
    by_title: dict[str, dict] = {}
    try:
        subs = db.query(
            "SELECT keyword, aliases, last_title, kind, tmdb_id "
            "FROM subscriptions WHERE account_id=? AND enabled=1 ORDER BY id DESC LIMIT 300",
            (aid,),
        )
        for r in subs:
            names: list[str] = []
            kw = str(r["keyword"] or "").strip()
            if kw:
                names.append(kw)
            lt = str(r["last_title"] or "").strip()
            if lt:
                names.append(lt)
            raw_aliases = str(r["aliases"] or "").strip()
            if raw_aliases:
                try:
                    al = json.loads(raw_aliases)
                    if isinstance(al, list):
                        names.extend(str(a).strip() for a in al if str(a or "").strip())
                except Exception as e:
                    logstream.warn("scrape", f"订阅别名解析失败（忽略该条别名）: {e}")
            disp = kw or lt
            for nm in names:
                nt = normalize_title(nm, fuzzy_t2s=True)
                if nt and nt not in by_title:
                    by_title[nt] = {
                        "title": disp,
                        "kind": str(r["kind"] or ""),
                        "tmdb_id": r["tmdb_id"],
                    }
    except Exception as e:
        logstream.warn("scrape", f"订阅索引构建失败，本次刮削的同名去重能力下降: {e}")
    try:
        tr_rows = db.query(
            "SELECT title, category, target_dir FROM transfers "
            "WHERE account_id=? AND status='success' AND title != '' ORDER BY id DESC LIMIT 500",
            (aid,),
        )
        for r in tr_rows:
            raw_t = str(r["title"] or "").strip()
            cat = str(r["category"] or "")
            pm = parse_media_filename(raw_t, is_dir=True)
            key = normalize_title(pm.title or raw_t, fuzzy_t2s=True)
            if not key or key in by_title:
                continue
            kind = "movie" if "电影" in cat else ("tv" if any(k in cat for k in ("剧", "动漫", "综艺", "番")) else "")
            by_title[key] = {
                "title": pm.title or raw_t,
                "kind": kind,
                "tmdb_id": pm.tmdb_id,
            }
    except Exception as e:
        logstream.warn("scrape", f"历史转存记录索引构建失败，本次刮削的同名去重能力下降: {e}")
    if sig is not None:
        _HINTS_CACHE[aid] = (sig, now, dict(by_title))
    return by_title, {}


def _match_hint_for_parsed(pm: ParsedMedia, parent_dirs: list[str], hints_by_title: dict[str, dict]) -> dict | None:
    if not hints_by_title:
        return None
    for cand in [pm.title, *(list(reversed(parent_dirs or []))[:2])]:
        nc = normalize_title(cand or "", fuzzy_t2s=True)
        if nc and nc in hints_by_title:
            return hints_by_title[nc]
    return None


def _split_rel_and_name(full_target_dir: str, rel_dir: str, fname: str) -> tuple[str, str]:
    base = "/" + (full_target_dir or "").strip("/")
    sub = (rel_dir or "").strip("/")
    dest_dir = f"{base}/{sub}" if sub else base
    return dest_dir, fname


def _should_skip_extra(file_name: str, size_bytes: int, pm: ParsedMedia, settings: dict) -> bool:
    # 广告域名垃圾：文件名内嵌网址（如「【…www.xxx.com】 xxx.mkv」）——不是正片，
    # 无论 media_skip_extras 开关如何都不入库（否则会被解析成一部"广告电影"组织进媒体库）
    low = (file_name or "").lower()
    if "www." in low or "http" in low:
        return True
    if not settings.get("media_skip_extras", True):
        return False
    if pm.is_extra:
        return True
    try:
        min_mb = max(0, int(settings.get("media_extra_min_mb", 50)))
    except (TypeError, ValueError):
        min_mb = 50
    if (
        pm.media_type == "movie"
        and not pm.is_bdmv
        and pm.ext != ".iso"
        and min_mb > 0
        and size_bytes > 0
        and size_bytes < min_mb * 1024 * 1024
    ):
        return True
    return False


def apply_subscription_tmdb(pm: ParsedMedia, type_hint: str = "auto", account_id: int | None = None) -> bool:
    """若文件名未显式携带 [tmdbid] 但命中订阅追剧绑定，则直接注入订阅的 tmdb_id。"""
    if getattr(pm, "tmdb_id", None):
        return False
    cand_norms = {
        normalize_title(t, fuzzy_t2s=True)
        for t in (getattr(pm, "title", ""), getattr(pm, "alt_title", ""))
        if t
    }
    cand_norms.discard("")
    if not cand_norms:
        return False
    from ...pan115 import manager as _pan_mgr
    aid = _pan_mgr.resolve_account_id(account_id)
    try:
        rows = db.query(
            "SELECT keyword, aliases, tmdb_id, kind FROM subscriptions "
            "WHERE account_id=? AND tmdb_id IS NOT NULL AND tmdb_id > 0 ORDER BY enabled DESC, id DESC",
            (aid,),
        )
    except Exception:
        return False
    import re
    for r in rows or ():
        tid = int(r["tmdb_id"] or 0)
        if tid <= 0:
            continue
        kind = str(r["kind"] or "").strip().lower()
        if type_hint in ("tv", "movie") and kind in ("tv", "movie") and kind != type_hint:
            continue
        raw_names = [r["keyword"] or ""]
        raw_al = str(r["aliases"] or "").strip()
        if raw_al:
            try:
                parsed_al = json.loads(raw_al)
                if isinstance(parsed_al, list):
                    raw_names.extend(str(x) for x in parsed_al)
                else:
                    raw_names.extend(re.split(r"[,，/|;\n]+", raw_al))
            except Exception:
                raw_names.extend(re.split(r"[,，/|;\n]+", raw_al))
        sub_norms = {normalize_title(x, fuzzy_t2s=True) for x in raw_names if (x or "").strip()}
        sub_norms.discard("")
        if cand_norms & sub_norms:
            pm.tmdb_id = tid
            if kind in ("tv", "movie"):
                pm.media_type = kind
            return True
    return False
