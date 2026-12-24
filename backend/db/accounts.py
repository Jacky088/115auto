"""多 115 账户数据层：Schema 幂等迁移、账户 CRUD 与账户级配置读写。"""
from __future__ import annotations

import json
import shutil
import sqlite3
import time
from pathlib import Path
from typing import Any

from .. import config

# 仅加列即可的账户隔离表（原有主键为自增 id，无跨账号冲突的 UNIQUE 约束）
_SIMPLE_ADD_ACCOUNT_TABLES = (
    ("channels", "INTEGER NOT NULL DEFAULT 1"),
    ("rules", "INTEGER NOT NULL DEFAULT 1"),
    ("blacklist_hits", "INTEGER NOT NULL DEFAULT 1"),
    ("transfers", "INTEGER NOT NULL DEFAULT 1"),
    ("logs", "INTEGER NOT NULL DEFAULT 0"),
    ("auto_move_rules", "INTEGER NOT NULL DEFAULT 1"),
    ("media_rules", "INTEGER NOT NULL DEFAULT 1"),
    ("media_tasks", "INTEGER NOT NULL DEFAULT 1"),
    ("organized_records", "INTEGER NOT NULL DEFAULT 1"),
    ("media_strm_logs", "INTEGER NOT NULL DEFAULT 1"),
    ("dedupe_rules", "INTEGER NOT NULL DEFAULT 1"),
    ("dedupe_records", "INTEGER NOT NULL DEFAULT 1"),
)

# 删除账户时必须同事务级联清理的全部业务表（避免孤儿数据被全局/批量接口误读）
_ACCOUNT_SCOPED_TABLES = (
    "channels",
    "rules",
    "blacklist_hits",
    "transfers",
    "logs",
    "auto_move_rules",
    "media_rules",
    "media_tasks",
    "organized_records",
    "media_strm_logs",
    "media_strm_index",
    "dedupe_rules",
    "dedupe_records",
    "routes",
    "blacklist",
    "subscriptions",
    "messages",
    "daily_quota",
    "scan_dirs",
    "scan_entries",
)

# 属于账户工作区独立配置（未设置时部分键可回退全局 settings）
ACCOUNT_SETTING_KEYS = frozenset({
    "enable_share_transfer",
    "enable_offline_download",
    "daily_limit",
    "min_size_gb",
    "offline_min_valid_mb",
    "unclassified_action",
    "cookie_ok",
    "media_strm_enabled",
    "media_strm_auto_on_scrape",
    "media_strm_mode",
    "media_strm_gateway_url",
    "media_strm_gateway_allow_loopback",
    "media_strm_link_channel",
    "media_strm_cache_ttl_min",
    "media_strm_cookie_app",
    "media_strm_sync_subtitles",
    "media_strm_openlist_url",
    "media_strm_openlist_mount",
    "media_strm_pan_root",
    "media_strm_acl_mode",
    "media_strm_acl_block_empty_ua",
    "media_strm_acl_preset_downloaders",
    "media_strm_acl_preset_browsers",
    "media_strm_acl_preset_probes",
    "media_strm_acl_selected_presets",
    "media_strm_acl_rules",
    "media_strm_emby_local_prefix",
    "media_strm_emby_container_prefix",
    "media_openlist_storage_id",
    "media_openlist_fs_mount",
    "media_local_meta_dir",
    "media_emby_url",
    "media_emby_api_key",
    "media_emby_auto_refresh",
    "space_blocked",
    "space_blocked_reason",
    "space_alert_level",
    "space_alert_at",
    "auto_move_enabled",
})

# 允许新账号在未单独覆盖时回退读取全局 settings 的服务级配置
INHERIT_GLOBAL_SETTING_KEYS = frozenset({
    "enable_share_transfer",
    "enable_offline_download",
    "daily_limit",
    "min_size_gb",
    "offline_min_valid_mb",
    "unclassified_action",
    "media_strm_openlist_url",
    "media_strm_gateway_url",
    "media_emby_url",
    "media_emby_api_key",
})


def _db():
    from .. import database as db
    return db


