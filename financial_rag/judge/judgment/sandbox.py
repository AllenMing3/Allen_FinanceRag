"""单条新闻数学层沙盘：拿一条新闻演练研判数学层每一步（纯规则、零 LLM、零网络）。

背景（2026-12 用户要求）：核心数学算法容易在调参中漂移，需要一个「拿一条新闻
就能测」的演练入口——哪怕新闻被重大性拦截（未达门槛 / 无 LLM 视图），也能按
假设参数「假设放行」，把数学层效果完整演一遍：

  规则基线 → KB 校准 → LLM 幅度 → 自研融合 → KB 融合 →
  地域因子 → 低量折扣 → 信号折扣 → 市场项 g（含方向保护封顶）→
  不确定性 / 置信度 → 仓位计划

所有「假设」（方向/grade/confidence/影响面/LLM 幅度/行情档位/低量/信号折扣/
锚点价）都是沙盘输入，不是真实 LLM 判定；真实判定那一节才是正式口径结果。

用法（项目根目录执行）：
  python -m financial_rag.judge.judgment.sandbox --file news.txt --verdict bullish --grade major
  python -m financial_rag.judge.judgment.sandbox --text "国务院发布人工智能产业新政…" \\
      --llm-range "1.5,3" --region domestic --turnover-low \\
      --news-meta freshness=recycled --regime down:-12 --anchor 1000
  python -m financial_rag.judge.judgment.sandbox --file news.txt --json > out.json
  cat news.txt | python -m financial_rag.judge.judgment.sandbox --verdict bearish

参数：
  --verdict   bullish|bearish|neutral（默认 bullish，沙盘假设）
  --grade     major|moderate|minor（默认 moderate）
  --confidence high|medium|low（默认 high；同时用于假设视图与合成入参）
  --scope     sector|industry|company（默认 sector，影响面传导）
  --event-type  规则分类缺省；可显式指定（如 tech_breakthrough）
  --llm-range "lo,hi"  模拟 LLM 给的 star50_impact.magnitude_pct（缺省 → 规则侧兜底）
  --region    domestic|international（来源地域因子）
  --regime    "up:15" / "down:-12" / "range:3"（模拟行情分档快照 → 市场项 g）
  --turnover-low       模拟长期低量环境（sustained_low → ×0.85）
  --news-meta k=v,...  模拟信号折扣（freshness=recycled / rumor，source_grade=anonymous，
                       claim_type=rumor，hedge_level=mild|strong）
  --window    终局自然日（默认 30）
  --policy    llm_primary|rule_only（真实判定走哪套重大性口径；默认 llm_primary。
              假设放行演练固定走 llm_primary 主链路，保证假设参数真正驱动数学）
  --kb-score  模拟 KB 佐证分（缺省零命中弃权；可得分区间 37~80，越界自动截到边界）
  --anchor    锚点价（给了才演算仓位计划）
  --atr / --ma20-dev   模拟 K 线结构（ATR% / 距 MA20%）→ 止损与追高位修正
  --json      输出完整 JSON（供程序消费）
"""
import argparse
import json
import sys
import unicodedata

from financial_rag.judge.judgment.assets import EVENT_TYPES
from financial_rag.judge.judgment.position import build_position_plan
from financial_rag.judge.judgment.rules import classify_event
from financial_rag.judge.judgment.synthesize import synthesize

_VERDICTS = ("bullish", "bearish", "neutral")
_GRADES = ("major", "moderate", "minor")
_CONFS = ("high", "medium", "low")
_SCOPES = ("sector", "industry", "company")


def _range_fmt(r) -> str:
    if not isinstance(r, (list, tuple)) or len(r) != 2:
        return "[未给]"
    return f"[{r[0]:.2f}, {r[1]:.2f}]"


def _disp_width(s: str) -> int:
    return sum(2 if unicodedata.east_asian_width(ch) in "WF" else 1 for ch in s)


def _pad(s: str, width: int) -> str:
    return s + " " * max(0, width - _disp_width(s))


