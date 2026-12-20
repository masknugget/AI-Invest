# frontend/ — Vue3 前端应用

`frontend/` 是 TradingAgents-CN 的 Web 前端（包名 `tradingagents-frontend`，v1.0.0-preview），技术栈为 **Vue 3 + TypeScript + Vite 5 + Element Plus + Pinia + Vue Router 4**，辅以 axios（HTTP）、ECharts/vue-echarts（图表）、marked/vue3-markdown-it（Markdown 渲染）、dayjs（时间）、sortablejs（拖拽排序）、nprogress（路由进度条）、@vueuse/core（组合式工具）。它提供仪表板、单股/批量分析、股票筛选、自选股、任务中心、报告与 Token 统计、模拟交易、学习中心，以及配置/数据库/日志/同步/定时任务等管理页面，通过 `/api` 与 FastAPI 后端（app/）交互。

**构建与开发配置要点**（读自 `package.json`、`vite.config.ts`）：
- 脚本：`dev`（vite 开发服务器）、`build`（先 `vue-tsc` 类型检查再 `vite build`）、`preview`、`lint`（eslint --fix）、`format`（prettier）、`type-check`。要求 Node ≥ 18。
- Vite 插件：`unplugin-auto-import`（自动导入 vue/vue-router/pinia/@vueuse/core API 及 Element Plus 函数，生成 `auto-imports.d.ts` 与 `.eslintrc-auto-import.json`）+ `unplugin-vue-components`（Element Plus 组件按需导入，生成 `components.d.ts`）。
- 路径别名：`@`→src，另有 `@components`、`@views`、`@stores`、`@utils`、`@types`、`@api`（tsconfig.json 同步声明）。
- 开发服务器：`0.0.0.0:3000`，`/api` 代理到 `http://localhost:8000`（`changeOrigin`、`ws: true` 支持 WebSocket 代理）；`fs.allow` 放宽到仓库根，便于学习中心以 `?raw` 导入 `docs/` 下的 Markdown。
- 构建：target `es2020`，输出 `dist/`，js/资源按 hash 分目录命名，不生成 sourcemap；SCSS 全局注入 `@/styles/variables.scss`。

## 根目录配置与入口文件

| 文件 | 作用 |
| --- | --- |
| frontend/package.json | 项目清单：依赖（Vue3/Element Plus/Pinia/axios/ECharts 等）、devDependencies（Vite/TS/ESLint/Prettier/sass/自动导入插件）与 dev/build/lint 等 npm 脚本。 |
| frontend/vite.config.ts | Vite 配置：Vue 插件、API/组件自动按需导入、`@` 系列别名、3000 端口开发服务器与 `/api`→8000 代理（含 WebSocket）、es2020 构建与 hash 产物命名、SCSS 变量全局注入。 |
| frontend/tsconfig.json | TypeScript 配置：继承 `@vue/tsconfig` DOM 预设，strict 模式，路径别名映射，包含 env.d.ts 与自动生成的声明文件，排除 `__tests__`。 |
| frontend/index.html | SPA HTML 模板：中文标题/SEO 与 OG 元信息、Inter 字体预连接、PWA manifest 引用，挂载 `#app` 并加载 `/src/main.ts`。 |
| frontend/env.d.ts | 环境声明：引用 vite/client 类型、声明 `*.vue` 模块类型，定义 `VITE_API_BASE_URL`、`VITE_APP_TITLE` 等 ImportMetaEnv 字段。 |
| frontend/auto-imports.d.ts | unplugin-auto-import 自动生成的全局 API 类型声明（ref/computed/ElMessage/useRouter 等免 import 使用），勿手改。 |
| frontend/components.d.ts | unplugin-vue-components 自动生成的全局组件类型声明（El* 组件与本项目 Layout/Sync/Global 组件），勿手改。 |
| frontend/.eslintrc.cjs | ESLint 配置：vue3-essential + TS + prettier 规则集，合并自动导入 globals，关闭多词组件名限制，生产环境警告 console/debugger。 |
| frontend/.eslintrc-auto-import.json | unplugin-auto-import 生成的 ESLint globals 清单，让自动导入的 API 不被报未定义变量。 |
| frontend/.prettierrc.json | Prettier 格式化规则：无分号、单引号、2 空格、行宽 100、无尾逗号、LF 换行。 |
| frontend/.yarnrc | Yarn 配置：使用 npmmirror 淘宝镜像源，网络超时放宽到 5 分钟。 |
| frontend/yarn.lock | Yarn 依赖版本锁定文件，保证依赖树可复现安装。 |
| frontend/README.md | 前端使用说明：环境要求、安装/dev/build/preview 命令、目录结构介绍。 |
| frontend/LICENSE | 前端专有许可证（Proprietary License），版权归 hsliuping，保留所有权利。 |
| frontend/clear_auth.html | 独立调试页：展示并一键清除 localStorage 中 auth-token/refresh-token/user-info 等认证项，3 秒后跳转 /login，用于排查登录态异常。 |
| frontend/src/main.ts | 应用入口：创建 Vue 实例，注册 Pinia/Router/Element Plus（中文 locale、消息分组）与全部 EP 图标，注册全局组件，设置全局错误处理（401 自动登出跳登录），初始化主题、网络监听、API 连通与认证检查（5 秒超时），已登录则启动 token 自动刷新。 |
| frontend/src/App.vue | 根组件：NetworkStatus 网络提示 + 带过渡动画和 keep-alive（Dashboard/筛选/历史）的 router-view；首次启动调用 `/api/system/config/validate`，缺必需配置时弹出 ConfigWizard 并把向导结果写入厂家/模型/数据源配置。 |
| frontend/src/test-import.js | 遗留的导入自检小脚本，仅打印测试日志，无实际功能。 |

