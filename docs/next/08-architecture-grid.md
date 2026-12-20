# AI-Invest 网格化分层架构图

> 对系统功能的抽象视图：图中只出现能力名称，不出现代码模块；能力与实现的对应关系见文末映射表。自顶向下：离用户越近越靠上，离数据越近越靠下；异步执行作为横切支撑带贯穿应用服务层之下。

```mermaid
block-beta
    columns 6
    block:L1:6
        columns 6
        label1["展现层"]:1
        Web["分析工作台<br/>(单股/批量/任务队列)"]:1
        Report["报告与洞察中心"]:1
        Portfolio["组合顾问界面<br/>(诊断/调仓/压测)"]:1
        Chat["对话式助手"]:1
        Console["管理控制台<br/>(筛选/配置/系统)"]:1
    end
    block:L2:6
        columns 6
        label2["接入层"]:1
        REST["REST API"]:1
        WS["WebSocket 推送"]:1
        MCP["MCP 工具服务<br/>(对话/新闻/组合/数据)"]:1
        Auth["认证与鉴权<br/>(JWT)"]:1
        Guard["流量治理<br/>(限流/审计/链路追踪)"]:1
    end
    block:L3:6
        columns 4
        label3["应用服务层"]:1
        block:Task["分析任务编排"]:1
            columns 1
            T1["任务队列与优先级"]
            T2["并发配额控制"]
            T3["进度跟踪与状态机"]
        end
        block:Biz["业务服务"]:1
            columns 2
            B1["智能问答<br/>(意图识别/工具调用)"]
            B2["个性化推荐"]
            B3["新闻洞察服务"]
            B4["组合顾问服务"]
        end
        block:Gov["平台治理"]:1
            columns 1
            G1["统一配置中心"]
            G2["用量计量计费"]
            G3["通知中心 / 日志平台"]
        end
    end
    block:L4:6
        columns 6
        label4["异步执行"]:1
        W1["分析任务消费者<br/>(可水平扩容)"]:1
        W2["定时批量推荐"]:1
        W3["行情数据同步调度"]:1
        W4["进度事件广播"]:1
        W5["超时回收与重试"]:1
    end
    block:L5:6
        columns 3
        label5["智能能力层"]:1
        block:Agents["多智能体股票分析"]:1
            columns 2
            A1["分析师团队<br/>(市场/新闻/基本面/情绪)"]
            A2["多空研究员辩论"]
            A3["交易决策"]
            A4["风控辩论与终审"]
        end
        block:Cap["推荐与顾问能力"]:1
            columns 2
            C1["新闻解读流水线"]
            C2["组合五维诊断"]
            C3["再平衡优化"]
            C4["压力测试与风险预警"]
            C5["推荐引擎"]
            C6["用户画像与排序"]
        end
    end
    block:L6:6
        columns 6
        label6["数据访问与集成层"]:1
        D1["统一行情接入<br/>(多源切换/降级)"]:1
        D2["LLM 统一适配<br/>(多厂商/能力分级)"]:1
        D3["文档数据访问"]:1
        D4["向量语义检索"]:1
        D5["关键词检索 / 反思记忆"]:1
    end
    block:L7:6
        columns 5
        label7["数据存储层"]:1
        Mongo[("文档主库<br/>(行情/任务/洞察/画像)")]:1
        Redis[("缓存与队列<br/>(状态/进度/锁)")]:1
        Lance[("向量索引库")]:1
        Files[("配置与报告文件")]:1
    end
    block:L8:6
        columns 4
        label8["外部资源层"]:1
        LLM["LLM 服务<br/>(通义/DeepSeek/OpenAI/Gemini/聚合渠道)"]:1
        Quote["公开行情数据源<br/>(Tushare/AKShare/BaoStock/yfinance/FinnHub)"]:1
        MDS["内部数据服务<br/>(行情/快讯/财报)"]:1
    end
```

## 分层要点

- **展现层 → 接入层**：三种协议入口（REST / WebSocket / MCP）平级，外部智能体可经 MCP 直接使用系统能力而不经过前端。
- **应用服务层**只做用例编排与安全治理，不做重计算；长耗时分析全部下沉到**异步执行带**，队列带可见性超时，消费者可多进程扩容。
- **智能能力层**是系统的差异化核心：一条多智能体分析流水线（分析→辩论→决策→风控终审）+ 一组推荐/顾问能力（新闻解读、诊断、调仓、压测），全部配置驱动（分析师组合、辩论轮数、模型选择）。
- **数据访问与集成层**屏蔽外部差异：行情多源降级、LLM 多厂商适配、检索双通道（向量+关键词），上层不感知具体供应商。
- **数据层**三库分工：文档主库存事实、缓存队列存状态、向量库存语义；外部资源层是唯一的事实与推理来源。

## 能力 → 实现映射（图中不体现，供开发对照）

| 图中能力 | 实现位置 |
|---|---|
| 展现层各工作台/控制台 | `frontend/src/views/*`、`api/*.ts`、Pinia stores |
| REST / WebSocket / 鉴权 / 流量治理 | `app/routers/*`、`app/middleware/*`、`routers/auth_db.py` |
| MCP 工具服务 | `app/services/mcp/server_chat.py`（挂 `/mcp`）、`server_news_reader.py`、`server_portfolio_advisor.py`、`server_tools.py` |
| 分析任务编排 | `app/services/analysis/`、`app/services/queue/`（QueueService、进度跟踪） |
| 智能问答 / 推荐 / 洞察 / 组合顾问服务 | `app/services/chatbot/`、`recommendation/`、`news_analysis/`、`portfolio_advisor/` |
| 平台治理 | `core/unified_config.py`、`services/analysis/usage_statistics_service.py`、`notifications_service.py`、`services/logging/` |
| 异步执行带 | `app/worker/analysis_worker.py`、`batch_recommendation_worker.py`、APScheduler（`app/main.py`）、Redis PubSub |
| 多智能体股票分析 | `tradingagents/graph/`（setup/conditional_logic/trading_graph）、`agents/*` |
| 新闻解读 / 诊断 / 调仓 / 压测 / 推荐 / 画像 | `recommender/news_reader/`、`portfolio_advisor/`（dimension/rebalance/stress_portfolio）、`engine.py`、`user_profile/`、`rank/` |
| 统一行情接入 / LLM 适配 | `tradingagents/dataflows/interface.py`、`llm_adapters/`、`app/services/fetch/` |
| 文档访问 / 检索 / 反思记忆 | `app/core/db/*`、`tradingagents/searcher/`、`agents/utils/memory.py` |
| 三库与文件 | MongoDB、Redis、LanceDB、根 `config/*.json` 与 `app/results/` |
| 外部资源 | 各 LLM 厂商 API、行情数据源 SDK、MDS 内部网关 |

> 详细的模块级架构图与链路时序见 [07-architecture.md](07-architecture.md)；逐文件说明见 01–06 号文档。
