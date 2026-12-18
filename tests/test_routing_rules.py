"""分流规则优化回归：标签独立于路由表、规则匹配范围/限定频道、放行词、追更沿用目录开关。"""
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ.setdefault("DATA_DIR", tempfile.mkdtemp(prefix="autosave_routing_test_"))

import pytest
from fastapi.testclient import TestClient

from backend import auth, database as db
from backend.core import classifier, filters, pipeline
from backend.main import app

client = TestClient(app)


def _reset_all():
    for t in ("transfers", "messages", "rules", "routes", "blacklist", "blacklist_hits", "subscriptions"):
        db.execute(f"DELETE FROM {t}")
    db.set_setting("share_update_inherit_dir", True)
    db.set_setting("share_update_enabled", True)
    db.set_setting("unclassified_action", "skip")
    db.set_setting("quality_policy_enabled", False)
    db.set_setting("subscription_only", False)
    classifier.invalidate()
    filters.invalidate()


@pytest.fixture(autouse=True)
def _setup():
    db.init()
    db.set_setting("web_username", "admin")
    db.set_setting("web_password_hash", auth.hash_password("admin123"))
    _reset_all()
    yield


def _add_route(category, target, offline=""):
    db.execute("INSERT OR REPLACE INTO routes(account_id,category,target_dir,offline_dir) VALUES(1,?,?,?)",
               (category, target, offline))


def _add_rule(pattern, category, priority=10, scope="full", channels="", enabled=1):
    db.execute("INSERT INTO rules(account_id,pattern,category,priority,enabled,note,scope,channels)"
               " VALUES(1,?,?,?,?,'',?,?)", (pattern, category, priority, enabled, scope, channels))
    classifier.invalidate()


# ---------- 1. 频道标签独立于目录路由 ----------
def test_tag_category_works_without_route_and_reports_clear_skip_reason():
    # 未配置「综艺」目录映射：标签仍应生效，不得悄悄回退到正则被「电影」兜底抢走
    _add_rule(r"(1080p|2160p)", "电影", priority=41)
    cat, pat = classifier.classify("#综艺 某档节目 2024 1080p")
    assert cat == "综艺" and pat == "#综艺"

    res = classifier.test_text("#综艺 某档节目 2024 1080p https://115.com/s/tag001")
    assert res["category"] == "综艺" and res["match_source"] == "tag"
    assert res["tag_route_missing"] is True
    assert res["skipped"] is True and "未配置目录映射" in res["skip_reason"]

    r = pipeline.process_message("tag_ch", 910001, "#综艺 某档节目 2024 1080p https://115.com/s/tag001")
    assert r["skipped"] == 1 and r["queued"] == 0
    row = db.query("SELECT status,category,error FROM transfers WHERE share_code='tag001'", one=True)
    assert row["status"] == "skipped" and row["category"] == "综艺"
    assert "未配置目录映射" in row["error"]

    # 补上路由后标签正常入队
    _add_route("综艺", "/媒体库/综艺")
    r2 = pipeline.process_message("tag_ch", 910002, "#综艺 某档节目 2024 1080p https://115.com/s/tag002")
    assert r2["queued"] == 1
    row2 = db.query("SELECT status,target_dir FROM transfers WHERE share_code='tag002'", one=True)
    assert row2["status"] == "queued" and row2["target_dir"] == "/媒体库/综艺"


# ---------- 2. 规则匹配范围 scope ----------
def test_rule_scope_headline_only_matches_first_line():
    _add_rule(r"只出现在正文的词", "纪录片", priority=10, scope="headline")
    text = "普通标题 (2024)\n简介：这里提到只出现在正文的词"
    # headline 范围不匹配正文行 → 未命中
    assert classifier.classify(text)[0] == ""
    # full 范围（默认）照常匹配整条消息
    classifier.invalidate()
    db.execute("UPDATE rules SET scope='full' WHERE pattern='只出现在正文的词'")
    classifier.invalidate()
    assert classifier.classify(text)[0] == "纪录片"

    # 标题首行命中时 headline 规则生效
    db.execute("UPDATE rules SET scope='headline' WHERE pattern='只出现在正文的词'")
    classifier.invalidate()
    assert classifier.classify("只出现在正文的词 (2024)\n正文")[0] == "纪录片"


# ---------- 3. 规则限定频道 ----------
def test_rule_channels_scope():
    _add_rule(r"频道限定测试", "纪录片", priority=10, channels='["chan_a"]')
    # 命中频道：去 @、忽略大小写
    assert classifier.classify("频道限定测试 第1集", channel="chan_a")[0] == "纪录片"
    assert classifier.classify("频道限定测试 第1集", channel="@Chan_A")[0] == "纪录片"
    # 其他频道 / 未传频道：不生效
    assert classifier.classify("频道限定测试 第1集", channel="chan_b")[0] == ""
    assert classifier.classify("频道限定测试 第1集")[0] == ""

    # 真实管道按消息来源频道匹配
    _add_route("纪录片", "/媒体库/纪录片")
    r1 = pipeline.process_message("chan_b", 920001, "频道限定测试 第1集 https://115.com/s/chb001")
    assert r1["skipped"] == 1
    r2 = pipeline.process_message("chan_a", 920002, "频道限定测试 第1集 https://115.com/s/cha001")
    assert r2["queued"] == 1
    row = db.query("SELECT category,target_dir FROM transfers WHERE share_code='cha001'", one=True)
    assert row["category"] == "纪录片" and row["target_dir"] == "/媒体库/纪录片"


