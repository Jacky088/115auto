"""内置 302 播放网关、海外隔离硬熔断、UA ACL、LRU 单飞缓存、字幕同步与老账户迁移测试。"""
from __future__ import annotations

import json
import sqlite3
import tempfile
import threading
import time
from pathlib import Path
from unittest.mock import MagicMock, patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

from backend import config, database as db
from backend.api import media_strm, strm_gateway
from backend.db.migrate import _migrate
from backend.pan115 import direct_link, manager as pan_mgr
from backend.worker.media_worker import strm, strm_index, strm_sync


def _setup_isolated_env(tmp: Path):
    orig_data = config.DATA_DIR
    orig_db = config.DB_PATH
    orig_secret = config.STRM_PLAY_SECRET_FILE
    orig_sdir = config.STRM_SECRETS_DIR
    orig_meta = config.MEDIA_META_DIR

    config.DATA_DIR = tmp
    config.DB_PATH = tmp / "test.db"
    config.STRM_PLAY_SECRET_FILE = tmp / "strm_play_secret.key"
    config.STRM_SECRETS_DIR = tmp / "strm_secrets"
    config.MEDIA_META_DIR = tmp / "media_meta"
    config.MEDIA_META_DIR.mkdir(parents=True, exist_ok=True)
    db._init_db()
    direct_link.reset_gateway_state()

    def _cleanup():
        direct_link.reset_gateway_state()
        config.DATA_DIR = orig_data
        config.DB_PATH = orig_db
        config.STRM_PLAY_SECRET_FILE = orig_secret
        config.STRM_SECRETS_DIR = orig_sdir
        config.MEDIA_META_DIR = orig_meta
        db._init_db()

    return _cleanup


def test_hmac_sig_filename_independent_and_redact_and_rotate():
    with tempfile.TemporaryDirectory() as td:
        cleanup = _setup_isolated_env(Path(td))
        try:
            sig = strm_index.sign_strm_play(1, "abc123def456")
            assert strm_index.verify_strm_play_sig(1, "abc123def456", sig)
            assert not strm_index.verify_strm_play_sig(2, "abc123def456", sig)
            assert not strm_index.verify_strm_play_sig(1, "abc123def456", "0" * 32)
            assert not strm_index.verify_strm_play_sig(1, "../bad", sig)

            u1 = strm.build_gateway_strm_url(1, "abc123def456", "狂飙 S01E01.mkv", {"media_strm_gateway_url": "https://gw.example.com"})
            u2 = strm.build_gateway_strm_url(1, "abc123def456", "狂飙 (re-encoded).mkv", {"media_strm_gateway_url": "https://gw.example.com"})
            assert f"sig={sig}" in u1 and f"sig={sig}" in u2

            redacted = strm_index.redact_strm_url_sig(u1)
            assert "sig=***" in redacted and sig not in redacted

            strm.record_strm_log("generate", "狂飙", "/tmp/a.strm", u1, account_id=1)
            row = db.query("SELECT strm_url FROM media_strm_logs ORDER BY id DESC LIMIT 1", one=True)
            assert "sig=***" in row["strm_url"] and sig not in row["strm_url"]

            strm_index.rotate_play_secret(1)
            assert not strm_index.verify_strm_play_sig(1, "abc123def456", sig)
        finally:
            cleanup()


