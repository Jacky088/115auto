"""安全校验与性能/可观测性优化回归测试。"""
from __future__ import annotations

from unittest.mock import MagicMock, patch

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from backend import auth, database as db
from backend.api.manage import settings as settings_api
from backend.core import url_safety
from backend.core.webdav import WebDAVClient
from backend.main import app
from backend.worker.bot import dispatch


@pytest.fixture(autouse=True)
def _init_db():
    db.init()
    yield


def test_outbound_url_validation_blocks_loopback_dns_and_allows_lan(monkeypatch):
    # 离线 CI 环境无外网 DNS，确定性模拟公网解析结果
    monkeypatch.setattr(
        url_safety.socket,
        "getaddrinfo",
        lambda host, port=None, *a, **kw: [(2, 1, 6, "", ("93.184.216.34", 0))],
    )
    assert url_safety.validate_outbound_http_url("https://api.day.app/key", "bark_url") == "https://api.day.app/key"
    assert url_safety.validate_outbound_http_url("http://192.168.1.50:8080", "ntfy_url") == "http://192.168.1.50:8080"

    for bad in (
        "http://127.0.0.1/hook",
        "http://localhost/hook",
        "http://[::1]/hook",
        "http://169.254.169.254/latest/meta-data",
        "ftp://example.com/hook",
    ):
        with pytest.raises(ValueError):
            url_safety.validate_outbound_http_url(bad, "webhook_url")

    # 域名解析到回环/链路本地也必须拦截（防 DNS 绕过）
    monkeypatch.setattr(
        url_safety.socket,
        "getaddrinfo",
        lambda host, port: [(2, 1, 6, "", ("127.0.0.1", 0))],
    )
    with pytest.raises(ValueError):
        url_safety.validate_outbound_http_url("https://evil.example/hook", "webhook_url")

    monkeypatch.setattr(
        url_safety.socket,
        "getaddrinfo",
        lambda host, port: [(2, 1, 6, "", ("169.254.169.254", 0))],
    )
    with pytest.raises(ValueError):
        url_safety.validate_outbound_http_url("https://metadata.example/hook", "webhook_url")


def test_norm_setting_url_and_delays_validation(monkeypatch):
    assert settings_api._norm_setting("bark_url", "http://192.168.1.2:8080/") == "http://192.168.1.2:8080"
    with pytest.raises(HTTPException):
        settings_api._norm_setting("bark_url", "http://127.0.0.1:8080")
    with pytest.raises(HTTPException):
        settings_api._norm_setting("webhook_url", "ftp://bad")

    # 域名解析到回环同样在保存设置时被拒绝
    monkeypatch.setattr(
        url_safety.socket,
        "getaddrinfo",
        lambda host, port: [(2, 1, 6, "", ("127.0.0.1", 0))],
    )
    with pytest.raises(HTTPException):
        settings_api._norm_setting("ntfy_url", "https://notify.example.com")

    assert settings_api._norm_setting("verify_receive_delays", [0, 2.5, 60]) == [0, 2.5, 60]
    for bad in ([], [61], [-1], [True], "2", [1, 2, 3, 4, 5, 6]):
        with pytest.raises(HTTPException):
            settings_api._norm_setting("verify_receive_delays", bad)

    # 尾部兜底仅接受基础标量类型，防止对象被隐式 str() 成脏配置
    assert settings_api._norm_setting("notify_chat_id", 12345) == "12345"
    with pytest.raises(HTTPException):
        settings_api._norm_setting("notify_chat_id", {"bad": "object"})


def test_webdav_api_hides_internal_error_details():
    token = auth.make_token("admin")
    headers = {"Authorization": f"Bearer {token}"}
    fake = MagicMock()
    fake.list_backups.side_effect = RuntimeError("INTERNAL_SECRET http://user:pass@10.0.0.1")
    fake.delete_file.side_effect = RuntimeError("INTERNAL_SECRET_DELETE")
    client = TestClient(app)
    with patch("backend.core.webdav.create_configured_client", return_value=fake):
        r_list = client.get("/api/backup/webdav/list", headers=headers)
        r_del = client.delete("/api/backup/webdav/file?filename=autosave_auto_20260101_000000.zip", headers=headers)
    assert r_list.status_code == 502
    assert "INTERNAL_SECRET" not in r_list.json()["detail"]
    assert r_del.status_code == 500
    assert "INTERNAL_SECRET_DELETE" not in r_del.json()["detail"]


