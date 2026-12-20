# tradingagents/ — 多智能体分析核心

`tradingagents/` 是 TradingAgents-CN 的多智能体股票分析引擎，基于 LangGraph 的 StateGraph 实现一条完整的投研流水线：**分析师团队**（市场/技术面、基本面、新闻、社交媒体情绪，可选中国市场专家）并行产出四份报告 → **研究员辩论**（看涨 vs 看跌研究员多轮对抗）→ **研究经理**（投资组合经理角色）裁决并生成投资计划 → **交易员**将计划细化为具体交易提案 → **风控辩论**（激进/保守/中性三位风控分析师轮流发言）→ **风险管理委员会主席**（risk_manager）给出最终买入/卖出/持有决策。决策后还可通过反思器（Reflector）复盘并把经验写入向量记忆（LanceDB），供后续分析检索。整个包设计为可独立运行（不硬依赖 FastAPI 后端），数据统一从本地 MongoDB 读取，LLM 默认走阿里百炼（DashScope）的 OpenAI 兼容接口，同时保留 HSBC 内部 AI Gateway 的 embedding 适配。

## 根目录

| 文件 | 作用 |
| --- | --- |
| `tradingagents/__init__.py` | 包入口：声明版本 `1.0.0-preview`，尝试导入 config_manager 与 logging_manager（失败静默，保证基础功能可用）。 |
| `tradingagents/default_config.py` | `DEFAULT_CONFIG` 默认配置字典：结果/数据/缓存目录、LLM 供应商（默认 dashscope + qwen-plus）、辩论轮数（`max_debate_rounds`/`max_risk_discuss_rounds`）、递归上限及 online_tools/online_news/realtime_data 开关；被 TradingAgentsGraph 和各测试脚本用作配置基线。 |
| `tradingagents/.env` | 环境变量配置文件（含真实密钥，敏感）：MongoDB/Redis 连接、JWT/CSRF、各家 LLM API Key（DashScope/DeepSeek/OpenAI/Google/聚合渠道等）、数据源选择（DEFAULT_CHINA_DATA_SOURCE=baostock）、缓存策略 TA_CACHE_STRATEGY、Token 成本统计开关等，按 REQUIRED/RECOMMENDED/OPTIONAL 分级注释。 |

## agents/ — 智能体节点

`tradingagents/agents/__init__.py` 不是空包标记：它集中 re-export 全部智能体工厂函数（create_market_analyst、create_bull_researcher、create_trader 等）、`Toolkit`、`AgentState`/`InvestDebateState`/`RiskDebateState`、`FinancialSituationMemory` 和 `create_msg_delete`，graph 模块通过 `from tradingagents.agents import *` 使用。

### agents/analysts/ — 分析师

| 文件 | 作用 |
| --- | --- |
| `tradingagents/agents/analysts/market_analyst.py` | `create_market_analyst`：市场/技术面分析师节点。直接从 `db.document` 取公司名和日线技术数据（get_stock_daily_technical），交给 LLM 生成技术面报告写入 `market_report`；带工具调用计数防死循环，支持中英文输出。 |
| `tradingagents/agents/analysts/china_market_analyst.py` | `create_china_market_analyst`：中国市场专家分析师，绑定 `toolkit.get_china_stock_data`/`get_china_market_overview` 工具，提示词聚焦 A 股制度（涨跌停、T+1）、政策面、北向资金等本土特色；含公司名多级降级获取逻辑。主要被 tests 单独调用。 |
| `tradingagents/agents/analysts/fundamentals_analyst.py` | `create_fundamentals_analyst`：基本面分析师节点。固定回看 10 天取 `get_stock_daily_basic`（PE/PB/ROE 等），LLM 生成基本面报告写入 `fundamentals_report`；用 ToolMessage 计数防重复调用工具。 |
| `tradingagents/agents/analysts/news_analyst.py` | `create_news_analyst`：新闻分析师节点。从 MongoDB 取最近 180 天个股新闻（`get_stock_news`，取前 10 条格式化），LLM 生成新闻影响报告写入 `news_report`；带 3 次工具调用上限。 |
| `tradingagents/agents/analysts/social_media_analyst.py` | `create_social_media_analyst`：社交媒体/情绪分析师节点。使用 `toolkit.get_stock_sentiment_unified` 统一情绪工具，提示词面向雪球/股吧/微博等中国平台，要求输出情绪指数评分和价格波动预期，结果写入 `sentiment_report`。 |

