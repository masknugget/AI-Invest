# recommender/ — 推荐与智能分析模块

`recommender/` 是项目的推荐与智能分析核心包，包含四块相对独立的能力：

1. **股票推荐引擎**（根目录）：采用"离线批处理 + 在线匹配"架构。`batch_generator.py` 每天定时为全市场股票批量调用 LLM 生成评分/推荐等级/风险等级/适用风格/理由，存入 MongoDB `recommendations.daily_stock_recommendations`；`recommendation_service.py` 在线从预计算数据中按用户画像（风险承受力、偏好风格/行业、PE/股息率约束）匹配排序，毫秒级响应、不调 LLM。`engine.py` 另提供一个实时调 LLM 的简化推荐引擎 `SimpleRecommender`。
2. **news_reader/ 新闻解读多智能体**：财经新闻分析流水线。先做 NER/标签/事件三路结构化提取，再由 LLM 路由决定激活哪些分析 Agent（宏观/行业/微观/回购事件/估值/技术/情绪/股息/组合/风险等），各 Agent 本质是精心设计的专家 Prompt，最后由报告 Agent 综合成文并做结构化字段对齐。被 `app/services/mcp/tools/news_reader/` 与 MCP 服务复用。
3. **portfolio_advisor/ 投资组合顾问**：五维度诊断（抗回撤 MDD、资产分散度 ENB、持仓性价比夏普、收益稳定性年化波动率、风格均衡 HHI，各映射 0-100 分并加权得综合健康分/几何加权分）、LLM 核心风险提示、基于预计算单股五维得分的调入/调出再平衡搜索、历史极端行情/宏观情景/单一板块三类压力测试，以及面向前端 mock 格式的输出适配器。
4. **辅助模块**：`user_profile/` 基于浏览历史用 LLM 生成用户画像标签；`rank/` 构建新闻 LLM 重排序 Prompt；`stock_scanner.py` 批量遍历 MongoDB 股票数据；`retrieval/` 向量召回包入口。

以下按子目录列出全部文件。

## 根目录文件

| 文件 | 作用 |
|------|------|
| recommender/README.md | 推荐系统架构文档：离线批处理 + 在线匹配的设计图、快速开始、用户画像参数、匹配算法（overall_score 50% + 风格 30% + 风险 10% + 行业 10%）、定时任务与 MongoDB 存储说明。 |
| recommender/\_\_init\_\_.py | 包导出入口：汇总导出 models（UserProfile/StockRecommendation/RiskLevel 等）、离线批处理函数（run_daily_batch 等）、在线服务（RecommendationService/quick_recommend）与简化引擎（SimpleRecommender/recommend_for_user）。 |
| recommender/batch_generator.py | 离线批处理生成器（函数式风格）：按批（默认 10 只）构造 Prompt 调 LLM 生成每只股票的评分/推荐等级/风险/适用风格/分风格理由，解析 JSON 后写入 MongoDB；提供 run_daily_batch 每日入口与并发批处理。 |
| recommender/engine.py | 简化版实时推荐引擎 SimpleRecommender：本地按用户画像筛选候选（StockBrief），再调 LLM（DashScope embeddings 通道）评分，返回 Top-K Recommendation；附便捷函数 recommend_for_user。 |
| recommender/import_excel_to_lancedb.py | Excel/JSON 问答数据导入 LanceDB 向量库的脚本：读取 query/answer 列，去重、分批 embedding 写入指定集合（默认 stock_qa），支持 --clear/--dry-run/--test-query，用于 FAQ 语义搜索。 |
| recommender/models.py | 推荐系统数据模型：RiskLevel/InvestmentStyle 枚举，UserProfile（用户画像）、StockRecommendation（每日预计算推荐数据）、UserRecommendation（匹配后的用户推荐结果）等 dataclass。 |
| recommender/recommendation_service.py | 在线推荐服务 RecommendationService：从 MongoDB 预计算集合查询当日（或指定日期）推荐数据，按用户画像本地加权匹配排序返回，不调 LLM；附 quick_recommend 便捷函数。 |
| recommender/stock_scanner.py | 股票遍历查询模块：连接 MongoDB stock_db，提供 get_all_stocks/get_all_symbols/股票计数/市场与行业分布等函数，支持市场/行业筛选、分批与线程池并发查询，供批处理生成器取全市场股票。 |
| recommender/tests.py | Recommender 模块手动测试入口：`python recommender/tests.py manual` 连真实数据库验证 stock_scanner 等函数；文件头注明正式单测在 tests/test_recommender/ 下用 pytest 运行。 |

