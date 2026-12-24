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
  { value: '转存总开关与云下载总开关', tab: 'transfer', desc: '控制分享转存与磁力/ed2k 云下载是否启用', hot: true, keywords: ['开关', '转存', '离线', '云下载', 'ed2k', '磁力', '暂停'] },
  { value: 'Telegram 监听模式 (网页轮询 / Userbot)', tab: 'transfer', desc: '切换频道消息采集方式', keywords: ['tg', 'telegram', '监听', '轮询', 'userbot', '模式', '频道', '飞机'] },
  { value: '网络代理设置 (HTTP / SOCKS5)', tab: 'transfer', desc: '用于连接 Telegram 或 TMDB 的网络代理', hot: true, keywords: ['代理', 'proxy', 'socks5', 'http', '梯子', 'clash', '节点'] },
  { value: '轮询检索间隔', tab: 'transfer', desc: '频道抓取频率与预设档位', keywords: ['轮询', '间隔', '秒', '分钟', '频控', '抓'] },
  { value: '转存与云下载执行间隔', tab: 'transfer', desc: '两次转存操作之间的随机等待间隔', keywords: ['转存', '云下载', '执行', '延迟', '间隔', '频控'] },
  { value: '失败重试', tab: 'transfer', desc: '失败任务退避重试策略与间隔', keywords: ['重试', '失败', '退避', '报错', '间隔'] },
  { value: '115 空间不足自动暂停', tab: 'transfer', desc: '低于剩余容量阈值时自动保护暂停', keywords: ['空间', '暂停', '空间保护', '空间预警', '熔断', 'gb', 'tb', '容量', '满'] },
  { value: '每日转存上限 (1~50 笔/天)', tab: 'transfer', desc: '按工作区独立限制单日转存笔数', hot: true, keywords: ['每日', '限额', '上限', '额度', '50', '次数'] },
  { value: '分享体积下限 (过滤微小资源)', tab: 'transfer', desc: '自动跳过体积过小的分享资源', keywords: ['体积', '下限', '过滤', '小文件', 'gb', 'mb'] },
  { value: '分享追更模式 (同一链接增量转存)', tab: 'transfer', desc: '同一剧集分享链接更新时增量转存', keywords: ['追更', '增量', '分享', '同链接', '集数', '加更'] },
  { value: '按文件名去重', tab: 'transfer', desc: '避免重复转存同名文件', keywords: ['去重', '同名', '查重', '文件名', '重复'] },

  // 消息通知 (notify)
  { value: 'Telegram Bot 推送与测试', tab: 'notify', desc: '配置机器人 Token 与 Chat ID 接收通知', hot: true, keywords: ['tg', 'telegram', 'bot', 'token', 'chat_id', '通知', '推送', '测试', '飞机'] },
  { value: 'Bark (iOS) 苹果设备通知', tab: 'notify', desc: '向 iPhone/iPad 发送原生推送提醒', keywords: ['bark', 'ios', '苹果', 'iphone', '推送', 'key', '设备', '通知'] },
  { value: 'PushPlus (推送加) 微信通知', tab: 'notify', desc: '通过微信接收任务结果提醒', keywords: ['pushplus', '推送加', '微信', 'token', '通知', '推送'] },
  { value: 'ntfy 自建/公共主题推送', tab: 'notify', desc: '订阅 ntfy 主题获取实时通知', keywords: ['ntfy', 'topic', '自建', '主题', '推送', '通知'] },
  { value: '通用 Webhook 推送 (企业微信 / 钉钉 / 飞书)', tab: 'notify', desc: '自定义消息模板推送至群机器人', keywords: ['webhook', '企业微信', '钉钉', '飞书', '推送', '模板', '通知'] },
  { value: '每日转存摘要报告 (日报推送时间)', tab: 'notify', desc: '每天定时汇总转存统计并推送', keywords: ['每日', '摘要', '日报', '统计', '定时', '推送时间', '通知'] },

  // 风控管理 (schedule)
  { value: '拟人化连存小憩 (防风控休息)', tab: 'schedule', desc: '连续转存若干笔后短暂休息降低风控概率', keywords: ['小憩', '休息', '连存', '防风控', '笔数', '时间', '风控'] },
  { value: '定时计划（允许执行时段）', tab: 'schedule', desc: '限制自动转存仅在指定时间窗内运行', keywords: ['定时', '计划', '避让', '深夜', '时间段', '起止', '跨零点', '休眠'] },
  { value: '开工随机扰动 (随机微差)', tab: 'schedule', desc: '在计划开始前随机微调启动时间', keywords: ['扰动', '随机', 'jitter', '微差', '防封', '风控'] },
  { value: '后台健康巡检周期 (115 Cookie 与 TG 通道检测)', tab: 'schedule', desc: '定时检查登录态与频道连通性', keywords: ['健康', '巡检', 'cookie', 'tg', '检查', '间隔', '登录', '过期'] },
  { value: '查重缓存 (秒)', tab: 'schedule', desc: '近期资源查重结果的内存缓存时长', keywords: ['去重', '查重', '缓存', 'ttl', '秒'] },

  // 洗版升级 (wash)
  { value: '智能画质洗版升级 (高画质替换低画质)', tab: 'wash', desc: '发现更高画质版本时自动升级替换', hot: true, keywords: ['洗版', '画质', '4k', '2160p', '1080p', '升级', '替换', '优质', 'hdr'] },
  { value: '旧版归档目录（升级/替换时移入，不删除）', tab: 'wash', desc: '设置洗版替换后旧文件的安全存放位置', keywords: ['旧版', '归档', '回收站', '删除', '目录', '还原', '洗版'] },

  // 备份恢复 (backup)
  { value: '定时自动备份（Telegram Bot / WebDAV / 本地存储）', tab: 'backup', desc: '按周期自动导出并保存系统数据备份', keywords: ['自动备份', '定时', '计划', '天数', '时间', 'bot', '本地', '备份'] },
  { value: 'WebDAV 云端备份与恢复', tab: 'backup', desc: '连接坚果云 / Alist 等 WebDAV 空间', keywords: ['webdav', '云端', '坚果云', 'alist', '备份', '恢复'] },
  { value: '导出数据备份 (.json)', tab: 'backup', desc: '下载轻量配置与规则备份文件', keywords: ['导出', '配置', '备份', 'json', '下载'] },
  { value: '导出迁移包 (.zip，含媒体刮削与操作账本)', tab: 'backup', desc: '整机迁移换服务器专用全量压缩包', hot: true, keywords: ['全量', '迁移包', '导出', '换机', '换服务器', 'bundle', 'zip', '备份'] },
  { value: '恢复历史备份或全量迁移包', tab: 'backup', desc: '从历史快照或上传文件还原配置与数据', keywords: ['恢复', '还原', '导入', '上传', '覆盖', '备份'] },

  // 媒体服务 (media)
  {
    value: 'OpenList 服务连接与管理员凭据',
    tab: 'media',
    anchor: '#settings-openlist-service',
    desc: '管理内置/外部 OpenList 服务地址与登录凭据',
    keywords: ['openlist', '只读', '直链', '302', '播放', '5244', '账号', '密码', '凭据', '挂载'],
  },

  // 接口与服务 (api)
  { value: '对外 API Token (开放转存接口)', tab: 'api', desc: '供外部脚本或第三方应用调用转存接口', keywords: ['api', 'token', '开放', '接口', '外部', '密钥', '第三方', '调用'] },

  // 跨页直达：媒体中心（策略与设置）
  {
    value: 'STRM 直链与内置 302 播放网关',
    route: '/media',
    tab: 'settings',
    pageLabel: '媒体中心',
    anchor: '#media-strm-card',
    desc: '配置 302 网关模式、播放地址、密钥轮换与国内/海外隔离',
    hot: true,
    keywords: ['strm', '302', '直链', '网关', '播放', '密钥', 'secret', '轮换', '国内', '海外', '隔离', '媒体'],
  },
  {
    value: '播放客户端访问控制（防刷 / 防转码）',
    route: '/media',
    tab: 'settings',
    pageLabel: '媒体中心',
    desc: '勾选预设播放器/下载器规则、自定义拦截或查看近期客户端观测',
    hot: true,
    keywords: ['客户端', 'acl', '封禁', '拦截', '白名单', '黑名单', '防刷', '防转码', '播放器', '下载器', 'ua', '观测', 'strm', '302'],
  },
  {
    value: '外挂字幕同步与 Emby 联动刷新',
    route: '/media',
    tab: 'settings',
    pageLabel: '媒体中心',
    desc: '同步网盘外挂字幕并触发 Emby/Jellyfin 局部入库刷新',
    keywords: ['字幕', 'emby', 'jellyfin', '刷新', '局部', '入库', '联动', 'srt', 'ass', '媒体'],
  },
  {
    value: '媒体中心 · STRM 生成任务',
    route: '/media',
    tab: 'strm',
    pageLabel: '媒体中心',
    desc: '查看 STRM 索引、立即执行生成任务或清理失效条目',
    keywords: ['strm', '生成', '索引', '扫描', '直链', '清理', '媒体'],
  },
]

