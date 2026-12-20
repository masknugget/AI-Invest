# tests/ 与 mock/ 目录说明

`tests/` 是项目的测试与联调示例目录。主体采用"直接运行的 Python 脚本"风格（不用 pytest，`assert` + `print` 输出，见 `tests/README.md`），由 `tests/run_tests.py` 统一调度；但 `test_logging/` 与 `test_recommender/` 的部分子目录使用 pytest/unittest，`test_services/test_mcp/` 下则混有"真实调用并打印"的用法示例脚本（非断言型单测）。`mock/` 是离线样例数据目录：一部分是新闻/文章模块的设计样例 JSON，一部分是由脚本生成、可导入 MongoDB 的新闻语料与组合顾问（p_advisor）集合导出文件（JSONL），还有直接被后端 mock 实现读取的调仓/风险诊断响应样例。

## tests/ 根目录

| 文件 | 作用 |
| --- | --- |
| tests/README.md | 测试模块说明：脚本式测试风格、目录结构、`run_tests.py` 的用法（全量 / `--quick` / `--category`）、各类测试的前置条件（后端服务、数据库、API key）与编写规范。 |
| tests/run_tests.py | 测试运行器：以子进程逐个运行测试脚本并汇总报告，支持运行全部、快速模式（跳过连接测试）和按类别（核心模块/服务层/连接测试/推荐系统等）运行。 |

## tests/test_api/ —— HTTP 接口测试（需后端运行，默认 admin/admin123 登录）

| 文件 | 作用 |
| --- | --- |
| tests/test_api/dev.py | 开发调试草稿：直接调用 `app.services.chatbot.chatbot_service.chat` 与 `get_chat_history` 试验聊天服务（调用语句已注释），非正式测试。 |
| tests/test_api/test_ai_insights_api.py | 测试 AI 洞察接口（`app.routers.ai_insights`）：洞察 feed 及过滤、洞察详情（含 404）、浏览历史、推荐历史及按动作过滤。 |
| tests/test_api/test_analysis_api.py | 测试股票分析接口：提交单只分析、查询任务状态/结果、列出用户任务、队列状态。 |
| tests/test_api/test_auth_api.py | 测试认证接口：登录成功/错误密码/空凭据、获取用户信息、无效/缺失 Token、登出。 |
| tests/test_api/test_chatbot_api.py | 测试聊天机器人 `/api/chatbot/chat/completions`：流式与非流式响应、空 messages、多轮对话。 |
| tests/test_api/test_insert_data.py | 数据灌入脚本：循环"你是谁/平安银行股价/基本面分析"等 query 调用 `chat`，借聊天流程向库中写入会话数据（配合 `get_chat_history`、`JsonOutputParser`）。 |
| tests/test_api/test_portfolio_advisor.py | 测试投资组合顾问（调仓管家）接口，当前覆盖常用问题 FAQ 接口 `/api/v1/rebalance/faq`。 |
| tests/test_api/test_recommendation_api.py | 查询推荐接口（`app.routers.recommendation`）调用示例：POST/GET 推荐、统计、无鉴权、top_k 边界、按 uuid 查 QA 的成功/404/未授权场景。 |
| tests/test_api/test_stock_data_api.py | 测试股票数据接口：股票搜索、个股详情、实时行情、历史行情。 |

## tests/test_connect/ —— 数据库与中间件连接测试

| 文件 | 作用 |
| --- | --- |
| tests/test_connect/test_es.py | Elasticsearch 连接测试（依赖 elasticsearch 包，缺包时跳过）。 |
| tests/test_connect/test_mongo.py | 用 pymongo 连本地 MongoDB（localhost:27017）执行 ping 验证连通。 |
| tests/test_connect/test_pgsql.py | PostgreSQL 连接测试：psycopg2 同步与异步两种方式，从环境变量读取连接配置并打印。 |
| tests/test_connect/test_redis.py | 用 redis 客户端连本地 Redis（localhost:6379）执行 ping 验证连通。 |

## tests/test_core/ —— 核心模块单元测试

