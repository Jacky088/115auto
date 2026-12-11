"""多账户全面巡检与端到端隔离回归测试（覆盖仪表盘/自检、去重扫描、云下载核对、媒体提交、对外 API）。"""
from __future__ import annotations

import asyncio
import time
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from backend import auth, config, database as db
from backend.main import app
from backend.pan115 import client as pan, manager as pan_mgr
from backend.worker import scan_tree
from backend.worker.jobs import offline as offline_job
from backend.worker.media_worker import staging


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
    return (
        patch.object(config, "DATA_DIR", tmp_path),
        patch.object(config, "DB_PATH", old_db),
        patch.object(config, "COOKIE_FILE", old_cookie),
        patch.object(config, "MEDIA_META_DIR", tmp_path / "media_meta"),
    )


def test_dashboard_and_wizard_isolation(tmp_path):
    p1, p2, p3, p4 = _setup_tmp_db(tmp_path)
    with p1, p2, p3, p4:
        db.init()
        pan_mgr.reset_all_runtimes()

        acc2 = db.create_account("备用号B", enabled=False)
        aid2 = acc2["id"]

        now = time.time()
        db.insert("INSERT INTO channels(account_id,name,type,enabled,created_at) VALUES(1,'@ch1_a','polling',1,?)", (now,))
        db.insert("INSERT INTO channels(account_id,name,type,enabled,created_at) VALUES(1,'@ch1_b','polling',1,?)", (now,))
        db.insert("INSERT INTO channels(account_id,name,type,enabled,created_at) VALUES(?,'@ch2_a','polling',1,?)", (aid2, now))

        db.insert(
            "INSERT INTO transfers(account_id,kind,share_code,title,category,target_dir,status,size,created_at)"
            " VALUES(1,'share','sc1','Movie1','电影','/电影','success',1000,?)",
            (now,),
        )

        with TestClient(app) as client:
            w1 = client.get("/api/wizard/status", headers=_authed_headers(1)).json()
            w2 = client.get("/api/wizard/status", headers=_authed_headers(aid2)).json()
            assert w1["channels"] == 2
            assert w2["channels"] == 1
            # 顶栏 Cookie 告示条依赖的当前工作区上下文：必须按 X-Account-Id 隔离，不能串号
            assert w1["account_id"] == 1 and w2["account_id"] == aid2
            assert w1["account_name"] == "默认账户" and w2["account_name"] == "备用号B"
            assert w1["account_enabled"] is True and w2["account_enabled"] is False

            d1 = client.get("/api/dashboard/stats", headers=_authed_headers(1)).json()
            d2 = client.get("/api/dashboard/stats", headers=_authed_headers(aid2)).json()
            assert d1["categories"]["all"]["total"] == 1
            assert d2["categories"]["all"]["total"] == 0


def test_dedupe_scan_and_records_isolation(tmp_path):
    p1, p2, p3, p4 = _setup_tmp_db(tmp_path)
    with p1, p2, p3, p4:
        db.init()
        pan_mgr.reset_all_runtimes()

        acc2 = db.create_account("备用号B")
        aid2 = acc2["id"]
        now = time.time()

        # 两个账户在相同路径 `/电影` 下存在相同 sha1 文件，必须互不串库
        for fid, name in [("f1_a", "A1.mkv"), ("f1_b", "A2.mkv")]:
            db.insert(
                "INSERT INTO scan_entries(account_id,cid,file_id,parent_cid,name,path,is_dir,size,sha1,seen_at)"
                " VALUES(1,'10',?,'10',?,?,0,500,'SHA1_A',?)",
                (fid, name, f"/电影/{name}", now),
            )
        for fid, name in [("f2_a", "B1.mkv"), ("f2_b", "B2.mkv")]:
            db.insert(
                "INSERT INTO scan_entries(account_id,cid,file_id,parent_cid,name,path,is_dir,size,sha1,seen_at)"
                " VALUES(?,'20',?,'20',?,?,0,700,'SHA1_B',?)",
                (aid2, fid, name, f"/电影/{name}", now),
            )

        with pan_mgr.account_scope(1):
            g1 = scan_tree.dedupe_groups("/电影")
            assert len(g1) == 1
            assert g1[0]["sha1"] == "SHA1_A"

        with pan_mgr.account_scope(aid2):
            g2 = scan_tree.dedupe_groups("/电影")
            assert len(g2) == 1
            assert g2[0]["sha1"] == "SHA1_B"

        db.insert(
            "INSERT INTO dedupe_records(account_id,batch_id,rule_id,file_id,file_name,file_path,size,sha1,status,created_at)"
            " VALUES(1,'b1',1,'f1_b','A2.mkv','/电影/A2.mkv',500,'SHA1_A','deleted',?)",
            (now,),
        )
        db.insert(
            "INSERT INTO dedupe_records(account_id,batch_id,rule_id,file_id,file_name,file_path,size,sha1,status,created_at)"
            " VALUES(?,'b2',2,'f2_b','B2.mkv','/电影/B2.mkv',700,'SHA1_B','deleted',?)",
            (aid2, now),
        )

        with TestClient(app) as client:
            r1 = client.get("/api/media/dedupe/latest-report", headers=_authed_headers(1)).json()
            r2 = client.get("/api/media/dedupe/latest-report", headers=_authed_headers(aid2)).json()
            assert r1["batch_id"] == "b1"
            assert r2["batch_id"] == "b2"


