"""转存任务列表、重试、手动入队、批量删除与向前补全路由。"""
import asyncio
import re
import sqlite3
import time
from urllib.parse import unquote

from fastapi import APIRouter, Depends, HTTPException, Request

from ... import database as db
from ...core import classifier, logstream, pipeline
from ...pan115 import manager as pan_mgr
from ..deps import require_explicit_account_id, require_user
from ._common import _clamp_page, _like_escape

router = APIRouter()


@router.get("/transfers")
def list_transfers(status: str = "", category: str = "", kind: str = "", search: str = "",
                   page: int = 1, size: int = 30, _=Depends(require_user)):
    aid = pan_mgr.resolve_account_id(None)
    page, size = _clamp_page(page, size, 200)
    where, params = ["account_id=?"], [aid]
    if status:
        statuses = [s.strip() for s in status.split(",") if s.strip()]
        if len(statuses) == 1:
            where.append("status=?"); params.append(statuses[0])
        elif statuses:
            where.append("status IN (" + ",".join("?" for _ in statuses) + ")")
            params.extend(statuses)
    if category:
        where.append("category=?"); params.append(category)
    if kind == "offline":
        where.append("kind='offline'")
    elif kind == "backfill":
        where.append("priority > 0")
    elif kind == "increment":
        where.append("increment=1 AND priority=0")
    elif kind == "share":
        where.append("kind='share' AND increment=0 AND priority=0")
    if search:
        search = search.strip()[:100]
        esc = _like_escape(search)
        where.append("(title LIKE ? ESCAPE '\\' OR share_code LIKE ? ESCAPE '\\')")
        params += [f"%{esc}%", f"%{esc}%"]
    w = " AND ".join(where)
    total = db.query(f"SELECT count(*) c FROM transfers WHERE {w}", tuple(params), one=True)["c"]
    rows = db.query(
        f"SELECT * FROM transfers WHERE {w} ORDER BY id DESC LIMIT ? OFFSET ?",
        tuple(params + [size, (page - 1) * size]))
    stat_rows = db.query("SELECT status, count(*) c FROM transfers WHERE account_id=? GROUP BY status", (aid,))
    status_counts = {r["status"]: int(r["c"]) for r in stat_rows}
    status_counts["all"] = sum(status_counts.values())
    return {"total": total, "items": [dict(r) for r in rows], "status_counts": status_counts}


@router.post("/transfers/{t_id}/retry")
def retry_transfer(t_id: int, force: bool = False, _=Depends(require_user)):
    aid = pan_mgr.resolve_account_id(None)
    row = db.query("SELECT status, share_code FROM transfers WHERE id=? AND account_id=?", (t_id, aid), one=True)
    if not row:
        raise HTTPException(404, "记录不存在")
    if row["status"] in ("success", "submitted", "running"):
        label = {"success": "已成功", "submitted": "已提交云下载", "running": "正在转存"}[row["status"]]
        raise HTTPException(400, f"{label}的任务不能重试")
    if db.query("SELECT 1 FROM transfers WHERE account_id=? AND share_code=? AND status IN ('queued','running','submitted')"
                " AND id!=?", (aid, row["share_code"], t_id), one=True):
        raise HTTPException(400, "该分享已有排队/转存中的任务，无法重复入队")
    import sqlite3
    try:
        changed = db.execute(
            "UPDATE transfers SET status='queued', attempts=0, error='', next_retry_at=NULL,"
            " force_dedup=CASE WHEN ? THEN 1 ELSE force_dedup END"
            " WHERE id=? AND account_id=? AND status NOT IN ('success','submitted','running')",
            (1 if force else 0, t_id, aid),
        )
    except sqlite3.IntegrityError:
        raise HTTPException(400, "该分享已有排队/转存中的任务，无法重复入队")
    if not changed:
        raise HTTPException(409, "任务状态已变化，当前不可重试")
    logstream.info("transfer", f"手动{'强制' if force else ''}重试任务 #{t_id}（原状态: {row['status']}）"
                               + ("，本次跳过同名去重" if force else ""))
    return {"ok": True, "force": bool(force)}


