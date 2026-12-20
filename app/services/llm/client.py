"""
轻量异步 LLM 客户端（OpenAI 兼容协议）

- 配置来源：ConfigProvider / system_configs + llm_providers + 环境变量（ENV 优先）
- 严禁硬编码 API Key；未配置有效密钥时抛 424 DATA_UNAVAILABLE
- 支持非流式与 SSE 流式输出，供专项生成、白话改写、六步对话共用
"""

from __future__ import annotations

import json
import logging
import os
from dataclasses import dataclass
from typing import Any, AsyncIterator, Dict, List, Optional

import httpx

from app.core.database import get_mongo_db
from app.core.v1_response import data_unavailable
from app.utils.api_key_utils import get_env_api_key_for_provider, is_valid_api_key

logger = logging.getLogger(__name__)

_PROVIDER_ALIASES = {
    "qwen": "dashscope",
    "tongyi": "dashscope",
    "ali": "dashscope",
    "azure_openai": "openai",
}

_DEFAULT_BASE_URLS = {
    "dashscope": "https://dashscope.aliyuncs.com/compatible-mode/v1",
    "deepseek": "https://api.deepseek.com/v1",
    "openai": "https://api.openai.com/v1",
    "siliconflow": "https://api.siliconflow.cn/v1",
    "openrouter": "https://openrouter.ai/api/v1",
    "302ai": "https://api.302.ai/v1",
    "zhipu": "https://open.bigmodel.cn/api/paas/v4",
}

_ENV_MODEL_CANDIDATES = [
    ("deepseek", "deepseek-chat", "DEEPSEEK_MODEL"),
    ("dashscope", "qwen-plus", "DASHSCOPE_MODEL"),
    ("openai", "gpt-4o-mini", "OPENAI_MODEL"),
    ("siliconflow", "Qwen/Qwen2.5-7B-Instruct", "SILICONFLOW_MODEL"),
]


@dataclass(frozen=True)
class ResolvedLLMConfig:
    provider: str
    model: str
    api_key: str
    base_url: str
    temperature: float = 0.3
    max_tokens: int = 2000


def _normalize_provider(raw: Any) -> str:
    name = str(getattr(raw, "value", raw) or "").strip().lower()
    return _PROVIDER_ALIASES.get(name, name)


async def resolve_llm_config(preferred_model: Optional[str] = None) -> Optional[ResolvedLLMConfig]:
    """按 ENV > DB（模型配置 > 厂家配置）解析可用的 LLM 配置"""
    try:
        db = get_mongo_db()
    except RuntimeError:
        db = None

    sys_doc: Dict[str, Any] = {}
    providers_map: Dict[str, Dict[str, Any]] = {}
    if db is not None:
        try:
            sys_doc = await db["system_configs"].find_one({"is_active": True}, sort=[("version", -1)]) or {}
            async for p in db["llm_providers"].find({}):
                if p.get("name"):
                    providers_map[_normalize_provider(p["name"])] = p
        except Exception as exc:
            logger.debug("读取 LLM 配置失败: %s", exc)

    llm_configs = [c for c in (sys_doc.get("llm_configs") or []) if isinstance(c, dict) and c.get("enabled", True)]
    default_model = sys_doc.get("default_llm")

    chosen: Optional[Dict[str, Any]] = None
    if preferred_model:
        chosen = next((c for c in llm_configs if c.get("model_name") == preferred_model), None)
    if chosen is None and default_model:
        chosen = next((c for c in llm_configs if c.get("model_name") == default_model), None)
    if chosen is None and llm_configs:
        chosen = llm_configs[0]

    if chosen:
        provider = _normalize_provider(chosen.get("provider"))
        provider_doc = providers_map.get(provider, {})
        api_key = None
        for candidate in (chosen.get("api_key"), provider_doc.get("api_key"), get_env_api_key_for_provider(provider)):
            if is_valid_api_key(candidate):
                api_key = str(candidate).strip()
                break
        # 环境变量优先于数据库占位/旧值
        env_key = get_env_api_key_for_provider(provider)
        if env_key:
            api_key = env_key

        base_url = (
            chosen.get("api_base")
            or provider_doc.get("default_base_url")
            or os.getenv(f"{provider.upper()}_BASE_URL")
            or _DEFAULT_BASE_URLS.get(provider)
        )
        if api_key and base_url and chosen.get("model_name"):
            return ResolvedLLMConfig(
                provider=provider,
                model=str(chosen["model_name"]),
                api_key=api_key,
                base_url=str(base_url).rstrip("/"),
                temperature=float(chosen.get("temperature", 0.3)),
                max_tokens=int(chosen.get("max_tokens", 2000)),
            )

    # 无 DB 配置时回退环境变量
    for provider, default_model_name, model_env in _ENV_MODEL_CANDIDATES:
        api_key = get_env_api_key_for_provider(provider)
        if api_key:
            base_url = os.getenv(f"{provider.upper()}_BASE_URL") or _DEFAULT_BASE_URLS[provider]
            return ResolvedLLMConfig(
                provider=provider,
                model=os.getenv(model_env) or default_model_name,
                api_key=api_key,
                base_url=base_url.rstrip("/"),
            )
    return None


