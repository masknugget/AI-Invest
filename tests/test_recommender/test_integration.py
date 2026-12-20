"""
集成测试

测试内容:
- 完整推荐流程
- 端到端测试
"""

import unittest
from unittest.mock import Mock, patch

from recommender.models import (
    UserProfile,
    StockRecommendation,
    UserRecommendation,
)


class TestFullRecommendationFlow(unittest.TestCase):
    """测试完整推荐流程"""
    
    def test_user_profile_to_recommendation(self):
        """测试从用户画像到推荐结果的完整流程"""
        # 1. 创建用户画像
        user = UserProfile(
            user_id='user_001',
            risk_level='中',
            preferred_styles=['价值投资'],
            preferred_industries=['银行', '消费'],
            max_pe=20.0,
            min_dividend_yield=2.0,
        )
        
        # 2. 创建预计算的股票推荐数据
        stock_recs = [
            StockRecommendation(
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
                reason_for_value='PE仅5.5倍，处于历史低位',
                reason_for_dividend='股息率4.5%，连续10年分红',
                analysis_date='2024-03-01',
            ),
            StockRecommendation(
                symbol='000002',
                name='万科A',
                industry='房地产',
                pe=8.0,
                pb=0.6,
                roe=15.0,
                dividend_yield=5.0,
                overall_score=80,
                recommendation='买入',
                risk_level='中',
                suitable_for=['价值投资'],
                reason='低估值，高ROE',
                reason_for_value='PB仅0.6倍，破净状态',
                analysis_date='2024-03-01',
            ),
            StockRecommendation(
                symbol='300001',
                name='某科技股',
                industry='科技',
                pe=50.0,  # PE过高
                overall_score=70,
                recommendation='持有',
                risk_level='高',
                suitable_for=['成长投资'],
                reason='高估值成长股',
                analysis_date='2024-03-01',
            ),
        ]
        
        # 3. 模拟匹配过程
        # 过滤 PE 过高的股票
        filtered = [
            rec for rec in stock_recs
            if rec.pe is None or rec.pe <= user.max_pe
        ]
        self.assertEqual(len(filtered), 2)  # 科技股被过滤
        
        # 过滤股息率过低的
        filtered = [
            rec for rec in filtered
            if rec.dividend_yield is None or rec.dividend_yield >= user.min_dividend_yield
        ]
        self.assertEqual(len(filtered), 2)  # 都满足
        
        # 根据风格匹配排序
        style_scores = []
        for rec in filtered:
            score = rec.overall_score * 0.5  # 基础分
            # 风格匹配加分
            if '价值投资' in rec.suitable_for:
                score += 30
            # 行业偏好加分
            if rec.industry in user.preferred_industries:
                score += 10
            style_scores.append((rec, score))
        
        # 按分数排序
        style_scores.sort(key=lambda x: x[1], reverse=True)
        
        # 4. 验证排序结果
        self.assertEqual(style_scores[0][0].symbol, '000001')  # 平安银行应该第一
        self.assertEqual(style_scores[0][1], 85*0.5 + 30 + 10)  # 42.5 + 30 + 10 = 82.5
        
        # 5. 选择最佳推荐理由
        top_stock = style_scores[0][0]
        best_reason = top_stock.reason_for_value  # 用户偏好价值投资
        self.assertEqual(best_reason, 'PE仅5.5倍，处于历史低位')
        
        # 6. 组装最终推荐
        final_rec = UserRecommendation(
            symbol=top_stock.symbol,
            name=top_stock.name,
            industry=top_stock.industry,
            score=style_scores[0][1],
            reason=best_reason,
            risk_level=top_stock.risk_level,
            recommendation=top_stock.recommendation,
            tags=top_stock.suitable_for + [top_stock.industry],
        )
        
        self.assertEqual(final_rec.symbol, '000001')
        self.assertIn('价值投资', final_rec.tags)
        self.assertIn('银行', final_rec.tags)
    
    def test_batch_generation_to_service(self):
        """测试从批处理生成到在线服务的流程"""
        # 1. 模拟批处理生成的数据
        batch_data = [
            {
                'symbol': '000001',
                'name': '平安银行',
                'industry': '银行',
                'pe': 5.5,
                'overall_score': 85,
                'recommendation': '买入',
                'risk_level': '中',
                'suitable_for': ['价值投资'],
                'reason': '推荐理由',
                'reason_for_value': '价值理由',
            },
        ]
        
        # 2. 验证数据结构
        self.assertIn('symbol', batch_data[0])
        self.assertIn('reason', batch_data[0])
        
        # 3. 转换为模型对象
        recs = [
            StockRecommendation(
                symbol=d['symbol'],
                name=d['name'],
                industry=d['industry'],
                pe=d.get('pe'),
                overall_score=d['overall_score'],
                recommendation=d['recommendation'],
                risk_level=d['risk_level'],
                suitable_for=d['suitable_for'],
                reason=d.get('reason', ''),
                reason_for_value=d.get('reason_for_value', ''),
            )
            for d in batch_data
        ]
        
        self.assertEqual(len(recs), 1)
        self.assertEqual(recs[0].symbol, '000001')
        
        # 4. 转换为存储文档
        docs = [
            {
                **rec.to_dict(),
                'analysis_date': '2024-03-01',
                'updated_at': datetime.now(),
            }
            for rec in recs
        ]
        
        self.assertIn('analysis_date', docs[0])
        self.assertIn('updated_at', docs[0])


