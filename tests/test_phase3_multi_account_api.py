"""Phase 3 单元测试：/api/accounts CRUD、X-Account-Id 工作区隔离与 WebDAV 全局共用。"""
from __future__ import annotations

import importlib
from pathlib import Path
from unittest.mock import AsyncMock, patch

from fastapi.testclient import TestClient

from backend import auth, config, database as db
from backend.main import app


def _authed_headers(account_id: int | None = None) -> dict[str, str]:
    tok = auth.make_token("admin")
    h = {"Authorization": f"Bearer {tok}"}
    if account_id is not None:
        h["X-Account-Id"] = str(account_id)
    return h


def _setup_tmp_db(tmp_path: Path):
    old_db = tmp_path / "app.db"
    old_cookie = tmp_path / "115_cookie.txt"
    old_cookie.write_text("UID=1;CID=1;SEID=1", encoding="utf-8")
    return patch.object(config, "DATA_DIR", tmp_path), \
        patch.object(config, "DB_PATH", old_db), \
        patch.object(config, "COOKIE_FILE", old_cookie), \
        patch.object(config, "MEDIA_META_DIR", tmp_path / "media_meta")


def test_accounts_crud_and_clone_config(tmp_path: Path):
    p1, p2, p3, p4 = _setup_tmp_db(tmp_path)
    with p1, p2, p3, p4:
        importlib.reload(db)
        db.init()
        try:
            tc = TestClient(app)
            r = tc.get("/api/accounts", headers=_authed_headers())
            assert r.status_code == 200
            data = r.json()
            assert len(data["accounts"]) == 1
            assert data["default_account_id"] == 1

            # 新建 2 号账户并克隆 1 号账户的分类规则与黑名单
            r2 = tc.post(
                "/api/accounts",
                json={
                    "name": "动漫小号",
                    "clone_from_id": 1,
                    "clone_rules": True,
                    "clone_blacklist": True,
                },
                headers=_authed_headers(),
            )
            assert r2.status_code == 200
            aid2 = r2.json()["account"]["id"]
            assert aid2 == 2
            assert r2.json()["copied"]["rules"] > 0

            # 重命名与启停
            rp = tc.patch(f"/api/accounts/{aid2}", json={"name": "新动漫号", "enabled": False}, headers=_authed_headers())
            assert rp.status_code == 200
            assert rp.json()["account"]["name"] == "新动漫号"
            assert rp.json()["account"]["enabled"] is False

            # 停用且未就绪的工作区不能设为默认（必须先通过就绪校验），默认仍为 #1
            rd = tc.post(f"/api/accounts/{aid2}/default", headers=_authed_headers())
            assert rd.status_code == 400 and "暂无法设为默认工作区" in rd.json()["detail"]
            assert db.get_default_account_id() == 1

            # 删除 #2；最后一个账户 #1 不允许删除
            rdel = tc.delete(f"/api/accounts/{aid2}", headers=_authed_headers())
            assert rdel.status_code == 200
            rdel_last = tc.delete("/api/accounts/1", headers=_authed_headers())
            assert rdel_last.status_code == 400
        finally:
            if getattr(db, "_conn", None) is not None:
                db._conn.close()
                db._conn = None


