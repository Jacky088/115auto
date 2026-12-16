"""TG Bot 管理员显式绑定：一次性绑定码生成/校验与私聊 /bind 指令。"""
import secrets
import threading
import time

from ... import database as db
from ...core import logstream

BIND_TTL = 600  # 绑定码 10 分钟内有效
_BIND_CODE = ""  # 内存一次性绑定码：重启即失效，不写入数据库/备份
_BIND_EXPIRES = 0.0
_BIND_LOCK = threading.Lock()


def create_bind_code() -> tuple[str, int]:
    """生成一次性管理员绑定码（网页设置页调用），返回 (code, 有效秒数)。"""
    global _BIND_CODE, _BIND_EXPIRES
    code = secrets.token_urlsafe(9)
    expires = time.time() + BIND_TTL
    with _BIND_LOCK:
        _BIND_CODE = code
        _BIND_EXPIRES = expires
    return code, int(BIND_TTL)


def clear_bind_code() -> None:
    """清除当前绑定码（测试/重新生成用）。"""
    global _BIND_CODE, _BIND_EXPIRES
    with _BIND_LOCK:
        _BIND_CODE = ""
        _BIND_EXPIRES = 0.0


def handle_bind_command(text: str, msg: dict) -> str:
    """私聊 /bind <绑定码>：校验一次性绑定码并绑定管理员 TG 用户。"""
    chat = msg.get("chat") or {}
    sender = str((msg.get("from") or {}).get("id") or "")
    chat_id = str(chat.get("id") or "")
    if str(chat.get("type") or "") != "private" or not sender or not chat_id:
        return "出于安全考虑，管理员绑定仅支持在与 Bot 的私聊中使用 /bind <绑定码>。"
    parts = (text or "").strip().split()
    code = parts[1].strip() if len(parts) > 1 else ""
    if not code:
        return ("用法：/bind <绑定码>\n"
                "请到网页「系统设置 → 消息通知 → 管理员绑定」生成一次性绑定码（10 分钟内有效）。")
    with _BIND_LOCK:
        stored_code = _BIND_CODE
        expires = _BIND_EXPIRES
    if not stored_code or expires < time.time():
        return "绑定码不存在或已过期，请在网页重新生成后再试"
    if not secrets.compare_digest(stored_code, code):
        logstream.warn("system", f"TG Bot 管理员绑定失败：用户 {sender} 提供了错误的绑定码")
        return "绑定码不正确，请核对网页显示的绑定码（注意区分大小写）"
    db.set_setting("tg_admin_id", f"{chat_id}:{sender}")
    clear_bind_code()
    logstream.warn("system", f"TG Bot 已通过绑定码绑定管理员用户 {sender}（私聊 {chat_id}；"
                             "如非本人操作，请立即到网页改绑或停止使用该 Bot）")
    return ("✅ 管理员绑定成功。\n"
            f"当前绑定：私聊 {chat_id} / 用户 {sender}\n"
            "普通指令请在已配置的目标会话使用；备份导出与恢复仅支持在本私聊完成。")
