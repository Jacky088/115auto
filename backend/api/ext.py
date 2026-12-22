"""对外 API：供 Home Assistant / 脚本等第三方集成的轻量只读+入队接口。

鉴权：请求头 X-API-Token 与设置页生成的 api_token 比对（常数时间比较）；
token 留空 = 对外 API 关闭。附带简易限速，防第三方脚本失控打爆本机。
路由前缀 /api/ext/v1，与网页登录体系（JWT）完全隔离。
"""
import re
import secrets
import threading
import time

from fastapi import APIRouter, Depends, Header, HTTPException, Request

_STATUS_ZH = {"queued": "排队中", "running": "执行中", "submitted": "已提交", "success": "成功"}

from .. import database as db
from ..core import logstream
from ..worker.queue_worker import validate_link
from .manage._common import _client_ip

router = APIRouter(prefix="/api/ext/v1")

# 对外 API 限速（双层）：全局 60 秒窗口 120 次 + 单来源 60 秒窗口 30 次。
# 只用全局桶时，未认证的垃圾请求可以占满预算，把合法 HA 集成饿成 429；
# 单来源小桶保证任何单一 IP 都无法独占全局预算，全局桶仍兜底防多源失控。
_rl_lock = threading.Lock()
_rl_records: list[float] = []
_rl_per_ip: dict[str, list[float]] = {}
_RATE_LIMIT = 120
_RATE_WINDOW = 60.0
_IP_RATE_LIMIT = 30
_rl_ip_max = 1000  # 跟踪的来源数上限，防内存膨胀


def _rate_limited(ip: str = "") -> bool:
    now = time.time()
    with _rl_lock:
        while _rl_records and now - _rl_records[0] > _RATE_WINDOW:
            _rl_records.pop(0)
        if len(_rl_records) >= _RATE_LIMIT:
            return True
        if ip:
            recs = [t for t in _rl_per_ip.get(ip, []) if now - t < _RATE_WINDOW]
            if len(recs) >= _IP_RATE_LIMIT:
                _rl_per_ip[ip] = recs
                return True
            recs.append(now)
            if len(_rl_per_ip) > _rl_ip_max:
                oldest = min(_rl_per_ip, key=lambda k: _rl_per_ip[k][-1] if _rl_per_ip[k] else 0)
                _rl_per_ip.pop(oldest, None)
            _rl_per_ip[ip] = recs
        _rl_records.append(now)
        return False


def require_token(x_api_token: str = Header(default=""), request: Request = None):
    # 限速在鉴权前计数：失败尝试同样受限，防爆破（通过可信代理感知真实客户端 IP）
    ip = _client_ip(request) if request is not None else ""
    if _rate_limited(ip):
        raise HTTPException(429, f"请求过于频繁（单来源 {_IP_RATE_LIMIT} 次/分钟、"
                                 f"全局 {_RATE_LIMIT} 次/分钟），请降低调用频率")
    token = str(db.get_setting("api_token", "") or "").strip()
    if not token:
        raise HTTPException(403, "对外 API 未启用（请在设置页生成 API Token 后开启）")
    try:
        # encode 比较：非 ASCII 的畸形头不会抛 TypeError
        ok = secrets.compare_digest(x_api_token.encode("utf-8"), token.encode("utf-8"))
    except Exception:
        ok = False
    if not x_api_token or not ok:
        raise HTTPException(401, "API Token 无效")


def _share_code_from_url(url: str) -> tuple[str, str]:
    """从 115 分享链接提取 (share_code, receive_code)。"""
    m = re.search(
        r"(?:(?:115|115cdn|anxia)\.com/s/|115://)([0-9A-Za-z]+)(?:\?password=([0-9A-Za-z]+))?",
        url or "",
    )
    if m:
        return m.group(1), m.group(2) or ""
    return "", ""


def _resolve_ext_account_id(raw_aid) -> int:
    from ..pan115 import manager as pan_mgr
    if raw_aid is None:
        return pan_mgr.resolve_account_id(None)
    try:
        aid = int(raw_aid)
    except (TypeError, ValueError):
        raise HTTPException(400, "account_id 必须是整数")
    if aid <= 0 or not db.get_account(aid):
        raise HTTPException(404, f"账户 #{aid} 不存在")
    return aid


@router.get("/status", dependencies=[Depends(require_token)])
def status(account_id: int | None = None):
    """运行状态摘要（队列/今日额度/空间）。"""
    from datetime import datetime
    from ..pan115 import client as pan, manager as pan_mgr

    aid = _resolve_ext_account_id(account_id)
    with pan_mgr.account_scope(aid):
        queued = db.query("SELECT count(*) c FROM transfers WHERE account_id=? AND status='queued'", (aid,), one=True)["c"]
        day_start = datetime.now().replace(hour=0, minute=0, second=0, microsecond=0).timestamp()
        today_s = db.query("SELECT count(*) c FROM transfers WHERE account_id=? AND status='success' AND created_at>=?",
                           (aid, day_start), one=True)["c"]
        space = None
        try:
            sp = pan.space_info()
            space = {"used": sp.get("use", 0), "total": sp.get("total", 0),
                     "free": sp.get("free", 0), "ratio": sp.get("ratio", 0)}
        except Exception:
            pass
        return {"account_id": aid,
                "running": bool(db.get_setting("running", False)),
                "paused": bool(db.get_setting("paused", False)),
                "queue": queued,
                "today_success": today_s,
                "quota_today": db.quota_today(aid),
                "daily_limit": db.get_account_setting(aid, "daily_limit", 50),
                "space": space,
                "time": time.time()}


