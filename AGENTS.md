# TradingAgents-CN (AI-Invest) 项目指南

## 项目概述

TradingAgents-CN（项目代号 AI-Invest）是一个基于多智能体（Multi-Agent）的股票分析系统，支持 A股、港股和美股的综合分析。系统采用 LangGraph 构建智能体工作流，结合多种大语言模型（LLM）进行深度股票分析。

### 主要功能

- **多智能体股票分析**：市场分析师、基本面分析师、新闻分析师、社交媒体分析师协同工作
- **批量分析队列系统**：支持大规模股票的批量分析与任务队列管理
- **实时行情数据同步**：支持 Tushare、AKShare、BaoStock 等多种数据源
- **Web 可视化界面**：基于 Vue 3 的现代化前端界面
- **智能聊天机器人**：支持自然语言交互的股票分析助手
- **智能股票分析平台（`/api/v1`，TickStockPanel）**：在原有应用上增量交付 17 个功能域、71 个 REST 操作与 6 条 WebSocket 通道，覆盖 BYOK 连接器、统一行情/财报、自选持仓、智能看板、异步报告、六步对话、条件预警与回测、技能/套件、复盘日报、专家团队、并行会诊、模拟盘 Bot、券商条件单与分享统计（契约见 `docs/next1/`）

## 技术栈

### 后端技术栈

| 类别 | 技术 |
|------|------|
| Web 框架 | FastAPI (Python) |
| 智能体框架 | LangGraph + LangChain |
| 数据库 | MongoDB (主数据库)、Redis (缓存/队列) |
| 任务队列 | Redis-based 队列服务 |
| 认证 | JWT (PyJWT) |
| 调度 | APScheduler |
| 股票数据源 | AKShare、Tushare、BaoStock、yfinance、FinnHub |

### 前端技术栈

| 类别 | 技术 |
|------|------|
| 框架 | Vue 3 + TypeScript |
| 构建工具 | Vite |
| UI 组件库 | Element Plus |
| 状态管理 | Pinia |
| 路由 | Vue Router 4 |
| HTTP 客户端 | Axios |
| 图表 | ECharts |

### 支持的大语言模型

- DeepSeek (推荐，性价比高)
- 阿里通义千问 (DashScope)
- OpenAI GPT 系列
- Anthropic Claude
- Google Gemini
- 硅基流动 (SiliconFlow)
- 聚合渠道 (302.AI、OpenRouter、One API)

## 项目结构

