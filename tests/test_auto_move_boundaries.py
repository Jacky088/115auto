"""自动归档分类联动边界优化测试集。

覆盖：
- 转存目录为规则源目录一级子目录时的目录名兜底反查
- 分类认领只统计真正会执行的有效规则（停用/云下载目录失效/精确模式无关键词不占坑）
- 云下载目录模式根目录单文件兜底开关（默认关闭）
- 目录映射改名/删除同步 auto_move_rules.category，并返回联动结果
- 规则保存源目录/陈旧分类提示 + 混合规则源目录识别 + 批量补全分类
- 云下载记录支持按当前规则改判
- 落盘条目匹配（并列最高分放弃）与历史记录 dest_ids/dest_cid 补全
- 云下载完成无 file_id 时按名称兜底定位落盘条目并写 dest_cid
- 整理账本按分类筛选
"""
import asyncio
import json
import os
import sys
import tempfile
import time
from unittest.mock import MagicMock, patch

import pytest
from fastapi import HTTPException

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ["DATA_DIR"] = tempfile.mkdtemp(prefix="autosave_test_ambnd_")

from backend import database as db
from backend.api import manage
from backend.core import classifier, dest_match
from backend.pan115 import client as pan
from backend.worker import jobs
from backend.worker.jobs import auto_move_category as amc
from backend.worker.jobs import dest_backfill
from backend.worker.jobs import offline as offline_job

AID = 1


@pytest.fixture(autouse=True)
def _init_db():
    db.init()
    yield


def _clean():
    db.execute("DELETE FROM auto_move_rules")
    db.execute("DELETE FROM transfers WHERE share_code LIKE 'amb%' OR share_code LIKE 'offamb%'"
               " OR share_code LIKE 'magnet:?xt=urn:btih:amb%'")
    db.execute("DELETE FROM organized_records WHERE action='auto_move'")
    db.execute("DELETE FROM rules WHERE account_id=? AND pattern='雪中悍刀行'", (AID,))


def _restore_default_routes():
    db.execute("DELETE FROM routes WHERE account_id=?", (AID,))
    for cat, d in db.DEFAULT_ROUTES:
        db.execute("INSERT OR IGNORE INTO routes(account_id,category,target_dir,offline_dir) VALUES(?,?,?,'')",
                   (AID, cat, d))


def test_category_context_parent_folder_fallback():
    _clean()
    try:
        now = time.time()
        db.execute(
            "INSERT INTO transfers(account_id,kind,share_code,title,category,target_dir,status,dest_ids,created_at,finished_at)"
            " VALUES(1,'share','amb1','x','动漫','/最近接收/动漫','success','[\"91\"]',?,?)", (now, now))
        by_id, by_folder = amc.build_transfer_category_context(AID, "/最近接收")
        assert by_id == {}
        assert by_folder == {"动漫": "动漫"}
        assert amc.build_transfer_category_map(AID, "/最近接收") == {}

        db.execute(
            "INSERT INTO transfers(account_id,kind,share_code,title,category,target_dir,status,dest_ids,created_at,finished_at)"
            " VALUES(1,'share','amb2','y','电视剧','/最近接收','success','[\"92\"]',?,?)", (now, now))
        by_id2, by_folder2 = amc.build_transfer_category_context(AID, "/最近接收")
        assert by_id2 == {"92": "电视剧"}
        assert by_folder2 == {"动漫": "动漫"}
    finally:
        _clean()


