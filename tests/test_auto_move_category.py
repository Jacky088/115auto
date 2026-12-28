"""自动归档「转存分类联动」测试集。

覆盖：
- scan_candidate_files 记录文件所属顶层条目 id（分类反查依据）
- 转存记录 dest_ids/category → 顶层条目分类映射（含多记录新者优先、目录过滤）
- 限定分类规则只认领对应分类文件、未知分类不误移、分类消歧绕过同名歧义拦截
- 未限定分类规则自动避开同源目录显式分类规则认领的分类（与规则顺序无关）
- 自动归档执行 / 预览向引擎透传分类参数；规则 API 保存/校验分类
"""
import asyncio
import json
import os
import sys
import tempfile
import time
from unittest.mock import MagicMock, patch

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ["DATA_DIR"] = tempfile.mkdtemp(prefix="autosave_test_amcat_")

from backend import database as db
from backend.core import transfer_gate
from backend.pan115 import auto_move_exec
from backend.pan115 import client as pan
from backend.worker import jobs
from backend.worker.jobs import auto_move_category as amc
from backend.api import manage

AID = 1


@pytest.fixture(autouse=True)
def _init_db():
    db.init()
    yield


def _cleanup():
    db.execute("DELETE FROM auto_move_rules")
    db.execute("DELETE FROM transfers WHERE share_code LIKE 'amcat%'")
    db.execute("DELETE FROM organized_records WHERE action='auto_move'")


def _seed_transfer(code, category, dest_ids, target_dir="/最近接收", finished_at=None, aid=AID):
    now = time.time()
    db.execute(
        "INSERT INTO transfers(account_id,kind,share_code,title,category,target_dir,status,"
        "dest_ids,created_at,finished_at) VALUES(?,?,?,?,?,?,?,?,?,?)",
        (aid, "share", code, "雪中悍刀行", category, target_dir, "success",
         json.dumps(dest_ids), now, finished_at if finished_at is not None else now),
    )


def test_scan_candidate_files_records_top_id():
    """根目录文件用自身 id；子目录内文件继承一级目录（顶层条目）id。"""
    tree = {
        100: [
            {"id": "r1", "name": "雪中悍刀行.mkv", "is_dir": False},
            {"id": "500", "name": "雪中悍刀行 (2026)", "is_dir": True},
        ],
        500: [
            {"id": "f1", "name": "雪中悍刀行.S01E01.mkv", "is_dir": False},
            {"id": "600", "name": "Season 1", "is_dir": True},
        ],
        600: [
            {"id": "f2", "name": "雪中悍刀行.S01E02.mkv", "is_dir": False},
        ],
    }

    def fake_entries(cid, limit=2000, sleep_sec=0.0):
        return tree.get(cid, [])

    files = auto_move_exec.scan_candidate_files(100, True, 2, fake_entries)
    by_name = {f["name"]: f for f in files}
    assert by_name["雪中悍刀行.mkv"]["_top_id"] == "r1"
    assert by_name["雪中悍刀行.S01E01.mkv"]["_top_id"] == "500"
    assert by_name["雪中悍刀行.S01E02.mkv"]["_top_id"] == "500"


def test_build_category_map_and_claimed_helpers():
    _cleanup()
    try:
        _seed_transfer("amcat1", "动漫", ["9001"], finished_at=1000.0)
        _seed_transfer("amcat2", "电视剧", ["9002"], finished_at=900.0)
        _seed_transfer("amcat3", "电影", ["9003"], target_dir="/其他", finished_at=1100.0)
        _seed_transfer("amcat4", "", ["9004"], finished_at=1200.0)
        # 同一顶层条目在更新记录中改判分类：新记录优先
        _seed_transfer("amcat5", "综艺", ["9001"], finished_at=2000.0)

        cmap = amc.build_transfer_category_map(AID, "/最近接收/")
        assert cmap == {"9001": "综艺", "9002": "电视剧"}

        claimed = amc.claimed_categories_by_source([
            {"source_dir": "/最近接收", "category": "动漫"},
            {"source_dir": "/最近接收/", "category": ""},
            {"source_dir": "/下载", "category": "电影"},
        ])
        assert claimed == {"/最近接收": {"动漫"}, "/下载": {"电影"}}
        assert amc.rule_category_args({"source_dir": "/最近接收", "category": ""}, claimed) == ("", {"动漫"})
        assert amc.rule_category_args({"source_dir": "/最近接收", "category": "动漫"}, claimed) == ("动漫", set())
    finally:
        _cleanup()