# ---------- 4. 放行词（白名单） ----------
def test_allow_keyword_overrides_message_blacklist_but_not_file_pattern():
    db.execute("INSERT INTO blacklist(account_id,type,value,note,created_at) VALUES(1,'keyword','预告','',0)")
    db.execute("INSERT INTO blacklist(account_id,type,value,note,created_at) VALUES(1,'allow','预告片花','',0)")
    filters.invalidate()
    # 未命中放行词 → 照常拦截
    assert filters.check_message("新片预告 正式版", account_id=1)[0] is True
    # 命中放行词 → 跳过关键词黑名单
    blocked, _, _ = filters.check_message("新片预告片花 完整版", account_id=1)
    assert blocked is False
    assert filters.match_allow("新片预告片花 完整版", account_id=1) == "预告片花"

    res = classifier.test_text("新片预告片花 完整版 https://115.com/s/allow1")
    assert res["blocked"] is False and res["allow_matched"] == "预告片花"

    # 放行词不放行频道黑名单之外的文件级规则：文件正则仍独立生效
    db.execute("INSERT INTO blacklist(account_id,type,value,note,created_at) VALUES(1,'file_pattern','\\.url$','',0)")
    filters.invalidate()
    blocked_f, rule_type, _ = filters.check_files(["广告.url"], 0, account_id=1)
    assert blocked_f is True and rule_type == "file_pattern"


# ---------- 5. 追更沿用历史目录开关 ----------
def _seed_success_transfer(code, category, target):
    db.execute(
        "INSERT INTO transfers(account_id,kind,share_code,title,channel,message_id,category,target_dir,status,created_at)"
        " VALUES(1,'share',?,'测试追更剧 第01集','ch1',1,?,?,'success',0)",
        (code, category, target),
    )


def test_share_update_inherit_dir_toggle():
    _add_rule(r"测试追更剧", "电视剧", priority=10)
    _add_route("电视剧", "/媒体库/电视剧")
    _seed_success_transfer("inh001", "电视剧", "/旧目录/电视剧")
    db.set_setting("share_update_enabled", True)

    # 默认开启：追更沿用上次成功记录的分类与目录
    db.set_setting("share_update_inherit_dir", True)
    r1 = pipeline.process_message("ch1", 930001, "测试追更剧 第02集 1080p https://115.com/s/inh001")
    assert r1["queued"] == 1
    row1 = db.query("SELECT target_dir,increment FROM transfers WHERE message_id=930001", one=True)
    assert row1["target_dir"] == "/旧目录/电视剧" and row1["increment"] == 1

    # 关闭沿用：按当前规则重新解析到 /媒体库/电视剧（历史记录仍用于增量标记）
    db.execute("UPDATE transfers SET status='success' WHERE message_id=930001")
    db.set_setting("share_update_inherit_dir", False)
    r2 = pipeline.process_message("ch1", 930002, "测试追更剧 第03集 1080p https://115.com/s/inh001")
    assert r2["queued"] == 1
    row2 = db.query("SELECT target_dir,increment FROM transfers WHERE message_id=930002", one=True)
    assert row2["target_dir"] == "/媒体库/电视剧" and row2["increment"] == 1


# ---------- 6. API：规则 scope/channels 与放行词 CRUD ----------
def _headers():
    return {"Authorization": f"Bearer {auth.make_token('admin')}"}


def test_api_rules_scope_channels_and_allow_blacklist():
    h = _headers()
    r = client.put("/api/rules", headers=h, json={
        "rules": [
            {"pattern": "测试规则甲", "category": "电影", "priority": 10, "enabled": 1, "note": "n",
             "scope": "headline", "channels": ["@Chan_A", "chan_b", "chan_a"]},
            {"pattern": "测试规则乙", "category": "电视剧", "priority": 20, "enabled": 1,
             "scope": "full", "channels": []},
        ],
    })
    assert r.status_code == 200
    rules = client.get("/api/rules", headers=h).json()["rules"]
    by_pat = {x["pattern"]: x for x in rules}
    assert by_pat["测试规则甲"]["scope"] == "headline"
    assert by_pat["测试规则甲"]["channels"] == ["chan_a", "chan_b"]
    assert by_pat["测试规则乙"]["scope"] == "full" and by_pat["测试规则乙"]["channels"] == []

    # 非法 scope 被拒
    bad = client.put("/api/rules", headers=h, json={
        "rules": [{"pattern": "x", "category": "电影", "scope": "title"}]})
    assert bad.status_code == 400

    # 放行词 CRUD
    assert client.post("/api/blacklist/allow", headers=h, json={"value": "预告片花\n花絮合集"}).status_code == 200
    allows = client.get("/api/blacklist/allow", headers=h).json()
    assert {x["value"] for x in allows} == {"预告片花", "花絮合集"}
    assert client.delete(f"/api/blacklist/allow/{allows[0]['id']}", headers=h).status_code == 200
    assert len(client.get("/api/blacklist/allow", headers=h).json()) == 1

    # 设置项 share_update_inherit_dir 可读可写
    assert client.get("/api/settings", headers=h).json()["share_update_inherit_dir"] is True
    assert client.put("/api/settings", headers=h, json={"share_update_inherit_dir": False}).status_code == 200
    assert client.get("/api/settings", headers=h).json()["share_update_inherit_dir"] is False