def test_engine_uses_folder_fallback_category():
    mock_client = MagicMock()
    mock_client.fs_move.return_value = {"state": True}

    def fake_entries(cid, limit=2000):
        if cid == 100:
            return [{"id": "150", "name": "动漫", "is_dir": True}]
        if cid == 150:
            return [{"id": "151", "name": "雪中悍刀行.S01E01.mkv", "is_dir": False}]
        if cid == 210:
            return [{"id": "211", "name": "雪中悍刀行", "is_dir": True}]
        return []

    def fake_mkdirs(path):
        return {"/最近接收": 100, "/动漫": 210}.get(path, 0)

    def run(rule_cat):
        moved: list = []
        skips: dict = {}
        with patch.object(pan, "_get_client", return_value=mock_client), \
             patch.object(pan, "mkdirs", side_effect=fake_mkdirs), \
             patch.object(pan, "resolve_dir_cid", side_effect=fake_mkdirs), \
             patch.object(pan, "list_file_names", return_value=set()), \
             patch.object(pan, "list_entries", side_effect=fake_entries), \
             patch.object(pan, "pace_factor", return_value=1), \
             patch("time.sleep", return_value=None):
            mock_client.fs_move.reset_mock()
            cnt, _ = pan.move_matched_files_for_rule(
                "/最近接收", "/动漫", mode="library", scan_subdirs=True,
                season_folder=False, dedup_by_episode=False,
                moved_out=moved, skip_stats_out=skips,
                rule_category=rule_cat, category_by_folder={"动漫": "动漫"})
        return cnt, moved, skips

    cnt, moved, _ = run("动漫")
    assert cnt == 1 and moved[0]["dest_cid"] == 211
    cnt2, moved2, skips2 = run("电视剧")
    assert cnt2 == 0 and moved2 == [] and skips2.get("category") == 1


def test_claimed_categories_ignores_invalid_rules():
    claimed = amc.claimed_categories_by_source([
        {"source_dir": "/最近接收", "category": "动漫", "enabled": 0},
        {"source_dir": "/已失效云目录", "category": "电影", "dir_match": 1},
        {"source_dir": "/最近接收", "category": "电视剧", "mode": "exact", "keyword": "", "target_dir": "/"},
        {"source_dir": "/最近接收", "category": "综艺", "mode": "exact", "keyword": "",
         "target_dir": "/动漫/雪中悍刀行"},
        {"source_dir": "/云下载", "category": "短剧", "dir_match": 1},
    ], cloud_dirs=["/云下载"], global_mode="library")
    assert claimed == {"/最近接收": {"综艺"}, "/云下载": {"短剧"}}

    # 未传 cloud_dirs 时保持历史口径（不按云下载目录剔除）
    claimed2 = amc.claimed_categories_by_source([
        {"source_dir": "/云下载", "category": "电影", "dir_match": 1},
    ])
    assert claimed2 == {"/云下载": {"电影"}}


def test_dir_match_root_file_fallback_toggle():
    mock_client = MagicMock()
    mock_client.fs_move.return_value = {"state": True}
    big = 1024 * 1024 * 1024

    def fake_entries(cid, limit=2000):
        if cid == 100:
            return [{"id": "r1", "name": "雪中悍刀行.S01E01.mkv", "is_dir": False, "size": big}]
        if cid == 210:
            return [{"id": "211", "name": "雪中悍刀行", "is_dir": True}]
        return []

    def fake_mkdirs(path):
        return {"/云下载": 100, "/动漫": 210}.get(path, 0)

    def run(flag):
        moved: list = []
        skips: dict = {}
        with patch.object(pan, "_get_client", return_value=mock_client), \
             patch.object(pan, "mkdirs", side_effect=fake_mkdirs), \
             patch.object(pan, "resolve_dir_cid", side_effect=fake_mkdirs), \
             patch.object(pan, "list_file_names", return_value=set()), \
             patch.object(pan, "list_entries", side_effect=fake_entries), \
             patch.object(pan, "pace_factor", return_value=1), \
             patch("time.sleep", return_value=None):
            mock_client.fs_move.reset_mock()
            cnt, _ = pan.move_matched_files_for_rule(
                "/云下载", "/动漫", mode="library", scan_subdirs=True,
                season_folder=False, dedup_by_episode=False,
                moved_out=moved, skip_stats_out=skips,
                match_by_dir=True, allow_english=True, dir_match_root_files=flag)
        return cnt, moved

    assert run(False)[0] == 0
    cnt, moved = run(True)
    assert cnt == 1 and moved[0]["dest_cid"] == 211


