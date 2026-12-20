# app/ —— FastAPI 后端

`app/` 是 TradingAgents-CN（AI-Invest）的 Web 后端，基于 FastAPI + Motor(MongoDB) + Redis 构建，把 `tradingagents/` 的 LangGraph 多智能体分析能力、`recommender/` 的推荐/新闻解读/组合顾问能力包装成 REST API、WebSocket 推送和 MCP 工具服务。整体分层如下：

- **入口**：`app/main.py` 创建 FastAPI 应用（lifespan 中初始化数据库/日志、生产环境启动推荐批处理调度器），注册 CORS、操作日志、Trace-ID 等中间件和全部业务路由，并把 `services/mcp/server_chat.py` 的 FastMCP 子应用挂载到 `/mcp`；`app/__main__.py` 提供 `python -m app` 启动方式（Windows UTF-8 处理 + uvicorn）。
- **core/**：基础设施——pydantic-settings 环境配置、MongoDB/Redis 连接管理、日志体系、限流器、统一响应格式、统一配置管理；`core/db/` 是按业务集合拆分的同步 pymongo 数据访问层（另保留旧的单体 `document.py`）。
- **routers/**：REST 路由层（认证、分析任务、对话机器人、配置管理、搜索、推荐、洞察、组合诊断/调仓、通知、日志、报告等），多数依赖 `auth_db.get_current_user` 做 JWT 鉴权。
- **services/**：业务服务层，按子包组织：analysis（分析任务执行）、auth、chatbot、config、fetch（MDS 行情/新闻抓取）、logging（完整日志平台）、mcp（4 个 FastMCP 服务及工具）、news_analysis、portfolio_advisor、queue（Redis 任务队列与进度跟踪）、recommendation、search（向量/BM25）。
- **models/**：Pydantic 请求/响应/数据库文档模型；**middleware/**：错误处理、操作日志、限流、请求 ID 中间件；**utils/**：时区、交易时间、API Key、错误格式化、报告导出等工具。
- **worker.py 与 worker/ 目录并存**：`app/worker.py`（独立脚本式 Redis 队列消费者）和 `app/worker/`（包，含 `analysis_worker.py`、`batch_recommendation_worker.py`）同名共存。Python 导入时包优先，`import app.worker` 解析到目录包，`worker.py` 只能以 `python app/worker.py` 脚本方式运行；两者是新旧两代队列消费者实现（详见 worker 节）。
- **杂项与产物**：`app/results/` 存放两次真实分析运行的落盘报告产物；`app/data.txt` 是港股代码清单数据；`app/dddd.py` 是 MCP 挂载实验脚本。

## 根目录文件

| 文件 | 作用 |
| --- | --- |
| app/__init__.py | 空文件，仅作 `app` 包标记。 |
| app/__main__.py | `python -m app` 启动入口：先做 Windows 控制台 UTF-8 设置，检查 .env 加载，打印 MongoDB/Redis/JWT 等关键配置，再按 `DevConfig.get_uvicorn_config()` 用 uvicorn 启动 `app.main:app`。 |
| app/main.py | FastAPI 主应用：lifespan 中 `setup_logging()`、`init_db()`，生产环境启动每日推荐批处理调度器并打印 LLM/数据源配置摘要；注册 TrustedHost/CORS/OperationLog/RequestID 中间件、请求日志与全局异常处理；挂载 health/auth/config/analysis/chatbot/search/recommendation/ai_insights/portfolio 等 13 个路由（`/api` 前缀），并把 `server_chat` 的 FastMCP 挂到 `/mcp`；`__main__` 分支可直接 uvicorn 运行。 |
| app/worker.py | 旧版独立 Worker 脚本：循环从 Redis `qa:ready` 队列取任务，更新任务哈希状态，通过 Redis PubSub `task_progress:{task_id}` 发布进度，在线程池中调用 `web.utils.analysis_runner.run_stock_analysis` 执行分析（引用的 `web/` 目录已不在仓库中，属遗留实现）。与 `app/worker/` 包同名，导入时被包遮蔽，只能脚本方式运行。 |
| app/data.txt | 单行 Python 列表字面量，约 2977 个 4-5 位港股代码（'0001'…'9836'）的数据快照；仓库代码中无引用，属一次性导出的数据文件。 |
| app/dddd.py | FastMCP + FastAPI 集成实验脚本：创建带 `greet` 工具的 MCP 服务，用 `streamable_http_app()` 挂到 FastAPI 的 `/analytics` 路径并 uvicorn 启动，验证 MCP 挂载方式（`main.py` 的 `/mcp` 挂载即此模式），非业务代码。 |

## app/config/ —— 应用级静态配置

| 文件 | 作用 |
| --- | --- |
| app/config/config.py | `Config` 类：集中存放 HSBC UAT 环境 MongoDB 连接信息（user/host/db/pwd/CA 证书）、内部 LLM 网关地址与账号、IB2B token 接口，以及 BM25 索引持久化目录/默认集合名（可用环境变量覆盖）。被 `core/db/connection.py`、`core/db/document.py`、`services/search/bm25_service.py`、`scripts/init_bm25_store.py` 等引用。 |
| app/config/settings.json | 系统设置 JSON 快照：并发上限、分析超时、缓存、默认/快速/深度分析模型、worker 心跳与队列轮询间隔、SSE 参数、`ta_*` 各市场数据源限流/缓存参数、时区等。注意 `core/unified_config.py` 实际读取的是仓库根 `config/settings.json`，本文件是 app 内的历史副本，代码中无直接读取。 |

## app/constants/ —— 常量定义

| 文件 | 作用 |
| --- | --- |
| app/constants/model_capabilities.py | 模型能力分级系统：`ModelCapabilityLevel`(1-5 级)、`ModelRole`(快速/深度分析)、`ModelFeature` 枚举，各原厂模型默认能力表、分析深度最低要求、徽章文案，以及 302.AI/OpenRouter 等聚合渠道 `{provider}/{model}` 名称的识别与解析函数。供 `model_capability_service` 和模型能力路由使用。 |

## app/core/ —— 基础设施

| 文件 | 作用 |
| --- | --- |
| app/core/__init__.py | 仅包标记（一行 docstring）。 |
| app/core/config.py | `Settings`(pydantic-settings)：从环境变量/.env 读取 HOST/PORT/DEBUG、MongoDB/Redis、JWT、日志、时区、代理等配置，提供 `MONGO_URI`/`MONGO_DB`/`REDIS_URL` 拼装属性和 `is_production` 判断；兼容旧 `API_HOST/PORT/DEBUG` 变量并告警；导出全局 `settings` 单例，自动把代理写入环境变量。全后端配置基础。 |
| app/core/database.py | 异步数据库连接管理：`DatabaseManager` 初始化 Motor MongoDB 与 redis.asyncio 连接池，提供健康检查、关闭、同步 pymongo 客户端（供非异步上下文）；启动时创建股票筛选视图和索引；导出 `get_mongo_db/get_redis_client/get_mongo_db_sync` 等取用函数及 `init_db/close_db` 别名，被 main lifespan 和各服务使用。 |
| app/core/dev_config.py | `DevConfig` 开发环境配置：uvicorn reload 监控目录/排除规则（缓存、日志、数据文件等）、简化日志配置，导出 `DEV_CONFIG` 供 `__main__.py` 启动时使用。 |
| app/core/logging_config.py | 日志体系初始化：按 `LOGGING_PROFILE`/Docker 环境选择 `config/logging.toml` 或 `logging_docker.toml`，Windows 上优先用 concurrent-log-handler 避免文件占用；提供无依赖的 `SimpleJsonFormatter`（含 trace_id 字段）和 `setup_logging()`，注入 `LoggingContextFilter`。 |
| app/core/logging_context.py | 定义全进程共享的 `trace_id_var` contextvar 和 `LoggingContextFilter`，把请求 trace_id 注入每条 LogRecord，配合 RequestID 中间件实现日志链路追踪。 |
| app/core/rate_limiter.py | 滑动窗口异步限流器 `RateLimiter` 及 Tushare（按积分档位）/AKShare/BaoStock 专用子类与单例工厂，控制数据源 API 调用频率；当前仅测试引用，供数据同步场景使用。 |
| app/core/redis_client.py | 独立的 Redis 连接管理（init/close/get_redis）、`RedisKeys` 键名常量和 `RedisService` 封装（JSON 读写、TTL 计数、队列、集合、分布式锁），供分析服务、进度跟踪、限流中间件等使用。 |
| app/core/response.py | 统一 API 响应工具：`ok()`/`fail()` 生成 `{success, data, message, timestamp}` 结构，时间戳用配置时区；被 notifications、model_capabilities 路由使用。 |
| app/core/startup_validator.py | 启动配置验证器：按必需/推荐/可选级别检查 LLM API Key、数据库等配置并打印友好提示，失败可抛 `ConfigurationError`；main.py 中该调用目前被注释停用。 |
| app/core/unified_config.py | `UnifiedConfigManager`：整合根 `config/`（models/settings/pricing/verified_models.json）、`tradingagents/config/`、`data/config/` 三处配置，带 mtime 缓存的 JSON 读写，提供 LLM 配置、系统设置、默认/快速/深度模型、数据源与数据库配置的读写及旧格式同步。被配置服务、模型能力服务、报告路由使用。 |

### app/core/db/ —— 按集合拆分的 MongoDB 数据访问层（同步 pymongo）

| 文件 | 作用 |
| --- | --- |
| app/core/db/__init__.py | 聚合导出：`_init_db` 及 chat_history/user_profile/recommendation/insight/stock_data/stock_news/p_advisor 各模块的全部函数（`import *`），使 `from app.core.db import xxx` 可用；不含旧单体 document.py。 |
| app/core/db/cache.py | 定义 `CacheEmbedding = LRUCache(maxsize=500)`，缓存 embedding 结果，供 ai_insights 路由等使用。 |
| app/core/db/chat_history.py | `chat_history` 集合读写：保存 ChatTracker 对话记录、按用户/会话查询历史、删除会话、更新会话标题；供 chatbot 路由使用。 |
| app/core/db/connection.py | pymongo 客户端单例 `_init_db()`：当前默认连接本地无认证 MongoDB `tradingagentscn` 库（HSBC TLS 连接代码被注释保留），返回 (client, db)，是本包各模块的连接入口。 |
| app/core/db/document.py | 旧版单体数据访问模块（1275 行）：自带 HSBC TLS 连接初始化，集中包含 chat_history、user_profile、推荐历史、insight、股票数据/新闻、QA 对等全部读写函数，与拆分后的各模块功能重复；仍被 chatbot/tools.py、mcp/tools/chat.py 等旧路径引用。 |
| app/core/db/insight.py | `get_insight_by_id()`：按 `_id` 或 article_id 从 `insight_agg` 集合查单条新闻洞察，供 ai_insights 详情接口使用。 |
| app/core/db/p_advisor.py | 组合顾问数据层（797 行）：QA 对查询、行业查询、五维评分（`p_advisor_cal_dimensions`）读写、行业分布、风险提示/风险报告、AI 优化方案、调仓方案、压力测试报告、FAQ、持仓代码等 MongoDB 存取；被 portfolio_advisor/portfolio_relalance 路由和 MCP 组合工具使用。 |
| app/core/db/recommendation.py | 推荐相关集合读写：`rec_history` 推荐历史、推荐内容历史、`views_insight` 浏览记录的记录/查询/删除，以及推荐历史文档聚合查询；供 ai_insights 路由使用。 |
| app/core/db/stock_data.py | 股票数据访问：代码/名称检索、按市场（A 股/港股）取行情与基本信息、日度表现、日线基本面/技术指标（调用 `tradingagents.utils.indicators.add_all_indicators` 计算）、Decimal128 转换等；供 chatbot 工具、组合顾问数据页脚本使用。 |
| app/core/db/stock_news.py | 股票/市场新闻访问：个股新闻与大盘新闻查询、财报获取与解析、港股/A 股新闻头条、新闻文本格式化；供 chatbot 新闻分析 prompt 等使用。 |
| app/core/db/user_profile.py | `user_profiles` 集合的用户画像保存与按 user_id 读取（取最新一条）。 |

## app/middleware/ —— HTTP 中间件

| 文件 | 作用 |
| --- | --- |
| app/middleware/__init__.py | 仅包标记（docstring）。 |
| app/middleware/error_handler.py | `ErrorHandlerMiddleware`：捕获下游异常，记录 traceback 并返回统一 JSON 错误响应（main.py 当前用函数式全局异常处理代替）。 |
| app/middleware/operation_log_middleware.py | `OperationLogMiddleware`：自动记录用户 API 操作日志（路径→操作类型/描述映射、客户端 IP、用户解析、耗时），写入 operation_log_service；带全局开关 `set_operation_log_enabled()` 和跳过路径配置，另提供 `manual_log_operation` 手动补记。已在 main.py 注册。 |
| app/middleware/rate_limit.py | `RateLimitMiddleware`（用户级+端点级速率限制）与 `QuotaMiddleware`（每日配额），基于 RedisService 计数；注意其 import 仍用旧 `core.redis_client` 路径，未在 main.py 注册。 |
| app/middleware/request_id.py | `RequestIDMiddleware`：为每个请求生成 trace_id，写入 request.state、响应头和 `trace_id_var`，使全链路日志自动携带；已在 main.py 注册为最外层中间件。 |

## app/models/ —— Pydantic 数据模型

| 文件 | 作用 |
| --- | --- |
| app/models/__init__.py | 聚合导出 stock_models 中的股票模型（StockBasicInfoExtended、MarketQuotesExtended、MarketType 等）并定义 `__all__`。 |
| app/models/analysis.py | 分析任务模型：AnalysisStatus/BatchStatus 枚举、AnalysisParameters/Result/Task/Batch、单股/批量请求、任务/批次响应（datetime 序列化）、历史查询条件；被分析路由与队列服务使用。 |
| app/models/config.py | 系统配置模型：ModelProvider/DataSourceType/DatabaseType 枚举、LLMProvider/ModelInfo/ModelCatalog、LLMConfig/DataSourceConfig/DatabaseConfig/SystemConfig、市场分类与数据源分组、UsageRecord/UsageStatistics 用量模型及各类请求/响应；被配置路由、配置服务、unified_config 使用。 |
| app/models/notification.py | 通知模型：NotificationCreate/NotificationDB/NotificationOut/NotificationList，ObjectId→str 工具；被通知服务和通知路由使用。 |
| app/models/operation_log.py | 操作日志模型：创建/响应/查询/列表/统计/清理请求响应、`ActionType` 操作类型常量、ObjectId 转换工具；被操作日志服务与中间件使用。 |
| app/models/recommendation.py | 推荐服务模型：RiskLevel/InvestmentStyle/RecommendationLevel 枚举、推荐查询/批量生成请求、StockMetrics/推荐理由/推荐响应/列表/统计、热门股与 Dashboard 数据模型。 |
| app/models/screening.py | 股票筛选模型：OperatorType（>、between、in 等）/FieldType 枚举、ScreeningCondition/Request/Response、字段信息与统计模型；配合 database.py 创建的筛选视图使用。 |
| app/models/stock_models.py | 股票数据模型（在现有集合上扩展字段保持兼容）：MarketInfo、TechnicalIndicators、StockBasicInfoExtended、MarketQuotesExtended 及各响应/列表模型、市场/交易所/币种/状态枚举。 |
| app/models/user.py | 用户模型：PyObjectId（ObjectId 校验/序列化）、UserPreferences/FavoriteStock、User/UserCreate/UserUpdate/UserResponse、UserLogin/UserSession/TokenResponse；被认证路由与用户服务使用。 |

## app/routers/ —— REST 路由层

main.py 实际挂载：health、auth_db、config、model_capabilities、notifications、websocket_notifications、analysis、chat_bot、search、recommendation、ai_insights、portfolio_advisor、portfolio_relalance（均带 `/api` 前缀）。`logs.py`、`reports.py` 已实现但未在 main.py 注册。

| 文件 | 作用 |
| --- | --- |
| app/routers/__init__.py | 空文件，仅作包标记。 |
| app/routers/ai_insights.py | AI Insights 市场洞察 Feed 流路由（/api）：`/feed` 卡片流（读 insight_agg，NaN 清洗、标签映射、embedding 缓存）、浏览历史查询/删除、`/{insightId}` 详情、推荐历史；数据经 core/db 的 insight/recommendation 模块。 |
| app/routers/analysis.py | 股票分析核心路由（/api/analysis，1281 行）：单股/批量分析提交（BackgroundTasks 调 SimpleAnalysisService）、任务状态/结果查询（含从 TRADINGAGENTS_RESULTS_DIR 读分模块报告）、任务列表、取消、批次查询、兼容旧 `/analyze` 接口及 WebSocket 进度端点。 |
| app/routers/auth_db.py | 基于数据库的认证路由（/api/auth）：登录/刷新/登出、`get_current_user` JWT 依赖（全后端鉴权入口）、个人信息查改、改密/重置密码、创建用户/用户列表；调用 user_service 与 AuthService。 |
| app/routers/chat_bot.py | 对话机器人路由（/api/chatbot）：OpenAI 兼容 `/chat/completions`（流式 SSE/非流式，调 chatbot_service.chat）、会话列表 listChat、删除会话、更新会话标题。 |
| app/routers/config.py | 配置管理路由（/api/config，2253 行）：系统配置读取、LLM 提供商 CRUD/启停/拉取模型列表/连通性测试/env 迁移/聚合渠道初始化、LLM/数据源/数据库配置增删改、配置重载；含 API Key 脱敏处理，调用 config_service 与 unified_config。 |
| app/routers/health.py | 健康检查路由（/api）：`/health`（含 VERSION 文件版本号）、`/healthz` 存活、`/readyz` 就绪探针。 |
| app/routers/logs.py | 日志管理路由（/api/logs）：日志查询（GET/POST）、单条详情、导出与导出文件列表、统计概览、用户行为/安全/健康/异常分析、活跃用户、归档；依赖 logging 服务。未在 main.py 注册，且引用的 `auth_service.get_current_admin_user` 在现 auth_service 中不存在（遗留接口）。 |
| app/routers/model_capabilities.py | 模型能力路由（/api/model-capabilities）：默认能力配置、深度要求、能力描述、徽章查询，按分析深度推荐模型、校验快速/深度模型组合、批量初始化能力、单模型能力查询；调用 model_capability_service。 |
| app/routers/notifications.py | 通知 REST 路由（/api）：通知列表、未读数、单条/全部标记已读、Redis 连接池调试端点；调用 notifications_service。 |
| app/routers/portfolio_advisor.py | 投资组合风险诊断路由（/api/v1/diagnosis）：账户健康度报告、五维能力雷达、核心风险提示、行业分布、AI 优化方案、聚合 overview、持仓代码查询；数据全部经 `core/db/p_advisor` 读 MongoDB。 |
| app/routers/portfolio_relalance.py | 调仓管家路由（/api/v1/rebalance，文件名拼写如此）：压力测试、生成调仓方案、最新方案/最新压测报告查询、FAQ；调用 `services/portfolio_advisor/advisor.py`（mock 骨架）并经 p_advisor 持久化。 |
| app/routers/recommendation.py | 查询推荐路由（/api/recommend-query）：基于 stock_qa 向量集合为用户输入推荐相似问答（GET /）、按 UUID 查 QA 对（读 qa_pair 集合）；调用 QueryRecommendationService。 |
| app/routers/reports.py | 分析报告管理路由（/api/reports）：报告列表/详情/分模块内容、删除、Markdown/Word/PDF 下载（用 report_exporter + pandoc），股票名解析、从 unified_config 取结果目录。未在 main.py 注册。 |
| app/routers/search.py | 搜索路由（/api/search）：向量语义搜索与 BM25 关键词搜索（GET/POST）、两套文档增删查/批量插入/列表/统计、BM25 索引保存；调用 services/search 两个服务。 |
| app/routers/websocket_notifications.py | WebSocket 通知路由（/api）：`/ws/notifications` 用户通知长连接（JWT 鉴权+心跳）、`/ws/tasks/{task_id}` 任务进度推送、连接统计；`ConnectionManager` 管理连接，提供 `send_notification_via_websocket`/`send_task_progress_via_websocket` 供服务层推送，替代旧 SSE+Redis PubSub 方案。 |

## app/services/ —— 业务服务层（根级文件）

| 文件 | 作用 |
| --- | --- |
| app/services/__init__.py | 空文件，仅作包标记。 |
| app/services/memory_state_manager.py | 内存任务状态管理器：TaskStatus/TaskState、任务创建/状态更新/查询/列表/删除、预计时长估算、统计、过期与僵尸任务清理，可挂 WebSocketManager 实时推送；被 SimpleAnalysisService 和分析路由用作快速状态存储。 |
| app/services/model_capability_service.py | 模型能力服务：解析聚合渠道模型名并映射原厂能力、查询模型能力等级/配置、校验快速+深度模型组合是否满足分析深度、按深度推荐模型；被模型能力路由使用。 |
| app/services/notifications_service.py | 通知服务：MongoDB 持久化 + 索引维护、创建并经 Redis 发布通知、未读数、分页列表、单条/全部已读；被通知路由和分析服务（任务完成通知）使用。 |
| app/services/operation_log_service.py | 操作日志服务：写入 MongoDB、分页查询、统计（按天/类型）、清理、单条查询；导出 `log_operation()` 便捷函数供操作日志中间件调用。 |
| app/services/websocket_manager.py | 按 task_id 管理 WebSocket 连接的 `WebSocketManager`：连接/断开、进度推送、按用户广播、连接计数；被分析路由的 WS 端点和内存状态管理器使用。 |

### app/services/ai_insights/

| 文件 | 作用 |
| --- | --- |
| app/services/ai_insights/__init__.py | 空文件，仅包标记；洞察业务逻辑目前直接在 routers/ai_insights.py 与 core/db 中实现，此包为预留目录。 |

### app/services/analysis/ —— 分析任务执行

| 文件 | 作用 |
| --- | --- |
| app/services/analysis/__init__.py | 包标记（docstring 说明：从单体 analysis_service 拆出的工具子包，保持公共 API 不变）。 |
| app/services/analysis/analysis_service.py | `AnalysisService`：把 TradingAgentsGraph 包装成 API 服务——构建分析配置、线程池同步执行带进度回调的分析、单股/批量任务提交（走 QueueService）、任务状态查询/取消、token 用量记录（UsageStatisticsService）；被 worker/analysis_worker.py 使用。 |
| app/services/analysis/simple_analysis_service.py | `SimpleAnalysisService`（2899 行，当前分析路由实际使用的服务）：直接调用 TradingAgents 分析——按模型名解析提供商/网关/API Key、`create_analysis_config()` 组装配置、创建任务并在后台执行、内存状态+Redis 进度跟踪器联动、股票名补全、分模块报告落盘（TRADINGAGENTS_RESULTS_DIR 或 data/analysis_results）、错误经 ErrorFormatter 友好化。 |
| app/services/analysis/status_update_utils.py | 从 AnalysisService 拆出的任务状态更新工具：`perform_update_task_status(_with_tracker)` 同步写 MongoDB 任务文档与 Redis 缓存/进度。 |
| app/services/analysis/usage_statistics_service.py | 模型用量统计服务：UsageRecord 写入/查询、用量聚合统计、按提供商/模型/日期的成本汇总、旧记录清理；被 analysis_service 记录 token 消耗时调用。 |

### app/services/auth/ —— 认证

| 文件 | 作用 |
| --- | --- |
| app/services/auth/__init__.py | 空文件，仅包标记。 |
| app/services/auth/auth_service.py | `AuthService`：JWT access token 的创建（create_access_token）与校验（verify_token→TokenData），密钥/过期取自 settings；被 auth_db 路由和 WebSocket 鉴权使用。 |
| app/services/auth/user_service.py | `UserService`：基于 MongoDB 的用户管理——SHA256 密码哈希/校验、创建/认证/查询/更新用户、改密/重置密码、初始化管理员、用户列表、启用/停用；导出 `user_service` 单例供 auth_db 路由使用。 |

### app/services/chatbot/ —— 对话机器人

| 文件 | 作用 |
| --- | --- |
| app/services/chatbot/__init__.py | 空文件，仅包标记。 |
| app/services/chatbot/chatbot_service.py | 对话主流程 `chat()` 生成器：ChatTracker 记录会话→recognition_intent 识别意图→按 function_name 分发（直接闲聊流式回复，或调用 tools 中的查股/分析/快讯函数），最后 log_chat_history 落库；被 chat_bot 路由调用。 |
| app/services/chatbot/dev.py | 独立的 DashScope qwen-plus 请求调试脚本（硬编码 API Key，直接 requests 调用并打印回复），无代码引用，开发试验用。 |
| app/services/chatbot/intent.py | 意图识别：用 p_intent prompt + 工具 JSON 让 LLM 输出函数调用意图，`parse_intent_from_llm_response()` 解析函数名与参数，`recognition_intent()` 为入口；被 chatbot_service 和 mcp/tools/chat.py 使用。 |
| app/services/chatbot/llm_direct_call.py | DashScope OpenAI 兼容接口直连封装：`post()` 普通请求、`post_stream()` SSE 流式（可挂 ChatTracker 累计内容）；硬编码 DashScope Key，被 intent/chatbot_service 使用。 |
| app/services/chatbot/tools.py | 对话工具集：search_breaking_news（MDS 快讯）、search_stock_information（代码检索+日线基本面/技术面格式化）、analyze_stock_by_type（按基本面/技术面/新闻面生成分析 prompt）、get_tools_json()（意图识别用工具描述）；被 chatbot_service 与 MCP 股票工具复用。 |
| app/services/chatbot/track.py | `ChatTracker`：一次对话的追踪器（user_id/chat_id/conversation_id/messages/累计回复内容），`to_dict()` 供 log_chat_history 落库。 |

#### app/services/chatbot/prompts/ —— 提示词模板

| 文件 | 作用 |
| --- | --- |
| app/services/chatbot/prompts/__init__.py | 空文件，仅包标记。 |
| app/services/chatbot/prompts/p_fundamentals_analyst.py | 基本面分析 prompt 生成：取日线基本面数据与公司名，拼装强制调用统一基本面分析的提示词；被 chatbot/tools.analyze_stock_by_type 使用。 |
| app/services/chatbot/prompts/p_general.py | 通用意图/闲聊 prompt：`wrap_intent()` 意图+实体提取模板、`get_intent_system_prompt()`、`get_chat_system_prompt()`；当前无其他模块引用（备用模板）。 |
| app/services/chatbot/prompts/p_intent.py | 意图识别 prompt `wrap_intent()`：列举查股价/分析等意图类别，配合工具 JSON 让 LLM 输出函数调用；被 intent.py 使用。 |
| app/services/chatbot/prompts/p_market_analyst.py | 技术面分析 prompt 生成：取日线技术指标与公司名拼装提示词；被 chatbot/tools 使用。 |
| app/services/chatbot/prompts/p_news_analyst.py | 新闻面分析 prompt 生成：取公司名与近 N 天个股新闻拼装提示词；被 chatbot/tools 使用。 |

### app/services/config/ —— 配置服务

| 文件 | 作用 |
| --- | --- |
| app/services/config/__init__.py | 空文件，仅包标记。 |
| app/services/config/config_provider.py | `ConfigProvider`：有效系统设置提供者，ENV > DB 优先级合并 + 60s TTL 缓存，输出每项的 sensitive/editable/source 元信息；导出模块级单例 `provider`，供配置展示与运行时读取。 |
| app/services/config/config_service.py | `ConfigService`（4264 行）：MongoDB 中的系统配置管理——市场分类与数据源分组/排序、SystemConfig 读写与默认配置创建、LLM/数据源/数据库配置 CRUD、与文件配置同步；导出 `config_service` 单例，被配置路由和 main 启动摘要使用。 |

### app/services/fetch/ —— MDS 行情/新闻抓取

| 文件 | 作用 |
| --- | --- |
| app/services/fetch/__init__.py | 空文件，仅包标记。 |
| app/services/fetch/mds_break_news.py | 抓取 MDS（HSBC 行情服务，集群内 URL，UAT 地址注释保留）突发快讯：请求 JSON、时间过滤、格式化为文本/列表，`fetch_last_n_breaking_news(market)` 为入口；被 chatbot/tools 和 MCP breaking_news 工具使用。 |
| app/services/fetch/mds_news.py | 抓取 MDS 个股新闻头条：请求 headlines 接口、HTML 剥离、时间格式化，`fetch_last_n_news(symbol)`/`render_last_n_news_text()` 输出最近 n 条纯文本；当前无外部调用方（备用数据通道）。 |
| app/services/fetch/mds_price.py | 抓取 MDS 个股价格表现：请求 charts/performance 接口、校验响应、`fetch_last_price_by_code()` 取最近 n 条并转 Markdown；当前无外部调用方（备用数据通道）。 |

### app/services/logging/ —— 日志平台（存储/处理/分析/归档/导出）

| 文件 | 作用 |
| --- | --- |
| app/services/logging/__init__.py | 包入口：导出 LogService/get_log_service 及 LogEntry、LogLevel/LogType、统计模型等公共 API，docstring 给出写入/查询示例。 |
| app/services/logging/logging_service.py | `LogService` 主类：整合存储、异步批处理、过滤、轮转、分析器、导出器的统一门面——write_log/批量写入、查询/计数、导出、用户行为/安全/健康分析、异常检测、归档、启停；被 logs 路由使用。 |

#### logging/models/ —— 日志数据模型

| 文件 | 作用 |
| --- | --- |
| app/services/logging/models/__init__.py | 聚合导出日志类型、条目、统计模型并定义 `__all__`。 |
| app/services/logging/models/log_entry.py | 日志条目模型：LogEntry 基类（Mongo 文档互转）及 Audit/Error/Access/Behavior/System/Security 六类子类、AuditType 常量。 |
| app/services/logging/models/log_stats.py | 统计模型：LogTrend 趋势点、LogStats（含派生指标计算）、UserActivityStats、SecurityStats、SystemHealthStats、ExportResult 导出结果。 |
| app/services/logging/models/log_types.py | LogLevel/LogType 枚举、LogTypeConfig（各类型保留期/归档策略等默认配置表）、级别比较函数 should_log。 |

#### logging/core/ —— 存储/轮转/索引

| 文件 | 作用 |
| --- | --- |
| app/services/logging/core/__init__.py | 聚合导出存储后端、轮转策略/轮转器、索引管理器。 |
| app/services/logging/core/log_storage.py | 日志存储抽象层：LogStorage 抽象接口（写/批量写/查询/计数/删除/流式查询）及 MongoLogStorage、FileLogStorage、MemoryLogStorage 三种实现与 `get_storage_instance()` 工厂。 |
| app/services/logging/core/log_rotator.py | 日志轮转与归档：LogRotationPolicy（按类型保留天数/是否归档）、LogRotator 定时调度轮转、归档旧日志、清理空目录。 |
| app/services/logging/core/log_indexer.py | MongoDB 日志索引管理：LogIndexer 按日志类型创建/删除索引、索引统计；IndexManager 查询优化建议与索引使用报告。 |

#### logging/processors/ —— 日志处理管道

| 文件 | 作用 |
| --- | --- |
| app/services/logging/processors/__init__.py | 聚合导出处理器基类/链、异步批处理器、过滤处理器。 |
| app/services/logging/processors/base_processor.py | LogProcessor 抽象基类（责任链 set_next/process_next）、ProcessorChain 链管理、EnrichmentProcessor 字段补全处理器。 |
| app/services/logging/processors/async_processor.py | 高性能异步写入：LogQueue 水位配置、AsyncBatchProcessor 内存队列+定时/定量批量 flush、高水位丢弃低优先级日志、监控循环。 |
| app/services/logging/processors/filter_processor.py | 日志过滤：LogFilterRule（字段/级别/类型/正则匹配）、FilterProcessor 规则链与统计、DynamicFilter 运行时调整最低级别等。 |

#### logging/analyzers/ —— 日志分析器

| 文件 | 作用 |
| --- | --- |
| app/services/logging/analyzers/__init__.py | 聚合导出四个分析器。 |
| app/services/logging/analyzers/user_behavior_analyzer.py | 用户行为分析：活跃度/会话分析、用户对比、活跃用户榜；CohortAnalyzer 留存分析。 |
| app/services/logging/analyzers/security_analyzer.py | 安全分析：威胁统计、认证安全、暴力破解/快速访问/异常登录时间/注入尝试检测、封禁 IP 统计、威胁趋势与安全报告生成。 |
| app/services/logging/analyzers/performance_analyzer.py | 性能分析：系统健康评分（百分位耗时/错误率）、性能趋势、端点性能、错误分析、资源使用趋势。 |
| app/services/logging/analyzers/anomaly_detector.py | 异常检测：行为/时间/频率/地域四类统计异常检测、用户基线构建（30 天）、统计异常判定函数。 |

#### logging/archivers/ —— 归档

| 文件 | 作用 |
| --- | --- |
| app/services/logging/archivers/__init__.py | 聚合导出归档基类与 Mongo/File 两种归档器。 |
| app/services/logging/archivers/base_archiver.py | LogArchiver 抽象基类：批量归档、取回、删除归档、统计接口。 |
| app/services/logging/archivers/file_archiver.py | FileArchiver：日志归档为按日期组织的 gzip JSON 文件，支持取回/删除/统计、压缩既有归档文件。 |
| app/services/logging/archivers/mongo_archiver.py | MongoArchiver：旧日志迁移到独立 `system_logs_archive` 冷数据集合，支持取回/删除/统计/建索引。 |

#### logging/exporters/ —— 导出

| 文件 | 作用 |
| --- | --- |
| app/services/logging/exporters/__init__.py | 聚合导出 CSV/JSON/Excel 三种导出器。 |
| app/services/logging/exporters/csv_exporter.py | CSVExporter：日志导出 CSV（含流式导出、字段转义）、删除/列出导出文件。 |
| app/services/logging/exporters/json_exporter.py | JSONExporter：日志导出 JSON/gzip（普通与流式、数组流式写入）、删除/列出导出文件。 |
| app/services/logging/exporters/excel_exporter.py | ExcelExporter：日志导出 Excel（openpyxl，支持多 sheet）、删除/列出导出文件。 |

#### logging/utils/

| 文件 | 作用 |
| --- | --- |
| app/services/logging/utils/__init__.py | 聚合导出 log_helpers 中的工具函数。 |
| app/services/logging/utils/log_helpers.py | 日志工具函数：生成日志 ID、消息格式化/截断、敏感数据脱敏、调用方信息提取、构建日志条目、堆栈格式化、错误码提取、日志哈希与去重判断。 |

### app/services/mcp/ —— MCP 服务与工具

四个 FastMCP 服务入口：`server_chat.py`（被 main.py 挂载到 `/mcp`）、`server_tools.py`、`server_news_reader.py`、`server_portfolio_advisor.py`（后三者独立进程运行，tests/test_services/test_mcp 下有启动脚本）。

| 文件 | 作用 |
| --- | --- |
| app/services/mcp/__init__.py | 空文件，仅包标记。 |
| app/services/mcp/server_chat.py | 对话版 MCP 服务（main.py 挂载 /mcp）：注册 get_stock_info、analyze_stock、chat、greet 四个工具，支持 stdio/SSE 传输与 /health_mcp 健康检查。 |
| app/services/mcp/server_tools.py | 数据工具版 MCP 服务：注册 get_stock_info、analyze_stock、get_breaking_news、greet 及 get_mds_stock_prices/headlines/financial_statements；注意其导入的 `tools/mds_stock_data.py` 当前为空文件，MDS 三工具导入会失败（遗留断链）。 |
| app/services/mcp/server_news_reader.py | 新闻解读 MCP 服务：lifespan 初始化/关闭 Mongo+Redis，注册 extract_news_meta、route_news_analysts、list_news_analysts、按 factory 动态生成的 12 个分析师工具、finalize_news_analysis、search_news_insights、analyze_news 一体式封装。 |
| app/services/mcp/server_portfolio_advisor.py | 组合顾问 MCP 服务：注册 portfolio_diagnosis、single_stock_diagnosis、portfolio_risk_alerts、portfolio_rebalance_suggestion、portfolio_stress_test、portfolio_full_report、portfolio_html_report_prompt 七个纯计算工具（零 LLM 调用）。 |

#### mcp/tools/ —— 顶层工具

| 文件 | 作用 |
| --- | --- |
| app/services/mcp/tools/breaking_news.py | `get_breaking_news(market)` MCP 工具：包装 fetch/mds_break_news，按市场返回格式化突发快讯文本。 |
| app/services/mcp/tools/chat.py | `chat()` MCP 工具：意图识别→分发到查股/分析/快讯工具（非流式版对话流程），并 log_chat_history 落库；被 server_chat 注册。 |
| app/services/mcp/tools/mds_stock_data.py | 空文件（0 字节）：server_tools.py 仍从中导入 get_mds_stock_prices/headlines/financial_statements，实现已被清空，属遗留断链。 |
| app/services/mcp/tools/stock_analysis.py | `analyze_stock(stock_code, analyze_type_list)` MCP 工具：包装 chatbot/tools.analyze_stock_by_type，按类型列表返回分析 prompt 文本。 |
| app/services/mcp/tools/stock_info.py | `get_stock_info(stock_code)` MCP 工具：包装 chatbot/tools.search_stock_information，输出适合 LLM 直接阅读的股票信息文本。 |

#### mcp/tools/news_reader/ —— 新闻解读工具包

| 文件 | 作用 |
| --- | --- |
| app/services/mcp/tools/news_reader/__init__.py | 包入口：导出流水线/路由/分析师/查询工具，docstring 说明 contract/pipeline/router/analysts/insights 分层。 |
| app/services/mcp/tools/news_reader/contract.py | MCP 边界契约层：统一响应封装（status/tool/data/warnings/error）、平台回传参数宽容解析（parse_meta/parse_analyses，裸 dict 或完整封装均可）、内容/分析师名/limit 校验；分析师名单以 recommender factory 为单一事实来源。 |
| app/services/mcp/tools/news_reader/pipeline.py | 流水线工具：extract_news_meta（NER/标签/事件三路并行提取）、analyst_response 封装、finalize_news_analysis（结构化对齐+可选入库 insight_agg）、analyze_news 一体式封装；每个工具只做校验→调 news_analysis 服务→封装。 |
| app/services/mcp/tools/news_reader/router.py | 阶段 2 路由工具 `route_news_analysts`：服务端 LLM 依据 meta 决策应激活哪些分析师，返回 agent 名单+工具名+理由/降级方案，不执行分析。 |
| app/services/mcp/tools/news_reader/analysts.py | 分析师工具工厂：从 recommender.news_reader.agents.analyst.factory 动态生成每个分析 Agent 的独立 MCP 工具（macro_analyst 等，中文描述来自 factory），新增 Agent 无需改注册代码。 |
| app/services/mcp/tools/news_reader/insights.py | 只读查询工具：search_news_insights 检索 insight_agg 历史新闻分析、list_news_analysts 列出可用分析师；不触发 LLM。 |
| app/services/mcp/tools/news_reader/report_prompt.py | 报告 Prompt 构建：提取+路由（真实 LLM）后，把 top_n 分析师的 prompt 与内容拼装成"写报告"Prompt（build_report_prompts/merge_analyst_prompts/build_merged_report_prompt），不调用分析师 LLM，供上层自行执行。 |

#### mcp/tools/portfolio_advice/ —— 组合顾问工具包（纯计算，零 LLM）

| 文件 | 作用 |
| --- | --- |
| app/services/mcp/tools/portfolio_advice/__init__.py | 包入口：导出七个组合工具，docstring 说明直接封装 recommender/portfolio_advisor 计算引擎、文本生成由平台侧 AI 完成。 |
| app/services/mcp/tools/portfolio_advice/_common.py | 公共层：统一响应封装、代码/权重校验、引擎模块安全导入兜底（data_read 有硬编码路径与模块级 IO）、JSON 可序列化转换；数据获取函数重导出自 data_source 保持兼容。 |
| app/services/mcp/tools/portfolio_advice/data_source.py | 数据获取层：股票代码多格式候选与市场探测、行情 DataFrame 多源冗余获取（MongoDB→akshare(A股)→yfinance(港美股)）、行业查询与行业分布聚合，输出引擎标准 date/code/close/pctChg 结构。 |
| app/services/mcp/tools/portfolio_advice/diagnosis.py | portfolio_diagnosis（组合五维评分，调 recommender dimension.run）与 single_stock_diagnosis（读 p_advisor_cal_dimensions 预计算结果，零重算）。 |
| app/services/mcp/tools/portfolio_advice/risk_alerts.py | portfolio_risk_alerts：行业分布 + 规则化风险指标（集中度等阈值规则）计算。 |
| app/services/mcp/tools/portfolio_advice/rebalance.py | portfolio_rebalance_suggestion：候选池与当前组合得分从 MongoDB p_advisor_cal_dimensions 读取，调引擎生成调仓建议（不再依赖本地 jsonl 分数文件）。 |
| app/services/mcp/tools/portfolio_advice/stress_test.py | portfolio_stress_test：历史情景/预设情景/行业冲击三类压力测试计算。 |
| app/services/mcp/tools/portfolio_advice/full_report.py | portfolio_full_report：五维评分+风险指标+全场景压测的结构化汇总（不含调仓建议，按需另调）。 |
| app/services/mcp/tools/portfolio_advice/prompt_portfilo.py | 把 full_report/rebalance/stress_test 的 JSON 输出格式化为可读文本并拼装成"生成单文件可视化 HTML 报告"的完整 prompt（build_portfolio_html_report_prompt / portfolio_html_report_prompt 工具）。 |

### app/services/news_analysis/ —— 新闻分析服务层

| 文件 | 作用 |
| --- | --- |
| app/services/news_analysis/__init__.py | 包标记（docstring：封装 recommender/news_reader 流水线，提供统一 analyze_news 入口）。 |
| app/services/news_analysis/service.py | 对 recommender.news_reader.consumer.news 异步流水线的封装：阶段级 extract_meta/route_news/run_analyst/finalize（供 MCP 拆分工具）+ 一体式 analyze_news；带内容校验与 Redis 缓存。 |
| app/services/news_analysis/cache.py | Redis 缓存层：`news_reader:md5(content)` 完整结果键与 `:meta` 提取子键，TTL 24h；Redis 不可用时静默降级不缓存，提供异步/同步读写。 |
| app/services/news_analysis/store.py | MongoDB `insight_agg` 集合读写：save_insight/get_insight/search_insights（Motor 异步）及同步版本，供服务层与 MCP 工具入库/检索。 |

### app/services/portfolio_advisor/ —— 组合顾问服务（mock 骨架与脚本）

| 文件 | 作用 |
| --- | --- |
| app/services/portfolio_advisor/advisor.py | AI 调仓管家骨架服务：从 mock/ 目录加载 JSON，提供压力测试、持仓诊断、调仓方案生成/详情/逻辑/实施建议、常见问题；被 portfolio_relalance 路由调用。 |
| app/services/portfolio_advisor/risk_profile.py | 投资组合风险画像骨架服务：基于 mock 数据的账户健康度、五维评分、风险提示、行业分布、AI 优化方案、overview；当前无路由引用（诊断路由已改读 p_advisor 真实数据）。 |
| app/services/portfolio_advisor/data_page_1.py | 一次性计算脚本：对 000001/000002/000003 示例组合取行情、调 recommender 计算五维评分/风险生成/格式化并入库，用于生成诊断页数据；无代码引用。 |

### app/services/queue/ —— Redis 任务队列与进度跟踪

| 文件 | 作用 |
| --- | --- |
| app/services/queue/__init__.py | 聚合导出 keys 的 Redis 键名/并发常量与 helpers 的并发检查/可见性超时函数。 |
| app/services/queue/keys.py | 队列 Redis 键名集中定义（qa:ready、qa:task:、qa:batch:、processing/completed/failed 集合等）与常量：用户/全局并发上限 3、可见性超时 300s。 |
| app/services/queue/helpers.py | 队列 Redis 操作辅助：用户/全局并发限制检查、标记/取消 processing、设置/清除可见性超时；供 QueueService 薄委托。 |
| app/services/queue/queue_service.py | `QueueService`：任务入队（优先级+并发控制）、出队（worker 认领+可见性超时）、ack 成功/失败、批次创建、任务/批次查询、队列统计、用户队列状态；被分析服务与 worker 使用。 |
| app/services/queue/redis_progress_tracker.py | 兼容重导出模块：RedisProgressTracker 等已迁至 queue/progress/tracker.py，此处保留旧导入路径（analysis_service/simple_analysis_service 仍从这里导入）。 |
| app/services/queue/progress_log_handler.py | 兼容重导出模块：ProgressLogHandler 及注册函数已迁至 queue/progress/log_handler.py，此处保留旧导入路径。 |

#### queue/progress/ —— 进度跟踪

| 文件 | 作用 |
| --- | --- |
| app/services/queue/progress/__init__.py | 子包入口：导出 RedisProgressTracker/get_progress_by_id 与日志处理器注册函数（过渡期重导出组织）。 |
| app/services/queue/progress/tracker.py | `RedisProgressTracker`（639 行）：按分析师组合/研究深度动态生成分析步骤、估算各步与总耗时、update_progress 更新百分比/当前步骤并写 Redis，get_progress_by_id 查询；是 SSE/WS 进度推送的数据源。 |
| app/services/queue/progress/log_handler.py | `ProgressLogHandler`(logging.Handler)：监听 TradingAgents 日志输出，正则提取进度消息/股票代码，自动更新对应任务的 RedisProgressTracker；提供注册/注销函数挂到 logging 体系。 |

### app/services/recommendation/ —— 推荐服务

| 文件 | 作用 |
| --- | --- |
| app/services/recommendation/__init__.py | 仅包标记（docstring）。 |
| app/services/recommendation/recommend_query.py | `QueryRecommendationService`：连接 stock_qa 向量集合，把用户 query 向量化后检索相似问答对（recommend/recommend_with_details、集合计数），从 metadata 提取 UUID；被 recommendation 路由使用。 |
| app/services/recommendation/recommendation_service.py | 空文件（0 字节）：股票推荐服务占位，实际每日推荐批处理由 recommender.run_daily_batch 承担。 |
| app/services/recommendation/user_profile_service.py | 空文件（0 字节）：用户画像服务占位，画像读写实际在 core/db/user_profile.py。 |

### app/services/search/ —— 搜索服务

| 文件 | 作用 |
| --- | --- |
| app/services/search/__init__.py | 聚合导出向量搜索与 BM25 搜索的服务类、请求/响应模型及工厂函数。 |
| app/services/search/search_service.py | `SearchService`：包装 tradingagents.searcher.VectorStore，提供语义搜索、文档增删查/批量插入/列表/统计；被 search 路由使用。 |
| app/services/search/bm25_service.py | `BM25SearchService`：包装 tradingagents.searcher.BM25Store（持久化目录/集合取自 app.config.Config），提供关键词搜索、文档管理、统计、索引保存/清空，与向量搜索互补。 |

## app/utils/ —— 通用工具

| 文件 | 作用 |
| --- | --- |
| app/utils/api_key_utils.py | API Key 工具：有效性判断（排除占位符）、缩略展示、按提供商/数据源读环境变量 Key、判断是否跳过 Key 更新（脱敏值回传）；被配置路由和 tradingagents internal_adapter 使用。 |
| app/utils/error_formatter.py | `ErrorFormatter`：把技术性错误按类别（LLM Key/数据源/数据库/网络等）归类，提取提供商/数据源名，生成用户友好的中文错误提示与解决建议；被 SimpleAnalysisService 使用。 |
| app/utils/gen_uuid.py | `generate_uuid_str()`：生成 uuid4 字符串（默认去连字符）；被 recommender 新闻流水线与 scripts/add_uuid_to_qa.py 使用。 |
| app/utils/report_exporter.py | `ReportExporter`：报告文档→Markdown 生成，经 pypandoc 导出 Word、经 HTML+wkhtmltopdf/pdfkit 导出 PDF（含 PDF CSS）；导出 `report_exporter` 单例，被 reports 路由下载使用。 |
| app/utils/timezone.py | 时区工具：get_tz_name（DB 缓存 > env > Asia/Shanghai）、get_tz/now_tz、datetime 转配置时区/补时区；全后端时间戳统一出口。 |
| app/utils/trading_time.py | A 股交易时间判断：is_trading_time/is_strict_trading_time（盘中）、盘前/盘后判断、get_trading_status 状态文案；当前无外部调用方（供数据刷新调度使用的独立工具）。 |

## app/worker/ —— 后台 Worker 包

与 `app/worker.py` 同名共存（见根目录节）：包在导入时优先，`app/worker.py` 被遮蔽。main.py 中被注释的 hk_sync_service/us_sync_service 及 stock_validator 引用的 tushare/akshare_sync_service 都曾位于本包，现已移除（港美股改为按需获取+缓存）。

| 文件 | 作用 |
| --- | --- |
| app/worker/__init__.py | 空文件，仅包标记（使 worker 成为包，遮蔽同名 worker.py 模块）。 |
| app/worker/analysis_worker.py | 新版分析 Worker 进程 `AnalysisWorker`：初始化 Mongo/Redis 后循环 QueueService.dequeue 认领任务，调 AnalysisService 执行，进度回调写 Redis，另有 worker 心跳循环与过期任务清理循环、信号优雅退出；注意其 import 仍用迁移前的扁平路径（app.services.queue_service / analysis_service / config_provider），需修正后才能运行。 |
| app/worker/batch_recommendation_worker.py | 每日推荐批处理：APScheduler BackgroundScheduler + CronTrigger（默认凌晨 2 点）调用 `recommender.run_daily_batch` 生成股票推荐；提供 init/shutdown/run_once；由 main.py lifespan 在生产环境启动，也可脚本手动执行。 |

## app/results/ —— 分析结果落盘产物

TradingAgents 分析运行时按 `results/{股票代码}/{分析日期}/` 结构落盘的报告产物（目录由 TRADINGAGENTS_RESULTS_DIR 指定，分析路由/报告路由会读取）。当前保留 000001（平安银行）与 000004（*ST国华）两次 2026-01-22 的"快速"深度分析（分析师：market + fundamentals）。

| 文件 | 作用 |
| --- | --- |
| app/results/000001/2026-01-22/analysis_metadata.json | 000001 本次分析元数据：代码/日期/时间戳、研究深度"快速"、分析师列表、状态 completed、7 类报告清单。 |
| app/results/000001/2026-01-22/message_tool.log | 000001 工具消息日志，本次运行为空文件（0 字节）。 |
| app/results/000001/2026-01-22/reports/final_trade_decision.md | 000001 最终投资决策：行动"持有"、置信度 50%、风险评分 30%、无目标价与分析推理（快速深度下的占位结论）。 |
| app/results/000001/2026-01-22/reports/fundamentals_report.md | 000001 平安银行基本面分析报告（约 9.7KB）：公司概况、业务/财务分析，数据期 2025-07。 |
| app/results/000001/2026-01-22/reports/market_report.md | 000001 技术分析报告（约 6.8KB）：MA 等技术指标分析，分析日 2026-01-22。 |
| app/results/000001/2026-01-22/reports/news_report.md | 000001 新闻面报告，空文件（本次未启用 news 分析师）。 |
| app/results/000001/2026-01-22/reports/research_team_decision.md | 000001 研究团队辩论状态 dump：空的 investment_debate_state 字典（快速深度跳过辩论）。 |
| app/results/000001/2026-01-22/reports/risk_management_decision.md | 000001 风险管理辩论状态 dump：空的 risk_debate_state 字典（快速深度跳过辩论）。 |
| app/results/000001/2026-01-22/reports/sentiment_report.md | 000001 情绪面报告，空文件（本次未启用 social 分析师）。 |
| app/results/000004/2026-01-22/analysis_metadata.json | 000004 本次分析元数据：结构同上，研究深度"快速"、market+fundamentals 分析师。 |
| app/results/000004/2026-01-22/message_tool.log | 000004 工具消息日志，空文件（0 字节）。 |
| app/results/000004/2026-01-22/reports/final_trade_decision.md | 000004 最终投资决策：行动"持有"、置信度 50%、风险评分 30%、无分析推理。 |
| app/results/000004/2026-01-22/reports/fundamentals_report.md | 000004 *ST国华基本面分析报告（约 10.7KB）：公司概况与财务分析，数据期 2025-07。 |
| app/results/000004/2026-01-22/reports/market_report.md | 000004 技术分析报告（约 6.6KB）：技术指标分析，分析日 2026-01-22。 |
| app/results/000004/2026-01-22/reports/news_report.md | 000004 新闻面报告，空文件（未启用 news 分析师）。 |
| app/results/000004/2026-01-22/reports/sentiment_report.md | 000004 情绪面报告，空文件（未启用 social 分析师）。 |