def test_acl_blacklist_whitelist_empty_ua_and_observed_cap():
    cfg_black = {
        "media_strm_acl_mode": "blacklist",
        "media_strm_acl_block_empty_ua": True,
        "media_strm_acl_preset_downloaders": True,
        "media_strm_acl_preset_browsers": True,
        "media_strm_acl_preset_probes": True,
        "media_strm_acl_rules": [{"pattern": "BadPlayer*", "note": "test", "enabled": True}],
    }
    assert not direct_link.evaluate_client_acl("", cfg_black)[0]
    assert not direct_link.evaluate_client_acl("aria2/1.37.0", cfg_black)[0]
    assert not direct_link.evaluate_client_acl("Mozilla/5.0 Chrome/126.0", cfg_black)[0]
    assert not direct_link.evaluate_client_acl("Lavf/60.3.100", cfg_black)[0]
    assert not direct_link.evaluate_client_acl("BadPlayer/2.0", cfg_black)[0]
    assert direct_link.evaluate_client_acl("Infuse/7.7.0", cfg_black)[0]

    cfg_white = {
        "media_strm_acl_mode": "whitelist",
        "media_strm_acl_block_empty_ua": True,
        "media_strm_acl_rules": [{"pattern": "Infuse*", "enabled": True}],
    }
    assert direct_link.evaluate_client_acl("Infuse/8.0", cfg_white)[0]
    assert not direct_link.evaluate_client_acl("VLC/3.0.20", cfg_white)[0]

    with tempfile.TemporaryDirectory() as td:
        cleanup = _setup_isolated_env(Path(td))
        try:
            for i in range(130):
                direct_link.record_observed_client(1, f"Player/{i}\r\n" + "x" * 300, f"10.0.0.{i % 250}", "放行 302")
            obs = direct_link.list_observed_clients(1)
            assert len(obs) == 100
            assert all("\n" not in x["ua"] and len(x["ua"]) <= 256 for x in obs)
        finally:
            cleanup()


def test_overseas_hard_lock_no_cookie_fallback_and_raw_url_safety():
    with tempfile.TemporaryDirectory() as td:
        cleanup = _setup_isolated_env(Path(td))
        try:
            db.set_setting("media_strm_deploy_region", "overseas")
            db.set_account_setting(1, "media_strm_mode", "gateway")
            db.set_account_setting(1, "media_strm_enabled", True)
            db.set_account_setting(1, "media_strm_gateway_url", "https://gw.example.com")
            db.set_account_setting(1, "media_strm_link_channel", "p115_cookie")

            # 保存校验必须 400 拦截 overseas + p115_cookie
            try:
                media_strm.validate_and_normalize_strm_settings({
                    "media_strm_deploy_region": "overseas",
                    "media_strm_mode": "gateway",
                    "media_strm_link_channel": "p115_cookie",
                }, account_id=1)
                raise AssertionError("应拦截 overseas + p115_cookie")
            except Exception as exc:
                assert getattr(exc, "status_code", 0) == 400

            # 直链引擎在 overseas 下严禁调 Cookie 客户端
            mock_get_client = MagicMock()
            with patch("backend.pan115.client._get_client", mock_get_client):
                try:
                    direct_link.resolve_play_url(
                        account_id=1,
                        pick_code="abcdef123456",
                        raw_ua="Infuse/8.0",
                        settings={"media_strm_link_channel": "p115_cookie"},
                    )
                    raise AssertionError("应返回 503 阻断 Cookie")
                except direct_link.DirectLinkError as de:
                    assert de.status_code == 503
                mock_get_client.assert_not_called()

            # 缺失索引时 OpenList 模式同样 503 且不走 Cookie 兜底
            with patch("backend.pan115.client._get_client", mock_get_client):
                try:
                    direct_link.resolve_play_url(
                        account_id=1,
                        pick_code="abcdef123456",
                        raw_ua="Infuse/8.0",
                        settings={"media_strm_link_channel": "openlist", "media_openlist_fs_mount": "/115"},
                    )
                    raise AssertionError("应因缺少 pan_path 返回 503")
                except direct_link.DirectLinkError as de:
                    assert de.status_code == 503
                mock_get_client.assert_not_called()

            # raw_url 指向内网 / OpenList 自身内部地址必须被拦
            for bad_url in ("http://127.0.0.1:5244/p/a.mkv", "http://192.168.1.5:5244/p/a.mkv", "http://openlist:5244/d/a.mkv", "/relative/a.mkv"):
                try:
                    direct_link.validate_redirect_target_url(bad_url, internal_ol_url="http://openlist:5244")
                    raise AssertionError(f"应拦截非法 raw_url: {bad_url}")
                except direct_link.DirectLinkError as de:
                    assert de.status_code == 503
            assert direct_link.validate_redirect_target_url("https://cdnfhnfile.115.com/x.mkv?f=1", internal_ol_url="http://openlist:5244").startswith("https://")
        finally:
            cleanup()


