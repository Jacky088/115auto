"""重复文件清理执行引擎（只读扫描预览 + 确认后移入 115 回收站）。

判重口径：仅 sha1 完全相同视为重复；sha1 为空的条目一律跳过。
安全约束：
1. 每组重复文件至少保留 1 条，绝不把某一组全部删除；
2. 预览到执行重新扫描校验 file_id + sha1 + size，预览后已变动的条目跳过；
3. 与目录整理/刮削共用 `transfer_gate` 单线程互斥门禁，执行前排空转存队列；
4. 只删文件不删目录，删除即移入 115 回收站，账本单独落 `dedupe_records`。
"""
from __future__ import annotations

import asyncio
import time
import uuid

from .. import database as db
from ..core import logstream, transfer_gate
from ..pan115 import client
from . import scan_index

MAX_SCAN_DEPTH = 8
DELETE_BATCH_SIZE = 30
_SKIP_DIR_NAMES = {
    "@eadir", ".ds_store", "__macosx", "_待清理旧版", "_待清理重复",
    "bdmv", "certificate", "video_ts",
}
_STAGING_PATH_HINTS = ("/待整理", "/最近接收", "/自动转存", "/云下载", "/离线下载", "/downloads", "/temp")
# 任务引用与互斥锁均按工作区账户隔离，避免多账号下互相误判「正在执行」或误清对方状态
_ACTIVE_TASK_REF: dict[str, asyncio.Task | None] = {}
_TASK_LOCKS: dict[int, asyncio.Lock] = {}
_dedupe_preview_locks: dict[int, asyncio.Lock] = {}


def load_organized_file_ids(file_ids: list[str], account_id: int | None = None) -> set[str]:
    """查询已成功整理/刮削且未撤销的 file_id 集合，供重复清理优先保留规范入库文件。"""
    from ..pan115 import manager as _pan_mgr
    aid = _pan_mgr.resolve_account_id(account_id)
    ids = list(dict.fromkeys(str(x) for x in file_ids if x))
    if not ids:
        return set()
    done: set[str] = set()
    for i in range(0, len(ids), 500):
        chunk = ids[i:i + 500]
        ph = ",".join("?" for _ in chunk)
        rows = db.query(
            f"SELECT DISTINCT file_id FROM organized_records "
            f"WHERE account_id=? AND undone=0 AND COALESCE(status,'done')='done' AND file_id IN ({ph})",
            (aid, *chunk),
        )
        done.update(str(r["file_id"]) for r in rows)
    return done


def _keep_sort_key(item: dict, organized_fids: set[str]) -> tuple:
    """决定重复组内保留优先级（值越小越优先保留）：
    1. 已整理/已刮削入库的文件最优先保留（避免删除 Emby/NFO/STRM 指向的正片）；
    2. 非暂存/下载目录优先于暂存目录；
    3. 目录层级更深（规范剧目子目录）优先于散落文件；
    4. 较新入库时间优先，最后按路径与 file_id 确定性排序。
    """
    fid = str(item.get("file_id") or "")
    fpath = str(item.get("file_path") or "").lower()
    in_staging = 1 if any(h in fpath for h in _STAGING_PATH_HINTS) else 0
    depth = fpath.count("/")
    uptime = float(item.get("uptime") or 0)
    return (
        0 if fid in organized_fids else 1,
        in_staging,
        -depth,
        -uptime,
        str(item.get("file_path") or ""),
        fid,
    )


def prioritize_group_items(items: list[dict], organized_fids: set[str]) -> list[dict]:
    if len(items) <= 1:
        return list(items)
    return sorted(items, key=lambda it: _keep_sort_key(it, organized_fids))


def _get_task_lock(aid: int) -> asyncio.Lock:
    lock = _TASK_LOCKS.get(int(aid))
    if lock is None:
        lock = asyncio.Lock()
        _TASK_LOCKS[int(aid)] = lock
    return lock


class DedupeCancelled(Exception):
    """收到顶栏停止指令，安全中止后续删除批次。"""


def _check_not_cancelled() -> None:
    if transfer_gate.is_cancel_requested() or not is_system_running():
        raise DedupeCancelled("系统已停止运行，重复清理安全中断")


def is_system_running() -> bool:
    return str(db.get_setting("running", False)).lower() == "true"


