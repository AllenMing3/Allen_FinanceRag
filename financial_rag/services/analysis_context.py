"""
Financial RAG — Analysis Context Support

prompt 上下文构造与 grounding 支撑（从 services/analysis.py 拆出）。

Functions:
    _search_kb               — KB 单发检索 + 诊断信息
    _build_star50_context    — 科创50 重大性判定注入文本
    _build_historical_cases  — 台账历史同类佐证渲染（零编造）
    _build_active_events     — 在途相关重大事件渲染（事件链前情，零编造）
    build_full_analysis_text — 结构化输出 → 完整分析文本（唯一真相源，
                               同时供 API Guard 校验与 Agent ScoringAgent 上下文）
"""
import logging

logger = logging.getLogger(__name__)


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


def _build_historical_cases(cases: list) -> str:
    """把台账同类历史研判渲染成注入 prompt 的佐证文本（零编造：只呈现真实样本）。

    空样本诚实标注“暂无”，不编造历史；实际幅度区分 mock/user_feed 来源与窗口是否走完。
    """
    if not cases:
        return "（暂无历史同类样本，台账积累中；不要编造历史事件或幅度）"
    hv_map = {"correct": "人判对", "wrong": "人判错", "inconclusive": "无法判定"}
    verdict_cn = {"bullish": "利好", "bearish": "利空", "neutral": "中性"}
    lines = []
    for c in cases:
        pred = c.get("predicted_pct")
        pred_s = (f"[{pred[0]}, {pred[1]}]%"
                  if isinstance(pred, (list, tuple)) and len(pred) == 2 else "未给幅度")
        actual = c.get("actual_pct")
        if actual is None:
            act_s = "尚无行情验证"
        else:
            src = "（模拟数据）" if c.get("data_source") == "mock" else ""
            wc = "窗口走完" if c.get("window_complete") else "窗口未走完"
            act_s = f"实际 {actual:+.2f}%{src}，{wc}"
        hv_s = hv_map.get(c.get("human_verdict"), "未裁决")
        tgt = c.get("target_name") or "无明确标的"
        lines.append(f"- {c.get('created_at', '')} {tgt} {verdict_cn.get(c.get('verdict'), c.get('verdict', ''))}："
                     f"当时预测 {pred_s}；{act_s}；{hv_s}")
    return "\n".join(lines)


def _build_active_events(cases: list) -> str:
    """把在途相关重大事件研判渲染成注入 prompt 的前情文本（零编造：只呈现真实建档）。

    空样本诚实标注“无在途”；id 透出供 LLM 在 chain_relation 中引用（禁止编造）。
    """
    if not cases:
        return "（当前无在途重大事件研判，chain_relation 请输出 null；不要编造前情）"
    verdict_cn = {"bullish": "利好", "bearish": "利空", "neutral": "中性"}
    grade_cn = {"major": "重大", "moderate": "中等", "minor": "轻微"}
    lines = []
    for c in cases:
        pred = c.get("predicted_pct")
        pred_s = (f"[{pred[0]}, {pred[1]}]%"
                  if isinstance(pred, (list, tuple)) and len(pred) == 2 else "未给幅度")
        v = verdict_cn.get(c.get("verdict"), c.get("verdict", ""))
        grade = grade_cn.get(c.get("verdict_grade"), "")
        grade_s = f"×{grade}" if grade else ""
        left = c.get("days_left")
        win_s = (f"短期窗 {c.get('due_at', '')} 到期（剩 {left} 天）"
                 if isinstance(left, int) and left >= 0
                 else f"短期窗 {c.get('due_at', '')} 已到期待裁决")
        if c.get("ferment_due_at"):
            win_s += f"，发酵窗 {c['ferment_due_at']} 到期"
        node = c.get("next_node") or {}
        node_s = f"；下一节点：{node.get('event', '')}" if isinstance(node, dict) and node.get("event") else ""
        title = c.get("topic") or c.get("news_excerpt", "")
        lines.append(f"- id={c.get('id', '')} {c.get('created_at', '')} {title}："
                     f"{v}{grade_s}，预测 {pred_s}；{win_s}{node_s}")
    return "\n".join(lines)


