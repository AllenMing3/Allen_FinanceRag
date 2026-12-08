"""
Financial RAG — Analysis Service

Pure business logic for news analysis and topic research.
No HTTP, no FastAPI — just functions that take dependencies and return dicts.

Functions:
    analyze_news_text  — paste news → extract + KB + LLM verdict
    analyze_topic_research — search topic → fetch news + KB + LLM verdict

分层结构（2026-12 拆分，本文件只保留编排入口）:
    assessment.py          — LLM 评判引擎（JSON 主路径 + free-text 降级）
    assessment_fallback.py — 降级解析器 + 规则兜底 + prompt 截断
    analysis_contract.py   — 输出契约校验（verification / next_node / star50）
    analysis_context.py    — prompt 上下文构造 + KB 单发检索 + 完整文本重建
文件尾 re-export 全部迁出名字，既有 import 路径保持兼容。
"""
import logging

from financial_rag.services.assessment import (
    _llm_news_assessment, _llm_topic_assessment,
)
from financial_rag.services.assessment_fallback import _heuristic_assessment
from financial_rag.services.analysis_contract import _fallback_next_node
from financial_rag.services.analysis_context import (
    _search_kb, _build_star50_context, _build_historical_cases, _build_market_context,
    _build_active_events,
)

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# News text analysis (user pastes text → structured extraction + verdict)
# ---------------------------------------------------------------------------

