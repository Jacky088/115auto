"""115 目录路径解析、创建（mkdirs）与缓存机制。"""
from __future__ import annotations

import threading
import time

from ..core import logstream
from . import manager as _mgr


def _pan():
    """延迟获取 client 模块引用，避免循环导入且保证测试 patch 透明生效。"""
    from . import client
    return client


def _to_int(v, default: int = 0) -> int:
    try:
        if v is None:
            return default
        return int(v)
    except (TypeError, ValueError):
        return default


def _list_dir(pid: int = 0) -> dict[str, int]:
    """列出某目录下的子目录 {名字: cid}。"""
    pan = _pan()
    client = pan._get_client()
    dirs: dict[str, int] = {}
    offset = 0
    while True:
        resp = pan.pan_call(client.fs_files, {"cid": pid, "fc_mix": 0, "limit": 1150, "offset": offset,
                                              "o": "user_ptime", "asc": 0, "show_dir": 1})
        if not resp.get("state"):
            msg = str(resp.get("error") or resp.get("errno") or str(resp)[:200])
            pan.note_115_error(msg)
            raise pan.Pan115Error(f"fs_files 失败: {msg}")
        data = resp.get("data") or []
        saw_file = False
        for f in data:
            if not isinstance(f, dict):
                continue
            fid, name = pan._file_id(f), pan._file_name(f)
            if not pan._is_dir_item(f):
                saw_file = True
                continue
            if not fid or not name:
                continue
            cid = _to_int(fid, -1)
            if cid >= 0:
                dirs[name] = cid
        total = _to_int(resp.get("count"), 0)
        folder_total = _to_int(resp.get("folder_count"), -1)
        if not isinstance(data, list) or not data:
            break
        # fc_mix=0 时目录排在文件前，遇到文件或已收齐 folder_count 即可提前停止翻页
        if saw_file or (folder_total >= 0 and len(dirs) >= folder_total):
            break
        offset += len(data)
        if total and offset >= total:
            break
        if offset > 500_000:  # count 偶发缺失时防止失控翻页的兜底上限
            break
        time.sleep(0.4 * pan.pace_factor())  # 大目录多页翻页间隔，随风控档位自适应放大
    return dirs


# 目录路径 → cid 缓存：同一目标目录每个任务都会 mkdirs（去重检查 + 正式转存各一次），
# 逐层 _list_dir 还要每层 sleep 0.5s，缓存后命中直接返回，省 115 请求与等待。
# 带 TTL：用户在网页里改了目录结构时最多滞后 cache_ttl 过期一次，出错自动清空。
_dir_cache: dict[tuple[int, str], tuple[float, int]] = {}
_dir_cache_lock = threading.Lock()
_DIR_CACHE_TTL = 600.0  # 10 分钟


def _cur_aid() -> int:
    from . import manager as _pan_mgr
    return _pan_mgr.resolve_account_id(None)


def _dir_cache_get(path: str) -> int:
    key = (_cur_aid(), path)
    with _dir_cache_lock:
        hit = _dir_cache.get(key)
        if hit and time.time() < hit[0]:
            return hit[1]
        if hit:
            _dir_cache.pop(key, None)
    return 0


def _dir_cache_put(path: str, cid: int) -> None:
    key = (_cur_aid(), path)
    with _dir_cache_lock:
        if len(_dir_cache) > 400:
            _dir_cache.clear()  # 简单兜底防无限增长
        _dir_cache[key] = (time.time() + _DIR_CACHE_TTL, cid)


def clear_dir_cache(account_id: int | None = None):
    """目录失效（转存/云下载报目录不存在等）时调用：下次重新逐级解析。"""
    with _dir_cache_lock:
        if account_id is None:
            _dir_cache.clear()
        else:
            aid = int(account_id)
            for k in [k for k in _dir_cache if k[0] == aid]:
                _dir_cache.pop(k, None)


def _norm_dir_parts(path: str) -> list[str]:
    """校验并拆分目录路径段，拒绝 ..、.、反斜杠、空字符及驱动器号。"""
    s = str(path or "").strip()
    if "\x00" in s or "\\" in s or ":" in s:
        raise ValueError(f"网盘路径包含非法字符：{path!r}")
    parts = [p.strip() for p in s.strip("/").split("/") if p.strip()]
    if any(p in (".", "..") for p in parts):
        raise ValueError(f"网盘路径不允许包含 '.' 或 '..'：{path!r}")
    return parts