async def chat_completion(
    messages: List[Dict[str, str]],
    *,
    temperature: float = 0.3,
    max_tokens: int = 2000,
    preferred_model: Optional[str] = None,
    timeout: float = 60.0,
) -> str:
    """非流式对话补全"""
    cfg = await resolve_llm_config(preferred_model)
    if cfg is None:
        raise data_unavailable("未配置可用的大模型 API Key，无法生成智能解读。请前往「系统设置 · 模型配置」完成配置。")

    payload = {
        "model": cfg.model,
        "messages": messages,
        "temperature": temperature,
        "max_tokens": max_tokens,
        "stream": False,
    }
    async with httpx.AsyncClient(timeout=timeout) as client:
        resp = await client.post(
            f"{cfg.base_url}/chat/completions",
            headers={"Authorization": f"Bearer {cfg.api_key}", "Content-Type": "application/json"},
            json=payload,
        )
        resp.raise_for_status()
        data = resp.json()
    choices = data.get("choices") or []
    if not choices:
        raise data_unavailable("大模型返回为空，请稍后重试。", guide=None)
    content = (choices[0].get("message") or {}).get("content") or ""
    return str(content).strip()


async def chat_completion_stream(
    messages: List[Dict[str, str]],
    *,
    temperature: float = 0.3,
    max_tokens: int = 2000,
    preferred_model: Optional[str] = None,
    timeout: float = 60.0,
) -> AsyncIterator[str]:
    """SSE 流式对话补全，逐段 yield 文本增量"""
    cfg = await resolve_llm_config(preferred_model)
    if cfg is None:
        raise data_unavailable("未配置可用的大模型 API Key，无法生成智能解读。请前往「系统设置 · 模型配置」完成配置。")

    payload = {
        "model": cfg.model,
        "messages": messages,
        "temperature": temperature,
        "max_tokens": max_tokens,
        "stream": True,
    }
    async with httpx.AsyncClient(timeout=timeout) as client:
        async with client.stream(
            "POST",
            f"{cfg.base_url}/chat/completions",
            headers={"Authorization": f"Bearer {cfg.api_key}", "Content-Type": "application/json"},
            json=payload,
        ) as resp:
            resp.raise_for_status()
            async for line in resp.aiter_lines():
                if not line or not line.startswith("data:"):
                    continue
                data_str = line[5:].strip()
                if not data_str or data_str == "[DONE]":
                    continue
                try:
                    chunk = json.loads(data_str)
                    delta = (chunk.get("choices") or [{}])[0].get("delta") or {}
                    content = delta.get("content")
                    if content:
                        yield str(content)
                except (ValueError, IndexError, TypeError):
                    continue
