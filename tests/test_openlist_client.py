"""测试 OpenList 只读客户端：登录、2FA、401 单次重登、退避、脱敏与 SSRF 防护。"""
from unittest.mock import patch

import pytest

from backend.openlist.client import (
    OpenListAuthError,
    OpenListClient,
    OpenListNeed2FA,
    _as_bool,
    _as_int,
    validate_internal_url,
)


def test_settings_coercion_helpers():
    """数据库设置被改坏时应回退默认值，而不是抛异常或把 "false" 当 True。"""
    assert _as_int("abc", 8, 3, 30) == 8
    assert _as_int(99999, 300, 60, 3600) == 3600
    assert _as_int(None, 8, 3, 30) == 8
    assert _as_bool("false", True) is False
    assert _as_bool("0", True) is False
    assert _as_bool("true", False) is True
    assert _as_bool("2", False) is False
    assert _as_bool(1, False) is True


def test_validate_internal_url_ssrf_and_allowlist():
    assert validate_internal_url("http://openlist:5244/") == "http://openlist:5244"
    assert validate_internal_url("http://127.0.0.1:5244") == "http://127.0.0.1:5244"
    with pytest.raises(ValueError):
        validate_internal_url("http://169.254.169.254/latest/meta-data")
    with pytest.raises(ValueError):
        validate_internal_url("http://0.0.0.0:5244")
    with pytest.raises(ValueError):
        validate_internal_url("ftp://openlist:5244")


def test_login_2fa_and_auth_error(monkeypatch):
    cli = OpenListClient("http://openlist:5244", "admin", "secret")
    monkeypatch.setattr(cli, "_throttle_and_backoff", lambda: None)

    def _mock_2fa(method, path, **kw):
        raise OpenListNeed2FA("need 2fa")

    monkeypatch.setattr(cli, "_http_call", _mock_2fa)
    with pytest.raises(OpenListNeed2FA):
        cli.login()

    def _mock_bad(method, path, **kw):
        raise OpenListAuthError("bad password")

    monkeypatch.setattr(cli, "_http_call", _mock_bad)
    with pytest.raises(OpenListAuthError):
        cli.login()


def test_401_single_relogin_and_no_infinite_loop(monkeypatch):
    cli = OpenListClient("http://openlist:5244", "admin", "secret")
    monkeypatch.setattr(cli, "_throttle_and_backoff", lambda: None)
    login_calls = 0

    def _fake_login(otp_code=""):
        nonlocal login_calls
        login_calls += 1
        cli._token = f"tok_{login_calls}"
        cli._token_at = 1e12
        return cli._token

    monkeypatch.setattr(cli, "login", _fake_login)
    calls = 0

    def _always_401(method, path, **kw):
        nonlocal calls
        calls += 1
        raise OpenListAuthError("expired")

    monkeypatch.setattr(cli, "_http_call", _always_401)
    cli._token = "init_tok"
    cli._token_at = 1e12

    with pytest.raises(OpenListAuthError):
        cli.storage_list()

    assert calls == 2
    assert login_calls == 1


def test_backoff_sequence_capped():
    cli = OpenListClient("http://openlist:5244", "admin", "secret")
    delays = []
    with patch("backend.openlist.client.time.monotonic", return_value=100.0):
        for _ in range(8):
            cli._record_fail()
            delays.append(cli._backoff_until - 100.0)
    assert delays == [1.0, 2.0, 4.0, 8.0, 16.0, 32.0, 60.0, 60.0]
    assert cli.degraded is True


def test_storage_list_strips_sensitive_addition(monkeypatch):
    cli = OpenListClient("http://openlist:5244", "admin", "secret")
    monkeypatch.setattr(
        cli,
        "_authed_call",
        lambda m, p, **kw: {
            "code": 200,
            "data": {
                "content": [
                    {
                        "id": "st-1",
                        "mount_path": "/115-acc1",
                        "driver": "115 Open",
                        "status": "work",
                        "remark": "主力",
                        "addition": '{"refresh_token":"SECRET_RT","access_token":"SECRET_AT"}',
                    }
                ]
            },
        },
    )
    items = cli.storage_list()
    assert len(items) == 1
    raw = str(items)
    assert "addition" not in raw
    assert "SECRET_RT" not in raw
    assert "SECRET_AT" not in raw
