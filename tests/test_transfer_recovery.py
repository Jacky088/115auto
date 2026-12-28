"""沿用历史目录提示、记录级强制转存（跳过同名去重）与按当前规则改判回归。"""
import os
import sys
import tempfile
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ.setdefault("DATA_DIR", tempfile.mkdtemp(prefix="autosave_recovery_test_"))

import pytest
from fastapi.testclient import TestClient

from backend import auth, database as db
from backend.core import classifier, pipeline
from backend.main import app
from backend.pan115 import client as pan
from backend.worker import queue_worker

client = TestClient(app)


def _reset_all():
    for t in ("transfers", "messages", "rules", "routes", "blacklist", "blacklist_hits", "subscriptions"):
        db.execute(f"DELETE FROM {t}")
    db.set_setting("share_update_enabled", True)
    db.set_setting("share_update_inherit_dir", True)
    db.set_setting("dedup_by_name", True)
    db.set_setting("unclassified_action", "skip")
    db.set_setting("quality_policy_enabled", False)
    db.set_setting("subscription_only", False)
    db.set_setting("type_field_classify_enabled", True)
    db.set_setting("type_word_map", [])
    classifier.invalidate()


@pytest.fixture(autouse=True)
def _setup():
    db.init()
    db.set_setting("web_username", "admin")
    db.set_setting("web_password_hash", auth.hash_password("admin123"))
    _reset_all()
    yield


def _headers():
    return {"Authorization": f"Bearer {auth.make_token('admin')}"}


def _add_route(category, target):
    db.execute("INSERT OR REPLACE INTO routes(account_id,category,target_dir,offline_dir) VALUES(1,?,?,'')",
               (category, target))


def _seed_transfer(code, category, target, *, status="success", channel="ch1", message_id=1,
                   title="凡人修仙传 第01集", inherit_note="", tid=None):
    if tid is not None:
        db.execute(
            "INSERT INTO transfers(id,account_id,kind,share_code,title,channel,message_id,category,target_dir,"
            "status,inherit_note,created_at) VALUES(?,1,'share',?,?,?,?,?,?,?,?,?)",
            (tid, code, title, channel, message_id, category, target, status, inherit_note, 0))
    else:
        db.execute(
            "INSERT INTO transfers(account_id,kind,share_code,title,channel,message_id,category,target_dir,"
            "status,inherit_note,created_at) VALUES(1,'share',?,?,?,?,?,?,?,?,0)",
            (code, title, channel, message_id, category, target, status, inherit_note))


# ---------- 1. 沿用历史目录：冲突与未分类写明到记录 ----------
def test_inherit_dir_conflict_note_and_uncategorized_note():
    _add_route("动漫", "/媒体库/动漫")
    _add_route("电视剧", "/媒体库/电视剧")

    # 历史成功记录在电视剧目录；当前规则（类型字段）已判为动漫
    _seed_transfer("inhnote1", "电视剧", "/媒体库/电视剧", message_id=100)
    msg = ("📺 凡人修仙传 (2026) 第02集\n🎭 类型: 动画, 动作冒险\n"
           "https://115.com/s/inhnote1")
    r = pipeline.process_message("ch1", 950001, msg)
    assert r["queued"] == 1
    row = db.query("SELECT category,target_dir,inherit_note FROM transfers WHERE message_id=950001", one=True)
    assert row["category"] == "电视剧" and row["target_dir"] == "/媒体库/电视剧"
    assert "当前规则判为「动漫」" in row["inherit_note"] and "未生效" in row["inherit_note"]
    assert "/媒体库/动漫" in row["inherit_note"]

    # 当前规则未分类：沿用历史目录并注明
    _seed_transfer("inhnote2", "电视剧", "/媒体库/电视剧", message_id=200)
    r2 = pipeline.process_message("ch1", 950002, "凡人修仙传 第02集 https://115.com/s/inhnote2")
    assert r2["queued"] == 1
    row2 = db.query("SELECT category,target_dir,inherit_note FROM transfers WHERE message_id=950002", one=True)
    assert row2["category"] == "电视剧" and row2["target_dir"] == "/媒体库/电视剧"
    assert "当前规则未分类" in row2["inherit_note"]

    # 分类与历史一致：无需提示
    _seed_transfer("inhnote3", "动漫", "/媒体库/动漫", message_id=300)
    r3 = pipeline.process_message(
        "ch1", 950003, "凡人修仙传 第02集\n类型: 动画, 动作冒险\nhttps://115.com/s/inhnote3")
    assert r3["queued"] == 1
    row3 = db.query("SELECT target_dir,inherit_note FROM transfers WHERE message_id=950003", one=True)
    assert row3["target_dir"] == "/媒体库/动漫" and row3["inherit_note"] == ""

    # 关闭沿用开关：按当前规则进入新目录，不写提示
    db.set_setting("share_update_inherit_dir", False)
    _seed_transfer("inhnote4", "电视剧", "/媒体库/电视剧", message_id=400)
    r4 = pipeline.process_message(
        "ch1", 950004, "凡人修仙传 第02集\n类型: 动画, 动作冒险\nhttps://115.com/s/inhnote4")
    assert r4["queued"] == 1
    row4 = db.query("SELECT category,target_dir,inherit_note FROM transfers WHERE message_id=950004", one=True)
    assert row4["category"] == "动漫" and row4["target_dir"] == "/媒体库/动漫"
    assert row4["inherit_note"] == ""