def test_offline_check_and_quota_isolation(tmp_path):
    p1, p2, p3, p4 = _setup_tmp_db(tmp_path)
    with p1, p2, p3, p4:
        db.init()
        pan_mgr.reset_all_runtimes()

        acc2 = db.create_account("备用号B")
        aid2 = acc2["id"]
        now = time.time()

        tid2 = db.insert(
            "INSERT INTO transfers(account_id,kind,share_code,receive_code,share_url,title,target_dir,status,created_at)"
            " VALUES(?,'offline','off2','deadbeef','magnet:?xt=urn:btih:deadbeef','Show.S01E01','/离线','submitted',?)",
            (aid2, now),
        )
        sub = dict(db.query("SELECT * FROM transfers WHERE id=?", (tid2,), one=True))
        seen_scopes: list[int] = []

        def fake_task_list_all():
            seen_scopes.append(pan_mgr.resolve_account_id(None))
            return [{"info_hash": "deadbeef", "percentDone": 100, "status": 2, "name": "Show.S01E01.mkv", "size": 100 * 1024 * 1024}]

        with patch.object(pan, "task_list_all", side_effect=fake_task_list_all):
            asyncio.run(offline_job._check_account_offline(aid2, [sub]))

        assert seen_scopes == [aid2]
        row = db.query("SELECT status FROM transfers WHERE id=?", (tid2,), one=True)
        assert row["status"] == "success"
        assert db.quota_today(aid2) == 1
        assert db.quota_today(1) == 0


def test_staging_commit_and_ext_api_isolation(tmp_path):
    p1, p2, p3, p4 = _setup_tmp_db(tmp_path)
    with p1, p2, p3, p4:
        db.init()
        pan_mgr.reset_all_runtimes()
        db.set_setting("running", True)

        acc2 = db.create_account("备用号B")
        aid2 = acc2["id"]
        now = time.time()

        t1 = db.insert(
            "INSERT INTO media_tasks(account_id,rule_id,task_kind,orig_name,orig_path,status,created_at,updated_at)"
            " VALUES(1,1,'scrape','Movie1.mkv','/影库/Movie1.mkv','staged',?,?)",
            (now, now),
        )
        t2 = db.insert(
            "INSERT INTO media_tasks(account_id,rule_id,task_kind,orig_name,orig_path,status,created_at,updated_at)"
            " VALUES(?,1,'scrape','Movie2.mkv','/影库/Movie2.mkv','staged',?,?)",
            (aid2, now, now),
        )

        res = staging.commit_staged_tasks(account_id=aid2)
        assert res["ok"] is True
        assert res["committed_ids"] == [t2]
        assert db.query("SELECT status FROM media_tasks WHERE id=?", (t1,), one=True)["status"] == "staged"
        assert db.query("SELECT status FROM media_tasks WHERE id=?", (t2,), one=True)["status"] == "queued"

        db.set_setting("api_token", "test-ext-token")
        with TestClient(app) as client:
            r1 = client.post(
                "/api/ext/v1/transfers",
                headers={"X-API-Token": "test-ext-token"},
                json={"share_code": "samecode1", "title": "Test A", "account_id": 1},
            )
            r2 = client.post(
                "/api/ext/v1/transfers",
                headers={"X-API-Token": "test-ext-token"},
                json={"share_code": "samecode1", "title": "Test B", "account_id": aid2},
            )
            assert r1.status_code == 200 and r1.json()["queued"] is True
            assert r2.status_code == 200 and r2.json()["queued"] is True
            assert r2.json()["account_id"] == aid2


