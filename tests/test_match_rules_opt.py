"""匹配规则优化回归：沙盒分类型目标、类型字段强弱分层、标签/标题边界、规则校验告警、黑名单精确频道。"""
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ.setdefault("DATA_DIR", tempfile.mkdtemp(prefix="autosave_rules_opt_test_"))

import pytest
from fastapi.testclient import TestClient

from backend import auth, database as db
from backend.core import classifier, filters
from backend.main import app

client = TestClient(app)

MAGNET = "magnet:?xt=urn:btih:0123456789abcdef0123456789abcdef01234567"


def _reset_all():
    for t in ("transfers", "messages", "rules", "routes", "blacklist", "blacklist_hits",
              "subscriptions", "channels"):
        db.execute(f"DELETE FROM {t}")
    db.set_setting("type_field_classify_enabled", True)
    db.set_setting("type_word_map", [])
    db.set_setting("unclassified_action", "skip")
    db.set_setting("share_update_inherit_dir", True)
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


def _headers():
    return {"Authorization": f"Bearer {auth.make_token('admin')}"}


def _add_route(category, target, offline=""):
    db.execute("INSERT OR REPLACE INTO routes(account_id,category,target_dir,offline_dir) VALUES(1,?,?,?)",
               (category, target, offline))


def _add_rule(pattern, category, priority=10, scope="full", channels="", enabled=1):
    db.execute("INSERT INTO rules(account_id,pattern,category,priority,enabled,note,scope,channels)"
               " VALUES(1,?,?,?,?,'',?,?)", (pattern, category, priority, enabled, scope, channels))
    classifier.invalidate()


# ---------- 1. 沙盒：分享/云下载分别判定目标与跳过 ----------
def test_test_text_offline_only_and_mixed_targets():
    _add_rule(r"测试番", "动漫", priority=10)
    # 分享目录 skip、云下载目录有值
    _add_route("动漫", "skip", "/云下载/动漫")

    # 纯云下载消息：不应被误判为「云下载目录设为跳过」
    res = classifier.test_text(f"测试番 第01集 {MAGNET}")
    assert res["category"] == "动漫" and res["target_kind"] == "offline"
    assert res["offline_target_dir"] == "/云下载/动漫"
    assert res["share_skipped"] is True and res["offline_skipped"] is False
    assert res["skipped"] is False and res["skip_reason"] == ""

    # 混合消息：分享跳过、云下载可下 → 整体不跳过
    mixed = f"测试番 第01集 https://115.com/s/opt001 {MAGNET}"
    res2 = classifier.test_text(mixed)
    assert res2["share_links"] == 1 and res2["offline_links"] == 1
    assert res2["share_skipped"] is True and res2["offline_skipped"] is False
    assert res2["skipped"] is False
    assert res2["offline_target_dir"] == "/云下载/动漫"
    assert "分享转存目录设为跳过" in res2["share_skip_reason"]
    assert res2["offline_skip_reason"] == ""

    # 两者都 skip → 整体跳过，原因同时说明两类目录
    _add_route("动漫", "skip", "skip")
    res3 = classifier.test_text(mixed)
    assert res3["skipped"] is True
    assert "分享转存目录设为跳过" in res3["skip_reason"]
    assert "云下载目录设为跳过" in res3["skip_reason"]

    # 仅分享链接：分享跳过即整体跳过
    res4 = classifier.test_text("测试番 第01集 https://115.com/s/opt002")
    assert res4["skipped"] is True and "分享转存目录设为跳过" in res4["skip_reason"]


