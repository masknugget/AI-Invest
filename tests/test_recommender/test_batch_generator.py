"""
批处理生成器测试

测试内容:
- 提示词构建
- LLM响应解析
- 推荐对象创建
- 数据保存
"""

import unittest
from unittest.mock import Mock, patch, MagicMock
from datetime import datetime

from recommender.batch_generator import (
    build_batch_prompt,
    extract_json_from_response,
    create_recommendation,
    to_float,
    recommendations_to_docs,
    init_mongodb,
    init_embeddings,
    save_batch_to_mongodb,
    save_to_mongodb,
    get_stocks_by_symbols,
)
from recommender.models import StockRecommendation


class TestBuildBatchPrompt(unittest.TestCase):
    """测试提示词构建"""
    
    def test_basic_prompt(self):
        """测试基本提示词构建"""
        stocks = [
            {
                'symbol': '000001',
                'name': '平安银行',
                'industry': '银行',
                'pe_ttm': 5.5,
                'pb': 0.8,
                'roe': 12.0,
                'dv_ttm': 4.5
            },
        ]
        
        prompt = build_batch_prompt(stocks)
        
        # 验证包含关键信息
        self.assertIn('平安银行', prompt)
        self.assertIn('000001', prompt)
        self.assertIn('PE:5.5', prompt)
        self.assertIn('JSON格式', prompt)
        self.assertIn('reason', prompt)  # 通用推荐理由
    
    def test_multiple_stocks(self):
        """测试多只股票提示词"""
        stocks = [
            {'symbol': '000001', 'name': '股票A', 'industry': '银行', 'pe_ttm': 5.5, 'pb': 0.8, 'roe': 12.0, 'dv_ttm': 4.5},
            {'symbol': '000002', 'name': '股票B', 'industry': '地产', 'pe_ttm': 8.0, 'pb': 0.6, 'roe': 15.0, 'dv_ttm': 5.0},
        ]
        
        prompt = build_batch_prompt(stocks)
        
        self.assertIn('股票A', prompt)
        self.assertIn('股票B', prompt)
        # 验证包含序号
        self.assertIn('1.', prompt)
        self.assertIn('2.', prompt)
    
    def test_missing_fields(self):
        """测试缺失字段处理"""
        stocks = [
            {'symbol': '000001', 'name': '股票A'},  # 缺少其他字段
        ]
        
        prompt = build_batch_prompt(stocks)
        
        # 应该显示 N/A 而不是报错
        self.assertIn('N/A', prompt)


class TestExtractJsonFromResponse(unittest.TestCase):
    """测试 JSON 提取"""
    
    def test_extract_from_markdown_json(self):
        """测试从 markdown json 代码块提取"""
        response = '''```json
{"results": [{"symbol": "000001", "overall_score": 85}]}
```'''
        
        result = extract_json_from_response(response)
        
        self.assertEqual(
            result.strip(),
            '{"results": [{"symbol": "000001", "overall_score": 85}]}'
        )
    
    def test_extract_from_markdown_generic(self):
        """测试从普通 markdown 代码块提取"""
        response = '''```
{"results": [{"symbol": "000001"}]}
```'''
        
        result = extract_json_from_response(response)
        
        self.assertEqual(
            result.strip(),
            '{"results": [{"symbol": "000001"}]}'
        )
    
    def test_extract_without_code_block(self):
        """测试无代码块时原样返回"""
        response = '{"results": [{"symbol": "000001"}]}'
        
        result = extract_json_from_response(response)
        
        self.assertEqual(result, response)
    
    def test_extract_with_extra_text(self):
        """测试带额外文本的情况"""
        response = '''这里是一些说明文字
```json
{"results": [{"symbol": "000001"}]}
```
更多说明文字'''
        
        result = extract_json_from_response(response)
        
        self.assertEqual(
            result.strip(),
            '{"results": [{"symbol": "000001"}]}'
        )


