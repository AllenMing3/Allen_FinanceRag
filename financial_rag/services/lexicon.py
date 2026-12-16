"""研判/筛选语义词表资产统一配置（关键词 / 公司名 / 行业名，单点可调）。

2026-12 用户拍板「不光是数字，关键词/公司名/行业名也要收」：
原先写死在 judgment/assets.py、judgment/rules.py、hot_news.py、assessment_fallback.py
里的事件关键词、行业级措辞、未落地/澄清/传闻语境、一手数据词、正负面情绪词、热门新闻的
AI 方向词 / 国内外主体（公司名）/ 地域词 / 搜索关键词，全部收进 data/dictionaries/lexicon.json。

分层原则（与 services/calibration.py 数值口径对称）：
- data/dictionaries/lexicon.json = 语义资产数据（关键词 / 公司名 / 行业名 / 幅度经验基线），
  加词改名只改 JSON、不改源码（重启生效）；
- 本文件 = 读取 + 结构校验 + 编译匹配器，只做数据装载，不承担业务评分逻辑；
- 各原模块保留既有常量名（re-export 编译结果），旧 import 路径与引用零破坏。

失败策略：文件缺失 / 解析失败 / 缺少必需段落 → 显式抛 RuntimeError（启动即暴露），
不静默降级成空词表——空词表会让重大性判定与热门筛选全部失真，比启动失败更危险。
"""
import json
import logging
import os
import re

logger = logging.getLogger(__name__)

LEXICON_PATH = os.path.normpath(os.path.join(
    os.path.dirname(__file__), "..", "..", "data", "dictionaries", "lexicon.json"
))

_REQUIRED_KEYS = (
    "event_types", "sector_level_events", "sector_wording", "moot",
    "unconfirmed", "clarification", "first_hand", "contradiction",
    "hot_news", "fallback",
)


def load_lexicon(path: str = None) -> dict:
    """读取词表资产 JSON 并校验必需段落（缺失/损坏显式报错，不给静默空表）。"""
    p = path or LEXICON_PATH
    try:
        with open(p, "r", encoding="utf-8") as f:
            data = json.load(f)
    except FileNotFoundError as e:
        raise RuntimeError(f"[lexicon] 词表资产不存在: {p}") from e
    except Exception as e:
        raise RuntimeError(f"[lexicon] 词表资产解析失败: {p}: {e}") from e
    if not isinstance(data, dict):
        raise RuntimeError(f"[lexicon] 词表资产应为 JSON 对象: {p}")
    missing = [k for k in _REQUIRED_KEYS if k not in data]
    if missing:
        raise RuntimeError(f"[lexicon] 词表资产缺少必需段落 {missing}: {p}")
    return data


_RAW = load_lexicon()


# ---------------------------------------------------------------------------
# 正则编译（语义结构留在代码，词表数据来自 JSON）
# ---------------------------------------------------------------------------

def kw_pattern(words: list) -> re.Pattern:
    """关键词 → 正则：英文词加字母边界防子串误命中（order 不误中 border），忽略大小写。"""
    parts = []
    for w in words:
        esc = re.escape(w)
        if re.search(r"[A-Za-z]", w):
            parts.append(r"(?<![A-Za-z])" + esc + r"(?![A-Za-z])")
        else:
            parts.append(esc)
    return re.compile("|".join(parts), re.IGNORECASE)


def _with_en(parts: list, en_patterns: list) -> re.Pattern:
    """中文词 + 英文短语正则（统一字母边界）组合为一个忽略大小写的匹配器。"""
    en_group = r"(?<![A-Za-z])(?:" + "|".join(en_patterns) + r")(?![A-Za-z])"
    return re.compile("|".join(list(parts) + [en_group]), re.IGNORECASE)


def _prefix_alternatives(prefix_verbs: dict) -> list:
    """「拟/计划 + 动词」类前缀结构 → 正则分支（如 拟(?:收购|投资|...)）。"""
    return [f"{prefix}(?:{'|'.join(verbs)})" for prefix, verbs in prefix_verbs.items()]


# ---------------------------------------------------------------------------
# 研判：事件分类与重大性规则词表
# ---------------------------------------------------------------------------

# 事件类型 → (中文名, 识别关键词, 指数幅度经验基线绝对值区间 %)
# 基线是自研评判资产（经验值，非实测），符号由 LLM verdict 决定
EVENT_TYPES = {
    k: (v.get("label", k), list(v.get("keywords") or []),
        tuple(v.get("baseline") or (0.0, 0.0)))
    for k, v in _RAW["event_types"].items()
}

# 板块级事件：影响整个板块而非单一公司，重大性额外加分、传导按满档计
SECTOR_LEVEL_EVENTS = set(_RAW["sector_level_events"])

