"""分类匹配规则、目录映射路由与黑名单管理。"""
import time

from fastapi import APIRouter, Depends, HTTPException

from ... import database as db
from ...core import classifier, filters, logstream, patguard, pipeline
from ...pan115 import manager as pan_mgr
from ..deps import require_user
from ._common import _clean_dir_action

router = APIRouter()


# ---------- rules & routes ----------
@router.get("/rules")
def get_rules(_=Depends(require_user)):
    aid = pan_mgr.resolve_account_id(None)
    return {
        "rules": [dict(r) for r in db.query("SELECT * FROM rules WHERE account_id=? ORDER BY priority, id", (aid,))],
        "routes": [dict(r) for r in db.query("SELECT * FROM routes WHERE account_id=? ORDER BY category", (aid,))],
        "unclassified_action": db.get_account_setting(aid, "unclassified_action", "skip"),
    }


@router.put("/rules")
def save_rules(body: dict, _=Depends(require_user)):
    """保存规则与目录映射。

    - 只有请求里带 `rules` 时才替换规则（前端「目录映射」保存只传 routes，不能清空规则）
    - 带 `routes` 时按提交的完整列表同步：未提交的分类会被删除（支持删除分类映射）
    """
    aid = pan_mgr.resolve_account_id(None)
    saved_rules = saved_routes = None
    cleaned_rules = None
    cleaned_routes = None

    if "rules" in body:
        rules = body["rules"]
        if not isinstance(rules, list):
            raise HTTPException(400, "rules 必须是数组")
        cleaned_rules = []
        for i, r in enumerate(rules):
            if not isinstance(r, dict):
                raise HTTPException(400, f"第 {i + 1} 条规则格式不正确")
            pattern = str(r.get("pattern") or "").strip()
            category = str(r.get("category") or "").strip()
            if not pattern or not category:
                raise HTTPException(400, f"第 {i + 1} 条规则的正则和分类不能为空")
            err = patguard.validate_pattern(pattern)
            if err:
                raise HTTPException(400, f"第 {i + 1} 条规则：{err}")
            try:
                priority = int(r.get("priority", i + 1))
            except (TypeError, ValueError):
                raise HTTPException(400, f"第 {i + 1} 条规则的优先级必须是数字")
            if priority < 1:
                raise HTTPException(400, f"第 {i + 1} 条规则的优先级必须是大于等于 1 的整数")
            if priority > 9999:
                raise HTTPException(400, f"第 {i + 1} 条规则的优先级不能超过 9999")
            note = str(r.get("note") or "").strip()[:120]
            cleaned_rules.append((aid, pattern, category, priority, 1 if r.get("enabled", 1) else 0, note))

    if "routes" in body:
        routes = body["routes"]
        if not isinstance(routes, list):
            raise HTTPException(400, "routes 必须是数组")
        cleaned_routes = []
        categories = set()
        for i, r in enumerate(routes):
            if not isinstance(r, dict):
                raise HTTPException(400, f"第 {i + 1} 个分类映射格式不正确")
            category = str(r.get("category") or "").strip()
            target = _clean_dir_action(r.get("target_dir") or "")
            raw_off = str(r.get("offline_dir") or "").strip()
            offline = _clean_dir_action(raw_off) if raw_off else ""
            if not category:
                raise HTTPException(400, f"第 {i + 1} 个分类映射的分类名不能为空")
            if category in categories:
                raise HTTPException(400, f"分类映射中存在重复分类「{category}」")
            if not target:
                raise HTTPException(400, f"分类「{category}」的分享转存目录不能为空（可填 skip）")
            categories.add(category)
            cleaned_routes.append((aid, category, target, offline))
        saved_routes = len(categories)

    if cleaned_rules is not None or cleaned_routes is not None:
        # 全部校验通过后同一事务原子提交，防止 rules 成功但 routes 校验失败导致半套状态
        with db.transaction() as con:
            if cleaned_rules is not None:
                con.execute("DELETE FROM rules WHERE account_id=?", (aid,))
                con.executemany("INSERT INTO rules(account_id,pattern,category,priority,enabled,note) VALUES(?,?,?,?,?,?)",
                                cleaned_rules)
                saved_rules = len(cleaned_rules)
            if cleaned_routes is not None:
                con.execute("DELETE FROM routes WHERE account_id=?", (aid,))
                con.executemany("INSERT INTO routes(account_id,category,target_dir,offline_dir) VALUES(?,?,?,?)",
                                cleaned_routes)

    if "unclassified_action" in body:
        db.set_account_setting(aid, "unclassified_action", _clean_dir_action(body["unclassified_action"]))

    classifier.invalidate(aid)
    parts = []
    if saved_rules is not None:
        parts.append(f"{saved_rules} 条规则")
    if saved_routes is not None:
        parts.append(f"{saved_routes} 个分类映射")
    logstream.info("rules", f"分类规则/目录映射已更新（{'、'.join(parts) or '无变更'}）")
    return {"ok": True}


