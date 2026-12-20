# scripts/ 与 config/ 及仓库根文件

本篇覆盖三类内容：**scripts/**（数据导入导出、MongoDB 备份恢复、向量/BM25 索引初始化等运维与数据准备脚本）、**config/**（由 `tradingagents/config/config_manager.py` 的 `ConfigManager` 读写的四个 JSON 配置/数据文件），以及仓库根目录的说明与配置文件（README.md、AGENTS.md、requirements.txt、.env、.gitignore、todo.md）。

scripts/ 总体作用：为系统提供一次性/周期性的数据准备工具。包括把本地 CSV/Excel/JSON 数据灌入 MongoDB（股票技术面、基本面、事件、QA 问答、新闻解读数据）、MongoDB 整库 JSON 备份与恢复、股票搜索索引（LanceDB 向量库与 BM25 关键词索引）的初始化，以及组合顾问（p_advisor）相关集合的 mock 导出/导入。多数脚本硬编码了作者本机的绝对路径（如 `G:\vibe\cleandata`、`F:\project_work\hf\AI-Invest`），换机器运行需先改路径。

config/ 总体作用：`ConfigManager`（`tradingagents/config/config_manager.py`，默认 `config_dir="config"`）使用的运行时配置目录，存放模型清单、计价表、全局运行参数与 Token 用量流水；若 MongoDB 可用则优先走 MongoDB 存储（`mongodb_storage.py`），这些 JSON 是本地文件形态。注意 `.gitignore` 忽略了 `config/*.json`（仅保留 `*.json.example`），本目录内容不入库。

---

## scripts/ 根目录脚本

| 文件 | 作用 |
|------|------|
| `scripts/add_uuid_to_qa.py` | 读取 `scripts/data_local/stock_qa_5000.json`，用 `app.utils.gen_uuid.generate_uuid_str` 为每条 QA 记录添加 `uuid` 字段，输出 `data_qa_5000.json`，是 QA 数据入库前的预处理步骤。 |
| `scripts/import_qa_to_mongo.py` | 将 `data_qa_5000.json` 按 `uuid` 唯一键批量 upsert（每批 1000 条）到 MongoDB `qa_pair` 集合，连接参数取自 `app.core.config.settings`，自动创建 uuid 唯一索引，可重复运行；供聊天机器人/组合顾问 FAQ 检索使用。 |
| `scripts/export_mongo.py` | 用 pymongo 手动备份 MongoDB：遍历所有非系统库（排除 admin/local/config）的全部集合，`bson.json_util` 序列化后按 `mongodb_backup_<时间戳>/<库名>/<集合名>.json` 落盘；`scripts/mongodb_backup_20260114_202735/` 即其产物。 |
| `scripts/restore_mongo.py` | export_mongo.py 的逆操作：遍历备份目录中的库/集合 JSON 文件，反序列化 BSON 类型后先 `delete_many({})` 清空目标集合再 `insert_many` 整批恢复（破坏性覆盖，非增量合并）。 |
| `scripts/init_vector_store.py` | 从 MongoDB `stock_db.stock_daily_basic` 读取股票基础数据，导入 `tradingagents.searcher.VectorStore`（LanceDB，collection `stock_basic`），初始化股票名称/代码的语义相似检索索引，供搜索服务使用。 |
| `scripts/init_bm25_store.py` | 同样从 `stock_db.stock_daily_basic` 取数，导入 `tradingagents.searcher.BM25Store` 初始化关键词索引；持久化目录、collection 名及 k1/b/delta/method 等 BM25 参数默认取自 `app.config.config.Config`，支持股票名称/代码的关键词搜索。 |

## scripts/data_handler/ —— 本地行情数据入库

三个 `load_local2mongo*` 脚本都是"读作者本机 `G:\vibe\cleandata\data\` 下的文件 → 列名中文转英文 → 类型转换 → 按唯一键 upsert 到本地 MongoDB `stock_db`"的一次性导入脚本，区别只在数据类别与目标集合。

| 文件 | 作用 |
|------|------|
| `scripts/data_handler/load_local2mongo.py` | 导入技术面数据：读 `技术面_合并.csv`（全列按字符串读避免科学计数法），数值转 Decimal128，写入 `stock_db.stock_daily_technical`，建 `symbol+trade_date` 唯一复合索引后批量 upsert。 |
| `scripts/data_handler/load_local2mongo_1.py` | 导入基本面数据：读 `基本面_合并.xlsx`，将"日期/代码/市盈率(动)"等中文列映射为 trade_date/symbol/pe_ttm 等英文字段，写入 `stock_db.stock_daily_basic`——即 init_vector_store/init_bm25_store 的数据源集合。 |
| `scripts/data_handler/load_local2mongo_2.py` | 导入事件数据：读 `事件数据.xlsx`，映射为 symbol/name/event_type/event_detail/trade_date，打印事件类型分布统计后按 `_id` upsert 到 `stock_db.stock_events`。 |

### scripts/data_handler/news/ —— 新闻解读数据与用户画像

围绕 recommender 新闻解读模块（`insight_news`/`insight_agg` 集合）与用户画像（`user_profiles` 集合）的数据准备脚本，数据源多为作者本机 `F:\work\report` 下的 JSON 报告。

| 文件 | 作用 |
|------|------|
| `scripts/data_handler/news/data_news.py` | 遍历 `F:\work\report` 下所有 JSON 新闻解读报告，逐条 `insert_one` 到 MongoDB `insight_news` 集合（另读入 `scripts/data_local/user.csv` 并 eval 其 NER/标签列，但未使用）；是新闻解读数据的入库脚本。 |
| `scripts/data_handler/news/sync_lancedb.py` | 将 MongoDB `insight_news` 全量同步到 LanceDB：content 作为向量文本、其余字段作 metadata、`_id` 作 doc_id，写入 `VectorStore(collection_name="insight_news")`，供新闻语义检索。 |
| `scripts/data_handler/news/save_data.py` | 把 MongoDB `insight_agg` 集合全部文档去掉 `_id` 后导出为 `mock/documents.json` 并回读校验，用于制作 mock 数据快照。 |
| `scripts/data_handler/news/mock_agg.py` | 将 `mock/documents.json`（脚本先加载 mock_articles_001~005.json 但随即被 documents.json 覆盖）逐条插入 MongoDB `insight_aggs` 集合，用于本地 mock 新闻聚合数据回灌。 |
| `scripts/data_handler/news/mock_sync_lancedb.py` | 从 MongoDB `insight_agg` 集合读取文档，取其 `data_align` 子文档，以 keywords 拼接串作为向量文本、article_id/title/language/publish_time 作 metadata，导入 `VectorStore(collection_name="insight_agg")`，即聚合新闻的向量索引 mock 同步。 |
| `scripts/data_handler/news/prompt_userprofiles.py` | 用户画像 Prompt 构建库：定义 30 余个画像标签字典 `USER_PROFILE_TAGS`（动量交易者、股息猎手、板块轮动等），`build_user_profile_prompt()` 基于用户 7 天浏览/点击/搜索/交易行为数据生成 system+user 双段 LLM Prompt（含 few-shot 与输出 schema），被 user_profiles.py 调用。 |
| `scripts/data_handler/news/user_profiles.py` | 用户画像生成主脚本：从 `F:\work\report` 加载新闻记录、随机抽 10 条模拟 `recent_news_browsing_7d` 浏览历史，调用 build_user_profile_prompt 生成 Prompt，经 `recommender.news_reader.llms.chat_once` 请求 LLM 并解析 JSON，以 user_id=admin123 存入 MongoDB `user_profiles` 集合，供推荐模块使用。 |

### scripts/data_handler/risk_advisor/ —— 组合顾问数据 mock 迁移

| 文件 | 作用 |
|------|------|
| `scripts/data_handler/risk_advisor/download_data.py` | 从本地 MongoDB `tradingagentscn` 库导出组合顾问（app/core/db/p_advisor.py）涉及的 11 个集合（qa_pair、market_fundamental_analysis_v1、p_advisor_dimensions、user_industry_distribution、p_advisor_risk_alerts、p_advisor_risk_report、p_advisor_result、p_advisor_faq、p_advisor_rebalance_plans、p_advisor_stress_report、p_advisor_portfolio_codes）为 `mock/mg_p_risk/<集合>.jsonl`，导出时剔除 `_id` 避免回灌冲突。 |
| `scripts/data_handler/risk_advisor/load_data.py` | download_data.py 的逆操作：从 `mock/mg_p_risk/*.jsonl` 逐行反序列化并 `insert_one` 回同名集合（`_id` 由 MongoDB 重新生成），用于在新环境快速搭建组合顾问演示数据。 |

## scripts/data_local/ —— 本地数据文件

| 文件 | 作用 |
|------|------|
| `scripts/data_local/stock_qa_5000.json` | 5000 条股票问答原始数据，每条含 `meta_data`（股票代码如 JPM/UNH）、`query`（中文问题）、`answer`（中文回答）；是 add_uuid_to_qa.py 的输入。 |
| `scripts/data_local/data_qa_5000.json` | 上述文件加 `uuid` 字段后的产物（add_uuid_to_qa.py 生成），是 import_qa_to_mongo.py 导入 `qa_pair` 集合的输入。 |
| `scripts/data_local/user.csv` | 约 10 万行的新闻多智能体分析结果表：每行含 uuid、content（新闻原文）及 IndustryAgent/MicroAgent/SentimentAgent/RiskAgent/EventAgent/MacroAgent/ValuationAgent/DividendAgent 各智能体输出和 data_ner/data_label/data_event/data_router/data_report 等结构化列；被 data_news.py 读入。 |

## scripts/mongodb_backup_20260114_202735/ —— MongoDB 备份快照

`export_mongo.py` 于 2026-01-14 20:27:35 生成的整库 JSON 备份，目录结构为 `tradingagents/<集合名>.json`，内容为 bson.json_util 扩展 JSON（`$oid`/`$date` 等），可用 `restore_mongo.py` 恢复。共 21 个集合文件，按用途分组：

- **股票行情与基础数据**：`stock_basic_info.json`（股票基础信息）、`stock_daily_quotes.json`（日线行情）、`market_quotes.json`（行情快照）、`stock_screening_view.json`（筛选视图）、`market_categories.json`（市场分类）、`quotes_ingestion_status.json`（行情摄取状态）、`sync_status.json`（同步状态）。
- **分析任务与报告**：`analysis_tasks.json`（分析任务记录）、`analysis_reports.json`（分析报告）。
- **用户与运营**：`users.json`（用户）、`user_tags.json`（用户标签）、`paper_accounts.json`（模拟账户）、`notifications.json`（通知）、`operation_logs.json`（操作日志）、`token_usage.json`（Token 用量）。
- **平台配置**：`llm_providers.json`（LLM 供应商）、`model_catalog.json`（模型目录）、`datasource_groupings.json`（数据源分组）、`platform_configs.json`（平台配置）、`system_configs.json`（系统配置）、`system.views.json`（MongoDB 系统视图定义）。

以上文件均位于 `scripts/mongodb_backup_20260114_202735/tradingagents/` 下。

---

## config/ —— ConfigManager 运行时配置

四个文件均由 `tradingagents/config/config_manager.py` 的 `ConfigManager.__init__` 绑定（`models_file`/`pricing_file`/`usage_file`/`settings_file`），数据模型见 `tradingagents/config/usage_models.py` 的 `ModelConfig`/`PricingConfig`/`UsageRecord`。

| 文件 | 作用 |
|------|------|
| `config/models.json` | LLM 模型配置数组：每项含 provider（dashscope/openai/google/deepseek）、model_name、api_key（文件中留空，实际从 .env 环境变量取）、base_url、max_tokens、temperature、enabled；当前仅启用 qwen-turbo 与 qwen-plus-latest。 |
| `config/pricing.json` | 模型计价表数组：每项含 provider、model_name、input_price_per_1k / output_price_per_1k（每千 Token 单价）与 currency（CNY/USD），覆盖通义千问、DeepSeek、GPT、Gemini 等，用于 Token 成本核算。 |
| `config/settings.json` | 全局运行参数对象：project_dir/results_dir/data_dir/data_cache_dir 路径、llm_provider 及 deep_think_llm/quick_think_llm（当前均为 dashscope qwen-plus）、backend_url、辩论/风险讨论轮数上限、max_recur_limit、online_tools/online_news/realtime_data 开关，驱动 TradingAgentsGraph 运行。 |
| `config/usage.json` | LLM 调用用量流水数组（运行时追加的数据文件而非静态配置）：每条含 timestamp、provider、model_name、input/output_tokens、cost、currency、session_id、analysis_type（如 stock_analysis），供用量统计服务汇总。 |

---

## 仓库根文件

| 文件 | 作用 |
|------|------|
| `README.md` | 仅一行标题 `# AI-Invest` 的占位 README，无实际内容；项目真正的说明文档是 AGENTS.md。 |
| `AGENTS.md` | 项目总指南（面向开发者与 AI 编码助手）：项目概述与功能、前后端技术栈（FastAPI+LangGraph+MongoDB/Redis、Vue3+Vite+Element Plus）、目录结构树、必需/可选环境变量表、前后端启动与部署步骤、代码与命名规范、MongoDB 主要集合说明、测试运行方式、生产安全检查清单及"添加新分析师"等开发指引。 |
| `requirements.txt` | Python 依赖锁定清单（约 280 项，绝大多数精确固定版本）：Web 层 fastapi/uvicorn/starlette、智能体层 langgraph/langchain 系列与各厂商 SDK（openai/anthropic/dashscope/google-genai）、数据源 akshare/tushare/baostock/yfinance/finnhub-python、存储 pymongo/motor/redis/lancedb、数据处理 pandas/numpy/openpyxl，以及 chainlit/streamlit/fastmcp 等辅助框架。 |
| `.env` | 全局环境变量文件（含敏感密钥，被 .gitignore 排除），由 `app.core.config`（Pydantic Settings）与 `ConfigManager._load_env_file`（override=False，进程环境变量优先）加载。配置类别包括：MongoDB/Redis 连接与连接池参数、JWT/CSRF 认证密钥与令牌有效期、各 LLM 供应商 API Key（DeepSeek/DashScope/OpenAI/Google/Anthropic/硅基流动/302.AI/OpenRouter/OneAPI/千帆等）、行情数据源凭证与开关（Tushare/FinnHub/Reddit）、Tushare/AKShare/BaoStock 统一同步调度（cron、批量、限速）、任务队列与并发/配额限制、行情摄取（QUOTES_*）、限流/上传/健康检查、日志格式与时区、缓存 TTL 等。本文档不摘录任何密钥值。 |
| `.gitignore` | Git 忽略规则（文件为 UTF-8/UTF-16 混合编码）：忽略虚拟环境与 Python 缓存、`.env*` 敏感配置、`config/*.json` 运行时配置（保留 *.json.example）、CSV/Excel 数据文件、results/logs/data 缓存目录、股票数据缓存、IDE 文件、测试覆盖率产物、内部规划文档（plan/、docs/contribution/ 等）、构建产物与压缩包、历史备份目录、前端自动生成文件（auto-imports.d.ts、components.d.ts）及若干临时/过时脚本；同时用 `!` 规则保留 frontend/src、public、package.json、tsconfig 等必需文件。 |
| `todo.md` | 开发笔记/待办草稿：开头记录问题"tradingagent 是和 app 怎么通信的"，其余为 MongoDB `stock_basic_info`、`stock_daily_quotes`、`stock_screening_view` 三个集合的示例文档（Extended JSON 格式），用作字段结构参考。 |