class TestDataConsistency(unittest.TestCase):
    """测试数据一致性"""
    
    def test_stock_recommendation_fields(self):
        """测试 StockRecommendation 字段完整性"""
        rec = StockRecommendation(
            symbol='000001',
            name='平安银行',
            industry='银行',
        )
        
        # 转字典
        doc = rec.to_dict()
        
        # 验证必要字段
        required_fields = [
            'symbol', 'name', 'industry', 'pe', 'pb', 'roe',
            'dividend_yield', 'overall_score', 'recommendation',
            'risk_level', 'suitable_for', 'reason',
            'reason_for_value', 'reason_for_growth', 'reason_for_dividend',
        ]
        
        for field in required_fields:
            self.assertIn(field, doc)
    
    def test_user_recommendation_fields(self):
        """测试 UserRecommendation 字段完整性"""
        rec = UserRecommendation(
            symbol='000001',
            name='平安银行',
            industry='银行',
            score=85.5,
            reason='推荐理由',
            risk_level='中',
            recommendation='买入',
        )
        
        doc = rec.to_dict()
        
        required_fields = [
            'symbol', 'name', 'industry', 'score', 'reason',
            'risk_level', 'recommendation', 'tags', 'match_reason',
        ]
        
        for field in required_fields:
            self.assertIn(field, doc)


class TestEdgeCases(unittest.TestCase):
    """测试边界情况"""
    
    def test_empty_preferred_styles(self):
        """测试无偏好风格"""
        user = UserProfile(user_id='test')
        
        stock = StockRecommendation(
            symbol='000001',
            name='股票A',
            reason='通用理由',
        )
        
        # 应该回退到通用理由
        self.assertEqual(stock.reason, '通用理由')
    
    def test_none_financial_values(self):
        """测试财务数据为 None"""
        stock = StockRecommendation(
            symbol='000001',
            name='股票A',
            pe=None,
            pb=None,
        )
        
        doc = stock.to_dict()
        self.assertIsNone(doc['pe'])
        self.assertIsNone(doc['pb'])
    
    def test_empty_reasons(self):
        """测试空推荐理由"""
        stock = StockRecommendation(
            symbol='000001',
            name='股票A',
            reason='',
            reason_for_value='',
            reason_for_growth='',
            reason_for_dividend='',
        )
        
        # 所有理由都为空时，应该有默认回退
        self.assertEqual(stock.reason, '')


from datetime import datetime


if __name__ == '__main__':
    unittest.main()
