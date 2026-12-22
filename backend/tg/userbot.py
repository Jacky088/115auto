"""Telethon Userbot：用户账号实时监听频道。支持网页驱动登录（手机号→验证码→两步验证密码）。

登录状态机（供 API 调用，全部为 async，运行在主事件循环上）：
  await login_start(api_id, api_hash, phone) → 发送验证码
  await login_submit(code) → 若有两步验证则返回 needs_password
  await login_password(pwd) → 完成
登录态保存在 data/tg_session.session，重启后自动连接。

实现要点：
- 登录过程使用独立的临时 session（data/tg_login.session），成功后原子替换主 session，
  避免与正在运行的 userbot 争抢同一个 SQLite session 文件；
- 所有 Telethon 调用直接 await，不在线程池里另建事件循环；
- 接收循环（_pump）在主事件循环上用 asyncio.create_task 拉起。
"""
import asyncio
import re
import time
from pathlib import Path

from telethon import TelegramClient, events
from telethon.errors import SessionPasswordNeededError

from .. import config, database as db
from ..core import logstream, pipeline
from . import resolver

try:
    from telethon.errors import PhoneCodeExpiredError, SessionExpiredError
except Exception:  # pragma: no cover - 兼容不同 Telethon 版本
    class PhoneCodeExpiredError(Exception):
        pass

    class SessionExpiredError(Exception):
        pass

_lock = asyncio.Lock()
client: TelegramClient | None = None
_login_flow: dict = {}  # 网页登录中间状态
_bg_tasks: set[asyncio.Task] = set()
# 系统停机期间收到过消息的标记：恢复运行后触发一轮 catch_up 补漏（对齐轮询缺口回补）
_missed_while_stopped = False
_TG_IO_TIMEOUT = 25.0

_LOGIN_SESSION = config.TG_SESSION_FILE.parent / "tg_login"
_SESSION_SUFFIXES = (".session", ".session-journal")


def _track_task(coro, name: str) -> asyncio.Task:
    t = asyncio.create_task(coro, name=name)
    _bg_tasks.add(t)
    t.add_done_callback(_bg_tasks.discard)
    return t


def _secure_session_files(base: Path) -> None:
    for path in _session_files(base):
        if path.exists():
            config.secure_file(path)


def _session_files(base: Path) -> list[Path]:
    return [base.with_name(base.name + suffix) for suffix in _SESSION_SUFFIXES]


def _remove_session_files(base: Path):
    for path in _session_files(base):
        try:
            path.unlink(missing_ok=True)
        except Exception:
            pass


def _proxy_kw() -> dict:
    """把设置页的代理地址转成 Telethon 支持的 proxy 参数。

    python-socks 的 parse_proxy_url 返回 (type, host, port, username, password)，
    而 Telethon 需要 (proxy_type, addr, port, username, password, rdns) 或等价 dict；
    这里显式构造 dict，避免元组顺序错位（rdns 被误当成用户名）。
    """
    proxy = str(db.get_setting("proxy", "") or "").strip()
    if not proxy:
        return {}
    try:
        from python_socks import parse_proxy_url

        parsed = parse_proxy_url(proxy)
        proxy_type, host, port = parsed[0], parsed[1], parsed[2]
        username = parsed[3] if len(parsed) > 3 else None
        password = parsed[4] if len(parsed) > 4 else None
        return {"proxy": {
            "proxy_type": proxy_type,
            "addr": host,
            "port": int(port),
            "username": username or None,
            "password": password or None,
            "rdns": True,
        }}
    except Exception:
        # 日志不回显代理串（可能内嵌 user:password@host）
        logstream.warn("userbot", "代理配置无效，本次将直连（请检查设置页的代理地址）")
        return {}


def _make(api_id: int, api_hash: str, session_path: Path | None = None) -> TelegramClient:
    return TelegramClient(
        str(session_path or config.TG_SESSION_FILE), int(api_id), str(api_hash), **_proxy_kw())


