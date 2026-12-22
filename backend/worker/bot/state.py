"""TG Bot 共享运行态、常量与指令菜单配置。"""
from ... import database as db

_last_update_id = 0
_bg_tasks: set = set()

# /sub 搜索结果缓存：chat_id -> (缓存时间, 候选列表)（subpick 按钮回调时取回对应条目）
_SUB_SEARCH_CACHE: dict[str, tuple[float, list]] = {}
_SUB_SEARCH_TTL = 1800  # 30 分钟：旧消息里的按钮过期后不再订阅到别的片
_SUB_NUMS = ["①", "②", "③", "④", "⑤", "⑥"]

# 备份文件恢复待确认区：chat_id -> (payload, 缓存时间)。
# 转发备份 JSON 给 Bot 后先暂存，点确认按钮或回复 /restore confirm 才真正写库（防误触）。
_RESTORE_PENDING: dict[str, tuple[dict, float]] = {}
_RESTORE_TTL = 600  # 10 分钟内有效

# 直发裸链接待选分类区：token -> (kind, text, message_id, account_id, created_at)
_LINK_PENDING: dict[str, tuple[str, str, int, int, float]] = {}
_LINK_TTL = 1800  # 30 分钟内有效


def _tg_proxy() -> str | None:
    return str(db.get_setting("proxy", "") or "") or None


USAGE_ADD = (
    "用法：/add <公开频道用户名或 t.me 链接> on|off\n"
    "· on  = 开启「仅订阅」（仅转存命中订阅关键词的内容）\n"
    "· off = 关闭（全盘转存）\n"
    "· 仅支持公开频道（固定以网页轮询接入）；私密频道 / Userbot 频道请到网页「账号管理」添加\n"
    "例如：/add @somechannel on"
)

USAGE_SUB = (
    "用法：\n"
    "· /sub — 查看订阅\n"
    "· /sub <片名> — 搜索 TMDB 并点选订阅\n"
    "· /sub del <关键词> — 删除订阅"
)

HELP = (
    "可用指令：\n"
    "/status — 运行状态（多工作区队列/限额/空间）\n"
    "/ls [fail] — 最近转存（加 fail 看失败原因）\n"
    "/menu — 快捷操作菜单\n"
    "/add <频道> on|off — 添加公开频道（on=仅订阅）\n"
    "/sub [片名] — 查看 / 搜索订阅；/sub del <词> 删除\n"
    "/archive [run] — 归档状态 / 立即归档\n"
    "/start · /stop — 启动 / 停止系统\n"
    "/retry — 重试可重试的失败任务\n"
    "/backfill [剧名] [集数] — 向前补全早期分集\n"
    "/backup · /restore — 私聊导出 / 恢复备份\n"
    "/bind <绑定码> — 私聊绑定管理员\n"
    "/help — 显示本帮助\n\n"
    "直发链接：直接发送 115 分享 / 磁力 / 电驴 / 迅雷链接，点选网页分类后入队"
)

# 注册到 Telegram 的指令菜单：输入框左侧「菜单」按钮 / 输入 / 时可见
BOT_MENU_COMMANDS = [
    {"command": "status", "description": "运行状态（队列/限额/空间）"},
    {"command": "ls", "description": "最近转存（/ls fail 看失败原因）"},
    {"command": "menu", "description": "快捷操作菜单"},
    {"command": "archive", "description": "归档状态 / 立即归档"},
    {"command": "sub", "description": "追剧订阅：查看/搜索/删除"},
    {"command": "add", "description": "添加频道：/add @频道 on|off"},
    {"command": "retry", "description": "重试可重试的失败任务"},
    {"command": "backfill", "description": "向前补全早期分集"},
    {"command": "start", "description": "启动系统"},
    {"command": "stop", "description": "停止系统（两步确认）"},
    {"command": "backup", "description": "私聊导出数据备份"},
    {"command": "restore", "description": "私聊恢复数据备份"},
    {"command": "bind", "description": "私聊绑定管理员"},
    {"command": "help", "description": "显示帮助"},
]