def _table_cols(conn: sqlite3.Connection, table: str) -> set[str]:
    return {r["name"] for r in conn.execute(f"PRAGMA table_info({table})")}


def _backup_before_multi_account_migration() -> None:
    """结构迁移前自动保留一份冷备份，确保极端异常时可零损回滚。"""
    db_path = Path(config.DB_PATH)
    if not db_path.exists():
        return
    bak = db_path.with_name(f"{db_path.name}.pre_multi_account.bak")
    if not bak.exists():
        try:
            shutil.copy2(db_path, bak)
        except OSError:
            pass


def _rebuild_table(
    conn: sqlite3.Connection,
    table: str,
    new_ddl: str,
    copy_sql: str,
    post_sql: tuple[str, ...] = (),
) -> None:
    """在事务中安全重建表以更新复合主键/唯一约束，保持全部既有行不丢失。"""
    tmp = f"{table}__multi_new"
    conn.execute(f"DROP TABLE IF EXISTS {tmp}")
    conn.execute(new_ddl.replace(f"CREATE TABLE {table}(", f"CREATE TABLE {tmp}(", 1))
    conn.execute(copy_sql.format(tmp=tmp, src=table))
    conn.execute(f"DROP TABLE {table}")
    conn.execute(f"ALTER TABLE {tmp} RENAME TO {table}")
    for stmt in post_sql:
        conn.execute(stmt)


def _needs_rebuild(conn: sqlite3.Connection) -> bool:
    for tbl in ("routes", "blacklist", "subscriptions", "messages", "daily_quota", "scan_dirs", "scan_entries"):
        if "account_id" not in _table_cols(conn, tbl):
            return True
    return False


