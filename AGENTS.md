# 115AutoSave 工程开发与模块化规范

所有新增功能、重构与缺陷修复必须遵守以下规则，防止再次出现难以维护的单体大文件。

---

## 1. 单文件行数红线（防单体膨胀）

由 [scripts/check_file_sizes.py](scripts/check_file_sizes.py) 与 CI 自动校验：

- **默认硬上限**：`backend/**/*.py` 与 `web/src/**/*.{vue,js,css}` 任意新建或常规文件 **不得超过 800 行**（超过 **600 行** 时应主动规划拆分，不再继续叠加新业务块；样式文件同样受红线约束，膨胀时拆分为组件级 CSS）。
- **历史基线只减不增（Ratchet）**：`scripts/check_file_sizes.py` 的 `LEGACY_CAPS` 豁免已清空，全部文件统一遵守 800 行上限，**禁止往大文件中堆砌新功能**；如需扩展能力，必须拆出独立子模块或子组件。

---

## 2. 后端模块化规范（Python / FastAPI）

1. **路由层（`backend/api/`）**
   - 独立大业务新建 `backend/api/<domain>.py` 并在 `backend/main.py` 注册；
   - 主管理接口按子域放入 `backend/api/manage/<sub_domain>.py`，在 `backend/api/manage/__init__.py` 聚合路由并保留门面重导出。
2. **115 客户端层（`backend/pan115/`）**
   - `client.py` 仅维护核心 SDK 单例、风控限速、登录态/容量缓存与基础网盘读写；
   - 认证与扫码逻辑放 `auth.py`，定时整理匹配引擎放 `auto_move.py`；新增重量级网盘能力单独建模块，并通过延迟 `_pan()` 读取 `client` 门面（避免循环依赖且确保单测 `patch` 生效）。
3. **后台任务层（`backend/worker/`）**
   - 媒体整理/刮削相关放 `backend/worker/media_worker/` 对应子模块（`common` / `scanner` / `reports` / `organize` / `scrape` / `scheduler`）；
   - 定时巡检/通知/离线/备份/自动整理相关放 `backend/worker/jobs/` 对应子模块（`notify` / `health` / `offline` / `digest_backup` / `auto_move`）；
   - 子包 `__init__.py` 只做**薄门面**：统一持有跨模块共享的运行态变量（如锁、队列、任务引用）并完整重导出既有符号，禁止把多个业务域混写进同一文件。
4. **共享状态与测试兼容**
   - 拆分子包时，跨模块共享的可变状态与外部/测试会 `patch` 的钩子必须经门面访问（如 `_mw().xxx` / `_jobs().xxx` / `_pan().xxx`），严禁在子模块中复制一份独立状态副本。

---

## 3. 前端组件化规范（Vue 3 / Element Plus）

1. **页面与子组件职责分离**
   - `web/src/views/*.vue` 只做**薄容器**（布局、顶栏状态、路由/Tab 切换与轻量协调）；
   - 独立的业务卡片、Tab 页签、复杂弹窗、独立表格统一拆分到 `web/src/components/<feature>/*.vue`（参考 `components/media/`、`components/dirs/`）。
2. **样式作用域与 Teleport 规则**
   - 同一页面多个子组件共享样式时，提取为 `web/src/components/<feature>/<feature>.css`，统一以页面根类（如 `.media-page`、`.dirs-page`）做作用域前缀；
   - **严禁**在纯 `.css` 文件中残留 Vue 专有语法（`:deep(...)`、`:global(...)`、`:slotted(...)`）；
   - 挂载到 `<body>` 的弹出层（如 `el-tooltip`、`el-popover`）不能加页面根类前缀，应使用独立 `popper-class` 精确匹配。
