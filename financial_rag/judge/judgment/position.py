"""建议仓位单点定标（方案 A，2026-12）：波动率定仓 + 量能 / K 线修正。

纯规则、零 LLM、零网络：入参均为已取好的快照（market.* / structured / star50_impact）。
  - 止损：max(5%, 1.5 × ATR(14)%)，封顶 15%（真实 feed high/low/close；缺失回退固定 5%）；
  - 基础仓位：单笔风险预算 3.5% ÷ 止损幅度（止损 5% 时 = 70% 全仓上限），
    再受「70% × 强度 × 置信度」软上限约束；
  - 修正：长期低量 ×0.7；量价定性谨慎标签 ×0.8；
    利好且追高位（距 MA20 ≥ +8%，或 20 日区间位置 ≥ 90% 且距 MA20 ≥ +3%）×0.8；
  - 硬封顶：单边下跌 25%；取整到 5%，下限 10%。
  - mock / 数据缺席永不参与修正，退回固定 5% 止损与强度 × 置信度旧口径（degraded 标记）。
经验初值、非实测，待台账 by_position 分桶样本校准。
"""
from financial_rag.shared.calibration import (
    POSITION_ATR_LOOKBACK, POSITION_CHAIN_VOLUME_CONFIRM_LABELS,
    POSITION_CHAIN_WEAKEN_REDUCE_RATIO, POSITION_DOWN_REGIME_CAP_PCT, POSITION_FULL_PCT,
    POSITION_HIGH_POSITION_DEV_PCT, POSITION_HIGH_POSITION_FACTOR,
    POSITION_HIGH_POSITION_RANGE_DEV_PCT, POSITION_HIGH_POSITION_RANGE_PCT,
    POSITION_LOW_VOLUME_FACTOR, POSITION_MA20_LOOKBACK, POSITION_MIN_PCT, POSITION_RISK_BUDGET_PCT,
    POSITION_STEP_PCT, POSITION_STOP_ATR_MULT, POSITION_STOP_MAX_PCT,
    POSITION_STOP_MIN_PCT, POSITION_VOLUME_CAUTION_FACTOR,
    POSITION_VOLUME_CAUTION_LABELS,
)

POS_GRADE_FACTOR = {"major": 1.0, "moderate": 0.5, "minor": 0.25}
POS_CONF_FACTOR = {"high": 1.0, "medium": 0.7, "low": 0.4}

_TIER_RULES = ((70, "全仓"), (50, "重仓"), (25, "中仓"))


def _round5(x: float) -> int:
    step = POSITION_STEP_PCT
    return int(x / step + 0.5) * step


def _tier_of(pct: int) -> str:
    for floor, name in _TIER_RULES:
        if pct >= floor:
            return name
    return "轻仓试探"


def _real_feed(snap) -> bool:
    return (isinstance(snap, dict) and snap.get("available") is True
            and str(snap.get("data_source") or "").strip().lower() == "user_feed")


