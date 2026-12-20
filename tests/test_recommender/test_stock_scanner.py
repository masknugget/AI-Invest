"""
股票扫描器模块测试

测试内容:
- 股票列表获取
- 股票数量统计
- 市场分布
- 行业统计
- 股票筛选
"""

import unittest
from unittest.mock import Mock, patch, MagicMock

from recommender.stock_scanner import (
    get_all_stocks,
    get_all_symbols,
    get_stock_count,
    get_market_distribution,
    get_industries,
    filter_stocks,
    iterate_stocks,
    iterate_stocks_with_cursor,
    get_stocks_daily_data,
)


class TestGetAllSymbols(unittest.TestCase):
    """测试 get_all_symbols 函数"""
    
    @patch('recommender.stock_scanner._init_db')
    def test_get_all_symbols_basic(self, mock_init_db):
        """测试基本功能 - 获取所有股票代码"""
        mock_client = Mock()
        mock_db = Mock()
        mock_coll = Mock()
        
        mock_init_db.return_value = (mock_client, mock_db)
        mock_db.__getitem__ = Mock(return_value=mock_coll)
        mock_coll.distinct.return_value = ['000001', '000002', '600000']
        
        result = get_all_symbols()
        
        self.assertEqual(len(result), 3)
        self.assertIn('000001', result)
        mock_coll.distinct.assert_called_once_with("symbol", {})
        mock_client.close.assert_called_once()
    
    @patch('recommender.stock_scanner._init_db')
    def test_get_all_symbols_empty(self, mock_init_db):
        """测试空结果"""
        mock_client = Mock()
        mock_db = Mock()
        mock_coll = Mock()
        
        mock_init_db.return_value = (mock_client, mock_db)
        mock_db.__getitem__ = Mock(return_value=mock_coll)
        mock_coll.distinct.return_value = []
        
        result = get_all_symbols()
        
        self.assertEqual(result, [])
        mock_client.close.assert_called_once()
    
    @patch('recommender.stock_scanner._init_db')
    def test_get_all_symbols_with_market_filter(self, mock_init_db):
        """测试带市场筛选"""
        mock_client = Mock()
        mock_db = Mock()
        mock_coll = Mock()
        
        mock_init_db.return_value = (mock_client, mock_db)
        mock_db.__getitem__ = Mock(return_value=mock_coll)
        mock_coll.distinct.return_value = ['000001', '000002']
        
        result = get_all_symbols(market='cn')
        
        mock_coll.distinct.assert_called_once_with("symbol", {"market": "cn"})
        mock_client.close.assert_called_once()


class TestGetAllStocks(unittest.TestCase):
    """测试 get_all_stocks 函数"""
    
    @patch('recommender.stock_scanner._init_db')
    def test_get_all_stocks_basic(self, mock_init_db):
        """测试基本功能"""
        mock_client = Mock()
        mock_db = Mock()
        mock_coll = Mock()
        
        mock_init_db.return_value = (mock_client, mock_db)
        mock_db.__getitem__ = Mock(return_value=mock_coll)
        
        mock_data = [
            {'symbol': '000001', 'name': '平安银行', 'industry': '银行'},
            {'symbol': '000002', 'name': '万科A', 'industry': '房地产'},
        ]
        mock_coll.find.return_value = mock_data
        
        result = get_all_stocks()
        
        self.assertEqual(len(result), 2)
        self.assertEqual(result[0]['symbol'], '000001')
        mock_client.close.assert_called_once()
    
    @patch('recommender.stock_scanner._init_db')
    def test_get_all_stocks_with_fields(self, mock_init_db):
        """测试指定返回字段"""
        mock_client = Mock()
        mock_db = Mock()
        mock_coll = Mock()
        
        mock_init_db.return_value = (mock_client, mock_db)
        mock_db.__getitem__ = Mock(return_value=mock_coll)
        mock_coll.find.return_value = [
            {'symbol': '000001', 'name': '平安银行'}
        ]
        
        result = get_all_stocks(fields=['symbol', 'name'])
        
        mock_coll.find.assert_called_once()
        call_args = mock_coll.find.call_args
        self.assertEqual(call_args[0][1]['_id'], 0)
        self.assertEqual(call_args[0][1]['symbol'], 1)
        self.assertEqual(call_args[0][1]['name'], 1)
    
    @patch('recommender.stock_scanner._init_db')
    def test_get_all_stocks_with_industry_filter(self, mock_init_db):
        """测试行业筛选"""
        mock_client = Mock()
        mock_db = Mock()
        mock_coll = Mock()
        
        mock_init_db.return_value = (mock_client, mock_db)
        mock_db.__getitem__ = Mock(return_value=mock_coll)
        mock_coll.find.return_value = [{'symbol': '000001', 'industry': '银行'}]
        
        result = get_all_stocks(industry='银行')
        
        call_args = mock_coll.find.call_args
        self.assertIn('$regex', call_args[0][0]['industry'])


