"""数据库备份导出、校验、恢复与快照引擎。"""
import json
import logging
import re
import sqlite3
import time
from pathlib import Path

logger = logging.getLogger("database.backup")


def _db():
    from .. import database as db
    return db

from .. import config

BACKUP_EXCLUDE_SETTINGS = {
    "web_password_hash",   # 登录密码哈希（可离线爆破）
    "web_username",        # 与密码同属登录凭据，一并保留当前值
    "notify_token",        # TG Bot Token（等于 Bot 控制权）
    "tg_api_hash",         # TG API 凭据
    "tg_api_id",           # TG API ID（与 tg_api_hash 配对，避免跨机混用）
    "tg_phone",            # 手机号（PII）
    "proxy",               # 代理地址可能内嵌账号密码
    "bark_url",            # URL 内嵌推送 key
    "pushplus_token",
    "pushplus_topic",      # 群组推送编码属私密目的地，不随普通备份跨机恢复
    "ntfy_url",            # 主题 URL 本身可能即为访问凭据
    "ntfy_token",
    "webhook_url",         # Webhook URL 可能内嵌机器人签名/密钥
    "api_token",           # 对外 API Token
    "tmdb_api_key",
    "media_emby_api_key",  # Emby API 密钥（双写全局 settings，排除凭据备份必须隐去）
    "media_strm_play_secret",  # STRM 播放签名密钥（独立文件存储，双保险排除）
    "tg_admin_id",         # TG Bot 授权用户绑定（auth 类配置，随登录凭据一并保留）
    "notify_chat_id",      # TG 通知目标会话：与 notify_token 同属推送目的地，恢复外来值
                           # 会把自动备份/通知导向未知会话，恢复后保留本机当前值
    "webdav_url",          # WebDAV 备份服务地址（可能内嵌内网拓扑/账号信息）
    "webdav_username",     # WebDAV 用户名，与密码同属云端写入凭据
    "webdav_password",     # WebDAV 应用密码（等同云端备份写入权限）
    "webdav_tested_url",   # 连接测试缓存：绑定具体地址/账号，不跨机恢复
    "webdav_tested_user",
    "webdav_tested_root_dir",
    "webdav_tested_pwd_sha256",
    "webdav_last_test_ok", # 本机连通性状态，随地址/账号变化
}

# 绑定本机文件或引导完成的本地状态键：保留目标实例当前值，避免跨机恢复后把空机器误判为已登录/已配置
BACKUP_LOCAL_STATE_SETTINGS = frozenset({
    "cookie_ok",
    "userbot_ok",
    "setup_completed",
    "token_version",  # token 吊销版本号属本机安全状态：恢复外来值可能意外吊销/复活会话
    "pan115_login_risk_flag",  # 本机登录风控历史只读标记
    "media_local_meta_dir",  # 绑定本机 OS 路径，与 ACCOUNT_KEEP_SETTINGS / restore_db_snapshot 保持一致
})
BACKUP_KEEP_SETTINGS = frozenset(BACKUP_EXCLUDE_SETTINGS) | BACKUP_LOCAL_STATE_SETTINGS

# 内部运行态键：不随备份导出，恢复时一律重置或删除，避免恢复出旧运行标记或让 TG 复核误报
BACKUP_RUNTIME_SETTINGS = frozenset({
    "running",
    "paused",
    "auto_stop_reason",
    "backfill_pending",
    "space_blocked",
    "space_blocked_reason",
    "digest_last_sent",
    "backup_last_sent",
    "backup_last_sent_date",
    "auto_move_last_run",
    "media_organize_last_run",
    "media_scrape_last_run",
    "media_strm_last_run",
    "dedupe_last_run",
    "media_organize_last_report",
    "media_scrape_last_report",
    "media_strm_last_report",
    "webdav_last_test_at",
    "webdav_last_test_ms",
    "webdav_last_backup_at",
    "webdav_last_backup_date",
    "webdav_last_backup_status",
})
BACKUP_RUNTIME_PREFIXES = ("poll_fail_",)