def test_singleflight_and_gateway_account_scope_isolation():
    with tempfile.TemporaryDirectory() as td:
        cleanup = _setup_isolated_env(Path(td))
        try:
            acc2 = db.create_account("工作区2", enabled=True)
            aid2 = int(acc2["id"])
            db.set_setting("media_strm_deploy_region", "domestic")
            db.set_account_setting(aid2, "media_strm_link_channel", "p115_cookie")
            db.set_account_setting(aid2, "media_strm_acl_mode", "blacklist")
            db.set_account_setting(aid2, "media_strm_acl_block_empty_ua", True)

            call_count = {"n": 0}

            def _fake_download_url(pc, strict=True, user_agent=None, app="os_windows"):
                call_count["n"] += 1
                time.sleep(0.1)
                return f"https://cdnfhnfile.115.com/{pc}.mkv?f=1"

            fake_cli = MagicMock()
            fake_cli.download_url.side_effect = _fake_download_url

            with patch("backend.pan115.client._get_client", return_value=fake_cli), patch("backend.pan115.client.risk_cooldown_remaining", return_value=0):
                results = []
                def _worker():
                    results.append(direct_link.resolve_play_url(
                        account_id=aid2,
                        pick_code="pc0000111222",
                        raw_ua="Infuse/8.0",
                        settings={"media_strm_link_channel": "p115_cookie", "media_strm_cache_ttl_min": 30},
                    ))
                threads = [threading.Thread(target=_worker) for _ in range(5)]
                for t in threads:
                    t.start()
                for t in threads:
                    t.join()
                assert len(results) == 5
                assert call_count["n"] == 1
                assert any(r.cached for r in results)

                # 测试 FastAPI 公开路由绑定路径 account_id=aid2（无 X-Account-Id 头）
                app = FastAPI()
                app.include_router(strm_gateway.play_router)
                client = TestClient(app)
                sig2 = strm_index.sign_strm_play(aid2, "pc0000111222")
                r_bad = client.get("/api/strm/play/1/pc0000111222/a.mkv", params={"sig": sig2}, headers={"User-Agent": "Infuse/8.0"}, follow_redirects=False)
                assert r_bad.status_code == 403
                r_ok = client.get(f"/api/strm/play/{aid2}/pc0000111222/a.mkv", params={"sig": sig2}, headers={"User-Agent": "Infuse/8.0"}, follow_redirects=False)
                assert r_ok.status_code == 302
                assert r_ok.headers.get("cache-control") == "private, no-store"
                assert "cdnfhnfile.115.com" in r_ok.headers.get("location", "")
                r_ua_blk = client.get(f"/api/strm/play/{aid2}/pc0000111222/a.mkv", params={"sig": sig2}, headers={"User-Agent": "aria2/1.36"}, follow_redirects=False)
                assert r_ua_blk.status_code == 403
                assert pan_mgr.current_account_id.get() is None
        finally:
            cleanup()


def test_legacy_account_migration_preserves_openlist_mode():
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        cleanup = _setup_isolated_env(tmp)
        try:
            conn = sqlite3.connect(config.DB_PATH)
            conn.row_factory = sqlite3.Row
            # 清空 account_settings 模拟老库升级前状态
            conn.execute("DELETE FROM account_settings WHERE key IN ('media_strm_mode','media_strm_link_channel')")
            conn.execute("INSERT OR REPLACE INTO account_settings(account_id,key,value) VALUES(1,'media_strm_enabled','true')")
            conn.execute("INSERT OR REPLACE INTO account_settings(account_id,key,value) VALUES(1,'media_strm_openlist_url',?)", (json.dumps("https://ol.example.com"),))
            conn.execute("INSERT OR REPLACE INTO account_settings(account_id,key,value) VALUES(1,'media_strm_openlist_mount',?)", (json.dumps("/d/115"),))
            conn.commit()
            _migrate(conn)
            conn.commit()
            row = conn.execute("SELECT value FROM account_settings WHERE account_id=1 AND key='media_strm_mode'").fetchone()
            assert row is not None and json.loads(row[0]) == "openlist"
            conn.close()
        finally:
            cleanup()


