"""操作节奏参考：把研判字段翻译成条件化的行动参考（纯规则，不含价位）。

关注窗口 / 兑现条件 / 离场条件三段式；未达重大门槛或方向中性 → 诚实缺席（返回 None）。
"""
import re

# ---------------------------------------------------------------------------
# 操作节奏参考：把研判字段翻译成条件化的行动参考（纯规则，不含价位）
# ---------------------------------------------------------------------------

_ACTION_DIR_WORD = {"bullish": "利好", "bearish": "利空"}
_ACTION_MOVE_WORD = {"bullish": "上涨", "bearish": "下跌"}
_ACTION_REVERSE_WORD = {"bullish": "下跌", "bearish": "上涨"}
_ACTION_GRADE_WORD = {"major": "重大", "moderate": "温和", "minor": "轻微"}
_ACTION_UNIT = {"trading": "交易日", "calendar": "自然日"}
_ACTION_CHAIN_WORD = {"reinforce": "增强", "weaken": "削弱", "override": "覆盖"}
# 兜底节点常把验证窗口包装成“节点”（prompt 禁止），卡片不得重复叙述
_ACTION_SPIN_NODE_RE = re.compile(r"验证窗|窗口到期|观察窗")


def _sustained_low_detail(turnover: dict) -> str:
    days = turnover.get("sustained_days") or "数"
    parts = []
    amt = turnover.get("recent_avg_amount")
    ratio = turnover.get("sustained_ratio_pct")
    if isinstance(amt, (int, float)):
        parts.append(f"近{days}交易日均额 {amt:.0f} 亿元")
    if isinstance(ratio, (int, float)):
        parts.append(f"较此前基线 {ratio:+.1f}%")
    return f"（{'，'.join(parts)}）" if parts else ""


