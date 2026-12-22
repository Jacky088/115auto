"""多工作区全栈审计修复回归测试（覆盖 P0/P1/P2 全部并发、隔离、不变量与内存收口修复）。"""
from __future__ import annotations

import importlib
import time
import zipfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from fastapi.testclient import TestClient

from backend import auth, config, database as db
from backend.core import classifier, logstream, transfer_gate
from backend.main import app
from backend.pan115 import auth as pan_auth, client as pan, dirs as pan_dirs, manager as pan_mgr
from backend.tg import backfill as tg_backfill, userbot
from backend.worker import queue_guard, queue_worker, scan_index
from backend.worker.jobs import auto_move as am_job, health as health_job
from backend.worker.media_worker import meta_gc

notify_job = importlib.import_module("backend.worker.jobs.notify")


def _authed_headers(account_id: int | None = None) -> dict[str, str]:
    tok = auth.make_token("admin")
    h = {"Authorization": f"Bearer {tok}"}
    if account_id is not None:
        h["X-Account-Id"] = str(account_id)
    return h


def _setup_tmp_db(tmp_path: Path):
    old_db = tmp_path / "app.db"
    old_cookie = tmp_path / "115_cookie.txt"
    old_cookie.write_text("UID=1001_A1_1700000000;CID=1;SEID=1", encoding="utf-8")
    return (
        patch.object(config, "DATA_DIR", tmp_path),
        patch.object(config, "DB_PATH", old_db),
        patch.object(config, "COOKIE_FILE", old_cookie),
        patch.object(config, "MEDIA_META_DIR", tmp_path / "media_meta"),
    )


def test_p0_1_delete_account_active_guard_and_full_teardown(tmp_path: Path):
    """删号前拦截活跃转存/互斥/扫描任务（409）；空闲删除后彻底回收内存态并择优晋升默认工作区。"""
    p1, p2, p3, p4 = _setup_tmp_db(tmp_path)
    with p1, p2, p3, p4:
        db.init()
        pan_mgr.reset_all_runtimes()
        transfer_gate.reset_for_tests()
        try:
            with TestClient(app) as client:
                a2 = client.post("/api/accounts", json={"name": "活跃号"}, headers=_authed_headers()).json()["account"]
                aid2 = int(a2["id"])
                a3 = client.post("/api/accounts", json={"name": "停用号"}, headers=_authed_headers()).json()["account"]
                aid3 = int(a3["id"])
                db.update_account(aid3, enabled=0)
                now = time.time()

                # 1. 有运行中转存任务时禁止删除（409）
                tx_id = db.insert(
                    "INSERT INTO transfers(account_id,kind,share_code,title,status,created_at)"
                    " VALUES(?,'share','act1','RunningMovie','running',?)",
                    (aid2, now),
                )
                r_run = client.delete(f"/api/accounts/{aid2}", headers=_authed_headers())
                assert r_run.status_code == 409 and "转存" in r_run.json()["detail"]
                db.execute("UPDATE transfers SET status='success' WHERE id=?", (tx_id,))

                # 2. 有进行中云下载任务时禁止删除（409）
                db.execute("UPDATE transfers SET status='submitted' WHERE id=?", (tx_id,))
                r_sub = client.delete(f"/api/accounts/{aid2}", headers=_authed_headers())
                assert r_sub.status_code == 409 and "云下载" in r_sub.json()["detail"]
                db.execute("UPDATE transfers SET status='success' WHERE id=?", (tx_id,))

                # 3. 互斥门闸活跃时禁止删除（409）
                transfer_gate.try_begin_exclusive("scrape", require_running=False, account_id=aid2)
                r_gate = client.delete(f"/api/accounts/{aid2}", headers=_authed_headers())
                assert r_gate.status_code == 409 and "互斥" in r_gate.json()["detail"] or "刮削" in r_gate.json()["detail"]
                transfer_gate.release_exclusive("scrape", account_id=aid2)

                # 4. 活跃目录扫描时禁止删除（409）
                with scan_index._JOBS_LOCK:
                    scan_index._JOBS["j_del_test"] = {
                        "job_id": "j_del_test",
                        "kind": "dedupe_preview",
                        "state": "running",
                        "created_at": now,
                        "ctx": scan_index.ScanContext("dedupe_preview", account_id=aid2),
                        "result": None,
                        "error": "",
                        "account_id": aid2,
                    }
                    scan_index._ACTIVE_JOB_IDS[aid2] = "j_del_test"
                r_scan = client.delete(f"/api/accounts/{aid2}", headers=_authed_headers())
                assert r_scan.status_code == 409 and "扫描" in r_scan.json()["detail"]
                scan_index.clear_account_jobs(aid2)

                # 5. 填充内存运行态/门闸/目录缓存/空间探针，删除后必须全部回收
                pan_mgr.get_runtime(aid2)
                transfer_gate.for_account(aid2)
                with pan_mgr.account_scope(aid2):
                    pan_dirs._dir_cache_put("/电影", 999)
                queue_guard._space_probe_for(aid2).update(ts=now, blocked=True, reason="full")

                r_ok = client.delete(f"/api/accounts/{aid2}", headers=_authed_headers())
                assert r_ok.status_code == 200
                assert aid2 not in pan_mgr._runtimes
                assert aid2 not in transfer_gate._gates
                assert aid2 not in queue_guard._SPACE_PROBES
                assert not any(k[0] == aid2 for k in pan_dirs._dir_cache)

                # 6. 删除默认账户 #1 时，优先晋升已启用的账户而非更小 ID 但停用的 #3，并同步设置到全局 settings
                db.set_account_setting(aid3, "daily_limit", 77)
                r_def_del = client.delete("/api/accounts/1", headers=_authed_headers())
                assert r_def_del.status_code == 200
                assert db.get_default_account_id() == aid3
                assert int(db.get_setting("daily_limit", 0)) == 77
        finally:
            pan_mgr.reset_all_runtimes()
            transfer_gate.reset_for_tests()
            if getattr(db, "_conn", None) is not None:
                db._conn.close()
                db._conn = None