BACKUP_TABLES = (
    "accounts",
    "account_settings",
    "channels",
    "rules",
    "routes",
    "blacklist",
    "subscriptions",
    "transfers",
    "auto_move_rules",
    "media_rules",
    "dedupe_rules",
    "organized_records",
    "dedupe_records",
    "media_strm_logs",
    "media_strm_index",
    "media_tasks",
)
ACCOUNT_KEEP_SETTINGS = BACKUP_KEEP_SETTINGS | frozenset({
    "media_emby_api_key",
    "media_local_meta_dir",
    "media_openlist_storage_id",
    "media_openlist_fs_mount",
    "pan_name",
    "space_blocked",
    "space_blocked_reason",
    "space_alert_level",
    "space_alert_at",
    "cookie_prewarn_at",
})
_BACKUP_TABLE_SQL = {
    "accounts": "SELECT * FROM accounts ORDER BY id",
    "account_settings": "SELECT * FROM account_settings ORDER BY account_id, key",
    "transfers": "SELECT * FROM transfers ORDER BY id",
    "auto_move_rules": "SELECT * FROM auto_move_rules ORDER BY id",
    "media_rules": "SELECT * FROM media_rules ORDER BY id",
    "organized_records": "SELECT * FROM organized_records ORDER BY id",
    "media_tasks": (
        "SELECT * FROM media_tasks "
        "WHERE status IN ('need_confirm','staged','queued','skipped','running') ORDER BY id"
    ),
}
BACKUP_MAX_DECOMPRESSED_BYTES = 128 * 1024 * 1024  # 解压后上限 128 MB，防止 gzip/zip 炸弹打爆内存


def is_runtime_setting_key(key: str) -> bool:
    """判断是否为运行期瞬态配置键（导出排除、恢复重置/清理、TG 复核跳过）。"""
    return key in BACKUP_RUNTIME_SETTINGS or key.startswith(BACKUP_RUNTIME_PREFIXES)


def _read_stream_limited(stream, limit: int) -> bytes:
    """带解压体积上限的流式读取，防 gzip/zip 炸弹导致 OOM。"""
    chunks: list[bytes] = []
    total = 0
    while True:
        chunk = stream.read(65536)
        if not chunk:
            break
        total += len(chunk)
        if total > limit:
            raise ValueError(f"备份解压后体积超过 {limit // (1024 * 1024)} MB 上限")
        chunks.append(chunk)
    return b"".join(chunks)


def parse_backup_bytes(
    raw_bytes: bytes,
    filename: str = "",
    max_decompressed_bytes: int = BACKUP_MAX_DECOMPRESSED_BYTES,
) -> dict:
    """统一解析 .json / .json.gz / .zip 备份字节流并做基础结构校验。"""
    import gzip
    import io
    import zipfile
    
    if not raw_bytes:
        raise ValueError("备份文件内容为空")
    name = str(filename or "").strip().lower()
    payload_bytes = raw_bytes
    if name.endswith((".gz", ".json.gz")) or raw_bytes[:2] == b"\x1f\x8b":
        try:
            with gzip.GzipFile(fileobj=io.BytesIO(raw_bytes)) as gz:
                payload_bytes = _read_stream_limited(gz, max_decompressed_bytes)
        except ValueError:
            raise
        except Exception as e:
            raise ValueError(f"Gzip 解压失败：{e}") from e
    elif name.endswith(".zip") or raw_bytes[:2] == b"PK":
        try:
            with zipfile.ZipFile(io.BytesIO(raw_bytes)) as zf:
                jnames = [
                    info.filename
                    for info in zf.infolist()
                    if not info.is_dir()
                    and info.filename.lower().endswith(".json")
                    and not info.filename.startswith("__MACOSX/")
                ]
                if not jnames:
                    raise ValueError("ZIP 压缩包内未找到 .json 备份文件")
                with zf.open(jnames[0]) as zmember:
                    payload_bytes = _read_stream_limited(zmember, max_decompressed_bytes)
        except ValueError:
            raise
        except Exception as e:
            raise ValueError(f"ZIP 解压失败：{e}") from e
    elif len(raw_bytes) > max_decompressed_bytes:
        raise ValueError(f"备份文件体积超过 {max_decompressed_bytes // (1024 * 1024)} MB 上限")

    try:
        data = json.loads(payload_bytes)
    except Exception as e:
        raise ValueError(f"备份不是合法 JSON：{e}") from e
    if (not isinstance(data, dict)
            or not isinstance(data.get("_meta"), dict)
            or not isinstance(data.get("settings"), dict)):
        raise ValueError("不是本程序的备份文件（缺少 _meta 或 settings 标记）")
    for t in BACKUP_TABLES:
        if t in data and data[t] is not None and not isinstance(data[t], list):
            raise ValueError(f"备份 {t} 段格式不正确")
    return data


