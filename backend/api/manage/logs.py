"""历史日志查询与导出路由（从 manage.settings 拆分的日志子模块）。"""
import re
import threading
import time

from fastapi import APIRouter, Depends, HTTPException

from ... import database as db
from ..deps import require_explicit_account_id, require_user
from ._common import _clamp_page, _like_escape

router = APIRouter()
_VALID_LEVELS = frozenset({"info", "warn", "error"})
_EXPORT_SEM = threading.BoundedSemaphore(2)
_ANSI_RE = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]")
_RETENTION_SEC = 7 * 86400


def _sanitize_export_text(s: object) -> str:
    txt = _ANSI_RE.sub("", str(s or ""))
    return txt.replace("\r\n", "\\n").replace("\r", "\\n").replace("\n", "\\n")


def _log_scope(include_all: bool, include_system: bool, aid: int) -> tuple[str, list]:
    """日志作用域：默认当前工作区（可含系统日志），include_all 时跨全部工作区。"""
    if include_all:
        return "1=1", []
    if include_system:
        return "(account_id=? OR account_id=0)", [aid]
    return "account_id=?", [aid]


@router.get("/logs/days")
def log_days(include_system: bool = True, include_all: bool = False,
             aid: int = Depends(require_explicit_account_id), _=Depends(require_user)):
    """最近 7 天按天统计（天、总数、错误数、警告数）。"""
    acc_cond, params = _log_scope(include_all, include_system, aid)
    cutoff = time.time() - _RETENTION_SEC
    rows = db.query(
        "SELECT date(created_at,'unixepoch','localtime') d, count(*) c,"
        " sum(CASE WHEN level='error' THEN 1 ELSE 0 END) err,"
        " sum(CASE WHEN level='warn' THEN 1 ELSE 0 END) warn"
        f" FROM logs WHERE ({acc_cond}) AND created_at>=? GROUP BY d ORDER BY d DESC LIMIT 7",
        tuple(params + [cutoff]),
    )
    return [dict(r) for r in rows]


@router.get("/logs/modules")
def log_modules(include_system: bool = True, include_all: bool = False,
                aid: int = Depends(require_explicit_account_id), _=Depends(require_user)):
    acc_cond, params = _log_scope(include_all, include_system, aid)
    cutoff = time.time() - _RETENTION_SEC
    rows = db.query(
        f"SELECT DISTINCT module FROM logs WHERE ({acc_cond}) AND created_at>=? ORDER BY module",
        tuple(params + [cutoff]),
    )
    return [r["module"] for r in rows if r["module"]]


@router.get("/logs")
def get_logs(date: str = "", level: str = "", module: str = "", search: str = "",
             include_system: bool = True, include_all: bool = False,
             page: int = 1, size: int = 100,
             aid: int = Depends(require_explicit_account_id), _=Depends(require_user)):
    """历史日志查询：按天（服务器本地时区）/级别/模块/关键词筛选，最多回溯 7 天。"""
    from datetime import datetime, timedelta
    page, size = _clamp_page(page, size, 500)
    scope_sql, params = _log_scope(include_all, include_system, aid)
    where = [scope_sql]
    if date:
        try:
            start = datetime.strptime(date, "%Y-%m-%d")
        except ValueError:
            raise HTTPException(400, "日期格式应为 YYYY-MM-DD")
        where += ["created_at>=?", "created_at<?"]
        params += [start.timestamp(), (start + timedelta(days=1)).timestamp()]
    else:
        where.append("created_at>=?")
        params.append(time.time() - _RETENTION_SEC)
    if level:
        lv = level.strip().lower()
        if lv not in _VALID_LEVELS:
            raise HTTPException(400, "日志级别无效（仅支持 info / warn / error）")
        where.append("level=?"); params.append(lv)
    if module:
        where.append("module=?"); params.append(module)
    if search and search.strip():
        where.append("message LIKE ? ESCAPE '\\'")
        params.append(f"%{_like_escape(search.strip()[:100])}%")
    w = " AND ".join(where)
    with db._lock:
        db._conn.execute("BEGIN")
        try:
            total = db._conn.execute(f"SELECT count(*) c FROM logs WHERE {w}", tuple(params)).fetchone()["c"]
            rows = db._conn.execute(
                f"SELECT * FROM logs WHERE {w} ORDER BY id DESC LIMIT ? OFFSET ?",
                tuple(params + [size, (page - 1) * size]),
            ).fetchall()
        finally:
            db._conn.execute("COMMIT")
    return {"total": total, "items": [dict(r) for r in rows]}


@router.get("/logs/export")
def export_logs(date: str = "", level: str = "", module: str = "", search: str = "",
                include_system: bool = True, include_all: bool = False,
                aid: int = Depends(require_explicit_account_id), _=Depends(require_user)):
    """导出当前工作区某天（默认最近 7 天）日志为文本文件（分批流式输出 + 并发限制）。"""
    from datetime import datetime, timedelta
    from fastapi.responses import StreamingResponse
    if not _EXPORT_SEM.acquire(blocking=False):
        raise HTTPException(429, "当前日志导出任务较多，请稍后再试")
    try:
        scope_sql, scope_params = _log_scope(include_all, include_system, aid)
        where = [f"({scope_sql})"]
        base_list = list(scope_params)
        if date:
            try:
                start = datetime.strptime(date, "%Y-%m-%d")
            except ValueError:
                raise HTTPException(400, "日期格式应为 YYYY-MM-DD")
            where += ["created_at>=?", "created_at<?"]
            base_list += [start.timestamp(), (start + timedelta(days=1)).timestamp()]
            fname = f"logs_{'all_' if include_all else ''}{start.strftime('%Y-%m-%d')}.txt"
        else:
            where.append("created_at>=?")
            base_list.append(time.time() - _RETENTION_SEC)
            fname = f"logs_{'all_' if include_all else ''}7days.txt"
        if level:
            lv = level.strip().lower()
            if lv not in _VALID_LEVELS:
                raise HTTPException(400, "日志级别无效（仅支持 info / warn / error）")
            where.append("level=?"); base_list.append(lv)
        if module:
            where.append("module=?"); base_list.append(module)
        if search and search.strip():
            where.append("message LIKE ? ESCAPE '\\'")
            base_list.append(f"%{_like_escape(search.strip()[:100])}%")
        where_sql = " AND ".join(where)
        base_params = tuple(base_list)
    except Exception:
        _EXPORT_SEM.release()
        raise

    def _iter_lines():
        try:
            last_id = 0
            batch_size = 2000
            first_line = True
            while True:
                rows = db.query(
                    f"SELECT id, created_at, level, module, message, account_id FROM logs "
                    f"WHERE {where_sql} AND id>? ORDER BY id LIMIT ?",
                    base_params + (last_id, batch_size),
                )
                if not rows:
                    break
                chunk = []
                for r in rows:
                    prefix = "" if first_line else "\n"
                    first_line = False
                    acct = ""
                    if include_all:
                        acct_id = int(r["account_id"] or 0)
                        acct = "[系统] " if acct_id == 0 else f"[工作区#{acct_id}] "
                    safe_msg = _sanitize_export_text(r["message"])
                    chunk.append(
                        f"{prefix}{time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(r['created_at']))}"
                        f" [{r['level']}] {acct}{r['module']} {safe_msg}"
                    )
                last_id = int(rows[-1]["id"])
                yield "".join(chunk)
                if len(rows) < batch_size:
                    break
        finally:
            _EXPORT_SEM.release()

    return StreamingResponse(
        _iter_lines(),
        media_type="text/plain; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{fname}"'},
    )