## logs/ — 运行日志

| 文件 | 作用 |
|------|------|
| recommender/logs/error.log | 运行错误日志（约 843B）：记录 MongoDB 连接失败等 ERROR 级事件，来自 tradingagents 日志体系。 |
| recommender/logs/tradingagents.log | 运行主日志（约 93KB）：ConfigManager 加载 .env、LLM 调用等 INFO 级流水，调试推荐/分析链路时查阅。 |

## news_reader/ — 新闻解读多智能体

### 根目录与入口

| 文件 | 作用 |
|------|------|
| recommender/news_reader/\_\_init\_\_.py | 空包标记。 |
| recommender/news_reader/llms.py | 新闻流水线 LLM 调用汇聚点：按环境变量优先级（NEWS_READER_API_KEY → DASHSCOPE → OPENAI）注入配置，默认百炼兼容端点；提供同步 chat_once 与异步 achat_once，含 30s 超时与指数退避重试；区分提取用小模型与分析用大模型。 |
| recommender/news_reader/graphs.py | 空文件，预留的图编排模块占位。 |
| recommender/news_reader/data_read.py | 开发调试脚本：从本地新浪财经新闻 CSV（GBK）读取最多 3000 条，对单条新闻手工串接 NER/标签/事件/路由/分析/报告各 Prompt 验证流水线。 |
| recommender/news_reader/dev.py | 开发调试脚本：与 data_read.py 类似读本地新闻 CSV，但批量循环调用 consumer.news.pipeline_news 并接 MongoDB，用于离线试跑整条流水线。 |
| recommender/news_reader/run.py | 批量跑批脚本：遍历本地新闻 CSV，逐条调用 pipeline_news 并把结果 JSON 落盘到本地 report 目录，支持断点续跑式计数。 |

### consumer/ — 流水线消费入口

| 文件 | 作用 |
|------|------|
| recommender/news_reader/consumer/\_\_init\_\_.py | 空包标记。 |
| recommender/news_reader/consumer/news.py | 新闻多智能体分析流水线核心：pipeline_news 同步一体式入口；另提供 MCP 拆分工具用的阶段级函数 extract_meta（NER/标签/事件三路并行提取）、route_meta（LLM 路由）、run_analyst/run_analysts（分析 Agent）、finalize（结构化对齐），被 app 侧 news_reader MCP 工具复用。 |
| recommender/news_reader/consumer/symbols.py | 个股策略流水线 pipeline_symbols：对给定股票并行跑技术面/基本面/高分红/52 周高低点四个 symbol 分析师 Prompt，再各自经 align_data 对齐成标准 JSON 返回。 |

### agents/ — Prompt 与编排

| 文件 | 作用 |
|------|------|
| recommender/news_reader/agents/\_\_init\_\_.py | 空包标记。 |
| recommender/news_reader/agents/decompose.py | 任务分解 Prompt 的未完成草稿：prompt_decompose 仅有背景/任务/输出格式骨架，尚未投入使用。 |
| recommender/news_reader/agents/report.py | 报告写作 Prompt：prompt_report 设定"资深财经主笔"角色，把各分析 Agent 素材综合成 Markdown 财经解读文章。 |

### agents/pipelines/ — 结构化提取与路由

