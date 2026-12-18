"""类型字段推断回归：解析「类型: 动画, 动作冒险」、映射优先级、开关、自定义映射与 API。"""
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ.setdefault("DATA_DIR", tempfile.mkdtemp(prefix="autosave_typefield_test_"))

import pytest
from fastapi.testclient import TestClient

from backend import auth, database as db
from backend.core import classifier, pipeline
from backend.main import app

client = TestClient(app)

SAMPLE_ANIME = """📺 雪中悍刀行 (2026) S01E04 ✨ 4K WEB-DL DDP

🌟 评分: N/A
🎭 类型: 动画, 动作冒险
🌍 地区: China
🗣️ 语言: 汉语
👥 主演: 烽火戏诸侯, 余昌宇, 贺文潇, 白雪岑, 刘琮

📖 简介:
三年六千里苦旅，改编自同名动画。"""


def _reset_all():
    for t in ("transfers", "messages", "rules", "routes", "blacklist", "blacklist_hits", "subscriptions"):
        db.execute(f"DELETE FROM {t}")
    db.set_setting("type_field_classify_enabled", True)
    db.set_setting("type_word_map", [])
    db.set_setting("unclassified_action", "skip")
    db.set_setting("quality_policy_enabled", False)
    db.set_setting("subscription_only", False)
    classifier.invalidate()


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


# ---------- 1. 类型字段解析 ----------
def test_parse_type_field_variants():
    assert classifier.parse_type_field(SAMPLE_ANIME) == ["动画", "动作冒险"]
    # 加粗 + 全角冒号 + 多种分隔符
    assert classifier.parse_type_field("标题\n**类型**：剧情 / 爱情、悬疑") == ["剧情", "爱情", "悬疑"]
    assert classifier.parse_type_field("- 分类: 纪录片，纪实") == ["纪录片", "纪实"]
    # 无字段行：简介里的「动画」不得被当成类型字段
    assert classifier.parse_type_field("普通标题\n简介: 改编自同名动画") == []
    assert classifier.parse_type_field("") == []


# ---------- 2. 映射优先级（动漫 > 泛题材词） ----------
def test_type_field_mapping_priority():
    # 截图场景：动画 + 动作冒险 → 动漫（不得被「动作冒险」抢成电视剧）
    cat, pat, src, pri = classifier._classify_detail(SAMPLE_ANIME)
    assert (cat, pat, src, pri) == ("动漫", "动画", "type_field", None)
    # 只有泛题材词 → 电视剧
    assert classifier._classify_detail("标题\n类型: 剧情, 爱情")[0] == "电视剧"
    # 同时出现动画与剧情 → 映射表中动漫在前
    assert classifier._classify_detail("标题\n类型: 动画, 剧情")[0] == "动漫"
    # 纪录片映射排在电视剧之前
    assert classifier._classify_detail("标题\n类型: 纪录, 剧情")[0] == "纪录片"
    # 合并词条「动作冒险」命中泛词「动作」
    assert classifier._classify_detail("标题\n类型: 动作冒险")[0] == "电视剧"
    # 完全未命中 → 空
    assert classifier._classify_detail("标题\n类型: 未知标签")[0] == ""


# ---------- 3. 判定顺序：#标签 > 限定频道规则 > 类型字段 > 通用规则 ----------
def test_type_field_precedence():
    _add_rule(r"类型[:：].*(动画)", "电影", priority=1)  # 通用规则优先级更高也排在类型字段之后
    _add_rule(r"雪中悍刀行", "纪录片", priority=500, channels='["tv_ch"]')

    # 1) 标签优先于类型字段
    assert classifier._classify_detail("#电视剧\n类型: 动画, 动作冒险")[0] == "电视剧"
    # 2) 限定频道规则优先于类型字段（仅该频道生效）
    assert classifier._classify_detail(SAMPLE_ANIME, channel="tv_ch")[:3] == ("纪录片", "雪中悍刀行", "rule")
    # 3) 其他频道 / 未传频道：限定规则不生效，类型字段优先于通用规则
    assert classifier._classify_detail(SAMPLE_ANIME, channel="other_ch")[:3] == ("动漫", "动画", "type_field")
    assert classifier._classify_detail(SAMPLE_ANIME)[0] == "动漫"