### agents/managers/ — 决策经理

| 文件 | 作用 |
| --- | --- |
| `tradingagents/agents/managers/research_manager.py` | `create_research_manager`：研究经理（投资组合经理兼辩论主持人）。汇总四份报告 + 多空辩论历史 + 向量记忆中的历史教训，裁决买/卖/持有并生成含目标价区间的详细投资计划，写入 `investment_plan` 和辩论裁决。 |
| `tradingagents/agents/managers/risk_manager.py` | `create_risk_manager`：风险管理委员会主席。评估激进/中性/保守三方风控辩论与交易员计划，检索历史记忆纠错，产出最终可执行的买/卖/持有决策，写入 `final_trade_decision`。 |

### agents/researchers/ — 多空研究员

| 文件 | 作用 |
| --- | --- |
| `tradingagents/agents/researchers/bull_researcher.py` | `create_bull_researcher`：看涨研究员节点。基于四份报告与记忆构建看多论证（增长潜力、竞争优势、积极指标），逐条反驳看跌观点，发言追加进 `investment_debate_state.bull_history`。 |
| `tradingagents/agents/researchers/bear_researcher.py` | `create_bear_researcher`：看跌研究员节点。强调风险、竞争劣势与负面指标，反驳看涨论点，发言追加进 `investment_debate_state.bear_history`，与 bull 交替辩论。 |

### agents/risk_mgmt/ — 风控辩手

| 文件 | 作用 |
| --- | --- |
| `tradingagents/agents/risk_mgmt/aggresive_debator.py` | `create_risky_debator`：激进风控分析师节点。针对交易员计划主张高风险高回报策略，回应保守/中性方发言，更新 `risk_debate_state.risky_history`；记录各输入报告长度用于 prompt 性能分析。 |
| `tradingagents/agents/risk_mgmt/conservative_debator.py` | `create_safe_debator`：保守风控分析师节点。强调资本保全与低风险方案，反驳激进/中性观点，更新 `risk_debate_state.safe_history`。 |
| `tradingagents/agents/risk_mgmt/neutral_debator.py` | `create_neutral_debator`：中性风控分析师节点。在激进与保守之间权衡折中，评估双方论据后给出平衡建议，更新 `risk_debate_state.neutral_history`。 |

### agents/trader/ — 交易员

| 文件 | 作用 |
| --- | --- |
| `tradingagents/agents/trader/trader.py` | `create_trader`：交易员节点。以研究经理的 `investment_plan` 为基础，结合四份报告、历史记忆和股票市场类型（A股/港股/美股对应货币单位），生成具体交易提案写入 `trader_investment_plan`，末尾附 FINAL TRANSACTION PROPOSAL；用 functools.partial 固定 name="Trader"。 |

### agents/utils/ — 智能体公共设施