| 文件 | 作用 |
|------|------|
| recommender/news_reader/agents/pipelines/\_\_init\_\_.py | 空包标记。 |
| recommender/news_reader/agents/pipelines/ner.py | NER Prompt：prompt_ner 定义金融实体 Taxonomy（公司/股票代码/行业/产业链/政策/经济指标/央行/事件/高管/数值等），从新闻识别并标准化实体。 |
| recommender/news_reader/agents/pipelines/labels.py | 分类标签 Prompt：prompt_labels 按 news_type（政策/数据/事件/财报/传闻等）、impact_level（宏观/行业/公司）等多维度给新闻打标签。 |
| recommender/news_reader/agents/pipelines/event.py | 事件结构化 Prompt：prompt_event 做关系抽取、影响范围推断、预期差判断、历史相似事件与关联持仓检测，输出严格 JSON Schema。 |
| recommender/news_reader/agents/pipelines/router.py | 路由决策 Prompt：prompt_router 列出可用分析 Agent 及内置路由规则（如 MACRO→MacroAgent、EVENT_REPO→EventAgent），由 LLM 决定激活哪些 Agent 及顺序。 |
| recommender/news_reader/agents/pipelines/self_validation.py | 反思验证 Prompt：prompt_self_validation 校验 NER/标签/事件/路由各层输出的实体一致性、分类一致性、逻辑一致性与完备性，输出验证报告 JSON。 |

### agents/analyst/ — 分析 Agent（专家 Prompt）

| 文件 | 作用 |
|------|------|
| recommender/news_reader/agents/analyst/\_\_init\_\_.py | 空包标记。 |
| recommender/news_reader/agents/analyst/factory.py | 分析 Agent 工厂：维护 Agent 名（MacroAgent/IndustryAgent/…/RiskAgent）到各 prompt 函数的映射，create_analyst(name) 取对应 Prompt，list_agent_names 列举全部可用 Agent。 |
| recommender/news_reader/agents/analyst/macro_analyst.py | 宏观分析 Prompt：prompt_macro 以宏观首席角色以 10 步框架（事实剥离、预期差、五部门/美林时钟传导到资产配置）一轮输出宏观深度报告。 |
| recommender/news_reader/agents/analyst/industry_analyst.py | 行业分析 Prompt：prompt_industry 以 A 股行业策略首席角色，按申万/中信行业坐标、景气度边际定价、产业链传导与政策-资金博弈输出行业配置与个股映射分析。 |
| recommender/news_reader/agents/analyst/micro_analyst.py | 微观分析 Prompt：prompt_micro 用"八步推演法"（事件解构→冲击定性→主体反应→产业传导→市场均衡→财务映射→资本定价）从新闻推导公司层面投资判断。 |
| recommender/news_reader/agents/analyst/repurchase_analyst.py | 回购事件分析 Prompt：prompt_repurchase 按 Why→How→What 框架定性剖析回购真实动机、执行诚意与战略意图（对应路由中的 EventAgent）。 |
| recommender/news_reader/agents/analyst/valuation_analyst.py | 估值分析 Prompt：prompt_valuation 以 CFA 估值分析师角色，把新闻事件分解为现金流/增长率/折现率/估值倍数冲击，输出估值重估判断。 |
| recommender/news_reader/agents/analyst/sentiment_analyst.py | 情绪与资金流向 Prompt：prompt_sentiment 判断新闻情绪极性与强度分级、传播动力学与发酵阶段、主力/北向/融资资金流向特征。 |
| recommender/news_reader/agents/analyst/risk_analyst.py | 风险预警 Prompt：prompt_risk 以 FRM"空头辩护人"角色识别政策/市场/信用/流动性/尾部风险因子，做概率×冲击矩阵与情景压力测试。 |
| recommender/news_reader/agents/analyst/portfolio_analyst.py | 组合分析 Prompt：prompt_portfolio 以量化投资分析师角色，基于 MPT/CAPM/Black-Litterman 对输入的投资组合做诊断与优化建议。 |
| recommender/news_reader/agents/analyst/price_fluctuation_analyst.py | 价格异动分析 Prompt：prompt_price_fluctuation 区分信息驱动与情绪/操纵驱动的异动，覆盖信披核查、估值锚定与合规风险（未注册进 factory 映射）。 |
| recommender/news_reader/agents/analyst/technical_analyst.py | 仅含"技术分析"docstring 的占位文件（22 字节）；实际技术面 Prompt 在 symbol/technical_analyst.py。 |
| recommender/news_reader/agents/analyst/topic_hot_analyst.py | 空文件，热点题材分析师占位，尚未实现。 |

