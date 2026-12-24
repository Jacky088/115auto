"""测试本地 .strm 生成、OpenList 302 自检、设置校验与元数据 GC 联动。"""

import os
import sys
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from backend import config, database as db  # noqa: E402
from backend.main import app  # noqa: E402
from backend.worker.media_worker import meta_gc, strm  # noqa: E402


@pytest.fixture()
def isolated_env(tmp_path, monkeypatch):
    data_dir = tmp_path / "data"
    meta_dir = data_dir / "media_meta"
    meta_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(config, "DATA_DIR", data_dir)
    monkeypatch.setattr(config, "DB_PATH", data_dir / "app.db")
    monkeypatch.setattr(config, "MEDIA_META_DIR", meta_dir)
    db.init()
    db.set_setting("media_local_meta_dir", "")
    db.set_setting("media_strm_enabled", False)
    db.set_setting("media_emby_auto_refresh", False)
    db.set_setting("media_emby_url", "")
    db.set_setting("media_emby_api_key", "")
    db.execute("DELETE FROM media_tasks")
    db.execute("DELETE FROM transfers")
    db.execute("DELETE FROM organized_records")
    db.execute("DELETE FROM media_strm_logs")
    db.execute("DELETE FROM account_settings")
    yield data_dir
    db.set_setting("media_strm_enabled", False)
    db.set_setting("media_strm_openlist_url", "")
    db.set_setting("media_strm_openlist_mount", "")
    db.set_setting("media_strm_pan_root", "")
    db.set_setting("media_emby_auto_refresh", False)
    db.set_setting("media_emby_url", "")
    db.set_setting("media_emby_api_key", "")
    db.execute("DELETE FROM media_tasks")
    db.execute("DELETE FROM organized_records")
    db.execute("DELETE FROM media_strm_logs")
    db.execute("DELETE FROM account_settings")


def test_build_strm_url_and_write_files(isolated_env):
    settings = {
        "media_strm_enabled": True,
        "media_strm_openlist_url": "https://ol.example.com/",
        "media_strm_openlist_mount": "/d/115媒体库/",
        "media_strm_pan_root": "/影视库/",
    }
    url = strm.build_strm_url("/影视库/剧集/狂飙 (2023) [4K]/Season 01/狂飙 #1 - S01E01.mkv", settings)
    assert url.startswith("https://ol.example.com/d/115%E5%AA%92%E4%BD%93%E5%BA%93/")
    assert "%E7%8B%82%E9%A3%99%20%282023%29%20%5B4K%5D" in url
    assert "%231" in url
    assert "/影视库" not in url

    meta_dir = isolated_env / "media_meta" / "狂飙 (2023)"
    written = strm.write_strm_files(
        meta_dir,
        "tv",
        [{
            "dest_path": "/影视库/剧集/狂飙 (2023)/Season 01",
            "dest_name": "狂飙 - S01E01.mkv",
            "season": 1,
            "ep_stem": "狂飙 - S01E01",
        }],
        settings,
    )
    assert len(written) == 1
    strm_file = meta_dir / "Season 01" / "狂飙 - S01E01.strm"
    assert strm_file.is_file()
    assert strm_file.read_text(encoding="utf-8").strip().startswith("https://ol.example.com/d/")


