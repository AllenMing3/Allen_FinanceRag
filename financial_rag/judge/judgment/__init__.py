"""
Financial RAG — 自研评判机制（重大新闻 → 科创50 影响量化）

产品定位：这不是 RAG 产品，知识库只是辅助证据源。最终研判按权重合成（2026-12 RAG 降级）：
  - KB 侧 20%：知识库佐证分（相关度 / 条数 / 一手数据 / 检索门控）；
    零命中弃权——没有证据 ≠ 证据弱，KB 无命中时不占权重，置信度与幅度全由自研+LLM 侧决定
  - 自研 + LLM 侧 80%：规则质量分与 LLM 结构化判断各半
方向由 LLM 判定、自研规则校验与降级；KB 矛盾降置信度但不翻转方向。

温度（幅度）只对科创50指数给预期区间，且只对通过重大性硬门槛的新闻给；
未达门槛 → 不出幅度、不建档复盘（小新闻不追求准确率）。

不做个股映射（2026-12 用户拍板）：只看指数这一个指标，不拆成分股。
传导强弱由「事件影响面」分档决定，不再依赖成分股命中与权重。

诚实边界（不可美化）：
  - 幅度可归因分解（2026-12）：事件项 α = 经验基线 × 强度 × 影响面分档 × grade 乘数，
    经 KB 佐证校准（零命中不校准）与 LLM 预期融合；市场项 g = clip(系数 × 近 20 交易日
    涨跌%, ±上限) 加法叠加，与 α 单位同为 %（经验初值、非实测，待 by_regime 分桶校准）
  - 方向性区间非对称：下限承诺方向（不贴 0），上限随不确定度放宽（重大性裕度/硬数据/LLM 缺失）；中性对称
  - 影响面分档是粗粒度近似（板块级/硬数据/行业级措辞/弱），不区分龙头与尾部公司
  - 澄清/否认/传闻语境降重大性（未经证实不等于事件落地）；分类对标题/导语加权
  - LLM 没给幅度 → 只用规则侧并标 degraded；不编造精确数字
  - 尚未接入：时间形状（峰值/衰减随事件类型）、台账实证自校准（命中率样本积累中），
    数据到位后再深化
"""


from financial_rag.judge.judgment.action import build_action_plan
from financial_rag.judge.judgment.position import build_position_plan
from financial_rag.judge.judgment.assets import (
    EVENT_TYPES, MAGNITUDE_CAP, MATERIALITY_THRESHOLD, STAR50_PATH, W_KB, W_RULE_IN_SELF, W_SELF,
    load_star50,
)
from financial_rag.judge.judgment.magnitude import (
    kb_magnitude, market_term, normalize_llm_magnitude, region_factor, rule_magnitude,
    turnover_factor,
)
from financial_rag.judge.judgment.rules import (
    classify_event, confidence_label, detect_contradiction, llm_confidence_score,
    score_kb_support, score_materiality, score_rule_quality, transmission_factor,
)
from financial_rag.judge.judgment.synthesize import normalize_materiality_view, synthesize

__all__ = [
    "EVENT_TYPES", "MAGNITUDE_CAP", "MATERIALITY_THRESHOLD", "STAR50_PATH",
    "W_KB", "W_RULE_IN_SELF", "W_SELF", "load_star50",
    "classify_event", "score_materiality", "transmission_factor",
    "score_kb_support", "detect_contradiction", "score_rule_quality",
    "llm_confidence_score", "confidence_label",
    "rule_magnitude", "kb_magnitude", "market_term", "normalize_llm_magnitude", "region_factor",
    "turnover_factor",
    "synthesize", "normalize_materiality_view", "build_action_plan", "build_position_plan",
]