def test_subtitle_sync_uses_resolved_ua_and_gc_cleans_companion():
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        meta_dir = tmp / "Movie (2024)"
        meta_dir.mkdir(parents=True)
        strm_file = meta_dir / "Movie (2024).strm"
        strm_file.write_text("https://gw.example.com/api/strm/play/1/pc123456/Movie.mkv?sig=abc\n", encoding="utf-8")
        sub_file = meta_dir / "Movie (2024).zh.ass"

        captured_ua = {}

        class _FakeResp:
            status_code = 200
            headers = {"content-length": "12"}
            def __enter__(self): return self
            def __exit__(self, *a): pass
            def iter_bytes(self, n): yield b"subtitlebody"

        class _FakeClient:
            def __init__(self, **kw): pass
            def __enter__(self): return self
            def __exit__(self, *a): pass
            def stream(self, method, url, headers=None):
                captured_ua["ua"] = (headers or {}).get("User-Agent")
                return _FakeResp()

        fake_resolved = direct_link.ResolvedLink(
            url="https://cdnfhnfile.115.com/sub.ass?f=1",
            channel="p115_cookie",
            ua="CustomSyncUA/1.2",
        )
        with patch("backend.worker.media_worker.strm_sync.direct_link.resolve_play_url", return_value=fake_resolved), \
                patch("backend.worker.media_worker.strm_sync.httpx.Client", _FakeClient):
            synced = strm_sync.sync_subtitles_for_item(
                account_id=1,
                target_dir=meta_dir,
                video_stem="Movie (2024)",
                subtitles=[{"name": "Movie.zh.ass", "ext": ".ass", "lang_tag": ".zh", "size": 12, "pick_code": "subpc1234"}],
                settings={"media_strm_sync_subtitles": True},
            )
            assert len(synced) == 1
            assert sub_file.is_file()
            assert captured_ua["ua"] == "CustomSyncUA/1.2"

        strm_sync.cleanup_strm_and_companions(strm_file, account_id=1)
        assert not strm_file.exists()
        assert not sub_file.exists()


def test_emby_partial_refresh_and_fallback():
    posted = []

    class _Resp:
        status_code = 204

    def _fake_post(url, **kw):
        posted.append((url, kw))
        return _Resp()

    with patch("backend.worker.media_worker.strm.httpx.post", side_effect=_fake_post):
        res = strm.notify_emby_refresh(
            {
                "media_emby_url": "http://emby:8096",
                "media_emby_api_key": "k1",
                "media_strm_emby_local_prefix": "/data/media_meta",
                "media_strm_emby_container_prefix": "/strm",
            },
            changed_dirs=["/data/media_meta/Movie (2024)"],
        )
        assert res["ok"] and res.get("partial")
        assert posted[0][0].endswith("/emby/Library/Media/Updated")
        assert posted[0][1]["json"]["Updates"][0]["Path"] == "/strm/Movie (2024)"

        posted.clear()
        many = [f"/data/media_meta/M{i}" for i in range(25)]
        res2 = strm.notify_emby_refresh(
            {
                "media_emby_url": "http://emby:8096",
                "media_emby_api_key": "k1",
                "media_strm_emby_local_prefix": "/data/media_meta",
                "media_strm_emby_container_prefix": "/strm",
            },
            changed_dirs=many,
        )
        assert res2["ok"] and not res2.get("partial")
        assert posted[0][0].endswith("/emby/Library/Refresh")


