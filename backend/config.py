"""全局配置：路径与环境变量。其余可变配置一律存 SQLite settings 表，网页可改。"""
import os
from pathlib import Path

APP_VERSION = "3.1.0"  # 展示于网页页脚与 /api/version，随发行包更新

BASE_DIR = Path(__file__).resolve().parent.parent
BACKEND_DIR = Path(__file__).resolve().parent
DATA_DIR = Path(os.environ.get("DATA_DIR", BASE_DIR / "data"))
STATIC_DIR = BACKEND_DIR / "static"
DB_PATH = DATA_DIR / "app.db"
COOKIE_FILE = DATA_DIR / "115_cookie.txt"
LOG_DIR = DATA_DIR / "logs"
MEDIA_META_DIR = DATA_DIR / "media_meta"
TG_SESSION_FILE = DATA_DIR / "tg_session"
SECRET_FILE = DATA_DIR / "secret.key"
OPENLIST_ADMIN_FILE = DATA_DIR / "openlist_admin.txt"
STRM_PLAY_SECRET_FILE = DATA_DIR / "strm_play_secret.key"
STRM_SECRETS_DIR = DATA_DIR / "strm_secrets"

WEB_USERNAME = os.environ.get("WEB_USERNAME", "admin")
WEB_PASSWORD = os.environ.get("WEB_PASSWORD", "admin123")

# 开发用开关：默认关闭 OpenAPI 文档（/docs、/redoc、/openapi.json），生产环境保持不暴露；
# 本地调试时设置 OPENAPI_ENABLED=1 即可开启。
OPENAPI_ENABLED = os.environ.get("OPENAPI_ENABLED", "").strip().lower() in ("1", "true", "yes", "on")

# Cloudflare 官方回源 IPv4/IPv6 段（默认开启信任，设 TRUST_CLOUDFLARE=0 可关闭）
_CLOUDFLARE_PROXIES = (
    "173.245.48.0/20", "103.21.244.0/22", "103.22.200.0/22", "103.31.4.0/22",
    "141.101.64.0/18", "108.162.192.0/18", "190.93.240.0/20", "188.114.96.0/20",
    "197.234.240.0/22", "198.41.128.0/17", "162.158.0.0/15", "104.16.0.0/13",
    "104.24.0.0/14", "172.64.0.0/13", "131.0.72.0/22",
    "2400:cb00::/32", "2606:4700::/32", "2803:f800::/32", "2405:b500::/32",
    "2405:8100::/32", "2a06:98c0::/29", "2c0f:f248::/32",
)
TRUST_CLOUDFLARE = os.environ.get("TRUST_CLOUDFLARE", "1").strip().lower() in ("1", "true", "yes", "on")

# 可信反向代理（逗号分隔 IP/CIDR）。只有直连来源命中此列表时才解析 X-Forwarded-For / CF-Connecting-IP，
# 否则一律使用 socket 来源地址，防止客户端伪造请求头绕过登录限速。
TRUSTED_PROXIES = tuple(
    p.strip() for p in os.environ.get("TRUSTED_PROXIES", "").split(",") if p.strip()
) + (_CLOUDFLARE_PROXIES if TRUST_CLOUDFLARE else ())

def secure_dir(p: "Path") -> None:
    """收紧数据/日志目录权限（Linux 下 700），避免同机其他用户读取数据卷。"""
    try:
        os.chmod(p, 0o700)
    except OSError:
        pass


for d in (DATA_DIR, LOG_DIR, MEDIA_META_DIR):
    d.mkdir(parents=True, exist_ok=True)
    secure_dir(d)


def _ensure_writable_home(posix: bool | None = None) -> None:
    """HOME 兜底（仅 POSIX/容器场景）：p115client 在模块 import 时就会往
    ~/.p115client.cache.d 写缓存目录（const.py 硬编码 ~ 展开，无法用参数改路径）。
    若进程 HOME 指向不可写目录（如容器降权后残留 root 的 /root），115 客户端会整体
    初始化失败，表现为 Cookie「失效」、重新导入也报 Permission denied。
    这里在所有模块导入 p115client 之前检查 HOME：不可写则改指 DATA_DIR/home 并建目录。
    """
    import os
    if posix is None:
        posix = os.name == "posix"
    if not posix:
        return  # Windows 开发环境权限模型不同，不做处理
    home = os.environ.get("HOME", "")
    if home:
        try:
            (Path(home) / ".p115client.cache.d").mkdir(parents=True, exist_ok=True)
            return  # HOME 可写，维持原状
        except OSError:
            pass
    fallback = DATA_DIR / "home"
    try:
        fallback.mkdir(parents=True, exist_ok=True)
        os.environ["HOME"] = str(fallback)
    except OSError:
        pass  # 数据卷也不可写：维持原状，让后续错误保持原样便于排查


_ensure_writable_home()


def write_secret_file(p: "Path", data: "str | bytes") -> None:
    """以 0600 权限原子写入敏感凭据文件（同目录临时文件 + fsync + replace），消除明文权限窗口与截断风险。"""
    p.parent.mkdir(parents=True, exist_ok=True)
    raw = data.encode("utf-8") if isinstance(data, str) else bytes(data)
    tmp = p.with_name(f".{p.name}.{os.getpid()}.tmp")
    flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC
    fd = os.open(str(tmp), flags, 0o600)
    try:
        try:
            with os.fdopen(fd, "wb") as f:
                fd = -1
                f.write(raw)
                f.flush()
                try:
                    os.fsync(f.fileno())
                except OSError:
                    pass
        finally:
            if fd >= 0:
                os.close(fd)
        secure_file(tmp)
        os.replace(tmp, p)
        secure_file(p)
    except Exception:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass
        raise


def secure_file(p: "Path") -> None:
    """收紧凭据文件权限（Linux 下 600）；Windows 文件权限模型不同，尽力而为不报错。

    注意：不在 Windows 上自动跑 icacls 收紧 DACL——移除继承后若 grant 因用户名
    本地化/编码问题失败，会把文件锁死到连属主都无法覆盖（实测 WinError 5）。
    Windows 裸跑部署请手动收紧 data/ 目录的 ACL，或使用 Docker（Linux 权限模型）。"""
    try:
        os.chmod(p, 0o600)
    except OSError:
        pass