def _walk_files_sync(
    root_cid: int,
    root_path: str,
    include_subdirs: bool,
    max_dirs: int = 1500,
    account_id: int | None = None,
    check_cancel: bool = False,
) -> tuple[list[dict], bool]:
    """礼貌遍历目录下全部文件条目（含 sha1/uptime），带可选取消、目录数上限与冷却期检查。"""
    root = "/" + str(root_path or "").strip("/")
    queue: list[tuple[int, str, int]] = [(int(root_cid), root, 0)]
    files: list[dict] = []
    scanned_dirs = 0
    truncated = False
    while queue:
        if check_cancel and transfer_gate.is_cancel_requested():
            raise DedupeCancelled("系统已停止运行或收到中断信号，重复清理扫描已中止")
        if scanned_dirs >= max_dirs or client.risk_cooldown_remaining(account_id=account_id) > 0:
            truncated = True
            break
        cid, cur_path, depth = queue.pop(0)
        scanned_dirs += 1
        entries = client.list_entries(cid, limit=5000)
        for e in entries:
            name = str(e.get("name") or "").strip()
            if not name:
                continue
            if e.get("is_dir"):
                if not include_subdirs or depth >= MAX_SCAN_DEPTH:
                    continue
                if name.lower() in _SKIP_DIR_NAMES:
                    continue
                queue.append((int(str(e["id"])), f"{cur_path.rstrip('/')}/{name}", depth + 1))
                continue
            files.append({
                "file_id": str(e.get("id") or ""),
                "file_name": name,
                "file_path": f"{cur_path.rstrip('/')}/{name}",
                "sha1": str(e.get("sha1") or "").strip(),
                "size": int(e.get("size") or 0),
                "uptime": float(e.get("uptime") or 0),
            })
        if queue:
            time.sleep(0.25 * client.pace_factor())
    return files, truncated