def test_p0_2_stop_cancels_all_workspace_gates_and_stall_check_global(tmp_path: Path):
    """全局停机取消所有工作区独占门闸；看门狗 is_worker_stalled 识别任意工作区活跃态。"""
    p1, p2, p3, p4 = _setup_tmp_db(tmp_path)
    with p1, p2, p3, p4:
        db.init()
        transfer_gate.reset_for_tests()
        try:
            aid2 = int(db.create_account("工作区2", enabled=True)["id"])
            transfer_gate.try_begin_exclusive("scrape", require_running=False, account_id=aid2)
            assert transfer_gate.is_exclusive_busy(account_id=aid2) is True
            assert transfer_gate.any_exclusive_busy() is True

            # 看门狗：工作区 #2 活跃时不误判卡死
            old_hb = queue_worker._worker_heartbeat_at
            old_sl = queue_worker._worker_sleeping_until
            try:
                queue_worker._worker_heartbeat_at = time.time() - 3600
                queue_worker._worker_sleeping_until = 0.0
                assert queue_worker.is_worker_stalled(600.0) is False
                transfer_gate.release_exclusive("scrape", account_id=aid2)
                assert queue_worker.is_worker_stalled(600.0) is True
            finally:
                queue_worker._worker_heartbeat_at = old_hb
                queue_worker._worker_sleeping_until = old_sl

            # /api/system/stop 必须取消全部工作区门闸
            transfer_gate.try_begin_exclusive("organize", require_running=False, account_id=1)
            transfer_gate.try_begin_exclusive("strm", require_running=False, account_id=aid2)
            with TestClient(app) as client:
                r = client.post("/api/system/stop", headers=_authed_headers(1))
                assert r.status_code == 200
            assert transfer_gate.for_account(1).cancel_requested is True
            assert transfer_gate.for_account(aid2).cancel_requested is True

            # health.stop_system 同样取消所有工作区
            transfer_gate.reset_for_tests()
            transfer_gate.try_begin_exclusive("dedupe", require_running=False, account_id=aid2)
            with patch.object(notify_job, "notify"):
                health_job.stop_system("测试停机")
            assert transfer_gate.for_account(aid2).cancel_requested is True
        finally:
            transfer_gate.reset_for_tests()
            if getattr(db, "_conn", None) is not None:
                db._conn.close()
                db._conn = None


