> ⚠️ **当前版本：`v3.0.0`**，使用前请先阅读文末风险提示。

# 115 自动转存助手

监控 Telegram 频道中的 115 分享链接与磁力/电驴链接，自动分类转存、追更洗版、目录归档、TMDB 本地刮削与 OpenList 302 STRM 直链播放。全网页管理，Docker 一键部署，支持 PWA 与手机端使用。

![仪表盘预览](docs/preview.png)

## v3.0.0 更新内容

- **OpenList 媒体直链（可选，默认关闭）**：新增 OpenList 服务卡片与按工作区挂载映射，配合 `/d/挂载路径` 生成 302 直链 STRM；仅调用只读接口，异常不影响 115 转存与云下载，默认关闭，关闭后后台不再巡检或联动 OpenList，无数据库结构变更。
- **分流规则增强**：频道标签命中即采用（分类未配目录映射时明确提示并跳过，不再回退被兜底规则抢分类）；正则规则新增「匹配范围（整条消息 / 仅标题行）」与「限定频道」；新增「类型字段映射」，自动识别消息里的「类型: 动画, 动作冒险」字段推断分类（映射可编辑、可关闭）；黑名单新增「放行词」白名单；规则支持导入 / 导出与全部启用 / 停用；新增「追更沿用历史目录」开关（分类冲突时记录标注提示，并支持在转存记录「按当前规则改判」）；同名去重记录支持「强制转存」（仅本次跳过同名去重）；规则测试器补充跳过原因、放行词命中与标签缺目录提示；**自动归档规则支持「转存分类」限定**，按转存记录的落盘条目反查分类精准认领，解决同名剧在多个总库（如 /电视剧 与 /动漫）都有同名目录时被排在前面的总库误归的问题。
- **可观测性与接口文档**：新增 `GET /api/metrics`（队列积压与最老排队时长、转存门闸、工作器运行/暂停与卡死状态、数据库含 WAL 体积、各账户风控等级）；`OPENAPI_ENABLED=1` 时按需开放 `/docs`、`/redoc`、`/openapi.json`，生产默认关闭。
- **设置页整合**：系统设置新增「媒体服务」页签，集中 OpenList 服务连接与管理员凭据；设置搜索支持定位到具体卡片。
- **工程与质量**：前后端依赖锁定、前端 Vitest 单元测试与 CSS 行数红线；样式按组件拆分，启动骨架样式独立为 `boot-splash.css`，`index.html` 保持精简。

<details>
<summary>历史版本更新（v2.1.0 / v2.0.0 / v1.6.0 / v1.5.x / v1.4.0）</summary>

- **v2.1.0**：多 115 账户与独立工作区（每个工作区隔离 Cookie/频道/分类/目录/黑名单/订阅/媒体与 STRM 配置，顶栏一键切换，老库无损迁移为主工作区）、云下载落盘正片实检（拦截广告假完成）。

- **v2.0.0**：媒体中心与 STRM 302 链路、全站交互与视觉规范统一、安全与健壮性审计加固。

- **v1.6.0**：洗版与防风控联动、TMDB 独立选剧面板、匹配规则模板与黑名单放行、分流预览与网盘目录缓存、仪表盘多列统计与镜像瘦身。
- **v1.5.6**：Linear Studio System 全站 UI 重构、状态刷新防连击冷却、弹窗居中与 `share.py` 模块化拆分。
- **v1.5.5**：门禁/刮削/WebDAV 线程池隔离防阻塞、全站文案中文化与枚举翻译。
- **v1.5.4**：WebDAV 云端凭据隔离与 `autosave_*.zip` 路径穿越校验加固。
- **v1.5.3**：10 个历史大文件模块化拆分（0 豁免），全库遵守 800 行上限红线。
- **v1.5.2 / v1.5.1 / v1.5.0 / v1.4.0**：Aurora Glass 仪表盘、网盘文件增强与回收站还原、PWA 与三套异步预览、整理账本撤销与 115 空间门闸。

</details>

## 核心功能

- **TG 监听与双通道转存**：支持公开频道网页轮询（免 TG 账号）与 Userbot 实时监听（支持私密频道），断线自动回溯补漏；115 分享转存与云下载（磁力/电驴）可独立开关并分设目录。
- **智能分类与去重过滤**：优先识别频道标签（`#电影`/`#剧集`/`#动漫` 等及别名，标签命中即采用），其次按限定频道规则、消息「类型: …」字段（如 动画 → 动漫，映射可配置）与可编辑正则规则（可设匹配范围与限定频道）判定，未命中走未分类兜底；消息 ID + 分享码双重去重，支持连载分享增量更新与三层黑名单（频道/关键词/文件名）+ 放行词白名单 + 体积下限拦截。
- **订阅追更与质量洗版**：联动 TMDB 检索海报与评分，按订阅自动追剧、周播剧向前补全；按分辨率/来源/编码择优，低于门槛跳过，开启洗版后高画质自动覆盖并把旧版移入归档目录（只移不删）。
- **转存整理与自动归档分流**：分类→目录映射（分享与云下载独立配置，云下载目录留空跟随分享转存、分享设为跳过时云下载同样跳过）；同链接追更可沿用上次成功的分类与目录（可在「系统设置 → 转存控制」关闭）；按规则移动含中文片名的正片视频（不移文件夹、跳过原盘），支持 2 层穿透、云下载按任务目录归档、按季入库及繁简/季集查重，移动记录支持单条或整批撤销。
- **媒体中心（整理、刮削、STRM 与查重）**：
  - **目录整理与媒体刮削**：两段式预览确认整理；高置信度自动匹配，`.nfo` 与海报仅保存宿主机本地（不向 115 上传文件）；支持新片/洗版自动增量刮削与低置信度待确认队列。
  - **STRM 302 与 Emby 联动**：配合 OpenList `/d/挂载路径` 生成本地 `.strm` 直链播放，支持批量重建、四步链路自检（本地 STRM、OpenList 内网直链、302 重定向、Emby）与 Emby 刷新。
  - **重复清理**：按 SHA1 扫描同内容重复文件，预览确认后移入 115 回收站。