## public/ — 静态资源

按原样拷贝到站点根路径的静态文件，供页面直接以 URL 引用：

| 文件 | 作用 |
| --- | --- |
| frontend/public/logo.svg | 站点 Logo（蓝底立体六边形图标），用于侧边栏、登录页、favicon/apple-touch-icon 与 PWA 图标。 |
| frontend/public/manifest.json | PWA Web App Manifest：应用名 TradingAgents-CN、standalone 显示、主题色 #409EFF、logo.svg 图标。 |
| frontend/public/404-illustration.svg | 404 页插图，被 `views/Error/404.vue` 引用。 |
| frontend/public/about-illustration.svg | 关于页/项目介绍插图（TradingAgents 架构示意 SVG）。 |
| frontend/public/assets/analyst.png | 学习中心论文文章中的分析师团队结构图，由 Article.vue 的 Markdown 图片路径映射引用。 |
| frontend/public/assets/researcher.png | 学习中心文章中的多空研究员辩论流程图，同上被 Article.vue 引用。 |
| frontend/public/assets/trader.png | 学习中心文章中的交易员角色示意图，同上被 Article.vue 引用。 |
| frontend/public/assets/risk.png | 学习中心文章中的风险管理团队示意图，同上被 Article.vue 引用。 |
| frontend/public/assets/schema.png | 学习中心文章中的 TradingAgents 整体架构示意图，同上被 Article.vue 引用。 |
| frontend/public/assets/TradingAgents_paper.pdf | TradingAgents 原论文 PDF，供学习中心文章内链接下载（assets 路径副本）。 |
| frontend/public/paper/TradingAgents_paper.pdf | 同一论文 PDF 的 `/paper/` 路径副本：Article.vue 将 docs 中指向 paper/ 的链接映射到 `/paper/<文件名>`。 |

## src/api/ — 后端接口封装

统一基于 `request.ts` 的 axios 封装，按业务域导出 API 对象/函数与请求响应类型，供 views、stores、components 调用。