def _reclassify_available_categories(aid: int, kind: str) -> list[dict]:
    """列出当前工作区可用于手动改判的分类及目标目录（按 routes 配置顺序）。"""
    rows = db.query(
        "SELECT category, target_dir, offline_dir FROM routes WHERE account_id=? ORDER BY rowid ASC",
        (aid,),
    )
    out: list[dict] = []
    for r in rows:
        cat = str(r["category"] or "").strip()
        if not cat:
            continue
        d = r["target_dir"]
        if kind == "offline":
            d = r["offline_dir"] or r["target_dir"]
        d = "" if (not d or d == "skip") else str(d)
        if d:
            out.append({"category": cat, "target_dir": d})
    return out


@router.post("/transfers/{t_id}/reclassify")
def reclassify_transfer(t_id: int, body: dict | None = None, _=Depends(require_user)):
    """按当前规则或手动指定分类改判分享/云下载记录，并更新同链接全部历史记录。

    body 可选：
    - preview: bool  为 True 时仅预览改判结果与可用分类，不写数据库
    - category: str  手动指定目标分类（留空则按当前匹配规则重新判定）

    后续追更沿用历史目录时读取最新成功记录，因此改判后新集数会进入新目录/新分类。
    已转存的旧文件不会自动移动：若目标目录发生变化，建议先把旧目录里的文件移动到新目录再改判。
    """
    payload = body if isinstance(body, dict) else {}
    preview = bool(payload.get("preview"))
    manual_category = str(payload.get("category") or "").strip()[:40]

    aid = pan_mgr.resolve_account_id(None)
    row = db.query("SELECT * FROM transfers WHERE id=? AND account_id=?", (t_id, aid), one=True)
    if not row:
        raise HTTPException(404, "记录不存在")
    kind = str(row["kind"] or "share")
    if kind not in ("share", "offline"):
        raise HTTPException(400, "仅分享转存与云下载记录支持改判")
    if row["status"] in ("queued", "running", "submitted"):
        raise HTTPException(400, "该任务正在排队或转存中，请等待结束后再改判")
    code = row["share_code"]
    active = db.query(
        "SELECT id FROM transfers WHERE account_id=? AND share_code=? AND kind=?"
        " AND status IN ('queued','running','submitted') LIMIT 1", (aid, code, kind), one=True)
    if active:
        raise HTTPException(400, f"该链接已有排队/转存中的任务 #{active['id']}，请等待结束后再改判")

    old_cat = str(row["category"] or "")
    old_dir = str(row["target_dir"] or "")
    cnt_row = db.query(
        "SELECT COUNT(*) AS c FROM transfers WHERE account_id=? AND share_code=? AND kind=?",
        (aid, code, kind), one=True)
    affected_count = int(cnt_row["c"] or 0) if cnt_row else 0
    available = _reclassify_available_categories(aid, kind) if preview else []

    cat = ""
    matched = ""
    new_dir = ""
    rule_error = ""

    if manual_category:
        cat = manual_category
        matched = "手动指定"
        new_dir = classifier.resolve_target(cat, kind=kind, account_id=aid)
        if not new_dir:
            label = "云下载目录" if kind == "offline" else "目录映射"
            rule_error = f"分类「{cat}」未配置{label}或设为跳过，请先到「转存整理」配置"
            if not preview:
                raise HTTPException(400, rule_error)
    else:
        if kind == "offline":
            text = str(row["title"] or "").strip()
            if not text:
                m_dn = re.search(r"dn=([^&]+)", str(row["share_url"] or ""))
                text = unquote(m_dn.group(1)).strip() if m_dn else ""
            channel = None
        else:
            msg = db.query(
                "SELECT text FROM messages WHERE account_id=? AND channel=? AND message_id=?",
                (aid, row["channel"] or "", row["message_id"] or 0), one=True)
            text = str((msg["text"] if msg else "") or row["title"] or "").strip()
            channel = row["channel"] or None
        if not text:
            rule_error = "缺少标题或原始消息文本，无法按当前规则改判"
            if not preview:
                raise HTTPException(400, rule_error)
        else:
            cat, matched = classifier.classify(text, account_id=aid, channel=channel)
            if not cat:
                rule_error = "当前规则未命中任何分类，请先在「匹配规则」测试并补充规则，或切换为「手动指定分类」"
                if not preview:
                    raise HTTPException(400, "当前规则未命中任何分类，请先在「匹配规则」测试并补充规则后再改判")
            else:
                new_dir = classifier.resolve_target(cat, kind=kind, account_id=aid)
                if not new_dir:
                    label = "云下载目录" if kind == "offline" else "目录映射"
                    rule_error = f"当前规则判为「{cat}」，但该分类未配置{label}或设为跳过，请先到「转存整理」配置"
                    if not preview:
                        raise HTTPException(400, rule_error)

    if preview:
        return {
            "ok": True,
            "preview": True,
            "kind": kind,
            "old_category": old_cat,
            "old_target_dir": old_dir,
            "category": cat,
            "target_dir": new_dir,
            "matched": matched,
            "rule_error": rule_error,
            "affected_count": affected_count,
            "available_categories": available,
        }

    n = db.execute(
        "UPDATE transfers SET category=?, target_dir=?, inherit_note=''"
        " WHERE account_id=? AND share_code=? AND kind=?"
        " AND NOT EXISTS (SELECT 1 FROM transfers t2"
        "                 WHERE t2.account_id=? AND t2.share_code=? AND t2.kind=?"
        "                 AND t2.status IN ('queued','running','submitted'))",
        (cat, new_dir, aid, code, kind, aid, code, kind))
    if not n:
        raise HTTPException(409, "该链接刚有任务入队或状态已变化，请稍后重试")
    link_label = "同链接" if kind == "offline" else "同分享"
    action_label = "手动改判" if manual_category else "按当前规则改判"
    logstream.info(
        "transfer",
        f"任务 #{t_id} {action_label}：{old_cat or '-'} → {cat}（{matched or '规则'}），"
        f"目标目录 {old_dir or '-'} → {new_dir}（共更新 {n} 条{link_label}记录，后续追更沿用新目录）")
    return {"ok": True, "category": cat, "target_dir": new_dir, "matched": matched,
            "old_category": old_cat, "old_target_dir": old_dir, "affected": n, "kind": kind}