// 常见中文/英文同义词组：用户输入任一词都会自动关联同组词汇
const SEARCH_SYNONYM_GROUPS = [
  ['tg', 'telegram', '飞机', '电报'],
  ['4k', '2160p', 'uhd', '洗版', '画质', '清晰度'],
  ['cookie', '登录', '扫码', '凭据', '会话'],
  ['302', 'strm', '直链', '网关', '播放'],
  ['代理', 'proxy', 'socks5', 'clash', '梯子', '节点'],
  ['通知', '推送', '提醒', 'bark', 'pushplus', 'ntfy', 'webhook'],
  ['备份', '迁移', '还原', '恢复', '导出', 'webdav'],
  ['拦截', '封禁', '黑名单', '白名单', 'acl', '客户端', '防刷'],
  ['emby', 'jellyfin', '字幕', '刮削', '海报', 'nfo'],
]

function expandQueryTokens(rawQuery) {
  const cleaned = String(rawQuery || '').trim().toLowerCase()
  if (!cleaned) return { raw: '', tokens: [], expanded: [] }
  const tokens = cleaned.split(/[\s,，/、;；]+/).filter(Boolean)
  const expanded = tokens.map((tok) => {
    const group = new Set([tok])
    for (const grp of SEARCH_SYNONYM_GROUPS) {
      if (grp.some((w) => w === tok || (tok.length >= 2 && w.includes(tok)))) {
        for (const w of grp) group.add(w)
      }
    }
    return Array.from(group)
  })
  return { raw: cleaned, tokens, expanded }
}

