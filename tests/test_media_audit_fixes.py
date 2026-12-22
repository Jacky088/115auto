"""媒体中心全量安全加固与逻辑修复专项回归测试。"""
from __future__ import annotations

import asyncio
import ipaddress
import json
import sqlite3
import time
from unittest.mock import MagicMock

import pytest
from fastapi.testclient import TestClient

from backend import config, database as db
from backend.core import media_parser, tmdb_scraper, transfer_gate, url_safety
from backend.openlist import client as ol_client, mapping as ol_mapping, status as ol_status
from backend.pan115 import client as pan_client, tree as pan_tree
from backend.worker import dedupe_worker, media_worker, scan_index, scan_tree
from backend.worker.media_worker import (
    rebind,
    scanner,
    scrape,
    strm,
    strm_check,
)


@pytest.fixture()
def isolated_env(tmp_path, monkeypatch):
    db_path = tmp_path / "audit_test.db"
    meta_dir = tmp_path / "media_meta"
    meta_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(config, "DB_PATH", db_path)
    monkeypatch.setattr(config, "MEDIA_META_DIR", meta_dir)
    db.init()
    with db.transaction() as conn:
        for tbl in (
            "media_tasks",
            "organized_records",
            "media_strm_logs",
            "media_rules",
            "dedupe_rules",
            "dedupe_records",
            "account_settings",
            "scan_entries",
            "scan_dirs",
        ):
            conn.execute(f"DELETE FROM {tbl}")
    for k in (
        "media_organize_enabled",
        "media_scrape_enabled",
        "media_strm_enabled",
        "media_dedupe_enabled",
        "tmdb_api_key",
        "media_local_meta_dir",
    ):
        db.set_setting(k, False if k.endswith("_enabled") else "")
    transfer_gate.clear_cancel()
    transfer_gate.resume_all()
    yield {"tmp_path": tmp_path, "meta_dir": meta_dir, "db_path": db_path}
    transfer_gate.clear_cancel()
    transfer_gate.resume_all()


def _make_client():
    from backend.api import deps
    from backend.main import app
    app.dependency_overrides[deps.require_user] = lambda: {"username": "admin"}
    return TestClient(app)


# ---------------------------------------------------------------------------
# 0. 老库（缺 account_id）升级迁移零数据丢失
# ---------------------------------------------------------------------------

def test_legacy_db_migration_preserves_organized_records(tmp_path, monkeypatch):
    """升级旧版缺 account_id 列的数据库时，迁移补列且不触发容灾重建丢数据。"""
    old_db = tmp_path / "legacy.db"
    conn = sqlite3.connect(old_db)
    conn.execute(
        """CREATE TABLE organized_records(
            id INTEGER PRIMARY KEY AUTOINCREMENT, task_id INTEGER DEFAULT 0, file_id TEXT DEFAULT '',
            parent_cid TEXT DEFAULT '', sha1 TEXT DEFAULT '', size INTEGER DEFAULT 0,
            orig_path TEXT DEFAULT '', orig_name TEXT DEFAULT '', dest_cid TEXT DEFAULT '',
            dest_path TEXT DEFAULT '', dest_name TEXT DEFAULT '', action TEXT DEFAULT '',
            tmdb_id INTEGER, batch_id TEXT DEFAULT '', undone INTEGER NOT NULL DEFAULT 0,
            created_at REAL NOT NULL)"""
    )
    conn.execute("INSERT INTO organized_records(file_id,orig_name,created_at) VALUES('legacy1','老记录.mkv',1)")
    conn.commit()
    conn.close()

    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    monkeypatch.setattr(config, "DB_PATH", old_db)
    db.init()
    cols = {r["name"] for r in db.query("PRAGMA table_info(organized_records)")}
    assert "account_id" in cols
    row = db.query("SELECT orig_name, account_id FROM organized_records WHERE file_id='legacy1'", one=True)
    assert row is not None
    assert row["orig_name"] == "老记录.mkv"
    assert int(row["account_id"]) == 1


