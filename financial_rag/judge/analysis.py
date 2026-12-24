"""
Financial RAG — Analysis Service

Pure business logic for news analysis.
No HTTP, no FastAPI — just functions that take dependencies and return dicts.

Functions:
    analyze_news_text  — paste news → extract + LLM verdict

分层结构（2026-12 拆分，本文件只保留编排入口）:
    assessment.py          — LLM 评判引擎（JSON 主路径 + free-text 降级）
    assessment_fallback.py — 降级解析器 + 规则兜底 + prompt 截断
    analysis_contract.py   — 输出契约校验（verification / next_node / star50）
    analysis_context.py    — prompt 上下文构造 + 完整文本重建
文件尾 re-export 全部迁出名字，既有 import 路径保持兼容。
"""
import logging

from financial_rag.judge.assessment import _llm_news_assessment
from financial_rag.judge.assessment_fallback import _heuristic_assessment
from financial_rag.judge.analysis_contract import (
    _fallback_next_node, _direction_anchor_warning,
)
from financial_rag.evidence.analysis_context import (
    _build_star50_context, _build_historical_cases, _build_market_context,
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
    source_region: str = "",
) -> dict:
    """Analyze pasted news text: structured extraction + bullish/bearish verdict.

    Args:
        text: raw news text
        query: 保留兼容（KB 检索已摘除，不再使用）
        llm: DashScope LLM instance (None → rule-based fallback)
        retriever: 保留兼容（KB 检索已摘除，不再使用）
        kb_built: 保留兼容（KB 检索已摘除，不再使用）
        source_region: 新闻来源地域 domestic/international，透传 synthesize 乘地域幅度因子；缺省中性

    Returns:
        dict with assessment, analysis, metrics, entities, doc_type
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

    # 1a2. 输入侧可靠性（2026-12-14）：原文超研判 prompt 限额时先压缩为已核验事实清单
    #      LLM 抽取式压缩 + 程序逐字核验（幻觉数字/改写引文整条丢弃）；
    #      短文本/无 LLM 不触发，主链路行为不变；压缩失败诚实缺席照旧截断
    from financial_rag.judge.assessment_fallback import _PROMPT_TEXT_LIMIT
    news_facts_block = ""
    news_facts_stats = None
    if llm and len(text) > _PROMPT_TEXT_LIMIT:
        from financial_rag.tools.extraction.extraction_tools import (
            compress_news_facts, render_news_facts,
        )
        news_facts_stats = compress_news_facts(text, llm=llm)
        news_facts_block = render_news_facts(news_facts_stats)
        logger.info(f"[analyze_news] 长文压缩: {news_facts_stats.get('n_raw')}条 → 核验保留"
                    f"{news_facts_stats.get('n_kept')}条 (丢弃{news_facts_stats.get('n_dropped')}, "
                    f"available={news_facts_stats.get('available')})")

    # 1b. 自研评判前置：重大性硬门槛（不做个股映射，只看指数）
    #     门槛决定要不要向 LLM 要幅度（小新闻不追求准确率，不做温度）
    from financial_rag.judge import judgment
    pre_event, _ = judgment.classify_event(text)
    pre_materiality = judgment.score_materiality(text, metrics_clean, pre_event)
    star50_context = _build_star50_context(pre_materiality)
    logger.info(f"[analyze_news] 重大性前置: {pre_materiality['score']}分 "
                f"material={pre_materiality['is_material']} 事件={pre_event} "
                f"传导={judgment.transmission_factor(pre_event, pre_materiality)}")

    # 1c. 判断增强：重大事件金融常识框架 + 历史同类研判佐证（台账实证，零编造）
    #     框架告诉 LLM 判断出重大新闻后该从什么维度看；历史佐证用台账真实样本校准幅度
    from financial_rag import prompts
    from financial_rag.review import verdict as verdict_ledger
    event_framework = prompts.render_event_framework(pre_event)
    next_node_playbook = prompts.render_next_node_playbook(pre_event)
    terminal_playbook = prompts.render_terminal_playbook(pre_event)
    _companies = entities_clean.get("companies") or []
    _target_hint = ""
    if _companies:
        _first = _companies[0]
        _target_hint = (_first.get("name", "") if isinstance(_first, dict) else str(_first)).strip()
    hist_cases = verdict_ledger.find_similar_verdicts(pre_event, target_name=_target_hint, news_text=text)
    # 同类基率（全量统计，非 3 条样本）：命中率/幅度中位数注入 prompt，样本不足诚实标注
    base_rate = verdict_ledger.base_rate(pre_event, news_text=text)
    historical_cases = _build_historical_cases(hist_cases, base_rate=base_rate)
    # 事件链前情：观察期内全部在途研判注入（不预筛，相关性由 LLM 判），输出 chain_relation
    active_cases = verdict_ledger.find_active_related(news_text=text)
    active_events = _build_active_events(active_cases)
    logger.info(f"[analyze_news] 判断增强: 事件框架={pre_event}, 历史同类佐证={len(hist_cases)}条, "
                f"同类基率 n={base_rate.get('n_total')}/resolved={base_rate.get('n_resolved')}"
                f"(reliable={base_rate.get('reliable')}), 在途前情={len(active_cases)}条")

    # 1d. 市场环境：两市成交额流动性背景（输入支撑输出，LLM 判幅度/写 basis 时参考）
    #     + 外部引领市场（纳指ETF）槽位：真实 feed 才给数字，未登记诚实缺席
    #     + 指数自身量能（量价配合背景）：真实 feed 才给数字，最新日未登记诚实缺席
    from financial_rag.chart import market
    env_state = market.market_environment()
    turnover_state = env_state["turnover"]
    external_state = env_state["external"]
    regime_state = env_state["regime"]
    volume_state = env_state["index_volume"]
    market_context = _build_market_context(turnover_state, external_state, regime_state, volume_state)
    logger.info(f"[analyze_news] 市场环境: 成交额={turnover_state.get('latest_amount')}亿 "
                f"{turnover_state.get('trend', 'N/A')} (source={turnover_state.get('data_source')}), "
                f"自身量能={volume_state.get('trend', 'N/A')} (source={volume_state.get('data_source')})")

    # 2. KB 检索已摘除（2026-12 减负）：重大新闻大概率不在 KB、恒零命中；
    #    judgment 侧零命中弃权逻辑不变，检索引擎与 KB 管理保留可恢复

    # 3. LLM assessment or rule-based fallback
    import time as _time
    _t_assess = _time.time()
    if llm:
        assessment, structured, confidence, analysis_path, assessment_stats = _llm_news_assessment(llm, text, doc_type, metrics_clean, entities_clean, star50_context, event_framework, historical_cases, market_context=market_context, active_events=active_events, next_node_playbook=next_node_playbook, terminal_playbook=terminal_playbook, news_facts=news_facts_block)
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

    # 3b. 大利空后短期大利好：系统侧确定性对冲防备（2026-12 用户追加）
    #     不靠 LLM 自觉：台账近 N 天内有重大利空 + 本条为大利好 → 强制标存货对冲式投放
    #     （hedge_level=strong / hedge_type=counter_negative），幅度折扣与机器裁断自动生效
    recent_negatives = verdict_ledger.recent_major_negatives(news_text=text)
    if verdict_ledger.apply_recent_negative_hedge(structured, recent_negatives):
        _top = recent_negatives[0]
        assessment_stats.setdefault("validation_warnings", []).append(
            f"系统检测：近 {verdict_ledger.RECENT_NEGATIVE_HEDGE_DAYS} 天内有重大利空"
            f"「{(_top.get('topic') or '')[:30]}」（id={_top.get('id', '')}），本条大利好紧随其后，"
            f"已标记存货对冲式投放（hedge_level=strong，幅度与置信度自动折扣）")

    # Extract plain-text analysis from structured dict
    analysis_text = structured.get("analysis", "") if isinstance(structured, dict) else str(structured)

    # 4. 自研评判机制合成：KB 侧 20%（零命中弃权）+ （规则质量 + LLM 判断）侧 80%
    #    方向不翻转，KB 矛盾只降置信度；温度只对重大新闻给
    if not isinstance(structured, dict):
        structured = {}
    judged = judgment.synthesize(
        text, structured, assessment, confidence,
        metrics=metrics_clean, entities=entities_clean,
        source_region=source_region, market_regime=regime_state,
        market_turnover=turnover_state)
    # 重大性决策告警（2026-12 有限放权）：放行/翻案/规则底线/拦截全部落告警留痕，不静默
    trace = judged["judgment_trace"]
    decision = trace.get("decision") or {}
    mismatch = trace.get("gate_mismatch")
    if decision.get("source") == "llm_review":
        rule_d, final_d = decision.get("rule") or {}, decision.get("final") or {}
        assessment_stats["validation_warnings"].append(
            f"重大性复核放行（{decision.get('policy')}）：规则「{rule_d.get('event_type')}」"
            f"{rule_d.get('score')}分(material={rule_d.get('is_material')}) 未达门槛，"
            f"LLM 高置信+有事实依据放行，后置「{final_d.get('event_type')}」"
            f"{final_d.get('score')}分(material={final_d.get('is_material')})；事件与幅度以后置为准")
    elif decision.get("source") == "llm_primary" and decision.get("flipped"):
        rule_d, final_d = decision.get("rule") or {}, decision.get("final") or {}
        assessment_stats["validation_warnings"].append(
            f"重大性决策翻转（llm_primary）：规则「{rule_d.get('event_type')}」"
            f"{rule_d.get('score')}分(material={rule_d.get('is_material')}) → "
            f"最终「{final_d.get('event_type')}」{final_d.get('score')}分"
            f"(material={final_d.get('is_material')})；{decision.get('reason', '')}")
    elif mismatch:
        # final_* = 最终结论，llm_event_* = LLM 提议的事件改写（旧台账无 llm_event_* 时回落 final_* 兼容）
        llm_ev = mismatch.get("llm_event", mismatch.get("final_event"))
        llm_sc = mismatch.get("llm_event_score", mismatch.get("final_score"))
        llm_mat = mismatch.get("llm_event_material", mismatch.get("final_material"))
        if mismatch.get("blocked_flip"):
            assessment_stats["validation_warnings"].append(
                f"重大性前后置口径不一致：前置规则「{mismatch['rule_event']}」"
                f"{mismatch['rule_score']}分(material={mismatch['rule_material']})，"
                f"LLM 改写事件「{llm_ev}」{llm_sc}分"
                f"(material={llm_mat}) 绕过门槛已被拦截，回退规则分类")
        elif mismatch.get("resolution") == "rule_floor":
            assessment_stats["validation_warnings"].append(
                f"重大性前后置口径不一致：前置规则「{mismatch['rule_event']}」"
                f"{mismatch['rule_score']}分(material={mismatch['rule_material']})，"
                f"LLM 改写事件「{llm_ev}」{llm_sc}分"
                f"(material={llm_mat})；规则判重大为底线，仅留痕，维持规则分类与重大结论")
        elif mismatch.get("resolution") == "llm_primary":
            assessment_stats["validation_warnings"].append(
                f"重大性前后置口径不一致（llm_primary）：前置规则「{mismatch['rule_event']}」"
                f"{mismatch['rule_score']}分(material={mismatch['rule_material']})，"
                f"LLM 改写事件「{llm_ev}」{llm_sc}分"
                f"(material={llm_mat})；最终「{mismatch['final_event']}」{mismatch['final_score']}分"
                f"(material={mismatch['final_material']})以 LLM 独立视图为准")
        else:
            assessment_stats["validation_warnings"].append(
                f"重大性前后置口径不一致：前置规则「{mismatch['rule_event']}」"
                f"{mismatch['rule_score']}分(material={mismatch['rule_material']})，"
                f"后置采纳 LLM 事件「{mismatch['final_event']}」{mismatch['final_score']}分"
                f"(material={mismatch['final_material']})；幅度与建档以后置为准")
    elif decision.get("llm_disagrees") or decision.get("flipped"):
        assessment_stats["validation_warnings"].append(
            f"重大性决策留痕（{decision.get('policy')}·来源 {decision.get('source')}）："
            f"{decision.get('reason') or 'LLM 视图与规则结论分歧'}")
    # grade 与重大性参考锚点脱节（major 但重大性未达门槛）→ 留痕不翻转，方向与强度仍以 LLM 为准
    pre_threshold = pre_materiality.get("threshold", judgment.MATERIALITY_THRESHOLD)
    if structured.get("verdict_grade") == "major" and pre_materiality["score"] < pre_threshold:
        assessment_stats["validation_warnings"].append(
            f"verdict_grade=major 但重大性仅 {pre_materiality['score']}分"
            f"(<{pre_threshold})，强度分层与规则锚点不一致，以 LLM 判断为准")
    # 方向锚定软校验（2026-12-24）：制裁/管制类判利好且高置信/重大 → 留痕警告（不翻转方向）
    _anchor_warn = _direction_anchor_warning(judged["materiality"].get("event_type"), structured)
    if _anchor_warn:
        assessment_stats.setdefault("validation_warnings", []).append(_anchor_warn)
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
        "analysis_path": analysis_path,
        "assessment_stats": assessment_stats,
        # 长文压缩层统计（短文本为 None）：前端/复盘可观测核验丢弃账目
        "news_facts": news_facts_stats,
        "materiality": judged["materiality"],
        # 建档时行情分档（2026-12-14）：随台账落盘，供下跌仓位封顶与分行情战绩统计
        "market_regime": regime_state.get("regime", "unknown"),
        "star50_impact": judged["star50_impact"],
        "judgment_trace": judged["judgment_trace"],
        "next_node": structured.get("next_node"),
        # 概率输出层（2026-12 P0）：p_hit/p_big_move，随台账落盘做 Brier 与可靠性分箱
        "probabilities": structured.get("probabilities"),
        # 同类基率（台账实证全量统计）：前端可展示"同类命中率/幅度中位"，样本不足时 reliable=False
        "base_rate": base_rate,
        # 判断增强：LLM 思考计划（可见+优化抓手，随 structured 透传）+ 历史同类佐证（台账实证）
        "reasoning_plan": structured.get("reasoning_plan", ""),
        "historical_cases": hist_cases,
        # 事件链：在途前情列表（chain_relation 随 structured 自动透传）
        "active_events": active_cases,
        # 市场环境：两市成交额快照（输入支撑输出，前端可展示流动性背景）
        "market_turnover": turnover_state,
        # 指数自身量能快照（2026-12-16）：最新成交量/均量/放缩量，前端可展示量能背景
        "index_volume": volume_state,
    }


# ---------------------------------------------------------------------------
# Backward-compatible re-exports（拆分前的模块面，既有 import 路径不变）
# ---------------------------------------------------------------------------

from financial_rag.judge.assessment import _llm_news_assessment  # noqa: F401, E402
from financial_rag.judge.assessment_fallback import (  # noqa: F401, E402
    _POSITIVE_KW, _NEGATIVE_KW, _POSITIVE_RE, _NEGATIVE_RE,
    _PROMPT_TEXT_LIMIT, _TRUNCATION_MARKER, _truncate_for_prompt,
    _parse_verdict, _parse_verdict_grade, _extract_confidence,
    _text_to_structured_news,
    _heuristic_assessment,
)
from financial_rag.judge.analysis_contract import (  # noqa: F401, E402
    _VERDICT_ENUM, _GRADE_ENUM, _CONFIDENCE_ENUM, _HORIZON_TYPE_ENUM, _VERIFICATION_DEFAULT_DAYS,
    _ABS_DATE_RE, _SPIN_NODE_RE,
    _check_star50_impact, _check_materiality_view, _check_verdict_grade, _default_verification, _normalize_verification,
    _direction_anchor_warning,
    _fallback_next_node, _normalize_next_node, _validate_assessment,
)
from financial_rag.evidence.analysis_context import (  # noqa: F401, E402
    _build_star50_context, _build_historical_cases, _build_market_context,
    build_full_analysis_text,
)