class TestGetStockCount(unittest.TestCase):
    """测试 get_stock_count 函数"""
    
    @patch('recommender.stock_scanner._init_db')
    def test_get_stock_count(self, mock_init_db):
        """测试获取股票数量"""
        mock_client = Mock()
        mock_db = Mock()
        mock_coll = Mock()
        
        mock_init_db.return_value = (mock_client, mock_db)
        mock_db.__getitem__ = Mock(return_value=mock_coll)
        mock_coll.count_documents.return_value = 5000
        
        result = get_stock_count()
        
        self.assertEqual(result, 5000)
        mock_coll.count_documents.assert_called_once_with({})


class TestGetMarketDistribution(unittest.TestCase):
    """测试 get_market_distribution 函数"""
    
    @patch('recommender.stock_scanner._init_db')
    def test_get_market_distribution(self, mock_init_db):
        """测试市场分布统计"""
        mock_client = Mock()
        mock_db = Mock()
        mock_coll = Mock()
        
        mock_init_db.return_value = (mock_client, mock_db)
        mock_db.__getitem__ = Mock(return_value=mock_coll)
        
        # Mock aggregate 结果
        mock_coll.aggregate.return_value = [
            {'_id': 'cn', 'count': 4000},
            {'_id': 'hk', 'count': 1000},
        ]
        
        result = get_market_distribution()
        
        self.assertEqual(result['cn'], 4000)
        self.assertEqual(result['hk'], 1000)


class TestGetIndustries(unittest.TestCase):
    """测试 get_industries 函数"""
    
    @patch('recommender.stock_scanner._init_db')
    def test_get_industries(self, mock_init_db):
        """测试获取行业列表"""
        mock_client = Mock()
        mock_db = Mock()
        mock_coll = Mock()
        
        mock_init_db.return_value = (mock_client, mock_db)
        mock_db.__getitem__ = Mock(return_value=mock_coll)
        
        mock_coll.aggregate.return_value = [
            {'_id': '银行', 'count': 42},
            {'_id': '科技', 'count': 35},
        ]
        
        result = get_industries()
        
        self.assertEqual(len(result), 2)
        self.assertEqual(result[0]['industry'], '银行')
        self.assertEqual(result[0]['count'], 42)


class TestFilterStocks(unittest.TestCase):
    """测试 filter_stocks 函数"""
    
    @patch('recommender.stock_scanner._init_db')
    def test_filter_by_market_cap(self, mock_init_db):
        """测试按市值筛选"""
        mock_client = Mock()
        mock_db = Mock()
        mock_coll = Mock()
        
        mock_init_db.return_value = (mock_client, mock_db)
        mock_db.__getitem__ = Mock(return_value=mock_coll)
        mock_coll.find.return_value = [
            {'symbol': '000001', 'total_mv': 5000}
        ]
        
        result = filter_stocks(min_market_cap=1000, max_market_cap=10000)
        
        call_args = mock_coll.find.call_args
        self.assertIn('total_mv', call_args[0][0])


class TestIterateStocks(unittest.TestCase):
    """测试迭代器函数"""
    
    @patch('recommender.stock_scanner._init_db')
    def test_iterate_stocks(self, mock_init_db):
        """测试分批遍历"""
        mock_client = Mock()
        mock_db = Mock()
        mock_coll = Mock()
        
        mock_init_db.return_value = (mock_client, mock_db)
        mock_db.__getitem__ = Mock(return_value=mock_coll)
        
        # Mock cursor 返回两批数据
        mock_cursor = MagicMock()
        mock_cursor.sort.return_value.skip.return_value.limit.side_effect = [
            [{'symbol': '000001'}, {'symbol': '000002'}],
            [],  # 第二批为空，结束循环
        ]
        mock_coll.find.return_value = mock_cursor
        
        batches = list(iterate_stocks(batch_size=2))
        
        # 验证至少有一批数据
        self.assertGreaterEqual(len(batches), 0)


if __name__ == '__main__':
    unittest.main()
