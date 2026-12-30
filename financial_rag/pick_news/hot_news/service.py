"""热门四条门面服务：缓存 → 采集 → 建池（时间/窗口/时段配额）→ 聚类 → LLM 分类 → 打分分桶 → 选槽 → 响应组装。

语义判断全部来自 LLM 分类 schema（schema.py 的字段/枚举/权重）；无 LLM 或候选无分类结果时
诚实空槽（不占槽、不提供规则词典降级）。结构性确定性过滤（URL/UGC/时间/去重/聚类/事件归并）
保留在这一层与 collect.py。
"""
from __future__ import annotations

import logging
import math
import re
import threading
import time
from datetime import datetime, timedelta
from typing import Dict, List, Tuple

from . import classify, collect, schema, score
from .cluster import cluster
from .text import norm, parse_time, sim_big

logger = logging.getLogger(__name__)

_CACHE: Dict[str, object] = {"ts": 0.0, "data": None}
_CACHE_TTL = 600.0  # 10 分钟缓存，避免反复抓外部源
_CACHE_LOCK = threading.Lock()  # ts/llm/data 同写同读，避免并发下键间不一致
_SLOT_META = [
    ("dom_bull", "domestic", "bullish", "国内 · 利好"),
    ("dom_bear", "domestic", "bearish", "国内 · 利空"),
    ("intl_bull", "international", "bullish", "国际 · 利好"),
    ("intl_bear", "international", "bearish", "国际 · 利空"),
]
_NO_LLM_REASON = "未配置 LLM，热门四条只做 LLM 语义分类（不提供规则降级）；配置 LLM 后可点按钮重抓"
_QUOTA_BUCKET_H = 3      # 时段桶宽：3 小时一桶（全天 8 桶）
_QUOTA_PER_BUCKET = 36   # 单桶总名额（桶内按源条数占比分配，每源保底 1 条）
_RECALL_RATIO = 0.7      # 每源名额内最多 70% 优先给 AI/芯片召回词命中稿，余下按时间均匀兜底
# 召回词只决定「哪些稿进 LLM 候选池」（召回阶段），语义判断仍全交 LLM 分类，不做规则降级
_RECALL_KW = re.compile(
    r"AI|人工智能|大模型|大语言|模型|芯片|半导体|晶圆|光刻|算力|智算|数据中心|"
    r"GPU|英伟达|NVIDIA|台积电|寒武纪|昇腾|OpenAI|Anthropic|Gemini|Claude|GPT|"
    r"机器人|智能体|自动驾驶|智驾|HBM|存储|服务器",
    re.I,
)


