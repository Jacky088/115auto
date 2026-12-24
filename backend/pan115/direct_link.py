"""115 直链提取引擎（Cookie / 独立内网 OpenList / 二期 OpenAPI）与 302 网关运行时治理。

设计原则：
1. 严格 Fail-Closed 硬隔离：当全局 `media_strm_deploy_region == 'overseas'` 时，
   严禁进入任何 p115 Cookie 取链分支或 `file_id` 惰性回填；OpenList 异常直接抛 503。
2. 彻底队列隔离：播放取链不进入 `pan_call` / `read_call` 的 `_global_req_sem(2)`、
   不占 `_pan_executor(8)`，OpenList 通道使用独立轻量实例（最小间隔 0.2s）。
3. 内存 LRU TTL 缓存 + 安全单飞锁（try/finally 清理）+ UA 规则引擎 + 客户端观测面板。
"""
from __future__ import annotations

import asyncio
from collections import OrderedDict, deque
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
import fnmatch
import ipaddress
import re
import threading
import time
from typing import Any
from urllib.parse import parse_qs, urlparse

from .. import database as db
from ..core import logstream
from . import manager as _pan_mgr

DEFAULT_DESKTOP_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
)

_DOWNLOADER_PATTERNS = (
    "aria2", "idm", "internet download manager", "thunder", "xunlei",
    "qbittorrent", "curl", "wget", "python-requests", "go-http-client",
    "python-urllib", "httpx/", "aiohttp/", "scrapy",
)
_PROBE_PATTERNS = ("ffprobe", "ffmpeg", "lavf/")

_MAX_CACHE_SIZE = 2000
_MAX_OBSERVED = 100
_MAX_UA_LEN = 256
_RATE_WINDOW_SEC = 10.0
_RATE_MAX_HITS = 40

# 独立轻量播放线程池：绝不占用 backend/pan115/client.py 的 _pan_executor(8)
_play_executor = ThreadPoolExecutor(max_workers=4, thread_name_prefix="strm_play")


class DirectLinkError(RuntimeError):
    """直链提取异常（携带建议返回的 HTTP 状态码）。"""

    def __init__(self, message: str, status_code: int = 502, code: str = "upstream_error") -> None:
        super().__init__(message)
        self.status_code = int(status_code)
        self.code = code


@dataclass
class ResolvedLink:
    url: str
    channel: str
    ua: str
    f_flag: str = ""
    cached: bool = False


# ---------------- 运行态缓存、单飞、观测、计数 ----------------

_state_lock = threading.Lock()
_url_cache: OrderedDict[tuple[int, str, str], tuple[float, ResolvedLink]] = OrderedDict()
_inflight: dict[tuple[int, str, str], tuple[threading.Event, dict[str, Any]]] = {}
_channel_last_call: dict[tuple[int, str], float] = {}
_observed: dict[int, deque[dict[str, Any]]] = {}
_observed_index: dict[tuple[int, str, str], dict[str, Any]] = {}
_rate_buckets: dict[tuple[str, str], deque[float]] = {}
_probe_sems: dict[int, threading.Semaphore] = {}

_stats: dict[str, int] = {
    "openlist_fetch": 0,
    "cookie_fetch": 0,
    "open_fetch": 0,
    "cache_hit": 0,
    "acl_blocked": 0,
    "overseas_blocked": 0,
}

# 网关专用独立 OpenListClient（与后台巡检 singleton 完全解耦，最小间隔 0.2s）
_gw_ol_lock = threading.Lock()
_gw_ol_client: Any = None
_gw_ol_sig: tuple[Any, ...] | None = None


def get_gateway_stats() -> dict[str, int]:
    with _state_lock:
        return dict(_stats)


def reset_account_state(account_id: int) -> None:
    """仅清理指定工作区的缓存、观测、探头信号量与通道节流状态（不影响其他工作区）。"""
    aid = int(account_id)
    with _state_lock:
        for k in [k for k in _url_cache if k[0] == aid]:
            _url_cache.pop(k, None)
        _observed.pop(aid, None)
        for k in [k for k in _observed_index if k[0] == aid]:
            _observed_index.pop(k, None)
        _probe_sems.pop(aid, None)
        for k in [k for k in _channel_last_call if k[0] == aid]:
            _channel_last_call.pop(k, None)