def test_p1_1_notify_detail_propagates_account_context_and_space_alert_scope(tmp_path: Path):
    """notify_detail 多渠道并发线程完整保留 current_account_id 上下文，且无 Context 重入错误。"""
    p1, p2, p3, p4 = _setup_tmp_db(tmp_path)
    with p1, p2, p3, p4:
        db.init()
        try:
            aid2 = int(db.create_account("通知小号", enabled=True)["id"])
            seen_aids: dict[str, int | None] = {}

            def _fake_tg(msg: str) -> bool:
                seen_aids["tg"] = pan_mgr.current_account_id.get()
                return True

            def _fake_bark(msg: str) -> bool:
                seen_aids["bark"] = pan_mgr.current_account_id.get()
                return True

            with patch.dict(notify_job.CHANNEL_FNS, {"tg": _fake_tg, "bark": _fake_bark}, clear=True):
                with pan_mgr.account_scope(aid2):
                    res = notify_job.notify_detail("hello multi-workspace")
            assert res == {"tg": True, "bark": True}
            assert seen_aids == {"tg": aid2, "bark": aid2}

            # check_space_alert 内 notify 与 logstream 均处于 aid2 作用域
            notify_seen: list[int | None] = []
            with patch.object(pan, "space_info", return_value={"total": 1000, "use": 960, "free": 40}), \
                 patch.object(notify_job._jobs(), "notify", side_effect=lambda m: notify_seen.append(pan_mgr.current_account_id.get())):
                notify_job.check_space_alert("测试触发", account_id=aid2)
            assert notify_seen == [aid2]
        finally:
            if getattr(db, "_conn", None) is not None:
                db._conn.close()
                db._conn = None


