"""
保留的检索周边能力（混合检索主链路已于 2026-12 移除）：

- dictionaries / dictionary_registry —— 领域词典注册中心（Guard 分词、研判标的解析、数据层巡检在用）
- context_builder —— 证据 grounding 统一组装（追问通路 LLM 与 Guard 共用）
"""
from .context_builder import ContextBuilder, AssembledContext, ContextAssemblyTrace
from .dictionaries import (
    STOCK_MAP, FINANCIAL_TERMS, INDUSTRY_TERMS, ACTION_TERMS,
    STOP_WORDS, QUERY_TYPE_PATTERNS, JIEBA_FINANCE_WORDS,
    DOC_TYPE_KEYWORDS, DOC_TYPE_PATTERNS,
)
from .dictionary_registry import get_registry, DictionaryRegistry

__all__ = [
    # Context grounding
    "ContextBuilder", "AssembledContext", "ContextAssemblyTrace",
    # Dictionaries
    "STOCK_MAP", "FINANCIAL_TERMS", "INDUSTRY_TERMS", "ACTION_TERMS",
    "STOP_WORDS", "QUERY_TYPE_PATTERNS", "JIEBA_FINANCE_WORDS",
    "DOC_TYPE_KEYWORDS", "DOC_TYPE_PATTERNS",
    # Registry
    "get_registry", "DictionaryRegistry",
]
