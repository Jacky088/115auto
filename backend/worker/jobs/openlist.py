"""OpenList 后台定时状态巡检循环（只读探测，永不触发主系统停机）。"""
from __future__ import annotations

import asyncio

from ... import openlist as ol
from ...core import logstream


async def openlist_status_loop() -> None:
    """定时探测 OpenList 内网连通性、登录态与 115 存储状态。

    关闭时不发起任何网络请求，仅低频检查开关；启用后先做一次短延迟预热探测，
    避免前端长时间停留在「尚未检测」。
    """
    first = True
    while True:
        cfg = await asyncio.to_thread(ol.get_openlist_settings)
        interval = max(60, min(3600, int(cfg.get("health_interval") or 300)))
        if not cfg.get("enabled"):
            first = True
            await asyncio.sleep(60)
            continue
        await asyncio.sleep(15 if first else interval)
        first = False
        try:
            await asyncio.to_thread(ol.run_probe)
        except Exception as exc:
            logstream.warn("openlist", f"OpenList 定时巡检异常：{exc}")