```
AI-Invest/
├── app/                          # FastAPI 后端应用
│   ├── main.py                   # 应用入口（旧 /api/* 路由 + 追加 /api/v1 与 /ws/* 注册）
│   ├── core/                     # 核心配置与基础设施
│   │   ├── config.py             # Pydantic Settings 配置
│   │   ├── database.py           # MongoDB 连接管理（get_mongo_db / get_redis_client）
│   │   ├── redis_client.py       # Redis 连接管理
│   │   ├── logging_config.py     # 日志配置
│   │   ├── response.py           # 旧接口统一响应格式
│   │   └── v1_response.py        # /api/v1 错误语义（424/429/422 等，附带 trace_id）
│   ├── models/                   # Pydantic v2 数据模型
│   │   ├── analysis.py / user.py / config.py / operation_log.py  # 原有模型
│   │   └── connector.py / stock.py / watchlist.py / portfolio.py / dashboard.py
│   │       / report.py / analysis_task.py / chat.py / alert.py / skill.py / bundle.py
│   │       / review.py / expert.py / consult.py / bot.py / order.py / share.py ...  # v1 模型
│   ├── routers/                  # API 路由
│   │   ├── auth_db.py            # 认证接口（get_current_user 供全局复用）
│   │   ├── analysis.py / config.py / chat_bot.py / notifications.py ...  # 旧版 /api/* 路由
│   │   ├── v1.py                 # /api/v1 路由聚合入口
│   │   ├── v1_ws.py              # /ws/quotes|tasks|dashboard|alerts|consults|chat
│   │   └── connectors.py / stocks.py / quotes.py / watchlist.py / portfolio.py
│   │       / dashboard.py / analysis_task.py / report_center.py / chat.py / alerts.py
│   │       / skills.py / bundles.py / review.py / experts.py / consults.py / bots.py
│   │       / orders.py / notification_settings.py / share.py       # v1 各功能域路由
│   ├── services/                 # 业务逻辑服务
│   │   ├── analysis/             # 原有分析服务 + v1 config_service / task_orchestrator / task_ws_hub
│   │   ├── auth/ / chatbot/ / config/ / queue/ / search/          # 原有基础服务
│   │   ├── connectors/           # BYOK AES-GCM 加密、连接测试、质量统计、降级路由
│   │   ├── market_data/          # 搜索、行情快照、F10 财报、日线指标、quote_ws_hub
│   │   ├── watchlist/ / portfolio/  # 自选分组/聚合查询、持仓导入与成本盈亏
│   │   ├── dashboard/            # 看板配置、指数/板块/异动/热度、六维情绪引擎、ws_hub
│   │   ├── reports/              # 报告状态/读取/导出、专项生成、白话改写
│   │   ├── chat/                 # 六步对话链路 pipeline、禁区护栏 guardrails、chat_ws_hub
│   │   ├── rules/                # 共用纯规则引擎（condition_evaluator / financial_checks）
│   │   ├── alerts/               # NL 解析、历史回测、规则 CRUD、扫描通知引擎、alert_ws_hub
│   │   ├── skills/ / bundles/    # 技能注册/审计/发现、套件 Saga 事务安装与回滚
│   │   ├── review/               # 盘后四栏复盘、隔夜四栏复盘、本周复盘
│   │   ├── experts/ / consults/  # 专家注册/会话、会诊编排/虚假共识闸门/consult_records
│   │   ├── bots/                 # StrategyDSL 编译签名、合规、模拟撮合熔断、账本
│   │   ├── orders/ / share/      # 券商条件单适配（首单人工确认）、分享漏斗统计
│   │   └── llm/                  # 统一异步 LLM 客户端（ENV > DB，无硬编码密钥，支持 SSE）
│   ├── middleware/               # 中间件
│   │   ├── operation_log_middleware.py  # 操作日志
│   │   └── request_id.py         # 请求 ID / trace_id 追踪
│   ├── utils/                    # 工具函数（report_exporter / api_key_utils 等）
│   └── worker/                   # 原有后台工作进程与内嵌调度（仅 V1_INLINE_SCHEDULER_ENABLED=true 时启用）
├── scheduler/                    # 【独立任务调度系统】与 app 并列，控制面与执行面分离
│   ├── __main__.py               # 入口：python -m scheduler --role all|scheduler|worker / --list / --run-once
│   ├── config.py                 # 队列、并发、锁 TTL、重试与集合配置（ENV 优先）
│   ├── leader.py                 # Redis Leader 选举与分布式锁（多实例仅一个触发定时任务）
│   ├── calendar.py               # 交易日历与交易时段（可选 exchange_calendars，内置降级日历）
│   ├── registry.py               # JobSpec 任务注册表，支持 MongoDB scheduled_jobs 覆盖
│   ├── dispatcher.py             # 任务投递、幂等键去重、延迟队列与存活 Worker 探测
│   ├── worker.py                 # 优先级消费、租约回收、Tenacity 重试、进程池隔离、优雅停机
│   ├── retry.py                  # job_runs 留痕、指数退避重试、死信队列（DLQ）与站内告警
│   └── jobs/                     # 任务装配（alerts / reviews / bots / reports / market_sync / dashboard）
├── tradingagents/                # 多智能体核心模块
│   ├── agents/                   # 智能体定义（analysts / managers / researchers / utils）
│   ├── graph/                    # LangGraph 工作流（trading_graph.py / setup.py 等）
│   ├── dataflows/                # 数据流处理
│   ├── config/                   # 配置管理
│   ├── llm_adapters/             # LLM 适配器
│   └── utils/                    # 工具函数（indicators.py 技术指标纯函数）
├── frontend/                     # Vue 3 前端应用（src/api、views、stores、router 等）
├── config/                       # 配置文件
├── docs/next1/                   # v1 OpenAPI 契约、全量接口说明与实施计划
├── scripts/
│   └── check_v1_contract.py      # /api/v1 与 OpenAPI YAML 契约一致性校验（--require-all）
├── tests/
│   └── test_v1/                  # v1 单元/契约/WebSocket 测试（fakes.py + test_phase1~5_v1.py）
├── requirements.txt              # Python 依赖
└── .env                          # 环境变量配置
```

## 环境配置

### 必需环境变量