def reset_gateway_state() -> None:
    """测试/密钥轮换/配置重置时清空内存缓存、观测与计数。"""
    global _gw_ol_client, _gw_ol_sig
    with _state_lock:
        _url_cache.clear()
        _observed.clear()
        _observed_index.clear()
        _rate_buckets.clear()
        for k in _stats:
            _stats[k] = 0
    with _gw_ol_lock:
        old = _gw_ol_client
        _gw_ol_client = None
        _gw_ol_sig = None
    if old is not None:
        try:
            old._close()
        except Exception:
            pass


def normalize_ua(raw_ua: str | None) -> str:
    """清洗控制字符/换行并截断至 256 字符。"""
    s = str(raw_ua or "").replace("\r", " ").replace("\n", " ").replace("\x00", "")
    s = re.sub(r"[\x00-\x1f\x7f]+", " ", s).strip()
    return s[:_MAX_UA_LEN]


def is_probe_request(method: str, ua: str) -> bool:
    if str(method or "").upper() == "HEAD":
        return True
    low = ua.lower()
    return any(p in low for p in _PROBE_PATTERNS)


def check_rate_limit(client_ip: str, pick_code: str) -> bool:
    """按 `(client_ip, pick_code)` 做轻量滑动窗口限频，防链接泄露后死循环打爆。"""
    now = time.monotonic()
    key = (str(client_ip or "")[:64], str(pick_code or "")[:64])
    with _state_lock:
        if len(_rate_buckets) > 4000:
            stale = [k for k, dq in _rate_buckets.items() if not dq or now - dq[-1] > _RATE_WINDOW_SEC]
            for k in stale[:2000]:
                _rate_buckets.pop(k, None)
        dq = _rate_buckets.setdefault(key, deque())
        while dq and now - dq[0] > _RATE_WINDOW_SEC:
            dq.popleft()
        if len(dq) >= _RATE_MAX_HITS:
            return False
        dq.append(now)
        return True


def _ua_matches(ua_low: str, pattern: str) -> bool:
    pat = str(pattern or "").strip().lower()
    if not pat:
        return False
    if "*" in pat or "?" in pat:
        return fnmatch.fnmatch(ua_low, pat)
    return pat in ua_low


def evaluate_client_acl(raw_ua: str | None, settings: dict) -> tuple[bool, str]:
    """校验播放器客户端 User-Agent 是否放行。返回 `(allowed, reason)`。"""
    from . import direct_link_presets as presets

    ua = normalize_ua(raw_ua)
    mode = str(settings.get("media_strm_acl_mode") or "blacklist").strip().lower()
    if not ua:
        if bool(settings.get("media_strm_acl_block_empty_ua", True)):
            return False, "已开启「禁止空 User-Agent」"
        return True, ""

    ua_low = ua.lower()
    raw_selected = settings.get("media_strm_acl_selected_presets")
    if isinstance(raw_selected, str):
        try:
            import json
            raw_selected = json.loads(raw_selected)
        except Exception:
            raw_selected = []
    selected_ids = [
        str(pid).strip()
        for pid in (raw_selected if isinstance(raw_selected, list) else [])
        if str(pid).strip() in presets.VALID_PRESET_IDS
    ]

    custom_rules = settings.get("media_strm_acl_rules") or []
    if isinstance(custom_rules, str):
        try:
            import json
            custom_rules = json.loads(custom_rules)
        except Exception:
            custom_rules = []

    if mode == "whitelist":
        for pid in selected_ids:
            if presets.match_preset(ua_low, pid):
                return True, ""
        for r in custom_rules if isinstance(custom_rules, list) else []:
            if isinstance(r, dict) and not r.get("enabled", True):
                continue
            pat = r.get("pattern") if isinstance(r, dict) else str(r)
            if _ua_matches(ua_low, str(pat or "")):
                return True, ""
        return False, "未命中白名单放行规则"

    # blacklist 模式：优先校验细粒度勾选预设，同时兼容旧布尔开关
    for pid in selected_ids:
        if presets.match_preset(ua_low, pid):
            label = presets.PRESETS_BY_ID[pid]["label"]
            return False, f"命中黑名单预设：{label}"
    if bool(settings.get("media_strm_acl_preset_downloaders", True)):
        for pat in _DOWNLOADER_PATTERNS:
            if pat in ua_low:
                return False, f"命中下载器/脚本黑名单预设（{pat}）"
    if bool(settings.get("media_strm_acl_preset_probes", False)):
        for pat in _PROBE_PATTERNS:
            if pat in ua_low:
                return False, f"命中 ffprobe/ffmpeg 探头拦截预设（{pat}）"
    if bool(settings.get("media_strm_acl_preset_browsers", False)):
        if presets.match_preset(ua_low, "sys_browsers"):
            return False, "命中网页浏览器直连拦截预设"
    for r in custom_rules if isinstance(custom_rules, list) else []:
        if isinstance(r, dict) and not r.get("enabled", True):
            continue
        pat = r.get("pattern") if isinstance(r, dict) else str(r)
        note = str(r.get("note") or "").strip() if isinstance(r, dict) else ""
        if _ua_matches(ua_low, str(pat or "")):
            return False, f"命中黑名单规则：{note or pat}"
    return True, ""


