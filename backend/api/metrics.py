"""轻量运行指标：队列积压、门闸占用、账户风控与数据库体积（需登录后访问）。

面向内网 NAS 值守场景：只读、无副作用，便于接入外部监控探针排查
「队列卡住 / 风控熔断 / 工作器失联 / 数据库膨胀」等问题。
"""
import time
from pathlib import Path

from fastapi import APIRouter, Depends

from .. import config, database as db
from ..pan115 import manager as pan_mgr
from .deps import require_user

router = APIRouter(prefix="/api")

_STARTED_AT = time.time()
_TRANSFER_STATUSES = (
    "queued", "running", "success", "failed", "blocked", "duplicate", "skipped",
)


def _db_sizes() -> dict:
    main_bytes = 0
    wal_bytes = 0
    try:
        main_bytes = Path(config.DB_PATH).stat().st_size
    except OSError:
        pass
    try:
        wal_bytes = Path(str(config.DB_PATH) + "-wal").stat().st_size
    except OSError:
        pass
    return {"size_bytes": main_bytes, "wal_size_bytes": wal_bytes}


def _transfer_counts() -> dict:
    counts = {s: 0 for s in _TRANSFER_STATUSES}
    for row in db.query("SELECT status, count(*) c FROM transfers GROUP BY status"):
        counts[str(row["status"])] = int(row["c"])
    return counts


def _oldest_queued_wait() -> tuple[float | None, int | None]:
    row = db.query(
        "SELECT MIN(created_at) m FROM transfers"
        " WHERE status='queued' AND account_id IN (SELECT id FROM accounts WHERE enabled=1)",
        one=True,
    )
    oldest = row["m"] if row else None
    if oldest is None:
        return None, None
    return float(oldest), max(0, int(time.time() - float(oldest)))


def _account_metrics() -> list[dict]:
    items = []
    for acc in db.list_accounts():
        aid = int(acc["id"])
        per_status = {"queued": 0, "running": 0}
        for row in db.query(
            "SELECT status, count(*) c FROM transfers"
            " WHERE account_id=? AND status IN ('queued','running') GROUP BY status",
            (aid,),
        ):
            per_status[str(row["status"])] = int(row["c"])
        items.append({
            "id": aid,
            "name": str(acc.get("name") or ""),
            "enabled": bool(acc.get("enabled", 1)),
            "is_default": bool(acc.get("is_default", 0)),
            "queued": per_status["queued"],
            "running": per_status["running"],
            "risk": pan_mgr.get_runtime(aid).risk_status(),
        })
    return items


@router.get("/metrics")
def metrics(_=Depends(require_user)):
    from ..core import transfer_gate
    from ..worker import queue_worker

    oldest, wait_sec = _oldest_queued_wait()
    gate = {
        "state": transfer_gate.get_gate_state(),
        "active_mode": transfer_gate.get_active_mode(),
        "active_mode_label": transfer_gate.get_active_mode_label(),
        "exclusive_busy": transfer_gate.is_exclusive_busy(),
        "draining": transfer_gate.is_draining(),
        "transfer_active": transfer_gate.is_transfer_active(),
    }
    media_counts: dict[str, int] = {}
    for row in db.query("SELECT status, count(*) c FROM media_tasks GROUP BY status"):
        media_counts[str(row["status"])] = int(row["c"])
    return {
        "version": config.APP_VERSION,
        "started_at": int(_STARTED_AT),
        "uptime_sec": max(0, int(time.time() - _STARTED_AT)),
        "worker": {
            "running": bool(db.get_setting("running", False)),
            "paused": bool(db.get_setting("paused", False)),
            "stalled": queue_worker.is_worker_stalled(),
        },
        "database": _db_sizes(),
        "transfers": {
            "counts": _transfer_counts(),
            "oldest_queued_at": oldest,
            "oldest_queued_wait_sec": wait_sec,
        },
        "transfer_gate": gate,
        "media_tasks": media_counts,
        "accounts": _account_metrics(),
    }
