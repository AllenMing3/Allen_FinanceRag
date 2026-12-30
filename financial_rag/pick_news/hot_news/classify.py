"""热门四条 LLM 两阶段语义分类：一阶段粗筛 ids（省 token）→ 二阶段完整分类。

- 粗筛（filter_ids）：候选多时先按 60 条/批 只回 {"ids":[...]}（极短输出），挑出与 AI/芯片/算力
  产业链相关的 id；调用失败 / 超时 / 输出非法 → 保留该批（宁多勿漏，不静默丢新闻）；
- 细分类（classify_batch）：只对入选候选按 10 条/批 做完整分类（10 条/批 ~1600 tokens 稳定成功）；
  每批独立采样 SAMPLE_COUNT 次（temperature 非零），逐次解析后按 schema.py 的 FIELDS 投票聚合；
  单次采样失败只是少一票；全部采样失败 → 本批无分类结果（调用方不占槽，诚实缺席）。

字段解析 / 票聚合口径全部由 schema.py 驱动，本模块只管「请求 LLM → 解析 → 聚合」。
"""
from __future__ import annotations

import json
import logging
from concurrent.futures import ThreadPoolExecutor, wait
from dataclasses import dataclass, field
from typing import Dict, List, Set

from .schema import aggregate_samples, parse_items

logger = logging.getLogger(__name__)

_BATCH_SIZE = 10
_MAX_WORKERS = 10          # 细分类并发：实测入选约 80 条→9 批一波跑完（不拖第二波）
_JSON_RETRIES = 1          # JSON 解析失败最多重试 1 次（内部 API 重试另计）
_TOTAL_TIMEOUT = 40.0      # 细分类全部批次总等待上限（秒）：三次取样 ×3 调用量，放宽到 40s
_MAX_TOKENS = 3000         # 10 条/批实测 ~1600 tokens，留充足余量防截断
SAMPLE_COUNT = 3           # 细分类独立采样次数（单次 top1 不可靠，三次取样投票聚合）
SAMPLE_TEMPERATURE = 0.5   # 三次独立取样必须非零温度
_FILTER_BATCH_SIZE = 60
_FILTER_MAX_WORKERS = 4
_FILTER_TOTAL_TIMEOUT = 8.0  # 粗筛总等待上限（秒）：超时批保留全部候选
_FILTER_MAX_TOKENS = 400     # 只回 id 列表，极短输出
_FILTER_MIN_CLUSTERS = 40    # 候选少于此数不走粗筛，直接完整分类


def filter_ids(llm, batch: List[Dict]):
    """LLM 一阶段粗筛：返回与 AI/芯片/算力产业链相关的候选 id 集合（极短输出，只回 ids）。

    调用失败 / 输出非法 / 缺 ids 数组返回 None → 调用方保留该批全部 id（宁多勿漏，不静默丢新闻）。
    """
    if not llm or not batch:
        return None
    try:
        from financial_rag.llm.hook import llm_json
        from financial_rag.prompts import HOT_NEWS_FILTER_SYSTEM, HOT_NEWS_FILTER_USER
        data = llm_json(
            HOT_NEWS_FILTER_USER.format(items=json.dumps(batch, ensure_ascii=False)),
            llm=llm,
            system=HOT_NEWS_FILTER_SYSTEM,
            temperature=0.0, max_tokens=_FILTER_MAX_TOKENS, use_cache=False,
            max_json_retries=0,
        )
    except Exception as e:
        logger.warning(f"[hot-news] LLM 粗筛调用失败，保留该批全部候选: {e}")
        return None
    if not isinstance(data, dict) or not isinstance(data.get("ids"), list):
        logger.warning("[hot-news] LLM 粗筛输出非法（缺少 ids 数组），保留该批全部候选")
        return None
    valid_ids = {b.get("id") for b in batch if isinstance(b, dict)}
    out = set()
    for raw_id in data["ids"]:
        if isinstance(raw_id, (bool, dict, list)):
            continue
        if isinstance(raw_id, float) and not raw_id.is_integer():
            continue
        try:
            idx = int(raw_id)
        except (TypeError, ValueError):
            continue
        if idx in valid_ids:
            out.add(idx)
    return out