def test_workspace_default_disabled_pre_enable_validation_and_tg_filter(tmp_path):
    p1, p2, p3, p4 = _setup_tmp_db(tmp_path)
    with p1, p2, p3, p4:
        db.init()
        pan_mgr.reset_all_runtimes()
        now = time.time()

        with TestClient(app) as client:
            # 0. 创建接口不允许直接启用，必须走「先建后配再启用」流程，避免绕过就绪校验
            bypass = client.post(
                "/api/accounts",
                json={"name": "非法直启工作区", "enabled": True},
                headers=_authed_headers(),
            )
            assert bypass.status_code == 400
            assert "不能直接启用" in bypass.json()["detail"]
            assert not db.query("SELECT id FROM accounts WHERE name='非法直启工作区'")

            # 1. 新建工作区默认处于停用状态
            cr = client.post("/api/accounts", json={"name": "新工作区B"}, headers=_authed_headers())
            assert cr.status_code == 200
            acc2 = cr.json()["account"]
            aid2 = acc2["id"]
            assert acc2["enabled"] is False

            # 2. 缺少 115 登录态与启用频道时，禁止开启
            with patch.object(pan, "check_login", return_value={"ok": False, "err": "no cookie"}):
                fail1 = client.patch(f"/api/accounts/{aid2}", json={"enabled": True}, headers=_authed_headers())
                assert fail1.status_code == 400
                assert "115 未登录" in fail1.json()["detail"]
                assert "监控频道" in fail1.json()["detail"]

            # 3. 115 已登录但无启用频道时，仍禁止开启
            with patch.object(pan, "check_login", return_value={"ok": True, "name": "小号B"}):
                fail2 = client.patch(f"/api/accounts/{aid2}", json={"enabled": True}, headers=_authed_headers())
                assert fail2.status_code == 400
                assert "监控频道" in fail2.json()["detail"]

            # 4. 添加启用频道且工作区仍停用时，TG 轮询与 Userbot 查询必须过滤掉该停用工作区的频道
            db.insert("INSERT INTO channels(account_id,name,type,enabled,created_at) VALUES(?,'@disabled_poll','polling',1,?)", (aid2, now))
            db.insert("INSERT INTO channels(account_id,name,type,enabled,created_at) VALUES(1,'@active_poll','polling',1,?)", (now,))
            poll_rows = db.query(
                "SELECT c.name FROM channels c JOIN accounts a ON a.id=c.account_id"
                " WHERE c.type='polling' AND c.enabled=1 AND a.enabled=1"
            )
            assert [r["name"] for r in poll_rows] == ["@active_poll"]

            # 5. 条件全部满足后，成功启用工作区，TG 查询恢复包含该频道
            with patch.object(pan, "check_login", return_value={"ok": True, "name": "小号B"}):
                ok_res = client.patch(f"/api/accounts/{aid2}", json={"enabled": True}, headers=_authed_headers())
                assert ok_res.status_code == 200
                assert ok_res.json()["account"]["enabled"] is True
                assert ok_res.json()["account"]["cookie_ok"] is True

            poll_rows_after = db.query(
                "SELECT c.name FROM channels c JOIN accounts a ON a.id=c.account_id"
                " WHERE c.type='polling' AND c.enabled=1 AND a.enabled=1"
            )
            assert {r["name"] for r in poll_rows_after} == {"@active_poll", "@disabled_poll"}


def test_offline_ad_only_rejection_and_tv_subdir_verification(tmp_path):
    p1, p2, p3, p4 = _setup_tmp_db(tmp_path)
    with p1, p2, p3, p4:
        db.init()
        pan_mgr.reset_all_runtimes()
        now = time.time()

        # 1. 电影目录仅含小广告文件 (<50MB) -> 必须判定 failed，且不扣额度
        tid_ad = db.insert(
            "INSERT INTO transfers(account_id,kind,share_code,receive_code,share_url,title,target_dir,status,created_at)"
            " VALUES(1,'offline','ad1','aaaa1111','magnet:?xt=urn:btih:aaaa1111','Clayface.2026','/云下载','submitted',?)",
            (now,),
        )
        sub_ad = dict(db.query("SELECT * FROM transfers WHERE id=?", (tid_ad,), one=True))

        # 2. 剧集目录含子目录 Season 01 及正片 (200MB) -> 递归核查放行并标记 success
        tid_tv = db.insert(
            "INSERT INTO transfers(account_id,kind,share_code,receive_code,share_url,title,target_dir,status,created_at)"
            " VALUES(1,'offline','tv1','bbbb2222','magnet:?xt=urn:btih:bbbb2222','Series.Complete','/云下载','submitted',?)",
            (now,),
        )
        sub_tv = dict(db.query("SELECT * FROM transfers WHERE id=?", (tid_tv,), one=True))

        def fake_task_list_all():
            return [
                {"info_hash": "aaaa1111", "percentDone": 100, "status": 2, "name": "Clayface.2026", "file_id": "cid_ad", "size": 1200000},
                {"info_hash": "bbbb2222", "percentDone": 100, "status": 2, "name": "Series.Complete", "file_id": "cid_tv", "size": 210000000},
            ]

        def fake_list_entries(cid, limit=200):
            if str(cid) == "cid_ad":
                return [
                    {"id": "f1", "name": "【更多高品质资源请访问 www.Butailing.com】.MKV", "is_dir": False, "size": 636979},
                    {"id": "f2", "name": "【更多高品质资源请访问 www.Butailing.com】.MP4", "is_dir": False, "size": 296080},
                    {"id": "f3", "name": "【更多高品质资源请访问 www.Butailing.com】.DOC", "is_dir": False, "size": 296080},
                ]
            if str(cid) == "cid_tv":
                return [
                    {"id": "ad_doc", "name": "宣传.txt", "is_dir": False, "size": 1024},
                    {"id": "cid_s1", "name": "Season 01", "is_dir": True, "size": 0},
                ]
            if str(cid) == "cid_s1":
                return [
                    {"id": "ep1", "name": "Series.S01E01.mkv", "is_dir": False, "size": 200 * 1024 * 1024},
                ]
            return []

        with patch.object(pan, "task_list_all", side_effect=fake_task_list_all), \
             patch.object(pan, "list_entries", side_effect=fake_list_entries):
            asyncio.run(offline_job._check_account_offline(1, [sub_ad, sub_tv]))

        r_ad = db.query("SELECT status, error FROM transfers WHERE id=?", (tid_ad,), one=True)
        r_tv = db.query("SELECT status, error FROM transfers WHERE id=?", (tid_tv,), one=True)
        assert r_ad["status"] == "failed"
        assert "未检测到有效正片" in r_ad["error"]
        assert r_tv["status"] == "success"
        assert db.quota_today(1) == 1  # 只有真正下到正片的剧集任务才计额度

        # 3. 通过 /api/settings 自定义 offline_min_valid_mb=0 可关闭实检
        with TestClient(app) as client:
            res_put = client.put("/api/settings", json={"offline_min_valid_mb": 0}, headers=_authed_headers(1))
            assert res_put.status_code == 200
            res_get = client.get("/api/settings", headers=_authed_headers(1)).json()
            assert res_get["offline_min_valid_mb"] == 0


