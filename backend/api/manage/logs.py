"""历史日志查询与导出路由（从 manage.settings 拆分的日志子模块）。"""
import time

from fastapi import APIRouter, Depends, HTTPException

from ... import database as db
from ...pan115 import manager as pan_mgr
from ..deps import require_user
from ._common import _clamp_page, _like_escape

router = APIRouter()


def _log_scope(include_all: bool, include_system: bool, aid: int) -> tuple[str, list]:
    """日志作用域：默认当前工作区（可含系统日志），include_all 时跨全部工作区。"""
    if include_all:
        return "1=1", []
    if include_system:
        return "(account_id=? OR account_id=0)", [aid]
    return "account_id=?", [aid]


@router.get("/logs/days")
def log_days(include_system: bool = True, include_all: bool = False, _=Depends(require_user)):
    """最近 7 天按天统计（天、总数、错误数、警告数）。"""
    aid = pan_mgr.resolve_account_id(None)
    acc_cond, params = _log_scope(include_all, include_system, aid)
    rows = db.query(
        "SELECT date(created_at,'unixepoch','localtime') d, count(*) c,"
        " sum(CASE WHEN level='error' THEN 1 ELSE 0 END) err,"
        " sum(CASE WHEN level='warn' THEN 1 ELSE 0 END) warn"
        f" FROM logs WHERE {acc_cond} GROUP BY d ORDER BY d DESC LIMIT 7",
        tuple(params),
    )
    return [dict(r) for r in rows]


@router.get("/logs/modules")
def log_modules(include_system: bool = True, include_all: bool = False, _=Depends(require_user)):
    aid = pan_mgr.resolve_account_id(None)
    acc_cond, params = _log_scope(include_all, include_system, aid)
    rows = db.query(f"SELECT DISTINCT module FROM logs WHERE {acc_cond} ORDER BY module", tuple(params))
    return [r["module"] for r in rows if r["module"]]


@router.get("/logs")
def get_logs(date: str = "", level: str = "", module: str = "", search: str = "",
             include_system: bool = True, include_all: bool = False,
             page: int = 1, size: int = 100, _=Depends(require_user)):
    """历史日志查询：按天（服务器本地时区）/级别/模块/关键词筛选，最多回溯 7 天。"""
    from datetime import datetime, timedelta
    aid = pan_mgr.resolve_account_id(None)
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
        params.append(time.time() - 7 * 86400)
    if level:
        where.append("level=?"); params.append(level)
    if module:
        where.append("module=?"); params.append(module)
    if search and search.strip():
        where.append("message LIKE ? ESCAPE '\\'")
        params.append(f"%{_like_escape(search.strip()[:100])}%")
    w = " AND ".join(where)
    total = db.query(f"SELECT count(*) c FROM logs WHERE {w}", tuple(params), one=True)["c"]
    rows = db.query(f"SELECT * FROM logs WHERE {w} ORDER BY id DESC LIMIT ? OFFSET ?",
                    tuple(params + [size, (page - 1) * size]))
    return {"total": total, "items": [dict(r) for r in rows]}


@router.get("/logs/export")
def export_logs(date: str = "", include_all: bool = False, _=Depends(require_user)):
    """导出当前工作区某天（默认最近 7 天）日志为文本文件（分批流式输出，避免高并发/大日志 OOM）。"""
    from datetime import datetime, timedelta
    from fastapi.responses import StreamingResponse
    aid = pan_mgr.resolve_account_id(None)
    scope_sql, scope_params = _log_scope(include_all, True, aid)
    if date:
        try:
            start = datetime.strptime(date, "%Y-%m-%d")
        except ValueError:
            raise HTTPException(400, "日期格式应为 YYYY-MM-DD")
        where_sql = f"({scope_sql}) AND created_at>=? AND created_at<?"
        base_params = tuple(scope_params) + (start.timestamp(), (start + timedelta(days=1)).timestamp())
        fname = f"logs_{'all_' if include_all else ''}{date}.txt"
    else:
        where_sql = f"({scope_sql}) AND created_at>=?"
        base_params = tuple(scope_params) + (time.time() - 7 * 86400,)
        fname = f"logs_{'all_' if include_all else ''}7days.txt"

    def _iter_lines():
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
                chunk.append(
                    f"{prefix}{time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(r['created_at']))}"
                    f" [{r['level']}] {acct}{r['module']} {r['message']}"
                )
            last_id = int(rows[-1]["id"])
            yield "".join(chunk)
            if len(rows) < batch_size:
                break

    return StreamingResponse(
        _iter_lines(),
        media_type="text/plain; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{fname}"'},
    )
