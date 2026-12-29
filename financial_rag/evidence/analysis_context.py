"""
Financial RAG — Analysis Context Support

prompt 上下文构造与 grounding 支撑（从 judge/analysis.py 拆出）。

Functions:
    _build_star50_context    — 科创50 重大性判定注入文本
    _build_historical_cases  — 台账历史同类佐证渲染（零编造）+ 同类基率统计块
    _render_base_rate        — 同类基率渲染（命中率/幅度中位数，样本不足诚实标注）
    _build_active_events     — 在途相关重大事件渲染（事件链前情，零编造）
    build_full_analysis_text — 结构化输出 → 完整分析文本（唯一真相源，
                               同时供 API Guard 校验与 Agent ScaffoldAgent 上下文）
"""
import logging

logger = logging.getLogger(__name__)


def _build_star50_context(materiality: dict = None) -> str:
    """构造注入 prompt 的科创50 研判口径（2026-12 拆墙：不再注入旧规则粗筛分/事件类型/二级信息摘录）。

    重大性、事件分类、影响面全部由 LLM 语义字段独立判断（materiality_view + event_type）；
    系统只给指数口径、影响面传导档位语义与输出纪律。materiality 参数仅为旧调用兼容保留。
    """
    from financial_rag.judge.judgment import load_star50

    meta = load_star50()["meta"]
    lines = [
        f"指数：{meta.get('index_name', '科创50')}（{meta.get('index_code', '000688.SH')}）",
        "口径：只看指数这一个指标，不做个股映射（不列成分股、不给个股权重与幅度）",
        "重大性：由你的 materiality_view 独立语义判断（is_material/confidence/impact_scope/basis/key_terms/key_numbers），"
        "系统不再用关键词词表或规则分做门槛（旧规则分越宽松/未过门槛均不构成放行依据）",
        "影响面传导分档（由 materiality_view.impact_scope 语义决定）：sector=影响整个科创板/产业链（传导 1.0）／"
        "industry=影响细分赛道供需（0.8）／company=主要影响单一公司（0.5）；"
        "confidence 决定幅度强度与区间不确定度（high/medium/low）",
        "幅度纪律：materiality_view.is_material=true 时才给 star50_impact 幅度区间；"
        "判未达门槛时 star50_impact 输出 null，只做方向与简析，禁止硬凑数字",
        "无论是否重大，有真实可期的事件才给 next_node（只给相对窗口，禁止绝对日期）；"
        "没有则输出 null，禁止把验证窗口包装成节点事件",
    ]
    return "\n".join(lines)


def _render_base_rate(br: dict) -> str:
    """同类基率统计块（台账实证，按口径分列）：样本不足时诚实标“暂无可靠基率”。

    幅度中位跨口径不可比 → 优先渲染终局口径（terminal）；终局无样本时回落旧短期口径并显式标注。
    基率是起点不是结论：本次事件与同类有差异时由 LLM 按框架维度调整并说明理由。
    """
    if not br or not br.get("n_total"):
        return "同类基率：台账暂无该类事件样本（不编造命中率与幅度中位数）。"
    by_cal = br.get("by_caliber") or {}
    term = by_cal.get("terminal")
    legacy = by_cal.get("reaction_v1")
    if term and term.get("n_total"):
        stat, caliber_note = term, "终局累计口径"
    elif legacy and legacy.get("n_total"):
        stat, caliber_note = legacy, "旧短期窗口径（幅度是短期量级，勿与终局累计直接对比）"
    else:
        stat, caliber_note = br, "跨口径合计"
    if not stat.get("reliable"):
        return (f"同类基率（{caliber_note}）：台账同类建档 {stat['n_total']} 条，"
                f"但已裁决仅 {stat.get('n_resolved', 0)} 条"
                f"（需 ≥{stat.get('min_resolved', 3)} 条才算基率）→ 暂无可靠命中率；"
                "请按事件框架给的经验基线判断，禁止编造命中率或历史幅度。")
    lines = [f"同类基率（台账实证·{caliber_note}：{stat['n_total']} 条建档 / {stat['n_resolved']} 条已裁决）：",
             f"- 方向命中率 {stat['hit_rate']:.0%}（correct/(correct+wrong)）"]
    if stat.get("median_pred_abs_pct") is not None:
        lines.append(f"- 当时预测幅度中位 |{stat['median_pred_abs_pct']}%|")
    if stat.get("median_actual_abs_pct") is not None:
        mock_note = (f"（其中 {stat['n_actual_mock']} 条为模拟数据，勿当真实校准）"
                     if stat.get("n_actual_mock") else "")
        lines.append(f"- 裁决窗走完样本 {stat['n_actual']} 条，实际涨跌中位 "
                     f"|{stat['median_actual_abs_pct']}%|{mock_note}")
    lines.append("用法：基率是起点不是结论——本次事件与同类有差异时按框架维度调整，并在 basis 说明调整理由。")
    return "\n".join(lines)