### agents/analyst/symbol/ — 个股策略分析师

| 文件 | 作用 |
|------|------|
| recommender/news_reader/agents/analyst/symbol/\_\_init\_\_.py | 个股分析师子包入口：导出 prompt_technical/prompt_fundamental/prompt_high_dividend/prompt_highlow52 四个 Prompt，供 factory 与 consumer/symbols 使用。 |
| recommender/news_reader/agents/analyst/symbol/technical_analyst.py | 技术面 Prompt：prompt_technical 基于 K 线/成交量/技术指标，按道氏/波浪/缠论与量价原则输出交易决策建议（TechnicalAgent）。 |
| recommender/news_reader/agents/analyst/symbol/fundamental_analyst.py | 基本面 Prompt：prompt_fundamental 基于财务报表/公告，按价值/成长/GARP 三框架做全方位基本面分析（FundamentalAgent）。 |
| recommender/news_reader/agents/analyst/symbol/high_dividend_analyst.py | 高分红策略 Prompt：prompt_high_dividend 验证股息可持续性、识别"股息陷阱"，评估安全边际与预期收益（DividendAgent）。 |
| recommender/news_reader/agents/analyst/symbol/highlow52_analyst.py | 52 周高低点 Prompt：prompt_highlow52 基于 52-Week High/Low Effect 学术框架做行为金融+量化策略分析（TechnicalHLAgent）。 |

### agents/reporter/ — 报告结构化

| 文件 | 作用 |
|------|------|
| recommender/news_reader/agents/reporter/\_\_init\_\_.py | 空包标记。 |
| recommender/news_reader/agents/reporter/align_data.py | 数据对齐 Prompt：prompt_align_data 把综合报告、新闻原文、NER/标签/事件结果对齐成标准金融资讯 JSON（title/sub_title/summary/content/source 等字段），供入库与前端展示。 |

### utils/ — 工具

| 文件 | 作用 |
|------|------|
| recommender/news_reader/utils/\_\_init\_\_.py | 工具函数：gen_uuid 生成文章 ID；parse_json_from_llm 用 json_repair + LangChain JsonOutputParser 从 LLM 返回文本中稳健解析 JSON，被流水线与 user_profile 广泛使用。 |

## portfolio_advisor/ — 投资组合顾问

### 根目录文件

| 文件 | 作用 |
|------|------|
| recommender/portfolio_advisor/\_\_init\_\_.py | 空包标记。 |
| recommender/portfolio_advisor/analyst.py | LLM 风险分析与文案生成：build_risk_prompt/generate_risks/parse_risks 按权重与行业分布生成 2-3 条核心风险提示；build_rebalance_reason_prompt/reason_llm 生成调仓理由；prompt_comprehensive 生成综合诊断文案。 |
| recommender/portfolio_advisor/calcuate.py | 批量计算脚本：从 tradingagents.stock_daily_quotes 读 A 股日线，逐只调用 compute_stock_dimensions 算五维得分，写入 tradingagentscn.p_advisor_cal_dimensions（供 rebalance.loader 读取）。 |
| recommender/portfolio_advisor/data_read.py | 示例数据读取器：加载 data/ 下 df_1.parquet~df_5.parquet 为模块级 DataFrame，提供 load_all()，供 dimension 示例与 test 脚本使用（路径为开发机绝对路径）。 |
| recommender/portfolio_advisor/industry_distribution.py | 行业分布工具：merge_and_sum_decimal 用 Decimal 精度合并累加多个行业占比字典，避免浮点误差，用于组合行业分布地图。 |
| recommender/portfolio_advisor/one.py | 单股五维得分生成脚本：读 data/ 下 5 个 parquet，逐只算五维得分（含 code 与日期窗口）写入 stock_dimension_scores.jsonl，作为调仓候选池的预计算数据源。 |
| recommender/portfolio_advisor/qa.py | 投资常识 FAQ 数据：内置 21 条基金/股票/理财常见问答（q/anwser 列表），供组合顾问"常见问题"功能与 FAQ 向量库导入使用。 |
| recommender/portfolio_advisor/utils.py | 通用工具：save_jsonl/load_jsonl 读写 JSONL，build_portfolio 由行情数据构造组合输入，供 one.py 与示例脚本使用。 |