# ---------- 2. 同名去重文案带目标目录与强制转存指引 ----------
def test_dedup_message_mentions_target_and_force_hint(monkeypatch):
    db.set_setting("dedup_by_name", True)
    monkeypatch.setattr(queue_worker, "_get_dir_names_cached", lambda cid: {"凡人修仙传"})
    reason = queue_worker._dedup_by_name(1, "凡人修仙传", {"top_names": [], "files": []}, "/媒体库/动漫")
    assert "/媒体库/动漫" in reason and "凡人修仙传" in reason
    assert "强制转存" in reason and "原链接追更" in reason


# ---------- 3. 记录级强制转存：重试接口置位 + 队列跳过同名去重 ----------
def test_force_retry_sets_flag_and_skips_dedup(monkeypatch):
    _seed_transfer("dup_api_1", "动漫", "/媒体库/动漫", status="duplicate", tid=96001)
    h = _headers()
    r = client.post("/api/transfers/96001/retry", headers=h, params={"force": True})
    assert r.status_code == 200 and r.json()["force"] is True
    row = db.query("SELECT status,force_dedup FROM transfers WHERE id=96001", one=True)
    assert row["status"] == "queued" and row["force_dedup"] == 1

    # 普通重试不改 force_dedup
    _seed_transfer("dup_api_2", "动漫", "/媒体库/动漫", status="duplicate", tid=96002)
    assert client.post("/api/transfers/96002/retry", headers=h).status_code == 200
    row2 = db.query("SELECT status,force_dedup FROM transfers WHERE id=96002", one=True)
    assert row2["status"] == "queued" and row2["force_dedup"] == 0

    # 队列执行：force_dedup=1 时不得调用同名去重
    _seed_transfer("force_dedup_1", "动漫", "/媒体库/动漫", status="running", tid=96003)
    monkeypatch.setattr(queue_worker, "validate_link", lambda *a: "")
    monkeypatch.setattr(queue_worker, "_space_preflight", lambda *a, **k: True)
    monkeypatch.setattr(pan, "mkdirs", lambda *_: 12345)
    monkeypatch.setattr(pan, "share_snap_all", lambda *a: {
        "title": "凡人修仙传", "files": [{"fn": "01.mp4", "fid": "1"}],
        "total_size": 1 << 20, "top_names": ["凡人修仙传"]})
    monkeypatch.setattr(queue_worker.filters, "check_files", lambda *a, **k: (False, "", ""))

    def _must_not_dedup(*a, **k):
        raise AssertionError("force_dedup=1 时不应调用同名去重")

    monkeypatch.setattr(queue_worker, "_dedup_by_name", _must_not_dedup)

    def _stop(*a, **k):
        raise RuntimeError("STOP_AFTER_DEDUP")

    monkeypatch.setattr(pan, "receive", _stop)
    job = {
        "id": 96003, "account_id": 1, "share_code": "force_dedup_1", "receive_code": "ab12",
        "share_url": "https://115.com/s/force_dedup_1?password=ab12", "title": "凡人修仙传",
        "target_dir": "/媒体库/动漫", "channel": "ch1", "message_id": 1, "attempts": 0,
        "bypass_filters": 0, "kind": "share", "force_dedup": 1, "status": "running",
    }
    with pytest.raises(RuntimeError, match="STOP_AFTER_DEDUP"):
        queue_worker._process_one_inner(dict(job), 1)

    # 未置位时仍会调用同名去重（验证上面的跳过确由 force_dedup 控制）
    with pytest.raises(AssertionError, match="不应调用同名去重"):
        queue_worker._process_one_inner({**job, "force_dedup": 0}, 1)


