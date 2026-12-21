"""
/api/v1 与 OpenAPI YAML 契约一致性校验

契约文件：docs/next1/智能股票分析平台_API接口文档.openapi.yaml
（servers.url 已含 /api/v1 前缀，契约 paths 不带前缀；实现侧路径统一加前缀比对）

用法：
    python scripts/check_v1_contract.py                # 校验已实现操作与契约一致（缺失仅告警）
    python scripts/check_v1_contract.py --require-all  # 要求契约全部操作（71 个）100% 覆盖

供 tests/test_v1/ 使用的入口：
    build_v1_openapi()          -> FastAPI 生成的 openapi 文档 dict（paths 带 /api/v1 前缀）
    check_contract(require_all) -> (checked, errors)  二元组
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Any, Dict, List, Set, Tuple

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

CONTRACT_YAML = ROOT / "docs" / "next1" / "智能股票分析平台_API接口文档.openapi.yaml"
API_PREFIX = "/api/v1"
HTTP_METHODS = {"get", "post", "put", "delete", "patch"}


def build_v1_openapi() -> Dict[str, Any]:
    """挂载 app.routers.v1.router 生成 /api/v1 的 openapi 文档（无需数据库连接）"""
    from fastapi import FastAPI

    from app.routers.v1 import router as v1_router

    app = FastAPI(title="AI-Invest v1 contract check")
    app.include_router(v1_router, prefix=API_PREFIX)
    return app.openapi()


def load_contract_operations() -> List[Tuple[str, str]]:
    """读取契约 YAML，返回排序后的 (path, method) 操作清单（path 不带 /api/v1 前缀）"""
    import yaml

    with open(CONTRACT_YAML, encoding="utf-8") as f:
        spec = yaml.safe_load(f)
    ops: List[Tuple[str, str]] = []
    for path, item in (spec.get("paths") or {}).items():
        if not isinstance(item, dict):
            continue
        for method in item:
            if str(method).lower() in HTTP_METHODS:
                ops.append((str(path), str(method).lower()))
    return sorted(ops)


def _implemented_operations(spec: Dict[str, Any]) -> Set[Tuple[str, str]]:
    ops: Set[Tuple[str, str]] = set()
    for path, item in (spec.get("paths") or {}).items():
        if not isinstance(item, dict):
            continue
        for method in item:
            if str(method).lower() in HTTP_METHODS:
                ops.add((str(path), str(method).lower()))
    return ops


def check_contract(require_all: bool = False) -> Tuple[int, List[str]]:
    """
    校验契约操作在实现中的覆盖情况。

    返回 (checked, errors)：
    - checked：核对的契约操作总数（当前契约为 71）
    - errors：错误清单。require_all=True 时缺失路径/方法计为错误；
      require_all=False 时仅报告实现与契约的方法级冲突（缺失视为未交付阶段的告警，不计错误）。
    """
    contract_ops = load_contract_operations()
    spec = build_v1_openapi()
    impl_paths: Dict[str, Any] = spec.get("paths") or {}

    errors: List[str] = []
    checked = 0
    for path, method in contract_ops:
        full = f"{API_PREFIX}{path}"
        checked += 1
        node = impl_paths.get(full)
        if node is None:
            if require_all:
                errors.append(f"缺失路径: {method.upper()} {full}")
        elif method not in node:
            errors.append(
                f"缺失方法: {method.upper()} {full}（该路径已实现方法: {sorted(m for m in node if m in HTTP_METHODS)}）"
            )
    return checked, errors


def main(argv: List[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")

    parser = argparse.ArgumentParser(description="/api/v1 与 OpenAPI YAML 契约一致性校验")
    parser.add_argument("--require-all", action="store_true", help="要求契约全部操作 100%% 覆盖，缺失即失败")
    args = parser.parse_args(argv)

    contract_ops = load_contract_operations()
    checked, errors = check_contract(require_all=args.require_all)
    spec = build_v1_openapi()
    impl_ops = _implemented_operations(spec)
    contract_set = {(f"{API_PREFIX}{p}", m) for p, m in contract_ops}
    extras = sorted(impl_ops - contract_set)
    missing = sorted(contract_set - impl_ops)

    print(f"契约操作数: {checked}（{CONTRACT_YAML.name}）")
    print(f"已实现且匹配: {checked - len(missing)}/{checked}")
    if missing:
        label = "缺失（错误）" if args.require_all else "缺失（告警，未要求全覆盖）"
        print(f"{label}: {len(missing)}")
        for path, method in missing:
            print(f"  - {method.upper()} {path}")
    if extras:
        print(f"实现超出契约的操作（不计错误）: {len(extras)}")
        for path, method in extras:
            print(f"  + {method.upper()} {path}")
    if errors:
        print("契约校验失败:")
        for err in errors:
            print(f"  x {err}")
        return 1
    print("契约校验通过" + ("（--require-all 全覆盖）" if args.require_all else ""))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
