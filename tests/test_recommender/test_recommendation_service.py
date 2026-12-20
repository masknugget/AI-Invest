"""
推荐服务测试

测试内容:
- 用户偏好匹配
- 推荐理由选择
- 推荐结果组装
- 统计数据获取
"""

import unittest
from unittest.mock import Mock, patch, MagicMock

from recommender.recommendation_service import (
    RecommendationService,
    quick_recommend,
)
from recommender.models import (
    UserProfile,
    StockRecommendation,
    UserRecommendation,
    RiskLevel,
)


class TestSelectBestReason(unittest.TestCase):
    """测试推荐理由选择"""
    
    @patch('recommender.recommendation_service.MongoClient')
    def setUp(self, mock_mongo):
        """测试前准备"""
        self.mock_client = Mock()
        self.mock_db = Mock()
        self.mock_collection = Mock()
        
        mock_mongo.return_value = self.mock_client
        self.mock_client.__getitem__ = Mock(return_value=self.mock_db)
        self.mock_db.__getitem__ = Mock(return_value=self.mock_collection)
        
        self.service = RecommendationService()
    
    def test_select_with_value_style(self):
        """测试价值投资风格"""
        stock = StockRecommendation(
            symbol='000001',
            name='平安银行',
            reason='通用理由',
            reason_for_value='价值投资理由',
            reason_for_growth='成长投资理由',
            reason_for_dividend='股息投资理由',
        )
        user = UserProfile(user_id='test', preferred_styles=['价值投资'])
        
        reason = self.service._select_best_reason(stock, user)
        
        self.assertEqual(reason, '价值投资理由')
    
    def test_select_with_dividend_style(self):
        """测试股息投资风格"""
        stock = StockRecommendation(
            symbol='000001',
            name='平安银行',
            reason='通用理由',
            reason_for_value='价值投资理由',
            reason_for_dividend='股息投资理由',
        )
        user = UserProfile(user_id='test', preferred_styles=['股息投资'])
        
        reason = self.service._select_best_reason(stock, user)
        
        self.assertEqual(reason, '股息投资理由')
    
    def test_select_with_growth_style(self):
        """测试成长投资风格"""
        stock = StockRecommendation(
            symbol='000001',
            name='平安银行',
            reason_for_growth='成长投资理由',
        )
        user = UserProfile(user_id='test', preferred_styles=['成长投资'])
        
        reason = self.service._select_best_reason(stock, user)
        
        self.assertEqual(reason, '成长投资理由')
    
    def test_fallback_to_general_reason(self):
        """测试回退到通用理由"""
        stock = StockRecommendation(
            symbol='000001',
            name='平安银行',
            reason='通用推荐理由',
        )
        user = UserProfile(user_id='test')  # 无偏好
        
        reason = self.service._select_best_reason(stock, user)
        
        self.assertEqual(reason, '通用推荐理由')
    
    def test_fallback_to_first_available(self):
        """测试回退到第一个可用的特定理由"""
        stock = StockRecommendation(
            symbol='000001',
            name='平安银行',
            reason_for_value='',
            reason_for_growth='成长理由',
            reason_for_dividend='',
        )
        user = UserProfile(user_id='test', preferred_styles=['不存在的风格'])
        
        reason = self.service._select_best_reason(stock, user)
        
        self.assertEqual(reason, '成长理由')
    
    def test_default_reason(self):
        """测试默认理由"""
        stock = StockRecommendation(
            symbol='000001',
            name='平安银行',
        )
        user = UserProfile(user_id='test')
        
        reason = self.service._select_best_reason(stock, user)
        
        self.assertEqual(reason, '综合评分优秀，值得关注')


