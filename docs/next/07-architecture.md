# AI-Invest 系统分层架构

> 依据实际代码梳理（`app/main.py` 路由挂载、`app/services/queue/queue_service.py`、`app/worker/`、`app/services/mcp/server_*.py`、`tradingagents/graph/`、`recommender/`），配套文件级说明见本目录 01–06 号文档。

## 一、分层总览

系统自底向上共 7 层，另有一条贯穿业务层的**异步执行旁路**（Worker + 调度器）。上层只依赖下层的抽象接口（数据访问函数、领域引擎类、服务单例），不反向依赖。

```mermaid
flowchart TB
    subgraph L7["⑦ 展示层 — frontend/ (Vue3 + Vite + Element Plus)"]
        UI["views: 分析/筛选/报告/队列/组合诊断/系统管理"]
        STORE["stores: auth / app / notifications (Pinia)"]
        APITS["api/*.ts: Axios 封装 + WebSocket 客户端"]
    end

    subgraph L6["⑥ 接入层 — app/routers + middleware + MCP"]
        MW["middleware: CORS / RequestID(trace) / 操作日志 / 限流<br/>JWT 鉴权: auth_db.get_current_user"]
        REST["REST /api/*: auth·analysis·chatbot·config·search·<br/>recommendation·ai_insights·portfolio·notifications·health"]
        WS["WebSocket /api/ws: 实时通知与任务进度推送"]
        MCPS["MCP 服务 (FastMCP):<br/>/mcp 挂载 server_chat (chat/股票信息/分析)<br/>独立进程: server_news_reader · server_portfolio_advisor · server_tools"]
    end

    subgraph L5["⑤ 业务服务层 — app/services/"]
        ANALYSIS["analysis: 任务编排/状态机/用量统计"]
        QUEUE["queue: Redis 任务队列·优先级·并发配额·进度跟踪"]
        CHATBOT["chatbot: 意图识别→工具调用→LLM 直答"]
        BIZS["recommendation · news_analysis · portfolio_advisor ·<br/>search(向量/BM25) · auth · config · logging · notifications"]
    end

    subgraph SIDE["异步执行旁路 — app/worker/ + APScheduler"]
        WORKER["analysis_worker: 消费队列执行分析<br/>batch_recommendation_worker: 每日 02:00 批量推荐"]
        SCHED["AsyncIOScheduler: 定时批处理/数据同步"]
    end

    subgraph L4["④ 领域能力层（智能核心）"]
        TA["tradingagents/: LangGraph 多智能体<br/>分析师→多空辩论→交易员→风控辩论→风险经理<br/>+ 反思记忆 (LanceDB)"]
        REC["recommender/: 推荐引擎 engine + stock_scanner<br/>news_reader 新闻解读智能体流水线<br/>portfolio_advisor 五维诊断/再平衡/压力测试<br/>user_profile 画像 · rank 洞察排序"]
    end

    subgraph L3["③ 数据访问与集成层"]
        DBACC["app/core/db/*: 按集合拆分的 pymongo DAO<br/>tradingagents/db: 缓存/文档存取"]
        FETCH["dataflows/interface + data_source_manager:<br/>多数据源切换/降级 · services/fetch: MDS 行情/新闻"]
        LLMAD["llm_adapters: DashScope/OpenAI/Google/内部网关<br/>统一 Chat 接口 + embedding"]
        SEARCH["searcher: VectorStore(LanceDB) + BM25Store"]
    end

    subgraph L2["② 数据存储层"]
        MONGO[("MongoDB<br/>stock_basic_info·stock_daily_quotes·analysis_tasks·<br/>insight_news/agg·p_advisor_*·users·usage_records")]
        REDIS[("Redis<br/>缓存·任务队列·PubSub 进度·分布式锁")]
        LANCE[("LanceDB<br/>股票/新闻向量索引·BM25·智能体记忆")]
        FILES[("本地文件<br/>config/*.json·results/ 报告·logs/")]
    end

    subgraph L1["① 外部资源层"]
        LLMS["LLM 供应商: DashScope·DeepSeek·OpenAI·<br/>Google·Anthropic·聚合渠道(302.AI/OpenRouter)"]
        DS["行情数据源: Tushare·AKShare·BaoStock·<br/>yfinance·FinnHub"]
        MDS["MDS 内部服务: 行情/快讯/财报"]
    end

    UI --> APITS --> REST
    APITS -.-> WS
    STORE --> APITS
    REST --> MW
    MCPS --> CHATBOT
    MCPS --> REC
    MW --> ANALYSIS & CHATBOT & BIZS
    ANALYSIS --> QUEUE
    QUEUE <--> REDIS
    WORKER --> QUEUE
    SCHED --> WORKER
    WORKER --> ANALYSIS
    ANALYSIS --> TA
    BIZS --> REC
    CHATBOT --> TA
    CHATBOT --> BIZS
    TA --> LLMAD & FETCH & SEARCH & DBACC
    REC --> LLMAD & SEARCH & DBACC
    BIZS --> DBACC & SEARCH
    DBACC --> MONGO
    FETCH --> DS & MDS
    LLMAD --> LLMS
    SEARCH --> LANCE
    TA --> FILES
    WS -.-> REDIS
```