| 文件 | 作用 |
| --- | --- |
| tests/test_core/test_config.py | 测试 `app.core.config`：Settings 单例、MongoDB URI / Redis URL 拼装、默认值、is_production 属性。 |
| tests/test_core/test_rate_limiter.py | 测试 `app.core.rate_limiter.RateLimiter`：初始化、放行请求、超限拒绝、不同用户独立计数。 |
| tests/test_core/test_response.py | 测试 `app.core.response` 统一响应格式：success_response / error_response 的基本结构、自定义 message 与错误码。 |

## tests/test_db/ —— 数据库操作测试与调试脚本

| 文件 | 作用 |
| --- | --- |
| tests/test_db/dev.py | 开发调试脚本：围绕用户画像标签（`USER_PROFILE_TAGS`）、`VectorStore` 检索与推荐历史落库（`log_rec_history`/`get_rec_history`）做试验，含 `get_tag_name` 标签解析。 |
| tests/test_db/test_db.py | 直接运行脚本：调 `app.core.db.document` 的 `get_stock_daily_basic`/`get_stock_daily_technical` 拉取 000001.SZ 全年日线基本面/技术面数据并打印 DataFrame。 |
| tests/test_db/test_p_advisor.py | 直接运行脚本：验证 `app.core.db.p_advisor` 的行业分布存取（`save_industry_distribution`/`get_industry_distribution`）。 |

## tests/test_logging/ —— 日志服务模块测试（pytest 风格）

| 文件 | 作用 |
| --- | --- |
| tests/test_logging/__init__.py | 包标记，docstring"日志模块测试"。 |
| tests/test_logging/conftest.py | pytest 共享 fixtures：事件循环、内存存储、样例日志条目（普通/错误/审计）、批量日志、模拟用户活动与安全数据、AsyncMock 工具。 |
| tests/test_logging/test_all.py | 日志模块测试总入口，docstring 给出整体与各子模块的 pytest 运行命令。 |
| tests/test_logging/test_analyzers/__init__.py | 空包标记。 |
| tests/test_logging/test_analyzers/test_security.py | 测试 `SecurityAnalyzer` 安全分析器（登录失败、异常访问等安全事件识别）。 |
| tests/test_logging/test_analyzers/test_user_behavior.py | 测试 `UserBehaviorAnalyzer` 用户行为分析器。 |
| tests/test_logging/test_api.py | 用 FastAPI TestClient + mock 管理员/日志服务测试日志 API 路由（`app.routers.logs`）。 |
| tests/test_logging/test_archivers/__init__.py | 空包标记。 |
| tests/test_logging/test_archivers/test_file_archiver.py | 测试 `FileArchiver` 文件归档器（gzip 压缩、JSON 归档落盘）。 |
| tests/test_logging/test_core/__init__.py | 空包标记。 |
| tests/test_logging/test_core/test_rotator.py | 测试日志轮转：`LogRotationPolicy`、`LogRotator`、`LogCompressor`。 |
| tests/test_logging/test_core/test_storage.py | 测试日志存储：`MemoryLogStorage` 与存储工厂（get_storage_instance / reset）。 |
| tests/test_logging/test_exporters/__init__.py | 空包标记。 |
| tests/test_logging/test_exporters/test_csv_exporter.py | 测试 `CSVExporter` CSV 导出器。 |
| tests/test_logging/test_logging_service.py | `LogService` 集成测试与单例（get_log_service）测试。 |
| tests/test_logging/test_models.py | 测试日志模型：LogType/LogLevel、LogEntry、AuditLogEntry、ErrorLogEntry、LogStats 等数据类。 |
| tests/test_logging/test_processors/__init__.py | 空包标记。 |
| tests/test_logging/test_processors/test_async_processor.py | 测试异步批量处理器：`LogQueue`、`AsyncBatchProcessor` 及其回调。 |
| tests/test_logging/test_processors/test_filter_processor.py | 测试过滤处理器：`LogFilterRule`、`FilterProcessor` 与预定义规则。 |
| tests/test_logging/test_utils.py | 测试日志工具函数：generate_log_id、format/truncate_log_message、sanitize_log_data 等。 |

