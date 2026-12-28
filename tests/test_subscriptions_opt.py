"""订阅追剧模块优化回归：无集数哨兵、向前补全同剧匹配、旧集保护、电影完结停用、匹配测试与批量操作等。"""
import asyncio
import json
import os
import sys
import tempfile
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ.setdefault("DATA_DIR", tempfile.mkdtemp(prefix="autosave_sub_opt_test_"))

import pytest
from fastapi.testclient import TestClient

from backend import auth, database as db
from backend.core import episode, pipeline, subscribe as submod
from backend.main import app
from backend.tg import episode_backfill
from backend.worker import jobs

client = TestClient(app)


def _reset_all():
    for t in ("transfers", "messages", "subscriptions", "channels", "routes"):
        db.execute(f"DELETE FROM {t}")
    db.set_setting("subscription_only", False)
    db.set_setting("quality_policy_enabled", False)
    db.set_setting("quality_min_resolution", "")
    db.set_setting("wash_enabled", False)
    db.set_setting("unclassified_action", "/媒体库/未分类")
    db.set_setting("share_update_inherit_dir", True)
    db.set_setting("share_update_enabled", True)
    db.set_setting("backfill_max_pages", 0)
    db.set_setting("backfill_searched_min", {})
    db.set_setting(episode_backfill._PENDING_KEY, [])
    submod.invalidate_cache()
    episode_backfill._searched_min = None
    for cat in ("电视剧", "电影", "动漫", "综艺", "纪录片", "未分类"):
        db.execute("INSERT OR REPLACE INTO routes(account_id,category,target_dir,offline_dir)"
                   " VALUES(1,?,?,?)", (cat, f"/媒体库/{cat}", "/媒体库/云下载"))


@pytest.fixture(autouse=True)
def _setup():
    db.init()
    db.set_setting("web_username", "admin")
    db.set_setting("web_password_hash", auth.hash_password("admin123"))
    _reset_all()
    yield


def _headers():
    return {"Authorization": f"Bearer {auth.make_token('admin')}"}


def _add_sub(keyword, **kw):
    cols = ["keyword", "created_at"]
    vals = [keyword, time.time()]
    for k, v in kw.items():
        if k in ("aliases", "exclude_keywords") and isinstance(v, (list, tuple)):
            v = json.dumps(v, ensure_ascii=False)
        cols.append(k)
        vals.append(v)
    sql = f"INSERT INTO subscriptions({','.join(cols)}) VALUES({','.join('?' * len(cols))})"
    db.execute(sql, tuple(vals))
    submod.invalidate_cache()
    return db.query("SELECT * FROM subscriptions WHERE keyword=?", (keyword,), one=True)["id"]


def _sub(sub_id):
    return dict(db.query("SELECT * FROM subscriptions WHERE id=?", (sub_id,), one=True))


# ---------- P0-1 无集数重复命中只通知一次 ----------
def test_no_episode_sentinel_notifies_once():
    sid = _add_sub("无集数测试")
    sub = _sub(sid)
    assert submod.record_progress(sub, "无集数测试 2024 1080p") is True
    row = _sub(sid)
    assert row["last_ep"] == "" and row["last_episode"] == 0
    # 第二次无集数命中不再视为新集（旧实现每次都会返回 True 重复推送）
    assert submod.record_progress(_sub(sid), "无集数测试 2024 2160p") is False
    # 之后识别到真实集数仍能正常推进
    assert submod.record_progress(_sub(sid), "无集数测试 第3集", None, 3, "ep") is True
    assert _sub(sid)["last_ep"] == "第3集"
    assert _sub(sid)["last_episode"] == 3


