"""115 离线/云下载任务状态巡检、磁力/ED2K 标识提取与完成落库通知。"""
import asyncio
from collections import deque
import json
import os
import re
import time
from urllib.parse import unquote

from ... import database as db
from ...core import classifier, filters, logstream, transfer_gate
from ...core.dest_match import pick_dest_entry
from ...pan115 import client as pan, manager as pan_mgr

def _jobs():
    """延迟获取 jobs 包门面，避免循环导入并保证测试 patch 透明生效。"""
    from .. import jobs
    return jobs


OFFLINE_CONFIRM_WINDOW = 3 * 86400  # 云下载提交后 3 天内跟踪结果
_OFFLINE_VERIFY_MAX_DEPTH = 4
_OFFLINE_VERIFY_MAX_DIRS = 20


def _get_offline_min_valid_bytes(aid: int) -> int:
    try:
        mb = int(db.get_account_setting(aid, "offline_min_valid_mb", 50) or 0)
    except (TypeError, ValueError):
        mb = 50
    return max(0, mb) * 1024 * 1024


def _hits_file_blacklist(fname: str, aid: int) -> bool:
    if not fname:
        return False
    try:
        pats = filters._blacklist(aid).get("file_pattern") or []
        return any(rx.search(fname) for _, rx in pats)
    except Exception:
        return False


async def _verify_offline_media(aid: int, t: dict, min_bytes: int) -> tuple[bool, int, str]:
    """核对云下载落盘目录/文件是否包含有效正片（防 115 屏蔽正片只下到小广告文件时误报成功）。

    支持电影单目录与剧集/动漫多层子目录（Season 01 等），一旦发现 ≥ min_bytes 的有效视频即短路放行。
    返回 (是否通过, 有效体积, 失败原因)。
    """
    task_size = int(t.get("size") or t.get("file_size") or 0)
    if min_bytes <= 0:
        return True, task_size, ""

    fid = str(t.get("file_id") or "").strip()
    if fid:
        try:
            entries = await pan.run_pan_thread(pan.list_entries, fid, 200)
        except Exception as e:
            logstream.warn("transfer", f"云下载落盘正片核对跳过（列目录失败）: {e}")
            entries = None

        if entries:
            queue: deque[tuple[list[dict], int]] = deque([(entries, 0)])
            dirs_visited = 1
            seen_files = 0
            max_seen_size = 0
            while queue:
                cur_entries, depth = queue.popleft()
                for e in cur_entries:
                    if e.get("is_dir"):
                        if depth < _OFFLINE_VERIFY_MAX_DEPTH and dirs_visited < _OFFLINE_VERIFY_MAX_DIRS:
                            sub_cid = str(e.get("id") or e.get("cid") or "").strip()
                            if sub_cid:
                                dirs_visited += 1
                                try:
                                    sub_entries = await pan.run_pan_thread(pan.list_entries, sub_cid, 200)
                                    if sub_entries:
                                        queue.append((sub_entries, depth + 1))
                                except Exception:
                                    pass
                        continue
                    seen_files += 1
                    fname = str(e.get("name") or "")
                    fsize = int(e.get("size") or 0)
                    if fsize > max_seen_size:
                        max_seen_size = fsize
                    ext = os.path.splitext(fname)[1].lower()
                    if ext in pan._MEDIA_EXTENSIONS and not _hits_file_blacklist(fname, aid) and fsize >= min_bytes:
                        return True, max(task_size, fsize), ""

            min_mb = min_bytes // (1024 * 1024)
            max_desc = f"{max_seen_size / (1024 * 1024):.1f}MB" if max_seen_size >= 1024 * 1024 else f"{max_seen_size // 1024}KB"
            return (
                False,
                0,
                f"云下载未检测到有效正片（目录内共 {seen_files} 个文件，均未达 {min_mb}MB 或为非视频/黑名单文件，最大 {max_desc}，疑似正片被 115 屏蔽或死种）",
            )

    # 单文件任务或 115 未返回目录明细时，检查任务自身体积与文件名黑名单
    task_name = str(t.get("name") or "")
    if task_name and _hits_file_blacklist(task_name, aid):
        return False, 0, f"云下载文件命中黑名单关键词：{task_name[:60]}"
    if 0 < task_size < min_bytes:
        min_mb = min_bytes // (1024 * 1024)
        sz_desc = f"{task_size / (1024 * 1024):.1f}MB" if task_size >= 1024 * 1024 else f"{task_size // 1024}KB"
        return False, 0, f"云下载文件体积过小（{sz_desc} < {min_mb}MB），疑似仅下载到广告或无效文件"
    return True, task_size, ""


