"""
Financial RAG — Analysis Service

Pure business logic for news analysis and topic research.
No HTTP, no FastAPI — just functions that take dependencies and return dicts.

Functions:
    analyze_news_text  — paste news → extract + KB + LLM verdict
    analyze_topic_research — search topic → fetch news + KB + LLM verdict
"""
import logging
import re
from typing import Optional

logger = logging.getLogger(__name__)

# 模块级预编译正则 — 情绪关键词一次扫描替代多次 `kw in text`
_POSITIVE_KW = ["增长", "突破", "融资", "发布", "升级", "创新高", "超预期", "回暖", "获批", "盈利"]
_NEGATIVE_KW = ["下降", "亏损", "裁员", "下滑", "风险", "制裁", "暴跌", "违规", "退市", "预警"]
_POSITIVE_RE = re.compile("|".join(re.escape(k) for k in _POSITIVE_KW))
_NEGATIVE_RE = re.compile("|".join(re.escape(k) for k in _NEGATIVE_KW))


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
    from financial_rag.tools.extraction_tools import (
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

    # 2. KB context retrieval（单发轻量：重大新闻大概率不在 KB，多轮自主循证循环
    #    额外耗 1~3 次 LLM 往返但收益低；KB grounding 与 50-50 融合口径不变，
    #    话题调研通路仍保留自主检索）
    kb_sources, kb_search_info = _search_kb(retriever, query or text[:200], kb_built)
    logger.info(f"[analyze_news] KB 检索: {len(kb_sources)} sources (raw={kb_search_info.get('total_results', 0)})")

    # 2b. 统一组装 grounding（唯一真相源：同一份同时喂 LLM 与 Guard，全程可观测）
    from financial_rag.context_builder import ContextBuilder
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
        assessment, structured, confidence, analysis_path, assessment_stats = _llm_news_assessment(llm, text, doc_type, metrics_clean, entities_clean, kb_ctx.grounding_text, star50_context)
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

    # 4. 自研评判机制合成：KB 侧 50% + （规则质量 + LLM 判断）侧 50%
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
        from financial_rag.mock_data import mock_search_news
        mock_result = mock_search_news(topic, max_news=max_news)
        items = mock_result.get("items", [])
        logger.info(f"[Mock] Topic '{topic}': {len(items)} mock news items")
    else:
        from financial_rag.tools.news_tools import run_news_pipeline
        logger.info(f"[analyze_topic] 步骤 1/4: 抓取新闻中...")
        data = run_news_pipeline(llm=llm, query=topic, summarize=False, max_news=max_news)
        items = data.get("items", [])
    logger.info(f"[analyze_topic] 步骤 1/4 完成: {len(items)} 条新闻 ({(_time.time()-t0)*1000:.0f}ms)")

    # 2. Combine news content
    t1 = _time.time()
    combined_text = "\n\n".join(
        f"{item.get('title', '')}: {item.get('content', '')}"
        for item in items if item.get("title") or item.get("content")
    )[:6000]

    # 3. KB search（自主路径: LLM 循环内自主定词；降级路径保留关键词抽取）
    logger.info(f"[analyze_topic] 步骤 2/4: KB 检索...")
    if _agentic_eligible(llm, retriever, kb_built):
        kb_sources, kb_search_info = _agentic_search_kb(llm, retriever, topic, kb_built)
    else:
        search_query = topic
        if llm:
            try:
                from financial_rag.tools.news_tools import _extract_keywords
                keywords = _extract_keywords(llm, topic)
                search_query = keywords[0] if keywords else topic
            except Exception:
                pass
        kb_sources, kb_search_info = _search_kb(retriever, search_query, kb_built)
    logger.info(f"[analyze_topic] 步骤 2/4 完成: KB {len(kb_sources)} sources (raw={kb_search_info.get('total_results', 0)}) ({(_time.time()-t1)*1000:.0f}ms)")

    # 3b. 统一组装 grounding（唯一真相源 + 全程可观测）
    from financial_rag.context_builder import ContextBuilder
    kb_ctx = ContextBuilder.for_path("deep_analysis").build(kb_sources)
    kb_search_info["context_trace"] = kb_ctx.trace.to_dict()
    logger.info(f"[analyze_topic] context 组装: 保真率={kb_ctx.trace.fidelity:.1%} ({kb_ctx.trace.kept_chars}/{kb_ctx.trace.available_chars}字)")

    # 4. LLM assessment or fallback
    logger.info(f"[analyze_topic] 步骤 3/4: LLM 研判...")
    t2 = _time.time()
    if llm:
        assessment, structured, confidence, analysis_path, assessment_stats = _llm_topic_assessment(llm, topic, items, combined_text, kb_ctx.grounding_text)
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
        "news": [
            {
                "title": item.get("title", ""),
                "source": item.get("source", ""),
                "publish_time": item.get("publish_time", ""),
                "content": item.get("content", "")[:200],
            }
            for item in items[:10]
        ],
        "kb_sources": kb_sources,
        "kb_grounding": kb_ctx.source_items,
        "kb_search_info": kb_search_info,
        "analysis_path": analysis_path,
        "assessment_stats": assessment_stats,
    }


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------

