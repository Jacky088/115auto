"""迁移包恢复的暂存、备份与回滚辅助（保持 migration_bundle 门面在 800 行红线内）。"""
from __future__ import annotations

import os
import re
import sqlite3
import zipfile
from pathlib import Path

from .. import config, database as db
from . import logstream

_CRED_LIMIT = 64 * 1024 * 1024
_CLEANUP_CRED_NAMES = frozenset({
    "115_cookie.txt",
    "openlist_admin.txt",
    "tg_session.session",
    "tg_session.session-journal",
    "initial_password.txt",
})


def backup_live_db(dest: Path) -> None:
    """用 SQLite Online Backup 生成当前运行库的完整回滚快照。"""
    dest.parent.mkdir(parents=True, exist_ok=True)
    if db._conn is None:
        db.init()
    with db._lock:
        db._conn.commit()
        dst = sqlite3.connect(dest)
        try:
            db._conn.backup(dst)
            dst.commit()
        finally:
            dst.close()


def rollback_live_db(src_path: Path) -> None:
    """把回滚快照写回当前运行连接（失败恢复用）。"""
    if db._conn is None:
        db.init()
    src = sqlite3.connect(f"file:{src_path}?mode=ro", uri=True)
    try:
        with db._lock:
            try:
                db._conn.rollback()
            except Exception:
                pass
            src.backup(db._conn)
            db._conn.commit()
    finally:
        src.close()


def _stage_copy_limited(zf: zipfile.ZipFile, zinfo: zipfile.ZipInfo,
                        dest: Path, limit: int) -> None:
    from . import migration_bundle as mb

    dest.parent.mkdir(parents=True, exist_ok=True)
    try:
        mb._copy_zip_entry_limited(zf, zinfo, dest, limit)
    except Exception:
        dest.unlink(missing_ok=True)
        raise


def stage_meta_files(
    zip_path: Path,
    target_root: Path,
    token: str,
    extra_targets: dict[str, Path] | None = None,
) -> tuple[int, list[tuple[Path, Path]]]:
    """把迁移包内本地元数据解压到目标目录临时文件（不改动现有文件，支持多工作区前缀路由）。"""
    from . import migration_bundle as mb

    target_root.mkdir(parents=True, exist_ok=True)
    resolved_root = target_root.resolve()
    resolved_extras = {
        k: v.resolve() for k, v in (extra_targets or {}).items() if k and v is not None
    }
    for er in resolved_extras.values():
        er.mkdir(parents=True, exist_ok=True)
    staged: list[tuple[Path, Path]] = []
    total = 0
    count = 0
    try:
        with zipfile.ZipFile(zip_path, "r") as zf:
            for zinfo in zf.infolist():
                if zinfo.is_dir():
                    continue
                p = mb._validate_zip_member_path(zinfo.filename)
                if len(p.parts) < 2 or p.parts[0] != "media_meta":
                    continue
                rel_parts = p.parts[1:]
                base_root = resolved_root
                if len(rel_parts) >= 2 and rel_parts[0] in resolved_extras:
                    base_root = resolved_extras[rel_parts[0]]
                    rel_parts = rel_parts[1:]
                dest = (base_root / Path(*rel_parts)).resolve()
                if dest == base_root or not dest.is_relative_to(base_root):
                    raise ValueError(f"元数据目标路径越界：{zinfo.filename}")
                if dest.exists() and not dest.is_file() and not dest.is_symlink():
                    raise ValueError(f"元数据目标不是文件：{zinfo.filename}")
                tmp_dest = dest.with_name(f".restore_tmp_{token}_{dest.name}")
                _stage_copy_limited(zf, zinfo, tmp_dest, 128 * 1024 * 1024)
                total += tmp_dest.stat().st_size
                if total > mb.MAX_BUNDLE_UNCOMPRESSED_BYTES:
                    tmp_dest.unlink(missing_ok=True)
                    raise ValueError("解压本地元数据总体积超出安全上限")
                staged.append((tmp_dest, dest))
                count += 1
    except Exception:
        cleanup_temp_files([tmp for tmp, _ in staged])
        raise
    return count, staged