def _extract_btih(url: str) -> str:
    """从磁力链提取 40 位 hex hash，支持 base32 与 hex。"""
    u = unquote((url or "").strip())
    m = re.search(r"xt=urn:btih:([0-9A-Za-z]+)", u, re.I)
    if m:
        val = m.group(1).lower()
        if len(val) == 32:
            try:
                import base64
                val = base64.b32decode(val.upper()).hex().lower()
            except Exception:
                pass
        return val
    return ""


def _offline_key(url: str) -> str:
    """云下载 URL 归一化，用于和 115 任务列表里的 url / info_hash 匹配。

    115 任务列表可能把 URL 做 percent-解码/编码、改大小写或去掉结尾斜杠，
    ED2K/磁力这类带中文文件名的链接（如「厨房春光...iso」）直接字符串比对会匹配失败，
    任务因此一直找不到、超窗后被误判为下载失败。ED2K/磁力统一按 hash 匹配，其余按小写。
    """
    u = unquote((url or "").strip())
    if not u:
        return ""
    if u.lower().startswith("ed2k://"):
        parts = u.split("|")
        if len(parts) >= 5 and parts[4]:
            return "ed2k:" + parts[4].lower()
    btih = _extract_btih(u)
    if btih:
        return "btih:" + btih
    return u.rstrip("/").lower()


async def offline_check_loop():
    """核对"已提交"云下载任务的真实结果（下载完成/失败），并推送第②条通知。

    动态调度：存在已提交任务时每 30 秒轮询一次，空闲时每 60 秒轮询一次。
    双重确认机制：
    1. 115 云下载任务列表跟踪（支持 info_hash / btih / ed2k / url / 标题软化归一化）；
    2. 目标目录落盘反查兜底（即使 115 任务列表已被清空或删除，只要目标目录已有对应文件，立即确认完成）。
    """
    logstream.info("transfer", "云下载结果跟踪任务启动（动态轮询核对）")
    while True:
        try:
            subs = [dict(r) for r in await asyncio.to_thread(
                db.query,
                "SELECT t.* FROM transfers t JOIN accounts a ON a.id=t.account_id"
                " WHERE t.status='submitted' AND a.enabled=1",
            )]
            if not subs:
                await asyncio.sleep(60)
                continue
            by_acc: dict[int, list[dict]] = {}
            for job in subs:
                aid = pan_mgr.resolve_account_id(job.get("account_id"))
                by_acc.setdefault(aid, []).append(job)
            for aid, items in by_acc.items():
                await _check_account_offline(aid, items)
            await asyncio.sleep(30)
        except asyncio.CancelledError:
            break
        except Exception as e:
            logstream.error("transfer", f"云下载结果核对异常: {logstream.exc(e)}")
            await asyncio.sleep(30)