## tests/test_recommender/ —— 推荐系统模块测试

| 文件 | 作用 |
| --- | --- |
| tests/test_recommender/README.md | 推荐模块测试说明：目录结构、pytest 运行方式（按文件/类/方法）、覆盖率报告生成。 |
| tests/test_recommender/__init__.py | 包标记，docstring"Recommender 模块测试包"。 |
| tests/test_recommender/conftest.py | pytest 共享 fixtures：样例用户/股票推荐/用户推荐对象、mock MongoDB、股票列表、模拟 LLM 响应。 |
| tests/test_recommender/test_batch_generator.py | 批处理生成器测试（unittest+mock）：批量提示词构建、LLM 响应 JSON 提取、推荐对象创建、浮点转换、文档转换与 MongoDB 保存、按代码取股票。 |
| tests/test_recommender/test_excel_to_lancedb.py | Excel/JSON → LanceDB 导入脚本测试：构造测试 Excel/JSON，验证读取、校验、文档构建、导入+向量搜索全流程（脚本式，可经 run_tests.py 运行）。 |
| tests/test_recommender/test_gen_user_profiles.py | 用户画像生成测试：`_infer_category` 分类推断与 `build_user_profile_prompt` 提示词结构/用户数据/meta 字段/few-shot/JSON 输出 schema。 |
| tests/test_recommender/test_integration.py | 推荐系统集成测试：完整推荐流程端到端、数据一致性、边界情况。 |
| tests/test_recommender/test_models.py | 数据模型测试：StockRecommendation、UserProfile、UserRecommendation、枚举、DailyRecommendationBatch 及数据转换方法。 |
| tests/test_recommender/test_news_reader/test_consumer.py | news_reader 消费流水线测试（全 mock LLM）：同步/异步 pipeline、meta 并行提取、分析师并发与信号量限流、路由与兜底、报告拼接。 |
| tests/test_recommender/test_news_reader/test_factory.py | news_reader 分析师工厂测试：create_analyst / list_agent_names / 名称映射一致性。 |
| tests/test_recommender/test_news_reader/test_llms.py | news_reader LLM 真实连通性测试：无 mock 实际调用 `chat_once` 并打印返回，验证 API key（NEWS_READER_API_KEY > DASHSCOPE_API_KEY > OPENAI_API_KEY）能否调通。 |
| tests/test_recommender/test_news_reader/test_prompts.py | news_reader 提示词构建测试：纯字符串断言，按 factory 映射动态遍历 12 个分析师 prompt 及 pipeline/report/align_data prompt。 |
| tests/test_recommender/test_news_reader/test_utils.py | news_reader 工具测试：parse_json_from_llm（含代码围栏/修复/非法输入）与 gen_uuid，重点回归 eval() 兜底已移除。 |
| tests/test_recommender/test_portfolio_advisor/run_all.py | 组合顾问测试总入口（自定义 runner）：依次加载运行本目录全部 test_*.py。 |
| tests/test_recommender/test_portfolio_advisor/test_dimension.py | 五维诊断测试：组合/单股五维评分、几何加权综合分、默认权重、Sharpe NaN 与数据不足、重复日期、涨跌幅尺度自适应等边界。 |
| tests/test_recommender/test_portfolio_advisor/test_format.py | 结果格式化测试：format_adapt 对 dimensions/report/risk_alerts/rebalance/stress 各类上游真实计算结果的格式适配。 |
| tests/test_recommender/test_portfolio_advisor/test_rebalance.py | 调仓建议测试：loader/engine/scoring/weights/constraints，走仓库自带 stock_dimension_scores.jsonl fixture，覆盖策略、错误路径、搜索空间保护、换股等。 |
| tests/test_recommender/test_portfolio_advisor/test_stress.py | 压力测试模块测试：历史事件重演/宏观情景/板块冲击三类压测与 const 场景工具，行情用 fixture parquet（df_*.parquet）。 |
| tests/test_recommender/test_portfolio_advisor/test_utils.py | 组合顾问工具函数测试：jsonl 读写往返、build_portfolio 对齐模式、行业分布合并、data_read 加载、FAQ 数据、风险解析。 |
| tests/test_recommender/test_recommendation_service.py | 推荐服务测试：推荐理由选择、用户偏好匹配、推荐结果组装、每日推荐获取、统计、快速推荐。 |
| tests/test_recommender/test_stock_scanner.py | 股票扫描器测试：股票列表/数量、市场分布、行业统计、筛选与迭代。 |

