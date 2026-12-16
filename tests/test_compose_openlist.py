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
    # 默认仅绑定回环地址、OpenList 默认非 root 运行（需要显式 opt-in 才对外暴露）
    assert "${PAN_BIND_IP:-127.0.0.1}:38080:8000" in compose_text
    assert "${OPENLIST_BIND_IP:-127.0.0.1}:${OPENLIST_PORT:-5244}:5244" in compose_text
    assert "PUID=${OPENLIST_PUID:-1000}" in compose_text
    assert "PGID=${OPENLIST_PGID:-1000}" in compose_text
    assert "${OPENLIST_PUID:-0}" not in compose_text
    assert "${OPENLIST_PGID:-0}" not in compose_text

    env_text = Path(".env.example").read_text(encoding="utf-8")
    assert "PAN_BIND_IP=127.0.0.1" in env_text
    assert "OPENLIST_BIND_IP=127.0.0.1" in env_text
    assert "OPENLIST_PUID=1000" in env_text
    assert "OPENLIST_PGID=1000" in env_text
