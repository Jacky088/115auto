"""FastAPI 入口：装配路由、托管前端静态文件、启动后台任务。"""
import asyncio
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

from . import auth, config, database as db, pan115  # noqa: F401
from .api import account, accounts_manage, dedupe, ext, files, manage, media, metrics, strm_gateway, ws
from .core import logstream
from .tg import episode_backfill, polling, userbot
from .worker import bot_commands, jobs, queue_worker

db.init()
_background: list[asyncio.Task] = []

# 请求体上限：未认证端点（如登录）也可被超大 JSON 在小内存 NAS 上直接 OOM；
# 轻量备份放宽到 64MB（与 backup.py _MAX_BACKUP_UPLOAD_BYTES 对齐）；流式全量迁移包端点按磁盘流写控制，放宽到 2GB。
_MAX_BODY_BYTES = 1 * 1024 * 1024
_MAX_BODY_EXEMPT_PREFIXES = ("/api/backup/", "/api/settings/backup/", "/api/media/dedupe/run")
_MAX_BODY_EXEMPT = 64 * 1024 * 1024
_MAX_BUNDLE_PREFIXES = ("/api/backup/bundle/", "/api/settings/backup/bundle/")
_MAX_BUNDLE_BODY_BYTES = 2 * 1024 * 1024 * 1024


def _body_limit_for_path(path: str) -> int:
    if path.startswith(_MAX_BUNDLE_PREFIXES):
        return _MAX_BUNDLE_BODY_BYTES
    if path.startswith(_MAX_BODY_EXEMPT_PREFIXES):
        return _MAX_BODY_EXEMPT
    return _MAX_BODY_BYTES


def _harden_credential_files():
    """启动时收紧凭据文件权限（cookie / JWT 密钥 / TG session）。已存在才处理，尽力而为。"""
    import os
    candidates = [config.COOKIE_FILE, config.SECRET_FILE, auth.INITIAL_PASSWORD_FILE,
                  config.OPENLIST_ADMIN_FILE,
                  config.DB_PATH,
                  config.DB_PATH.with_name(config.DB_PATH.name + "-wal"),
                  config.DB_PATH.with_name(config.DB_PATH.name + "-shm"),
                  config.TG_SESSION_FILE.with_name(config.TG_SESSION_FILE.name + ".session"),
                  config.TG_SESSION_FILE.with_name(config.TG_SESSION_FILE.name + ".session-journal"),
                  config.TG_SESSION_FILE.parent / "tg_login.session",
                  config.TG_SESSION_FILE.parent / "tg_login.session-journal"]
    cookies_dir = config.DATA_DIR / "cookies"
    if cookies_dir.is_dir():
        candidates.extend(cookies_dir.glob("*.txt"))
    candidates.append(config.STRM_PLAY_SECRET_FILE)
    if config.STRM_SECRETS_DIR.is_dir():
        candidates.extend(config.STRM_SECRETS_DIR.glob("*.key"))
    backups_dir = config.DATA_DIR / "backups"
    if backups_dir.is_dir():
        candidates.extend(backups_dir.glob("*"))
    for p in candidates:
        try:
            if p.is_file() and not p.is_symlink():
                os.chmod(p, 0o600)
        except OSError:
            pass