def _search_kb(retriever, query: str, kb_built: bool, min_score: float = 0.4) -> tuple:
    """Search KB for relevant context documents.

    Returns:
        (filtered_sources, search_info) — filtered results + diagnostics dict.
        search_info is always returned (even on empty/error) so the UI can show
        the retrieval process.
    """
    info = {
        "query": query[:200],
        "kb_built": kb_built,
        "total_results": 0,
        "above_threshold": 0,
        "top_scores": [],
        "threshold": min_score,
    }
    if not kb_built or not retriever:
        info["reason"] = "KB 未构建" if not kb_built else "retriever 为空"
        return [], info
    try:
        results, _ = retriever.search_with_scores(query, top_k=5)
        info["total_results"] = len(results)
        info["top_scores"] = [
            round(it.get("score", 0), 4) for it in results[:5]
        ]
        filtered = [
            {
                "text": it.get("text", ""),
                "source": it.get("meta", {}).get("source", ""),
                "score": round(it.get("score", 0), 4),
            }
            for it in results[:5]
            if it.get("score", 0) >= min_score
        ]
        info["above_threshold"] = len(filtered)
        if len(results) > 0:
            logger.info(f"[KB search] {len(results)} results, {len(filtered)} above threshold {min_score}")
        return filtered, info
    except Exception as e:
        logger.warning(f"KB search failed: {e}")
        info["reason"] = f"检索异常: {e}"
        return [], info


def _agentic_eligible(llm, retriever, kb_built: bool) -> bool:
    """自主检索准入：llm + retriever + kb_built + 非 mock（确定性降级契约）。"""
    from financial_rag.config import is_mock_enabled
    return bool(llm and retriever and kb_built) and not is_mock_enabled()


def _agentic_search_kb(llm, retriever, query: str, kb_built: bool,
                       min_score: float = 0.4, max_rounds: int = 3) -> tuple:
    """Agentic KB 证据收集：LLM 自主决定检索词/观察结果换词重查/收工（限轮数）。

    复用 ToolCallSession + search_financial_data（受限 registry，只装这一个工具）。
    准入不满足 → _search_kb 单发（输出逐字段一致）；循环异常 → 单发兜底 + trace 标 fallback。
    返回与 _search_kb 同构: (sources, info)，自主路径 info 额外带 agentic_trace 决策轨迹。
    """
    if not _agentic_eligible(llm, retriever, kb_built):
        return _search_kb(retriever, query, kb_built, min_score)

    import time as _time
    from financial_rag.prompts import EVIDENCE_GATHER_SYSTEM
    from financial_rag.tools.core import (
        FunctionDef, FunctionRegistry, ToolCallSession, ToolExecutor, _make_search_tool,
    )

    t0 = _time.time()

    class _RoundTrackingExecutor(ToolExecutor):
        """记录每轮调用数：ToolCallSession 每轮调一次 execute_and_report。"""

        def __init__(self, registry):
            super().__init__(registry)
            self.round_sizes = []

        def execute_and_report(self, requests, scorecard=None):
            self.round_sizes.append(len(requests))
            return super().execute_and_report(requests, scorecard)

    try:
        search_fn, set_retriever = _make_search_tool()
        set_retriever(retriever)
        registry = FunctionRegistry(name="evidence")
        registry.add(FunctionDef(
            name="search_financial_data",
            description="在知识库中搜索金融背景证据，返回带相关度分数(0-1)的结果。"
                        "结果为空或分数普遍低于 0.4 时，应更换关键词重查。",
            parameters={
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "检索查询，自然语言描述需要的证据"},
                    "top_k": {"type": "integer", "description": "返回结果数量，默认 5", "default": 5},
                },
                "required": ["query"],
            },
            callback=search_fn,
            category="retrieval",
        ))
        executor = _RoundTrackingExecutor(registry)
        session = ToolCallSession(
            llm=llm, registry=registry, executor=executor,
            system_prompt=EVIDENCE_GATHER_SYSTEM, max_rounds=max_rounds,
        )
        task = (
            f"分析任务: 为以下内容收集知识库背景证据。\n"
            f"初始检索词建议: {query[:200]}\n"
            f"请自主决定检索词与是否重查，证据足够或多次无果时收工。"
        )
        stats = session.run(task)

        # 证据收割: 阈值过滤 + 跨轮 text 去重 + 逐轮轨迹
        sources, seen = [], set()
        rounds_trace, all_scores = [], []
        total_raw, idx = 0, 0
        for rnd, size in enumerate(executor.round_sizes, 1):
            calls = stats.calls[idx:idx + size]
            idx += size
            queries, found, scores, blocked, gate_info = [], 0, [], False, None
            for c in calls:
                if c.name != "search_financial_data" or not c.success:
                    continue
                res = c.result or {}
                queries.append(res.get("query", ""))
                items = res.get("results", [])
                found += len(items)
                if res.get("gate_blocked"):
                    blocked = True
                    gate_info = res.get("gate_info")
                for it in items:
                    sc = it.get("score", 0)
                    scores.append(sc)
                    text = it.get("text", "")
                    if sc >= min_score and text and text not in seen:
                        seen.add(text)
                        sources.append({
                            "text": text,
                            "source": it.get("source", ""),
                            "score": round(sc, 4),
                        })
            total_raw += found
            all_scores.extend(scores)
            rd = {
                "round": rnd, "queries": queries, "total_found": found,
                "top_scores": [round(s, 4) for s in sorted(scores, reverse=True)[:5]],
                "gate_blocked": blocked,
            }
            if gate_info:
                rd["gate_info"] = gate_info
            rounds_trace.append(rd)

        info = {
            "query": query[:200],
            "kb_built": True,
            "total_results": total_raw,
            "above_threshold": len(sources),
            "top_scores": [round(s, 4) for s in sorted(all_scores, reverse=True)[:5]],
            "threshold": min_score,
            "agentic_trace": {
                "enabled": True,
                "rounds": rounds_trace,
                "stop_reason": "budget" if stats.rounds >= max_rounds else "llm_stop",
                "tool_calls": len(stats.calls),
                "elapsed_ms": round((_time.time() - t0) * 1000, 1),
            },
        }
        logger.info(
            f"[agentic_kb] 自主检索: {stats.rounds} 轮 / {len(stats.calls)} 次搜索 → "
            f"{len(sources)} 条证据 (raw={total_raw}), stop={info['agentic_trace']['stop_reason']}"
        )
        return sources, info
    except Exception as e:
        logger.warning(f"[agentic_kb] 自主检索失败，降级单发: {e}")
        sources, info = _search_kb(retriever, query, kb_built, min_score)
        info["agentic_trace"] = {
            "enabled": True, "rounds": [], "stop_reason": "fallback",
            "tool_calls": 0, "elapsed_ms": round((_time.time() - t0) * 1000, 1),
            "error": str(e)[:200],
        }
        return sources, info