| 文件 | 作用 |
| --- | --- |
| `tradingagents/agents/utils/agent_states.py` | 定义 LangGraph 状态类型：`AgentState`（继承 MessagesState，含公司代码、交易日、语言、四份报告、各分析师工具调用计数器、投资计划、最终决策）、`InvestDebateState`（多空辩论历史/轮数/裁决）、`RiskDebateState`（三方风控辩论历史/最新发言/裁决）。 |
| `tradingagents/agents/utils/agent_utils.py` | `Toolkit` 工具集（约 1070 行）：以 @tool 封装 Reddit/Finnhub 新闻、内部人情绪与交易、SimFin 三大财报、A股数据与市场概览、技术指标报告，以及统一入口 `get_stock_fundamentals_unified`/`get_stock_market_data_unified`/`get_stock_news_unified`/`get_stock_sentiment_unified`（自动识别股票市场选数据源）；另提供 `create_msg_delete`（清空消息并留 "Continue" 占位，兼容 Anthropic）。 |
| `tradingagents/agents/utils/google_tool_handler.py` | `GoogleToolCallHandler`：解决 Google Gemini 模型工具调用后 result.content 为空的问题，统一执行工具、回填 ToolMessage 并二次调用生成报告，供各分析师复用。 |
| `tradingagents/agents/utils/lancedb_config.py` | LanceDB 连接配置：默认持久化路径 `<仓库根>/data/lancedb`，提供 `get_default_lancedb_db`/`get_persistent_lancedb_db`/`get_memory_lancedb_db`（临时目录模拟内存模式）；被记忆和 searcher 模块共用。 |
| `tradingagents/agents/utils/memory.py` | `FinancialSituationMemory`：基于 LanceDB + embedding 的历史情景记忆。按 llm_provider 选择嵌入服务（dashscope text-embedding-v3、千帆降级到百炼、OpenAI 等），无密钥时自动禁用；提供 `add_situations`（写入情景+建议）与 `get_memories`（相似度检索），含超长文本截断与向量缓存。 |

## api/ — 便捷数据接口

| 文件 | 作用 |
| --- | --- |
| `tradingagents/api/stock_api.py` | 面向外部调用者的股票数据便捷 API：`get_stock_info`/`get_all_stocks`/`get_stock_data`/`search_stocks`/`get_market_summary`/`check_service_status`，内部转发 dataflows 的 stock_data_service，服务不可用时返回带建议的错误字典（完整降级机制）。 |

## config/ — 配置与存储管理

`tradingagents/config/__init__.py` 为空文件，仅作包标记。

| 文件 | 作用 |
| --- | --- |
| `tradingagents/config/config_manager.py` | `ConfigManager`（已标记 DEPRECATED，2026-03-31 后移除，替代品为 app.services.config_service）：加载 .env、管理 API 密钥/模型/费率配置、读写 settings；`TokenTracker` 记录 token 用量并计算成本。模块级单例 `config_manager`/`token_tracker` 被 interface.py 和 LLM 适配器引用。 |
| `tradingagents/config/database_config.py` | `DatabaseConfig`：从环境变量读取 MongoDB（MONGODB_CONNECTION_STRING 必填）与 Redis 连接配置，缺失时抛出带示例的 ValueError，并提供配置校验摘要。 |
| `tradingagents/config/database_manager.py` | `DatabaseManager`：加载 .env 后自动探测 MongoDB/Redis 可用性并建立连接，不可用时提供降级方案（文件缓存等），供数据缓存层选择存储后端。 |
| `tradingagents/config/env_utils.py` | 环境变量解析工具：`parse_bool_env`（兼容 true/1/yes/on 等多种格式，适配 Python 3.13+）、parse_int/float/str/list_env、`validate_required_env_vars` 必填校验等。 |
| `tradingagents/config/mongodb_storage.py` | `MongoDBStorage`：把 Token 使用记录（UsageRecord）持久化到 MongoDB `token_usage` 集合，支持按时间/会话查询统计；连接串取参数或 MONGODB_CONNECTION_STRING，未配置即报错。 |
| `tradingagents/config/providers_config.py` | `DataSourceConfig`：集中管理数据源提供器配置（Tushare/AKShare/BaoStock 等的启用开关、token、超时、限流、重试、缓存 TTL），全部从环境变量读取；从 dataflows/providers_config.py 迁移而来。 |
| `tradingagents/config/runtime_settings.py` | 运行时配置弱依赖适配器：原设计优先读后端动态 system_settings，现为避免事件循环冲突已禁用动态获取，实际回退环境变量+默认值；提供 get_int/float/bool、`get_timezone_name`/`get_zoneinfo`（默认 Asia/Shanghai）等，被日志与成本模块使用。 |
| `tradingagents/config/usage_models.py` | 三个 dataclass：`UsageRecord`（时间戳/供应商/模型/输入输出 token/成本/会话）、`ModelConfig`（供应商/模型/API Key/温度等）、`PricingConfig`（每千 token 输入输出单价），供 ConfigManager 与 MongoDBStorage 使用。 |