def record_observed_client(
    account_id: int,
    raw_ua: str | None,
    client_ip: str,
    result: str,
    reason: str = "",
) -> None:
    """记录最近访问客户端特征（每工作区最多 100 条，短时间同 `(UA, IP)` 合并计次）。"""
    aid = int(account_id)
    ua = normalize_ua(raw_ua)
    ip = str(client_ip or "")[:64]
    now = time.time()
    key = (aid, ua, ip)
    with _state_lock:
        dq = _observed.setdefault(aid, deque(maxlen=_MAX_OBSERVED))
        rec = _observed_index.get(key)
        if rec is not None and now - float(rec.get("last_at") or 0) < 3600:
            rec["hits"] = int(rec.get("hits") or 0) + 1
            rec["last_at"] = now
            rec["result"] = result
            rec["reason"] = str(reason or "")[:120]
            return
        if len(dq) >= _MAX_OBSERVED:
            evicted = dq.popleft()
            _observed_index.pop((aid, evicted.get("ua", ""), evicted.get("ip", "")), None)
        entry = {
            "account_id": aid,
            "ua": ua,
            "ip": ip,
            "result": result,
            "reason": str(reason or "")[:120],
            "hits": 1,
            "last_at": now,
        }
        dq.append(entry)
        _observed_index[key] = entry


def list_observed_clients(account_id: int | None = None) -> list[dict[str, Any]]:
    aid = _pan_mgr.resolve_account_id(account_id)
    with _state_lock:
        dq = _observed.get(aid)
        if not dq:
            return []
        return sorted((dict(x) for x in dq), key=lambda x: float(x.get("last_at") or 0), reverse=True)


def _inc_stat(name: str) -> None:
    with _state_lock:
        _stats[name] = int(_stats.get(name, 0)) + 1


def _throttle_channel(account_id: int, channel: str, min_gap: float = 0.2) -> None:
    key = (int(account_id), str(channel))
    with _state_lock:
        now = time.monotonic()
        prev = _channel_last_call.get(key, 0.0)
        scheduled = max(now, prev + min_gap)
        _channel_last_call[key] = scheduled
        wait = scheduled - now
    if wait > 0:
        time.sleep(wait)


def _get_gateway_openlist_client():
    from .. import openlist as ol
    cfg = ol.get_openlist_settings()
    if not cfg.get("enabled"):
        raise DirectLinkError("OpenList 服务未启用，海外隔离模式已拦截直链请求以保护主 Cookie", status_code=503, code="openlist_disabled")
    pwd = ol.read_admin_password()
    if not pwd:
        raise DirectLinkError("OpenList 管理员密码未配置，已拦截直链请求以保护主 Cookie", status_code=503, code="openlist_no_cred")
    sig = (cfg["internal_url"], cfg["username"], pwd, cfg["timeout_seconds"], cfg["verify_tls"])
    old = None
    with _gw_ol_lock:
        global _gw_ol_client, _gw_ol_sig
        if _gw_ol_client is None or _gw_ol_sig != sig:
            old = _gw_ol_client
            _gw_ol_client = ol.OpenListClient(
                base_url=cfg["internal_url"],
                username=cfg["username"],
                password=pwd,
                timeout=cfg["timeout_seconds"],
                verify_tls=cfg["verify_tls"],
                min_interval=0.2,
            )
            _gw_ol_sig = sig
        cli = _gw_ol_client
    if old is not None:
        try:
            old._close()
        except Exception:
            pass
    return cli