| 文件 | 作用 |
| --- | --- |
| frontend/src/api/request.ts | axios 核心封装：`ApiResponse` 统一响应结构、请求/响应拦截器（注入 Bearer token、401 去重处理跳登录、错误消息 3 秒节流去重、可配置重试），导出 `ApiClient` 类（get/post/put/delete，支持 skipAuth/skipAuthError 等选项）、默认 request 实例与 `testApiConnection` 连通性检测。 |
| frontend/src/api/analysis.ts | 股票分析 API：`analysisApi` 提交单股/批量分析、查进度与结果；定义 AnalysisRequest/SingleAnalysisRequest 等类型及市场/深度/数据源常量、请求校验与格式化函数、历史与任务查询、示例代码提示。 |
| frontend/src/api/auth.ts | 认证 API：登录/注册（skipAuth）、登出、刷新 token、获取当前用户信息、修改密码等，对接 `/api/auth/*`，被 auth store 使用。 |
| frontend/src/api/cache.ts | 缓存管理 API：缓存统计、分页详情、后端（MongoDB/Redis/文件）信息、按天数清理与全量清空，供 CacheManagement 页面使用。 |
| frontend/src/api/config.ts | 配置管理 API（最大的配置模块）：LLM 厂家/模型配置、数据源与市场分类分组、数据库与系统配置的 CRUD 和连通测试；附厂家/数据源/数据库类型常量、默认配置与校验函数，被 ConfigManagement、ConfigWizard 等使用。 |
| frontend/src/api/database.ts | 数据库管理 API：MongoDB/Redis 连接状态与统计、集合浏览、备份信息、连接测试；附字节/时间/运行时长格式化函数，供 DatabaseManagement 页面使用。 |
| frontend/src/api/favorites.ts | 自选股 API：收藏列表、添加/删除/更新（标签、备注、价格预警），字段兼容 symbol/stock_code，供 Favorites 页面与 Dashboard 使用。 |
| frontend/src/api/logs.ts | 系统日志 API：日志文件列表、按级别/行数读取内容与统计、导出，供 LogManagement 页面使用。 |
| frontend/src/api/modelCapabilities.ts | 模型能力 API：默认快/深模型配置、深度需求、能力徽章样式、按研究深度推荐与校验模型组合、批量初始化能力数据，供 ModelConfig/DeepModelSelector 使用。 |
| frontend/src/api/multiMarket.ts | 多市场统一查询 API：支持市场列表、跨 A股/港股/美股的股票搜索、个股信息、实时报价与日线行情，供 MarketSelector/MultiMarketStockSearch 使用。 |
| frontend/src/api/news.ts | 新闻 API：最新新闻、按股票/时间窗查询、新闻同步触发，定义 NewsItem 等类型，供仪表板快讯与个股详情使用。 |
| frontend/src/api/notifications.ts | 通知 API：未读数、通知列表（状态/类型/分页）、标记已读等；后端接口缺失时兜底返回空数据，被 notifications store 使用。 |
| frontend/src/api/operationLogs.ts | 操作日志 API：`OperationLogsApi` 类提供分页查询、统计、创建与清理；附动作类型常量/中文名/标签颜色映射与时间格式化，供 OperationLogs 页面使用。 |
| frontend/src/api/paper.ts | 模拟交易 API：账户汇总（多币种现金/权益/盈亏）、持仓、订单列表与下市价单，供 PaperTrading 页面使用。 |
| frontend/src/api/scheduler.ts | 定时任务 API：任务列表/详情、暂停/恢复/立即触发、执行历史与统计、健康状态、元数据编辑、执行记录取消/标失败/删除，供 SchedulerManagement 页面使用。 |
| frontend/src/api/screening.ts | 股票筛选 API：执行条件筛选（排序/分页）、可用筛选字段配置、行业选项，供 Screening 页面使用。 |
| frontend/src/api/stockSync.ts | 个股数据同步 API：单股/批量同步（实时/历史/财务/基础，可选 tushare/akshare 数据源）与同步状态查询，供自选股页的同步对话框使用。 |
| frontend/src/api/stocks.ts | 个股数据 API：实时报价、基本面指标（PE/PB/PS/ROE 等）、K 线、个股新闻，字段兼容 symbol/code，供 Stocks/Detail 与 Dashboard 使用。 |
| frontend/src/api/sync.ts | 多数据源同步 API：数据源状态/当前源、同步状态与历史、股票基础信息同步、数据源连通测试、使用建议、清缓存、单源同步，供 Sync 组件组与 MultiSourceSync 页面使用。 |
| frontend/src/api/tags.ts | 标签 API：自选股标签的列表/创建/更新/删除（名称、颜色、排序），供 Favorites 页面标签管理使用。 |
| frontend/src/api/templates.ts | 分析模板 API：模板 CRUD（名称/描述/类型/配置），对接 `/api/templates`。 |
| frontend/src/api/usage.ts | LLM 使用统计 API：用量记录、汇总统计、按厂家/模型/日期的成本查询、清理旧记录，供 UsageStatistics 与 TokenStatistics 页面使用。 |

