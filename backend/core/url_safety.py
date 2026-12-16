"""出站 HTTP URL 安全校验：拦截回环/链路本地元数据地址，同时兼容局域网自建服务。"""
from __future__ import annotations

import ipaddress
import socket
from urllib.parse import urlparse


def _blocked_ip(ip: ipaddress.IPv4Address | ipaddress.IPv6Address, *, allow_loopback: bool = False) -> bool:
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped:
        ip = ip.ipv4_mapped
    if ip.is_link_local or ip.is_unspecified:
        return True
    if not allow_loopback and ip.is_loopback:
        return True
    return False


def validate_outbound_http_url(url: str, label: str = "服务地址", *, allow_loopback: bool = False) -> str:
    """校验 URL 协议与目标解析地址；不合法或不安全时抛出中文 ValueError。"""
    raw = str(url or "").strip()
    try:
        p = urlparse(raw)
    except Exception as exc:
        raise ValueError(f"{label}须为有效的 http:// 或 https:// URL") from exc
    if p.scheme.lower() not in ("http", "https") or not p.hostname:
        raise ValueError(f"{label}须为有效的 http:// 或 https:// URL")
    host = p.hostname.strip().lower().rstrip(".")
    if host == "0.0.0.0":
        raise ValueError(f"{label}不允许指向未指定地址")
    if not allow_loopback and (host == "localhost" or host.endswith(".localhost")):
        raise ValueError(f"{label}不允许指向本机回环地址")
    try:
        ip = ipaddress.ip_address(host.split("%", 1)[0])
    except ValueError:
        try:
            infos = socket.getaddrinfo(host, None)
        except OSError:
            return raw
        for info in infos:
            addr = str(info[4][0]).split("%", 1)[0]
            try:
                ip = ipaddress.ip_address(addr)
            except ValueError:
                continue
            if _blocked_ip(ip, allow_loopback=allow_loopback):
                raise ValueError(f"{label}不允许指向回环或链路本地元数据地址")
        return raw
    if _blocked_ip(ip, allow_loopback=allow_loopback):
        raise ValueError(f"{label}不允许指向回环或链路本地元数据地址")
    return raw