## tests/test_services/ —— 服务层测试（含 test_mcp 子目录）

| 文件 | 作用 |
| --- | --- |
| tests/test_services/test_auth_service.py | 测试 `AuthService`：JWT 创建/校验/过期/不同 subject、密码哈希与验证。 |
| tests/test_services/test_trading_time.py | 测试 `app.utils.trading_time`：交易日常量、is_trading_day/is_trading_time、下一交易日计算。 |

### tests/test_services/test_mcp/ —— MCP 工具测试与客户端调用示例

| 文件 | 作用 |
| --- | --- |
| tests/test_services/test_mcp/mcp_portfolio_advisor_mcp.py | Portfolio Advisor MCP 工具断言测试（自定义 runner）：五维诊断/风险告警/压测/调仓/全景报告，用 fixture parquet monkeypatch 行情获取，离线可跑。 |
| tests/test_services/test_mcp/test_news_reader_mcp.py | News Reader MCP 改造测试（全 mock，自定义 runner）：llms 重试/空响应/key 注入、utils JSON 解析（eval 移除）、consumer 并发流水线、cache 降级、service 缓存命中、MCP 工具参数校验与响应封装。 |
| tests/test_services/test_mcp/run_mcp.py | fastmcp 客户端示例：连主后端 MCP 端点（:8080/mcp，streamable-http）列出全部可用工具（需先 `python -m app`）。 |
| tests/test_services/test_mcp/run_mcp_portfolio.py | Portfolio Advisor MCP 客户端调用示例：连 :8087 服务，从 stock_dimension_scores.jsonl 取组合代码后调用各 portfolio_* 工具并打印。 |
| tests/test_services/test_mcp/run_mcp_portfolio_advisor.py | Portfolio Advisor MCP 服务客户端测试：列出 5 个 portfolio_* 工具，依次调用调仓建议（纯本地）、五维诊断（依赖行情源）、风险告警（依赖 MongoDB 行业查询）。 |

#### tests/test_services/test_mcp/news_reader/ —— 新闻解读 MCP 工具真实调用示例

| 文件 | 作用 |
| --- | --- |
| tests/test_services/test_mcp/news_reader/_bootstrap.py | 示例公共引导：sys.path/.env/UTF-8 初始化，以命名空间包跳过 recommender 重量级 `__init__`，提供 MongoDB 连接初始化/关闭工具；不打桩，走真实实现。 |
| tests/test_services/test_mcp/news_reader/run_all.py | 总入口：以子进程依次运行本目录全部 run_*.py 示例（contract/insights 可离线，其余需 LLM key/MongoDB）。 |
| tests/test_services/test_mcp/news_reader/run_analysts.py | 分析师工具工厂真实调用示例：build_analyst_tools 生成全部工具并打印清单，再真实调用单个 macro_analyst（连 LLM）。 |
| tests/test_services/test_mcp/news_reader/run_analysts_one.py | 遍历 factory 生成的全部 12 个分析师工具，用同一条新闻+meta 逐个真实调用并汇总成功/失败数（连 LLM）。 |
| tests/test_services/test_mcp/news_reader/run_contract.py | 契约层纯函数示例（离线）：make_response/error_response 封装、parse_meta/parse_analyses 宽容解析、validate_content/validate_limit 校验。 |
| tests/test_services/test_mcp/news_reader/run_insights.py | 存储/发现查询示例（零 LLM）：list_news_analysts 分析师清单、search_news_insights 只读检索 MongoDB insight_agg 历史分析。 |
| tests/test_services/test_mcp/news_reader/run_mcp_news_reader.py | News Reader MCP 服务客户端测试：连 :8088 服务，按流水线顺序（list_tools → 分析师清单 → extract_news_meta → 路由 → 12 分析师 → …）逐步调用全部注册工具。 |
| tests/test_services/test_mcp/news_reader/run_pipeline.py | 流水线工具真实调用示例：extract_news_meta（NER/标签/事件三路并行）+ finalize_news_analysis（结构化对齐，不落库），连 LLM。 |
| tests/test_services/test_mcp/news_reader/run_report_prompt.py | 报告 Prompt 构建示例：build_report_prompts 内部真实 LLM 提取+路由，再为前两个分析师拼装报告 Prompt（不调分析师 LLM），逐步打印。 |
| tests/test_services/test_mcp/news_reader/run_router.py | 路由工具真实调用示例：extract_news_meta → route_news_analysts，由服务端 LLM 推荐应调用的分析师与工具名。 |
| tests/test_services/test_mcp/news_reader/run_single_analyst.py | 单分析师分析单条新闻的最小调用示例：先 extract_news_meta 拿 meta，再直接调指定分析师工具（不走路由/全流程）。 |