async def status() -> dict:
    await _expire_stale_flow()
    connected = False
    if client is not None:
        try:
            connected = bool(client.is_connected()) and bool(await client.is_user_authorized())
        except Exception:
            connected = False
    api_id = await asyncio.to_thread(db.get_setting, "tg_api_id")
    api_hash = await asyncio.to_thread(db.get_setting, "tg_api_hash")
    ok = await asyncio.to_thread(db.get_setting, "userbot_ok", None)
    return {
        "configured": bool(api_id and api_hash),
        "connected": connected,
        "login_pending": bool(_login_flow.get("pending")),
        "ok": ok,
    }


async def test() -> dict:
    """一键自检：连接 + 授权 + 逐个验证 Userbot 频道是否可访问（能解析到频道实体）。

    返回 {ok, me, channels: [{name, ok, title, err}], latency_ms, tested_at, err}；未连接时 ok=False。
    """
    t0 = time.monotonic()
    now_ts = time.time()
    if client is None:
        return {"ok": False, "err": "Userbot 未登录，请先完成登录", "tested_at": now_ts}
    try:
        if not (client.is_connected() and await client.is_user_authorized()):
            return {"ok": False, "err": "Userbot 已断开或登录失效，请重新登录", "tested_at": now_ts}
    except Exception as e:
        logstream.warn("userbot", f"Userbot 连接检查异常: {logstream.exc(e)}")
        return {"ok": False, "err": "连接 Telegram 失败，请检查网络或 TG 代理后重试", "tested_at": now_ts}
    try:
        me = await client.get_me()
    except Exception as e:
        logstream.warn("userbot", f"获取 Userbot 账号信息异常: {logstream.exc(e)}")
        return {"ok": False, "err": "获取 Telegram 账号信息失败，请检查网络或 TG 代理后重试", "tested_at": now_ts}
    who = getattr(me, "username", None) or getattr(me, "first_name", "") or ""

    rows = [dict(r) for r in await asyncio.to_thread(
        db.query,
        "SELECT DISTINCT c.name FROM channels c JOIN accounts a ON a.id=c.account_id"
        " WHERE c.type='userbot' AND c.enabled=1 AND a.enabled=1",
    )]
    channels: list[dict] = []
    ok_all = True
    if rows:
        # 预热对话缓存，提高 get_entity 对已加入频道的识别率
        try:
            await client.get_dialogs(limit=200)
        except Exception:
            pass
    for r in rows:
        name = str(r["name"] or "").strip()
        title, err = "", ""
        try:
            entity = await client.get_entity(_entity_ref(name))
            title = getattr(entity, "title", "") or name
        except Exception as e:
            ok_all = False
            logstream.warn("userbot", f"Userbot 频道不可访问 @{name}: {logstream.exc(e)}")
            err = "无法访问该频道（账号未加入该频道，或用户名/ID 填错？）"
        channels.append({"name": name, "ok": not err, "title": title, "err": err})
    latency = round((time.monotonic() - t0) * 1000)
    return {"ok": ok_all, "me": who, "channels": channels, "latency_ms": latency, "tested_at": now_ts}


async def check_channel(name: str) -> dict:
    """添加频道前的可访问性校验：账号能解析到该频道实体才算通过。

    返回 {ok, title, err}。未登录时直接失败，避免添加一个永远收不到消息的 Userbot 频道。
    """
    if client is None:
        return {"ok": False, "title": "", "err": "Userbot 未登录，请先在「账号管理」完成登录"}
    try:
        if not (client.is_connected() and await client.is_user_authorized()):
            return {"ok": False, "title": "", "err": "Userbot 已断开或登录失效，请重新登录"}
    except Exception as e:
        logstream.warn("userbot", f"Userbot 连接检查异常: {logstream.exc(e)}")
        return {"ok": False, "title": "", "err": "连接 Telegram 失败，请检查网络或 TG 代理后重试"}
    try:
        entity = await client.get_entity(_entity_ref(name))
    except Exception as e:
        logstream.warn("userbot", f"Userbot 频道不可访问 @{name}: {logstream.exc(e)}")
        return {"ok": False, "title": "",
                "err": "无法访问该频道（账号未加入该频道，或用户名/ID 填错？）"}
    return {"ok": True, "title": getattr(entity, "title", "") or name, "err": ""}