# ---------- P0-2 base_title 剥离发布规格与合集标记 ----------
def test_backfill_base_title_normalizes_release_variants():
    b = episode_backfill.base_title
    assert b("伟大的长征 (2026) S01E52") == "伟大的长征"
    assert b("伟大的长征 (2026) S01E52 2160p WEB-DL H265 中字") == "伟大的长征"
    assert b("伟大的长征.2026.S01E53.1080p.WEB-DL.x264.中英双字") == "伟大的长征"
    assert b("伟大的长征 全39集 S01E01-E03 4K") == "伟大的长征"
    assert b("The.Show.2025.S01E01.2160p.WEB-DL.H265") == "theshow"
    assert b("某剧 第二季 更至12集") == "某剧"
    # 同剧不同发布格式仍能跨帖匹配；第 1 季（S01）与无季号（第03集/EP03）互认，S02 仍严格隔离
    assert episode_backfill._match_post(
        "伟大的长征 (2026) S01E03 2160p WEB-DL H265 https://115.com/s/x", "伟大的长征", 1, 5) == 3
    assert episode_backfill._match_post(
        "伟大的长征 第03集 2160p https://115.com/s/x", "伟大的长征", 1, 5) == 3
    assert episode_backfill._match_post(
        "伟大的长征 S01E03 2160p https://115.com/s/x", "伟大的长征", None, 5) == 3
    assert episode_backfill._match_post(
        "伟大的长征 第03集 2160p https://115.com/s/x", "伟大的长征", 2, 5) is None
    assert episode_backfill._match_post(
        "尚公主 (2026) S01E03 2160p https://115.com/s/x", "伟大的长征", 1, 5) is None
    assert episode_backfill._match_post(
        "伟大的长征 第二季 S02E03 https://115.com/s/x", "伟大的长征", 1, 5) is None
    # should_backfill 仍按原口径返回
    assert episode_backfill.should_backfill("伟大的长征 (2026) S01E52 2160p") == ("伟大的长征", 1, 52)


def test_backfill_submit_normalizes_manual_base():
    async def run():
        return await episode_backfill.submit_backfill(
            "ch_bf", 100, "伟大的长征 (2026) S01E05", base="伟大的长征 4K", ep=5)
    res = asyncio.run(run())
    assert res["base"] == "伟大的长征"
    assert res["episodes"] == "S01 E01~E04"


# ---------- P0-3 旧集重发/向前补全不刷新最近命中 ----------
def test_older_episode_does_not_refresh_last_hit():
    sid = _add_sub("旧集保护剧")
    assert submod.record_progress(_sub(sid), "旧集保护剧 S02E05", 2, 5, "ep") is True
    db.execute("UPDATE subscriptions SET last_title='当前追更标题', last_match_at=? WHERE id=?",
               (12345.0, sid))
    # 更早的旧集重发：不推进、不刷新最近命中
    assert submod.record_progress(_sub(sid), "旧集保护剧 S01E03", 1, 3, "ep") is False
    row = _sub(sid)
    assert row["last_ep"] == "S02E05"
    assert row["last_title"] == "当前追更标题"
    assert row["last_match_at"] == 12345.0
    # 同一集重发：仍视为最近命中，刷新标题与时间
    assert submod.record_progress(_sub(sid), "旧集保护剧 S02E05 重发", 2, 5, "ep") is False
    row = _sub(sid)
    assert row["last_title"] == "旧集保护剧 S02E05 重发"
    assert row["last_match_at"] != 12345.0


def test_pipeline_backfill_older_episode_keeps_progress():
    sid = _add_sub("补全进度剧")
    db.execute("UPDATE subscriptions SET last_ep='S02E05', last_season=2, last_episode=5,"
               " last_title='当前追更标题', last_match_at=? WHERE id=?", (12345.0, sid))
    r = pipeline.process_message(
        "ch_bf2", 910001, "补全进度剧 S01E03 1080p https://115.com/s/bfold1", False, True)
    assert r["queued"] == 1
    row = _sub(sid)
    assert row["last_ep"] == "S02E05" and row["last_episode"] == 5
    assert row["last_title"] == "当前追更标题"
    assert row["last_match_at"] == 12345.0