def _scan_rules_sync(rule_ids: list[int] | None = None, require_enabled: bool = True,
                     ctx=None, account_id: int | None = None, check_cancel: bool = False):
    """同步扫描清理规则目录并按 sha1 分组，在 `run_pan_thread` 中调用。"""
    from ..pan115 import manager as _pan_mgr
    aid = _pan_mgr.resolve_account_id(account_id)
    where = ["account_id=?"]
    params: list = [aid]
    if require_enabled:
        where.append("enabled=1")
    if rule_ids is not None:
        if not rule_ids:
            return [], [], {"scanned": 0, "no_sha1": 0, "small_skipped": 0}
        where.append("id IN (" + ",".join("?" for _ in rule_ids) + ")")
        params.extend(int(x) for x in rule_ids)
    sql = "SELECT * FROM dedupe_rules WHERE " + " AND ".join(where) + " ORDER BY id ASC"
    rules = [dict(r) for r in db.query(sql, tuple(params))]
    if not rules:
        return rules, [], {"scanned": 0, "no_sha1": 0, "small_skipped": 0}

    stats = {"scanned": 0, "no_sha1": 0, "small_skipped": 0}
    grouped: dict[str, list[dict]] = {}
    seen_file_ids: set[str] = set()
    blocked: list[dict] = []
    scanned_subtrees: list[tuple[str, bool]] = []
    walk_truncated = False
    index_rules: list[tuple[int, str, bool, int]] = []

    for rule in rules:
        src_dir = "/" + str(rule.get("source_dir") or "").strip("/")
        ok_root, root_msg = scan_index.validate_scan_root(src_dir)
        if not ok_root:
            blocked.append({"rule_id": int(rule["id"]), "source_dir": src_dir, "msg": root_msg})
            logstream.warn("dedupe", f"清理规则「{rule.get('name') or src_dir}」{root_msg}")
            continue
        subdirs = bool(int(rule.get("include_subdirs") or 0))
        # 若父目录已按递归子目录模式扫描，跳过被完全包含的嵌套子规则避免重复扫描
        if ctx is None and any(
            p_sub and (src_dir == p_dir or src_dir.startswith(p_dir.rstrip("/") + "/"))
            for p_dir, p_sub in scanned_subtrees
        ):
            continue
        try:
            src_cid = client.resolve_dir_cid(src_dir)
            if not src_cid:
                logstream.warn("dedupe", f"清理规则「{rule.get('name') or src_dir}」源目录不存在，跳过")
                continue
            min_bytes = max(0, int(rule.get("min_size_mb") or 0)) * 1024 * 1024
            if ctx is not None:
                # 索引路径：先增量补齐全部规则索引，随后统一跨规则聚合（避免漏报跨规则重复）
                _, cut = scan_index.walk_files(
                    int(src_cid), src_dir, subdirs, MAX_SCAN_DEPTH, ctx, collect=False)
                if cut:
                    ctx.truncated = True
                st = scan_index.dedupe_subtree_stats(src_dir, min_bytes, subdirs)
                for k in stats:
                    stats[k] += int(st.get(k) or 0)
                index_rules.append((int(rule["id"]), src_dir, subdirs, min_bytes))
                continue
            files, cut = _walk_files_sync(
                int(src_cid), src_dir, subdirs, account_id=aid, check_cancel=check_cancel,
            )
            if cut:
                walk_truncated = True
            scanned_subtrees.append((src_dir, subdirs))
        except DedupeCancelled:
            raise
        except Exception as e:
            if client._hits_risk_keyword(str(e).lower()):
                raise
            logstream.warn("dedupe", f"扫描重复清理目录 {src_dir} 失败: {e}")
            continue

        for f in files:
            stats["scanned"] += 1
            fid = f["file_id"]
            if not fid or fid in seen_file_ids:
                continue
            if not f["sha1"]:
                stats["no_sha1"] += 1
                continue
            if f["size"] < min_bytes:
                stats["small_skipped"] += 1
                continue
            seen_file_ids.add(fid)
            grouped.setdefault(f["sha1"], []).append({**f, "rule_id": int(rule["id"])})

    # 索引路径统一跨规则按 sha1 聚合（规则间路径重叠时按 file_id 去重，避免漏报/丢副本）
    if index_rules:
        idx_by_sha: dict[str, list[dict]] = {}
        idx_seen: set[str] = set()
        for rid, sdir, ssub, smin in index_rules:
            for g in scan_index.dedupe_groups(sdir, smin, ssub):
                for it in g["items"]:
                    fid = it.get("file_id") or ""
                    if not fid or fid in idx_seen:
                        continue
                    idx_seen.add(fid)
                    idx_by_sha.setdefault(g["sha1"], []).append({**it, "rule_id": rid})
        for sha1, items in idx_by_sha.items():
            if len(items) >= 2:
                grouped.setdefault(sha1, []).extend(items)

    groups: list[dict] = []
    dup_fids = [it["file_id"] for items in grouped.values() if len(items) >= 2 for it in items if it.get("file_id")]
    organized_fids = load_organized_file_ids(dup_fids, account_id=aid)
    for sha1, items in grouped.items():
        if len(items) < 2:
            continue
        ordered = prioritize_group_items(items, organized_fids)
        groups.append({
            "sha1": sha1,
            "size": int(ordered[0]["size"]),
            "freeable": int(ordered[0]["size"]) * (len(ordered) - 1),
            "keep_id": ordered[0]["file_id"],
            "items": ordered,
        })
    groups.sort(key=lambda g: (g["freeable"], g["size"]), reverse=True)
    if blocked:
        stats["blocked_rules"] = blocked
    if walk_truncated:
        stats["truncated"] = True
    if ctx is not None and ctx.truncated:
        stats["truncated"] = True
    return rules, groups, stats


def summarize_groups(groups: list[dict]) -> dict:
    return {
        "duplicate_groups": len(groups),
        "duplicate_files": sum(len(g["items"]) - 1 for g in groups),
        "freeable_bytes": sum(int(g["freeable"] or 0) for g in groups),
    }


async def preview_dedupe(rule_ids: list[int] | None = None, ctx=None, account_id: int | None = None) -> dict:
    """Dry-Run 预览重复文件分组（只读，零网盘写操作）。

    ctx 由异步预览任务传入：走扫描索引增量 + 预算控制；不传则保持实时全量扫描。
    """
    from ..pan115 import manager as _pan_mgr
    aid = _pan_mgr.resolve_account_id(account_id)
    if transfer_gate.for_account(aid).is_exclusive_busy():
        return {"ok": False, "msg": "当前有独占写任务正在执行，请待结束后再预览", "groups": []}
    plock = _dedupe_preview_locks.setdefault(aid, asyncio.Lock())
    if plock.locked():
        return {"ok": False, "msg": "当前工作区正在预览重复清理，请稍候", "groups": []}

    def _run_scan():
        tok = _pan_mgr.current_account_id.set(aid)
        try:
            return _scan_rules_sync(rule_ids, True, ctx, account_id=aid)
        finally:
            _pan_mgr.current_account_id.reset(tok)

    async with plock:
        rules, groups, stats = await client.run_pan_thread(_run_scan)
    return {
        "ok": True,
        "rule_count": len(rules),
        "groups": groups,
        "stats": {**stats, **summarize_groups(groups)},
        "truncated": bool(stats.get("truncated")),
    }