## src/components/ — 可复用组件

### 顶层通用组件

| 文件 | 作用 |
| --- | --- |
| frontend/src/components/index.ts | 全局组件注册入口：`setupGlobalComponents` 把 MarketSelector、MultiMarketStockSearch 注册为全局组件，由 main.ts 调用。 |
| frontend/src/components/ConfigValidator.vue | 配置验证卡片：调用后端校验接口展示配置完整性/推荐配置警告，供配置管理页使用。 |
| frontend/src/components/ConfigWizard.vue | 首次使用配置向导对话框：分步引导选择 LLM 厂家/模型与数据源，完成后 emit 给 App.vue 写入配置。 |
| frontend/src/components/DeepModelSelector.vue | 深度分析模型下拉选择器：可搜索的模型列表（含能力徽章），v-model 双向绑定，用于分析表单。 |
| frontend/src/components/ModelConfig.vue | 快速/深度分析模型配置组件：两个模型选择项与推荐提示，props 传入、emit 变更，被单股/批量分析页复用。 |
| frontend/src/components/NetworkStatus.vue | 网络状态提示条：断网/API 失联时显示警告并支持重试，定时检查 API 连通，挂在 App.vue 顶层。 |

### Dashboard/、Dev/

| 文件 | 作用 |
| --- | --- |
| frontend/src/components/Dashboard/MultiSourceSyncCard.vue | 仪表板"多数据源同步"卡片：展示同步与数据源状态、快速同步按钮、跳转同步管理页。 |
| frontend/src/components/Dev/DevPanel.vue | 开发环境调试面板占位组件（当前仅空壳注释，无实际逻辑）。 |

### Global/ — 全局交互组件

| 文件 | 作用 |
| --- | --- |
| frontend/src/components/Global/GlobalConfirm.vue | 全局确认对话框占位组件（当前仅空壳注释，无实际逻辑）。 |
| frontend/src/components/Global/GlobalNotification.vue | 全局通知占位组件（当前仅空壳注释，无实际逻辑）。 |
| frontend/src/components/Global/MarketSelector.vue | 市场选择下拉框（A股/港股/美股），v-model 绑定，注册为全局组件供各分析/搜索表单使用。 |
| frontend/src/components/Global/MultiMarketStockSearch.vue | 多市场股票搜索组件：市场选择 + 关键词远程搜索（multiMarket API），选中后 emit 股票信息，注册为全局组件。 |
| frontend/src/components/Global/TaskReportDialog.vue | 任务报告详情对话框：按章节 Tab 展示 Markdown/JSON 内容，供任务中心查看完整报告。 |
| frontend/src/components/Global/TaskResultDialog.vue | 任务结果对话框：渲染建议与摘要 Markdown，提供"查看报告详情"入口，供任务中心使用。 |

### Layout/ — 布局组件

| 文件 | 作用 |
| --- | --- |
| frontend/src/components/Layout/AppFooter.vue | 页脚：版权信息与投资风险免责声明（AI 结果仅供学习研究，不构成投资建议）。 |
| frontend/src/components/Layout/Breadcrumb.vue | 面包屑导航：根据当前路由 matched 记录生成层级链接。 |
| frontend/src/components/Layout/HeaderActions.vue | 顶栏操作区：主题切换、全屏、通知铃铛（未读徽标 + 消息中心抽屉，支持全部/未读过滤与全部已读）、帮助入口。 |
| frontend/src/components/Layout/SidebarMenu.vue | 侧边栏菜单：el-menu 路由模式列出仪表板、分析、筛选、自选、任务、报告、学习、设置等入口，跟随 app store 折叠状态。 |
| frontend/src/components/Layout/UserProfile.vue | 侧边栏底部用户信息：头像/用户名/角色下拉菜单（个人设置、退出登录等），适配侧边栏折叠。 |

### Sync/ — 多数据源同步组件组

