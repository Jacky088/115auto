import { SECRET_MASK } from '../../api'
import { alertWarning } from '../../composables/confirmDialog'

export const SETTINGS_TAB_LABELS = {
  transfer: '转存控制',
  notify: '消息通知',
  schedule: '风控管理',
  wash: '洗版升级',
  backup: '备份恢复',
  media: '媒体服务',
  api: '接口与服务',
}

export const SETTINGS_SAVE_HINTS = {
  media: 'OpenList 开关切换立即生效；连接参数与管理员凭据由对应按钮独立保存',
  notify: '各通知渠道凭据由对应「保存」按钮独立生效；其余开关修改需点击「保存设置」后生效',
  api: 'API Token 由卡片内「保存」按钮独立生效',
  backup: 'WebDAV、本地备份与保留份数由卡片内按钮独立保存；其余修改需点击「保存设置」后生效',
}

export const CUSTOM_PRESET_LABEL = '__custom__'

export const RETRY_PRESETS = [
  { label: '快速（30秒/2分/10分）', sec: [30, 120, 600] },
  { label: '标准（1分/5分/30分）', sec: [60, 300, 1800] },
  { label: '稳健（5分/30分/2小时）', sec: [300, 1800, 7200] },
]

export const POLL_PRESETS = [
  { label: '快速（15~45秒）', min: 15, max: 45 },
  { label: '标准（30秒~2分）', min: 30, max: 120 },
  { label: '稳健（3~10分）', min: 180, max: 600 },
]

export const TRANSFER_PRESETS = [
  { label: '快速（30秒~1分）', min: 30, max: 60 },
  { label: '标准（1~3分）', min: 60, max: 180 },
  { label: '稳健（3~10分）', min: 180, max: 600 },
]

export const SETTINGS_SEARCH_INDEX = [
  // 转存控制 (transfer)
  { value: '转存总开关与云下载总开关', tab: 'transfer', keywords: ['开关', '转存', '离线', '云下载', 'ed2k', '磁力'] },
  { value: 'Telegram 监听模式 (网页轮询 / Userbot)', tab: 'transfer', keywords: ['tg', '监听', '轮询', 'userbot', '模式', '频道'] },
  { value: '网络代理设置 (HTTP / SOCKS5)', tab: 'transfer', keywords: ['代理', 'proxy', 'socks5', 'http', '梯子'] },
  { value: '轮询检索间隔', tab: 'transfer', keywords: ['轮询', '间隔', '秒', '分钟', '频控'] },
  { value: '转存与云下载执行间隔', tab: 'transfer', keywords: ['转存', '云下载', '执行', '延迟', '间隔', '频控'] },
  { value: '失败重试', tab: 'transfer', keywords: ['重试', '失败', '退避', '报错', '间隔'] },
  { value: '115 空间不足自动暂停', tab: 'transfer', keywords: ['空间', '暂停', '空间保护', '空间预警', '熔断', 'gb', 'tb', '容量'] },
  { value: '每日转存上限 (1~50 笔/天)', tab: 'transfer', keywords: ['每日', '限额', '上限', '额度', '50'] },
  { value: '分享体积下限 (过滤微小资源)', tab: 'transfer', keywords: ['体积', '下限', '过滤', '小文件', 'gb'] },
  { value: '拟人化连存小憩 (防风控休息)', tab: 'schedule', keywords: ['小憩', '休息', '连存', '防风控', '笔数', '时间'] },

  // 消息通知 (notify)
  { value: 'Telegram Bot 推送与测试', tab: 'notify', keywords: ['tg', 'telegram', 'bot', 'token', 'chat_id', '通知', '推送', '测试'] },
  { value: 'Bark (iOS) 苹果设备通知', tab: 'notify', keywords: ['bark', 'ios', '苹果', 'iphone', '推送', 'key', '设备'] },
  { value: 'PushPlus (推送加) 微信通知', tab: 'notify', keywords: ['pushplus', '推送加', '微信', 'token'] },
  { value: 'ntfy 自建/公共主题推送', tab: 'notify', keywords: ['ntfy', 'topic', '自建', '主题', '推送'] },
  { value: '通用 Webhook 推送 (企业微信 / 钉钉 / 飞书)', tab: 'notify', keywords: ['webhook', '企业微信', '钉钉', '飞书', '推送', '模板'] },
  { value: '每日转存摘要报告 (日报推送时间)', tab: 'notify', keywords: ['每日', '摘要', '日报', '统计', '定时', '推送时间'] },

  // 风控管理 (schedule)
  { value: '定时计划（允许执行时段）', tab: 'schedule', keywords: ['定时', '计划', '避让', '深夜', '时间段', '起止', '跨零点'] },
  { value: '开工随机扰动 (随机微差)', tab: 'schedule', keywords: ['扰动', '随机', 'jitter', '微差', '防封'] },
  { value: '后台健康巡检周期 (115 Cookie 与 TG 通道检测)', tab: 'schedule', keywords: ['健康', '巡检', 'cookie', 'tg', '检查', '间隔'] },
  { value: '查重缓存 (秒)', tab: 'schedule', keywords: ['去重', '查重', '缓存', 'ttl', '秒'] },

  // 追更洗版 (wash)
  { value: '分享追更模式 (同一链接增量转存)', tab: 'transfer', keywords: ['追更', '增量', '分享', '同链接', '集数', '加更'] },
  { value: '按文件名去重', tab: 'transfer', keywords: ['去重', '同名', '查重', '文件名'] },
  { value: '智能画质洗版升级 (高画质替换低画质)', tab: 'wash', keywords: ['洗版', '画质', '4k', '1080p', '升级', '替换', '优质'] },
  { value: '旧版归档目录（升级/替换时移入，不删除）', tab: 'wash', keywords: ['旧版', '归档', '回收站', '删除', '目录', '还原'] },

  // 备份恢复 (backup)
  { value: '定时自动备份（Telegram Bot / WebDAV / 本地存储）', tab: 'backup', keywords: ['自动备份', '定时', '计划', '天数', '时间', 'bot', '本地'] },
  { value: 'WebDAV 云端备份与恢复', tab: 'backup', keywords: ['webdav', '云端', '坚果云', 'alist', '备份', '恢复'] },
  { value: '导出数据备份 (.json)', tab: 'backup', keywords: ['导出', '配置', '备份', 'json', '下载'] },
  { value: '导出迁移包 (.zip，含媒体刮削与操作账本)', tab: 'backup', keywords: ['全量', '迁移包', '导出', '换机', '换服务器', 'bundle'] },
  { value: '恢复历史备份或全量迁移包', tab: 'backup', keywords: ['恢复', '还原', '导入', '上传', '覆盖'] },

  // 媒体服务 (media)
  {
    value: 'OpenList 服务连接与管理员凭据',
    tab: 'media',
    anchor: '#settings-openlist-service',
    keywords: ['openlist', '只读', '直链', '302', '播放', '5244', '账号', '密码', '凭据'],
  },

  // 接口与服务 (api)
  { value: '对外 API Token (开放转存接口)', tab: 'api', keywords: ['api', 'token', '开放', '接口', '外部', '密钥', '第三方', '调用'] },
]