# ---------- 4. 开关与自定义映射 ----------
def test_type_field_toggle_and_custom_map():
    _add_rule(r"雪中悍刀行", "纪录片", priority=10)
    # 关闭类型字段推断：回落到通用规则
    db.set_setting("type_field_classify_enabled", False)
    classifier.invalidate()
    assert classifier._classify_detail(SAMPLE_ANIME)[:3] == ("纪录片", "雪中悍刀行", "rule")
    res = classifier.test_text(SAMPLE_ANIME)
    assert res["match_source"] == "rule"
    assert res["type_words"] == ["动画", "动作冒险"]
    assert res["type_category"] == "" and res["type_field_enabled"] is False

    # 开启 + 自定义映射：动画 → 电影
    db.set_setting("type_field_classify_enabled", True)
    db.set_setting("type_word_map", [{"category": "电影", "words": ["动画"]}])
    classifier.invalidate()
    res2 = classifier.test_text(SAMPLE_ANIME)
    assert res2["match_source"] == "type_field" and res2["category"] == "电影"
    assert res2["matched_rule"] == "动画"
    assert res2["type_words"] == ["动画", "动作冒险"]
    assert res2["type_category"] == "电影" and res2["type_field_enabled"] is True

    # 自定义映射为空 → 回落内置默认
    db.set_setting("type_word_map", [])
    classifier.invalidate()
    assert classifier._classify_detail(SAMPLE_ANIME)[0] == "动漫"


# ---------- 5. 真实管道：同名作品按类型字段分流 ----------
def test_type_field_pipeline_routing():
    _add_route("动漫", "/媒体库/动漫")
    _add_route("电视剧", "/媒体库/电视剧")

    r1 = pipeline.process_message("ch_anime", 940001, SAMPLE_ANIME + "\nhttps://115.com/s/tf001")
    assert r1["queued"] == 1
    row1 = db.query("SELECT category,target_dir FROM transfers WHERE share_code='tf001'", one=True)
    assert row1["category"] == "动漫" and row1["target_dir"] == "/媒体库/动漫"

    live = "📺 雪中悍刀行 (2021) S01E04 4K\n🎭 类型: 剧情, 武侠, 古装\nhttps://115.com/s/tf002"
    r2 = pipeline.process_message("ch_tv", 940002, live)
    assert r2["queued"] == 1
    row2 = db.query("SELECT category,target_dir FROM transfers WHERE share_code='tf002'", one=True)
    assert row2["category"] == "电视剧" and row2["target_dir"] == "/媒体库/电视剧"


# ---------- 6. API：类型字段配置读写与校验 ----------
def _headers():
    return {"Authorization": f"Bearer {auth.make_token('admin')}"}


def test_api_type_field_config():
    h = _headers()
    data = client.get("/api/rules", headers=h).json()
    assert data["type_field_enabled"] is True
    assert data["type_word_map"] == data["default_type_word_map"]
    assert any(e["category"] == "动漫" and "动画" in e["words"] for e in data["type_word_map"])
    assert data["type_word_map_customized"] is False

    # 保存自定义映射 + 关闭开关
    r = client.put("/api/rules", headers=h, json={
        "type_field_enabled": False,
        "type_word_map": [
            {"category": "动漫", "words": ["动画", "动漫", "动画"]},
            {"category": "电视剧", "words": "剧情，爱情"},
        ],
    })
    assert r.status_code == 200
    data2 = client.get("/api/rules", headers=h).json()
    assert data2["type_field_enabled"] is False
    assert data2["type_word_map_customized"] is True
    assert data2["type_word_map"] == [
        {"category": "动漫", "words": ["动画", "动漫"]},
        {"category": "电视剧", "words": ["剧情", "爱情"]},
    ]
    # 已生效：关闭后不按类型字段分类
    assert classifier._classify_detail(SAMPLE_ANIME)[0] == ""

    # 非法映射被拒且不影响已有配置
    for bad in (
        [{"category": "", "words": ["动画"]}],
        [{"category": "动漫", "words": []}],
        [{"category": "动漫", "words": ["动画"]}, {"category": "动漫", "words": ["番剧"]}],
        "not-json",
    ):
        resp = client.put("/api/rules", headers=h, json={"type_word_map": bad})
        assert resp.status_code == 400
    assert client.get("/api/rules", headers=h).json()["type_word_map_customized"] is True

    # 传空数组恢复默认映射
    assert client.put("/api/rules", headers=h, json={"type_word_map": []}).status_code == 200
    data3 = client.get("/api/rules", headers=h).json()
    assert data3["type_word_map"] == data3["default_type_word_map"]
    assert data3["type_word_map_customized"] is False