def test_routes_save_syncs_auto_move_rule_categories():
    _clean()
    try:
        db.execute("DELETE FROM routes WHERE account_id=?", (AID,))
        db.execute("INSERT INTO routes(account_id,category,target_dir,offline_dir) VALUES(1,'电视剧','/电视剧','')")
        db.execute("INSERT INTO routes(account_id,category,target_dir,offline_dir) VALUES(1,'电影','/电影','')")
        db.insert(
            "INSERT INTO auto_move_rules(source_dir,target_dir,keyword,mode,category,enabled,created_at,last_moved_count)"
            " VALUES('/最近接收','/电视剧','','library','电视剧',1,?,0)", (time.time(),))
        db.insert(
            "INSERT INTO auto_move_rules(source_dir,target_dir,keyword,mode,category,enabled,created_at,last_moved_count)"
            " VALUES('/最近接收','/电影','','library','电影',1,?,0)", (time.time(),))

        refs = manage.get_rules()["auto_move_categories"]
        assert refs.get("电视剧") == 1 and refs.get("电影") == 1

        res = manage.save_rules({"routes": [
            {"category": "剧集", "target_dir": "/电视剧", "offline_dir": ""},
        ]})
        sync = res["auto_move_sync"]
        assert any(x["from"] == "电视剧" and x["to"] == "剧集" and x["rules"] == 1 for x in sync["renamed"])
        assert any(x["category"] == "电影" and x["rules"] == 1 for x in sync["cleared"])
        cats = {r["category"] for r in db.query("SELECT category FROM auto_move_rules")}
        assert cats == {"剧集", ""}
    finally:
        _clean()
        _restore_default_routes()


def test_rule_save_warning_and_batch_category():
    _clean()
    try:
        db.execute("INSERT OR IGNORE INTO routes(account_id,category,target_dir,offline_dir) VALUES(1,'动漫','/媒体库/动漫','')")
        res = manage.save_auto_move_rule({
            "source_dir": "/最近接收", "target_dir": "/动漫", "mode": "library", "category": "动漫"})
        assert res["ok"] is True and "/最近接收" in res["warning"]
        res2 = manage.save_auto_move_rule({
            "source_dir": "/媒体库/动漫", "target_dir": "/动漫", "mode": "library", "category": "动漫"})
        assert res2["warning"] == ""
        manage.save_auto_move_rule({
            "source_dir": "/媒体库/动漫", "target_dir": "/电影", "mode": "library"})
        data = manage.get_auto_move_rules()
        assert "/媒体库/动漫" in data["mixed_sources"]

        out = manage.batch_set_auto_move_category({"source_dir": "/媒体库/动漫", "category": "动漫"})
        assert out["updated"] == 1
        rules = [r for r in manage.get_auto_move_rules()["rules"] if r["source_dir"] == "/媒体库/动漫"]
        assert all(r["category"] == "动漫" for r in rules)
        assert "/媒体库/动漫" not in manage.get_auto_move_rules()["mixed_sources"]

        with pytest.raises(HTTPException):
            manage.batch_set_auto_move_category({"source_dir": "/媒体库/动漫", "category": "不存在的分类"})
    finally:
        _clean()
        db.execute("DELETE FROM routes WHERE account_id=? AND category='动漫' AND target_dir='/媒体库/动漫'", (AID,))


