"""TG Bot 指令处理、菜单回调与系统开关（从 dispatch 拆分的菜单/指令子模块）。"""
import time

import httpx

from ... import database as db
from ...core import logstream
from .. import jobs
from .backup_flow import _restore_guide
from .link_flow import _submode_text, _usage_add
from .state import BOT_MENU_COMMANDS, HELP
from .sub_flow import _handle_sub


def _tb(b: float) -> str:
    """115 容量统一以 TB 显示（网盘容量均为 TB 级，GB 数字过长不易读）。"""
    return f"{b / (1 << 40):.1f}TB"


def _check_sender(msg: dict) -> tuple[bool, str]:
    """发送者鉴权：chat_id 匹配之外，还要求发送者是绑定的管理员用户。"""
    chat_id = str(msg.get("chat", {}).get("id", ""))
    sender = str((msg.get("from") or {}).get("id") or "")
    if not sender:
        logstream.warn("system", f"TG Bot 收到对话 {chat_id} 中无发送者信息的消息，已拒绝执行指令")
        return False, "无法识别发送者（频道自动转发等消息不支持 Bot 指令）"
    stored = str(db.get_setting("tg_admin_id", "") or "")
    stored_uid = stored.split(":")[-1] if stored else ""
    if not stored_uid:
        logstream.warn("system", f"TG Bot 收到用户 {sender}（会话 {chat_id}）的指令，"
                                 "但尚未绑定管理员，已拒绝（请先在网页「系统设置 → 通知与 Bot」生成绑定码后发送 /bind <绑定码>）")
        return False, ("该 Bot 尚未绑定管理员。为确保安全，请先在网页「系统设置 → 通知与 Bot」"
                       "生成一次性绑定码，然后在私聊中发送 /bind <绑定码> 完成绑定。")
    if stored_uid != sender:
        logstream.warn("system", f"TG Bot 收到非管理员用户 {sender} 的指令，已拒绝")
        return False, "仅绑定的管理员用户可使用 Bot 指令"
    return True, ""


def _private_flow_allowed(msg: dict, text: str) -> bool:
    """通知目标不是该私聊时，管理员私聊仅放行备份/恢复等必须私聊的流程。"""
    if str(msg.get("chat", {}).get("type") or "") != "private":
        return False
    if msg.get("document"):
        return True
    t = (text or "").strip().lower()
    return t.startswith("/backup") or t.startswith("/restore")


async def register_bot_menu(client: httpx.AsyncClient, token: str) -> None:
    """把指令清单注册到 Telegram（setMyCommands），失败不影响运行。"""
    try:
        r = await client.post(f"https://api.telegram.org/bot{token}/setMyCommands",
                              json={"commands": BOT_MENU_COMMANDS})
        if r.status_code == 200 and r.json().get("ok"):
            logstream.info("system", "TG Bot 指令菜单已注册（输入框左侧菜单按钮，或输入 / 时可见）")
        else:
            logstream.warn("system", f"TG Bot 菜单注册失败: {str(r.text)[:120]}")
    except Exception as e:
        logstream.warn("system", f"TG Bot 菜单注册异常: {logstream.exc(e)}")


