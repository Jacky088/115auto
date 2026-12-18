"""目录整理试运行预览、整理执行、媒体刮削启动与安全中断路由。"""
from __future__ import annotations

import asyncio

from fastapi import APIRouter, HTTPException

from ... import database as db
from ...core import transfer_gate
from ...worker import media_worker, scan_index
from .models import RuleIdsIn

router = APIRouter()


@router.post("/organize/preview")
async def organize_preview(body: RuleIdsIn | None = None):
    if not await asyncio.to_thread(media_worker.is_system_running):
        raise HTTPException(400, "系统处于停止状态，请先在顶栏点击「开始运行」后再预览")
    if not await asyncio.to_thread(lambda: bool(db.get_setting("media_organize_enabled", False))):
        raise HTTPException(400, "「目录整理」功能总开关已关闭，请先在「策略与设置」中开启")
    from ...pan115 import manager as _pan_mgr
    aid = _pan_mgr.resolve_account_id(None)
    rids = body.rule_ids if body else None
    confirm_large = bool(body.confirm_large) if body else False
    sql = "SELECT source_dir FROM media_rules WHERE account_id=? AND enabled=1 AND organize_enabled=1"
    params: list = [aid]
    if rids:
        sql += " AND id IN (" + ",".join("?" for _ in rids) + ")"
        params.extend(int(x) for x in rids)
    paths = [r["source_dir"] for r in await asyncio.to_thread(db.query, sql, tuple(params))]
    guard = await asyncio.to_thread(scan_index.scope_guard, paths, confirm_large)
    if guard:
        return guard
    return await media_worker.preview_organize(rids, scan_index.ScanContext("organize_preview"), account_id=aid)


@router.post("/organize/preview/start")
async def organize_preview_start(body: RuleIdsIn | None = None):
    """异步预览：立即返回 job_id，轮询 /organize/preview/status 显示进度。"""
    if not await asyncio.to_thread(media_worker.is_system_running):
        raise HTTPException(400, "系统处于停止状态，请先在顶栏点击「开始运行」后再预览")
    if not await asyncio.to_thread(lambda: bool(db.get_setting("media_organize_enabled", False))):
        raise HTTPException(400, "「目录整理」功能总开关已关闭，请先在「策略与设置」中开启")
    from ...pan115 import manager as _pan_mgr
    aid = _pan_mgr.resolve_account_id(None)
    rids = body.rule_ids if body else None
    confirm_large = bool(body.confirm_large) if body else False
    sql = "SELECT source_dir FROM media_rules WHERE account_id=? AND enabled=1 AND organize_enabled=1"
    params: list = [aid]
    if rids:
        sql += " AND id IN (" + ",".join("?" for _ in rids) + ")"
        params.extend(int(x) for x in rids)
    paths = [r["source_dir"] for r in await asyncio.to_thread(db.query, sql, tuple(params))]
    guard = await asyncio.to_thread(scan_index.scope_guard, paths, confirm_large)
    if guard:
        return guard
    res = scan_index.start_job(
        "organize_preview", lambda ctx: media_worker.preview_organize(rids, ctx, account_id=aid),
        account_id=aid)
    if not res.get("ok"):
        raise HTTPException(409, res.get("msg") or "扫描任务发起失败")
    return res


@router.get("/organize/preview/status")
async def organize_preview_status(job_id: str):
    from ...pan115 import manager as _pan_mgr
    aid = _pan_mgr.resolve_account_id(None)
    return scan_index.job_status(job_id, account_id=aid)


@router.post("/organize/preview/cancel")
async def organize_preview_cancel(body: dict | None = None):
    from ...pan115 import manager as _pan_mgr
    aid = _pan_mgr.resolve_account_id(None)
    return scan_index.cancel_job(str((body or {}).get("job_id") or ""), account_id=aid)


@router.post("/organize/run")
async def organize_run(body: RuleIdsIn | None = None):
    if not await asyncio.to_thread(media_worker.is_system_running):
        raise HTTPException(400, "系统处于停止状态，请先在顶栏点击「开始运行」后再运行目录整理")
    if not await asyncio.to_thread(lambda: bool(db.get_setting("media_organize_enabled", False))):
        raise HTTPException(400, "「目录整理」功能总开关已关闭，请先在「策略与设置」中开启")
    from ...pan115 import manager as _pan_mgr
    aid = _pan_mgr.resolve_account_id(None)
    rules_cnt = (await asyncio.to_thread(
        db.query, "SELECT count(*) c FROM media_rules WHERE account_id=? AND enabled=1 AND organize_enabled=1", (aid,), one=True))["c"]
    if not rules_cnt:
        raise HTTPException(400, "请先在「媒体中心 → 目录整理」中添加并启用至少一条整理规则")

    rids = body.rule_ids if body else None
    include_ids: list[str] | None = None
    if body is not None and body.include_ids is not None:
        include_ids = [str(x).strip() for x in body.include_ids if str(x).strip()]
        if not include_ids:
            raise HTTPException(400, "请至少选择一个需要执行目录整理的文件")
    if transfer_gate.is_exclusive_busy(account_id=aid):
        mode_label = transfer_gate.get_active_mode_label(account_id=aid)
        raise HTTPException(409, f"当前有互斥任务（{mode_label}）正在排队或执行中，请勿同时启动！")
    org_key = f"organize:{aid}"
    t = media_worker._ACTIVE_TASK_REF.get(org_key)
    if t and not t.done():
        raise HTTPException(409, "目录整理已在执行队列中")
    media_worker._ACTIVE_TASK_REF[org_key] = asyncio.create_task(
        media_worker.execute_organize_queue(rule_ids=rids, trigger="manual", include_ids=include_ids, account_id=aid)
    )
    return {"ok": True, "msg": "已发起目录整理：正在停止接收新转存并消化现有转存队列后按序整理"}


@router.post("/scrape/run")
async def scrape_run(body: RuleIdsIn | None = None):
    if not await asyncio.to_thread(media_worker.is_system_running):
        raise HTTPException(400, "系统处于停止状态，请先在顶栏点击「开始运行」后再运行媒体刮削")
    if not await asyncio.to_thread(lambda: bool(db.get_setting("media_scrape_enabled", False))):
        raise HTTPException(400, "「媒体刮削」功能总开关已关闭，请先在「策略与设置」中开启")
    if not str(await asyncio.to_thread(db.get_setting, "tmdb_api_key", "") or "").strip():
        raise HTTPException(400, "请先在「订阅追剧」配置 TMDB API Key 再运行媒体刮削")
    from ...pan115 import manager as _pan_mgr
    aid = _pan_mgr.resolve_account_id(None)
    rules_cnt = (await asyncio.to_thread(
        db.query, "SELECT count(*) c FROM media_rules WHERE account_id=? AND enabled=1 AND scrape_enabled=1", (aid,), one=True))["c"]
    if not rules_cnt:
        raise HTTPException(400, "请先在「媒体中心 → 媒体刮削」中添加并启用至少一条刮削规则")

    rids = body.rule_ids if body else None
    if transfer_gate.is_exclusive_busy(account_id=aid):
        mode_label = transfer_gate.get_active_mode_label(account_id=aid)
        raise HTTPException(409, f"当前有互斥任务（{mode_label}）正在排队或执行中，请勿同时启动！")
    scr_key = f"scrape:{aid}"
    t = media_worker._ACTIVE_TASK_REF.get(scr_key)
    if t and not t.done():
        raise HTTPException(409, "媒体刮削已在执行队列中")
    media_worker._ACTIVE_TASK_REF[scr_key] = asyncio.create_task(
        media_worker.execute_scrape_queue(mode="scan_and_run", rule_ids=rids, account_id=aid)
    )
    return {"ok": True, "msg": "已发起媒体刮削：正在消化转存队列后按序匹配（模糊项 0 秒挂起待确认）"}


@router.post("/stop")
def stop_active_media():
    from ...pan115 import manager as _pan_mgr
    aid = _pan_mgr.resolve_account_id(None)
    if not transfer_gate.is_exclusive_busy(account_id=aid):
        return {"ok": True, "msg": "当前无正在执行的目录整理/刮削/STRM/重复清理任务"}
    mode_label = transfer_gate.get_active_mode_label(account_id=aid)
    transfer_gate.request_cancel(account_id=aid)
    return {"ok": True, "msg": f"已向「{mode_label}」发送安全中断信号：将在当前单个文件处理完成后立即停下并恢复主程序"}