def analyze_news_text(
    text: str,
    *,
    query: str = "",
    llm=None,
    retriever=None,
    kb_built: bool = False,
) -> dict:
    """Analyze pasted news text: structured extraction + KB context + bullish/bearish verdict.

    Args:
        text: raw news text
        query: optional search query for KB (defaults to text[:200])
        llm: DashScope LLM instance (None → rule-based fallback)
        retriever: HybridRetriever instance (None → skip KB search)
        kb_built: whether KB index is built

    Returns:
        dict with assessment, analysis, metrics, entities, doc_type, kb_sources
    """
    from financial_rag.tools.extraction.extraction_tools import (
        extract_financial_metrics, extract_entities, detect_document_type,
    )

    logger.info(f"[analyze_news] 开始: text={len(text)}字, query={query!r}, kb_built={kb_built}, llm={'yes' if llm else 'no'}")

    # 1. Structured extraction (parallel: metrics + entities)
    doc_type = detect_document_type(text)

    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(max_workers=2) as _ex:
        _f_metrics = _ex.submit(extract_financial_metrics, text=text)
        _f_entities = _ex.submit(extract_entities, text=text)
        metrics = _f_metrics.result()
        entities = _f_entities.result()
    logger.info(f"[analyze_news] 抽取完成(并行): doc_type={doc_type}, "
                f"metrics_keys={list(metrics.keys())}, entities_keys={list(entities.keys())}")

    metrics_clean = {k: v for k, v in metrics.items() if not k.startswith("_")}
    entities_clean = {k: v for k, v in entities.items() if not k.startswith("_")}

    # 1b. 自研评判前置：重大性硬门槛（不做个股映射，只看指数）
    #     门槛决定要不要向 LLM 要幅度（小新闻不追求准确率，不做温度）
    from financial_rag.services import judgment
    pre_event, _ = judgment.classify_event(text)
    pre_materiality = judgment.score_materiality(text, metrics_clean, pre_event)
    star50_context = _build_star50_context(pre_materiality)
    logger.info(f"[analyze_news] 重大性前置: {pre_materiality['score']}分 "
                f"material={pre_materiality['is_material']} 事件={pre_event} "
                f"传导={judgment.transmission_factor(pre_event, pre_materiality)}")

    # 1c. 判断增强：重大事件金融常识框架 + 历史同类研判佐证（台账实证，零编造）
    #     框架告诉 LLM 判断出重大新闻后该从什么维度看；历史佐证用台账真实样本校准幅度
    from financial_rag import prompts
    from financial_rag.services import verdict as verdict_ledger
    event_framework = prompts.render_event_framework(pre_event)
    _companies = entities_clean.get("companies") or []
    _target_hint = ""
    if _companies:
        _first = _companies[0]
        _target_hint = (_first.get("name", "") if isinstance(_first, dict) else str(_first)).strip()
    hist_cases = verdict_ledger.find_similar_verdicts(pre_event, target_name=_target_hint, news_text=text)
    historical_cases = _build_historical_cases(hist_cases)
    # 事件链前情：观察期内的在途相关研判注入，LLM 判增强/削弱/覆盖/独立（chain_relation）
    active_cases = verdict_ledger.find_active_related(pre_event, target_name=_target_hint, news_text=text)
    active_events = _build_active_events(active_cases)
    logger.info(f"[analyze_news] 判断增强: 事件框架={pre_event}, 历史同类佐证={len(hist_cases)}条, 在途前情={len(active_cases)}条")

    # 1d. 市场环境：两市成交额流动性背景（输入支撑输出，LLM 判幅度/写 basis 时参考）
    from financial_rag.services import market
    turnover_state = market.market_turnover_state()
    market_context = _build_market_context(turnover_state)
    logger.info(f"[analyze_news] 市场环境: 成交额={turnover_state.get('latest_amount')}亿 "
                f"{turnover_state.get('trend', 'N/A')} (source={turnover_state.get('data_source')})")

    # 2. KB context retrieval（单发轻量：重大新闻大概率不在 KB，多轮自主循证循环
    #    额外耗 1~3 次 LLM 往返但收益低；2026-12 RAG 降级：融合权重 KB 20%、
    #    零命中弃权，话题通路也已降单发）
    kb_sources, kb_search_info = _search_kb(retriever, query or text[:200], kb_built)
    logger.info(f"[analyze_news] KB 检索: {len(kb_sources)} sources (raw={kb_search_info.get('total_results', 0)})")

    # 2b. 统一组装 grounding（唯一真相源：同一份同时喂 LLM 与 Guard，全程可观测）
    from financial_rag.retrievers.context_builder import ContextBuilder
    kb_ctx = ContextBuilder.for_path("deep_analysis").build(kb_sources)
    kb_search_info["context_trace"] = kb_ctx.trace.to_dict()
    logger.info(
        f"[analyze_news] context 组装: 保真率={kb_ctx.trace.fidelity:.1%} "
        f"({kb_ctx.trace.kept_chars}/{kb_ctx.trace.available_chars}字) 纳入{kb_ctx.trace.included_items}项"
        + (f" 警告={kb_ctx.trace.warnings}" if kb_ctx.trace.warnings else "")
    )

    # 3. LLM assessment or rule-based fallback
    import time as _time
    _t_assess = _time.time()
    if llm:
        assessment, structured, confidence, analysis_path, assessment_stats = _llm_news_assessment(llm, text, doc_type, metrics_clean, entities_clean, kb_ctx.grounding_text, star50_context, event_framework, historical_cases, market_context=market_context, active_events=active_events)
    else:
        assessment, structured = _heuristic_assessment(text, doc_type, metrics_clean, entities_clean)
        confidence = ""
        analysis_path = "rule"
        assessment_stats = {
            "path": "rule", "elapsed_ms": round((_time.time() - _t_assess) * 1000, 1),
            "attempts": 0, "tokens": {"input_tokens": 0, "output_tokens": 0, "total_tokens": 0},
            "finish_reason": "", "truncated": False, "cache_hit": False, "model": "",
            "validation_warnings": [], "input_truncated": False,
        }

    # Extract plain-text analysis from structured dict
    analysis_text = structured.get("analysis", "") if isinstance(structured, dict) else str(structured)

    # 4. 自研评判机制合成：KB 侧 20%（零命中弃权）+ （规则质量 + LLM 判断）侧 80%
    #    方向不翻转，KB 矛盾只降置信度；温度只对重大新闻给
    if not isinstance(structured, dict):
        structured = {}
    judged = judgment.synthesize(
        text, structured, assessment, confidence,
        metrics=metrics_clean, entities=entities_clean,
        kb_sources=kb_sources, kb_search_info=kb_search_info)
    # 前后置门槛口径翻转（前置规则分类 vs 后置采纳 LLM 事件）→ 透出告警，不静默
    mismatch = judged["judgment_trace"].get("gate_mismatch")
    if mismatch:
        assessment_stats["validation_warnings"].append(
            f"重大性前后置口径不一致：前置规则「{mismatch['rule_event']}」"
            f"{mismatch['rule_score']}分(material={mismatch['rule_material']})，"
            f"后置采纳 LLM 事件「{mismatch['final_event']}」{mismatch['final_score']}分"
            f"(material={mismatch['final_material']})；幅度与建档以后置为准")
    # grade 与重大性参考锚点脱节（major 但重大性未达门槛）→ 留痕不翻转，方向与强度仍以 LLM 为准
    if structured.get("verdict_grade") == "major" and pre_materiality["score"] < judgment.MATERIALITY_THRESHOLD:
        assessment_stats["validation_warnings"].append(
            f"verdict_grade=major 但重大性仅 {pre_materiality['score']}分"
            f"(<{judgment.MATERIALITY_THRESHOLD})，强度分层与规则锚点不一致，以 LLM 判断为准")
    structured["event_type"] = judged["materiality"]["event_type"]
    if judged["star50_impact"]:
        # 融合后的温度覆盖 LLM 原始估计（原始值留在 judgment_trace.magnitude.llm_range）
        structured["star50_impact"] = judged["star50_impact"]
    else:
        structured.pop("star50_impact", None)
    confidence = judged["confidence_fused"] or confidence

    # 4b. 下一个重要节点：LLM 未给则回落（优先从 watch_next 提升观察点，否则用验证窗口）
    if not isinstance(structured.get("next_node"), dict) or not structured.get("next_node"):
        structured["next_node"] = _fallback_next_node(
            structured.get("verification"), structured.get("watch_next"))

    logger.info(f"[analyze_news] 完成: assessment={assessment}, confidence={confidence}, analysis_len={len(analysis_text)}")
    return {
        "assessment": assessment,
        "analysis": analysis_text,
        "structured": structured,
        "confidence": confidence,
        "metrics": metrics_clean,
        "entities": entities_clean,
        "doc_type": doc_type,
        "kb_sources": kb_sources,
        "kb_grounding": kb_ctx.source_items,
        "kb_search_info": kb_search_info,
        "analysis_path": analysis_path,
        "assessment_stats": assessment_stats,
        "materiality": judged["materiality"],
        "star50_impact": judged["star50_impact"],
        "judgment_trace": judged["judgment_trace"],
        "next_node": structured.get("next_node"),
        # 判断增强：LLM 思考计划（可见+优化抓手，随 structured 透传）+ 历史同类佐证（台账实证）
        "reasoning_plan": structured.get("reasoning_plan", ""),
        "historical_cases": hist_cases,
        # 事件链：在途前情列表（chain_relation 随 structured 自动透传）
        "active_events": active_cases,
        # 市场环境：两市成交额快照（输入支撑输出，前端可展示流动性背景）
        "market_turnover": turnover_state,
    }