def _entity_ref(name: str):
    """频道名 → Telethon 实体引用：数字 ID 用 PeerChannel，其余按 username 处理。"""
    s = name.strip().lstrip("@")
    if re.fullmatch(r"-100\d+", s):
        from telethon.tl.types import PeerChannel
        return PeerChannel(int(s[4:]))
    if re.fullmatch(r"-?\d{8,}", s):
        from telethon.tl.types import PeerChannel
        return PeerChannel(int(s.lstrip("-")))
    return s


async def _cleanup_flow():
    """放弃当前登录流程：断开临时客户端并清理临时 session。"""
    flow = _login_flow
    c = flow.get("client")
    if c is not None:
        try:
            await c.disconnect()
        except Exception:
            pass
    _login_flow.clear()
    _remove_session_files(_LOGIN_SESSION)


async def _expire_stale_flow():
    """废弃的登录流程超时回收：发起验证码后 10 分钟未完成，自动清理临时连接与 session。"""
    flow = _login_flow
    if flow.get("pending") and time.time() - float(flow.get("created_at") or 0) > 600:
        logstream.warn("userbot", "登录流程超过 10 分钟未完成，已自动清理临时会话（可重新发起登录）")
        await _cleanup_flow()


async def login_start(api_id: int, api_hash: str, phone: str) -> dict:
    """发送登录验证码（在临时 session 中完成，成功后替换主 session）。"""
    async with _lock:
        await _cleanup_flow()
        c = _make(api_id, api_hash, _LOGIN_SESSION)
        try:
            await asyncio.wait_for(c.connect(), timeout=_TG_IO_TIMEOUT)
            _secure_session_files(_LOGIN_SESSION)
            sent = await asyncio.wait_for(c.send_code_request(phone), timeout=_TG_IO_TIMEOUT)
            _secure_session_files(_LOGIN_SESSION)
        except Exception:
            try:
                await c.disconnect()
            except Exception:
                pass
            _remove_session_files(_LOGIN_SESSION)
            raise
        _login_flow.update({
            "pending": True,
            "client": c,
            "phone": phone,
            "phone_code_hash": sent.phone_code_hash,
            "api_id": int(api_id),
            "api_hash": api_hash,
            "created_at": time.time(),
        })
        return {"sent": True}


async def cancel_login() -> dict:
    """显式取消进行中的 Userbot 登录并清理临时会话文件。"""
    async with _lock:
        await _cleanup_flow()
    return {"ok": True}


async def logout() -> dict:
    """退出并清除全局 Userbot 会话与保存的凭据。"""
    global client
    async with _lock:
        await _cleanup_flow()
        old = client
        client = None
        await _cancel_bg_tasks()
        if old is not None:
            try:
                if old.is_connected():
                    await asyncio.wait_for(old.log_out(), timeout=_TG_IO_TIMEOUT)
            except Exception:
                pass
            try:
                await old.disconnect()
            except Exception:
                pass
        _remove_session_files(config.TG_SESSION_FILE)
        await asyncio.to_thread(db.set_setting, "userbot_ok", False)
        await asyncio.to_thread(db.set_setting, "tg_api_id", "")
        await asyncio.to_thread(db.set_setting, "tg_api_hash", "")
        await asyncio.to_thread(db.set_setting, "tg_phone", "")
    logstream.info("userbot", "Userbot 已退出登录并清理会话")
    return {"ok": True}