def backup_counts(data: dict) -> dict:
    """汇总备份字典中各业务表与 settings 数量，供网页预览/日志/TG 摘要共用。"""
    meta = data.get("_meta") or {}
    counts = {t: len(data.get(t) or []) for t in BACKUP_TABLES}
    return {
        "exported_at": str(meta.get("exported_at") or "未知时间"),
        "settings": len(data.get("settings") or {}),
        **counts,
    }


def _normalize_restored_media_task(row: dict) -> dict:
    """将备份时处于 running 的刮削/整理任务安全归位，避免恢复后出现卡死假象。"""
    r = dict(row)
    if str(r.get("status") or "") == "running":
        if str(r.get("task_kind") or "scrape") == "scrape" and r.get("selected_tmdb_id"):
            r["status"] = "queued"
        else:
            cands = str(r.get("candidates_json") or "").strip()
            r["status"] = "need_confirm" if cands not in ("", "[]") else "skipped"
    return r


def _restore_idle_checks_locked():
    """恢复空闲守卫的锁内复查。必须在 _lock 已持有的前提下调用（防 TOCTOU：
    外层检查与真正恢复之间可能有任务被 worker 领走）。注意不能调 get_setting（会重入 _lock）。"""
    from ..core import transfer_gate
    row = _db()._conn.execute("SELECT value FROM settings WHERE key='running'").fetchone()
    if row is not None and row["value"] == "true":
        raise ValueError("系统正在运行，请先点击顶栏「停止」再恢复备份")
    if transfer_gate.any_transfer_active() or transfer_gate.any_exclusive_busy():
        raise ValueError("存在正在执行的工作区转存或互斥整理任务，请等待其结束后再恢复备份")
    running_rows = _db()._conn.execute(
        "SELECT count(*) c FROM transfers WHERE status='running'").fetchone()["c"]
    if running_rows:
        raise ValueError("有转存中的任务，请等待其完成（或重启程序）后再恢复备份")
    media_running = _db()._conn.execute(
        "SELECT count(*) c FROM media_tasks WHERE status='running'").fetchone()["c"]
    if media_running:
        raise ValueError("有正在执行的互斥任务，请等待其结束后再恢复备份")


def invalidate_runtime_caches_after_restore() -> None:
    """备份/迁移恢复完成后的统一内存态与缓存失效收口（网页与 TG Bot 恢复共用）。"""
    from ..core import classifier, filters, subscribe, transfer_gate
    from ..pan115 import dirs as pan_dirs, manager as pan_mgr
    from ..worker import queue_guard
    from ..worker.jobs import auto_move as auto_move_job

    classifier.invalidate()
    filters.invalidate()
    subscribe.invalidate_cache()
    pan_mgr.reset_all_runtimes()
    pan_dirs.clear_dir_cache()
    try:
        queue_guard.clear_all_space_blocked()
    except Exception:
        pass
    auto_move_job._last_auto_move_results.clear()
    auto_move_job._last_auto_move_result.clear()
    auto_move_job._auto_move_locks.clear()
    try:
        from ..tg import episode_backfill
        episode_backfill._searched_min.clear()
        episode_backfill._searched_ceil.clear()
    except Exception:
        pass
    transfer_gate.reset_for_tests()


def ensure_restore_idle_guard():
    """恢复前状态检查：要求系统停止且无活动中的转存/整理刮削任务。"""
    if _db()._conn is None:
        if _db().get_setting("running", False):
            raise ValueError("系统正在运行，请先点击顶栏「停止」再恢复备份")
        return
    with _db()._lock:
        _restore_idle_checks_locked()


def _validate_restored_meta_dir(raw) -> str:
    """恢复链路对 media_local_meta_dir 复用与网页设置一致的边界校验，
    防止备份 JSON 直接携带任意目录绕过 api/media.py 的设置校验。"""
    raw = str(raw or "").strip()
    if "\x00" in raw:
        raise ValueError("备份中的本地元数据目录包含非法空字符")
    if not raw:
        return ""
    resolved = Path(raw).expanduser().resolve()
    if (len(resolved.parts) <= 1
            or resolved.is_relative_to(config.BACKEND_DIR)
            or config.BACKEND_DIR.is_relative_to(resolved)
            or resolved.is_relative_to(config.DATA_DIR)
            or config.DATA_DIR.is_relative_to(resolved)):
        raise ValueError("备份中的本地元数据目录不合法（不允许系统根目录、程序目录或系统数据目录）")
    return str(resolved)