| 文件 | 作用 |
| --- | --- |
| frontend/src/components/Sync/DataSourceStatus.vue | 数据源状态卡片：各数据源可用性/优先级展示、刷新与单源连通测试，供 MultiSourceSync 页面使用。 |
| frontend/src/components/Sync/SyncControl.vue | 同步控制卡片：当前同步状态、强制/优先数据源参数表单与发起同步，emit 同步完成事件。 |
| frontend/src/components/Sync/SyncHistory.vue | 同步历史卡片：历史记录分页列表、加载更多、状态标签渲染。 |
| frontend/src/components/Sync/SyncRecommendations.vue | 同步使用建议卡片：拉取后端推荐（优先数据源示例等）并展示。 |

## src/views/ — 页面组件

按路由域分目录，均由 router 懒加载，多数嵌套在 BasicLayout 中。

### Analysis/、Auth/、Dashboard/、About/、Error/

| 文件 | 作用 |
| --- | --- |
| frontend/src/views/Analysis/SingleAnalysis.vue | 单股分析页：市场/代码/日期/深度/分析师/模型表单，提交分析后实时展示进度与各章节 Markdown 结果（marked 渲染）。 |
| frontend/src/views/Analysis/BatchAnalysis.vue | 批量分析页：多代码输入（stockValidator 自动识别市场规范化）、模型设置、批量提交与批次进度跟踪。 |
| frontend/src/views/Analysis/AnalysisHistory.vue | 分析历史页：历史记录筛选、分页列表、多选与结果查看（路由已重定向到任务中心，页面保留）。 |
| frontend/src/views/Auth/Login.vue | 登录/注册页：品牌展示 + 表单认证，调用 auth store 登录，成功后跳转重定向路径。 |
| frontend/src/views/Dashboard/index.vue | 仪表板首页：欢迎区、自选股行情、市场快讯、模拟交易账户概览与多数据源同步卡片等汇总入口。 |
| frontend/src/views/About/index.vue | 关于页：项目介绍 Hero 区、多智能体架构与功能特性展示、版本信息。 |
| frontend/src/views/Error/404.vue | 404 页面：插图 + 返回首页/上一页操作，路由通配符兜底。 |

### Favorites/、Screening/、Stocks/、PaperTrading/

| 文件 | 作用 |
| --- | --- |
| frontend/src/views/Favorites/index.vue | 我的自选股页：收藏列表（行情/标签/备注/价格预警）、批量选择与批量/单股数据同步对话框、标签管理（20 种预设颜色）。 |
| frontend/src/views/Screening/index.vue | 股票筛选页：基于后端字段配置动态构建多维筛选条件（指标/行业），执行筛选并展示结果，可加入自选。 |
| frontend/src/views/Stocks/Detail.vue | 个股详情页：报价与基本面指标、ECharts K 线图、个股新闻，发起分析并查看报告对话框。 |
| frontend/src/views/PaperTrading/index.vue | 模拟交易页：多币种账户汇总、按市场 Tab 过滤的持仓与订单列表、下市价单对话框、跳转分析上下文。 |

### Tasks/、Queue/、Reports/

| 文件 | 作用 |
| --- | --- |
| frontend/src/views/Tasks/TaskCenter.vue | 任务中心页：进行中/已完成/失败任务统一列表，WebSocket 订阅任务进度，结果/报告对话框（TaskResultDialog/TaskReportDialog）。 |
| frontend/src/views/Queue/index.vue | 旧任务队列管理页：任务状态监控与结果/详情/报告弹窗（路由 `/queue` 已重定向到 `/tasks`，页面保留）。 |
| frontend/src/views/Reports/index.vue | 分析报告列表页：报告查询、管理与多格式导出入口。 |
| frontend/src/views/Reports/ReportDetail.vue | 报告详情页：加载单份报告，marked 渲染完整 Markdown 章节，展示模型配置信息。 |
| frontend/src/views/Reports/TokenStatistics.vue | Token 使用统计页：用量/成本汇总与 ECharts 图表分析。 |

### Learning/ — 学习中心

| 文件 | 作用 |
| --- | --- |
| frontend/src/views/Learning/index.vue | 学习中心首页：AI/大模型/智能分析知识分类卡片与推荐文章列表。 |
| frontend/src/views/Learning/Category.vue | 学习分类页：按分类（内置文章数据库映射）展示文章列表与分类说明。 |
| frontend/src/views/Learning/Article.vue | 文章阅读页：文章注册表加载本地 Markdown（`?raw` 导入仓库 docs/ 下文档）或外链，生成目录、上一页/下一页、下载；重写图片路径到 public/assets、PDF 链接映射到 /paper/ 或 /assets/。 |