def _archive_view() -> tuple[str, dict]:
    """/archive 交互视图：返回状态文本 + 动态按钮（立即归档 / 安全中断当前任务 / 返回菜单）。"""
    from ...core import transfer_gate
    from ...pan115 import manager as pan_mgr
    aid = pan_mgr.default_account_id()
    acc = db.get_account(aid)
    accs = db.list_accounts(enabled_only=False)
    acc_tag = f"（{acc['name']}）" if (acc and len(accs) > 1) else ""
    on = bool(db.get_account_setting(aid, "auto_move_enabled", False))
    gate = transfer_gate.get_exclusive_status(account_id=aid)
    busy = bool(gate.get("busy"))
    gate_line = f"{gate.get('mode_label', '任务')}执行中" if busy else "空闲"
    lines = [
        f"📦 自动归档{acc_tag}",
        f"功能：{'已开启' if on else '未开启'} · 门闸：{gate_line}",
    ]
    if on:
        lr = db.query("SELECT source_dir, last_run_at, last_moved_count FROM auto_move_rules"
                      " WHERE account_id=? AND last_run_at IS NOT NULL ORDER BY last_run_at DESC LIMIT 1",
                      (aid,), one=True)
        if lr:
            t = time.strftime("%m-%d %H:%M", time.localtime(lr["last_run_at"]))
            lines.append(f"上次：{t} · 移动 {lr['last_moved_count']} 个（{lr['source_dir']}）")
        else:
            lines.append("上次：尚未执行")
        nxt = jobs.compute_next_runs()
        if nxt:
            lines.append(f"下次：{nxt[0]}")
        if not transfer_gate.is_in_schedule_window():
            lines.append("当前处于防风控静默时段，触发将顺延")
    rows: list[list[dict]] = []
    if busy:
        rows.append([{"text": "⏹ 安全中断当前任务", "callback_data": "a:abort"}])
    elif on:
        rows.append([{"text": "▶️ 立即执行归档", "callback_data": "a:run"}])
    rows.append([{"text": "↩️ 返回菜单", "callback_data": "c:menu"}])
    if not on and not busy:
        lines.append("请先在网页「转存整理」开启后再执行")
    return "\n".join(lines), {"inline_keyboard": rows}


def _archive_status() -> str:
    """/archive：定时自动归档分流状态一览（默认工作区）。"""
    text, _ = _archive_view()
    return text


def _system_start() -> str:
    """/start：启动系统（复用网页的就绪校验与启动逻辑，行为完全一致）。"""
    from ...api.manage import system_start
    try:
        system_start()
    except Exception as e:
        detail = getattr(e, "detail", None)
        if detail:
            text = str(detail)
            if text.startswith("无法开始运行："):
                text = text[len("无法开始运行："):]
            return f"无法启动：{text}"
        logstream.error("system", f"Bot 指令启动系统失败: {logstream.exc(e)}")
        return "无法启动：系统内部错误，请查看网页日志"
    logstream.info("system", "▶ 已通过 TG 指令启动系统（/start）")
    return "▶ 系统已启动（监控与转存运行中）"


def _system_stop() -> str:
    """/stop：停止系统（与网页停止完全一致：配置与功能开关保留，定时调度暂停）。"""
    from ...api.manage import system_stop
    system_stop()
    logstream.warn("system", "⏹ 已通过 TG 指令停止系统（/stop）")
    return "⏹ 系统已停止（开关配置保留，在途任务已请求中止）。发送 /start 恢复"


def _menu_keyboard() -> dict:
    """快捷操作菜单：按钮随当前状态变化。"""
    return {"inline_keyboard": [
        [{"text": "📊 运行状态", "callback_data": "c:status"},
         {"text": "📦 自动归档", "callback_data": "c:archive"}],
        [{"text": "🕘 最近转存", "callback_data": "c:ls"},
         {"text": "❌ 失败记录", "callback_data": "c:ls fail"}],
        [{"text": "🔄 重试失败", "callback_data": "c:retry"},
         {"text": "▶ 启动系统" if str(db.get_setting("running", False)).lower() != "true"
                  else "⏹ 停止系统", "callback_data": "c:toggle_running"}],
        [{"text": "🎬 订阅列表", "callback_data": "c:sub"},
         {"text": "📺 频道模式", "callback_data": "c:submode"}],
        [{"text": "🗄 导出备份", "callback_data": "c:backup"},
         {"text": "♻️ 恢复备份", "callback_data": "c:restore"}],
        [{"text": "❓ 指令帮助", "callback_data": "c:help"}],
    ]}