# ---------------------------------------------------------------------------
# 1. OpenList 巡检崩溃修复 & 非 /d/ 挂载前缀支持
# ---------------------------------------------------------------------------

def test_openlist_probe_does_not_crash_when_unreachable(monkeypatch):
    """OpenList 启用但网络不可达时 run_probe 不应抛 AttributeError(logstream.warning)。"""
    fake_cfg = {
        "enabled": True,
        "base_url": "http://192.0.2.1:5244",
        "username": "admin",
        "password": "secret",
        "token": "",
        "timeout": 5,
        "notify": False,
    }
    fake_cli = MagicMock()
    fake_cli.ping.side_effect = ol_client.OpenListError("network down")
    monkeypatch.setattr(ol_status, "get_openlist_settings", lambda: fake_cfg)
    monkeypatch.setattr(ol_status, "get_client", lambda: fake_cli, raising=False)
    monkeypatch.setattr(ol_client, "get_client", lambda: fake_cli)
    res = ol_status.run_probe()
    assert res["reachable"] is False
    assert "network down" in res["detail"]


def test_openlist_non_d_mount_prefix_extraction():
    """支持非 /d/ 前缀的自定义挂载路径，同时兼容 /d/<mount> 与 URL 编码。"""
    assert ol_mapping._extract_rel_path_from_strm_url(
        "https://ol.example.com/115-media/电影/阿凡达.mkv",
        "/d/115-media",
        "/115-media",
    ) == "电影/阿凡达.mkv"
    assert ol_mapping._extract_rel_path_from_strm_url(
        "https://ol.example.com/custom/115/剧集/狂飙/Season 01/E01.mkv",
        "/custom/115",
        "/115",
    ) == "剧集/狂飙/Season 01/E01.mkv"
    assert ol_mapping._extract_rel_path_from_strm_url(
        "https://ol.example.com/d/115%E5%AA%92%E4%BD%93/电影/测试.mkv",
        "/d/115媒体",
        "/115媒体",
    ) == "电影/测试.mkv"


# ---------------------------------------------------------------------------
# 2. walk_media_tree 截断标识与 meta_gc 防误删保护
# ---------------------------------------------------------------------------

def test_walk_media_tree_truncation_and_meta_gc_guard(monkeypatch):
    """达到 max_dirs 或风控冷却时返回 truncated=True，且扫描器不把截断目录计入 reconciled_rids。"""
    monkeypatch.setattr(pan_client, "risk_cooldown_remaining", lambda account_id=None: 0)
    monkeypatch.setattr(
        pan_client,
        "list_entries",
        lambda cid, **kw: [
            {"id": "201", "name": "sub_dir", "is_dir": True},
            {"id": "f1", "name": "movie_a.mkv", "is_dir": False, "size": 1000, "sha1": "AAA"},
        ],
    )
    monkeypatch.setattr(pan_tree.time, "sleep", lambda _s: None)

    res = pan_tree.walk_media_tree("100", "/root", max_dirs=1)
    assert res["truncated"] is True
    assert len(res["dirs"]) == 1

    # 风控冷却直接截断
    monkeypatch.setattr(pan_client, "risk_cooldown_remaining", lambda account_id=None: 30)
    res_cd = pan_tree.walk_media_tree("100", "/root", max_dirs=10)
    assert res_cd["truncated"] is True
    assert res_cd["dirs"] == []

    # 验证 _collect_target_live_ids_sync 跳过把截断目录加入 reconciled_rids
    monkeypatch.setattr(pan_client, "risk_cooldown_remaining", lambda account_id=None: 0)
    monkeypatch.setattr(pan_client, "resolve_dir_cid", lambda _p: 999)
    monkeypatch.setattr(
        pan_client,
        "walk_media_tree",
        lambda _cid, _path, max_depth=4: {
            "files": [{"id": "v1"}],
            "bdmv_dirs": [],
            "visited_dirs": 5,
            "truncated": True,
        },
    )
    live_ids, reconciled_rids = scanner._collect_target_live_ids_sync(
        [{"id": 1, "source_dir": "/src", "target_dir": "/lib"}],
        ok_rule_ids={1},
    )
    assert 1 not in reconciled_rids
    assert live_ids == set()


