"""研判数值口径统一配置（单点可调、可校准）。

2026-12 用户拍板「数值口径一起收」：把原先散落在 rules / market / magnitude / synthesize
里的写死边界数值收进本文件，默认值与收拢前逐字一致（零行为变化）；待台账战绩样本校准。

分层原则：
- 本文件 = 产品口径经验参数（阈值/权重/乘数/策略开关），可单点调整与校准；
- 语义判断与防幻觉护栏仍留在规则与契约层（本文件不承担业务逻辑）。

各原模块保留既有常量名（re-export / 别名），旧 import 路径与引用零破坏。
"""
import logging
import os

logger = logging.getLogger(__name__)

# ---- 重大性门槛 ----
MATERIALITY_THRESHOLD = 40
MATERIALITY_NON_SECTOR_OFFSET = 5          # 非板块白名单事件门槛上浮（40+5=45）

# ---- 行情/流动性分档 ----
REGIME_THRESHOLD_PCT = 10.0                # 近20日涨跌 >=+10% up / <=-10% down
TURNOVER_TREND_THRESHOLD_PCT = 10.0        # 较均值 >+10% 放量 / <-10% 缩量（严格大于/小于）
BETA_BENCHMARK_INDEX = "000300.SH"
BETA_FACTOR = 2.8

# ---- 幅度融合口径 ----
MAGNITUDE_CAP = 20.0
W_KB = 0.2
W_SELF = 0.8
W_RULE_IN_SELF = 0.5
GRADE_MAG_FACTOR = {"major": 2.0, "moderate": 1.0, "minor": 0.55}
# 地域幅度因子（2026-12-23 用户加码）：国内新闻天然落后机构（部分情绪已提前消耗），
# 且媒体侧放大事件实际影响（利空信息源受控、利好在宣传侧放大）→ 国内整体再打折、利好更甚；
# 国际 1.1 不变；经验初值、待台账 by_region 分地域战绩校准。
REGION_MAG_FACTOR = {"domestic": 0.8, "international": 1.1}
DOMESTIC_BULLISH_FACTOR = 0.65
# 长期低量环境折扣（2026-12-23 用户拍板）：市场长期处于较低成交量时，存量资金博弈、增量承接不足，
# 利好利空影响力都要下调（对称乘在事件项 α：地域因子之后、市场项 g 之前，市场 beta 不缩放）。
# 判定：近 TURNOVER_SUSTAINED_DAYS 交易日均额较此前 TURNOVER_BASELINE_DAYS 日均额
# 低于 -TURNOVER_TREND_THRESHOLD_PCT%；基线有效日不足 TURNOVER_BASELINE_MIN_DAYS 天 →
# 诚实不触发；mock/缺席永不参与。经验初值、待台账分桶战绩校准。
TURNOVER_SUSTAINED_DAYS = 5
TURNOVER_BASELINE_DAYS = 20
TURNOVER_BASELINE_MIN_DAYS = 10
LOW_TURNOVER_FACTOR = 0.85
# 量价定性（2026-12-29 用户拍板）：近 VOLUME_PRICE_RECENT_DAYS 日均量 vs 此前
# VOLUME_PRICE_BASELINE_DAYS 日均量 → 放量/缩量/持平（阈值复用 TURNOVER_TREND_THRESHOLD_PCT）；
# 同窗收盘涨跌 ±VOLUME_PRICE_PRICE_THRESHOLD_PCT → 上涨/下跌/横盘；组合 9 象限定性
# （放量上攻/缩量反弹/放量杀跌/缩量阴跌/放量滞涨…）。只读真实 feed，作 prompt 背景与前端
# 展示，暂不进融合数学（待台账 by_volume 分桶样本校准）。
VOLUME_PRICE_RECENT_DAYS = 5
VOLUME_PRICE_BASELINE_DAYS = 20
VOLUME_PRICE_BASELINE_MIN_DAYS = 10
VOLUME_PRICE_PRICE_THRESHOLD_PCT = 1.0