def _kb_kwargs(kb_score) -> dict:
    """按目标佐证分反推模拟 kb_sources / kb_search_info（score_kb_support 口径）。

    佐证分可达区间由条数加成决定：1 条 [37,67] / 2 条 [43,73] / 3 条 [50,80]
    （相关度加成 round(15×ratio) ∈ [0,30]，无一手数据加分）；越界按边界截断。
    """
    if kb_score is None:
        return {}
    ks = float(kb_score)
    if ks <= 67:
        count, base = 1, 37
    elif ks <= 73:
        count, base = 2, 43
    else:
        count, base = 3, 50
    target = max(base, min(80, int(round(ks))))
    ratio = max(0.0, min(2.0, (target - base) / 15.0))
    top = ratio * 1.0
    return {
        "kb_sources": [{"score": top, "content": "沙盘模拟证据"} for _ in range(count)],
        "kb_search_info": {"threshold": 1.0, "top_scores": [top] * count},
    }


def _turnover_snap(turnover_low: bool):
    if not turnover_low:
        return None
    return {"available": True, "data_source": "user_feed", "sustained_low": True,
            "sustained_days": 5, "sustained_ratio_pct": -18.0}


def _scale_chain(m: dict, tr: dict):
    """把 synthesize trace 里的缩放链（m['scale_chain']）翻译成可读 4 步。

    单一真相源：不再在本模块复算缩放公式；trace 缺失缩放链时返回空链（调用方标不一致）。
    Returns: [(key, label, factor, range, note), ...]，末项应与 trace.alpha_range 一致。
    """
    raw = m.get("scale_chain")
    if not isinstance(raw, list) or not raw:
        return []
    weights = tr["weights"]
    parts = " × ".join(f"{p['label']} {p['factor']:g}"
                       for p in tr.get("signal_discount_parts") or [])
    notes = {
        "fused": f"KB {weights['kb']:.0%} / 自研 {weights['self']:.0%}",
        "region": (f"{m.get('source_region') or '未标注'} 因子 {m.get('region_factor', 1):g}"
                   + ("（国内利好降级）" if m.get("region_factor") == 0.65 else "")),
        "turnover": (f"因子 {m.get('turnover_factor', 1):g}"
                     + ("（长期低量）" if m.get("turnover_factor") != 1.0 else "（未触发）")),
        "signals": (f"因子 {m.get('signal_discount', 1):g}"
                    + (f"（{parts}）" if parts else "")),
    }
    labels = {
        "fused": "⑤ 总融合（KB/自研）", "region": "⑥ × 地域因子",
        "turnover": "⑦ × 低量折扣", "signals": "⑧ × 信号折扣",
    }
    out = []
    for step in raw:
        key = step.get("key")
        if key not in labels:
            continue
        out.append((key, labels[key], step.get("factor"), list(step.get("range") or []),
                    notes.get(key, "")))
    return out


