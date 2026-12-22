"""分类匹配规则、目录映射路由与黑名单管理。"""
import json
import time

from fastapi import APIRouter, Depends, HTTPException, Request

from ... import database as db
from ...core import classifier, filters, logstream, patguard, pipeline
from ..deps import require_explicit_account_id, require_user
from ._common import _clean_dir_action, _parse_bool

router = APIRouter()

_BLACKLIST_TYPES = ("channel", "keyword", "file_pattern", "allow")
_BLACKLIST_LABELS = {"keyword": "关键词", "channel": "频道", "file_pattern": "文件名正则", "allow": "放行词"}


def _channels_list(raw) -> list[str]:
    """规则限定频道：存储值为 JSON 数组串，接口统一返回数组。"""
    s = str(raw or "").strip()
    if not s:
        return []
    try:
        parsed = json.loads(s)
        if isinstance(parsed, list):
            return [str(x).strip() for x in parsed if str(x).strip()]
    except Exception:
        pass
    return [x.strip() for x in s.split(",") if x.strip()]


def _norm_rule_channels(raw) -> str:
    """校验并归一化规则限定频道（去 @、小写、去重），返回 JSON 数组串（空=全部频道）。"""
    if raw is None:
        items = []
    elif isinstance(raw, (list, tuple)):
        items = list(raw)
    elif isinstance(raw, str):
        s = raw.strip()
        if not s:
            items = []
        else:
            try:
                parsed = json.loads(s)
                items = parsed if isinstance(parsed, list) else s.split(",")
            except Exception:
                items = s.split(",")
    else:
        raise HTTPException(400, "限定频道格式不正确（应为频道名数组）")
    out: list[str] = []
    for x in items:
        name = str(x or "").strip().lstrip("@").lower()
        if not name:
            continue
        if len(name) > 120:
            raise HTTPException(400, "限定频道名不能超过 120 个字符")
        if name not in out:
            out.append(name)
    if len(out) > 100:
        raise HTTPException(400, "单条规则最多限定 100 个频道")
    return json.dumps(out, ensure_ascii=False) if out else ""


def _rule_warnings(cleaned_rules: list[tuple], route_cats: set[str],
                   known_channels: set[str]) -> list[str]:
    """保存规则时的非阻断提示：重复/遮蔽、优先级并列、分类未配置目录、限定频道拼写可疑。"""
    warns: list[str] = []
    seen_pat: dict[tuple, int] = {}
    pri_map: dict[int, list[int]] = {}
    unknown_ch: dict[str, list[int]] = {}
    for i, row in enumerate(cleaned_rules):
        _aid, pattern, category, priority, enabled, _note, scope, channels = row
        if not enabled:
            continue
        idx = i + 1
        key = (pattern.strip().lower(), scope, channels)
        if key in seen_pat:
            warns.append(f"第 {idx} 条规则与第 {seen_pat[key]} 条正则/范围/限定频道完全相同，后者不会生效")
        else:
            seen_pat[key] = idx
        pri_map.setdefault(priority, []).append(idx)
        if category not in route_cats:
            warns.append(f"第 {idx} 条规则的分类「{category}」未配置目录映射，命中后会被跳过")
        if channels:
            for ch in json.loads(channels):
                if ch not in known_channels:
                    unknown_ch.setdefault(ch, []).append(idx)
    for pri, idxs in sorted(pri_map.items()):
        if len(idxs) > 1:
            warns.append(f"优先级 {pri} 被第 {'、'.join(map(str, idxs))} 条规则共用"
                         "（按列表顺序决定先后，建议错开）")
    for ch, idxs in unknown_ch.items():
        warns.append(f"限定频道「{ch}」不在已添加频道中（第 {'、'.join(map(str, idxs))} 条规则，"
                     "拼写错误会永不命中）")
    return warns[:60]