def _build_historical_cases(cases: list, base_rate: dict = None) -> str:
    """把台账同类历史研判渲染成注入 prompt 的佐证文本（零编造：只呈现真实样本）。

    空样本诚实标注“暂无”，不编造历史；实际幅度区分 mock/user_feed 来源与窗口是否走完。
    base_rate 给定时前置同类基率统计块（命中率/幅度中位数），让框架里“取基线上沿/下沿”有落点。
    """
    blocks = []
    if base_rate:
        blocks.append(_render_base_rate(base_rate))
    if not cases:
        blocks.append("（暂无历史同类样本，台账积累中；不要编造历史事件或幅度）")
        return "\n\n".join(blocks)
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
        cal_s = ("（旧短期窗口径，幅度勿与终局累计直接对比）"
                 if c.get("caliber") == "reaction_v1" else "")
        lines.append(f"- {c.get('created_at', '')} {tgt} {verdict_cn.get(c.get('verdict'), c.get('verdict', ''))}："
                     f"当时预测 {pred_s}；{act_s}；{hv_s}{cal_s}")
    blocks.append("\n".join(lines))
    blocks.append("用法：历史预测区间只作同类样本参照，不是本次锚点——先按本条新闻的量级/影响面独立估计，再对照历史；不要在上一条预测区间上微调。")
    return "\n\n".join(blocks)


def _build_active_events(cases: list) -> str:
    """把在途相关重大事件研判渲染成注入 prompt 的前情文本（零编造：只呈现真实建档）。

    空样本诚实标注“无在途”；id 透出供 LLM 在 chain_relation 中引用（禁止编造）。
    """
    if not cases:
        return "（当前无在途重大事件研判，chain_relation 请输出 null；不要编造前情）"
    verdict_cn = {"bullish": "利好", "bearish": "利空", "neutral": "中性"}
    grade_cn = {"major": "重大", "moderate": "温和", "minor": "轻微"}
    lines = []
    for c in cases:
        pred = c.get("predicted_pct")
        pred_s = (f"[{pred[0]}, {pred[1]}]%"
                  if isinstance(pred, (list, tuple)) and len(pred) == 2 else "未给幅度")
        v = verdict_cn.get(c.get("verdict"), c.get("verdict", ""))
        grade = grade_cn.get(c.get("verdict_grade"), "")
        grade_s = f"×{grade}" if grade else ""
        left = c.get("days_left")
        is_terminal = c.get("caliber") == "terminal"
        due = (c.get("terminal_due_at") or c.get("due_at", "")) if is_terminal \
            else c.get("due_at", "")
        win_label = "终局窗" if is_terminal else "短期窗"
        win_s = (f"{win_label} {due} 到期（剩 {left} 天）"
                 if isinstance(left, int) and left >= 0
                 else f"{win_label} {due} 已到期待裁决")
        if is_terminal:
            if c.get("due_at"):
                win_s += f"；过程观察窗 {c['due_at']}"
        elif c.get("ferment_due_at"):
            win_s += f"，发酵窗 {c['ferment_due_at']} 到期"
        node = c.get("next_node") or {}
        node_s = f"；下一节点：{node.get('event', '')}" if isinstance(node, dict) and node.get("event") else ""
        extra = []
        if c.get("volume_price_label"):
            extra.append(f"建档量价：{c['volume_price_label']}")
        if isinstance(c.get("position_pct"), int) and not isinstance(c.get("position_pct"), bool):
            extra.append(f"建档时建议仓位 {c['position_pct']}%")
        extra_s = ("；" + "，".join(extra)) if extra else ""
        title = c.get("topic") or c.get("news_excerpt", "")
        lines.append(f"- id={c.get('id', '')} {c.get('created_at', '')} {title}："
                     f"{v}{grade_s}，预测 {pred_s}；{win_s}{node_s}{extra_s}")
    return "\n".join(lines)