## 二、各层职责与关键模块

| 层 | 职责 | 关键模块 | 对上提供的抽象 |
|---|---|---|---|
| ① 外部资源层 | 系统边界之外的事实来源：LLM 推理、市场行情/新闻/财报 | Tushare/AKShare/BaoStock API、各 LLM 厂商 API、MDS 内部网关 | 原始 HTTP/SDK 接口 |
| ② 数据存储层 | 持久化与高速状态：业务文档、缓存、队列、向量索引 | MongoDB（主库）、Redis（缓存/队列/PubSub）、LanceDB（向量+BM25）、本地 JSON/报告 | 集合、键空间、索引表 |
| ③ 数据访问与集成层 | 屏蔽外部差异：多数据源切换降级、LLM 厂商适配、按集合拆分的 DAO | `tradingagents/dataflows/interface.py`、`llm_adapters/`、`app/core/db/*`、`app/services/fetch/`、`searcher/` | `get_stock_data()` 等统一取数函数、统一 Chat/Embedding 接口、DAO 函数 |
| ④ 领域能力层 | 核心智能：多智能体股票分析、新闻解读、组合诊断、个性化推荐 | `tradingagents/graph/trading_graph.py`（LangGraph 编排）、`recommender/engine.py`、`news_reader/`、`portfolio_advisor/` | `TradingAgentsGraph.propagate()`、推荐/诊断引擎类 |
| ⑤ 业务服务层 | 用例编排：任务生命周期、并发配额、意图路由、用量计费、通知 | `app/services/analysis/`、`queue/`、`chatbot/`、`recommendation/`、`portfolio_advisor/`、`logging/` | 服务单例（`get_queue_service()` 等） |
| ⑥ 接入层 | 协议与安全：REST/WebSocket/MCP 三种入口，JWT 鉴权、trace、限流、审计 | `app/routers/*`（13 组路由）、`middleware/*`、`services/mcp/server_*.py` | HTTP JSON、WS 消息、MCP tool |
| ⑦ 展示层 | 人机交互：分析发起、报告阅读、队列监控、系统配置 | `frontend/src/views/*`（36 页面）、`api/*.ts`、Pinia stores | — |
| 异步旁路 | 削峰与定时：分析任务出队执行、每日批量推荐 | `app/worker/analysis_worker.py`、`batch_recommendation_worker.py`、APScheduler | Redis 队列协议（enqueue/dequeue/ack + visibility timeout） |

### MCP 服务清单（接入层的第三种协议）

| 服务 | 部署方式 | 暴露的工具 | 背后依赖 |
|---|---|---|---|
| `server_chat.py` | `app.mount("/mcp", mcp_app)` 随主应用 | `chat`、`get_stock_info`、`analyze_stock`、`greet` | chatbot 服务 → 领域层 |
| `server_news_reader.py` | 独立 FastMCP 进程 | `extract_news_meta`、`route_news_analysts`、各分析师工具、`finalize_news_analysis`、`search_news_insights`、`analyze_news` | `recommender/news_reader` |
| `server_portfolio_advisor.py` | 独立 FastMCP 进程 | `portfolio_diagnosis`、`single_stock_diagnosis`、`portfolio_risk_alerts`、`portfolio_rebalance_suggestion`、`portfolio_stress_test`、`portfolio_full_report` 等 | `recommender/portfolio_advisor` + `core/db/p_advisor` |
| `server_tools.py` | 独立工具服务 | `get_stock_info`、`analyze_stock`、`get_breaking_news`、MDS 行情/快讯/财报 | services/fetch、analysis |

MCP 与 REST 是**平级入口**，复用同一业务/领域层，外部 Agent（如 IDE 助手、其他 LLM 应用）可不经前端直接调用系统能力。

## 三、核心链路：单股分析任务

```mermaid
sequenceDiagram
    participant FE as 前端 SingleAnalysis
    participant API as routers/analysis (JWT)
    participant Q as QueueService (Redis)
    participant W as analysis_worker
    participant TA as TradingAgentsGraph
    participant DB as MongoDB
    participant WS as WebSocket 通知

    FE->>API: POST /api/analysis (symbol, 参数)
    API->>Q: enqueue_task (优先级/并发配额检查)
    Q-->>API: task_id (状态 pending)
    API-->>FE: 返回 task_id
    W->>Q: dequeue_task (visibility timeout)
    W->>TA: propagate(symbol, date)
    TA->>TA: 分析师→辩论→交易员→风控 (多次 LLM 调用)
    TA->>DB: 写 analysis_tasks / 报告 / token_usage
    W->>Q: ack_task + PubSub 进度
    Q-->>WS: task_progress:{task_id}
    WS-->>FE: 实时进度/完成推送
    FE->>API: GET 报告详情
```