# ---------- rules & routes ----------
@router.get("/rules")
def get_rules(request: Request = None, _=Depends(require_user)):
    aid = require_explicit_account_id(request)
    rules_out = []
    for r in db.query("SELECT * FROM rules WHERE account_id=? ORDER BY priority, id", (aid,)):
        item = dict(r)
        item["channels"] = _channels_list(item.get("channels"))
        item.setdefault("scope", "full")
        # 历史数据里可能存有非法/超长/高风险正则（_rules 会静默跳过），回显给前端提示
        item["pattern_error"] = patguard.validate_pattern(item.get("pattern") or "") or ""
        rules_out.append(item)
    raw_map = db.get_setting("type_word_map", None)
    try:
        custom_map = classifier.normalize_type_word_map(raw_map)
    except ValueError:
        custom_map = []
    effective_map = custom_map or classifier.DEFAULT_TYPE_WORD_MAP
    am_cats: dict[str, int] = {}
    for r in db.query(
            "SELECT category, count(*) c FROM auto_move_rules WHERE account_id=?"
            " AND COALESCE(category,'')<>'' GROUP BY category", (aid,)):
        am_cats[str(r["category"])] = int(r["c"])
    return {
        "rules": rules_out,
        "routes": [dict(r) for r in db.query("SELECT * FROM routes WHERE account_id=? ORDER BY category", (aid,))],
        "auto_move_categories": am_cats,
        "unclassified_action": db.get_account_setting(aid, "unclassified_action", "skip"),
        "type_field_enabled": classifier.type_field_enabled(),
        "type_word_map": effective_map,
        "default_type_word_map": classifier.DEFAULT_TYPE_WORD_MAP,
        "type_word_map_customized": bool(custom_map),
        "type_word_map_warnings": classifier.type_word_map_warnings(effective_map),
    }