### docs/ — 设计文档与数据

| 文件 | 作用 |
|------|------|
| recommender/portfolio_advisor/docs/readme.md | 功能需求笔记：健康度评分/五维雷达图/风险提示/行业分布等功能优先级表、五维权重示例、各维度指标选型（MDD/ENB/夏普/波动率/HHI）及调仓建议 API 用法与约束说明。 |
| recommender/portfolio_advisor/docs/design.md | 调仓功能设计文档：五维诊断现状、调入/调出目标与约束（不破坏 compute_portfolio_dimensions、支持全量重算与启发式筛选、输出前后得分对比）、代码结构盘点。 |
| recommender/portfolio_advisor/docs/aaa.md | 简短流程草稿：给定 codes/weights → get_stock_data 取数 → 计算 → 存储的链路备忘。 |
| recommender/portfolio_advisor/docs/qa | FAQ 数据文件（JSON 数组，无扩展名）：与 qa.py 同源的 21 条投资常识问答，供导入向量库或前端展示。 |

### dimension/ — 五维诊断

| 文件 | 作用 |
|------|------|
| recommender/portfolio_advisor/dimension/\_\_init\_\_.py | 空包标记。 |
| recommender/portfolio_advisor/dimension/run.py | 组合五维诊断入口：定义各维度 dataclass 与 PortfolioDimensions，compute_portfolio_dimensions(dfs, weights) 汇总五维原始指标 + 0-100 评分 + 算术加权综合健康分，另提供几何加权综合分 compute_geometric_composite_score。 |
| recommender/portfolio_advisor/dimension/run_one.py | 单股五维诊断入口：compute_stock_dimensions(df) 复用 run.py 的组合维度函数（权重 [1.0]），风格均衡维度退化处理，供 calcuate.py/one.py 批量预计算。 |
| recommender/portfolio_advisor/dimension/drawdown_control.py | 抗回撤维度：calculate_portfolio_mdd 按权重合成组合净值计算最大回撤 MDD，normalize_mdd_to_score 映射为 0-100 得分。 |
| recommender/portfolio_advisor/dimension/portfolio_diversification.py | 资产分散度维度：基于权重的有效下注数 ENB（1/HHI）及 PCA 特征值版 ENB，compute_enb_from_dataframes + normalize_enb_to_score 打分；docstring 附各类分散度指标对照表。 |
| recommender/portfolio_advisor/dimension/position_efficiency.py | 持仓性价比维度：从 pctChg/close 提取日收益率，calculate_portfolio_sharpe_ratio 算组合夏普比率并 normalize_sharpe_to_score 打分。 |
| recommender/portfolio_advisor/dimension/return_stability.py | 收益稳定性维度：calculate_annualized_volatility 用协方差矩阵法 σ_p=√(wᵀΣw)×√252 算组合年化波动率，normalize_volatility_to_score 打分。 |
| recommender/portfolio_advisor/dimension/style_balance.py | 风格均衡维度：提取统一日期横截面，按估值指标分配价值/成长等风格桶，calculate_style_hhi 算风格赫芬达尔指数并 normalize_style_hhi_to_score 打分。 |

### rebalance/ — 再平衡（调入/调出）

