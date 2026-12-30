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


def _preclassify_event_llm(llm, text: str) -> str:
    """LLM 轻量事件预分类（12 类，极小 JSON 调用）—— 替代词表 classify_event。

    仅用于选择金融常识框架/节点候选/历史同类路由，不参与重大性/幅度判定。
    失败/非法一律回落 "other"（不阻断主链路，不抛错）。
    """
    from financial_rag.judge.judgment import EVENT_TYPES
    from financial_rag.llm.hook import llm_json
    from financial_rag.prompts import NEWS_EVENT_CLASSIFY_SYSTEM, NEWS_EVENT_CLASSIFY_USER

    try:
        data = llm_json(
            NEWS_EVENT_CLASSIFY_USER.format(text=(text or "")[:2000]),
            llm=llm, system=NEWS_EVENT_CLASSIFY_SYSTEM,
            max_tokens=80, temperature=0.0, use_cache=True,
        )
    except Exception as exc:  # noqa: BLE001 — 预分类是增强，失败不阻断主研判
        logger.warning(f"[analyze_news] LLM 事件预分类失败，回落 other: {exc}")
        return "other"
    raw = data.get("event_type") if isinstance(data, dict) else None
    et = raw.strip() if isinstance(raw, str) else ""
    if et not in EVENT_TYPES:
        logger.info(f"[analyze_news] LLM 事件预分类非法/缺失 {et!r}，回落 other")
        return "other"
    return et


# ---------------------------------------------------------------------------
# 事件链关系语义软校验（2026-12）：只警告不翻转、不阻断
# ---------------------------------------------------------------------------

