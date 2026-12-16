"""TG Bot 共享运行态、常量与指令菜单配置。"""
from ... import database as db

_last_update_id = 0

# /sub 搜索结果缓存：chat_id -> (缓存时间, 候选列表)（subpick 按钮回调时取回对应条目）
_SUB_SEARCH_CACHE: dict[str, tuple[float, list]] = {}
_SUB_SEARCH_TTL = 1800  # 30 分钟：旧消息里的按钮过期后不再订阅到别的片
_SUB_NUMS = ["①", "②", "③", "④", "⑤", "⑥"]

# 备份文件恢复待确认区：chat_id -> (payload, 缓存时间)。
# 转发备份 JSON 给 Bot 后先暂存，回复 /restore confirm 才真正写库（防误触）。
_RESTORE_PENDING: dict[str, tuple[dict, float]] = {}
_RESTORE_TTL = 600  # 10 分钟内有效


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
    "/status — 运行状态（队列/限额/空间）\n"
    "/ls — 最近 5 条转存记录\n"
    "/menu — 快捷操作菜单\n"
    "/add <公开频道用户名或 t.me 链接> on|off — 添加监控频道（on=仅订阅，off=全盘转存）\n"
    "/sub [片名] — 查看订阅 / 搜索订阅；/sub del <关键词> 删除\n"
    "/archive [run] — 归档状态 / 立即排队归档（需先在网页开启自动归档分流）\n"
    "/start / /stop — 启动或停止系统（/start 用于启动系统，不是会话激活命令）\n"
    "/quota — 每日限额说明（Bot 不支持修改，请在网页「系统设置」调整）\n"
    "/retry — 重试可重试的失败任务（同链接已有排队/执行中/已提交任务时不重试）\n"
    "/backfill [剧名] [当前集数] — 向前补全早期分集（仅支持网页轮询频道）\n"
    "/backup / /restore — 仅私聊导出或恢复数据备份\n"
    "/bind <绑定码> — 私聊绑定管理员（网页「系统设置 → 消息通知 → 管理员绑定」生成一次性绑定码）\n"
    "/help — 显示本帮助\n\n"
    "直发链接格式（分类可省略）：\n"
    "转存 [分类] <115 分享链接>\n"
    "云下载 [分类] <磁力/电驴链接>"
)

# 注册到 Telegram 的指令菜单：输入框左侧「菜单」按钮 / 输入 / 时可见
BOT_MENU_COMMANDS = [
    {"command": "status", "description": "运行状态（队列/限额/空间）"},
    {"command": "ls", "description": "最近 5 条转存记录"},
    {"command": "menu", "description": "快捷操作菜单（按钮面板）"},
    {"command": "add", "description": "添加频道：/add @频道 on|off"},
    {"command": "sub", "description": "追剧订阅：查看/添加/删除"},
    {"command": "archive", "description": "归档状态；/archive run 立即归档"},
    {"command": "start", "description": "启动系统"},
    {"command": "stop", "description": "停止系统（两步确认）"},
    {"command": "retry", "description": "重试可重试的失败任务"},
    {"command": "backfill", "description": "向前补全：/backfill 剧名 [当前集数]"},
    {"command": "backup", "description": "导出完整数据备份文件"},
    {"command": "restore", "description": "从备份文件恢复数据"},
    {"command": "quota", "description": "每日限额说明（请在网页修改）"},
    {"command": "bind", "description": "私聊绑定管理员：/bind 绑定码"},
    {"command": "help", "description": "显示帮助"},
]