def _parse_verdict(text: str) -> str:
    """Extract bullish/bearish/neutral from LLM response text.

    Handles: 利好, 偏利好, 轻微利好, 利空, 偏利空, 看多, 看空, etc.
    Uses last-mentioned keyword for more accurate parsing in mixed-sentiment text.
    """
    bullish_keywords = ["利好", "看多", "偏多", "积极", "乐观"]
    bearish_keywords = ["利空", "看空", "偏空", "消极", "悲观"]

    # Find last occurrence of each type — final verdict usually appears last
    last_bull_pos = -1
    last_bear_pos = -1
    for kw in bullish_keywords:
        pos = text.rfind(kw)
        if pos > last_bull_pos:
            last_bull_pos = pos
    for kw in bearish_keywords:
        pos = text.rfind(kw)
        if pos > last_bear_pos:
            last_bear_pos = pos

    if last_bear_pos > last_bull_pos and last_bear_pos >= 0:
        return "bearish"
    elif last_bull_pos > last_bear_pos and last_bull_pos >= 0:
        return "bullish"
    return "neutral"


def _extract_confidence(text: str) -> str:
    """Extract confidence level from LLM response."""
    # Support both half-width colon (:), full-width colon (：), and bracket (】)
    if any(p in text for p in ["置信度】高", "置信度: 高", "置信度：高", "高置信"]):
        return "high"
    elif any(p in text for p in ["置信度】低", "置信度: 低", "置信度：低", "低置信"]):
        return "low"
    elif any(p in text for p in ["置信度】中", "置信度: 中", "置信度：中", "中置信"]):
        return "medium"
    return ""


def _text_to_structured_news(text: str, verdict: str, confidence: str) -> dict:
    """Convert free-text LLM response to structured dict (fallback parser).

    诚实降级：只填真实解析出的字段，不伪造 impact 四维/severity/套话；
    degraded=True 供前端提示结构化不完整。
    """
    import re as _re
    # Extract key signals section（severity/type 未解析出就不填，不造假值）
    signals = []
    sig_match = _re.search(r'【关键信号】(.*?)(?=【|$)', text, _re.DOTALL)
    if sig_match:
        for line in sig_match.group(1).strip().split('\n'):
            line = line.strip().lstrip('-•·')
            if line.strip():
                signals.append({"signal": line.strip()[:80], "type": "neutral"})

    # Extract risks（无则空数组，不填套话）
    risks = []
    risk_match = _re.search(r'【风险提示】(.*?)(?=【|$)', text, _re.DOTALL)
    if risk_match:
        for line in risk_match.group(1).strip().split('\n'):
            line = line.strip().lstrip('-•·')
            if line.strip():
                risks.append(line.strip()[:80])

    # Extract analysis section
    analysis_match = _re.search(r'【(?:综合分析|影响分析)】(.*?)(?=【|$)', text, _re.DOTALL)
    analysis_text = analysis_match.group(1).strip() if analysis_match else text

    return {
        "verdict": verdict,
        "confidence": confidence,
        "degraded": True,
        "key_signals": signals[:4],
        "analysis": analysis_text,
        "risks": risks[:2],
        # 降级路径不解析验证窗口，只给诚实默认（criteria 空，不编造）
        "verification": _default_verification(),
    }