def test_acl_selected_presets_players_and_downloaders():
    from backend.pan115 import direct_link_presets

    presets_resp = direct_link_presets.list_client_presets()
    group_keys = [g["key"] for g in presets_resp["groups"]]
    assert "players" in group_keys and "downloaders" in group_keys and "system" in group_keys

    # 白名单模式：仅勾选 Infuse 和 VidHub 播放器，无需手写 UA 即可放行；其他播放器 403
    cfg_white = {
        "media_strm_acl_mode": "whitelist",
        "media_strm_acl_block_empty_ua": True,
        "media_strm_acl_selected_presets": ["player_infuse", "player_vidhub"],
        "media_strm_acl_rules": [],
    }
    assert direct_link.evaluate_client_acl("Infuse/7.7.5 (iOS)", cfg_white)[0]
    assert direct_link.evaluate_client_acl("VidHub/1.6.0", cfg_white)[0]
    assert not direct_link.evaluate_client_acl("VLC/3.0.20", cfg_white)[0]
    assert not direct_link.evaluate_client_acl("aria2/1.37.0", cfg_white)[0]

    # 黑名单模式：细粒度关闭旧总开关后，仅拦截勾选的下载器与播放器，未勾选的 aria2 可放行
    cfg_black = {
        "media_strm_acl_mode": "blacklist",
        "media_strm_acl_block_empty_ua": True,
        "media_strm_acl_preset_downloaders": False,
        "media_strm_acl_preset_browsers": False,
        "media_strm_acl_preset_probes": False,
        "media_strm_acl_selected_presets": ["dl_curl", "player_vlc", "sys_browsers"],
        "media_strm_acl_rules": [],
    }
    assert not direct_link.evaluate_client_acl("curl/8.4.0", cfg_black)[0]
    assert not direct_link.evaluate_client_acl("VLC/3.0.20 LibVLC/3.0.20", cfg_black)[0]
    assert not direct_link.evaluate_client_acl("Mozilla/5.0 Chrome/126.0", cfg_black)[0]
    # 浏览器特征 + 已知播放器标识（如内嵌 WebView）不被浏览器预设误伤
    assert direct_link.evaluate_client_acl("Mozilla/5.0 Infuse/7.7.0", cfg_black)[0]
    assert direct_link.evaluate_client_acl("aria2/1.37.0", cfg_black)[0]


def test_subtitle_cache_key_isolated_by_pan_path_hint():
    """无 pick_code 时不同 pan_path_hint 的字幕绝不能串缓存。"""
    with tempfile.TemporaryDirectory() as td:
        cleanup = _setup_isolated_env(Path(td))
        try:
            db.set_setting("media_strm_deploy_region", "overseas")
            seen_paths = []

            class _FakeOl:
                def fs_get(self, vpath):
                    seen_paths.append(vpath)
                    return {"is_dir": False, "raw_url": f"https://cdnfhnfile.115.com{vpath}?f=1"}

            with patch("backend.pan115.direct_link._get_gateway_openlist_client", return_value=_FakeOl()), \
                    patch("backend.openlist.get_openlist_settings", return_value={"internal_url": "http://openlist:5244"}):
                s = {"media_strm_link_channel": "openlist", "media_openlist_fs_mount": "/115"}
                r1 = direct_link.resolve_play_url(
                    account_id=1, pick_code="", raw_ua="UA", settings=s, pan_path_hint="/MovieA/a.zh.ass",
                )
                r2 = direct_link.resolve_play_url(
                    account_id=1, pick_code="", raw_ua="UA", settings=s, pan_path_hint="/MovieB/b.zh.ass",
                )
                assert r1.url != r2.url
                assert "/MovieA/a.zh.ass" in r1.url
                assert "/MovieB/b.zh.ass" in r2.url
                assert len(seen_paths) == 2
        finally:
            cleanup()