# ---------- P1-4 旧库 last_ep 字符串回退解析 ----------
def test_legacy_last_ep_fallback_after_db_reread():
    sid = _add_sub("旧库进度剧")
    db.execute("UPDATE subscriptions SET last_ep='第5集', last_season=NULL, last_episode=NULL WHERE id=?",
               (sid,))
    assert submod.record_progress(_sub(sid), "旧库进度剧 第5集", None, 5, "ep") is False
    assert submod.record_progress(_sub(sid), "旧库进度剧 第6集", None, 6, "ep") is True
    row = _sub(sid)
    assert row["last_ep"] == "第6集" and row["last_episode"] == 6
    # 带季的旧字符串同理
    sid2 = _add_sub("旧库季进度剧")
    db.execute("UPDATE subscriptions SET last_ep='S02E05', last_season=NULL, last_episode=NULL WHERE id=?",
               (sid2,))
    assert submod.record_progress(_sub(sid2), "旧库季进度剧 S02E05", 2, 5, "ep") is False


# ---------- P1-5 多订阅命中：确定性主订阅 + 最严画质门槛 ----------
def test_multi_sub_hit_quality_owner_and_strictest_min_quality():
    db.set_setting("quality_policy_enabled", True)
    short_id = _add_sub("多命中质量剧", min_quality="720p")
    long_id = _add_sub("多命中质量剧 收藏版", min_quality="1080p")
    # 最严门槛 1080p 生效：720p 被拦截
    r1 = pipeline.process_message(
        "qch", 920001, "多命中质量剧 收藏版 S01E01 720p https://115.com/s/mq720")
    assert r1["skipped"] == 1
    row = db.query("SELECT error FROM transfers WHERE share_code='mq720'", one=True)
    assert "画质低于最低要求" in row["error"]
    # 达标入队：主订阅按最长关键词确定性选为 long_id
    r2 = pipeline.process_message(
        "qch", 920002, "多命中质量剧 收藏版 S01E01 1080p WEB-DL https://115.com/s/mq1080")
    assert r2["queued"] == 1
    tr = db.query("SELECT sub_id, episode_key FROM transfers WHERE share_code='mq1080'", one=True)
    assert tr["sub_id"] == long_id and tr["episode_key"] == "S01E01"
    # 多订阅命中时同集择优仍生效（旧实现直接关闭择优）
    r3 = pipeline.process_message(
        "qch", 920003, "多命中质量剧 收藏版 S01E01 1080p WEB-DL https://115.com/s/mqdup")
    assert r3["skipped"] == 1
    row3 = db.query("SELECT error FROM transfers WHERE share_code='mqdup'", one=True)
    assert "同等或更高画质" in row3["error"]
    assert short_id != long_id


def test_multi_sub_hit_owner_prefers_longest_keyword():
    long_id = _add_sub("长词归属测试 加长版")
    _add_sub("长词归属测试")
    r = pipeline.process_message(
        "qch2", 920011, "长词归属测试 加长版 S01E02 1080p https://115.com/s/owner1")
    assert r["queued"] == 1
    tr = db.query("SELECT sub_id FROM transfers WHERE share_code='owner1'", one=True)
    assert tr["sub_id"] == long_id


# ---------- P1-6 订阅匹配测试接口 ----------
def test_subscription_test_endpoint_preview_and_excludes():
    h = _headers()
    r = client.post("/api/subscriptions", headers=h, json={
        "keyword": "测试匹配剧", "aliases": ["TestMatch"], "exclude_keywords": ["预告"]})
    assert r.status_code == 200
    sid = [i for i in client.get("/api/subscriptions", headers=h).json()["items"]
           if i["keyword"] == "测试匹配剧"][0]["id"]

    res = client.post("/api/subscriptions/test", headers=h,
                      json={"text": "测试匹配剧 S01E05 1080p"}).json()
    assert res["ep_key"] == "S01E05" and res["matched_count"] == 1
    it = res["items"][0]
    assert it["matched"] is True and it["matched_term"] == "测试匹配剧" and it["is_new"] is True
    # 测试不写库、不推进进度
    assert _sub(sid)["last_ep"] == ""

    res2 = client.post("/api/subscriptions/test", headers=h,
                       json={"text": "TestMatch 预告"}).json()
    assert res2["matched_count"] == 0
    assert res2["items"][0]["matched"] is False
    assert res2["items"][0]["excluded_by"] == "预告"

    # 仅订阅频道未命中 → 提示会被跳过；命中则不会
    db.execute("INSERT INTO channels(account_id,type,name,sub_only,created_at) VALUES(1,'polling','subonlych',1,?)",
               (time.time(),))
    res3 = client.post("/api/subscriptions/test", headers=h,
                       json={"text": "完全无关的消息", "channel": "subonlych"}).json()
    assert res3["sub_only"] is True and res3["sub_only_source"] == "channel"
    assert res3["sub_only_skipped"] is True
    res4 = client.post("/api/subscriptions/test", headers=h,
                       json={"text": "测试匹配剧 S01E06", "channel": "subonlych"}).json()
    assert res4["sub_only_skipped"] is False and res4["matched_count"] == 1

    assert client.post("/api/subscriptions/test", headers=h, json={"text": "  "}).status_code == 400