def _text_to_structured_topic(text: str, verdict: str, confidence: str, items: list) -> dict:
    """Convert free-text LLM response to structured dict (fallback parser)."""
    import re as _re

    # Extract key events（sentiment 未解析出就不填，不造假值）
    events = []
    event_match = _re.search(r'【行业动态】(.*?)(?=【|$)', text, _re.DOTALL)
    if event_match:
        for line in event_match.group(1).strip().split('\n'):
            line = line.strip().lstrip('-•·')
            if line.strip():
                events.append({"name": line.strip()[:50], "summary": line.strip()[:80]})

    # Extract risks（无则空数组，不填套话）
    risks = []
    risk_match = _re.search(r'【风险提示】(.*?)(?=【|$)', text, _re.DOTALL)
    if risk_match:
        for line in risk_match.group(1).strip().split('\n'):
            line = line.strip().lstrip('-•·')
            if line.strip():
                risks.append(line.strip()[:80])

    # Extract investment implication（无则空，不填误导文案）
    invest_match = _re.search(r'【投资启示】(.*?)(?=【|$)', text, _re.DOTALL)
    investment = invest_match.group(1).strip() if invest_match else ""

    # Extract analysis
    analysis_match = _re.search(r'【综合分析】(.*?)(?=【|$)', text, _re.DOTALL)
    analysis_text = analysis_match.group(1).strip() if analysis_match else text

    return {
        "verdict": verdict,
        "confidence": confidence,
        "degraded": True,
        "sub_topics": events[:4],
        "key_players": [],
        "sentiment_trend": "mixed",
        "contrarian_signals": [],
        "analysis": analysis_text,
        "investment_implication": investment,
        "risks": risks[:2],
    }


_PROMPT_TEXT_LIMIT = 3000
_TRUNCATION_MARKER = "\n\n[注：原文超过3000字已截断，以上为前3000字；结论仅基于可见部分，信息不足时请降低置信度]"


def _truncate_for_prompt(text: str) -> str:
    """注入 LLM 的文本截断：超限时追加显式标记，不再静默硬切。"""
    if len(text) <= _PROMPT_TEXT_LIMIT:
        return text
    return text[:_PROMPT_TEXT_LIMIT] + _TRUNCATION_MARKER


_VERDICT_ENUM = {"bullish", "bearish", "neutral"}
_CONFIDENCE_ENUM = {"high", "medium", "low"}
_HORIZON_TYPE_ENUM = {"trading", "calendar"}
_VERIFICATION_DEFAULT_DAYS = 5


def _build_star50_context(materiality: dict) -> str:
    """构造注入 prompt 的科创50 重大性判定（自研规则前置结果）。

    不做个股映射：只给指数口径、门槛结论与要不要给幅度的指令，不给成分股清单。
    """
    from financial_rag.services.judgment import (
        load_star50, MATERIALITY_THRESHOLD, transmission_factor)

    meta = load_star50()["meta"]
    factor = transmission_factor(materiality.get("event_type", "other"), materiality)
    lines = [
        f"指数：{meta.get('index_name', '科创50')}（{meta.get('index_code', '000688.SH')}）",
        "口径：只看指数这一个指标，不做个股映射（不列成分股、不给个股权重与幅度）",
        f"传导分档：{factor}（板块级事件 1.0 / 多项硬数据 0.8 / 单项硬数据或行业级措辞 0.6 / 其余 0.5）",
        f"重大性判定：{materiality['score']} 分（门槛 {MATERIALITY_THRESHOLD}），"
        f"事件类型「{materiality['event_label']}」→ "
        + ("已达重大门槛，请给出 star50_impact 幅度区间"
           if materiality["is_material"] else
           "未达重大门槛，star50_impact 请输出 null，只做方向与简析"),
        "无论是否重大，有真实可期的事件才给 next_node（只给相对窗口，禁止绝对日期）；"
        "没有则输出 null，禁止把验证窗口包装成节点事件",
    ]
    return "\n".join(lines)


def _check_star50_impact(data: dict, warns: list) -> None:
    """校验 event_type 与 LLM 幅度区间（全软错：警告不阻断，融合层负责丢弃非法值）。"""
    from financial_rag.services.judgment import EVENT_TYPES, normalize_llm_magnitude

    et = (data.get("event_type") or "").strip()
    if et and et not in EVENT_TYPES:
        warns.append(f"event_type 非法枚举: {et!r}（已回落规则识别）")
    impact = data.get("star50_impact")
    if impact is None:
        return
    if not isinstance(impact, dict):
        warns.append("star50_impact 非对象，已忽略")
        return
    _, mag_warns = normalize_llm_magnitude(impact.get("magnitude_pct"), data.get("verdict", ""))
    warns.extend(mag_warns)
    if not (impact.get("basis") or "").strip():
        warns.append("star50_impact.basis 为空，幅度依据缺失")


def _default_verification() -> dict:
    """LLM 未给验证窗口时的诚实默认：只给窗口长度，不编造验证口径。

    source=default 供前端提示"系统默认窗口，可手动调整"，不假装是模型判断。
    """
    return {
        "horizon_days": _VERIFICATION_DEFAULT_DAYS,
        "horizon_type": "trading",
        "criteria": "",
        "target": "",
        "source": "default",
    }