| 文件 | 作用 |
|------|------|
| recommender/portfolio_advisor/rebalance/\_\_init\_\_.py | 调仓模块导出入口：汇总 suggest_rebalance/suggest_rebalance_by_scores、候选池加载、评分/权重策略与 RebalancePlan 等数据模型，docstring 说明各子模块分工。 |
| recommender/portfolio_advisor/rebalance/engine.py | 调仓引擎主入口：suggest_rebalance 做参数校验与模块编排（委托 search/scoring/weights/loader），基于预计算五维得分搜索，含搜索空间上限保护，不做多轮贪心迭代。 |
| recommender/portfolio_advisor/rebalance/types.py | 调仓数据模型：RebalanceAction（replace/add/remove/adjust_weight）、RebalancePlan（前后五维得分对比）、CandidatePool/StockCandidate/CurrentPortfolio 及 JSON 序列化辅助。 |
| recommender/portfolio_advisor/rebalance/loader.py | 候选池加载器：从 MongoDB p_advisor_cal_dimensions（app.core.db.get_all_cal_dimension）加载候选股票预计算五维得分构建 CandidatePool，保留 JSONL 加载兼容函数。 |
| recommender/portfolio_advisor/rebalance/scoring.py | 目标函数评分：OBJECTIVES 支持几何加权综合分/算术综合分/最低维度分/单维度提升，evaluate_portfolio_from_scores 由单股得分聚合出组合 PortfolioDimensions 并提取目标分。 |
| recommender/portfolio_advisor/rebalance/search.py | 组合搜索：在受限空间内枚举合法替换组合（itertools），按目标得分提升排序返回 Top-K RebalancePlan；search_rebalance_plans 与 by_scores 版现语义等价。 |
| recommender/portfolio_advisor/rebalance/plan_builder.py | 方案构造：build_replacement_portfolio 生成替换后新组合（codes/weights），make_actions 生成可解释的 RebalanceAction 列表。 |
| recommender/portfolio_advisor/rebalance/weights.py | 权重再分配策略：proportional（继承调出权重）/equal（等权）/fixed_new_weight（固定新权重）三种策略，replace_stock 与权重归一化。 |
| recommender/portfolio_advisor/rebalance/constraints.py | 约束校验：clamp_max_actions 把单次替换数截断到 [1, min(3, 组合标的数)]，另含组合重叠交易日数检查等。 |
| recommender/portfolio_advisor/rebalance/reason.py | 调仓理由 LLM 生成：reason_llm 对比调入/调出标的的五维得分，调 chat_once 输出 JSON 格式的替换理由。 |
| recommender/portfolio_advisor/rebalance/utils.py | 兼容入口：把 scoring/weights 中常用接口（OBJECTIVES/evaluate_portfolio/replace_stock 等）快捷重导出，实现已拆分到各子模块。 |

### stress_portfolio/ — 压力测试

| 文件 | 作用 |
|------|------|
| recommender/portfolio_advisor/stress_portfolio/\_\_init\_\_.py | 空包标记。 |
| recommender/portfolio_advisor/stress_portfolio/const.py | 情景常量与工厂：历史极端事件场景库（如 2021-2022 核心资产泡沫破裂）、板块 Beta 与行业映射、StressScenario dataclass 及预定义场景集合。 |
| recommender/portfolio_advisor/stress_portfolio/history_stress.py | 历史极端行情压力测试（FR-001）：纯函数计算单票历史区间最大回撤、组合加权损失（Σ权重×场景回撤）、批量多场景与净值/回撤序列模拟。 |
| recommender/portfolio_advisor/stress_portfolio/scenario_stress.py | 宏观情景压力测试：一个宏观事件（如美联储加息）同时对多个板块施加不同收益率冲击，compute_scenario_stress 按行业映射算组合损失。 |
| recommender/portfolio_advisor/stress_portfolio/sector_stress.py | 单一板块压力测试（FR-002）：板块回调幅度×Beta 得个股压力收益率，compute_sector_stress 加权求组合损失，纯函数无模块级 I/O。 |

### format_adapt/ — 前端格式适配

