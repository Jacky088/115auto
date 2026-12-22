"""系统设置、代理/通知测试与历史日志查询导出路由。"""
import math
import re
import threading
import time

from fastapi import APIRouter, Depends, HTTPException

from ... import database as db
from ...core import logstream
from ...db.accounts import ACCOUNT_SETTING_KEYS
from ...pan115 import manager as pan_mgr
from ...worker import jobs
from ..deps import require_user
from ._common import SECRET_MASK, _clean_dir_action, _parse_bool

router = APIRouter()

_TEST_COOLDOWN_SEC = 3.0
_test_rl_lock = threading.Lock()
_test_last_at: dict[str, float] = {}


def _check_test_cooldown(key: str) -> None:
    now = time.monotonic()
    with _test_rl_lock:
        last = _test_last_at.get(key, 0.0)
        if now - last < _TEST_COOLDOWN_SEC:
            rem = max(1, int(_TEST_COOLDOWN_SEC - (now - last) + 0.99))
            raise HTTPException(429, f"测试过于频繁，请 {rem} 秒后再试")
        _test_last_at[key] = now


_SECRET_KEYS = frozenset({
    "notify_token", "tg_api_hash", "tg_phone", "proxy",
    "bark_url", "pushplus_token", "ntfy_url", "ntfy_token",
    "webhook_url", "api_token", "tmdb_api_key",
})

_URL_LABELS = {
    "bark_url": "Bark 推送地址",
    "ntfy_url": "ntfy 推送地址",
    "webhook_url": "Webhook 推送地址",
}


def _parse_strict_int(v, label: str, lo: int, hi: int) -> int:
    if isinstance(v, bool):
        raise HTTPException(400, f"{label}必须是整数")
    if isinstance(v, float):
        if not math.isfinite(v) or not v.is_integer():
            raise HTTPException(400, f"{label}必须是整数")
        n = int(v)
    elif isinstance(v, int):
        n = v
    elif isinstance(v, str):
        s = v.strip()
        if not re.fullmatch(r"-?\d+", s):
            raise HTTPException(400, f"{label}必须是整数")
        n = int(s)
    else:
        raise HTTPException(400, f"{label}必须是整数")
    if not (lo <= n <= hi):
        raise HTTPException(400, f"{label}必须在 {lo} ~ {hi} 之间（整数）")
    return n


def _parse_finite_float(v, label: str, lo: float, hi: float) -> float:
    if isinstance(v, bool):
        raise HTTPException(400, f"{label}必须是数字")
    try:
        f = float(v)
    except (TypeError, ValueError):
        raise HTTPException(400, f"{label}必须是数字")
    if not math.isfinite(f):
        raise HTTPException(400, f"{label}必须是有效数字")
    if f < lo or f > hi:
        raise HTTPException(400, f"{label}必须在 {lo:g} ~ {hi:g} 之间")
    return f

_SETTING_LABELS = {
    "poll_interval_min": "页面轮询最短间隔（秒）",
    "poll_interval_max": "页面轮询最长间隔（秒）",
    "transfer_interval_min": "转存间隔下限（秒）",
    "transfer_interval_max": "转存间隔上限（秒）",
    "running_timeout_min": "卡死任务回收超时（分钟）",
    "daily_limit": "每日转存上限",
    "offline_min_valid_mb": "云下载正片最小体积（MB）",
    "tg_api_id": "Telegram API ID",
    "auto_backup_days": "自动备份间隔（天）",
    "schedule_start": "定时计划开始时间",
    "schedule_end": "定时计划结束时间",
    "digest_time": "每日摘要推送时间",
    "auto_backup_time": "自动备份时间",
}


def _setting_label(k: str) -> str:
    return _SETTING_LABELS.get(k, "该项设置")