- **网盘文件管理**：在线浏览、全盘/当前目录搜索、服务端排序与类型筛选、按需统计目录大小、弹窗选目录移动、复制/剪切/重命名/删除、常用目录书签与回收站一键还原；只读浏览不阻塞后台写任务。
- **防风控与可靠性**：转存、整理与刮削等后台写操作统一串行排队执行，命中风控自动逐级退避；支持允许时段（可跨零点）、开工随机扰动、连存小憩、每日上限、空间门闸与卡死任务看门狗回收。
- **通知、Bot 与对外 API**：支持 TG / Bark / PushPlus / ntfy / Webhook（企业微信 / 飞书 / 钉钉）推送与 TG Bot 远程指令；提供独立 `X-API-Token` 开放接口（`/api/ext/v1/*`）供第三方脚本或 Home Assistant 接入。

## 快速部署

```bash
# 1. 解压发行包（无顶层目录）
unzip 115autosave.zip -d 115autosave && cd 115autosave

# 2. 启动服务（内置预构建前端，1G 内存可用）
docker compose up -d --build

# 3. 首次未在 .env / compose 设置强 WEB_PASSWORD 时，读取自动生成的初始密码（日志仅提示文件路径，不打印密码）
cat data/initial_password.txt   # 登录后在右上角修改密码，文件会自动删除
```

访问 `http://服务器IP:38080`（compose 默认监听所有网卡，装好即可直连访问，方便首次测试与局域网使用）或你配置的反向代理域名，默认账号 `admin`。配置好 HTTPS 反代后，建议在 `.env` 写入 `PAN_BIND_IP=127.0.0.1`，把 38080 收紧为仅本机反代/SSH 隧道访问。修改前端源码后需先在 `web/` 重新构建再重建镜像（见文末开发命令）。

> **首次配置推荐顺序**：登录（`admin` + `data/initial_password.txt` 初始密码，登录后先在右上角改密）→ 自动进入四步「初始化向导」（**115 扫码登录**，海外 VPS 扫码被风控时改点「手动导入 Cookie」→ **TG 接入方式**：网页轮询 / Userbot / 两者 → **添加频道**并必选订阅模式（全盘转存 / 仅订阅）→ **完成**页就绪检查全部通过后点「开始运行」）。向导可跳过，之后到「账号管理」补齐即可；启动就绪条件为「115 已登录 + 至少 1 个启用中的频道 +（频道全为 Userbot 时）Userbot 在线」，顶栏「开始运行」按钮与服务端强制校验一致。可选功能建议按「转存整理（分类 → 目录映射、未分类动作）→ 系统设置（转存控制：TG 代理与执行间隔 → 消息通知 → 风控管理：允许时段与每日上限 → 洗版升级：旧版归档目录）→ 备份恢复（开启自动备份）→ 媒体中心（策略与设置 → 添加规则 → 预览执行）→ 系统自检」的顺序配置。

> **公网安全建议**：
> - compose 默认监听所有网卡（`0.0.0.0:38080`，方便首次安装直连测试）；**测试通过后请尽快配置 HTTPS 反向代理，并在 `.env` 写入 `PAN_BIND_IP=127.0.0.1` 收紧为本机回环**，或用云防火墙把 38080 的来源 IP 限制为可信地址；
> - 公网务必套 Caddy/Nginx 自动 HTTPS，并在 `.env` 配置 `TRUSTED_PROXIES=127.0.0.1,172.16.0.0/12` 以保证登录失败限速（同一 IP 60 秒内失败满 5 次临时锁定）与真实来源 IP 准确；系统默认开启 `TRUST_CLOUDFLARE=1`（自动信任 Cloudflare 小黄云回源 IP 段，可设为 `0` 关闭）；
> - 使用 Cloudflare 小黄云（橙云回源到 VPS）时保持 `PAN_BIND_IP=0.0.0.0`（改成 `127.0.0.1` 后 Cloudflare 回源连不上）；注意 Cloudflare 代理只支持 80/8080/2052/2082/2086/2095 与 443/2053/2083/2087/2096/8443 端口，`38080` 需改为上述端口或改用 Cloudflare Tunnel；若用 Tunnel（cloudflared 在本机转发到 `127.0.0.1:38080`），才可设 `PAN_BIND_IP=127.0.0.1` 并配置 `TRUSTED_PROXIES=127.0.0.1,172.16.0.0/12`；
> - 登录态为 HttpOnly Cookie，右上角「退出登录」会吊销全部已签发会话；
> - 海外 VPS 扫码若遇 115 IP 风控，可在「账号管理」手动导入本机浏览器 Cookie。

## 无损升级

`./data` 保存全部业务数据与凭据，发行包不含 `data/`，升级时自动平滑迁移数据库结构：

```bash
cd 115autosave
cp -r data ../data.bak-$(date +%F)          # 建议先备份数据卷
unzip -o 115autosave.zip -d . -x "data/*"   # 如手动改过 docker-compose.yml 请一并排除
docker compose up -d --build
```

> 升级不会改动你的 `.env` 与 `data/`。`PAN_BIND_IP` 未显式配置时默认监听所有网卡，升级后可直接用 `http://服务器IP:38080` 访问；配置反代后再改为 `PAN_BIND_IP=127.0.0.1` 即可。

## 移动端支持（PWA & Android）

- **推荐 PWA**：iOS Safari「分享 → 添加到主屏幕」或 Android Chrome/Edge「安装应用」即可独立窗口运行，Android 端支持系统「分享 → 115转存」打开手动转存弹窗并预填内容，确认提交后入队。
- **可选 Android APK**：`android/` 为 WebView 壳工程，推送 `v*` 标签由 GitHub Actions 自动构建并挂到 Release。壳内严格同源（scheme + host + 端口）留在 WebView，关闭第三方 Cookie 与混合内容，站外链接仅允许白名单协议交系统浏览器；为兼容局域网部署仅放行已配置面板同源的明文请求，推荐使用 HTTPS。

## 页面与 TG Bot 速查