def test_workspace_routes_isolated_by_x_account_id(tmp_path: Path):
    """X-Account-Id 隔离频道、分流路由、订阅、STRM 挂载前缀、去重规则与日志；WebDAV 保持全局共用。"""
    p1, p2, p3, p4 = _setup_tmp_db(tmp_path)
    with (
        p1,
        p2,
        p3,
        p4,
        patch("backend.tg.validate.check_channel_access", new=AsyncMock(return_value={"ok": True, "title": "测试频道"})),
        patch("backend.core.url_safety.socket.getaddrinfo", return_value=[(2, 1, 6, "", ("93.184.216.34", 0))]),
    ):
        importlib.reload(db)
        db.init()
        try:
            tc = TestClient(app)
            acc2 = tc.post("/api/accounts", json={"name": "备用号"}, headers=_authed_headers()).json()["account"]
            aid2 = acc2["id"]

            # 1. 频道隔离
            assert tc.post("/api/channels", json={"name": "ch_one", "type": "polling"}, headers=_authed_headers(1)).status_code == 200
            assert tc.post("/api/channels", json={"name": "ch_two", "type": "polling"}, headers=_authed_headers(aid2)).status_code == 200
            chs1 = [c["name"] for c in tc.get("/api/channels", headers=_authed_headers(1)).json()]
            chs2 = [c["name"] for c in tc.get("/api/channels", headers=_authed_headers(aid2)).json()]
            assert chs1 == ["ch_one"]
            assert chs2 == ["ch_two"]

            # 2. 订阅隔离（同名关键词可在两个账户独立存在）
            assert tc.post("/api/subscriptions", json={"keyword": "庆余年"}, headers=_authed_headers(1)).status_code == 200
            assert tc.post("/api/subscriptions", json={"keyword": "庆余年"}, headers=_authed_headers(aid2)).status_code == 200
            assert len(tc.get("/api/subscriptions", headers=_authed_headers(1)).json()["items"]) == 1
            assert len(tc.get("/api/subscriptions", headers=_authed_headers(aid2)).json()["items"]) == 1

            # 3. 媒体 STRM：OpenList 地址全局继承，挂载前缀与本地目录按账户隔离
            assert tc.put(
                "/api/media/settings",
                json={
                    "media_strm_openlist_url": "https://openlist.example.com",
                    "media_strm_openlist_mount": "/d/115_a",
                },
                headers=_authed_headers(1),
            ).status_code == 200
            assert tc.put(
                "/api/media/settings",
                json={"media_strm_openlist_mount": "/d/115_b"},
                headers=_authed_headers(aid2),
            ).status_code == 200
            ms1 = tc.get("/api/media/settings", headers=_authed_headers(1)).json()
            ms2 = tc.get("/api/media/settings", headers=_authed_headers(aid2)).json()
            assert ms1["media_strm_openlist_mount"] == "/d/115_a"
            assert ms2["media_strm_openlist_mount"] == "/d/115_b"
            assert ms2["media_strm_openlist_url"] == "https://openlist.example.com"
            assert Path(ms2["media_local_meta_dir"]).name == f"acc_{aid2}"
            # 从工作区 #2 读取到的默认 acc_2 元数据目录回传保存应放行，仍禁止设为 DATA_DIR 或其它数据子目录
            assert tc.put(
                "/api/media/settings",
                json={"media_local_meta_dir": ms2["media_local_meta_dir"]},
                headers=_authed_headers(aid2),
            ).status_code == 200
            assert tc.put(
                "/api/media/settings",
                json={"media_local_meta_dir": str(config.DATA_DIR)},
                headers=_authed_headers(aid2),
            ).status_code == 400
            assert tc.put(
                "/api/media/settings",
                json={"media_local_meta_dir": str(config.DATA_DIR / "logs")},
                headers=_authed_headers(aid2),
            ).status_code == 400

            # 4. 去重规则隔离
            assert tc.post("/api/media/dedupe/rules", json={"source_dir": "/电影"}, headers=_authed_headers(1)).status_code == 200
            assert len(tc.get("/api/media/dedupe/rules", headers=_authed_headers(1)).json()) == 1
            assert len(tc.get("/api/media/dedupe/rules", headers=_authed_headers(aid2)).json()) == 0

            # 5. 设置隔离 vs 全局
            assert tc.put("/api/settings", json={"daily_limit": 20}, headers=_authed_headers(1)).status_code == 200
            assert tc.put("/api/settings", json={"daily_limit": 45}, headers=_authed_headers(aid2)).status_code == 200
            assert tc.get("/api/settings", headers=_authed_headers(1)).json()["daily_limit"] == 20
            assert tc.get("/api/settings", headers=_authed_headers(aid2)).json()["daily_limit"] == 45

            # 6. 校准回归：日志导出按工作区隔离、transfers 支持多状态、清 Emby Key 不误伤其他工作区、规则沙盒与全局去重开关一致
            import time as _t
            now_ts = _t.time()
            db.execute("INSERT INTO logs(account_id,level,module,message,created_at) VALUES(1,'info','system','acc1-only-log',?)", (now_ts,))
            db.execute("INSERT INTO logs(account_id,level,module,message,created_at) VALUES(?,'info','system','acc2-only-log',?)", (aid2, now_ts))
            exp2 = tc.get("/api/logs/export", headers=_authed_headers(aid2)).text
            assert "acc2-only-log" in exp2 and "acc1-only-log" not in exp2
            # 默认历史日志仅当前工作区（含系统日志）；include_all=true 才跨全部工作区
            msgs2 = [x["message"] for x in tc.get("/api/logs", headers=_authed_headers(aid2)).json()["items"]]
            assert "acc2-only-log" in msgs2 and "acc1-only-log" not in msgs2
            all_res = tc.get("/api/logs", params={"include_all": "true"}, headers=_authed_headers(aid2)).json()
            msgs_all = [x["message"] for x in all_res["items"]]
            assert "acc2-only-log" in msgs_all and "acc1-only-log" in msgs_all
            exp_all = tc.get("/api/logs/export", params={"include_all": "true"}, headers=_authed_headers(aid2)).text
            assert "acc1-only-log" in exp_all and "[工作区#1]" in exp_all

            db.execute("INSERT INTO transfers(account_id,share_code,title,status,created_at) VALUES(1,'SC_F','t1','failed',?)", (now_ts,))
            db.execute("INSERT INTO transfers(account_id,share_code,title,status,created_at) VALUES(1,'SC_B','t2','blocked',?)", (now_ts,))
            fb_res = tc.get("/api/transfers?status=failed,blocked", headers=_authed_headers(1)).json()
            assert {it["share_code"] for it in fb_res["items"]} >= {"SC_F", "SC_B"}

            db.set_account_setting(1, "media_emby_url", "https://emby.example.com")
            db.set_account_setting(1, "media_emby_api_key", "key1")
            db.set_account_setting(1, "media_emby_auto_refresh", True)
            assert tc.delete("/api/media/emby/key", headers=_authed_headers(aid2)).status_code == 200
            assert bool(db.get_account_setting(1, "media_emby_auto_refresh", False)) is True

            db.set_setting("running", True)
            db.set_setting("media_dedupe_enabled", True)
            r_dup = tc.post("/api/media/dedupe/preview", json={}, headers=_authed_headers(aid2))
            assert r_dup.status_code == 200 and r_dup.json()["ok"] is True

            from backend.core import classifier as _clf
            db.set_account_setting(aid2, "unclassified_action", "/待整理")
            t_res = _clf.test_text("magnet:?xt=urn:btih:0123456789abcdef0123456789abcdef01234567", account_id=aid2)
            assert t_res["offline_target_dir"] == "/待整理"
        finally:
            if getattr(db, "_conn", None) is not None:
                db._conn.close()
                db._conn = None