# ---------- settings ----------
_INT_SETTINGS = {
    # 轮询/转存间隔下限按风控保守值设定：115 转存类操作过快会触发风控，
    # TG 网页轮询过快也易被限流，因此分别限制在 15/30 秒以上
    "poll_interval_min": (15, 3600),
    "poll_interval_max": (15, 3600),
    "transfer_interval_min": (30, 1800),
    "transfer_interval_max": (30, 1800),
    "running_timeout_min": (15, 720),
    # 115 单账号每日转存安全上限：1~50（0 不再表示「不限制」）
    "daily_limit": (1, 50),
    "offline_min_valid_mb": (0, 10240),
    "tg_api_id": (0, 2 ** 31 - 1),
    "auto_backup_days": (1, 365),
}
_BOOL_SETTINGS = {"enable_share_transfer", "enable_offline_download",
                  "notify_transfer_success", "schedule_enabled",
                  "subscription_only", "dedup_by_name", "organize_enabled",
                  "share_update_enabled", "share_update_inherit_dir",
                  "quality_policy_enabled", "wash_enabled",
                  "space_guard_enabled",
                  "digest_enabled", "auto_backup_enabled",
                  "bundle_slim_db", "bundle_include_credentials",
                  "bundle_restore_credentials", "bundle_restore_meta"}





