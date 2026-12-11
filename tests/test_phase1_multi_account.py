"""Phase 1 单元测试：多 115 账户数据库迁移、运行时风控隔离、TransferGate 门闸隔离。"""
from __future__ import annotations

import importlib
import json
import sqlite3
from pathlib import Path
from unittest.mock import patch

from backend import config, database as db
from backend.core import transfer_gate
from backend.pan115 import client as pan, manager as pan_mgr


def test_legacy_single_account_db_migrates_losslessly(tmp_path: Path):
    """老库升级：自动备份 app.db，补齐 account_id 并把历史数据与 Cookie 归属到默认账户 #1。"""
    old_db = tmp_path / "app.db"
    old_cookie = tmp_path / "115_cookie.txt"
    old_cookie.write_text("UID=123;CID=456;SEID=789", encoding="utf-8")

    conn = sqlite3.connect(old_db)
    conn.executescript("""
        CREATE TABLE settings(key TEXT PRIMARY KEY, value TEXT);
        CREATE TABLE channels(id INTEGER PRIMARY KEY AUTOINCREMENT, type TEXT NOT NULL, name TEXT NOT NULL,
            enabled INTEGER NOT NULL DEFAULT 1, last_message_id INTEGER NOT NULL DEFAULT 0,
            last_fetch_at REAL, msg_count INTEGER NOT NULL DEFAULT 0, created_at REAL NOT NULL);
        CREATE TABLE rules(id INTEGER PRIMARY KEY AUTOINCREMENT, pattern TEXT NOT NULL, category TEXT NOT NULL,
            priority INTEGER NOT NULL DEFAULT 100, enabled INTEGER NOT NULL DEFAULT 1);
        CREATE TABLE routes(category TEXT PRIMARY KEY, target_dir TEXT NOT NULL);
        CREATE TABLE blacklist(id INTEGER PRIMARY KEY AUTOINCREMENT, type TEXT NOT NULL, value TEXT NOT NULL,
            note TEXT DEFAULT '', created_at REAL NOT NULL, UNIQUE(type, value));
        CREATE TABLE blacklist_hits(id INTEGER PRIMARY KEY AUTOINCREMENT, channel TEXT, message_id INTEGER,
            text TEXT, share_code TEXT, rule_type TEXT, rule_value TEXT, stage TEXT, created_at REAL NOT NULL);
        CREATE TABLE subscriptions(id INTEGER PRIMARY KEY AUTOINCREMENT, keyword TEXT NOT NULL UNIQUE,
            note TEXT DEFAULT '', enabled INTEGER NOT NULL DEFAULT 1, last_ep TEXT DEFAULT '',
            last_title TEXT DEFAULT '', last_match_at REAL, created_at REAL NOT NULL);
        CREATE TABLE messages(channel TEXT NOT NULL, message_id INTEGER NOT NULL, text TEXT,
            processed_at REAL NOT NULL, PRIMARY KEY(channel, message_id));
        CREATE TABLE transfers(id INTEGER PRIMARY KEY AUTOINCREMENT, share_code TEXT NOT NULL,
            receive_code TEXT DEFAULT '', share_url TEXT DEFAULT '', title TEXT DEFAULT '',
            channel TEXT DEFAULT '', message_id INTEGER DEFAULT 0, category TEXT DEFAULT '',
            target_dir TEXT DEFAULT '', size INTEGER DEFAULT 0, file_count INTEGER DEFAULT 0,
            status TEXT NOT NULL DEFAULT 'queued', error TEXT DEFAULT '', attempts INTEGER NOT NULL DEFAULT 0,
            next_retry_at REAL, created_at REAL NOT NULL, finished_at REAL);
        CREATE TABLE daily_quota(day TEXT PRIMARY KEY, count INTEGER NOT NULL DEFAULT 0);
        CREATE TABLE logs(id INTEGER PRIMARY KEY AUTOINCREMENT, level TEXT, module TEXT, message TEXT, created_at REAL NOT NULL);
        CREATE TABLE organized_records(id INTEGER PRIMARY KEY AUTOINCREMENT, task_id INTEGER DEFAULT 0,
            file_id TEXT DEFAULT '', parent_cid TEXT DEFAULT '', sha1 TEXT DEFAULT '', size INTEGER DEFAULT 0,
            orig_path TEXT DEFAULT '', orig_name TEXT DEFAULT '', dest_cid TEXT DEFAULT '',
            dest_path TEXT DEFAULT '', dest_name TEXT DEFAULT '', action TEXT DEFAULT '',
            tmdb_id INTEGER, batch_id TEXT DEFAULT '', undone INTEGER NOT NULL DEFAULT 0, created_at REAL NOT NULL);
        CREATE TABLE media_rules(id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT DEFAULT '',
            source_dir TEXT NOT NULL, target_dir TEXT NOT NULL DEFAULT '', media_type TEXT NOT NULL DEFAULT 'auto',
            organize_enabled INTEGER NOT NULL DEFAULT 1, scrape_enabled INTEGER NOT NULL DEFAULT 1,
            enabled INTEGER NOT NULL DEFAULT 1, created_at REAL NOT NULL, last_run_at REAL, last_count INTEGER NOT NULL DEFAULT 0);
        CREATE TABLE media_tasks(id INTEGER PRIMARY KEY AUTOINCREMENT, task_kind TEXT NOT NULL DEFAULT 'scrape',
            rule_id INTEGER NOT NULL DEFAULT 0, media_type TEXT DEFAULT '', source_dir TEXT DEFAULT '',
            source_cid TEXT DEFAULT '', file_id TEXT DEFAULT '', orig_name TEXT DEFAULT '', orig_path TEXT DEFAULT '',
            parsed_json TEXT DEFAULT '{}', target_path TEXT DEFAULT '', target_name TEXT DEFAULT '',
            status TEXT NOT NULL DEFAULT 'queued', confidence REAL NOT NULL DEFAULT 0, candidates_json TEXT DEFAULT '[]',
            selected_tmdb_id INTEGER, selected_kind TEXT DEFAULT '', selected_title TEXT DEFAULT '',
            selected_year TEXT DEFAULT '', selected_poster TEXT DEFAULT '', select_source TEXT DEFAULT '',
            tg_chat_id TEXT DEFAULT '', tg_message_id INTEGER DEFAULT 0, tg_batch_id TEXT DEFAULT '',
            local_meta_dir TEXT DEFAULT '', error TEXT DEFAULT '', attempts INTEGER NOT NULL DEFAULT 0,
            batch_id TEXT DEFAULT '', created_at REAL NOT NULL, updated_at REAL NOT NULL, finished_at REAL);
        CREATE TABLE media_strm_logs(id INTEGER PRIMARY KEY AUTOINCREMENT, action TEXT NOT NULL DEFAULT 'generate',
            title TEXT DEFAULT '', strm_path TEXT DEFAULT '', strm_url TEXT DEFAULT '', emby_status TEXT DEFAULT '',
            detail TEXT DEFAULT '', created_at REAL NOT NULL);
        CREATE TABLE dedupe_rules(id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT DEFAULT '',
            source_dir TEXT NOT NULL, include_subdirs INTEGER NOT NULL DEFAULT 1, min_size_mb INTEGER NOT NULL DEFAULT 0,
            enabled INTEGER NOT NULL DEFAULT 1, created_at REAL NOT NULL, last_run_at REAL, last_deleted_count INTEGER NOT NULL DEFAULT 0);
        CREATE TABLE dedupe_records(id INTEGER PRIMARY KEY AUTOINCREMENT, batch_id TEXT DEFAULT '',
            rule_id INTEGER NOT NULL DEFAULT 0, file_id TEXT DEFAULT '', file_name TEXT DEFAULT '',
            file_path TEXT DEFAULT '', sha1 TEXT DEFAULT '', size INTEGER DEFAULT 0,
            status TEXT NOT NULL DEFAULT 'deleted', note TEXT DEFAULT '', created_at REAL NOT NULL);
        CREATE TABLE scan_dirs(cid INTEGER PRIMARY KEY, path TEXT DEFAULT '', entry_count INTEGER NOT NULL DEFAULT 0,
            last_scan_at REAL, last_full_at REAL, dirty INTEGER NOT NULL DEFAULT 0);
        CREATE TABLE scan_entries(cid INTEGER NOT NULL, file_id TEXT NOT NULL, name TEXT NOT NULL DEFAULT '',
            is_dir INTEGER NOT NULL DEFAULT 0, size INTEGER NOT NULL DEFAULT 0, sha1 TEXT NOT NULL DEFAULT '',
            parent_cid TEXT NOT NULL DEFAULT '', path TEXT NOT NULL DEFAULT '', uptime REAL NOT NULL DEFAULT 0,
            seen_at REAL NOT NULL DEFAULT 0, gone_at REAL, PRIMARY KEY(cid, file_id));
    """)
    conn.execute("INSERT INTO settings VALUES('unclassified_action', ?)", (json.dumps("/未分类"),))
    conn.execute("INSERT INTO settings VALUES('media_strm_openlist_mount', ?)", (json.dumps("/d/115_main"),))
    conn.execute("INSERT INTO settings VALUES('cookie_ok', 'true')")
    conn.execute("INSERT INTO settings VALUES('auto_move_enabled', 'true')")
    conn.execute("INSERT INTO channels(type,name,created_at) VALUES('polling','ch_a',1)")
    conn.execute("INSERT INTO routes(category,target_dir) VALUES('电影','/电影')")
    conn.execute("INSERT INTO subscriptions(keyword,created_at) VALUES('庆余年',1)")
    conn.execute("INSERT INTO messages(channel,message_id,text,processed_at) VALUES('ch_a',101,'hi',1)")
    conn.execute("INSERT INTO daily_quota(day,count) VALUES('2026-12-03',7)")
    conn.execute("INSERT INTO scan_dirs(cid,path) VALUES(10,'/电影')")
    conn.execute("INSERT INTO scan_entries(cid,file_id,name) VALUES(10,'f1','a.mkv')")
    conn.commit()
    conn.close()

    with patch.object(config, "DATA_DIR", tmp_path), \
         patch.object(config, "DB_PATH", old_db), \
         patch.object(config, "COOKIE_FILE", old_cookie):
        importlib.reload(db)
        db.init()
        try:
            bak = tmp_path / "app.db.pre_multi_account.bak"
            assert bak.exists(), "迁移前应自动生成 app.db.pre_multi_account.bak 冷备份"

            accounts = db.list_accounts()
            assert len(accounts) == 1
            assert accounts[0]["id"] == 1
            assert accounts[0]["is_default"] == 1
            assert accounts[0]["cookie_file"] == str(old_cookie)
            assert accounts[0]["cookie_ok"] == 1

            assert db.get_account_setting(1, "unclassified_action") == "/未分类"
            assert db.get_account_setting(1, "media_strm_openlist_mount") == "/d/115_main"
            # 历史全局自动分流开关回填到默认工作区，升级后行为保持不变
            assert db.get_account_setting(1, "auto_move_enabled") is True

            route = db.query("SELECT * FROM routes WHERE account_id=1 AND category='电影'", one=True)
            assert route and route["target_dir"] == "/电影"
            quota = db.query("SELECT * FROM daily_quota WHERE account_id=1 AND day='2026-12-03'", one=True)
            assert quota and quota["count"] == 7

            # 新增 2 号账户后，同名分类路由/同名订阅/同频道消息均可独立存在不冲突
            acc2 = db.create_account("备用号")
            aid2 = acc2["id"]
            assert aid2 == 2
            # 新建工作区不继承默认工作区的自动分流开关，默认关闭
            assert db.get_account_setting(aid2, "auto_move_enabled") is False
            db.execute("INSERT INTO routes(account_id,category,target_dir,offline_dir) VALUES(?,?,?,?)",
                       (aid2, "电影", "/备用电影", ""))
            db.execute("INSERT INTO subscriptions(account_id,keyword,created_at) VALUES(?,?,?)",
                       (aid2, "庆余年", 2.0))
            db.execute("INSERT INTO messages(account_id,channel,message_id,text,processed_at) VALUES(?,?,?,?,?)",
                       (aid2, "ch_a", 101, "hi", 2.0))
            assert len(db.query("SELECT * FROM routes WHERE category='电影'")) == 2
        finally:
            if getattr(db, "_conn", None) is not None:
                db._conn.close()
                db._conn = None