| 变量 | 说明 | 示例 |
|------|------|------|
| `MONGODB_HOST` | MongoDB 主机 | `localhost` |
| `MONGODB_PORT` | MongoDB 端口 | `27017` |
| `MONGODB_USERNAME` | MongoDB 用户名 | `admin` |
| `MONGODB_PASSWORD` | MongoDB 密码 | `password123` |
| `MONGODB_DATABASE` | 数据库名 | `tradingagents` |
| `REDIS_HOST` | Redis 主机 | `localhost` |
| `REDIS_PORT` | Redis 端口 | `6379` |
| `JWT_SECRET` | JWT 密钥 | `your-secret-key` |
| `CSRF_SECRET` | CSRF 密钥 | `your-csrf-secret` |

### 可选 API 密钥

| 变量 | 说明 | 获取地址 |
|------|------|----------|
| `DEEPSEEK_API_KEY` | DeepSeek API | https://platform.deepseek.com/ |
| `DASHSCOPE_API_KEY` | 阿里百炼 API | https://dashscope.aliyun.com/ |
| `TUSHARE_TOKEN` | Tushare 数据 | https://tushare.pro/ |
| `FINNHUB_API_KEY` | 美股数据 | https://finnhub.io/ |
| `GOOGLE_API_KEY` | Google Gemini | https://ai.google.dev/ |
| `OPENAI_API_KEY` | OpenAI | https://platform.openai.com/ |

## 构建和运行

### 后端启动

```bash
# 1. 创建虚拟环境
python -m venv .venv
.venv\Scripts\activate  # Windows
source .venv/bin/activate  # Linux/Mac

# 2. 安装依赖
pip install -r requirements.txt

# 3. 配置环境变量
cp .env.example .env
# 编辑 .env 填入您的 API 密钥

# 4. 启动服务
python -m app.main
# 或使用 uvicorn 直接启动
uvicorn app.main:app --host 0.0.0.0 --port 8000 --reload
```

### 独立任务调度系统启动（scheduler/）

Web 进程默认**不再内嵌启动定时器**（避免多 worker / `--reload` 重复触发），定时与异步任务由独立的 `scheduler/` 进程承担：

```bash
# 1. 单机/本地开发：同时启动定时控制面（自动选主）与执行 Worker
python -m scheduler --role all

# 2. 生产多副本部署：控制面可启动多实例（Redis 选主，仅 Leader 触发），Worker 可水平扩容
python -m scheduler --role scheduler
python -m scheduler --role worker

# 3. 运维常用命令
python -m scheduler --list                                  # 查看已注册任务
python -m scheduler --run-once daily_review_pregenerate     # 手动补跑一次任务
```

> 可选环境变量：`SCHEDULER_WORKER_CONCURRENCY`（默认 4）、`SCHEDULER_SYNC_POOL_SIZE`（默认 2）、`EXTRA_MARKET_HOLIDAYS`（补充休市日 `YYYY-MM-DD`）。本地单进程调试如需内嵌旧定时器，可设 `V1_INLINE_SCHEDULER_ENABLED=true`。

### 前端启动

```bash
cd frontend

# 1. 安装依赖
npm install

# 2. 启动开发服务器
npm run dev

# 3. 构建生产版本
npm run build
```

### 服务端口

| 服务 | 端口 | 说明 |
|------|------|------|
| FastAPI | 8000 | 后端 API 服务 |
| Vue Dev Server | 3000 | 前端开发服务器 |
| MongoDB | 27017 | 数据库 |
| Redis | 6379 | 缓存/队列 |

## 代码规范

### Python 代码规范

- 使用 **Black** 或类似工具格式化代码
- 遵循 **PEP 8** 规范
- 类型注解：使用 `typing` 模块添加类型提示
- 文档字符串：函数和类使用三引号文档字符串
- 日志记录：使用 `logging` 模块，避免 `print`
- 导入排序：标准库 → 第三方库 → 本地模块

### 命名规范

| 类型 | 命名方式 | 示例 |
|------|----------|------|
| 类名 | PascalCase | `TradingAgentsGraph` |
| 函数/变量 | snake_case | `get_stock_data()` |
| 常量 | UPPER_SNAKE_CASE | `MAX_RETRY_COUNT` |
| 私有成员 | _前缀 | `_internal_method()` |

### Vue/TypeScript 代码规范

- 组件名：PascalCase
- 文件名：kebab-case
- 变量名：camelCase
- 常量名：UPPER_SNAKE_CASE

## 数据库集合

### MongoDB 主要集合

