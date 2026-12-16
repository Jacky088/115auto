// 日志模块中文名（仪表盘实时日志与系统日志页共用，避免两处映射不一致）
export const MODULE_LABELS = {
  system: '系统',
  transfer: '频道转存',
  polling: '网页轮询',
  userbot: 'TG 客户端',
  pipeline: '消息处理',
  resolver: '链接解析',
  backfill: '缺口补漏',
  subscribe: '订阅追剧',
  offline: '云下载',
  115: '115 网盘',
  auto_move: '分流归档',
  organize: '目录整理',
  scrape: '媒体刮削',
  strm: 'STRM / Emby',
  dedupe: '重复清理',
  scan: '目录扫描',
  rules: '匹配规则',
  blacklist: '黑名单',
  channels: '频道管理',
  account: '工作区管理',
  database: '数据库',
  wizard: '初始化向导',
  backup: '备份迁移',
  webdav: 'WebDAV',
  notify: '消息通知',
  health: '健康巡检',
  auth: '登录认证',
}

export const moduleLabel = (m) => MODULE_LABELS[m] || m

export const LOG_LEVEL_LABELS = { info: '信息', warn: '警告', error: '错误' }
