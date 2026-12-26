"""兼容薄门面 —— prompt 已按场景拆分到同目录子模块（见 prompts/__init__.py）。

本文件只为旧的 `from financial_rag.prompts.domain import X` 路径保留；
新代码请直接从 `financial_rag.prompts`（或对应子模块）导入。
"""
from financial_rag.prompts.extraction import *  # noqa: F401,F403
from financial_rag.prompts.synthesis import *  # noqa: F401,F403
from financial_rag.prompts.image import *  # noqa: F401,F403
from financial_rag.prompts.followup import *  # noqa: F401,F403
from financial_rag.prompts.playbooks import *  # noqa: F401,F403
from financial_rag.prompts.assessment import *  # noqa: F401,F403
from financial_rag.prompts.hot_news import *  # noqa: F401,F403