| 页面 | 主要用途 |
|---|---|
| 仪表盘 | 今日概览、115 容量预警、分类占比、最近转存流、实时日志 |
| 网盘文件 | 浏览/搜索/排序筛选、按需算目录大小、移动/复制/剪切/重命名/删除、书签与回收站还原 |
| 转存整理 | 分类→目录映射（分享与云下载独立，云下载留空跟随）、未分类动作、定时自动归档分流规则（支持按转存分类限定，解同名剧跨库冲突）与预览执行 |
| 记录查询 | 6 个页签：转存记录（重试 / 强制转存 / 按当前规则改判 / 补全 / 取消排队）、分流记录（单条/整批撤销）、整理记录（单条撤销）、刮削记录、STRM 记录、清理记录 |
| 匹配规则 | 分类正则（匹配范围 / 限定频道 / 导入导出 / 批量启停）与测试器、类型字段映射、三层黑名单 + 放行词管理 |
| 订阅追剧 | TMDB 搜片订阅、追更进度与画质门槛 |
| 媒体中心 | 目录整理、媒体刮削、STRM 302 生成、重复清理与全自动串行调度 |
| 系统日志 | 历史日志查询与导出 |
| 账号管理 | 115 登录、Userbot 与频道管理 |
| 系统设置 | 7 个页签：转存控制、消息通知、风控管理、洗版升级、备份恢复、媒体服务、接口与服务；工具栏另有「系统自检」按钮 |

> **媒体中心配置顺序**：先完成「账号管理」115 登录并添加启用频道（顶栏系统停止时媒体任务无法提交执行）；再按「系统设置 → 洗版升级」先选好「旧版归档目录」（媒体中心「高画质替换」共用此目录，未配置时无法保存）→「媒体中心 → 策略与设置」：命名模板与冲突策略 → 勾选模块总开关（目录整理 / 媒体刮削 / 重复清理 / STRM 生成）→ 到对应标签页添加并启用规则或目录 → 先手动预览执行一轮确认效果 → 再回「策略与设置」开启定时整理 / 自动刮削 / 刮削后自动增量生成 STRM → 一键链路自检。依赖关系：定时整理需先有至少 1 条启用的整理规则；自动刮削需先在「订阅追剧」配置 TMDB API Key 并有至少 1 条启用的刮削目录；刮削后自动生成 STRM 还需「STRM 生成」总开关已开且 OpenList 公网地址与挂载前缀有效（OpenList / STRM 的完整顺序见下方「OpenList 媒体直链」章节）。

**TG Bot 常用指令**：`/menu`（快捷按钮菜单）、`/help`（指令说明）、`/status`（运行状态：队列 / 每日限额 / 115 空间）、`/quota`（每日限额说明；Bot 不支持修改，请到网页「系统设置」调整）、`/ls`（最近 5 条转存记录）、`/add <频道> on|off`（仅支持公开频道，on=仅订阅、off=全盘转存）、`/sub [片名]`（查看 / 搜索订阅，`/sub del <关键词>` 删除）、`/backfill [剧名] [当前集数]`（仅网页轮询频道）、`/archive [run]`（需先在网页开启归档分流）、`/retry`（重试可重试的失败任务）、`/backup`、`/restore confirm`、`/start`（启动系统）、`/stop`（两步确认）、`/bind <绑定码>`。  
- **管理员绑定与私聊限制**：首次私聊 Bot 发送任意指令完成管理员绑定；也可在「系统设置 → 消息通知 → 管理员绑定」生成一次性绑定码（10 分钟有效），在与 Bot 的私聊中发送 `/bind <绑定码>` 显式绑定。`/backup`、`/restore` 与备份文件恢复仅允许私聊，群聊会提示改用私聊。  
- **TG Bot 配置顺序**：在 @BotFather 创建 Bot 拿到 Token → **先用本人账号私聊 Bot 发送任意指令（如 `/status`）**（Bot 无法主动私聊从未对话过的用户；本项目中 `/start` 是「启动系统」而非会话激活，首次私聊请用 `/status` 或 `/help`）→「系统设置 → 消息通知」填写 Bot Token 与 Chat ID（国内服务器先在「系统设置 → 转存控制 → TG 代理」填写代理）→ 点「发送测试消息」确认可达 → 保存 → 可选：在「管理员绑定」生成绑定码并私聊发送 `/bind <绑定码>`。Token 与 Chat ID 保存后 Bot 长轮询即自动启动（无需顶栏「开始运行」），可用于远程指令与 `/backup` 推送。  
**直发转存格式**：`转存 [分类] <115分享链接>` 或 `云下载 [分类] <磁力/电驴/迅雷链接>`（分类可省略，省略时按标题规则自动识别，识别不出走「转存整理」的「未分类动作」；指定分类须为默认工作区已配置且目标目录未跳过；链接类型需与指令一致；同一消息混有分享与磁力链接时请分开发送）。

## 分流规则与分类说明