async def _check_account_offline(aid: int, subs: list[dict]) -> None:
    """在指定账户作用域内核对一批已提交的云下载任务。"""
    with pan_mgr.account_scope(aid):
        # 整理独占移动阶段暂停云下载核对，防止与自动移动并发打 115（draining 排空阶段正常放行）
        await transfer_gate.wait_transfer_worker_allowed(account_id=aid)

        try:
            tasks = await pan.run_pan_thread(pan.task_list_all)
        except Exception as e:
            logstream.warn("transfer", f"拉取 115 云下载任务列表失败，本轮跳过核对: {e}")
            return

        by_key: dict[str, dict] = {}
        by_name: dict[str, dict] = {}
        for t in tasks:
            raw_url = t.get("url") or ""
            if raw_url:
                k = _offline_key(raw_url)
                if k:
                    by_key[k] = t
            ih = str(t.get("info_hash") or "").strip().lower()
            if ih:
                by_key["btih:" + ih] = t
            t_name = str(t.get("name") or "").strip()
            if t_name:
                clean_t_name = re.sub(r"[^\w\u4e00-\u9fa5]+", "", t_name.lower())
                if clean_t_name:
                    by_name[clean_t_name] = t

        fallback_dir_cache: dict[str, list[dict]] = {}
        fallback_scanned = False
        dest_cid_cache: dict[str, int] = {}
        min_valid_bytes = await asyncio.to_thread(_get_offline_min_valid_bytes, aid)

        async def _resolve_dest_cid(target_dir: str) -> int:
            if target_dir in dest_cid_cache:
                return dest_cid_cache[target_dir]
            try:
                cid = int(await pan.run_pan_thread(pan.resolve_dir_cid, target_dir) or 0)
            except Exception:
                cid = 0
            dest_cid_cache[target_dir] = cid
            return cid

        async def _target_entries(target_dir: str) -> tuple[int, list[dict]]:
            """目标目录顶层条目（复用落盘反查缓存），用于无 file_id 时按名称定位落盘条目。"""
            if target_dir in fallback_dir_cache:
                return dest_cid_cache.get(target_dir, 0), fallback_dir_cache[target_dir]
            if transfer_gate.get_gate_state(account_id=aid) == "organizing":
                return 0, []
            cid = await _resolve_dest_cid(target_dir)
            if not cid:
                return 0, []
            try:
                entries = await pan.run_pan_thread(pan.list_entries, cid, 500)
            except Exception as e:
                logstream.warn("offline", f"云下载落盘目录列举失败（{target_dir}）: {e}")
                entries = []
            fallback_dir_cache[target_dir] = entries
            return cid, entries

        for job in subs:
            t = None
            job_url = job.get("share_url") or ""
            job_key = _offline_key(job_url)

            # 1. 优先按 key (btih / ed2k / url) 匹配
            if job_key:
                t = by_key.get(job_key)

            # 1.1 尝试按提交时记录的 receive_code (115 返回的 info_hash) 匹配
            if not t and job.get("receive_code"):
                t = by_key.get("btih:" + str(job["receive_code"]).strip().lower())

            # 2. 次选按标题或磁力 dn 文件名软化匹配
            job_title = job.get("title") or ""
            clean_title = re.sub(r"[^\w\u4e00-\u9fa5]+", "", job_title.lower())
            m_dn = re.search(r"dn=([^&]+)", unquote(job_url))
            dn_str = unquote(m_dn.group(1)).strip() if m_dn else ""
            clean_dn = re.sub(r"[^\w]+", "", dn_str.lower())

            if not t:
                for cand_key in (clean_title, clean_dn):
                    if not cand_key or len(cand_key) < 3:
                        continue
                    if cand_key in by_name:
                        t = by_name[cand_key]
                        break
                    for kname, t_cand in by_name.items():
                        if cand_key in kname or kname in cand_key:
                            t = t_cand
                            break
                    if t:
                        break

            # 3. 目标目录落盘反查兜底（极强健壮性：无论 115 任务列表是否被清空，只要目标目录文件已落盘即判定完成）
            if not t:
                target_dir = (job.get("target_dir") or "").strip()
                if target_dir:
                    try:
                        if target_dir in fallback_dir_cache:
                            entries = fallback_dir_cache[target_dir]
                        else:
                            # 若此时已进入整理移动阶段，跳过本轮其余目录扫描让位给整理任务
                            if transfer_gate.get_gate_state(account_id=aid) == "organizing":
                                break
                            if fallback_scanned:
                                await asyncio.sleep(0.5 * pan.pace_factor())
                            fallback_scanned = True
                            dest_cid = await pan.run_pan_thread(pan.mkdirs, target_dir)
                            if dest_cid is not None:
                                dest_cid_cache[target_dir] = int(dest_cid or 0)
                                entries = await pan.run_pan_thread(pan.list_entries, dest_cid, 500)
                                fallback_dir_cache[target_dir] = entries
                            else:
                                entries = []
                        if entries:
                            cn_chunks = re.findall(r"[\u4e00-\u9fa5]+", job_title)
                            cn_subj = max(cn_chunks, key=len) if cn_chunks else ""
                            found_file = None
                            for e in entries:
                                if e.get("is_dir"):
                                    continue
                                efname = e.get("name", "")
                                esize = int(e.get("size", 0) or 0)
                                ext = os.path.splitext(efname)[1].lower()
                                if ext in pan._MEDIA_EXTENSIONS and not _hits_file_blacklist(efname, aid) and (min_valid_bytes <= 0 or esize >= min_valid_bytes):
                                    clean_efname = re.sub(r"[^\w]+", "", efname.lower())
                                    if (cn_subj and len(cn_subj) >= 2 and cn_subj in efname) or \
                                       (clean_title and len(clean_title) >= 3 and clean_title in re.sub(r"[^\w\u4e00-\u9fa5]+", "", efname.lower())) or \
                                       (clean_dn and len(clean_dn) >= 3 and (clean_dn in clean_efname or clean_efname in clean_dn)):
                                        found_file = e
                                        break
                            if found_file:
                                t = {
                                    "name": found_file.get("name", ""),
                                    "status": 2,
                                    "percentDone": 100,
                                    "file_id": found_file.get("id"),
                                    "size": int(found_file.get("size", 0) or 0)
                                }
                    except Exception as e:
                        logstream.warn("offline", f"云下载落盘反查兜底异常（任务 {job.get('share_url', '')}）: {e}")

            if t is None:
                # 仍未找到：超过 3 天确认为失效任务，否则保持 submitted 继续等待
                if time.time() - job["created_at"] > OFFLINE_CONFIRM_WINDOW:
                    await asyncio.to_thread(
                        _finish_offline, job, False, "",
                        "提交后 3 天内未在 115 任务列表及目标目录中找到该任务")
                continue

            # 提取进度与状态
            try:
                raw_pct = t.get("percentDone") or t.get("percent_done") or t.get("percent") or 0
                percent = float(raw_pct or 0)
            except (TypeError, ValueError):
                percent = 0.0

            try:
                status = int(t.get("status", 0) or 0)
            except (TypeError, ValueError):
                status = 0

            has_file = bool(t.get("file_id"))
            task_size = int(t.get("size") or t.get("file_size") or 0)
            task_name = t.get("name") or ""

            # 完成判定：
            # 115 官方规范中：percentDone>=100 或 status==2(已完成) 或 status in (10, 11) 或 status>=13 或已生成 file_id
            if percent >= 100 or status in (2, 10, 11) or status >= 13 or has_file:
                ok_media, valid_size, fail_reason = await _verify_offline_media(aid, t, min_valid_bytes)
                if ok_media:
                    target_dir = (job.get("target_dir") or "").strip()
                    fid = str(t.get("file_id") or "").strip()
                    dest_cid = dest_cid_cache.get(target_dir, 0) if target_dir else 0
                    # 115 任务未返回 file_id（或落盘反查兜底）时，按任务名/标题在目标目录定位落盘顶层条目
                    if target_dir and not fid:
                        cid, entries = await _target_entries(target_dir)
                        dest_cid = dest_cid or cid
                        entry = pick_dest_entry(entries, [t.get("name"), job.get("title")])
                        if entry and entry.get("id"):
                            fid = str(entry["id"])
                    if target_dir and not dest_cid:
                        dest_cid = await _resolve_dest_cid(target_dir)
                    await asyncio.to_thread(
                        _finish_offline, job, True, task_name, "", valid_size or task_size,
                        fid, dest_cid)
                else:
                    await asyncio.to_thread(_finish_offline, job, False, "", fail_reason)
            elif status == -1 or status in (3, 9):
                err_msg = t.get("err_msg") or "115 下载任务失败（链接无效或无资源）"
                await asyncio.to_thread(_finish_offline, job, False, "", err_msg)
            # 其余状态 (如 status 1 下载中, status 4 搜索中, status 12 进行中等) 保持 submitted 等待下一轮


def _finish_offline(job, ok: bool, name: str = "", reason: str = "", size: int = 0,
                    file_id: str = "", dest_cid: int = 0):
    job = dict(job)
    aid = pan_mgr.resolve_account_id(job.get("account_id"))
    if ok:
        shown = classifier.headline(job.get("title", "")) or name or job.get("title", "")
        # 记录落盘顶层条目 id（115 任务返回的 file_id，即目标目录中的文件/文件夹条目）：
        # 供自动归档「转存分类联动」反查该云下载文件的转存分类；dest_cid 供后续定位/洗版使用
        fid = str(file_id or "").strip()
        dest_ids = json.dumps([fid], ensure_ascii=False) if fid else ""
        changed = db.execute(
            "UPDATE transfers SET status='success', title=?,"
            " size=CASE WHEN COALESCE(size, 0) > 0 THEN size ELSE ? END,"
            " dest_cid=?, dest_ids=?, finished_at=?"
            " WHERE id=? AND status='submitted'",
            (shown[:200], int(size or 0), int(dest_cid or 0), dest_ids, time.time(), job["id"]),
        )
        if changed == 0:
            return  # 已被其他核对轮次/看门狗处理，避免重复计额与重复通知
        db.quota_incr(aid)
        try:
            # 电影订阅完结自动停用：云下载真实落盘成功后才触发
            if job.get("sub_id"):
                from ...core import subscribe as _submod
                _submod.disable_movie_on_success(int(job["sub_id"]), aid)
        except Exception as e:
            logstream.warn("subscribe", f"电影订阅自动停用失败: {logstream.exc(e)}")
        logstream.info("transfer",
                       f"✅ 云下载任务完成：{shown[:60]} → {job['target_dir']}，文件已保存至目标目录")
        _jobs().notify_transfer(shown, job.get("category", ""), job.get("channel", ""),
                        job["target_dir"], size=size, kind="offline_done")
        _jobs().check_space_alert(f"云下载「{shown[:40]}」完成后"
                          + (f"（本次 {size / (1 << 40):.2f} TB）" if size else ""))
        try:
            from .. import media_worker
            media_worker.notify_new_media_for_scrape(job.get("target_dir", ""))
        except Exception:
            pass
    else:
        changed = db.execute("UPDATE transfers SET status='failed', error=?"
                             " WHERE id=? AND status='submitted'",
                             (reason[:500], job["id"]))
        if changed == 0:
            return
        logstream.error("transfer", f"❌ 云下载任务失败: {job['title'][:60]} — {reason}")
        _jobs().notify_failure("offline", job["title"], job.get("category", ""),
                       job.get("channel", ""), reason,
                       retry_info="请检查链接有效性后重新添加")