function isSubsequence(needle, haystack) {
  if (!needle || needle.length < 2) return false
  let i = 0
  for (let j = 0; j < haystack.length && i < needle.length; j += 1) {
    if (haystack[j] === needle[i]) i += 1
  }
  return i === needle.length
}

/**
 * 多词分词 + 同义词扩展 + 相关度打分；空输入时返回热门快捷项。
 */
export function searchSettingsIndex(queryString) {
  const { raw, tokens, expanded } = expandQueryTokens(queryString)
  if (!raw) {
    return SETTINGS_SEARCH_INDEX.filter((item) => item.hot)
  }

  const scored = []
  for (const item of SETTINGS_SEARCH_INDEX) {
    const title = String(item.value || '').toLowerCase()
    const desc = String(item.desc || '').toLowerCase()
    const kws = (item.keywords || []).map((k) => String(k).toLowerCase())
    const page = String(item.pageLabel || '').toLowerCase()
    const haystack = `${title} ${desc} ${page} ${kws.join(' ')}`

    let allMatched = true
    let score = 0

    if (title === raw) score += 200
    else if (title.startsWith(raw)) score += 120
    else if (title.includes(raw)) score += 85

    for (let idx = 0; idx < tokens.length; idx += 1) {
      const tok = tokens[idx]
      const syns = expanded[idx]
      let tokenScore = 0

      if (title.includes(tok)) tokenScore = Math.max(tokenScore, 60)
      if (kws.some((k) => k === tok)) tokenScore = Math.max(tokenScore, 55)
      if (kws.some((k) => k.startsWith(tok))) tokenScore = Math.max(tokenScore, 42)
      if (kws.some((k) => k.includes(tok))) tokenScore = Math.max(tokenScore, 32)
      if (desc.includes(tok)) tokenScore = Math.max(tokenScore, 24)
      if (page.includes(tok)) tokenScore = Math.max(tokenScore, 20)

      if (tokenScore === 0) {
        for (const s of syns) {
          if (s === tok) continue
          if (title.includes(s)) tokenScore = Math.max(tokenScore, 26)
          else if (kws.some((k) => k === s || k.includes(s))) tokenScore = Math.max(tokenScore, 20)
          else if (desc.includes(s)) tokenScore = Math.max(tokenScore, 14)
        }
      }

      if (tokenScore === 0 && isSubsequence(tok, title)) {
        tokenScore = 10
      }

      if (tokenScore === 0 && !haystack.includes(tok)) {
        allMatched = false
        break
      }
      score += tokenScore
    }

    if (allMatched && score > 0) {
      if (item.hot) score += 3
      scored.push({ item, score })
    }
  }

  scored.sort((a, b) => b.score - a.score)
  return scored.slice(0, 12).map((s) => s.item)
}

/**
 * 将标题拆分为安全的高亮片段数组（避免使用 v-html）。
 */
export function splitHighlightParts(text, rawQuery) {
  const src = String(text || '')
  const { tokens } = expandQueryTokens(rawQuery)
  if (!tokens.length || !src) return [{ text: src, hit: false }]

  const escaped = tokens
    .filter((t) => t.length >= 1)
    .sort((a, b) => b.length - a.length)
    .map((t) => t.replace(/[.*+?^${}()|[\]\\]/g, '\\$&'))
  if (!escaped.length) return [{ text: src, hit: false }]

  const re = new RegExp(`(${escaped.join('|')})`, 'gi')
  const parts = []
  let lastIndex = 0
  let m
  while ((m = re.exec(src)) !== null) {
    if (m.index > lastIndex) {
      parts.push({ text: src.slice(lastIndex, m.index), hit: false })
    }
    parts.push({ text: m[0], hit: true })
    lastIndex = re.lastIndex
    if (m[0].length === 0) re.lastIndex += 1
  }
  if (lastIndex < src.length) {
    parts.push({ text: src.slice(lastIndex), hit: false })
  }
  return parts.length ? parts : [{ text: src, hit: false }]
}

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