@router.put("/rules")
def save_rules(body: dict, request: Request = None, _=Depends(require_user)):
    """保存规则与目录映射。

    - 只有请求里带 `rules` 时才替换规则（前端「目录映射」保存只传 routes，不能清空规则）
    - 带 `routes` 时按提交的完整列表同步：未提交的分类会被删除（支持删除分类映射）
    """
    aid = require_explicit_account_id(request)
    saved_rules = saved_routes = None
    cleaned_rules = None
    cleaned_routes = None
    cleaned_unclassified: str | None = None
    rule_warnings: list[str] = []
    type_updates: dict = {}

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
            scope = str(r.get("scope") or "full").strip().lower()
            if scope not in ("full", "headline"):
                raise HTTPException(400, f"第 {i + 1} 条规则的匹配范围无效（仅支持 full / headline）")
            channels = _norm_rule_channels(r.get("channels"))
            cleaned_rules.append((aid, pattern, category, priority, 1 if _parse_bool(r.get("enabled", 1)) else 0,
                                  note, scope, channels))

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
            if not category:
                raise HTTPException(400, f"第 {i + 1} 个分类映射的分类名不能为空")
            if len(category) > 40:
                raise HTTPException(400, f"分类名「{category[:20]}…」过长（最多 40 个字符）")
            if any(ch.isspace() or ord(ch) < 32 or ord(ch) == 127 for ch in category):
                raise HTTPException(400, f"分类名「{category}」不能包含空白或控制字符")
            if category in categories:
                raise HTTPException(400, f"分类映射中存在重复分类「{category}」")
            raw_target = str(r.get("target_dir") or "").strip()
            if not raw_target:
                raise HTTPException(400, f"分类「{category}」的分享转存目录不能为空（可填 skip）")
            target = _clean_dir_action(raw_target)
            raw_off = str(r.get("offline_dir") or "").strip()
            offline = _clean_dir_action(raw_off) if raw_off else ""
            categories.add(category)
            cleaned_routes.append((aid, category, target, offline))
        saved_routes = len(categories)

    if "unclassified_action" in body:
        cleaned_unclassified = _clean_dir_action(body["unclassified_action"])

    if cleaned_rules is not None:
        if cleaned_routes is not None:
            route_cats = {c for (_aid, c, _t, _o) in cleaned_routes}
        else:
            route_cats = {str(r["category"]) for r in db.query(
                "SELECT category FROM routes WHERE account_id=?", (aid,))}
        known_channels = {str(r["name"] or "").strip().lstrip("@").lower()
                          for r in db.query("SELECT name FROM channels WHERE account_id=?", (aid,))}
        known_channels.discard("")
        rule_warnings = _rule_warnings(cleaned_rules, route_cats, known_channels)
    elif cleaned_routes is not None:
        route_cats = {c for (_aid, c, _t, _o) in cleaned_routes}
        orphan_cats = sorted({
            str(r["category"]) for r in db.query(
                "SELECT DISTINCT category FROM rules WHERE account_id=? AND enabled=1", (aid,))
            if str(r["category"]) not in route_cats
        })
        if orphan_cats:
            rule_warnings.append(
                f"以下分类仍在启用中的匹配规则里使用，但已不在目录映射中（命中后将跳过）：{'、'.join(orphan_cats)}"
            )

    if "type_field_enabled" in body:
        type_updates["type_field_classify_enabled"] = bool(body["type_field_enabled"])
    if "type_word_map" in body:
        try:
            type_updates["type_word_map"] = classifier.normalize_type_word_map(body["type_word_map"])
        except ValueError as e:
            raise HTTPException(400, str(e)) from e

    if cleaned_rules is not None or cleaned_routes is not None:
        # 全部校验通过后同一事务原子提交，防止 rules 成功但 routes 校验失败导致半套状态
        sync_renamed: list[dict] = []
        sync_cleared: list[dict] = []
        with db.transaction() as con:
            if cleaned_rules is not None:
                con.execute("DELETE FROM rules WHERE account_id=?", (aid,))
                con.executemany(
                    "INSERT INTO rules(account_id,pattern,category,priority,enabled,note,scope,channels)"
                    " VALUES(?,?,?,?,?,?,?,?)", cleaned_rules)
                saved_rules = len(cleaned_rules)
            if cleaned_routes is not None:
                old_rows = con.execute(
                    "SELECT category, target_dir, offline_dir FROM routes WHERE account_id=?", (aid,)).fetchall()
                old_map = {str(r["category"]): (str(r["target_dir"] or ""), str(r["offline_dir"] or ""))
                           for r in old_rows}
                new_map = {c: (t, o) for (_aid, c, t, o) in cleaned_routes}
                removed = [c for c in old_map if c not in new_map]
                added = [c for c in new_map if c not in old_map]
                # 同名目录签名在「被删分类」中唯一时，才把新增分类视作改名并同步归档规则分类
                sig_removed: dict[tuple, int] = {}
                for c in removed:
                    sig_removed[old_map[c]] = sig_removed.get(old_map[c], 0) + 1
                rename_pairs: list[tuple[str, str]] = []
                for old_cat in removed:
                    sig = old_map[old_cat]
                    cands = [n for n in added if new_map[n] == sig]
                    if sig_removed.get(sig) == 1 and len(cands) == 1:
                        rename_pairs.append((old_cat, cands[0]))
                renamed_old = {o for o, _ in rename_pairs}
                for old_cat, new_cat in rename_pairs:
                    n = con.execute(
                        "UPDATE auto_move_rules SET category=? WHERE account_id=? AND category=?",
                        (new_cat, aid, old_cat)).rowcount
                    if n:
                        sync_renamed.append({"from": old_cat, "to": new_cat, "rules": n})
                for old_cat in removed:
                    if old_cat in renamed_old:
                        continue
                    n = con.execute(
                        "UPDATE auto_move_rules SET category='' WHERE account_id=? AND category=?",
                        (aid, old_cat)).rowcount
                    if n:
                        sync_cleared.append({"category": old_cat, "rules": n})
                con.execute("DELETE FROM routes WHERE account_id=?", (aid,))
                con.executemany("INSERT INTO routes(account_id,category,target_dir,offline_dir) VALUES(?,?,?,?)",
                                cleaned_routes)
        if sync_renamed or sync_cleared:
            desc = []
            for x in sync_renamed:
                desc.append(f"分类「{x['from']}」改名为「{x['to']}」，同步 {x['rules']} 条归档规则")
            for x in sync_cleared:
                desc.append(f"分类「{x['category']}」已删除，{x['rules']} 条归档规则分类已清空（不再限定分类）")
            logstream.info("rules", "目录映射变更联动归档规则：" + "；".join(desc))
    else:
        sync_renamed, sync_cleared = [], []

    if cleaned_unclassified is not None:
        db.set_account_setting(aid, "unclassified_action", cleaned_unclassified)
    for k, v in type_updates.items():
        db.set_setting(k, v)

    classifier.invalidate(aid)
    parts = []
    if saved_rules is not None:
        parts.append(f"{saved_rules} 条规则")
    if saved_routes is not None:
        parts.append(f"{saved_routes} 个分类映射")
    if "type_word_map" in type_updates:
        parts.append("类型字段映射")
    if "type_field_classify_enabled" in type_updates:
        parts.append("类型字段开关")
    logstream.info("rules", f"分类规则/目录映射已更新（{'、'.join(parts) or '无变更'}）")
    return {"ok": True, "auto_move_sync": {"renamed": sync_renamed, "cleared": sync_cleared},
            "warnings": rule_warnings}