def start_dedupe(rule_ids: int | list[int], delete_items: list[dict], account_id: int | None = None) -> dict:
    """生成批次号并后台启动清理任务，立即返回 batch_id 供前端轮询。"""
    from ..pan115 import manager as _pan_mgr
    aid = _pan_mgr.resolve_account_id(account_id)
    tok = _pan_mgr.current_account_id.set(aid)
    try:
        if not bool(db.get_setting("media_dedupe_enabled", False)):
            return {"ok": False, "msg": "「重复清理」总开关已关闭，请先在「策略与设置」中开启"}
        cd = client.risk_cooldown_remaining(account_id=aid)
        if cd > 0:
            return {"ok": False, "msg": f"115 风控冷却中，请 {cd} 秒后再试"}
        lock = _get_task_lock(aid)
        ref_key = f"dedupe:{aid}"
        if lock.locked():
            return {"ok": False, "msg": "重复清理正在执行中，请勿重复发起"}
        t = _ACTIVE_TASK_REF.get(ref_key)
        if t and not t.done():
            return {"ok": False, "msg": "重复清理已在执行中，请等待当前批次结束"}
        ok, busy_msg = transfer_gate.try_begin_exclusive("dedupe")
        if not ok:
            return {"ok": False, "msg": busy_msg or "当前有互斥任务正在执行中，请稍后再试"}
        batch_id = f"ded_{uuid.uuid4().hex[:10]}"
        try:
            task = asyncio.create_task(_run_dedupe(rule_ids, delete_items, batch_id, gate_acquired=True, account_id=aid))
        except Exception:
            transfer_gate.clear_cancel()
            transfer_gate.resume_all()
            raise
        _ACTIVE_TASK_REF[ref_key] = task
        return {"ok": True, "batch_id": batch_id, "msg": "已发起重复文件清理：正在排空转存队列后移入回收站"}
    finally:
        _pan_mgr.current_account_id.reset(tok)


def _select_valid_deletions(groups: list[dict], delete_items: list[dict]) -> tuple[list[dict], int, int]:
    """按最新扫描结果校验待删清单，返回 (可删条目, 已失效数, 整组保护数)。"""
    group_by_sha = {g["sha1"]: g for g in groups}
    requested: dict[str, set[str]] = {}
    valid: list[dict] = []
    seen_fids: set[str] = set()
    stale = 0
    for item in delete_items:
        fid = str(item.get("file_id") or "")
        if fid in seen_fids:
            continue
        sha1 = str(item.get("sha1") or "")
        try:
            size = int(item.get("size") or 0)
        except (TypeError, ValueError):
            size = 0
        g = group_by_sha.get(sha1)
        if not g or not fid:
            stale += 1
            continue
        rec = next((x for x in g["items"] if x["file_id"] == fid and int(x["size"]) == size), None)
        if not rec:
            stale += 1
            continue
        seen_fids.add(fid)
        requested.setdefault(sha1, set()).add(fid)
        valid.append(rec)

    protected = 0
    filtered: list[dict] = []
    for rec in valid:
        g = group_by_sha[rec["sha1"]]
        ids = requested.get(rec["sha1"]) or set()
        # 整组都被勾选删除时，强制保留扫描顺序中的第一条，绝不删空整组
        if len(ids) >= len(g["items"]):
            if rec["file_id"] == g["items"][0]["file_id"]:
                protected += 1
                continue
        filtered.append(rec)
    return filtered, stale, protected