@router.post("/rules/reset")
def reset_rules(_=Depends(require_user)):
    """重置为最新内置规则集；缺失的默认分类目录映射自动补齐（不覆盖已有映射）。"""
    aid = pan_mgr.resolve_account_id(None)
    from ...database import DEFAULT_RULES, DEFAULT_ROUTES
    with db.transaction() as con:
        con.execute("DELETE FROM rules WHERE account_id=?", (aid,))
        con.executemany("INSERT INTO rules(account_id,pattern,category,priority) VALUES(?,?,?,?)",
                        [(aid, pat, cat, pri) for pat, cat, pri in DEFAULT_RULES])
    for cat, d in DEFAULT_ROUTES:
        db.execute("INSERT OR IGNORE INTO routes(account_id,category,target_dir,offline_dir) VALUES(?,?,?,'')", (aid, cat, d))
    classifier.invalidate(aid)
    logstream.info("rules", f"已恢复默认规则（{len(DEFAULT_RULES)} 条），缺失的默认分类目录已补齐")
    return {"ok": True, "count": len(DEFAULT_RULES)}


@router.post("/rules/test")
def test_rule(body: dict, _=Depends(require_user)):
    aid = pan_mgr.resolve_account_id(None)
    # 与真实管道一致截断为 4000 字符
    text = str(body.get("text", ""))[:4000]
    channel = str(body.get("channel") or "").strip()[:120]
    return classifier.test_text(text, channel=channel or None, account_id=aid)


# ---------- blacklist ----------
# 注意：固定路径（hits/restore-defaults）必须注册在 /{btype} 之前，否则会被通配匹配
@router.get("/blacklist/hits")
def hits(_=Depends(require_user)):
    aid = pan_mgr.resolve_account_id(None)
    return [dict(r) for r in db.query("SELECT * FROM blacklist_hits WHERE account_id=? ORDER BY id DESC LIMIT 200", (aid,))]


@router.post("/blacklist/hits/{hit_id}/release")
async def release_hit(hit_id: int, remove_rule: bool = False, _=Depends(require_user)):
    """误杀放行：忽略黑名单重新处理；可选同步从黑名单移除触发拦截的词条。"""
    aid = pan_mgr.resolve_account_id(None)
    hit = db.query("SELECT * FROM blacklist_hits WHERE id=? AND account_id=?", (hit_id, aid), one=True)
    if not hit:
        raise HTTPException(404, "记录不存在")
    if remove_rule and hit["rule_type"] in ("keyword", "channel", "file_pattern") and hit["rule_value"]:
        db.execute("DELETE FROM blacklist WHERE account_id=? AND type=? AND value=?",
                   (aid, hit["rule_type"], hit["rule_value"]))
        filters.invalidate(aid)
    if hit["stage"] == "share_info" and hit["share_code"]:
        changed = db.execute(
            "UPDATE transfers SET bypass_filters=1, status='queued', attempts=0, error='',"
            " next_retry_at=NULL WHERE account_id=? AND share_code=? AND status='blocked'"
            " AND share_code NOT IN (SELECT share_code FROM transfers"
            "                         WHERE account_id=? AND status IN ('queued','running','submitted'))",
            (aid, hit["share_code"], aid))
        if changed:
            db.execute("DELETE FROM blacklist_hits WHERE id=? AND account_id=?", (hit_id, aid))
            logstream.info("blacklist", f"误拦放行：分享 {hit['share_code']}（{hit['rule_type']}:{hit['rule_value']}）已重新入队")
            return {"ok": True, "result": {"requeued": True}}
        active = db.query(
            "SELECT id FROM transfers WHERE account_id=? AND share_code=? AND status IN ('queued','running','submitted') LIMIT 1",
            (aid, hit["share_code"]), one=True,
        )
        if active:
            return {"ok": True, "result": {"requeued": False, "already_active": True}}
        db.execute("DELETE FROM blacklist_hits WHERE id=? AND account_id=?", (hit_id, aid))
        return {"ok": True, "result": {"requeued": False}}
    msg_row = db.query(
        "SELECT text FROM messages WHERE account_id=? AND channel=? AND message_id=?",
        (aid, hit["channel"], hit["message_id"]), one=True,
    )
    raw_text = (msg_row["text"] if msg_row and msg_row["text"] else hit["text"])
    db.execute("DELETE FROM messages WHERE account_id=? AND channel=? AND message_id=?", (aid, hit["channel"], hit["message_id"]))
    db.execute("DELETE FROM blacklist_hits WHERE id=? AND account_id=?", (hit_id, aid))
    result = pipeline.process_message(hit["channel"], hit["message_id"], raw_text, bypass=True, account_id=aid)
    logstream.info("blacklist",
                   f"误拦放行：消息 #{hit['message_id']}（{hit['rule_type']}:{hit['rule_value']}）已忽略黑名单重新处理")
    return {"ok": True, "result": result}