# ---------------------------------------------------------------------------
# 3. STRM 自检 SSRF 防护、302 跳转 Location 脱敏与表单覆盖参数
# ---------------------------------------------------------------------------

def test_strm_check_ssrf_redirect_redaction_and_overrides(isolated_env, monkeypatch):
    """验证 check_strm_pipeline 拦截内网元数据地址、脱敏 302 Location 查询串并支持未保存表单覆盖。"""
    # 1) SSRF 拦截：本地 .strm 指向 169.254.169.254 必须被拒
    strm_dir = isolated_env["meta_dir"] / "test_ssrf"
    strm_dir.mkdir(parents=True, exist_ok=True)
    (strm_dir / "sample.strm").write_text("http://169.254.169.254/latest/meta-data/\n", encoding="utf-8")
    res_ssrf = strm_check.check_strm_pipeline(
        {
            "account_id": 1,
            "media_strm_openlist_url": "https://ol.example.com",
            "media_strm_openlist_mount": "/d/115",
            "media_local_meta_dir": "",
        }
    )
    assert res_ssrf["ok"] is False
    ssrf_step = next(s for s in res_ssrf["steps"] if s["key"] == "openlist_302")
    assert ssrf_step["ok"] is False
    assert "禁止" in ssrf_step["detail"] or "不合规" in ssrf_step["detail"] or "非法" in ssrf_step["detail"] or "不允许" in ssrf_step["detail"]

    # 2) 302 Location 签名参数脱敏（不回显 ?auth_key=TOP_SECRET_SIG）
    (strm_dir / "sample.strm").write_text(
        "https://ol.example.com/d/115/movie.mkv\n", encoding="utf-8"
    )

    class _FakeResp:
        def __init__(self, status_code, headers=None):
            self.status_code = status_code
            self.headers = headers or {}

    class _FakeClient:
        def __init__(self, *a, **kw):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def get(self, url, **kw):
            return _FakeResp(
                302,
                {"Location": "https://cdn.example.com/dl/file.mkv?auth_key=TOP_SECRET_SIG&expires=999#frag"},
            )

    monkeypatch.setattr(strm_check._strm(), "httpx", MagicMock(Client=_FakeClient))
    monkeypatch.setattr(strm_check, "validate_outbound_http_url", lambda url, *a, **kw: url)

    redacted = strm_check._redact_redirect_location(
        "https://cdn.example.com/dl/file.mkv?auth_key=TOP_SECRET_SIG&expires=999#frag"
    )
    assert "TOP_SECRET_SIG" not in redacted
    assert "auth_key" not in redacted
    assert redacted == "https://cdn.example.com/dl/file.mkv"

    # 3) 未保存表单覆盖参数生效且 302 跳转脱敏
    res_override = strm_check.check_strm_pipeline(
        {
            "account_id": 1,
            "_override_strm_keys": True,
            "media_strm_openlist_url": "https://unsaved.example.com",
            "media_strm_openlist_mount": "/d/custom_mount",
            "media_local_meta_dir": "",
        }
    )
    local_step = next(s for s in res_override["steps"] if s["key"] == "local_strm")
    step_302 = next(s for s in res_override["steps"] if s["key"] == "openlist_302")
    assert local_step["ok"] is True
    assert "unsaved.example.com" in local_step["detail"]
    assert "TOP_SECRET_SIG" not in json.dumps(res_override, ensure_ascii=False)
    assert "TOP_SECRET_SIG" not in step_302["detail"]


# ---------------------------------------------------------------------------
# 4. 跨工作区 media_local_meta_dir 隔离校验
# ---------------------------------------------------------------------------