_backfill_locks: dict[int, asyncio.Lock] = {}


@router.post("/transfers/backfill-dest-ids")
async def backfill_transfer_dest_ids(body: dict | None = None, request: Request = None, _=Depends(require_user)):
    """补全历史成功记录的落盘条目（dest_ids/dest_cid），供自动归档「转存分类联动」反查。"""
    aid = require_explicit_account_id(request)
    lock = _backfill_locks.setdefault(aid, asyncio.Lock())
    if lock.locked():
        raise HTTPException(409, "当前工作区正在执行补全落盘记录，请等待完成后再试")
    raw_limit = (body or {}).get("limit")
    if isinstance(raw_limit, bool):
        limit = 200
    else:
        try:
            limit = int(raw_limit or 200)
        except (TypeError, ValueError):
            limit = 200
    limit = max(1, min(limit, 500))
    from ...core import transfer_gate
    from ...pan115 import client as pan
    from ...worker.jobs.dest_backfill import backfill_dest_ids
    if transfer_gate.is_exclusive_busy(account_id=aid):
        raise HTTPException(409, f"当前有互斥任务（{transfer_gate.get_active_mode_label(account_id=aid)}）执行中，请待结束后再补全")
    async with lock:
        with pan_mgr.account_scope(aid):
            ok_gate, busy_msg = transfer_gate.try_begin_exclusive("dest_backfill", require_running=False)
            if not ok_gate:
                raise HTTPException(409, busy_msg)
            try:
                res = await pan.run_pan_thread(backfill_dest_ids, aid, limit)
            finally:
                transfer_gate.resume_all()
    if not res.get("scanned"):
        return {"ok": True, **res, "msg": "没有需要补全的成功记录（均已有落盘条目）"}
    logstream.info(
        "transfer",
        f"补全落盘记录：扫描 {res['scanned']} 条，补全 {res['updated']} 条，未匹配 {res['unmatched']} 条")
    return {"ok": True, **res}