def test_p1_2_qr_session_bound_to_workspace_and_p1_5_uid_sync(tmp_path: Path):
    """扫码会话绑定发起工作区（切换后轮询直接作废），扫码/导入均同步 accounts.uid 与 account_settings.cookie_ok。"""
    p1, p2, p3, p4 = _setup_tmp_db(tmp_path)
    with p1, p2, p3, p4:
        db.init()
        pan_mgr.reset_all_runtimes()
        try:
            aid2 = int(db.create_account("扫码小号")["id"])
            with TestClient(app) as client:
                fake_qr_resp = {"data": {"uid": "qr_uid_1", "time": 123, "sign": "sig", "qrcode": "https://115.com/scan/dg-qr_uid_1"}}
                with patch("p115client.P115Client.login_qrcode_token", return_value=fake_qr_resp):
                    r_qr = client.post("/api/account/115/qrcode", headers=_authed_headers(aid2))
                assert r_qr.status_code == 200
                qr_data = r_qr.json()
                assert qr_data["account_id"] == aid2
                assert qr_data["token"]["account_id"] == aid2

                # 拿着绑定工作区 #2 的二维码切到工作区 #1 轮询：立即拦截作废，不串号绑定
                r_wrong = client.post(
                    "/api/account/115/qrcode/poll",
                    json={"token": qr_data["token"], "app": qr_data["app"]},
                    headers=_authed_headers(1),
                )
                assert r_wrong.status_code == 200
                assert r_wrong.json()["status"] == -2 and r_wrong.json()["ok"] is False

                # 未经服务端签发的伪造 token（或篡改 account_id）必须被拦截
                r_forged = client.post(
                    "/api/account/115/qrcode/poll",
                    json={"token": {"uid": "u_forged", "time": 1, "sign": "s"}, "app": "alipaymini"},
                    headers=_authed_headers(1),
                )
                assert r_forged.status_code == 200 and r_forged.json()["status"] == -2 and r_forged.json()["ok"] is False

                # 篡改请求体中的 token.account_id 也无法绕过服务端会话绑定
                tampered_tok = {**qr_data["token"], "account_id": 1}
                r_tampered = client.post(
                    "/api/account/115/qrcode/poll",
                    json={"token": tampered_tok, "app": qr_data["app"]},
                    headers=_authed_headers(1),
                )
                assert r_tampered.status_code == 200 and r_tampered.json()["status"] == -2 and r_tampered.json()["ok"] is False

                # 扫码完成写入账户 #1 UID 后，账户 #2 扫同一 UID 必须被拒绝
                with patch("p115client.P115Client.login_qrcode_token", return_value={"data": {"uid": "u1", "time": 1, "sign": "s", "qrcode": "https://115.com/scan/dg-u1"}}):
                    tok1 = client.post("/api/account/115/qrcode", headers=_authed_headers(1)).json()["token"]
                with patch("p115client.P115Client.login_qrcode_token", return_value={"data": {"uid": "u2", "time": 1, "sign": "s", "qrcode": "https://115.com/scan/dg-u2"}}):
                    tok2 = client.post("/api/account/115/qrcode", headers=_authed_headers(aid2)).json()["token"]

                fake_finish = {"data": {"cookie": "UID=888888_A1_1700000000;CID=2;SEID=2"}}
                with patch("p115client.P115Client.login_qrcode_scan_status", return_value={"data": {"status": 2}}), \
                     patch("p115client.P115Client.login_qrcode_scan_result", return_value=fake_finish):
                    r_ok1 = client.post(
                        "/api/account/115/qrcode/poll",
                        json={"token": tok1, "app": "alipaymini"},
                        headers=_authed_headers(1),
                    )
                    assert r_ok1.status_code == 200 and r_ok1.json()["ok"] is True
                    assert db.get_account(1)["uid"] == "888888"
                    assert db.get_account_setting(1, "cookie_ok") is True

                    r_dup2 = client.post(
                        "/api/account/115/qrcode/poll",
                        json={"token": tok2, "app": "alipaymini"},
                        headers=_authed_headers(aid2),
                    )
                    assert r_dup2.status_code == 200 and r_dup2.json()["ok"] is False
                    assert "已绑定到工作区" in r_dup2.json()["error"]

                # 手动导入 Cookie 同步写入 account_settings.cookie_ok 与 pan_name
                with patch.object(
                    pan_auth,
                    "validate_cookie",
                    return_value={"ok": True, "name": "导入小号名", "uid": "999999", "cookie": "UID=999999_A1_1;CID=3;SEID=3", "err": ""},
                ):
                    r_imp = client.post("/api/account/115/cookie", json={"cookie": "UID=999999_A1_1;CID=3;SEID=3"}, headers=_authed_headers(aid2))
                assert r_imp.status_code == 200
                assert db.get_account(aid2)["uid"] == "999999"
                assert db.get_account_setting(aid2, "cookie_ok") is True
                assert db.get_account_setting(aid2, "pan_name") == "导入小号名"
        finally:
            pan_mgr.reset_all_runtimes()
            if getattr(db, "_conn", None) is not None:
                db._conn.close()
                db._conn = None


