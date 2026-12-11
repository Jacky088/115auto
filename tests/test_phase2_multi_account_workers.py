"""Phase 2 单元测试：多 115 账户管道隔离、队列跳过冷却账户、STRM/OpenList 隔离与日志隔离。"""
from __future__ import annotations

import asyncio
import importlib
import time
from pathlib import Path
from unittest.mock import patch

from backend import config, database as db
from backend.core import classifier, filters, logstream, pipeline, subscribe, transfer_gate
from backend.pan115 import client as pan, manager as pan_mgr
from backend.worker import queue_worker
from backend.worker.media_worker import common as mw_common, strm as mw_strm


def _init_temp_db(tmp_path: Path):
    old_db = tmp_path / "app.db"
    old_cookie = tmp_path / "115_cookie.txt"
    old_cookie.write_text("UID=1;CID=1;SEID=1", encoding="utf-8")
    return patch.object(config, "DATA_DIR", tmp_path), \
        patch.object(config, "DB_PATH", old_db), \
        patch.object(config, "COOKIE_FILE", old_cookie)


def test_pipeline_and_rules_isolated_per_account(tmp_path: Path):
    """不同账户的频道、规则、黑名单、订阅、分流路由与去重完全隔离。"""
    p1, p2, p3 = _init_temp_db(tmp_path)
    with p1, p2, p3:
        importlib.reload(db)
        db.init()
        classifier.invalidate()
        filters.invalidate()
        subscribe.invalidate_cache()
        try:
            acc2 = db.create_account("小号B")
            aid2 = acc2["id"]
            db.execute("INSERT INTO channels(account_id,type,name,created_at) VALUES(1,'polling','ch_a',1)")
            db.execute("INSERT INTO channels(account_id,type,name,created_at) VALUES(?,'polling','ch_b',1)", (aid2,))
            db.execute(
                "INSERT INTO routes(account_id,category,target_dir,offline_dir) VALUES(?,?,?,?)",
                (aid2, "电影", "/小号电影", ""),
            )
            db.execute(
                "INSERT INTO rules(account_id,pattern,category,priority,enabled) VALUES(?,?,?,?,1)",
                (aid2, r"(1080p|电影)", "电影", 10),
            )
            # 在账户 1 加黑名单关键词「特定拦截词」，不应影响账户 2
            db.execute(
                "INSERT INTO blacklist(account_id,type,value,note,created_at) VALUES(1,'keyword','特定拦截词','',1)"
            )
            filters.invalidate()
            classifier.invalidate()

            msg = "特定拦截词 某电影 (2024) 1080p https://115.com/s/sw123456"
            r1 = pipeline.process_message("ch_a", 1, msg, account_id=1)
            assert r1["blocked"] is True
            assert db.query("SELECT count(*) c FROM transfers WHERE account_id=1", one=True)["c"] == 0

            # 账户 2 收到同一链接与文案：不被账户 1 黑名单拦截，且入队到 /小号电影
            r2 = pipeline.process_message("ch_b", 1, msg, account_id=aid2)
            assert r2["blocked"] is False
            assert r2["queued"] == 1
            t2 = db.query("SELECT * FROM transfers WHERE account_id=?", (aid2,), one=True)
            assert t2 and t2["target_dir"] == "/小号电影"

            # 账户 1 放行同一 share_code（换频道），不应因账户 2 已入队而判重复
            r1_ok = pipeline.process_message(
                "ch_a", 2, "某电影 (2024) 1080p https://115.com/s/sw123456", account_id=1
            )
            assert r1_ok["queued"] == 1
            assert r1_ok["duplicates"] == 0
        finally:
            if getattr(db, "_conn", None) is not None:
                db._conn.close()
                db._conn = None


def test_queue_worker_skips_cooling_account_and_picks_healthy_account(tmp_path: Path):
    """账户 #1 处于风控冷却期时，queue_worker 自动跳过 #1 并领取账户 #2 的排队任务。"""
    p1, p2, p3 = _init_temp_db(tmp_path)
    pan_mgr._runtimes.clear()
    transfer_gate.reset_for_tests()
    with p1, p2, p3:
        importlib.reload(db)
        db.init()
        try:
            acc2 = db.create_account("健康小号")
            aid2 = acc2["id"]
            now = time.time()
            db.execute(
                "INSERT INTO transfers(account_id,kind,share_code,share_url,title,target_dir,status,created_at) "
                "VALUES(1,'share','code_a','https://115.com/s/code_a','片A','/A','queued',?)",
                (now,),
            )
            db.execute(
                "INSERT INTO transfers(account_id,kind,share_code,share_url,title,target_dir,status,created_at) "
                "VALUES(?,'share','code_b','https://115.com/s/code_b','片B','/B','queued',?)",
                (aid2, now + 1),
            )

            pan.note_115_error("429 too many requests", account_id=1)
            assert pan.risk_cooldown_remaining(account_id=1) > 0
            assert pan.risk_cooldown_remaining(account_id=aid2) == 0

            nxt = queue_worker._fetch_next()
            assert nxt is not None
            assert int(nxt["account_id"]) == aid2
            assert nxt["share_code"] == "code_b"
        finally:
            pan_mgr.reset_all_runtimes()
            pan_mgr._runtimes.clear()
            transfer_gate.reset_for_tests()
            if getattr(db, "_conn", None) is not None:
                db._conn.close()
                db._conn = None


