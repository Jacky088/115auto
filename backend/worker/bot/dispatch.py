"""TG Bot 指令分发、菜单交互与 Long Polling 主循环。"""
import asyncio

import httpx

from ... import database as db
from ...core import logstream
from .. import jobs
from .backup_flow import (
    _backup_allowed,
    _do_restore,
    _restore_allowed,
    _restore_guide,
    restore_upload_flow,
    send_backup_flow,
)
from .bind_flow import handle_bind_command
from .link_flow import (
    _bot_enqueue_links,
    _parse_link_header,
    _usage_add,
)
from .scrape_flow import _handle_scid_command, _handle_scrape_callback
from .state import _tg_proxy
from .sub_flow import (
    _backfill_candidates,
    _backfill_confirm,
    _backfill_execute,
    _handle_subpick,
    add_channel_flow,
    sub_search_flow,
)
from . import state
from .menu_flow import (  # noqa: F401
    _archive_status,
    _check_sender,
    _handle_callback,
    _handle_command,
    _menu_keyboard,
    _private_flow_allowed,
    _system_start,
    _system_stop,
    _tb,
    register_bot_menu,
)


async def bot_command_loop():
    """TG Bot long polling：处理远程指令。未配置 Token 时跳过。

    每轮 long polling 前重新读取 Token/Chat ID/代理：网页改了配置后，
    当前客户端会被主动关闭并按新配置重建（配置热更新）。

    可靠性：
    - TG long polling 服务端最长挂起 timeout 秒才返回，读超时（ReadTimeout）是
      正常现象（代理抖动/网络慢时尤其常见）：静默重试即可，不当异常刷屏，
      也不会重建客户端（连接复用，避免每 40 秒重启一轮）。
    - 「已启动」只在配置变化后的第一次连接时提示一次，异常恢复重连不重复刷屏。
    - 指令处理（含查 115 空间等同步网络调用）放线程池执行，不阻塞事件循环。
    """
    announced = None  # 已提示「已启动」的配置指纹 (token, chat_id, proxy)
    def _bot_cfg():
        return (
            str(db.get_setting("notify_token", "") or "").strip(),
            str(db.get_setting("notify_chat_id", "") or "").strip(),
            _tg_proxy(),
        )

    while True:
        try:
            token, chat_id, proxy = await asyncio.to_thread(_bot_cfg)
        except Exception as e:
            # DB 瞬时异常不能杀死主循环（否则 TG 远程指令静默失效且健康监控无感知）
            logstream.error("system", f"TG Bot 配置读取异常，30 秒后重试: {logstream.exc(e)}")
            await asyncio.sleep(30)
            continue
        if not token or not chat_id:
            announced = None
            await asyncio.sleep(30)
            continue
        try:
            # 读超时必须明显大于 TG 服务端挂起时长，正常 long polling 轮次不会触顶；
            # 剩余的偶发超时由下方 TimeoutException 分支静默处理
            timeout = httpx.Timeout(45.0, connect=15.0)
            async with httpx.AsyncClient(proxy=proxy, timeout=timeout) as client:
                fingerprint = (token, chat_id, proxy)
                if announced != fingerprint:
                    await register_bot_menu(client, token)  # 顺手把指令菜单注册到 TG
                    logstream.info("system", "TG Bot 远程指令已启动（/help 查看指令）")
                    announced = fingerprint
                while True:
                    # 配置变化 → 退出内层循环，用新配置重建客户端
                    cur_token, cur_chat, cur_proxy = await asyncio.to_thread(_bot_cfg)
                    if cur_token != token or cur_chat != chat_id or cur_proxy != proxy:
                        break
                    params = {"timeout": 25, "offset": state._last_update_id + 1,
                              "allowed_updates": '["message","callback_query"]'}
                    try:
                        resp = await client.get(
                            f"https://api.telegram.org/bot{token}/getUpdates", params=params)
                    except httpx.TimeoutException:
                        continue  # long polling 超时/网络抖动：正常现象，立即发起下一轮
                    if resp.status_code != 200:
                        await asyncio.sleep(10)
                        continue
                    try:
                        updates = resp.json().get("result", [])
                    except Exception:
                        await asyncio.sleep(5)
                        continue
                    for upd in updates:
                        state._last_update_id = max(state._last_update_id, upd["update_id"])

                        # ---- 菜单按钮点击（callback_query）：原位编辑菜单消息 ----
                        cq = upd.get("callback_query")
                        if cq:
                            if str(cq.get("message", {}).get("chat", {}).get("id", "")) != chat_id:
                                continue
                            sender_ok, sender_hint = await asyncio.to_thread(
                                _check_sender,
                                {"chat": cq.get("message", {}).get("chat", {}),
                                 "from": cq.get("from") or {}})
                            if not sender_ok:
                                try:
                                    await client.post(
                                        f"https://api.telegram.org/bot{token}/sendMessage",
                                        json={"chat_id": chat_id, "text": sender_hint})
                                except Exception:
                                    pass
                                continue
                            cb_raw = str(cq.get("data") or "")
                            if cb_raw.startswith(("m:", "sc")):
                                await _handle_scrape_callback(client, token, chat_id, cq)
                                continue
                            try:  # 先应答回调，去掉按钮上的加载动画
                                await client.post(
                                    f"https://api.telegram.org/bot{token}/answerCallbackQuery",
                                    json={"callback_query_id": cq.get("id")})
                            except Exception:
                                pass
                            # 订阅搜索点选：独立流程，回复新消息
                            if (cq.get("data") or "").startswith("subpick:"):
                                await _handle_subpick(client, token, chat_id, cq["data"])
                                continue
                            # 向前补全：候选点选 / 确认执行 / 取消
                            if (cq.get("data") or "").startswith("bfpick:"):
                                parts = (cq.get("data") or "").split(":")
                                try:
                                    tid = int(parts[1])
                                    ep_hint = int(parts[2]) if len(parts) > 2 else 0
                                except ValueError:
                                    tid, ep_hint = 0, 0
                                reply, kb = await asyncio.to_thread(
                                    _backfill_confirm, tid, ep_hint)
                                payload = {"chat_id": chat_id, "text": reply}
                                if kb:
                                    payload["reply_markup"] = kb
                                try:
                                    await client.post(
                                        f"https://api.telegram.org/bot{token}/sendMessage",
                                        json=payload)
                                except Exception:
                                    pass
                                continue
                            if (cq.get("data") or "") == "c:backup":
                                cb_chat = cq.get("message", {}).get("chat", {}) or {}
                                allowed, hint = _backup_allowed({"chat": cb_chat})
                                if not allowed:
                                    try:
                                        await client.post(
                                            f"https://api.telegram.org/bot{token}/sendMessage",
                                            json={"chat_id": chat_id, "text": hint})
                                    except Exception:
                                        pass
                                    continue
                                try:
                                    await send_backup_flow(client, token, chat_id)
                                except Exception as e:
                                    logstream.error("system", f"Bot 发送备份流程异常: {logstream.exc(e)}")
                                continue
                            if (cq.get("data") or "").startswith("bfgo:"):
                                parts = (cq.get("data") or "").split(":")
                                try:
                                    tid = int(parts[1])
                                    ep_hint = int(parts[2]) if len(parts) > 2 else 0
                                except ValueError:
                                    tid, ep_hint = 0, 0
                                reply = await _backfill_execute(tid, ep_hint)
                                try:
                                    await client.post(
                                        f"https://api.telegram.org/bot{token}/sendMessage",
                                        json={"chat_id": chat_id, "text": reply})
                                except Exception:
                                    pass
                                continue
                            if (cq.get("data") or "").startswith("bfcancel:"):
                                try:
                                    await client.post(
                                        f"https://api.telegram.org/bot{token}/sendMessage",
                                        json={"chat_id": chat_id, "text": "已取消"})
                                except Exception:
                                    pass
                                continue
                            # 归档确认：a:run 异步执行（可能耗时数分钟），a:cancel 原位改回执
                            if (cq.get("data") or "") == "a:cancel":
                                try:
                                    await client.post(
                                        f"https://api.telegram.org/bot{token}/editMessageText",
                                        json={"chat_id": chat_id,
                                              "message_id": cq.get("message", {}).get("message_id"),
                                              "text": "已取消归档"})
                                except Exception:
                                    pass
                                continue
                            if (cq.get("data") or "") == "a:run":
                                async def _bg_auto_move(msg_id):
                                    try:
                                        res = await jobs.execute_auto_move(trigger="manual")
                                        reply = "✅ 归档执行完成（详情见推送通知）" if res.get("ok") else (res.get("msg") or "归档发起失败")
                                    except Exception as e:
                                        reply = "❌ 归档执行失败，详情请查看网页日志或推送通知"
                                        logstream.error("auto_move", f"Bot 触发归档失败: {logstream.exc(e)}")
                                    try:
                                        async with httpx.AsyncClient(proxy=_tg_proxy(), timeout=15.0) as c2:
                                            await c2.post(
                                                f"https://api.telegram.org/bot{token}/editMessageText",
                                                json={"chat_id": chat_id, "message_id": msg_id, "text": reply})
                                    except Exception:
                                        pass

                                asyncio.create_task(_bg_auto_move(cq.get("message", {}).get("message_id")))
                                try:
                                    await client.post(
                                        f"https://api.telegram.org/bot{token}/editMessageText",
                                        json={"chat_id": chat_id,
                                              "message_id": cq.get("message", {}).get("message_id"),
                                              "text": "⏳ 已接收归档指令，正在后台排空队列并执行移动，完成后将更新结果…"})
                                except Exception:
                                    pass
                                continue
                            try:
                                reply, kb = await asyncio.to_thread(
                                    _handle_callback, cq.get("data") or "")
                            except Exception as e:
                                logstream.error("system", f"Bot 回调处理失败: {logstream.exc(e)}")
                                reply, kb = "操作失败：系统内部错误，请查看网页日志", {}
                            try:  # 原位编辑菜单消息（结果 + 刷新后的按钮）
                                payload = {"chat_id": chat_id,
                                           "message_id": cq.get("message", {}).get("message_id"),
                                           "text": reply}
                                if kb:
                                    payload["reply_markup"] = kb
                                await client.post(
                                    f"https://api.telegram.org/bot{token}/editMessageText",
                                    json=payload)
                            except Exception:
                                try:  # 消息未变化等编辑失败场景：退化为发新消息
                                    payload = {"chat_id": chat_id, "text": reply}
                                    if kb:
                                        payload["reply_markup"] = kb
                                    await client.post(
                                        f"https://api.telegram.org/bot{token}/sendMessage",
                                        json=payload)
                                except Exception:
                                    pass
                            continue

                        # ---- 文本指令 ----
                        msg = (upd.get("message")
                               or upd.get("channel_post")
                               or upd.get("edited_message") or {})
                        msg_chat = msg.get("chat", {}) or {}
                        msg_chat_id = str(msg_chat.get("id", ""))
                        msg_chat_type = str(msg_chat.get("type") or "")
                        text = (msg.get("text") or "").strip()
                        # 显式管理员绑定：/bind <绑定码> 仅接受私聊，可在任何私聊会话中完成
                        if text.lower().startswith("/bind"):
                            if msg_chat_type == "private" and msg_chat_id:
                                reply = await asyncio.to_thread(handle_bind_command, text, msg)
                                try:
                                    await client.post(
                                        f"https://api.telegram.org/bot{token}/sendMessage",
                                        json={"chat_id": msg_chat_id, "text": reply})
                                except Exception:
                                    pass
                                continue
                            if msg_chat_id == chat_id:
                                reply = "出于安全考虑，管理员绑定仅支持在与 Bot 的私聊中发送 /bind <绑定码>。"
                                try:
                                    await client.post(
                                        f"https://api.telegram.org/bot{token}/sendMessage",
                                        json={"chat_id": chat_id, "text": reply})
                                except Exception:
                                    pass
                                continue
                        if msg_chat_id != chat_id:
                            # 通知目标是群聊等其它会话时：仅允许私聊里的管理员本人（或尚未绑定时的
                            # 首次私聊绑定）完成必须私聊的流程，普通指令仍在目标会话使用。
                            if msg_chat_type != "private":
                                continue
                            sender_id = str((msg.get("from") or {}).get("id") or "")
                            if not sender_id:
                                continue
                            stored_admin = str(db.get_setting("tg_admin_id", "") or "")
                            stored_sender = stored_admin.split(":")[-1] if stored_admin else ""
                            if stored_sender and stored_sender != sender_id:
                                continue
                            if not stored_sender:
                                sender_ok, sender_hint = await asyncio.to_thread(_check_sender, msg)
                                reply = (
                                    ("✅ 已完成管理员绑定。\n"
                                     f"当前 Bot 目标会话为 {chat_id}，普通指令请在目标会话使用；\n"
                                     "备份导出（/backup）与恢复（发送备份文件后 /restore confirm）可在本私聊完成。")
                                    if sender_ok else sender_hint
                                )
                                try:
                                    await client.post(
                                        f"https://api.telegram.org/bot{token}/sendMessage",
                                        json={"chat_id": msg_chat_id, "text": reply})
                                except Exception:
                                    pass
                                continue
                            if not _private_flow_allowed(msg, text):
                                continue
                        reply_chat_id = msg_chat_id or chat_id
                        sender_ok, sender_hint = await asyncio.to_thread(_check_sender, msg)
                        if not sender_ok:
                            try:
                                await client.post(
                                    f"https://api.telegram.org/bot{token}/sendMessage",
                                    json={"chat_id": reply_chat_id, "text": sender_hint})
                            except Exception:
                                pass
                            continue  # 非绑定的管理员用户（群聊防成员滥用）
                        # ---- 备份文件恢复：直接发送/转发备份 JSON/GZ/ZIP 给 Bot ----
                        doc = msg.get("document")
                        if doc and (str(doc.get("mime_type") or "").endswith(("json", "gzip", "zip", "octet-stream"))
                                    or str(doc.get("file_name") or "").lower().endswith((".json", ".json.gz", ".gz", ".zip"))):
                            allowed, hint = _restore_allowed(msg)
                            if not allowed:
                                reply = hint
                            else:
                                try:
                                    reply = await restore_upload_flow(client, token, reply_chat_id, doc)
                                except Exception as e:
                                    logstream.error("system", f"Bot 备份文件处理失败: {logstream.exc(e)}")
                                    reply = "备份文件处理失败：请稍后重试或查看网页日志"
                            try:
                                await client.post(
                                    f"https://api.telegram.org/bot{token}/sendMessage",
                                    json={"chat_id": reply_chat_id, "text": reply})
                            except Exception:
                                pass
                            continue
                        if not text.startswith("/"):
                            # 管理员直接发送链接：必须带「转存 / 云下载」指令头。
                            # 缺指令头但含链接 → 回复格式说明；无链接且无指令头 → 静默
                            from ...core import extractor as _ext
                            if _ext.extract(text) or _parse_link_header(text)[0]:
                                try:
                                    reply = await asyncio.to_thread(
                                        _bot_enqueue_links, text, msg.get("message_id") or 0)
                                except Exception as e:
                                    logstream.error("transfer", f"Bot 链接入队处理异常: {logstream.exc(e)}")
                                    reply = "入队失败：系统内部错误，请稍后重试或查看网页日志"
                                try:
                                    await client.post(
                                        f"https://api.telegram.org/bot{token}/sendMessage",
                                        json={"chat_id": reply_chat_id, "text": reply})
                                except Exception:
                                    pass
                            continue
                        try:
                            if text.lower().startswith("/backup"):
                                allowed, hint = _backup_allowed(msg)
                                if not allowed:
                                    reply = hint
                                else:
                                    await send_backup_flow(client, token, reply_chat_id)
                                    continue
                            elif text.lower().startswith("/restore"):
                                allowed, hint = _restore_allowed(msg)
                                arg = text.split(None, 1)[1].strip().lower() \
                                    if len(text.split(None, 1)) > 1 else ""
                                if not allowed:
                                    reply = hint  # 群聊里禁止恢复（含 /restore confirm）
                                elif arg == "confirm":
                                    reply = await asyncio.to_thread(_do_restore, reply_chat_id)
                                else:
                                    reply = _restore_guide()
                            elif text.lower().startswith("/menu"):
                                reply = "🛠 快捷操作（点按钮执行，执行后菜单原位刷新）"
                                try:
                                    await client.post(
                                        f"https://api.telegram.org/bot{token}/sendMessage",
                                        json={"chat_id": reply_chat_id, "text": reply,
                                              "reply_markup": _menu_keyboard()})
                                except Exception:
                                    pass
                                continue
                            elif text.lower().startswith("/add"):
                                # /add 需要异步做频道可访问性校验，单独处理
                                reply = await add_channel_flow(text.split(None, 1)[1]) \
                                    if len(text.split(None, 1)) > 1 \
                                    else await asyncio.to_thread(_usage_add)
                            elif text.lower().startswith("/archive"):
                                parts_a = text.split()
                                if len(parts_a) > 1 and parts_a[1].lower() == "run":
                                    from ...pan115 import manager as _pan_mgr
                                    _aid = _pan_mgr.default_account_id()
                                    if not bool(db.get_account_setting(_aid, "auto_move_enabled", False)):
                                        reply = "当前工作区未开启自动归档分流，请先在网页「转存整理」开启后再使用 /archive run"
                                        try:
                                            await client.post(
                                                f"https://api.telegram.org/bot{token}/sendMessage",
                                                json={"chat_id": reply_chat_id, "text": reply})
                                        except Exception:
                                            pass
                                        continue
                                    reply = ("将立即排队执行归档：等待转存/云下载队列排空后自动移动。"
                                             "确认请点下方按钮")
                                    kb = {"inline_keyboard": [
                                        [{"text": "✅ 确认归档", "callback_data": "a:run"}],
                                        [{"text": "❌ 取消", "callback_data": "a:cancel"}]]}
                                    try:
                                        await client.post(
                                            f"https://api.telegram.org/bot{token}/sendMessage",
                                            json={"chat_id": reply_chat_id, "text": reply,
                                                  "reply_markup": kb})
                                    except Exception:
                                        pass
                                    continue
                                reply = await asyncio.to_thread(_handle_command, "/archive", reply_chat_id)
                            elif text.lower().startswith("/backfill"):
                                arg = text.split(None, 1)[1].strip() if len(text.split(None, 1)) > 1 else ""
                                reply, kb = await asyncio.to_thread(_backfill_candidates, arg)
                                try:
                                    payload = {"chat_id": reply_chat_id, "text": reply}
                                    if kb:
                                        payload["reply_markup"] = kb
                                    await client.post(
                                        f"https://api.telegram.org/bot{token}/sendMessage",
                                        json=payload)
                                except Exception:
                                    pass
                                continue
                            elif text.lower().startswith("/scid"):
                                reply = await asyncio.to_thread(_handle_scid_command, text)
                            elif text.lower().startswith("/sub"):
                                # /sub <片名>（非 del）：搜索订阅流程（异步 + 海报上传）
                                parts = text.split()
                                if len(parts) > 1 and parts[1].lower() != "del":
                                    await sub_search_flow(client, token, reply_chat_id,
                                                          " ".join(parts[1:])[:100])
                                    continue
                                reply = await asyncio.to_thread(_handle_command, text, reply_chat_id)
                            else:
                                reply = await asyncio.to_thread(_handle_command, text, reply_chat_id)
                        except Exception as e:
                            logstream.error("system", f"Bot 指令执行失败: {logstream.exc(e)}")
                            reply = "指令执行失败：系统内部错误，请查看网页日志"
                        try:
                            send_payload = {"chat_id": reply_chat_id, "text": reply}
                            if text.startswith("/stop") and "是否停止系统运行" in reply:
                                send_payload["reply_markup"] = {
                                    "inline_keyboard": [[{"text": "✅ 确认停止运行", "callback_data": "s:stopgo"}]]
                                }
                            await client.post(f"https://api.telegram.org/bot{token}/sendMessage",
                                              json=send_payload)
                        except Exception:
                            pass  # 回复发送失败不影响指令已执行，下轮继续
        except Exception as e:
            announced = None  # 连接层异常（代理断开等）：恢复后重新提示一次「已启动」
            logstream.warn("system", f"TG Bot 指令轮询异常: {logstream.exc(e)}")
            await asyncio.sleep(15)
        await asyncio.sleep(1)
