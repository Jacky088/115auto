"""校验 docker-compose.yml 中 openlist 服务配置符合安全与隔离规范。"""
from pathlib import Path


def test_compose_openlist_service_spec():
    compose_text = Path("docker-compose.yml").read_text(encoding="utf-8")
    assert "openlist:" in compose_text
    assert 'profiles: ["openlist"]' in compose_text
    assert "openlistteam/openlist:" in compose_text
    assert "openlistteam/openlist:latest" not in compose_text
    assert "./openlist_data:/opt/openlist/data" in compose_text
    assert "OPENLIST_PASSWORD" not in compose_text
    # 默认监听所有网卡（装好即可 IP:38080 直连测试）；配置反代后由 PAN_BIND_IP=127.0.0.1 收紧
    assert "${PAN_BIND_IP:-0.0.0.0}:38080:8000" in compose_text
    assert "PAN_BIND_IP=${PAN_BIND_IP:-0.0.0.0}" in compose_text
    assert "${OPENLIST_BIND_IP:-127.0.0.1}:${OPENLIST_PORT:-5244}:5244" in compose_text
    assert "PUID=${OPENLIST_PUID:-1000}" in compose_text
    assert "PGID=${OPENLIST_PGID:-1000}" in compose_text
    assert "${OPENLIST_PUID:-0}" not in compose_text
    assert "${OPENLIST_PGID:-0}" not in compose_text

    env_text = Path(".env.example").read_text(encoding="utf-8")
    assert "PAN_BIND_IP=0.0.0.0" in env_text
    assert "OPENLIST_BIND_IP=127.0.0.1" in env_text
    assert "OPENLIST_PUID=1000" in env_text
    assert "OPENLIST_PGID=1000" in env_text

    # 启动日志按 PAN_BIND_IP 分别提示「仅本机回环」与「所有网卡直连（明文 HTTP）」
    entry_text = Path("docker-entrypoint.sh").read_text(encoding="utf-8")
    assert "PAN_BIND_IP" in entry_text
    assert "127.0.0.1|localhost|::1)" in entry_text
    assert "HTTPS" in entry_text
