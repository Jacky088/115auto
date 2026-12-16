"""发版打包脚本：--out 必须落到指定路径。

历史缺陷：脚本把输出路径硬编码为 Windows 桌面路径，CI 传入的 `--out dist/115autosave.zip`
被忽略，导致 GitHub Release 只有 APK、没有整包 zip。此用例用最小伪仓库做封闭验证，
不依赖前端预构建产物，防止回归。
"""
from __future__ import annotations

import importlib.util
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "scripts" / "package_release.py"


def _load_module():
    spec = importlib.util.spec_from_file_location("package_release", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(mod)
    return mod


def _make_fake_repo(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    (root / "backend" / "static" / "assets").mkdir(parents=True)
    (root / "Dockerfile").write_text("FROM scratch\n", encoding="utf-8")
    (root / "docker-compose.yml").write_text("services: {}\n", encoding="utf-8")
    (root / "docker-entrypoint.sh").write_text("#!/bin/sh\n", encoding="utf-8", newline="\n")
    (root / "backend" / "main.py").write_text("app = None\n", encoding="utf-8")
    (root / "backend" / "requirements.lock").write_text("fastapi\n", encoding="utf-8")
    (root / "backend" / "static" / "index.html").write_text(
        '<script src="/assets/app.js"></script>\n', encoding="utf-8"
    )
    (root / "backend" / "static" / "assets" / "app.js").write_text("console.log(1)\n", encoding="utf-8")
    # 本地 Playwright 产物必须被排除（曾因漏排除被打进本地构建的发版包）
    (root / "web" / "test-results").mkdir(parents=True)
    (root / "web" / "test-results" / ".last-run.json").write_text('{"status":"passed"}\n', encoding="utf-8")
    (root / "web" / "playwright-report").mkdir(parents=True)
    (root / "web" / "playwright-report" / "index.html").write_text("<html></html>\n", encoding="utf-8")
    # 本地助手会话工作记忆不得随发行包分发
    (root / ".workbuddy-ai" / "memory").mkdir(parents=True)
    (root / ".workbuddy-ai" / "memory" / "2026-12-16.md").write_text("local notes\n", encoding="utf-8")
    return root


def test_parse_args_honors_out(tmp_path: Path):
    mod = _load_module()
    out = tmp_path / "pkg" / "115autosave.zip"
    assert mod.parse_args(["--out", str(out)]).out == out


def test_build_zip_writes_to_requested_path(tmp_path: Path, monkeypatch):
    mod = _load_module()
    fake_root = _make_fake_repo(tmp_path)
    monkeypatch.setattr(mod, "ROOT_DIR", fake_root)
    monkeypatch.setattr(mod, "preflight_check", lambda: "9.9.9")

    out = tmp_path / "pkg" / "115autosave.zip"
    mod.build_zip(out)

    assert out.is_file() and out.stat().st_size > 0
    with zipfile.ZipFile(out) as zf:
        names = set(zf.namelist())
    assert "Dockerfile" in names
    assert "backend/static/index.html" in names
    # 测试产物不得入包
    assert not any("test-results" in n or "playwright-report" in n for n in names)
    # 本地会话记忆不得入包
    assert not any(n.startswith(".workbuddy-ai/") for n in names)