# ---------- P1-7 电影订阅成功后才自动停用 ----------
def test_movie_auto_disable_only_on_transfer_success():
    sid = _add_sub("电影自动停用测试", kind="movie", auto_disable_movie=1)
    r = pipeline.process_message(
        "mvch", 930001, "电影自动停用测试 (2024) 1080p WEB-DL https://115.com/s/moviead1")
    assert r["queued"] == 1
    tr = db.query("SELECT sub_id, episode_key FROM transfers WHERE share_code='moviead1'", one=True)
    assert tr["sub_id"] == sid and tr["episode_key"] == "MOVIE"
    # 入队阶段不再停用（转存失败不消耗订阅）
    assert _sub(sid)["enabled"] == 1
    # 真实成功回调后才停用
    assert submod.disable_movie_on_success(sid) is True
    assert _sub(sid)["enabled"] == 0
    assert submod.disable_movie_on_success(sid) is False  # 已停用幂等

    # 关闭自动停用 / 非电影订阅不处理
    sid2 = _add_sub("电影不自动停用", kind="movie", auto_disable_movie=0)
    assert submod.disable_movie_on_success(sid2) is False
    assert _sub(sid2)["enabled"] == 1
    sid3 = _add_sub("电视剧不自动停用", kind="tv", auto_disable_movie=1)
    assert submod.disable_movie_on_success(sid3) is False
    assert _sub(sid3)["enabled"] == 1

    # 直接调用 record_progress（旧调用口径）仍保持原自动停用行为
    db.execute("UPDATE subscriptions SET enabled=1, last_ep='', last_season=NULL, last_episode=NULL,"
               " last_title='', last_match_at=NULL WHERE id=?", (sid,))
    submod.invalidate_cache()
    assert submod.record_progress(_sub(sid), "电影自动停用测试 (2024)") is True
    assert _sub(sid)["enabled"] == 0


# ---------- P1-8 别名去重与排除词冲突校验 ----------
def test_alias_keyword_dedupe_and_exclude_conflict_validation():
    h = _headers()
    aliases = ["冲突测试"] + [f"别名{i}" for i in range(20)]
    r = client.post("/api/subscriptions", headers=h, json={
        "keyword": "冲突测试", "aliases": aliases})
    assert r.status_code == 200
    item = [i for i in client.get("/api/subscriptions", headers=h).json()["items"]
            if i["keyword"] == "冲突测试"][0]
    assert len(item["aliases"]) == 20 and "冲突测试" not in item["aliases"]

    # 排除词是关键词/别名的子串 → 永远无法命中，400 拦截
    r2 = client.post("/api/subscriptions", headers=h, json={
        "keyword": "排除冲突", "exclude_keywords": ["排除"]})
    assert r2.status_code == 400
    r3 = client.post("/api/subscriptions", headers=h, json={
        "keyword": "排除冲突2", "aliases": ["Other Name"], "exclude_keywords": ["othername"]})
    assert r3.status_code == 400
    # 更新时同样校验
    r4 = client.put(f"/api/subscriptions/{item['id']}", headers=h,
                    json={"exclude_keywords": ["冲突"]})
    assert r4.status_code == 400
    # 不冲突的排除词正常保存
    r5 = client.put(f"/api/subscriptions/{item['id']}", headers=h,
                    json={"exclude_keywords": ["花絮", "预告"]})
    assert r5.status_code == 200


# ---------- P2-9 批量操作接口 ----------
def test_subscriptions_batch_api():
    h = _headers()
    ids = []
    for kw in ("批量测试A", "批量测试B"):
        assert client.post("/api/subscriptions", headers=h, json={"keyword": kw}).status_code == 200
        ids.append([i for i in client.get("/api/subscriptions", headers=h).json()["items"]
                    if i["keyword"] == kw][0]["id"])
    r = client.post("/api/subscriptions/batch", headers=h,
                    json={"action": "disable", "ids": ids})
    assert r.status_code == 200 and r.json()["count"] == 2
    items = {i["id"]: i for i in client.get("/api/subscriptions", headers=h).json()["items"]}
    assert items[ids[0]]["enabled"] == 0 and items[ids[1]]["enabled"] == 0
    r = client.post("/api/subscriptions/batch", headers=h,
                    json={"action": "enable", "ids": ids})
    assert r.json()["count"] == 2
    items = {i["id"]: i for i in client.get("/api/subscriptions", headers=h).json()["items"]}
    assert items[ids[0]]["enabled"] == 1 and items[ids[1]]["enabled"] == 1
    r = client.post("/api/subscriptions/batch", headers=h,
                    json={"action": "delete", "ids": ids})
    assert r.json()["count"] == 2
    left = {i["keyword"] for i in client.get("/api/subscriptions", headers=h).json()["items"]}
    assert "批量测试A" not in left and "批量测试B" not in left
    assert client.post("/api/subscriptions/batch", headers=h,
                       json={"action": "bad", "ids": ids}).status_code == 400
    assert client.post("/api/subscriptions/batch", headers=h,
                       json={"action": "delete", "ids": []}).status_code == 400


# ---------- P2-11 短英文词 NFKC 边界匹配 ----------
def test_short_english_term_nfkc_boundary():
    sid = _add_sub("IT")
    hits = submod.match_all("ＩＴ 第01集 1080p")
    assert [h["id"] for h in hits] == [sid]
    assert submod.match_all("it's a test") == []
    assert submod.match_all("supernatural S01E01") == []
    # 全角文本上的排除词同样生效（只命中 IT 订阅，带排除词的订阅被拦截）
    sid2 = _add_sub("短词排除测试", exclude_keywords=["IT"])
    assert [h["id"] for h in submod.match_all("短词排除测试 ＩＴ 第01集")] == [sid]
    assert [h["id"] for h in submod.match_all("短词排除测试 第01集")] == [sid2]


# ---------- P2-12 范围集取最大集 + 合并季号展示 ----------
def test_episode_range_parses_max_and_merged_season():
    assert episode.parse("剧名 S01E01-E03") == (1, 3, "ep")
    assert episode.parse("剧名 第1-3集") == (None, 3, "ep")
    assert episode.parse("剧名 EP01-EP03") == (None, 3, "ep")
    assert episode.parse("剧名 S01E01E02") == (1, 2, "ep")
    assert episode.extract_episode_keys("剧名.S01E01-E03.mkv") == [
        (1, 1, "ep", ""), (1, 2, "ep", ""), (1, 3, "ep", "")]
    sid = _add_sub("范围集测试剧")
    assert submod.record_progress(_sub(sid), "范围集测试剧 S01E01-E03", 1, 3, "ep") is True
    assert _sub(sid)["last_ep"] == "S01E03"
    # 无季号的新集沿用已有季号展示（不再变成「第5集」）
    assert submod.record_progress(_sub(sid), "范围集测试剧 第5集", None, 5, "ep") is True
    assert _sub(sid)["last_ep"] == "S01E05"


# ---------- P2-13 已搜索范围按账号隔离并持久化 + 自适应预算 ----------
def test_searched_floor_persist_and_budget():
    assert episode_backfill._get_searched_floor(1, "ch", "剧") == 0
    episode_backfill._remember_searched_floor(1, "ch", "剧", 100, 40)
    assert episode_backfill._get_searched_floor(1, "ch", "剧") == 40
    assert episode_backfill._get_searched_floor(2, "ch", "剧") == 0  # 账号隔离
    saved = db.get_setting("backfill_searched_min", {})
    assert saved.get("1|ch|剧") == 40
    # 模拟进程重启：内存清空后从设置恢复
    episode_backfill._searched_min = None
    assert episode_backfill._get_searched_floor(1, "ch", "剧") == 40
    # 更早范围取更小值
    episode_backfill._remember_searched_floor(1, "ch", "剧", 100, 60)
    assert episode_backfill._get_searched_floor(1, "ch", "剧") == 40
    # 预算：默认 50 页起，集数多时自适应放宽，上限 200；支持设置覆盖
    assert episode_backfill._page_budget(5) == 50
    assert episode_backfill._page_budget(52) == 104
    assert episode_backfill._page_budget(500) == 200
    db.set_setting("backfill_max_pages", 20)
    assert episode_backfill._page_budget(52) == 20


# ---------- P2-14 补全失败/频道不可用推送通知 ----------
def test_backfill_notifies_on_channel_failure_and_abort(monkeypatch):
    sent = []
    monkeypatch.setattr(jobs, "notify", lambda msg: sent.append(msg) or True)

    req = {"uid": "u1", "account_id": 1, "channel": "ubch", "message_id": 100,
           "title": "测试剧 S01E05", "base": "测试剧", "season": 1, "ep": 5,
           "anchor_category": "", "anchor_target": ""}
    db.execute("INSERT INTO channels(account_id,type,name,sub_only,created_at) VALUES(1,'userbot','ubch',0,?)",
               (time.time(),))
    asyncio.run(episode_backfill._process_request(req))
    assert sent and "未执行" in sent[-1] and "Userbot" in sent[-1]

    # 频道已被删除/不在监控列表
    req2 = dict(req, channel="ghostch")
    asyncio.run(episode_backfill._process_request(req2))
    assert "不在监控列表" in sent[-1]

    # 轮询频道翻页异常 → 明确失败通知，且不推进已搜索范围
    db.execute("INSERT INTO channels(account_id,type,name,sub_only,created_at) VALUES(1,'polling','pollch',0,?)",
               (time.time(),))
    class _Resp:
        status_code = 502
        text = ""
    class _FakeClient:
        async def __aenter__(self):
            return self
        async def __aexit__(self, *a):
            return False
        async def get(self, *a, **k):
            return _Resp()
    monkeypatch.setattr(episode_backfill.httpx, "AsyncClient", lambda **kw: _FakeClient())
    req3 = dict(req, channel="pollch", base="测试剧")
    asyncio.run(episode_backfill._process_request(req3))
    assert "向前补全失败" in sent[-1] and "HTTP 502" in sent[-1]
    assert episode_backfill._get_searched_floor(1, "pollch", "测试剧") == 0


# ---------- P2-15 追剧通知附带订阅关键词/目标目录/洗版信息 ----------
def test_sub_progress_notification_includes_details(monkeypatch):
    sent = []
    monkeypatch.setattr(jobs, "notify", lambda msg: sent.append(msg) or True)
    _add_sub("通知测试剧")
    _add_sub("通知测试剧 第二季")
    hits = submod.match_all("通知测试剧 第二季 S01E05 1080p")
    assert len(hits) >= 2
    pipeline._record_sub_progress(
        hits, "通知测试剧 第二季 S01E05", "", "notifych", True,
        target="/媒体库/电视剧/通知测试剧", category="电视剧", wash_from=7,
        defer_disable=True)
    msg = sent[-1]
    assert "S01E05" in msg
    assert "订阅：" in msg and "通知测试剧" in msg
    assert "分类：电视剧" in msg
    assert "目标：/媒体库/电视剧/通知测试剧" in msg
    assert "♻️ 洗版升级：旧版 #7" in msg
    assert "@notifych" in msg