# ---------------------------------------------------------------------------
# Topic research (user inputs topic → fetch news + KB + comprehensive verdict)
# ---------------------------------------------------------------------------

def analyze_topic_research(
    topic: str,
    *,
    max_news: int = 20,
    llm=None,
    retriever=None,
    kb_built: bool = False,
) -> dict:
    """Topic research: fetch news + query KB + LLM comprehensive assessment.

    Args:
        topic: research topic (e.g. "英伟达 Blackwell")
        max_news: max news items to fetch
        llm: DashScope LLM instance (None → basic summary)
        retriever: HybridRetriever instance
        kb_built: whether KB index is built

    Returns:
        dict with assessment, analysis, topic, news_count, news, kb_sources
    """
    # 1. Fetch news (mock-aware)
    logger.info(f"[analyze_topic] 开始: topic={topic!r}, max_news={max_news}, kb_built={kb_built}, llm={'yes' if llm else 'no'}")
    import time as _time
    t0 = _time.time()
    from financial_rag.config import is_mock_enabled
    if is_mock_enabled():
        from financial_rag.datasources.mock_data import mock_search_news
        mock_result = mock_search_news(topic, max_news=max_news)
        items = mock_result.get("items", [])
        logger.info(f"[Mock] Topic '{topic}': {len(items)} mock news items")
    else:
        from financial_rag.tools.data.news_tools import run_news_pipeline
        logger.info(f"[analyze_topic] 步骤 1/4: 抓取新闻中...")
        data = run_news_pipeline(llm=llm, query=topic, summarize=False, max_news=max_news)
        items = data.get("items", [])
    logger.info(f"[analyze_topic] 步骤 1/4 完成: {len(items)} 条新闻 ({(_time.time()-t0)*1000:.0f}ms)")

    # 1b. 信息减法层：批内转载合并 + 台账旧闻剔除（shingle 包含度，与台账同口径）
    #     转载热度 ≠ 证据强度；保 6000 字预算给独立增量信息
    from financial_rag.services import verdict as _verdict
    from financial_rag.services.info_filter import filter_news_batch
    known = [e.get("news_shingles") or [] for e in _verdict.list_entries(limit=10000)]
    kept, filter_stats = filter_news_batch(items, known)
    logger.info(f"[analyze_topic] 信息减法: {filter_stats['raw']}条 → 保留{filter_stats['kept']} "
                f"(合并转载{filter_stats['merged']} / 剔除旧闻{filter_stats['stale']})")

    # 2. Combine news content（减法后的代表；合并条目标注同报热度）
    t1 = _time.time()
    parts = []
    for item in kept:
        if not (item.get("title") or item.get("content")):
            continue
        cov = item.get("coverage_count", 1)
        title = item.get("title", "") + (f"（{cov}家媒体同报）" if cov > 1 else "")
        parts.append(f"{title}: {item.get('content', '')}")
    # 截断单一真相源：不在此预切，统一由 _truncate_for_prompt（_PROMPT_TEXT_LIMIT）截断+标记
    combined_text = "\n\n".join(parts)

    # 3. KB search（单发轻量：2026-12 RAG 降级，与新闻通路同口径，自主循证循环已移除；
    #    有 LLM 时抽关键词提升命中率）
    logger.info(f"[analyze_topic] 步骤 2/4: KB 检索...")
    search_query = topic
    if llm:
        try:
            from financial_rag.tools.data.news_tools import _extract_keywords
            keywords = _extract_keywords(llm, topic)
            search_query = keywords[0] if keywords else topic
        except Exception:
            pass
    kb_sources, kb_search_info = _search_kb(retriever, search_query, kb_built)
    logger.info(f"[analyze_topic] 步骤 2/4 完成: KB {len(kb_sources)} sources (raw={kb_search_info.get('total_results', 0)}) ({(_time.time()-t1)*1000:.0f}ms)")

    # 3b. 统一组装 grounding（唯一真相源 + 全程可观测）
    from financial_rag.retrievers.context_builder import ContextBuilder
    kb_ctx = ContextBuilder.for_path("deep_analysis").build(kb_sources)
    kb_search_info["context_trace"] = kb_ctx.trace.to_dict()
    logger.info(f"[analyze_topic] context 组装: 保真率={kb_ctx.trace.fidelity:.1%} ({kb_ctx.trace.kept_chars}/{kb_ctx.trace.available_chars}字)")

    # 4. LLM assessment or fallback
    logger.info(f"[analyze_topic] 步骤 3/4: LLM 研判...")
    t2 = _time.time()
    if llm:
        assessment, structured, confidence, analysis_path, assessment_stats = _llm_topic_assessment(llm, topic, kept, combined_text, kb_ctx.grounding_text)
    else:
        assessment = "neutral"
        confidence = ""
        analysis_path = "no_llm"
        assessment_stats = {
            "path": "no_llm", "elapsed_ms": round((_time.time() - t2) * 1000, 1),
            "attempts": 0, "tokens": {"input_tokens": 0, "output_tokens": 0, "total_tokens": 0},
            "finish_reason": "", "truncated": False, "cache_hit": False, "model": "",
            "validation_warnings": [], "input_truncated": False,
        }
        structured = {
            "verdict": "neutral",
            "confidence": "low",
            "sub_topics": [],
            "key_players": [],
            "sentiment_trend": "mixed",
            "contrarian_signals": [],
            "analysis": f"话题: {topic}\n获取新闻: {len(items)} 条\n\n配置 DASHSCOPE_API_KEY 可获得 LLM 智能研判。",
            "investment_implication": "配置 API Key 获取投资建议",
            "risks": ["无 LLM 时分析深度有限"],
        }

    analysis_text = structured.get("analysis", "") if isinstance(structured, dict) else str(structured)
    logger.info(f"[analyze_topic] 步骤 3/4 完成: assessment={assessment}, confidence={confidence} ({(_time.time()-t2)*1000:.0f}ms)")
    logger.info(f"[analyze_topic] 完成: assessment={assessment}, news_count={len(items)}, 总耗时 {(_time.time()-t0)*1000:.0f}ms")
    return {
        "assessment": assessment,
        "analysis": analysis_text,
        "structured": structured if isinstance(structured, dict) else {},
        "confidence": confidence,
        "topic": topic,
        "news_count": len(items),
        "news_kept": len(kept),
        "info_filter_stats": filter_stats,
        "news": [
            {
                "title": item.get("title", ""),
                "source": item.get("source", ""),
                "publish_time": item.get("publish_time", ""),
                "content": item.get("content", "")[:200],
                "coverage_count": item.get("coverage_count", 1),
            }
            for item in kept[:10]
        ],
        "kb_sources": kb_sources,
        "kb_grounding": kb_ctx.source_items,
        "kb_search_info": kb_search_info,
        "analysis_path": analysis_path,
        "assessment_stats": assessment_stats,
    }