def test_clone_routes_ext_404_auto_move_dirs_hints_and_schedule_validation(tmp_path):
    p1, p2, p3, p4 = _setup_tmp_db(tmp_path)
    with p1, p2, p3, p4:
        db.init()
        pan_mgr.reset_all_runtimes()
        now = time.time()

        # 1. 在账户 1 写入路由与默认目录，测试克隆包含 routes + default_target_dir
        db.execute("INSERT OR REPLACE INTO routes(account_id,category,target_dir,offline_dir) VALUES(1,'电影','/acc1_mov','/acc1_off')")
        db.set_account_setting(1, "default_target_dir", "/acc1_default")

        with TestClient(app) as client:
            cr = client.post(
                "/api/accounts",
                json={"name": "克隆号", "clone_from_id": 1, "clone_rules": True, "clone_media_settings": True},
                headers=_authed_headers(),
            )
            assert cr.status_code == 200
            aid2 = cr.json()["account"]["id"]
            assert cr.json()["copied"]["routes"] >= 1
            assert db.get_account_setting(aid2, "default_target_dir") == "/acc1_default"

            # 2. 对外 API 传入不存在的 account_id 必须返回 404
            db.set_setting("api_token", "tok123")
            r_bad = client.post(
                "/api/ext/v1/transfers",
                headers={"X-API-Token": "tok123"},
                json={"share_code": "abc12345", "account_id": 9999},
            )
            assert r_bad.status_code == 404

            # 3. 媒体排程校验只统计当前工作区的 media_rules
            db.insert(
                "INSERT INTO media_rules(account_id,name,source_dir,target_dir,enabled,organize_enabled,scrape_enabled,created_at)"
                " VALUES(1,'r1','/src1','/dst1',1,1,1,?)",
                (now,),
            )
            r_sched = client.put(
                "/api/media/settings",
                json={"media_organize_enabled": True, "media_organize_schedule_enabled": True},
                headers=_authed_headers(aid2),
            )
            assert r_sched.status_code == 400

        # 4. auto_move.cloud_download_dirs 按账户隔离
        db.execute("DELETE FROM routes WHERE account_id=?", (aid2,))
        db.execute("INSERT INTO routes(account_id,category,target_dir,offline_dir) VALUES(?,'电影','/acc2_mov','/acc2_off')", (aid2,))
        from backend.worker.jobs import auto_move as am_job
        assert am_job.cloud_download_dirs(account_id=aid2) == ["/acc2_off"]
        assert "/acc2_off" not in am_job.cloud_download_dirs(account_id=1)

        # 5. _load_db_transfer_hints 按账户隔离
        db.insert(
            "INSERT INTO subscriptions(account_id,keyword,enabled,created_at) VALUES(1,'OnlyAcc1Show',1,?)",
            (now,),
        )
        from backend.worker.media_worker import common as mw_common
        hints2, _ = mw_common._load_db_transfer_hints(account_id=aid2)
        assert "onlyacc1show" not in hints2


