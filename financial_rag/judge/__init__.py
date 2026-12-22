"""② 判别涨跌幅 — 新闻 → 方向 × 强度 × 幅度区间（不给幅度 = 未达重大性门槛）

入口：analysis.analyze_news_text()（POST /api/analyze/news）

文件：
    analysis.py            — 研判编排入口（评估 → 契约校验 → 重大性/幅度融合 → 可落台账）
    assessment.py          — LLM 评判引擎（JSON 主路径 + 修复一轮 + free-text 降级）
    assessment_fallback.py — 规则兜底（LLM 不可用/输出降级时）
    analysis_contract.py   — 输出契约校验（verification / fermentation / next_node / star50 / grade）
    judgment/              — 自研评判机制（零 LLM）：重大性门槛（assets / rules）· 幅度区间（magnitude）· 融合总装（synthesize）· 操作节奏（action）
    intercept.py           — 未达门槛的拦截观察簿（被拦留档 + 30 日窗口用行情验是否误杀）

依赖：依据来自 evidence/，行情来自 chart/，历史回流与落账在 review/。
"""