## constants/ — 常量定义

| 文件 | 作用 |
| --- | --- |
| `tradingagents/constants/__init__.py` | re-export data_sources 中的 `DataSourceCode`、`DataSourceInfo`、`DATA_SOURCE_REGISTRY` 及查询函数，作为常量模块统一出口。 |
| `tradingagents/constants/data_sources.py` | 数据源编码统一注册表：`DataSourceCode` 枚举（当前仅 MONGODB 缓存源）、`DataSourceInfo` 数据类（名称/支持市场/是否免费等）、`DATA_SOURCE_REGISTRY` 与 get_data_source_info/list_all_data_sources/is_data_source_supported 查询函数；文件头注释给出新增数据源的四步流程。 |

## dataflows/ — 数据流适配层

| 文件 | 作用 |
| --- | --- |
| `tradingagents/dataflows/__init__.py` | 包出口：容错导入 providers.us 的 Finnhub 工具和 news 模块（兼容旧路径），并 re-export interface.py 的全部数据函数（Finnhub 新闻/内部人数据、SimFin 财报、技术指标、A股/港股统一接口等）。 |
| `tradingagents/dataflows/data_source_manager.py` | 空文件（历史遗留占位）；china_market_analyst/social_media_analyst 中对其 `get_china_stock_info_unified` 的降级导入实际会失败并被捕获。 |
| `tradingagents/dataflows/interface.py` | 数据接口适配器：把旧的统一数据调用（get_china_stock_data_unified、get_hk_stock_*、get_finnhub_news、get_simfin_*、get_stock_stats_indicators_window 等）转发到 `db/document.py` 的 MongoDB 查询，返回兼容旧接口的格式化字符串；`get_config`/`set_config` 包装 config_manager 的 settings 读写，TradingAgentsGraph 初始化时调用 set_config。 |

## db/ — MongoDB 数据访问

`tradingagents/db/__init__.py` 为空文件，仅作包标记。

| 文件 | 作用 |
| --- | --- |
| `tradingagents/db/cache.py` | 定义进程内 `TTLCache(maxsize=100, ttl=25)` 缓存实例，被 internal_adapter 用于缓存 JWT 等短期凭证。 |
| `tradingagents/db/document.py` | 核心数据访问层（连接 mongodb://localhost:27017）：`detect_market` 按代码格式识别 cn/hk/us 市场；`get_stock_data`（technical/basic 日线）、`get_stock_info`、`get_company_name`/`get_company_code`、`get_stock_news`/`get_market_news`、A股/港股专用查询，以及 `get_stock_daily_basic`/`get_stock_daily_technical`（Decimal 转 float 并调 add_all_indicators 计算技术指标）。是全部分析师的数据来源。 |

## graph/ — LangGraph 工作流编排

| 文件 | 作用 |
| --- | --- |
| `tradingagents/graph/__init__.py` | re-export `TradingAgentsGraph`、`ConditionalLogic`、`GraphSetup`、`Propagator`、`Reflector`、`SignalProcessor` 六个核心类。 |
| `tradingagents/graph/trading_graph.py` | `TradingAgentsGraph` 总编排类：按配置初始化快/慢双 LLM（支持 OpenAI/Anthropic/Google/DashScope，经 InternalLLM 适配）、五个记忆集合与 ToolNode；`propagate(company, date, language, progress_callback)` 流式执行图并回调节点级进度、统计各节点耗时、落盘报告，返回最终状态与决策；另有 `reflect_and_remember`（复盘写记忆）与 `process_signal`。 |
| `tradingagents/graph/setup.py` | `GraphSetup.setup_graph(selected_analysts)`：把选中的分析师节点、工具节点、消息清理节点、多空研究员、研究经理、交易员、三方风控辩手、风险经理按边和条件边组装成 StateGraph 并 compile，支持任意分析师子集。 |
| `tradingagents/graph/conditional_logic.py` | `ConditionalLogic`：图的条件路由。`should_continue_market/social/news/fundamentals` 判断是否继续调工具（含最大 3 次工具调用与报告长度>100 的防死循环检查）；`should_continue_debate`/`should_continue_risk_analysis` 按辩论轮数决定多空/风控发言轮换或交给经理裁决。 |
| `tradingagents/graph/propagation.py` | `Propagator`：`create_initial_state` 构造初始 AgentState（明确的中文分析请求 HumanMessage、空的辩论状态与四份报告、语言字段）；`get_graph_args` 返回 stream_mode（updates 用于进度跟踪 / values 全量）与递归上限。 |
| `tradingagents/graph/reflection.py` | `Reflector`：用快模型对交易决策做复盘（判断对错、归因、改进建议、经验摘要），把"情景→经验"写入 bull/bear/trader/invest_judge/risk_manager 各记忆集合，实现跨次分析的学习。 |
| `tradingagents/graph/signal_processing.py` | `SignalProcessor.process_signal`：从最终决策文本中用 LLM 提取结构化交易信号（买/卖/持有、目标价、置信度等），按股票市场适配货币，含智能价格推算、简单正则提取兜底和默认决策三级降级。 |