class TestMatchUserPreference(unittest.TestCase):
    """测试用户偏好匹配"""
    
    @patch('recommender.recommendation_service.MongoClient')
    def setUp(self, mock_mongo):
        self.mock_client = Mock()
        self.mock_db = Mock()
        self.mock_collection = Mock()
        
        mock_mongo.return_value = self.mock_client
        self.mock_client.__getitem__ = Mock(return_value=self.mock_db)
        self.mock_db.__getitem__ = Mock(return_value=self.mock_collection)
        
        self.service = RecommendationService()
    
    def test_style_match(self):
        """测试风格匹配加分"""
        candidates = [
            StockRecommendation(
                symbol='000001',
                name='股票A',
                overall_score=80,
                suitable_for=['价值投资'],
                risk_level='中',
            ),
        ]
        user = UserProfile(
            user_id='test',
            preferred_styles=['价值投资'],
        )
        
        matched = self.service._match_user_preference(candidates, user)
        
        self.assertEqual(len(matched), 1)
        # 基础分 80*0.5=40 + 风格匹配 30 = 70
        self.assertGreater(matched[0][1], 40)
    
    def test_style_mismatch_penalty(self):
        """测试风格不匹配扣分"""
        candidates = [
            StockRecommendation(
                symbol='000001',
                name='股票A',
                overall_score=80,
                suitable_for=['成长投资'],  # 不匹配用户偏好
                risk_level='中',
            ),
        ]
        user = UserProfile(
            user_id='test',
            preferred_styles=['价值投资'],
        )
        
        matched = self.service._match_user_preference(candidates, user)
        
        # 基础分 80*0.5=40 - 不匹配扣分 10 = 30
        self.assertEqual(matched[0][1], 30)
    
    def test_risk_level_match(self):
        """测试风险等级匹配"""
        candidates = [
            StockRecommendation(
                symbol='000001',
                name='股票A',
                overall_score=80,
                suitable_for=[],
                risk_level='低',
            ),
        ]
        user = UserProfile(
            user_id='test',
            risk_level='低',
        )
        
        matched = self.service._match_user_preference(candidates, user)
        
        # 低风险股票匹配低承受力用户，应该加分
        self.assertGreater(matched[0][1], 40)
    
    def test_risk_level_too_high(self):
        """测试风险过高过滤"""
        candidates = [
            StockRecommendation(
                symbol='000001',
                name='股票A',
                overall_score=80,
                suitable_for=[],
                risk_level='高',
            ),
        ]
        user = UserProfile(
            user_id='test',
            risk_level='低',  # 低风险承受力
        )
        
        matched = self.service._match_user_preference(candidates, user)
        
        # 高风险股票对于低风险用户应该被过滤或严重扣分
        self.assertEqual(len(matched), 0)  # 被过滤了
    
    def test_industry_preference(self):
        """测试行业偏好"""
        candidates = [
            StockRecommendation(
                symbol='000001',
                name='股票A',
                industry='银行',
                overall_score=80,
                suitable_for=[],
                risk_level='中',
            ),
        ]
        user = UserProfile(
            user_id='test',
            preferred_industries=['银行'],
        )
        
        matched = self.service._match_user_preference(candidates, user)
        
        # 匹配偏好行业应该加分
        self.assertIn('银行', matched[0][2])  # 匹配原因包含行业
    
    def test_pe_filter(self):
        """测试PE过滤"""
        candidates = [
            StockRecommendation(
                symbol='000001',
                name='股票A',
                pe=25,
                overall_score=80,
                suitable_for=[],
                risk_level='中',
            ),
        ]
        user = UserProfile(
            user_id='test',
            max_pe=20,  # PE上限20
        )
        
        matched = self.service._match_user_preference(candidates, user)
        
        # PE 25 > 20，应该被过滤
        self.assertEqual(len(matched), 0)
    
    def test_dividend_filter(self):
        """测试股息率过滤"""
        candidates = [
            StockRecommendation(
                symbol='000001',
                name='股票A',
                dividend_yield=1.5,
                overall_score=80,
                suitable_for=[],
                risk_level='中',
            ),
        ]
        user = UserProfile(
            user_id='test',
            min_dividend_yield=2.0,  # 最低股息率2%
        )
        
        matched = self.service._match_user_preference(candidates, user)
        
        # 股息率 1.5% < 2%，应该被过滤
        self.assertEqual(len(matched), 0)