@router.post("/rules/validate")
def validate_rules(body: dict, _=Depends(require_user)):
    """批量校验正则（与保存同口径：语法 + 长度 + 回溯风险），供前端行内/保存前/导入时调用。"""
    patterns = body.get("patterns")
    if patterns is None and isinstance(body.get("rules"), list):
        patterns = [r.get("pattern") if isinstance(r, dict) else r for r in body["rules"]]
    if not isinstance(patterns, list):
        raise HTTPException(400, "patterns 必须是数组")
    if len(patterns) > 2000:
        raise HTTPException(400, "单次最多校验 2000 条正则")
    results = []
    for i, p in enumerate(patterns):
        s = str(p or "").strip()
        err = patguard.validate_pattern(s) or ""
        results.append({"index": i, "error": err})
    return {"results": results}


@router.post("/rules/reset")
def reset_rules(request: Request = None, _=Depends(require_user)):
    """重置为最新内置规则集；缺失的默认分类目录映射自动补齐（不覆盖已有映射）。"""
    aid = require_explicit_account_id(request)
    from ...database import DEFAULT_RULES, DEFAULT_ROUTES
    with db.transaction() as con:
        con.execute("DELETE FROM rules WHERE account_id=?", (aid,))
        con.executemany("INSERT INTO rules(account_id,pattern,category,priority) VALUES(?,?,?,?)",
                        [(aid, pat, cat, pri) for pat, cat, pri in DEFAULT_RULES])
        con.executemany(
            "INSERT OR IGNORE INTO routes(account_id,category,target_dir,offline_dir) VALUES(?,?,?,'')",
            [(aid, cat, d) for cat, d in DEFAULT_ROUTES],
        )
    classifier.invalidate(aid)
    logstream.info("rules", f"已恢复默认规则（{len(DEFAULT_RULES)} 条），缺失的默认分类目录已补齐")
    return {"ok": True, "count": len(DEFAULT_RULES)}


@router.post("/rules/test")
def test_rule(body: dict, request: Request = None, _=Depends(require_user)):
    aid = require_explicit_account_id(request)
    # 与真实管道一致截断为 4000 字符
    text = str(body.get("text", ""))[:4000]
    channel = str(body.get("channel") or "").strip()[:120]
    return classifier.test_text(text, channel=channel or None, account_id=aid)


# ---------- blacklist ----------
# 注意：固定路径（hits/restore-defaults）必须注册在 /{btype} 之前，否则会被通配匹配
@router.get("/blacklist/hits")
def hits(request: Request = None, _=Depends(require_user)):
    aid = require_explicit_account_id(request)
    return [dict(r) for r in db.query("SELECT * FROM blacklist_hits WHERE account_id=? ORDER BY id DESC LIMIT 200", (aid,))]


@router.post("/blacklist/hits/{hit_id}/release")
async def release_hit(hit_id: int, remove_rule: bool = False, request: Request = None, _=Depends(require_user)):
    """误杀放行：忽略黑名单重新处理；可选同步从黑名单移除触发拦截的词条。"""
    aid = require_explicit_account_id(request)
    hit = db.query("SELECT * FROM blacklist_hits WHERE id=? AND account_id=?", (hit_id, aid), one=True)
    if not hit:
        raise HTTPException(404, "记录不存在")
    if hit["stage"] == "share_info" and hit["share_code"]:
        import sqlite3
        try:
            changed = db.execute(
                "UPDATE transfers SET bypass_filters=1, status='queued', attempts=0, error='',"
                " next_retry_at=NULL WHERE account_id=? AND share_code=? AND status='blocked'"
                " AND id=(SELECT MAX(id) FROM transfers t2"
                "         WHERE t2.account_id=? AND t2.share_code=? AND t2.status='blocked')"
                " AND NOT EXISTS (SELECT 1 FROM transfers t3"
                "                 WHERE t3.account_id=? AND t3.share_code=?"
                "                 AND t3.status IN ('queued','running','submitted'))",
                (aid, hit["share_code"], aid, hit["share_code"], aid, hit["share_code"]))
        except sqlite3.IntegrityError as e:
            raise HTTPException(409, "该分享链接已有进行中的任务，请稍后刷新重试") from e
        if changed:
            if remove_rule and hit["rule_type"] in ("keyword", "channel", "file_pattern") and hit["rule_value"]:
                db.execute("DELETE FROM blacklist WHERE account_id=? AND type=? AND value=?",
                           (aid, hit["rule_type"], hit["rule_value"]))
                filters.invalidate(aid)
            db.execute("DELETE FROM blacklist_hits WHERE id=? AND account_id=?", (hit_id, aid))
            logstream.info("blacklist", f"误拦放行：分享 {hit['share_code']}（{hit['rule_type']}:{hit['rule_value']}）已重新入队")
            return {"ok": True, "result": {"requeued": True}}
        active = db.query(
            "SELECT id FROM transfers WHERE account_id=? AND share_code=? AND status IN ('queued','running','submitted') LIMIT 1",
            (aid, hit["share_code"]), one=True,
        )
        if active:
            return {"ok": True, "result": {"requeued": False, "already_active": True}}
        if remove_rule and hit["rule_type"] in ("keyword", "channel", "file_pattern") and hit["rule_value"]:
            db.execute("DELETE FROM blacklist WHERE account_id=? AND type=? AND value=?",
                       (aid, hit["rule_type"], hit["rule_value"]))
            filters.invalidate(aid)
        db.execute("DELETE FROM blacklist_hits WHERE id=? AND account_id=?", (hit_id, aid))
        return {"ok": True, "result": {"requeued": False}}
    if not hit["channel"] or hit["message_id"] is None:
        raise HTTPException(400, "该命中记录缺少来源频道或消息 ID，无法自动重新处理")
    msg_row = db.query(
        "SELECT text FROM messages WHERE account_id=? AND channel=? AND message_id=?",
        (aid, hit["channel"], hit["message_id"]), one=True,
    )
    raw_text = (msg_row["text"] if msg_row and msg_row["text"] else hit["text"])
    result = pipeline.process_message(hit["channel"], hit["message_id"], raw_text, bypass=True, account_id=aid)
    if remove_rule and hit["rule_type"] in ("keyword", "channel", "file_pattern") and hit["rule_value"]:
        db.execute("DELETE FROM blacklist WHERE account_id=? AND type=? AND value=?",
                   (aid, hit["rule_type"], hit["rule_value"]))
        filters.invalidate(aid)
    db.execute("DELETE FROM blacklist_hits WHERE id=? AND account_id=?", (hit_id, aid))
    logstream.info("blacklist",
                   f"误拦放行：消息 #{hit['message_id']}（{hit['rule_type']}:{hit['rule_value']}）已忽略黑名单重新处理")
    return {"ok": True, "result": result}


@router.post("/blacklist/restore-defaults")
def restore_blacklist_defaults(request: Request = None, _=Depends(require_user)):
    """补齐缺失的默认关键词（不删除、不覆盖用户自定义条目）。"""
    aid = require_explicit_account_id(request)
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
def get_blacklist(btype: str, request: Request = None, _=Depends(require_user)):
    aid = require_explicit_account_id(request)
    if btype not in _BLACKLIST_TYPES:
        raise HTTPException(404, "未知黑名单类型")
    return [dict(r) for r in db.query(
        "SELECT * FROM blacklist WHERE account_id=? AND type=? ORDER BY id DESC", (aid, btype))]


@router.post("/blacklist/{btype}")
def add_blacklist(btype: str, body: dict, request: Request = None, _=Depends(require_user)):
    aid = require_explicit_account_id(request)
    if btype not in _BLACKLIST_TYPES:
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
    label = _BLACKLIST_LABELS[btype]
    filters.invalidate(aid)
    logstream.info("blacklist", f"添加{label}: {lines[0][:40]}"
                                f"{' 等' if len(lines) > 1 else ''}")
    return {"ok": True}


@router.delete("/blacklist/{btype}/{item_id}")
def del_blacklist(btype: str, item_id: int, request: Request = None, _=Depends(require_user)):
    aid = require_explicit_account_id(request)
    if btype not in _BLACKLIST_TYPES:
        raise HTTPException(404, "未知黑名单类型")
    row = db.query("SELECT value FROM blacklist WHERE id=? AND account_id=? AND type=?", (item_id, aid, btype), one=True)
    db.execute("DELETE FROM blacklist WHERE id=? AND account_id=? AND type=?", (item_id, aid, btype))
    filters.invalidate(aid)
    if row:
        logstream.info("blacklist", f"删除黑名单条目: {row['value'][:40]}")
    return {"ok": True}