def _chain_position(plan_pos: int, direction: str, chain_relation, chain_context, *,
                    sustained_low: bool, volume_label, is_down: bool) -> dict | None:
    """事件链仓位比例（2026-12）：链内已有仓位 + 量能确认 → 本次增量 / 动作。

    仅当 chain_relation 指向在途同链同向条目时返回，否则 None（独立事件按单条定标）。
    链内已占 = 同向在途条目建议仓位快照合计（旧条目回退强度×置信度旧公式），按链上限封顶；
    reinforce 看本条方向，weaken/override 看前情方向（被削弱 / 被覆盖的旧链仓位）。
    """
    if not isinstance(chain_relation, dict) or not isinstance(chain_context, dict):
        return None
    relation = str(chain_relation.get("relation") or "").strip().lower()
    if relation not in ("reinforce", "weaken", "override"):
        return None
    if not chain_context.get("found"):
        return None
    related_id = chain_relation.get("related_verdict_id") or ""
    entries = [e for e in (chain_context.get("entries") or []) if isinstance(e, dict)]
    if entries:
        related = next((e for e in entries if e.get("id") == related_id), None)
        target_dir = direction if relation == "reinforce" else (
            (related or {}).get("verdict") or direction)
        matched = [e for e in entries if (e.get("verdict") or "") == target_dir]
        if not matched:
            return None
        count = len(matched)
        existing_raw = sum(int(e.get("position_pct") or 0) for e in matched)
    else:
        count = int(chain_context.get("count") or 0)
        existing_raw = int(chain_context.get("existing_position_pct") or 0)
        if count <= 0:
            return None

    # 量能确认（信息链 × 量）：真实 feed 的量价定性才算；缺席/mock → unknown 不惩罚
    if volume_label is None:
        vol_state = "unknown"
    elif volume_label in POSITION_CHAIN_VOLUME_CONFIRM_LABELS and not sustained_low:
        vol_state = "confirm"
    else:
        vol_state = "unconfirmed"

    chain_cap = float(POSITION_FULL_PCT)
    if sustained_low:
        chain_cap *= POSITION_LOW_VOLUME_FACTOR
    if volume_label in POSITION_VOLUME_CAUTION_LABELS:
        chain_cap *= POSITION_VOLUME_CAUTION_FACTOR
    chain_cap = max(POSITION_MIN_PCT, _round5(chain_cap))
    if is_down:
        chain_cap = min(chain_cap, POSITION_DOWN_REGIME_CAP_PCT)
    chain_cap = int(chain_cap)
    existing = min(existing_raw, chain_cap)
    headroom = max(0, chain_cap - existing)
    over_s = (f"（同向多条独立建议合计 {existing_raw}% 已超上限，按上限 {chain_cap}% 计）"
              if existing_raw > chain_cap else "")

    action = "hold"
    incremental = 0
    total = existing
    if relation == "weaken":
        action = "reduce"
        total = max(0, _round5(existing * POSITION_CHAIN_WEAKEN_REDUCE_RATIO))
        note = (f"新事件削弱前情：建议链内仓位由 {existing}% 降至 {total}%（减仓），"
                f"本次不新增仓位{over_s}")
    elif relation == "override":
        action = "reset"
        incremental = min(plan_pos, chain_cap)
        total = incremental
        note = (f"新事件覆盖前情：旧链仓位 {existing}% 建议了结，本次按新事件独立定标 "
                f"{incremental}%（链内上限 {chain_cap}%）{over_s}")
    elif vol_state == "unconfirmed":
        action = "hold"
        note = (f"链内增强（已有 {existing}% / {count} 条同向在途）但量能未确认"
                f"（{volume_label or '量价定性'}）：不追高，仅持有原仓位{over_s}")
    elif (incremental_candidate := min(plan_pos, headroom)):
        action = "add"
        incremental = incremental_candidate
        total = existing + incremental
        confirm_s = "量能确认" if vol_state == "confirm" else "量能数据缺席未确认"
        note = (f"链内增强且{confirm_s}：链内已有 {existing}%（{count} 条同向）→ 本次增量 "
                f"{incremental}%，链内合计 {total}% / 上限 {chain_cap}%{over_s}")
    else:
        action = "hold"
        note = (f"链内已有 {existing}%（{count} 条同向）已达上限 {chain_cap}%：本次不再加仓，"
                f"持有观察{over_s}")

    return {
        "has_chain": True,
        "relation": relation,
        "related_verdict_id": related_id,
        "existing_count": count,
        "existing_raw_pct": existing_raw,
        "existing_position_pct": existing,
        "chain_cap_pct": chain_cap,
        "headroom_pct": headroom,
        "incremental_pct": incremental,
        "recommended_total_pct": total,
        "action": action,
        "volume_confirm": vol_state,
        "volume_label": volume_label,
        "note": note,
    }


