"""Prompt 域 — 全系统 LLM prompt 唯一来源（门面）

现内容在 domain.py；后续按场景拆分（新闻/话题/K线/抽取）时，
调用方 `from financial_rag.prompts import X` 保持不变。
"""
from financial_rag.prompts.domain import *  # noqa: F401,F403