def run_sandbox(text: str, *, verdict: str = "bullish", grade: str = "moderate",
                confidence: str = "high", impact_scope: str = "sector",
                event_type: str = None, llm_range=None,
                source_region: str = "", regime: dict = None,
                turnover_low: bool = False, news_meta: dict = None,
                window_days: int = 30, policy: str = "llm_primary",
                kb_score=None, anchor_price=None, anchor_date: str = "",
                kline: dict = None) -> dict:
    """跑一条新闻的数学层沙盘：真实判定 + 假设放行演练。

    Returns: {"news_preview", "params", "real", "assumed"}。
    real 是正式口径（llm_primary 不注入视图 → 诚实拦截；rule_only 由规则门槛决定）；
    assumed 注入 materiality_view(is_material=True) 演练数学层每一步。
    """
    text = (text or "").strip()
    if not text:
        raise ValueError("新闻正文不能为空")
    if verdict not in _VERDICTS:
        raise ValueError(f"verdict 非法: {verdict!r}")
    confidence_v = (confidence or "").strip().lower()
    if confidence_v not in _CONFS:
        raise ValueError(f"confidence 非法: {confidence!r}")
    impact_scope = (impact_scope or "").strip().lower()
    if impact_scope not in _SCOPES:
        raise ValueError(f"impact_scope 非法: {impact_scope!r}")
    grade = (grade or "").strip().lower()
    if grade and grade not in _GRADES:
        raise ValueError(f"grade 非法: {grade!r}")
    if event_type and event_type not in EVENT_TYPES:
        raise ValueError(f"event_type 非法: {event_type!r}")

    common = {"verdict": verdict, "verdict_grade": grade,
              "fermentation": {"horizon_days": int(window_days)}}
    if llm_range is not None:
        common["star50_impact"] = {"magnitude_pct": [float(llm_range[0]),
                                                     float(llm_range[1])]}
    if news_meta:
        common["news_meta"] = dict(news_meta)
    extra = dict(policy=policy, source_region=source_region,
                 market_regime=regime,
                 market_turnover=_turnover_snap(turnover_low),
                 **_kb_kwargs(kb_score))

    # --- 真实判定：正式口径（不注入假设视图） ---
    real_struct = dict(common)
    if event_type:
        real_struct["event_type"] = event_type
    out_real = synthesize(text, real_struct, verdict, confidence_v, **extra)

    # --- 假设放行：注入 materiality_view(is_material=True) 演练数学层 ---
    # 固定走 llm_primary 主链路：假设视图/影响面等沙盘参数必须真正驱动数学，
    # 不被 --policy rule_only 的规则打分静默接管。
    rule_event, rule_matched = classify_event(text)
    assumed_event = event_type or rule_event
    assumed_struct = dict(common)
    assumed_struct["event_type"] = assumed_event
    assumed_struct["materiality_view"] = {
        "is_material": True, "confidence": confidence_v,
        "impact_scope": impact_scope,
        "basis": "数学层沙盘假设视图（非真实 LLM 判定）",
    }
    out_assumed = synthesize(text, assumed_struct, verdict, confidence_v,
                             **{**extra, "policy": "llm_primary"})
    impact = out_assumed["star50_impact"]
    tr = out_assumed["judgment_trace"]
    m = tr["magnitude"]

    # --- 逐步拆解（数字全部来自 synth 输出 trace，缩放链直接消费 trace.scale_chain） ---
    chain = _scale_chain(m, tr)
    alpha_consistent = bool(chain) and chain[-1][3] == m["alpha_range"]

    dec = impact["decomposition"]
    if m["market_available"]:
        mkt_detail = (f"行情档位 {m['market_regime']}，近20日 {m['market_change_pct']:+.2f}%"
                      f" × {dec['coefficient']:g} 截 ±{dec['cap_pct']:g}%"
                      f" → g_raw {m['market_term_raw']:+.2f}")
        if m["market_term_capped"]:
            mkt_detail += (f" → 方向保护封顶 {m['market_term']:+.2f}"
                           f"（反向 g 最多吃掉 α 近端 {0.7:.0%}，总区间不翻向）")
        mkt_detail += f"；α {_range_fmt(m['alpha_range'])} + g {m['market_term']:+.2f} = {_range_fmt(m['fused_range'])}"
    else:
        mkt_detail = "市场项缺席（未提供 regime 或数据不足）→ g=0，总幅度 = α"

    llm_detail = ("LLM 未给幅度 → 规则侧兜底（degraded）" if m["llm_range"] is None
                  else f"LLM 原始估计 {_range_fmt(m['llm_range'])}")
    w_kb = tr["weights"]["kb"]
    kb_detail = ("零命中弃权（不校准、不占权重）" if tr["weights"]["kb_abstain"]
                 else f"佐证分 {tr['kb']['score']} → 校准系数 {m['kb_factor']:g}，占权重 {w_kb:.0%}")
    self_detail = (f"LLM/规则权重 {1 - tr['weights']['rule_in_self']:.0%}/"
                   f"{tr['weights']['rule_in_self']:.0%}"
                   + ("（low 置信：规则侧内权重上调）" if m["low_conf_adjusted"] else ""))

    steps = [
        {"key": "rule", "label": "① 规则基线", "range": m["rule_range"],
         "detail": (f"事件={assumed_event}（{EVENT_TYPES.get(assumed_event, ('其他',))[0]}）"
                    f" 强度系数={m['intensity_factor']:g} 传导={m['transmission_factor']:g}"
                    f" grade乘数={m['grade_factor']:g}"
                    f" 窗口系数={m['window_factor']:g}({m['terminal_days']}天)"
                    f" u={m['uncertainty']:g}")},
        {"key": "kb", "label": "② KB 校准", "range": m["kb_range"], "detail": kb_detail},
        {"key": "llm", "label": "③ LLM 幅度", "range": m["llm_range"], "detail": llm_detail},
        {"key": "self", "label": "④ 自研侧融合", "range": m["self_range"],
         "detail": self_detail},
    ]
    for key, label, factor, rng, note in chain:
        steps.append({"key": key, "label": label, "range": rng,
                      "factor": factor, "detail": note})
    steps.append({"key": "market", "label": "⑨ + 市场项 g", "range": m["fused_range"],
                  "detail": mkt_detail})

    # --- 仓位计划（给了锚点价才演算） ---
    plan = None
    if anchor_price:
        kline_ok = (isinstance(kline, dict) and kline.get("available") is True
                    and str(kline.get("data_source") or "").lower() == "user_feed")
        plan = build_position_plan(
            assumed_struct, impact, confidence=confidence_v,
            anchor_price=float(anchor_price), anchor_date=anchor_date,
            anchor_source="user_feed",
            regime=(regime or {}).get("regime", "") if isinstance(regime, dict) else str(regime or ""),
            turnover=_turnover_snap(turnover_low),
            volume_price=None, kline=kline if kline_ok else None)

    kb_effective = None if tr["weights"]["kb_abstain"] else tr["kb"]["score"]
    news_preview = " ".join(text.split())[:90]
    return {
        "news_preview": news_preview,
        "params": {"verdict": verdict, "grade": grade or "—", "confidence": confidence_v,
                   "impact_scope": impact_scope, "event_type": assumed_event,
                   "rule_matched": rule_matched, "llm_range": llm_range,
                   "source_region": source_region or "未标注",
                   "regime": regime, "turnover_low": bool(turnover_low),
                   "news_meta": news_meta or {}, "window_days": int(window_days),
                   "policy": policy, "kb_score": kb_score,
                   "kb_score_effective": kb_effective,
                   "anchor_price": anchor_price, "kline": kline},
        "real": {
            "intercepted": out_real["star50_impact"] is None,
            "decision_source": out_real["judgment_trace"]["decision"]["source"],
            "decision_reason": out_real["judgment_trace"]["decision"]["reason"],
            "materiality": {k: out_real["materiality"].get(k) for k in
                            ("is_material", "decided_by", "confidence", "impact_scope",
                             "event_type", "event_label")},
            "star50_impact": out_real["star50_impact"],
            "reference_impact": out_real.get("reference_impact"),
        },
        "assumed": {
            "event_type": assumed_event,
            "rule_matched": rule_matched,
            "steps": steps,
            "alpha_chain_consistent": alpha_consistent,
            "uncertainty": m["uncertainty"],
            "confidence_score": tr["confidence_score"],
            "confidence_label": tr["confidence_fused"],
            "weights": tr["weights"],
            "decomposition": dec,
            "magnitude_pct": impact["magnitude_pct"],
            "basis": impact["basis"],
            "magnitude_basis": impact["magnitude_basis"],
            "position_plan": plan,
            "star50_impact": impact,
            "judgment_trace": tr,
        },
    }


