"""WebSocket 实时日志流：/ws/logs

鉴权两条通道：
1. Sec-WebSocket-Protocol: `bearer,<token>` 子协议（老前端兼容；避免 JWT 出现在
   URL 查询串里——uvicorn 访问日志/中间代理会原样记录完整 URL）；
2. 登录态 HttpOnly Cookie（sa_auth）：浏览器 WebSocket 握手天然携带同源 Cookie，
   前端无需再保存 token。
"""
import asyncio
import logging
import threading
from urllib.parse import urlparse

from fastapi import APIRouter, WebSocket, WebSocketDisconnect

from .. import auth
from ..core import logstream

router = APIRouter()
_ws_lock = threading.Lock()
_active_ws: set[tuple[WebSocket, asyncio.AbstractEventLoop]] = set()
_closing_tasks: set[asyncio.Task] = set()
_MAX_ACTIVE_WS = 20
_RECHECK_INTERVAL_SEC = 5.0
_std_log = logging.getLogger("autosave.ws")


async def _close_one(ws: WebSocket) -> None:
    try:
        await ws.close(code=4001)
    except Exception:
        pass


def _spawn_close(ws: WebSocket) -> None:
    t = asyncio.create_task(_close_one(ws))
    _closing_tasks.add(t)
    t.add_done_callback(_closing_tasks.discard)


def schedule_close_all_ws() -> None:
    """在登出/轮换 JWT 密钥时主动关闭全部活跃日志 WebSocket 连接。"""
    with _ws_lock:
        items = list(_active_ws)
    for ws, loop in items:
        try:
            loop.call_soon_threadsafe(_spawn_close, ws)
        except Exception:
            pass


def _norm_host_port(netloc: str, scheme: str = "") -> str:
    s = (netloc or "").strip().lower()
    if scheme == "https" and s.endswith(":443"):
        return s[:-4]
    if scheme == "http" and s.endswith(":80"):
        return s[:-3]
    return s


def _token_from_protocol(ws: WebSocket) -> str:
    """从 Sec-WebSocket-Protocol: bearer,<token> 提取 token；格式不符返回空。"""
    protos = [p.strip() for p in
              ws.headers.get("sec-websocket-protocol", "").split(",") if p.strip()]
    if len(protos) >= 2 and protos[0].lower() == "bearer":
        return protos[1]
    return ""


@router.websocket("/ws/logs")
async def ws_logs(ws: WebSocket):
    origin = str(ws.headers.get("origin") or "").strip()
    host = str(ws.headers.get("host") or "").strip().lower()
    if origin and host:
        parsed_origin = urlparse(origin)
        if _norm_host_port(parsed_origin.netloc, parsed_origin.scheme) != _norm_host_port(host, parsed_origin.scheme):
            await ws.close(code=1008)
            return
    requested_protos = [p.strip() for p in
                        ws.headers.get("sec-websocket-protocol", "").split(",") if p.strip()]
    has_bearer_proto = any(p.lower() == "bearer" for p in requested_protos)
    token = _token_from_protocol(ws)
    accept_proto = "bearer" if has_bearer_proto else None
    if not await asyncio.to_thread(auth.check_token, token):
        # 子协议未携带有效 token 时回落到登录态 Cookie（不再回显 bearer 子协议）
        token = str(ws.cookies.get("sa_auth") or "")
        accept_proto = None
        if not await asyncio.to_thread(auth.check_token, token):
            # 先完成握手再下发 4001 关闭码，确保浏览器收到 CloseEvent.code === 4001 停止重连
            await ws.accept(subprotocol="bearer" if has_bearer_proto else None)
            await ws.close(code=4001)
            return
    with _ws_lock:
        if len(_active_ws) >= _MAX_ACTIVE_WS:
            await ws.accept(subprotocol=accept_proto)
            await ws.close(code=1008)
            return
        ws_entry = (ws, asyncio.get_running_loop())
        _active_ws.add(ws_entry)
    await ws.accept(subprotocol=accept_proto)
    queue = logstream.subscribe()
    last_check = asyncio.get_running_loop().time()
    try:
        # 补发缓冲中的最近 500 条日志（前端按 boot_id + seq 去重）
        for entry in logstream.recent(500):
            await ws.send_json(entry)
        while True:
            try:
                entry = await asyncio.wait_for(queue.get(), timeout=30.0)
                now = asyncio.get_running_loop().time()
                if now - last_check >= _RECHECK_INTERVAL_SEC:
                    last_check = now
                    if not await asyncio.to_thread(auth.check_token, token):
                        await ws.close(code=4001)
                        break
                await ws.send_json(entry)
            except asyncio.TimeoutError:
                last_check = asyncio.get_running_loop().time()
                if not await asyncio.to_thread(auth.check_token, token):
                    await ws.close(code=4001)
                    break
                await ws.send_json({"type": "ping"})
    except WebSocketDisconnect:
        pass
    except Exception as e:
        # 使用标准 logging 记录而非 logstream.warn，避免异常断连引发 WS 广播放大循环
        _std_log.warning("WebSocket 日志流异常断开: %s: %s", type(e).__name__, e)
    finally:
        with _ws_lock:
            _active_ws.discard(ws_entry)
        logstream.unsubscribe(queue)