### Settings/ — 设置与系统配置

| 文件 | 作用 |
| --- | --- |
| frontend/src/views/Settings/index.vue | 设置容器页：按路由/query 切换个人设置、系统配置、系统管理三个分组的 Tab 布局，动态标题与描述。 |
| frontend/src/views/Settings/ConfigManagement.vue | 配置管理页：LLM 厂家/模型、数据源及市场分组、数据库等配置的集中管理，组合下列各对话框/子组件。 |
| frontend/src/views/Settings/CacheManagement.vue | 缓存管理页：缓存统计/详情列表、按天数清理与全量清空、缓存后端信息展示。 |
| frontend/src/views/Settings/UsageStatistics.vue | 使用统计与计费页：LLM 调用记录、成本汇总与 ECharts 图表（按厂家/模型/日期）。 |
| frontend/src/views/Settings/components/DataSourceConfigDialog.vue | 数据源添加/编辑对话框：名称、token/secret（按数据源类型显隐）等表单。 |
| frontend/src/views/Settings/components/DataSourceGroupingDialog.vue | 数据源分组管理对话框：把某数据源归入市场分类并调整归属。 |
| frontend/src/views/Settings/components/LLMConfigDialog.vue | 大模型配置添加/编辑对话框：厂家、模型名、API Key/Base、参数表单。 |
| frontend/src/views/Settings/components/MarketCategoryDialog.vue | 市场分类添加/编辑对话框：分类名称等表单。 |
| frontend/src/views/Settings/components/MarketCategoryManagement.vue | 市场分类管理表格：分类列表 CRUD，调用 MarketCategoryDialog。 |
| frontend/src/views/Settings/components/ModelCatalogManagement.vue | 模型目录管理：按厂家（含聚合平台）维护可用模型目录，添加/编辑厂家模型清单。 |
| frontend/src/views/Settings/components/ProviderDialog.vue | LLM 厂家添加/编辑对话框：预设厂家选择、API Key/Secret、Base URL、聚合渠道属性表单。 |
| frontend/src/views/Settings/components/SortableDataSourceList.vue | 可拖拽数据源列表：某市场分类下的数据源优先级排序（sortablejs），保存排序结果。 |

### System/ — 系统管理

| 文件 | 作用 |
| --- | --- |
| frontend/src/views/System/DatabaseManagement.vue | 数据库管理页：MongoDB/Redis 状态监控、统计、集合数据管理与备份信息。 |
| frontend/src/views/System/LogManagement.vue | 系统日志管理页：日志文件列表、按级别查看内容、导出日志。 |
| frontend/src/views/System/MultiSourceSync.vue | 多数据源同步页：组合 Sync 组件组（状态/控制/历史/建议），支持全面连通测试与结果导出。 |
| frontend/src/views/System/OperationLogs.vue | 操作日志页：用户操作审计日志的筛选、分页、统计图表分析。 |
| frontend/src/views/System/SchedulerManagement.vue | 定时任务管理页：任务列表/搜索、暂停/恢复/触发、元数据编辑、执行历史与统计。 |

## src/stores/ — Pinia 状态管理

| 文件 | 作用 |
| --- | --- |
| frontend/src/stores/app.ts | 应用全局 store：主题（light/dark/auto，持久化并应用到 html）、语言、网络/API 连通状态、侧边栏折叠与宽度、当前路由、用户偏好（默认市场/深度/刷新）、版本信息。 |
| frontend/src/stores/auth.ts | 认证 store：token/refreshToken（localStorage 持久化，校验 JWT 三段格式并清除 mock token）、用户信息与权限、登录/注册/登出、checkAuthStatus、清除认证信息，被 request 拦截器与路由守卫使用。 |
| frontend/src/stores/notifications.ts | 通知 store（setup 风格）：通知列表/未读数/抽屉可见性，WebSocket 实时连接（最多 10 次重连）、加载列表、标记已读/全部已读，被 HeaderActions 使用。 |

## src/router/ — 路由