async def login_submit(code: str) -> dict:
    async with _lock:
        await _expire_stale_flow()
        flow = _login_flow
        if not flow.get("pending"):
            raise RuntimeError("没有进行中的登录，请先发送验证码")
        if flow.get("needs_password"):
            raise RuntimeError("当前等待两步验证密码，请直接输入两步验证密码")
        # 验证码错误次数上限：防止会话内无限暴力尝试（TG 侧也有错误次数限制，超限会封 session）
        tries = int(flow.get("code_tries", 0))
        if tries >= 5:
            await _cleanup_flow()
            raise RuntimeError("验证码错误次数过多，登录流程已取消，请重新发送验证码")
        c: TelegramClient = flow["client"]
        try:
            await asyncio.wait_for(
                c.sign_in(phone=flow["phone"], code=code, phone_code_hash=flow["phone_code_hash"]),
                timeout=_TG_IO_TIMEOUT,
            )
        except SessionPasswordNeededError:
            flow["needs_password"] = True
            return {"needs_password": True}
        except (PhoneCodeExpiredError, SessionExpiredError):
            await _cleanup_flow()
            raise RuntimeError("验证码已失效，请重新发送验证码")
        except Exception as e:
            err_name = type(e).__name__
            if err_name in ("PhoneCodeInvalidError", "PhoneCodeEmptyError"):
                flow["code_tries"] = tries + 1
            raise
        try:
            await _finish_login(c, flow)
        except Exception:
            # 收尾阶段失败（如网络中断导致新 session 校验失败）：清理流程，让用户重新发起登录
            await _cleanup_flow()
            raise
        return {"ok": True}


async def login_password(pwd: str) -> dict:
    async with _lock:
        await _expire_stale_flow()
        flow = _login_flow
        if not flow.get("needs_password"):
            raise RuntimeError("当前不需要两步验证密码")
        tries = int(flow.get("pwd_tries", 0))
        if tries >= 5:
            await _cleanup_flow()
            raise RuntimeError("两步验证密码错误次数过多，登录流程已取消，请重新发送验证码")
        c: TelegramClient = flow["client"]
        try:
            await asyncio.wait_for(c.sign_in(password=pwd), timeout=_TG_IO_TIMEOUT)
        except Exception as e:
            if type(e).__name__ in ("PasswordHashInvalidError",):
                flow["pwd_tries"] = tries + 1
            raise
        try:
            await _finish_login(c, flow)
        except Exception:
            await _cleanup_flow()
            raise
        return {"ok": True}