@router.post("/transfers/retry-failed")
def retry_all_failed(_=Depends(require_user)):
    """批量重试全部失败任务。"""
    aid = pan_mgr.resolve_account_id(None)
    try:
        n = db.execute(
            "UPDATE transfers SET status='queued', attempts=0, error='', next_retry_at=NULL"
            " WHERE account_id=? AND status='failed'"
            " AND id=(SELECT MAX(id) FROM transfers t2"
            "         WHERE t2.account_id=? AND t2.share_code=transfers.share_code AND t2.status='failed')"
            " AND share_code NOT IN (SELECT share_code FROM transfers"
            "                         WHERE account_id=? AND status IN ('queued','running','submitted'))",
            (aid, aid, aid))
    except sqlite3.IntegrityError as e:
        raise HTTPException(409, "并发任务状态变更产生冲突，请稍后刷新重试") from e
    logstream.info("transfer", f"批量重试 {n} 个失败任务")
    return {"ok": True, "count": n}


@router.post("/transfers/batch-delete")
def batch_delete_transfers(body: dict, _=Depends(require_user)):
    """批量删除任务记录（正在转存/已提交云下载/已成功的不可删）。"""
    aid = pan_mgr.resolve_account_id(None)
    raw = body.get("ids") if isinstance(body, dict) else None
    if not isinstance(raw, list) or not raw:
        raise HTTPException(400, "请选择要删除的记录")
    if len(raw) > 500:
        raise HTTPException(400, "单次批量删除最多支持 500 条记录，请分批操作")
    ids = []
    for x in raw:
        if isinstance(x, bool):
            continue
        try:
            ids.append(int(x))
        except (TypeError, ValueError):
            continue
    if not ids:
        raise HTTPException(400, "记录 id 无效")
    ids = list(dict.fromkeys(ids))
    rows = db.query(
        f"SELECT id, status FROM transfers WHERE account_id=? AND id IN ({','.join('?' * len(ids))})",
        (aid, *ids))
    deletable = [r["id"] for r in rows if r["status"] not in ("running", "success", "submitted")]
    skipped = len(ids) - len(deletable)  # 含不存在/正在转存/云下载中/已成功
    n = 0
    if deletable:
        n = db.execute(
            f"DELETE FROM transfers WHERE account_id=? AND id IN ({','.join('?' * len(deletable))})"
            " AND status NOT IN ('running','success','submitted')",
            (aid, *deletable))
        skipped = len(ids) - n
        logstream.info("transfer", f"批量删除 {n} 条任务记录（跳过 {skipped} 条不可删除记录）")
    return {"ok": True, "deleted": n, "skipped": skipped}


