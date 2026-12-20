# Recommender 模块测试

## 测试结构

```
tests/test_recommender/
├── __init__.py              # 测试包初始化
├── conftest.py              # Pytest fixtures
├── README.md                # 本文件
├── test_stock_scanner.py    # 股票扫描器测试
├── test_models.py           # 数据模型测试
├── test_batch_generator.py  # 批处理生成器测试
├── test_recommendation_service.py  # 推荐服务测试
└── test_integration.py      # 集成测试
```

## 运行测试

### 运行所有测试

```bash
python -m pytest tests/test_recommender/ -v
```

### 运行特定测试文件

```bash
python -m pytest tests/test_recommender/test_models.py -v
```

### 运行特定测试类

```bash
python -m pytest tests/test_recommender/test_models.py::TestStockRecommendation -v
```

### 运行特定测试方法

```bash
python -m pytest tests/test_recommender/test_models.py::TestStockRecommendation::test_full_creation -v
```

### 生成覆盖率报告

```bash
# 安装 pytest-cov
pip install pytest-cov

# 生成覆盖率报告
python -m pytest tests/test_recommender/ --cov=recommender --cov-report=html

# 打开报告
start htmlcov/index.html  # Windows
open htmlcov/index.html   # Mac
```

## 测试内容

### test_stock_scanner.py
- `get_all_symbols()` - 获取所有股票代码
- `get_all_stocks()` - 获取股票详细信息
- `get_stock_count()` - 获取股票数量
- `get_market_distribution()` - 市场分布统计
- `get_industries()` - 行业统计
- `filter_stocks()` - 股票筛选
- `iterate_stocks()` - 分批遍历

### test_models.py
- `StockRecommendation` - 股票推荐数据类
- `UserProfile` - 用户画像数据类
- `UserRecommendation` - 用户推荐数据类
- `RiskLevel` - 风险等级枚举
- `InvestmentStyle` - 投资风格枚举

### test_batch_generator.py
- `build_batch_prompt()` - 提示词构建
- `extract_json_from_response()` - JSON提取
- `create_recommendation()` - 推荐对象创建
- `to_float()` - 数值转换
- `recommendations_to_docs()` - 对象转文档

### test_recommendation_service.py
- `_select_best_reason()` - 推荐理由选择
- `_match_user_preference()` - 用户偏好匹配
- `_assemble_recommendations()` - 结果组装
- `_get_daily_recommendations()` - 获取每日推荐

### test_integration.py
- 完整推荐流程测试
- 数据一致性测试
- 边界情况测试

## Fixtures

`conftest.py` 中提供的共享 fixtures:

- `sample_user` - 示例用户画像
- `sample_stock_recommendation` - 示例股票推荐
- `sample_user_recommendation` - 示例用户推荐
- `mock_mongodb` - 模拟 MongoDB 连接
- `sample_stock_list` - 示例股票列表
- `sample_llm_response` - 示例 LLM 响应

## 手动测试

需要真实数据库连接的手动测试:

```bash
python recommender/tests.py manual
```
