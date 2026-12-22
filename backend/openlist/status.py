"""OpenList 健康探测流水线、内存状态存储与 STRM 内网自检。"""
from __future__ import annotations

import threading
import time
from typing import Any

from .. import database as db
from ..core import logstream
from .client import (
    OpenListAuthError,
    OpenListError,
    OpenListNeed2FA,
    get_client,
    get_openlist_settings,
    read_admin_password,
)
from .mapping import check_account_mapping

_status_lock = threading.Lock()
_status: dict[str, Any] = {
    "enabled": False,
    "checked_at": 0,
    "latency_ms": 0,
    "reachable": False,
    "auth": "unknown",
    "version": "",
    "storages": {"total": 0, "work": 0, "broken": 0},
    "accounts": [],
    "detail": "尚未检测",
}
_last_notify_state: str = ""


def get_status() -> dict[str, Any]:
    """返回内存中的 OpenList 健康状态（不含任何密钥）。"""
    cfg = get_openlist_settings()
    with _status_lock:
        snap = dict(_status)
        snap["storages"] = dict(_status.get("storages") or {})
        snap["accounts"] = [dict(a) for a in (_status.get("accounts") or [])]
        snap["enabled"] = cfg["enabled"]
        return snap


def _save_status(new_state: dict[str, Any]) -> None:
    global _last_notify_state
    with _status_lock:
        _status.clear()
        _status.update(new_state)

    cfg = get_openlist_settings()
    cur_tag = "ok" if (new_state.get("reachable") and new_state.get("auth") == "ok") else "bad"
    should_notify = (
        (_last_notify_state and cur_tag != _last_notify_state)
        or (not _last_notify_state and cur_tag == "bad")
    )
    if cfg["enabled"] and cfg["notify"] and should_notify:
        try:
            from ..worker import jobs
            msg = (
                "🟢 OpenList 服务恢复正常"
                if cur_tag == "ok"
                else f"🟡 OpenList 服务状态异常：{new_state.get('detail') or '请检查服务'}"
            )
            jobs.notify(msg)
        except Exception:
            pass
    _last_notify_state = cur_tag


def run_probe() -> dict[str, Any]:
    """执行完整只读探测流水线（严禁调用 note_115_error / stop_system）。"""
    cfg = get_openlist_settings()
    if not cfg["enabled"]:
        state = {
            "enabled": False,
            "checked_at": int(time.time()),
            "latency_ms": 0,
            "reachable": False,
            "auth": "unknown",
            "version": "",
            "storages": {"total": 0, "work": 0, "broken": 0},
            "accounts": [],
            "detail": "OpenList 服务未启用",
        }
        _save_status(state)
        return get_status()

    t0 = time.monotonic()
    state: dict[str, Any] = {
        "enabled": True,
        "checked_at": int(time.time()),
        "latency_ms": 0,
        "reachable": False,
        "auth": "unknown",
        "version": "",
        "storages": {"total": 0, "work": 0, "broken": 0},
        "accounts": [],
        "detail": "",
    }
    try:
        cli = get_client()
    except (ValueError, OpenListError) as exc:
        state["detail"] = f"OpenList 内部地址配置无效：{exc}"
        logstream.warn("openlist", state["detail"])
        _save_status(state)
        return get_status()

    # 1. /ping 连通性
    try:
        cli.ping()
        state["reachable"] = True
    except OpenListError as exc:
        state["latency_ms"] = int((time.monotonic() - t0) * 1000)
        state["detail"] = f"OpenList 不可达：{exc}"
        logstream.warn("openlist", state["detail"])
        _save_status(state)
        return get_status()

    # 2. 登录换 Token
    if not read_admin_password():
        state["auth"] = "failed"
        state["latency_ms"] = int((time.monotonic() - t0) * 1000)
        state["detail"] = "尚未配置 OpenList 管理员密码"
        _save_status(state)
        return get_status()

    try:
        cli.login()
        state["auth"] = "ok"
    except OpenListNeed2FA as exc:
        state["auth"] = "need_2fa"
        state["latency_ms"] = int((time.monotonic() - t0) * 1000)
        state["detail"] = str(exc)
        _save_status(state)
        return get_status()
    except OpenListAuthError as exc:
        state["auth"] = "failed"
        state["latency_ms"] = int((time.monotonic() - t0) * 1000)
        state["detail"] = str(exc)
        logstream.warn("openlist", f"OpenList 登录失败：{exc}")
        _save_status(state)
        return get_status()
    except OpenListError as exc:
        state["auth"] = "failed"
        state["latency_ms"] = int((time.monotonic() - t0) * 1000)
        state["detail"] = str(exc)
        logstream.warn("openlist", f"OpenList 探测异常：{exc}")
        _save_status(state)
        return get_status()

    # 3. storage_list + 4. 各账户映射校验
    try:
        storages = cli.storage_list()
        work_cnt = sum(1 for s in storages if s.get("status") == "work")
        state["storages"] = {
            "total": len(storages),
            "work": work_cnt,
            "broken": max(0, len(storages) - work_cnt),
        }
        accounts = db.list_accounts(enabled_only=True) or [{"id": 1}]
        acc_results = []
        for acc in accounts:
            aid = int(acc["id"])
            acc_results.append(check_account_mapping(aid, client=cli, storages=storages))
        state["accounts"] = acc_results
        bad = [a for a in acc_results if a.get("mapping") not in ("ok", "unmapped")]
        if bad:
            state["detail"] = f"{len(bad)} 个工作区映射异常，请检查 OpenList 挂载路径"
        elif state["storages"]["broken"]:
            state["detail"] = "存在异常存储，请检查 OpenList 后台"
        else:
            state["detail"] = "运行正常"
    except OpenListError as exc:
        if isinstance(exc, OpenListAuthError):
            state["auth"] = "failed"
        state["detail"] = str(exc)
        logstream.warn("openlist", f"OpenList 存储探测失败：{exc}")

    state["latency_ms"] = int((time.monotonic() - t0) * 1000)
    _save_status(state)
    return get_status()


