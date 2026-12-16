"""运行指标接口：未登录拒绝、队列聚合、门闸状态与账户风控字段。"""
import os
import sys
import time

import pytest
from fastapi.testclient import TestClient

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from backend import config, database as db  # noqa: E402
from backend.api import deps  # noqa: E402
from backend.main import app  # noqa: E402


@pytest.fixture()
def isolated_env(tmp_path, monkeypatch):
    data_dir = tmp_path / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    original_db_path = config.DB_PATH
    monkeypatch.setattr(config, "DATA_DIR", data_dir)
    monkeypatch.setattr(config, "DB_PATH", data_dir / "app.db")
    db.init()
    db.execute("DELETE FROM transfers")
    db.execute("DELETE FROM media_tasks")
    db.set_setting("running", False)
    db.set_setting("paused", False)
    app.dependency_overrides[deps.require_user] = lambda: "admin"
    yield data_dir
    app.dependency_overrides.clear()
    db.execute("DELETE FROM transfers")
    db.execute("DELETE FROM media_tasks")
    db.set_setting("running", False)
    db.set_setting("paused", False)
    # 还原真实库连接，避免后续用例指着临时目录里已删除的数据库
    monkeypatch.setattr(config, "DB_PATH", original_db_path)
    db.init()


def test_metrics_requires_auth():
    resp = TestClient(app).get("/api/metrics")
    assert resp.status_code == 401


def test_metrics_snapshot(isolated_env):
    aid = int(db.list_accounts()[0]["id"])
    now = time.time()
    db.execute(
        "INSERT INTO transfers (account_id, share_code, status, created_at)"
        " VALUES (?,?,?,?)", (aid, "queued-one", "queued", now - 120),
    )
    db.execute(
        "INSERT INTO transfers (account_id, share_code, status, created_at, running_at)"
        " VALUES (?,?,?,?,?)", (aid, "running-one", "running", now - 60, now - 30),
    )
    db.execute(
        "INSERT INTO transfers (account_id, share_code, status, created_at, finished_at)"
        " VALUES (?,?,?,?,?)", (aid, "failed-one", "failed", now - 300, now - 240),
    )
    db.execute(
        "INSERT INTO media_tasks (account_id, task_kind, status, created_at, updated_at)"
        " VALUES (?,?,?,?,?)", (aid, "scrape", "queued", now - 10, now - 10),
    )

    resp = TestClient(app).get("/api/metrics")
    assert resp.status_code == 200, resp.text
    data = resp.json()

    assert data["version"] == config.APP_VERSION
    assert data["uptime_sec"] >= 0
    worker = data["worker"]
    assert worker["running"] is False
    assert worker["paused"] is False
    assert isinstance(worker["stalled"], bool)
    assert data["database"]["size_bytes"] > 0
    assert data["database"]["wal_size_bytes"] >= 0

    counts = data["transfers"]["counts"]
    assert counts["queued"] == 1
    assert counts["running"] == 1
    assert counts["failed"] == 1
    assert counts["success"] == 0
    assert data["transfers"]["oldest_queued_at"] == pytest.approx(now - 120, abs=5)
    assert data["transfers"]["oldest_queued_wait_sec"] >= 115

    gate = data["transfer_gate"]
    assert set(gate) == {
        "state", "active_mode", "active_mode_label",
        "exclusive_busy", "draining", "transfer_active",
    }
    assert isinstance(gate["exclusive_busy"], bool)
    assert isinstance(gate["transfer_active"], bool)

    assert data["media_tasks"].get("queued") == 1

    accounts = data["accounts"]
    assert accounts
    mine = next(a for a in accounts if a["id"] == aid)
    assert mine["queued"] == 1
    assert mine["running"] == 1
    assert {"account_id", "level", "max_level", "pace_factor", "cooling"} <= set(mine["risk"])
    assert mine["risk"]["account_id"] == aid