def _norm_setting(k: str, v):
    """归一化设置值；非法输入抛 400，避免脏配置让后台任务崩溃。"""
    if k == "tg_api_id":
        # Userbot 未配置时该值为空串：Settings 页会原样回传，必须允许空值，
        # 否则「保存设置」会被误判为非法整数而整体失败；非空值仍走下方整数范围校验。
        if v is None or (isinstance(v, str) and not v.strip()):
            return ""
    if k in _BOOL_SETTINGS:
        return _parse_bool(v)
    if k in _INT_SETTINGS:
        lo, hi = _INT_SETTINGS[k]
        if k == "daily_limit":
            return _parse_strict_int(v, "每日转存上限", lo, hi)
        if k == "auto_backup_days":
            return _parse_strict_int(v, "自动备份间隔（天）", lo, hi)
        return _parse_strict_int(v, _setting_label(k), lo, hi)
    if k == "min_size_gb":
        return round(_parse_finite_float(v, "分享体积下限（GB）", 0, 1000), 2)
    if k == "retry_backoff":
        if not isinstance(v, (list, tuple)) or not v:
            raise HTTPException(400, "重试退避至少需要填写一个大于 0 的秒数")
        vals = []
        for item in v:
            n = _parse_strict_int(item, "重试退避（秒）", 30, 86400)
            vals.append(n)
        return vals[:10]
    if k in ("schedule_start", "schedule_end", "digest_time", "auto_backup_time"):
        s = str(v).strip()
        if not re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", s):
            raise HTTPException(400, f"{_setting_label(k)}需为 HH:MM 格式（如 08:30）")
        return s
    if k == "auto_backup_channels":
        raw_items = v if isinstance(v, (list, tuple)) else (v.split(",") if isinstance(v, str) else [])
        out_ch = []
        for x in raw_items:
            cx = str(x).strip()
            if cx in ("tgbot", "webdav", "local") and cx not in out_ch:
                out_ch.append(cx)
        return out_ch
    if k == "bundle_meta_mode":
        s = str(v or "nfo").strip()
        if s not in ("nfo", "all", "none"):
            raise HTTPException(400, "迁移包元数据模式无效（仅支持：仅 .nfo / 全部 / 不含元数据）")
        return s
    if k in ("bundle_export_dest", "bundle_restore_source"):
        s = str(v or "local").strip()
        if s not in ("local", "webdav"):
            raise HTTPException(400, "迁移包导出/恢复位置无效（仅支持本地或 WebDAV）")
        return s
    if k == "notify_token":
        s = str(v or "").strip()
        if s and not re.fullmatch(r"[0-9A-Za-z_:\-]+", s):
            raise HTTPException(400, "Telegram Bot Token 格式不正确")
        return s
    if k == "webhook_preset":
        s = str(v or "wecom").strip().lower()
        if s not in ("wecom", "feishu", "dingtalk", "custom"):
            raise HTTPException(400, "Webhook 类型无效（仅支持企业微信 / 飞书 / 钉钉 / 自定义 JSON）")
        return s
    if k == "webhook_template":
        s = str(v or "").strip()
        if len(s) > 4000:
            raise HTTPException(400, "Webhook 自定义模板不能超过 4000 字符")
        if s:
            import json
            sample = s
            for ph in ("{{title}}", "{{message}}"):
                sample = sample.replace(ph, "test")
            try:
                parsed = json.loads(sample)
            except Exception as e:
                raise HTTPException(400, "Webhook 自定义模板不是合法 JSON，请检查括号与引号（占位符 {{title}} / {{message}} 需放在引号内）") from e
            if not isinstance(parsed, dict):
                raise HTTPException(400, "Webhook 自定义模板必须是 JSON 对象（以 { 开头、以 } 结尾）")
        return s
    if k == "tg_mode":
        s = str(v).strip()
        if s not in ("polling", "userbot", "both"):
            raise HTTPException(400, "Telegram 接入方式无效（仅支持网页轮询 / Userbot / 两者都启用）")
        return s
    if k == "unclassified_action":
        return _clean_dir_action(v)
    if k == "proxy":  # 仅接受 http(s)/socks 代理地址：拦截换行/空格等脏值导致后台请求库解析崩溃。
        # 不拦截内网地址——局域网代理（如 http://192.168.x.x:7890）是合法部署场景，
        # 且本设置仅管理员登录后可改，不构成未认证攻击面
        s = str(v or "").strip()
        if s and not re.match(r"^(https?|socks5h?|socks4)://[^\s]+$", s, re.IGNORECASE):
            raise HTTPException(400, "代理地址需以 http://、https://、socks5://、socks5h:// 或 socks4:// 开头且不能包含空白字符")
        return s
    if k in ("bark_url", "ntfy_url", "webhook_url"):  # 推送地址必须是 http(s)：拦截回环/链路本地元数据 SSRF
        s = str(v or "").strip()
        if s:
            from ...core.url_safety import validate_outbound_http_url
            try:
                validate_outbound_http_url(s, _URL_LABELS.get(k, k))
            except ValueError as e:
                raise HTTPException(400, str(e)) from e
        return s.rstrip("/")
    if k == "verify_receive_delays":
        if not isinstance(v, (list, tuple)) or not v or len(v) > 5:
            raise HTTPException(400, "转存反查轮询间隔需为 1 ~ 5 个 0 ~ 60 秒的数字")
        vals = []
        for item in v:
            f = _parse_finite_float(item, "转存反查轮询间隔（秒）", 0, 60)
            vals.append(int(f) if f.is_integer() else round(f, 2))
        return vals
    if k == "schedule_jitter_min":
        return _parse_strict_int(v, "开工随机扰动（分钟）", 0, 30)
    if k == "batch_rest_enabled":
        return _parse_bool(v)
    if k == "batch_rest_count":
        return _parse_strict_int(v, "连存小憩笔数", 2, 20)
    if k in ("batch_rest_min_min", "batch_rest_max_min"):
        lbl = "最短小憩时间（分钟）" if k == "batch_rest_min_min" else "最长小憩时间（分钟）"
        return _parse_strict_int(v, lbl, 1, 60)
    if k == "health_check_interval_min":
        return _parse_strict_int(v, "健康检查间隔（分钟）", 1, 60)
    if k == "auto_move_mode":
        s = str(v or "").strip().lower()
        if s not in ("exact", "library"):
            raise HTTPException(400, "自动归档匹配模式仅支持 library 或 exact")
        return s
    if k in ("auto_move_season_folder", "auto_move_fuzzy_t2s", "auto_move_enabled",
             "auto_move_dedup_by_episode"):
        return _parse_bool(v)
    if k == "dedup_cache_ttl_sec":
        return _parse_strict_int(v, "查重缓存时间（秒）", 0, 600)
    if k == "quality_min_resolution":
        s = str(v or "").strip().lower()
        if s not in ("", "720p", "1080p", "2160p"):
            raise HTTPException(400, "最低画质仅支持 不限 / 720p / 1080p / 2160p")
        return s
    if k == "wash_archive_dir":
        # 115 网盘虚拟路径：必须以 / 开头；拒绝 \x00、\、.、.. 段
        s = str(v or "").strip()
        if s and (
            "\x00" in s
            or "\\" in s
            or not s.startswith("/")
            or any(p in (".", "..") for p in s.split("/") if p)
        ):
            raise HTTPException(400, "洗版归档目录需为以 / 开头的 115 网盘路径（如 /媒体库/云下载）")
        return s.rstrip("/") if s.strip("/") else ""
    if v is None:
        return ""
    if isinstance(v, str):
        s = v.strip()
        if len(s) > 512:
            raise HTTPException(400, f"{_setting_label(k)}长度不能超过 512 字符")
        return s
    if isinstance(v, (int, float, bool)):
        return str(v)
    raise HTTPException(400, f"{_setting_label(k)}的值类型不支持")


