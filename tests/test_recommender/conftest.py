"""
Pytest 配置文件

提供共享的 fixtures 和配置
"""

import pytest
from unittest.mock import Mock

from recommender.models import (
    UserProfile,
    StockRecommendation,
    UserRecommendation,
)


@pytest.fixture
def sample_user():
    """示例用户画像"""
    return UserProfile(
        user_id='test_user_001',
        risk_level='中',
        preferred_styles=['价值投资', '股息投资'],
        preferred_industries=['银行', '消费'],
        max_pe=20.0,
        min_dividend_yield=2.0,
    )


@pytest.fixture
def sample_stock_recommendation():
    """示例股票推荐"""
    return StockRecommendation(
        symbol='000001',
        name='平安银行',
        industry='银行',
        pe=5.5,
        pb=0.8,
        roe=12.0,
        dividend_yield=4.5,
        overall_score=85,
        recommendation='买入',
        risk_level='中',
        suitable_for=['价值投资', '股息投资'],
        reason='低估值高股息，基本面稳健',
        reason_for_value='PE仅5.5倍，估值处于历史低位',
        reason_for_growth='业绩稳健增长，ROE达12%',
        reason_for_dividend='股息率4.5%，连续10年分红',
        analysis_date='2024-03-01',
    )


@pytest.fixture
def sample_user_recommendation():
    """示例用户推荐"""
    return UserRecommendation(
        symbol='000001',
        name='平安银行',
        industry='银行',
        score=85.5,
        reason='PE仅5.5倍，估值处于历史低位',
        risk_level='中',
        recommendation='买入',
        tags=['价值投资', '银行', '中风险'],
        match_reason='符合用户价值投资偏好',
    )


@pytest.fixture
def mock_mongodb():
    """模拟 MongoDB 连接"""
    mock_client = Mock()
    mock_db = Mock()
    mock_collection = Mock()
    
    mock_client.__getitem__ = Mock(return_value=mock_db)
    mock_db.__getitem__ = Mock(return_value=mock_collection)
    
    return {
        'client': mock_client,
        'db': mock_db,
        'collection': mock_collection,
    }


@pytest.fixture
def sample_stock_list():
    """示例股票列表"""
    return [
        {
            'symbol': '000001',
            'name': '平安银行',
            'industry': '银行',
            'pe_ttm': 5.5,
            'pb': 0.8,
            'roe': 12.0,
            'dv_ttm': 4.5,
        },
        {
            'symbol': '000002',
            'name': '万科A',
            'industry': '房地产',
            'pe_ttm': 8.0,
            'pb': 0.6,
            'roe': 15.0,
            'dv_ttm': 5.0,
        },
        {
            'symbol': '600000',
            'name': '浦发银行',
            'industry': '银行',
            'pe_ttm': 4.5,
            'pb': 0.5,
            'roe': 10.0,
            'dv_ttm': 5.5,
        },
    ]


@pytest.fixture
def sample_llm_response():
    """示例 LLM 响应"""
    return '''```json
{
    "results": [
        {
            "symbol": "000001",
            "overall_score": 85,
            "recommendation": "买入",
            "risk_level": "中",
            "suitable_for": ["价值投资", "股息投资"],
            "reason": "低估值高股息，基本面稳健，适合中长期持有",
            "reason_for_value": "PE仅5.5倍，估值处于历史低位",
            "reason_for_growth": "业绩稳健增长，ROE达12%",
            "reason_for_dividend": "股息率4.5%，连续10年分红"
        },
        {
            "symbol": "000002",
            "overall_score": 80,
            "recommendation": "买入",
            "risk_level": "中",
            "suitable_for": ["价值投资"],
            "reason": "低估值，高ROE，行业龙头地位稳固",
            "reason_for_value": "PB仅0.6倍，破净状态",
            "reason_for_growth": "ROE达15%，行业领先",
            "reason_for_dividend": "股息率5%，回报稳定"
        }
    ]
}
```'''