- **分类优先级**：频道消息中的 `#标签`（含别名，如 `#美剧` → 电视剧、`#番剧` → 动漫）最优先，标签命中即采用；`#` 前紧邻字母/数字（如 `C#电影`）或链接片段（如 `.../s/xxx#电影`）不算标签。若该分类尚未在「转存整理」配置目录映射，不会回退到其他信号，而是按跳过处理并在转存记录中注明原因。无标签时依次按「限定频道规则 → 类型字段强信号 → 通用正则规则（优先级升序，首条命中生效）→ 类型字段泛题材词兜底」判定，全部未命中走「未分类动作」。
- **类型字段推断**：频道信息块里的「类型: 动画, 动作冒险」通常不带 `#`，系统会逐行识别 `类型 / 分类 / 题材 / 标签` 字段（兼容 emoji 前缀、加粗与全角冒号），按「匹配规则 → 类型字段映射」卡片的顺序推断分类，优先整词相等再按子串包含兜底：动画 / 纪录片 / 综艺 / 少儿 / 剧种词等**强信号**优先于通用正则（如「动画, 动作冒险」判为动漫）；剧情 / 犯罪 / 动作 / 历史等**泛题材词**仅作通用正则未命中后的兜底，避免把带年份/画质特征的电影、纪录片抢成电视剧。只匹配字段行本身，不扫描简介正文；可在卡片中增删类型词、调整顺序、恢复默认（清空自定义配置回落内置默认），或用开关整体关闭。映射为空时回落内置默认；单字类型词、跨分类重复词会在卡片与接口中给出非阻断提示。
- **匹配范围（仅标题行 / 整条消息）**：规则默认匹配整条消息；选「仅标题行」时只匹配消息首个有效行（自动跳过纯表情行与链接行），可避免正文简介、演职员表误命中分类。
- **限定频道**：规则可填写一个或多个频道名（忽略大小写与 `@` 前缀），留空表示对全部频道生效；限定频道的规则优先于类型字段与通用规则，可用于人工精确覆盖（如某频道「类型: 动画」实际是动画电影时，用限定频道规则改判）。
- **规则导入 / 导出与批量启停**：「匹配规则」页工具栏提供「全部启用」「全部停用」「导出规则」「导入规则」。导出为 JSON 文件（含匹配范围、限定频道、优先级、说明）；导入时按「正则 + 匹配范围 + 限定频道 + 分类」去重，并由后端统一校验正则（Python 语法、长度上限、回溯风险），未带优先级或优先级不合法的规则追加到现有最大优先级之后，导入后需点击保存生效。行内失焦、保存前均调用后端校验并展示原文错误；上移/下移只交换相邻两条规则的优先级（保留其他规则的自定义间隔）。
- **保存提示（非阻断）**：保存规则时返回提示并在页面告知：重复/被遮蔽规则（同正则 + 范围 + 限定频道）、优先级并列、分类未配置目录映射、限定频道不在已添加频道中；历史数据里的非法正则会在 GET 接口标记 `pattern_error` 并在行内提示。
- **黑名单与放行词**：黑名单分频道 / 关键词 / 文件名三类；频道黑名单默认按子串匹配（如「电影」会命中 `@经典电影`），以 `=` 开头表示精确匹配（如 `=some_channel`，忽略 `@` 与大小写）；「放行词」为白名单，消息命中放行词时跳过频道与关键词黑名单（用于个别消息破例放行），文件名规则与体积下限仍照常生效。测试器结果会标出「放行词命中」。
- **目录跳过与原因记录**：分类未配置目录映射、或分享转存目录 / 云下载目录设为跳过时，该条不入队，并在转存记录中写明跳过原因（未分类且动作跳过 / 分类未配置目录映射 / 分享转存目录设为跳过 / 云下载目录设为跳过）。「转存整理」中云下载目录留空时跟随分享转存目录；分享转存目录设为跳过且云下载留空时，云下载同样跳过。
- **追更沿用历史目录**：同一分享链接增量追更时，默认沿用上次成功记录的目录；关闭「系统设置 → 转存控制 → 追更沿用历史目录」后按当前规则重新分类。若消息或指令显式指定了分类 / 目录，仍以显式指定为准。沿用期间若当前规则判出的分类与历史不一致（或当前未分类），转存记录会标注「沿用历史目录 …（当前规则判为 X，未生效）」；确认要改判时，建议先把旧目录文件移动到新目录，再到「记录查询 → 转存记录」对该分享点「改判」，系统按当前规则重新判定并更新该分享全部记录，后续追更沿用新目录（已转存旧文件不会自动移动）。
- **自动归档与转存分类联动**：定时自动归档规则新增「转存分类」列（可选，留空=不限）。限定分类的规则只认领转存记录分类一致的文件（如 `转存整理 → 归档规则` 中 `/最近接收 → /动漫` 设为「仅 动漫」、`/最近接收 → /电视剧` 设为「仅 电视剧」），同名剧（如 `/电视剧/雪中悍刀行` 与 `/动漫/雪中悍刀行` 同时存在）会按转存记录分类精准落入对应总库，不再由规则顺序决定；分类一致时即使文件名无集数标识也不再被「两库同名歧义」拦截。分类通过成功转存记录的落盘条目（`dest_ids`）反查（分享转存由落盘反查写入；云下载完成时记录 115 任务返回的 `file_id`，即目标目录中的文件/文件夹条目），来源不明或历史无落盘记录的文件不会被限定分类的规则移动（留在源目录）。同一源目录下若混用限定与未限定规则，未限定规则会自动避开已被显式分类规则认领的分类（显式优先，与规则顺序无关）；建议同一源目录的多条总库规则都设置分类。预览与完成通知会显示「转存分类条件跳过」计数，便于排查。边界优化：规则源目录是分类转存目录的一级父目录时按顶层子目录名兜底反查分类；转存/云下载记录的落盘条目支持一键「补全落盘记录」（转存记录页），云下载完成无 `file_id` 时按名称在目标目录兜底定位并记录 `dest_cid`；云下载记录同样支持「按当前规则改判」；分类路由改名/删除时自动同步（改名）或清空（删除）归档规则中的分类，页面会提示受影响的规则数；同源目录混用限定/未限定规则时给出提示并可「批量补全分类」；源目录不在任何分类转存/云下载目录、或规则分类已失效时在规则列表与保存时给出非阻断告警；云下载模式新增「云下载根目录单文件」开关（默认关闭，开启后根部散落单文件回落按文件名匹配）；整理账本记录规则分类并支持按分类筛选。
- **同名去重与强制转存**：按文件名去重只在选中的目标目录内比对（标题、分享顶层文件夹名与真实文件名）；命中时记录状态为「重复」并写明目标目录与同名条目。同一分享加更请用原链接追更；若确属新分享的新内容，可在转存记录对该条点「强制转存」仅对本次跳过同名去重（115 可能生成同名副本文件夹，如 `名称(1)`），无需修改全局开关。
- **规则测试器**：可填写频道名模拟真实消息，展示命中来源（标签 / 限定频道规则 / 通用正则规则 / 类型字段强信号或泛题材词兜底 / 无）、解析出的类型字段与推断结果、命中优先级、其他同样命中但排序靠后的候选、分享与云下载各自的目标目录与跳过原因、追更沿用历史目录提示、放行词命中与「分类未配置目录映射」提示。沙盒的跳过判定按消息实际包含的链接类型分别计算（如分享目录设为跳过但云下载目录有值时，纯云下载/混合消息不会误报跳过）。

