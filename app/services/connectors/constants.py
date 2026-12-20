"""
连接器元数据与数据源路由默认配置
"""

from __future__ import annotations

from typing import Dict, List

# 支持的连接器类型元数据
CONNECTOR_CATALOG: Dict[str, Dict[str, object]] = {
    "ifind_mcp": {
        "name": "iFinD MCP",
        "byok": True,
        "latency": "实时",
        "coverage": "A股 · 港股 · 美股 · 宏观",
        "route_priority": 1,
    },
    "ashare_mcp": {
        "name": "ashare-mcp（免费行情源）",
        "byok": False,
        "latency": "延迟约 15 分钟",
        "coverage": "A股 · 港股 · 美股（基础行情）",
        "route_priority": 2,
    },
    "miaoxiang": {
        "name": "妙想·聚源",
        "byok": True,
        "latency": "准实时",
        "coverage": "A股 · 财务 · 公告 · 研报",
        "route_priority": 3,
    },
    "hengsheng": {
        "name": "恒生聚源",
        "byok": True,
        "latency": "准实时",
        "coverage": "A股 · 港股 · 财务精确数据",
        "route_priority": 4,
    },
}

# 免费兜底连接器标识（未配置 BYOK 时，使用本地行情库/免费源兜底）
FREE_FALLBACK_TYPE = "ashare_mcp"

# 数据源路由优先级默认表（精确源优先，付费源不可用时降级免费源并强制标注）
DEFAULT_ROUTING_TABLE: List[Dict[str, object]] = [
    {
        "data_type": "财务精确数据",
        "primary": "ifind_mcp",
        "fallback": "ashare_mcp",
        "fallback_enabled": True,
    },
    {
        "data_type": "实时行情快照",
        "primary": "ifind_mcp",
        "fallback": "ashare_mcp",
        "fallback_enabled": True,
    },
    {
        "data_type": "历史日线与技术指标",
        "primary": "hengsheng",
        "fallback": "ashare_mcp",
        "fallback_enabled": True,
    },
    {
        "data_type": "公告与资讯",
        "primary": "miaoxiang",
        "fallback": "ashare_mcp",
        "fallback_enabled": True,
    },
]

# 连续失败熔断配置
MAX_FAILURES_IN_ROW = 3
LOCK_DURATION_SECONDS = 600  # 10 分钟