## llm_adapters/ — LLM 与 Embedding 适配

| 文件 | 作用 |
| --- | --- |
| `tradingagents/llm_adapters/__init__.py` | re-export embeddings 模块的 `OpenAIEmbeddings`、`HSBCEmbeddings`、`create_hsbc_embeddings`、`embedding_text`。 |
| `tradingagents/llm_adapters/internal_adapter.py` | `ChatDashScopeOpenAI`：继承 ChatOpenAI 走百炼 OpenAI 兼容端点，API Key 优先取 kwargs（数据库配置）再取环境变量并校验占位符，重写 `_generate` 用 token_tracker 记录用量；`InternalLLM.get_llm()` 是 TradingAgentsGraph 实际使用的 LLM 工厂（JWT 走 db.cache 缓存）。 |
| `tradingagents/llm_adapters/embeddings.py` | HSBC 内部 AI Gateway embedding 适配器（httpx + truststore 内部证书）：B2B（服务账号换 JWT）/S2B（AM Token）两种认证，`OpenAIEmbeddings` 类提供 embed_query/embed_documents，`HSBCEmbeddings` 为其别名，另有 `embedding_text` 便捷函数；被 VectorStore 默认使用。 |
| `tradingagents/llm_adapters/embedding_direct.py` | 直连 HSBC AI Gateway 的 embedding HTTP 客户端：配置统一取自 `app.config.config.Config`（endpoint/服务账号/DSP 地址），`embed_texts_direct` 每次调用现取 B2B JWT 再请求，避免长连接认证过期。 |
| `tradingagents/llm_adapters/embedding_hsbc.py` | 基于 embedding_direct 的适配器封装：保留 `OpenAIEmbeddings` 类名兼容旧代码，每次 embed_query/embed_documents 重新获取 token 并直接发 HTTP 请求；是 embeddings.py 中同名类的替代实现。 |

## models/ — 数据模型

| 文件 | 作用 |
| --- | --- |
| `tradingagents/models/stock_data_models.py` | 标准化股票数据 Pydantic 模型集：市场/状态/报告类型/新闻类别/情绪枚举，`StockBasicInfo`、`StockDailyQuote`、`StockRealtimeQuote`、三大财报与财务指标、`StockNews`、技术指标、`DataSourceConfig`、`DataSyncLog` 等，用于 MongoDB 存储与数据交换的统一结构。 |

## searcher/ — 文档检索

| 文件 | 作用 |
| --- | --- |
| `tradingagents/searcher/__init__.py` | re-export `VectorStore`/`SearchResult`/`create_vector_store`、`BM25Store`/`BM25SearchResult`/`HybridSearcher`/`create_bm25_store` 及默认 LanceDB 路径。 |
| `tradingagents/searcher/vector_store.py` | `VectorStore`：基于 LanceDB + HSBC Embeddings 的向量存储，支持文档增删、相似性搜索（可带元数据过滤）、按 ID 取文档；默认持久化到 ./data/lancedb，供新闻洞察（insight_news）等集合检索。 |
| `tradingagents/searcher/bm25_store.py` | `BM25Store`：基于 bm25s 库的关键词检索（lucene 打分，pickle 持久化），适合精确术语搜索；`HybridSearcher` 将 BM25 与向量搜索结果融合，与 VectorStore 互补。 |