def _extract_f_flag(url: str) -> str:
    try:
        q = parse_qs(urlparse(str(url or "")).query)
        vals = q.get("f")
        return str(vals[0]) if vals else ""
    except Exception:
        return ""


def validate_redirect_target_url(raw_url: str, internal_ol_url: str = "") -> str:
    """302 返回前安全校验：禁止非 http(s)、回环、链路本地、私网及误指 OpenList 自身内部地址。"""
    s = str(raw_url or "").strip()
    if not s:
        raise DirectLinkError("上游未返回有效直链", status_code=503, code="empty_url")
    p = urlparse(s)
    if p.scheme.lower() not in ("http", "https") or not p.hostname:
        raise DirectLinkError("上游返回的直链协议非法（可能开启了代理相对路径）", status_code=503, code="bad_raw_url")
    host = p.hostname.strip().lower().rstrip(".")
    if internal_ol_url:
        ol_host = (urlparse(internal_ol_url).hostname or "").strip().lower().rstrip(".")
        if ol_host and host == ol_host:
            raise DirectLinkError(
                "OpenList 返回了自身内部地址而非 115 CDN 直链，请在 OpenList 存储中关闭「下载代理/Web 代理」",
                status_code=503,
                code="openlist_proxy_url",
            )
    if host in ("localhost", "0.0.0.0"):
        raise DirectLinkError("直链指向本机回环地址，已拦截", status_code=503, code="loopback_raw_url")
    try:
        ip = ipaddress.ip_address(host.split("%", 1)[0])
        if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped:
            ip = ip.ipv4_mapped
        if ip.is_loopback or ip.is_private or ip.is_link_local or ip.is_unspecified or ip.is_multicast:
            raise DirectLinkError("直链指向内网/回环地址（疑为代理中转），已拦截", status_code=503, code="private_raw_url")
    except ValueError:
        pass
    return s


def _build_openlist_vpath(pan_path: str, settings: dict) -> str:
    fs_mount = str(settings.get("media_openlist_fs_mount") or "").strip().replace("\\", "/")
    if not fs_mount:
        raise DirectLinkError(
            "当前工作区尚未绑定 OpenList 存储挂载映射，已拦截直链请求以保护主 Cookie",
            status_code=503,
            code="openlist_unmapped",
        )
    pan_root = str(settings.get("media_strm_pan_root") or "").strip().replace("\\", "/").rstrip("/")
    rel = str(pan_path or "").strip().replace("\\", "/")
    if not rel:
        raise DirectLinkError("索引缺少网盘路径 pan_path，请重新扫描或重建 STRM 索引", status_code=503, code="missing_pan_path")
    if pan_root and (rel == pan_root or rel.startswith(pan_root + "/")):
        rel = rel[len(pan_root):]
    rel = rel.lstrip("/")
    return f"/{fs_mount.strip('/')}/{rel}" if rel else f"/{fs_mount.strip('/')}"


def _fetch_via_openlist(account_id: int, pick_code: str, settings: dict, pan_path_hint: str = "") -> ResolvedLink:
    from .. import openlist as ol
    from ..worker.media_worker import strm_index

    pan_path = pan_path_hint
    if not pan_path:
        idx = strm_index.lookup_index_by_pick_code(account_id, pick_code)
        pan_path = str((idx or {}).get("pan_path") or "")
    vpath = _build_openlist_vpath(pan_path, settings)

    cfg = ol.get_openlist_settings()
    cli = _get_gateway_openlist_client()
    try:
        meta = cli.fs_get(vpath)
    except Exception as exc:
        raise DirectLinkError(
            f"OpenList 内网代取失败（海外隔离模式严禁回退 Cookie）：{exc}",
            status_code=503,
            code="openlist_error",
        ) from exc
    if meta.get("is_dir"):
        raise DirectLinkError("OpenList 定位到目录而非视频文件", status_code=503, code="is_dir")
    raw_url = str(meta.get("raw_url") or "").strip()
    valid_url = validate_redirect_target_url(raw_url, internal_ol_url=cfg.get("internal_url") or "")
    f_flag = _extract_f_flag(valid_url)
    _inc_stat("openlist_fetch")
    if f_flag == "3":
        logstream.warn("strm", f"OpenList 返回的直链含 f=3（需 Cookie），外部播放器可能播放失败（pc={pick_code}）", account_id=account_id)
    return ResolvedLink(url=valid_url, channel="openlist", ua="", f_flag=f_flag, cached=False)