def test_delete_account_cascade_and_default_promotion(tmp_path):
    p1, p2, p3, p4 = _setup_tmp_db(tmp_path)
    with p1, p2, p3, p4:
        db.init()
        pan_mgr.reset_all_runtimes()
        now = time.time()
        aid2 = db.create_account("备用号B")["id"]
        aid3 = db.create_account("备用号C")["id"]

        db.insert(
            "INSERT INTO channels(account_id,name,type,enabled,created_at) VALUES(?,?,?,?,?)",
            (aid2, "@del_ch", "polling", 1, now),
        )
        db.insert(
            "INSERT INTO transfers(account_id,kind,share_code,title,category,target_dir,status,size,created_at)"
            " VALUES(?,?,?,?,?,?,?,?,?)",
            (aid2, "share", "del1", "DelMovie", "电影", "/电影", "success", 1000, now),
        )
        db.insert(
            "INSERT INTO organized_records(account_id,task_id,file_id,orig_path,orig_name,dest_path,dest_name,"
            "action,batch_id,undone,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
            (aid2, 0, "fdel", "/a/del.mkv", "del.mkv", "/m", "del.mkv", "move", "del_batch", 0, now),
        )
        db.set_account_setting(aid2, "default_target_dir", "/acc2_default")
        db.insert(
            "INSERT INTO channels(account_id,name,type,enabled,created_at) VALUES(1,'@keep','polling',1,?)",
            (now,),
        )

        with TestClient(app) as client:
            res = client.delete(f"/api/accounts/{aid2}", headers=_authed_headers(1))
        assert res.status_code == 200 and res.json()["ok"] is True

        assert db.get_account(aid2) is None
        for table in ("channels", "transfers", "organized_records"):
            left = db.query(f"SELECT count(*) c FROM {table} WHERE account_id=?", (aid2,), one=True)["c"]
            assert left == 0
        assert db.query(
            "SELECT count(*) c FROM account_settings WHERE account_id=?", (aid2,), one=True
        )["c"] == 0
        assert db.query("SELECT count(*) c FROM channels WHERE account_id=1", one=True)["c"] == 1

        # 删除默认账户后自动提升剩余账户为默认，且原账户数据一并清理
        with TestClient(app) as client:
            res_default = client.delete("/api/accounts/1", headers=_authed_headers(1))
        assert res_default.status_code == 200
        assert db.get_default_account_id() == aid3
        assert db.query("SELECT count(*) c FROM channels WHERE account_id=1", one=True)["c"] == 0

        # 至少保留一个 115 账户
        with TestClient(app) as client:
            res_last = client.delete(f"/api/accounts/{aid3}", headers=_authed_headers(aid3))
        assert res_last.status_code == 400


def test_media_task_ownership_batch_and_clear_isolation(tmp_path):
    p1, p2, p3, p4 = _setup_tmp_db(tmp_path)
    with p1, p2, p3, p4:
        db.init()
        pan_mgr.reset_all_runtimes()
        aid2 = db.create_account("备用号B")["id"]
        now = time.time()
        t1 = db.insert(
            "INSERT INTO media_tasks(account_id,rule_id,task_kind,orig_name,orig_path,status,created_at,updated_at)"
            " VALUES(1,1,'scrape','Movie1.mkv','/影库/Movie1.mkv','need_confirm',?,?)",
            (now, now),
        )
        t2 = db.insert(
            "INSERT INTO media_tasks(account_id,rule_id,task_kind,orig_name,orig_path,status,created_at,updated_at)"
            " VALUES(?,1,'scrape','Movie2.mkv','/影库/Movie2.mkv','need_confirm',?,?)",
            (aid2, now, now),
        )

        def _status(task_id: int) -> str | None:
            row = db.query("SELECT status FROM media_tasks WHERE id=?", (task_id,), one=True)
            return row["status"] if row else None

        with TestClient(app) as client:
            ids1 = [r["id"] for r in client.get("/api/media/tasks", headers=_authed_headers(1)).json()]
            ids2 = [r["id"] for r in client.get("/api/media/tasks", headers=_authed_headers(aid2)).json()]
            assert ids1 == [t1]
            assert ids2 == [t2]

            # 跨工作区操作任务必须按不存在处理
            cross = client.post(f"/api/media/tasks/{t2}/ignore", headers=_authed_headers(1))
            assert cross.status_code == 404
            assert _status(t2) == "need_confirm"

            # 批量忽略只影响当前工作区
            batched = client.post(
                "/api/media/tasks/batch-stage",
                json={"mode": "ignore_all"},
                headers=_authed_headers(aid2),
            )
            assert batched.status_code == 200 and batched.json()["count"] == 1
            assert _status(t1) == "need_confirm"
            assert _status(t2) == "ignored"

            # 清空历史只删除当前工作区
            db.execute("UPDATE media_tasks SET status='done' WHERE id=?", (t1,))
            cleared = client.delete(
                "/api/media/tasks/clear",
                params={"scope": "all_history"},
                headers=_authed_headers(aid2),
            )
            assert cleared.json()["deleted"] == 1
            assert _status(t1) == "done"
            assert _status(t2) is None