def _engine_harness():
    """两库同名场景：/电视剧 与 /动漫 下均有「雪中悍刀行」；源目录下有一个转存文件夹 9001。"""
    mock_client = MagicMock()
    mock_client.fs_move.return_value = {"state": True}

    def fake_entries(cid, limit=2000):
        if cid == 100:
            return [{"id": "9001", "name": "雪中悍刀行 (2026)", "is_dir": True}]
        if cid == 9001:
            return [
                {"id": "9101", "name": "雪中悍刀行.S01E01.mkv", "is_dir": False},
                {"id": "9102", "name": "雪中悍刀行.mkv", "is_dir": False},
            ]
        if cid == 200:
            return [{"id": "201", "name": "雪中悍刀行", "is_dir": True}]
        if cid == 210:
            return [{"id": "211", "name": "雪中悍刀行", "is_dir": True}]
        return []

    def fake_mkdirs(path):
        return {"/最近接收": 100, "/电视剧": 200, "/动漫": 210}.get(path, 0)

    return mock_client, fake_entries, fake_mkdirs


def _run_rule(target_dir, **kwargs):
    mock_client, fake_entries, fake_mkdirs = _engine_harness()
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
        cnt, _samples = pan.move_matched_files_for_rule(
            "/最近接收", target_dir, mode="library", scan_subdirs=True,
            season_folder=False, dedup_by_episode=False,
            moved_out=moved, skip_stats_out=skips, **kwargs)
    return cnt, moved, skips, mock_client


def test_rule_category_matches_only_its_category_and_bypasses_ambiguity():
    cmap = {"9001": "动漫"}
    amb = {"雪中悍刀行"}

    # 电视剧规则（分类=电视剧）：动漫文件全部跳过，不误入电视剧库
    cnt, moved, skips, _ = _run_rule(
        "/电视剧", rule_category="电视剧", category_by_top_id=cmap, ambiguous_kws=amb)
    assert cnt == 0 and moved == []
    assert skips.get("category") == 2

    # 动漫规则（分类=动漫）：两类文件都命中动漫库；无集数裸文件也因分类消歧不再被同名歧义拦截
    cnt, moved, skips, _ = _run_rule(
        "/动漫", rule_category="动漫", category_by_top_id=cmap, ambiguous_kws=amb)
    assert cnt == 2
    assert {m["id"] for m in moved} == {"9101", "9102"}
    assert all(m["dest_cid"] == 211 for m in moved)
    assert skips.get("ambiguous", 0) == 0

    # 未知分类（无落盘记录/来源不明）：限定分类规则不移动，留在源目录
    cnt, moved, skips, _ = _run_rule(
        "/动漫", rule_category="动漫", category_by_top_id={}, ambiguous_kws=amb)
    assert cnt == 0 and skips.get("category") == 2


def test_unfiltered_rule_excludes_categories_claimed_by_explicit_rules():
    cmap = {"9001": "动漫"}
    cnt, moved, skips, _ = _run_rule(
        "/电视剧", rule_category="", category_by_top_id=cmap, exclude_categories={"动漫"})
    assert cnt == 0 and skips.get("category") == 2

    # 无任何分类联动参数时保持历史行为：带集数文件移动、无集数裸文件触发同名歧义拦截
    cnt, moved, skips, _ = _run_rule("/电视剧", ambiguous_kws={"雪中悍刀行"})
    assert cnt == 1 and [m["id"] for m in moved] == ["9101"]
    assert skips.get("ambiguous") == 1