@asynccontextmanager
async def lifespan(app: FastAPI):
    _harden_credential_files()
    auth.ensure_initial_password()
    from .core import migration_bundle
    # 启动阶段同样不阻塞事件循环：磁盘清理与大表 UPDATE 在宿主机负载高时可能耗时较久
    await asyncio.to_thread(migration_bundle.cleanup_stale_tmp_dirs)
    logstream.info("system", "115 自动转存助手启动")
    # 进程重启恢复：上一轮被中断的 running 任务重新排队并计入 attempts，触发重启后重试防重预检
    recovered = await asyncio.to_thread(
        db.execute, "UPDATE transfers SET status='queued', attempts=attempts+1 WHERE status='running'")
    recovered_scrape = await asyncio.to_thread(
        db.execute, "UPDATE media_tasks SET status='queued' WHERE task_kind='scrape'"
                    " AND status='running' AND selected_tmdb_id IS NOT NULL")
    await asyncio.to_thread(
        db.execute, "UPDATE media_tasks SET status='failed', error='进程重启中断，请重新扫描或重试'"
                    " WHERE status='running'")
    queued = (await asyncio.to_thread(
        db.query, "SELECT count(*) c FROM transfers WHERE status='queued'", one=True))["c"]
    if recovered or queued:
        logstream.info("transfer",
                       f"队列恢复：待转存 {queued} 个任务（分享+云下载）；今日已用额度续算不清零，"
                       "额度足时按顺序自动接续")
    if recovered:
        logstream.warn("transfer", f"检测到 {recovered} 个上次中断的转存任务，已重新加入队列")
    # 后台任务
    mode = await asyncio.to_thread(db.get_setting, "tg_mode", "polling")
    if mode in ("polling", "both"):
        _background.append(asyncio.create_task(polling.polling_loop()))
    if mode in ("userbot", "both"):
        await userbot.start_if_configured()
    else:
        await asyncio.to_thread(db.set_setting, "userbot_ok", False)
    _background.append(queue_worker.restart_worker_task())
    _background.append(asyncio.create_task(jobs.health_check_loop()))
    _background.append(asyncio.create_task(jobs.log_cleanup_loop()))
    _background.append(asyncio.create_task(jobs.offline_check_loop()))
    _background.append(asyncio.create_task(episode_backfill.episode_backfill_loop()))
    _background.append(asyncio.create_task(jobs.digest_loop()))
    _background.append(asyncio.create_task(jobs.auto_backup_loop()))
    _background.append(asyncio.create_task(jobs.tg_notify_worker()))
    _background.append(asyncio.create_task(bot_commands.bot_command_loop()))
    _background.append(asyncio.create_task(jobs.auto_move_loop()))
    _background.append(asyncio.create_task(jobs.openlist_status_loop()))
    from .worker import media_worker
    _background.append(asyncio.create_task(media_worker.media_organize_loop()))
    if recovered_scrape:
        q_aids = await asyncio.to_thread(
            db.query,
            "SELECT DISTINCT account_id FROM media_tasks WHERE task_kind='scrape' AND status='queued' ORDER BY account_id ASC",
        )
        for r in (q_aids or [{"account_id": 1}]):
            media_worker.schedule_commit_runner_if_idle(account_id=int(r["account_id"] or 1))
    yield
    # 优雅停机：先取消后台任务并等待退出，再断开 Userbot —— 保证 Telethon session
    # 与 SQLite（WAL）完整落盘，避免强杀后 session 文件损坏需要重新登录
    to_wait = list(_background)
    for t in to_wait:
        t.cancel()
    wt = queue_worker.get_worker_task()
    if wt and not wt.done():
        wt.cancel()
        if wt not in to_wait:
            to_wait.append(wt)
    if to_wait:
        await asyncio.gather(*to_wait, return_exceptions=True)
    _background.clear()
    await userbot.disconnect_for_restore()


app = FastAPI(title="115 自动转存助手", lifespan=lifespan,
              docs_url="/docs" if config.OPENAPI_ENABLED else None,
              redoc_url="/redoc" if config.OPENAPI_ENABLED else None,
              openapi_url="/openapi.json" if config.OPENAPI_ENABLED else None)


class _BodyTooLarge(BaseException):
    """请求体超过上限（在读取阶段触发，避免 chunked 绕过 Content-Length 检查）。

    继承 BaseException 而非 Exception：FastAPI 解析请求体时会把 Exception 统一包成
    400（There was an error parsing the body），从而吞掉本信号；BaseException 不会被
    其 `except Exception` 捕获，可稳定返回 413。
    """


class _BodyLimitMiddleware:
    """按实际读取字节数限制请求体，防止无 Content-Length 的 chunked 请求打爆内存。"""

    def __init__(self, app, limit: int = _MAX_BODY_BYTES,
                 exempt_prefixes: tuple = _MAX_BODY_EXEMPT_PREFIXES,
                 exempt_limit: int = _MAX_BODY_EXEMPT):
        self.app = app
        self.limit = limit
        self.exempt_prefixes = exempt_prefixes
        self.exempt_limit = exempt_limit

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        path = scope.get("path", "")
        limit = _body_limit_for_path(path)
        received = 0

        async def limited_receive():
            nonlocal received
            message = await receive()
            if message.get("type") == "http.request":
                received += len(message.get("body") or b"")
                if received > limit:
                    raise _BodyTooLarge()
            return message

        try:
            await self.app(scope, limited_receive, send)
        except _BodyTooLarge:
            try:
                response = JSONResponse({"detail": "请求体过大"}, status_code=413)
                await response(scope, receive, send)
            except RuntimeError:
                pass  # 响应已开始发送，无法再改写状态码，直接结束