def migrate_multi_account(conn: sqlite3.Connection, warnings: list[str] | None = None) -> None:
    """将单账号老库幂等升级为多 115 账户结构，并把原有配置与 Cookie 归属到 1 号默认账户。"""
    conn.execute("""
        CREATE TABLE IF NOT EXISTS accounts(
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL DEFAULT '默认账户',
            uid TEXT NOT NULL DEFAULT '',
            cookie_file TEXT NOT NULL DEFAULT '',
            enabled INTEGER NOT NULL DEFAULT 1,
            is_default INTEGER NOT NULL DEFAULT 0,
            priority INTEGER NOT NULL DEFAULT 100,
            cookie_ok INTEGER,
            space_total INTEGER NOT NULL DEFAULT 0,
            space_used INTEGER NOT NULL DEFAULT 0,
            created_at REAL NOT NULL DEFAULT 0
        )
    """)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS account_settings(
            account_id INTEGER NOT NULL,
            key TEXT NOT NULL,
            value TEXT,
            PRIMARY KEY(account_id, key)
        )
    """)

    need_backup = _needs_rebuild(conn) or any(
        "account_id" not in _table_cols(conn, tbl) for tbl, _ in _SIMPLE_ADD_ACCOUNT_TABLES
    )
    if need_backup:
        _backup_before_multi_account_migration()

    for tbl, col_def in _SIMPLE_ADD_ACCOUNT_TABLES:
        cols = _table_cols(conn, tbl)
        if "account_id" not in cols:
            conn.execute(f"ALTER TABLE {tbl} ADD COLUMN account_id {col_def}")

    # 复合主键/唯一约束表重建（仅在缺 account_id 时执行一次）
    if "account_id" not in _table_cols(conn, "routes"):
        _rebuild_table(
            conn,
            "routes",
            "CREATE TABLE routes("
            "account_id INTEGER NOT NULL DEFAULT 1,"
            "category TEXT NOT NULL,"
            "target_dir TEXT NOT NULL,"
            "offline_dir TEXT NOT NULL DEFAULT '',"
            "PRIMARY KEY(account_id, category))",
            "INSERT INTO {tmp}(account_id,category,target_dir,offline_dir) "
            "SELECT 1,category,target_dir,COALESCE(offline_dir,'') FROM {src}",
        )

    if "account_id" not in _table_cols(conn, "blacklist"):
        _rebuild_table(
            conn,
            "blacklist",
            "CREATE TABLE blacklist("
            "id INTEGER PRIMARY KEY AUTOINCREMENT,"
            "account_id INTEGER NOT NULL DEFAULT 1,"
            "type TEXT NOT NULL,"
            "value TEXT NOT NULL,"
            "note TEXT DEFAULT '',"
            "created_at REAL NOT NULL,"
            "UNIQUE(account_id, type, value))",
            "INSERT INTO {tmp}(id,account_id,type,value,note,created_at) "
            "SELECT id,1,type,value,COALESCE(note,''),created_at FROM {src}",
        )

    if "account_id" not in _table_cols(conn, "subscriptions"):
        _rebuild_table(
            conn,
            "subscriptions",
            "CREATE TABLE subscriptions("
            "id INTEGER PRIMARY KEY AUTOINCREMENT,"
            "account_id INTEGER NOT NULL DEFAULT 1,"
            "keyword TEXT NOT NULL,"
            "note TEXT DEFAULT '',"
            "enabled INTEGER NOT NULL DEFAULT 1,"
            "aliases TEXT DEFAULT '',"
            "exclude_keywords TEXT DEFAULT '',"
            "tmdb_id INTEGER,"
            "kind TEXT DEFAULT '',"
            "last_ep TEXT DEFAULT '',"
            "last_season INTEGER,"
            "last_episode INTEGER,"
            "last_title TEXT DEFAULT '',"
            "last_match_at REAL,"
            "min_quality TEXT DEFAULT '',"
            "auto_disable_movie INTEGER NOT NULL DEFAULT 1,"
            "created_at REAL NOT NULL,"
            "UNIQUE(account_id, keyword))",
            "INSERT INTO {tmp}(id,account_id,keyword,note,enabled,aliases,exclude_keywords,"
            "tmdb_id,kind,last_ep,last_season,last_episode,last_title,last_match_at,"
            "min_quality,auto_disable_movie,created_at) "
            "SELECT id,1,keyword,COALESCE(note,''),enabled,COALESCE(aliases,''),"
            "COALESCE(exclude_keywords,''),tmdb_id,COALESCE(kind,''),COALESCE(last_ep,''),"
            "last_season,last_episode,COALESCE(last_title,''),last_match_at,"
            "COALESCE(min_quality,''),COALESCE(auto_disable_movie,1),created_at FROM {src}",
        )

    if "account_id" not in _table_cols(conn, "messages"):
        _rebuild_table(
            conn,
            "messages",
            "CREATE TABLE messages("
            "account_id INTEGER NOT NULL DEFAULT 1,"
            "channel TEXT NOT NULL,"
            "message_id INTEGER NOT NULL,"
            "text TEXT,"
            "processed_at REAL NOT NULL,"
            "PRIMARY KEY(account_id, channel, message_id))",
            "INSERT INTO {tmp}(account_id,channel,message_id,text,processed_at) "
            "SELECT 1,channel,message_id,text,processed_at FROM {src}",
        )

    if "account_id" not in _table_cols(conn, "daily_quota"):
        _rebuild_table(
            conn,
            "daily_quota",
            "CREATE TABLE daily_quota("
            "account_id INTEGER NOT NULL DEFAULT 1,"
            "day TEXT NOT NULL,"
            "count INTEGER NOT NULL DEFAULT 0,"
            "PRIMARY KEY(account_id, day))",
            "INSERT INTO {tmp}(account_id,day,count) SELECT 1,day,count FROM {src}",
        )

    if "account_id" not in _table_cols(conn, "scan_dirs"):
        _rebuild_table(
            conn,
            "scan_dirs",
            "CREATE TABLE scan_dirs("
            "account_id INTEGER NOT NULL DEFAULT 1,"
            "cid INTEGER NOT NULL,"
            "path TEXT DEFAULT '',"
            "entry_count INTEGER NOT NULL DEFAULT 0,"
            "last_scan_at REAL,"
            "last_full_at REAL,"
            "dirty INTEGER NOT NULL DEFAULT 0,"
            "PRIMARY KEY(account_id, cid))",
            "INSERT INTO {tmp}(account_id,cid,path,entry_count,last_scan_at,last_full_at,dirty) "
            "SELECT 1,cid,COALESCE(path,''),entry_count,last_scan_at,last_full_at,dirty FROM {src}",
        )

    if "account_id" not in _table_cols(conn, "scan_entries"):
        _rebuild_table(
            conn,
            "scan_entries",
            "CREATE TABLE scan_entries("
            "account_id INTEGER NOT NULL DEFAULT 1,"
            "cid INTEGER NOT NULL,"
            "file_id TEXT NOT NULL,"
            "name TEXT NOT NULL DEFAULT '',"
            "is_dir INTEGER NOT NULL DEFAULT 0,"
            "size INTEGER NOT NULL DEFAULT 0,"
            "sha1 TEXT NOT NULL DEFAULT '',"
            "parent_cid TEXT NOT NULL DEFAULT '',"
            "path TEXT NOT NULL DEFAULT '',"
            "uptime REAL NOT NULL DEFAULT 0,"
            "seen_at REAL NOT NULL DEFAULT 0,"
            "gone_at REAL,"
            "PRIMARY KEY(account_id, cid, file_id))",
            "INSERT INTO {tmp}(account_id,cid,file_id,name,is_dir,size,sha1,parent_cid,path,"
            "uptime,seen_at,gone_at) "
            "SELECT 1,cid,file_id,name,is_dir,size,sha1,parent_cid,path,uptime,seen_at,gone_at FROM {src}",
            post_sql=(
                "CREATE INDEX IF NOT EXISTS idx_scan_entries_file ON scan_entries(account_id, file_id)",
                "CREATE INDEX IF NOT EXISTS idx_scan_entries_uptime ON scan_entries(account_id, cid, uptime)",
                "CREATE INDEX IF NOT EXISTS idx_scan_entries_path ON scan_entries(account_id, path)",
            ),
        )

    # 补充索引：按 account_id 隔离活动分享码唯一索引与常用查询索引
    conn.execute("DROP INDEX IF EXISTS idx_transfers_active_code")
    try:
        conn.execute(
            "CREATE UNIQUE INDEX IF NOT EXISTS idx_transfers_active_code "
            "ON transfers(account_id, share_code) WHERE status IN ('queued','running','submitted')"
        )
    except sqlite3.Error:
        pass
    conn.execute("CREATE INDEX IF NOT EXISTS idx_logs_account ON logs(account_id, created_at)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_logs_acc_id ON logs(account_id, id DESC)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_logs_created_id ON logs(created_at, id)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_transfers_acc_status ON transfers(account_id, status)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_transfers_acc_status_id ON transfers(account_id, status, id DESC)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_transfers_acc_code ON transfers(account_id, share_code)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_transfers_acc_channel_msg ON transfers(account_id, channel, message_id)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_transfers_acc_created ON transfers(account_id, created_at)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_transfers_acc_id ON transfers(account_id, id DESC)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_media_tasks_acc_status ON media_tasks(account_id, status, task_kind)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_media_tasks_acc_kind_id ON media_tasks(account_id, task_kind, id DESC)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_strm_logs_acc_created ON media_strm_logs(account_id, created_at DESC)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_strm_logs_acc_id ON media_strm_logs(account_id, id DESC)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_dedupe_records_acc_file ON dedupe_records(account_id, file_id)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_dedupe_records_acc_id ON dedupe_records(account_id, id DESC)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_blacklist_hits_acc_id ON blacklist_hits(account_id, id DESC)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_org_records_acc_action_id ON organized_records(account_id, action, id DESC)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_org_records_acc_action_batch ON organized_records(account_id, action, batch_id)")

    # 确保 1 号默认账户存在（自动继承既有 115_cookie.txt 与 settings 中的工作区设置）
    existing = conn.execute("SELECT id FROM accounts LIMIT 1").fetchone()
    if not existing:
        cookie_path = str(config.COOKIE_FILE) if Path(config.COOKIE_FILE).exists() else ""
        cookie_ok_row = conn.execute("SELECT value FROM settings WHERE key='cookie_ok'").fetchone()
        cookie_ok_val = None
        if cookie_ok_row:
            try:
                v = json.loads(cookie_ok_row[0])
                cookie_ok_val = None if v is None else (1 if v else 0)
            except Exception:
                cookie_ok_val = None
        conn.execute(
            "INSERT INTO accounts(id,name,uid,cookie_file,enabled,is_default,priority,cookie_ok,created_at) "
            "VALUES(1,'默认账户','',?,1,1,100,?,?)",
            (cookie_path, cookie_ok_val, time.time()),
        )
        for key in ACCOUNT_SETTING_KEYS:
            row = conn.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
            if row is not None:
                conn.execute(
                    "INSERT OR IGNORE INTO account_settings(account_id,key,value) VALUES(1,?,?)",
                    (key, row[0]),
                )
        if warnings is not None and need_backup:
            warnings.append("已完成多 115 账户数据结构升级，原有配置与登录态已无损归属到「默认账户(#1)」")

    # 定时自动归档分流开关从全局迁移为工作区独立：历史全局值回填到每个已有工作区，
    # 之后各工作区互不影响；新工作区由 create_account 显式初始化为关闭。
    global_am = conn.execute("SELECT value FROM settings WHERE key='auto_move_enabled'").fetchone()
    if global_am is not None:
        for row in conn.execute("SELECT id FROM accounts").fetchall():
            conn.execute(
                "INSERT OR IGNORE INTO account_settings(account_id,key,value) VALUES(?,?,?)",
                (int(row["id"]), "auto_move_enabled", global_am[0]),
            )


def account_cookie_path(account_id: int, cookie_file_hint: str = "") -> Path:
    """解析指定账户的 Cookie 存储路径；1 号账户优先兼容传统 DATA_DIR/115_cookie.txt。"""
    if cookie_file_hint:
        return Path(cookie_file_hint)
    if int(account_id) == 1:
        return Path(config.COOKIE_FILE)
    cookies_dir = Path(config.DATA_DIR) / "cookies"
    cookies_dir.mkdir(parents=True, exist_ok=True)
    config.secure_dir(cookies_dir)
    return cookies_dir / f"account_{int(account_id)}.txt"


def list_accounts(enabled_only: bool = False) -> list[dict[str, Any]]:
    sql = "SELECT * FROM accounts"
    if enabled_only:
        sql += " WHERE enabled=1"
    sql += " ORDER BY is_default DESC, priority ASC, id ASC"
    return [dict(r) for r in _db().query(sql)]


def get_account(account_id: int) -> dict[str, Any] | None:
    r = _db().query("SELECT * FROM accounts WHERE id=?", (int(account_id),), one=True)
    return dict(r) if r else None


def account_workspace_label(account_id: int) -> str:
    """统一工作区日志标签：带名称便于跨工作区排查，名称缺失时仅保留编号。"""
    acc = get_account(int(account_id)) or {}
    name = str(acc.get("name") or "").strip()
    return f"工作区 #{int(account_id)}「{name}」" if name else f"工作区 #{int(account_id)}"


def get_default_account_id() -> int:
    r = _db().query(
        "SELECT id FROM accounts WHERE is_default=1 ORDER BY id ASC LIMIT 1",
        one=True,
    )
    if r:
        return int(r["id"])
    r = _db().query("SELECT id FROM accounts ORDER BY id ASC LIMIT 1", one=True)
    return int(r["id"]) if r else 1


def create_account(
    name: str,
    *,
    uid: str = "",
    cookie_file: str = "",
    enabled: bool = True,
    is_default: bool = False,
    priority: int = 100,
) -> dict[str, Any]:
    db = _db()
    clean_name = (name or "").strip()[:60] or "新账户"
    now = time.time()
    with db.transaction() as conn:
        if is_default:
            conn.execute("UPDATE accounts SET is_default=0")
        cur = conn.execute(
            "INSERT INTO accounts(name,uid,cookie_file,enabled,is_default,priority,created_at) "
            "VALUES(?,?,?,?,?,?,?)",
            (clean_name, (uid or "").strip(), cookie_file, 1 if enabled else 0,
             1 if is_default else 0, int(priority), now),
        )
        aid = int(cur.lastrowid)
        if not cookie_file:
            resolved = str(account_cookie_path(aid))
            conn.execute("UPDATE accounts SET cookie_file=? WHERE id=?", (resolved, aid))
        # 新工作区的定时自动归档分流默认关闭，避免一个新建但未启用的空间影响既有工作区
        conn.execute(
            "INSERT OR IGNORE INTO account_settings(account_id,key,value) VALUES(?,?,?)",
            (aid, "auto_move_enabled", json.dumps(False)),
        )
    return get_account(aid) or {"id": aid, "name": clean_name}


def update_account(account_id: int, **fields: Any) -> dict[str, Any] | None:
    allowed = {
        "name", "uid", "cookie_file", "enabled", "is_default",
        "priority", "cookie_ok", "space_total", "space_used",
    }
    updates = {k: v for k, v in fields.items() if k in allowed}
    if not updates:
        return get_account(account_id)
    db = _db()
    with db.transaction() as conn:
        if updates.get("is_default"):
            was_default = conn.execute(
                "SELECT is_default FROM accounts WHERE id=?", (int(account_id),)
            ).fetchone()
            if was_default is None:
                return None
            conn.execute("UPDATE accounts SET is_default=0")
            updates["is_default"] = 1
            if not was_default["is_default"]:
                # 默认工作区切换后，把新默认号的账户级覆写回写到全局 settings，保持双写镜像一致
                _sync_default_account_settings_in_tx(conn, int(account_id))
        cols = ", ".join(f"{k}=?" for k in updates)
        conn.execute(f"UPDATE accounts SET {cols} WHERE id=?", (*updates.values(), int(account_id)))
    return get_account(account_id)


def set_default_account(account_id: int) -> dict[str, Any] | None:
    """切换默认工作区（调用方须先完成就绪校验并保证该工作区已启用）。"""
    return update_account(account_id, is_default=1, enabled=1)


def _sync_default_account_settings_in_tx(conn: sqlite3.Connection, account_id: int) -> None:
    """默认账户切换/晋升后，将其账户级覆写同步到全局 settings，保持双写镜像一致。"""
    # 先清理仅属账号运行态且不继承全局的镜像键，防止新默认号误继承旧默认号的 cookie_ok / 空间拦截状态
    for rk in ACCOUNT_SETTING_KEYS:
        if rk not in INHERIT_GLOBAL_SETTING_KEYS:
            conn.execute("DELETE FROM settings WHERE key=?", (rk,))
    rows = conn.execute(
        "SELECT key, value FROM account_settings WHERE account_id=?",
        (int(account_id),),
    ).fetchall()
    for r in rows:
        if r["key"] in ACCOUNT_SETTING_KEYS:
            conn.execute(
                "INSERT OR REPLACE INTO settings(key, value) VALUES(?, ?)",
                (r["key"], r["value"]),
            )


def delete_account(account_id: int) -> bool:
    db = _db()
    aid = int(account_id)
    with db.transaction() as conn:
        total_row = conn.execute("SELECT COUNT(*) AS c FROM accounts").fetchone()
        if int(total_row["c"] or 0) <= 1:
            raise ValueError("至少保留一个 115 账户")
        target = conn.execute("SELECT * FROM accounts WHERE id=?", (aid,)).fetchone()
        if not target:
            return False
        for table in _ACCOUNT_SCOPED_TABLES:
            conn.execute(f"DELETE FROM {table} WHERE account_id=?", (aid,))
        conn.execute("DELETE FROM account_settings WHERE account_id=?", (aid,))
        conn.execute("DELETE FROM accounts WHERE id=?", (aid,))
        _cleanup_backfill_settings_in_tx(conn, aid)
        if target["is_default"]:
            nxt = conn.execute(
                "SELECT id FROM accounts ORDER BY enabled DESC, priority ASC, id ASC LIMIT 1"
            ).fetchone()
            if nxt:
                promoted_id = int(nxt["id"])
                conn.execute("UPDATE accounts SET is_default=1 WHERE id=?", (promoted_id,))
                _sync_default_account_settings_in_tx(conn, promoted_id)
    try:
        from ..tg import episode_backfill
        with episode_backfill._persist_lock:
            episode_backfill._searched_min = None
            episode_backfill._searched_ceil = None
    except Exception:
        pass
    try:
        secret_p = Path(config.STRM_SECRETS_DIR) / f"account_{aid}.key"
        secret_p.unlink(missing_ok=True)
    except OSError:
        pass
    try:
        from ..pan115 import direct_link
        direct_link.reset_account_state(aid)
    except Exception:
        pass
    return True


def _cleanup_backfill_settings_in_tx(conn: sqlite3.Connection, account_id: int) -> None:
    """删除工作区时同步清理该账号残留的补全队列与已搜索范围记录。"""
    aid_prefix = f"{int(account_id)}|"
    r_pending = conn.execute("SELECT value FROM settings WHERE key='backfill_pending'").fetchone()
    if r_pending and r_pending["value"]:
        try:
            items = json.loads(r_pending["value"])
            if isinstance(items, list):
                kept = [p for p in items if not (isinstance(p, dict) and int(p.get("account_id") or 0) == int(account_id))]
                if len(kept) != len(items):
                    conn.execute(
                        "INSERT OR REPLACE INTO settings(key, value) VALUES('backfill_pending', ?)",
                        (json.dumps(kept, ensure_ascii=False),),
                    )
        except Exception:
            pass
    for key in ("backfill_searched_min", "backfill_searched_ceil"):
        r_map = conn.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
        if r_map and r_map["value"]:
            try:
                data = json.loads(r_map["value"])
                if isinstance(data, dict):
                    kept = {k: v for k, v in data.items() if not str(k).startswith(aid_prefix)}
                    if len(kept) != len(data):
                        conn.execute(
                            "INSERT OR REPLACE INTO settings(key, value) VALUES(?, ?)",
                            (key, json.dumps(kept, ensure_ascii=False)),
                        )
            except Exception:
                pass


def get_account_setting(
    account_id: int | None,
    key: str,
    default: Any = None,
    *,
    fallback_global: bool = True,
) -> Any:
    db = _db()
    aid = int(account_id) if account_id is not None else get_default_account_id()
    r = db.query(
        "SELECT value FROM account_settings WHERE account_id=? AND key=?",
        (aid, key),
        one=True,
    )
    if r is not None:
        try:
            return json.loads(r["value"])
        except Exception:
            return r["value"]
    if fallback_global and key in INHERIT_GLOBAL_SETTING_KEYS:
        return db.get_setting(key, default)
    return default


def set_account_setting(account_id: int | None, key: str, value: Any) -> None:
    db = _db()
    raw = json.dumps(value, ensure_ascii=False)
    with db.transaction() as conn:
        if account_id is None:
            r = conn.execute("SELECT id FROM accounts WHERE is_default=1 ORDER BY id ASC LIMIT 1").fetchone()
            if not r:
                r = conn.execute("SELECT id FROM accounts ORDER BY id ASC LIMIT 1").fetchone()
            aid = int(r["id"]) if r else 1
        else:
            aid = int(account_id)
        conn.execute(
            "INSERT INTO account_settings(account_id,key,value) VALUES(?,?,?) "
            "ON CONFLICT(account_id,key) DO UPDATE SET value=excluded.value",
            (aid, key, raw),
        )
        if key in ACCOUNT_SETTING_KEYS:
            dr = conn.execute("SELECT id FROM accounts WHERE is_default=1 ORDER BY id ASC LIMIT 1").fetchone()
            def_id = int(dr["id"]) if dr else 1
            if aid == def_id:
                conn.execute(
                    "INSERT INTO settings(key,value) VALUES(?,?) "
                    "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                    (key, raw),
                )