def test_settings_rejects_cross_account_local_meta_dir(isolated_env, monkeypatch):
    """禁止把 media_local_meta_dir 指向 MEDIA_META_DIR 根目录或其他工作区 acc_{n} 目录。"""
    monkeypatch.setattr(media_worker, "is_system_running", lambda: True)
    meta_root = isolated_env["meta_dir"]
    acc1 = db.create_account("工作区1")
    acc2 = db.create_account("工作区2")
    client = _make_client()

    r1 = client.put(
        "/api/media/settings",
        json={"media_local_meta_dir": str(meta_root)},
        headers={"X-Account-Id": str(acc2["id"])},
    )
    assert r1.status_code == 400

    r2 = client.put(
        "/api/media/settings",
        json={"media_local_meta_dir": str(meta_root / f"acc_{acc1['id']}")},
        headers={"X-Account-Id": str(acc2["id"])},
    )
    assert r2.status_code == 400


# ---------------------------------------------------------------------------
# 5. 重复清理保留优先级、原盘跳过与 SQL LIKE 通配符转义
# ---------------------------------------------------------------------------

def test_dedupe_keep_priority_and_bdmv_skip():
    """已刮削入库文件 > 非中转路径 > 较深规范路径 > 较新时间；原盘目录自动跳过。"""
    for skip_name in ("BDMV", "bdmv", "CERTIFICATE", "VIDEO_TS", "_待清理重复"):
        assert skip_name.lower() in dedupe_worker._SKIP_DIR_NAMES

    items = [
        {"file_id": "1", "file_path": "/媒体库/_整理中/movie.mkv", "uptime": 500},
        {"file_id": "2", "file_path": "/媒体库/_待清理重复/movie.mkv", "uptime": 600},
        {"file_id": "3", "file_path": "/媒体库/电影/流浪地球 (2023)/流浪地球 (2023).mkv", "uptime": 100},
        {"file_id": "4", "file_path": "/媒体库/杂项/movie.mkv", "uptime": 900},
    ]
    ordered = dedupe_worker.prioritize_group_items(items, {"3"})
    assert ordered[0]["file_id"] == "3"


def test_scan_tree_and_index_like_escaping(isolated_env):
    """验证包含 % 和 _ 的路径不会误匹配其他目录。"""
    clause, params = scan_tree._path_clause("dir_50%", "/dir_50%/sub")
    assert "ESCAPE '\\'" in clause
    assert "\\_" in params[1] and "\\%" in params[1]

    db.execute(
        "INSERT INTO scan_dirs(account_id, cid, path, entry_count, last_scan_at) "
        "VALUES (1, 101, '/a_1%test', 1, ?)",
        (time.time(),),
    )
    db.execute(
        "INSERT INTO scan_dirs(account_id, cid, path, entry_count, last_scan_at) "
        "VALUES (1, 102, '/ax1yyytest', 1, ?)",
        (time.time(),),
    )
    est = scan_index.estimate_scope(["/a_1%test"])
    assert est["known"] is True
    assert est["dirs"] == 1


# ---------------------------------------------------------------------------
# 6. 状态统计、重试、撤销、提交风控冷却与缺失 TMDB Key 队列回退
# ---------------------------------------------------------------------------

def test_status_retry_undo_and_commit_guards(isolated_env, monkeypatch):
    """/api/media/status 排除 organize 任务；retry 拒绝 organize 任务；undo 忽略 auto_move；commit 拦截风控冷却。"""
    now = time.time()
    org_tid = db.execute(
        "INSERT INTO media_tasks(account_id, task_kind, orig_name, orig_path, status, created_at, updated_at) "
        "VALUES (1, 'organize', 'bad.mkv', '/src/bad.mkv', 'failed', ?, ?)",
        (now, now),
    )
    auto_rec_id = db.execute(
        "INSERT INTO organized_records(account_id, batch_id, file_id, orig_name, dest_name, status, action, undone, created_at) "
        "VALUES (1, 'am_batch', 'f_am', 'a.mkv', 'a.mkv', 'done', 'auto_move', 0, ?)",
        (now,),
    )

    monkeypatch.setattr(media_worker, "is_system_running", lambda: True)
    db.set_setting("running", True)
    db.set_setting("media_scrape_enabled", True)
    client = _make_client()

    st = client.get("/api/media/status").json()
    assert st["counts"]["failed"] == 0

    r_retry = client.post(f"/api/media/tasks/{org_tid}/retry")
    assert r_retry.status_code == 409

    undo_res = asyncio.run(media_worker.undo_organized(record_id=auto_rec_id))
    assert undo_res["ok"] is False

    db.execute(
        "INSERT INTO media_tasks(account_id, task_kind, orig_name, orig_path, status, selected_tmdb_id, created_at, updated_at) "
        "VALUES (1, 'scrape', 'm.mkv', '/lib/m.mkv', 'staged', 123, ?, ?)",
        (now, now),
    )
    monkeypatch.setattr(pan_client, "risk_cooldown_remaining", lambda account_id=None: 45)
    res_cd = media_worker.commit_staged_tasks(account_id=1)
    assert res_cd["ok"] is False
    assert res_cd["code"] == "risk_cooldown"