def format_report(result: dict) -> str:
    """把 run_sandbox 结果渲染成可读中文报告。"""
    p = result["params"]
    real = result["real"]
    asm = result["assumed"]
    lines = [
        "════════════════ 新闻数学层沙盘 ════════════════",
        f"新闻：{result['news_preview']}…",
        (f"假设参数：verdict={p['verdict']} grade={p['grade']} conf={p['confidence']} "
         f"scope={p['impact_scope']} region={p['source_region']} 窗口={p['window_days']}天 "
         f"policy={p['policy']}"),
    ]
    if p.get("regime"):
        chg = p["regime"].get("change_pct")
        chg_s = f" {float(chg):+g}%" if isinstance(chg, (int, float)) else ""
        lines.append(f"假设行情：{p['regime'].get('regime') or '—'}{chg_s}"
                     + (" ｜ 假设低量 sustained_low" if p["turnover_low"] else ""))
    elif p["turnover_low"]:
        lines.append("假设行情：未提供 regime ｜ 假设低量 sustained_low")
    if p.get("llm_range"):
        lines.append(f"假设 LLM 幅度：{_range_fmt(p['llm_range'])}")
    if p.get("news_meta"):
        lines.append(f"假设 news_meta：{p['news_meta']}")
    if p.get("kb_score") is not None:
        eff = p.get("kb_score_effective")
        clamp_s = (f"（实际佐证分 {eff}，KB 可达区间 37~80）"
                   if eff is not None and eff != p["kb_score"] else "")
        lines.append(f"假设 KB 佐证分：{p['kb_score']:g}{clamp_s}")

    lines.append("")
    lines.append("【真实判定】（正式口径，不注入假设视图）")
    mat = real["materiality"]
    if real["intercepted"]:
        lines.append(f"  ⛔ 被拦截 — {real['decision_reason']}")
        lines.append(f"     重大性：is_material=False（source={real['decision_source']}）")
        lines.append("     正式幅度：无（star50_impact=None）")
        ref = real["reference_impact"]
        if ref:
            lines.append(f"     弱幅度参考：{ref['direction']} {_range_fmt(ref['magnitude_pct'])}"
                         f"（{ref['label']}）")
        else:
            lines.append("     弱幅度参考：无（方向中性/缺失 → 无方向承诺）")
    else:
        mag = real["star50_impact"]["magnitude_pct"]
        lines.append(f"  ✅ 放行 — 正式幅度 {_range_fmt(mag)}"
                     f"（事件={mat['event_type']}，decided_by={mat['decided_by']}）")

    lines.append("")
    lines.append("【假设放行 · 数学层演练】（假设 materiality_view.is_material=True，固定走 llm_primary 主链路数学）")
    lines.append(f"  事件类型：{asm['event_type']}（{EVENT_TYPES.get(asm['event_type'], ('其他',))[0]}）"
                 + (f" ｜ 规则命中：{asm['rule_matched']}" if asm["rule_matched"] else " ｜ 规则未命中"))
    for st in asm["steps"]:
        lines.append(f"  {_pad(st['label'], 22)}{_pad(_range_fmt(st['range']), 18)}{st['detail']}")
    if not asm["alpha_chain_consistent"]:
        lines.append("  ⚠ 缩放链复算与 trace.alpha_range 不一致：以 trace 为准（公式可能已变更，需同步沙盘）")
    lines.append("")
    lines.append(f"  不确定性 u={asm['uncertainty']:g} ｜ 置信度 {asm['confidence_score']:g} → "
                 f"{asm['confidence_label']} ｜ 权重 {asm['weights']}")
    plan = asm["position_plan"]
    if plan:
        if plan.get("ok"):
            mods = "、".join(m["key"] for m in plan.get("modifiers") or []) or "无修正"
            lines.append(
                f"  仓位计划：{plan['position_pct']}% {plan['tier']}"
                f"（软上限 {plan['base_soft_cap']}%/上限 {plan['cap_pct']}%/风险仓位 {plan['risk_position_pct']}%"
                f"，止损 {plan['stop_pct']:g}%[{plan['stop_basis']}]，修正：{mods}"
                f"，{'降级:' + plan['degraded_reason'] if plan['degraded'] else '未降级'}）")
            lines.append(
                f"  目标价 {plan['target_price']:g}（{plan['target_pct']:+g}%）｜ "
                f"止损价 {plan['stop_price']:g}｜ 锚点 {plan['anchor_price']:g}")
        else:
            lines.append(f"  仓位计划：诚实缺席 — {plan.get('reason')}")
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def _parse_kv(raw: str) -> dict:
    out = {}
    for part in (raw or "").split(","):
        part = part.strip()
        if not part:
            continue
        if "=" not in part:
            raise ValueError(f"news-meta 需要 k=v 形式: {part!r}")
        k, v = part.split("=", 1)
        out[k.strip()] = v.strip()
    return out