def test_meta_gc_removes_old_strm(isolated_env):
    meta_dir = isolated_env / "media_meta" / "ShowA"
    season_dir = meta_dir / "Season 01"
    season_dir.mkdir(parents=True, exist_ok=True)
    old_nfo = season_dir / "ShowA - S01E01.720p.nfo"
    old_strm = season_dir / "ShowA - S01E01.720p.strm"
    new_nfo = season_dir / "ShowA - S01E01.2160p.nfo"
    old_nfo.write_text("<episodedetails/>", encoding="utf-8")
    old_strm.write_text("https://ol.example.com/d/a.mkv\n", encoding="utf-8")
    new_nfo.write_text("<episodedetails/>", encoding="utf-8")

    task_row = {
        "id": 1,
        "media_type": "tv",
        "target_name": "ShowA - S01E01.720p.mkv",
        "local_meta_dir": str(meta_dir),
    }
    nfo_rm, dirs_rm = meta_gc._remove_task_meta_files(
        task_row,
        new_meta_dir=str(meta_dir),
        new_ep_stems={"ShowA - S01E01.2160p"},
    )
    assert nfo_rm == 1
    assert dirs_rm == 0
    assert not old_nfo.exists()
    assert not old_strm.exists()
    assert new_nfo.exists()

    # 电影同目录洗版替换也应清理旧 .strm
    mv_dir = isolated_env / "media_meta" / "MovieWash (2024)"
    mv_dir.mkdir(parents=True, exist_ok=True)
    old_mv_strm = mv_dir / "MovieWash (2024) [720p].strm"
    old_mv_strm.write_text("https://ol.example.com/d/old.mkv\n", encoding="utf-8")
    meta_gc._remove_task_meta_files(
        {"id": 2, "media_type": "movie", "target_name": "MovieWash (2024) [720p].mkv", "local_meta_dir": str(mv_dir)},
        new_meta_dir=str(mv_dir),
        new_ep_stems={"MovieWash (2024) [2160p]"},
    )
    assert not old_mv_strm.exists()


def test_media_settings_strm_validation_and_rebuild(isolated_env, monkeypatch):
    from backend.api import deps
    from backend.core import transfer_gate, url_safety
    # 离线 CI 环境无外网 DNS，确定性返回公网 IP，避免域名解析失败掩盖业务校验
    monkeypatch.setattr(
        url_safety.socket,
        "getaddrinfo",
        lambda host, port=None, *a, **kw: [(2, 1, 6, "", ("93.184.216.34", 0))],
    )
    app.dependency_overrides[deps.require_user] = lambda: "admin"
    try:
        client = TestClient(app)
        # 1. 禁止 loopback 地址
        r = client.put("/api/media/settings", json={
            "media_strm_enabled": True,
            "media_strm_openlist_url": "http://127.0.0.1:5244",
            "media_strm_openlist_mount": "/d/115",
        })
        assert r.status_code == 400
        assert "127.0.0.1" in r.json()["detail"]

        # 2. 禁止缺失挂载路径
        r = client.put("/api/media/settings", json={
            "media_strm_enabled": True,
            "media_strm_openlist_url": "https://ol.example.com",
            "media_strm_openlist_mount": "",
        })
        assert r.status_code == 400

        # 3. 禁止开启自动刷新 Emby 却漏填地址/Key；填写 Emby 地址未保存 Key 也应拦截
        r = client.put("/api/media/settings", json={
            "media_emby_auto_refresh": True,
            "media_emby_url": "",
            "media_emby_api_key": "",
        })
        assert r.status_code == 400
        r_no_key = client.put("/api/media/settings", json={
            "media_emby_url": "https://emby.example.com",
            "media_emby_api_key": "",
        })
        assert r_no_key.status_code == 400

        # 3.5 单独保存 Emby API Key 后：GET /settings 隐藏明文仅返回 configured=True，且 PUT 空串不覆盖
        ek = client.post("/api/media/emby/key", json={
            "media_emby_url": "https://emby.example.com/",
            "media_emby_api_key": "secret-emby-key",
        })
        assert ek.status_code == 200
        assert ek.json()["media_emby_api_key_configured"] is True
        gs = client.get("/api/media/settings").json()
        assert gs["media_emby_api_key_configured"] is True
        assert "media_emby_api_key" not in gs
        r_keep = client.put("/api/media/settings", json={
            "media_emby_auto_refresh": True,
            "media_emby_url": "https://emby.example.com",
            "media_emby_api_key": "",
        })
        assert r_keep.status_code == 200
        assert db.get_setting("media_emby_api_key") == "secret-emby-key"

        # 4. 正常保存 + 重建 STRM + inspect 返回 strms
        r = client.put("/api/media/settings", json={
            "media_strm_enabled": True,
            "media_strm_openlist_url": "https://ol.example.com/",
            "media_strm_openlist_mount": "d/115媒体库",
            "media_strm_pan_root": "/影视库",
        })
        assert r.status_code == 200

        meta_dir = isolated_env / "media_meta" / "MovieA (2024)"
        meta_dir.mkdir(parents=True, exist_ok=True)
        db.execute(
            "INSERT INTO media_tasks (rule_id, file_id, orig_path, orig_name, status, media_type, target_path, target_name, local_meta_dir, created_at, updated_at) "
            "VALUES (1, 'f1', '/src/a.mkv', 'a.mkv', 'done', 'movie', '/影视库/电影/MovieA (2024)', 'MovieA (2024).mkv', ?, 1.0, 1.0)",
            (str(meta_dir),),
        )
        tid = db.query("SELECT id FROM media_tasks WHERE file_id='f1'", one=True)["id"]
        db.set_setting("running", True)
        rb = client.post("/api/media/strm/rebuild")
        assert rb.status_code == 200
        assert rb.json()["ok"] is True

        # 直接在测试事件循环中执行后台队列，验证进度推进与 .strm 落盘（不拉起完整 lifespan）
        import asyncio
        from backend.worker import media_worker
        transfer_gate.reset_for_tests()
        media_worker._ACTIVE_TASK_REF["strm"] = None
        res = asyncio.run(media_worker.execute_strm_rebuild_queue(trigger="manual"))
        assert res["ok"] is True
        assert res["tasks"] == 1
        assert res["files"] == 1

        insp = client.get("/api/media/meta/inspect", params={"task_id": tid})
        assert insp.status_code == 200
        strms = insp.json()["strms"]
        assert len(strms) == 1
        assert strms[0]["path"] == "MovieA (2024).strm"
        assert strms[0]["url"].startswith("https://ol.example.com/d/115")
    finally:
        app.dependency_overrides.clear()
        transfer_gate.reset_for_tests()
        transfer_gate.clear_cancel()
        db.set_setting("running", False)