class TestCreateRecommendation(unittest.TestCase):
    """测试创建推荐对象"""
    
    def test_full_data(self):
        """测试完整数据"""
        item = {
            'symbol': '000001',
            'overall_score': 85,
            'recommendation': '买入',
            'risk_level': '中',
            'suitable_for': ['价值投资', '股息投资'],
            'reason': '低估值高股息，适合中长期持有',
            'reason_for_value': 'PE仅5.5倍，估值处于历史低位',
            'reason_for_growth': '业绩稳健增长',
            'reason_for_dividend': '股息率4.5%，连续10年分红',
        }
        stock = {
            'symbol': '000001',
            'name': '平安银行',
            'industry': '银行',
            'pe_ttm': 5.5,
            'pb': 0.8,
            'roe': 12.0,
            'dv_ttm': 4.5,
        }
        
        result = create_recommendation(item, stock, '2024-03-01')
        
        self.assertIsInstance(result, StockRecommendation)
        self.assertEqual(result.symbol, '000001')
        self.assertEqual(result.name, '平安银行')
        self.assertEqual(result.overall_score, 85.0)
        self.assertEqual(result.pe, 5.5)
        self.assertEqual(result.reason, '低估值高股息，适合中长期持有')
        self.assertEqual(result.analysis_date, '2024-03-01')
    
    def test_partial_data(self):
        """测试部分数据（使用默认值）"""
        item = {
            'symbol': '000001',
            'overall_score': '80',  # 字符串形式的数字
        }
        stock = {
            'symbol': '000001',
            'name': '平安银行',
            'industry': '银行',
        }
        
        result = create_recommendation(item, stock, '2024-03-01')
        
        self.assertEqual(result.overall_score, 80.0)
        self.assertEqual(result.recommendation, '持有')  # 默认值
        self.assertEqual(result.risk_level, '中')  # 默认值
    
    def test_none_values(self):
        """测试 None 值处理"""
        item = {
            'symbol': '000001',
            'overall_score': 85,
        }
        stock = {
            'symbol': '000001',
            'name': '平安银行',
            'industry': '银行',
            'pe_ttm': None,
            'pb': None,
        }
        
        result = create_recommendation(item, stock, '2024-03-01')
        
        self.assertIsNone(result.pe)
        self.assertIsNone(result.pb)


class TestToFloat(unittest.TestCase):
    """测试数值转换"""
    
    def test_valid_numbers(self):
        """测试有效数字"""
        self.assertEqual(to_float(5.5), 5.5)
        self.assertEqual(to_float(10), 10.0)
        self.assertEqual(to_float('10.5'), 10.5)
        self.assertEqual(to_float('20'), 20.0)
    
    def test_none_value(self):
        """测试 None"""
        self.assertIsNone(to_float(None))
    
    def test_invalid_values(self):
        """测试无效值"""
        self.assertIsNone(to_float('invalid'))
        self.assertIsNone(to_float(''))
        self.assertIsNone(to_float([]))


class TestRecommendationsToDocs(unittest.TestCase):
    """测试推荐对象转文档"""
    
    def test_basic_conversion(self):
        """测试基本转换"""
        recs = [
            StockRecommendation(
                symbol='000001',
                name='平安银行',
                industry='银行',
                overall_score=85,
                reason='推荐理由',
            ),
            StockRecommendation(
                symbol='000002',
                name='万科A',
                industry='房地产',
                overall_score=75,
            ),
        ]
        
        docs = recommendations_to_docs(recs, '2024-03-01')
        
        self.assertEqual(len(docs), 2)
        self.assertEqual(docs[0]['symbol'], '000001')
        self.assertEqual(docs[0]['analysis_date'], '2024-03-01')
        self.assertIn('updated_at', docs[0])
        self.assertIsInstance(docs[0]['updated_at'], datetime)
    
    def test_empty_list(self):
        """测试空列表"""
        docs = recommendations_to_docs([], '2024-03-01')
        
        self.assertEqual(docs, [])


class TestSaveBatchToMongoDB(unittest.TestCase):
    """测试保存到 MongoDB"""
    
    def test_save_batch(self):
        """测试批量保存"""
        mock_collection = Mock()
        
        recs = [
            StockRecommendation(symbol='000001', name='股票A', industry='银行'),
        ]
        
        save_batch_to_mongodb(recs, '2024-03-01', mock_collection)
        
        # 验证调用了 update_one
        mock_collection.update_one.assert_called_once()
        call_args = mock_collection.update_one.call_args
        self.assertEqual(call_args[0][0]['symbol'], '000001')
        self.assertEqual(call_args[0][0]['analysis_date'], '2024-03-01')


class TestGetStocksBySymbols(unittest.TestCase):
    """测试根据代码查询股票"""
    
    @patch('recommender.batch_generator._init_db')
    def test_basic_query(self, mock_init_db):
        """测试基本查询"""
        mock_client = Mock()
        mock_db = Mock()
        mock_coll = Mock()
        
        mock_init_db.return_value = (mock_client, mock_db)
        mock_db.__getitem__ = Mock(return_value=mock_coll)
        mock_coll.find.return_value = [
            {'symbol': '000001', 'name': '平安银行'},
            {'symbol': '000002', 'name': '万科A'},
        ]
        
        result = get_stocks_by_symbols(['000001', '000002'])
        
        self.assertEqual(len(result), 2)
        mock_coll.find.assert_called_once()
        mock_client.close.assert_called_once()
    
    @patch('recommender.batch_generator._init_db')
    def test_empty_symbols(self, mock_init_db):
        """测试空代码列表"""
        result = get_stocks_by_symbols([])
        
        self.assertEqual(result, [])
        mock_init_db.assert_not_called()


if __name__ == '__main__':
    unittest.main()
