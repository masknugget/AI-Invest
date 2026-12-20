# AI-Invest (TradingAgents-CN) 项目结构与文件说明

本目录（`docs/next/`）包含项目全部主要目录及每个文件的作用说明，按区域拆分为以下文档：

| 文档 | 覆盖范围 |
|---|---|
| [01-app.md](01-app.md) | `app/` — FastAPI 后端（路由、服务、模型、中间件、Worker） |
| [02-tradingagents.md](02-tradingagents.md) | `tradingagents/` — LangGraph 多智能体分析核心 |
| [03-frontend.md](03-frontend.md) | `frontend/` — Vue 3 + TypeScript 前端 |
| [04-recommender.md](04-recommender.md) | `recommender/` — 推荐引擎、新闻解读智能体、组合顾问 |
| [05-scripts-config.md](05-scripts-config.md) | `scripts/`、`config/` 及仓库根文件 |
| [06-tests-mock.md](06-tests-mock.md) | `tests/` 测试用例、`mock/` 模拟数据 |
| [07-architecture.md](07-architecture.md) | 系统分层架构图：7 层职责、MCP 服务、核心链路、扩展点与风险 |
| [08-architecture-grid.md](08-architecture-grid.md) | 网格化分层架构图（功能抽象视图）+ 能力→实现映射表 |

## 主要目录一览

```
AI-Invest/
├── app/              # FastAPI 后端应用：API 路由、业务服务、MongoDB/Redis 基础设施、队列 Worker
├── tradingagents/    # 多智能体核心：分析师→研究员辩论→交易员→风控辩论→最终决策（LangGraph 编排）
├── frontend/         # Vue 3 + Vite + Element Plus 前端：分析、筛选、报告、队列、系统管理等页面
├── recommender/      # 独立推荐/顾问模块：股票推荐引擎、news_reader 新闻解读、portfolio_advisor 组合诊断与再平衡
├── config/           # 运行时 JSON 配置：模型目录、定价、系统设置、用量统计
├── scripts/          # 运维/数据脚本：Mongo 导入导出与备份恢复、向量/BM25 索引初始化、数据同步
├── tests/            # pytest 测试：API、连接、核心组件、日志服务、推荐模块、MCP 工具
├── mock/             # 前端/接口联调用模拟数据（文章、组合诊断、再平衡、风险报告等 JSON/JSONL）
├── docs/             # 项目文档（本说明位于 docs/next/）
├── logs/             # 运行日志输出目录
├── .env              # 环境变量：数据库/Redis 连接、JWT/CSRF 密钥、各 LLM 与数据源 API Key
├── requirements.txt  # Python 依赖清单
├── AGENTS.md         # 项目开发指南（架构、规范、启动方式）
└── todo.md           # 待办事项记录
```

## 系统数据流（简化）

1. **数据层**：`scripts/` 与同步服务从 Tushare/AKShare/BaoStock 等数据源拉取行情、新闻，写入 MongoDB（`stock_basic_info`、`stock_daily_quotes` 等集合）与 Redis 缓存。
2. **分析层**：用户经前端（`frontend/`）或 API（`app/routers/analysis.py`）发起分析 → 队列服务（`app/services/queue/`）调度 → Worker（`app/worker/`）调用 `tradingagents/` 的 LangGraph 工作流，多个 LLM 智能体协作产出分析报告，结果落库并推送通知（WebSocket）。
3. **推荐/顾问层**：`recommender/` 基于新闻解读（news_reader）与用户画像生成个性化推荐；portfolio_advisor 对持仓做五维度诊断、再平衡建议与压力测试，经 `app/routers/portfolio_advisor.py`、`app/services/mcp/` 暴露给前端与聊天机器人。
4. **交互层**：聊天机器人（`app/services/chatbot/`）通过意图识别 + MCP 工具调用上述能力，支持自然语言查询。

## 阅读建议

- 想了解后端 API 全貌：先看 `01-app.md` 的 routers 与 services 部分。
- 想理解智能体如何协作：看 `02-tradingagents.md` 的 graph 与 agents 部分。
- 想做前端开发：看 `03-frontend.md` 的 api/views/stores 部分。
- 想扩展推荐或组合顾问：看 `04-recommender.md`。