# ---------- 2. 类型字段强弱分层 ----------
def test_type_field_strong_before_rules_weak_after_rules():
    _add_rule(r"[（(\.](19|20)\d{2}[）)\.]", "电影", priority=40)
    _add_rule(r"(纪录片|纪实)", "纪录片", priority=15)

    # 泛题材词（剧情/犯罪）不得抢在通用正则之前把电影判成电视剧
    cat, _pat, src, _pri = classifier._classify_detail("某片 (2024)\n类型: 剧情, 犯罪")
    assert (cat, src) == ("电影", "rule")

    # 强信号（动画）仍优先于通用正则
    cat2, _pat2, src2, _pri2 = classifier._classify_detail("某片 (2024)\n类型: 动画")
    assert (cat2, src2) == ("动漫", "type_field")

    # 标题明确写纪录片，类型字段「历史」不能抢走
    cat3, _pat3, src3, _pri3 = classifier._classify_detail("某纪录片 (2024)\n类型: 历史")
    assert (cat3, src3) == ("纪录片", "rule")

    # 无规则命中时，泛题材词兜底为电视剧
    cat4, _pat4, src4, _pri4 = classifier._classify_detail("标题\n类型: 剧情, 爱情")
    assert (cat4, src4) == ("电视剧", "type_field")

    res = classifier.test_text("某片 (2024)\n类型: 剧情, 犯罪")
    assert res["category"] == "电影" and res["type_strength"] == "weak"
    res2 = classifier.test_text("某片 (2024)\n类型: 动画")
    assert res2["category"] == "动漫" and res2["type_strength"] == "strong"


# ---------- 3. 类型词精确优先 + 映射提示 ----------
def test_type_word_exact_match_beats_substring_and_warnings():
    db.set_setting("type_word_map", [
        {"category": "甲", "words": ["剧"]},
        {"category": "乙", "words": ["剧情"]},
    ])
    classifier.invalidate()
    # 整词相等（乙·剧情）优先于靠前分类的子串（甲·剧）
    assert classifier._classify_detail("标题\n类型: 剧情")[0] == "乙"

    warns = classifier.type_word_map_warnings([
        {"category": "甲", "words": ["剧"]},
        {"category": "乙", "words": ["剧", "剧情"]},
    ])
    assert any("1 个字符" in w for w in warns)
    assert any("同时出现在" in w for w in warns)

    h = _headers()
    data = client.get("/api/rules", headers=h).json()
    assert data["type_word_map_customized"] is True
    assert any("1 个字符" in w for w in data["type_word_map_warnings"])
    # 恢复默认：清空自定义配置后回落内置默认
    assert client.put("/api/rules", headers=h, json={"type_word_map": []}).status_code == 200
    data2 = client.get("/api/rules", headers=h).json()
    assert data2["type_word_map_customized"] is False
    assert data2["type_word_map"] == data2["default_type_word_map"]


# ---------- 4. 标签边界与 headline 括号保留 ----------
def test_tag_boundaries_and_headline_brackets():
    assert classifier._classify_detail("C#电影 某片")[0] == ""
    assert classifier._classify_detail("资源 https://115.com/s/abc#电影")[0] == ""
    assert classifier._classify_detail("推荐#电影 某片")[0] == "电影"
    assert classifier._classify_detail("#综艺 某节目")[0] == "综艺"

    assert classifier.headline("[字幕组] 名称 (2024)") == "[字幕组] 名称 (2024)"
    assert classifier.headline("📺 【名称】 (2024)") == "【名称】 (2024)"
    assert classifier.headline("| 名称 (2024)") == "名称 (2024)"

    _add_rule(r"^\[某字幕组\]", "动漫", priority=10, scope="headline")
    assert classifier._classify_detail("[某字幕组] 新番 第01集")[0] == "动漫"
    # headline 范围仍不匹配正文行
    assert classifier._classify_detail("普通标题\n[某字幕组] 正文")[0] == ""