def _chain_relation_warning(structured: dict, active_cases: list) -> str:
    """检验 chain_relation 的语义一致性：关联 id 须在注入前情列表；
    reinforce 方向须与前情一致（prompt 已禁止反向 reinforce，这里留痕兜底）。"""
    cr = structured.get("chain_relation") if isinstance(structured, dict) else None
    if not isinstance(cr, dict) or not cr.get("related_verdict_id"):
        return ""
    rid = str(cr.get("related_verdict_id"))
    target = next((c for c in (active_cases or [])
                   if isinstance(c, dict) and c.get("id") == rid), None)
    if target is None:
        return f"chain_relation 关联前情 {rid} 不在注入前情列表（建档时将被丢弃该关联）"
    rel = str(cr.get("relation") or "").strip().lower()
    if rel == "reinforce":
        d_now = str(structured.get("verdict") or "").strip().lower()
        d_prev = str(target.get("verdict") or "").strip().lower()
        if d_now in ("bullish", "bearish") and d_prev in ("bullish", "bearish") and d_now != d_prev:
            return (f"chain_relation=reinforce 但本条方向（{d_now}）与前情"
                    f"「{target.get('topic', '')}」方向（{d_prev}）相反，应改判 weaken/override/independent")
    return ""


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
        llm: DeepSeek LLM instance (None → rule-based fallback)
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

    # 1b. 事件预分类 + 研判口径（2026-12 拆墙：主链路不再用关键词词表做分类/重大性门槛）
    #     有 LLM：轻量语义预分类（12 类）选事件框架/节点候选/历史同类路由，
    #     重大性全交主研判 materiality_view；无 LLM：离线降级走 rule_only（词表仅此路径使用）
    from financial_rag.judge import judgment
    if llm:
        pre_event = _preclassify_event_llm(llm, text)
        mat_policy = None
    else:
        pre_event, _ = judgment.classify_event(text)
        mat_policy = "rule_only"
    star50_context = _build_star50_context()
    logger.info(f"[analyze_news] 事件预分类: 事件={pre_event} "
                f"策略={mat_policy or '默认(llm_primary)'}")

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
    #     + 量价定性（5日均量 vs 前20日均量方向 × 同窗价格方向，2026-12-29）
    from financial_rag.chart import market
    env_state = market.market_environment()
    turnover_state = env_state["turnover"]
    external_state = env_state["external"]
    regime_state = env_state["regime"]
    volume_state = env_state["index_volume"]
    volume_price = env_state["volume_price"]
    market_context = _build_market_context(
        turnover_state, external_state, regime_state, volume_state, volume_price)
    logger.info(f"[analyze_news] 市场环境: 成交额={turnover_state.get('latest_amount')}亿 "
                f"{turnover_state.get('trend', 'N/A')} (source={turnover_state.get('data_source')}), "
                f"自身量能={volume_state.get('trend', 'N/A')} (source={volume_state.get('data_source')}), "
                f"量价定性={volume_price.get('label', 'N/A')}")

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

    # 事件链关系语义软校验（2026-12）：reinforce 方向/前情 id 一致性留痕，不阻断主链路
    if isinstance(structured, dict):
        _chain_warn = _chain_relation_warning(structured, active_cases)
        if _chain_warn:
            assessment_stats.setdefault("validation_warnings", []).append(_chain_warn)

    # 4. 自研评判机制合成（llm_primary 主链路纯语义；无 LLM 离线降级走 rule_only）
    #    方向不翻转；温度只对重大新闻给
    if not isinstance(structured, dict):
        structured = {}
    judged = judgment.synthesize(
        text, structured, assessment, confidence,
        metrics=metrics_clean, entities=entities_clean,
        source_region=source_region, market_regime=regime_state,
        market_turnover=turnover_state, policy=mat_policy)
    # 重大性决策留痕（2026-12 拆墙）：llm_primary 无规则对照，不再有放行/翻案/锚点告警；
    # 诚实降级（缺独立视图）与 rule_only 口径不一致仅记日志，不污染 validation_warnings
    trace = judged["judgment_trace"]
    decision = trace.get("decision") or {}
    if decision.get("source") == "llm_missing_view":
        logger.warning(f"[analyze_news] {decision.get('reason', '')}")
    elif decision.get("policy") == "rule_only" and trace.get("gate_mismatch"):
        logger.info(f"[analyze_news] rule_only 前后置口径不一致: {trace['gate_mismatch']}")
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

    # 4c. 建议仓位单点定标（方案 A）：波动率定仓（ATR 止损）+ 量能 / K 线修正；
    #     落在研判结果里供前端直接消费，建档时原样落台账快照（前端不再镜像计算）
    position_plan = None
    try:
        anchor_price, anchor_date, anchor_source = 0.0, "", "absent"
        try:
            df_anchor, anchor_source = market.get_index_kline(market.DEFAULT_INDEX, days=1)
            if not df_anchor.empty:
                _ar = df_anchor.iloc[-1]
                anchor_price = float(_ar["close"])
                anchor_date = _ar["date"].strftime("%Y-%m-%d")
        except Exception as _e:
            logger.warning(f"[analyze_news] 仓位锚点行情获取失败: {_e}")
        chain_rel = structured.get("chain_relation") if isinstance(structured.get("chain_relation"), dict) else None
        chain_ctx = None
        if chain_rel and chain_rel.get("related_verdict_id"):
            try:
                chain_ctx = verdict_ledger.chain_position_context(chain_rel["related_verdict_id"])
            except Exception as _e:
                logger.warning(f"[analyze_news] 事件链仓位上下文读取失败: {_e}")
        position_plan = judgment.build_position_plan(
            structured, judged["star50_impact"], confidence=confidence,
            anchor_price=anchor_price, anchor_date=anchor_date,
            anchor_source=anchor_source, regime=regime_state.get("regime") or "",
            turnover=turnover_state, volume_price=volume_price,
            kline=env_state.get("kline"), chain_relation=chain_rel, chain_context=chain_ctx)
    except Exception as e:
        logger.warning(f"[analyze_news] 建议仓位定标失败: {e}")
        position_plan = None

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
        # 非重大弱参考（2026-12）：非重大但方向明确时的规则侧弱幅度参考（不建档不入台账，仅供参考）
        "reference_impact": judged.get("reference_impact"),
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
        # 量价定性快照（2026-12-29）：5日均量 vs 前20日均量方向 × 同窗价格方向（9 象限标签）
        "volume_price": volume_price,
        # 建议仓位单点定标（2026-12 方案 A）：ATR 止损 + 风险预算 + 量能/K线修正（前端直读，建档落快照）
        "position_plan": position_plan,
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