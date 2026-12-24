"""115 扫码登录与 Cookie 校验/导入模块（独立于文件读写客户端，避免循环依赖）。"""
import io
import json
import re
import threading
import time

import qrcode
import qrcode.image.svg

from .. import config, database as db
from ..core import logstream
from . import manager as _mgr


def _pan():
    """延迟获取 client 模块引用，避免循环导入且保证测试 patch 透明生效。"""
    from . import client
    return client


# ---------- 扫码登录 ----------

# 扫码登录可用的 115 客户端标识（与 p115client 的 APP_TO_SSOENT 已知集合一致）：
# qrcode_poll 的 app 参数来自请求体，白名单防止任意字符串直打 115 登录接口
_QR_LOGIN_APPS = frozenset({
    "web", "desktop", "ios", "bios", "115ios", "android", "bandroid", "115android",
    "ipad", "bipad", "115ipad", "tv", "apple_tv", "qandroid", "qios", "qipad",
    "os_windows", "os_mac", "os_linux", "windows", "mac", "linux",
    "wechatmini", "alipaymini", "harmony",
})


def _norm_qr_app(app) -> str:
    a = str(app or "").strip() or "alipaymini"
    return a if a in _QR_LOGIN_APPS else "alipaymini"


_QR_SESSION_TTL = 600.0
_qr_sessions_lock = threading.Lock()
_qr_sessions: dict[str, dict] = {}


def _prune_qr_sessions(now: float) -> None:
    stale = [k for k, v in _qr_sessions.items() if now - float(v.get("created_at") or 0) > _QR_SESSION_TTL]
    for k in stale:
        _qr_sessions.pop(k, None)


def get_qr_session(uid: str) -> dict | None:
    """获取服务端保存的扫码会话绑定信息（防止前端篡改 token.account_id / app）。"""
    key = str(uid or "").strip()
    if not key:
        return None
    now = time.time()
    with _qr_sessions_lock:
        _prune_qr_sessions(now)
        rec = _qr_sessions.get(key)
        return dict(rec) if rec else None


def mark_qr_session_result(uid: str, result: dict) -> None:
    key = str(uid or "").strip()
    if not key:
        return
    with _qr_sessions_lock:
        rec = _qr_sessions.get(key)
        if rec is not None:
            rec["result"] = dict(result)


def qrcode_create(account_id: int | None = None) -> dict:
    """生成登录二维码并绑定发起工作区。返回 {uid, qr_svg, token, app, account_id}。"""
    from p115client import P115Client
    aid = _mgr.resolve_account_id(account_id)
    app = _norm_qr_app(db.get_setting("115_app", "alipaymini"))
    resp = P115Client.login_qrcode_token(app=app)
    token = dict(resp["data"])
    qr_content = token.pop("qrcode", "") or f"https://115.com/scan/dg-{token['uid']}"
    token["account_id"] = aid
    now = time.time()
    with _qr_sessions_lock:
        _prune_qr_sessions(now)
        _qr_sessions[str(token["uid"])] = {
            "account_id": aid,
            "app": app,
            "created_at": now,
            "result": None,
        }
    img = qrcode.make(qr_content, image_factory=qrcode.image.svg.SvgPathImage)
    buf = io.BytesIO()
    img.save(buf)
    return {
        "uid": token["uid"],
        "qr_svg": buf.getvalue().decode(),
        "token": token,  # 含 uid/time/sign，用于轮询
        "app": app,
        "account_id": aid,
    }


def qrcode_poll(token: dict) -> dict:
    """长轮询扫码状态（115 接口挂起最长 30s）。

    返回 status: 0 等待 / 1 已扫描 / 2 已确认 / 负数 过期或取消。
    """
    from p115client import P115Client
    poll_token = {k: v for k, v in (token or {}).items() if k != "account_id"}
    try:
        resp = P115Client.login_qrcode_scan_status(poll_token, timeout=32)
    except Exception as e:
        logstream.warn("115", f"扫码状态查询异常（视为继续等待）: {e}")
        return {"status": 0}  # 网络抖动视为继续等待
    data = resp.get("data") or {}
    status = data.get("status", 0)
    return {"status": status}


_finish_lock = threading.Lock()  # 串行化取 cookie：并发调用会触发 115 风控

# 115 登录风控的已知错误 → 给用户的可操作指引（海外/机房 IP 最常触发）
_LOGIN_RISK_HINT = {
    "40101017": "115 风控拦截了本次登录（常见于海外/机房 IP）。可稍后重试或更换网络出口，"
                "或使用「导入 Cookie」：在本地浏览器登录 115.com 后复制 Cookie 粘贴。",
}