def test_execute_auto_move_passes_category_context():
    _cleanup()
    try:
        db.execute(
            "INSERT OR IGNORE INTO routes(account_id,category,target_dir,offline_dir) VALUES(1,'动漫','/媒体库/动漫','')")
        db.insert(
            "INSERT INTO auto_move_rules(source_dir,target_dir,keyword,mode,category,enabled,created_at,last_run_at,last_moved_count)"
            " VALUES('/最近接收','/电视剧','','library','电视剧',1,?,NULL,0)", (time.time(),))
        db.insert(
            "INSERT INTO auto_move_rules(source_dir,target_dir,keyword,mode,category,enabled,created_at,last_run_at,last_moved_count)"
            " VALUES('/最近接收','/动漫','','library','动漫',1,?,NULL,0)", (time.time(),))
        db.insert(
            "INSERT INTO auto_move_rules(source_dir,target_dir,keyword,mode,category,enabled,created_at,last_run_at,last_moved_count)"
            " VALUES('/最近接收','/电影','','library','',1,?,NULL,0)", (time.time(),))
        _seed_transfer("amcat9", "动漫", ["9001"])

        db.set_setting("running", True)
        db.set_account_setting(AID, "auto_move_enabled", True)
        db.set_setting("auto_move_notify", False)

        calls: list[dict] = []

        def fake_move(*args, **kwargs):
            calls.append({"args": args, "kwargs": kwargs})
            return 0, []

        async def fake_drain(*args, **kwargs):
            return True

        async def scenario():
            with patch.object(transfer_gate, "try_begin_exclusive", return_value=(True, "")), \
                 patch.object(transfer_gate, "prepare_and_drain_transfers", fake_drain), \
                 patch.object(pan, "move_matched_files_for_rule", side_effect=fake_move), \
                 patch.object(jobs, "notify", new=lambda *a, **k: None):
                return await jobs.execute_auto_move(trigger="manual", account_id=AID)

        res = asyncio.run(scenario())
        assert res.get("ok") is True, res
        assert len(calls) == 3
        by_target = {c["args"][1]: c["kwargs"] for c in calls}

        assert by_target["/电视剧"]["rule_category"] == "电视剧"
        assert by_target["/电视剧"]["exclude_categories"] == set()
        assert by_target["/动漫"]["rule_category"] == "动漫"
        assert by_target["/电影"]["rule_category"] == ""
        assert by_target["/电影"]["exclude_categories"] == {"电视剧", "动漫"}
        for kw in by_target.values():
            assert kw["category_by_top_id"] == {"9001": "动漫"}
    finally:
        db.set_setting("running", False)
        db.set_account_setting(AID, "auto_move_enabled", False)
        _cleanup()


def test_dir_match_cloud_download_category_linkage():
    """云下载目录模式（按任务子目录名匹配）同样受转存分类联动约束与同名歧义消歧。"""
    mock_client = MagicMock()
    mock_client.fs_move.return_value = {"state": True}

    def fake_entries(cid, limit=2000):
        if cid == 100:
            return [{"id": "150", "name": "【广告www..】 雪中悍刀行[简繁英字幕]", "is_dir": True}]
        if cid == 150:
            return [{"id": "951", "name": "Snow.S01E01.1080p.mkv", "is_dir": False,
                     "size": 1024 * 1024 * 1024}]
        if cid == 200:
            return [{"id": "201", "name": "雪中悍刀行", "is_dir": True}]
        if cid == 210:
            return [{"id": "211", "name": "雪中悍刀行", "is_dir": True}]
        return []

    def fake_mkdirs(path):
        return {"/云下载": 100, "/电视剧": 200, "/动漫": 210}.get(path, 0)

    def run(target, rule_cat):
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
                "/云下载", target, mode="library", scan_subdirs=True,
                season_folder=False, dedup_by_episode=False,
                moved_out=moved, skip_stats_out=skips,
                rule_media_type="tv", ambiguous_kws={"雪中悍刀行"},
                match_by_dir=True, allow_english=True,
                rule_category=rule_cat, category_by_top_id={"150": "动漫"})
        return cnt, moved, skips

    cnt_tv, moved_tv, skips_tv = run("/电视剧", "电视剧")
    assert cnt_tv == 0 and moved_tv == [] and skips_tv.get("category") == 1

    cnt_an, moved_an, skips_an = run("/动漫", "动漫")
    assert cnt_an == 1 and moved_an[0]["dest_cid"] == 211
    assert moved_an[0]["dest_path"] == "/动漫/雪中悍刀行"
    assert skips_an.get("ambiguous", 0) == 0


