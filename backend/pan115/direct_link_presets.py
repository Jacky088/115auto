"""STRM 302 播放网关客户端 UA 预设目录（单一事实来源，供后端 ACL 与前端勾选共用）。"""
from __future__ import annotations

from typing import Any

_KNOWN_PLAYER_MARKERS = (
    "infuse", "vidhub", "emby", "jellyfin", "kodi", "vlc", "senplayer",
    "mpv/", "libmpv", "iina", "potplayer", "nplayer", "fileball",
    "hills", "yamby", "afusekt", "nova", "courville",
)

CLIENT_PRESET_GROUPS: tuple[dict[str, Any], ...] = (
    {
        "key": "players",
        "title": "常见播放器",
        "items": [
            {"id": "player_infuse", "label": "Infuse", "desc": "Apple 生态主力播放器", "patterns": ["infuse"]},
            {"id": "player_vidhub", "label": "VidHub", "desc": "跨平台媒体库播放器", "patterns": ["vidhub"]},
            {"id": "player_emby", "label": "Emby 客户端 / 服务端", "desc": "Emby App 与服务端拉流", "patterns": ["emby"]},
            {"id": "player_jellyfin", "label": "Jellyfin", "desc": "Jellyfin 客户端", "patterns": ["jellyfin"]},
            {"id": "player_kodi", "label": "Kodi", "desc": "Kodi 播放器", "patterns": ["kodi"]},
            {"id": "player_vlc", "label": "VLC", "desc": "VLC Media Player", "patterns": ["vlc"]},
            {"id": "player_senplayer", "label": "SenPlayer", "desc": "iOS/tvOS 播放器", "patterns": ["senplayer"]},
            {"id": "player_mpv", "label": "mpv / libmpv", "desc": "mpv 与基于 libmpv 的播放器", "patterns": ["mpv/", "libmpv"]},
            {"id": "player_iina", "label": "IINA", "desc": "macOS 播放器", "patterns": ["iina"]},
            {"id": "player_potplayer", "label": "PotPlayer", "desc": "Windows 播放器", "patterns": ["potplayer"]},
            {"id": "player_nplayer", "label": "nPlayer", "desc": "移动端播放器", "patterns": ["nplayer"]},
            {"id": "player_fileball", "label": "Fileball", "desc": "Apple 生态网盘播放器", "patterns": ["fileball"]},
            {"id": "player_hills", "label": "Hills", "desc": "Emby 第三方客户端", "patterns": ["hills"]},
            {"id": "player_yamby", "label": "Yamby", "desc": "Emby 第三方客户端", "patterns": ["yamby"]},
            {"id": "player_afusekt", "label": "AfuseKt", "desc": "Android 媒体播放器", "patterns": ["afusekt"]},
            {"id": "player_nova", "label": "Nova Video Player", "desc": "Android TV 播放器", "patterns": ["courville", "nova video"]},
        ],
    },
    {
        "key": "downloaders",
        "title": "常见下载器与脚本",
        "items": [
            {"id": "dl_aria2", "label": "aria2", "desc": "aria2 下载器", "patterns": ["aria2"]},
            {"id": "dl_idm", "label": "IDM", "desc": "Internet Download Manager", "patterns": ["idm", "internet download manager"]},
            {"id": "dl_thunder", "label": "迅雷", "desc": "Thunder / Xunlei", "patterns": ["thunder", "xunlei"]},
            {"id": "dl_bt", "label": "BT 工具", "desc": "qBittorrent / Transmission / BitComet", "patterns": ["qbittorrent", "transmission", "bitcomet"]},
            {"id": "dl_motrix", "label": "Motrix / Gopeed / NDM", "desc": "常见多线程下载器", "patterns": ["motrix", "gopeed", "neatdownloadmanager"]},
            {"id": "dl_curl", "label": "curl", "desc": "curl 命令行请求", "patterns": ["curl"]},
            {"id": "dl_wget", "label": "wget", "desc": "wget 命令行请求", "patterns": ["wget"]},
            {"id": "dl_python", "label": "Python 脚本", "desc": "requests / urllib / httpx / aiohttp / scrapy", "patterns": ["python-requests", "python-urllib", "httpx/", "aiohttp/", "scrapy"]},
            {"id": "dl_go", "label": "Go HTTP 客户端", "desc": "Go-http-client", "patterns": ["go-http-client"]},
        ],
    },
    {
        "key": "system",
        "title": "浏览器与媒体探头",
        "items": [
            {
                "id": "sys_browsers",
                "label": "常见网页浏览器直连",
                "desc": "Chrome / Safari / Edge / Firefox（自动避开已知播放器标识）",
                "patterns": ["mozilla/5.0", "chrome/", "safari/", "edg/", "firefox/", "opr/"],
                "exclude_patterns": list(_KNOWN_PLAYER_MARKERS),
            },
            {
                "id": "sys_probes",
                "label": "ffprobe / ffmpeg 探头",
                "desc": "若 Emby 未关闭「自动提取媒体信息」，拦截后时长/音轨/分辨率将为空",
                "patterns": ["ffprobe", "ffmpeg", "lavf/"],
            },
        ],
    },
)

PRESETS_BY_ID: dict[str, dict[str, Any]] = {
    item["id"]: item
    for group in CLIENT_PRESET_GROUPS
    for item in group["items"]
}

DEFAULT_DOWNLOADER_PRESET_IDS: tuple[str, ...] = tuple(
    item["id"]
    for group in CLIENT_PRESET_GROUPS
    if group["key"] == "downloaders"
    for item in group["items"]
)

VALID_PRESET_IDS: frozenset[str] = frozenset(PRESETS_BY_ID.keys())


def list_client_presets() -> dict[str, Any]:
    """返回前端展示用的分组预设（去除底层匹配正则/排除列表以外的冗余细节）。"""
    return {
        "groups": [
            {
                "key": g["key"],
                "title": g["title"],
                "items": [
                    {"id": it["id"], "label": it["label"], "desc": it["desc"]}
                    for it in g["items"]
                ],
            }
            for g in CLIENT_PRESET_GROUPS
        ],
        "default_downloader_ids": list(DEFAULT_DOWNLOADER_PRESET_IDS),
    }


def match_preset(ua_low: str, preset_id: str) -> bool:
    item = PRESETS_BY_ID.get(preset_id)
    if not item:
        return False
    if not any(p in ua_low for p in item["patterns"]):
        return False
    excludes = item.get("exclude_patterns") or ()
    if excludes and any(ex in ua_low for ex in excludes):
        return False
    return True
