"""Prompt 域 — 全系统 LLM prompt 唯一来源（包门面）

Prompt 按场景拆分为子模块（同目录）：
- extraction.py  抽取类（元数据/指标/实体/长文事实压缩）+ 抽取 Few-Shot
- synthesis.py   多源综合报告 + 结构化报告槽位填充
- image.py       图片/图表理解（多模态）
- followup.py    追问问答（[N] 引用从 1 开始）
- playbooks.py   事件金融常识框架 + 后续节点/终局候选清单（render_*）
- assessment.py  深度研判（新闻解读）+ 轻量事件预分类
- hot_news.py    热门四条 LLM 分类 + 一阶段初筛

调用方 `from financial_rag.prompts import X` 保持不变；
domain.py 保留为兼容薄门面（旧的 `from financial_rag.prompts.domain import X` 路径可用）。
占位符与输出 schema 字段名是调用方契约，由 tests/test_prompts_contract.py 锁定。
"""
from financial_rag.prompts.extraction import *  # noqa: F401,F403
from financial_rag.prompts.synthesis import *  # noqa: F401,F403
from financial_rag.prompts.image import *  # noqa: F401,F403
from financial_rag.prompts.followup import *  # noqa: F401,F403
from financial_rag.prompts.playbooks import *  # noqa: F401,F403
from financial_rag.prompts.assessment import *  # noqa: F401,F403
from financial_rag.prompts.hot_news import *  # noqa: F401,F403