def test_offline_finish_records_dest_ids_for_category_map():
    """云下载完成时记录 115 任务返回的 file_id（落盘顶层条目），供分类映射反查。"""
    db.execute("DELETE FROM transfers WHERE share_code='amcatoff1'")
    try:
        db.execute(
            "INSERT INTO transfers(account_id,kind,share_code,share_url,title,category,target_dir,status,created_at)"
            " VALUES(1,'offline','amcatoff1','magnet:?xt=urn:btih:abc','雪中悍刀行','动漫','/云下载','submitted',?)",
            (time.time(),))
        row = dict(db.query("SELECT * FROM transfers WHERE share_code='amcatoff1'", one=True))
        with patch.object(jobs, "notify_transfer", new=lambda *a, **k: None), \
             patch.object(jobs, "check_space_alert", new=lambda *a, **k: None), \
             patch("backend.worker.media_worker.notify_new_media_for_scrape", new=lambda *a, **k: None):
            jobs._finish_offline(row, True, "雪中悍刀行.S01E01.mkv", "", 1024, "8888")
        done = dict(db.query("SELECT * FROM transfers WHERE id=?", (row["id"],), one=True))
        assert done["status"] == "success"
        assert json.loads(done["dest_ids"]) == ["8888"]
        assert amc.build_transfer_category_map(AID, "/云下载") == {"8888": "动漫"}

        # 无 file_id 时仍正常完成，只是不写落盘条目（分类未知，限定分类规则不会误移）
        db.execute(
            "INSERT INTO transfers(account_id,kind,share_code,share_url,title,category,target_dir,status,created_at)"
            " VALUES(1,'offline','amcatoff2','magnet:?xt=urn:btih:def','某电影','电影','/云下载','submitted',?)",
            (time.time(),))
        row2 = dict(db.query("SELECT * FROM transfers WHERE share_code='amcatoff2'", one=True))
        with patch.object(jobs, "notify_transfer", new=lambda *a, **k: None), \
             patch.object(jobs, "check_space_alert", new=lambda *a, **k: None), \
             patch("backend.worker.media_worker.notify_new_media_for_scrape", new=lambda *a, **k: None):
            jobs._finish_offline(row2, True, "某电影.mkv", "", 2048)
        done2 = dict(db.query("SELECT * FROM transfers WHERE id=?", (row2["id"],), one=True))
        assert done2["status"] == "success" and done2["dest_ids"] == ""
    finally:
        db.execute("DELETE FROM transfers WHERE share_code LIKE 'amcatoff%'")


