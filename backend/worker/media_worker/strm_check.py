"""STRM 四步自检流水线（本地 STRM、OpenList 内网直链、OpenList 302、Emby 插件与流接口）。"""
from __future__ import annotations

import ipaddress
from pathlib import Path
from urllib.parse import unquote, urlparse

from ... import database as db
from ...core.url_safety import validate_outbound_http_url
from ...pan115 import manager as _pan_mgr


def _strm():
    """延迟访问 strm 门面，确保外部/单测对 strm.httpx 等符号的 patch 透明生效。"""
    from . import strm
    return strm


def _is_loopback_host(url: str) -> bool:
    try:
        host = (urlparse(url).hostname or "").strip().lower()
    except Exception:
        return False
    if not host:
        return False
    if host in ("localhost", "0.0.0.0"):
        return True
    try:
        ip = ipaddress.ip_address(host)
        if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped:
            ip = ip.ipv4_mapped
        return ip.is_loopback or ip.is_unspecified
    except ValueError:
        return False


def _redact_redirect_location(loc: str) -> str:
    """脱敏 302 Location：移除 query/fragment 中可能携带的签名参数或临时令牌。"""
    raw = str(loc or "").strip()
    if not raw:
        return ""
    try:
        parsed = urlparse(raw)
        clean = parsed._replace(query="", fragment="").geturl()
    except Exception:
        clean = raw.split("?", 1)[0]
    return clean[:72] + ("..." if len(clean) > 72 else "")


def redact_url_host(url: str) -> str:
    """自检/日志展示脱敏：IP 字面量主机替换为 ***，域名原样保留。"""
    raw = str(url or "").strip()
    if not raw:
        return ""
    try:
        parsed = urlparse(raw)
        host = (parsed.hostname or "").strip()
        if not host:
            return raw
        ipaddress.ip_address(host)  # 域名会抛 ValueError → 原样返回
    except Exception:
        return raw
    netloc = "***"
    try:
        if parsed.port:
            netloc = f"***:{parsed.port}"
    except ValueError:
        pass
    return parsed._replace(netloc=netloc).geturl()


def _find_sample_strm(meta_root: Path, account_id: int | None = None) -> Path | None:
    if not meta_root.exists():
        return None
    # 优先取最近一次生成/重建的 .strm 审计记录（O(1)），避免大元数据目录每次自检都全量 rglob
    try:
        aid = _pan_mgr.resolve_account_id(account_id)
        rows = db.query(
            "SELECT strm_path FROM media_strm_logs WHERE account_id=? AND strm_path != '' "
            "ORDER BY id DESC LIMIT 40",
            (aid,),
        )
        root_res = meta_root.resolve()
        for r in rows:
            raw = str(r["strm_path"] or "").strip()
            if not raw:
                continue
            p = Path(raw).resolve()
            if p.suffix.lower() == ".strm" and p.is_relative_to(root_res) and p.is_file():
                return p
    except Exception:
        pass
    for p in meta_root.rglob("*.strm"):
        if p.is_file():
            return p
    return None


def _rewrite_sample_url_with_overrides(sample_url: str, settings: dict, saved_settings: dict) -> str:
    """用户在表单修改了未保存的 OpenList 地址/挂载前缀时，基于已有样本相对路径重算测试直链。"""
    if not sample_url or not settings.get("_override_strm_keys"):
        return sample_url
    s = _strm()
    saved_base = s.normalize_openlist_url(saved_settings.get("media_strm_openlist_url") or "")
    saved_mount = s.normalize_mount_prefix(saved_settings.get("media_strm_openlist_mount") or "")
    pan_root = s.normalize_pan_root(settings.get("media_strm_pan_root") or saved_settings.get("media_strm_pan_root") or "")
    try:
        path = "/" + unquote(urlparse(sample_url).path or "").lstrip("/")
    except Exception:
        return sample_url
    rel = ""
    if saved_base and sample_url.startswith(saved_base + "/"):
        tail = sample_url[len(saved_base):].lstrip("/")
        if saved_mount and tail.startswith(saved_mount.lstrip("/") + "/"):
            rel = tail[len(saved_mount.lstrip("/")) + 1:]
        else:
            rel = tail
    if not rel:
        marker = path.find("/d/")
        if marker >= 0:
            tail = path[marker + 3:].lstrip("/")
            saved_fs = str(saved_settings.get("media_openlist_fs_mount") or "").strip("/")
            if saved_fs and tail.startswith(saved_fs + "/"):
                rel = tail[len(saved_fs) + 1:]
            else:
                rel = tail.split("/", 1)[1] if "/" in tail else tail
    if not rel:
        return sample_url
    full_pan = f"{pan_root.rstrip('/')}/{rel.lstrip('/')}" if pan_root else f"/{rel.lstrip('/')}"
    return s.build_strm_url(full_pan, settings)