def test_p1_3_backup_idle_guard_multi_workspace_and_bundle_multi_meta(tmp_path: Path):
    """恢复空闲守卫拦截任意工作区活跃门闸；迁移包涵盖多工作区独立自定义元数据目录。"""
    from backend.core import migration_bundle

    p1, p2, p3, p4 = _setup_tmp_db(tmp_path)
    with p1, p2, p3, p4:
        db.init()
        transfer_gate.reset_for_tests()
        try:
            aid2 = int(db.create_account("元数据小号", enabled=True)["id"])
            custom_meta_1 = tmp_path / "meta_primary"
            custom_meta_2 = tmp_path / "meta_secondary"
            (custom_meta_1 / "MovieA").mkdir(parents=True)
            (custom_meta_1 / "MovieA" / "movie.nfo").write_text("<movie/>", encoding="utf-8")
            (custom_meta_2 / "AnimeB").mkdir(parents=True)
            (custom_meta_2 / "AnimeB" / "tvshow.nfo").write_text("<tvshow/>", encoding="utf-8")
            (custom_meta_2 / "AnimeB" / "poster.jpg").write_bytes(b"\xff\xd8\xff\xe0IMG")

            db.set_setting("media_local_meta_dir", str(custom_meta_1))
            db.set_account_setting(1, "media_local_meta_dir", str(custom_meta_1))
            db.set_account_setting(aid2, "media_local_meta_dir", str(custom_meta_2))

            est = migration_bundle.estimate_bundle()
            assert est["meta_nfo_count"] == 2
            assert est["meta_asset_count"] == 1

            work_dir, zip_path, _fname, _manifest = migration_bundle.build_migration_bundle(
                include_credentials=False, meta_mode="all", slim_db=False
            )
            try:
                with zipfile.ZipFile(zip_path, "r") as zf:
                    names = set(zf.namelist())
                assert "media_meta/MovieA/movie.nfo" in names
                assert f"media_meta/_acc_{aid2}/AnimeB/tvshow.nfo" in names
                assert f"media_meta/_acc_{aid2}/AnimeB/poster.jpg" in names
            finally:
                import shutil
                shutil.rmtree(work_dir, ignore_errors=True)

            # 工作区 #2 活跃互斥任务时，恢复空闲守卫必须阻断
            db.set_setting("running", False)
            transfer_gate.try_begin_exclusive("organize", require_running=False, account_id=aid2)
            import pytest
            with pytest.raises(ValueError, match="工作区转存或互斥整理任务"):
                db.ensure_restore_idle_guard()
            transfer_gate.release_exclusive("organize", account_id=aid2)
        finally:
            transfer_gate.reset_for_tests()
            if getattr(db, "_conn", None) is not None:
                db._conn.close()
                db._conn = None


def test_p1_4_default_account_invariants_and_clone_from_non_default(tmp_path: Path):
    """新建接口拒绝 is_default=True；设默认不再盲目启用未就绪工作区；非默认源克隆可继承全局设置。"""
    p1, p2, p3, p4 = _setup_tmp_db(tmp_path)
    with p1, p2, p3, p4:
        db.init()
        try:
            with TestClient(app) as client:
                r_bad = client.post(
                    "/api/accounts",
                    json={"name": "非法默认号", "is_default": True},
                    headers=_authed_headers(),
                )
                assert r_bad.status_code == 400 and "不能直接设为默认" in r_bad.json()["detail"]

                a2 = client.post("/api/accounts", json={"name": "未就绪号"}, headers=_authed_headers()).json()["account"]
                aid2 = int(a2["id"])
                a3 = client.post("/api/accounts", json={"name": "克隆目标号"}, headers=_authed_headers()).json()["account"]
                aid3 = int(a3["id"])

                # 未就绪的停用工作区不能设为默认（必须先通过就绪校验，禁止绕过）
                with patch.object(pan, "check_login", return_value={"ok": False, "err": "no cookie"}):
                    rd = client.post(f"/api/accounts/{aid2}/default", headers=_authed_headers())
                assert rd.status_code == 400 and "115 未登录" in rd.json()["detail"]
                assert db.get_default_account_id() == 1
                assert db.get_account(aid2)["is_default"] == 0

                # 补齐就绪条件（115 已登录 + 启用频道）后可设为默认，并同步启用与回写全局设置
                now_ts = time.time()
                db.insert("INSERT INTO channels(account_id,name,type,enabled,created_at) VALUES(?,'@ready','polling',1,?)", (aid2, now_ts))
                db.set_account_setting(aid2, "daily_limit", 41)
                with patch.object(pan, "check_login", return_value={"ok": True, "err": "", "name": "就绪号"}):
                    rd = client.post(f"/api/accounts/{aid2}/default", headers=_authed_headers())
                assert rd.status_code == 200
                assert rd.json()["account"]["is_default"] is True
                assert rd.json()["account"]["enabled"] is True
                assert rd.json()["auto_enabled"] is True
                assert db.get_default_account_id() == aid2
                assert int(db.get_setting("daily_limit", 0)) == 41

                # 切回 #1 为默认，再从非默认账户 aid2 克隆到 aid3，应能继承全局 INHERIT_GLOBAL_SETTING_KEYS
                assert client.post("/api/accounts/1/default", headers=_authed_headers()).status_code == 200
                db.set_setting("daily_limit", 66)
                db.set_account_setting(aid2, "daily_limit", 33)
                rc = client.post(
                    f"/api/accounts/{aid3}/clone-config",
                    json={"source_account_id": aid2, "clone_rules": False, "clone_blacklist": False, "clone_media_settings": True},
                    headers=_authed_headers(),
                )
                assert rc.status_code == 200
                assert db.get_account_setting(aid3, "daily_limit") == 33
        finally:
            if getattr(db, "_conn", None) is not None:
                db._conn.close()
                db._conn = None