def stage_cred_files(
    zip_path: Path,
    token: str,
) -> tuple[list[tuple[Path, Path]], list[Path], list[str]]:
    """把包内凭据解压到目标目录临时文件；返回 (暂存列表, 需清理旧路径, 凭据名列表)。"""
    from . import migration_bundle as mb

    cmap = mb._credential_file_map()
    cookies_dir = config.DATA_DIR / "cookies"
    staged: list[tuple[Path, Path]] = []
    stale: list[Path] = []
    names: list[str] = []
    try:
        with zipfile.ZipFile(zip_path, "r") as zf:
            in_zip: dict[str, zipfile.ZipInfo] = {}
            for zinfo in zf.infolist():
                if zinfo.is_dir():
                    continue
                p = mb._validate_zip_member_path(zinfo.filename)
                if len(p.parts) == 2 and p.parts[0] == "credentials":
                    in_zip[p.parts[1]] = zinfo

            for cname, dest in cmap.items():
                if cname.startswith("cookie_"):
                    continue
                if cname in in_zip:
                    tmp_dest = dest.with_name(f".restore_tmp_{token}_{dest.name}")
                    _stage_copy_limited(zf, in_zip[cname], tmp_dest, _CRED_LIMIT)
                    config.secure_file(tmp_dest)
                    staged.append((tmp_dest, dest))
                    names.append(cname)
                elif cname in _CLEANUP_CRED_NAMES:
                    stale.append(dest)

            for cname, zinfo in in_zip.items():
                if not re.fullmatch(r"cookie_account_\d+\.txt", cname):
                    continue
                fname = cname[len("cookie_"):]
                dest = cookies_dir / fname
                tmp_dest = dest.with_name(f".restore_tmp_{token}_{dest.name}")
                _stage_copy_limited(zf, zinfo, tmp_dest, _CRED_LIMIT)
                config.secure_file(tmp_dest)
                staged.append((tmp_dest, dest))
                names.append(cname)

            if cookies_dir.exists() and cookies_dir.is_dir():
                for stale_file in sorted(cookies_dir.glob("account_*.txt")):
                    if f"cookie_{stale_file.name}" not in in_zip:
                        stale.append(stale_file)
    except Exception:
        cleanup_temp_files([tmp for tmp, _ in staged])
        raise
    return staged, stale, names


def commit_staged_files(
    staged: list[tuple[Path, Path]],
    token: str,
    records: list[tuple[Path, Path | None]],
    secure: bool = False,
) -> None:
    """将暂存文件替换到目标位置；被覆盖旧文件先移入同目录备份供回滚。"""
    for tmp_path, dest in staged:
        dest.parent.mkdir(parents=True, exist_ok=True)
        if dest.exists() and not dest.is_file() and not dest.is_symlink():
            raise ValueError(f"恢复目标不是文件：{dest.name}")
        bak: Path | None = None
        if dest.exists() or dest.is_symlink():
            bak = dest.with_name(f".restore_bak_{token}_{dest.name}")
            os.replace(dest, bak)
        records.append((dest, bak))
        os.replace(tmp_path, dest)
        if secure:
            config.secure_file(dest)


def move_stale_files(
    paths: list[Path],
    token: str,
    records: list[tuple[Path, Path | None]],
) -> None:
    """恢复凭据时把需要清理的旧残余文件移入同目录备份（提交成功后删除）。"""
    for p in paths:
        if not (p.exists() or p.is_symlink()) or p.is_dir():
            continue
        bak = p.with_name(f".restore_bak_{token}_{p.name}")
        os.replace(p, bak)
        records.append((p, bak))


def rollback_file_records(records: list[tuple[Path, Path | None]]) -> None:
    """逆序恢复被替换/清理的文件，删除本次新建文件。"""
    for dest, bak in reversed(records):
        try:
            if bak is not None and (bak.exists() or bak.is_symlink()):
                os.replace(bak, dest)
            elif bak is None and (dest.exists() or dest.is_symlink()):
                if dest.is_dir() and not dest.is_symlink():
                    continue
                dest.unlink(missing_ok=True)
        except OSError as e:
            logstream.error("system", f"迁移恢复回滚文件失败（{dest.name}）: {logstream.exc(e)}")


def discard_backups(records: list[tuple[Path, Path | None]]) -> None:
    """提交成功后清理旧文件备份。"""
    for _, bak in records:
        if bak is None:
            continue
        try:
            bak.unlink(missing_ok=True)
        except OSError:
            pass


def cleanup_temp_files(paths: list[Path]) -> None:
    """清理暂存阶段遗留的临时文件。"""
    for tmp in paths:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass
