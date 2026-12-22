"""重复文件清理 REST API（清理规则 CRUD、Dry-Run 预览、确认执行、批次账本）。"""
from __future__ import annotations

import asyncio
import time

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field, field_validator

from .. import database as db
from ..core import transfer_gate
from ..pan115 import manager as pan_mgr
from ..worker import dedupe_worker, scan_index
from .manage import require_user
from .manage._common import _like_escape

router = APIRouter(prefix="/api/media/dedupe", dependencies=[Depends(require_user)])


MAX_MIN_SIZE_MB = 1024000


class DedupeRuleIn(BaseModel):
    name: str = ""
    source_dir: str
    include_subdirs: bool = True
    min_size_mb: int = 0
    enabled: bool = True

    @field_validator("min_size_mb", mode="before")
    @classmethod
    def _validate_min_size_mb(cls, v):
        if v is None or v == "":
            return 0
        if isinstance(v, bool):
            raise ValueError(f"忽略体积必须为 0～{MAX_MIN_SIZE_MB} 之间的整数（MB）")
        if isinstance(v, float):
            if not v.is_integer():
                raise ValueError("忽略体积必须为整数（MB）")
            v = int(v)
        elif isinstance(v, str):
            s = v.strip()
            if not s:
                return 0
            if not s.isdigit():
                raise ValueError(f"忽略体积必须为 0～{MAX_MIN_SIZE_MB} 之间的整数（MB）")
            v = int(s)
        if not isinstance(v, int) or v < 0 or v > MAX_MIN_SIZE_MB:
            raise ValueError(f"忽略体积必须在 0～{MAX_MIN_SIZE_MB} MB 之间")
        return v


class DedupePreviewIn(BaseModel):
    rule_ids: list[int] | None = Field(default=None, max_length=500)
    confirm_large: bool = False  # 预估目录超过 2 万时，前端确认后置 true 再发起


class DedupeDeleteItem(BaseModel):
    file_id: str
    sha1: str
    size: int = 0


class DedupeRunIn(BaseModel):
    rule_id: int | None = None
    rule_ids: list[int] | None = Field(default=None, max_length=500)
    delete_items: list[DedupeDeleteItem] = Field(max_length=5000)


def _norm_source(raw: str) -> str:
    s = str(raw or "").strip()
    if len(s) > 500:
        raise HTTPException(400, "清理源目录路径过长（最多 500 字符）")
    if "\x00" in s or "\\" in s:
        raise HTTPException(400, "清理源目录不能包含空字符或反斜杠")
    segs = [x for x in s.split("/") if x]
    if any(x in (".", "..") for x in segs):
        raise HTTPException(400, "清理源目录不能包含 . 或 .. 路径段")
    src = "/" + "/".join(segs)
    if src == "/":
        raise HTTPException(400, "清理源目录不能为根目录 `/` 或空")
    return src


def _norm_min_mb(raw: int) -> int:
    return max(0, min(MAX_MIN_SIZE_MB, int(raw or 0)))


# ---------- 清理规则 ----------

@router.get("/rules")
def list_rules():
    from ..pan115 import manager as _pan_mgr
    aid = _pan_mgr.resolve_account_id(None)
    return [dict(r) for r in db.query("SELECT * FROM dedupe_rules WHERE account_id=? ORDER BY id ASC", (aid,))]


@router.post("/rules")
def create_rule(body: DedupeRuleIn):
    from ..pan115 import manager as _pan_mgr
    aid = _pan_mgr.resolve_account_id(None)
    src = _norm_source(body.source_dir)
    rid = db.insert(
        "INSERT INTO dedupe_rules(account_id,name,source_dir,include_subdirs,min_size_mb,enabled,created_at) "
        "VALUES(?,?,?,?,?,?,?)",
        (
            aid,
            ((body.name or "").strip()[:80]) or src.rsplit("/", 1)[-1][:80],
            src,
            1 if body.include_subdirs else 0,
            _norm_min_mb(body.min_size_mb),
            1 if body.enabled else 0,
            time.time(),
        ),
    )
    return {"ok": True, "id": rid}