def test_pan115_runtime_risk_and_cookie_isolated_per_account(tmp_path: Path):
    """账户 #1 触发风控冷却时，账户 #2 的 pace_factor 与冷却时间完全不受影响。"""
    pan_mgr._runtimes.clear()
    with patch.object(config, "DATA_DIR", tmp_path), \
         patch.object(config, "COOKIE_FILE", tmp_path / "115_cookie.txt"):
        p1 = pan_mgr.get_cookie_path(1)
        p2 = pan_mgr.get_cookie_path(2)
        assert p1 != p2
        assert p1.name == "115_cookie.txt"
        assert p2.name == "account_2.txt"

        pan.note_115_error("操作频繁，请稍后再试", account_id=1)
        pan.note_115_error("429 too many requests", account_id=1)
        assert pan.pace_factor(account_id=1) > 1
        assert pan.risk_cooldown_remaining(account_id=1) > 0

        # 账户 #2 仍保持标准节奏、零冷却
        assert pan.pace_factor(account_id=2) == 1
        assert pan.risk_cooldown_remaining(account_id=2) == 0
        assert pan.risk_status(account_id=2)["cooling"] is False

        pan_mgr.reset_all_runtimes()
        pan_mgr._runtimes.clear()


def test_transfer_gate_isolated_per_account():
    """账户 #1 处于独占刮削时，账户 #2 门闸仍可独立申请整理且互不阻塞。"""
    transfer_gate.reset_for_tests()
    try:
        ok1, err1 = transfer_gate.try_begin_exclusive("scrape", require_running=False, account_id=1)
        assert ok1 is True and err1 == ""
        assert transfer_gate.is_exclusive_busy(account_id=1) is True
        assert transfer_gate.is_exclusive_busy(account_id=2) is False

        # 账户 #1 同账户内互斥生效
        ok1_dup, _ = transfer_gate.try_begin_exclusive("organize", require_running=False, account_id=1)
        assert ok1_dup is False

        # 账户 #2 不受账户 #1 影响，可以并线申请自己的独占门闸
        ok2, err2 = transfer_gate.try_begin_exclusive("organize", require_running=False, account_id=2)
        assert ok2 is True and err2 == ""
        assert transfer_gate.get_active_mode(account_id=1) == "scrape"
        assert transfer_gate.get_active_mode(account_id=2) == "organize"

        transfer_gate.release_exclusive("scrape", account_id=1)
        assert transfer_gate.is_exclusive_busy(account_id=1) is False
        assert transfer_gate.is_exclusive_busy(account_id=2) is True
    finally:
        transfer_gate.reset_for_tests()