@router.get("/transfers/recent", dependencies=[Depends(require_token)])
def recent_transfers(limit: int = 20, account_id: int | None = None):
    """最近转存记录（默认 20 条，最多 100）。"""
    aid = _resolve_ext_account_id(account_id)
    limit = max(1, min(limit, 100))
    rows = db.query("SELECT id,account_id,kind,share_code,share_url,title,category,target_dir,size,file_count,"
                    "status,error,channel,created_at,finished_at FROM transfers WHERE account_id=? ORDER BY id DESC LIMIT ?",
                    (aid, limit))
    return [dict(r) for r in rows]


@router.post("/transfers", dependencies=[Depends(require_token)])
def enqueue_transfer(body: dict):
    """手动入队一个分享转存任务。

    body: {"share_url": "https://115.com/s/xxx?password=yyy"} 或
          {"share_code": "xxx", "receive_code": "yyy"}，可选 "title"、"account_id"。
    返回 {queued, duplicate, id}。重复链接按 duplicate 留痕不重复转存。
    """
    from ..pan115 import manager as pan_mgr
    aid = _resolve_ext_account_id(body.get("account_id"))
    url = str(body.get("share_url") or "").strip()
    code = str(body.get("share_code") or "").strip()
    rc = str(body.get("receive_code") or "").strip()
    if url and not code:
        code, rc = _share_code_from_url(url)
    elif url and code:
        url_code, _ = _share_code_from_url(url)
        if not url_code or url_code != code:
            raise HTTPException(400, "share_url 格式不合法或与 share_code 不一致")
    if not rc and "?" in url:
        m = re.search(r"[?&]password=([0-9A-Za-z]+)", url)
        if m:
            rc = m.group(1)
    share_url = url or f"https://115.com/s/{code}" + (f"?password={rc}" if rc else "")
    err = validate_link("share", code, share_url)
    if err:
        raise HTTPException(400, err)
    if not bool(db.get_account_setting(aid, "enable_share_transfer", True)):
        raise HTTPException(400, "「115 分享链接转存」功能开关已关闭")
    title = str(body.get("title") or "")[:200]
    from ..core import classifier
    cat = classifier.classify(title, account_id=aid)[0] if title else ""
    if cat:
        route_row = db.query("SELECT target_dir FROM routes WHERE account_id=? AND category=?", (aid, cat), one=True)
        if route_row is not None:
            raw_td = str(route_row["target_dir"] or "").strip()
            if not raw_td or raw_td.lower() == "skip":
                raise HTTPException(400, f"分类「{cat}」的分享转存目录已设为跳过")
            target_dir = raw_td
        else:
            uncls = str(db.get_account_setting(aid, "unclassified_action", "skip") or "skip").strip()
            if uncls.lower() == "skip":
                target_dir = str(db.get_account_setting(aid, "default_target_dir", "/来自TG的转存") or "/来自TG的转存")
            else:
                target_dir = uncls
    else:
        uncls = str(db.get_account_setting(aid, "unclassified_action", "skip") or "skip").strip()
        if uncls.lower() == "skip":
            target_dir = str(db.get_account_setting(aid, "default_target_dir", "/来自TG的转存") or "/来自TG的转存")
        else:
            target_dir = uncls
    row = db.query("SELECT id, status FROM transfers WHERE account_id=? AND share_code=?"
                   " AND status IN ('queued','running','submitted','success') ORDER BY id LIMIT 1",
                   (aid, code), one=True)
    if row:
        return {"queued": False, "duplicate": True, "id": row["id"],
                "reason": f"已存在记录 #{row['id']}（状态：{_STATUS_ZH.get(row['status'], '处理中')}）"}
    # 并发兜底：两个请求可能同时通过上方查重，随后触发部分唯一索引冲突；
    # 捕获后按 duplicate 返回，而不是把 IntegrityError 抛成 500。
    import sqlite3
    try:
        new_id = db.insert(
            "INSERT INTO transfers(account_id,kind,share_code,receive_code,share_url,title,category,target_dir,"
            "status,bypass_filters,created_at) VALUES(?,'share',?,?,?,?,?,?,'queued',0,?)",
            (aid, code, rc, share_url, title, cat, target_dir, time.time()))
    except sqlite3.IntegrityError:
        row = db.query("SELECT id, status FROM transfers WHERE account_id=? AND share_code=?"
                       " AND status IN ('queued','running','submitted','success')"
                       " ORDER BY id LIMIT 1", (aid, code), one=True)
        return {"queued": False, "duplicate": True,
                "id": row["id"] if row else None,
                "reason": f"已存在记录 #{row['id']}（状态：{_STATUS_ZH.get(row['status'], '处理中')}）" if row else "该分享已在队列中"}
    with pan_mgr.account_scope(aid):
        logstream.info("transfer", f"对外 API 入队分享转存: {code}" + (f"（{title[:40]}）" if title else ""))
    return {"queued": True, "duplicate": False, "id": new_id, "account_id": aid}