@router.post("/blacklist/restore-defaults")
def restore_blacklist_defaults(_=Depends(require_user)):
    """补齐缺失的默认关键词（不删除、不覆盖用户自定义条目）。"""
    aid = pan_mgr.resolve_account_id(None)
    from ...database import DEFAULT_BLACKLIST_KEYWORDS
    added = 0
    for kw in DEFAULT_BLACKLIST_KEYWORDS:
        added += db.execute(
            "INSERT OR IGNORE INTO blacklist(account_id,type,value,note,created_at) VALUES(?,'keyword',?,'',?)",
            (aid, kw, time.time()))
    filters.invalidate(aid)
    logstream.info("blacklist", f"已补齐默认关键词黑名单（新增 {added} 条）")
    return {"ok": True, "added": added, "total": len(DEFAULT_BLACKLIST_KEYWORDS)}


@router.get("/blacklist/{btype}")
def get_blacklist(btype: str, _=Depends(require_user)):
    aid = pan_mgr.resolve_account_id(None)
    if btype not in ("channel", "keyword", "file_pattern"):
        raise HTTPException(404, "未知黑名单类型")
    return [dict(r) for r in db.query(
        "SELECT * FROM blacklist WHERE account_id=? AND type=? ORDER BY id DESC", (aid, btype))]


@router.post("/blacklist/{btype}")
def add_blacklist(btype: str, body: dict, _=Depends(require_user)):
    aid = pan_mgr.resolve_account_id(None)
    if btype not in ("channel", "keyword", "file_pattern"):
        raise HTTPException(404, "未知黑名单类型")
    value = (body.get("value") or "").strip()
    if not value:
        raise HTTPException(400, "内容不能为空")
    lines = [ln.strip() for ln in value.splitlines() if ln.strip()]
    if len(lines) > 200:
        raise HTTPException(400, "单次最多添加 200 条，请分批操作")
    if btype == "file_pattern":
        for line in lines:
            err = patguard.validate_pattern(line)
            if err:
                raise HTTPException(400, f"「{line[:60]}」：{err}")
    for line in lines:
        db.execute("INSERT OR IGNORE INTO blacklist(account_id,type,value,note,created_at) VALUES(?,?,?,?,?)",
                   (aid, btype, line[:500], (body.get("note") or "")[:200], time.time()))
    label = {"keyword": "关键词", "channel": "频道", "file_pattern": "文件名正则"}[btype]
    filters.invalidate(aid)
    logstream.info("blacklist", f"添加{label}黑名单: {lines[0][:40]}"
                                f"{' 等' if len(lines) > 1 else ''}")
    return {"ok": True}


@router.delete("/blacklist/{btype}/{item_id}")
def del_blacklist(btype: str, item_id: int, _=Depends(require_user)):
    aid = pan_mgr.resolve_account_id(None)
    if btype not in ("channel", "keyword", "file_pattern"):
        raise HTTPException(404, "未知黑名单类型")
    row = db.query("SELECT value FROM blacklist WHERE id=? AND account_id=? AND type=?", (item_id, aid, btype), one=True)
    db.execute("DELETE FROM blacklist WHERE id=? AND account_id=? AND type=?", (item_id, aid, btype))
    filters.invalidate(aid)
    if row:
        logstream.info("blacklist", f"删除黑名单条目: {row['value'][:40]}")
    return {"ok": True}