def _fetch_via_cookie(account_id: int, pick_code: str, ua: str, settings: dict) -> ResolvedLink:
    from . import client as _pan_cli

    # 二次硬熔断防线：绝不允许海外模式误入 Cookie 取链
    region = str(db.get_setting("media_strm_deploy_region", "domestic") or "domestic").strip().lower()
    if region == "overseas":
        _inc_stat("overseas_blocked")
        raise DirectLinkError("海外隔离模式硬熔断：禁止使用 Cookie 302 取链", status_code=503, code="overseas_guard")

    cd = _pan_cli.risk_cooldown_remaining(account_id)
    if cd > 0:
        raise DirectLinkError(f"115 风控冷却中（剩余 {cd} 秒），请稍后再试", status_code=503, code="risk_cooldown")

    _throttle_channel(account_id, "p115_cookie", min_gap=0.2)
    app_name = str(settings.get("media_strm_cookie_app") or "os_windows").strip() or "os_windows"
    try:
        # 绕开 pan_call / read_call 的 _global_req_sem(2)，直接调用底层单例客户端
        pcli = _pan_cli._get_client(account_id)
        res_url = pcli.download_url(pick_code, strict=True, user_agent=ua or DEFAULT_DESKTOP_UA, app=app_name)
        raw_url = str(res_url)
    except Exception as exc:
        msg = _pan_cli.Pan115Error._scrub(str(exc))
        _pan_cli.note_115_error(msg, account_id)
        raise DirectLinkError(f"115 Cookie 取链失败：{msg[:160]}", status_code=503, code="p115_error") from exc

    valid_url = validate_redirect_target_url(raw_url)
    f_flag = _extract_f_flag(valid_url)
    _inc_stat("cookie_fetch")
    if f_flag == "3":
        logstream.warn(
            "strm",
            f"115 直链返回 f=3（校验 UA+Cookie，纯 302 无法透传 Cookie），建议切换取链 app 参数（当前={app_name}）",
            account_id=account_id,
        )
    return ResolvedLink(url=valid_url, channel="p115_cookie", ua=ua or DEFAULT_DESKTOP_UA, f_flag=f_flag, cached=False)


def _get_probe_sem(account_id: int) -> threading.Semaphore:
    aid = int(account_id)
    with _state_lock:
        sem = _probe_sems.get(aid)
        if sem is None:
            sem = threading.Semaphore(2)
            _probe_sems[aid] = sem
        return sem