def restore_payload(data: dict) -> dict:
    """从备份字典恢复全部业务数据（整体覆盖，事务内完成）。

    校验通过后按备份内容重建 BACKUP_TABLES 全部业务表；settings 按「整体覆盖但保留
    BACKUP_KEEP_SETTINGS（凭据与本机登录/向导状态）当前值」处理；
    恢复完成后强制 running=false（停止状态）并清除旧运行态；旧备份不含 media_tasks 时
    同步清空残留队列，含 media_tasks 时按非运行态还原。返回各表恢复条数。
    """
    if not isinstance(data, dict) or not isinstance(data.get("_meta"), dict):
        raise ValueError("不是有效的备份文件（缺少 _meta 段）")
    if "settings" not in data:
        raise ValueError("备份缺少 settings 段")
    if not isinstance(data["settings"], dict):
        raise ValueError("备份 settings 段格式不正确")
    rows_map: dict[str, list] = {}
    for t in BACKUP_TABLES:
        val = data.get(t)
        if val is None:
            rows_map[t] = []
        elif isinstance(val, list):
            rows_map[t] = val
        else:
            raise ValueError(f"备份 {t} 段格式不正确")

    ensure_restore_idle_guard()

    with _db()._lock:
        try:
            _restore_idle_checks_locked()  # 锁内复查，缩小 TOCTOU 窗口
            # 列名白名单：在连接互斥锁内读取真实表结构（防恶意备份注入与并发连接冲突）
            allowed_cols = {t: {r["name"] for r in _db()._conn.execute(f"PRAGMA table_info({t})")}
                            for t in BACKUP_TABLES}
            for t in BACKUP_TABLES:
                for r in rows_map[t]:
                    if not isinstance(r, dict):
                        raise ValueError(f"{t} 中存在非对象行")
                    unknown = set(r.keys()) - allowed_cols[t]
                    if unknown:
                        raise ValueError(f"备份 {t} 段包含未知列: {', '.join(sorted(unknown))}")
            cur = _db()._conn.cursor()
            cur.execute("BEGIN")
            # 先记下需要保留的当前设置（凭据及本机登录/向导状态，恢复后原样带回来）
            keep = {}
            for k in BACKUP_KEEP_SETTINGS:
                row = cur.execute("SELECT value FROM settings WHERE key=?", (k,)).fetchone()
                if row is not None:
                    keep[k] = row["value"]
            acc_local = {
                int(r["id"]): dict(r)
                for r in cur.execute("SELECT id, uid, cookie_file, cookie_ok, space_total, space_used FROM accounts").fetchall()
            }
            acc_keep_settings = [
                (int(r["account_id"]), str(r["key"]), r["value"])
                for r in cur.execute("SELECT account_id, key, value FROM account_settings").fetchall()
                if str(r["key"]) in ACCOUNT_KEEP_SETTINGS and r["value"] is not None
            ]
            # 清理非备份的瞬态去重/索引缓存表，避免旧数据污染恢复后的工作区
            for clear_t in ("messages", "scan_dirs", "scan_entries", "media_tg_batches", "blacklist_hits", "logs"):
                try:
                    cur.execute(f"DELETE FROM {clear_t}")
                except sqlite3.OperationalError:
                    pass
            seen_active: set[tuple[int, str]] = set()
            for t in BACKUP_TABLES:
                rows = rows_map[t]
                cur.execute(f"DELETE FROM {t}")
                inserted_any = False
                for r in rows:
                    if t == "transfers":
                        r = dict(r)
                        if str(r.get("status")) == "running":
                            r["status"] = "queued"
                        if str(r.get("status")) in ("queued", "running", "submitted"):
                            key = (int(r.get("account_id") or 1), str(r.get("share_code") or ""))
                            if key in seen_active:
                                r["status"] = "duplicate"
                            else:
                                seen_active.add(key)
                    elif t == "accounts":
                        r = dict(r)
                        aid_r = int(r.get("id") or 1)
                        prev = acc_local.get(aid_r)
                        if prev:
                            r.update(prev)
                        else:
                            r["uid"] = ""
                            r["cookie_file"] = ""
                            r["cookie_ok"] = None
                            r["space_total"] = 0
                            r["space_used"] = 0
                    elif t == "account_settings":
                        k_acc = str((r or {}).get("key") or "")
                        if k_acc in ACCOUNT_KEEP_SETTINGS or is_runtime_setting_key(k_acc):
                            continue
                    elif t == "media_tasks":
                        r = _normalize_restored_media_task(r)
                    if not r:
                        continue
                    cols = ",".join(r.keys())
                    qs = ",".join("?" * len(r))
                    cur.execute(f"INSERT INTO {t}({cols}) VALUES({qs})", tuple(r.values()))
                    inserted_any = True
                if t == "accounts" and not inserted_any:
                    prev1 = acc_local.get(1) or {}
                    cur.execute(
                        "INSERT INTO accounts(id,name,uid,cookie_file,enabled,is_default,priority,cookie_ok,space_total,space_used,created_at) "
                        "VALUES(1,'默认账户',?,?,1,1,100,?,?,?,?)",
                        (
                            prev1.get("uid", ""), prev1.get("cookie_file", ""),
                            prev1.get("cookie_ok"), int(prev1.get("space_total") or 0),
                            int(prev1.get("space_used") or 0), time.time(),
                        ),
                    )
                    inserted_any = True
                elif t == "account_settings":
                    restored_aids = {
                        int(r2[0]) for r2 in cur.execute("SELECT id FROM accounts").fetchall()
                    } or {1}
                    for a_id, k_acc, v_acc in acc_keep_settings:
                        if a_id in restored_aids:
                            cur.execute(
                                "INSERT OR REPLACE INTO account_settings(account_id,key,value) VALUES(?,?,?)",
                                (a_id, k_acc, v_acc),
                            )
                # 自增序列对齐到恢复后的最大 id，防止后续新记录与恢复记录撞 id
                try:
                    if inserted_any:
                        cur.execute("UPDATE sqlite_sequence SET seq=(SELECT MAX(id) FROM "
                                    f"{t}) WHERE name='{t}'")
                        if cur.execute("SELECT changes()").fetchone()[0] == 0:
                            cur.execute(f"INSERT INTO sqlite_sequence(name,seq) VALUES('{t}',"
                                        f"(SELECT MAX(id) FROM {t}))")
                    else:
                        cur.execute(f"DELETE FROM sqlite_sequence WHERE name='{t}'")
                except sqlite3.OperationalError:
                    pass
            # 清理与本机保留账户不匹配的旧 daily_quota 记录
            try:
                cur.execute("SELECT id, uid FROM accounts")
                keep_quota_aids = [
                    int(r[0]) for r in cur.fetchall()
                    if acc_local.get(int(r[0])) and str(acc_local[int(r[0])].get("uid") or "") == str(r[1] or "")
                ]
                if keep_quota_aids:
                    qs_q = ",".join("?" * len(keep_quota_aids))
                    cur.execute(f"DELETE FROM daily_quota WHERE account_id NOT IN ({qs_q})", tuple(keep_quota_aids))
                else:
                    cur.execute("DELETE FROM daily_quota")
            except sqlite3.OperationalError:
                pass
            cur.execute("DELETE FROM settings")
            for k, v in (data["settings"] or {}).items():
                if not isinstance(k, str) or not re.fullmatch(r"[a-z0-9_]{1,64}", k):
                    raise ValueError("备份 settings 中存在非法键名")
                if k in BACKUP_KEEP_SETTINGS or is_runtime_setting_key(k):
                    continue
                val_to_store = v if isinstance(v, str) else json.dumps(v, ensure_ascii=False)
                cur.execute("INSERT INTO settings VALUES(?,?)", (k, val_to_store))
            for k, v in keep.items():
                cur.execute("INSERT OR REPLACE INTO settings VALUES(?,?)", (k, v))
            # 同步默认工作区的 cookie_ok 到 settings，仅当默认账户变化/为新账户或列值明确时更新
            def_row = cur.execute("SELECT id, cookie_ok FROM accounts WHERE is_default=1 ORDER BY id LIMIT 1").fetchone()
            if def_row is not None:
                def_aid_ck = int(def_row["id"])
                if def_row["cookie_ok"] is not None:
                    cur.execute(
                        "INSERT OR REPLACE INTO settings VALUES('cookie_ok',?)",
                        ("true" if def_row["cookie_ok"] else "false",),
                    )
                elif def_aid_ck not in acc_local:
                    cur.execute("DELETE FROM settings WHERE key='cookie_ok'")
            # 兼容旧版单账户 JSON 备份（无 account_settings 段）：把非继承开关回填到默认账户
            if not rows_map["account_settings"] and def_row is not None:
                from .accounts import ACCOUNT_SETTING_KEYS
                def_aid = int(def_row["id"])
                for sk in ACCOUNT_SETTING_KEYS:
                    if sk in ACCOUNT_KEEP_SETTINGS or is_runtime_setting_key(sk):
                        continue
                    srow = cur.execute("SELECT value FROM settings WHERE key=?", (sk,)).fetchone()
                    if srow is not None:
                        cur.execute(
                            "INSERT OR IGNORE INTO account_settings(account_id,key,value) VALUES(?,?,?)",
                            (def_aid, sk, srow["value"]),
                        )
            cur.execute("INSERT OR REPLACE INTO settings VALUES('running','false')")
            for k in ("paused", "auto_stop_reason", "backfill_pending"):
                cur.execute("DELETE FROM settings WHERE key=?", (k,))
            cur.execute("DELETE FROM settings WHERE key LIKE 'poll_fail_%'")
            _db()._conn.commit()
            stats = {"settings": len(data["settings"] or {})}
            stats.update({t: len(rows_map[t]) for t in BACKUP_TABLES})
        except sqlite3.Error as e:
            _db()._conn.rollback()
            raise ValueError(f"备份数据结构校验失败：{e}") from e
        except Exception:
            _db()._conn.rollback()
            raise
    invalidate_runtime_caches_after_restore()
    return stats


