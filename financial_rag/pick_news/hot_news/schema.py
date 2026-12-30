"""热门四条 LLM 分类结果 schema（唯一真相源）。

字段名 / 枚举白名单 / 默认值 / 投票聚合策略 / 枚举→打分权重 只在这里声明一次：
- prompts/hot_news.py 的 HOT_NEWS_CLASSIFY_SYSTEM 由 tests/test_prompts_contract.py 对照本文件锁字段与枚举；
- classify.py 只做「请求 LLM → parse_items → aggregate_samples」，不再逐字段手写；
- score.py 的五因子权重全部取自本文件；
- service.py 消费聚合后的 dict，字段与默认值口径见 FIELDS。

解析原则：
- required 字段（is_ai / region / sentiment）缺失或非法 → 整条丢弃（视为该次采样没给出）；
- 其余字段缺失 / 非法 → 取字段 default（不静默丢新闻、不凭空制造灰区）；
- 多次采样投票平票取保守侧：is_ai→True、recycled→True、is_market_action→False（不静默丢），
  sentiment→neutral（进灰区）、region→international（与 prompt 口径一致），
  confidence→低档、authority→低权重档、content_type→高扣分档、event→空串（不参与同事件去重）。
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any, Dict, List, Tuple

from .text import collapse_ws, squash

# ===================== 枚举（也为打分权重键） =====================

REGIONS = ("domestic", "international")
SENTIMENTS = ("bullish", "bearish", "neutral")
CONFIDENCES = ("high", "medium", "low")
AUTHORITIES = ("official", "finance_media", "ai_tech_media", "portal", "unknown")
CONTENT_TYPES = ("primary", "commentary", "rumor", "clickbait")
# 固定内容标签（热门卡片透出；只做「是什么类型」轻量归类，不参与方向 / 地域 / 强度判断）
CATEGORIES = ("模型", "算法", "芯片", "算力", "政策", "营收", "融资", "产能", "价格", "合作", "人事", "终端")

# ===================== 枚举→权重映射（五因子排序分用） =====================
# rank = 符合度 R(≤30) + 影响度 I(≤30) + 实时性 T(≤15) + 权威度 A(≤15) − 二手/噪音扣分 H(≤10)
_CONF_WEIGHT = {"high": 1.0, "medium": 0.75, "low": 0.45}
_AUTHORITY_WEIGHT = {
    "official": 1.0, "finance_media": 0.85, "ai_tech_media": 0.7,
    "portal": 0.5, "unknown": 0.3,
}
_AUTHORITY_DEFAULT = "unknown"
_CONTENT_TYPE_PENALTY = {"primary": 0.0, "commentary": 6.0, "rumor": 6.0, "clickbait": 4.0}
_CONTENT_TYPE_DEFAULT = "primary"
_RECYCLED_FACTOR = 0.6
_CORE_CATEGORIES = {"芯片", "算力", "模型", "算法", "政策", "价格", "产能", "营收", "融资"}
_HARD_CATEGORIES = {"政策", "价格", "产能", "营收", "融资"}
_RECENCY_TAU_H = 12.0               # 非当天旧闻时效衰减半衰（当天稿在 score.py 平权满分）
_UNVERIFIED_RECENCY = 7.5           # 时间未验证封顶半档

# 公开给 score.py 的权重名（避免跨模块访问下划线常量）
CONF_WEIGHT = _CONF_WEIGHT
AUTHORITY_WEIGHT = _AUTHORITY_WEIGHT
AUTHORITY_DEFAULT = _AUTHORITY_DEFAULT
CONTENT_TYPE_PENALTY = _CONTENT_TYPE_PENALTY
CONTENT_TYPE_DEFAULT = _CONTENT_TYPE_DEFAULT
RECYCLED_FACTOR = _RECYCLED_FACTOR
CORE_CATEGORIES = _CORE_CATEGORIES
HARD_CATEGORIES = _HARD_CATEGORIES
RECENCY_TAU_H = _RECENCY_TAU_H
UNVERIFIED_RECENCY = _UNVERIFIED_RECENCY

_UNSET = object()
_INVALID = object()


# ===================== 字段表 =====================

@dataclass(frozen=True)
class FieldSpec:
    name: str
    kind: str                     # bool | enum | int_clamped | str | str_list | cat_list
    default: Any = None           # 解析缺失 / 非法时的默认值
    required: bool = False        # 缺失 / 非法 → 整条丢弃
    vote: str = "majority"        # majority | majority_fallback | median | union
    tie: str = "default"          # default | lowest_conf | lowest_authority | highest_penalty
    tie_default: Any = _UNSET     # 平票保守值（缺省 = default）
    values: Tuple[str, ...] = ()  # enum 白名单
    min_v: int = 0
    max_v: int = 0
    limit: int = 0                # str 截断长度 / union 取前 N
    collapse: bool = False        # str 是否把连续空白折叠为单空格


FIELDS: Tuple[FieldSpec, ...] = (
    FieldSpec("is_ai", "bool", default=False, required=True, tie_default=True),
    FieldSpec("is_market_action", "bool", default=False),
    FieldSpec("region", "enum", default="international", required=True, values=REGIONS),
    FieldSpec("sentiment", "enum", default="neutral", required=True, values=SENTIMENTS),
    FieldSpec("confidence", "enum", default="medium", values=CONFIDENCES, tie="lowest_conf"),
    FieldSpec("strength", "int_clamped", default=3, vote="median", min_v=1, max_v=5),
    FieldSpec("terms", "str_list", default=(), vote="union", limit=3),
    FieldSpec("reason", "str", default="", vote="majority_fallback", limit=100),
    FieldSpec("categories", "cat_list", default=(), vote="union", limit=3),
    FieldSpec("event", "str", default="", limit=40, collapse=True),
    FieldSpec("authority", "enum", default=AUTHORITY_DEFAULT, values=AUTHORITIES, tie="lowest_authority"),
    FieldSpec("content_type", "enum", default=CONTENT_TYPE_DEFAULT, values=CONTENT_TYPES,
              tie="highest_penalty"),
    FieldSpec("recycled", "bool", default=False, tie_default=True),
)


# ===================== 解析（单次 LLM 输出） =====================

def normalize_categories(raw) -> List[str]:
    """分类标签白名单校验：只收固定标签、去重保序、最多 3 个；非法 / 缺失 → 空列表。"""
    if isinstance(raw, str):
        raw = [raw]
    if not isinstance(raw, list):
        return []
    out: List[str] = []
    for v in raw:
        if not isinstance(v, str):
            continue
        c = v.strip()
        if c in CATEGORIES and c not in out:
            out.append(c)
        if len(out) >= 3:
            break
    return out


def verbatim_terms(terms, text: str) -> List[str]:
    """保留逐字出现在给定文本中的 LLM 关键要素词（程序逐字核验，虚构 / 改写的丢弃）。"""
    out: List[str] = []
    hay = squash(text)
    for t in terms or []:
        if not isinstance(t, str):
            continue
        w = collapse_ws(t)
        if not w or len(w) > 20:
            continue
        if squash(w) in hay and w not in out:
            out.append(w)
        if len(out) >= 3:
            break
    return out


def _parse_id(raw):
    if isinstance(raw, (bool, dict, list)):
        return None
    if isinstance(raw, float) and not raw.is_integer():
        return None
    try:
        return int(raw)
    except (TypeError, ValueError):
        return None


def _parse_value(spec: FieldSpec, raw):
    if spec.kind == "bool":
        return raw if isinstance(raw, bool) else _INVALID
    if spec.kind == "enum":
        v = raw.strip().lower() if isinstance(raw, str) else ""
        return v if v in spec.values else _INVALID
    if spec.kind == "int_clamped":
        if isinstance(raw, bool):
            return spec.default
        try:
            f = float(raw)
            if not math.isfinite(f):
                f = spec.default
        except (TypeError, ValueError):
            f = spec.default
        return max(spec.min_v, min(spec.max_v, int(round(f))))
    if spec.kind == "str":
        if not isinstance(raw, str):
            return _INVALID
        s = collapse_ws(raw) if spec.collapse else raw.strip()
        return s[:spec.limit] if spec.limit else s
    if spec.kind == "cat_list":
        return normalize_categories(raw)
    if spec.kind == "str_list":
        return list(raw) if isinstance(raw, list) else []
    return _INVALID


def _parse_record(it: Dict):
    rec: Dict[str, Any] = {}
    for spec in FIELDS:
        val = _parse_value(spec, it.get(spec.name))
        if val is _INVALID:
            if spec.required:
                return None
            val = list(spec.default) if spec.kind in ("str_list", "cat_list") else spec.default
        rec[spec.name] = val
    return rec


def parse_items(data, valid_ids) -> Dict[int, Dict]:
    """解析单次 LLM 分类输出（items 数组）→ {id: 分类结果}；非法条目丢弃。"""
    if not isinstance(data, dict) or not isinstance(data.get("items"), list):
        return {}
    out: Dict[int, Dict] = {}
    for it in data["items"]:
        if not isinstance(it, dict):
            continue
        idx = _parse_id(it.get("id"))
        if idx is None or idx not in valid_ids:
            continue  # 跨批串号 / 本批不存在的 id 丢弃
        rec = _parse_record(it)
        if rec is not None:
            out[idx] = rec
    return out


# ===================== 多次取样投票聚合 =====================

def _tie_value(spec: FieldSpec, winners):
    if winners:
        if spec.tie == "lowest_conf":
            return min(winners, key=lambda x: _CONF_WEIGHT.get(x, 0.75))
        if spec.tie == "lowest_authority":
            return min(winners, key=lambda x: _AUTHORITY_WEIGHT.get(x, 0.3))
        if spec.tie == "highest_penalty":
            return max(winners, key=lambda x: _CONTENT_TYPE_PENALTY.get(x, 0.0))
    if spec.tie_default is not _UNSET:
        return spec.tie_default
    return spec.default


def _majority(values, spec: FieldSpec):
    vals = list(values or [])
    total = len(vals)
    if not total:
        return _tie_value(spec, []), 0, 0
    counts: Dict = {}
    for v in vals:
        counts[v] = counts.get(v, 0) + 1
    top = max(counts.values())
    winners = [k for k, c in counts.items() if c == top]
    if len(winners) == 1:
        return winners[0], top, total
    return _tie_value(spec, winners), top, total


def _median(values, spec: FieldSpec):
    sv = sorted(
        max(spec.min_v, min(spec.max_v, int(v if v is not None else spec.default)))
        for v in values
    )
    n = len(sv)
    if n % 2:
        return sv[n // 2]
    return int(round((sv[n // 2 - 1] + sv[n // 2]) / 2.0))


def _vote_union(per_vote_lists, limit: int) -> List[str]:
    """列表字段聚合：字符串按出现票数降序（同票按首次出现顺序）取前 limit 个。"""
    counts: Dict[str, int] = {}
    order: List[str] = []
    for lst in per_vote_lists:
        for t in (lst or []):
            if not isinstance(t, str):
                continue
            if t not in counts:
                counts[t] = 0
                order.append(t)
            counts[t] += 1
    return sorted(order, key=lambda t: -counts[t])[:limit]


def _aggregate_one(votes: List[Dict]) -> Dict:
    if len(votes) == 1:
        rec = dict(votes[0])
        rec["votes_agree"], rec["votes_total"] = 1, 1
        return rec
    rec: Dict[str, Any] = {}
    s_top = s_total = 0
    for spec in FIELDS:
        vals = [v.get(spec.name) for v in votes]
        if spec.vote == "median":
            val = _median(vals, spec)
        elif spec.vote == "union":
            val = _vote_union(vals, spec.limit)
        else:
            val, top, total = _majority(vals, spec)
            if spec.vote == "majority_fallback" and not val:
                val = next((x for x in vals if x), spec.default)
            if spec.name == "sentiment":
                s_top, s_total = top, total
        rec[spec.name] = val
    rec["votes_agree"], rec["votes_total"] = s_top, s_total
    return rec


def aggregate_samples(maps: List[Dict[int, Dict]]) -> Dict[int, Dict]:
    """多次独立采样的分类结果 → 逐条逐字段按 FIELDS 声明的策略聚合。

    幂等：所有样本一致（或仅 1 票）时输出与原字段完全相同；
    每条附加 votes_agree/votes_total（sentiment 多数票一致度），供 heat_why 透明度展示。
    """
    order: List[int] = []
    seen = set()
    for m in maps:
        for idx in m:
            if idx not in seen:
                seen.add(idx)
                order.append(idx)
    return {idx: _aggregate_one([m[idx] for m in maps if idx in m]) for idx in order}
