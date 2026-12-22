"""消息处理管道：去重 → 黑名单 → 提取链接 → 分类 → 订阅过滤 → 生成转存任务入队。"""
import re
import sqlite3
import time

from .. import database as db
from ..core import classifier, episode, extractor, filters, logstream, quality, subscribe
from ..pan115 import manager as _pan_mgr

# 进程内提示标记：每频道只提示一次"无链接"说明，避免刷屏
_runtime_flags: dict[str, bool] = {}


def process_message(channel: str, message_id: int, text: str,
                    bypass: bool = False, increment: bool = False,
                    priority: int = 0, anchor: dict | None = None,
                    force_category: str = "", force_target: str = "",
                    account_id: int | None = None,
                    skip_msg_dedup: bool = False) -> dict:
    """处理一条 TG 消息，返回处理摘要（供测试与调试）。"""
    aid = _pan_mgr.resolve_account_id(account_id)
    tok = _pan_mgr.current_account_id.set(aid)
    try:
        return _process_message_for_account(
            aid, channel, message_id, text,
            bypass=bypass, increment=increment, priority=priority,
            anchor=anchor, force_category=force_category, force_target=force_target,
            skip_msg_dedup=skip_msg_dedup,
        )
    finally:
        _pan_mgr.current_account_id.reset(tok)