def _normalize_verification(data: dict, source_text: str, warns: list) -> None:
    """校验并规范化 verification（全软错：clamp/回落 + 警告，不触发重试）。

    窗口越界不值得重跑一次 LLM，但必须留警告让用户知道口径被修正过。
    """
    v = data.get("verification")
    if not isinstance(v, dict) or not v:
        data["verification"] = _default_verification()
        warns.append("verification 缺失，已补默认验证窗口（5 个交易日，口径待人工补充）")
        return

    days = v.get("horizon_days")
    if not isinstance(days, int) or isinstance(days, bool):
        try:
            days = int(days)
        except (TypeError, ValueError):
            days = _VERIFICATION_DEFAULT_DAYS
        warns.append(f"verification.horizon_days 非整数: {v.get('horizon_days')!r}，已回落默认值")
    if not 1 <= days <= 60:
        warns.append(f"verification.horizon_days 越界: {days}（契约 1-60），已 clamp")
        days = max(1, min(60, days))
    v["horizon_days"] = days

    htype = v.get("horizon_type")
    if htype not in _HORIZON_TYPE_ENUM:
        warns.append(f"verification.horizon_type 非法: {htype!r}，已回落 trading")
        htype = "trading"
    v["horizon_type"] = htype

    criteria = (v.get("criteria") or "").strip()
    if not criteria:
        warns.append("verification.criteria 为空，到期需人工补充验证口径")
    v["criteria"] = criteria[:200]

    target = (v.get("target") or "").strip()
    if target and target not in source_text:
        warns.append(f"verification.target 未在原文找到: {target[:30]!r}")
    v["target"] = target[:50]
    v["source"] = "llm"


# 绝对日期（年月日 / ISO）：next_node 契约只允许相对窗口，系统不查日历
_ABS_DATE_RE = re.compile(r"\d{4}\s*年|\d{1,2}\s*月\s*\d{1,2}\s*日|\d{4}-\d{2}-\d{2}")
# 空转节点识别：把验证窗口本身包装成「事件」不是节点，是计时器（2026-12 修复）
_SPIN_NODE_RE = re.compile(r"窗口到期|验证窗口|窗口结束|window expir|verification window", re.IGNORECASE)


def _fallback_next_node(verification: dict, watch_next: list = None) -> dict:
    """LLM 未给节点时的诚实兜底，不编造事件与日期。

    优先从 watch_next 提升第一条观察点为节点事件（窗口沿用验证窗口，时间非模型判断）；
    无观察点则用验证窗口本身。source=fallback 供前端提示“系统兜底节点”。
    """
    v = verification or {}
    days = v.get("horizon_days")
    if not isinstance(days, int) or isinstance(days, bool) or not 1 <= days <= 60:
        days = _VERIFICATION_DEFAULT_DAYS
    htype = v.get("horizon_type")
    if htype not in _HORIZON_TYPE_ENUM:
        htype = "trading"
    wn = [w.strip() for w in (watch_next or [])
          if isinstance(w, str) and w.strip() and not _SPIN_NODE_RE.search(w)]
    return {
        "in_days": days,
        "horizon_type": htype,
        "event": wn[0][:100] if wn else "验证窗口到期",
        "criteria": (v.get("criteria") or "").strip()[:200],
        "source": "fallback",
    }


def _normalize_next_node(data: dict, warns: list) -> None:
    """校验并规范化 next_node（全软错：clamp/回落 + 警告，不触发重试）。

    只给相对窗口；LLM 写了绝对日期也不静默吞掉，留警告告知未经日历核实。
    """
    n = data.get("next_node")
    if not isinstance(n, dict) or not n:
        data["next_node"] = _fallback_next_node(
            data.get("verification"), data.get("watch_next"))
        warns.append("next_node 缺失，已回落系统兜底节点")
        return

    days = n.get("in_days")
    if not isinstance(days, int) or isinstance(days, bool):
        try:
            days = int(days)
        except (TypeError, ValueError):
            days = _VERIFICATION_DEFAULT_DAYS
        warns.append(f"next_node.in_days 非整数: {n.get('in_days')!r}，已回落默认值")
    if not 1 <= days <= 60:
        warns.append(f"next_node.in_days 越界: {days}（契约 1-60），已 clamp")
        days = max(1, min(60, days))
    n["in_days"] = days

    htype = n.get("horizon_type")
    if htype not in _HORIZON_TYPE_ENUM:
        warns.append(f"next_node.horizon_type 非法: {htype!r}，已回落 trading")
        htype = "trading"
    n["horizon_type"] = htype

    event = (n.get("event") or "").strip()
    if not event:
        warns.append("next_node.event 为空，节点事件待人工补充")
    criteria = (n.get("criteria") or "").strip()
    if not criteria:
        warns.append("next_node.criteria 为空，届时判据待人工补充")
    if _ABS_DATE_RE.search(event + " " + criteria):
        warns.append("next_node 写了绝对日期（契约只允许相对窗口），该日期未经日历核实")
    # 内容校验（2026-12 修复）：格式合法不等于内容有效。
    # 空转词（窗口到期类）或与验证窗口同窗同型且判据雷同 → 判无效，回落系统兜底。
    v = data.get("verification") or {}
    spin = bool(_SPIN_NODE_RE.search(event))
    same_window = (days == v.get("horizon_days") and htype == v.get("horizon_type")
                   and (spin or criteria == (v.get("criteria") or "").strip()))
    if spin or same_window:
        warns.append("next_node 只是验证窗口的包装（空转节点），已回落系统兜底")
        data["next_node"] = _fallback_next_node(v, data.get("watch_next"))
        return
    n["event"] = event[:100]
    n["criteria"] = criteria[:200]
    n["source"] = "llm"