3. **交互、校验与文案一致性**
   - **禁止面向用户的开发英文术语**：按钮、标题、提示中不得出现 `Dry-Run`、内部变量名（如 `pace_factor`）等开发术语；保留常见行业缩写（如 `TMDB`、`NFO`、`SHA1`、`Cookie`、`MB/GB/TB`）。
   - **数字输入**：统一使用主题默认的左右 `-` / `+` 胶囊步进器（`el-input-number` **禁止**加 `controls-position="right"`），单位紧贴步进器右侧不换行，同时做前端整数/上下界校验与后端 Pydantic 严格校验。
   - **二次确认与危险操作视觉规范**：全站所有二次确认统一使用 `confirmAction`（[confirmDialog.js](web/src/composables/confirmDialog.js)）弹出居中 Aurora Glass 确认框（禁止再使用零散的 `el-popconfirm` 气泡）；所有删除、清空、覆盖、停止类确认按钮统一使用红色 `danger` 样式。
   - **醒目弹窗与轻提示（Toast）职责分离规范**：凡涉及阻塞性前置校验（如必填项缺失、前置开关未开启）、参数不合规、或无法继续执行的关键提示，**必须**使用居中弹窗 `alertWarning`（[confirmDialog.js](web/src/composables/confirmDialog.js)）醒目告知用户；胶囊/顶部轻提示（`toast.success` / `ElMessage.success` 等）仅用于展示「已保存」「登录成功」「删除成功」「已入队」等结果性结论。
   - **字段/标题旁说明图标与悬浮提示规范**：全站所有标题、表头、表单标签或选项旁的说明提示统一使用 `<el-tooltip placement="top" effect="dark">` 搭配 14px `<el-icon class="info-tip-icon" :size="14" tabindex="0"><InfoFilled /></el-icon>`（默认浅灰 `--text-muted`，悬停/聚焦变主色 `--el-color-primary`，样式由 `web/src/style.css` 全局定义；禁止再使用 `QuestionFilled` 问号图标、自定义圆形 `?` 按钮或 `effect="light"` 浅色点击气泡）；带冒号的标签（如 `未分类动作：`）图标须放在**标签文字之后、冒号之前**（即 `标签名 ⓘ：`）。
   - **提示性文字统一胶囊卡片规范（Tip Box / Callout）**：全站所有位于表单项下方、卡片内、弹窗内的独立功能解释、操作指引、注意事项或警告性提示文字，**必须统一采用虚线胶囊提示条风格（细虚线边框 + 半透明微透底色 + 圆角内边距，继承整机迁移包「核心保障」视觉规范）**，严禁使用散落无包裹的裸露纯文本；
     - **视觉结构**：统一使用全局 `.tip-box` / `.tip-block`（或通过设置表单项子元素 `.tip` 自然继承），具备 `padding: 6px 10px; border-radius: var(--r-sm); border: 1px dashed ...; background: rgba(...); line-height: 1.55;`；
     - **色彩语义自适应**：普通功能解释与指引采用浅蓝紫微透底与主色虚线；警告与重启注意事项（含 `⚠️`、`.warn-text`、`.is-warn`）采用暖橙黄微透底与橙黄虚线；成功与安全保证（`.is-success`）采用柔绿微透底与绿虚线，全站日间与暗黑模式全覆盖；
     - **行内伴随文字隔离**：开关（`el-switch`）右侧的单行伴随说明、步进器右侧单位等行内跟随文字维持自然文本流排版，严禁误加外框与底色。
   - **筛选胶囊与分段控件激活态规范**：全站所有横向筛选胶囊（`.cat-chip`、`.m-chip`、`.status-chip`、`.capsule-chip`）与分段切换控件（`.seg-group` / `.seg-btn`、`el-radio-group` + `el-radio-button`，样式均由 `web/src/style.css` 全局统一定义）的选中激活态必须采用**实心主色蓝底白字**（`background: var(--el-color-primary, #256bf5); color: #ffffff; font-weight: 600;`），严禁使用白底蓝字作为激活态，确保日/夜间模式与多级筛选视觉一致。
   - **布尔配置开关统一胶囊卡片规范**：全站所有非表格/列表多选的布尔配置开关（功能开关、过滤选项、随动选项、弹窗附加选项等），**严禁**使用裸露 `<el-checkbox>` 复选框，必须统一采用 `.feature-switches-grid` + `.feature-switch-pill` 胶囊开关卡片（左侧标题与一行简述、右侧 `<el-switch>`，开启态带 `.is-active` 主色边框微透底，样式由 `web/src/style.css` 全局统一定义），与「分流归档」保持一致。`<el-checkbox>` 仅限表格行勾选与批量多选场景。
   - **敏感凭据/密钥输入统一隐匿与更换规范**：全站所有敏感凭据字段（如 API Key、Token、密码、Secret、WebDAV 凭据等），保存后界面**必须自动隐去明文输入框**，仅展示脱敏/已配置状态（`✓ 已配置（不回显）` 等绿标）与「更换」按钮；点击「更换」后才展开输入框与独立「保存」按钮（参考 `WebDAVSettings.vue` 与 `MediaStrmCard.vue`），且接口返回前端时禁止下发明文密钥。
   - **下拉菜单文字不准截断规范**：全站所有 `<el-select>` 下拉框**严禁**添加 `fit-input-width` 属性锁死弹层宽度，避免窄触发器导致选项文字被截断为 `…`（如 `云...`）；同时由 `web/src/style.css` 全局保证 `.el-select__popper .el-select-dropdown` 采用 `width: max-content !important; min-width: 100%; max-width: 92vw;`，确保弹层至少与输入框等宽且长选项可自动撑开完整展示。
   - **截断文案气泡完整展示规范**：全站所有因布局限制采用单行省略（`text-overflow: ellipsis`）或多行截断（`-webkit-line-clamp`）的文案（如 `.feature-hint`、长路径、长标题等），**严禁**为迁就文字而破坏既有布局；必须通过全局 `installEllipsisTooltips`（[ellipsisTip.js](web/src/composables/ellipsisTip.js)）在桌面端鼠标悬停、移动端点击时自动弹出深色气泡展示完整文案（如有额外完整文案可挂载 `data-full-tip` 属性），确保任何情况下用户都能查看全文。
   - **移动端触控、悬浮层与布局规范**：
     - **可点击/可关闭标签（`el-tag`、`closable`、`bookmark-tag`）**：禁止使用 `size="small"` 裸排充当交互按钮，统一保证桌面端 `min-height: 28px`、移动端（`≤768px`）`min-height: 32px` 且 `×` 关闭图标热区 `≥18×18px`（由 `web/src/styles/element-widgets.css` 全局兜底）；与上方搜索/工具区必须保留 `≥10px` 间距。
     - **底部悬浮栏（`position: fixed`）**：必须使用 `<Teleport to="body">` 避开父容器滚动与合成层裁剪；居中统一用 `left: 0; right: 0; margin: 0 auto` + 独立上下滑入过渡（禁止与 `transform: translateX(-50%)` 混用），移动端按钮高度 `≥32~34px`。
     - **下拉菜单与右键菜单**：所有 `<el-dropdown>` 必须显式指定 `trigger="click"`（避免手机触屏下默认 `hover` 失灵）；桌面自定义右键菜单（如 `FileContextMenu`）必须在移动端/无悬停设备（`<=768px` 或 `hover: none`）屏蔽。
     - **横滑容器与固定操作**：路径栏、日期栏、分类胶囊等可能溢出的横向条优先复用 `ScrollStrip.vue` 提供渐隐/箭头提示，左侧返回与右侧复制/收藏等固定图标必须置于滚动区外侧，防止被裁切。
     - **多卡片双列布局**：**严禁**使用 CSS `column-count` / `columns: 2`（易导致左空右堆与卡片跳列），统一使用显式双列 CSS Grid（`grid-template-columns: repeat(2, minmax(0, 1fr)); align-items: start; gap: 16px;`）+ `.cfg-col`/`.settings-col` 手动均衡分组；单卡分组使用全宽 `1fr`。
     - **网盘文件图标统一**：网盘列表（桌面/手机）、详情弹窗与底部操作面板统一复用 `FileTypeIcon.vue` 柔彩圆角方标，确保双端视觉一致。