# ---------------------------------------------------------------------------
# Backward-compatible re-exports（拆分前的模块面，既有 import 路径不变）
# ---------------------------------------------------------------------------

from financial_rag.services.assessment import (  # noqa: F401, E402
    _llm_news_assessment, _llm_topic_assessment,
)
from financial_rag.services.assessment_fallback import (  # noqa: F401, E402
    _POSITIVE_KW, _NEGATIVE_KW, _POSITIVE_RE, _NEGATIVE_RE,
    _PROMPT_TEXT_LIMIT, _TRUNCATION_MARKER, _truncate_for_prompt,
    _parse_verdict, _parse_verdict_grade, _extract_confidence,
    _text_to_structured_news, _text_to_structured_topic,
    _heuristic_assessment,
)
from financial_rag.services.analysis_contract import (  # noqa: F401, E402
    _VERDICT_ENUM, _GRADE_ENUM, _CONFIDENCE_ENUM, _HORIZON_TYPE_ENUM, _VERIFICATION_DEFAULT_DAYS,
    _ABS_DATE_RE, _SPIN_NODE_RE,
    _check_star50_impact, _check_verdict_grade, _default_verification, _normalize_verification,
    _fallback_next_node, _normalize_next_node, _validate_assessment,
)
from financial_rag.services.analysis_context import (  # noqa: F401, E402
    _search_kb, _build_star50_context, _build_historical_cases, _build_market_context,
    build_full_analysis_text,
)