"""发版打包脚本：--out 必须落到指定路径。

历史缺陷：脚本把输出路径硬编码为 Windows 桌面路径，CI 传入的 `--out dist/115autosave.zip`
被忽略，导致 GitHub Release 只有 APK、没有整包 zip。此用例防止回归。
"""
from __future__ import annotations

import subprocess
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def test_package_release_honors_out(tmp_path: Path):
    out = tmp_path / "pkg" / "115autosave.zip"
    proc = subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "package_release.py"), "--out", str(out)],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        timeout=180,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert out.is_file() and out.stat().st_size > 0

    with zipfile.ZipFile(out) as zf:
        names = set(zf.namelist())
    assert "Dockerfile" in names
    assert "backend/static/index.html" in names
    assert not any(n.startswith(("data/", ".git/")) for n in names)