@router.post("/transfers/clear-stale")
def clear_stale_transfers(body: dict | None = None, _=Depends(require_user)):
    """安全清理非活动且未成功的陈旧记录（仅允许 skipped/duplicate/failed/blocked）。"""
    aid = pan_mgr.resolve_account_id(None)
    allowed = {"skipped", "duplicate", "failed", "blocked"}
    raw = (body or {}).get("statuses") if isinstance(body, dict) else None
    if isinstance(raw, list) and raw:
        targets = [str(s).strip() for s in raw if str(s).strip() in allowed]
    else:
        targets = ["skipped", "duplicate"]
    if not targets:
        raise HTTPException(400, "未指定可清理的状态（仅支持：已跳过、重复、失败、已拦截）")
    n = db.execute(
        f"DELETE FROM transfers WHERE account_id=? AND status IN ({','.join('?' * len(targets))})",
        (aid, *targets),
    )
    logstream.info("transfer", f"已清理陈旧转存记录 {n} 条（状态: {', '.join(targets)}）")
    return {"ok": True, "deleted": n}


@router.post("/transfers/manual")
def manual_transfer(body: dict, _=Depends(require_user)):
    """网页手动输入或 PWA 系统分享链接直接入队转存。"""
    aid = pan_mgr.resolve_account_id(None)
    text = str(body.get("text") or body.get("share_url") or "").strip()
    if not text:
        raise HTTPException(400, "请提供转存链接或包含链接的文本")
    if len(text) > 10000:
        raise HTTPException(400, "输入文本过长（最多 10000 字符）")
    force_category = str(body.get("category") or "").strip()[:40]
    raw_target = str(body.get("target_dir") or "").strip()
    force_target = ""
    if raw_target:
        if "\x00" in raw_target or "\\" in raw_target:
            raise HTTPException(400, "目标目录包含非法字符")
        if not raw_target.startswith("/"):
            raise HTTPException(400, "目标目录需为以 / 开头的 115 网盘路径（如 /影视库/电影）")
        if not raw_target.strip("/"):
            raise HTTPException(400, "目标目录不能为网盘根目录 /，请选择具体子目录")
        if any(seg in (".", "..") for seg in raw_target.split("/")):
            raise HTTPException(400, "目标目录格式无效")
        if len(raw_target) > 200:
            raise HTTPException(400, "目标目录路径过长（最多 200 字符）")
        force_target = "/" + raw_target.strip("/")
    mid = int(time.time_ns() // 1000)
    try:
        res = pipeline.process_message(channel="web", message_id=mid,
                                       text=text, bypass=True,
                                       force_category=force_category,
                                       force_target=force_target,
                                       account_id=aid)
    except Exception as e:
        logstream.error("transfer", f"网页手动转存失败: {logstream.exc(e)}")
        raise HTTPException(500, f"处理失败: {str(e)[:120]}")
    return {"ok": True, "result": res}


@router.delete("/transfers/{t_id}")
def cancel_transfer(t_id: int, _=Depends(require_user)):
    aid = pan_mgr.resolve_account_id(None)
    row = db.query("SELECT status FROM transfers WHERE id=? AND account_id=?", (t_id, aid), one=True)
    if not row:
        raise HTTPException(404, "记录不存在")
    if row["status"] in ("running", "success", "submitted"):
        label = {"running": "正在转存", "success": "已成功", "submitted": "云下载进行中"}[row["status"]]
        raise HTTPException(400, f"{label}的任务不能删除")
    changed = db.execute(
        "DELETE FROM transfers WHERE id=? AND account_id=? AND status NOT IN ('running','success','submitted')",
        (t_id, aid),
    )
    if not changed:
        raise HTTPException(409, "任务正在转存、云下载中或已成功，无法删除")
    logstream.info("transfer", f"已删除任务记录 #{t_id}（原状态：{row['status']}）")
    return {"ok": True}




# ---------- 向前补全 ----------
@router.post("/backfill/episodes")
async def backfill_episodes(body: dict, _=Depends(require_user)):
    """向前补全：以某条成功转存为锚点，向前翻找频道历史里同剧的早期分集并入队。

    body: {transfer_id}（锚点记录）或 {keyword}（按标题关键词找最近的成功转存）；
          可选 base（剧名关键词，标题无剧名时手动指定）、current_ep（标题无法解析集数时手动指定）。
    补全任务带最高队列优先级（priority=1），额度有限时优先于普通转存消耗。
    """
    from ...tg.episode_backfill import parse_episode, submit_backfill

    keyword = str(body.get("keyword") or "").strip()
    if len(keyword) > 100:
        raise HTTPException(400, "剧名关键词过长（最多 100 字符）")
    raw_tid = body.get("transfer_id")
    if isinstance(raw_tid, bool):
        tid = 0
    else:
        try:
            tid = int(raw_tid)
        except (TypeError, ValueError):
            tid = 0
    aid = pan_mgr.resolve_account_id(None)
    row = None
    if tid:
        row = await asyncio.to_thread(
            db.query,
            "SELECT id, account_id, title, channel, message_id, status, kind, category, target_dir"
            " FROM transfers WHERE id=? AND account_id=?", (tid, aid), one=True)
        if not row:
            raise HTTPException(404, "转存记录不存在")
        if row["status"] != "success" or row["kind"] != "share" \
                or not row["channel"] or not row["message_id"]:
            raise HTTPException(400, "只能以「已成功的分享转存记录」作为锚点（需包含来源频道与消息编号）")
    elif keyword:
        def _find_anchor_by_keyword():
            r = db.query(
                "SELECT id, account_id, title, channel, message_id, status, kind, category, target_dir FROM transfers"
                " WHERE account_id=? AND status='success' AND kind='share' AND message_id>0 AND title LIKE ? ESCAPE '\\'"
                " ORDER BY id DESC LIMIT 1", (aid, f"%{_like_escape(keyword)}%"), one=True)
            if r:
                return r
            # 别名匹配兜底：查订阅表 aliases 并匹配对应标题
            sub = db.query(
                "SELECT keyword, aliases FROM subscriptions WHERE account_id=? AND keyword=? LIMIT 1",
                (aid, keyword), one=True)
            if sub and sub["aliases"]:
                from ...core import subscribe as submod
                for alias in submod.aliases_of(dict(sub)):
                    r = db.query(
                        "SELECT id, account_id, title, channel, message_id, status, kind, category, target_dir FROM transfers"
                        " WHERE account_id=? AND status='success' AND kind='share' AND message_id>0 AND title LIKE ? ESCAPE '\\'"
                        " ORDER BY id DESC LIMIT 1", (aid, f"%{_like_escape(alias)}%"), one=True)
                    if r:
                        return r
            return None

        row = await asyncio.to_thread(_find_anchor_by_keyword)
        if not row:
            raise HTTPException(404, f"没有找到标题包含「{keyword}」的成功转存记录")
    else:
        raise HTTPException(400, "请提供 transfer_id 或 keyword（按标题关键词定位剧集）")

    base = str(body.get("base") or "").strip() or keyword
    try:
        cur_ep = int(body.get("current_ep"))
    except (TypeError, ValueError):
        cur_ep = None
    if cur_ep is not None:
        if cur_ep < 2:
            raise HTTPException(400, "当前集数需大于 1（第 1 集没有更早的分集可补）")
        cur_ep = min(cur_ep, 999)  # 与标题集数解析口径一致，防极端值构造超大列表
    parsed_season, parsed_ep = parse_episode(row["title"] or "")
    if cur_ep is not None:
        ep = cur_ep
        season = parsed_season
    else:
        season, ep = parsed_season, parsed_ep
    try:
        summary = await submit_backfill(row["channel"], row["message_id"], row["title"] or "",
                                        base=base, season=season, ep=ep,
                                        anchor_category=row["category"] or "",
                                        anchor_target=row["target_dir"] or "",
                                        account_id=int(row["account_id"] or aid))
    except ValueError as e:
        raise HTTPException(400, str(e))
    logstream.info("system", f"用户发起向前补全：《{summary['base']}》{summary['episodes']}"
                             f"（频道 @{summary['channel']}，任务将优先入队）")
    return {"ok": True, **summary}