def classify_batch(llm, batch: List[Dict]) -> Dict[int, Dict]:
    """LLM 批量分类候选聚类：每批独立采样 SAMPLE_COUNT 次 + schema 逐字段投票聚合。

    返回 {id: schema.FIELDS 字段 + votes_agree/votes_total}；单次采样失败只是少一票
    （不足 3 票仍按可用票聚合）；全部失败返回空 dict（该批无分类结果 → 候选不占槽）。
    """
    if not llm or not batch:
        return {}
    try:
        from financial_rag.llm.hook import llm_json
        from financial_rag.prompts import HOT_NEWS_CLASSIFY_SYSTEM, HOT_NEWS_CLASSIFY_USER
    except Exception as e:
        logger.warning(f"[hot-news] LLM 分类依赖导入失败，本批无分类结果: {e}")
        return {}
    valid_ids = {b.get("id") for b in batch if isinstance(b, dict)}
    user_msg = HOT_NEWS_CLASSIFY_USER.format(items=json.dumps(batch, ensure_ascii=False))
    maps: List[Dict[int, Dict]] = []
    for i in range(SAMPLE_COUNT):
        try:
            data = llm_json(
                user_msg, llm=llm, system=HOT_NEWS_CLASSIFY_SYSTEM,
                temperature=SAMPLE_TEMPERATURE, max_tokens=_MAX_TOKENS,
                use_cache=False, max_json_retries=_JSON_RETRIES,
            )
        except Exception as e:
            logger.warning(f"[hot-news] LLM 分类采样 {i + 1}/{SAMPLE_COUNT} 调用失败（跳过该票）: {e}")
            continue
        if not isinstance(data, dict) or not isinstance(data.get("items"), list):
            logger.warning(f"[hot-news] LLM 分类采样 {i + 1}/{SAMPLE_COUNT} 输出非法（缺少 items 数组），跳过该票")
            continue
        parsed = parse_items(data, valid_ids)
        if parsed:
            maps.append(parsed)
    if not maps:
        logger.warning("[hot-news] LLM 分类全部采样失败，本批无分类结果")
        return {}
    return aggregate_samples(maps)


@dataclass
class ClassifyOutcome:
    llm_map: Dict[int, Dict] = field(default_factory=dict)
    stage1_dropped: Set[int] = field(default_factory=set)


def run_classification(llm, clusters: List[Dict]) -> ClassifyOutcome:
    """两阶段分类编排：候选 >40 条先粗筛 ids，再对入选候选按批完整分类（批次并发 + 总超时）。

    粗筛失败 / 超时 / 非法 → 保留该批全部候选；细分类失败 / 超时 → 该批无结果（不占槽）。
    无 llm 或空候选直接返回空 outcome。
    """
    llm_map: Dict[int, Dict] = {}
    stage1_dropped: Set[int] = set()
    if not llm or not clusters:
        return ClassifyOutcome()
    candidate_ids = list(range(len(clusters)))
    if len(clusters) > _FILTER_MIN_CLUSTERS:
        filter_batches = [
            [{"id": idx, "title": clusters[idx]["title"],
              "summary": clusters[idx]["content"][:120]}
             for idx in range(start, min(start + _FILTER_BATCH_SIZE, len(clusters)))]
            for start in range(0, len(clusters), _FILTER_BATCH_SIZE)
        ]
        f_ex = ThreadPoolExecutor(max_workers=min(_FILTER_MAX_WORKERS, len(filter_batches)))
        kept_ids: Set[int] = set()
        try:
            f_futs = [f_ex.submit(filter_ids, llm, payload) for payload in filter_batches]
            f_done, f_not_done = wait(f_futs, timeout=_FILTER_TOTAL_TIMEOUT)
            if f_not_done:
                logger.warning(f"[hot-news] LLM 粗筛 {len(f_not_done)}/{len(f_futs)} 批超时"
                               f"（>{_FILTER_TOTAL_TIMEOUT:.0f}s），超时批保留全部候选")
            for payload, fut in zip(filter_batches, f_futs):
                if fut not in f_done:
                    kept_ids.update(p["id"] for p in payload)
                    continue
                try:
                    ids = fut.result()
                except Exception as e:
                    logger.warning(f"[hot-news] LLM 粗筛批次异常，保留该批候选: {e}")
                    ids = None
                kept_ids.update((p["id"] for p in payload) if ids is None else ids)
        finally:
            f_ex.shutdown(wait=False, cancel_futures=True)
        stage1_dropped = {idx for idx in range(len(clusters)) if idx not in kept_ids}
        candidate_ids = [idx for idx in range(len(clusters)) if idx in kept_ids]
        logger.info(f"[hot-news] LLM 粗筛: {len(clusters)} → {len(candidate_ids)} 条候选")
    class_batches = [
        [{"id": idx, "title": clusters[idx]["title"],
          "summary": clusters[idx]["content"][:240],
          "sources": sorted(clusters[idx]["sources"])[:4]}
         for idx in candidate_ids[start:start + _BATCH_SIZE]]
        for start in range(0, len(candidate_ids), _BATCH_SIZE)
    ]
    if class_batches:
        ex = ThreadPoolExecutor(max_workers=min(_MAX_WORKERS, len(class_batches)))
        try:
            futs = [ex.submit(classify_batch, llm, payload) for payload in class_batches]
            done, not_done = wait(futs, timeout=_TOTAL_TIMEOUT)
            if not_done:
                logger.warning(f"[hot-news] LLM 分类 {len(not_done)}/{len(futs)} 批超时"
                               f"（>{_TOTAL_TIMEOUT:.0f}s），该批无分类结果")
            for fut in done:
                try:
                    llm_map.update(fut.result())
                except Exception as e:
                    logger.warning(f"[hot-news] LLM 分类批次异常，该批无分类结果: {e}")
        finally:
            ex.shutdown(wait=False, cancel_futures=True)
    return ClassifyOutcome(llm_map=llm_map, stage1_dropped=stage1_dropped)