EVENT_PATTERNS = {
    k: kw_pattern(v[1]) for k, v in EVENT_TYPES.items() if v[1]
}

_SECTOR_WORDING = _RAW["sector_wording"]
SECTOR_WORDING_ZH = list(_SECTOR_WORDING.get("zh") or [])
SECTOR_WORDING_EN_PATTERNS = list(_SECTOR_WORDING.get("en_patterns") or [])
# 行业级措辞：明确指向全行业影响面的措辞（裸「行业」太泛，不收）
SECTOR_WORDING_RE = _with_en(SECTOR_WORDING_ZH, SECTOR_WORDING_EN_PATTERNS)

_MOOT = _RAW["moot"]
MOOT_PHRASES = list(_MOOT.get("phrases") or [])
MOOT_PREFIX_VERBS = dict(_MOOT.get("prefix_verbs") or {})
MOOT_EN_PATTERNS = list(_MOOT.get("en_patterns") or [])
# 未落地语境：拟议/草案/计划类表述——事件尚未正式落地，重大性应降级
# （"征求意见稿"/"计划收购" ≠ 政策落地/交易完成；注意排除「行动计划」等正式文件名）
MOOT_RE = _with_en(list(MOOT_PHRASES) + _prefix_alternatives(MOOT_PREFIX_VERBS),
                   MOOT_EN_PATTERNS)

_UNCONFIRMED = _RAW["unconfirmed"]
UNCONFIRMED_PHRASES = list(_UNCONFIRMED.get("phrases") or [])
UNCONFIRMED_EN_PATTERNS = list(_UNCONFIRMED.get("en_patterns") or [])
# 强未证实语境（传闻/拟议/草案/征求意见）：契约侧要求 verdict_grade 最高 minor、置信度降档
UNCONFIRMED_RE = _with_en(UNCONFIRMED_PHRASES, UNCONFIRMED_EN_PATTERNS)

_CLARIFICATION = _RAW["clarification"]
CLARIFICATION_PHRASES = list(_CLARIFICATION.get("phrases") or [])
CLARIFICATION_EN_PATTERNS = list(_CLARIFICATION.get("en_patterns") or [])
# 澄清/否认/传闻语境：事件未经证实，重大性应降级（"公司澄清被制裁传闻" ≠ 制裁落地）
CLARIFICATION_RE = _with_en(CLARIFICATION_PHRASES, CLARIFICATION_EN_PATTERNS)

FIRST_HAND_KEYWORDS = list(_RAW["first_hand"])
FIRST_HAND_RE = re.compile("|".join(FIRST_HAND_KEYWORDS))

_CONTRADICTION = _RAW["contradiction"]
CONTRADICTION_POSITIVE = list(_CONTRADICTION.get("positive") or [])
CONTRADICTION_NEGATIVE = list(_CONTRADICTION.get("negative") or [])
# KB 与新闻方向矛盾判定用的正负面词（只降置信度，不翻转方向）
CONTRADICTION_POS_RE = re.compile("|".join(CONTRADICTION_POSITIVE))
CONTRADICTION_NEG_RE = re.compile("|".join(CONTRADICTION_NEGATIVE))


# ---------------------------------------------------------------------------
# 今日热门四条：AI 方向词 / 地域主体（公司名、机构）/ 情绪词 / 搜索关键词
# ---------------------------------------------------------------------------

_HOT = _RAW["hot_news"]
HOT_EM_KEYWORDS = [tuple(x) for x in (_HOT.get("em_keywords") or [])]
HOT_INTL_STRONG = list(_HOT.get("intl_strong") or [])
HOT_INTL_WEAK = list(_HOT.get("intl_weak") or [])
HOT_DOM_STRONG = list(_HOT.get("dom_strong") or [])
HOT_DOM_WEAK = list(_HOT.get("dom_weak") or [])
HOT_BULL_STRONG = list(_HOT.get("bull_strong") or [])
HOT_BULL_WEAK = list(_HOT.get("bull_weak") or [])
HOT_BEAR_STRONG = list(_HOT.get("bear_strong") or [])
HOT_BEAR_WEAK = list(_HOT.get("bear_weak") or [])
HOT_AI_TERMS = list(_HOT.get("ai_terms") or [])
HOT_REGION_SUPPRESS = list(_HOT.get("region_suppress") or [])


# ---------------------------------------------------------------------------
# 降级启发式研判（无 LLM 兜底）
# ---------------------------------------------------------------------------

FALLBACK_POSITIVE_KW = list(_RAW["fallback"].get("positive") or [])
FALLBACK_NEGATIVE_KW = list(_RAW["fallback"].get("negative") or [])