| 文件 | 作用 |
| --- | --- |
| frontend/src/router/index.ts | 路由表与守卫：`/` 重定向仪表板；dashboard/analysis(single·batch)/screening/favorites/learning(分类·文章)/stocks/:code/tasks/reports(详情·token)/settings(config·database·logs·system-logs·sync·cache·usage·scheduler)/paper(模拟交易)/about/login/404，多数嵌套 BasicLayout；兼容重定向 `/queue`→`/tasks`、`/analysis/history`→`/tasks?tab=completed`、`/paper/*.md`→学习中心文章；NProgress 进度条、requiresAuth 认证守卫与页面标题设置。 |

## src/layouts/ — 页面布局

| 文件 | 作用 |
| --- | --- |
| frontend/src/layouts/BasicLayout.vue | 主布局骨架：可折叠侧边栏（Logo + SidebarMenu + UserProfile）、移动端蒙层、顶栏（折叠按钮、Breadcrumb、HeaderActions）、内容区 router-view 与 AppFooter，宽度/折叠状态取自 app store。 |

## src/utils/ — 工具函数

| 文件 | 作用 |
| --- | --- |
| frontend/src/utils/auth.ts | 认证工具：识别 401/业务码/关键词认证错误、统一登出跳转、JWT 解析与有效期检查、临期自动刷新 token 及定时刷新器（main.ts 登录后启动）。 |
| frontend/src/utils/datetime.ts | 时间工具：无时区标识的时间按 UTC+8 补 +08:00，统一以 Asia/Shanghai 显示；提供日期时间/相对时间/日期/时间等格式化函数。 |
| frontend/src/utils/market.ts | 市场规范化：把板块/交易所/缩写（CN/SH/HKEX/NASDAQ 等）统一为 A股/港股/美股，按股票代码形态推断市场，供分析与筛选表单使用。 |
| frontend/src/utils/stock.ts | 股票代码字段兼容工具：symbol/stock_code/code 新旧字段互取、完整代码（000001.SZ）构建/拆解、代码列表去重规范化、股票对象/数组字段标准化。 |
| frontend/src/utils/stockValidator.ts | 股票代码格式校验：A股 6 位数字前缀规则（60/68/00/30/43/83/87）、美股字母代码、港股 1-5 位数字/.HK 后缀，返回市场判定与规范化代码，附格式帮助与示例。 |
| frontend/src/utils/__tests__/market.test.ts | market.ts 的 vitest 单测：验证 getMarketByStockCode 对 A股 6 位码、港股 1-5 位/.HK 后缀等形态的市场识别。 |

## src/types/ — 类型定义

| 文件 | 作用 |
| --- | --- |
| frontend/src/types/analysis.ts | 分析域类型：分析/批次状态枚举、分析参数与结果、任务/批次、进度、队列状态、历史查询与报告等接口，供分析页面与 API 层共用。 |
| frontend/src/types/auth.ts | 认证域类型：User/UserPreferences（配额、偏好、通知设置）、登录/注册/改密表单、登录与刷新响应、会话/统计/活动、验证码与邀请码等接口。 |
| frontend/src/types/config.ts | 配置域类型：LLMProvider（含聚合渠道字段）、LLMConfig、数据源/数据库/系统配置、配置测试请求响应等接口（与 api/config.ts 内联类型并存的独立定义）。 |
| frontend/src/types/router.d.ts | vue-router 模块扩展：为 RouteMeta 增加 title/requiresAuth/icon/hideInMenu/transition 字段的类型声明。 |

## src/styles/ — 全局样式

| 文件 | 作用 |
| --- | --- |
| frontend/src/styles/index.scss | 全局基础样式：reset、Inter 字体族、浅色主题标题层级与 Element Plus 卡片等组件样式优化，main.ts 引入。 |
| frontend/src/styles/dark-theme.scss | 暗色主题覆盖：`html.dark` 下纯黑背景、标题/卡片/文本对比度修复等全局样式，main.ts 引入。 |
| frontend/src/styles/variables.scss | SCSS 变量库：主题色/间距/字号/圆角/阴影/响应式断点，经 vite `additionalData` 注入到所有 SCSS 编译单元。 |

## src/constants/ — 常量

| 文件 | 作用 |
| --- | --- |
| frontend/src/constants/analysts.ts | 分析师常量：市场/基本面/新闻/社媒四类分析师定义（名称/描述/图标）、默认选中项、名称↔ID 转换，以及模型名→厂家映射与查询函数，供分析表单使用。 |