def test_media_reports_and_listings_are_account_scoped(tmp_path):
    p1, p2, p3, p4 = _setup_tmp_db(tmp_path)
    with p1, p2, p3, p4:
        db.init()
        pan_mgr.reset_all_runtimes()
        aid2 = db.create_account("备用号B")["id"]
        now = time.time()

        # 账户 2 保存独立战报；账户 1 无缓存，必须回退到只统计自己账户的历史明细
        db.set_account_setting(
            aid2, "media_strm_last_report",
            {"batch_id": "strm_acc2", "outcome": "done", "finished_at": now},
        )
        db.set_account_setting(
            aid2, "media_organize_last_report",
            {"batch_id": "org_acc2", "outcome": "done", "finished_at": now},
        )
        db.set_account_setting(
            aid2, "media_scrape_last_report",
            {"batch_id": "scrape_acc2", "outcome": "done", "finished_at": now},
        )

        db.insert(
            "INSERT INTO media_strm_logs(account_id,action,title,created_at) VALUES(1,'generate','Acc1.Movie',?)",
            (now,),
        )
        db.insert(
            "INSERT INTO media_strm_logs(account_id,action,title,created_at) VALUES(?,'generate','Acc2.Movie',?)",
            (aid2, now),
        )
        db.insert(
            "INSERT INTO organized_records(account_id,task_id,file_id,orig_path,orig_name,dest_path,dest_name,"
            "action,batch_id,undone,created_at) VALUES(1,0,'o1','/a/1.mkv','1.mkv','/m','1.mkv','move','org_acc1',0,?)",
            (now,),
        )
        db.insert(
            "INSERT INTO organized_records(account_id,task_id,file_id,orig_path,orig_name,dest_path,dest_name,"
            "action,batch_id,undone,created_at) VALUES(?,0,'o2','/b/2.mkv','2.mkv','/m','2.mkv','move','org_acc2',0,?)",
            (aid2, now + 1),
        )
        db.insert(
            "INSERT INTO media_tasks(account_id,rule_id,task_kind,orig_name,orig_path,status,created_at,updated_at)"
            " VALUES(1,1,'scrape','A1.mkv','/a/A1.mkv','done',?,?)",
            (now, now),
        )
        db.insert(
            "INSERT INTO media_tasks(account_id,rule_id,task_kind,orig_name,orig_path,status,created_at,updated_at)"
            " VALUES(?,1,'scrape','B1.mkv','/b/B1.mkv','done',?,?)",
            (aid2, now, now),
        )

        with TestClient(app) as client:
            strm1 = client.get("/api/media/strm/latest-report", headers=_authed_headers(1)).json()
            strm2 = client.get("/api/media/strm/latest-report", headers=_authed_headers(aid2)).json()
            assert strm1["batch_id"] == "latest" and strm1["files_written"] == 1
            assert strm2["batch_id"] == "strm_acc2"

            org1 = client.get("/api/media/organize/latest-report", headers=_authed_headers(1)).json()
            org2 = client.get("/api/media/organize/latest-report", headers=_authed_headers(aid2)).json()
            assert org1["batch_id"] == "org_acc1" and org1["active_count"] == 1
            assert org2["batch_id"] == "org_acc2" and org2["active_count"] == 1

            scrape1 = client.get("/api/media/scrape/latest-report", headers=_authed_headers(1)).json()
            scrape2 = client.get("/api/media/scrape/latest-report", headers=_authed_headers(aid2)).json()
            assert scrape1["batch_id"] == "latest" and scrape1["done"] == 1
            assert scrape2["batch_id"] == "scrape_acc2"

            paged1 = client.get("/api/media/records/paged", headers=_authed_headers(1)).json()
            paged2 = client.get("/api/media/records/paged", headers=_authed_headers(aid2)).json()
            assert paged1["total"] == 1 and paged1["items"][0]["batch_id"] == "org_acc1"
            assert paged2["total"] == 1 and paged2["items"][0]["batch_id"] == "org_acc2"

            rec1 = client.get("/api/media/scrape/records", headers=_authed_headers(1)).json()
            rec2 = client.get("/api/media/scrape/records", headers=_authed_headers(aid2)).json()
            assert rec1["total"] == 1 and rec1["items"][0]["orig_name"] == "A1.mkv"
            assert rec2["total"] == 1 and rec2["items"][0]["orig_name"] == "B1.mkv"