def test_scrape_commit_only_reverts_queued_to_staged_without_tmdb_key(isolated_env, monkeypatch):
    """commit_only 启动时若缺失 tmdb_api_key，须将 queued 回退为 staged 并写明原因，不静默卡死。"""
    now = time.time()
    tid = db.execute(
        "INSERT INTO media_tasks(account_id, task_kind, orig_name, orig_path, status, selected_tmdb_id, created_at, updated_at) "
        "VALUES (1, 'scrape', 'm.mkv', '/lib/m.mkv', 'queued', 999, ?, ?)",
        (now, now),
    )
    db.set_setting("media_scrape_enabled", True)
    db.set_setting("tmdb_api_key", "")
    monkeypatch.setattr(scrape, "is_system_running", lambda: True)
    monkeypatch.setattr(pan_client, "risk_cooldown_remaining", lambda account_id=None: 0)

    asyncio.run(scrape.execute_scrape_queue(mode="commit_only", account_id=1))
    row = db.query("SELECT status, error FROM media_tasks WHERE id=?", (tid,), one=True)
    assert row["status"] == "staged"
    assert "TMDB" in (row["error"] or "")


# ---------------------------------------------------------------------------
# 7. STRM 重建多扩展名剧集组 + unchanged 统计
# ---------------------------------------------------------------------------

def test_strm_rebuild_uses_organized_record_ext_and_unchanged(isolated_env):
    """多扩展名同剧合并组查 organized_records 真实扩展名，且支持 unchanged 计数。"""
    meta_dir = isolated_env["meta_dir"] / "狂飙 (2023) [tmdbid=1]"
    meta_dir.mkdir(parents=True, exist_ok=True)
    now = time.time()
    db.execute(
        "INSERT INTO media_tasks(account_id, task_kind, orig_name, orig_path, target_path, target_name, "
        "selected_title, selected_year, selected_kind, selected_tmdb_id, status, local_meta_dir, parsed_json, created_at, updated_at) "
        "VALUES (1, 'scrape', '狂飙.S01E01.mp4', '/src/狂飙.S01E01.mp4', ?, '狂飙 - S01E01.mkv', "
        "'狂飙', '2023', 'tv', 1, 'done', ?, ?, ?, ?)",
        (str(meta_dir), str(meta_dir),
         json.dumps({"_grouped_items": [{"file_id": "101", "orig_name": "狂飙.S01E01.mp4"}]}),
         now, now),
    )
    db.execute(
        "INSERT INTO organized_records(account_id, batch_id, file_id, orig_name, dest_name, dest_path, status, action, undone, created_at) "
        "VALUES (1, 'b1', '101', '狂飙.S01E01.mp4', '狂飙 - S01E01.mkv', ?, 'done', 'scrape', 0, ?)",
        (str(meta_dir), now),
    )

    settings = {
        "account_id": 1,
        "media_strm_openlist_url": "https://ol.example.com",
        "media_strm_openlist_mount": "/d/115",
        "media_strm_pan_root": "",
    }
    r1 = strm.rebuild_all_strm(settings, account_id=1)
    assert r1["files"] == 1
    assert r1["unchanged"] == 0
    assert (meta_dir / "狂飙 - S01E01.strm").exists()

    r2 = strm.rebuild_all_strm(settings, account_id=1)
    assert r2["files"] == 0
    assert r2["unchanged"] == 1