def _validate_assessment(data: dict, source_text: str, kind: str = "news") -> tuple:
    """研判输出程序化校验（rubric 一致性不再只靠 prompt 自觉）。

    Returns: (hard_errors, warnings)
      hard_errors — verdict/confidence 非法枚举 → 调用方重试，仍失败降级
      warnings — evidence 不在原文/severity 越界/条数超界 → 透出前端不阻断
    evidence 契约：逐字摘录原文；'知识库:' 前缀与空串豁免（prompt 允许）。
    """
    errors, warns = [], []
    if data.get("verdict") not in _VERDICT_ENUM:
        errors.append(f"verdict 非法: {data.get('verdict')!r}")
    if data.get("confidence") not in _CONFIDENCE_ENUM:
        errors.append(f"confidence 非法: {data.get('confidence')!r}")

    def _check_evidence(items, label):
        for i, it in enumerate(items):
            if not isinstance(it, dict):
                continue
            ev = (it.get("evidence") or "").strip()
            if not ev or ev.startswith("知识库:") or ev.startswith("知识库："):
                continue
            if ev not in source_text:
                warns.append(f"{label}[{i}] evidence 未在原文找到逐字依据: {ev[:30]!r}")

    if kind == "news":
        sigs = data.get("key_signals") or []
        if not 2 <= len(sigs) <= 4:
            warns.append(f"key_signals 条数越界: {len(sigs)}（契约 2-4）")
        for i, s in enumerate(sigs):
            if not isinstance(s, dict):
                continue
            sev = s.get("severity")
            if not isinstance(sev, int) or not 1 <= sev <= 5:
                warns.append(f"key_signals[{i}] severity 越界: {sev!r}（契约 1-5 整数）")
        _check_evidence(sigs, "key_signals")
        _normalize_verification(data, source_text, warns)
        _normalize_next_node(data, warns)
        _check_star50_impact(data, warns)
    else:
        subs = data.get("sub_topics") or []
        for i, st in enumerate(subs):
            if isinstance(st, dict) and st.get("sentiment") not in {"positive", "negative", "neutral"}:
                warns.append(f"sub_topics[{i}] sentiment 非法: {st.get('sentiment')!r}")
        _check_evidence(subs, "sub_topics")
    return errors, warns


def _llm_news_assessment(llm, text: str, doc_type: str, metrics: dict, entities: dict, kb_grounding: str, star50_context: str = "") -> tuple:
    """LLM-powered news assessment with structured JSON output — via LLMCaller.

    Returns: (assessment, structured, confidence, path, stats) — path 透出生成路径
    (llm_json / llm_freetext / llm_failed)，供前端结论出处展示；stats 为消耗诊断
    (elapsed_ms/tokens/attempts/truncated/cache_hit/validation_warnings/
    input_truncated)，重试、截断与校验警告不再静默。
    """
    from financial_rag.llm.caller import LLMCaller

    import json as _json
    import time as _time
    t0 = _time.time()
    stats = {"path": "llm_failed", "elapsed_ms": 0.0, "attempts": 0,
             "tokens": {"input_tokens": 0, "output_tokens": 0, "total_tokens": 0},
             "finish_reason": "", "truncated": False, "cache_hit": False, "model": "",
             "validation_warnings": [], "input_truncated": len(text) > _PROMPT_TEXT_LIMIT}

    def _finish(path):
        stats["path"] = path
        stats["elapsed_ms"] = round((_time.time() - t0) * 1000, 1)
        stats["truncated"] = stats["finish_reason"] == "length"
        return stats

    metrics_str = _json.dumps(metrics, ensure_ascii=False, indent=2) if metrics else "无"
    entities_str = _json.dumps(entities, ensure_ascii=False, indent=2) if entities else "无"
    # grounding 已由 ContextBuilder 统一组装（句边界截断 + 预算控制），此处直接注入
    kb_str = kb_grounding if kb_grounding else "  (无相关知识库背景)"

    from financial_rag.prompts import (
        NEWS_ASSESSMENT_SYSTEM, NEWS_ASSESSMENT_USER, NEWS_ASSESSMENT_FALLBACK_SYSTEM,
    )
    user_kwargs = dict(
        text=_truncate_for_prompt(text), doc_type=doc_type, metrics=metrics_str,
        entities=entities_str, kb_grounding=kb_str,
        star50_context=star50_context or "（无映射信息）",
    )
    user = NEWS_ASSESSMENT_USER.format(instruction="请输出 JSON 分析结果。", **user_kwargs)

    # --- 主路径: call_json 结构化输出（硬错重试一次，软错记警告）---
    try:
        caller = LLMCaller(llm)
        data, hard_errors = None, []
        for round_idx in range(2):
            data, meta = caller.call_json(
                user, system=NEWS_ASSESSMENT_SYSTEM, max_tokens=1200,
                temperature=0.0, return_meta=True,
                use_cache=(round_idx == 0),  # 重试禁缓存：避免命中同一错误响应
            )
            stats["attempts"] += meta["attempts"]
            for k in ("input_tokens", "output_tokens", "total_tokens"):
                stats["tokens"][k] += meta["usage"].get(k, 0) or 0
            stats["finish_reason"] = meta["finish_reason"]
            stats["cache_hit"] = meta["cache_hit"]
            stats["model"] = meta["model"]
            if not (data and isinstance(data, dict) and "verdict" in data):
                break
            hard_errors, warns = _validate_assessment(data, user_kwargs["text"], kind="news")
            stats["validation_warnings"] = warns
            if not hard_errors:
                logger.info(f"[news_assessment] JSON 结构化成功: verdict={data.get('verdict')}, signals={len(data.get('key_signals', []))}, "
                            f"tokens={stats['tokens']['total_tokens']}, attempts={stats['attempts']}, finish={meta['finish_reason']}, warns={len(warns)}")
                return data["verdict"], data, data.get("confidence", ""), "llm_json", _finish("llm_json")
            logger.warning(f"[news_assessment] 输出校验硬错 (round {round_idx + 1}): {hard_errors}")
        if hard_errors:
            logger.warning("[news_assessment] 重试后仍校验失败，降级到 free-text")
    except Exception as e:
        logger.warning(f"[news_assessment] call_json 失败，降级到 free-text: {e}")

    # --- 降级路径: free-text 解析 ---
    try:
        caller = LLMCaller(llm)
        fallback_user = NEWS_ASSESSMENT_USER.format(instruction="请给出你的分析。", **user_kwargs)
        resp = caller.call(fallback_user, system=NEWS_ASSESSMENT_FALLBACK_SYSTEM, max_tokens=800)
        usage = getattr(resp, "usage", None) or {}
        stats["attempts"] += 1
        for k in ("input_tokens", "output_tokens", "total_tokens"):
            stats["tokens"][k] += usage.get(k, 0) or 0
        stats["finish_reason"] = getattr(resp, "finish_reason", "") or stats["finish_reason"]
        stats["model"] = getattr(resp, "model", "") or stats["model"]
        verdict = _parse_verdict(resp.content)
        confidence = _extract_confidence(resp.content)
        # 包装为结构化格式
        structured = _text_to_structured_news(resp.content, verdict, confidence)
        return verdict, structured, confidence, "llm_freetext", _finish("llm_freetext")
    except Exception as e:
        logger.warning(f"LLM news analysis failed: {e}")
        return "unknown", {"analysis": f"LLM 分析失败: {e}", "verdict": "unknown"}, "", "llm_failed", _finish("llm_failed")


