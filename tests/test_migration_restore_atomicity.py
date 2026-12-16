"""迁移包恢复原子性回归：暂存失败不落盘、提交/库恢复失败完整回滚、成功无临时残留。"""
from __future__ import annotations

import asyncio
import shutil
from pathlib import Path

import pytest

from backend import auth, config, database as db
from backend.core import migration_bundle
from backend.tg import userbot


def _setting_raw(key: str):
    row = db.query("SELECT value FROM settings WHERE key=?", (key,), one=True)
    return row["value"] if row is not None else None


def _restore_setting_raw(key: str, value) -> None:
    if value is None:
        db.execute("DELETE FROM settings WHERE key=?", (key,))
    else:
        db.execute(
            "INSERT INTO settings(key,value) VALUES(?,?) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            (key, value),
        )


def _residue_files(*roots: Path) -> list[Path]:
    found: list[Path] = []
    for root in roots:
        if not root.exists():
            continue
        for p in root.rglob(".restore_*"):
            found.append(p)
    return found


@pytest.fixture
def bundle_env(monkeypatch, tmp_path):
    db.init()
    cred_paths = {
        "115_cookie.txt": config.COOKIE_FILE,
        "tg_session.session": config.TG_SESSION_FILE.with_name(config.TG_SESSION_FILE.name + ".session"),
        "openlist_admin.txt": config.OPENLIST_ADMIN_FILE,
        "secret.key": config.SECRET_FILE,
        "initial_password.txt": auth.INITIAL_PASSWORD_FILE,
    }
    saved_files = {k: (p.read_bytes() if p.exists() else None) for k, p in cred_paths.items()}
    setting_keys = ("daily_limit", "media_local_meta_dir", "web_password_hash", "running")
    saved_settings = {k: _setting_raw(k) for k in setting_keys}
    saved_accounts = [dict(r) for r in db.query("SELECT id, cookie_file FROM accounts")]
    db.set_setting("running", False)

    async def _noop(*_args, **_kwargs):
        return None

    monkeypatch.setattr(userbot, "disconnect_for_restore", _noop)
    monkeypatch.setattr(userbot, "start_if_configured", _noop)

    src_meta = tmp_path / "src_meta"
    tgt_meta = tmp_path / "tgt_meta"
    src_meta.mkdir(parents=True)
    tgt_meta.mkdir(parents=True)

    work_dir = None
    try:
        # 源端状态（写入迁移包）
        (cred_paths["openlist_admin.txt"]).unlink(missing_ok=True)
        cred_paths["115_cookie.txt"].write_text("SRC_115_COOKIE", encoding="utf-8")
        cred_paths["tg_session.session"].write_bytes(b"SRC_TG_SESSION")
        cred_paths["secret.key"].write_text("src_secret_key_00001111222233334455", encoding="utf-8")
        auth.clear_secret_cache()
        src_nfo = src_meta / "Movies" / "Demo" / "movie.nfo"
        src_nfo.parent.mkdir(parents=True)
        src_nfo.write_text("SRC_NFO", encoding="utf-8")
        db.set_setting("daily_limit", 88)
        db.set_setting("media_local_meta_dir", str(src_meta))

        work_dir, zip_path, _fname, _manifest = migration_bundle.build_migration_bundle(
            include_credentials=True, meta_mode="all", slim_db=True
        )

        # 目标端状态（待被恢复/回滚）
        tgt_nfo = tgt_meta / "Movies" / "Demo" / "movie.nfo"
        tgt_nfo.parent.mkdir(parents=True)
        tgt_nfo.write_text("TGT_NFO", encoding="utf-8")
        cred_paths["115_cookie.txt"].write_text("TGT_115_COOKIE", encoding="utf-8")
        cred_paths["tg_session.session"].write_bytes(b"TGT_TG_SESSION")
        cred_paths["openlist_admin.txt"].write_text("TGT_STALE_OPENLIST", encoding="utf-8")
        cred_paths["secret.key"].write_text("tgt_secret_key_99998888777766665544", encoding="utf-8")
        auth.clear_secret_cache()
        db.set_setting("daily_limit", 12)
        db.set_setting("media_local_meta_dir", str(tgt_meta))

        yield {
            "cred_paths": cred_paths,
            "src_meta": src_meta,
            "tgt_meta": tgt_meta,
            "tgt_nfo": tgt_nfo,
            "zip_path": zip_path,
            "work_dir": work_dir,
        }
    finally:
        for k, p in cred_paths.items():
            if saved_files[k] is None:
                p.unlink(missing_ok=True)
            else:
                p.write_bytes(saved_files[k])
        auth.clear_secret_cache()
        for k, v in saved_settings.items():
            _restore_setting_raw(k, v)
        db.execute("DELETE FROM settings WHERE key='restore_marker'")
        for row in saved_accounts:
            db.execute("UPDATE accounts SET cookie_file=? WHERE id=?", (row["cookie_file"], row["id"]))
        if work_dir is not None:
            shutil.rmtree(work_dir, ignore_errors=True)