def resolve_dir_cid(path: str) -> int:
    """只读解析 115 目录路径返回 cid；任一级目录不存在时返回 0（不自动创建）。"""
    parts = _norm_dir_parts(path)
    if not parts:
        return 0
    norm = "/" + "/".join(parts)
    if (hit := _dir_cache_get(norm)):
        return hit
    pid = 0
    walked = ""
    for name in parts:
        walked += "/" + name
        if (hit := _dir_cache_get(walked)):
            pid = hit
            continue
        dirs = _list_dir(pid)
        if name not in dirs:
            return 0
        pid = dirs[name]
        _dir_cache_put(walked, pid)
    return pid


def mkdirs(path: str) -> int:
    """逐级确保目录存在，返回最深层 cid。path 形如 /媒体库/电影。"""
    parts = _norm_dir_parts(path)
    if not parts:
        return 0
    norm = "/" + "/".join(parts)
    cached = _dir_cache_get(norm)
    if cached:
        return cached
    pan = _pan()
    client = pan._get_client()
    pid = 0
    walked = ""  # 已解析到的前缀，逐级写入缓存
    for name in parts:
        walked += "/" + name
        if (hit := _dir_cache_get(walked)):
            pid = hit
            continue
        dirs = _list_dir(pid)
        if name in dirs:
            pid = dirs[name]
        else:
            resp = pan.pan_call(client.fs_mkdir, {"cname": name, "pid": pid})
            if not resp.get("state"):
                errno = resp.get("errno") or resp.get("errNo") or resp.get("code") or ""
                msg = resp.get("error") or resp.get("msg") or str(resp)[:200]
                pan.note_115_error(f"{msg} errno={errno}".strip() if errno else str(msg))
                raise pan.Pan115Error(f"创建目录 {name} 失败: {msg}")
            data = resp.get("data", {}) or {}
            new_cid = _to_int(data.get("file_id") or data.get("cid") or resp.get("cid"), 0)
            if not new_cid:
                new_cid = _list_dir(pid).get(name, 0)  # 响应缺 id 时回查上级目录
            if not new_cid:
                raise pan.Pan115Error(f"创建目录「{name}」后未能定位 cid")
            pid = new_cid
            logstream.info("115", f"已创建目录 {name} (cid={pid})")
        _dir_cache_put(walked, pid)
        time.sleep(0.5 * pan.pace_factor())
    return pid


def ensure_subdir(base_cid: int, rel_dir: str) -> int:
    """从已知目录 base_cid 出发逐级查找或创建相对子目录，返回末级 cid。"""
    cur = _to_int(base_cid, 0)
    if cur <= 0:
        raise ValueError("ensure_subdir 不允许在根目录 cid=0 下直接创建子目录")
    segs = _norm_dir_parts(rel_dir)
    if not segs:
        return cur
    pan = _pan()
    client = pan._get_client()
    for name in segs:
        children = _list_dir(cur)
        if name in children:
            cur = children[name]
            continue
        resp = pan.pan_call(client.fs_mkdir, {"cname": name, "pid": cur})
        if not resp.get("state"):
            errno = resp.get("errno") or resp.get("errNo") or resp.get("code") or ""
            msg = resp.get("error") or resp.get("msg") or str(resp)[:200]
            full_err = f"{msg} errno={errno}".strip() if errno else str(msg)
            if pan._hits_risk_keyword(full_err.lower()):
                pan.note_115_error(full_err)
                raise pan.Pan115Error(f"创建子目录「{name}」失败: {msg}")
            # 并发或同名重试再查一次目录列表
            children = _list_dir(cur)
            if name in children:
                cur = children[name]
                continue
            pan.note_115_error(full_err)
            raise pan.Pan115Error(f"创建子目录「{name}」失败: {msg}")
        data = resp.get("data") or {}
        new_cid = data.get("cid") or data.get("file_id") or data.get("id") or resp.get("cid")
        parsed_cid = _to_int(new_cid, 0) if new_cid is not None else 0
        if parsed_cid > 0:
            cur = parsed_cid
        else:
            cur = _list_dir(cur).get(name, 0)
            if not cur:
                raise pan.Pan115Error(f"创建子目录「{name}」后未能定位 cid")
        clear_dir_cache(_mgr.resolve_account_id(None))
        try:
            from ..api.files_common import _clear_stat_cache
            _clear_stat_cache(_mgr.resolve_account_id(None))
        except Exception:
            pass
    return cur
