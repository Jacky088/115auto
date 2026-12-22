"""操作账本查询、撤销与本地元数据/海报查看路由。"""
from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Response

from ... import config, database as db
from ...worker import media_worker
from .models import UndoIn, _require_poster_or_user

router = APIRouter()
poster_router = APIRouter(prefix="/api/media")


@router.get("/records")
def list_records(batch_id: str = "", undone: str = "all", limit: int = 120):
    # 整理刮削账本只展示本模块的记录：定时文件整理（auto_move）的移动账本
    # 在「分流记录 → 整理记录」页展示，两套账本互不混排
    from ...pan115 import manager as _pan_mgr
    aid = _pan_mgr.resolve_account_id(None)
    where = ["account_id=?", "(action IS NULL OR action != 'auto_move')"]
    params: list = [aid]
    if batch_id:
        where.append("batch_id=?")
        params.append(batch_id)
    if undone in ("0", "1"):
        where.append("undone=?")
        params.append(int(undone))
    lim = max(1, min(500, int(limit or 120)))
    params.append(lim)
    return [dict(r) for r in db.query(f"SELECT * FROM organized_records WHERE {' AND '.join(where)} ORDER BY id DESC LIMIT ?", tuple(params))]


@router.post("/records/undo")
async def undo_records(body: UndoIn):
    res = await media_worker.undo_organized(batch_id=body.batch_id, record_id=body.record_id)
    if not res["ok"]:
        msg = str(res.get("msg") or "")
        code = 409 if any(k in msg for k in ("互斥", "执行中", "冷却", "忙碌")) else 400
        raise HTTPException(code, msg)
    return res


def _resolve_task_meta_dir(task_id: int, account_id: int | None = None) -> Path:
    from ...pan115 import manager as _pan_mgr
    row = db.query("SELECT local_meta_dir, account_id FROM media_tasks WHERE id=?", (int(task_id),), one=True)
    if not row or not row["local_meta_dir"]:
        raise HTTPException(404, "该任务尚无本地生成的元数据目录")
    task_aid = int(row["account_id"] or 1)
    cur_aid = _pan_mgr.resolve_account_id(account_id)
    # 归属校验：只能查看/读取本工作区任务的本地元数据，跨账号一律按「不存在」处理
    if task_aid != cur_aid:
        raise HTTPException(404, "该任务尚无本地生成的元数据目录")
    custom_root = str(db.get_account_setting(task_aid, "media_local_meta_dir", "") or "").strip()
    if custom_root:
        base = Path(custom_root).expanduser().resolve()
    else:
        base = config.MEDIA_META_DIR.resolve()
    target = Path(row["local_meta_dir"]).resolve()
    if target == base or not target.is_relative_to(base):
        raise HTTPException(403, "元数据路径超出允许根目录")
    if not target.exists():
        raise HTTPException(404, "本地元数据目录不存在")
    return target


@router.get("/meta/inspect")
def inspect_local_meta(task_id: int):
    import itertools

    target = _resolve_task_meta_dir(task_id)
    nfos = []
    for p in itertools.islice(sorted(target.rglob("*.nfo")), 200):
        if len(nfos) >= 30:
            break
        try:
            p_res = p.resolve()
            if not p_res.is_relative_to(target) or not p_res.is_file():
                continue
            rel = str(p.relative_to(target)).replace("\\", "/")
            nfos.append({"path": rel, "content": p_res.read_text(encoding="utf-8", errors="ignore")[:24000]})
        except Exception:
            pass
    poster_file = (target / "poster.jpg").resolve()
    fanart_file = (target / "fanart.jpg").resolve()
    has_poster = poster_file.is_relative_to(target) and poster_file.is_file()
    has_fanart = fanart_file.is_relative_to(target) and fanart_file.is_file()
    poster_ver = 0
    if has_poster:
        poster_ver = max(poster_ver, int(poster_file.stat().st_mtime))
    if has_fanart:
        poster_ver = max(poster_ver, int(fanart_file.stat().st_mtime))
    strms = []
    for p in itertools.islice(sorted(target.rglob("*.strm")), 200):
        if len(strms) >= 50:
            break
        try:
            p_res = p.resolve()
            if not p_res.is_relative_to(target) or not p_res.is_file():
                continue
            rel = str(p.relative_to(target)).replace("\\", "/")
            strms.append({"path": rel, "url": p_res.read_text(encoding="utf-8", errors="ignore").strip()})
        except Exception:
            pass
    return {
        "meta_dir": str(target),
        "has_poster": has_poster,
        "has_fanart": has_fanart,
        "poster_ver": poster_ver,
        "nfos": nfos,
        "strms": strms,
    }


@poster_router.get("/poster/local")
def get_local_poster(
    task_id: int,
    file: str = "poster.jpg",
    _=Depends(_require_poster_or_user),
):
    if file not in ("poster.jpg", "fanart.jpg"):
        raise HTTPException(400, "非法图片文件名")
    meta_dir = _resolve_task_meta_dir(task_id)
    target = (meta_dir / file).resolve()
    if not target.is_relative_to(meta_dir) or not target.is_file():
        raise HTTPException(404, "本地图片不存在")
    return Response(
        content=target.read_bytes(),
        media_type="image/jpeg",
        headers={"Cache-Control": "private, max-age=3600"},
    )