def backup_payload() -> dict:
    """全部业务数据 → JSON 备份字典（网页导出与 TG 定时备份共用，单锁快照保证跨表一致）。"""
    with _db()._lock:
        def dump(sql):
            return [dict(r) for r in _db()._conn.execute(sql).fetchall()]

        out = {
            "_meta": {"version": 1, "exported_at": time.strftime("%Y-%m-%d %H:%M:%S")},
            "settings": {
                r["key"]: r["value"]
                for r in dump("SELECT * FROM settings")
                if r["key"] not in BACKUP_KEEP_SETTINGS and not is_runtime_setting_key(r["key"])
            },
        }
        for t in BACKUP_TABLES:
            rows = dump(_BACKUP_TABLE_SQL.get(t, f"SELECT * FROM {t}"))
            if t == "accounts":
                rows = [
                    {**r, "uid": "", "cookie_file": "", "cookie_ok": None, "space_total": 0, "space_used": 0}
                    for r in rows
                ]
            elif t == "account_settings":
                rows = [
                    r for r in rows
                    if r.get("key") not in ACCOUNT_KEEP_SETTINGS and not is_runtime_setting_key(str(r.get("key") or ""))
                ]
            out[t] = rows
    return out


def _collect_conn_counts(conn: sqlite3.Connection) -> dict:
    counts = {"settings": int(conn.execute("SELECT count(*) FROM settings").fetchone()[0])}
    for t in BACKUP_TABLES:
        counts[t] = int(conn.execute(f"SELECT count(*) FROM {t}").fetchone()[0])
    for extra in ("messages", "blacklist_hits", "daily_quota", "logs", "tmdb_cache"):
        counts[extra] = int(conn.execute(f"SELECT count(*) FROM {extra}").fetchone()[0])
    return counts