def _parse_regime(raw: str):
    if not raw:
        return None
    if ":" not in raw:
        raise ValueError('regime 需要 "档位:涨跌%" 形式，如 down:-12')
    r, chg = raw.split(":", 1)
    r = r.strip().lower()
    if r not in ("up", "down", "range"):
        raise ValueError(f"regime 档位非法: {r!r}（up/down/range）")
    return {"available": True, "regime": r, "change_pct": float(chg),
            "data_source": "user_feed"}


def _parse_range(raw: str):
    if not raw:
        return None
    parts = raw.replace("，", ",").split(",")
    if len(parts) != 2:
        raise ValueError(f'llm-range 需要 "lo,hi" 形式: {raw!r}')
    return [float(parts[0]), float(parts[1])]


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(
        description="单条新闻数学层沙盘：被拦截也能假设放行演练数学层每一步（纯规则零网络）")
    src = ap.add_mutually_exclusive_group()
    src.add_argument("--file", help="新闻正文文件路径（UTF-8）")
    src.add_argument("--text", help="直接传新闻正文")
    ap.add_argument("--verdict", default="bullish",
                    choices=list(_VERDICTS), help="方向假设（默认 bullish）")
    ap.add_argument("--grade", default="moderate", choices=list(_GRADES))
    ap.add_argument("--confidence", default="high", choices=list(_CONFS))
    ap.add_argument("--scope", default="sector", choices=list(_SCOPES), help="影响面")
    ap.add_argument("--event-type", default=None, choices=sorted(EVENT_TYPES),
                    help="事件类型（缺省用规则分类）")
    ap.add_argument("--llm-range", default=None, help='模拟 LLM 幅度 "lo,hi"')
    ap.add_argument("--region", default="", help="来源地域 domestic/international")
    ap.add_argument("--regime", default=None, help='模拟行情分档 "up:15"/"down:-12"/"range:3"')
    ap.add_argument("--turnover-low", action="store_true", help="模拟长期低量")
    ap.add_argument("--news-meta", default=None,
                    help="模拟信号折扣 k=v,...（freshness=recycled 等）")
    ap.add_argument("--window", type=int, default=30, help="终局自然日（默认 30）")
    ap.add_argument("--policy", default="llm_primary", choices=["llm_primary", "rule_only"])
    ap.add_argument("--kb-score", type=float, default=None, help="模拟 KB 佐证分（缺省零命中）")
    ap.add_argument("--anchor", type=float, default=None, help="锚点价（给了才演算仓位）")
    ap.add_argument("--atr", type=float, default=None, help="模拟 K 线 ATR%%（止损定标）")
    ap.add_argument("--ma20-dev", type=float, default=None, help="模拟 K 线距 MA20%%")
    ap.add_argument("--json", action="store_true", help="输出完整 JSON")
    args = ap.parse_args(argv)

    if args.text:
        text = args.text
    elif args.file:
        with open(args.file, "r", encoding="utf-8") as f:
            text = f.read()
    elif not sys.stdin.isatty():
        text = sys.stdin.read()
    else:
        ap.error("需要 --text / --file 或标准输入提供新闻正文")

    kline = None
    if args.atr is not None:
        kline = {"available": True, "data_source": "user_feed", "atr_pct": args.atr}
        if args.ma20_dev is not None:
            kline["ma20_dev_pct"] = args.ma20_dev

    try:
        result = run_sandbox(
            text, verdict=args.verdict, grade=args.grade,
            confidence=args.confidence, impact_scope=args.scope,
            event_type=args.event_type, llm_range=_parse_range(args.llm_range),
            source_region=args.region, regime=_parse_regime(args.regime),
            turnover_low=args.turnover_low,
            news_meta=_parse_kv(args.news_meta) if args.news_meta else None,
            window_days=args.window, policy=args.policy,
            kb_score=args.kb_score, anchor_price=args.anchor,
            kline=kline)
    except ValueError as e:
        print(f"参数错误：{e}", file=sys.stderr)
        return 2

    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2, default=str))
    else:
        print(format_report(result))
    return 0


if __name__ == "__main__":
    sys.exit(main())