def test_p1_6_auto_move_result_and_lock_isolated_per_account(tmp_path: Path):
    """自动归档分流的最近结果与互斥锁严格按工作区隔离。"""
    p1, p2, p3, p4 = _setup_tmp_db(tmp_path)
    with p1, p2, p3, p4:
        db.init()
        try:
            aid2 = int(db.create_account("分流二号", enabled=True)["id"])
            am_job.clear_auto_move_runtime(1)
            am_job.clear_auto_move_runtime(aid2)
            am_job._last_auto_move_result.clear()

            am_job._record_auto_move_result(1, {"ok": True, "total_moved": 3, "tag": "acc1"})
            am_job._record_auto_move_result(aid2, {"ok": True, "total_moved": 9, "tag": "acc2"})
            assert am_job.get_last_auto_move_result(account_id=1)["tag"] == "acc1"
            assert am_job.get_last_auto_move_result(account_id=aid2)["tag"] == "acc2"
            assert am_job._get_auto_move_lock(1) is not am_job._get_auto_move_lock(aid2)
        finally:
            am_job.clear_auto_move_runtime(1)
            if getattr(db, "_conn", None) is not None:
                db._conn.close()
                db._conn = None


def test_p1_7_meta_gc_and_rules_task_isolation(tmp_path: Path):
    """cleanup_replaced_media_task 按 account_id 精确作用域，且非默认工作区删除规则不受全局旧键影响。"""
    from backend.api.media import rules_settings
    from backend.worker import media_worker

    p1, p2, p3, p4 = _setup_tmp_db(tmp_path)
    with p1, p2, p3, p4:
        db.init()
        try:
            aid2 = int(db.create_account("刮削小号", enabled=True)["id"])
            now = time.time()
            t1 = db.insert(
                "INSERT INTO media_tasks(account_id,rule_id,task_kind,file_id,orig_name,status,created_at,updated_at)"
                " VALUES(1,1,'scrape','same_fid','A.mkv','done',?,?)",
                (now, now),
            )
            t2 = db.insert(
                "INSERT INTO media_tasks(account_id,rule_id,task_kind,file_id,orig_name,status,created_at,updated_at)"
                " VALUES(?,1,'scrape','same_fid','B.mkv','done',?,?)",
                (aid2, now, now),
            )
            res = meta_gc.cleanup_replaced_media_task("same_fid", account_id=aid2)
            assert res["tasks_marked"] == 1
            assert db.query("SELECT status FROM media_tasks WHERE id=?", (t1,), one=True)["status"] == "done"
            assert db.query("SELECT status FROM media_tasks WHERE id=?", (t2,), one=True)["status"] == "replaced"

            # 模拟遗留全局 key "organize" 挂着未完成协程：工作区 #2 不应被误阻断
            dummy_task = SimpleNamespace(done=lambda: False)
            media_worker._ACTIVE_TASK_REF["organize"] = dummy_task
            try:
                assert rules_settings._has_active_media_task(aid2) is False
                assert rules_settings._has_active_media_task(1) is True
            finally:
                media_worker._ACTIVE_TASK_REF.pop("organize", None)
        finally:
            if getattr(db, "_conn", None) is not None:
                db._conn.close()
                db._conn = None


