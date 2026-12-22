"""订阅追剧 CRUD 路由（TMDB 选剧路由已拆入 tmdb_browse.py）。"""
import json
import re
import sqlite3
import time

from fastapi import APIRouter, Depends, HTTPException

from ... import database as db
from ...core import logstream, subscribe as submod
from ...pan115 import manager as pan_mgr
from ..deps import require_user
from .tmdb_browse import (  # noqa: F401  # 向后兼容重导出
    _DISCOVER_CACHE,
    _POSTER_CACHE,
    _TV_SEASON_CACHE,
    _tmdb_get,
    _tmdb_item,
    tmdb_discover,
    tmdb_poster,
    tmdb_search,
)

router = APIRouter()


# ---------- subscriptions ----------
def _clean_aliases(value, dedupe_against: str = "", label: str = "别名") -> list[str]:
    """校验并归一化别名/排除词输入：接受字符串（换行/逗号分隔）或字符串数组。

    dedupe_against 用于别名输入：与主关键词归一化相同的项自动忽略，不占别名配额。
    """
    if value is None:
        return []
    if isinstance(value, str):
        parts = re.split(r"[\n,，;；]", value)
    elif isinstance(value, (list, tuple)):
        parts = list(value)
    else:
        raise HTTPException(400, f"{label}需为字符串或字符串数组")
    skip_norm = submod.normalize(dedupe_against) if dedupe_against else ""
    out, seen = [], set()
    for part in parts:
        s = str(part or "").strip()
        if not s:
            continue
        if len(s) > submod.MAX_KEYWORD_LEN:
            raise HTTPException(400, f"{label}「{s[:20]}…」超过 {submod.MAX_KEYWORD_LEN} 字符")
        n = submod.normalize(s)
        if n and n != skip_norm and n not in seen:
            seen.add(n)
            out.append(s)
    if len(out) > submod.MAX_ALIASES:
        raise HTTPException(400, f"{label}最多 {submod.MAX_ALIASES} 个")
    return out


def _clean_min_quality(value) -> str:
    """订阅级最低画质：空串=跟随全局设置。"""
    s = str(value or "").strip().lower()
    if s not in ("", "720p", "1080p", "2160p"):
        raise HTTPException(400, "订阅最低画质仅支持 跟随全局 / 720p / 1080p / 2160p")
    return s


def _clean_tmdb_meta(body: dict, current_id=None, current_kind="") -> tuple[int | None, str]:
    """校验 TMDB 元数据（仅做记录展示，不参与匹配）。"""
    tmdb_id = current_id
    if "tmdb_id" in body:
        raw = body.get("tmdb_id")
        if raw in (None, ""):
            tmdb_id = None
        else:
            try:
                tmdb_id = int(raw)
            except (TypeError, ValueError):
                raise HTTPException(400, "tmdb_id 必须为整数")
            if tmdb_id <= 0:
                raise HTTPException(400, "tmdb_id 必须为正整数")
    kind = current_kind or ""
    if "kind" in body:
        kind = str(body.get("kind") or "").strip()
        if kind not in ("", "tv", "movie"):
            raise HTTPException(400, "kind 仅支持 tv / movie")
    return tmdb_id, kind


def _reset_progress_sql(sub_id: int):
    db.execute(
        "UPDATE subscriptions SET last_ep='', last_season=NULL, last_episode=NULL,"
        " last_title='', last_match_at=NULL WHERE id=?", (sub_id,))


def _dedupe_aliases(aliases: list[str], keyword: str) -> list[str]:
    """别名与主关键词归一化相同的项自动去重（不占别名配额）。"""
    kn = submod.normalize(keyword)
    return [a for a in aliases if submod.normalize(a) != kn]


def _validate_excludes(excludes: list[str], keyword: str, aliases: list[str]) -> None:
    """排除词与关键词/别名冲突校验：排除词是匹配词子串时订阅将永远无法命中。"""
    terms = [(keyword, "关键词")] + [(a, "别名") for a in aliases]
    for ex in excludes:
        en = submod.normalize(ex)
        if not en:
            continue
        for term, label in terms:
            tn = submod.normalize(term)
            if tn and en in tn:
                raise HTTPException(
                    400,
                    f"排除词「{ex}」与{label}「{term}」冲突：命中{label}时必然被排除，订阅将永远无法命中")


@router.get("/subscriptions")
def list_subscriptions(_=Depends(require_user)):
    aid = pan_mgr.resolve_account_id(None)
    items = []
    for r in db.query("SELECT * FROM subscriptions WHERE account_id=? ORDER BY id DESC", (aid,)):
        row = dict(r)
        row["aliases"] = submod.aliases_of(row)  # 统一返回数组，前端好比对/展示
        row["exclude_keywords"] = submod.excludes_of(row)
        row["auto_disable_movie"] = bool(
            1 if row.get("auto_disable_movie") is None else row.get("auto_disable_movie")
        )
        items.append(row)
    return {"items": items,
            "subscription_only": bool(db.get_setting("subscription_only", False))}