#### tests/test_services/test_mcp/portfolio/ —— 组合顾问 MCP 工具真实调用示例

| 文件 | 作用 |
| --- | --- |
| tests/test_services/test_mcp/portfolio/run_all.py | 总入口：以子进程依次运行本目录全部 run_*.py，覆盖 portfolio_advice 各模块（common 可离线，其余需 MongoDB/行情/预计算分数）。 |
| tests/test_services/test_mcp/portfolio/run_common.py | `_common.py` 契约层示例（离线纯函数）：validate_portfolio 校验归一化、build_portfolio_arg 压测入参构造、make_response 封装。 |
| tests/test_services/test_mcp/portfolio/run_data_source.py | 数据源示例（真实 MongoDB/行情，零 LLM）：代码市场探测、行业查询、行业分布聚合、单只行情 fetch_quote_df。 |
| tests/test_services/test_mcp/portfolio/run_diagnosis.py | 五维诊断示例：single_stock_diagnosis 读预计算结果、portfolio_diagnosis 组合五维评分（需行情）。 |
| tests/test_services/test_mcp/portfolio/run_full_report.py | 组合全景报告示例：五维评分+风险指标+全场景压测的真实计算（本地已入库代码可跑）。 |
| tests/test_services/test_mcp/portfolio/run_prompt_portfilo.py | HTML 报告 Prompt 构建+真实 LLM 生成示例：build_portfolio_html_report_prompt 拼装 prompt 后送 chat_once 生成 HTML，保存到 tmp/portfolio_report.html。 |
| tests/test_services/test_mcp/portfolio/run_rebalance.py | 调仓建议示例：从 MongoDB p_advisor_cal_dimensions 读候选池与组合得分，演示 composite_score 与 drawdown_control 两种目标。 |
| tests/test_services/test_mcp/portfolio/run_risk_alerts.py | 风险指标示例：portfolio_risk_alerts 返回行业分布、行业 HHI、规则化风险条目与告警清单。 |
| tests/test_services/test_mcp/portfolio/run_stress_test.py | 压力测试示例：scenario 宏观情景、sector 行业冲击（均不依赖行情）、history 历史重演（依赖行情）三类情景。 |

## tests/test_router/ —— 路由/配置提供者测试

| 文件 | 作用 |
| --- | --- |
| tests/test_router/test_config_provider.py | 异步调用示例：通过 `config_provider.get_effective_system_settings()` 获取并打印生效系统配置，演示正确的 async 调用方式。 |

## tests/test_integration/ —— 集成测试

| 文件 | 作用 |
| --- | --- |
| tests/test_integration/test_analysis_workflow.py | 分析工作流集成测试：TradingAgentsGraph 导入/实例化、状态结构、分析师创建、stock_api（需完整环境：数据库与外部 API）。 |

## tests/test_utils/ —— 工具函数测试

| 文件 | 作用 |
| --- | --- |
| tests/test_utils/test_stock_utils.py | 测试 `tradingagents.utils.stock_utils`：股票代码标准化、交易所识别、代码合法性校验。 |

## tests/test_dataflows/ —— 数据流测试