def _record_login_risk_flag(reason: str) -> None:
    """命中 40101017 / IP登录异常 时写入只读历史风控标记，供界面提醒保持海外隔离模式。"""
    try:
        db.set_setting("pan115_login_risk_flag", {"reason": str(reason or "")[:120], "at": time.time()})
    except Exception:
        pass


def _login_err_hint(resp: dict) -> str:
    """把取 cookie 失败的原始返回翻译成带指引的错误信息（已知风控错误不展示原始 JSON）。"""
    errno = str(resp.get("errno") or resp.get("code") or "")
    if errno in _LOGIN_RISK_HINT:
        _record_login_risk_flag(f"errno={errno}")
        return _LOGIN_RISK_HINT[errno]
    raw = json.dumps(resp, ensure_ascii=False)[:300]
    if "IP登录异常" in raw:
        _record_login_risk_flag("IP登录异常")
        return ("115 登录风控（IP 登录异常），一般当日 0 点自动解禁；可更换网络出口重试，"
                "或点「手动导入 Cookie」。")
    return f"获取 cookie 失败: {_pan().Pan115Error._scrub(raw)}"


def _extract_uid_from_cookie(cookie: str) -> str:
    """从 115 Cookie 字符串中提取纯数字/前缀 UID（形如 UID=123456_A1_1700000000 -> 123456）。"""
    m = re.search(r"(?:^|;\s*)UID=([^;\s]+)", cookie or "", re.I)
    if not m:
        return ""
    raw = m.group(1).strip()
    return raw.split("_", 1)[0].strip() if "_" in raw else raw


def _check_duplicate_uid(uid: str, aid: int) -> None:
    """校验同一 115 UID 不允许重复绑定到其他工作区。"""
    clean_uid = str(uid or "").strip()
    if not clean_uid:
        return
    for acc in db.list_accounts():
        if int(acc["id"]) != int(aid) and str(acc.get("uid") or "").strip() == clean_uid:
            raise _pan().Pan115Error(
                f"该 115 账号（{clean_uid}）已绑定到工作区「{acc['name']}」，请勿重复绑定同一账号"
            )


def _reset_runtime_on_rebind(aid: int, old_uid: str, new_uid: str, pan_name: str = "") -> None:
    """换绑 115 登录态后统一清理旧账号风控/空间探针/目录缓存与扫描索引。"""
    rt = _mgr.get_runtime(aid)
    _pan().reset_client(account_id=aid)
    try:
        rt.clear_risk()
    except Exception:
        pass
    _pan().clear_dir_cache(aid)
    try:
        from ..api.files_common import _clear_stat_cache
        _clear_stat_cache(aid)
    except Exception:
        pass
    try:
        from ..worker import queue_guard, scan_index
        queue_guard.invalidate_space_probe(blocked=False, account_id=aid)
        queue_guard.clear_account_caches(aid)
        if old_uid and new_uid and old_uid != new_uid:
            scan_index.clear_account_jobs(aid)
            db.execute("DELETE FROM scan_entries WHERE account_id=?", (aid,))
            db.execute("DELETE FROM scan_dirs WHERE account_id=?", (aid,))
    except Exception:
        pass
    db.set_account_setting(aid, "space_blocked", False)
    db.set_account_setting(aid, "space_blocked_reason", "")
    db.set_account_setting(aid, "cookie_prewarn_at", 0)
    if pan_name:
        db.set_account_setting(aid, "pan_name", str(pan_name).strip())
    elif old_uid and new_uid and old_uid != new_uid:
        db.set_account_setting(aid, "pan_name", "")


def qrcode_finish(uid: str, app: str, account_id: int | None = None) -> dict:
    """扫码确认成功后取 cookie 并保存（支持按 account_id 写入独立 Cookie 文件）。"""
    from p115client import P115Client
    aid = _mgr.resolve_account_id(account_id)
    last_err: Exception | None = None
    app = _norm_qr_app(app)  # 白名单校验
    with _finish_lock:
        acc_before = db.get_account(aid)
        if not acc_before:
            raise _pan().Pan115Error("目标工作区不存在或已被删除，请刷新页面后重试")
        old_uid = str(acc_before.get("uid") or "").strip()
        cookie_path = _mgr.get_cookie_path(aid)
        for _ in range(3):
            try:
                resp = P115Client.login_qrcode_scan_result(uid, app)
                cookie = (resp.get("data") or {}).get("cookie", "") or resp.get("cookie", "")
                if cookie:
                    parsed_uid = _extract_uid_from_cookie(cookie)
                    if not db.get_account(aid):
                        raise _pan().Pan115Error("目标工作区不存在或已被删除，请刷新页面后重试")
                    _check_duplicate_uid(parsed_uid, aid)
                    config.write_secret_file(cookie_path, cookie)
                    _reset_runtime_on_rebind(aid, old_uid, parsed_uid)
                    update_fields: dict = {"cookie_ok": 1, "cookie_file": str(cookie_path)}
                    if parsed_uid:
                        update_fields["uid"] = parsed_uid
                        if old_uid and old_uid != parsed_uid:
                            update_fields["space_total"] = 0
                            update_fields["space_used"] = 0
                    db.update_account(aid, **update_fields)
                    db.set_account_setting(aid, "cookie_ok", True)
                    logstream.info("115", f"扫码登录成功（账户 #{aid}）", account_id=aid)
                    return {"ok": True, "account_id": aid, "uid": parsed_uid}
                # 确定性风控错误（老乡验证等）：重试无意义且会加重风控，直接给出指引
                errno = str(resp.get("errno") or resp.get("code") or "")
                if errno in _LOGIN_RISK_HINT:
                    raise _pan().Pan115Error(_login_err_hint(resp))
                last_err = _pan().Pan115Error(_login_err_hint(resp))
            except _pan().Pan115Error:
                raise
            except Exception as e:
                last_err = _pan().Pan115Error(str(e)[:240])
            time.sleep(1.5)
    raise last_err or _pan().Pan115Error("获取 cookie 失败")