# ---------- 5. 正则批量校验端点 + 保存告警 + GET 无效正则提示 ----------
def test_validate_endpoint_and_rule_warnings():
    h = _headers()
    r = client.post("/api/rules/validate", headers=h, json={
        "patterns": ["(?i:abc)", "(?<name>abc)", "(a+)+", "x" * 201, "雪中悍刀行"]})
    assert r.status_code == 200
    results = r.json()["results"]
    assert results[0]["error"] == ""
    assert results[1]["error"] != ""
    assert results[2]["error"] != ""
    assert "过长" in results[3]["error"]
    assert results[4]["error"] == ""

    # 重复规则 + 优先级并列 + 分类未配置目录 + 未知限定频道
    resp = client.put("/api/rules", headers=h, json={"rules": [
        {"pattern": "重复规则", "category": "电影", "priority": 10, "scope": "full", "channels": []},
        {"pattern": "重复规则", "category": "电视剧", "priority": 10, "scope": "full", "channels": []},
        {"pattern": "频道规则", "category": "动漫", "priority": 20, "channels": ["ghost_ch"]},
    ]})
    assert resp.status_code == 200
    warns = resp.json()["warnings"]
    assert any("完全相同" in w for w in warns)
    assert any("优先级 10" in w for w in warns)
    assert any("未配置目录映射" in w for w in warns)
    assert any("ghost_ch" in w for w in warns)

    # 提交 routes 后对应分类不再提示未配置目录
    resp2 = client.put("/api/rules", headers=h, json={
        "rules": [{"pattern": "甲", "category": "电影", "priority": 10, "channels": []}],
        "routes": [{"category": "电影", "target_dir": "/媒体库/电影"}],
    })
    assert resp2.status_code == 200
    assert not any("未配置目录映射" in w for w in resp2.json()["warnings"])

    # 历史非法正则：GET 回显 pattern_error，分类时被静默跳过
    db.execute("INSERT INTO rules(account_id,pattern,category,priority,enabled,note,scope,channels)"
               " VALUES(1,'(abc','电影',30,1,'','full','')")
    rules = client.get("/api/rules", headers=h).json()["rules"]
    bad = [x for x in rules if x["pattern"] == "(abc"][0]
    assert bad["pattern_error"] != ""


# ---------- 6. 黑名单频道精确匹配 ----------
def test_blacklist_channel_exact_and_substring():
    db.execute("INSERT INTO blacklist(account_id,type,value,note,created_at) VALUES(1,'channel','=movie_ch','',0)")
    db.execute("INSERT INTO blacklist(account_id,type,value,note,created_at) VALUES(1,'channel','电影','',0)")
    filters.invalidate()
    blocked, rtype, rval = filters.check_message("任意消息", channel="movie_ch")
    assert blocked is True and rtype == "channel" and rval == "=movie_ch"
    assert filters.check_message("任意消息", channel="@MOVIE_CH")[0] is True
    # 精确条目不再命中前缀相同的其他频道
    assert filters.check_message("任意消息", channel="movie_ch2")[0] is False
    # 默认条目仍按子串匹配
    assert filters.check_message("任意消息", channel="经典电影")[2] == "电影"
    assert filters.check_message("任意消息", channel="电影频道")[2] == "电影"


# ---------- 7. 规则索引、候选匹配与沙盒提示 ----------
def test_rule_index_candidates_and_sandbox_hints():
    _add_rule(r"雪中", "动漫", priority=10)
    _add_rule(r"雪中", "纪录片", priority=20)
    _add_rule(r"雪中", "电影", priority=5, channels='["chan_a"]')
    _add_rule(r"频道专属", "电影", priority=6, channels='["chan_a"]')

    idx = classifier._rule_index()
    assert all("_channels" not in r or not r["_channels"] for r in idx["generic"])
    assert [r["category"] for r in idx["by_channel"]["chan_a"]] == ["电影", "电影"]

    cands = []
    cat, _pat, src, _pri = classifier._classify_detail("雪中 #综艺", channel="chan_a", collect=cands)
    assert (cat, src) == ("综艺", "tag")
    assert [c["rule_kind"] for c in cands] == ["tag", "channel", "generic", "generic"]

    res = classifier.test_text("雪中 #综艺 https://115.com/s/cand001", channel="chan_a")
    assert res["match_kind"] == "tag"
    assert len(res["matched_rules"]) == 4 and res["shadowed_count"] == 3
    assert res["route_missing"] is True and res["tag_route_missing"] is True
    assert res["inherit_dir_enabled"] is True

    res2 = classifier.test_text("频道专属 https://115.com/s/cand002", channel="chan_a")
    assert res2["match_source"] == "rule" and res2["match_kind"] == "channel"
    assert res2["tag_route_missing"] is False and res2["route_missing"] is True

    db.set_setting("share_update_inherit_dir", False)
    assert classifier.test_text("频道专属 https://115.com/s/cand003")["inherit_dir_enabled"] is False


# ---------- 8. 类型字段来源也报告未配置目录 ----------
def test_test_text_route_missing_for_type_field_source():
    res = classifier.test_text("标题\n类型: 动画 https://115.com/s/tfmiss")
    assert res["category"] == "动漫" and res["match_source"] == "type_field"
    assert res["route_missing"] is True and res["tag_route_missing"] is False
    assert res["skipped"] is True and "未配置目录映射" in res["skip_reason"]