## utils/ — 通用工具

| 文件 | 作用 |
| --- | --- |
| `tradingagents/utils/stock_utils.py` | `StockUtils` 股票识别工具：按代码格式判定 A股（6 位数字）/港股（4-5 位数字或 .HK）/美股（1-5 位字母），提供 `get_market_info`（市场名/货币/是否中国等）、货币信息、港股代码规范化；`unified_code` 给 00 开头代码补 .SZ 后缀。被所有分析师和信号处理使用。 |
| `tradingagents/utils/indicators.py` | 纯 pandas/numpy 技术指标库：ma/ema/macd/rsi/boll/atr/kdj 单指标函数，`IndicatorSpec` + compute_indicator/compute_many 批量计算，`add_all_indicators` 一次性为日线 DataFrame 追加全套指标列；被 db/document.py 在返回数据前调用。 |
| `tradingagents/utils/stock_validator.py` | `StockDataPreparer`（约 1300 行）：分析开始前的股票验证与数据预获取——校验代码存在性、预拉历史行情/基本信息并缓存，返回 `StockDataPreparationResult`；提供 prepare_stock_data/is_stock_data_ready 等模块级便捷函数，供后端分析服务前置调用。 |
| `tradingagents/utils/logging_manager.py` | 统一日志管理器 `TradingAgentsLogger`：TOML 配置、彩色控制台格式化器与 JSON 结构化格式化器（携带 session_id/stock_symbol 等字段）、文件轮转；`get_logger`/`setup_logging`/`get_logger_manager` 是全包日志入口。 |
| `tradingagents/utils/logging_init.py` | 日志初始化门面：`init_logging` 调 setup_logging 并打印日志目录/级别/Docker 环境信息，`get_session_logger` 返回带会话 ID 的 SessionAdapter；各模块顶部 `from ...logging_init import get_logger` 即经此转发。 |
| `tradingagents/utils/tool_logging.py` | 日志装饰器集：`log_tool_call`（记录工具参数/耗时/结果）、log_data_source_call、log_llm_call、log_analysis_step，以及 `log_analyst_module`/`log_graph_module`/`log_dataflow_module` 模块级装饰器，为分析师、图模块、数据流提供统一调用日志。 |
| `tradingagents/utils/dataflow_utils.py` | 数据流小工具（自 dataflows/utils.py 迁移）：`save_output` 保存 DataFrame 到 CSV、`get_current_date`、`decorate_all_methods` 类装饰器（给类所有方法批量套装饰器）。 |

## tests/ — 手工验证脚本与单元测试

| 文件 | 作用 |
| --- | --- |
| `tradingagents/tests/test_graph.py` | 最小端到端冒烟脚本：用默认配置构建 TradingAgentsGraph，对 NVDA/2024-05-10 执行 propagate 并打印决策。 |
| `tradingagents/tests/test_graph/test_graph.py` | 带完整硬编码配置（dashscope qwen-turbo/qwen-max、本机绝对路径、仅 market 分析师）的端到端脚本，对 000001/2025-10-01 跑完整流水线。 |
| `tradingagents/tests/easy_search.py` | 4 行示例脚本：对 LanceDB `stock_basic` 集合用 VectorStore 搜索 "000001"。 |
| `tradingagents/tests/generate_graph_png.py` | 用 `graph.draw_mermaid_png()` 把不同分析师组合的 StateGraph 渲染成 PNG，输出到 tests/graph_outputs/。 |
| `tradingagents/tests/show_graph_ascii.py` | 用 `get_graph().print_ascii()` 在终端打印 StateGraph 的 ASCII 结构，便于无图形环境查看工作流拓扑。 |

### tests/graph_outputs/ — 图结构图片（生成产物）

