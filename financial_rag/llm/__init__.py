"""
DeepSeek LLM 客户端（OpenAI 兼容 Chat Completions）

模型清单:
- LLM: deepseek-flash（默认）/ deepseek-v4-pro

能力边界:
- DeepSeek 仅提供 Chat（含 function calling），不提供 Embedding / Rerank / 联网搜索 / 图片理解

调用保护层:
- LLMCaller: 重试 + 缓存 + 结构化 JSON + 输入校验 + 防幻觉约束
- hook: 全局单点绑定 + 统一调用封装（bind_llm / bound_llm / llm_call / llm_json）
"""
from .dashscope_client import (
    DeepSeekLLM,
    DashScopeLLM,
    create_client,
    get_llm,
)
from .caller import (
    LLMCaller,
    get_caller,
    parse_json_from_text,
    parse_json_list_from_text,
    DEFAULT_SYSTEM_CONSTRAINTS,
)
from .hook import (
    bind_llm,
    bound_llm,
    llm_call,
    llm_json,
)

__all__ = [
    "DeepSeekLLM",
    "DashScopeLLM",
    "create_client",
    "get_llm",
    "LLMCaller",
    "get_caller",
    "parse_json_from_text",
    "parse_json_list_from_text",
    "DEFAULT_SYSTEM_CONSTRAINTS",
    "bind_llm",
    "bound_llm",
    "llm_call",
    "llm_json",
]