| 文件 | 作用 |
| --- | --- |
| tests/test_dataflows/test_data_source.py | 测试 `tradingagents.constants.data_sources`：DataSource/MarketType 枚举、数据源属性、from_string 解析。 |

## tests/test_by_js/ —— JavaScript 接口测试

| 文件 | 作用 |
| --- | --- |
| tests/test_by_js/test_api.js | 浏览器/Node fetch 示例：以流式方式调用 `/api/chatbot/chat/completions`，用 ReadableStream 逐块解码打印 SSE 响应。 |

## mock/ —— 离线样例数据

### 根目录：新闻/文章模块样例与生成器

| 文件 | 作用 |
| --- | --- |
| mock/generate_mock_data.py | 财经新闻 Mock 数据生成器：从标题/内容/标签/股票代码数据池随机生成 500 条符合 Article 模型的新闻，按每批 100 条写出 mock_articles_001~005.json 并打印类型/状态/情感分布统计。 |
| mock/mock_articles_001.json | 生成器产出的第 1 批 100 条新闻（article_00001 起），供 `scripts/data_handler/news/mock_agg.py` 读取导入 MongoDB。 |
| mock/mock_articles_002.json | 第 2 批 100 条新闻（article_00101 起），用途同上。 |
| mock/mock_articles_003.json | 第 3 批 100 条新闻（article_00201 起），用途同上。 |
| mock/mock_articles_004.json | 第 4 批 100 条新闻（article_00301 起），用途同上。 |
| mock/mock_articles_005.json | 第 5 批 100 条新闻（article_00401 起），用途同上。 |
| mock/documents.json | 约 4MB 的新闻解读聚合结果样例：每条以分析师名（IndustryAgent 等）为键存放 Markdown 深度报告；由 `scripts/data_handler/news/save_data.py` 写出，`mock_agg.py` 将其导入 MongoDB `insight_aggs` 集合，供 AI 洞察/新闻解读检索。 |
| mock/articles.json | 5 篇手写完整文章样例（article_001 贵州茅台等，含 Markdown 正文/副标题），新闻文章模型的设计样例数据，当前无代码直接引用。 |
| mock/article_list.json | 与 articles.json 对应的文章列表元数据样例（标题/作者/状态/发布时间/股票代码/标签/浏览点赞统计），供新闻列表接口设计参考，无代码直接引用。 |
| mock/analysis_data.json | 与文章配套的结构化分析结果样例：每篇文章的 ner_data（公司/人物实体及 mentions）、标签、事件等，对应新闻解读 meta 结构的设计样例，无代码直接引用。 |
| mock/enums_and_categories.json | 新闻模块枚举与分类样例：categories（财报解读/国际财经等，含父子层级与排序）等字典数据，无代码直接引用。 |
| mock/source_info.json | 新闻来源信息样例：财经早报/华尔街见闻等来源的名称、URL、作者、类型与可信度评分，无代码直接引用。 |
| mock/stock_info.json | 股票基础信息样例：贵州茅台/五粮液等个股的代码、交易所、价格、涨跌幅、市值、PE、行业，无代码直接引用。 |

### mock/mg_p_risk/ —— 组合顾问 MongoDB 集合导出（JSONL）

由 `scripts/data_handler/risk_advisor/download_data.py` 从 MongoDB `tradingagentscn` 库导出（去掉 _id、bson json_util 格式），`load_data.py` 按同名集合导回，文件名与 `app/core/db/p_advisor.py` 使用的集合一一对应，用于在不同环境间迁移组合顾问演示数据。