| 集合名 | 说明 |
|--------|------|
| `stock_basic_info` | 股票基础信息 |
| `market_quotes` / `stock_daily_quotes` | 行情快照 / 日线行情数据 |
| `stock_db.stock_daily_technical` / `stock_db.stock_daily_basic` | 个股日线技术指标 / 财务基本面快照 |
| `stock_screening_view` | 股票筛选视图 |
| `analysis_tasks` / `analysis_reports` | 旧版分析任务记录 / 多智能体报告 |
| `users` | 用户信息（含旧版 `favorite_stocks`） |
| `operation_logs` | 操作日志（含 v1 技能审计、Bot 逐笔与条件单审计） |
| `notifications` | 系统通知 |
| `token_usage` | Token 使用统计 |

### `/api/v1` 新增集合（不修改旧集合结构）

| 功能域 | 新增集合 |
|--------|----------|
| 连接器 / 技能 / 套件 | `connectors`、`connector_call_metrics`、`user_skills`、`user_bundles` |
| 基础配置 | `notification_settings`、`analysis_configs` |
| 自选与持仓 | `watchlists`、`watchlist_groups`、`portfolios` |
| 智能看板 | `dashboard_configs`、`dashboard_metrics`（五指标预计算，scheduler 每 60s 覆盖写，API/WS 优先读、过期回退实时） |
| 任务与报告 | `v1_analysis_tasks`、`v1_reports`、`report_exports`、`report_plain_cache` |
| 统一对话 / 专家 / 会诊 | `chat_sessions`、`consult_records` |
| 预警与复盘 | `alert_rules`、`alert_triggers`、`alert_deferred`、`daily_reviews`、`overnight_reviews`、`weekly_review_items` |
| 模拟盘 Bot / 条件单 / 分享 | `paper_bots`、`bot_execution_logs`、`broker_orders`、`share_events` |
| 独立任务调度 | `job_runs`、`scheduled_jobs` |

## 测试

### 测试目录结构

```
tests/
├── test_api/           # API 接口测试
├── test_connect/       # 数据库连接测试
├── test_db/            # 数据库操作测试
├── test_router/        # 路由测试
└── test_v1/            # /api/v1 单元/契约/WebSocket 测试（内存 Fake DB/Redis，零外部依赖）
    ├── fakes.py
    ├── test_phase1_v1.py   # 连接器、行情/财报、技能/通知/分析配置
    ├── test_phase2_v1.py   # 自选持仓、智能看板、/ws/dashboard、报告读取/导出
    ├── test_phase3_v1.py   # 任务配额/取消、/ws/tasks、专项/白话报告、财务自检、/chat、/ws/chat
    ├── test_phase4_v1.py   # 预警解析/回测/扫描、/ws/alerts、技能审计/搜索、套件 Saga、复盘
    ├── test_phase5_v1.py   # 专家、会诊闸门与 /ws/consults、Bot 编译/撮合/熔断、条件单、分享
    └── test_scheduler.py   # 独立调度系统：选主、幂等投递、重试/DLQ、租约回收、非交易日跳过
```

### 运行测试

```bash
# /api/v1 OpenAPI 契约全量校验（71 个操作）
python scripts/check_v1_contract.py --require-all

# /api/v1 全部单元 / 契约 / WebSocket 测试（标准库 unittest）
python -m unittest discover -s tests/test_v1 -t . -v

# 运行旧版测试（需 pytest 环境）
pytest

# 运行 tradingagents 内部测试
python tradingagents/tests/test_graph.py
```

## 部署

### Docker 部署 (推荐)

```bash
# 修改 .env 中的数据库连接
docker-compose up -d
```

### 手动部署

1. 准备环境：Python 3.10+、Node.js 18+、MongoDB、Redis
2. 配置 `.env` 文件
3. 安装 Python 依赖：`pip install -r requirements.txt`
4. 构建前端：`cd frontend && npm install && npm run build`
5. 启动后端：`python -m app.main`
6. 配置 Nginx 反向代理

## 安全配置

### 生产环境检查清单

- [ ] 修改 `JWT_SECRET` 为强密码（至少 32 字符）
- [ ] 修改 `CSRF_SECRET` 为随机字符串
- [ ] 设置 `DEBUG=false`
- [ ] 配置 `ALLOWED_ORIGINS` 为具体域名
- [ ] 配置 `ALLOWED_HOSTS` 限制访问域名
- [ ] 启用 HTTPS
- [ ] 配置数据库密码
- [ ] 配置 Redis 密码