def test_migration_restore_rolls_back_files_and_db_on_db_failure(bundle_env, monkeypatch):
    env = bundle_env
    creds = env["cred_paths"]

    def boom(*_args, **_kwargs):
        # 模拟库已部分写入后失败，回滚快照必须把库与文件一并还原
        db.set_setting("daily_limit", 777)
        db.set_setting("restore_marker", "partial")
        raise RuntimeError("simulated restore failure")

    monkeypatch.setattr(db, "restore_db_snapshot", boom)

    with pytest.raises(RuntimeError, match="simulated restore failure"):
        asyncio.run(migration_bundle.apply_migration_bundle(
            env["zip_path"], restore_credentials=True, restore_meta=True
        ))

    assert creds["115_cookie.txt"].read_text(encoding="utf-8") == "TGT_115_COOKIE"
    assert creds["tg_session.session"].read_bytes() == b"TGT_TG_SESSION"
    assert creds["openlist_admin.txt"].read_text(encoding="utf-8") == "TGT_STALE_OPENLIST"
    assert creds["secret.key"].read_text(encoding="utf-8") == "tgt_secret_key_99998888777766665544"
    assert env["tgt_nfo"].read_text(encoding="utf-8") == "TGT_NFO"
    assert db.get_setting("daily_limit") == 12
    assert db.query("SELECT 1 FROM settings WHERE key='restore_marker'", one=True) is None

    # 临时/备份文件与 stage 目录必须清理干净
    assert _residue_files(config.DATA_DIR, env["tgt_meta"], env["zip_path"].parent) == []
    assert list(env["zip_path"].parent.glob("stage_*")) == []


def test_migration_restore_rolls_back_partial_file_commit(bundle_env, monkeypatch):
    env = bundle_env
    creds = env["cred_paths"]
    real_commit = migration_bundle.commit_staged_files
    calls: list[int] = []

    def flaky_commit(staged, token, records, secure=False):
        if not calls:
            calls.append(1)
            # 先真实提交第一条凭据文件，再模拟磁盘错误中断后续提交
            real_commit(staged[:1], token, records, secure=secure)
            raise OSError("simulated disk full")
        real_commit(staged, token, records, secure=secure)

    monkeypatch.setattr(migration_bundle, "commit_staged_files", flaky_commit)

    with pytest.raises(OSError, match="simulated disk full"):
        asyncio.run(migration_bundle.apply_migration_bundle(
            env["zip_path"], restore_credentials=True, restore_meta=True
        ))

    assert creds["115_cookie.txt"].read_text(encoding="utf-8") == "TGT_115_COOKIE"
    assert creds["tg_session.session"].read_bytes() == b"TGT_TG_SESSION"
    assert creds["openlist_admin.txt"].read_text(encoding="utf-8") == "TGT_STALE_OPENLIST"
    assert env["tgt_nfo"].read_text(encoding="utf-8") == "TGT_NFO"
    assert db.get_setting("daily_limit") == 12
    assert _residue_files(config.DATA_DIR, env["tgt_meta"], env["zip_path"].parent) == []
    assert list(env["zip_path"].parent.glob("stage_*")) == []


def test_migration_restore_success_leaves_no_temp_residue(bundle_env):
    env = bundle_env
    creds = env["cred_paths"]

    result = asyncio.run(migration_bundle.apply_migration_bundle(
        env["zip_path"], restore_credentials=True, restore_meta=True
    ))

    assert result["restored_credentials"] is True
    assert result["restored_meta"] is True
    assert result["meta_files_restored"] == 1
    assert "115_cookie.txt" in result["credential_files"]
    assert creds["115_cookie.txt"].read_text(encoding="utf-8") == "SRC_115_COOKIE"
    assert creds["tg_session.session"].read_bytes() == b"SRC_TG_SESSION"
    assert creds["secret.key"].read_text(encoding="utf-8") == "src_secret_key_00001111222233334455"
    # 包内缺失的旧残余凭据应被清理
    assert not creds["openlist_admin.txt"].exists()
    assert env["tgt_nfo"].read_text(encoding="utf-8") == "SRC_NFO"
    assert db.get_setting("daily_limit") == 88
    assert _residue_files(config.DATA_DIR, env["tgt_meta"], env["zip_path"].parent) == []
    assert list(env["zip_path"].parent.glob("stage_*")) == []