def _as_bool(v) -> bool:
    if isinstance(v, str):
        return v.strip().lower() not in ("", "0", "false", "no", "off")
    return bool(v)


@router.post("/subscriptions")
def add_subscription(body: dict, _=Depends(require_user)):
    aid = pan_mgr.resolve_account_id(None)
    kw = str(body.get("keyword") or "").strip()
    if not kw:
        raise HTTPException(400, "关键词不能为空")
    if not submod.normalize(kw):
        raise HTTPException(400, "关键词需包含有效文字或数字")
    if len(kw) > submod.MAX_KEYWORD_LEN:
        raise HTTPException(400, f"关键词最长 {submod.MAX_KEYWORD_LEN} 字符")
    aliases = _clean_aliases(body.get("aliases"), dedupe_against=kw)
    excludes = _clean_aliases(body.get("exclude_keywords"), label="排除词")
    _validate_excludes(excludes, kw, aliases)
    conflict = submod.find_conflict(kw, aliases, account_id=aid)
    if conflict:
        raise HTTPException(400, f"订阅「{kw}」与现有订阅「{conflict['keyword']}」重复")
    tmdb_id, kind = _clean_tmdb_meta(body)
    min_quality = _clean_min_quality(body.get("min_quality"))
    auto_dis = 1 if _as_bool(body.get("auto_disable_movie", True)) else 0
    try:
        db.execute(
            "INSERT INTO subscriptions(account_id,keyword,note,aliases,exclude_keywords,tmdb_id,kind,min_quality,auto_disable_movie,created_at)"
            " VALUES(?,?,?,?,?,?,?,?,?,?)",
            (aid, kw, str(body.get("note") or "")[:200],
             json.dumps(aliases, ensure_ascii=False),
             json.dumps(excludes, ensure_ascii=False),
             tmdb_id, kind, min_quality, auto_dis, time.time()))
    except sqlite3.IntegrityError:
        raise HTTPException(400, f"订阅「{kw}」已存在")
    submod.invalidate_cache(aid)
    logstream.info("subscribe", f"添加追剧订阅：{kw}（别名 {len(aliases)} 个）")
    return {"ok": True}


@router.put("/subscriptions/{sub_id}")
def update_subscription(sub_id: int, body: dict, _=Depends(require_user)):
    aid = pan_mgr.resolve_account_id(None)
    sub = db.query("SELECT * FROM subscriptions WHERE id=? AND account_id=?", (sub_id, aid), one=True)
    if not sub:
        raise HTTPException(404, "订阅不存在")
    row = dict(sub)
    sets: list[str] = []
    params: list = []

    if "enabled" in body:
        sets.append("enabled=?")
        params.append(1 if _as_bool(body["enabled"]) else 0)

    new_kw = str(row.get("keyword") or "").strip()
    kw_changed = False
    if "keyword" in body:
        kw = str(body["keyword"] or "").strip()
        if not kw:
            raise HTTPException(400, "关键词不能为空")
        if not submod.normalize(kw):
            raise HTTPException(400, "关键词需包含有效文字或数字")
        if len(kw) > submod.MAX_KEYWORD_LEN:
            raise HTTPException(400, f"关键词最长 {submod.MAX_KEYWORD_LEN} 字符")
        kw_changed = submod.normalize(kw) != submod.normalize(new_kw)
        kw_text_changed = kw != new_kw
        new_kw = kw
    else:
        kw_text_changed = False
    old_aliases = submod.aliases_of(row)
    new_aliases = old_aliases
    if "aliases" in body:
        new_aliases = _clean_aliases(body.get("aliases"), dedupe_against=new_kw)
    new_aliases = _dedupe_aliases(new_aliases, new_kw)
    aliases_changed = new_aliases != old_aliases
    old_excludes = submod.excludes_of(row)
    new_excludes = old_excludes
    if "exclude_keywords" in body:
        new_excludes = _clean_aliases(body.get("exclude_keywords"), label="排除词")
    if "keyword" in body or "aliases" in body or "exclude_keywords" in body:
        _validate_excludes(new_excludes, new_kw, new_aliases)
    if kw_changed or aliases_changed:
        conflict = submod.find_conflict(new_kw, new_aliases, exclude_id=sub_id, account_id=aid)
        if conflict:
            raise HTTPException(400, f"订阅「{new_kw}」与现有订阅「{conflict['keyword']}」重复")
    if kw_text_changed:
        sets.append("keyword=?")
        params.append(new_kw)
    if aliases_changed:
        sets.append("aliases=?")
        params.append(json.dumps(new_aliases, ensure_ascii=False))

    tmdb_id, kind = _clean_tmdb_meta(body, row.get("tmdb_id"), row.get("kind") or "")
    if "tmdb_id" in body:
        sets.append("tmdb_id=?")
        params.append(tmdb_id)
    if "kind" in body:
        sets.append("kind=?")
        params.append(kind)
    if "min_quality" in body:
        sets.append("min_quality=?")
        params.append(_clean_min_quality(body.get("min_quality")))
    if "exclude_keywords" in body:
        sets.append("exclude_keywords=?")
        params.append(json.dumps(new_excludes, ensure_ascii=False))
    if "note" in body:
        sets.append("note=?")
        params.append(str(body.get("note") or "")[:200])
    if "auto_disable_movie" in body:
        sets.append("auto_disable_movie=?")
        params.append(1 if _as_bool(body.get("auto_disable_movie")) else 0)

    if sets:
        params.extend([sub_id, aid])
        try:
            db.execute(f"UPDATE subscriptions SET {', '.join(sets)} WHERE id=? AND account_id=?", tuple(params))
        except sqlite3.IntegrityError:
            raise HTTPException(400, f"订阅「{new_kw}」已存在")
    # 关键词归一化语义变更后旧剧的进度不再适用；reset_progress 显式重置也可
    if _as_bool(body.get("reset_progress", False)) or kw_changed:
        _reset_progress_sql(sub_id)
    submod.invalidate_cache(aid)
    return {"ok": True}