def build_position_plan(structured: dict, impact: dict | None, *, confidence: str = "",
                        anchor_price: float = 0.0, anchor_date: str = "",
                        anchor_source: str = "user_feed", regime: str = "",
                        turnover: dict | None = None, volume_price: dict | None = None,
                        kline: dict | None = None, chain_relation: dict | None = None,
                        chain_context: dict | None = None) -> dict | None:
    """建议仓位单点定标：方向中性 / 无合法幅度 → None（诚实缺席）。

    其余情况返回完整计划（含仓位 / 止损 / 目标 / 修正项 / 因子快照），
    锚点缺失返回 {"ok": False, "reason": ...} 供前端诚实展示。
    """
    structured = structured or {}
    impact = impact or {}
    direction = (impact.get("direction") or structured.get("verdict") or "").strip()
    if direction not in ("bullish", "bearish"):
        return None
    mag = impact.get("magnitude_pct")
    if not isinstance(mag, (list, tuple)) or len(mag) != 2:
        return None
    try:
        lo, hi = float(mag[0]), float(mag[1])
        anchor = float(anchor_price)
    except (TypeError, ValueError):
        return {"ok": False, "reason": "锚点或幅度无效：不给价位与仓位建议"}
    far = max(abs(lo), abs(hi))
    if anchor <= 0 or far <= 0:
        return {"ok": False, "reason": "行情缺失：取不到科创50最新收盘，暂不给价位与仓位"}

    grade = str(structured.get("verdict_grade") or "").strip().lower()
    conf = str(confidence or "").strip().lower()
    gf = POS_GRADE_FACTOR.get(grade, 0.5)
    cf = POS_CONF_FACTOR.get(conf, 0.7)
    soft_cap = max(POSITION_MIN_PCT, _round5(POSITION_FULL_PCT * gf * cf))

    kline_ok = _real_feed(kline) and isinstance(kline.get("atr_pct"), (int, float))
    atr_pct = float(kline["atr_pct"]) if kline_ok else None
    if kline_ok and atr_pct is not None and atr_pct > 0:
        stop_pct = round(min(POSITION_STOP_MAX_PCT,
                             max(POSITION_STOP_MIN_PCT, POSITION_STOP_ATR_MULT * atr_pct)), 1)
        stop_basis = "atr"
    else:
        stop_pct = POSITION_STOP_MIN_PCT
        stop_basis = "fixed"
    risk_pos = 100.0 * POSITION_RISK_BUDGET_PCT / stop_pct

    raw = min(float(soft_cap), risk_pos)
    modifiers = []

    sustained_low = None
    sustained_ratio = None
    if _real_feed(turnover):
        sustained_low = bool(turnover.get("sustained_low") is True)
        sustained_ratio = turnover.get("sustained_ratio_pct")
        if sustained_low:
            raw *= POSITION_LOW_VOLUME_FACTOR
            modifiers.append({"key": "sustained_low",
                              "label": f"长期低量 ×{POSITION_LOW_VOLUME_FACTOR}",
                              "factor": POSITION_LOW_VOLUME_FACTOR})

    volume_label = None
    if _real_feed(volume_price):
        volume_label = volume_price.get("label")
        if volume_label in POSITION_VOLUME_CAUTION_LABELS:
            raw *= POSITION_VOLUME_CAUTION_FACTOR
            modifiers.append({"key": "volume_price",
                              "label": f"量价定性「{volume_label}」×{POSITION_VOLUME_CAUTION_FACTOR}",
                              "factor": POSITION_VOLUME_CAUTION_FACTOR})

    ma20_dev = kline.get("ma20_dev_pct") if kline_ok else None
    range_pos = kline.get("range_pos_pct") if kline_ok else None
    if kline_ok and direction == "bullish" and isinstance(ma20_dev, (int, float)):
        high_pos = (ma20_dev >= POSITION_HIGH_POSITION_DEV_PCT
                    or (isinstance(range_pos, (int, float))
                        and range_pos >= POSITION_HIGH_POSITION_RANGE_PCT
                        and ma20_dev >= POSITION_HIGH_POSITION_RANGE_DEV_PCT))
        if high_pos:
            raw *= POSITION_HIGH_POSITION_FACTOR
            detail = f"距MA20 {ma20_dev:+.1f}%"
            if isinstance(range_pos, (int, float)):
                detail += f"、20日区间 {range_pos:.0f}%"
            modifiers.append({"key": "high_position",
                              "label": f"追高位（{detail}）×{POSITION_HIGH_POSITION_FACTOR}",
                              "factor": POSITION_HIGH_POSITION_FACTOR})

    is_down = str(regime or "").strip().lower() == "down"
    cap = POSITION_DOWN_REGIME_CAP_PCT if is_down else POSITION_FULL_PCT
    pos = max(POSITION_MIN_PCT, min(cap, _round5(raw)))

    # 事件链仓位比例（信息链 × 量）：链内已有同向在途仓位 + 本次增量 / 动作
    chain_position = _chain_position(
        pos, direction, chain_relation, chain_context, sustained_low=bool(sustained_low),
        volume_label=volume_label, is_down=is_down)

    sign = 1.0 if direction == "bullish" else -1.0
    target_price = round(anchor * (1 + sign * far / 100.0), 2)
    stop_price = round(anchor * (1 - sign * stop_pct / 100.0), 2)

    degraded_reasons = []
    if anchor_source == "mock":
        degraded_reasons.append("行情为模拟数据（非真实 feed），仓位按强度×置信度旧口径估算")
    elif not kline_ok:
        degraded_reasons.append(f"K 线结构数据不足（需近 {max(POSITION_ATR_LOOKBACK + 1, POSITION_MA20_LOOKBACK)} 个交易日 OHLC），"
                                f"止损按固定 {POSITION_STOP_MIN_PCT:g}%、仓位按强度×置信度估算")

    return {
        "ok": True,
        "direction": direction,
        "side": "buy" if direction == "bullish" else "sell",
        "anchor_price": round(anchor, 2),
        "anchor_date": (anchor_date or "")[:10],
        "anchor_source": anchor_source,
        "target_price": target_price,
        "target_pct": round(sign * far, 2),
        "far_pct": round(far, 2),
        "stop_price": stop_price,
        "stop_pct": stop_pct,
        "stop_basis": stop_basis,
        "position_pct": pos,
        "tier": _tier_of(pos),
        "cap_pct": cap,
        "down_regime_capped": is_down,
        "base_soft_cap": soft_cap,
        "risk_position_pct": round(risk_pos, 1),
        "risk_budget_pct": POSITION_RISK_BUDGET_PCT,
        "grade": grade,
        "confidence": conf,
        "modifiers": modifiers,
        "chain_position": chain_position,
        "factors": {
            "atr_pct": round(atr_pct, 2) if atr_pct is not None else None,
            "ma20": kline.get("ma20") if kline_ok else None,
            "ma20_dev_pct": ma20_dev if kline_ok else None,
            "high20": kline.get("high20") if kline_ok else None,
            "low20": kline.get("low20") if kline_ok else None,
            "range_pos_pct": range_pos if kline_ok else None,
            "sustained_low": sustained_low,
            "sustained_ratio_pct": sustained_ratio,
            "volume_label": volume_label,
        },
        "degraded": bool(degraded_reasons),
        "degraded_reason": "；".join(degraded_reasons),
    }
