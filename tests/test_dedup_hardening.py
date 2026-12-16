import sys
import os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pytest
import os
import tempfile
os.environ.setdefault("DATA_DIR", tempfile.mkdtemp(prefix="autosave_test_"))
from backend.worker import queue_worker
from backend.pan115 import client as pan
from backend import database as db


@pytest.fixture(autouse=True)
def init_test_db():
    db.init()
    yield


def test_dedup_by_name_deep_files(monkeypatch):
    db.set_setting("dedup_by_name", True)
    # 模拟目标目录只有 1.mp4
    monkeypatch.setattr(queue_worker, "_get_dir_names_cached", lambda cid: {"1.mp4", "剧集文件夹"})

    # 1. 标题完全不同，但分享内包含 1.mp4 -> 必须被拦截为同名去重！
    snap_single = {
        "title": "全新的完全不同的标题 (2026)",
        "files": [{"fn": "1.mp4", "fid": "101"}],
        "top_names": []
    }
    reason = queue_worker._dedup_by_name(12345, "全新的完全不同的标题 (2026)", snap_single)
    assert "同名去重" in reason
    assert "1.mp4" in reason

    # 2. 分享包含顶层文件夹「剧集文件夹」 -> 必须被拦截为同名去重！
    snap_folder = {
        "title": "消息标题",
        "files": [{"fn": "E01.mp4", "fid": "102"}],
        "top_names": ["剧集文件夹"]
    }
    reason_folder = queue_worker._dedup_by_name(12345, "消息标题", snap_folder)
    assert "同名去重" in reason_folder
    assert "剧集文件夹" in reason_folder

    # 3. 分享内容是全新的文件 2.mp4 -> 放行
    snap_new = {
        "title": "新资源",
        "files": [{"fn": "2.mp4", "fid": "103"}],
        "top_names": []
    }
    reason_new = queue_worker._dedup_by_name(12345, "新资源", snap_new)
    assert reason_new == ""


def test_retry_preflight_network_error(monkeypatch):
    db.set_setting("dedup_by_name", True)

    def _raise_net_err(cid):
        raise ConnectionResetError("Connection reset by peer")

    monkeypatch.setattr(pan, "list_file_names", _raise_net_err)

    # 构造重试任务 (attempts=1)
    job = {
        "id": 99999,
        "share_code": "retryerr001",
        "receive_code": "ab12",
        "share_url": "https://115.com/s/retryerr001?password=ab12",
        "title": "测试网络抖动重试",
        "target_dir": "/测试目录",
        "channel": "test_ch",
        "message_id": 123,
        "attempts": 1,
        "bypass_filters": 1,
        "kind": "share"
    }

    monkeypatch.setattr(pan, "mkdirs", lambda p: 12345)
    monkeypatch.setattr(pan, "share_snap_all", lambda c, r: {
        "title": "测试", "files": [{"fn": "1.mp4", "fid": "1"}], "total_size": 1 << 30, "top_names": []
    })

    # 当重试预检遇到网络异常时，必须抛出 RuntimeError 触发稍后安全重试，绝不能盲目调用 receive
    recv_called = []
    monkeypatch.setattr(pan, "receive", lambda *args, **kwargs: recv_called.append(True))

    with pytest.raises(RuntimeError) as exc_info:
        queue_worker._process_one(job)

    assert "重试预检目标目录网络异常" in str(exc_info.value)
    assert len(recv_called) == 0, "网络异常时不应盲目调用 receive 接口！"