class TestAssembleRecommendations(unittest.TestCase):
    """测试推荐结果组装"""
    
    @patch('recommender.recommendation_service.MongoClient')
    def setUp(self, mock_mongo):
        self.mock_client = Mock()
        self.mock_db = Mock()
        self.mock_collection = Mock()
        
        mock_mongo.return_value = self.mock_client
        self.mock_client.__getitem__ = Mock(return_value=self.mock_db)
        self.mock_db.__getitem__ = Mock(return_value=self.mock_collection)
        
        self.service = RecommendationService()
    
    def test_basic_assemble(self):
        """测试基本组装"""
        matched = [
            (
                StockRecommendation(
                    symbol='000001',
                    name='平安银行',
                    industry='银行',
                    suitable_for=['价值投资'],
                    risk_level='中',
                    recommendation='买入',
                    reason='推荐理由',
                ),
                85.0,  # 匹配分数
                '匹配原因',
            ),
        ]
        user = UserProfile(user_id='test')
        
        result = self.service._assemble_recommendations(matched, user, top_k=5)
        
        self.assertEqual(len(result), 1)
        self.assertIsInstance(result[0], UserRecommendation)
        self.assertEqual(result[0].symbol, '000001')
        self.assertEqual(result[0].score, 85.0)
    
    def test_tag_generation(self):
        """测试标签生成"""
        matched = [
            (
                StockRecommendation(
                    symbol='000001',
                    name='股票A',
                    industry='银行',
                    suitable_for=['价值投资', '股息投资'],
                    risk_level='低',
                ),
                80.0,
                '',
            ),
        ]
        user = UserProfile(user_id='test')
        
        result = self.service._assemble_recommendations(matched, user, top_k=5)
        
        tags = result[0].tags
        self.assertIn('银行', tags)
        self.assertIn('低风险', tags)
        self.assertIn('价值投资', tags)
    
    def test_top_k_limit(self):
        """测试 top_k 限制"""
        matched = [
            (StockRecommendation(symbol=f'00000{i}', name=f'股票{i}'), 100-i, '')
            for i in range(1, 11)  # 10只股票
        ]
        user = UserProfile(user_id='test')
        
        result = self.service._assemble_recommendations(matched, user, top_k=5)
        
        self.assertEqual(len(result), 5)


class TestGetDailyRecommendations(unittest.TestCase):
    """测试获取每日推荐数据"""
    
    @patch('recommender.recommendation_service.MongoClient')
    def test_get_recommendations(self, mock_mongo):
        """测试获取推荐数据"""
        mock_client = Mock()
        mock_db = Mock()
        mock_coll = Mock()
        
        mock_mongo.return_value = mock_client
        mock_client.__getitem__ = Mock(return_value=mock_db)
        mock_db.__getitem__ = Mock(return_value=mock_coll)
        
        mock_coll.find.return_value.sort.return_value = [
            {
                'symbol': '000001',
                'name': '平安银行',
                'overall_score': 85,
                'recommendation': '买入',
                'risk_level': '中',
                'suitable_for': ['价值投资'],
                'reason': '推荐理由',
                'reason_for_value': '价值理由',
            },
        ]
        
        service = RecommendationService()
        result = service._get_daily_recommendations('2024-03-01')
        
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0].symbol, '000001')
        self.assertEqual(result[0].reason, '推荐理由')


class TestStats(unittest.TestCase):
    """测试统计功能"""
    
    @patch('recommender.recommendation_service.MongoClient')
    def test_get_stats(self, mock_mongo):
        """测试获取统计信息"""
        mock_client = Mock()
        mock_db = Mock()
        mock_coll = Mock()
        
        mock_mongo.return_value = mock_client
        mock_client.__getitem__ = Mock(return_value=mock_db)
        mock_db.__getitem__ = Mock(return_value=mock_coll)
        
        mock_coll.count_documents.return_value = 100
        mock_coll.aggregate.side_effect = [
            [{'_id': '买入', 'count': 50}, {'_id': '持有', 'count': 50}],
            [{'_id': '低', 'count': 30}, {'_id': '中', 'count': 70}],
        ]
        
        service = RecommendationService()
        result = service.get_stats('2024-03-01')
        
        self.assertEqual(result['total_stocks'], 100)
        self.assertIn('买入', result['recommendation_distribution'])


class TestQuickRecommend(unittest.TestCase):
    """测试快速推荐便捷函数"""
    
    @patch('recommender.recommendation_service.RecommendationService')
    def test_quick_recommend(self, mock_service_class):
        """测试快速推荐"""
        mock_service = Mock()
        mock_service_class.return_value = mock_service
        mock_service.recommend.return_value = [
            UserRecommendation(
                symbol='000001',
                name='平安银行',
                industry='银行',
                score=85,
                reason='推荐理由',
                risk_level='中',
                recommendation='买入',
            ),
        ]
        
        result = quick_recommend(
            user_id='user_001',
            risk_level='中',
            preferred_styles=['价值投资'],
            top_k=5,
        )
        
        self.assertEqual(len(result), 1)
        mock_service.recommend.assert_called_once()


if __name__ == '__main__':
    unittest.main()