async def _finish_login(c: TelegramClient, flow: dict):
    """登录成功：先备份旧 session，用临时 session 替换主 session 并校验授权后才写 DB 凭据；失败自动回滚。"""
    global client
    me = await asyncio.wait_for(c.get_me(), timeout=_TG_IO_TIMEOUT)
    await c.disconnect()
    _secure_session_files(_LOGIN_SESSION)

    # 断开旧客户端与后台任务，确保主 session 文件可安全替换
    old = client
    client = None
    await _cancel_bg_tasks()
    if old is not None:
        try:
            await old.disconnect()
        except Exception:
            pass

    backups: list[tuple[Path, Path]] = []
    dst_paths = _session_files(config.TG_SESSION_FILE)
    for dst in dst_paths:
        if dst.exists():
            bak = dst.with_name(dst.name + ".bak")
            try:
                bak.unlink(missing_ok=True)
                dst.replace(bak)
                backups.append((bak, dst))
            except OSError:
                pass

    c2: TelegramClient | None = None
    try:
        for suffix in _SESSION_SUFFIXES:
            src = _LOGIN_SESSION.with_name(_LOGIN_SESSION.name + suffix)
            dst = config.TG_SESSION_FILE.with_name(config.TG_SESSION_FILE.name + suffix)
            if src.exists():
                dst.parent.mkdir(parents=True, exist_ok=True)
                config.secure_file(src)
                src.replace(dst)
                config.secure_file(dst)

        # 用新的主 session 重新连接并校验，确认登录态真正可用后再写入 DB 凭据
        c2 = _make(int(flow["api_id"]), flow["api_hash"])
        await asyncio.wait_for(c2.connect(), timeout=_TG_IO_TIMEOUT)
        if not await asyncio.wait_for(c2.is_user_authorized(), timeout=_TG_IO_TIMEOUT):
            raise RuntimeError("登录状态校验失败，请重新发起登录")
    except Exception:
        if c2 is not None:
            try:
                await c2.disconnect()
            except Exception:
                pass
        _remove_session_files(config.TG_SESSION_FILE)
        for bak, dst in backups:
            try:
                if bak.exists():
                    bak.replace(dst)
                    config.secure_file(dst)
            except OSError:
                pass
        await asyncio.to_thread(db.set_setting, "userbot_ok", False)
        raise

    for bak, _ in backups:
        try:
            bak.unlink(missing_ok=True)
        except OSError:
            pass

    await asyncio.to_thread(db.set_setting, "tg_api_id", int(flow["api_id"]))
    await asyncio.to_thread(db.set_setting, "tg_api_hash", flow["api_hash"])
    await asyncio.to_thread(db.set_setting, "tg_phone", flow["phone"])
    client = c2
    await asyncio.to_thread(db.set_setting, "userbot_ok", True)
    _login_flow.clear()
    _remove_session_files(_LOGIN_SESSION)
    _register_handlers(c2)
    _track_task(_pump(c2), name="userbot-pump")
    _track_task(catch_up(c2), name="userbot-catchup")
    logstream.info("userbot",
                   f"Userbot 登录成功: {getattr(me, 'username', None) or getattr(me, 'first_name', '')}")


async def _pump(c: TelegramClient):
    try:
        await c.run_until_disconnected()
    except asyncio.CancelledError:
        raise
    except Exception as e:
        logstream.error("userbot", f"接收循环退出: {logstream.exc(e)}")
    else:
        logstream.warn("userbot", "Userbot 连接已断开")
    # 只有当前客户端退出才处理：重新登录时旧客户端断开不应覆盖新登录状态
    if client is not c:
        return
    # 自动重连：用现有 session 尝试恢复（最多 5 次、间隔递增），期间不动登录状态；
    # 全部失败才标记失效（需要人工到「账号管理」重新登录）
    for attempt in range(1, 6):
        wait = min(60, 5 * attempt)
        logstream.info("userbot", f"Userbot 断线，{wait} 秒后尝试自动重连（第 {attempt}/5 次）")
        await asyncio.sleep(wait)
        if client is not c:
            return  # 等待期间发生了重新登录
        try:
            await c.connect()
            if await c.is_user_authorized():
                logstream.info("userbot", "Userbot 自动重连成功")
                await asyncio.to_thread(db.set_setting, "userbot_ok", True)
                _track_task(catch_up(c), name="userbot-catchup")
                _track_task(_pump(c), name="userbot-pump")
                return
            await c.disconnect()
        except Exception as e:
            logstream.warn("userbot", f"自动重连第 {attempt} 次失败: {logstream.exc(e)}")
    await asyncio.to_thread(db.set_setting, "userbot_ok", False)
    logstream.warn("userbot", "Userbot 自动重连失败，请到「账号管理」重新登录")


def _norm_id(value) -> str:
    s = str(value or "").strip().lstrip("@").lower()
    if s.startswith("-100"):
        return s[4:]
    if s.startswith("-"):
        return s[1:]
    return s


def _row_matches_chat(row: dict, chat) -> bool:
    """判断一条频道配置行是否与传入的 Telegram chat（username 或数字 ID）匹配。"""
    name = str(row.get("name") or "").strip().lstrip("@")
    if not name:
        return False
    username = (getattr(chat, "username", None) or "").strip().lstrip("@").lower()
    if username and name.lower() == username:
        return True
    chat_id = _norm_id(getattr(chat, "id", ""))
    return bool(chat_id and _norm_id(name) == chat_id)


