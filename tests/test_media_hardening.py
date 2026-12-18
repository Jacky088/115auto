"""媒体中心安全加固回归测试（任务归属隔离、元数据归属、URL fail-closed、Emby Header、搜索节流等）。"""
from __future__ import annotations

import asyncio
import time

import pytest
from fastapi import HTTPException

from backend import config, database as db
from backend.api.media import records_meta, tasks as tasks_api
from backend.core import url_safety
from backend.pan115 import manager as pan_mgr
from backend.worker import dedupe_worker, scan_index
from backend.worker.media_worker import scheduler, strm


@pytest.fixture()
def isolated_env(tmp_path, monkeypatch):
    data_dir = tmp_path / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    meta_dir = data_dir / "media_meta"
    meta_dir.mkdir(parents=True, exist_ok=True)
    cookie = data_dir / "115_cookie.txt"
    cookie.write_text("UID=1;CID=1;SEID=1", encoding="utf-8")
    monkeypatch.setattr(config, "DATA_DIR", data_dir)
    monkeypatch.setattr(config, "DB_PATH", data_dir / "app.db")
    monkeypatch.setattr(config, "COOKIE_FILE", cookie)
    monkeypatch.setattr(config, "MEDIA_META_DIR", meta_dir)
    if getattr(db, "_conn", None) is not None:
        db._conn.close()
        db._conn = None
    db.init()
    yield data_dir


def test_scan_index_job_ownership_isolated(isolated_env):
    res = scan_index.start_job(
        "organize_preview", lambda ctx: {"ok": True, "value": 42}, account_id=1,
    )
    assert res["ok"] is True
    jid = res["job_id"]
    st1 = scan_index.job_status(jid, account_id=1)
    assert st1["ok"] is True and st1["state"] == "done"
    assert st1["result"]["value"] == 42
    # 其他工作区查询/取消一律按「不存在」处理
    assert scan_index.job_status(jid, account_id=2)["ok"] is False
    assert scan_index.cancel_job(jid, account_id=2)["ok"] is False
    # 旧调用方式（未显式传 account_id）默认归属账号 1，保持向后兼容
    assert scan_index.job_status(jid)["ok"] is True


def test_meta_dir_ownership_blocks_cross_account(isolated_env):
    meta_dir = isolated_env / "media_meta" / "Movie"
    meta_dir.mkdir(parents=True, exist_ok=True)
    now = time.time()
    tid = db.insert(
        "INSERT INTO media_tasks(account_id,task_kind,file_id,orig_name,status,local_meta_dir,created_at,updated_at) "
        "VALUES(1,'scrape','f1','m.mkv','done',?,?,?)",
        (str(meta_dir), now, now),
    )
    tok = pan_mgr.current_account_id.set(2)
    try:
        with pytest.raises(HTTPException) as ei:
            records_meta._resolve_task_meta_dir(tid)
        assert ei.value.status_code == 404
    finally:
        pan_mgr.current_account_id.reset(tok)
    tok = pan_mgr.current_account_id.set(1)
    try:
        assert records_meta._resolve_task_meta_dir(tid) == meta_dir.resolve()
    finally:
        pan_mgr.current_account_id.reset(tok)


def test_outbound_url_fail_closed_on_dns_failure(monkeypatch):
    def _boom(host, port):
        raise url_safety.socket.gaierror("dns down")

    monkeypatch.setattr(url_safety.socket, "getaddrinfo", _boom)
    with pytest.raises(ValueError):
        url_safety.validate_outbound_http_url("https://unresolved.example/hook", "webhook_url")
    # OpenList 内部地址等容器服务名场景允许解析失败放行
    assert url_safety.validate_outbound_http_url(
        "http://openlist:5244", "OpenList 内部地址", allow_loopback=True, allow_unresolved=True,
    ) == "http://openlist:5244"


def test_notify_emby_refresh_uses_header_not_query(monkeypatch):
    captured = {}

    class _Resp:
        status_code = 204

    def _fake_post(url, **kwargs):
        captured["url"] = url
        captured.update(kwargs)
        return _Resp()

    monkeypatch.setattr(strm.httpx, "post", _fake_post)
    res = strm.notify_emby_refresh({
        "media_emby_url": "https://emby.example.com/",
        "media_emby_api_key": "secret-key",
    })
    assert res["ok"] is True
    assert captured["headers"]["X-Emby-Token"] == "secret-key"
    assert "api_key" not in (captured.get("params") or {})
    assert "api_key" not in captured["url"]


def test_tmdb_manual_search_throttle_and_query_cap(isolated_env, monkeypatch):
    db.set_setting("tmdb_api_key", "fake-key")
    tasks_api._last_tmdb_search_at = time.monotonic()
    with pytest.raises(HTTPException) as ei:
        asyncio.run(tasks_api.search_tmdb_manual("hello"))
    assert ei.value.status_code == 429

    captured = {}

    class _Resp:
        status_code = 200

        def json(self):
            return {"results": []}

    def _fake_get(path, params):
        captured["path"] = path
        captured["params"] = dict(params)
        return _Resp()

    monkeypatch.setattr(tasks_api.tmdb_scraper, "tmdb_get", _fake_get)
    tasks_api._last_tmdb_search_at = 0.0
    asyncio.run(tasks_api.search_tmdb_manual("x" * 180))
    assert len(captured["params"]["query"]) == 100


def test_notify_new_media_accepts_path_list_and_account(isolated_env):
    db.set_setting("media_scrape_auto_on_new", True)
    scheduler._auto_scrape_first_at = 0.0
    scheduler._auto_scrape_deadline = 0.0
    scheduler._auto_scrape_paths_by_account.clear()
    scheduler._auto_scrape_accounts.clear()
    try:
        scheduler.notify_new_media_for_scrape(["/电影/A/", "/电影/B", ""], account_id=2)
        assert scheduler._auto_scrape_paths_by_account.get(2) == {"/电影/A", "/电影/B"}
        assert 2 in scheduler._auto_scrape_accounts
    finally:
        scheduler._auto_scrape_first_at = 0.0
        scheduler._auto_scrape_deadline = 0.0
        scheduler._auto_scrape_paths_by_account.clear()
        scheduler._auto_scrape_accounts.clear()


def test_dedupe_locks_are_per_account():
    assert dedupe_worker._get_task_lock(1) is dedupe_worker._get_task_lock(1)
    assert dedupe_worker._get_task_lock(1) is not dedupe_worker._get_task_lock(2)