@router.get("/settings")
def get_settings(_=Depends(require_user)):
    aid = pan_mgr.resolve_account_id(None)
    keys = ["tg_mode", "enable_share_transfer", "enable_offline_download",
            "poll_interval_min", "poll_interval_max", "transfer_interval_min",
            "transfer_interval_max", "running_timeout_min", "daily_limit",
            "retry_backoff", "min_size_gb", "offline_min_valid_mb",
            "unclassified_action", "notify_token", "notify_chat_id",
            "notify_transfer_success", "proxy",
            "schedule_enabled", "schedule_start", "schedule_end",
            "schedule_jitter_min", "batch_rest_enabled", "batch_rest_count",
            "batch_rest_min_min", "batch_rest_max_min", "health_check_interval_min",
            "dedup_cache_ttl_sec", "verify_receive_delays",
            "tg_api_id", "tg_api_hash", "tg_phone",
            "subscription_only", "dedup_by_name", "organize_enabled",
            "share_update_enabled", "share_update_inherit_dir",
            "quality_policy_enabled", "quality_min_resolution", "wash_enabled", "wash_archive_dir",
            "space_guard_enabled",
            "tmdb_api_key",
            "bark_url", "pushplus_token", "pushplus_topic", "ntfy_url", "ntfy_token",
            "webhook_url", "webhook_preset", "webhook_template",
            "digest_enabled", "digest_time",
            "auto_backup_enabled", "auto_backup_days", "auto_backup_time",
            "auto_backup_channels",
            "bundle_meta_mode", "bundle_slim_db", "bundle_include_credentials",
            "bundle_export_dest", "bundle_restore_source",
            "bundle_restore_credentials", "bundle_restore_meta",
            "api_token", "auto_move_mode", "auto_move_season_folder", "auto_move_fuzzy_t2s",
            "auto_move_dedup_by_episode", "auto_move_enabled"]
    # 未配置过的键必须回代码默认值而非 null：前端会把 null 当「关」显示，
    # 且保存时 bool(null)=false 落库，把默认开启的功能（如每日摘要）悄悄关掉
    defaults = {"enable_share_transfer": True, "enable_offline_download": True,
                "tg_mode": "polling",
                "notify_transfer_success": True, "schedule_enabled": False,
                "schedule_start": "22:00", "schedule_end": "08:00",
                "schedule_jitter_min": 5, "batch_rest_enabled": True,
                "batch_rest_count": 3, "batch_rest_min_min": 2, "batch_rest_max_min": 5,
                "health_check_interval_min": 10, "dedup_cache_ttl_sec": 90,
                "verify_receive_delays": [2, 5, 8],
                "subscription_only": False, "dedup_by_name": True,
                "organize_enabled": False, "share_update_enabled": True,
                "share_update_inherit_dir": True,
                "quality_policy_enabled": False, "quality_min_resolution": "",
                "wash_enabled": False, "wash_archive_dir": "",
                "space_guard_enabled": True,
                "digest_enabled": True, "digest_time": "21:00",
                "auto_backup_enabled": False, "auto_backup_days": 7, "auto_backup_time": "04:00",
                "auto_backup_channels": [],
                "bundle_meta_mode": "nfo", "bundle_slim_db": True, "bundle_include_credentials": False,
                "bundle_export_dest": "local", "bundle_restore_source": "local",
                "bundle_restore_credentials": False, "bundle_restore_meta": True,
                "auto_move_enabled": False, "auto_move_dedup_by_episode": True,
                "auto_move_mode": "library", "auto_move_season_folder": True,
                "auto_move_fuzzy_t2s": True,
                "running_timeout_min": 60,
                "offline_min_valid_mb": 50,
                "webhook_preset": "wecom", "webhook_template": ""}
    # 密钥类键不回传明文（token/api_hash/推送 key/代理凭据等，口径与备份脱敏一致）：
    # 已配置 → 回哨兵值 SECRET_MASK（前端据此显示「已配置」），未配置 → 空串
    out = {
        k: (
            db.get_account_setting(aid, k, defaults.get(k))
            if k in ACCOUNT_SETTING_KEYS
            else db.get_setting(k, defaults.get(k))
        )
        for k in keys
    }
    for k in _SECRET_KEYS:
        out[k] = SECRET_MASK if str(out.get(k) or "").strip() else ""
    out["tg_admin_bound"] = bool(str(db.get_setting("tg_admin_id", "") or "").strip())
    return out