def test_reclassify_offline_record():
    _clean()
    try:
        db.execute(
            "INSERT OR IGNORE INTO routes(account_id,category,target_dir,offline_dir)"
            " VALUES(1,'动漫','/媒体库/动漫','/云下载-动漫')")
        db.execute(
            "INSERT INTO rules(account_id,pattern,category,priority,enabled,scope,channels)"
            " VALUES(1,'雪中悍刀行','动漫',1,1,'full','')")
        classifier.invalidate(AID)
        tid = db.insert(
            "INSERT INTO transfers(account_id,kind,share_code,share_url,title,category,target_dir,status,created_at,finished_at)"
            " VALUES(1,'offline','magnet:?xt=urn:btih:ambx','magnet:?xt=urn:btih:ambx&dn=x',"
            "'雪中悍刀行.S01E01.mkv','电影','/云下载','success',?,?)", (time.time(), time.time()))
        res = manage.reclassify_transfer(tid)
        assert res["category"] == "动漫" and res["target_dir"] == "/云下载-动漫" and res["affected"] == 1
        row = db.query("SELECT category, target_dir FROM transfers WHERE id=?", (tid,), one=True)
        assert row["category"] == "动漫" and row["target_dir"] == "/云下载-动漫"

        tid2 = db.insert(
            "INSERT INTO transfers(account_id,kind,share_code,share_url,title,category,target_dir,status,created_at)"
            " VALUES(1,'offline','magnet:?xt=urn:btih:amby','magnet:?xt=urn:btih:amby',"
            "'雪中悍刀行.S01E02.mkv','电影','/云下载','submitted',?)", (time.time(),))
        with pytest.raises(HTTPException):
            manage.reclassify_transfer(tid2)
    finally:
        _clean()
        classifier.invalidate(AID)
        db.execute("DELETE FROM routes WHERE account_id=? AND category='动漫' AND offline_dir='/云下载-动漫'", (AID,))


def test_pick_dest_entry_and_backfill():
    assert dest_match.pick_dest_entry(
        [{"id": "1", "name": "雪中悍刀行 第一季"}, {"id": "2", "name": "雪中悍刀行 第二季"}],
        ["雪中悍刀行.S01E01.mkv"]) is None
    picked = dest_match.pick_dest_entry(
        [{"id": "500", "name": "雪中悍刀行 (2026)"}, {"id": "600", "name": "其他剧"}],
        ["雪中悍刀行.S01E01.1080p.mkv"])
    assert picked and picked["id"] == "500"

    _clean()
    try:
        db.execute(
            "INSERT INTO transfers(account_id,kind,share_code,title,category,target_dir,status,created_at)"
            " VALUES(1,'share','ambbf1','雪中悍刀行.S01E01.1080p.mkv','动漫','/最近接收','success',?)",
            (time.time(),))
        with patch.object(pan, "resolve_dir_cid", return_value=100), \
             patch.object(pan, "list_entries", return_value=[
                 {"id": "500", "name": "雪中悍刀行 (2026)", "is_dir": True},
                 {"id": "600", "name": "其他剧", "is_dir": True}]):
            stats = dest_backfill.backfill_dest_ids(AID, limit=1)
        assert stats["scanned"] == 1 and stats["updated"] == 1
        row = db.query("SELECT dest_ids, dest_cid FROM transfers WHERE share_code='ambbf1'", one=True)
        assert json.loads(row["dest_ids"]) == ["500"] and row["dest_cid"] == 100
    finally:
        _clean()


def test_dest_match_episode_disambiguation():
    """同剧多集：标题带集号/SxxEyy 时必须排除其他集，避免并列放弃或误配。"""
    entries = [
        {"id": "125", "name": "新聊斋.S01E25.第25集.2160p.WEB-DL.H265.DDP5.1.mkv"},
        {"id": "126", "name": "新聊斋.S01E26.第26集.2160p.WEB-DL.H265.DDP5.1.mkv"},
    ]
    p26 = dest_match.pick_dest_entry(entries, ["新聊斋 (2026) S01E26"])
    assert p26 and p26["id"] == "126"
    p25 = dest_match.pick_dest_entry(entries, ["新聊斋 (2026) S01E25"])
    assert p25 and p25["id"] == "125"
    # 中文第x集 与 SxxEyy 互认
    p26_cn = dest_match.pick_dest_entry(entries, ["新聊斋 第26集"])
    assert p26_cn and p26_cn["id"] == "126"
    # 集号冲突直接否决
    assert dest_match.best_score(entries[0]["name"], ["新聊斋 (2026) S01E26"]) == 0
    # 季号冲突否决
    assert dest_match.best_score("新聊斋.S01E01.第1集.1080p.mkv", ["新聊斋 (2026) S02E01"]) == 0


