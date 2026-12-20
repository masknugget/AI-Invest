"""
轻量中文拼音首字母工具（基于 GB2312 一级汉字编码区间，无需第三方依赖）
用于股票搜索框支持拼音首字母检索（如 mt → 茅台，zsyh → 招商银行）。

针对股票名称中的多音字（如「台」tái、「行」háng、「重」chóng/zhòng、「乐」lè/yuè），
同时保留常用读音与字库读音作为候选，确保两种首字母输入均能命中。
"""

from __future__ import annotations

from bisect import bisect_right
from functools import lru_cache

# GB2312 一级汉字区（0xB0A1–0xD7F9）拼音首字母边界字（均取自一级字库，编码严格升序）
_BOUNDARY_CHARS = [
    ("啊", "A"),
    ("芭", "B"),
    ("餐", "C"),
    ("呆", "D"),
    ("蛾", "E"),
    ("发", "F"),
    ("该", "G"),
    ("哈", "H"),
    ("击", "J"),
    ("咖", "K"),
    ("垃", "L"),
    ("妈", "M"),
    ("拿", "N"),
    ("哦", "O"),
    ("啪", "P"),
    ("期", "Q"),
    ("然", "R"),
    ("撒", "S"),
    ("坍", "T"),
    ("挖", "W"),
    ("昔", "X"),
    ("压", "Y"),
    ("匝", "Z"),
]
_BOUNDARY_BYTES = [ch.encode("gb2312") for ch, _ in _BOUNDARY_CHARS]
_INITIALS = [initial for _, initial in _BOUNDARY_CHARS]
_GB2312_LEVEL1_MIN = 0xB0A1
_GB2312_LEVEL1_MAX = 0xD7F9

# 股票名称常见多音字优先读音（与 GB2312 字库读音共同组成候选集）
_STOCK_CHAR_PREFERRED = {
    "台": "T",  # 茅台
    "行": "H",  # 银行
    "重": "C",  # 重庆 / 重工(Z)
    "长": "C",  # 长江 / 成长(Z)
    "乐": "L",  # 乐山 / 音乐(Y)
    "朝": "Z",  # 朝阳 / 朝代(C)
    "厦": "X",  # 厦门 / 大厦(S)
    "藏": "Z",  # 西藏 / 藏药(C)
    "车": "C",  # 汽车 / 车公(J)
    "空": "K",  # 航空 / 空白(K)
    "石": "S",  # 石化 / 石舫(D)
    "核": "H",  # 核电 / 核儿(H)
    "传": "C",  # 传媒 / 传记(Z)
    "教": "J",  # 教育 / 教书(J)
    "地": "D",  # 地产 / 轻轻地(D)
    "纤": "X",  # 纤维 / 纤夫(Q)
    "湛": "Z",
    "莞": "G",
    "甬": "Y",
    "郴": "C",
    "涿": "Z",
    "婺": "W",
    "嵊": "S",
    "鄞": "Y",
    "荥": "Y",
    "珲": "H",
    "鑫": "X",
    "淼": "M",
    "垚": "Y",
    "犇": "B",
}


def _gb2312_initial(char: str) -> str:
    try:
        encoded = char.encode("gb2312")
    except UnicodeEncodeError:
        return ""
    code = (encoded[0] << 8) | encoded[1]
    if not (_GB2312_LEVEL1_MIN <= code <= _GB2312_LEVEL1_MAX):
        return ""
    idx = bisect_right(_BOUNDARY_BYTES, encoded) - 1
    if idx < 0:
        return ""
    return _INITIALS[idx]


@lru_cache(maxsize=8192)
def char_pinyin_candidates(char: str) -> tuple[str, ...]:
    """返回单字可能的拼音首字母元组（首元素为股票场景优先读音）"""
    if not char:
        return ()
    if char.isascii():
        return (char.upper(),) if char.isalnum() else ()
    base = _gb2312_initial(char)
    preferred = _STOCK_CHAR_PREFERRED.get(char)
    if preferred and preferred != base:
        return (preferred, base) if base else (preferred,)
    return (base,) if base else ()


def char_pinyin_initial(char: str) -> str:
    """获取单个字符的首选拼音首字母（大写）"""
    candidates = char_pinyin_candidates(char)
    return candidates[0] if candidates else ""


@lru_cache(maxsize=8192)
def to_pinyin_initials(text: str) -> str:
    """将文本转换为首选拼音首字母串，如「贵州茅台」→「GZMT」"""
    return "".join(char_pinyin_initial(ch) for ch in text)


def _match_from(text: str, query: str) -> bool:
    """从 text 首字开始逐位匹配 query（query 已大写）"""
    if not query:
        return True
    if not text:
        return False
    return query[0] in char_pinyin_candidates(text[0]) and _match_from(text[1:], query[1:])


def match_pinyin(text: str, query: str) -> bool:
    """判断文本的拼音首字母是否包含 query（支持多音字）"""
    return pinyin_match_rank(text, query) < 99


def pinyin_match_rank(text: str, query: str) -> int:
    """
    拼音匹配评分（数值越小越优先）：
    - 0：首字母完全等于 query
    - 1：首字母以 query 开头
    - 2：首字母包含 query
    - 99：不匹配
    """
    q = (query or "").strip().upper()
    if not q or not text:
        return 99
    if len(q) == len(text) and _match_from(text, q):
        return 0
    if _match_from(text, q):
        return 1
    for start in range(1, len(text)):
        if _match_from(text[start:], q):
            return 2
    return 99