## 数据备份与迁移

> **备份配置推荐顺序**：先备好通道凭据，再开总开关。①「系统设置 → 消息通知」配好 TG Bot 并保存（TG Bot 通道依赖它）；②「系统设置 → 备份恢复」下方填 WebDAV 地址与账号并测试连接通过（未通过时「WebDAV 云端」开关不可勾选），保留份数可设 1~100；③ 本地存储通道无需额外配置（写入 `data/backups/`，自动保留最新 10 份）→ 回到「定时自动备份」开启「自动备份」总开关 → 至少勾选一种备份途径 → 设置备份间隔（天）与推送时间（默认 04:00）→ 点击「保存设置」→ 建议先手动导出一次备份或迁移包确认文件可用，再按需做恢复演练。含凭据的导出与恢复均需验证当前登录密码。

- **自动/手动快照**：定时自动备份按固定北京时间（Asia/Shanghai）判定，分三条通道：TG Bot（JSON，超过 8MB 自动 Gzip，剔除登录密码与通知密钥等敏感凭据）、WebDAV（整机迁移包 ZIP：瘦身数据库 + `.nfo`，不含凭据，`auto/` 按保留份数轮转）、本地 `data/backups/`（JSON.GZ，保留 10 份）。也可在网页手动导出/导入，或转发给 Bot 回复 `/restore confirm` 恢复。
- **整机迁移 ZIP 包**：网页端支持估算体积后流式导出/恢复数据库快照、可选凭据与本地 `.nfo`/海报资产；默认导出瘦身数据库副本（关闭后导出完整数据库），勾选凭据时包内 `credentials/` 含凭据文件；冷备份可直接复制 `data/` 目录。
- **恢复凭据的安全校验**：从迁移包或 WebDAV 恢复包含凭据与会话的数据前，必须输入当前登录密码（请求头传递，不进入 URL）；恢复成功后自动轮换签名密钥并吊销恢复前签发的全部会话，当前页面会自动续签保持登录，其他设备需重新登录。文件与数据库恢复采用预暂存 + 快照回滚，任一步失败自动恢复原状态。

## OpenList 媒体直链（可选）

OpenList 为可选的媒体播放链路增强，**默认关闭**，关闭后后台不再巡检或联动 OpenList，也不影响原有转存、云下载与刮削链路。

```bash
docker compose --profile openlist up -d   # 启动内置 OpenList（数据目录 ./openlist_data，默认仅绑定 127.0.0.1:5244）
```

> **为什么 `docker compose up -d --build` 没拉起 OpenList？** OpenList 定义在 compose 的 `openlist` profile 下，默认不启动（互不影响主程序）。需改用 `docker compose --profile openlist up -d`，或在 `.env` 写入 `COMPOSE_PROFILES=openlist` 后普通的 `docker compose up -d` 才会一并启动它（此时 `docker compose down` 也会一起停掉 OpenList）。OpenList 使用固定镜像，无需 `--build`。启动后用 `docker compose --profile openlist ps` 确认 `autosave115-openlist` 为 healthy，首次启动的管理员随机密码在 `docker compose --profile openlist logs openlist` 日志中。

> **安全与权限**：默认仅监听 `127.0.0.1:5244`，需经反向代理或 SSH 隧道访问；电视/手机直连播放请在 `.env` 显式设置 `OPENLIST_BIND_IP=0.0.0.0`（并务必配合强密码 + 反代 HTTPS）。容器默认以非 root（`OPENLIST_PUID=1000` / `OPENLIST_PGID=1000`）运行，NAS 上可改为宿主实际 uid/gid，避免 `openlist_data/` 权限混乱。

> **配置顺序与 STRM 开关关系**：OpenList 服务开关（系统设置 → 媒体服务，全局）与「STRM 生成」总开关（媒体中心 → 策略与设置，按工作区）**相互独立**，单独开启并配置 OpenList 不会生成或改动任何 `.strm` 文件。推荐按「启用 OpenList 服务 → 配置 115 存储 → 绑定挂载映射 → 填写 STRM 公网地址与挂载路径 → 最后开启「STRM 生成」总开关 → 一键链路自检 → 立即生成 / 重建 STRM」的顺序配置，地址与映射确认无误后再开 STRM 最稳妥。补充：关闭 OpenList 服务时 STRM 仍可生成（自检第 2 步内网探测会跳过）；OpenList 服务已开启但当前工作区未绑定映射时，重建 STRM 会附带一条非阻断提醒，仍按已保存的 URL 与前缀生成。

1. **启用服务**：在「系统设置 → 媒体服务」的 OpenList 服务卡片中开启，填写容器内地址（同 compose 默认 `http://openlist:5244`）与 OpenList 管理员账号密码；开启两步验证时按提示补填验证码。保存后输入框会自动隐藏：管理员密码仅保存至 `data/openlist_admin.txt`（权限 0600），不写入数据库、不写日志、不回传前端，界面只显示用户名与「是否已配置」。
2. **配置存储**：在 OpenList 面板中添加「115 Open」类型存储，驱动状态需为正常（work）。
3. **按工作区映射**：在「媒体中心 → 策略与设置」的 OpenList 挂载映射卡片中，为该账户选择对应存储并填写 OpenList 存储挂载路径（如 `/115-acc1`），系统会同步「STRM 挂载前缀」`/d/115-acc1`（自动同步仅在从下拉选择存储时触发，即使「STRM 生成」总开关尚未开启也会同步该表单值，也可手动修改前缀）。
   - **路径约定**：该存储的根目录必须指向与本账户「115 根路径剥离」相同的媒体库目录（例如媒体库根为 `/影视库`，OpenList 存储的根文件夹也应选 `/影视库`）；存储挂载路径本身可自由命名。
   - 最终 STRM 地址为 `{OpenList 外网地址}{STRM 挂载前缀}/{相对媒体库根的路径}`，卡片内提供样例与映射校验；校验失败仅告警，不会自动改写 115 侧配置。