# ---- 建议仓位定标（2026-12 方案 A：波动率定仓 + 量能 / K 线修正）----
# 单点规则在 judge/judgment/position.py；经验初值、非实测，待台账 by_position 分桶校准。
# 基础：仓位 = 单笔风险预算 ÷ 止损幅度，再受「70% × 强度 × 置信度」软上限约束；
# 止损 = max(5%, 1.5 × ATR(14)%)（封顶 15%，取真实 feed high/low/close 计算）；
# 乘数：长期低量 ×0.7；量价定性谨慎标签（缩量反弹/放量滞涨/放量杀跌）×0.8；
#       利好且追高位（距 MA20 ≥ +8%，或 20 日区间位置 ≥ 90% 且距 MA20 ≥ +3%）×0.8；
# 硬封顶：单边下跌 25%。数据缺席/mock → 回退固定 5% 止损与旧口径（诚实降级）。
POSITION_FULL_PCT = 70
POSITION_DOWN_REGIME_CAP_PCT = 25
POSITION_RISK_BUDGET_PCT = 3.5        # 止损 5% 时对应 70% 全仓上限（3.5 / 5 × 100）
POSITION_ATR_LOOKBACK = 14
POSITION_STOP_ATR_MULT = 1.5
POSITION_STOP_MIN_PCT = 5.0
POSITION_STOP_MAX_PCT = 15.0
POSITION_LOW_VOLUME_FACTOR = 0.7
POSITION_VOLUME_CAUTION_FACTOR = 0.8
POSITION_VOLUME_CAUTION_LABELS = ("缩量反弹", "放量滞涨", "放量杀跌")
POSITION_MA20_LOOKBACK = 20
POSITION_HIGH_POSITION_DEV_PCT = 8.0
POSITION_HIGH_POSITION_RANGE_PCT = 90.0
POSITION_HIGH_POSITION_RANGE_DEV_PCT = 3.0
POSITION_HIGH_POSITION_FACTOR = 0.8
POSITION_STEP_PCT = 5
POSITION_MIN_PCT = 10
# 事件链仓位（2026-12）：同一事件链共享一个链内总仓上限（基础=70%，叠加长期低量 / 量价谨慎折扣，
# 单边下跌封顶 25%）；链内已有在途条目的建议仓位累加为已占，本次只能给增量（不超过剩余空间）。
# 量能确认：仅量价定性为「放量上攻 / 温和上涨」才算确认——reinforce 且未确认（真实 feed 有值
# 但非确认，或长期低量）→ 仅持有观察不加仓；量能数据缺席/mock → 不做量能惩罚（按上限内加仓）。
# weaken → 建议链内仓位按比例减半；override → 旧链仓位了结，本次按新事件独立定标。
# 经验初值、非实测，待台账按链样本校准。
POSITION_CHAIN_VOLUME_CONFIRM_LABELS = ("放量上攻", "温和上涨")
POSITION_CHAIN_WEAKEN_REDUCE_RATIO = 0.5
LOW_CONF_LLM_U = 0.6
LOW_CONF_RULE_IN_SELF = 0.7
SHORT_WINDOW_BASE_DAYS = 7.0
WINDOW_FACTOR_CAP = 3.0
TERMINAL_DEFAULT_DAYS = 30
# ---- LLM 幅度多次取样聚合（2026-12）----
# 单次采样不可靠 → material+有方向时追加 K 次轻量复核，与主样本中位数聚合（抗 1 个离群样本）；
# 主样本非法/缺失时复核样本即 retry 补位；高分歧（spread ≥ 阈值）→ 远端不确定度至少抬到
# DISAGREE_U（与低置信同档：近端 0.65c 不动，方向承诺不变）。经验初值、待校准。
MAGNITUDE_SAMPLE_EXTRA = 2
MAGNITUDE_SAMPLE_TEMPERATURE = 0.5
MAGNITUDE_SAMPLE_MAX_TOKENS = 300
MAGNITUDE_SAMPLE_TEXT_LIMIT = 2000
MAGNITUDE_SAMPLE_DISAGREE_SPREAD = 0.6
MAGNITUDE_SAMPLE_DISAGREE_U = 0.6

# ---- 幅度可归因分解：α（事件贡献）+ g（市场状态）----
# 2026-12 用户拍板：幅度从单一标量结果改为可归因的两项加法分解（不再往乘积里塞 y）：
#   预期幅度 = 事件项 α + 市场项 g(y)
# y = 建档时行情分档快照（market_regime：近 20 交易日涨跌 ±10% 判 up/range/down）。
# g = clip(MARKET_TERM_COEF × 近20交易日涨跌%, ±MARKET_TERM_CAP_PCT)：有界、可解释的
# 行情动量延续项（默认终局窗 30 自然日 ≈ 近 20 交易日），与 α 单位同为 %，直接相加。
# 经验初值、非实测；后续用台账 by_regime 分桶战绩校准。
MARKET_TERM_COEF = 0.3
MARKET_TERM_CAP_PCT = 4.0
# 方向保护（2026-12）：g 与研判方向相反时封顶——反向 g 最多吃掉事件项近端（方向承诺侧，
# bullish=下限 / bearish=上限）的比例；总区间不翻向（避免 bullish 研判在跌市被 g 拉成负幅度）。
# 同向 / 中性不封顶；封顶值向下截断（宁少不多）；经验初值、待台账校准。
MARKET_TERM_OPPOSING_CAP_RATIO = 0.7

# ---- 重大性判决策略 ----
# llm_primary(默认): LLM 独立重大性视图主导（2026-12 用户拍板「堵不如疏」彻底拆墙：分类/语境/
#               影响面/幅度强度全部交 LLM 语义字段，词表不参与主链路）；无视图时诚实降级为非重大
# rule_only:    无 LLM 离线降级——门槛只认规则词表分类打分（仅 llm 为空时启用）
MATERIALITY_POLICIES = ("rule_only", "llm_primary")
_env_policy = (os.getenv("MATERIALITY_POLICY") or "llm_primary").strip().lower()
if _env_policy not in MATERIALITY_POLICIES:
    logger.warning(f"[calibration] 未知环境变量 MATERIALITY_POLICY={_env_policy!r}，回落 llm_primary")
    _env_policy = "llm_primary"
MATERIALITY_POLICY = _env_policy


def normalize_materiality_policy(policy: str = None) -> str:
    """归一化重大性判决策略：缺省 → 默认策略；非法显式值告警并回落默认。"""
    if policy is None or not str(policy).strip():
        return MATERIALITY_POLICY
    p = str(policy).strip().lower()
    if p not in MATERIALITY_POLICIES:
        logger.warning(f"[calibration] 未知重大性判决策略 {policy!r}，回落 {MATERIALITY_POLICY}")
        return MATERIALITY_POLICY
    return p


# ---- 语义重大性口径（llm_primary 主链路，替代词表打分）----
# LLM materiality_view.confidence → 强度分（幅度 intensity 用）与不确定度（区间宽度用）
MATERIALITY_CONF_SCORE = {"high": 85, "medium": 60, "low": 30}
MATERIALITY_CONF_UNCERTAINTY = {"high": 0.0, "medium": 0.5, "low": 1.0}
# LLM materiality_view.impact_scope（影响面语义）→ 传导系数；未知按 company 档
IMPACT_SCOPE_TRANSMISSION = {"sector": 1.0, "industry": 0.8, "company": 0.5}
IMPACT_SCOPE_DEFAULT = 0.5