@router.post("/settings/tg_bind_code")
def create_tg_bind_code(_=Depends(require_user)):
    """生成一次性 TG Bot 管理员绑定码（10 分钟内有效，私聊 Bot 发送 /bind <绑定码>）。"""
    from ...worker.bot.bind_flow import create_bind_code

    code, ttl = create_bind_code()
    logstream.info("system", "已生成 TG Bot 管理员绑定码（10 分钟内有效，仅可使用一次）")
    return {"ok": True, "code": code, "expires_in": ttl}


@router.put("/settings")
def put_settings(body: dict, _=Depends(require_user)):
    aid = pan_mgr.resolve_account_id(None)
    allowed = {"tg_mode", "enable_share_transfer", "enable_offline_download",
               "poll_interval_min", "poll_interval_max", "transfer_interval_min",
               "transfer_interval_max", "running_timeout_min", "daily_limit",
               "retry_backoff", "min_size_gb", "offline_min_valid_mb",
               "unclassified_action", "notify_token", "notify_chat_id",
               "notify_transfer_success", "proxy",
               "schedule_enabled", "schedule_start", "schedule_end",
               "schedule_jitter_min", "batch_rest_enabled", "batch_rest_count",
               "batch_rest_min_min", "batch_rest_max_min", "health_check_interval_min",
               "dedup_cache_ttl_sec", "verify_receive_delays",
               "tg_api_id", "tg_api_hash", "tg_phone",
               "subscription_only", "dedup_by_name", "organize_enabled",
               "share_update_enabled", "share_update_inherit_dir",
               "quality_policy_enabled", "quality_min_resolution", "wash_enabled", "wash_archive_dir",
            "space_guard_enabled",
               "tmdb_api_key",
               "bark_url", "pushplus_token", "pushplus_topic", "ntfy_url", "ntfy_token",
               "webhook_url", "webhook_preset", "webhook_template",
               "digest_enabled", "digest_time",
               "auto_backup_enabled", "auto_backup_days", "auto_backup_time",
               "auto_backup_channels",
               "bundle_meta_mode", "bundle_slim_db", "bundle_include_credentials",
               "bundle_export_dest", "bundle_restore_source",
               "bundle_restore_credentials", "bundle_restore_meta",
               "api_token", "auto_move_mode", "auto_move_season_folder", "auto_move_fuzzy_t2s",
               "auto_move_dedup_by_episode", "auto_move_enabled"}
    # 先整体校验再落库：任一字段非法时不写入，避免半新半旧配置。
    # null 表示「前端从未配置过该键」，跳过不写，防止 bool(null)=false 把默认开启的功能关掉
    # 哨兵值 SECRET_MASK 表示「密钥保持已存值不变」（GET 掩码后的表单整体保存原样回传）
    updates = {k: _norm_setting(k, v) for k, v in body.items()
               if k in allowed and v is not None
               and not (k in _SECRET_KEYS and v == SECRET_MASK)}
    # 间隔成对交叉校验（单边提交时结合已存另一侧值）
    for lo_k, hi_k, dlo, dhi in (
        ("poll_interval_min", "poll_interval_max", 30, 120),
        ("transfer_interval_min", "transfer_interval_max", 60, 180),
    ):
        if lo_k in updates or hi_k in updates:
            eff_lo = updates.get(lo_k, db.get_setting(lo_k, dlo))
            eff_hi = updates.get(hi_k, db.get_setting(hi_k, dhi))
            try:
                if int(eff_lo) > int(eff_hi):
                    if lo_k in updates and hi_k in updates:
                        updates[lo_k], updates[hi_k] = updates[hi_k], updates[lo_k]
                    else:
                        raise HTTPException(400, f"{_setting_label(lo_k)}（{eff_lo}）不能大于{_setting_label(hi_k)}（{eff_hi}）")
            except HTTPException:
                raise
            except (TypeError, ValueError):
                pass
    if "batch_rest_min_min" in updates or "batch_rest_max_min" in updates:
        eff_bmin = updates.get("batch_rest_min_min", db.get_setting("batch_rest_min_min", 2))
        eff_bmax = updates.get("batch_rest_max_min", db.get_setting("batch_rest_max_min", 5))
        if int(eff_bmin) > int(eff_bmax):
            raise HTTPException(400, f"小憩时间区间有误：最短小憩时间（{eff_bmin}分）不能大于最长小憩时间（{eff_bmax}分）")

    # 1. 115防风控定时计划校验：开启时开始时间与结束时间不能相同
    sched_on = updates.get("schedule_enabled")
    if sched_on is None:
        sched_on = bool(db.get_setting("schedule_enabled", False))
    if sched_on:
        s_start = str(updates.get("schedule_start", db.get_setting("schedule_start", "22:00")) or "22:00").strip()
        s_end = str(updates.get("schedule_end", db.get_setting("schedule_end", "08:00")) or "08:00").strip()
        if s_start == s_end:
            raise HTTPException(400, "防风控定时计划的开始时间与结束时间不能相同（如需全天候运行请关闭定时计划开关）！")

    # 2. 定时自动备份校验：仅当勾选 tgbot 途径时强制要求 Telegram Bot 凭据，仅当勾选 webdav 时校验配置
    backup_on = updates.get("auto_backup_enabled")
    if backup_on is None:
        backup_on = bool(db.get_setting("auto_backup_enabled", False))
    if backup_on:
        channels = updates.get("auto_backup_channels")
        if channels is None:
            channels = db.get_setting("auto_backup_channels", [])
        if not isinstance(channels, (list, tuple)):
            channels = [x.strip() for x in str(channels).split(",") if x.strip()]
        if not channels:
            raise HTTPException(400, "开启定时自动备份时，请至少勾选一种备份途径")
        if "tgbot" in channels:
            tg_token = str(updates.get("notify_token", db.get_setting("notify_token", "")) or "").strip()
            tg_chat_id = str(updates.get("notify_chat_id", db.get_setting("notify_chat_id", "")) or "").strip()
            if not tg_token or not tg_chat_id:
                raise HTTPException(400, "定时自动备份已勾选 Telegram Bot 途径，请先配置 Telegram Bot Token 与 Chat ID")
        if "webdav" in channels:
            from ...core import webdav
            if not webdav.is_configured() or not bool(db.get_setting("webdav_last_test_ok", False)):
                raise HTTPException(400, "定时自动备份已勾选 WebDAV 云端途径，请先完成 WebDAV 配置并通过「测试连接」")

    # 2.5 开启自动归档分流时必须至少存在一条启用规则
    if updates.get("auto_move_enabled") is True:
        enabled_rules = db.query(
            "SELECT COUNT(*) c FROM auto_move_rules WHERE account_id=? AND enabled=1",
            (aid,), one=True,
        )["c"]
        if int(enabled_rules or 0) <= 0:
            raise HTTPException(400, "开启「自动归档分流」前，请先至少添加并启用一条归档规则")

    # 3. 洗版升级依赖质量策略总开关，且必须指定旧版归档目录
    qual_on = updates.get("quality_policy_enabled")
    if qual_on is None:
        qual_on = bool(db.get_setting("quality_policy_enabled", False))
    wash_on = updates.get("wash_enabled")
    if wash_on is None:
        wash_on = bool(db.get_setting("wash_enabled", False))
    if not qual_on:
        if updates.get("wash_enabled") is True:
            raise HTTPException(400, "开启「洗版升级」前，请先开启「质量策略」")
        if wash_on:
            updates["wash_enabled"] = False
            wash_on = False
    if wash_on:
        archive = str(updates.get("wash_archive_dir", db.get_setting("wash_archive_dir", "")) or "").strip()
        # 根目录 "/" 归一化后为空：视为未配置，避免"归档到根目录"这种危险默认
        if not archive.strip("/"):
            raise HTTPException(400, "开启「洗版升级」必须先填写旧版归档目录（如 /媒体库/洗版归档），"
                                     "升级后的旧版本会移入该目录而不是被删除")

    import json as _json
    default_aid = db.get_default_account_id()
    old_proxy = str(db.get_setting("proxy", "") or "") if "proxy" in updates else None
    reset_conflict = False
    with db.transaction() as conn:
        for k, v in updates.items():
            raw_v = _json.dumps(v, ensure_ascii=False)
            if k in ACCOUNT_SETTING_KEYS:
                conn.execute(
                    "INSERT OR REPLACE INTO account_settings(account_id, key, value) VALUES(?, ?, ?)",
                    (aid, k, raw_v),
                )
                if aid == default_aid:
                    conn.execute("INSERT OR REPLACE INTO settings(key, value) VALUES(?, ?)", (k, raw_v))
            else:
                conn.execute("INSERT OR REPLACE INTO settings(key, value) VALUES(?, ?)", (k, raw_v))
        # 若清空了旧版归档目录且媒体整理仍处于高画质替换，自动降级为安全跳过避免媒体设置页锁死
        if "wash_archive_dir" in updates and not str(updates["wash_archive_dir"] or "").strip("/"):
            cur_pol_row = conn.execute("SELECT value FROM settings WHERE key='media_conflict_policy'").fetchone()
            try:
                cur_pol = _json.loads(cur_pol_row[0]) if cur_pol_row else "skip"
            except Exception:
                cur_pol = "skip"
            if str(cur_pol or "skip") == "replace_if_better":
                conn.execute(
                    "INSERT OR REPLACE INTO settings(key, value) VALUES('media_conflict_policy', ?)",
                    (_json.dumps("skip"),),
                )
                reset_conflict = True
    if reset_conflict:
        logstream.warn("system", "旧版归档目录已清空，高画质替换冲突策略已自动回退为「安全跳过」")
    if "proxy" in updates and str(updates["proxy"] or "") != old_proxy:
        try:
            import asyncio
            from ...tg import userbot as _ub
            if _ub.client is not None:
                loop = asyncio.get_running_loop()
                loop.create_task(_ub.reconnect_with_current_proxy())
        except RuntimeError:
            pass
    if any(k in updates for k in ("tg_api_id", "tg_api_hash")):
        logstream.warn("userbot", "已修改 Telegram API 凭据，如需切换账号请前往「账号管理」重新登录 Userbot")
    logstream.info("system", f"系统设置已更新（共 {len(updates)} 项）" if updates else "系统设置已保存（无变更）")
    return {"ok": True}


