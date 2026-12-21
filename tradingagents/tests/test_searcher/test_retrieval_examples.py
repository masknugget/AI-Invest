"""
向量召回层使用示例 - 函数式编程风格

展示如何使用 recommender.retrieval 模块进行向量召回。
"""

import os
import sys

# 添加项目根目录到 Python 路径
project_root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, project_root)

from recommender.retrieval import (
    retrieve,
    retrieve_with_filters,
    batch_retrieve,
    retrieve_for_stock,
    retrieve_for_industry,
    merge_contexts,
    extract_contents,
    extract_metadata,
    create_retrieval_pipeline,
    compose,
    pipe,
    filter_by_score,
    sort_by_score,
    limit_results,
)


def example_basic_retrieval():
    """示例1: 基础向量召回"""
    print("=== 示例1: 基础向量召回 ===")
    
    ctx = retrieve("股市大涨", top_k=5)
    
    print(f"查询: '{ctx.query}'")
    print(f"召回数量: {ctx.total_found}\n")
    
    for i, result in enumerate(ctx.results, 1):
        print(f"{i}. [score={result.score:.3f}] {result.content[:60]}...")
        if result.metadata:
            print(f"   元数据: {result.metadata}")
    print()


def example_filtered_retrieval():
    """示例2: 带过滤条件的召回"""
    print("\n=== 示例2: 带过滤条件的召回 ===")
    
    # 只召回分数大于 0.3 的，且来源是特定网站的新闻
    ctx = retrieve_with_filters(
        query="人工智能",
        top_k=20,
        min_score=0.3,
        metadata_filter=lambda m: "source" in m,
        limit=5
    )
    
    print(f"查询: '{ctx.query}', 过滤后 {len(ctx.results)} 条\n")
    for r in ctx.results:
        print(f"  [{r.score:.3f}] {r.content[:50]}...")
    print()


def example_functional_pipeline():
    """示例3: 自定义函数式管道"""
    print("\n=== 示例3: 自定义函数式管道 ===")
    
    # 先召回，然后手动管道处理
    ctx = retrieve("新能源", top_k=20)
    results = list(ctx.results)
    
    # 函数式处理：过滤 -> 排序 -> 限制
    processed = pipe(
        results,
        lambda rs: filter_by_score(rs, min_score=0.2),
        sort_by_score,
        lambda rs: limit_results(rs, 3)
    )
    
    print(f"原始召回: {len(results)} 条")
    print(f"处理后: {len(processed)} 条\n")
    for r in processed:
        print(f"  [{r.score:.3f}] {r.content[:50]}...")
    print()


def example_batch_retrieval():
    """示例4: 批量召回"""
    print("\n=== 示例4: 批量召回 ===")
    
    queries = ["银行", "保险", "证券"]
    contexts = batch_retrieve(queries, top_k=5)
    
    for ctx in contexts:
        print(f"'{ctx.query}': {len(ctx.results)} 条")
        for r in ctx.results[:2]:
            print(f"    [{r.score:.3f}] {r.content[:40]}...")
    print()


def example_merge_contexts():
    """示例5: 合并多个召回结果"""
    print("\n=== 示例5: 合并多个召回结果 ===")
    
    ctx1 = retrieve("贵州茅台", top_k=5)
    ctx2 = retrieve("白酒行业", top_k=5)
    
    merged = merge_contexts([ctx1, ctx2], dedup_by_id=True)
    
    print(f"查询1: '{ctx1.query}' -> {len(ctx1.results)} 条")
    print(f"查询2: '{ctx2.query}' -> {len(ctx2.results)} 条")
    print(f"合并去重后: {merged.total_found} 条\n")
    
    for r in merged.results[:3]:
        print(f"  [{r.score:.3f}] {r.content[:50]}...")
    print()


def example_stock_retrieval():
    """示例6: 为特定股票召回新闻"""
    print("\n=== 示例6: 为特定股票召回新闻 ===")
    
    ctx = retrieve_for_stock("比亚迪", "002594", top_k=5)
    
    print(f"股票: 比亚迪(002594)")
    print(f"召回 {len(ctx.results)} 条相关新闻:\n")
    
    for i, r in enumerate(ctx.results, 1):
        print(f"{i}. [{r.score:.3f}] {r.content[:60]}...")
    print()


def example_industry_retrieval():
    """示例7: 为特定行业召回新闻"""
    print("\n=== 示例7: 为特定行业召回新闻 ===")
    
    ctx = retrieve_for_industry("新能源汽车", top_k=5)
    
    print(f"行业: 新能源汽车")
    print(f"召回 {len(ctx.results)} 条相关新闻:\n")
    
    contents = extract_contents(ctx)
    for i, content in enumerate(contents[:3], 1):
        print(f"{i}. {content[:60]}...")
    print()


def example_compose_functions():
    """示例8: 函数组合"""
    print("\n=== 示例8: 函数组合 ===")
    
    # 组合多个处理函数
    process_pipeline = compose(
        lambda rs: limit_results(rs, 3),
        sort_by_score,
        lambda rs: filter_by_score(rs, min_score=0.1)
    )
    
    ctx = retrieve("半导体", top_k=15)
    results = process_pipeline(list(ctx.results))
    
    print(f"原始: {len(ctx.results)} 条")
    print(f"组合处理后: {len(results)} 条\n")
    for r in results:
        print(f"  [{r.score:.3f}] {r.content[:50]}...")
    print()


def example_extract_metadata():
    """示例9: 提取元数据"""
    print("\n=== 示例9: 提取元数据 ===")
    
    ctx = retrieve("财报", top_k=5)
    metadatas = extract_metadata(ctx)
    
    print(f"查询: '{ctx.query}'")
    print(f"前3条元数据:\n")
    for i, meta in enumerate(metadatas[:3], 1):
        print(f"{i}. {meta}")
    print()


if __name__ == "__main__":
    print("向量召回层使用示例\n")
    print("=" * 60)
    
    try:
        example_basic_retrieval()
        example_filtered_retrieval()
        example_functional_pipeline()
        example_batch_retrieval()
        example_merge_contexts()
        example_stock_retrieval()
        example_industry_retrieval()
        example_compose_functions()
        example_extract_metadata()
        
        print("=" * 60)
        print("所有示例执行完成")
        
    except Exception as e:
        print(f"示例执行失败: {e}")
        import traceback
        traceback.print_exc()