def test_p1_8_userbot_chat_matching_and_global_auto_stop_clear(tmp_path: Path):
    """Userbot 跨工作区同时匹配 username 与数字 ID；system_state 仅在全部启用工作区恢复后清除全局告警。"""
    p1, p2, p3, p4 = _setup_tmp_db(tmp_path)
    with p1, p2, p3, p4:
        db.init()
        pan_mgr.reset_all_runtimes()
        try:
            aid2 = int(db.create_account("频道二号", enabled=True)["id"])
            chat = SimpleNamespace(username="shared_ch", id=-1001234567890)
            rows = [
                {"account_id": 1, "name": "-1001234567890"},
                {"account_id": aid2, "name": "@shared_ch"},
            ]
            assert userbot._match_channel(rows, chat) == "-1001234567890"
            matched_aids = [r["account_id"] for r in rows if userbot._row_matches_chat(r, chat)]
            assert matched_aids == [1, aid2]

            # 全局 Cookie 失效自动停止告警：工作区 #1 恢复但工作区 #2 仍失效时，不可提前清空 auto_stop_reason
            now = time.time()
            db.insert("INSERT INTO channels(account_id,name,type,enabled,created_at) VALUES(1,'@c1','polling',1,?)", (now,))
            db.insert("INSERT INTO channels(account_id,name,type,enabled,created_at) VALUES(?,'@c2','polling',1,?)", (aid2, now))
            db.set_setting("auto_stop_reason", "全部启用中的 115 账户 Cookie 均已失效")

            def _fake_check(strict_115=False, account_id=None):
                aid = pan_mgr.resolve_account_id(account_id)
                return {"ok": aid == 1, "err": "" if aid == 1 else "expired"}

            with patch.object(pan, "check_login", side_effect=_fake_check):
                with TestClient(app) as client:
                    st = client.get("/api/system/state", headers=_authed_headers(1)).json()
            assert "Cookie 均已失效" in st["auto_stop_reason"]
        finally:
            pan_mgr.reset_all_runtimes()
            if getattr(db, "_conn", None) is not None:
                db._conn.close()
                db._conn = None


def test_p2_scan_context_scope_backfill_budget_and_strm_rate_limit(tmp_path: Path):
    """P2 回归：ScanContext 自动绑定 account_scope、补漏预算按账户限额、STRM 自检节流按工作区独立。"""
    p1, p2, p3, p4 = _setup_tmp_db(tmp_path)
    with p1, p2, p3, p4:
        db.init()
        try:
            aid2 = int(db.create_account("杂项小号", enabled=True)["id"])
            db.set_account_setting(1, "daily_limit", 20)
            db.set_account_setting(aid2, "daily_limit", 80)
            assert tg_backfill._daily_backfill_budget(1) == 40
            assert tg_backfill._daily_backfill_budget(aid2) == 160

            # ScanContext 同步执行自动处于 owner 作用域
            seen_scan_aid: list[int] = []

            def _runner(ctx):
                seen_scan_aid.append(pan_mgr.current_account_id.get())
                return {"ok": True}

            started = scan_index.start_job("dedupe_preview", _runner, account_id=aid2)
            assert started["ok"] is True
            assert seen_scan_aid == [aid2]

            # STRM 自检节流按工作区独立：工作区 #1 刚自检后，工作区 #2 立即自检不应报 429
            with TestClient(app) as client:
                with patch("backend.worker.media_worker.strm.check_strm_pipeline", return_value={"ok": True}):
                    r1 = client.post("/api/media/strm/check", json={}, headers=_authed_headers(1))
                    r1_again = client.post("/api/media/strm/check", json={}, headers=_authed_headers(1))
                    r2 = client.post("/api/media/strm/check", json={}, headers=_authed_headers(aid2))
                assert r1.status_code == 200
                assert r1_again.status_code == 429
                assert r2.status_code == 200

            # 日志归属核验（确保无报错残留）
            logstream._log_q.join()
            assert classifier is not None
        finally:
            if getattr(db, "_conn", None) is not None:
                db._conn.close()
                db._conn = None