def _llm_topic_assessment(llm, topic: str, items: list, combined_text: str, kb_grounding: str) -> tuple:
    """LLM-powered topic research assessment with structured JSON output — via LLMCaller.

    Returns: (assessment, structured, confidence, path, stats) — 同 _llm_news_assessment。
    """
    from financial_rag.llm.caller import LLMCaller

    import time as _time
    t0 = _time.time()
    stats = {"path": "llm_failed", "elapsed_ms": 0.0, "attempts": 0,
             "tokens": {"input_tokens": 0, "output_tokens": 0, "total_tokens": 0},
             "finish_reason": "", "truncated": False, "cache_hit": False, "model": "",
             "validation_warnings": [], "input_truncated": len(combined_text) > _PROMPT_TEXT_LIMIT}

    def _finish(path):
        stats["path"] = path
        stats["elapsed_ms"] = round((_time.time() - t0) * 1000, 1)
        stats["truncated"] = stats["finish_reason"] == "length"
        return stats

    news_preview = "\n".join(
        f"  - [{item.get('source', '')}] {item.get('title', '')}"
        for item in items[:15]
    ) or "  (未获取到相关新闻)"

    # grounding 已由 ContextBuilder 统一组装（句边界截断 + 预算控制），此处直接注入
    kb_str = kb_grounding if kb_grounding else "  (无相关知识库背景)"

    from financial_rag.prompts import (
        TOPIC_ASSESSMENT_SYSTEM, TOPIC_ASSESSMENT_USER, TOPIC_ASSESSMENT_FALLBACK_SYSTEM,
    )
    user_kwargs = dict(
        topic=topic, news_count=len(items), news_preview=news_preview,
        combined_text=_truncate_for_prompt(combined_text), kb_grounding=kb_str,
    )
    user = TOPIC_ASSESSMENT_USER.format(instruction="请输出 JSON 研判结果。", **user_kwargs)

    # --- 主路径: call_json 结构化输出（硬错重试一次，软错记警告）---
    try:
        caller = LLMCaller(llm)
        data, hard_errors = None, []
        for round_idx in range(2):
            data, meta = caller.call_json(
                user, system=TOPIC_ASSESSMENT_SYSTEM, max_tokens=1500,
                temperature=0.0, return_meta=True,
                use_cache=(round_idx == 0),  # 重试禁缓存：避免命中同一错误响应
            )
            stats["attempts"] += meta["attempts"]
            for k in ("input_tokens", "output_tokens", "total_tokens"):
                stats["tokens"][k] += meta["usage"].get(k, 0) or 0
            stats["finish_reason"] = meta["finish_reason"]
            stats["cache_hit"] = meta["cache_hit"]
            stats["model"] = meta["model"]
            if not (data and isinstance(data, dict) and "verdict" in data):
                break
            hard_errors, warns = _validate_assessment(data, user_kwargs["combined_text"], kind="topic")
            stats["validation_warnings"] = warns
            if not hard_errors:
                logger.info(f"[topic_assessment] JSON 结构化成功: verdict={data.get('verdict')}, sub_topics={len(data.get('sub_topics', []))}, players={len(data.get('key_players', []))}, "
                            f"tokens={stats['tokens']['total_tokens']}, attempts={stats['attempts']}, finish={meta['finish_reason']}, warns={len(warns)}")
                return data["verdict"], data, data.get("confidence", ""), "llm_json", _finish("llm_json")
            logger.warning(f"[topic_assessment] 输出校验硬错 (round {round_idx + 1}): {hard_errors}")
        if hard_errors:
            logger.warning("[topic_assessment] 重试后仍校验失败，降级到 free-text")
    except Exception as e:
        logger.warning(f"[topic_assessment] call_json 失败，降级到 free-text: {e}")

    # --- 降级路径: free-text 解析 ---
    try:
        caller = LLMCaller(llm)
        fallback_user = TOPIC_ASSESSMENT_USER.format(instruction="请给出综合研判。", **user_kwargs)
        resp = caller.call(fallback_user, system=TOPIC_ASSESSMENT_FALLBACK_SYSTEM, max_tokens=1000)
        usage = getattr(resp, "usage", None) or {}
        stats["attempts"] += 1
        for k in ("input_tokens", "output_tokens", "total_tokens"):
            stats["tokens"][k] += usage.get(k, 0) or 0
        stats["finish_reason"] = getattr(resp, "finish_reason", "") or stats["finish_reason"]
        stats["model"] = getattr(resp, "model", "") or stats["model"]
        verdict = _parse_verdict(resp.content)
        confidence = _extract_confidence(resp.content)
        structured = _text_to_structured_topic(resp.content, verdict, confidence, items)
        return verdict, structured, confidence, "llm_freetext", _finish("llm_freetext")
    except Exception as e:
        logger.warning(f"LLM topic analysis failed: {e}")
        return "unknown", {"analysis": f"LLM 分析失败: {e}", "verdict": "unknown"}, "", "llm_failed", _finish("llm_failed")