# ---------- 4. 按当前规则改判：更新同分享全部记录并影响后续追更 ----------
def test_reclassify_updates_records_and_future_inherit(monkeypatch):
    _add_route("动漫", "/媒体库/动漫")
    _add_route("电视剧", "/媒体库/电视剧")
    msg_text = ("📺 凡人修仙传 (2026) 第05集\n🎭 类型: 动画, 动作冒险\n"
                "https://115.com/s/rc001")
    db.execute("INSERT INTO messages(account_id,channel,message_id,text,processed_at) VALUES(1,'ch1',501,?,?)",
               (msg_text, time.time()))
    _seed_transfer("rc001", "电视剧", "/媒体库/电视剧", message_id=501, tid=97001,
                   inherit_note="沿用历史目录 /媒体库/电视剧（当前规则判为「动漫」→ /媒体库/动漫，未生效）")
    _seed_transfer("rc001", "电视剧", "/媒体库/电视剧", message_id=502, tid=97002)

    h = _headers()
    r = client.post("/api/transfers/97001/reclassify", headers=h)
    assert r.status_code == 200
    data = r.json()
    assert data["category"] == "动漫" and data["target_dir"] == "/媒体库/动漫"
    assert data["affected"] == 2
    rows = db.query("SELECT category,target_dir,inherit_note FROM transfers WHERE share_code='rc001'")
    assert all(x["category"] == "动漫" and x["target_dir"] == "/媒体库/动漫" and x["inherit_note"] == ""
               for x in rows)

    # 改判后同链接追更沿用新目录（当前消息无类型字段/规则 → 未分类，走沿用兜底）
    r2 = pipeline.process_message("ch1", 950010, "凡人修仙传 第06集 https://115.com/s/rc001")
    assert r2["queued"] == 1
    row = db.query("SELECT category,target_dir,increment,inherit_note FROM transfers WHERE message_id=950010",
                   one=True)
    assert row["category"] == "动漫" and row["target_dir"] == "/媒体库/动漫" and row["increment"] == 1
    assert "当前规则未分类" in row["inherit_note"]

    # 错误分支：未命中任何分类
    _seed_transfer("rc002", "电视剧", "/媒体库/电视剧", message_id=601, tid=97101, title="没有任何规则命中的标题")
    r3 = client.post("/api/transfers/97101/reclassify", headers=h)
    assert r3.status_code == 400 and "未命中任何分类" in r3.json()["detail"]

    # 错误分支：分类未配置目录映射
    db.execute("INSERT INTO messages(account_id,channel,message_id,text,processed_at) VALUES(1,'ch1',602,?,?)",
               ("标题\n类型: 纪录", time.time()))
    _seed_transfer("rc003", "电视剧", "/媒体库/电视剧", message_id=602, tid=97102)
    r4 = client.post("/api/transfers/97102/reclassify", headers=h)
    assert r4.status_code == 400 and "未配置目录映射" in r4.json()["detail"]

    # 错误分支：同分享有排队中任务
    db.execute("UPDATE transfers SET status='success' WHERE message_id=950010")
    _seed_transfer("rc001", "动漫", "/媒体库/动漫", status="queued", message_id=503, tid=97103)
    r5 = client.post("/api/transfers/97001/reclassify", headers=h)
    assert r5.status_code == 400 and "排队/转存中" in r5.json()["detail"]

    # 云下载记录同样支持按当前规则改判：更新同链接云下载记录，不串改同码分享记录
    db.execute(
        "INSERT INTO transfers(id,account_id,kind,share_code,title,status,created_at)"
        " VALUES(97104,1,'offline','off001',?,'success',0)", (msg_text,))
    db.execute(
        "INSERT INTO transfers(id,account_id,kind,share_code,title,status,created_at)"
        " VALUES(97105,1,'share','off001','凡人修仙传 第05集','success',0)")
    r6 = client.post("/api/transfers/97104/reclassify", headers=h)
    assert r6.status_code == 200 and r6.json()["category"] == "动漫"
    assert r6.json()["target_dir"] == "/媒体库/动漫"
    off_row = db.query("SELECT category,target_dir FROM transfers WHERE id=97104", one=True)
    share_row = db.query("SELECT category FROM transfers WHERE id=97105", one=True)
    assert off_row["category"] == "动漫" and off_row["target_dir"] == "/媒体库/动漫"
    assert share_row["category"] == ""

    # 预览模式：不写库且返回可用分类；未命中规则时返回 rule_error 而不是 400
    r_prev = client.post("/api/transfers/97101/reclassify", json={"preview": True}, headers=h)
    assert r_prev.status_code == 200
    prev = r_prev.json()
    assert prev["preview"] is True and prev["rule_error"]
    assert {x["category"] for x in prev["available_categories"]} >= {"动漫", "电视剧"}
    assert db.query("SELECT category FROM transfers WHERE id=97101", one=True)["category"] == "电视剧"

    # 手动指定分类：无需匹配规则命中，直接更新同分享记录并解析对应目标目录
    r_man = client.post("/api/transfers/97101/reclassify", json={"category": "动漫"}, headers=h)
    assert r_man.status_code == 200
    man = r_man.json()
    assert man["category"] == "动漫" and man["target_dir"] == "/媒体库/动漫"
    assert man["matched"] == "手动指定"
    assert db.query("SELECT category,target_dir FROM transfers WHERE id=97101", one=True)["category"] == "动漫"