def _process_message_for_account(
    aid: int,
    channel: str,
    message_id: int,
    text: str,
    *,
    bypass: bool = False,
    increment: bool = False,
    priority: int = 0,
    anchor: dict | None = None,
    force_category: str = "",
    force_target: str = "",
    skip_msg_dedup: bool = False,
) -> dict:
    result = {"account_id": aid, "channel": channel, "message_id": message_id, "links": 0, "queued": 0,
              "duplicates": 0, "blocked": False, "skipped": 0}

    # 1. 消息去重（按 account_id 隔离；向前补全显式重放历史帖时传 skip_msg_dedup=True）
    cur = db.execute(
        "INSERT OR IGNORE INTO messages(account_id,channel,message_id,text,processed_at) VALUES(?,?,?,?,?)",
        (aid, channel, message_id, (text or "")[:2000], time.time()),
    )
    if cur == 0 and not skip_msg_dedup:
        result["duplicate"] = True
        return result

    # 2. 频道/关键词黑名单
    if not bypass:
        blocked, rule_type, rule_value = filters.check_message(text or "", channel=channel, account_id=aid)
        if blocked:
            filters.record_hit(channel, message_id, text, "", rule_type, rule_value, "message", account_id=aid)
            logstream.info("pipeline", f"[{channel}] 消息被黑名单拦截（{rule_type}:{rule_value}）")
            result["blocked"] = True
            return result

    # 3. 提取资源链接
    links = extractor.extract(text or "")
    result["links"] = len(links)
    if not links:
        key = f"_no_link_logged_{aid}_{channel}"
        if not _runtime_flags.get(key):
            _runtime_flags[key] = True
            logstream.info(
                "pipeline",
                f"[{channel}] 该频道首条消息未发现可转存的资源链接（115 分享/磁力/电驴/迅雷），"
                "此类消息仅记录不转存；若该频道应包含资源链接，"
                "请到「账号管理」的「消息预览」核对消息原文")
    if not links:
        return result

    # 3.5 功能开关过滤：关闭的类型不入队
    share_on = bool(db.get_account_setting(aid, "enable_share_transfer", True))
    offline_on = bool(db.get_account_setting(aid, "enable_offline_download", True))

    def _enabled(link):
        return offline_on if link.get("kind", "share") == "offline" else share_on

    disabled = [l for l in links if not _enabled(l)]
    if disabled:
        kinds = "云下载" if disabled[0].get("kind") == "offline" else "分享转存"
        logstream.info("pipeline", f"[{channel}] {kinds}功能已关闭，跳过 {len(disabled)} 条链接")
        result["disabled"] = len(disabled)
        links = [l for l in links if _enabled(l)]
        if not links:
            return result

    anchor_cat = str((anchor or {}).get("category") or "")
    anchor_dir = str((anchor or {}).get("target_dir") or "")
    if anchor_cat:
        category, matched = anchor_cat, "锚点沿用"
    elif force_category:
        category, matched = force_category, "直发分类"
    else:
        category, matched = classifier.classify(text or "", account_id=aid, channel=channel)
    display_title = classifier.headline(text or "") or (text or "")[:300]

    # 匹配订阅时剥离 URL 与常见磁力/hash 串，避免随机分享码撞上短英文/数字关键词
    match_text = re.sub(r"https?://\S+|t\.me/\S+|magnet:\?\S+|ed2k://\S+", " ", f"{display_title}\n{text or ''}", flags=re.I)
    sub_hits = subscribe.match_all(match_text, account_id=aid)
    ch_row = db.query("SELECT sub_only FROM channels WHERE account_id=? AND name=? COLLATE NOCASE", (aid, channel), one=True)
    sub_only = bool(ch_row["sub_only"]) if ch_row else subscribe.subscription_only()
    if sub_only and not sub_hits and anchor is None and not bypass:
        key = f"_sub_skip_logged_{aid}_{channel}"
        if not _runtime_flags.get(key):
            _runtime_flags[key] = True
            logstream.info("pipeline",
                           f"[{channel}] 该频道已开启「仅订阅」模式：此消息未命中任何订阅关键词，"
                           "仅记录不转存（在「账号管理」或「订阅追剧」页调整）")
        result["sub_skipped"] = True
        return result

    # 4.6 订阅质量策略（默认关闭）：最低画质门槛 + 同订阅同集择优。
    # 画质只从标题/正文识别；识别不出（score=0）一律放行，绝不因「没写画质」误拦。
    quality_on = bool(db.get_setting("quality_policy_enabled", False))
    min_quality = ""
    if sub_hits:
        # 多订阅同时命中时取最严格的最低画质门槛（最高档位优先）
        best_rank = 0
        for s in sub_hits:
            q = str(s.get("min_quality") or "").strip()
            rank = quality.resolve_rank(q)
            if q and rank > best_rank:
                min_quality, best_rank = q, rank
    if not min_quality:
        min_quality = str(db.get_setting("quality_min_resolution", "") or "").strip()
    q_info = quality.parse(f"{display_title}\n{text or ''}")
    q_season, q_ep, q_kind = episode.parse(display_title)
    if q_ep is None:
        q_season, q_ep, q_kind = episode.parse((text or "")[:200])
    q_ep_key = episode.canonical(q_season if q_season is not None else 1, q_ep, q_kind) if q_ep is not None else ""
    # 多订阅同时命中时按确定性规则选主订阅（有专属最低画质优先 → 关键词更长优先 → id 小优先），
    # 避免命中顺序变化导致同集择优/洗版在不同订阅口径间漂移
    owner_sub = None
    if sub_hits:
        owner_sub = min(sub_hits, key=lambda s: (
            0 if str(s.get("min_quality") or "").strip() else 1,
            -len(subscribe.normalize(s.get("keyword") or "")),
            int(s.get("id") or 0),
        ))
    if not q_ep_key and owner_sub and str(owner_sub.get("kind") or "") == "movie":
        q_ep_key = "MOVIE"
    # 仅在识别出集标识（或电影固定标识）时做同集/同片比较：
    # 同一部剧的不同集画质相同很常见，按订阅整体比较会把后续集数全部误判为「已有同画质」
    q_sub_id = int(owner_sub["id"]) if owner_sub else 0
    wash_on = bool(db.get_setting("wash_enabled", False)) and bool(
        str(db.get_setting("wash_archive_dir", "") or "").strip())
    # 追更沿用历史目录：默认开启（防止同剧不同帖标题格式漂移导致目录分裂）；
    # 关闭后追更任务按当前分类与目录路由重新解析（历史记录仍用于判重与增量标记）
    inherit_dir = bool(db.get_setting("share_update_inherit_dir", True))
    first_queued: dict = {}

    for link in links:
        code = link["share_code"]
        kind = link.get("kind", "share")

        # 5.5 追更：此前已成功的分享取回其分类与目标目录——同剧不同帖的标题格式
        # 不一，各自分类会漂移到不同目录，导致增量比对失真（整包重存）。
        # 该取值须在判重之前完成：判重留痕也要用到正确的分类与目录
        prev_row = None
        if kind == "share" and db.get_setting("share_update_enabled", True):
            r = db.query(
                "SELECT category, target_dir FROM transfers WHERE account_id=? AND share_code=? AND kind='share'"
                " AND status='success' ORDER BY id DESC LIMIT 1", (aid, code), one=True)
            if r:
                prev_row = dict(r)
        inherited = bool(inherit_dir and prev_row)
        cat_i = anchor_cat or (str((prev_row or {}).get("category") or "") if inherited else "") \
            or category
        if force_target:
            base_dir = force_target
        elif anchor_dir:
            base_dir = anchor_dir
        elif inherited and str((prev_row or {}).get("target_dir") or ""):
            base_dir = str(prev_row["target_dir"])
        else:
            base_dir = classifier.resolve_target(cat_i, kind=kind, account_id=aid) if cat_i else ""
            if not cat_i:
                action = db.get_account_setting(aid, "unclassified_action", "skip")
                base_dir = "" if action == "skip" else str(action)
        target = force_target if force_target else (
            (classifier.resolve_target(cat_i, kind="offline", account_id=aid) or base_dir)
            if kind == "offline" else base_dir
        )
        prev_done = prev_row is not None
        # 沿用历史目录时把「当前规则结论与历史不一致 / 当前未分类」写明到记录里，
        # 避免用户改了规则却发现未生效却找不到原因（默认仍沿用历史，防止增量比对整包重存）
        inherit_note = ""
        if inherited and not force_target and not anchor_dir and str((prev_row or {}).get("target_dir") or ""):
            hist_cat = str((prev_row or {}).get("category") or "")
            hist_dir = str((prev_row or {}).get("target_dir") or "")
            if category and category != hist_cat:
                cur_dir = classifier.resolve_target(category, kind=kind, account_id=aid) or ""
                inherit_note = (f"沿用历史目录 {hist_dir}（当前规则判为「{category}」"
                                f"→ {cur_dir or '未配置目录'}，未生效）")
                logstream.warn(
                    "pipeline",
                    f"[{channel}] 分享 {code} {inherit_note}；如需改判请在「记录查询 → 转存记录」点「按当前规则改判」")
            elif not category:
                inherit_note = f"沿用历史目录 {hist_dir}（当前规则未分类）"

        # 5. 分享码去重（按 account_id 隔离）
        row = db.query(
            "SELECT id, status, channel FROM transfers WHERE account_id=? AND share_code=?"
            " AND status IN ('queued','running','submitted') ORDER BY id LIMIT 1",
            (aid, code), one=True,
        )
        if row:
            err = (f"重复链接：已存在记录 #{row['id']}"
                   f"（{row['status']}，来源 @{row['channel'] or '-'}）")
            db.execute(
                "INSERT INTO transfers(account_id,kind,share_code,receive_code,share_url,title,channel,message_id,"
                "category,target_dir,status,error,bypass_filters,created_at)"
                " VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (aid, kind, code, link["receive_code"], link["share_url"], display_title,
                 channel, message_id, cat_i, target, "duplicate", err,
                 1 if bypass else 0, time.time()),
            )
            result["duplicates"] += 1
            logstream.info("pipeline", f"[{channel}] 跳过重复链接 {code}：{err}")
            continue

        # 5.2 质量策略：最低画质门槛 + 同订阅同集择优（默认关闭）。
        # 追更/补全任务不参与：它们按真实文件名增量比对，再判画质会误拦同一分享的新集
        skip_reason = ""
        wash_from = 0
        if quality_on and kind == "share" and not prev_done and not increment:
            if not quality.min_resolution_allowed(q_info, min_quality):
                skip_reason = (f"画质低于最低要求（识别为 {q_info['resolution']}，"
                               f"要求 ≥ {min_quality}）")
            elif q_sub_id and q_ep_key and q_info["score"] > 0:
                old = db.query(
                    "SELECT id, status, quality_score, quality_tag FROM transfers"
                    " WHERE account_id=? AND sub_id=? AND episode_key=? AND kind='share'"
                    " AND status IN ('queued','running','submitted','success')"
                    " AND quality_score>0 ORDER BY quality_score DESC, id DESC LIMIT 1",
                    (aid, q_sub_id, q_ep_key), one=True)
                if old:
                    old_tag = f"#{old['id']} {old['quality_tag'] or str(old['quality_score']) + ' 分'}"
                    if old["quality_score"] >= q_info["score"]:
                        skip_reason = f"已有同等或更高画质（{old_tag}），按订阅质量策略跳过"
                    elif old["status"] == "success" and wash_on:
                        wash_from = int(old["id"])
                    elif old["status"] == "success":
                        skip_reason = (f"已有较低画质版本（{old_tag}），"
                                       "可在设置开启「洗版升级」后自动升级")
                    elif old["status"] in ("queued", "running", "submitted"):
                        succ = db.query(
                            "SELECT id, quality_score, quality_tag FROM transfers"
                            " WHERE account_id=? AND sub_id=? AND episode_key=? AND kind='share'"
                            " AND status='success' AND quality_score>0"
                            " ORDER BY quality_score DESC, id DESC LIMIT 1",
                            (aid, q_sub_id, q_ep_key), one=True)
                        if not wash_on:
                            if old["status"] in ("running", "submitted"):
                                skip_reason = (f"已有在途较低画质版本（{old_tag}），"
                                               "可在设置开启「洗版升级」后自动升级")
                            elif succ:
                                succ_tag = f"#{succ['id']} {succ['quality_tag'] or str(succ['quality_score']) + ' 分'}"
                                skip_reason = (f"已有较低画质版本（{succ_tag}），"
                                               "可在设置开启「洗版升级」后自动升级")
                        elif succ and q_info["score"] > int(succ["quality_score"] or 0):
                            wash_from = int(succ["id"])
                        if not skip_reason and target and old["status"] == "queued":
                            db.execute(
                                "UPDATE transfers SET status='skipped', error=?"
                                " WHERE id=? AND status='queued'",
                                (f"已被更高画质资源替代（{q_info['tag'] or '新版'}，"
                                 f"来源 @{channel.lstrip('@')}）", old["id"]))
                            logstream.info("pipeline",
                                           f"[{channel}] 队列任务 #{old['id']} 被更高画质资源替代")

        flag = 0 if wash_from else (1 if (increment or prev_done) else 0)
        status = "skipped" if skip_reason else ("queued" if target else "skipped")
        skip_detail = skip_reason
        if not skip_detail and not target:
            if not cat_i:
                skip_detail = "未分类，且动作设为「跳过」"
            else:
                route_row = db.query(
                    "SELECT 1 FROM routes WHERE account_id=? AND category=?", (aid, cat_i), one=True)
                skip_detail = (f"分类「{cat_i}」未配置目录映射（已跳过）" if route_row is None
                               else f"「{cat_i}」的目录设为「跳过」")
        try:
            db.execute(
                "INSERT INTO transfers(account_id,kind,share_code,receive_code,share_url,title,channel,message_id,"
                "category,target_dir,status,error,bypass_filters,increment,priority,"
                "sub_id,episode_key,quality_score,quality_tag,wash,wash_from,inherit_note,created_at)"
                " VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (aid, kind, code, link["receive_code"], link["share_url"], display_title,
                 channel, message_id, cat_i, target, status, skip_detail,
                 1 if bypass else 0, flag, priority,
                 q_sub_id, q_ep_key if kind == "share" else "",
                 q_info["score"] if kind == "share" else 0,
                 q_info["tag"] if kind == "share" else "",
                 1 if wash_from else 0, wash_from, inherit_note, time.time()),
            )
        except sqlite3.IntegrityError:
            if not db.query(
                "SELECT 1 FROM transfers WHERE account_id=? AND share_code=? AND status IN"
                " ('queued','running','submitted') LIMIT 1", (aid, code), one=True):
                raise
            err = "重复链接：已存在同分享码的活动任务（并发入队被拦截）"
            db.execute(
                "INSERT INTO transfers(account_id,kind,share_code,receive_code,share_url,title,channel,message_id,"
                "category,target_dir,status,error,bypass_filters,created_at)"
                " VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (aid, kind, code, link["receive_code"], link["share_url"], display_title,
                 channel, message_id, cat_i, target, "duplicate", err,
                 1 if bypass else 0, time.time()),
            )
            result["duplicates"] += 1
            logstream.info("pipeline", f"[{channel}] 并发竞态：跳过重复链接 {code}（已并入队任务）")
            continue
        if status == "queued":
            result["queued"] += 1
            if not first_queued:
                first_queued = {"target": target, "category": cat_i, "wash_from": wash_from}
            label = "洗版升级" if wash_from else (
                "追更转存" if prev_done else ("补全转存" if increment else "入队转存"))
            suffix = "（将只转存目标目录里没有的新文件）" if flag else ""
            if wash_from:
                suffix = f"（洗版：成功后旧版 #{wash_from} 移入归档目录）"
            elif inherited and not force_target and not anchor_dir \
                    and str((prev_row or {}).get("target_dir") or ""):
                suffix += "（沿用历史目录）"
            logstream.info("pipeline",
                           f"[{channel}] {label}: {code} → {cat_i or '未分类'} → {target}{suffix}")
        else:
            result["skipped"] += 1
            logstream.info("pipeline", f"[{channel}] 跳过 {code}（{skip_detail or '无可用目标目录'}）")

    # 4.7 订阅进度：命中即更新「最近命中」；只有本次真实处理（入队/重复记录）才推进
    # 追更进度并推送通知，避免被跳过的内容把进度推到前面导致后续漏报
    if sub_hits:
        _record_sub_progress(sub_hits, display_title, text or "", channel,
                             processed=bool(result["queued"] or result["duplicates"]),
                             target=first_queued.get("target", ""),
                             category=first_queued.get("category", ""),
                             wash_from=int(first_queued.get("wash_from") or 0),
                             defer_disable=True)
        # 若命中的电影订阅遇到的是「历史已转存成功」的重复分享，直接在入队阶段同步自动停用
        if not result["queued"] and result["duplicates"]:
            for sub in sub_hits:
                if str(sub.get("kind") or "") != "movie":
                    continue
                if any(
                    db.query(
                        "SELECT 1 FROM transfers WHERE account_id=? AND share_code=? AND status='success' LIMIT 1",
                        (aid, lk["share_code"]), one=True)
                    for lk in links if lk.get("kind", "share") == "share"
                ):
                    subscribe.disable_movie_on_success(sub["id"], account_id=aid)

    # 统计口径：仅计入真实处理过的消息（入队或含链接的跳过），重复消息不重复计数
    if result["queued"] or result["links"]:
        db.execute("UPDATE channels SET msg_count=msg_count+1 WHERE account_id=? AND name=? COLLATE NOCASE", (aid, channel))
    return result