def test_late_dedup_and_blocked_updates_guarded_by_running(monkeypatch):
    """看门狗已重排/人工终止的任务，旧线程迟到不得把 queued 状态覆盖成 duplicate/blocked。"""
    import time

    db.set_setting("dedup_by_name", True)
    db.set_setting("running", False)
    db.execute("DELETE FROM transfers")
    now = time.time()
    for tid, code in ((91001, "late_dedup_1"), (91002, "late_block_1")):
        db.execute(
            "INSERT INTO transfers(id, account_id, share_code, receive_code, title, target_dir, "
            "channel, message_id, status, kind, file_count, size, created_at) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (tid, 1, code, "ab12", "迟到任务测试", "/测试目录", "test_ch", 1, "queued", "share", 0, 0, now),
        )

    monkeypatch.setattr(queue_worker, "validate_link", lambda *a: "")
    monkeypatch.setattr(queue_worker, "_space_preflight", lambda *a, **k: True)
    monkeypatch.setattr(pan, "mkdirs", lambda *_: 12345)
    monkeypatch.setattr(pan, "share_snap_all", lambda *a: {
        "title": "迟到任务测试",
        "files": [{"fn": "a.mp4", "fid": "1"}],
        "total_size": 1 << 20,
        "top_names": [],
    })

    base_job = {
        "id": 91001,
        "account_id": 1,
        "share_code": "late_dedup_1",
        "receive_code": "ab12",
        "share_url": "https://115.com/s/late_dedup_1?password=ab12",
        "title": "迟到任务测试",
        "target_dir": "/测试目录",
        "channel": "test_ch",
        "message_id": 1,
        "attempts": 0,
        "bypass_filters": 0,
        "kind": "share",
    }

    # 同名去重：任务已不在 running，不得回写 duplicate
    # 直接调用 _process_one_inner，绕过测试脚本可能对 _process_one 的领取前包装
    monkeypatch.setattr(queue_worker, "_dedup_by_name", lambda *a: "同名去重：a.mp4")
    queue_worker._process_one_inner(dict(base_job), 1)
    row = db.query("SELECT status, error FROM transfers WHERE id=91001", one=True)
    assert row["status"] == "queued"
    assert (row["error"] or "") == ""

    # 黑名单拦截：任务已不在 running，不得回写 blocked 也不得记录命中
    hits = []
    monkeypatch.setattr(queue_worker, "_dedup_by_name", lambda *a: "")
    monkeypatch.setattr(queue_worker.filters, "check_files", lambda *a, **k: (True, "keyword", "ad"))
    monkeypatch.setattr(queue_worker.filters, "record_hit", lambda *a, **k: hits.append(a))
    queue_worker._process_one_inner({**base_job, "id": 91002, "share_code": "late_block_1"}, 1)
    row2 = db.query("SELECT status, error FROM transfers WHERE id=91002", one=True)
    assert row2["status"] == "queued"
    assert (row2["error"] or "") == ""
    assert hits == []
    db.execute("DELETE FROM transfers WHERE id IN (91001, 91002)")


def test_dedup_ledger_queried_once_for_many_files(monkeypatch):
    """同名去重遍历多个文件时，整理账本只预查一次（避免循环 N+1）。"""
    from backend.pan115 import manager as pan_mgr

    db.set_setting("dedup_by_name", True)
    monkeypatch.setattr(queue_worker, "_get_dir_names_cached", lambda cid: set())
    monkeypatch.setattr(pan_mgr, "resolve_account_id", lambda aid: 1)
    real_query = db.query
    ledger_calls = []

    def fake_query(sql, params=(), **kwargs):
        if "organized_records" in sql:
            ledger_calls.append(sql)
            return [
                {"orig_name": "MovieB.2024.1080p.mkv", "dest_name": "MovieB (2024)"},
            ]
        return real_query(sql, params, **kwargs)

    monkeypatch.setattr(db, "query", fake_query)
    snap = {
        "title": "合集",
        "files": [
            {"fn": "MovieA.2024.1080p.mkv", "fid": "1"},
            {"fn": "MovieB.2024.1080p.mkv", "fid": "2"},
            {"fn": "MovieC.2024.1080p.mkv", "fid": "3"},
        ],
        "top_names": [],
    }
    reason = queue_worker._dedup_by_name(12345, "合集", snap)
    assert "账本去重" in reason and "MovieB (2024)" in reason
    assert len(ledger_calls) == 1


def test_verify_receive_delays_configurable_and_clamped(monkeypatch):
    """转存反查轮询间隔可配置，非法配置回退默认阶梯。"""
    from backend.worker import queue_guard

    saved = db.get_setting("verify_receive_delays", None)
    sleeps = []
    try:
        monkeypatch.setattr(queue_guard.time, "sleep", lambda s: sleeps.append(s))
        calls = []

        def fake_names(cid):
            calls.append(cid)
            return {"Some.Movie.mkv"} if len(calls) >= 2 else set()

        monkeypatch.setattr(pan, "list_file_names", fake_names)
        db.set_setting("verify_receive_delays", [0.1, 0.2])
        snap = {"files": [{"fn": "Some.Movie.mkv"}], "top_names": []}
        assert queue_guard._verify_receive(12345, snap) is True
        assert sleeps == [0.1, 0.2]

        db.set_setting("verify_receive_delays", "bad")
        assert queue_guard._verify_receive_delays() == (2.0, 5.0, 8.0)
        db.set_setting("verify_receive_delays", [999, True, "x"])
        assert queue_guard._verify_receive_delays() == (2.0, 5.0, 8.0)
    finally:
        if saved is None:
            db.execute("DELETE FROM settings WHERE key='verify_receive_delays'")
        else:
            db.set_setting("verify_receive_delays", saved)