def _is_likely_public_domain(url: str) -> bool:
    """粗略判断 OpenList 内部地址是否误填了公网域名（仅告警提示，不硬拦）。"""
    try:
        host = (urlparse(url).hostname or "").strip().lower()
    except Exception:
        return False
    if not host or host in ("localhost", "openlist", "alist"):
        return False
    try:
        ipaddress.ip_address(host.split("%", 1)[0])
        return False
    except ValueError:
        pass
    if "." not in host or host.endswith((".local", ".internal", ".lan", ".docker")):
        return False
    return True


def _check_gateway_pipeline(settings: dict) -> dict:
    """内置 302 网关模式四步自检：本地 STRM、隔离锁与服务体检、网关 302/403 实测、Emby 联动。"""
    s = _strm()
    steps: list[dict] = []
    aid = _pan_mgr.resolve_account_id(settings.get("account_id"))
    meta_root = s._resolve_meta_base(str(settings.get("media_local_meta_dir") or "").strip())
    sample_file = _find_sample_strm(meta_root, aid)
    sample_url = ""

    if sample_file:
        lines = sample_file.read_text(encoding="utf-8", errors="ignore").strip().splitlines()
        raw_sample = lines[0].strip() if lines else ""
        is_gw = "/api/strm/play/" in raw_sample
        sample_url = raw_sample if is_gw else ""
        steps.append({
            "key": "local_strm",
            "title": "本地 .strm 文件",
            "ok": bool(raw_sample and is_gw),
            "detail": (
                f"已检测到网关模式样本 {sample_file.name} -> {s._redact_strm_sig(redact_url_host(raw_sample))}"
                if is_gw else f"检测到 {sample_file.name} 仍为旧 OpenList /d/ 链接，请点击「重建 STRM」升级"
            ),
        })
    else:
        steps.append({
            "key": "local_strm",
            "title": "本地 .strm 文件",
            "ok": False,
            "detail": "暂未检测到本地 .strm 文件（请先执行一次刮削或点击「重建 STRM」）",
        })

    # 第 2 步：海外隔离锁与服务地址体检
    region = str(settings.get("media_strm_deploy_region") or db.get_setting("media_strm_deploy_region", "domestic") or "domestic").strip().lower()
    channel = str(settings.get("media_strm_link_channel") or "p115_cookie").strip().lower()
    gw_url = s.normalize_gateway_url(settings.get("media_strm_gateway_url") or "")
    allow_lb = bool(settings.get("media_strm_gateway_allow_loopback", False))
    from ... import openlist as ol
    ol_cfg = ol.get_openlist_settings()
    if region == "overseas":
        if channel == "p115_cookie":
            steps.append({
                "key": "isolation_guard",
                "title": "海外隔离与通道体检",
                "ok": False,
                "detail": "当前处于海外隔离模式，禁止使用 Cookie 302 取链，请切换为「OpenList 内网代取」",
            })
        else:
            notes = ["海外隔离锁已生效（严禁回退 Cookie）"]
            ok_iso = True
            if channel == "openlist":
                if not ol_cfg.get("enabled") or not ol.read_admin_password():
                    ok_iso = False
                    notes.append("OpenList 服务未启用或未配置管理员密码")
                elif not str(settings.get("media_openlist_fs_mount") or "").strip():
                    ok_iso = False
                    notes.append("当前工作区未绑定 OpenList 存储挂载映射")
                elif _is_likely_public_domain(ol_cfg.get("internal_url") or ""):
                    notes.append("⚠️ OpenList 内部地址疑似公网域名（如走内网隧道可忽略，否则建议改用内网地址）")
                else:
                    notes.append("OpenList 内网代取凭据与映射已就绪")
            steps.append({
                "key": "isolation_guard",
                "title": "海外隔离与通道体检",
                "ok": ok_iso,
                "detail": "；".join(notes),
            })
    else:
        gw_ok = bool(gw_url) and (allow_lb or not _is_loopback_host(gw_url))
        steps.append({
            "key": "isolation_guard",
            "title": "服务与网关地址体检",
            "ok": gw_ok,
            "detail": (
                f"国内模式已启用（通道={channel}），网关地址={redact_url_host(gw_url)}"
                + ("（已显式允许本机回环）" if allow_lb and _is_loopback_host(gw_url) else "")
                if gw_ok else (
                    "尚未填写内置 302 网关外部访问地址"
                    if not gw_url else "网关地址指向本机回环，外部播放器无法访问（如仅同机 Docker Emby 使用请勾选允许回环）"
                )
            ),
        })

    # 第 3 步：302 与签名/客户端拦截实测（直接调本地 ASGI 或网关地址校验）
    if not sample_url:
        steps.append({
            "key": "gateway_302",
            "title": "内置 302 与拦截实测",
            "ok": False,
            "detail": "缺少可测试的网关 .strm 链接，跳过直链与拦截实测",
        })
    else:
        from ...pan115 import direct_link
        from . import strm_index
        bad_sig_ok = False
        acl_test_msg = "未启用禁止规则，已跳过规则拦截抽样"
        acl_ok = True
        try:
            # 解析 pick_code 做签名与 ACL 内存自检
            path_part = urlparse(sample_url).path
            parts = [p for p in path_part.split("/") if p]
            pc = parts[4] if len(parts) >= 5 else ""
            bad_sig_ok = not strm_index.verify_strm_play_sig(aid, pc, "0" * 32)
            # 若存在黑名单规则则抽样校验
            if str(settings.get("media_strm_acl_mode") or "blacklist") == "blacklist":
                if bool(settings.get("media_strm_acl_block_empty_ua", True)):
                    al, _ = direct_link.evaluate_client_acl("", settings)
                    acl_ok = not al
                    acl_test_msg = "空 UA 拦截正常（403）" if acl_ok else "空 UA 未被拦截"
                elif bool(settings.get("media_strm_acl_preset_downloaders", True)) or "dl_aria2" in (settings.get("media_strm_acl_selected_presets") or []):
                    al, _ = direct_link.evaluate_client_acl("aria2/1.37.0", settings)
                    acl_ok = not al
                    acl_test_msg = "下载器预设拦截正常（403）" if acl_ok else "下载器预设未生效"
            else:
                al, _ = direct_link.evaluate_client_acl("UnknownProbeBot/1.0", settings)
                acl_ok = not al
                acl_test_msg = "白名单拦截未知客户端正常（403）" if acl_ok else "白名单未拦未知客户端"
            steps.append({
                "key": "gateway_302",
                "title": "内置 302 与拦截实测",
                "ok": bad_sig_ok and acl_ok,
                "detail": f"伪造签名拦截：{'正常（403）' if bad_sig_ok else '异常'}；客户端拦截：{acl_test_msg}",
            })
        except Exception as exc:
            steps.append({
                "key": "gateway_302",
                "title": "内置 302 与拦截实测",
                "ok": False,
                "detail": f"网关自检异常：{exc}",
            })

    # 第 4 步：Emby API 可达性与 .strm 扫入校验（内置网关模式不强求外部 302 插件）
    emby_url = str(settings.get("media_emby_url") or "").strip().rstrip("/")
    emby_key = str(settings.get("media_emby_api_key") or "").strip()
    if not emby_url or not emby_key:
        steps.append({
            "key": "emby_302",
            "title": "Emby 联动检测",
            "ok": True,
            "skipped": True,
            "detail": (
                "已修改 Emby 地址但未重新输入 API Key，出于安全已跳过 Emby 检测"
                if settings.get("_emby_url_changed_no_key")
                else "未填写 Emby 地址与 API Key，已跳过 Emby 检测（可选配置）"
            ),
        })
    else:
        try:
            with s.httpx.Client(timeout=8.0, follow_redirects=False) as client:
                eh = {"X-Emby-Token": emby_key}
                ri = client.get(
                    f"{emby_url}/emby/Items",
                    params={"Recursive": "true", "IncludeItemTypes": "Movie,Episode", "Fields": "Path", "Limit": "20"},
                    headers=eh,
                )
                if ri.status_code != 200:
                    steps.append({
                        "key": "emby_302",
                        "title": "Emby 联动检测",
                        "ok": False,
                        "detail": f"Emby API 访问失败（HTTP {ri.status_code}），请核对地址与 API Key",
                    })
                else:
                    strm_hit = any(
                        str(it.get("Path") or "").lower().endswith(".strm")
                        for it in (ri.json().get("Items") or [])
                    )
                    steps.append({
                        "key": "emby_302",
                        "title": "Emby 联动检测",
                        "ok": True,
                        "detail": (
                            "Emby API 连通正常，已扫入 .strm 条目（内置 302 网关模式无需外部 302 插件）"
                            if strm_hit else "Emby API 连通正常，媒体库暂未扫入 .strm 条目（执行刷新后可见）"
                        ),
                    })
        except Exception as e:
            steps.append({
                "key": "emby_302",
                "title": "Emby 联动检测",
                "ok": False,
                "detail": f"连接 Emby 失败：{s._redact_api_key(str(e))}",
            })

    from . import strm_audit
    audit = strm_audit.audit_local_strm_files(settings)
    steps.append({
        "key": "local_consistency",
        "title": "本地 .strm 一致性",
        "ok": bool(audit["ok"]),
        "detail": audit["summary"],
    })
    return {"ok": all(st.get("ok") for st in steps), "steps": steps, "audit": audit}


def check_strm_pipeline(settings: dict) -> dict:
    """四步自检：根据当前账户模式自动分发至内置 302 网关或 OpenList `/d/` 兼容自检。"""
    s = _strm()
    if s.resolve_strm_mode(settings) == "gateway":
        return _check_gateway_pipeline(settings)
    steps: list[dict] = []
    meta_root = s._resolve_meta_base(str(settings.get("media_local_meta_dir") or "").strip())
    sample_file = _find_sample_strm(meta_root, settings.get("account_id"))
    sample_url = ""

    if sample_file:
        lines = sample_file.read_text(encoding="utf-8", errors="ignore").strip().splitlines()
        raw_sample_url = lines[0].strip() if lines else ""
        saved_settings = s.get_media_settings(settings.get("account_id")) if settings.get("_override_strm_keys") else settings
        sample_url = _rewrite_sample_url_with_overrides(raw_sample_url, settings, saved_settings)
        url_note = "（按当前表单配置试算）" if sample_url != raw_sample_url else ""
        steps.append({
            "key": "local_strm",
            "title": "本地 .strm 文件",
            "ok": bool(sample_url),
            "detail": (
                f"已检测到 {sample_file.name} -> {redact_url_host(sample_url)}{url_note}"
                if sample_url else f"{sample_file.name} 内容为空"
            ),
        })
    else:
        openlist_url = s.normalize_openlist_url(settings.get("media_strm_openlist_url") or "")
        mount = s.normalize_mount_prefix(settings.get("media_strm_openlist_mount") or "")
        steps.append({
            "key": "local_strm",
            "title": "本地 .strm 文件",
            "ok": False,
            "detail": "暂未检测到本地 .strm 文件（请先执行一次刮削或点击「重建 STRM」）",
            "preview_url": redact_url_host(s.build_strm_url("/示例电影 (2024)/示例电影 (2024).mkv", settings)) if (openlist_url and mount) else "",
        })

    # 第 2 步：内网校验 OpenList 文件与直链（仅在启用 OpenList 服务时执行）
    from ... import openlist as ol
    if ol.get_openlist_settings().get("enabled"):
        steps.append(ol.probe_strm_internal(sample_url, account_id=settings.get("account_id")))

    # 第 3 步：校验 OpenList /d/ 是否返回 302 到 115 CDN
    if not sample_url:
        steps.append({
            "key": "openlist_302",
            "title": "OpenList /d/ 302 直链",
            "ok": False,
            "detail": "缺少可测试的 .strm 链接，跳过直链探测",
        })
    elif _is_loopback_host(sample_url):
        steps.append({
            "key": "openlist_302",
            "title": "OpenList /d/ 302 直链",
            "ok": False,
            "detail": "链接指向本机回环地址（127.0.0.1/localhost），手机/电视播放器无法访问，请改填 OpenList 公网地址",
        })
    else:
        try:
            validate_outbound_http_url(sample_url, "STRM 直链地址", allow_loopback=False, allow_unresolved=True)
        except ValueError as ve:
            steps.append({
                "key": "openlist_302",
                "title": "OpenList /d/ 302 直链",
                "ok": False,
                "detail": f"安全校验拦截：{ve}",
            })
        else:
            try:
                with s.httpx.Client(timeout=8.0, follow_redirects=False) as client:
                    r = client.head(sample_url)
                    if r.status_code == 405:
                        with client.stream("GET", sample_url) as rg:
                            r = rg
                    loc = str(r.headers.get("location") or "")
                    if r.status_code in (301, 302, 303, 307, 308) and loc:
                        steps.append({
                            "key": "openlist_302",
                            "title": "OpenList /d/ 302 直链",
                            "ok": True,
                            "detail": f"返回 {r.status_code} 重定向（Location: {_redact_redirect_location(loc)}）",
                        })
                    elif r.status_code == 200:
                        steps.append({
                            "key": "openlist_302",
                            "title": "OpenList /d/ 302 直链",
                            "ok": False,
                            "detail": "返回 200（说明 OpenList 开启了代理中转而非 302 重定向，请在 OpenList 存储中关闭 Web/下载代理）",
                        })
                    elif r.status_code in (401, 403):
                        steps.append({
                            "key": "openlist_302",
                            "title": "OpenList /d/ 302 直链",
                            "ok": False,
                            "detail": f"返回 {r.status_code}（OpenList 开启了 /d/ 签名或目录密码，请在 OpenList 放行该目录无签访问）",
                        })
                    else:
                        steps.append({
                            "key": "openlist_302",
                            "title": "OpenList /d/ 302 直链",
                            "ok": False,
                            "detail": f"返回状态码 {r.status_code}，请核对 OpenList 挂载路径与 115 根路径剥离设置",
                        })
            except Exception as e:
                steps.append({
                    "key": "openlist_302",
                    "title": "OpenList /d/ 302 直链",
                    "ok": False,
                    "detail": f"请求 OpenList 失败：{s._redact_api_key(str(e))}",
                })

    # 第 4 步：校验 Emby 插件与 302 播放响应（若已配置）
    emby_url = str(settings.get("media_emby_url") or "").strip().rstrip("/")
    emby_key = str(settings.get("media_emby_api_key") or "").strip()
    if not emby_url or not emby_key:
        detail = (
            "已修改 Emby 地址但未重新输入 API Key，出于安全已跳过 Emby 检测"
            if settings.get("_emby_url_changed_no_key")
            else "未填写 Emby 地址与 API Key，已跳过 Emby 检测（可选配置）"
        )
        steps.append({
            "key": "emby_302",
            "title": "Emby 302 插件检测",
            "ok": True,
            "skipped": True,
            "detail": detail,
        })
    else:
        try:
            with s.httpx.Client(timeout=8.0, follow_redirects=False) as client:
                emby_headers = {"X-Emby-Token": emby_key}
                rp = client.get(f"{emby_url}/emby/Plugins", headers=emby_headers)
                if rp.status_code != 200:
                    steps.append({
                        "key": "emby_302",
                        "title": "Emby 302 插件检测",
                        "ok": False,
                        "detail": f"Emby API 访问失败（HTTP {rp.status_code}），请核对地址与 API Key",
                    })
                else:
                    plugins = rp.json() if isinstance(rp.json(), list) else []
                    matched = [
                        str(p.get("Name") or "")
                        for p in plugins
                        if any(k in str(p.get("Name") or "").lower() for k in ("strm", "302", "redirect", "external"))
                    ]
                    ri = client.get(
                        f"{emby_url}/emby/Items",
                        params={"Recursive": "true", "IncludeItemTypes": "Movie,Episode", "Fields": "Path", "Limit": "20"},
                        headers=emby_headers,
                    )
                    strm_item = None
                    if ri.status_code == 200:
                        for it in (ri.json().get("Items") or []):
                            if str(it.get("Path") or "").lower().endswith(".strm"):
                                strm_item = it
                                break
                    stream_302_ok = False
                    stream_msg = "Emby 媒体库暂未扫入 .strm 条目"
                    if strm_item and strm_item.get("Id"):
                        rs = client.head(
                            f"{emby_url}/emby/Videos/{strm_item['Id']}/stream",
                            params={"Static": "true"},
                            headers=emby_headers,
                        )
                        if rs.status_code in (301, 302, 303, 307, 308):
                            stream_302_ok = True
                            stream_msg = f"流接口实测返回 {rs.status_code} 重定向"
                        else:
                            stream_msg = f"流接口返回 {rs.status_code}（未触发 302，可能退化为 Emby 中转，请确认已启用 302 重定向插件）"
                    plugin_msg = f"已检测到插件：{', '.join(matched)}" if matched else "未检测到 Strm/302 相关插件"
                    steps.append({
                        "key": "emby_302",
                        "title": "Emby 302 插件检测",
                        "ok": bool(matched) and (stream_302_ok or strm_item is None),
                        "detail": f"{plugin_msg}；{stream_msg}",
                    })
        except Exception as e:
            steps.append({
                "key": "emby_302",
                "title": "Emby 302 插件检测",
                "ok": False,
                "detail": f"连接 Emby 失败：{s._redact_api_key(str(e))}",
            })

    from . import strm_audit
    audit = strm_audit.audit_local_strm_files(settings)
    steps.append({
        "key": "local_consistency",
        "title": "本地 .strm 一致性",
        "ok": bool(audit["ok"]),
        "detail": audit["summary"],
    })
    return {"ok": all(st.get("ok") for st in steps), "steps": steps, "audit": audit}