def probe_strm_internal(sample_url: str, account_id: int | None = None) -> dict[str, Any]:
    """STRM 自检第 2 步：内网校验 OpenList 挂载文件与 /d/ 直链重定向。"""
    cfg = get_openlist_settings()
    if not cfg["enabled"]:
        return {
            "key": "openlist_internal",
            "title": "OpenList 内网直链",
            "ok": True,
            "skipped": True,
            "detail": "未启用 OpenList 服务联动，已跳过内网探测",
        }
    if not sample_url:
        return {
            "key": "openlist_internal",
            "title": "OpenList 内网直链",
            "ok": False,
            "detail": "缺少可测试的 .strm 链接，跳过内网探测",
        }
    from urllib.parse import unquote, urlparse
    from ..pan115 import manager as _pan_mgr
    from .mapping import _extract_rel_path_from_strm_url

    aid = _pan_mgr.resolve_account_id(account_id)
    saved_mount = str(db.get_account_setting(aid, "media_strm_openlist_mount", "") or "").strip()
    saved_fs = str(db.get_account_setting(aid, "media_openlist_fs_mount", "") or "").strip()
    rel_from_mount = _extract_rel_path_from_strm_url(sample_url, saved_mount, saved_fs)
    if rel_from_mount:
        if saved_fs:
            vpath = f"/{saved_fs.strip('/')}/{rel_from_mount.lstrip('/')}"
        else:
            vpath = "/" + rel_from_mount.lstrip("/")
    else:
        parsed = urlparse(sample_url)
        path_part = unquote(parsed.path or "")
        marker = path_part.find("/d/")
        if marker >= 0:
            # 兼容反向代理子路径：https://host/openlist/d/<mount>/<rel>
            vpath = "/" + path_part[marker + 3:].lstrip("/")
        elif path_part.rstrip("/").endswith("/d"):
            vpath = "/"
        else:
            vpath = path_part if path_part.startswith("/") else "/" + path_part

    cli = get_client()
    try:
        meta = cli.fs_get(vpath)
        if meta.get("is_dir"):
            return {
                "key": "openlist_internal",
                "title": "OpenList 内网直链",
                "ok": False,
                "detail": f"内网定位到目录而非文件：{vpath}",
            }
        dl = cli.probe_direct_link(vpath)
        if dl == "302":
            return {
                "key": "openlist_internal",
                "title": "OpenList 内网直链",
                "ok": True,
                "detail": f"内网文件存在且直链跳转正常（{vpath}）",
            }
        if dl == "proxy_200":
            return {
                "key": "openlist_internal",
                "title": "OpenList 内网直链",
                "ok": False,
                "detail": "内网返回 200（经服务器中转，请在 OpenList 该存储中关闭 Web 代理）",
            }
        if dl == "forbidden":
            return {
                "key": "openlist_internal",
                "title": "OpenList 内网直链",
                "ok": False,
                "detail": "内网返回 401/403（请检查 OpenList 签名或目录密码设置）",
            }
        return {
            "key": "openlist_internal",
            "title": "OpenList 内网直链",
            "ok": False,
            "detail": f"内网直链探测返回未知状态（{vpath}）",
        }
    except OpenListError as exc:
        return {
            "key": "openlist_internal",
            "title": "OpenList 内网直链",
            "ok": False,
            "detail": f"内网探测失败：{exc}",
        }