| 文件 | 作用 |
|------|------|
| recommender/portfolio_advisor/format_adapt/\_\_init\_\_.py | 空包标记。 |
| recommender/portfolio_advisor/format_adapt/format_advisor.py | 诊断结果适配器：format_dimensions/format_report/format_risk_alerts 把 PortfolioDimensions、综合报告与风险提示转换为与 mock/risk_diagnosis/*.json 对齐的前端 dict（含免责声明）。 |
| recommender/portfolio_advisor/format_adapt/format_dimensions.py | 兼容入口：format_dimensions 已迁移至 format_advisor.py，此处仅重导出。 |
| recommender/portfolio_advisor/format_adapt/format_report.py | 兼容入口：format_report 已迁移至 format_advisor.py，此处仅重导出。 |
| recommender/portfolio_advisor/format_adapt/format_risk_alerts.py | 兼容入口：format_risk_alerts 已迁移至 format_advisor.py，此处仅重导出。 |
| recommender/portfolio_advisor/format_adapt/format_rebalance.py | 调仓建议适配器：format_rebalance_action/format_rebalance_plans 把 RebalancePlan 转成前端友好 dict，可选调 LLM（reason_llm）生成调入/调出详细理由。 |
| recommender/portfolio_advisor/format_adapt/format_stress.py | 压力测试适配器：format_stress_reports/format_macro_reports/format_sector_reports/format_all_stress_reports 等把三类压测结果转成前端场景列表与报告结构，标记默认选中场景。 |

### examples/ — 使用示例

| 文件 | 作用 |
|------|------|
| recommender/portfolio_advisor/examples/\_\_init\_\_.py | 示例包标记，docstring 说明包含完整链路与各子模块独立示例。 |
| recommender/portfolio_advisor/examples/dimensions_example.py | 五维诊断独立示例：随机抽 5 只标的指定权重，调 compute_portfolio_dimensions 打印五维得分与综合分。 |
| recommender/portfolio_advisor/examples/full_pipeline.py | 完整链路示例：五维诊断 → LLM 核心风险提示（generate_risks/parse_risks）→ 候选池调仓搜索（suggest_rebalance）输出 Top-K 建议。 |
| recommender/portfolio_advisor/examples/rebalance_example.py | 调仓独立示例（增强版）：完全基于 stock_dimension_scores.jsonl 预计算得分，随机抽当前组合、加载候选池、搜索并打印 Top-K 调入/调出方案。 |
| recommender/portfolio_advisor/examples/p_codes.py | 组合持仓入库示例：构造 codes/names/weights/行业数据，调 app.core.db.p_advisor.save_portfolio_codes 保存用户组合持仓。 |
| recommender/portfolio_advisor/examples/page_1.py | 诊断页（第一页）端到端示例：五维诊断 + LLM 风险/综合文案，经 format_advisor 适配后 save_advisor_result 入库，模拟前端诊断页数据生成。 |
| recommender/portfolio_advisor/examples/page_2.py | 调仓/压测页（第二页）端到端示例：调仓方案 + 三类压力测试，经 format_rebalance/format_stress 适配后 save_rebalance_plans/save_stress_report 入库。 |

### test/ — 模块自测脚本（普通 Python 脚本，非 pytest）

| 文件 | 作用 |
|------|------|
| recommender/portfolio_advisor/test/t_compute_stress.py | 压力测试统一入口 compute_stress_test 的使用示例与基础校验（引用旧 research 包路径）。 |
| recommender/portfolio_advisor/test/t_drawdown_control.py | 用 data_read 的 5 个 parquet 校验 calculate_portfolio_mdd 与 normalize_mdd_to_score 的计算与打分。 |
| recommender/portfolio_advisor/test/t_portfolio_diversification.py | 校验权重版 ENB、compute_enb_from_dataframes 与 normalize_enb_to_score。 |
| recommender/portfolio_advisor/test/t_position_efficiency.py | 校验组合夏普比率计算与 normalize_sharpe_to_score 打分。 |
| recommender/portfolio_advisor/test/t_return_stability.py | 校验年化波动率计算与 normalize_volatility_to_score 打分。 |
| recommender/portfolio_advisor/test/t_style_balance.py | 校验风格 HHI 计算 calculate_style_hhi 与 normalize_style_hhi_to_score。 |
| recommender/portfolio_advisor/test/t_run.py | 组合五维诊断入口 compute_portfolio_dimensions 的整体冒烟测试（5 标的 + 权重）。 |
| recommender/portfolio_advisor/test/t_run_one.py | 单股五维诊断 compute_stock_dimensions 的冒烟测试（取 df_1 单资产）。 |
| recommender/portfolio_advisor/test/test_dimension/t_style_balance.py | 风格均衡边界测试：缺 peTTM/pbMRQ 等估值字段时 _compute_value_score 返回中性分、_assign_style_buckets 不报错。 |
| recommender/portfolio_advisor/test/test_rebalance/t_constraints.py | 调仓约束函数测试：max_actions 截断等（importlib 直接加载模块避开包依赖链）。 |
| recommender/portfolio_advisor/test/test_rebalance/t_engine.py | suggest_rebalance 引擎测试：参数校验、max_actions 截断、基于 JSONL 得分的优化流程。 |
| recommender/portfolio_advisor/test/test_rebalance/t_loader.py | 候选池加载器测试：加载函数行为与缺 code 数据的报错处理。 |
| recommender/portfolio_advisor/test/test_rebalance/t_plan_builder.py | 方案构造测试：build_replacement_portfolio 新组合生成与 make_actions 可解释动作。 |
| recommender/portfolio_advisor/test/test_rebalance/t_reason.py | reason_llm 测试：Prompt 构建、chat_once 调用与结果返回。 |
| recommender/portfolio_advisor/test/test_rebalance/t_rebalance.py | 调仓模块综合测试：replace_stock 权重归一、得分提升方向、min_improvement 过滤、缺 code 报错、各 objective 评分。 |
| recommender/portfolio_advisor/test/test_rebalance/t_scoring.py | 目标函数评分测试：extract_objective_score 与 evaluate_portfolio 在各目标下的正确性。 |
| recommender/portfolio_advisor/test/test_rebalance/t_search.py | 组合搜索测试：iter_replacement_candidates 枚举与 search_rebalance_plans 结果。 |
| recommender/portfolio_advisor/test/test_rebalance/t_search_by_scores.py | suggest_rebalance_by_scores 测试：不依赖 DataFrame 的搜索、参数校验、按 improvement 降序。 |
| recommender/portfolio_advisor/test/test_rebalance/t_weights.py | 权重策略测试：_normalize_weights/redistribute_weights/replace_stock。 |
| recommender/portfolio_advisor/test/test_stress/t_history_stress.py | 历史压力测试使用示例与简单校验。 |
| recommender/portfolio_advisor/test/test_stress/t_scenario_stress.py | 空文件，宏观情景压测测试占位，尚未实现。 |
| recommender/portfolio_advisor/test/test_stress/t_sector_stress.py | 板块压力测试使用示例与简单校验（mock openai 避开包依赖链）。 |

## rank/ — 新闻重排序

| 文件 | 作用 |
|------|------|
| recommender/rank/\_\_init\_\_.py | 空包标记。 |
| recommender/rank/insight_rank.py | 新闻 LLM 重排序 Prompt 构建：rank_news(user_profile, candidates, top_k) 把候选新闻（标题/分类/实体/情绪/深度标签/新鲜度）序列化进 Prompt，交由 LLM 按用户画像重排，返回 prompt 字符串。 |

## retrieval/ — 向量召回

| 文件 | 作用 |
|------|------|
| recommender/retrieval/\_\_init\_\_.py | 召回层包入口：声明导出基于 LanceDB 的函数式向量检索 API（retrieve/batch_retrieve/retrieve_for_stock/管道组合 compose/pipe 等）；其实现模块 vector_retrieval.py 当前不在仓库中，直接导入会失败。 |

## user_profile/ — 用户画像生成

| 文件 | 作用 |
|------|------|
| recommender/user_profile/\_\_init\_\_.py | 空包标记。 |
| recommender/user_profile/gen_user_profiles.py | 用户画像生成：内置 30 余个行为标签体系（交易风格/阅读习惯/知识水平/风险行为/内容偏好），gen_user_profile 拉取用户近 7 日新闻浏览记录构造 Prompt，调 LLM 推断标签后经 save_user_profile 存入 MongoDB，供推荐与新闻重排序使用。 |