def _resolve_play_url_sync(
    *,
    account_id: int,
    pick_code: str,
    raw_ua: str | None,
    settings: dict,
    pan_path_hint: str = "",
    is_probe: bool = False,
) -> ResolvedLink:
    aid = int(account_id)
    region = str(db.get_setting("media_strm_deploy_region", "domestic") or "domestic").strip().lower()
    channel = str(settings.get("media_strm_link_channel") or "p115_cookie").strip().lower()
    if region == "overseas":
        if channel == "p115_cookie":
            _inc_stat("overseas_blocked")
            raise DirectLinkError(
                "海外隔离模式已拦截 Cookie 302 取链，请先切换为「OpenList 内网代取」并完成挂载映射",
                status_code=503,
                code="overseas_guard",
            )
    if channel == "p115_open":
        raise DirectLinkError("115 OpenAPI 通道为二期可选能力，当前版本请使用 Cookie 直取或 OpenList 内网代取", status_code=503, code="open_not_enabled")

    ua = normalize_ua(raw_ua) or DEFAULT_DESKTOP_UA
    ttl_min = max(10, min(45, int(settings.get("media_strm_cache_ttl_min") or 30)))
    ttl_sec = ttl_min * 60.0
    # OpenList 通道直链绑定 OpenList 请求 UA，缓存 Key 归一化为空 UA 以提升命中率；
    # 无 pick_code 时（如老片外挂字幕走 pan_path_hint）必须按 pan_path_hint 区分，避免跨文件串缓存
    target_key = str(pick_code or "").strip()
    if not target_key or target_key == "sub_by_path":
        target_key = f"path:{str(pan_path_hint or '').strip()}"
    elif channel == "openlist" and pan_path_hint:
        target_key = f"{target_key}|{str(pan_path_hint).strip()}"
    cache_ua = "" if channel == "openlist" else ua
    ckey = (aid, channel, target_key, cache_ua)

    now = time.monotonic()
    with _state_lock:
        hit = _url_cache.get(ckey)
        if hit and now < hit[0]:
            _url_cache.move_to_end(ckey)
            _stats["cache_hit"] = int(_stats.get("cache_hit", 0)) + 1
            res = hit[1]
            return ResolvedLink(url=res.url, channel=res.channel, ua=res.ua, f_flag=res.f_flag, cached=True)
        if hit:
            _url_cache.pop(ckey, None)

        wait_entry = _inflight.get(ckey)
        if wait_entry is None:
            evt = threading.Event()
            holder: dict[str, Any] = {"res": None, "err": None}
            _inflight[ckey] = (evt, holder)
            is_leader = True
        else:
            evt, holder = wait_entry
            is_leader = False

    if not is_leader:
        evt.wait(timeout=15.0)
        if holder["err"] is not None:
            raise holder["err"]
        if holder["res"] is not None:
            res = holder["res"]
            return ResolvedLink(url=res.url, channel=res.channel, ua=res.ua, f_flag=res.f_flag, cached=True)
        raise DirectLinkError("等待直链合并请求超时", status_code=503, code="singleflight_timeout")

    sem = _get_probe_sem(aid) if is_probe else None
    acquired_sem = False
    try:
        if sem is not None:
            acquired_sem = sem.acquire(timeout=3.0)
            if not acquired_sem:
                raise DirectLinkError("探头请求并发已满，请稍后重试", status_code=503, code="probe_busy")
        if channel == "openlist":
            res = _fetch_via_openlist(aid, pick_code, settings, pan_path_hint=pan_path_hint)
        else:
            res = _fetch_via_cookie(aid, pick_code, ua, settings)
        with _state_lock:
            _url_cache[ckey] = (time.monotonic() + ttl_sec, res)
            _url_cache.move_to_end(ckey)
            while len(_url_cache) > _MAX_CACHE_SIZE:
                _url_cache.popitem(last=False)
        holder["res"] = res
        return res
    except DirectLinkError as exc:
        holder["err"] = exc
        raise
    except Exception as exc:
        de = DirectLinkError(f"直链解析异常：{exc}", status_code=503, code="resolve_error")
        holder["err"] = de
        raise de from exc
    finally:
        if acquired_sem and sem is not None:
            sem.release()
        with _state_lock:
            _inflight.pop(ckey, None)
        evt.set()


def resolve_play_url(
    *,
    account_id: int,
    pick_code: str,
    raw_ua: str | None,
    settings: dict,
    pan_path_hint: str = "",
    is_probe: bool = False,
) -> ResolvedLink:
    """同步统一取链入口（供字幕下载与单测直接调用）。"""
    return _resolve_play_url_sync(
        account_id=account_id,
        pick_code=pick_code,
        raw_ua=raw_ua,
        settings=settings,
        pan_path_hint=pan_path_hint,
        is_probe=is_probe,
    )


async def resolve_play_url_async(
    *,
    account_id: int,
    pick_code: str,
    raw_ua: str | None,
    settings: dict,
    pan_path_hint: str = "",
    is_probe: bool = False,
) -> ResolvedLink:
    """异步播放取链入口：提交至独立 `_play_executor`，不占后台 `_pan_executor(8)`。"""
    loop = asyncio.get_running_loop()
    return await loop.run_in_executor(
        _play_executor,
        lambda: _resolve_play_url_sync(
            account_id=account_id,
            pick_code=pick_code,
            raw_ua=raw_ua,
            settings=settings,
            pan_path_hint=pan_path_hint,
            is_probe=is_probe,
        ),
    )
