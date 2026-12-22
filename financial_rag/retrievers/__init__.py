"""
保留的检索周边能力（混合检索主链路已于 2026-12 移除）：

- dictionaries / dictionary_registry —— jieba 领域词典注册（Guard L1 分词在用）
  事件/情绪/公司名等语义词表在 data/dictionaries/lexicon.json（shared/lexicon.py）。

证据 grounding 统一组装（context_builder）已移至 financial_rag/evidence/context_builder.py。
"""
from .dictionaries import JIEBA_FINANCE_WORDS
from .dictionary_registry import get_registry, DictionaryRegistry

__all__ = [
    # Dictionaries
    "JIEBA_FINANCE_WORDS",
    # Registry
    "get_registry", "DictionaryRegistry",
]