async def _run_dedupe(
    rule_ids: int | list[int],
    delete_items: list[dict],
    batch_id: str,
    gate_acquired: bool = False,
    account_id: int | None = None,
) -> dict:
    """执行重复清理：重新扫描校验 → 分批移入 115 回收站 → 逐条落账。"""
    from ..pan115 import manager as _pan_mgr
    aid = _pan_mgr.resolve_account_id(account_id)
    tok = _pan_mgr.current_account_id.set(aid)
    try:
        return await _run_dedupe_inner(aid, rule_ids, delete_items, batch_id, gate_acquired=gate_acquired)
    finally:
        _pan_mgr.current_account_id.reset(tok)


async def _run_dedupe_inner(
    aid: int,
    rule_ids: int | list[int],
    delete_items: list[dict],
    batch_id: str,
    gate_acquired: bool = False,
) -> dict:
    lock = _get_task_lock(aid)
    ref_key = f"dedupe:{aid}"
    if lock.locked():
        if gate_acquired:
            transfer_gate.clear_cancel()
            transfer_gate.resume_all()
        return {"ok": False, "msg": "重复清理正在执行中，请勿重复发起"}
    rids = [int(rule_ids)] if isinstance(rule_ids, int) else [int(x) for x in rule_ids if int(x) > 0]
    if not rids:
        if gate_acquired:
            transfer_gate.clear_cancel()
            transfer_gate.resume_all()
        return {"ok": False, "msg": "未指定有效的清理规则"}
    if not gate_acquired:
        ok, busy_msg = transfer_gate.try_begin_exclusive("dedupe")
        if not ok:
            logstream.warn("dedupe", busy_msg)
            return {"ok": False, "msg": busy_msg}

    deleted = 0
    failed = 0
    stale = 0
    protected = 0
    total_valid = 0
    freed_bytes = 0
    deleted_items: list[dict] = []
    fail_items: list[tuple[str, str]] = []
    outcome = "done"
    outcome_msg = ""
    ok_flag = True
    started_at = time.monotonic()

    try:
        async with lock:
            transfer_gate.clear_cancel()
            transfer_gate.set_media_progress({
                "mode": "dedupe", "phase": "draining", "current": 0, "total": 0,
                "label": "等待转存队列消化",
            })
            drained = await transfer_gate.prepare_and_drain_transfers(mode="dedupe")
            if drained is False:
                raise DedupeCancelled("排空阶段收到中断或停止信号，重复清理安全中止")
            _check_not_cancelled()

            transfer_gate.set_media_progress({
                "mode": "dedupe", "phase": "scanning", "current": 0, "total": 0,
                "label": "正在重新扫描并校验重复文件",
            })
            _, groups, scan_stats = await client.run_pan_thread(_scan_rules_sync, rids, True, None, aid, True)
            if scan_stats.get("truncated"):
                logstream.warn("dedupe", "重复清理执行期重扫达到目录上限或风控冷却截断，部分条目可能被暂缓判定")
            valid, stale, protected = _select_valid_deletions(groups, delete_items)
            total_valid = len(valid)
            if not valid:
                outcome_msg = "没有可删除的文件（预览后文件已变动或整组受保护）"
                logstream.info("dedupe", f"重复清理结束：{outcome_msg}")
            else:
                logstream.info("dedupe", f"▶ 开始执行重复清理（批次 {batch_id}，待删除 {total_valid} 项）")
                now = time.time()
                processed = 0
                per_rule_deleted: dict[int, int] = {rid: 0 for rid in rids}
                consec_fail = 0
                for start in range(0, total_valid, DELETE_BATCH_SIZE):
                    if await transfer_gate.is_cancel_requested_async():
                        raise DedupeCancelled("系统已停止运行，重复清理安全中断")
                    chunk = valid[start:start + DELETE_BATCH_SIZE]
                    processed += len(chunk)
                    transfer_gate.set_media_progress({
                        "mode": "dedupe", "phase": "running",
                        "current": processed, "total": total_valid,
                        "label": f"正在移入回收站（第 {start // DELETE_BATCH_SIZE + 1} 批，共 {len(chunk)} 项）",
                    })
                    risk_hit = False
                    try:
                        await client.run_pan_thread(
                            client.delete_entries, [x["file_id"] for x in chunk])
                        deleted += len(chunk)
                        consec_fail = 0
                        status, note = "deleted", ""
                        for rec in chunk:
                            freed_bytes += int(rec.get("size") or 0)
                            deleted_items.append({"file_name": rec["file_name"], "size": int(rec.get("size") or 0)})
                    except Exception as e:
                        failed += len(chunk)
                        consec_fail += 1
                        status, note = "failed", str(e)[:300]
                        risk_hit = client._hits_risk_keyword(str(e).lower())
                        logstream.warn("dedupe", f"批量移入回收站失败（{len(chunk)} 项）: {e}")
                        for rec in chunk:
                            fail_items.append((rec["file_name"], note))
                    for rec in chunk:
                        rec_rid = int(rec.get("rule_id") or rids[0])
                        if status == "deleted":
                            per_rule_deleted[rec_rid] = per_rule_deleted.get(rec_rid, 0) + 1
                        await asyncio.to_thread(
                            db.insert,
                            "INSERT INTO dedupe_records(account_id,batch_id,rule_id,file_id,file_name,file_path,sha1,size,status,note,created_at) "
                            "VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                            (aid, batch_id, rec_rid, rec["file_id"], rec["file_name"],
                             rec["file_path"], rec["sha1"], int(rec["size"]), status, note, now),
                        )
                    if risk_hit or consec_fail >= 3:
                        ok_flag = False
                        outcome = "risk_aborted" if risk_hit else "error"
                        outcome_msg = "触发 115 风控或连续失败，已熔断中止剩余批次"
                        logstream.error("dedupe", f"⚠️ 重复清理{outcome_msg}")
                        break
                    if processed < total_valid:
                        await asyncio.sleep(0.8 * max(1.0, client.pace_factor()))

                now = time.time()
                if outcome == "done":
                    for rid in rids:
                        await asyncio.to_thread(
                            db.execute,
                            "UPDATE dedupe_rules SET last_run_at=?, last_deleted_count=? WHERE id=? AND account_id=?",
                            (now, per_rule_deleted.get(rid, 0), rid, aid),
                        )
                    from ..pan115 import manager as _pan_mgr
                    await asyncio.to_thread(db.set_account_setting, aid, "dedupe_last_run", now)
                    if aid == _pan_mgr.default_account_id():
                        await asyncio.to_thread(db.set_setting, "dedupe_last_run", now)
                    logstream.info(
                        "dedupe",
                        f"✅ 重复清理完成：移入回收站 {deleted}，失败 {failed}，失效跳过 {stale}，整组保护 {protected}",
                        account_id=aid,
                    )
                else:
                    logstream.warn(
                        "dedupe",
                        f"⏹ 重复清理已中止（{outcome}）：已移入回收站 {deleted}，失败 {failed}，失效跳过 {stale}，整组保护 {protected}",
                        account_id=aid,
                    )
    except DedupeCancelled as e:
        ok_flag = False
        outcome = "cancelled"
        outcome_msg = str(e)
        logstream.warn("dedupe", f"⏸ {e}")
    except Exception as e:
        ok_flag = False
        outcome = "error"
        outcome_msg = str(e)
        logstream.error("dedupe", f"重复清理异常: {logstream.exc(e)}")
    finally:
        if _ACTIVE_TASK_REF.get(ref_key) is asyncio.current_task():
            _ACTIVE_TASK_REF[ref_key] = None
        transfer_gate.clear_cancel()
        transfer_gate.resume_all()

    elapsed = int(round(time.monotonic() - started_at))
    if (deleted > 0 or failed > 0 or outcome != "done") and bool(await asyncio.to_thread(db.get_setting, "media_dedupe_notify", True)):
        from . import jobs
        from .media_worker.reports import _build_dedupe_tg_report
        sys_run = await asyncio.to_thread(is_system_running)
        tg_text = _build_dedupe_tg_report(
            outcome=outcome,
            batch_id=batch_id,
            elapsed_sec=elapsed,
            deleted_cnt=deleted,
            failed_cnt=failed,
            freed_bytes=freed_bytes,
            deleted_items=deleted_items,
            fail_items=fail_items,
            error_msg=outcome_msg,
            system_running=sys_run,
        )
        if tg_text:
            jobs.enqueue_tg_message(tg_text, gap_sec=1.0)
    return {
        "ok": ok_flag,
        "batch_id": batch_id,
        "deleted": deleted,
        "failed": failed,
        "stale": stale,
        "protected": protected,
        "elapsed_sec": elapsed,
        "msg": outcome_msg,
    }