def test_rotate_secret_resets_only_target_account_and_status_overseas_check():
    """轮换单个工作区密钥不清空其他工作区缓存；overseas 下 media_status 准确校验 OpenList 就绪态。"""
    with tempfile.TemporaryDirectory() as td:
        cleanup = _setup_isolated_env(Path(td))
        try:
            acc2 = db.create_account("二号工作区", enabled=True)
            aid2 = int(acc2["id"])
            direct_link.record_observed_client(1, "Infuse/1", "1.1.1.1", "放行 302")
            direct_link.record_observed_client(aid2, "Infuse/2", "2.2.2.2", "放行 302")
            direct_link.reset_account_state(1)
            assert direct_link.list_observed_clients(1) == []
            assert len(direct_link.list_observed_clients(aid2)) == 1

            # 海外模式下未配 OpenList 与挂载映射时，media_status().strm_configured 必须为 False
            from backend.api.media import rules_settings
            db.set_setting("media_strm_deploy_region", "overseas")
            db.set_account_setting(1, "media_strm_mode", "gateway")
            db.set_account_setting(1, "media_strm_gateway_url", "https://gw.example.com")
            db.set_account_setting(1, "media_strm_link_channel", "openlist")
            with pan_mgr.account_scope(1):
                st = rules_settings.media_status()
            assert st["strm_configured"] is False
        finally:
            cleanup()


def test_scrape_finalize_checks_strm_prerequisites_and_skips_when_invalid():
    """刮削联动写入 .strm 前必须走 check_strm_prerequisites，前置不满足时跳过并记录告警。"""
    import asyncio
    from backend.worker.media_worker import scrape_finalize

    with tempfile.TemporaryDirectory() as td:
        cleanup = _setup_isolated_env(Path(td))
        try:
            meta_dir = Path(td) / "meta" / "Demo (2024)"
            db.execute(
                "INSERT INTO media_tasks (account_id, task_kind, rule_id, file_id, source_cid, source_dir, orig_name, orig_path, parsed_json, status, created_at, updated_at) "
                "VALUES (1, 'scrape', 0, 'f1', '10', '/movies', 'Demo.2024.mkv', '/movies/Demo.2024.mkv', '{}', 'queued', 0, 0)"
            )
            task_row = db.query("SELECT * FROM media_tasks WHERE file_id='f1'", one=True)

            settings = {
                "media_strm_enabled": True,
                "media_strm_auto_on_scrape": True,
                "media_strm_mode": "gateway",
                "media_strm_gateway_url": "https://gw.example.com",
                "media_strm_deploy_region": "overseas",
                "media_strm_link_channel": "p115_cookie",
                "media_scrape_write_local_nfo": True,
                "media_scrape_download_poster": False,
                "media_local_meta_dir": str(Path(td) / "meta"),
            }
            with (
                patch("backend.worker.media_worker.scrape_finalize._check_not_cancelled"),
                patch("backend.worker.media_worker.scrape_finalize._mw") as mock_mw,
                patch("backend.worker.media_worker.scrape_finalize.save_local_metadata", return_value={"meta_dir": str(meta_dir), "files": [str(meta_dir / "movie.nfo")]}),
                patch("backend.worker.media_worker.strm.write_strm_files") as mock_write,
                patch("backend.worker.media_worker.scrape_finalize.logstream.warn") as mock_warn,
            ):
                async def _fake_run_pan(_fn, *_a, **_kw):
                    return {"status": "done", "dest_path": "/movies/Demo (2024)", "dest_name": "Demo (2024).mkv", "reason": "", "in_place": True}

                mock_mw.return_value.client.run_pan_thread = _fake_run_pan
                with patch("backend.worker.media_worker.scrape_finalize.compute_local_meta_dir", return_value=meta_dir):
                    res = asyncio.run(
                        scrape_finalize._finalize_scraped_task(
                            dict(task_row),
                            {"id": 123, "name": "Demo", "release_date": "2024-01-01"},
                            "movie",
                            settings,
                            "scr_test",
                            "fake_key",
                            ({}, {}, {}, []),
                        )
                    )
                assert res["status"] == "done"
                assert res["has_strm"] is False
                mock_write.assert_not_called()
                assert any("前置条件未满足" in str(c.args[1]) for c in mock_warn.call_args_list)
        finally:
            cleanup()


