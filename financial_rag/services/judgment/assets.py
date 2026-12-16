"""规则资产装载：事件基线表 / 关键词匹配器 / 门槛与权重 / 科创50 元信息。

词表资产（事件关键词 / 行业级措辞 / 未落地与未证实语境等，含公司名、行业名）
统一收拢在 data/dictionaries/lexicon.json（见 services/lexicon.py），本文件只做 re-export
与科创50 清单装载；打分见 rules.py，幅度见 magnitude.py，融合见 synthesize.py。
"""
import os
import json
import logging

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# 资产与常量
# ---------------------------------------------------------------------------

STAR50_PATH = os.path.normpath(os.path.join(
    os.path.dirname(__file__), "..", "..", "..", "data", "dictionaries", "star50_members.json"
))

# 数值口径统一收拢到 services/calibration.py（2026-12 用户拍板，默认值与收拢前逐字一致）；
# 本文件 re-export 保留既有常量名，旧 import 路径（judgment / rules / magnitude / synthesize）零破坏。
# 重大性硬门槛：低于此分不出温度、不建档
# 口径（不做个股映射后重算）：板块级事件裸命中即过（30+15=45）；
# 其他白名单事件门槛上浮 5 分（45），单个小比例/小额或泛泛行业措辞不再够格。
# 不能沿用旧的 55：那套分数里成分股命中占 20 分，抽掉后短重大快讯会漏判。
from financial_rag.services.calibration import (  # noqa: E402
    MAGNITUDE_CAP, MATERIALITY_THRESHOLD, W_KB, W_RULE_IN_SELF, W_SELF,
)

# 事件类型 / 板块级事件 / 关键词匹配器统一来自词表资产（data/dictionaries/lexicon.json）：
# 加公司名、行业名、事件关键词只改 JSON，不改源码；原常量名保留，旧 import 路径零破坏。
from financial_rag.services.lexicon import (  # noqa: E402
    EVENT_PATTERNS as _EVENT_PATTERNS,
    EVENT_TYPES,
    MOOT_RE as _MOOT_RE,
    SECTOR_LEVEL_EVENTS as _SECTOR_LEVEL,
    SECTOR_WORDING_RE as _SECTOR_WORDING_RE,
    UNCONFIRMED_RE as _UNCONFIRMED_RE,
)

_STAR50_CACHE: dict = {}

# ---------------------------------------------------------------------------
# 指数元信息 + 词典注入（清单不参与重大性/幅度计算）
# ---------------------------------------------------------------------------

def load_star50(path: str = STAR50_PATH) -> dict:
    """加载科创50 清单（惰性一次），只用于两件事：

    1. 指数元信息（index_name / index_code）
    2. 把成分股名注入词典，供实体识别与检索复用

    2026-12 起不做个股映射：members 不参与重大性计分，也不参与传导系数。
    清单缺失时返回空成员（诚实降级：不猜成分股）。
    """
    if _STAR50_CACHE:
        return _STAR50_CACHE

    meta, members, industry_keywords = {}, [], {}
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        meta = data.get("meta") or {}
        members = [m for m in (data.get("members") or [])
                 if isinstance(m, dict) and m.get("ts_code") and m.get("name")]
        industry_keywords = data.get("industry_keywords") or {}
    except FileNotFoundError:
        logger.warning(f"[Judgment] 科创50 清单不存在: {path}（映射降级为无命中）")
    except Exception as e:
        logger.warning(f"[Judgment] 科创50 清单加载失败: {e}")

    n = len(members)
    weight_pct = round(100.0 / n, 4) if n else 0.0
    name_map = {}
    for m in members:
        m["weight_pct"] = weight_pct
        name_map[m["name"]] = m["ts_code"]

    _STAR50_CACHE.update({
        "meta": meta, "members": members, "industry_keywords": industry_keywords,
        "name_map": name_map, "weight_pct": weight_pct,
    })

    # 注入词典：成分股名进入 stock_map / jieba，实体抽取与检索才能识别它们
    if name_map:
        try:
            from financial_rag.retrievers.dictionary_registry import get_registry
            get_registry().add_words(
                "stocks", {m["name"]: (m["ts_code"], m["name"]) for m in members},
                source="star50_members",
            )
        except Exception as e:
            logger.debug(f"[Judgment] 成分股注入词典跳过: {e}")

    logger.info(f"[Judgment] 科创50 清单: {n} 只，等权 {weight_pct}%，"
                f"官方={meta.get('authoritative', False)}")
    return _STAR50_CACHE