def _build_market_context(state: dict, external: dict = None, regime: dict = None,
                          volume: dict = None, volume_price: dict = None) -> str:
    """把两市成交额快照渲染为注入 prompt 的流动性背景（输入支撑输出）。

    纯渲染：state 由调用方从 market.market_turnover_state() 取。
    成交额是市场环境不是新闻事件，明确禁止当作 key_signal 的原文证据。
    只有用户每日 feed 的真实数据才渲染；mock 数字宁可缺席——给具体数值再配一句
    "判幅度须结合流动性"，LLM 会拿假流动性去调幅度，那是假精度。

    external：外部引领市场（纳指ETF）快照槽位，同纪律——真实 feed 才给数字，
    未登记只给缺席声明（禁编造外盘涨跌）；缺省 None 不渲染，旧调用方行为不变。

    regime：行情分档快照（market.market_regime()），决定研判任务重点——
    up=判别回调vs反转(trend_view) / down=保守+仓位封顶 / range=常规 / unknown=诚实缺席；
    缺省 None 不渲染，旧调用方行为不变。分档不改融合数学，仓位封顶在结算侧执行。

    volume：指数自身量能快照（market.index_volume_state()），同纪律——只有真实
    feed 且最新交易日有成交量才给数字，缺席/mock 只给声明；量能是量价背景、
    不得当作 key_signal 的原文证据；缺省 None 不渲染，旧调用方行为不变。

    volume_price：量价定性快照（market.volume_price_state()），5日均量 vs 前20日
    均量方向 × 同窗价格方向 → 9 象限标签；同纪律只渲染真实 feed，缺省 None 不渲染。
    """
    if not state or not state.get("available"):
        base = "（两市成交额数据暂缺，无法判断流动性环境；禁止编造成交额数字）"
    elif state.get("data_source") != "user_feed":
        base = ("（两市成交额仅有模拟数据，不可用于判断真实流动性环境；"
                "判幅度与写 basis 时忽略流动性因素，禁止编造成交额数字）")
    else:
        base = (
            f"两市成交额（沪深合计）：最新 {state['latest_amount']:.0f} 亿元（{state['last_date']}），"
            f"近{state['lookback_days']}日均值 {state['avg_amount']:.0f} 亿元，"
            f"较均值 {state['ratio_vs_avg_pct']:+.1f}%（{state['trend']}）。数据源：用户每日 feed。\n"
            "用法：放量环境承接力强，利好易放大、利空易消化；缩量环境承接力弱，利好易受抑、利空易放大。"
            "判幅度与写 basis 时须结合此流动性背景；但成交额本身不是新闻事件，不得当作 key_signal 的原文证据。"
        )
        if state.get("sustained_low"):
            _amt = state.get("recent_avg_amount")
            _r = state.get("sustained_ratio_pct")
            _detail = ((f"（近{state.get('sustained_days') or '数'}交易日均额 {_amt:.0f} 亿元，"
                        f"较此前基线 {_r:+.1f}%）")
                       if isinstance(_amt, (int, float)) and isinstance(_r, (int, float)) else "")
            base += (
                f"\n长期低量环境{_detail}：存量资金博弈、增量承接不足，利好利空影响均受抑；"
                "市场交易价值偏低，持仓应保持谨慎（勿追高重仓）；"
                "系统已对事件幅度统一打折，你判幅度时按常规口径即可，不必再额外压低。"
            )
    if external is not None:
        if external.get("available"):
            base += (
                f"\n关联市场（{external['index_name']} {external['index_code']}）：最新 {external['latest_close']:.2f}"
                f"（{external['last_date']}），近{external['lookback_days']}日 {external['change_pct']:+.1f}%。数据源：用户每日 feed。\n"
                "用法：科创50 与纳指关联较强，判幅度与写 basis 时可参考外盘方向；"
                "但关联市场不是新闻事件，不得当作 key_signal 的原文证据，禁止编造未给出的外盘数字。"
            )
        else:
            base += "\n（关联市场纳指ETF行情未登记，无法参考外盘环境；禁止编造外盘涨跌数字）"
    # 指数自身量能（2026-12-16）：量价配合辅助判断，与成交额同纪律（只渲染真实 feed）
    if volume is not None:
        vol_name = volume.get("index_name") or "科创50"
        if not volume.get("available"):
            reason = volume.get("reason")
            base += (f"\n{vol_name}自身量能：数据暂缺"
                     + (f"（{reason}）" if reason else "")
                     + "；无法参考量价配合，禁止编造成交量数字。")
        elif volume.get("data_source") != "user_feed":
            base += (f"\n（{vol_name}自身量能仅有模拟数据，不可用于判断真实量价配合；"
                     "禁止编造成交量数字）")
        else:
            base += (
                f"\n{vol_name}自身量能：最新成交量 {volume['latest_volume']:,.0f}（{volume['last_date']}），"
                f"近{volume['lookback_days']}日均量 {volume['avg_volume']:,.0f}，"
                f"较均量 {volume['ratio_vs_avg_pct']:+.1f}%（{volume['trend']}）。数据源：用户每日 feed。\n"
                "用法：量价配合辅助判断（放量上涨确认趋势、缩量上涨谨慎追高、放量下跌抛压重、缩量下跌抛压趋竭）；"
                "判幅度与写 basis 时可参考量能背景，但量能本身不是新闻事件，不得当作 key_signal 的原文证据。"
            )
    # 量价定性（2026-12-29）：5日均量 vs 前20日均量方向 × 同窗价格方向 → 结构化定性标签
    if volume_price is not None:
        vp_name = volume_price.get("index_name") or "科创50"
        if not volume_price.get("available"):
            reason = volume_price.get("reason")
            base += (f"\n{vp_name}量价定性：数据暂缺"
                     + (f"（{reason}）" if reason else "")
                     + "；无法参考量价关系，禁止编造量价状态。")
        elif volume_price.get("data_source") != "user_feed":
            base += (f"\n（{vp_name}量价定性仅有模拟数据，不可用于判断真实量价配合；"
                     "禁止编造量价状态）")
        else:
            base += (
                f"\n{vp_name}量价定性：{volume_price['label']}"
                f"（近{volume_price['recent_days']}日均量较前{volume_price['baseline_days']}日"
                f" {volume_price['volume_ratio_pct']:+.1f}% 属{volume_price['volume_trend']}，"
                f"同窗收盘 {volume_price['price_change_pct']:+.2f}% 属{volume_price['price_dir']}）。"
                "数据源：用户每日 feed。\n"
                "用法：放量上攻=增量确认趋势；缩量反弹=承接不足谨慎追高；放量杀跌=抛压重；"
                "缩量阴跌=抛压趋竭；放量滞涨=高位分歧警惕派发。"
                "量价定性是量能背景、不是新闻事件，不得当作 key_signal 的原文证据。"
            )
    # 行情分档背景（2026-12-14 用户拍板三分档）：分档决定任务重点，不直接改融合数学
    if regime is not None:
        r = regime.get("regime") or "unknown"
        if regime.get("available") and r in ("up", "range", "down"):
            head = (f"\n行情分档：近{regime.get('lookback_days')}日科创50 "
                    f"{regime.get('change_pct'):+.2f}% → ")
            if r == "up":
                base += (head + "单边上涨。任务重点：若本条为利空/回调信号，必须判别「上涨途中的回调（二次启动）」"
                         "还是「趋势反转」，填 trend_view（stance: pullback/reversal/uncertain + basis）；"
                         "判别依据只用系统已提供的数据（两市成交额放缩量、自身量能、近20日涨幅、外盘方向）与新闻本身，"
                         "系统未提供下跌家数广度、个股关键位等数据，禁止编造；本条为利好/中性时 trend_view 输出 null。"
                         "诚实口径：既不仅凭上涨惯性把实质性利空一律当回调，也不因单条利空轻易判反转——"
                         "判幅度时不要因上涨市系统性压低利空幅度，也不要系统性放大对利好幅度的乐观；"
                         "利好注意上涨市易被提前定价（追高风险），不要把趋势本身涨幅叠进事件影响幅度。")
            elif r == "down":
                base += (head + "单边下跌。历史回放实证：下跌途中重大利好的实际影响往往有限（利好后 30 天仍续跌）。"
                         "判断保持客观口径：把这条新闻的实际影响幅度判准，不要因下跌市就系统性压低利好幅度，"
                         "也不要系统性放大利空幅度——系统要统计的正是新闻在下跌市的真实效果；也不因单条利好轻易判趋势反转。"
                         "系统已把建议仓位封顶 25%，你的任务是判准影响，既非鼓励抄底也非刻意看空。")
            else:
                base += (head + "常规震荡。按常规新闻影响口径研判，trend_view 输出 null。")
        else:
            base += ("\n行情分档：数据不足，无法判定单边/常规（诚实缺席）；"
                     "按常规口径研判，trend_view 输出 null，禁止编造行情状态。")
    return base


def build_full_analysis_text(result: dict) -> str:
    """Reconstruct a comprehensive analysis text from structured output.

    The Guard checks a single text string, but the LLM outputs structured JSON
    with separate fields (key_signals, impact, risks, watch_next, etc.).
    We rebuild a text that mirrors what the user actually sees on screen,
    so L4 structure matching and L5/L6 semantic auditing work correctly.

    唯一真相源：API 层 Guard 校验与 Agent 链 ScaffoldAgent 上下文共用本函数，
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