def test_scheduler_auto_scrape_state_is_per_account(tmp_path):
    p1, p2, p3, p4 = _setup_tmp_db(tmp_path)
    with p1, p2, p3, p4:
        db.init()
        pan_mgr.reset_all_runtimes()
        aid2 = db.create_account("备用号B")["id"]
        now = time.time()
        r1 = db.insert(
            "INSERT INTO media_rules(account_id,name,source_dir,target_dir,enabled,organize_enabled,scrape_enabled,created_at)"
            " VALUES(1,'r1','/src1','/dst1',1,1,1,?)",
            (now,),
        )
        r2 = db.insert(
            "INSERT INTO media_rules(account_id,name,source_dir,target_dir,enabled,organize_enabled,scrape_enabled,created_at)"
            " VALUES(?,'r2','/src2','/dst2',1,1,1,?)",
            (aid2, now),
        )

        from backend.worker.media_worker import scheduler as mw_sched

        assert mw_sched._match_scrape_rule_ids({"/src1/new"}, 1) == [r1]
        assert mw_sched._match_scrape_rule_ids({"/src2/new"}, aid2) == [r2]
        # 账户 2 的路径不能命中账户 1 的规则
        assert mw_sched._match_scrape_rule_ids({"/src2/new"}, 1) == []

        db.set_setting("media_scrape_auto_on_new", True)
        with mw_sched._AUTO_SCRAPE_LOCK:
            mw_sched._auto_scrape_accounts.clear()
            mw_sched._auto_scrape_paths_by_account.clear()
            mw_sched._auto_scrape_retry_counts.clear()
            mw_sched._auto_scrape_first_at = 0.0
            mw_sched._auto_scrape_deadline = 0.0
        try:
            mw_sched.notify_new_media_for_scrape("/src1/new", account_id=1)
            mw_sched.notify_new_media_for_scrape("/src2/new", account_id=aid2)
            assert mw_sched._auto_scrape_accounts == {1, aid2}
            assert mw_sched._auto_scrape_paths_by_account[1] == {"/src1/new"}
            assert mw_sched._auto_scrape_paths_by_account[aid2] == {"/src2/new"}
            with mw_sched._AUTO_SCRAPE_LOCK:
                mw_sched._auto_scrape_retry_counts[1] = 3
                mw_sched._auto_scrape_retry_counts[aid2] = 1
            assert mw_sched._auto_scrape_retry_counts[1] == 3
            assert mw_sched._auto_scrape_retry_counts[aid2] == 1
        finally:
            with mw_sched._AUTO_SCRAPE_LOCK:
                mw_sched._auto_scrape_accounts.clear()
                mw_sched._auto_scrape_paths_by_account.clear()
                mw_sched._auto_scrape_retry_counts.clear()
                mw_sched._auto_scrape_first_at = 0.0
                mw_sched._auto_scrape_deadline = 0.0


def test_batch2_cache_isolation_duplicate_workspace_and_bundle_creds(tmp_path):
    """Batch 2 回归：
    1) dirs/files/queue_guard 缓存在跨账户间彻底隔离（同 cid/同路径不串号）；
    2) 工作区创建/重命名拒绝重名；
    3) Emby Key 接口按工作区隔离；
    4) 迁移包保留 multi-account cookie_account_*.txt，脱敏导出不泄露 account_settings 密钥。
    """
    from unittest.mock import MagicMock
    from backend.api import files as files_api, files_ops
    from backend.core import migration_bundle
    from backend.pan115 import dirs as pan_dirs
    from backend.worker import queue_guard

    p1, p2, p3, p4 = _setup_tmp_db(tmp_path)
    with p1, p2, p3, p4:
        db.init()
        pan_mgr.reset_all_runtimes()
        pan_dirs.clear_dir_cache()
        files_api._clear_stat_cache()
        queue_guard._dir_cache.clear()

        with TestClient(app) as client:
            # 1) 创建工作区 & 重名校验
            r_b = client.post("/api/accounts", json={"name": "工作区Beta"}, headers=_authed_headers())
            assert r_b.status_code == 200
            aid2 = r_b.json()["account"]["id"]

            r_dup = client.post("/api/accounts", json={"name": "  工作区beta "}, headers=_authed_headers())
            assert r_dup.status_code == 400 and "已存在" in r_dup.json()["detail"]
            r_ren_dup = client.patch(f"/api/accounts/{aid2}", json={"name": "默认账户"}, headers=_authed_headers())
            assert r_ren_dup.status_code == 400 and "已存在" in r_ren_dup.json()["detail"]

            # 2) dirs._dir_cache / files._counts_cache / files_ops._name_cache / queue_guard._dir_cache 隔离
            with pan_mgr.account_scope(1):
                pan_dirs._dir_cache_put("/电影", 111)
                files_api._set_counts_cache(100, 1, 2, 3)
            with pan_mgr.account_scope(aid2):
                assert pan_dirs._dir_cache_get("/电影") == 0
                assert files_api._get_counts_cache(100) is None
                pan_dirs._dir_cache_put("/电影", 222)
            with pan_mgr.account_scope(1):
                assert pan_dirs._dir_cache_get("/电影") == 111

            mock_client = MagicMock()
            mock_client.fs_file_skim.side_effect = [
                {"state": True, "data": [{"file_name": "盘A目录"}]},
                {"state": True, "data": [{"file_name": "盘B目录"}]},
            ]
            with patch.object(pan, "_get_client", return_value=mock_client):
                with pan_mgr.account_scope(1):
                    assert files_ops._get_item_name_sync(500)["name"] == "盘A目录"
                with pan_mgr.account_scope(aid2):
                    assert files_ops._get_item_name_sync(500)["name"] == "盘B目录"
                assert mock_client.fs_file_skim.call_count == 2

            # 3) Emby key 按账户隔离 + 迁移包脱敏导出 / 多账户 Cookie 导出
            rk1 = client.post("/api/media/emby/key", json={"media_emby_api_key": "secret_k1"}, headers=_authed_headers(1))
            rk2 = client.post("/api/media/emby/key", json={"media_emby_api_key": "secret_k2"}, headers=_authed_headers(aid2))
            assert rk1.status_code == 200 and rk2.status_code == 200
            assert db.get_account_setting(1, "media_emby_api_key") == "secret_k1"
            assert db.get_account_setting(aid2, "media_emby_api_key") == "secret_k2"

            client.delete("/api/media/emby/key", headers=_authed_headers(aid2))
            assert db.get_account_setting(1, "media_emby_api_key") == "secret_k1"
            assert db.get_account_setting(aid2, "media_emby_api_key") == ""

            # 验证快照 exclude_credentials=True 时剥离 account_settings 秘密
            snap_no_cred = tmp_path / "snap_nocred.db"
            db.export_db_snapshot(snap_no_cred, exclude_credentials=True, slim_db=False)
            import sqlite3 as _sq
            with _sq.connect(snap_no_cred) as sconn:
                sconn.row_factory = _sq.Row
                keys = [r["key"] for r in sconn.execute("SELECT key FROM account_settings").fetchall()]
                assert "media_emby_api_key" not in keys

            # 验证多账户 cookie 文件进入 _credential_file_map
            cookies_dir = config.DATA_DIR / "cookies"
            cookies_dir.mkdir(parents=True, exist_ok=True)
            acc2_ck = cookies_dir / f"account_{aid2}.txt"
            acc2_ck.write_text("UID=acc2_uid;CID=2;SEID=2", encoding="utf-8")
            cmap = migration_bundle._credential_file_map()
            assert f"cookie_account_{aid2}.txt" in cmap