---

## 4. 改动后必跑验证清单

每次提交前必须执行并通过：

```powershell
# 1. 文件行数红线检查
.venv\Scripts\python.exe scripts/check_file_sizes.py

# 2. 后端静态检查与回归测试
.venv\Scripts\python.exe -m ruff check backend tests
.venv\Scripts\python.exe -m pytest -q
.venv\Scripts\python.exe tests/test_worker_mock.py

# 3. 前端严检与生产构建（改动 web/ 时必跑，确保 backend/static 同步）
cd web
npm run lint
npm run build
```

- 拆分重构类改动必须坚持**原样抽取**（不顺手改写业务逻辑），并用 AST / 符号核对与冷启动导入测试验证零回归。

---

## 5. 通知文案与大批量分级截断规范

所有后台任务（转存、分流归档、目录整理、媒体刮削、STRM 生成、重复清理及后续新增通知形式）推送纯文本消息时，必须遵守统一规范：

1. **统一四段式结构**：
   - **标题行**：状态图标 + `115 <模块名>` + 结果（完成 / 部分完成 / 安全中断 / 触发风控熔断 / 执行异常）+ `（耗时 Xs）`；
   - **摘要统计行**：核心计数（成功 / 跳过 / 失败 / 释放空间等）；
   - **明细或异常告警区**：优先展示失败/待确认项，再展示成功明细；
   - **尾行恢复状态**：明确提示主程序转存与云下载已恢复运行（或当前停止状态）。
2. **聚合展示**：媒体类按「作品 / 剧集」聚合（不按单集平铺）；重复清理类按释放空间从大到小排序展示。
3. **大批量分级截断与纯战报模式**：
   - 常规批量最多展示 **前 5 组** 明细，超出部分统一收口为「`… 其余 X 项请前往网页「记录查询」查看`」；
   - 超大批量（如单次处理超过 **30 组/部**）自动切换为 **纯战报模式**，仅保留汇总统计与异常 Top 5，避免刷屏。
4. **长度硬兜底**：发送前统一经 `clamp_notify_text(..., max_len=3200)` 截断兜底，确保绝不触碰 Telegram 4096 字符上限导致丢消息。
5. **独立开关控制**：目录整理、媒体刮削、STRM 生成、重复清理各自受独立通知开关（默认开启，模块总开关关闭时不生效）控制；无人值守定时任务 `0 成功 0 失败` 时保持静默不打扰。