def _format_status() -> str:
    from ...pan115 import manager as pan_mgr
    enabled_accs = db.list_accounts(enabled_only=True) or [{"id": pan_mgr.default_account_id(), "name": "默认账户"}]
    running = db.get_setting("running", False)
    paused = db.get_setting("paused", False)
    state_line = (
        "▶ 运行中" if running and not paused
        else "⏸ 已暂停" if paused
        else "⏹ 未启动（发送 /start 启动）"
    )
    if len(enabled_accs) <= 1:
        aid = int(enabled_accs[0]["id"])
        queued = db.query("SELECT count(*) c FROM transfers WHERE account_id=? AND status='queued'", (aid,), one=True)["c"]
        today_s = db.query("SELECT count(*) c FROM transfers WHERE account_id=? AND status='success' AND created_at>?",
                           (aid, time.time() - 86400), one=True)["c"]
        today_f = db.query("SELECT count(*) c FROM transfers WHERE account_id=? AND status IN ('failed','blocked')"
                           " AND created_at>?", (aid, time.time() - 86400), one=True)["c"]
        quota = db.quota_today(aid)
        limit = db.get_account_setting(aid, "daily_limit", 50)
        space_line = ""
        if db.get_account_setting(aid, "cookie_ok", None):
            try:
                from ...pan115 import client as pan
                with pan_mgr.account_scope(aid):
                    sp = pan.space_info()
                space_line = f"\n💾 空间：{_tb(sp['use'])}/{_tb(sp['total'])}（{sp['ratio']}%）· 余 {_tb(sp.get('free', 0))}"
            except Exception:
                pass
        return (
            f"📊 运行状态\n{state_line}\n"
            f"📥 队列：{queued} · 限额：{quota}/{limit}\n"
            f"近 24h：成功 {today_s}｜失败/拦截 {today_f}{space_line}"
        )

    lines = [f"📊 运行状态（{len(enabled_accs)} 个工作区）", state_line]
    for a in enabled_accs:
        aid = int(a["id"])
        queued = db.query("SELECT count(*) c FROM transfers WHERE account_id=? AND status='queued'", (aid,), one=True)["c"]
        quota = db.quota_today(aid)
        limit = db.get_account_setting(aid, "daily_limit", 50)
        sp_txt = ""
        if db.get_account_setting(aid, "cookie_ok", None):
            try:
                from ...pan115 import client as pan
                with pan_mgr.account_scope(aid):
                    sp = pan.space_info()
                sp_txt = f" · 余 {_tb(sp.get('free', 0))}({sp['ratio']}%)"
            except Exception:
                pass
        lines.append(f"• {a['name']}：队列 {queued} · 限额 {quota}/{limit}{sp_txt}")
    return "\n".join(lines)


def _format_ls(args: list[str]) -> str:
    from ...pan115 import manager as pan_mgr
    aid = pan_mgr.default_account_id()
    acc = db.get_account(aid)
    accs = db.list_accounts(enabled_only=False)
    acc_tag = f"（{acc['name']}）" if (acc and len(accs) > 1) else ""
    only_fail = bool(args and args[0].lower() in ("fail", "failed", "err"))
    if only_fail:
        rows = db.query(
            "SELECT title, status, error, created_at FROM transfers"
            " WHERE account_id=? AND status IN ('failed','blocked') ORDER BY id DESC LIMIT 5",
            (aid,),
        )
        if not rows:
            return f"暂无失败/拦截记录{acc_tag}"
        lines = [f"❌ 最近失败/拦截{acc_tag}"]
        for r in rows:
            title = (r["title"] or "-")[:34]
            reason = str(r["error"] or "未知原因").strip()[:60]
            mark = "⛔" if r["status"] == "blocked" else "❌"
            lines.append(f"{mark} {title}\n   ↳ {reason}")
        return "\n".join(lines)

    rows = db.query("SELECT title, status, kind, increment FROM transfers"
                    " WHERE account_id=? ORDER BY id DESC LIMIT 5", (aid,))
    if not rows:
        return f"暂无转存记录{acc_tag}"
    label = {"success": "✅", "failed": "❌", "blocked": "⛔", "queued": "⏳",
             "running": "🔄", "skipped": "⏭", "duplicate": "🔁", "submitted": "☁️"}
    lines = [f"🕘 最近转存{acc_tag}"]
    for r in rows:
        title = (r["title"] or "-")[:38]
        mark = label.get(r["status"], "·")
        kind_mark = "☁️" if r["kind"] == "offline" else ("🔁" if r["increment"] else "")
        lines.append(f"{mark} {kind_mark}{title}")
    return "\n".join(lines)