@router.post("/settings/proxy/test")
def test_proxy(body: dict = None, _=Depends(require_user)):
    """测试 TG 代理连通性（用输入框当前值，未保存也可直接测）。"""
    _check_test_cooldown("proxy")
    body = body or {}
    proxy = str(body.get("proxy") or "").strip()
    if not proxy or proxy == SECRET_MASK:
        # 输入框是掩码（未改动）或为空：回落到已保存配置
        proxy = str(db.get_setting("proxy", "") or "").strip()
    else:
        # 与保存入口（_norm_setting）同一格式校验：防止把任意 http://内网IP:端口 当代理做内网探测
        proxy = _norm_setting("proxy", proxy)
        if not proxy:
            raise HTTPException(400, "代理地址不能为空")
    t0 = time.monotonic()
    ok, detail = jobs.test_proxy(proxy)
    latency_ms = round((time.monotonic() - t0) * 1000)
    now_ts = time.time()
    if not ok:
        raise HTTPException(400, detail)
    return {"ok": True, "detail": detail, "latency_ms": latency_ms, "tested_at": now_ts}


@router.post("/settings/notify/test")
def test_notify(body: dict = None, _=Depends(require_user)):
    """发送测试通知。优先用传入的 Token/Chat ID（未保存也可直接测），否则用已保存配置。"""
    _check_test_cooldown("notify_tg")
    body = body or {}
    token = str(body.get("token") or "").strip()
    if not token or token == SECRET_MASK:
        token = str(db.get_setting("notify_token", "") or "").strip()
    if token and not re.fullmatch(r"[0-9A-Za-z_:\-]+", token):
        raise HTTPException(400, "Telegram Bot Token 格式无效")
    chat_id = str(body.get("chat_id") or "").strip() or str(db.get_setting("notify_chat_id", "") or "").strip()
    t0 = time.monotonic()
    ok, detail = jobs.send_test(token, chat_id)
    latency_ms = round((time.monotonic() - t0) * 1000)
    now_ts = time.time()
    if not ok:
        raise HTTPException(400, detail)
    return {"ok": True, "detail": "测试通知已成功发送至 Telegram", "latency_ms": latency_ms, "tested_at": now_ts}