def _even_sample(items: List[Dict], k: int) -> List[Dict]:
    """保持原顺序等距抽 k 条（覆盖该桶首尾时段）。"""
    n = len(items)
    if k <= 0:
        return []
    if n <= k:
        return list(items)
    if k == 1:
        return [items[n // 2]]
    step = (n - 1) / (k - 1)
    return [items[int(round(i * step))] for i in range(k)]


def _recall_hit(it: Dict) -> bool:
    """标题 / 摘要前 120 字命中 AI/芯片/算力召回词"""
    text = (it.get("title") or "") + " " + (it.get("content") or "")[:120]
    return bool(_RECALL_KW.search(text))


def _pick_source_items(items: List[Dict], k: int) -> List[Dict]:
    """单源时段桶内选 k 条：召回词命中稿优先（最多 ceil(k×70%)，命中稿内时间均匀抽），
    其余名额从非命中稿里时间均匀兜底（新事件仍有机会进 LLM），非命中稿不足才用剩余命中稿补满。"""
    if k <= 0 or not items:
        return []
    ordered = sorted(items, key=lambda x: x["_dt"])
    if len(ordered) <= k:
        return ordered
    hits = [x for x in ordered if _recall_hit(x)]
    hit_ids = {id(x) for x in hits}
    others = [x for x in ordered if id(x) not in hit_ids]
    n_hit = min(len(hits), math.ceil(k * _RECALL_RATIO))
    picked = _even_sample(hits, n_hit) if n_hit else []
    need = k - len(picked)
    if need > 0:
        take_other = min(len(others), need)
        picked.extend(_even_sample(others, take_other))
        need -= take_other
    if need > 0:  # 非命中稿不足：用剩余命中稿补满
        picked_ids = {id(x) for x in picked}
        picked.extend(_even_sample([x for x in hits if id(x) not in picked_ids], need))
    return picked


def _bucket_allocation(counts: Dict[str, int], quota: int) -> Dict[str, int]:
    """桶内名额分配：总数 ≤ quota 全保留；否则按源条数占比最大余数法分配（每源保底 1）。"""
    total = sum(counts.values())
    if total <= quota:
        return dict(counts)
    if len(counts) >= quota:  # 源数 ≥ 名额：按条数降序各 1 条
        top = sorted(counts, key=lambda s: (-counts[s], s))[:quota]
        return {s: (1 if s in top else 0) for s in counts}
    raw = {s: quota * n / total for s, n in counts.items()}
    alloc = {s: min(counts[s], max(1, int(raw[s]))) for s in counts}
    while sum(alloc.values()) > quota:  # 保底 1 导致超名额：从最大源削减
        s_big = max(alloc, key=lambda s: (alloc[s], counts[s]))
        alloc[s_big] -= 1
    left = quota - sum(alloc.values())
    order = sorted(counts, key=lambda s: (-(raw[s] - int(raw[s])), -counts[s], s))
    while left > 0:
        moved = False
        for s in order:
            if left <= 0:
                break
            if alloc[s] < counts[s]:
                alloc[s] += 1
                left -= 1
                moved = True
        if not moved:
            break
    return alloc


def _apply_hour_quota(items: List[Dict]) -> List[Dict]:
    """时段配额：按 (日期, 3 小时) 分桶，桶内名额（≤36）按源条数占比分配（每源保底 1），
    各源名额内召回词命中稿优先召回（≤70% 名额），余下名额时间均匀抽样。

    白天时段只有新浪快讯（全天量）独供，拿满 36 条/桶（与晚间多源同权占满桶名额），
    防晚间多源高密度稿把上午 / 中午 / 凌晨稿挤出候选池；总量 ≤288（8 桶 × 36），LLM 预算可控。
    """
    buckets: Dict[Tuple, Dict[str, List[Dict]]] = {}
    for it in items:
        dt = it["_dt"]
        key = (dt.date(), dt.hour // _QUOTA_BUCKET_H)
        src = str(it.get("source") or "").strip() or "未知"
        buckets.setdefault(key, {}).setdefault(src, []).append(it)
    out: List[Dict] = []
    for key in sorted(buckets):
        bucket = buckets[key]
        alloc = _bucket_allocation({s: len(v) for s, v in bucket.items()}, _QUOTA_PER_BUCKET)
        for src, lst in bucket.items():
            k = alloc.get(src, 0)
            if k > 0:
                out.extend(_pick_source_items(lst, k))
    # 只筛选不重排：保持输入顺序（主池在前、联网补充在后），下游聚类代表条不受源名排序影响
    pos = {id(it): i for i, it in enumerate(items)}
    out.sort(key=lambda x: pos[id(x)])
    return out


def _build_pool(raw: List[Dict], now: datetime) -> Tuple[int, List[Dict], str]:
    """时间解析 + UGC/聚合标题结构性过滤 → 窗口选择 → 时段配额 → (raw_count, pool, window)。"""
    today = now.date()
    parsed: List[Dict] = []
    for it in raw:
        dt = parse_time(it.get("publish_time"))
        title = (it.get("title") or "").strip()
        if (not title or dt is None or collect.is_ugc_url(it.get("url") or "")
                or collect.is_agg_title(title)):
            continue
        parsed.append({**it, "_dt": dt})
    today_items = [x for x in parsed if x["_dt"].date() == today]
    if len(today_items) >= 12:
        return len(parsed), _apply_hour_quota(today_items), f"今日 {today.strftime('%m-%d')}"
    cut = now - timedelta(hours=24)
    return len(parsed), _apply_hour_quota([x for x in parsed if x["_dt"] >= cut]), "近 24 小时"


def _score_candidates(clusters: List[Dict], outcome, now: datetime):
    """语义过滤（is_market_action / is_ai）→ 灰区出口 → 五因子打分 → 按 (region, sentiment) 分桶。

    返回 (buckets, gray, ai_events, market_action_llm)。
    无分类结果（无 LLM / 调用失败）的候选不占槽，不提供规则降级。
    """
    buckets: Dict[Tuple[str, str], List[Dict]] = {}
    gray: List[Dict] = []
    ai_events = 0
    market_action_llm = 0
    for ci, c in enumerate(clusters):
        if ci in outcome.stage1_dropped:
            continue  # 粗筛明确判定与 AI/芯片/算力产业链无关
        cls = outcome.llm_map.get(ci)
        if cls is None:
            continue  # 无分类结果：诚实缺席，不占槽
        if cls.get("is_market_action"):
            market_action_llm += 1
            logger.debug(f"[hot-news] LLM 判盘面表现类过滤: {c['title'][:40]}")
            continue  # schema 语义字段：当天盘面表现/交易行为类无产业增量，不进候选
        if not cls["is_ai"]:
            continue  # 非 AI / 芯片方向：对科创50 综合影响有限，不进候选
        ai_events += 1
        conf = cls.get("confidence") or "medium"
        event = cls.get("event") or ""
        matched = schema.verbatim_terms(cls.get("terms"), c["title"] + " " + c["content"])
        cats = cls.get("categories") or []
        authority = cls.get("authority") or schema.AUTHORITY_DEFAULT
        content_type = cls.get("content_type") or schema.CONTENT_TYPE_DEFAULT
        recycled = bool(cls.get("recycled"))
        # 灰区合法出口：方向不可判（neutral）或低置信（low）不占 4 槽，进 gray 透出供审计
        gray_why = "方向不可判（neutral）" if cls["sentiment"] == "neutral" else (
            "低置信（low）" if conf == "low" else "")
        if gray_why:
            gray.append({
                "title": c["title"],
                "source": " / ".join(sorted(c["sources"])),
                "publish_time": c["latest"].strftime("%Y-%m-%d %H:%M"),
                "url": c["url"],
                "region": cls["region"],
                "sentiment": cls["sentiment"],
                "confidence": conf,
                "terms": matched,
                "categories": cats,
                "reason": cls.get("reason") or "",
                "gray_reason": gray_why,
            })
            continue
        region = cls["region"]
        sent = cls["sentiment"]
        strength = cls["strength"]
        raw_sources = {s.split("财经")[0].strip() or s for s in c["sources"]}
        heat, rank_parts, rank_why = score.rank_candidate(
            strength, len(matched), cats, c["sources"], c["latest"], now,
            time_verified=c.get("time_verified", True), conf=conf,
            authority=authority, content_type=content_type, recycled=recycled,
        )
        why = [rank_why]
        if len(raw_sources) > 1:
            why.append(f"{len(raw_sources)} 源共现")
        if cls.get("votes_total", 0) >= 2:
            why.append(f"{cls['votes_total']} 次取样 {cls['votes_agree']}/{cls['votes_total']} 一致")
        if matched:
            why.append("关键要素 " + "/".join(matched[:2]))
        if cls.get("reason"):
            why.append(cls["reason"])
        c.update({
            "region": region, "sentiment": sent, "heat": heat,
            "heat_why": " · ".join(why) or rank_why,
            "rank_parts": rank_parts,
            "classifier": "llm",
            "confidence": conf,
            "categories": cats,
            "event": event,
            "sampling_votes": (f"{cls.get('votes_agree')}/{cls.get('votes_total')}"
                               if cls.get("votes_total") else ""),
        })
        buckets.setdefault((region, sent), []).append(c)
    return buckets, gray, ai_events, market_action_llm


def _pick_slots(buckets: Dict[Tuple[str, str], List[Dict]], llm_available: bool) -> List[Dict]:
    """按 2×2 槽位取最高分候选：同 event 归并名最多占 1 槽 + bigram 相似去重；无则诚实空槽。"""
    picked: List[Dict] = []
    picked_events: set = set()
    slots: List[Dict] = []
    for key, region, sent, label in _SLOT_META:
        cands = sorted(buckets.get((region, sent), []),
                       key=lambda c: (-c["heat"], -c["latest"].timestamp()))
        chosen = None
        for c in cands:
            # 同一事件（LLM 事件归并名相同）在热门四条里最多占 1 槽，不同媒体/角度的重复报道不占两槽
            ev_n = norm(c.get("event") or "")
            if ev_n and ev_n in picked_events:
                continue
            if any(sim_big(c["big"], p["big"]) >= 0.5 for p in picked):
                continue  # 与已选槽同事件：跳过，避免四条其实是同一件事
            chosen = c
            break
        if chosen:
            picked.append(chosen)
            ev_n = norm(chosen.get("event") or "")
            if ev_n:
                picked_events.add(ev_n)
            slots.append({
                "key": key, "region": region, "sentiment": sent, "label": label, "reason": "",
                "item": {
                    "title": chosen["title"],
                    "content": chosen["content"],
                    "source": " / ".join(sorted(chosen["sources"])),
                    "publish_time": chosen["latest"].strftime("%Y-%m-%d %H:%M"),
                    "url": chosen["url"],
                    "region": region,
                    "sentiment": sent,
                    "heat": chosen["heat"],
                    "heat_why": chosen["heat_why"],
                    "rank_parts": chosen.get("rank_parts") or {},
                    "classifier": "llm",
                    "confidence": chosen.get("confidence", ""),
                    "categories": chosen.get("categories") or [],
                    "sampling_votes": chosen.get("sampling_votes", ""),
                },
            })
        else:
            reason = (f"今天抓到的 AI/芯片新闻里暂无「{label.replace(' · ', '')}」达标样本，"
                      f"可点按钮重抓或直接粘贴新闻") if llm_available else _NO_LLM_REASON
            slots.append({
                "key": key, "region": region, "sentiment": sent, "label": label,
                "item": None, "reason": reason,
            })
    return slots


def fetch_hot_quad(refresh: bool = False, llm=None) -> Dict:
    """抓今日热门四条（AI/芯片方向，2×2：国内/国际 × 利好/利空）。带 10 分钟进程内缓存。

    llm：给定则走 LLM 两阶段语义分类（schema 字段）；None 或全部调用失败时诚实空槽
    （不占槽、不提供规则词典降级）。
    """
    now_ts = time.time()
    cached_data = None
    with _CACHE_LOCK:
        if (not refresh and _CACHE["data"] and now_ts - _CACHE["ts"] < _CACHE_TTL
                and _CACHE.get("llm") == bool(llm)):
            cached_data = dict(_CACHE["data"])
    if cached_data is not None:
        cached_data["cached"] = True
        return cached_data

    raw, source = collect.collect_all(llm)
    now = datetime.now()
    raw_count, pool, window = _build_pool(raw, now)
    clusters = cluster(pool)
    outcome = classify.run_classification(llm, clusters)
    buckets, gray, ai_events, market_action_llm = _score_candidates(clusters, outcome, now)
    slots = _pick_slots(buckets, llm_available=bool(llm))

    data = {
        "date": now.date().isoformat(),
        "window": window,
        "fetched_at": now.strftime("%Y-%m-%d %H:%M:%S"),
        "raw_count": raw_count,
        "pool_size": len(clusters),
        "market_action_llm_filtered": market_action_llm,
        "ai_size": ai_events,
        "scored_size": sum(len(v) for v in buckets.values()),
        "source": source,
        "classifier": "llm" if outcome.llm_map else "none",
        "llm_classified": len(outcome.llm_map),
        "llm_sampling": {"samples": classify.SAMPLE_COUNT, "temperature": classify.SAMPLE_TEMPERATURE},
        "gray": gray,
        "cached": False,
        "slots": slots,
    }
    if source == "mock":
        logger.info(f"[hot-news] mock 模式返回：{sum(1 for s in slots if s['item'])}/4 槽有候选")
    else:
        logger.info(f"[hot-news] 原始 {raw_count} 条 → 时段配额后 {len(pool)} 条 → 聚类 {len(clusters)} 事件 → "
                    f"LLM 判盘面表现 {market_action_llm} 条 → AI/芯片 {ai_events} 条 → "
                    f"{data['scored_size']} 条带方向 · 灰区 {len(gray)} 条 → "
                    f"{sum(1 for s in slots if s['item'])}/4 槽命中"
                    f"（分类器={data['classifier']}，LLM 判定 {len(outcome.llm_map)}/{len(clusters)}，"
                    f"粗筛剔除 {len(outcome.stage1_dropped)}）")
    with _CACHE_LOCK:
        _CACHE["ts"] = now_ts
        # 全批失败不标记 llm 缓存（空结果不占 10 分钟缓存，下次请求可重试）
        _CACHE["llm"] = bool(llm) and (not clusters or bool(outcome.llm_map))
        _CACHE["data"] = data
    return data