def _match_channel(rows, chat) -> str | None:
    """按 username 或数字 id 匹配已配置的 userbot 频道，返回配置里的频道名。"""
    for r in rows:
        if _row_matches_chat(r, chat):
            return str(r.get("name") or "").strip().lstrip("@")
    return None


def _register_handlers(c: TelegramClient):
    if getattr(c, "_autosave_handlers", False):
        return

    @c.on(events.NewMessage())
    async def on_new_message(event):
        try:
            # 与网页轮询对齐：系统未启动时待机不采集入库（否则停机期间任务表/
            # messages 表持续增长）。停机期间漏掉的消息由恢复后的补漏兜底。
            global _missed_while_stopped
            if not await asyncio.to_thread(db.get_setting, "running", False):
                _missed_while_stopped = True
                return
            if _missed_while_stopped:
                _missed_while_stopped = False
                # 从停机恢复：补漏一轮（对齐轮询的缺口回补）。catch_up 依据 messages
                # 表已处理集合去重，只补停机期间真正漏掉的消息
                _track_task(catch_up(c), name="userbot-catchup")
            chat = await event.get_chat()
            watched_rows = [dict(r) for r in await asyncio.to_thread(
                db.query,
                "SELECT c.account_id, c.name FROM channels c JOIN accounts a ON a.id=c.account_id"
                " WHERE c.type='userbot' AND c.enabled=1 AND a.enabled=1",
            )]
            name = _match_channel(watched_rows, chat)
            if name is None:
                return
            target_aids = [
                int(r.get("account_id") or 1)
                for r in watched_rows
                if _row_matches_chat(r, chat)
            ]
            if not target_aids:
                target_aids = [1]
            text = event.message.message or ""
            buttons = []
            rows = event.message.buttons
            if rows is None:
                try:
                    rows = await event.get_buttons()
                except Exception:
                    rows = []
            for row in (rows or []):
                for b in row:
                    if getattr(b, "url", None):
                        buttons.append(b.url)
            if text or buttons:
                full_text = await resolver.resolve_message(text, buttons)
                if full_text:
                    for aid in target_aids:
                        await asyncio.to_thread(
                            pipeline.process_message, name or "unknown", event.message.id, full_text, account_id=aid)
        except Exception as e:
            logstream.error("userbot", f"消息处理失败: {logstream.exc(e)}")

    c._autosave_handlers = True