def test_check_strm_pipeline_statuses(isolated_env):
    meta_dir = isolated_env / "media_meta" / "MovieB (2024)"
    meta_dir.mkdir(parents=True, exist_ok=True)
    (meta_dir / "MovieB (2024).strm").write_text("https://ol.example.com/d/115/MovieB.mkv\n", encoding="utf-8")

    class FakeClient:
        def __init__(self, *args, **kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def head(self, url, **kwargs):
            if "/emby/Videos/" in url:
                return SimpleNamespace(status_code=302, headers={"location": "https://ol.example.com/d/115/MovieB.mkv"})
            return SimpleNamespace(status_code=302, headers={"location": "https://cdn.115.com/file.mkv"})

        def get(self, url, **kwargs):
            if url.endswith("/emby/Plugins"):
                return SimpleNamespace(status_code=200, json=lambda: [{"Name": "Strm Assistant"}])
            return SimpleNamespace(status_code=200, json=lambda: {"Items": [{"Id": "101", "Path": "/media/MovieB (2024)/MovieB (2024).strm"}]})

    with patch("backend.worker.media_worker.strm.httpx.Client", FakeClient):
        res = strm.check_strm_pipeline({
            "media_strm_openlist_url": "https://ol.example.com",
            "media_strm_openlist_mount": "/d/115",
            "media_emby_url": "https://emby.example.com",
            "media_emby_api_key": "abc123",
        })
    assert res["ok"] is True
    assert all(s["ok"] for s in res["steps"])


def test_redact_url_host_masks_ip_and_keeps_domain():
    assert strm.redact_url_host("http://203.0.113.9:5244/d/115/%E7%94%B5%E5%BD%B1.mkv") == (
        "http://***:5244/d/115/%E7%94%B5%E5%BD%B1.mkv"
    )
    assert strm.redact_url_host("https://ol.example.com/d/115/MovieA.mkv") == (
        "https://ol.example.com/d/115/MovieA.mkv"
    )
    assert strm.redact_url_host("") == ""


def test_check_strm_pipeline_masks_ip_host_in_report(isolated_env):
    meta_dir = isolated_env / "media_meta" / "MovieIP (2024)"
    meta_dir.mkdir(parents=True, exist_ok=True)
    (meta_dir / "MovieIP (2024).strm").write_text(
        "http://203.0.113.9:5244/d/115/MovieIP.mkv\n", encoding="utf-8"
    )

    class FakeClient:
        def __init__(self, *args, **kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def head(self, url, **kwargs):
            return SimpleNamespace(status_code=302, headers={"location": "https://cdn.115.com/file.mkv"})

    with patch("backend.worker.media_worker.strm.httpx.Client", FakeClient):
        res = strm.check_strm_pipeline({
            "media_strm_openlist_url": "http://203.0.113.9:5244",
            "media_strm_openlist_mount": "/d/115",
        })
    local = next(s for s in res["steps"] if s["key"] == "local_strm")
    assert "203.0.113.9" not in local["detail"]
    assert "http://***:5244/d/115/MovieIP.mkv" in local["detail"]
    # 整个自检响应里都不应回显 IP 主机
    assert "203.0.113.9" not in str(res)


def test_notify_new_media_debounce_and_rule_matching(isolated_env):
    from backend.worker.media_worker import scheduler
    db.execute("DELETE FROM media_rules")
    db.execute(
        "INSERT INTO media_rules (name, source_dir, target_dir, organize_enabled, scrape_enabled, enabled, created_at) "
        "VALUES ('电影库', '/电影', '/电影', 0, 1, 1, 1.0)"
    )
    rid1 = db.query("SELECT id FROM media_rules WHERE name='电影库'", one=True)["id"]
    db.execute(
        "INSERT INTO media_rules (name, source_dir, target_dir, organize_enabled, scrape_enabled, enabled, created_at) "
        "VALUES ('剧集库', '/临时剧集', '/影视库/剧集', 0, 1, 1, 1.0)"
    )
    rid2 = db.query("SELECT id FROM media_rules WHERE name='剧集库'", one=True)["id"]

    scheduler._auto_scrape_first_at = 0.0
    scheduler._auto_scrape_deadline = 0.0
    scheduler._auto_scrape_paths_by_account.clear()

    # 开关关闭时不触发
    db.set_setting("media_scrape_auto_on_new", False)
    scheduler.notify_new_media_for_scrape("/电影/新片")
    assert scheduler._auto_scrape_deadline == 0.0

    # 开启后记录防抖窗口并精准匹配命中规则（含 source_dir != target_dir 的情况）
    db.set_setting("media_scrape_auto_on_new", True)
    scheduler.notify_new_media_for_scrape("/电影/新片")
    assert scheduler._auto_scrape_deadline > 0
    assert scheduler._match_scrape_rule_ids(scheduler._auto_scrape_paths_by_account.get(1, set())) == [rid1]
    assert scheduler._match_scrape_rule_ids({"/临时剧集/某剧"}) == [rid2]

    scheduler._auto_scrape_first_at = 0.0
    scheduler._auto_scrape_deadline = 0.0
    scheduler._auto_scrape_paths_by_account.clear()
    db.set_setting("media_scrape_auto_on_new", False)


def test_rebind_done_task_endpoint(isolated_env):
    from backend.api import deps
    from backend.worker import media_worker
    from backend.core import transfer_gate

    transfer_gate.reset_for_tests()
    db.set_setting("running", True)
    db.set_setting("media_scrape_enabled", True)
    db.set_setting("tmdb_api_key", "fake-key")
    old_meta = isolated_env / "media_meta" / "错片 (2020)"
    old_meta.mkdir(parents=True, exist_ok=True)
    (old_meta / "movie.nfo").write_text("<movie/>", encoding="utf-8")
    (old_meta / "错片 (2020).strm").write_text("https://ol.example.com/d/old.mkv\n", encoding="utf-8")

    db.execute(
        "INSERT INTO media_tasks (task_kind, rule_id, file_id, orig_path, orig_name, status, media_type, "
        "target_path, target_name, selected_tmdb_id, selected_kind, selected_title, selected_year, local_meta_dir, created_at, updated_at) "
        "VALUES ('scrape', 1, 'f_rebind', '/电影/错片.mkv', '错片.mkv', 'done', 'movie', "
        "'/电影/错片 (2020)', '错片 (2020).mkv', 111, 'movie', '错片', '2020', ?, 1.0, 1.0)",
        (str(old_meta),),
    )
    tid = db.query("SELECT id FROM media_tasks WHERE file_id='f_rebind'", one=True)["id"]

    fake_detail = {"id": 222, "title": "正片", "release_date": "2024-05-01", "overview": "new", "poster_path": "", "backdrop_path": ""}

    async def fake_run_pan(fn, *args, **kwargs):
        if fn.__name__ == "_locate_live_files_sync":
            return {"f_rebind": ("cid_old", "错片 (2020).mkv", "/电影/错片 (2020)/错片 (2020).mkv")}
        return {"status": "done", "action": "move", "dest_path": "/电影/正片 (2024) [tmdbid=222]", "dest_name": "正片 (2024).mkv"}

    app.dependency_overrides[deps.require_user] = lambda: "admin"
    try:
        client = TestClient(app)
        with patch("backend.worker.media_worker.rebind.get_tmdb_detail", return_value=fake_detail), \
             patch.object(media_worker.client, "run_pan_thread", side_effect=fake_run_pan):
            res = client.post(f"/api/media/tasks/{tid}/rebind", json={"tmdb_id": 222, "kind": "movie"})
        assert res.status_code == 200, res.text
        assert res.json()["ok"] is True
        row = dict(db.query("SELECT * FROM media_tasks WHERE id=?", (tid,), one=True))
        assert row["selected_tmdb_id"] == 222
        assert row["selected_title"] == "正片"
        assert not old_meta.exists()
    finally:
        app.dependency_overrides.clear()
        db.set_setting("running", False)
        db.set_setting("tmdb_api_key", "")


def test_reconcile_1to1_episode_level_and_scoped_incremental(isolated_env):
    import json
    db.execute("DELETE FROM media_rules")
    db.execute(
        "INSERT INTO media_rules (name, source_dir, target_dir, organize_enabled, scrape_enabled, enabled, created_at) "
        "VALUES ('剧集', '/影视库/剧集', '/影视库/剧集', 0, 1, 1, 1.0)"
    )
    rid = db.query("SELECT id FROM media_rules WHERE name='剧集'", one=True)["id"]

    # 剧集 A：2 集（仅扫描新剧 B 时绝不误删剧集 A；全量/同目录对账删掉 E02 时只删 E02 的 NFO/STRM）
    show_a = isolated_env / "media_meta" / "剧集A (2024)"
    s1 = show_a / "Season 01"
    s1.mkdir(parents=True, exist_ok=True)
    (show_a / "tvshow.nfo").write_text("<tvshow/>", encoding="utf-8")
    (s1 / "剧集A - S01E01.nfo").write_text("<ep1/>", encoding="utf-8")
    (s1 / "剧集A - S01E01.strm").write_text("https://ol.example.com/d/1.mkv\n", encoding="utf-8")
    (s1 / "剧集A - S01E02.nfo").write_text("<ep2/>", encoding="utf-8")
    (s1 / "剧集A - S01E02.strm").write_text("https://ol.example.com/d/2.mkv\n", encoding="utf-8")

    pj_a = json.dumps({
        "_grouped_items": [
            {"file_id": "fa1", "orig_name": "剧集A - S01E01.mkv"},
            {"file_id": "fa2", "orig_name": "剧集A - S01E02.mkv"},
        ],
    }, ensure_ascii=False)
    db.execute(
        "INSERT INTO media_tasks (task_kind, rule_id, file_id, orig_path, orig_name, status, media_type, "
        "target_path, target_name, parsed_json, local_meta_dir, created_at, updated_at) "
        "VALUES ('scrape', ?, 'fa1', '/影视库/剧集/剧集A (2024)/Season 01/剧集A - S01E01.mkv', '剧集A - S01E01.mkv', "
        "'done', 'tv', '/影视库/剧集/剧集A (2024)/Season 01', '剧集A - S01E01.mkv 等2集', ?, ?, 1.0, 1.0)",
        (rid, pj_a, str(show_a)),
    )

    # 1. 增量局部对账：scope_paths 仅包含 剧集B，绝不误删 剧集A
    res_scoped = meta_gc.gc_reconcile_live_files({"fb1"}, {rid}, scope_paths={"/影视库/剧集/剧集B (2024)"})
    assert res_scoped["nfo_removed"] == 0
    assert (s1 / "剧集A - S01E01.strm").exists()
    assert (s1 / "剧集A - S01E02.strm").exists()

    # 2. 全量对账（E02 已被洗版/手动删除，仅 E01 存活）：精确删除 E02 的 .nfo 与 .strm，保留 E01 与 tvshow.nfo
    res_ep = meta_gc.gc_reconcile_live_files({"fa1"}, {rid}, scope_paths=None)
    assert res_ep["nfo_removed"] == 1
    assert (show_a / "tvshow.nfo").exists()
    assert (s1 / "剧集A - S01E01.nfo").exists()
    assert (s1 / "剧集A - S01E01.strm").exists()
    assert not (s1 / "剧集A - S01E02.nfo").exists()
    assert not (s1 / "剧集A - S01E02.strm").exists()

    # 3. 全部删空后整剧目录清理
    res_all = meta_gc.gc_reconcile_live_files(set(), {rid}, scope_paths=None)
    assert res_all["tasks_marked"] == 1
    assert res_all["dirs_removed"] == 1
    assert not show_a.exists()


def test_records_queries_rebuild_mutex_and_watchdog(isolated_env):
    from backend.api import deps
    from backend.core import transfer_gate

    transfer_gate.reset_for_tests()
    transfer_gate.clear_cancel()
    db.execute("DELETE FROM organized_records")
    db.execute("DELETE FROM media_strm_logs")
    db.execute(
        "INSERT INTO organized_records (task_id, file_id, orig_path, orig_name, dest_path, dest_name, action, undone, created_at) "
        "VALUES (0, 'f_org', '/未整理/a.mkv', 'a.mkv', '/电影库/A', 'A.mkv', 'move', 0, 1.0)"
    )
    db.execute(
        "INSERT INTO organized_records (task_id, file_id, orig_path, orig_name, dest_path, dest_name, action, undone, created_at) "
        "VALUES (0, 'f_am', '/收件箱/b.mkv', 'b.mkv', '/归档/B', 'B.mkv', 'auto_move', 0, 1.0)"
    )
    db.execute(
        "INSERT INTO media_tasks (task_kind, rule_id, file_id, orig_path, orig_name, status, selected_title, selected_tmdb_id, created_at, updated_at) "
        "VALUES ('scrape', 1, 'f_scr', '/电影/c.mkv', 'c.mkv', 'done', '测试电影', 999, 1.0, 1.0)"
    )
    strm.record_strm_log("generate", "测试电影 (2024)", "/data/media_meta/测试电影/测试电影.strm", "https://ol.example.com/d/c.mkv")

    app.dependency_overrides[deps.require_user] = lambda: "admin"
    try:
        client = TestClient(app)
        org = client.get("/api/media/records/paged").json()
        assert org["total"] == 1
        assert org["items"][0]["file_id"] == "f_org"

        scr = client.get("/api/media/scrape/records").json()
        assert scr["total"] == 1
        assert scr["items"][0]["selected_title"] == "测试电影"

        sl = client.get("/api/media/strm/logs").json()
        assert sl["total"] == 1
        assert sl["items"][0]["action"] == "generate"
        assert client.delete("/api/media/strm/logs").status_code == 200
        assert client.get("/api/media/strm/logs").json()["total"] == 0

        # STRM 总开关关闭时 /strm/rebuild 返回 400；开启且独占忙时返回 409 拒绝并发
        db.set_setting("running", True)
        db.set_setting("media_strm_enabled", False)
        assert client.post("/api/media/strm/rebuild").status_code == 400
        db.set_setting("media_strm_enabled", True)
        db.set_setting("media_strm_openlist_url", "https://ol.example.com")
        db.set_setting("media_strm_openlist_mount", "/d/115")
        ok, _ = transfer_gate.try_begin_exclusive("scrape")
        assert ok is True
        rb = client.post("/api/media/strm/rebuild")
        assert rb.status_code == 409

        # 看门狗超时自动复位门闸
        transfer_gate._media_progress["updated_at"] = 1.0
        assert transfer_gate.check_exclusive_watchdog(max_idle_seconds=60.0) is True
        assert transfer_gate.is_exclusive_busy() is False
    finally:
        app.dependency_overrides.clear()
        transfer_gate.reset_for_tests()
        transfer_gate.clear_cancel()
        db.set_setting("running", False)


def test_notify_reports_and_large_batch_clamping():
    from backend.worker.media_worker import (
        _build_dedupe_tg_report,
        _build_strm_tg_report,
        _format_media_detail_lines,
        clamp_notify_text,
    )

    # 1. STRM 常规与超大批量纯战报
    s_small = _build_strm_tg_report(outcome="done", elapsed_sec=4, tasks_ok=3, files_written=12, emby_notified=True)
    assert "STRM 生成完成" in s_small and "Emby 联动" in s_small
    s_large = _build_strm_tg_report(outcome="done", elapsed_sec=40, tasks_ok=55, files_written=420)
    assert "本次批量较大" in s_large

    # 2. 重复清理按释放空间倒序 Top 5 & 超大批量纯战报
    items = [{"file_name": f"f_{i}.mkv", "size": (i + 1) * 1024 ** 3} for i in range(8)]
    d_small = _build_dedupe_tg_report(
        outcome="done", batch_id="ded_1", elapsed_sec=5,
        deleted_cnt=8, failed_cnt=0, freed_bytes=36 * 1024 ** 3, deleted_items=items,
    )
    assert "1. f_7.mkv" in d_small and "其余 3 个文件" in d_small
    d_large = _build_dedupe_tg_report(
        outcome="done", batch_id="ded_2", elapsed_sec=12,
        deleted_cnt=35, failed_cnt=0, freed_bytes=50 * 1024 ** 3,
        deleted_items=[{"file_name": f"x_{i}.mkv", "size": 100} for i in range(35)],
    )
    assert "共清理 35 个" in d_large

    # 3. 媒体明细 > 30 部自动切换纯战报 + clamp_notify_text 长度兜底
    many_media = [{"media_type": "movie", "title": f"Movie_{i}", "year": "2024", "dest_path": "/m"} for i in range(32)]
    lines = _format_media_detail_lines(many_media)
    assert len(lines) == 1 and "仅展示汇总统计" in lines[0]
    clamped = clamp_notify_text("A" * 5000, max_len=3200)
    assert len(clamped) <= 3200 and "已截断" in clamped


def test_organize_latest_report_api(isolated_env):
    from backend.api import deps
    db.execute("DELETE FROM organized_records")
    db.set_setting("media_organize_last_report", None)
    app.dependency_overrides[deps.require_user] = lambda: "admin"
    try:
        client = TestClient(app)
        assert client.get("/api/media/organize/latest-report").json()["empty"] is True
        db.set_setting("media_organize_last_report", {
            "batch_id": "org_latest1",
            "trigger": "schedule",
            "outcome": "done",
            "finished_at": 12345.0,
            "elapsed_sec": 3,
            "done": 5,
            "unorganized": 2,
            "skipped": 2,
            "failed": 0,
            "removed_dirs": 1,
            "total_groups": 1,
            "groups": [{"media_type": "movie", "title": "MovieA", "year": "2024", "count": 5, "sub_count": 0, "is_bdmv": False, "target_disp": "/m"}],
        })
        db.execute(
            "INSERT INTO organized_records (task_id, file_id, orig_path, orig_name, dest_path, dest_name, action, batch_id, undone, created_at) "
            "VALUES (0, 'f1', '/a/1.mkv', '1.mkv', '/m', '1.mkv', 'move', 'org_latest1', 0, 1.0)"
        )
        rep = client.get("/api/media/organize/latest-report").json()
        assert rep["empty"] is False
        assert rep["batch_id"] == "org_latest1"
        assert rep["trigger"] == "schedule"
        assert rep["done"] == 5 and rep["unorganized"] == 2
        assert rep["active_count"] == 1 and rep["undone_count"] == 0

        # 验证 skipped / failed 状态入库与筛选
        db.execute(
            "INSERT INTO organized_records (task_id, file_id, orig_path, orig_name, dest_path, dest_name, action, status, note, batch_id, undone, created_at) "
            "VALUES (0, 'f2', '/a/2.mkv', '2.mkv', '/m', '2.mkv', 'skip', 'skipped', '目标已存在同名文件', 'org_latest1', 0, 2.0)"
        )
        db.execute(
            "INSERT INTO organized_records (task_id, file_id, orig_path, orig_name, dest_path, dest_name, action, status, note, batch_id, undone, created_at) "
            "VALUES (0, 'f3', '/a/3.mkv', '3.mkv', '/m', '3.mkv', 'fail', 'failed', '115 接口超时', 'org_latest1', 0, 3.0)"
        )
        assert client.get("/api/media/records/paged", params={"status": "skipped"}).json()["total"] == 1
        assert client.get("/api/media/records/paged", params={"status": "failed"}).json()["total"] == 1
        assert client.get("/api/media/records/paged", params={"status": "done"}).json()["total"] == 1
        assert client.get("/api/media/organize/latest-report").json()["active_count"] == 1
    finally:
        app.dependency_overrides.clear()


def test_strm_prerequisites_require_openlist_config():
    """STRM 生成前置条件：默认校验内置 302 网关地址，兼容模式校验 OpenList 地址与挂载前缀。"""
    assert "网关外部访问地址" in strm.check_strm_prerequisites({})
    assert strm.check_strm_prerequisites({"media_strm_gateway_url": "https://gw.example.com"}) == ""
    assert "OpenList 访问地址" in strm.check_strm_prerequisites({"media_strm_mode": "openlist"})
    assert "挂载前缀" in strm.check_strm_prerequisites({
        "media_strm_mode": "openlist",
        "media_strm_openlist_url": "https://ol.example.com",
    })
    assert strm.check_strm_prerequisites({
        "media_strm_openlist_url": "https://ol.example.com",
        "media_strm_openlist_mount": "/d/115-acc1",
    }) == ""


def test_strm_mapping_warning_is_soft():
    """服务启用但账户未映射时仅给出提示，不阻止 STRM 生成。"""
    settings = {
        "media_strm_openlist_url": "https://ol.example.com",
        "media_strm_openlist_mount": "/d/115-acc1",
    }
    assert strm.strm_mapping_warning(settings, service_enabled=False) == ""
    assert "尚未完成 OpenList 挂载映射" in strm.strm_mapping_warning(settings, service_enabled=True)
    mapped = {**settings, "media_openlist_storage_id": "st-1"}
    assert strm.strm_mapping_warning(mapped, service_enabled=True) == ""