def validate_cookie(cookie: str) -> dict:
    """Cookie 有效性校验统一入口：项目里所有「新增 Cookie」的地方（手动导入及
    未来其他方式）都必须经此校验通过后才能落盘。
    返回 {ok, name, cookie(归一化后), err}。"""
    from p115client import P115Client
    if any(ch in (cookie or "") for ch in ("\r", "\n", "\x00")):
        return {"ok": False, "name": "", "cookie": "", "err": "Cookie 不能包含换行或控制字符"}
    cookie = cookie.strip().strip('"').strip("'")
    if cookie.lower().startswith("cookie:"):
        cookie = cookie.split(":", 1)[1].strip()
    if not cookie:
        return {"ok": False, "name": "", "cookie": "", "err": "Cookie 为空"}
    if not all(re.search(rf"(?:^|;\s*){k}=[^;\s]+", cookie, re.I) for k in ("UID", "CID", "SEID")):
        return {"ok": False, "name": "", "cookie": "",
                "err": "Cookie 里缺少 UID/CID/SEID 字段：请复制完整的 115 登录 Cookie"
                       "（形如 UID=xxx;CID=xxx;SEID=xxx）"}
    try:
        client = P115Client(cookie)
        resp = client.user_my_info()
    except Exception as e:
        return {"ok": False, "name": "", "cookie": cookie,
                "err": f"Cookie 无法使用: {_pan().Pan115Error._scrub(str(e)[:200])}"}
    if not resp.get("state"):
        return {"ok": False, "name": "", "cookie": cookie,
                "err": f"Cookie 校验失败: {_pan().Pan115Error._scrub(str(resp)[:200])}"}
    data = resp.get("data", {}) or {}
    name = data.get("user_name", "") or data.get("uname", "")
    uid = str(data.get("user_id") or data.get("uid") or "").strip() or _extract_uid_from_cookie(cookie)
    return {"ok": True, "name": name, "uid": uid, "cookie": cookie, "err": ""}


def import_cookie(cookie: str, account_id: int | None = None) -> dict:
    """手动导入 cookie（海外 VPS 扫码被风控时的替代方案）：经统一校验入口通过后保存。"""
    aid = _mgr.resolve_account_id(account_id)
    v = validate_cookie(cookie)
    if not v["ok"]:
        raise _pan().Pan115Error(v["err"])
    uid = str(v.get("uid") or "").strip()
    pan_name = str(v.get("name") or "").strip()
    with _finish_lock:
        acc_before = db.get_account(aid)
        if not acc_before:
            raise _pan().Pan115Error("目标工作区不存在或已被删除，请刷新页面后重试")
        old_uid = str(acc_before.get("uid") or "").strip()
        _check_duplicate_uid(uid, aid)
        cookie_path = _mgr.get_cookie_path(aid)
        config.write_secret_file(cookie_path, v["cookie"])  # 落盘用校验时归一化后的同一份
        _reset_runtime_on_rebind(aid, old_uid, uid, pan_name=pan_name)
        update_fields: dict = {"cookie_ok": 1, "cookie_file": str(cookie_path)}
        if uid:
            update_fields["uid"] = uid
            if old_uid and old_uid != uid:
                update_fields["space_total"] = 0
                update_fields["space_used"] = 0
        db.update_account(aid, **update_fields)
        db.set_account_setting(aid, "cookie_ok", True)
        logstream.info("115", f"手动导入 Cookie 成功（账户 #{aid}：{pan_name}）", account_id=aid)
        return {"ok": True, "name": pan_name, "uid": uid, "account_id": aid}