def test_wait_any_worker_allowed_multi_account():
    """多工作区门闸放行校验：单账户独占时不阻塞其余账户；全部独占时任一释放即唤醒。"""
    from backend.core import transfer_gate

    async def _run():
        transfer_gate.reset_for_tests()
        try:
            g1 = transfer_gate.for_account(1)
            g2 = transfer_gate.for_account(2)
            g1.get_worker_event().clear()
            # 账户 1 阻塞但账户 2 空闲：必须立即放行（零 AttributeError）
            await asyncio.wait_for(transfer_gate.wait_any_worker_allowed([1, 2]), timeout=1.0)

            # 两个账户均阻塞时挂起，一旦账户 2 释放即立刻唤醒
            g2.get_worker_event().clear()

            async def _release_2():
                await asyncio.sleep(0.05)
                g2.get_worker_event().set()

            rel_task = asyncio.create_task(_release_2())
            await asyncio.wait_for(transfer_gate.wait_any_worker_allowed([1, 2]), timeout=1.0)
            await rel_task
        finally:
            transfer_gate.reset_for_tests()

    asyncio.run(_run())


def test_workspace_lifecycle_writes_scoped_audit_logs(tmp_path):
    """工作区生命周期审计：创建/重命名/删除写入 module=account 的日志，
    归属被操作的工作区，且默认日志查询不会串到其他工作区，include_all 才能看到。"""
    p1, p2, p3, p4 = _setup_tmp_db(tmp_path)
    with p1, p2, p3, p4:
        db.init()
        pan_mgr.reset_all_runtimes()

        with TestClient(app) as client:
            res = client.post("/api/accounts", json={"name": "审计工作区"}, headers=_authed_headers())
            assert res.status_code == 200
            aid = res.json()["account"]["id"]

            row = db.query(
                "SELECT module, message, account_id FROM logs WHERE module='account' ORDER BY id DESC",
                one=True,
            )
            assert row is not None
            assert int(row["account_id"]) == aid
            assert "审计工作区" in row["message"]

            res_ren = client.patch(
                f"/api/accounts/{aid}", json={"name": "审计工作区2"}, headers=_authed_headers()
            )
            assert res_ren.status_code == 200
            ren = db.query(
                "SELECT message FROM logs WHERE module='account' AND message LIKE '%重命名%' ORDER BY id DESC",
                one=True,
            )
            assert ren is not None and "审计工作区2" in ren["message"]

            # 默认作用域（当前工作区 + 系统日志）看不到别的工作区审计
            scoped = client.get(
                "/api/logs", params={"module": "account", "size": 100}, headers=_authed_headers(1)
            ).json()
            assert all(int(it["account_id"]) in (0, 1) for it in scoped["items"])
            # 全部工作区作用域才能看到该工作区的审计记录
            all_scope = client.get(
                "/api/logs",
                params={"module": "account", "size": 100, "include_all": True},
                headers=_authed_headers(1),
            ).json()
            assert any(int(it["account_id"]) == aid for it in all_scope["items"])

            assert client.delete(f"/api/accounts/{aid}", headers=_authed_headers()).status_code == 200
            dele = db.query(
                "SELECT message, account_id FROM logs WHERE module='account' AND message LIKE '%已删除%' ORDER BY id DESC",
                one=True,
            )
            assert dele is not None
            assert int(dele["account_id"]) == aid
            assert "审计工作区2" in dele["message"]




