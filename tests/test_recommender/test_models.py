"""
数据模型测试

测试内容:
- StockRecommendation 数据类
- UserProfile 数据类  
- UserRecommendation 数据类
- 数据转换方法
"""

import unittest
from datetime import datetime

from recommender.models import (
    UserProfile,
    StockRecommendation,
    UserRecommendation,
    RiskLevel,
    InvestmentStyle,
    DailyRecommendationBatch,
)


class TestStockRecommendation(unittest.TestCase):
    """测试 StockRecommendation 数据类"""
    
    def test_basic_creation(self):
        """测试基本创建"""
        rec = StockRecommendation(
            symbol='000001',
            name='平安银行',
            industry='银行',
        )
        
        self.assertEqual(rec.symbol, '000001')
        self.assertEqual(rec.name, '平安银行')
        self.assertEqual(rec.industry, '银行')
        self.assertEqual(rec.recommendation, '持有')  # 默认值
        self.assertEqual(rec.risk_level, '中')  # 默认值
    
    def test_full_creation(self):
        """测试完整字段创建"""
        rec = StockRecommendation(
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
            reason_for_growth='业绩稳健增长',
            reason_for_dividend='股息率4.5%，连续10年分红',
            analysis_date='2024-03-01',
            version='1.0',
        )
        
        self.assertEqual(rec.pe, 5.5)
        self.assertEqual(rec.overall_score, 85)
        self.assertEqual(len(rec.suitable_for), 2)
        self.assertEqual(rec.reason, '低估值高股息，基本面稳健')
    
    def test_to_dict(self):
        """测试转字典方法"""
        rec = StockRecommendation(
            symbol='000001',
            name='平安银行',
            industry='银行',
            pe=5.5,
            overall_score=85,
            reason='推荐理由',
            reason_for_value='价值理由',
            suitable_for=['价值投资'],
        )
        
        result = rec.to_dict()
        
        self.assertIsInstance(result, dict)
        self.assertEqual(result['symbol'], '000001')
        self.assertEqual(result['pe'], 5.5)
        self.assertEqual(result['reason'], '推荐理由')
        self.assertEqual(result['reason_for_value'], '价值理由')
        self.assertIn('suitable_for', result)
        self.assertNotIn('_id', result)
    
    def test_optional_fields(self):
        """测试可选字段"""
        rec = StockRecommendation(
            symbol='000001',
            name='平安银行',
            industry='银行',
        )
        
        self.assertIsNone(rec.pe)
        self.assertIsNone(rec.pb)
        self.assertIsNone(rec.roe)
        self.assertIsNone(rec.dividend_yield)


class TestUserProfile(unittest.TestCase):
    """测试 UserProfile 数据类"""
    
    def test_basic_creation(self):
        """测试基本创建"""
        user = UserProfile(user_id='user_001')
        
        self.assertEqual(user.user_id, 'user_001')
        self.assertEqual(user.risk_level, '中')  # 默认值
        self.assertEqual(user.preferred_styles, [])
        self.assertEqual(user.preferred_industries, [])
    
    def test_full_creation(self):
        """测试完整字段创建"""
        user = UserProfile(
            user_id='user_001',
            risk_level='低',
            preferred_styles=['价值投资', '股息投资'],
            preferred_industries=['银行', '消费'],
            max_pe=20.0,
            min_dividend_yield=2.0,
        )
        
        self.assertEqual(user.user_id, 'user_001')
        self.assertEqual(user.risk_level, '低')
        self.assertEqual(len(user.preferred_styles), 2)
        self.assertEqual(user.max_pe, 20.0)
        self.assertEqual(user.min_dividend_yield, 2.0)
    
    def test_list_defaults(self):
        """测试列表字段默认值"""
        user1 = UserProfile(user_id='user_001')
        user2 = UserProfile(user_id='user_002')
        
        # 确保每个实例有自己的列表
        user1.preferred_styles.append('价值投资')
        self.assertEqual(len(user1.preferred_styles), 1)
        self.assertEqual(len(user2.preferred_styles), 0)


class TestUserRecommendation(unittest.TestCase):
    """测试 UserRecommendation 数据类"""
    
    def test_creation(self):
        """测试创建"""
        rec = UserRecommendation(
            symbol='000001',
            name='平安银行',
            industry='银行',
            score=85.5,
            reason='低估值高股息',
            risk_level='中',
            recommendation='买入',
            tags=['价值投资', '银行股'],
            match_reason='符合用户价值投资偏好',
        )
        
        self.assertEqual(rec.symbol, '000001')
        self.assertEqual(rec.score, 85.5)
        self.assertEqual(len(rec.tags), 2)
    
    def test_to_dict(self):
        """测试转字典方法"""
        rec = UserRecommendation(
            symbol='000001',
            name='平安银行',
            industry='银行',
            score=85.555,
            reason='推荐理由',
            risk_level='中',
            recommendation='买入',
        )
        
        result = rec.to_dict()
        
        self.assertEqual(result['score'], 85.6)  # 四舍五入到1位小数
        self.assertEqual(result['symbol'], '000001')


class TestEnums(unittest.TestCase):
    """测试枚举类型"""
    
    def test_risk_level(self):
        """测试风险等级枚举"""
        self.assertEqual(RiskLevel.LOW.value, '低')
        self.assertEqual(RiskLevel.MEDIUM.value, '中')
        self.assertEqual(RiskLevel.HIGH.value, '高')
    
    def test_investment_style(self):
        """测试投资风格枚举"""
        self.assertEqual(InvestmentStyle.VALUE.value, '价值投资')
        self.assertEqual(InvestmentStyle.GROWTH.value, '成长投资')
        self.assertEqual(InvestmentStyle.DIVIDEND.value, '股息投资')
        self.assertEqual(InvestmentStyle.MOMENTUM.value, '趋势投资')


class TestDailyRecommendationBatch(unittest.TestCase):
    """测试 DailyRecommendationBatch 数据类"""
    
    def test_creation(self):
        """测试创建"""
        batch = DailyRecommendationBatch(
            date='2024-03-01',
            total_stocks=100,
            recommendations=[],
        )
        
        self.assertEqual(batch.date, '2024-03-01')
        self.assertEqual(batch.total_stocks, 100)
        self.assertIsInstance(batch.generated_at, datetime)


if __name__ == '__main__':
    unittest.main()