要点：API 进程**不做重计算**，只入队；LLM 长耗时全部在 Worker 侧，队列带 visibility timeout 与过期清理，Worker 崩溃任务可回收。

## 四、领域层内部：LangGraph 智能体流水线

```mermaid
flowchart LR
    subgraph ANALYSTS["分析师团队（可选组合）"]
        M["市场<br/>(china_market)"]
        S["社媒情绪"]
        N["新闻"]
        F["基本面"]
    end
    subgraph RESEARCH["研究员辩论"]
        BULL["多头研究员"] <--> BEAR["空头研究员"]
    end
    RM["研究经理<br/>research_manager"]
    TRADER["交易员<br/>trader"]
    subgraph RISK["风控辩论"]
        AGG["激进"] <--> CON["保守"]
        NEU["中立"]
    end
    RKM["风险经理<br/>risk_manager<br/>最终决策"]
    MEM[("反思记忆<br/>LanceDB")]

    ANALYSTS --> RESEARCH --> RM --> TRADER --> RISK --> RKM
    RKM --> MEM
    MEM -.历史经验回注.-> RESEARCH & RISK
```

辩论轮数、分析师组合、深/浅思考模型均由 `config/settings.json` + `config/models.json` 驱动（`graph/setup.py` 按配置建图，`conditional_logic.py` 控制轮次收敛）。

## 五、架构师视角：可扩展性设计与风险

### 已具备的扩展点

| 扩展场景 | 扩展方式 | 无需改动 |
|---|---|---|
| 新增分析师 | `agents/analysts/` 加节点 → `graph/setup.py` 注册 → `conditional_logic.py` 配路径 | 队列、API、前端协议 |
| 新增数据源 | `dataflows/` 加取数函数并实现统一接口 → `constants/data_sources.py` 登记 → 前端数据源选择器 | 领域层调用代码 |
| 新增 LLM 供应商 | `llm_adapters/` 加适配器 + `config/models.json` 增条目（配置驱动，含计价 `pricing.json`） | 智能体提示词与图 |
| 新增 MCP 工具 | 对应 `server_*.py` `mcp.add_tool(fn)`，函数复用既有服务 | REST 层 |
| 分析吞吐扩容 | 多起 `analysis_worker` 进程，Redis 队列天然支持多消费者（dequeue 原子 + visibility timeout） | 单例服务代码 |
| 新推荐策略 | `recommender/news_reader/agents/analyst/factory.py` 注册新分析师；组合诊断加 `dimension/` 维度模块 | 路由与格式化层 |

### 结构性风险（建议治理顺序）

1. **双数据访问层并存**：`core/db/document.py`（旧单体，自带 HSBC TLS 连接）与拆分后的 `core/db/*` 功能重复，且连接目标不一致（本地 `tradingagentscn` vs 主库）——同一系统两条 DB 通路，事务/一致性边界模糊。建议收敛到 `core/db/*` 单通路。
2. **Worker 新旧并存**：`app/worker.py`（引用已删除的 `web/`）被 `app/worker/` 包遮蔽；`analysis_worker.py` 仍用迁移前扁平 import（`app.services.queue_service`）。命名冲突是隐性故障源，应删除旧脚本、修正 import。
3. **断链模块**：`mcp/tools/mds_stock_data.py` 为空但 `server_tools.py` 导入其三函数（该服务启动即失败）；`routers/logs.py`、`reports.py` 未注册且依赖已删除的鉴权函数。
4. **密钥硬编码**：`chatbot/dev.py`、`llm_direct_call.py` 内嵌 DashScope Key，破坏"配置只走 .env/config"的约定，需移入环境变量并轮换。
5. **同步/异步混用**：路由层 Motor 异步，DAO 层 pymongo 同步，在 async 路径中调用同步 DAO 会阻塞事件循环；高并发下建议 DAO 异步化或放入线程池。
6. **配置三处来源**：`core/unified_config.py` 整合根 `config/`、`tradingagents/config/`、`data/config/`，另有 `app/config/settings.json` 历史副本无引用——应删除副本，明确单一配置权威。

### 整体性评价

- **联系性**：三种入口（REST/WS/MCP）收敛到同一服务层，领域层（tradingagents/recommender）不感知传输协议，边界清晰；数据流单向（外部源→存储→DAO→领域→服务→接入）。
- **薄弱连接**：chatbot 旧工具仍直连旧 `document.py`，绕过服务层，是分层穿透点。
- **演进方向**：若推荐/组合顾问负载增长，`recommender/` 已是独立包且有自己的 MCP 入口，可低成本拆为独立服务，与主 API 通过 MongoDB/Redis 共享状态——当前单体 + Worker 旁路的形态对现阶段规模是合理的保守选择。
