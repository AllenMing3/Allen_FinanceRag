"""热门候选五因子综合排序分（纯数学加权，语义枚举来自 LLM 分类 schema）。

rank = 符合度 R(≤30) + 影响度 I(≤30) + 实时性 T(≤15) + 权威度 A(≤15) − 二手/噪音扣分 H(≤10)
仅用于同槽候选排序（不设门槛：灰区出口 / 空槽诚实缺席规则不变）。
- 符合度 R：置信度权重 × (0.6 基础 + 0.1×逐字关键要素数[≤3] + 0.1 核心类目录命中)
- 影响度 I：5×情绪强度(1~5)[≤25] + 2×(独特源数−1)[≤6] + 2 硬事件类别（政策/价格/产能/营收/融资）→ 封顶 30
- 实时性 T：当天稿平权满分 15（时间未验证封顶半档 7.5）；非当天旧闻按 15×exp(−age_h/12) 衰减；旧闻重炒（recycled）再 ×0.6
- 权威度 A：15×权威权重（official 1.0 / finance_media 0.85 / ai_tech_media 0.7 / portal 0.5 / unknown 0.3）
- 二手扣分 H：commentary/rumor 扣 6，clickbait 扣 4，primary 不扣
"""
from __future__ import annotations

import math
from datetime import datetime

from .schema import (
    AUTHORITY_DEFAULT,
    AUTHORITY_WEIGHT,
    CONF_WEIGHT,
    CONTENT_TYPE_DEFAULT,
    CONTENT_TYPE_PENALTY,
    CORE_CATEGORIES,
    HARD_CATEGORIES,
    RECENCY_TAU_H,
    RECYCLED_FACTOR,
    UNVERIFIED_RECENCY,
)


def rank_candidate(strength, terms_n: int, categories, sources, latest: datetime, now: datetime,
                   time_verified: bool = True, conf: str = "",
                   authority: str = AUTHORITY_DEFAULT, content_type: str = CONTENT_TYPE_DEFAULT,
                   recycled: bool = False):
    """热门候选综合排序分（0~100）+ 分项 + 可读说明。返回 (rank, parts, why)。"""
    cw = CONF_WEIGHT.get(str(conf or "").lower(), 0.75)
    cats = list(categories or [])
    core = any(c in CORE_CATEGORIES for c in cats)
    r = 30.0 * cw * min(1.0, 0.6 + 0.1 * min(3, max(0, int(terms_n))) + (0.1 if core else 0.0))
    raw_sources = {s.split("财经")[0].strip() or s for s in (sources or [])}
    hard = any(c in HARD_CATEGORIES for c in cats)
    i = min(30.0, 5.0 * max(1, min(5, int(strength)))
            + min(6.0, 2.0 * max(0, len(raw_sources) - 1)) + (2.0 if hard else 0.0))
    age_h = max(0.0, (now - latest).total_seconds() / 3600.0)
    if latest.date() == now.date():
        # 当天稿平权满分：只按日期区分新旧，避免上午 / 中午稿被几小时内的晚稿系统性压倒
        t = 15.0 if time_verified else UNVERIFIED_RECENCY
    else:
        decay = 15.0 * math.exp(-age_h / RECENCY_TAU_H)
        t = decay if time_verified else min(UNVERIFIED_RECENCY, decay)
    if recycled:
        t *= RECYCLED_FACTOR  # LLM 判旧闻重炒 / 盘点回顾：压时间旧闻再降一档
    auth = str(authority or AUTHORITY_DEFAULT).lower()
    auth_w = AUTHORITY_WEIGHT.get(auth, AUTHORITY_WEIGHT[AUTHORITY_DEFAULT])
    a = 15.0 * auth_w
    ctype = str(content_type or CONTENT_TYPE_DEFAULT).lower()
    h = CONTENT_TYPE_PENALTY.get(ctype, 0.0)
    rank = max(0.0, min(100.0, r + i + t + a - h))
    parts = {
        "relevance": round(r, 1), "impact": round(i, 1), "recency": round(t, 1),
        "authority": round(a, 1), "penalty": h,
        "authority_tier": auth if auth in AUTHORITY_WEIGHT else AUTHORITY_DEFAULT,
        "content_type": ctype if ctype in CONTENT_TYPE_PENALTY else CONTENT_TYPE_DEFAULT,
        "recycled": bool(recycled), "time_verified": bool(time_verified),
        "age_h": round(age_h, 1),
    }
    why = f"符合 {r:.1f} · 影响 {i:.1f} · 时效 {t:.1f} · 权威 {a:.1f}({parts['authority_tier']})"
    if h > 0:
        why += f" · 二手 -{h:.0f}({parts['content_type']})"
    return round(rank, 1), parts, why