def test_auto_move_rule_api_saves_and_validates_category():
    _cleanup()
    try:
        db.execute(
            "INSERT OR IGNORE INTO routes(account_id,category,target_dir,offline_dir) VALUES(1,'动漫','/媒体库/动漫','')")
        res = manage.save_auto_move_rule({
            "source_dir": "/最近接收", "target_dir": "/动漫", "mode": "library",
            "category": "动漫",
        })
        assert res.get("ok") is True
        data = manage.get_auto_move_rules()
        assert "动漫" in data["categories"]
        rule = [r for r in data["rules"] if r["target_dir"] == "/动漫"][-1]
        assert rule["category"] == "动漫"

        # 更新规则：清空分类 → 回退不限
        manage.save_auto_move_rule({
            "id": rule["id"], "source_dir": "/最近接收", "target_dir": "/动漫",
            "mode": "library", "category": "",
        })
        rule2 = [r for r in manage.get_auto_move_rules()["rules"] if r["id"] == rule["id"]][0]
        assert rule2["category"] == ""

        # 不存在的分类被拒绝
        from fastapi import HTTPException
        with pytest.raises(HTTPException) as ei:
            manage.save_auto_move_rule({
                "source_dir": "/最近接收", "target_dir": "/动漫", "mode": "library",
                "category": "不存在的分类",
            })
        assert ei.value.status_code == 400

        # 分类路由改名/删除后，已有规则保留陈旧分类仍可编辑其它字段（如停用），不被校验锁死
        db.execute(
            "INSERT INTO auto_move_rules(account_id,source_dir,target_dir,keyword,mode,category,enabled,created_at,last_moved_count)"
            " VALUES(1,'/最近接收','/动漫','','library','已删除分类',1,?,0)", (time.time(),))
        stale = db.query("SELECT * FROM auto_move_rules WHERE category='已删除分类'", one=True)
        res_stale = manage.save_auto_move_rule({
            "id": stale["id"], "source_dir": "/最近接收", "target_dir": "/动漫",
            "mode": "library", "category": "已删除分类", "enabled": False,
        })
        assert res_stale.get("ok") is True
        stale2 = db.query("SELECT * FROM auto_move_rules WHERE id=?", (stale["id"],), one=True)
        assert stale2["enabled"] == 0 and stale2["category"] == "已删除分类"
        # 新建规则或把分类改成不存在的值仍然拒绝
        with pytest.raises(HTTPException):
            manage.save_auto_move_rule({
                "id": stale["id"], "source_dir": "/最近接收", "target_dir": "/动漫",
                "mode": "library", "category": "另一个不存在分类",
            })
    finally:
        _cleanup()


def test_share_retry_precheck_hit_backfills_dest_ids():
    """重试预检命中（跳过重复提交与 _verify_receive）时仍须回填 dest_ids，避免分类联动丢失。"""
    from backend.worker import queue_worker

    _cleanup()
    try:
        now = time.time()
        db.execute(
            "INSERT INTO transfers(account_id,kind,share_code,receive_code,share_url,title,category,"
            "target_dir,status,attempts,bypass_filters,force_dedup,created_at) "
            "VALUES(1,'share','amcatretry1','1234','https://115.com/s/amcatretry1',"
            "'广州风云.S01E10','电视剧','/最近接收','running',1,1,1,?)",
            (now,),
        )
        job = dict(db.query("SELECT * FROM transfers WHERE share_code='amcatretry1'", one=True))
        snap = {
            "title": "广州风云.S01E10",
            "files": [{"fid": "s1", "fn": "广州风云.S01E10.mkv", "fs": 1024}],
            "total_size": 1024,
            "top_names": ["广州风云.S01E10.mkv"],
            "top_ids": ["s1"],
        }
        with patch.object(pan, "share_snap_all", return_value=snap), \
             patch.object(pan, "mkdirs", return_value=100), \
             patch.object(pan, "list_file_names", return_value={"广州风云.S01E10.mkv"}), \
             patch.object(pan, "list_entries", return_value=[{"id": "3587524", "name": "广州风云.S01E10.mkv", "is_dir": False}]), \
             patch.object(pan, "receive", side_effect=AssertionError("should not call receive")), \
             patch.object(jobs, "notify_transfer", new=lambda *a, **k: None), \
             patch.object(jobs, "check_space_alert", new=lambda *a, **k: None):
            queue_worker._process_one(job)
        done = dict(db.query("SELECT * FROM transfers WHERE id=?", (job["id"],), one=True))
        assert done["status"] == "success"
        assert json.loads(done["dest_ids"]) == ["3587524"]
        assert amc.build_transfer_category_map(AID, "/最近接收") == {"3587524": "电视剧"}
    finally:
        _cleanup()