async def catch_up(c: TelegramClient):
    """断线/重启期间漏掉的消息补偿：逐个已启用的 Userbot 频道回溯最近 100 条。

    依赖 messages 表（主键 channel+message_id）天然去重，已处理过的不会重复入队；
    补偿在连接建立后立即执行，事件流继续实时收新消息，两边互不冲突。
    """
    global _missed_while_stopped
    try:
        if not await asyncio.to_thread(db.get_setting, "running", False):
            _missed_while_stopped = True
            return
        watched = [dict(r) for r in await asyncio.to_thread(
            db.query,
            "SELECT c.account_id, c.name FROM channels c JOIN accounts a ON a.id=c.account_id"
            " WHERE c.type='userbot' AND c.enabled=1 AND a.enabled=1",
        )]
        if not watched:
            return
        for r in watched:
            aid = int(r.get("account_id") or 1)
            name = str(r["name"] or "").strip().lstrip("@")
            try:
                entity = await c.get_entity(_entity_ref(name))
            except Exception as e:
                logstream.warn("userbot", f"[{name}] 补漏跳过（频道实体不可访问）: {type(e).__name__}")
                continue
            try:
                msgs = await c.get_messages(entity, limit=100)
            except Exception as e:
                logstream.warn("userbot", f"[{name}] 补漏拉取失败（下一轮不再自动重试）: {type(e).__name__}: {str(e)[:120]}")
                continue
            # 先查已处理集合再决定是否 resolve：重连/重启风暴时避免对同一批消息
            # 重复发起第三方按钮页抓取（resolver 出站请求放大）
            id_floor = min((m.id for m in msgs if m and m.id > 0), default=0)
            known_ids: set[int] = set()
            if id_floor:
                known_rows = await asyncio.to_thread(
                    db.query,
                    "SELECT message_id FROM messages WHERE account_id=? AND channel=? AND message_id>=?",
                    (aid, name, id_floor))
                known_ids = {int(r["message_id"]) for r in known_rows}
            fresh = 0
            for m in reversed(msgs):  # 从旧到新处理，与频道推送顺序一致
                if not m or m.id <= 0:
                    continue
                if m.id in known_ids:
                    continue
                text = m.message or ""
                buttons = [b.url for row in (m.buttons or [])
                           for b in row if getattr(b, "url", None)]
                if text or buttons:
                    try:
                        full_text = await resolver.resolve_message(text, buttons)
                        if full_text:
                            await asyncio.to_thread(pipeline.process_message, name, m.id, full_text, account_id=aid)
                            fresh += 1
                    except Exception as e:
                        logstream.error("userbot", f"[{name}] 补漏消息 {m.id} 处理失败: {logstream.exc(e)}")
            if fresh:
                logstream.info("userbot", f"[{name}] 断线补漏完成，补处理 {fresh} 条消息")
    except Exception as e:
        logstream.error("userbot", f"断线补漏异常: {logstream.exc(e)}")


async def _cancel_bg_tasks() -> None:
    cur = asyncio.current_task()
    tasks = [t for t in list(_bg_tasks) if t is not cur and not t.done()]
    for t in tasks:
        t.cancel()
    if tasks:
        await asyncio.gather(*tasks, return_exceptions=True)


async def disconnect_for_restore():
    """恢复备份/迁移包前先断开当前 Userbot 连接并取消后台任务，确保 session 文件可安全替换。"""
    global client
    async with _lock:
        old = client
        client = None
        await _cancel_bg_tasks()
        if old is not None:
            try:
                await old.disconnect()
            except Exception:
                pass


async def reconnect_with_current_proxy() -> None:
    """代理配置变更后按新代理重建 Userbot 客户端连接。"""
    await disconnect_for_restore()
    mode = await asyncio.to_thread(db.get_setting, "tg_mode", "polling")
    if mode in ("userbot", "both"):
        await start_if_configured()


async def start_if_configured():
    """应用启动时：若已配置且 session 存在，自动连接。"""
    global client
    api_id = await asyncio.to_thread(db.get_setting, "tg_api_id")
    api_hash = await asyncio.to_thread(db.get_setting, "tg_api_hash")
    if not (api_id and api_hash):
        return
    async with _lock:
        if client is not None:
            return
        c: TelegramClient | None = None
        try:
            c = _make(int(api_id), api_hash)
            await asyncio.wait_for(c.connect(), timeout=_TG_IO_TIMEOUT)
            if await asyncio.wait_for(c.is_user_authorized(), timeout=_TG_IO_TIMEOUT):
                client = c
                await asyncio.to_thread(db.set_setting, "userbot_ok", True)
                _register_handlers(c)
                _track_task(_pump(c), name="userbot-pump")
                _track_task(catch_up(c), name="userbot-catchup")
                logstream.info("userbot", "Userbot 已自动连接")
            else:
                await c.disconnect()
                await asyncio.to_thread(db.set_setting, "userbot_ok", False)
                logstream.warn("userbot", "已配置但登录已失效，请到网页「账号管理」重新登录")
        except Exception as e:
            if c is not None:
                try:
                    await c.disconnect()
                except Exception:
                    pass
            await asyncio.to_thread(db.set_setting, "userbot_ok", False)
            logstream.error("userbot", f"自动连接失败: {logstream.exc(e)}")