def test_scrape_and_rebind_pass_changed_dirs_to_emby_refresh():
    """确认 scrape.py 与 rebind.py 均向 notify_emby_refresh 传递 changed_dirs（支持局部刷新）。"""
    import ast
    from pathlib import Path as _P

    for rel in (
        "backend/worker/media_worker/scrape.py",
        "backend/worker/media_worker/rebind.py",
    ):
        tree = ast.parse(_P(rel).read_text(encoding="utf-8"))
        calls = [
            n for n in ast.walk(tree)
            if isinstance(n, ast.Call)
            and any(
                isinstance(a, ast.Attribute) and a.attr == "notify_emby_refresh"
                for a in n.args
            )
        ]
        assert calls, f"{rel} 中未找到 notify_emby_refresh 调用"
        for c in calls:
            # asyncio.to_thread(strm.notify_emby_refresh, settings, changed_dirs) 至少 3 个位置参数
            assert len(c.args) >= 3, f"{rel} 调用 notify_emby_refresh 未传入 changed_dirs 参数"


def test_strm_audit_detects_mixed_modes_bad_sig_and_host_mismatch():
    """纯本地 .strm 抽样检测必须准确识别混存模式、错误域名、失效签名与空文件。"""
    from backend.worker.media_worker import strm_audit

    with tempfile.TemporaryDirectory() as td:
        cleanup = _setup_isolated_env(Path(td))
        try:
            meta_dir = Path(td) / "meta"
            (meta_dir / "A").mkdir(parents=True, exist_ok=True)
            valid_sig = strm_index.sign_strm_play(1, "pick123456")
            # 1. 合法网关链接
            (meta_dir / "A" / "good.strm").write_text(
                f"https://gw.example.com/api/strm/play/1/pick123456/good.mkv?sig={valid_sig}\n",
                encoding="utf-8",
            )
            # 2. 签名失效网关链接
            (meta_dir / "A" / "badsig.strm").write_text(
                "https://gw.example.com/api/strm/play/1/pick654321/bad.mkv?sig=00000000000000000000000000000000\n",
                encoding="utf-8",
            )
            # 3. 错误域名网关链接
            (meta_dir / "A" / "wronghost.strm").write_text(
                f"https://old.example.com/api/strm/play/1/pick123456/old.mkv?sig={valid_sig}\n",
                encoding="utf-8",
            )
            # 4. 残留 OpenList 链接（混存）
            (meta_dir / "A" / "legacy.strm").write_text(
                "https://ol.example.com/d/115/movie.mkv\n",
                encoding="utf-8",
            )
            # 5. 空文件
            (meta_dir / "A" / "empty.strm").write_text("", encoding="utf-8")

            res = strm_audit.audit_local_strm_files({
                "account_id": 1,
                "media_strm_mode": "gateway",
                "media_strm_gateway_url": "https://gw.example.com",
                "media_local_meta_dir": str(meta_dir),
            })
            assert res["ok"] is False
            assert res["scanned"] == 5
            assert res["mixed_modes"] is True
            assert res["gateway_count"] == 3
            assert res["openlist_count"] == 1
            assert res["wrong_mode_count"] == 1
            assert res["wrong_host_count"] == 1
            assert res["bad_sig_count"] == 1
            assert res["invalid_count"] == 1
            assert res["total_issues"] == 4
            assert len(res["samples"]) == 4
        finally:
            cleanup()