def test_share_already_received_backfills_dest_ids():
    """115 提示「文件已接收」时跳过 list_file_names 反查，但仍尽力补录 dest_ids。"""
    from backend.worker import queue_worker

    _cleanup()
    try:
        now = time.time()
        db.execute(
            "INSERT INTO transfers(account_id,kind,share_code,receive_code,share_url,title,category,"
            "target_dir,status,attempts,bypass_filters,force_dedup,created_at) "
            "VALUES(1,'share','amcatdup1','1234','https://115.com/s/amcatdup1',"
            "'广州风云.S01E10','电视剧','/最近接收','running',0,1,1,?)",
            (now,),
        )
        job = dict(db.query("SELECT * FROM transfers WHERE share_code='amcatdup1'", one=True))
        snap = {
            "title": "广州风云.S01E10",
            "files": [{"fid": "s2", "fn": "广州风云.S01E10.mkv", "fs": 1024}],
            "total_size": 1024,
            "top_names": ["广州风云.S01E10.mkv"],
            "top_ids": ["s2"],
        }
        with patch.object(pan, "share_snap_all", return_value=snap), \
             patch.object(pan, "mkdirs", return_value=100), \
             patch.object(pan, "list_file_names", side_effect=AssertionError("should not call list_file_names")), \
             patch.object(pan, "receive", side_effect=pan.Pan115Error("文件已接收，无需重复接收！")), \
             patch.object(pan, "list_entries", return_value=[{"id": "999888", "name": "广州风云.S01E10.mkv", "is_dir": False}]), \
             patch.object(jobs, "notify_transfer", new=lambda *a, **k: None), \
             patch.object(jobs, "check_space_alert", new=lambda *a, **k: None):
            queue_worker._process_one(job)
        done = dict(db.query("SELECT * FROM transfers WHERE id=?", (job["id"],), one=True))
        assert done["status"] == "success"
        assert json.loads(done["dest_ids"]) == ["999888"]
        assert amc.build_transfer_category_map(AID, "/最近接收") == {"999888": "电视剧"}
    finally:
        _cleanup()


def test_auto_move_category_skip_splits_unknown_and_other():
    """分类跳过统计需区分「未知分类（疑漏记 dest_ids）」与「其他分类」。"""
    src_cid, dst_cid = 10, 20
    entries = {
        src_cid: [
            {"id": "101", "name": "广州风云.S01E10.mkv", "is_dir": False, "size": 1000},
            {"id": "102", "name": "广州风云.S01E11.mkv", "is_dir": False, "size": 1000},
            {"id": "103", "name": "广州风云.S01E12.mkv", "is_dir": False, "size": 1000},
        ],
        dst_cid: [{"id": "201", "name": "广州风云 (2026)", "is_dir": True}],
        201: [],
    }
    skips = {}
    with patch.object(pan, "resolve_dir_cid", side_effect=lambda p: src_cid if p == "/最近接收" else dst_cid), \
         patch.object(pan, "list_entries", side_effect=lambda cid, limit=2000: list(entries.get(cid, []))):
        cnt, plan = pan.move_matched_files_for_rule(
            "/最近接收", "/电视剧", mode="library", dry_run=True,
            rule_category="电视剧",
            category_by_top_id={"101": "", "102": "电影", "103": "电视剧"},
            skip_stats_out=skips,
        )
    assert cnt == 1
    assert skips["category"] == 2
    assert skips["category_unknown"] == 1
    assert skips["category_other"] == 1
    assert plan["skip_category_unknown"] == 1
    assert plan["skip_category_other"] == 1
    skips_claimed = {}
    with patch.object(pan, "resolve_dir_cid", side_effect=lambda p: src_cid if p == "/最近接收" else dst_cid), \
         patch.object(pan, "list_entries", side_effect=lambda cid, limit=2000: list(entries.get(cid, []))):
        cnt2, plan2 = pan.move_matched_files_for_rule(
            "/最近接收", "/电视剧", mode="library", dry_run=True,
            exclude_categories={"电视剧"},
            category_by_top_id={"101": "", "102": "电影", "103": "电视剧"},
            skip_stats_out=skips_claimed,
        )
    assert cnt2 == 2
    assert skips_claimed["category_claimed"] == 1
    assert plan2["skip_category_claimed"] == 1
    assert plan2["skip_category"] == 1