@router.put("/rules/{rule_id}")
def update_rule(rule_id: int, body: DedupeRuleIn):
    from ..pan115 import manager as _pan_mgr
    aid = _pan_mgr.resolve_account_id(None)
    if not db.query("SELECT id FROM dedupe_rules WHERE id=? AND account_id=?", (rule_id, aid), one=True):
        raise HTTPException(404, "清理规则不存在")
    src = _norm_source(body.source_dir)
    db.execute(
        "UPDATE dedupe_rules SET name=?, source_dir=?, include_subdirs=?, min_size_mb=?, enabled=? WHERE id=? AND account_id=?",
        (
            ((body.name or "").strip()[:80]) or src.rsplit("/", 1)[-1][:80],
            src,
            1 if body.include_subdirs else 0,
            _norm_min_mb(body.min_size_mb),
            1 if body.enabled else 0,
            rule_id, aid,
        ),
    )
    return {"ok": True}


@router.delete("/rules/{rule_id}")
def delete_rule(rule_id: int):
    from ..pan115 import manager as _pan_mgr
    aid = _pan_mgr.resolve_account_id(None)
    db.execute("DELETE FROM dedupe_rules WHERE id=? AND account_id=?", (rule_id, aid))
    return {"ok": True}


# ---------- 预览与执行 ----------

@router.post("/preview")
async def preview(body: DedupePreviewIn | None = None):
    aid = pan_mgr.resolve_account_id(None)
    if not await asyncio.to_thread(dedupe_worker.is_system_running):
        raise HTTPException(400, "系统处于停止状态，请先在顶栏点击「开始运行」后再预览")
    if not await asyncio.to_thread(lambda: bool(db.get_setting("media_dedupe_enabled", False))):
        raise HTTPException(400, "「重复清理」功能总开关已关闭，请先在「策略与设置」中开启")
    rids = body.rule_ids if body else None
    if rids is not None and len(rids) == 0:
        raise HTTPException(400, "请至少选择一条清理规则")
    confirm_large = bool(body.confirm_large) if body else False
    sql = "SELECT source_dir FROM dedupe_rules WHERE account_id=? AND enabled=1"
    params: list = [aid]
    if rids:
        sql += " AND id IN (" + ",".join("?" for _ in rids) + ")"
        params.extend(int(x) for x in rids)
    paths = [r["source_dir"] for r in await asyncio.to_thread(db.query, sql, tuple(params))]
    guard = await asyncio.to_thread(scan_index.scope_guard, paths, confirm_large)
    if guard:
        return guard
    return await dedupe_worker.preview_dedupe(rids, scan_index.ScanContext("dedupe_preview"), account_id=aid)


@router.post("/preview/start")
async def preview_start(body: DedupePreviewIn | None = None):
    """异步扫描预览：立即返回 job_id，前端轮询 /preview/status 显示进度。"""
    aid = pan_mgr.resolve_account_id(None)
    if not await asyncio.to_thread(dedupe_worker.is_system_running):
        raise HTTPException(400, "系统处于停止状态，请先在顶栏点击「开始运行」后再预览")
    if not await asyncio.to_thread(lambda: bool(db.get_setting("media_dedupe_enabled", False))):
        raise HTTPException(400, "「重复清理」功能总开关已关闭，请先在「策略与设置」中开启")
    rids = body.rule_ids if body else None
    if rids is not None and len(rids) == 0:
        raise HTTPException(400, "请至少选择一条清理规则")
    confirm_large = bool(body.confirm_large) if body else False
    sql = "SELECT source_dir FROM dedupe_rules WHERE account_id=? AND enabled=1"
    params: list = [aid]
    if rids:
        sql += " AND id IN (" + ",".join("?" for _ in rids) + ")"
        params.extend(int(x) for x in rids)
    paths = [r["source_dir"] for r in await asyncio.to_thread(db.query, sql, tuple(params))]
    guard = await asyncio.to_thread(scan_index.scope_guard, paths, confirm_large)
    if guard:
        return guard
    res = scan_index.start_job(
        "dedupe_preview", lambda ctx: dedupe_worker.preview_dedupe(rids, ctx, account_id=aid),
        account_id=aid)
    if not res.get("ok"):
        raise HTTPException(409, res.get("msg") or "扫描任务发起失败")
    return res