def export_db_snapshot(dest_path: Path, exclude_credentials: bool = True, slim_db: bool = True) -> dict:
    """用 SQLite Online Backup API 导出一致性库快照（可选脱敏凭据与清理缓存日志）。"""
    dest_path.parent.mkdir(parents=True, exist_ok=True)
    if dest_path.exists():
        dest_path.unlink()
    dst = sqlite3.connect(dest_path)
    src = None
    try:
        with _db()._lock:
            _db()._conn.commit()
        # 用独立连接做 Online Backup：WAL 模式下备份读取不影响主连接写入，
        # 快照一致性由 SQLite 保证；备份期间转存/日志照常写库（此前全程持有全局锁）。
        src = sqlite3.connect(config.DB_PATH, timeout=30)
        src.execute("PRAGMA busy_timeout=30000")
        src.backup(dst)
        src.close()
        src = None

        # 以下仅操作临时快照文件，不持有主库锁
        dst.execute("INSERT OR REPLACE INTO settings VALUES('running','false')")
        for k in ("paused", "auto_stop_reason", "backfill_pending"):
            dst.execute("DELETE FROM settings WHERE key=?", (k,))
        dst.execute("DELETE FROM settings WHERE key LIKE 'poll_fail_%'")
        # 运行中的任务快照中统一归位，防止跨机打开即呈现卡死状态
        dst.row_factory = sqlite3.Row
        for mt in dst.execute("SELECT * FROM media_tasks WHERE status='running'").fetchall():
            norm = _normalize_restored_media_task(dict(mt))
            dst.execute("UPDATE media_tasks SET status=? WHERE id=?", (norm["status"], mt["id"]))
        dst.execute("UPDATE transfers SET status='queued', running_at=NULL WHERE status='running'")

        if exclude_credentials:
            qs = ",".join("?" * len(BACKUP_KEEP_SETTINGS))
            dst.execute(f"DELETE FROM settings WHERE key IN ({qs})", tuple(BACKUP_KEEP_SETTINGS))
            aqs = ",".join("?" * len(ACCOUNT_KEEP_SETTINGS))
            dst.execute(f"DELETE FROM account_settings WHERE key IN ({aqs})", tuple(ACCOUNT_KEEP_SETTINGS))
            dst.execute("UPDATE accounts SET uid='', cookie_file='', cookie_ok=NULL, space_total=0, space_used=0")
        if slim_db:
            for tbl in ("logs", "tmdb_cache", "media_tg_batches"):
                dst.execute(f"DELETE FROM {tbl}")
            dst.commit()
            dst.execute("VACUUM")
        counts = _collect_conn_counts(dst)
        dst.execute("PRAGMA journal_mode=DELETE")
        dst.commit()
        return counts
    finally:
        if src is not None:
            try:
                src.close()
            except Exception:
                logger.debug("关闭备份源连接失败（不影响已完成快照）", exc_info=True)
        dst.close()


