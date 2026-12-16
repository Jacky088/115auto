"""测试 OpenList API 路由：鉴权、密码文件 0600 落盘、节流与关闭状态零出站请求。"""
import os
from unittest.mock import patch

from fastapi.testclient import TestClient

from backend import auth, config, database as db
from backend.api.media import openlist as ol_api
from backend.main import app


def _auth_headers() -> dict[str, str]:
    tok = auth.make_token("admin")
    return {"Authorization": f"Bearer {tok}"}


def test_openlist_api_security_and_throttle(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "OPENLIST_ADMIN_FILE", tmp_path / "openlist_admin.txt")
    db.init()
    db.set_setting("media_openlist_enabled", False)
    ol_api._last_action_at.clear()

    client = TestClient(app)

    # 未登录 401
    assert client.get("/api/media/openlist/status").status_code == 401

    headers = _auth_headers()
    # 关闭开关时，/probe 不发任何出站请求
    with patch("backend.openlist.client.OpenListClient.ping") as mock_ping:
        r = client.post("/api/media/openlist/probe", headers=headers)
        assert r.status_code == 200
        assert r.json()["enabled"] is False
        assert mock_ping.call_count == 0

    # 连续 /probe 触发 429 节流
    r2 = client.post("/api/media/openlist/probe", headers=headers)
    assert r2.status_code == 429

    # 保存凭据：成功后落盘 openlist_admin.txt（且不返回明文）
    with patch("backend.openlist.client.OpenListClient.login", return_value="jwt-ok"):
        rc = client.post(
            "/api/media/openlist/credentials",
            json={"username": "admin", "password": "MyStrongPassword!", "internal_url": "http://openlist:5244"},
            headers=headers,
        )
    assert rc.status_code == 200
    assert rc.json()["configured"] is True
    assert "MyStrongPassword!" not in rc.text
    assert config.OPENLIST_ADMIN_FILE.exists()
    if os.name == "posix":
        assert (config.OPENLIST_ADMIN_FILE.stat().st_mode & 0o777) == 0o600

    rg = client.get("/api/media/openlist/credentials", headers=headers)
    assert rg.status_code == 200
    assert rg.json() == {"configured": True, "username": "admin", "need_2fa": False}

    # /config 返回与前端表单一致的 media_openlist_* 键，且不含任何密钥明文
    db.set_setting("media_openlist_internal_url", "http://openlist:5244")
    db.set_setting("media_openlist_username", "admin")
    rc2 = client.get("/api/media/openlist/config", headers=headers)
    assert rc2.status_code == 200
    body = rc2.json()
    assert body["media_openlist_internal_url"] == "http://openlist:5244"
    assert body["media_openlist_username"] == "admin"
    assert "internal_url" not in body
    assert "MyStrongPassword!" not in rc2.text
    db.set_setting("media_openlist_internal_url", "")
    db.set_setting("media_openlist_username", "")
    db.set_setting("media_openlist_enabled", False)