def _record_sub_progress(subs: list[dict], title: str, text: str,
                         channel: str, processed: bool,
                         target: str = "", category: str = "",
                         wash_from: int = 0, defer_disable: bool = False):
    """记录订阅追更进度；出现新的一集时推送一条「追剧更新」通知。

    一条消息可命中多个订阅（关键词/别名重叠），逐个记录进度，但只推送一次通知，
    避免同一集重复刷屏。进度记录失败只记警告，不影响转存主流程。
    通知附带命中的订阅关键词、目标目录与洗版信息，便于确认本次转存去向。
    """
    from ..core import episode
    season, ep, kind = episode.parse(title)
    if ep is None:
        season, ep, kind = episode.parse(text[:200])
    display = episode.canonical(season, ep, kind)
    new_subs = []
    for sub in subs:
        try:
            if not processed:
                subscribe.touch_match(sub, title)  # 命中但被跳过：只更新「最近命中」
                continue
            if subscribe.record_progress(sub, title, season, ep, kind,
                                         defer_disable=defer_disable):
                new_subs.append(sub)
                logstream.info(
                    "subscribe",
                    f"[{sub['keyword']}] 追剧更新：{(title or '')[:50]}"
                    f"{f'（{display}）' if display else ''}")
        except Exception as e:
            logstream.warn("subscribe", f"记录追剧进度失败（{sub.get('keyword')}）: {logstream.exc(e)}")
    if new_subs:
        try:
            from ..worker import jobs as _jobs
            first = new_subs[0]
            head_name = (title or first.get("keyword", ""))[:80]
            if display and display.lower() not in head_name.lower():
                head_name += f" → {display}"
            lines = ["🎬 追剧更新", head_name]
            ctx = []
            kws = [str(s.get("keyword") or "").strip() for s in new_subs if str(s.get("keyword") or "").strip()]
            if kws:
                ctx.append("订阅：" + "、".join(kws[:3]) + (" 等" if len(kws) > 3 else ""))
            if category:
                ctx.append(f"分类：{category}")
            ctx.append("@" + channel.lstrip("@"))
            lines.append(" · ".join(ctx))
            if target:
                lines.append(f"目标：{target}")
            if wash_from:
                lines.append(f"♻️ 洗版升级：旧版 #{wash_from} 成功后移入归档")
            _jobs.notify("\n".join(lines))
        except Exception as e:
            logstream.warn("subscribe", f"追剧更新通知发送失败: {logstream.exc(e)}")