@router.post("/settings/notify/test/{channel}")
def test_channel(channel: str, _=Depends(require_user)):
    """按渠道发送测试通知（tg / bark / pushplus / ntfy / webhook），用已保存的配置。

    返回 ok + 说明；失败时说明里含未配置提示或失败原因，前端直接展示。
    """
    _check_test_cooldown(f"notify_{channel}")
    t0 = time.monotonic()
    if channel == "tg":
        # 同步调用真实 send_test，避免异步入队假阳性返回「已发送」
        token = str(db.get_setting("notify_token", "") or "").strip()
        chat_id = str(db.get_setting("notify_chat_id", "") or "").strip()
        ok, detail = jobs.send_test(token, chat_id)
    else:
        ok, detail = jobs.test_channel(channel)
    latency_ms = round((time.monotonic() - t0) * 1000)
    now_ts = time.time()
    if not ok:
        raise HTTPException(400, detail)
    return {"ok": True, "detail": detail, "latency_ms": latency_ms, "tested_at": now_ts}


@router.post("/settings/digest/test")
def digest_test(_=Depends(require_user)):
    """立即推送一次每日摘要（内容与定时推送完全一致），用于验证摘要功能与通知渠道。"""
    _check_test_cooldown("digest")
    detail = jobs.notify_detail(jobs.digest_text())
    ok = any(detail.values())
    logstream.info("system", "已手动推送每日摘要（测试）" if ok else
                   "手动推送每日摘要失败：所有通知渠道都未成功（未配置或发送失败）")
    return {"ok": ok, "detail": detail}


# 兼容既有导入路径：日志相关函数仍可从 settings 模块访问
from .logs import _log_scope, export_logs, get_logs, log_days, log_modules  # noqa: E402, F401