@router.delete("/subscriptions/{sub_id}")
def delete_subscription(sub_id: int, _=Depends(require_user)):
    aid = pan_mgr.resolve_account_id(None)
    row = db.query("SELECT keyword FROM subscriptions WHERE id=? AND account_id=?", (sub_id, aid), one=True)
    db.execute("DELETE FROM subscriptions WHERE id=? AND account_id=?", (sub_id, aid))
    submod.invalidate_cache(aid)
    if row:
        logstream.info("subscribe", f"删除追剧订阅: {row['keyword']}")
    return {"ok": True}


@router.post("/subscriptions/test")
def test_subscription_match(body: dict, _=Depends(require_user)):
    """匹配测试：输入消息文本（可选频道）预览命中/排除/是否新集，不写库不发通知。"""
    text = str(body.get("text") or "")
    if not text.strip():
        raise HTTPException(400, "请输入要测试的消息文本")
    if len(text) > 5000:
        raise HTTPException(400, "测试文本过长（最多 5000 字符）")
    aid = pan_mgr.resolve_account_id(None)
    res = submod.explain_matches(text, account_id=aid)
    channel = str(body.get("channel") or "").strip().lstrip("@")
    ch_row = None
    if channel:
        ch_row = db.query(
            "SELECT sub_only FROM channels WHERE account_id=? AND name=? COLLATE NOCASE",
            (aid, channel), one=True)
    if ch_row is not None:
        sub_only = bool(ch_row["sub_only"])
        sub_only_source = "channel"
    else:
        sub_only = submod.subscription_only()
        sub_only_source = "global"
    matched_ids = [it["id"] for it in res["items"] if it["matched"]]
    res.update({
        "channel": channel,
        "sub_only": sub_only,
        "sub_only_source": sub_only_source,
        "sub_only_skipped": bool(sub_only and not matched_ids),
        "matched_count": len(matched_ids),
    })
    return res


@router.post("/subscriptions/batch")
def batch_subscriptions(body: dict, _=Depends(require_user)):
    """批量启用/停用/删除订阅。"""
    action = str(body.get("action") or "").strip().lower()
    if action not in ("enable", "disable", "delete"):
        raise HTTPException(400, "批量操作仅支持 enable / disable / delete")
    raw_ids = body.get("ids")
    if not isinstance(raw_ids, list) or not raw_ids:
        raise HTTPException(400, "请选择至少一条订阅")
    ids: list[int] = []
    for v in raw_ids[:500]:
        try:
            n = int(v)
        except (TypeError, ValueError):
            continue
        if n > 0 and n not in ids:
            ids.append(n)
    if not ids:
        raise HTTPException(400, "请选择至少一条订阅")
    aid = pan_mgr.resolve_account_id(None)
    placeholders = ",".join("?" * len(ids))
    if action == "delete":
        count = db.execute(
            f"DELETE FROM subscriptions WHERE account_id=? AND id IN ({placeholders})",
            (aid, *ids))
    else:
        count = db.execute(
            f"UPDATE subscriptions SET enabled=? WHERE account_id=? AND id IN ({placeholders})",
            (1 if action == "enable" else 0, aid, *ids))
    submod.invalidate_cache(aid)
    label = {"enable": "启用", "disable": "停用", "delete": "删除"}[action]
    logstream.info("subscribe", f"批量{label}订阅：{count} 条")
    return {"ok": True, "count": int(count or 0)}