def _handle_command(text: str, chat_id: str) -> str:
    """执行指令，返回回复文本。"""
    parts = text.strip().split()
    cmd = parts[0].lower().split("@")[0]
    args = parts[1:]
    if cmd == "/status":
        return _format_status()
    if cmd == "/add":
        return _usage_add()
    if cmd == "/ls":
        return _format_ls(args)
    if cmd == "/quota":
        return "每日限额请在网页「系统设置」中调整（默认 50）"
    if cmd == "/sub":
        return _handle_sub(args)
    if cmd == "/archive":
        return _archive_status()
    if cmd == "/start":
        return _system_start()
    if cmd == "/stop":
        return "⚠️ 确认停止系统？点击下方按钮才会执行（配置保留，在途任务将请求中止）"
    if cmd == "/retry":
        from ...pan115 import manager as pan_mgr
        aid = pan_mgr.default_account_id()
        n = db.execute(
            "UPDATE transfers SET status='queued', attempts=0, error='', next_retry_at=NULL"
            " WHERE account_id=? AND status='failed'"
            " AND id=(SELECT MAX(id) FROM transfers t2"
            "         WHERE t2.account_id=? AND t2.share_code=transfers.share_code AND t2.status='failed')"
            " AND NOT EXISTS (SELECT 1 FROM transfers t3"
            "                 WHERE t3.account_id=? AND t3.share_code=transfers.share_code"
            "                 AND t3.status IN ('queued','running','submitted'))",
            (aid, aid, aid))
        logstream.info("transfer", f"已通过 TG 指令重新排队 {n} 个可重试的失败任务（/retry）", account_id=aid)
        return f"🔄 已重新排队 {n} 个失败任务" if n else "当前没有可重试的失败任务"
    if cmd == "/help":
        return HELP
    if cmd == "/menu":
        return "发送 /menu 打开快捷操作菜单"
    return f"未知指令 {cmd}\n\n{HELP}"


def _handle_callback(data: str) -> tuple[str, dict]:
    """处理菜单按钮点击，返回 (回复文本, 键盘)。动作执行后菜单会原位刷新。"""
    data = (data or "").strip()
    if data == "c:menu":
        return "🛠 快捷操作", _menu_keyboard()
    if data == "c:archive":
        return _archive_view()
    if data == "a:abort":
        from ...core import transfer_gate
        transfer_gate.request_cancel()
        logstream.warn("system", "⏹ 已通过 TG Bot 请求安全中断当前独占任务")
        return "⏹ 已发送安全中断信号，当前任务将在本步骤完成后停止并恢复转存", _menu_keyboard()
    if data == "c:toggle_running":
        running = str(db.get_setting("running", False)).lower() == "true"
        if not running:
            return _system_start(), _menu_keyboard()
        return ("⚠️ 确认停止系统？将暂停监听与转存，并请求中止在途任务（配置保留）", {
            "inline_keyboard": [
                [{"text": "⏹ 确认停止", "callback_data": "s:stopgo"}],
                [{"text": "❌ 取消", "callback_data": "c:status"}],
            ]
        })
    if data == "s:stopgo":
        return _system_stop(), _menu_keyboard()
    if data == "a:cancel":
        return "已取消归档", {}
    if data == "c:submode":
        return _submode_text(), _menu_keyboard()
    if data == "c:restore":
        return _restore_guide(), _menu_keyboard()
    if data.startswith("c:"):
        cmd = data[2:].split()[0] if data[2:].strip() else ""
        args = data[2:].split()[1:]
        if cmd in ("status", "ls", "sub", "retry", "help"):
            text = _handle_command(f"/{cmd} {' '.join(args)}".strip(), "")
            return text, (_menu_keyboard() if cmd != "help" else {})
    return "未知操作", _menu_keyboard()