@router.get("/preview/status")
async def preview_status(job_id: str):
    aid = pan_mgr.resolve_account_id(None)
    return scan_index.job_status(job_id, account_id=aid)


@router.post("/preview/cancel")
async def preview_cancel(body: dict | None = None):
    aid = pan_mgr.resolve_account_id(None)
    return scan_index.cancel_job(str((body or {}).get("job_id") or ""), account_id=aid)


@router.post("/run")
async def run(body: DedupeRunIn):
    aid = pan_mgr.resolve_account_id(None)
    if not await asyncio.to_thread(dedupe_worker.is_system_running):
        raise HTTPException(400, "系统处于停止状态，请先在顶栏点击「开始运行」后再执行重复清理")
    if not await asyncio.to_thread(lambda: bool(db.get_setting("media_dedupe_enabled", False))):
        raise HTTPException(400, "「重复清理」功能总开关已关闭，请先在「策略与设置」中开启")
    gate = transfer_gate.for_account(aid)
    if gate.is_exclusive_busy():
        mode_label = transfer_gate.get_active_mode_label(account_id=aid)
        raise HTTPException(409, f"当前有互斥任务（{mode_label}）正在排队或执行中，请勿同时启动！")
    req_ids: list[int] = []
    if body.rule_ids is not None:
        req_ids = [int(x) for x in body.rule_ids if int(x) > 0]
        if not req_ids:
            raise HTTPException(400, "请指定有效的清理规则 ID")
    elif body.rule_id is not None:
        if int(body.rule_id) <= 0:
            raise HTTPException(400, "请指定有效的清理规则 ID")
        req_ids = [int(body.rule_id)]
    if req_ids:
        placeholders = ",".join("?" for _ in req_ids)
        rows = await asyncio.to_thread(
            db.query,
            f"SELECT id FROM dedupe_rules WHERE account_id=? AND enabled=1 AND id IN ({placeholders}) ORDER BY id ASC",
            (aid, *req_ids),
        )
    else:
        rows = await asyncio.to_thread(
            db.query, "SELECT id FROM dedupe_rules WHERE account_id=? AND enabled=1 ORDER BY id ASC", (aid,)
        )
    active_ids = [int(r["id"]) for r in rows]
    if not active_ids:
        raise HTTPException(400, "清理规则不存在或已停用，请刷新后重试")
    if not body.delete_items:
        raise HTTPException(400, "请至少选择一个需要移入回收站的重复文件")
    res = dedupe_worker.start_dedupe(active_ids, [x.model_dump() for x in body.delete_items], account_id=aid)
    if not res.get("ok"):
        raise HTTPException(409, res.get("msg") or "重复清理发起失败")
    return res


# ---------- 清理账本 ----------

@router.get("/records")
def list_records(batch_id: str = "", limit: int = 300):
    aid = pan_mgr.resolve_account_id(None)
    where = ["account_id=?"]
    params: list = [aid]
    if batch_id:
        where.append("batch_id=?")
        params.append(batch_id)
    lim = max(1, min(1000, int(limit or 300)))
    params.append(lim)
    records = [
        dict(r) for r in db.query(
            f"SELECT * FROM dedupe_records WHERE {' AND '.join(where)} ORDER BY id DESC LIMIT ?",
            tuple(params),
        )
    ]
    batches = [
        dict(r) for r in db.query(
            "SELECT batch_id, rule_id, COUNT(*) AS count, "
            "SUM(CASE WHEN status='deleted' THEN 1 ELSE 0 END) AS deleted, "
            "SUM(CASE WHEN status='failed' THEN 1 ELSE 0 END) AS failed, "
            "SUM(CASE WHEN status='deleted' THEN size ELSE 0 END) AS bytes, MAX(created_at) AS created_at "
            "FROM dedupe_records WHERE account_id=? GROUP BY batch_id, rule_id ORDER BY MAX(id) DESC LIMIT 50",
            (aid,),
        )
    ]
    return {"batches": batches, "records": records}