## 开发注意事项

### 添加新的分析师

1. 在 `tradingagents/agents/analysts/` 创建新的分析师文件
2. 实现分析函数，接收 `state` 参数，返回更新后的 `state`
3. 在 `tradingagents/graph/setup.py` 中注册新的节点
4. 在条件逻辑中配置执行路径

### 添加新的数据源

1. 在 `tradingagents/dataflows/` 创建数据获取函数
2. 实现数据标准化接口
3. 在配置中添加数据源配置选项
4. 更新前端数据源选择器

### 队列任务优先级

```python
# 优先级数值越小优先级越高
PRIORITY_HIGH = 1      # 用户手动触发的单股分析
PRIORITY_NORMAL = 5    # 普通批量分析
PRIORITY_LOW = 10      # 后台定时任务
```

### `/api/v1` 新接口开发约定

1. **增量新增，不改旧逻辑**：新业务代码一律新增文件（`routers/`、`services/<domain>/`、`models/`），仅在 `app/routers/v1.py`、`app/routers/v1_ws.py` 与 `app/main.py` 末尾追加注册；不修改旧路由、旧服务与旧集合文档结构。
2. **鉴权与用户隔离**：REST 统一 `Depends(get_current_user)` 取 `user["id"]`；WebSocket 使用 `?token=<JWT>` 或 `Sec-WebSocket-Protocol: bearer.<token>`；所有按 ID 读写必须校验 `user_id` 归属，越权返回 403/404。
3. **路由顺序与错误语义**：静态路径必须定义在 `/{id}` 动态路径之前；缺数据抛 `424 DATA_UNAVAILABLE`（带 `guide="connector_setup"`），超配额抛 `429 QUOTA_EXCEEDED`，命中禁区/解析失败抛 `422 INTENT_REJECTED`。
4. **数据面与智能面分离**：行情、财报、指标数字只能来自数据库/连接器；报告与专项中的关键数字用 `{{fact:xxx}}` 标签绑定真实查询值回填，禁止 LLM 凭记忆编造数字。
5. **共用纯规则引擎**：预警回测、盘中扫描、模拟盘 Bot 信号统一调用 `app/services/rules/condition_evaluator.py`，技术指标复用 `tradingagents/utils/indicators.py`。
6. **LLM 调用规范**：v1 新代码统一使用 `app/services/llm/client.py`（ENV > DB 配置，严禁硬编码 API Key）；免责声明与合规文案由服务端拼接，不经 LLM。
7. **数值口径**：`change_pct` 全站统一输出小数（如 `-0.0042` 表示 `-0.42%`）；持仓 `pnl_pct` 按契约输出百分数（如 `5.3` 表示 `+5.3%`）。
8. **定时与异步任务**：新增定时/队列任务在 `scheduler/jobs/` 中通过 `registry.job(...)` 注册，业务逻辑仍放在 `app/services/`；同步阻塞任务（如 PDF/回测）设置 `run_in_process=True` 放入进程池；API 投递任务优先走 `JobDispatcher`（带幂等键），无存活 Worker 时降级进程内执行。

## 故障排查

### 常见问题

1. **MongoDB 连接失败**
   - 检查 MongoDB 服务是否运行
   - 验证连接字符串和密码

2. **Redis 连接失败**
   - 检查 Redis 服务是否运行
   - 验证密码配置

3. **API 密钥无效**
   - 检查 `.env` 文件中的 API 密钥
   - 验证密钥是否过期

4. **前端代理失败**
   - 检查 `vite.config.ts` 中的代理配置
   - 确保后端服务已启动

## 相关文档

- 项目 README: `README.md`
- 前端文档: `frontend/README.md`
- `/api/v1` OpenAPI 契约: `docs/next1/智能股票分析平台_API接口文档.openapi.yaml`
- `/api/v1` 接口说明: `docs/next1/接口文档_REST与WebSocket全量接口.md`
- `/api/v1` 实施计划: `docs/next1/接口开发顺序与实施计划.md`
- 配置文件: `.env` (需复制 `.env.example`)
- API 文档: 启动后端后访问 `/docs` (Swagger UI)

## 联系方式

- 邮箱: hsliup@163.com
- 项目地址: GitHub Issues

---

**版本**: 1.0.0-preview  
**最后更新**: 2026-12-20
