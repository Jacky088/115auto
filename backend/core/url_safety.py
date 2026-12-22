"""出站 HTTP URL 安全校验：拦截回环/链路本地元数据地址，同时兼容局域网自建服务。

前端 MediaSettingsTab.vue 的 isMetadataOrUnspecifiedHost 仅做同步快速拦截，
最终安全判定以本模块为准；修改拦截规则时请同步更新前端提示。"""
from __future__ import annotations

import ipaddress
import os
import socket
from urllib.parse import urlparse


_ZERO_V4_NET = ipaddress.ip_network("0.0.0.0/8")


def _blocked_ip(ip: ipaddress.IPv4Address | ipaddress.IPv6Address, *, allow_loopback: bool = False) -> bool:
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped:
        ip = ip.ipv4_mapped
    if ip.is_link_local or ip.is_unspecified or ip.is_multicast:
        return True
    if isinstance(ip, ipaddress.IPv4Address) and ip in _ZERO_V4_NET:
        return True
    if not allow_loopback and ip.is_loopback:
        return True
    return False


def validate_outbound_http_url(
    url: str,
    label: str = "服务地址",
    *,
    allow_loopback: bool = False,
    allow_unresolved: bool = False,
) -> str:
    """校验 URL 协议与目标解析地址；不合法或不安全时抛出中文 ValueError。

    allow_unresolved=True 时允许域名解析失败（用于 OpenList 内部地址这类仅容器内可解析的服务名）。
    """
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
        # 说明：本校验只能拦截「解析结果」中的内网/元数据地址，无法完全防御 DNS Rebinding
        # （校验时解析到公网、真正请求时改解析到内网）。对高敏感出站请求仍应结合网络层出口限制。
        try:
            infos = socket.getaddrinfo(host, None)
        except OSError as exc:
            # 解析失败时无法确认目标地址安全性，默认拒绝（fail-closed），避免被不可解析域名绕过。
            # 离线/内网环境确需放行时，可显式设置环境变量 URL_SAFETY_ALLOW_UNRESOLVED=1。
            if allow_unresolved or os.environ.get("URL_SAFETY_ALLOW_UNRESOLVED", "").strip().lower() in ("1", "true", "yes"):
                return raw
            raise ValueError(
                f"{label}域名解析失败，无法确认目标地址安全性（请检查网络/DNS，或直接填写 IP 地址）"
            ) from exc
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