def test_webdav_core_error_message_sanitized():
    client = WebDAVClient("https://dav.example.com", "user", "pass", "/Backups")

    class _Boom:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def request(self, *args, **kwargs):
            raise RuntimeError("INTERNAL_SECRET_SOCKET")

    with patch.object(client, "_client", return_value=_Boom()):
        res = client.test_connection()
    assert res["ok"] is False
    assert "INTERNAL_SECRET_SOCKET" not in res["message"]


def test_bot_error_replies_do_not_echo_exceptions():
    with patch("backend.api.manage.system_start", side_effect=RuntimeError("INTERNAL_SECRET_START")):
        reply = dispatch._system_start()
    assert "INTERNAL_SECRET_START" not in reply

    with patch("backend.api.manage.system_start", side_effect=HTTPException(400, "系统正在运行中")):
        reply2 = dispatch._system_start()
    assert "系统正在运行中" in reply2


def test_cloudflare_trusted_proxy_and_spoof_rejection(monkeypatch):
    from types import SimpleNamespace

    from backend import config
    from backend.api.manage import _common

    def _req(remote_ip: str, headers: dict[str, str]):
        return SimpleNamespace(
            client=SimpleNamespace(host=remote_ip),
            headers=headers,
            url=SimpleNamespace(scheme="http"),
        )

    # 未配置可信代理时，伪造 CF-Connecting-IP 不得生效
    monkeypatch.setattr(config, "TRUSTED_PROXIES", ())
    spoof = _req("8.8.8.8", {"cf-connecting-ip": "1.2.3.4", "x-forwarded-proto": "https"})
    assert _common._client_ip(spoof) == "8.8.8.8"
    assert _common._is_https(spoof) is False

    # 启用内置 Cloudflare 回源段后，来自 CF IP 的请求正确解析 CF-Connecting-IP 与 HTTPS
    monkeypatch.setattr(config, "TRUSTED_PROXIES", config._CLOUDFLARE_PROXIES)
    cf_req = _req("104.16.1.2", {"cf-connecting-ip": "203.0.113.9", "x-forwarded-proto": "https"})
    assert _common._client_ip(cf_req) == "203.0.113.9"
    assert _common._is_https(cf_req) is True
    # 非 CF 源仍不可伪造
    assert _common._client_ip(spoof) == "8.8.8.8"


def test_doctor_warns_on_plain_http_direct_access(monkeypatch):
    """默认放开直连便于测试：远程明文 HTTP 访问时自检提醒切换 HTTPS 反代并收紧监听。"""
    from types import SimpleNamespace

    from backend.api import manage
    from backend.pan115 import client as pan

    monkeypatch.setattr(pan, "check_login", lambda force=False: {"ok": True, "name": "tester"})
    monkeypatch.setattr(pan, "space_info", lambda force=False: {"total": 100, "use": 10, "free": 90})

    def _proxy_check(remote_ip: str, scheme: str, headers: dict | None = None):
        req = SimpleNamespace(
            client=SimpleNamespace(host=remote_ip),
            headers=headers or {},
            url=SimpleNamespace(scheme=scheme),
        )
        res = manage.system_doctor(req)
        return next(c for c in res["checks"] if c["id"] == "proxy_trust")

    remote_http = _proxy_check("203.0.113.9", "http")
    assert remote_http["status"] == "warn"
    assert "PAN_BIND_IP=127.0.0.1" in remote_http["detail"]
    # 本机回环访问或已启用 HTTPS 时不告警
    assert _proxy_check("127.0.0.1", "http")["status"] == "ok"
    assert _proxy_check("203.0.113.9", "https")["status"] == "ok"
    # 经 Cloudflare 小黄云（橙云）HTTPS 回源：容器内 scheme 仍是 http，但 X-Forwarded-Proto=https
    # 且直连来源命中默认信任的 CF 回源段，不应误报明文告警
    from backend import config

    monkeypatch.setattr(config, "TRUSTED_PROXIES", config._CLOUDFLARE_PROXIES)
    cf_https = _proxy_check(
        "104.16.1.2", "http",
        {"cf-connecting-ip": "198.51.100.7", "x-forwarded-proto": "https"},
    )
    assert cf_https["status"] == "ok"