@router.get("/latest-report")
def get_latest_dedupe_report():
    """返回最近一轮重复清理战报（仅取最新批次汇总 + 按释放体积前 20 条）。"""
    aid = pan_mgr.resolve_account_id(None)
    last = db.query("SELECT batch_id FROM dedupe_records WHERE account_id=? ORDER BY id DESC LIMIT 1", (aid,), one=True)
    if not last or not last["batch_id"]:
        return {"empty": True}
    bid = str(last["batch_id"])
    st = db.query(
        "SELECT COUNT(*) AS total, MAX(created_at) AS finished_at, "
        "SUM(CASE WHEN status='deleted' THEN 1 ELSE 0 END) AS deleted, "
        "SUM(CASE WHEN status='failed' THEN 1 ELSE 0 END) AS failed, "
        "SUM(CASE WHEN status='deleted' THEN size ELSE 0 END) AS freed_bytes "
        "FROM dedupe_records WHERE account_id=? AND batch_id=?",
        (aid, bid),
        one=True,
    )
    items = [
        dict(r) for r in db.query(
            "SELECT * FROM dedupe_records WHERE account_id=? AND batch_id=? ORDER BY size DESC, id DESC LIMIT 20",
            (aid, bid),
        )
    ]
    return {
        "empty": False,
        "batch_id": bid,
        "finished_at": float((st["finished_at"] if st else 0) or 0),
        "total": int((st["total"] if st else 0) or 0),
        "deleted": int((st["deleted"] if st else 0) or 0),
        "failed": int((st["failed"] if st else 0) or 0),
        "freed_bytes": int((st["freed_bytes"] if st else 0) or 0),
        "items": items,
    }


@router.get("/records/paged")
def list_records_paged(batch_id: str = "", status: str = "", search: str = "", page: int = 1, page_size: int = 30):
    """分页检索重复清理历史台账，支持批次、状态与文件名/路径/报错关键词筛选。"""
    aid = pan_mgr.resolve_account_id(None)
    where = ["account_id=?"]
    params: list = [aid]
    if batch_id.strip():
        where.append("batch_id=?")
        params.append(batch_id.strip())
    if status in ("deleted", "failed"):
        where.append("status=?")
        params.append(status)
    if search.strip():
        kw = f"%{_like_escape(search.strip()[:100])}%"
        where.append("(file_name LIKE ? ESCAPE '\\' OR file_path LIKE ? ESCAPE '\\' OR note LIKE ? ESCAPE '\\')")
        params.extend([kw, kw, kw])
    w = " AND ".join(where)
    total = db.query(f"SELECT count(*) c FROM dedupe_records WHERE {w}", tuple(params), one=True)["c"]
    ps = max(10, min(100, int(page_size or 30)))
    pg = max(1, int(page or 1))
    items = [
        dict(r) for r in db.query(
            f"SELECT * FROM dedupe_records WHERE {w} ORDER BY id DESC LIMIT ? OFFSET ?",
            (*params, ps, (pg - 1) * ps),
        )
    ]
    batches = [
        dict(r) for r in db.query(
            "SELECT batch_id, COUNT(*) AS count, "
            "SUM(CASE WHEN status='deleted' THEN 1 ELSE 0 END) AS deleted, "
            "SUM(CASE WHEN status='failed' THEN 1 ELSE 0 END) AS failed, "
            "SUM(CASE WHEN status='deleted' THEN size ELSE 0 END) AS bytes, "
            "MAX(created_at) AS created_at "
            "FROM dedupe_records WHERE account_id=? AND COALESCE(batch_id,'') != '' "
            "GROUP BY batch_id ORDER BY MAX(id) DESC LIMIT 50",
            (aid,),
        )
    ]
    return {"total": total, "items": items, "batches": batches}