def restore_db_snapshot(
    src_db_path: Path,
    restore_credentials: bool = False,
    source_meta_root: str = "",
    target_meta_root: Path | None = None,
    remap_meta_fn=None,
) -> dict:
    """用校验通过的快照库原子替换主库内容，并视策略保留本机凭据与映射本地元数据路径。"""
    ensure_restore_idle_guard()
    src = sqlite3.connect(f"file:{src_db_path}?mode=ro", uri=True)
    try:
        migrate_warnings = []
        with _db()._lock:
            _restore_idle_checks_locked()  # 锁内复查，缩小 TOCTOU 窗口
            keep = {}
            for k in BACKUP_KEEP_SETTINGS:
                row = _db()._conn.execute("SELECT value FROM settings WHERE key=?", (k,)).fetchone()
                if row is not None:
                    keep[k] = row["value"]
            cur_meta_row = _db()._conn.execute(
                "SELECT value FROM settings WHERE key='media_local_meta_dir'"
            ).fetchone()
            cur_meta_val = cur_meta_row["value"] if cur_meta_row is not None else None
            acc_local = {
                int(r["id"]): dict(r)
                for r in _db()._conn.execute(
                    "SELECT id, uid, cookie_file, cookie_ok, space_total, space_used FROM accounts"
                ).fetchall()
            }
            acc_keep_settings = [
                (int(r["account_id"]), str(r["key"]), str(r["value"]))
                for r in _db()._conn.execute("SELECT account_id, key, value FROM account_settings").fetchall()
                if str(r["key"]) in ACCOUNT_KEEP_SETTINGS
            ]

            src.backup(_db()._conn)
            migrate_warnings = _db()._migrate()
            _db()._seed()

            # 强制复位运行态
            _db()._conn.execute("INSERT OR REPLACE INTO settings VALUES('running','false')")
            for k in ("paused", "auto_stop_reason", "backfill_pending"):
                _db()._conn.execute("DELETE FROM settings WHERE key=?", (k,))
            _db()._conn.execute("DELETE FROM settings WHERE key LIKE 'poll_fail_%'")

            # 本机自定义元数据目录不盲从来源机器路径，以免跨 OS/容器失效
            if cur_meta_val is not None:
                _db()._conn.execute("INSERT OR REPLACE INTO settings VALUES('media_local_meta_dir',?)", (cur_meta_val,))
            else:
                _db()._conn.execute("DELETE FROM settings WHERE key='media_local_meta_dir'")
            # 非默认工作区的 media_local_meta_dir 同样保留目标机值，避免指向源机器路径
            _db()._conn.execute("DELETE FROM account_settings WHERE key='media_local_meta_dir'")
            restored_aids_meta = {
                int(r2[0]) for r2 in _db()._conn.execute("SELECT id FROM accounts").fetchall()
            } or {1}
            for a_id, k_acc, v_acc in acc_keep_settings:
                if k_acc == "media_local_meta_dir" and a_id in restored_aids_meta:
                    _db()._conn.execute(
                        "INSERT OR REPLACE INTO account_settings(account_id,key,value) VALUES(?,?,?)",
                        (a_id, k_acc, v_acc),
                    )

            if not restore_credentials:
                qs = ",".join("?" * len(BACKUP_KEEP_SETTINGS))
                _db()._conn.execute(f"DELETE FROM settings WHERE key IN ({qs})", tuple(BACKUP_KEEP_SETTINGS))
                for k, v in keep.items():
                    _db()._conn.execute("INSERT OR REPLACE INTO settings VALUES(?,?)", (k, v))
                aqs = ",".join("?" * len(ACCOUNT_KEEP_SETTINGS))
                _db()._conn.execute(f"DELETE FROM account_settings WHERE key IN ({aqs})", tuple(ACCOUNT_KEEP_SETTINGS))
                restored_aids = {
                    int(r2[0]) for r2 in _db()._conn.execute("SELECT id FROM accounts").fetchall()
                } or {1}
                for a_id, k_acc, v_acc in acc_keep_settings:
                    if a_id in restored_aids:
                        _db()._conn.execute(
                            "INSERT OR REPLACE INTO account_settings(account_id,key,value) VALUES(?,?,?)",
                            (a_id, k_acc, v_acc),
                        )
                for a_row in _db()._conn.execute("SELECT id FROM accounts").fetchall():
                    aid_r = int(a_row["id"])
                    prev = acc_local.get(aid_r)
                    if prev:
                        _db()._conn.execute(
                            "UPDATE accounts SET uid=?, cookie_file=?, cookie_ok=?, space_total=?, space_used=? WHERE id=?",
                            (prev["uid"], prev["cookie_file"], prev["cookie_ok"], prev["space_total"], prev["space_used"], aid_r),
                        )
                    else:
                        _db()._conn.execute(
                            "UPDATE accounts SET uid='', cookie_file='', cookie_ok=NULL, space_total=0, space_used=0 WHERE id=?",
                            (aid_r,),
                        )
            elif not _db()._conn.execute("SELECT 1 FROM settings WHERE key='web_password_hash' AND value != ''").fetchone():
                # 兜底防锁死：若导入包意外缺少登录密码哈希，保留当前实例登录凭据
                for k in ("web_username", "web_password_hash"):
                    if k in keep:
                        _db()._conn.execute("INSERT OR REPLACE INTO settings VALUES(?,?)", (k, keep[k]))

            # 运行中任务安全归位
            _db()._conn.execute("UPDATE transfers SET status='queued', running_at=NULL WHERE status='running'")
            for mt in _db()._conn.execute("SELECT * FROM media_tasks WHERE status='running'").fetchall():
                norm = _normalize_restored_media_task(dict(mt))
                _db()._conn.execute("UPDATE media_tasks SET status=? WHERE id=?", (norm["status"], mt["id"]))

            # 跨机重映射本地元数据路径
            if target_meta_root is not None and remap_meta_fn is not None:
                for mt in _db()._conn.execute(
                    "SELECT id, local_meta_dir FROM media_tasks WHERE local_meta_dir != ''"
                ).fetchall():
                    new_dir = remap_meta_fn(mt["local_meta_dir"], source_meta_root, target_meta_root)
                    if new_dir != mt["local_meta_dir"]:
                        _db()._conn.execute("UPDATE media_tasks SET local_meta_dir=? WHERE id=?", (new_dir, mt["id"]))

            # 注意：恢复备份只覆盖数据库记录，不会删除本机已有的本地元数据目录。
            # 若备份中缺少某些已完成刮削任务，本机遗留的旧元数据目录不会被自动清理；
            # 如需清理，可在恢复后对相关刮削规则执行一次对账/重新刮削，由 meta_gc 自动回收孤儿目录。
            _db()._conn.commit()
            counts = _collect_conn_counts(_db()._conn)
        # 锁外补发迁移告警日志（锁内写日志经 db.execute 会重入 _lock 导致死锁）
        _db()._emit_migrate_warnings(migrate_warnings)
        counts_out = counts
    finally:
        src.close()
    invalidate_runtime_caches_after_restore()
    return counts_out