4. **只读与降级**：OpenList 模块只调用登录、存储列表、目录浏览、文件元信息与直链探测等只读接口，绝不执行上传、删除、移动等写操作；OpenList 异常不会触发 115 风控计数、不会停止转存与云下载任务，仅展示告警并按需推送通知。
5. **迁移提示**：整机迁移包在勾选「包含凭据与 Session」时会包含 `credentials/openlist_admin.txt`，但不包含 OpenList 自身的存储配置目录 `openlist_data/`；迁移后如需沿用原 OpenList 服务，请同时迁移 `openlist_data/`，或在 OpenList 面板重新添加存储（重新添加后需回媒体中心重新选择映射并同步 STRM 前缀）。若未迁移 `openlist_data/`，OpenList 容器会重新生成随机管理员密码，请从容器日志读取新密码，并在 OpenList 服务卡片点击「更换」重填。
6. **回滚**：关闭 OpenList 服务开关即可停止巡检与映射联动；如需彻底停止 OpenList 直链，请先在「媒体中心 → 策略与设置」的 STRM 卡片中关闭「STRM 生成」总开关并保存（或清空「OpenList 外网地址」与「OpenList 挂载路径」），此后不再生成新的 OpenList 直链。已生成的 `.strm` 文件不会自动删除，可手动清理；以上操作均无数据库结构变更。

### 用 Cloudflare 小黄云隐藏源站 IP（Origin Rules 自定义回源端口）

`.strm` 文件里写的是「OpenList 公网地址」，如果直接填 `http://服务器IP:5244`，任何能读到 `.strm` 的人都会拿到服务器 IP。推荐给 OpenList 单独配一个子域名（如 `ol.example.com`）走 Cloudflare 小黄云，并用 **Origin Rules 自定义回源端口** 直接回源 VPS:5244——VPS 本机无需再装 Nginx/Caddy 反代：

1. **开放回源端口**：`.env` 设 `OPENLIST_BIND_IP=0.0.0.0`（或 VPS 公网 IP）、`OPENLIST_PORT=5244`，执行 `docker compose --profile openlist up -d`。
2. **DNS**：为 `ol.example.com` 添加橙云（Proxied）A 记录指向 VPS IP。
3. **Origin Rules**（Rules → Origin Rules → Create rule）：匹配 `Hostname equals ol.example.com`（或 `http.host eq "ol.example.com"`），**Destination Port** 填 `5244`。客户端仍访问 443，由 Cloudflare 回源到 `VPS:5244`（目标端口可填 1–65535 任意端口）；Host Header / DNS Record 保持默认即可（OpenList 不校验 Host）。
4. **SSL/TLS 模式**（按源站 OpenList 是否启用 HTTPS 选择）：
   - **Flexible**：OpenList 默认只有 HTTP，可直接连通；建议在 Configuration Rules 中仅给 `ol.example.com` 单独设 `SSL = Flexible`，主域保持 Full (strict)。⚠️ 此模式下 Cloudflare → VPS 段为明文，OpenList 后台密码与登录态在公网明文传输，仅建议测试期临时使用；
   - **Full (strict)**（推荐）：给 OpenList 配置 Cloudflare Origin Certificate 并开启 HTTPS 监听，回源全程加密；
   - 无论哪种模式都请开启 **Always Use HTTPS**，确保浏览器侧始终走 HTTPS。