def test_backfill_dest_ids_disambiguates_same_drama_episodes():
    """多条同剧未补全记录同时存在于目标目录时，按集号精确回填到各自条目。"""
    _clean()
    try:
        now = time.time()
        for code, title in (("ambep25", "新聊斋 (2026) S01E25"), ("ambep26", "新聊斋 (2026) S01E26")):
            db.execute(
                "INSERT INTO transfers(account_id,kind,share_code,title,category,target_dir,status,created_at)"
                " VALUES(1,'share',?,?,'电视剧','/最近接收','success',?)",
                (code, title, now),
            )
        entries = [
            {"id": "125", "name": "新聊斋.S01E25.第25集.2160p.WEB-DL.H265.DDP5.1.mkv", "is_dir": False},
            {"id": "126", "name": "新聊斋.S01E26.第26集.2160p.WEB-DL.H265.DDP5.1.mkv", "is_dir": False},
        ]
        with patch.object(pan, "resolve_dir_cid", return_value=100), \
             patch.object(pan, "list_entries", return_value=entries), \
             patch.object(dest_backfill.time, "sleep", lambda *_: None):
            stats = dest_backfill.backfill_dest_ids(AID, limit=2)
        assert stats["scanned"] == 2 and stats["updated"] == 2 and stats["unmatched"] == 0
        r25 = db.query("SELECT dest_ids FROM transfers WHERE share_code='ambep25'", one=True)
        r26 = db.query("SELECT dest_ids FROM transfers WHERE share_code='ambep26'", one=True)
        assert json.loads(r25["dest_ids"]) == ["125"]
        assert json.loads(r26["dest_ids"]) == ["126"]
    finally:
        _clean()


def test_offline_check_fallback_resolves_file_id_and_dest_cid():
    _clean()
    try:
        tid = db.insert(
            "INSERT INTO transfers(account_id,kind,share_code,share_url,title,category,target_dir,status,created_at)"
            " VALUES(1,'offline','offamb1','magnet:?xt=urn:btih:abc123','雪中悍刀行','动漫','/云下载','submitted',?)",
            (time.time(),))
        job = dict(db.query("SELECT * FROM transfers WHERE id=?", (tid,), one=True))
        fake_task = [{"info_hash": "abc123", "name": "雪中悍刀行.S01E01.mkv",
                      "percentDone": 100, "status": 2, "size": 200 * 1024 * 1024}]
        with patch.object(pan, "task_list_all", return_value=fake_task), \
             patch.object(pan, "resolve_dir_cid", return_value=100), \
             patch.object(pan, "list_entries", return_value=[
                 {"id": "777", "name": "雪中悍刀行", "is_dir": True}]), \
             patch.object(jobs, "notify_transfer", new=lambda *a, **k: None), \
             patch.object(jobs, "check_space_alert", new=lambda *a, **k: None), \
             patch("backend.worker.media_worker.notify_new_media_for_scrape", new=lambda *a, **k: None):
            asyncio.run(offline_job._check_account_offline(AID, [job]))
        row = db.query("SELECT status, dest_ids, dest_cid FROM transfers WHERE id=?", (tid,), one=True)
        assert row["status"] == "success"
        assert json.loads(row["dest_ids"]) == ["777"]
        assert row["dest_cid"] == 100
    finally:
        _clean()


def test_ledger_records_category_filter():
    _clean()
    try:
        now = time.time()
        db.execute(
            "INSERT INTO organized_records(account_id,task_id,file_id,orig_name,dest_path,action,category,undone,created_at)"
            " VALUES(1,0,'f1','a.mkv','/动漫/雪中悍刀行/a.mkv','auto_move','动漫',0,?)", (now,))
        db.execute(
            "INSERT INTO organized_records(account_id,task_id,file_id,orig_name,dest_path,action,category,undone,created_at)"
            " VALUES(1,0,'f2','b.mkv','/电影/b.mkv','auto_move','电影',0,?)", (now,))
        res = manage.list_auto_move_records(category="动漫")
        assert res["total"] == 1 and res["items"][0]["category"] == "动漫"
        assert set(res["categories"]) >= {"动漫", "电影"}
    finally:
        _clean()