以下 3 个 PNG 均为 generate_graph_png.py 的输出，展示对应分析师组合下编译后的 LangGraph 拓扑：

| 文件 | 作用 |
| --- | --- |
| `tradingagents/tests/graph_outputs/stategraph_market_news.png` | market+news 两分析师组合的工作流图。 |
| `tradingagents/tests/graph_outputs/stategraph_market_social_news.png` | market+social+news 三分析师组合的工作流图。 |
| `tradingagents/tests/graph_outputs/stategraph_market_social_news_fundamentals.png` | 全部四分析师的完整工作流图。 |

### tests/test_agents/test_analysts/ — 分析师单测脚本

以下 5 个脚本模式一致：用 ChatDashScopeOpenAI（qwen-plus，硬编码 API Key）构造对应分析师节点，手工拼初始 AgentState（000001 / 2025-01-05）后直接调用节点函数验证输出：

| 文件 | 作用 |
| --- | --- |
| `tradingagents/tests/test_agents/test_analysts/test_market_analyst.py` | 单独运行市场分析师节点（000001.SZ）。 |
| `tradingagents/tests/test_agents/test_analysts/test_china_market_analyst.py` | 单独运行中国市场分析师节点（000001）。 |
| `tradingagents/tests/test_agents/test_analysts/test_fundamentals_analyst.py` | 单独运行基本面分析师节点（000001.SZ）。 |
| `tradingagents/tests/test_agents/test_analysts/test_news_analyst.py` | 空文件，新闻分析师测试占位。 |
| `tradingagents/tests/test_agents/test_analysts/test_social_media_analyst.py` | 空文件，情绪分析师测试占位。 |

运行日志（脚本执行时由统一日志系统写入，非代码）：

| 文件 | 作用 |
| --- | --- |
| `tradingagents/tests/test_agents/test_analysts/logs/tradingagents.log` | 2026-01-21 分析师测试运行日志：ConfigManager 加载 .env、初始化 MongoDB 存储等过程记录。 |
| `tradingagents/tests/test_agents/test_analysts/logs/error.log` | 同次运行的错误/警告日志，如 "未找到匹配的定价配置: dashscope/qwen-plus" 成本计算告警。 |

### tests/test_db/ — 数据层测试

| 文件 | 作用 |
| --- | --- |
| `tradingagents/tests/test_db/test_db.py` | db/document 模块的断言式测试：detect_market 各市场代码格式、get_stock_data 数据类型校验、新闻/基本信息/A股港股查询等函数行为。 |
| `tradingagents/tests/test_db/test_db_info.py` | 手工脚本：取 000730.SZ 数据 → Decimal 转 float → add_all_indicators → 截取近 60 天的 pb/pe_ttm/ps_ttm/pct_chg 拼成给 LLM 的文本，验证基本面数据格式化链路。 |
| `tradingagents/tests/test_db/test_get_stock_data.py` | 同上模式的手工脚本，改用 get_stock_data("technical") 取 000001.SZ 行情并验证指标计算与文本输出。 |
| `tradingagents/tests/test_db/logs/tradingagents.log` | 2026-01-20 数据层测试运行日志（.env 加载、MongoDB 存储初始化）。 |
| `tradingagents/tests/test_db/logs/error.log` | 同次运行的错误日志，当前为空。 |

### tests/test_embeddings/ 与 tests/test_searcher/ — 适配器与检索测试

| 文件 | 作用 |
| --- | --- |
| `tradingagents/tests/test_embeddings/__init__.py` | 仅一行注释的包标记。 |
| `tradingagents/tests/test_embeddings/test_embeddings.py` | HSBC embedding 适配器单元测试：初始化参数/环境变量覆盖、mock embed_texts_direct 验证 embed_query/embed_documents 调用链与认证参数传递。 |
| `tradingagents/tests/test_searcher/__init__.py` | 仅一行注释的包标记。 |
| `tradingagents/tests/test_searcher/test_vector_store_examples.py` | VectorStore 使用示例集：对 insight_news 集合做基础相似搜索、元数据过滤搜索、按 ID 取文档等演示。 |