function toStrictNumber(raw) {
  if (raw === null || raw === undefined || typeof raw === 'boolean') return NaN
  if (typeof raw === 'string' && !raw.trim()) return NaN
  const n = Number(raw)
  return Number.isFinite(n) ? n : NaN
}

export function validateSettingsForm(form, setTab) {
  // 1. 每日转存上限 (1 ~ 50)
  const dl = toStrictNumber(form.daily_limit)
  if (!Number.isInteger(dl) || dl < 1 || dl > 50) {
    alertWarning({ title: '参数设置无效', message: '每日转存上限必须是 1 ~ 50 之间的整数' })
    setTab('transfer')
    return false
  }

  // 2. 分享体积下限 (>= 0)
  const ms = toStrictNumber(form.min_size_gb)
  if (Number.isNaN(ms) || ms < 0 || ms > 1000) {
    alertWarning({ title: '参数设置无效', message: '分享体积下限需为 0 ~ 1000 之间的数字（0 表示不过滤）' })
    setTab('transfer')
    return false
  }

  // 2.1 云下载正片最小体积 (0 ~ 10240 MB 整数)
  const omv = toStrictNumber(form.offline_min_valid_mb)
  if (!Number.isInteger(omv) || omv < 0 || omv > 10240) {
    alertWarning({ title: '参数设置无效', message: '云下载正片最小体积必须是 0 ~ 10240 之间的整数（MB）' })
    setTab('transfer')
    return false
  }

  // 2.2 每日摘要开启时必须选择推送时间
  if (form.digest_enabled && !String(form.digest_time || '').trim()) {
    alertWarning({ title: '参数设置无效', message: '开启「每日摘要」后必须选择推送时间' })
    setTab('notify')
    return false
  }

  // 3. 定时计划与开工随机扰动
  if (form.schedule_enabled) {
    const sStart = String(form.schedule_start || '').trim()
    const sEnd = String(form.schedule_end || '').trim()
    if (!sStart || !sEnd) {
      alertWarning({ title: '参数设置无效', message: '定时计划的开始时间与结束时间不能为空' })
      setTab('schedule')
      return false
    }
    if (sStart === sEnd) {
      alertWarning({ title: '参数设置无效', message: '计划起止时间不能相同' })
      setTab('schedule')
      return false
    }
    const jm = toStrictNumber(form.schedule_jitter_min)
    if (!Number.isInteger(jm) || jm < 0 || jm > 30) {
      alertWarning({ title: '参数设置无效', message: '随机扰动需为 0~30 的整数' })
      setTab('schedule')
      return false
    }
  }

  // 4. 拟人化连存小憩 (count 2~20, min 1~60, max 1~60, min <= max)
  if (form.batch_rest_enabled) {
    const rc = toStrictNumber(form.batch_rest_count)
    if (!Number.isInteger(rc) || rc < 2 || rc > 20) {
      alertWarning({ title: '参数设置无效', message: '连存小憩笔数必须是 2 ~ 20 之间的整数' })
      setTab('schedule')
      return false
    }
    const rmin = toStrictNumber(form.batch_rest_min_min)
    const rmax = toStrictNumber(form.batch_rest_max_min)
    if (!Number.isInteger(rmin) || rmin < 1 || rmin > 60) {
      alertWarning({ title: '参数设置无效', message: '最短小憩时间必须是 1 ~ 60 之间的整数（分钟）' })
      setTab('schedule')
      return false
    }
    if (!Number.isInteger(rmax) || rmax < 1 || rmax > 60) {
      alertWarning({ title: '参数设置无效', message: '最长小憩时间必须是 1 ~ 60 之间的整数（分钟）' })
      setTab('schedule')
      return false
    }
    if (rmin > rmax) {
      alertWarning({ title: '参数设置无效', message: `小憩时间区间有误：最短小憩时间（${rmin} 分钟）不能大于最长小憩时间（${rmax} 分钟）` })
      setTab('schedule')
      return false
    }
  }

  // 5. 定时自动备份 (1 ~ 365, HH:MM, 途径与 TG Bot 校验)
  if (form.auto_backup_enabled) {
    const channels = Array.isArray(form.auto_backup_channels)
      ? form.auto_backup_channels
      : (typeof form.auto_backup_channels === 'string' && form.auto_backup_channels.trim()
          ? form.auto_backup_channels.split(',').map((x) => x.trim()).filter(Boolean)
          : [])
    if (channels.length === 0) {
      alertWarning({ title: '前置配置未完成', message: '开启「定时自动备份」需至少选择一种备份途径（Telegram Bot / WebDAV / 本地存储）' })
      setTab('backup')
      return false
    }
    if (channels.includes('tgbot')) {
      const token = String(form.notify_token || '').trim()
      const chatId = String(form.notify_chat_id || '').trim()
      if (!token || !chatId) {
        alertWarning({ title: '前置配置未完成', message: '定时自动备份已勾选 Telegram Bot 途径，请先前往「消息通知」配置 Bot Token 与 Chat ID' })
        setTab('notify')
        return false
      }
    }
    const bd = toStrictNumber(form.auto_backup_days)
    if (!Number.isInteger(bd) || bd < 1 || bd > 365) {
      alertWarning({ title: '参数设置无效', message: '自动备份间隔必须是 1 ~ 365 天之间的整数' })
      setTab('backup')
      return false
    }
    if (!form.auto_backup_time) {
      alertWarning({ title: '参数设置无效', message: '请选择自动备份的推送时间' })
      setTab('backup')
      return false
    }
  }

  // 6. 洗版升级必须填写旧版归档目录
  if (form.wash_enabled) {
    const dir = String(form.wash_archive_dir || '').trim()
    const segs = dir.split('/')
    if (
      !dir
      || dir === '/'
      || !dir.startsWith('/')
      || dir.includes('\\')
      || dir.includes('\0')
      || segs.some((s) => s === '.' || s === '..')
    ) {
      alertWarning({ title: '前置配置未完成', message: '开启「洗版升级」必须先选择有效的旧版归档目录（不能为根目录 /，且不能包含 \\、. 或 ..）' })
      setTab('wash')
      return false
    }
  }

  const proxyVal = String(form.proxy || '').trim()
  if (proxyVal && proxyVal !== SECRET_MASK && !/^(https?|socks5h?|socks4):\/\/[^\s]+$/i.test(proxyVal)) {
    alertWarning({ title: 'TG 代理地址不合规', message: '代理地址需以 http://、https://、socks5://、socks5h:// 或 socks4:// 开头且不能包含空白字符' })
    setTab('transfer')
    return false
  }

  return true
}