def build_action_plan(structured: dict, impact: dict | None, regime: str = "",
                      turnover: dict | None = None) -> dict | None:
    """操作节奏参考：关注窗口 / 兑现条件 / 离场条件（纯规则推导）。

    只翻译本次研判已有字段，不调 LLM、不编造价位与日期：
      - 关注窗口：验证窗（事件被市场定价的时间）+ 下一节点前的观察期
      - 兑现条件：累计变动触及幅度区间远端 / 发酵判据成立
      - 离场条件：验证窗到期未达区间近端或反向 / 出现削弱或覆盖本事件的后续新闻
    未达重大门槛（无幅度）或方向中性 → 返回 None（诚实缺席，不给节奏参考）。

    regime：建档时行情分档（缺省 "" 旧行为不变）；down 时首条显式警示保护仓位
    （2026-12-14 review 修复：不能只后台默默封顶，要告诉用户）；up 时把 trend_view
    回调vs反转判别翻译进节奏卡首条（2026-12-15）。

    turnover：两市成交额快照（market.market_turnover_state()）；真实 feed 且
    sustained_low=True（长期低量）→ 首条显式警示「交易价值偏低，持仓保持谨慎」。
    mock / 缺席永不触发；缺省 None 旧行为不变。
    """
    structured = structured or {}
    impact = impact or {}
    direction = (impact.get("direction") or "").strip()
    mag = impact.get("magnitude_pct")
    if direction not in _ACTION_DIR_WORD:
        return None
    if not isinstance(mag, (list, tuple)) or len(mag) != 2:
        return None
    try:
        lo, hi = float(mag[0]), float(mag[1])
    except (TypeError, ValueError):
        return None
    sustained_low = bool(
        isinstance(turnover, dict) and turnover.get("available") is True
        and str(turnover.get("data_source") or "").strip().lower() != "mock"
        and turnover.get("sustained_low") is True)
    # 近端 = 承诺方向的一端（绝对值小），远端 = 随不确定度放宽的一端
    near, far = (lo, hi) if abs(lo) <= abs(hi) else (hi, lo)

    v = structured.get("verification") if isinstance(structured.get("verification"), dict) else {}
    v_days = v.get("horizon_days") or impact.get("horizon_days") or 5
    v_unit = _ACTION_UNIT.get(v.get("horizon_type") or impact.get("horizon_type") or "trading", "交易日")
    v_criteria = (v.get("criteria") or "").strip()

    f = structured.get("fermentation") if isinstance(structured.get("fermentation"), dict) else None
    f_days = (f or {}).get("horizon_days")
    f_criteria = ((f or {}).get("criteria") or "").strip()

    n = structured.get("next_node") if isinstance(structured.get("next_node"), dict) else None
    n_days = (n or {}).get("in_days")
    n_unit = _ACTION_UNIT.get((n or {}).get("horizon_type") or "trading", "交易日")
    n_event = ((n or {}).get("event") or "").strip()
    n_criteria = ((n or {}).get("criteria") or "").strip()
    # 系统兜底节点：无判据或事件本身就是验证窗口 → 不当节点用，只说“暂无明确节点”
    if n and n.get("source") == "fallback" and (not n_criteria or _ACTION_SPIN_NODE_RE.search(n_event)):
        n_days = None

    c = structured.get("chain_relation") if isinstance(structured.get("chain_relation"), dict) else None
    c_rel = ((c or {}).get("relation") or "").strip()
    c_reason = ((c or {}).get("reason") or "").strip()

    dir_word = _ACTION_DIR_WORD[direction]
    move = _ACTION_MOVE_WORD[direction]
    reverse = _ACTION_REVERSE_WORD[direction]
    grade = structured.get("verdict_grade")

    watch_items = [
        f"这条{dir_word}新闻的影响主要在验证窗内被市场定价：未来 {v_days} 个{v_unit}是主要定价期",
    ]
    # 长期低量环境：显式持仓谨慎警示（真实 feed 且 sustained_low；mock/缺席不触发）
    if sustained_low:
        watch_items.insert(
            0, f"⚠️ 长期低量环境{_sustained_low_detail(turnover)}：交易价值偏低，持仓保持谨慎，勿追高重仓")
    # 单边下跌市：显式保护仓位警示（分析照常，仓位纪律优先于置信度）
    if regime == "down":
        watch_items.insert(0, "⚠️ 当前单边下跌行情：保护好仓位，建议仓位已封顶 25%，勿因单条利好重仓抄底")
    # 单边上涨市：trend_view 判别（回调vs反转）翻译进节奏卡（2026-12-15）
    elif regime == "up":
        tv = structured.get("trend_view") if isinstance(structured.get("trend_view"), dict) else {}
        stance = tv.get("stance")
        if stance == "pullback":
            watch_items.insert(0, "📈 当前单边上涨行情 · 判为上涨途中回调（二次启动）：不因单条利空轻减仓，回调是观察窗口")
        elif stance == "reversal":
            watch_items.insert(0, "⚠️ 当前单边上涨行情 · 判为趋势反转开始：单条利空可能开启反转，注意减仓节奏，勿逢跌加仓")
        elif stance == "uncertain":
            watch_items.insert(0, "📈 当前单边上涨行情 · 回调vs反转证据不足：按中性节奏处理，勿追高也勿激进拗底")
    if n_days:
        watch_items.append(
            f"约 {n_days} 个{n_unit}后有下一个节点" + (f"（{n_event}）" if n_event else "")
            + "，节点落地前是主要观察期，它可能改写本次判断")
    else:
        watch_items.append("暂无明确下一节点，以验证窗到期为观察终点")
    watch_items.append(
        f"到期看：{v_criteria}" if v_criteria else "模型未给验证口径，到期以幅度区间是否兑现为准")

    realize_items = [
        f"指数累计{move}达到 {abs(far)}%（区间远端）→ 短期逻辑基本走完，此时再追赔率差",
    ]
    if f and f_criteria:
        realize_items.append(f"中期看发酵判据是否成立：{f_criteria}（{f_days} 自然日内）")
    elif f:
        realize_items.append(f"发酵窗 {f_days} 自然日，到期看影响是否真正兑现（未给具体判据）")
    else:
        realize_items.append("未给发酵窗，中期兑现没有可核对判据，只按短期窗口处理")

    exit_items = [
        f"{v_days} 个{v_unit}到期时，指数累计{move}不足 {abs(near)}%（区间近端）或转为{reverse}"
        " → 短期判断未被市场认可，按纪律离场观察",
    ]
    if c_rel in ("weaken", "override"):
        exit_items.append(
            f"已有后续新闻{_ACTION_CHAIN_WORD[c_rel]}本事件" + (f"（{c_reason}）" if c_reason else "")
            + " → 立即重估，不要沿用本次判断")
    else:
        exit_items.append("若出现削弱或覆盖本事件的后续新闻 → 立即重估（复盘页可看事件链）")
    if f and f_criteria:
        exit_items.append(
            "发酵窗到期判据仍不成立 → 归为「未发酵/被降温」而非判错，但这条逻辑不再构成持有理由")

    boundaries = [
        "这是条件化的节奏参考，不是买卖点位建议，不含价位。",
        "未判断这条新闻是否已被提前涨完/跌完（真实行情接入后补）。",
    ]
    if impact.get("degraded"):
        boundaries.append("幅度为规则侧估算（模型未给幅度），阈值偏粗。")
    if v.get("source") == "default":
        boundaries.append("验证窗为系统默认，不是模型判断。")

    basis = [f"方向：{dir_word}"]
    if grade in _ACTION_GRADE_WORD:
        basis.append(f"强度：{_ACTION_GRADE_WORD[grade]}")
    basis.append(f"幅度区间：{lo}% ~ {hi}%")
    basis.append(f"验证窗：{v_days} {v_unit}")
    if f and f_days:
        basis.append(f"发酵窗：{f_days} 自然日")
    if n_days:
        basis.append(f"下一节点：约 {n_days} {n_unit}后")
    if sustained_low:
        basis.append("流动性：长期低量")

    return {
        "stance": direction,
        "watch": {"title": "关注窗口", "items": watch_items},
        "realize": {"title": "兑现条件", "items": realize_items},
        "exit": {"title": "离场条件", "items": exit_items},
        "boundaries": boundaries,
        "basis": basis,
    }