def _heuristic_assessment(text: str, doc_type: str, metrics: dict, entities: dict) -> tuple:
    """Rule-based fallback when LLM is unavailable — returns structured dict."""
    # 用预编译正则一次扫描替代 20 次 `kw in text`
    pos_hits = len(_POSITIVE_RE.findall(text))
    neg_hits = len(_NEGATIVE_RE.findall(text))

    lines = [f"文档类型: {doc_type}"]
    companies_list = []
    if metrics:
        lines.append(f"抽取指标: {', '.join(metrics.keys())}")
    if entities:
        companies = entities.get("companies", [])
        if companies and isinstance(companies, list):
            if isinstance(companies[0], dict):
                companies_list = [c.get("name", "") for c in companies[:5]]
            else:
                companies_list = [str(c) for c in companies[:5]]
            lines.append(f"涉及公司: {', '.join(companies_list)}")

    signal_list = []
    for k, v in metrics.items():
        if isinstance(v, dict):
            yoy = v.get("yoy_growth")
            if yoy and isinstance(yoy, (int, float)):
                if yoy > 20:
                    pos_hits += 1
                    signal_list.append({"signal": f"{k}同比增长{yoy}%", "severity": 3, "type": "positive"})
                elif yoy < -20:
                    neg_hits += 1
                    signal_list.append({"signal": f"{k}同比下降{abs(yoy)}%", "severity": 3, "type": "negative"})

    score = pos_hits - neg_hits
    if score > 1:
        assessment = "bullish"
    elif score < -1:
        assessment = "bearish"
    else:
        assessment = "neutral"

    if not signal_list:
        if assessment == "bullish":
            signal_list.append({"signal": "整体指标偏向积极", "severity": 2, "type": "positive"})
        elif assessment == "bearish":
            signal_list.append({"signal": "整体指标偏向消极", "severity": 2, "type": "negative"})
        else:
            signal_list.append({"signal": "指标信号不明确，需更多信息", "severity": 1, "type": "neutral"})

    impact = {
        "industry": {"direction": assessment, "summary": "需 LLM 深度分析"},
        "company": {"direction": assessment, "summary": ", ".join(companies_list[:2]) or "未知"},
        "tech": {"direction": "neutral", "summary": "需 LLM 深度分析"},
        "market": {"direction": assessment, "summary": "需 LLM 深度分析"},
    }

    structured = {
        "verdict": assessment,
        "confidence": "low",
        "impact": impact,
        "key_signals": signal_list,
        "analysis": "\n".join(lines) + f"\n\n基础研判: {'利好' if assessment == 'bullish' else '利空' if assessment == 'bearish' else '中性'}\n(注: 无 LLM 时仅提供规则分析，配置 API Key 可获得多维深度分析)",
        "risks": ["无 LLM 时分析深度有限"],
        # 规则路径无真实观察点，不填套话（避免被提升为 next_node 节点事件）
        "verification": _default_verification(),
    }
    return assessment, structured