5. **缓存规则**：建议新增 Cache Rule，对 `ol.example.com` 的 `/api/*`、`/d/*` 设为 Bypass（`/d/` 返回的 302 默认不会被缓存，此规则用于避免以后误缓存）。
6. **防火墙（重要）**：5244 对外暴露后，他人可直接访问 `http://VPS_IP:5244` 绕过 Cloudflare，必须只放行 Cloudflare 回源 IP 段访问 5244（**云安全组**或宿主机 **`DOCKER-USER` 链**，注意 Docker 端口映射会绕过 ufw 的 INPUT 规则）。完整规则与「自动拉取最新 Cloudflare 段」脚本见下方[防火墙配置](#防火墙只放行-cloudflare-回源-ip含自动更新脚本)。
7. **面板填写**：在「媒体中心 → 策略与设置 → STRM 直链与 Emby 联动」中，将「OpenList 公网地址」填为 `https://ol.example.com`（不要带端口、`/d/` 或末尾斜杠），保存后到「媒体中心 → STRM 生成」点击「立即生成 / 重建 STRM」批量重写已有 `.strm`，再用「一键链路自检」确认 302 正常。
8. **播放链路**：播放器请求 `https://ol.example.com/d/...`（443）→ Cloudflare 按 Origin Rule 回源 `VPS:5244` → OpenList 返回 302 到 115 CDN → 播放器直连 115 CDN 拉流；视频流量不经过 Cloudflare，也不暴露服务器 IP。自检第 2 步仍走容器内网 `http://openlist:5244` 探测，不受影响。
9. **加固建议**：OpenList 管理员使用强密码并开启两步验证；可用 Cloudflare Access 保护整个子域并对 `/d/*` 设 Bypass 放行播放器；`/d/` 为免签直链，拿到 URL 即可播放，挂载前缀避免使用易猜名称，也不要外传 `.strm` 直链。

#### 防火墙：只放行 Cloudflare 回源 IP（含自动更新脚本）

> 说明：项目 `backend/config.py` 内置的 `_CLOUDFLARE_PROXIES` 只用于**应用层**判断可信代理（采信 `CF-Connecting-IP` / `X-Forwarded-Proto`，决定真实 IP、登录限速与 Secure Cookie），**不是防火墙名单**，也不会自动跟随 Cloudflare 官方更新；防火墙白名单请以官方实时列表为准。

**Cloudflare 官方回源段（实时拉取，勿写死）**

- IPv4：<https://www.cloudflare.com/ips-v4>（当前 15 个段）
- IPv6：<https://www.cloudflare.com/ips-v6>（当前 7 个段）

**方式一：云厂商安全组（推荐，最省心，不受 Docker 绕过 ufw 影响）**

- 入站规则：协议 `TCP`、端口 `5244`、来源 = 上面两个 URL 中的全部 IPv4 与 IPv6 段，其余来源拒绝；
- 若云平台支持「托管前缀列表 / Cloudflare 托管 IP 组」请直接引用，Cloudflare 调整段时会自动同步；否则手动更新（或定时用云厂商 CLI 同步）；
- 注意别漏 IPv6 段（VPS 启用 IPv6 时 Cloudflare 可能走 v6 回源）。

**方式二：宿主机 `ipset` + `DOCKER-USER`（没有安全组时使用）**

Docker 映射端口走的是转发链，`ufw` 的 INPUT 规则拦不住；需在 `DOCKER-USER` 链按「先放行 Cloudflare 段、再拒绝其它来源」匹配。先安装依赖（Debian/Ubuntu）：

```bash
sudo apt-get install -y ipset curl
```

把下面脚本保存为 `/usr/local/sbin/cf-allow-5244.sh` 并 `chmod +x`，每次运行都会从官方端点拉取最新段并幂等重建规则（拉取失败或内容异常时保留旧规则，不影响现有访问）：

```sh
#!/bin/sh
# /usr/local/sbin/cf-allow-5244.sh
# 作用：5244 端口只允许 Cloudflare 官方回源段访问（Docker 端口映射需在 DOCKER-USER 链生效）
set -eu

TMP4=$(mktemp); TMP6=$(mktemp)
trap 'rm -f "$TMP4" "$TMP6"' EXIT

# 1) 从 Cloudflare 官方端点拉取最新 IPv4 / IPv6 回源段
curl -fsSL --max-time 20 https://www.cloudflare.com/ips-v4 | tr -d '\r' > "$TMP4"
curl -fsSL --max-time 20 https://www.cloudflare.com/ips-v6 | tr -d '\r' > "$TMP6"
grep -Eq '^[0-9]+\.[0-9]+\.[0-9]+\.[0-9]+/[0-9]+$' "$TMP4" || { echo "ips-v4 内容异常，放弃更新"; exit 1; }
grep -Eq '^[0-9a-fA-F:]+/[0-9]+$' "$TMP6" || { echo "ips-v6 内容异常，放弃更新"; exit 1; }

# 2) 刷新 ipset 集合（v4 / v6）
ipset create cf4 hash:net -exist
ipset create cf6 hash:net family inet6 -exist
ipset flush cf4; ipset flush cf6
while read -r net || [ -n "$net" ]; do [ -n "$net" ] && ipset add cf4 "$net" -exist; done < "$TMP4"
while read -r net || [ -n "$net" ]; do [ -n "$net" ] && ipset add cf6 "$net" -exist; done < "$TMP6"

# 3) 幂等重建 DOCKER-USER 规则：先放行 Cloudflare 段，再拒绝其它来源
iptables -L DOCKER-USER -n >/dev/null 2>&1 || { echo "未找到 DOCKER-USER 链，请确认 Docker 已启动"; exit 1; }
while iptables -C DOCKER-USER -p tcp --dport 5244 -j DROP 2>/dev/null; do iptables -D DOCKER-USER -p tcp --dport 5244 -j DROP; done
while ip6tables -C DOCKER-USER -p tcp --dport 5244 -j DROP 2>/dev/null; do ip6tables -D DOCKER-USER -p tcp --dport 5244 -j DROP; done
while iptables -C DOCKER-USER -p tcp --dport 5244 -m set --match-set cf4 src -j ACCEPT 2>/dev/null; do iptables -D DOCKER-USER -p tcp --dport 5244 -m set --match-set cf4 src -j ACCEPT; done
while ip6tables -C DOCKER-USER -p tcp --dport 5244 -m set --match-set cf6 src -j ACCEPT 2>/dev/null; do ip6tables -D DOCKER-USER -p tcp --dport 5244 -m set --match-set cf6 src -j ACCEPT; done
iptables  -I DOCKER-USER -p tcp --dport 5244 -j DROP
iptables  -I DOCKER-USER -p tcp --dport 5244 -m set --match-set cf4 src -j ACCEPT
ip6tables -I DOCKER-USER -p tcp --dport 5244 -j DROP
ip6tables -I DOCKER-USER -p tcp --dport 5244 -m set --match-set cf6 src -j ACCEPT
echo "[cf-allow-5244] 已更新：$(grep -c . "$TMP4") 个 IPv4 段 / $(grep -c . "$TMP6") 个 IPv6 段"
```

首次执行并设置每日自动刷新（iptables/ipset 规则重启后会丢失，需 `@reboot` 重放）：

```bash
sudo /usr/local/sbin/cf-allow-5244.sh
sudo crontab -e
# 写入以下两行：
17 4 * * * /usr/local/sbin/cf-allow-5244.sh >> /var/log/cf-allow-5244.log 2>&1
@reboot sleep 30 && /usr/local/sbin/cf-allow-5244.sh >> /var/log/cf-allow-5244.log 2>&1
```

验证（`ACCEPT` 必须排在 `DROP` 之前；规则只影响转发流量，不影响本机访问 `127.0.0.1:5244`）：

```bash
sudo iptables -L DOCKER-USER -n --line-numbers
curl -m 5 http://VPS_IP:5244/ping       # 从外部机器执行：应超时/被拒
curl -m 5 https://ol.example.com/ping   # 经 Cloudflare 访问：应正常返回
```

> 若 VPS 未启用 IPv6，可删去脚本中 `ip6tables` / `cf6` 相关行；使用 firewalld 或 nftables 原生后端的机器，`iptables-nft` 命令同样作用于 Docker 转发链，规则思路一致。

### 升级 OpenList 版本（可选，建议保持固定版本）

`docker-compose.yml` 中的 OpenList 镜像固定为 `openlistteam/openlist:v4.2.10`，**不会随社区更新自动升级**。如无明确需求（115 驱动修复、直链 302 相关修复、安全问题等），**建议保持固定版本**，不要改成 `latest`：本项目只通过只读 HTTP 接口与 OpenList 交互，当前版本已与 STRM 生成、映射校验和链路自检适配完毕，盲目追新只会引入不必要的兼容风险。

**如何单独升级 OpenList**（只重建 OpenList 容器，不重建主程序镜像，不影响 `data/`、转存队列与已有 `.strm`）：

```bash
cd 115autosave

# 1. 备份 OpenList 数据（配置、存储授权与内部数据库都在这里；降级时必须用它回滚）
cp -r openlist_data ../openlist_data.bak-$(date +%F)

# 2. 编辑 docker-compose.yml，把 openlist 服务的 image tag 改为目标版本（如 v4.2.10 → v4.2.x）

# 3. 只拉取并重建 OpenList（--no-deps 保证不动 autosave115，且不要加 --build）
docker compose --profile openlist pull openlist
docker compose --profile openlist up -d --no-deps openlist

# 4. 查看启动与数据自动迁移日志，确认无报错
docker compose logs -f openlist
```

升级后到面板依次确认：**「系统设置 → 媒体服务」OpenList 服务卡片状态** → **「媒体中心 → 策略与设置」映射校验** → **「STRM 生成」一键链路自检**。已有 `.strm` 文件不受影响，只要 OpenList 的 `/d/` 仍能 302 就照常播放。

**升级注意事项**

- **先备份 `openlist_data/`**：OpenList 升级会自动迁移内部配置与数据库，新版本迁移后的数据旧版本可能读不了；回滚时需先把 tag 改回旧版本并恢复备份，再执行 `up -d --no-deps openlist`。
- **跨大版本先看上游 Release Notes**：重点关注 115 存储驱动、`/d/` 直链与签名/代理行为、登录与两步验证的变化。
- **存储可能需要重新授权**：升级后 115 存储状态变异常时，映射校验会报「存储当前状态异常」，到 OpenList 后台重新授权即可，本程序无需改动。
- **挂载路径或 storage id 变化**：映射校验会报「未找到对应存储」或「名称不一致」，到「OpenList 挂载映射」卡片重选存储并同步 STRM 挂载前缀，再点「立即生成 / 重建 STRM」。
- **管理员密码重置或强制两步验证**：到「系统设置 → 媒体服务」重新填写密码/验证码。
- **保持 `/d/` 直链行为不变**：存储需关闭 Web/下载代理、放行无签访问；若自检提示「返回 200（开启了代理中转）」或「返回 401/403（开启了签名或目录密码）」，按提示在 OpenList 中调整。
- **影响范围隔离**：即使新版本接口不兼容，也只是 OpenList 状态、映射校验与自检降级告警，不会影响 115 转存、云下载、目录整理与刮削，也不会触发 115 风控计数。

## 风险提示

- 115 转存基于 Cookie 与官方自用接口，虽已内置串行门闸、风控退避与每日限额，仍建议先用测试账号试跑。
- Userbot 监听使用真实 TG 账号，存在封号风险，务必使用小号；公开频道优先使用网页轮询。
- 本项目仅供个人学习研究使用。

## 技术栈与本地开发

FastAPI + SQLite + Telethon + [p115client](https://github.com/ChenyangGao/web-mount-packs) ｜ Vue 3 + Element Plus + ECharts ｜ Docker

```bash
# 后端
python -m venv .venv
.venv/Scripts/pip install -r backend/requirements.lock.txt   # 完整开发/测试依赖（含 pytest 与 Ruff；生产镜像使用 backend/requirements.lock）
.venv/Scripts/python -m uvicorn backend.main:app --port 8000 --reload

# 前端
cd web && npm install && npm run dev     # 开发预览（/api 代理到 8000）
cd web && npm run lint && npm run test:unit && npm run build  # 静态检查 + Vitest 单元测试 + 预构建到 backend/static
cd web && npx playwright install msedge && npm run test:e2e # 可选：浏览器冒烟测试（Windows 配置使用 msedge；Linux/CI 使用 chromium，CI 已集成）

# 测试与检查
.venv/Scripts/ruff check backend tests
.venv/Scripts/python tests/test_worker_mock.py
.venv/Scripts/python -m pytest tests --ignore=tests/test_worker_mock.py -q
```

- **Python 版本**：开发与 CI 统一为 3.12（见仓库根目录 `.python-version` 与 Docker 基础镜像），本地虚拟环境请使用同版本，避免依赖轮子与检查规则漂移。
- **虚拟环境路径**：以上命令按 Windows 写成 `.venv/Scripts/`，Linux / macOS 请改为 `.venv/bin/`。
- **接口文档开关**：OpenAPI 文档默认关闭（生产不暴露 `/docs`、`/redoc`、`/openapi.json`）；本地调试时设置环境变量 `OPENAPI_ENABLED=1` 再启动即可开启（Docker 部署可在 `.env` 设置后重建容器）。

## 容量与并发边界（SQLite）

数据层采用**单连接 SQLite + 全局 RLock**（WAL、`synchronous=NORMAL`、`busy_timeout=60000`），所有读写串行执行。这是刻意为家用 NAS / 单机值守场景选择的模型，不是通用高并发数据库：

- **适合**：单实例、个位数 115 工作区、转存/刮削队列以「几十条/分钟」量级吞吐，历史记录在数万至十几万行内；串行写入能消除锁竞争与「database is locked」，也便于冷备份直接复制 `data/`。
- **不适合**：多进程/多副本同时挂载同一数据库文件、跨机共享 `data/` 目录，或需要成百上千 QPS 的外部系统直连写库。此类场景请改为单写入者部署（一个服务实例），前端与外部集成统一走 API。
- **观测**：登录后可访问 `GET /api/metrics` 查看队列积压与最老排队时长、门闸占用、工作器运行/暂停与卡死状态、各账户风控等级以及数据库（含 WAL）体积，便于在积压或库膨胀前扩容/清理。
- **注意**：长事务会阻塞其余所有写入，后台批量任务已按批提交；自行扩展功能时请避免在持有 `db.transaction()` 的路径里做网络请求或长时间计算。