| 文件 | 作用 |
| --- | --- |
| mock/mg_p_risk/p_advisor_dimensions.jsonl | `p_advisor_dimensions` 集合导出：用户组合五维评分结果（收益稳定性/风格均衡等维度分数与权重）。 |
| mock/mg_p_risk/p_advisor_result.jsonl | `p_advisor_result` 集合导出：组合诊断综合结果（dimensions 嵌套结构）。 |
| mock/mg_p_risk/p_advisor_faq.jsonl | `p_advisor_faq` 集合导出：调仓管家常见问题问答对（基金分红/净值等），供 FAQ 接口返回。 |
| mock/mg_p_risk/p_advisor_portfolio_codes.jsonl | `p_advisor_portfolio_codes` 集合导出：用户持仓组合（baostock 风格代码 sh.600008 等、名称、行业、权重）。 |
| mock/mg_p_risk/p_advisor_rebalance_plans.jsonl | `p_advisor_rebalance_plans` 集合导出：调仓方案（调仓前后综合分、提升幅度、目标、买卖动作）。 |
| mock/mg_p_risk/p_advisor_stress_report.jsonl | `p_advisor_stress_report` 集合导出：历史极端行情压力测试报告（2021-2022 核心资产泡沫等情景的组合回撤）。 |
| mock/mg_p_risk/user_industry_distribution.jsonl | `user_industry_distribution` 集合导出：用户持仓行业分布（如 Specialty Retailers 0.7）。 |
| mock/mg_p_risk/p_advisor_risk_alerts.jsonl | `p_advisor_risk_alerts` 集合导出占位文件，当前为空（0 条）。 |
| mock/mg_p_risk/p_advisor_risk_report.jsonl | `p_advisor_risk_report` 集合导出占位文件，当前为空（0 条）。 |
| mock/mg_p_risk/qa_pair.jsonl | `qa_pair` 集合导出占位文件，当前为空（0 条）。 |
| mock/mg_p_risk/market_fundamental_analysis_v1.jsonl | `market_fundamental_analysis_v1` 集合导出占位文件，当前为空（0 条）。 |

### mock/rebalance/ —— 调仓管家 mock 响应（被后端直接读取）

由 `app/services/portfolio_advisor/advisor.py` 的 `_load_mock_json` 直接加载，作为压力测试、持仓诊断、调仓方案生成/详情/逻辑/提示等接口的 mock 实现返回数据。

| 文件 | 作用 |
| --- | --- |
| mock/rebalance/stress_test.json | 压力测试接口样例：2008 金融危机情景下组合/基准回撤、单基金告警与情景列表。 |
| mock/rebalance/diagnosis.json | 持仓诊断接口样例：当前组合指标（年化收益/波动/Sharpe/回撤）与用户风险等级匹配告警（R3 vs R4）。 |
| mock/rebalance/plan_summary.json | 调仓方案生成接口样例：plan_id、状态与优化后指标（收益/波动/Sharpe）。 |
| mock/rebalance/plan_detail.json | 方案详情接口样例：优化前后指标对比与买卖交易清单。 |
| mock/rebalance/plan_logic.json | 方案逻辑说明样例：均衡行业配置、降低波动等策略的图标/标题/解释文案。 |
| mock/rebalance/plan_tips.json | 新手操作提示样例：分批操作、关注交易成本等调仓执行建议。 |

### mock/risk_diagnosis/ —— 账户风险诊断 mock 响应（被后端直接读取）

由 `app/services/portfolio_advisor/risk_profile.py` 的 `_load_mock_json` 直接加载，作为账户健康度、五维评分、风险提示、行业分布、AI 方案等接口的 mock 返回；其中 dimensions/report/risk_alerts 三个文件同时是 `recommender/portfolio_advisor/format_adapt/format_advisor.py` 真实计算结果要对齐的前端格式契约。

| 文件 | 作用 |
| --- | --- |
| mock/risk_diagnosis/report.json | 账户健康度报告样例：健康分 72、评级"良好/亚健康"、评语与历史分数曲线。 |
| mock/risk_diagnosis/dimensions.json | 五维评分样例：收益稳定性/风格均衡等维度的分数、权重与描述（format_adapt 的对齐目标格式）。 |
| mock/risk_diagnosis/risk_alerts.json | 风险告警样例：行业过度集中等告警条目（severity/type/标题/描述）。 |
| mock/risk_diagnosis/industry_dist.json | 行业分布样例：日常消费/信息技术/医疗保健占比、配色与防御/成长分类。 |
| mock/risk_diagnosis/ai_solution.json | AI 智能调仓方案样例：板块占比调整建议与预期改善（分数提升/波动下降）。 |