def test_strm_rebuild_flag_lifecycle_and_empty_db_no_false_alarm():
    """空库切换模式不误报；有历史后切换模式/改地址/轮换密钥写入标记，全量重建完成后自动清零。"""
    from backend.worker.media_worker import strm_audit

    with tempfile.TemporaryDirectory() as td:
        cleanup = _setup_isolated_env(Path(td))
        try:
            # 空库不误写
            ch = strm_audit.detect_strm_config_change(
                {"media_strm_mode": "gateway", "media_strm_gateway_url": "https://gw.example.com"},
                {"media_strm_mode": "openlist"},
            )
            assert ch and ch[0] == "mode_switch"
            assert strm_audit.mark_strm_rebuild_needed(1, ch[0], ch[1]) is None

            # 写入一条历史索引后，再标记应生效并可读取、清除
            strm_index.upsert_strm_index(
                account_id=1, pick_code="pick123456", local_strm_path="/tmp/a.strm",
            )
            marked = strm_audit.mark_strm_rebuild_needed(1, ch[0], ch[1])
            assert marked and marked["reason"] == "mode_switch"
            assert strm_audit.get_strm_rebuild_needed(1)["reason"] == "mode_switch"
            strm_audit.clear_strm_rebuild_needed(1)
            assert strm_audit.get_strm_rebuild_needed(1) is None

            # 重建完成后自动清除标记 & 准确统计 skipped_no_pick_code
            meta_dir = Path(td) / "meta"
            show_dir = meta_dir / "Demo (2024)"
            show_dir.mkdir(parents=True, exist_ok=True)
            db.execute(
                "INSERT INTO media_tasks (account_id, task_kind, rule_id, file_id, source_cid, source_dir, orig_name, orig_path, target_path, target_name, selected_title, local_meta_dir, parsed_json, status, created_at, updated_at) "
                "VALUES (1, 'scrape', 0, 'fid_missing', '10', '/movies', 'Demo.mkv', '/movies/Demo.mkv', '/movies/Demo (2024)', 'Demo (2024).mkv', 'Demo', ?, '{}', 'done', 0, 0)",
                (str(show_dir),),
            )
            strm_audit.mark_strm_rebuild_needed(1, "secret_rotated", "密钥已轮换", force=True)
            with patch("backend.worker.media_worker.strm_index.backfill_dir_entries_map", return_value={}):
                out = strm.rebuild_all_strm({
                    "account_id": 1,
                    "media_strm_mode": "gateway",
                    "media_strm_gateway_url": "https://gw.example.com",
                    "media_strm_deploy_region": "domestic",
                    "media_strm_link_channel": "p115_cookie",
                    "media_local_meta_dir": str(meta_dir),
                })
            assert out["ok"] is True
            assert out["skipped_no_pick_code"] == 1
            assert strm_audit.get_strm_rebuild_needed(1) is None
        finally:
            cleanup()


def test_enrich_pick_code_falls_back_to_file_id_when_renamed():
    """115 外部改名但 file_id 未变时，按 file_id 兜底命中并回填 pick_code。"""
    with tempfile.TemporaryDirectory() as td:
        cleanup = _setup_isolated_env(Path(td))
        try:
            fake_map = {
                "Demo.Renamed.mkv": {
                    "id": "fid_999",
                    "name": "Demo.Renamed.mkv",
                    "size": 1024,
                    "sha1": "abc",
                    "pick_code": "pkrenamed999",
                    "dir_path": "/movies",
                    "pan_path": "/movies/Demo.Renamed.mkv",
                }
            }
            with patch("backend.worker.media_worker.strm_index.backfill_dir_entries_map", return_value=fake_map):
                out = strm_index.enrich_items_pick_code_and_subs(
                    [{"file_id": "fid_999", "dest_path": "/movies", "dest_name": "Demo.OldName.mkv", "pick_code": ""}],
                    account_id=1,
                    sync_subtitles=False,
                )
            assert len(out) == 1
            assert out[0]["pick_code"] == "pkrenamed999"
            assert out[0]["pan_path"] == "/movies/Demo.Renamed.mkv"
        finally:
            cleanup()