# ---------------------------------------------------------------------------
# 8. TMDB 多季首播年份兼容与解析器边界
# ---------------------------------------------------------------------------

def test_tmdb_scoring_season_year():
    """多季剧携带首播年份匹配新季年份不扣分。"""
    parsed = media_parser.ParsedMedia(
        title="凡人修仙传",
        year="2024",
        media_type="tv",
        season=2,
        episode=10,
    )
    detail = {
        "id": 1001,
        "name": "凡人修仙传",
        "original_name": "A Record of a Mortal's Journey to Immortality",
        "first_air_date": "2020-07-25",
        "seasons": [
            {"season_number": 1, "air_date": "2020-07-25", "episode_count": 20},
            {"season_number": 2, "air_date": "2024-06-01", "episode_count": 52},
        ],
        "vote_average": 8.5,
        "popularity": 50.0,
        "overview": "修仙动画",
    }
    sc = tmdb_scraper.score_candidate(detail, "tv", parsed)
    assert not any("年份偏差" in r for r in sc["reasons"])
    assert sc["score"] >= 80.0


def test_media_parser_part_and_episode_edges():
    """「上集/下集」识别为剧集分集，「世界第一」不被误判为分部词。"""
    p_ep = media_parser.parse_media_filename("凡人修仙传 上集.mp4")
    assert p_ep.media_type == "tv"
    assert p_ep.episode == 1

    p_ep2 = media_parser.parse_media_filename("凡人修仙传 下集.mp4")
    assert p_ep2.media_type == "tv"
    assert p_ep2.episode == 2

    p_world = media_parser.parse_media_filename("世界第一 (2024).mkv")
    assert p_world.part == ""


# ---------------------------------------------------------------------------
# 9. URL 安全（组播 / 0.0.0.0/8）& 纠偏季目录查找 & 海报版本号
# ---------------------------------------------------------------------------

def test_url_safety_blocks_multicast_and_zero_net():
    assert url_safety._blocked_ip(ipaddress.ip_address("224.0.0.1")) is True
    assert url_safety._blocked_ip(ipaddress.ip_address("0.1.2.3")) is True
    assert url_safety._blocked_ip(ipaddress.ip_address("169.254.169.254")) is True


def test_rebind_season_lookup_and_poster_ver(isolated_env, monkeypatch):
    """当 target_path 为 Season 02 时，纠偏可安全定位；meta/inspect 返回 poster_ver。"""
    monkeypatch.setattr(pan_client, "resolve_dir_cid", lambda p: 2001)
    monkeypatch.setattr(pan_client, "pace_factor", lambda: 0)
    monkeypatch.setattr(
        pan_client,
        "list_entries",
        lambda cid, limit=2000, **kw: (
            [{"id": "ep_fid", "name": "ep1.mkv", "is_dir": False}]
            if int(cid) == 2002
            else [{"id": "2002", "name": "Season 02", "is_dir": True}]
        ),
    )
    live = rebind._locate_live_files_sync(
        {
            "target_path": "/剧集/凡人修仙传 (2020)",
            "target_name": "ep1.mkv",
            "parsed_json": "{}",
        }
    )
    assert "ep_fid" in live

    meta_dir = isolated_env["meta_dir"] / "test_movie"
    meta_dir.mkdir(parents=True, exist_ok=True)
    (meta_dir / "poster.jpg").write_bytes(b"\xff\xd8\xff\xe0FAKEJPEG")
    now = time.time()
    tid = db.execute(
        "INSERT INTO media_tasks(account_id, task_kind, orig_name, orig_path, status, local_meta_dir, created_at, updated_at) "
        "VALUES (1, 'scrape', 'm.mkv', '/lib/m.mkv', 'done', ?, ?, ?)",
        (str(meta_dir), now, now),
    )
    client = _make_client()
    r = client.get("/api/media/meta/inspect", params={"task_id": tid})
    assert r.status_code == 200
    data = r.json()
    assert data["has_poster"] is True
    assert isinstance(data["poster_ver"], int) and data["poster_ver"] > 0