def test_share_retry_lookup_missing_retries_once_and_warns():
    """重试预检命中但落盘条目 id 两次都查不到：状态仍成功、dest_ids 留空并写入可见告警。"""
    from backend.worker import queue_worker

    _cleanup()
    try:
        now = time.time()
        db.execute(
            "INSERT INTO transfers(account_id,kind,share_code,receive_code,share_url,title,category,"
            "target_dir,status,attempts,bypass_filters,force_dedup,created_at) "
            "VALUES(1,'share','amcatretrymiss1','1234','https://115.com/s/amcatretrymiss1',"
            "'广州风云.S01E10','电视剧','/最近接收','running',1,1,1,?)",
            (now,),
        )
        job = dict(db.query("SELECT * FROM transfers WHERE share_code='amcatretrymiss1'", one=True))
        snap = {
            "title": "广州风云.S01E10",
            "files": [{"fid": "s1", "fn": "广州风云.S01E10.mkv", "fs": 1024}],
            "total_size": 1024,
            "top_names": ["广州风云.S01E10.mkv"],
            "top_ids": ["s1"],
        }
        calls = {"n": 0}

        def fake_entries(cid, limit=2000):
            calls["n"] += 1
            return []

        with patch.object(pan, "share_snap_all", return_value=snap), \
             patch.object(pan, "mkdirs", return_value=100), \
             patch.object(pan, "list_file_names", return_value={"广州风云.S01E10.mkv"}), \
             patch.object(pan, "list_entries", side_effect=fake_entries), \
             patch.object(pan, "receive", side_effect=AssertionError("should not call receive")), \
             patch.object(queue_worker.time, "sleep", lambda *_: None), \
             patch.object(jobs, "notify_transfer", new=lambda *a, **k: None), \
             patch.object(jobs, "check_space_alert", new=lambda *a, **k: None):
            queue_worker._process_one(job)
        done = dict(db.query("SELECT * FROM transfers WHERE id=?", (job["id"],), one=True))
        assert done["status"] == "success"
        assert done["dest_ids"] == ""
        assert "补全落盘记录" in (done["error"] or "")
        assert calls["n"] == 2


        # 第一次空、重试成功：自动补录成功且不留下告警
        db.execute(
            "INSERT INTO transfers(account_id,kind,share_code,receive_code,share_url,title,category,"
            "target_dir,status,attempts,bypass_filters,force_dedup,created_at) "
            "VALUES(1,'share','amcatretrymiss2','1234','https://115.com/s/amcatretrymiss2',"
            "'广州风云.S01E10','电视剧','/最近接收','running',1,1,1,?)",
            (now,),
        )
        job2 = dict(db.query("SELECT * FROM transfers WHERE share_code='amcatretrymiss2'", one=True))
        seq = [[], [{"id": "3587524", "name": "广州风云.S01E10.mkv", "is_dir": False}]]
        with patch.object(pan, "share_snap_all", return_value=snap), \
             patch.object(pan, "mkdirs", return_value=100), \
             patch.object(pan, "list_file_names", return_value={"广州风云.S01E10.mkv"}), \
             patch.object(pan, "list_entries", side_effect=seq), \
             patch.object(pan, "receive", side_effect=AssertionError("should not call receive")), \
             patch.object(queue_worker.time, "sleep", lambda *_: None), \
             patch.object(jobs, "notify_transfer", new=lambda *a, **k: None), \
             patch.object(jobs, "check_space_alert", new=lambda *a, **k: None):
            queue_worker._process_one(job2)
        done2 = dict(db.query("SELECT * FROM transfers WHERE id=?", (job2["id"],), one=True))
        assert done2["status"] == "success"
        assert json.loads(done2["dest_ids"]) == ["3587524"]
        assert (done2["error"] or "") == ""
    finally:
        _cleanup()