def test_migrate_keeps_same_share_code_across_accounts(tmp_path: Path):
    """启动迁移去重按 (account_id, share_code) 分组，不跨账户误删不同工作区的同分享码活动任务。"""
    import sqlite3
    from backend.db.migrate import _migrate
    from backend.db.schema import SCHEMA

    db_file = tmp_path / "mig_test.db"
    conn = sqlite3.connect(str(db_file))
    conn.row_factory = sqlite3.Row
    try:
        conn.executescript(SCHEMA)
        conn.execute("DROP INDEX IF EXISTS idx_transfers_active_code")
        conn.execute("DROP INDEX IF EXISTS idx_transfers_acc_active_code")
        conn.execute("INSERT INTO transfers(id,account_id,share_code,status,priority,created_at) VALUES(1,1,'SH1','queued',10,1)")
        conn.execute("INSERT INTO transfers(id,account_id,share_code,status,priority,created_at) VALUES(2,1,'SH1','queued',1,2)")
        conn.execute("INSERT INTO transfers(id,account_id,share_code,status,priority,created_at) VALUES(3,2,'SH1','queued',5,3)")
        conn.commit()
        _migrate(conn)
        conn.commit()
        rows = conn.execute("SELECT id, account_id, share_code FROM transfers ORDER BY id").fetchall()
        assert [(r["id"], r["account_id"], r["share_code"]) for r in rows] == [(1, 1, "SH1"), (3, 2, "SH1")]
    finally:
        conn.close()