def _build_market_context(state: dict) -> str:
    """把两市成交额快照渲染为注入 prompt 的流动性背景（输入支撑输出）。

    纯渲染：state 由调用方从 market.market_turnover_state() 取。
    成交额是市场环境不是新闻事件，明确禁止当作 key_signal 的原文证据。
    只有用户每日 feed 的真实数据才渲染；mock 数字宁可缺席——给具体数值再配一句
    "判幅度须结合流动性"，LLM 会拿假流动性去调幅度，那是假精度。
    """
    if not state or not state.get("available"):
        return "（两市成交额数据暂缺，无法判断流动性环境；禁止编造成交额数字）"
    if state.get("data_source") != "user_feed":
        return ("（两市成交额仅有模拟数据，不可用于判断真实流动性环境；"
                "判幅度与写 basis 时忽略流动性因素，禁止编造成交额数字）")
    return (
        f"两市成交额（沪深合计）：最新 {state['latest_amount']:.0f} 亿元（{state['last_date']}），"
        f"近{state['lookback_days']}日均值 {state['avg_amount']:.0f} 亿元，"
        f"较均值 {state['ratio_vs_avg_pct']:+.1f}%（{state['trend']}）。数据源：用户每日 feed。\n"
        "用法：放量环境承接力强，利好易放大、利空易消化；缩量环境承接力弱，利好易受抑、利空易放大。"
        "判幅度与写 basis 时须结合此流动性背景；但成交额本身不是新闻事件，不得当作 key_signal 的原文证据。"
    )


def build_full_analysis_text(result: dict) -> str:
    """Reconstruct a comprehensive analysis text from structured output.

    The Guard checks a single text string, but the LLM outputs structured JSON
    with separate fields (key_signals, impact, risks, watch_next, etc.).
    We rebuild a text that mirrors what the user actually sees on screen,
    so L4 structure matching and L5/L6 semantic auditing work correctly.

    唯一真相源：API 层 Guard 校验与 Agent 链 ScoringAgent 上下文共用本函数，
    确保两条通路检查的文本和用户看到的一致。
    """
    parts = []
    structured = result.get("structured", {})
    analysis_text = result.get("analysis", "")

    # Key signals
    signals = structured.get("key_signals", [])
    if signals:
        parts.append("关键信号：")
        for sig in signals:
            if isinstance(sig, dict):
                parts.append(f"  - {sig.get('signal', '')}")
            else:
                parts.append(f"  - {sig}")

    # Impact dimensions
    impact = structured.get("impact", {})
    if impact:
        summaries = [v.get("summary", "") for v in impact.values() if isinstance(v, dict) and v.get("summary")]
        if summaries:
            parts.append(f"影响分析：{'；'.join(summaries)}")

    # Main analysis text
    if analysis_text:
        parts.append(f"综合分析：{analysis_text}")

    # Sub-topics (topic research)
    sub_topics = structured.get("sub_topics", [])
    if sub_topics:
        parts.append("子话题：")
        for st in sub_topics:
            if isinstance(st, dict):
                parts.append(f"  - {st.get('name', '')}: {st.get('summary', '')}")

    # Investment implication (topic research)
    impl = structured.get("investment_implication", "")
    if impl:
        parts.append(f"投资启示：{impl}")

    # Risks
    risks = structured.get("risks", [])
    if risks:
        parts.append("风险提示：")
        for r in risks:
            parts.append(f"  - {r}")

    # Watch next
    watch = structured.get("watch_next", [])
    if watch:
        parts.append("后续关注：")
        for w in watch:
            parts.append(f"  - {w}")

    return "\n".join(parts) if parts else analysis_text