app.add_middleware(_BodyLimitMiddleware)
# 对 JS/CSS/HTML/JSON 等大响应启用 GZip 压缩（Starlette 自动跳过 zip/图片/woff2/SSE，大块转线程池不阻塞事件循环）
app.add_middleware(GZipMiddleware, minimum_size=1024, compresslevel=6)


@app.middleware("http")
async def security_headers(request, call_next):
    """基础安全响应头 + 请求体上限：防 MIME 嗅探 / 防 iframe 嵌套 / 限制 Referer 外泄 /
    防未认证端点被超大 JSON OOM。不加严格 CSP（Element Plus 依赖内联样式，SPA 场景收错会白屏）。
    """
    limit = _body_limit_for_path(request.url.path)
    cl = request.headers.get("content-length")
    if cl and cl.isdigit() and int(cl) > limit:
        return JSONResponse({"detail": "请求体过大"}, status_code=413)
    from .api.deps import resolve_request_account_id
    from .pan115 import manager as _pan_mgr
    tok = _pan_mgr.current_account_id.set(resolve_request_account_id(request))
    try:
        resp = await call_next(request)
    finally:
        _pan_mgr.current_account_id.reset(tok)
    # 升级友好缓存策略：index.html 不缓存（发版后浏览器立即拿到新资产清单，避免旧清单
    # 引用已不存在的哈希文件名导致白屏）；/assets/ 文件名带内容哈希，可安全永久缓存；
    # PWA sw.js 强制不走 HTTP 缓存以确保版本及时检测更新，并设置 Service-Worker-Allowed
    if request.url.path in ("/", "/index.html"):
        resp.headers.setdefault("Cache-Control", "no-cache, no-store, must-revalidate")
    elif request.url.path == "/sw.js":
        resp.headers["Cache-Control"] = "no-cache, no-store, must-revalidate"
        resp.headers.setdefault("Service-Worker-Allowed", "/")
    elif request.url.path == "/manifest.webmanifest":
        resp.headers.setdefault("Cache-Control", "no-cache")
    elif request.url.path in ("/favicon.svg", "/icon-192.png", "/icon-512.png", "/icon-maskable-512.png", "/apple-touch-icon.png"):
        resp.headers.setdefault("Cache-Control", "no-cache, must-revalidate")
    elif request.url.path.startswith("/assets/"):
        resp.headers.setdefault("Cache-Control", "public, max-age=31536000, immutable")
    resp.headers.setdefault("X-Content-Type-Options", "nosniff")
    resp.headers.setdefault("X-Frame-Options", "DENY")
    resp.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
    # CSP：脚本只允许同源打包产物；Element Plus 依赖内联样式，样式保留 unsafe-inline。
    # 不启用 unsafe-eval（Vue 为构建期编译），兼顾 XSS 缓解与页面正常渲染。
    # connect-src 仅 'self'：WS 日志流为同源连接，不再放行任意 ws:/wss: 主机
    #（万一出现 XSS，不给数据外传通道）
    resp.headers.setdefault(
        "Content-Security-Policy",
        "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
        "img-src 'self' data: blob:; font-src 'self' data:; "
        "connect-src 'self'; object-src 'none'; base-uri 'self'; "
        "frame-ancestors 'none'")
    return resp


app.include_router(manage.router)
app.include_router(media.router)
app.include_router(media.poster_router)
app.include_router(strm_gateway.play_router)
app.include_router(dedupe.router)
app.include_router(ext.router)
app.include_router(account.router)
app.include_router(accounts_manage.router)
app.include_router(files.router)
app.include_router(ws.router)
app.include_router(metrics.router)


@app.get("/api/health")
def health():
    return {"ok": True, "version": config.APP_VERSION}


# 前端静态文件（Docker 构建 / 本地 npm run build 后存在）
if config.STATIC_DIR.exists():
    app.mount("/", StaticFiles(directory=config.STATIC_DIR, html=True), name="static")
else:
    @app.get("/")
    async def _no_frontend():
        return JSONResponse({"msg": "前端未构建：请运行 npm run build，或使用 Docker 镜像"})