def test_strm_openlist_settings_and_logs_isolated_per_account(tmp_path: Path):
    """不同账户继承全局 OpenList 地址但独立挂载前缀与本地元数据目录，日志按 account_id 隔离。"""
    p1, p2, p3 = _init_temp_db(tmp_path)
    with p1, p2, p3, patch.object(config, "MEDIA_META_DIR", tmp_path / "media_meta"):
        importlib.reload(db)
        db.init()
        try:
            acc2 = db.create_account("动漫号")
            aid2 = acc2["id"]
            db.set_setting("media_strm_openlist_url", "https://openlist.example.com")
            db.set_account_setting(1, "media_strm_openlist_mount", "/d/115_a")
            db.set_account_setting(aid2, "media_strm_openlist_mount", "/d/115_b")

            s1 = mw_common.get_media_settings(account_id=1)
            s2 = mw_common.get_media_settings(account_id=aid2)

            assert s1["media_strm_openlist_url"] == "https://openlist.example.com"
            assert s2["media_strm_openlist_url"] == "https://openlist.example.com"
            assert s1["media_strm_openlist_mount"] == "/d/115_a"
            assert s2["media_strm_openlist_mount"] == "/d/115_b"
            assert Path(s2["media_local_meta_dir"]).name == f"acc_{aid2}"

            u1 = mw_strm.build_strm_url("/电影/Test (2024)/Test.mkv", s1)
            u2 = mw_strm.build_strm_url("/电影/Test (2024)/Test.mkv", s2)
            assert u1.startswith("https://openlist.example.com/d/115_a/")
            assert u2.startswith("https://openlist.example.com/d/115_b/")

            db.add_log("INFO", "test", "log_acc1", account_id=1)
            db.add_log("INFO", "test", "log_acc2", account_id=aid2)
            assert len(db.query("SELECT * FROM logs WHERE account_id=1 AND message='log_acc1'")) == 1
            assert len(db.query("SELECT * FROM logs WHERE account_id=? AND message='log_acc1'", (aid2,))) == 0
        finally:
            if getattr(db, "_conn", None) is not None:
                db._conn.close()
                db._conn = None


def test_auto_move_switch_isolated_per_workspace(tmp_path: Path):
    """定时自动归档分流总开关按工作区独立：新建工作区默认关闭，互不影响，调度只跑已开启的工作区。"""
    p1, p2, p3 = _init_temp_db(tmp_path)
    with p1, p2, p3:
        importlib.reload(db)
        db.init()
        try:
            from backend.api.manage import auto_move as am_api
            from backend.worker.jobs import auto_move as am_jobs

            aid2 = int(db.create_account("分流小号")["id"])
            # 新建工作区默认关闭，不受默认工作区或其他工作区影响
            assert bool(db.get_account_setting(aid2, "auto_move_enabled", False)) is False

            db.set_account_setting(1, "auto_move_enabled", True)
            assert bool(db.get_account_setting(1, "auto_move_enabled", False)) is True
            assert bool(db.get_account_setting(aid2, "auto_move_enabled", False)) is False
            assert am_jobs._enabled_scheduled_accounts() == [1]

            # 反向切换：只影响各自工作区，调度集合随之变化
            db.set_account_setting(1, "auto_move_enabled", False)
            db.set_account_setting(aid2, "auto_move_enabled", True)
            assert bool(db.get_account_setting(1, "auto_move_enabled", False)) is False
            assert am_jobs._enabled_scheduled_accounts() == [aid2]

            # 无启用规则时自动关闭只作用于当前工作区，并写系统级日志（带工作区名称）
            assert am_api.auto_disable_if_no_rules(aid2, "已无启用的整理规则") is True
            assert bool(db.get_account_setting(aid2, "auto_move_enabled", False)) is False
            logstream._log_q.join()
            rows = db.query(
                "SELECT account_id, message FROM logs WHERE module='auto_move' AND message LIKE '%自动关闭%'"
            )
            assert rows and all(int(r["account_id"]) == 0 for r in rows)
            assert any("分流小号" in r["message"] for r in rows)
        finally:
            if getattr(db, "_conn", None) is not None:
                db._conn.close()
                db._conn = None


def test_async_log_keeps_account_attribution(tmp_path: Path):
    """事件循环内产生的日志转交后台写线程后，仍归属于发起时的工作区，而非落到 account_id=0。"""
    p1, p2, p3 = _init_temp_db(tmp_path)
    with p1, p2, p3:
        importlib.reload(db)
        db.init()
        try:
            acc2 = db.create_account("异步日志号")
            aid2 = int(acc2["id"])

            async def _emit():
                with pan_mgr.account_scope(aid2):
                    logstream.info("test", "async_log_acc2")

            asyncio.run(_emit())
            logstream._log_q.join()

            rows = db.query("SELECT account_id FROM logs WHERE message='async_log_acc2'")
            assert len(rows) == 1
            assert int(rows[0]["account_id"]) == aid2
        finally:
            if getattr(db, "_conn", None) is not None:
                db._conn.close()
                db._conn = None
