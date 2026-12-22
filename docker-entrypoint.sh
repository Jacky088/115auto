#!/bin/sh
# 容器入口：以 root 启动时把数据卷属主修好，再用非 root 用户运行（Linux bind 挂载兼容）。
# 已通过 user:/user 指定非 root 运行时，直接透传。
set -e

# 统一 HOME 到数据卷内：p115client 在 import 时就会往 ~/.p115client.cache.d 写缓存目录
# （const.py 硬编码 ~ 展开）。降权到 app 用户时若继承 root 的 HOME=/root 会
# Permission denied 导致 115 Cookie 校验全挂；放进数据卷还能顺带持久化缓存。
export HOME="/app/data/home"
mkdir -p "$HOME" 2>/dev/null || true

# 端口映射由 compose 的 PAN_BIND_IP 决定（默认 0.0.0.0，可直接用服务器IP:38080 访问）：
# 容器内始终监听 0.0.0.0 以兼容 bridge 映射；配置 HTTPS 反代后请在 .env 设 PAN_BIND_IP=127.0.0.1。
case "${PAN_BIND_IP:-0.0.0.0}" in
    127.0.0.1|localhost|::1)
        echo "[entrypoint] 当前仅监听本机回环（PAN_BIND_IP=${PAN_BIND_IP}），请通过本机反向代理或 SSH 隧道访问"
        ;;
    *)
        echo "[entrypoint] 当前监听 ${PAN_BIND_IP:-0.0.0.0}，可直接通过 http://<服务器IP>:38080 访问（明文 HTTP）；公网使用请在测试完成后配置 HTTPS 反向代理，并在 .env 写入 PAN_BIND_IP=127.0.0.1 后执行 docker compose up -d 收紧暴露范围"
        ;;
esac

if [ "$(id -u)" = "0" ]; then
    # 仅在顶层或 HOME 属主不是 app(1000) 时才递归修复，避免大体积 media_meta 目录拖慢重启
    if [ "$(stat -c '%u:%g' /app/data 2>/dev/null || echo '')" != "1000:1000" ] \
       || [ "$(stat -c '%u:%g' "$HOME" 2>/dev/null || echo '')" != "1000:1000" ]; then
        chown -R app:app /app/data 2>/dev/null || true
    fi
    exec setpriv --reuid=app --regid=app --clear-groups \
        python -m uvicorn backend.main:app --host 0.0.0.0 --port 8000
fi

exec python -m uvicorn backend.main:app --host 0.0.0.0 --port 8000
