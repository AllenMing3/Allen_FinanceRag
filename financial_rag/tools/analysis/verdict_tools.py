"""
研判闭环工具 — 新闻解读结论建档 / 行情参考 / 人工裁决

提供:
- record_news_verdict: 研判结论建档（终局结算窗 + 过程观察窗 + 口径 + 标的 + 到期日），非重大新闻不入台账但记入拦截观察簿
- fetch_verdict_price_ref: 指数级验证（主口径，双窗 phase）+ 个股辅助参考 + 预期幅度偏差对照
- auto_adjudicate_verdicts: 到期未裁决条目自动补当前口径行情证据，并自动收集机器裁决（source=machine，人可随时改判）
- review_news_verdict: 人工裁决落盘（判对/判错/无法判定/未发酵/被覆盖）
- link_verdict_chain / unlink_verdict_chain: 人工关联/解除事件链（机器漏连时人补上）

诚实性约束:
- 行情涨跌 ≠ 判断对错，direction_match 只作参考，最终裁决权在人
- 拿不到行情就说拿不到（空数据/未覆盖研判日），不填 0、不猜代码
- 预测目标是科创50指数，验证主口径就用指数；个股涨跌降为辅助参考
- mock 数据显式标 data_source="mock"，不假装是真实行情
- 幅度对照只在「预测所锚定的那个窗」做：终局口径 → fermentation，旧短期口径 → reaction
"""
import logging
from datetime import date
from typing import Dict, Any

import pandas as pd

from financial_rag.tools.core import FunctionDef
from financial_rag.review import verdict as ledger

logger = logging.getLogger(__name__)


# ===================== 建档 =====================

def record_news_verdict(
    result: Dict[str, Any] = None,
    session_id: str = "",
    news_text: str = "",
    topic: str = "",
    source_region: str = "domestic",
) -> Dict[str, Any]:
    """把新闻研判结论存入台账，供到期复盘裁决。

    Args:
        result: /api/analyze/news 的结果 dict（含 structured/assessment/entities）
        session_id: 关联会话 ID（历史字段：追问能力已下线 2026-12，旧台账保留原值）
        news_text: 新闻原文（留前 300 字摘要作证据）
        topic: 会话话题（公司名/关键词）
        source_region: 新闻来源地域 domestic/international（供分地域战绩对比）
    """
    result = result or {}
    structured = result.get("structured") or {}
    assessment = result.get("assessment", "")
    if not structured.get("verdict") and not assessment:
        return {"error": "研判结论为空，不建档"}

    # 重大性硬门槛：只复盘大节点，小新闻不往台账里灌水
    materiality = result.get("materiality") or {}
    if materiality and not materiality.get("is_material"):
        if materiality.get("score") is not None:
            reason = (f"未达重大性门槛（{materiality.get('score')} < "
                      f"{materiality.get('threshold')}），只做大节点复盘")
        else:
            # llm_primary 纯语义口径：无规则分，展示 LLM 重大性置信度与依据
            conf = materiality.get("confidence") or "unknown"
            basis = (materiality.get("basis") or "").strip()[:80]
            detail = f"，{basis}" if basis else ""
            reason = f"未达重大性门槛（LLM 重大性置信度 {conf}{detail}），只做大节点复盘"
        out = {"skipped": True, "reason": reason}
        # 拦截≠正确：记入拦截观察簿，到期用科创50真实行情检验是否误杀
        try:
            from financial_rag.judge import intercept
            ic = intercept.record(
                result=result, session_id=session_id, news_text=news_text,
                topic=topic or result.get("topic") or "",
                source_region=source_region,
            )
            out["intercept_id"] = ic["id"]
        except Exception as e:
            logger.warning(f"[record_news_verdict] 拦截留档失败: {e}")
        return out

    try:
        # 精准留痕（2026-12-29）：建档落盘判定模型（LLM 路径 meta.model；无 LLM 路径空串 → unknown）
        stats = result.get("assessment_stats")
        model = str((stats or {}).get("model") or "") if isinstance(stats, dict) else ""
        entry = ledger.record(
            session_id=session_id,
            topic=topic or result.get("topic") or "",
            news_text=news_text,
            structured=structured,
            assessment=assessment,
            confidence=result.get("confidence", ""),
            analysis_path=result.get("analysis_path", ""),
            entities=result.get("entities") or {},
            materiality=materiality or None,
            judgment_trace=result.get("judgment_trace"),
            source_region=source_region,
            market_regime=result.get("market_regime", ""),
            volume_price=result.get("volume_price"),
            position_plan=result.get("position_plan"),
            model=model,
        )
    except Exception as e:
        logger.error(f"[record_news_verdict] 建档失败: {e}")
        return {"error": str(e)}

    return {
        "verdict_id": entry["id"],
        "caliber": entry.get("caliber", ""),
        "verification": entry["verification"],
        "due_at": entry["due_at"],
        "due_is_estimate": entry["due_is_estimate"],
        "fermentation": entry.get("fermentation"),
        "ferment_due_at": entry.get("ferment_due_at", ""),
        "terminal_due_at": entry.get("terminal_due_at", ""),
        "target_name": entry["target_name"],
        "market": entry["market"],
        "deduplicated": entry.get("deduplicated", False),
        "entry": entry,
    }


# ===================== 行情参考 =====================

def _unavailable(entry: dict, reason: str) -> dict:
    """诚实标注不可用：只给原因，不给任何数字字段。"""
    return {
        "available": False,
        "reason": reason,
        "target_name": entry.get("target_name", ""),
        "market": entry.get("market", "UNKNOWN"),
    }


def fetch_verdict_price_ref(verdict_id: str = "", index_code: str = "000688.SH",
                            phase: str = "reaction") -> Dict[str, Any]:
    """拉取研判日至今的行情作客观参考（不等于判断对错）。

    主口径 = 科创50指数（预测目标就是指数，验证必须同口径）：
    任何标的（含港股/未上市/未识别）都能做指数级验证。
    phase=reaction 过程观察窗（默认，看市场是否即时定价，不计对错）；
    phase=fermentation 终局结算窗（预测与裁决主口径，自然日截止）。
    个股涨跌降为辅助参考（stock_ref，仅过程观察窗且 A 股有代码时拉取）。
    magnitude_check 只在预测所锚定的窗做：终局口径 → fermentation，旧短期口径 → reaction。
    """
    if phase not in ("reaction", "fermentation"):
        return {"error": f"非法验证阶段: {phase!r}（须为 reaction/fermentation）"}
    entry = ledger.get_entry(verdict_id)
    if not entry:
        return {"error": f"研判记录不存在: {verdict_id}"}
    if phase == "fermentation" and not entry.get("fermentation"):
        return {"error": "该研判无终局结算窗（早期建档），仅支持过程观察窗验证"}

    ref = _fetch_index_ref(entry, index_code, phase=phase)
    if not ref.get("available"):
        # 不可用快照也记时间戳：自动补行情按日重试，不每次页面激活重复写台账
        ref["fetched_at"] = pd.Timestamp.now().strftime("%Y-%m-%d %H:%M:%S")

    # 个股辅助参考：仅短期反应窗且 A 股有代码才拉；不可用只给原因，不拖累指数主口径
    stock_ref = None
    if phase == "reaction" and entry.get("market") == "A" and entry.get("ts_code"):
        stock_ref = _fetch_a_share_ref(entry, entry["ts_code"])
    ref["stock_ref"] = stock_ref
    ref["target_name"] = entry.get("target_name", "")
    ref["market"] = entry.get("market", "UNKNOWN")

    saved = ledger.save_price_ref(verdict_id, ref, phase=phase)
    return {"verdict_id": verdict_id, "phase": phase, "price_ref": ref, "entry": saved or entry}


def auto_adjudicate_verdicts() -> Dict[str, Any]:
    """到期未裁决条目自动补当前口径行情证据，并自动收集机器裁决（人可随时改判）。

    1) 到期未裁决条目补当前口径行情：终局条目 → fermentation，旧条目 → reaction；
       已有可用且窗口走完的快照不重拉；不可用或窗口未走完的当天已拉过也不重拉
       （feed 按日更新，次日自动重试）。
    2) 补完行情后调 ledger.collect_machine_reviews()：到期 + 窗口走完 + 真实行情
       → 按 machine_suggest 自动落盘机器裁决（review.source="machine"，含裁断理由
       与证据快照），无人工点击也能自动积累命中率/Brier 样本；人工仍可在工作台
       改判覆盖（save_review → source="human"，overrode_machine 留痕）。
       mock 行情 / 窗口未走完 / 证据不足 → 诚实跳过，不硬判（零编造）。
    只读本地每日 feed / mock，不触网。
    """
    today = date.today().strftime("%Y-%m-%d")
    # v3：黑天鹅与熔断作废条目不自动补行情/自动裁断（list_entries 已附派生标记）
    due_entries = [e for e in ledger.list_entries("due", 0)
                   if not e.get("review") and not e.get("is_black_swan") and not e.get("circuit_breaker")]
    refreshed, failed = 0, []
    for e in due_entries:
        phase = "fermentation" if e.get("caliber") == ledger.CALIBER_TERMINAL else "reaction"
        ref = (e.get("ferment_price_ref") if phase == "fermentation" else e.get("price_ref")) or {}
        if ref.get("available"):
            wc = ref.get("window_complete")
            if wc is None:
                wc = (ref.get("trading_days_covered") or 0) >= (ref.get("horizon_days") or 0)
            if wc:
                continue
        if (ref.get("fetched_at") or "")[:10] == today:
            continue
        res = fetch_verdict_price_ref(verdict_id=e["id"], phase=phase)
        if isinstance(res, dict) and res.get("error"):
            failed.append({"id": e["id"], "error": res["error"]})
        else:
            refreshed += 1
    col = ledger.collect_machine_reviews()
    if due_entries or col.get("collected"):
        logger.info(
            f"[auto_adjudicate] 到期未裁决 {len(due_entries)} 条 · 补行情 {refreshed} 条 · 失败 {len(failed)} 条"
            f" · 机器收集裁决 {col.get('collected', 0)} 条 {col.get('by_verdict') or {}}"
        )
    return {"due": len(due_entries), "refreshed": refreshed, "failed": failed,
            "collected": col.get("collected", 0),
            "by_verdict": col.get("by_verdict", {}),
            "collected_items": col.get("items", [])}


def _magnitude_check(entry: dict, actual_pct: float, *, use_event_alpha: bool = False) -> dict:
    """预期幅度 vs 实际涨跌：台账落了 star50_impact.magnitude_pct 才对照，否则 None。

    中性不参与区间对账（2026-12）：中性带是「新闻归因影响带」，实际是指数全量
    涨跌（含市场 beta）——「无方向」≠「指数不动」，对照会结构性出界污染区间
    命中率（与 bias 排除 neutral 同纪律）；中性仍保留区间展示与人工裁决。
    use_event_alpha：超额口径对照时改用事件项 α（decomposition.event_pct）——
    超额已剔除 β×基差，总幅度含市场项 g，拿总幅度比超额会口径错位；
    旧条目无分解时回落总幅度（不改变旧口径）。
    """
    if (entry.get("verdict") or "") == "neutral":
        return None
    imp = entry.get("star50_impact") or {}
    rng = imp.get("magnitude_pct") if isinstance(imp, dict) else None
    basis = "total"
    if use_event_alpha and isinstance(imp, dict):
        dec = imp.get("decomposition")
        alpha = dec.get("event_pct") if isinstance(dec, dict) else None
        if isinstance(alpha, (list, tuple)) and len(alpha) == 2:
            rng = alpha
            basis = "event_alpha"
    if not isinstance(rng, (list, tuple)) or len(rng) != 2:
        return None
    try:
        lo, hi = float(rng[0]), float(rng[1])
    except (TypeError, ValueError):
        return None
    in_range = lo <= actual_pct <= hi
    dev = 0.0 if in_range else round(min(abs(actual_pct - lo), abs(actual_pct - hi)), 2)
    return {"expected": [lo, hi], "actual": actual_pct,
            "in_range": in_range, "deviation_pp": dev, "basis": basis}


# 仓位定标（2026-12 用户拍板）：用户相对保守，70% 仓位即其股票投资全仓。
# 建议仓位 = 全仓上限 × 强度因子 × 置信因子，取整到 5%，下限 10%（再低不值得动）。
FULL_POSITION_PCT = 70
# 单边下跌行情仓位封顶（2026-12-14 用户拍板）：低仓位试探+攒经验，
# 未校准的置信度不配在下跌市里重仓。
DOWN_REGIME_POSITION_CAP = 25
_POS_GRADE_FACTOR = {"major": 1.0, "moderate": 0.5, "minor": 0.25}
_POS_CONF_FACTOR = {"high": 1.0, "medium": 0.7, "low": 0.4}
# 买卖点止损线（2026-12 P1，TODO 第3项默认取值，经验初值待校准）：
# 按收盘价逐日先到先判——先于目标触发止损即判 stopped，给「只有止盈没有止损」一个最大回撤出口。
TRADE_STOP_PCT = 5.0


def _position_pct(entry: dict) -> int:
    """建议仓位（占总资金 %）：grade 缺档按 moderate、confidence 缺档按 medium 保守折算。

    单边下跌行情（market_regime=down）封顶 25%：重大+高置信也只给中仓。
    """
    gf = _POS_GRADE_FACTOR.get(entry.get("verdict_grade") or "", 0.5)
    cf = _POS_CONF_FACTOR.get((entry.get("confidence") or "").strip().lower(), 0.7)
    raw = FULL_POSITION_PCT * gf * cf
    cap = DOWN_REGIME_POSITION_CAP if entry.get("market_regime") == "down" else FULL_POSITION_PCT
    return max(10, min(cap, int(raw / 5 + 0.5) * 5))


def _trade_check(entry: dict, base_close: float, within, window_complete: bool) -> dict:
    """买卖点推荐对账（2026-12 用户拍板：推荐错了也是样本，先统计才能算胜率）。

    纯规则推导零 LLM：买点 = 建档锚点收盘（利好）/ 卖点 = 锚点收盘（利空），
    对手价 = 锚点 × (1 ± 区间远端%)（止盈/回补目标）；止损与建议仓位优先读建档落盘的
    position_plan 快照（新条目：ATR 止损 + 风险预算 + 量能/K线修正），旧条目回退
    固定经验初值 TRADE_STOP_PCT 与 _position_pct 旧公式。中性/无合法幅度 → None。
    四态（按收盘价逐日先到先判）：hit = 先触及目标价；stopped = 先触发止损（最大回撤出口）；
    miss = 窗走完都未触及；pending = 进行中。胜率 = hit/(hit+stopped+miss)，pending 不进分母。
    第二口径 hold（窗末守住目标）：hold = 窗末收盘仍达目标，fade = 窗末未达（冲高回落），
    与「窗内首触及」分列，挤掉首触及水分；max_adverse_pct = 窗内最差收盘不利偏移（正数），
    只落数据不作判定，供后续校准止损线。用收盘价不用盘中最高最低（与 feed 同口径）。
    附带建议仓位 position_pct（70% 全仓上限 × grade × confidence），供按仓位分层统计。
    """
    imp = entry.get("star50_impact") or {}
    direction = imp.get("direction") or entry.get("verdict") or ""
    if direction not in ("bullish", "bearish"):
        return None
    rng = imp.get("magnitude_pct")
    if not isinstance(rng, (list, tuple)) or len(rng) != 2:
        return None
    try:
        lo, hi = float(rng[0]), float(rng[1])
        base = float(base_close)
    except (TypeError, ValueError):
        return None
    if base <= 0:
        return None
    far = max(abs(lo), abs(hi))
    if far <= 0:
        return None
    s = 1.0 if direction == "bullish" else -1.0
    plan = entry.get("position_plan") if isinstance(entry.get("position_plan"), dict) else {}
    raw_stop = plan.get("stop_pct") if plan else None
    try:
        stop_pct = float(raw_stop) if raw_stop is not None else TRADE_STOP_PCT
    except (TypeError, ValueError):
        stop_pct = TRADE_STOP_PCT
    if stop_pct <= 0:
        stop_pct = TRADE_STOP_PCT
    raw_pos = plan.get("position_pct") if plan else None
    pos_pct = (int(raw_pos) if isinstance(raw_pos, (int, float)) and not isinstance(raw_pos, bool)
               and raw_pos > 0 else _position_pct(entry))
    target = round(base * (1 + s * far / 100.0), 2)
    stop = round(base * (1 - s * stop_pct / 100.0), 2)
    hit_date = stop_date = None
    outcome = "pending"
    end_close = max_adverse_pct = hold = None
    if within is not None and len(within):
        closes = within["close"].astype(float)
        hit_fn = (lambda x: x >= target) if s > 0 else (lambda x: x <= target)
        stop_fn = (lambda x: x <= stop) if s > 0 else (lambda x: x >= stop)
        cs = [float(x) for x in closes.tolist()]
        ds = within["date"].tolist()
        for c, d in zip(cs, ds):
            if hit_fn(c):
                outcome, hit_date = "hit", d.strftime("%Y-%m-%d")
                break
            if stop_fn(c):
                outcome, stop_date = "stopped", d.strftime("%Y-%m-%d")
                break
        if outcome == "pending" and window_complete:
            outcome = "miss"
        end_close = round(cs[-1], 2)
        worst = min(cs) if s > 0 else max(cs)
        mae = (base - worst) / base * 100 if s > 0 else (worst - base) / base * 100
        max_adverse_pct = round(max(0.0, mae), 2)
        hold = "hold" if hit_fn(end_close) else "fade"
        if not window_complete:
            hold = "pending"
    return {"side": "buy" if s > 0 else "sell", "entry_price": round(base, 2),
            "target_price": target, "target_pct": round(s * far, 2),
            "stop_price": stop, "stop_pct": stop_pct,
            "position_pct": pos_pct,
            "outcome": outcome, "hit_date": hit_date, "stop_date": stop_date,
            "hold": hold, "end_close": end_close, "max_adverse_pct": max_adverse_pct}


# trend_view 判别的中性带（2026-12 P1）：窗末累计 |涨跌| < 1% 视作方向不明
# （噪声量级），记 uncertain 不进胜负分母，避免 ±0.01% 的端点符号决定对错。
TREND_VIEW_FLAT_PCT = 1.0


def _trend_view_check(entry: dict, change_pct: float, window_complete: bool,
                      win_rows=None, base_close: float = None) -> dict:
    """trend_view 判别对账（2026-12-14，单边上涨市）：窗末累计涨跌验证回调vs反转。

    pullback（回调·二次启动）correct = 窗末累计上涨且超出中性带；
    reversal（趋势反转）correct = 窗末累计下跌且超出中性带；
    窗末涨跌落中性带 ±1% 内（方向不明）或 uncertain → outcome=uncertain，不进分母（不误导）。
    窗内路径极值（path_min_pct / path_max_pct，相对锚点）一并落盘供复核，不参与判定。
    窗未走完 → pending；无 trend_view/非法 stance → None。
    """
    tv = entry.get("trend_view") or {}
    stance = tv.get("stance") if isinstance(tv, dict) else None
    if stance not in ("pullback", "reversal", "uncertain"):
        return None
    out = {"stance": stance, "window_change_pct": change_pct,
           "flat_band_pct": TREND_VIEW_FLAT_PCT}
    if win_rows is not None and len(win_rows) and base_close:
        try:
            cs = win_rows["close"].astype(float)
            out["path_min_pct"] = round((float(cs.min()) - float(base_close)) / float(base_close) * 100, 2)
            out["path_max_pct"] = round((float(cs.max()) - float(base_close)) / float(base_close) * 100, 2)
        except (TypeError, ValueError):
            pass
    if not window_complete:
        return {**out, "outcome": "pending"}
    if stance == "uncertain":
        return {**out, "outcome": "uncertain", "correct": None}
    if abs(float(change_pct)) < TREND_VIEW_FLAT_PCT:
        return {**out, "outcome": "uncertain", "correct": None,
                "reason": (f"窗末累计 {change_pct:+.2f}% 落中性带 ±{TREND_VIEW_FLAT_PCT}% 内，"
                           f"方向不明不计胜负")}
    correct = (change_pct > 0) if stance == "pullback" else (change_pct < 0)
    return {**out, "outcome": "correct" if correct else "wrong", "correct": correct}


def _fetch_index_ref(entry: dict, index_code: str = "000688.SH", phase: str = "reaction") -> dict:
    """指数级验证（主口径）：研判日 → 窗口末（未走完则最新）的指数涨跌。

    基准价 = 研判日当天或之前最近交易日收盘。过程观察窗（reaction）用第 horizon 个
    交易日收盘；终局结算窗（fermentation）用自然日截止，取截止日前最后交易日收盘，
    行情数据越过截止日才算窗口走完。
    K 线行即交易日，trading_days_covered 是真实覆盖数。
    """
    from financial_rag.chart import market

    if phase == "fermentation":
        horizon = int((entry.get("fermentation") or {}).get("horizon_days") or 30)
    else:
        horizon = int((entry.get("verification") or {}).get("horizon_days") or 5)
    # 行情基准与窗口起锚对齐（2026-12 反提线木偶）：旧闻窗口从事件日回拨，基准价也按事件日取
    created = (entry.get("window_anchor_date") or entry.get("created_at") or "")[:10]
    name = market.INDEX_NAMES.get(index_code, index_code)
    if not created:
        return {"available": False, "index_code": index_code, "index_name": name,
                "reason": "缺少研判日期，无法锚定指数基准价"}
    try:
        # 全量 feed：历史条目（研判日早于最近 90 行）也能锚到基准与窗口，不再被天数截断误判未覆盖
        df, source = market.get_index_kline(index_code, days=None)
    except Exception as e:
        logger.warning(f"[price_ref] 指数行情获取失败 ({index_code}): {e}")
        return {"available": False, "index_code": index_code, "index_name": name,
                "reason": f"指数行情获取失败: {e}"}
    if df is None or df.empty:
        return {"available": False, "index_code": index_code, "index_name": name,
                "reason": "指数 K 线为空，无法验证"}

    base_day = pd.to_datetime(created)
    hist = df[df["date"] <= base_day]
    if hist.empty:
        return {"available": False, "index_code": index_code, "index_name": name,
                "reason": "指数区间未覆盖研判日，无法锚定基准价"}
    base_row = hist.iloc[-1]
    base_close = float(base_row["close"])
    if base_close <= 0:
        return {"available": False, "index_code": index_code, "index_name": name,
                "reason": "基准收盘价异常，无法计算涨跌幅"}
    after = df[df["date"] > base_row["date"]]
    if after.empty:
        return {"available": False, "index_code": index_code, "index_name": name,
                "reason": "研判日之后无指数交易日数据"}

    covered = len(after)
    if phase == "fermentation":
        # 发酵窗按自然日截止：取截止日前最后交易日；数据越过截止日才算走完
        deadline = base_day + pd.Timedelta(days=horizon)
        within = after[after["date"] <= deadline]
        if within.empty:
            return {"available": False, "index_code": index_code, "index_name": name,
                    "reason": "发酵期尚未开始（研判日后无交易日数据）"}
        covered = len(within)
        window_complete = bool(df["date"].max() >= deadline)
        end_row = within.iloc[-1]
        win_rows = within
    else:
        window_complete = covered >= horizon
        end_row = after.iloc[horizon - 1] if window_complete else after.iloc[-1]
        win_rows = after.iloc[:horizon] if window_complete else after
    last_close = float(end_row["close"])
    change_pct = round((last_close - base_close) / base_close * 100, 2)

    verdict = entry.get("verdict", "")
    if verdict == "bullish":
        direction_match = change_pct > 0
    elif verdict == "bearish":
        direction_match = change_pct < 0
    else:
        direction_match = None

    is_terminal = entry.get("caliber") == "terminal"
    # 幅度预期只锚定一个窗：终局口径 → fermentation，旧短期口径 → reaction（避免口径错位）
    do_mag_check = (phase == "fermentation") if is_terminal else (phase == "reaction")

    note = "指数涨跌只作证据，不等于判断对错——利好出尽也会跌，最终裁决权在人"
    if phase == "fermentation":
        note = ("终局结算窗：预测与裁决的主口径——看研判日到终局日的累计结果；"
                "短期没反应不代表判错，最终裁决权在人")
    elif is_terminal:
        note = "过程观察窗：只看市场是否即时定价，不作为对错裁决口径，也不做幅度对照"
    if do_mag_check and verdict == "neutral":
        note += "；中性研判不做区间对账：无方向≠指数不动，指数全量涨跌含市场 beta，对照会结构性出界"
    trade_check = _trade_check(entry, base_close, win_rows, window_complete) if do_mag_check else None
    if trade_check:
        note += (f"；买卖点为规则推导的指数点位参考（建档锚点进、区间远端出；止损按 ATR(14) 推导，"
                 f"旧条目固定 {TRADE_STOP_PCT:g}%——经验初值待校准），仓位按单笔风险预算 × 强度 × "
                 "置信度 × 量能/K线修正推导，可能错，落盘供胜率统计")
        if entry.get("market_regime") == "down":
            note += "；单边下跌行情建议仓位封顶 25%（低仓位试探）"
    # beta 剥离（2026-12-14）：超额 = 指数涨跌 − β×基准同窗漂移（沪深300，β=2.8 经验初值）。
    # 原始/超额双口径分列不混算；基准只读真实 feed，未覆盖诚实缺席不给假超额。
    benchmark = excess_pct = mc_excess = dir_excess = None
    if do_mag_check:
        benchmark = market.index_window_change(
            market.BETA_BENCHMARK_INDEX,
            base_row["date"].strftime("%Y-%m-%d"), end_row["date"].strftime("%Y-%m-%d"))
        if benchmark.get("available"):
            excess_pct = round(change_pct - market.BETA_FACTOR * benchmark["change_pct"], 2)
            mc_excess = _magnitude_check(entry, excess_pct, use_event_alpha=True)
            if verdict == "bullish":
                dir_excess = excess_pct > 0
            elif verdict == "bearish":
                dir_excess = excess_pct < 0
            note += (f"；超额口径=剔除{benchmark['index_name']}×{market.BETA_FACTOR}同窗漂移"
                     f"（{benchmark['change_pct']:+.2f}%），与原始口径分列不混算")
            dec = (entry.get("star50_impact") or {}).get("decomposition")
            if isinstance(dec, dict) and dec.get("market_pct") is not None:
                g_txt = f"{float(dec.get('market_pct')):+.2f}%"
                if dec.get("market_capped") and dec.get("market_raw_pct") is not None:
                    g_txt += f"（方向保护封顶，原 {float(dec.get('market_raw_pct')):+.2f}%）"
                note += (f"；超额对照取事件项 α {dec.get('event_pct')}，"
                         f"市场项 g {g_txt} 单列不混算")
        else:
            note += "；基准行情未覆盖该窗，超额口径缺席（只看原始口径，不给假超额）"
    if source == "mock":
        note += "；当前指数为模拟数据（source=mock），仅演示验证能力，接入每日数据后转真实口径"

    # 窗末行情分档（2026-12-15）：终局窗走完后按窗末当日重算分档，供「窗内 regime 迁移」统计。
    # 只读真实 feed；feed 不足/未覆盖 → 返回 unknown，统计侧忽略（诚实缺席）。
    regime_end = None
    if do_mag_check and window_complete:
        try:
            regime_end = market.market_regime(as_of=end_row["date"].strftime("%Y-%m-%d"))
        except Exception as e:
            logger.warning(f"[price_ref] 窗末行情分档计算失败: {e}")

    return {
        "available": True,
        "phase": phase,
        "index_code": index_code,
        "index_name": name,
        "data_source": source,
        "base_date": base_row["date"].strftime("%Y-%m-%d"),
        "base_close": round(base_close, 2),
        "last_date": end_row["date"].strftime("%Y-%m-%d"),
        "last_close": round(last_close, 2),
        "change_pct": change_pct,
        "trading_days_covered": covered,
        "horizon_days": horizon,
        "window_complete": window_complete,
        "direction_match": direction_match,
        "magnitude_check": _magnitude_check(entry, change_pct) if do_mag_check else None,
        # beta 剥离双口径（2026-12-14）：基准同窗漂移 + 超额对账，与原始口径分列
        "benchmark": benchmark,
        "excess_pct": excess_pct,
        "magnitude_check_excess": mc_excess,
        "direction_match_excess": dir_excess,
        "trade_check": trade_check,
        # 回调vs反转判别对账（仅上涨市建档条目有 trend_view）：与幅度同窗同纪律
        "trend_view_check": (_trend_view_check(entry, change_pct, window_complete,
                                               win_rows=win_rows, base_close=base_close)
                             if do_mag_check else None),
        # 窗末行情分档快照（仅终局窗走完时有）：统计窗内 regime 迁移，不被建档时快照误导
        "regime_end": regime_end,
        "fetched_at": pd.Timestamp.now().strftime("%Y-%m-%d %H:%M:%S"),
        "note": note,
    }


def _fetch_a_share_ref(entry: dict, ts_code: str) -> dict:
    from financial_rag.datasources.tushare_client import fetch_stock_kline

    horizon = int((entry.get("verification") or {}).get("horizon_days") or 5)
    try:
        df = fetch_stock_kline(ts_code, days=horizon + 30)
    except Exception as e:
        logger.warning(f"[price_ref] 拉取行情失败 ({ts_code}): {e}")
        return _unavailable(entry, f"行情接口异常: {e}")

    if df is None or df.empty:
        return _unavailable(entry, "未取到行情数据（接口无返回或长期停牌）")

    base_day = pd.to_datetime(entry["created_at"][:10])
    hist = df[df["date"] <= base_day]
    if hist.empty:
        return _unavailable(entry, "行情区间未覆盖研判日，无法锚定基准价")

    base_row = hist.iloc[-1]
    last_row = df.iloc[-1]
    base_close = float(base_row["close"])
    last_close = float(last_row["close"])
    if base_close <= 0:
        return _unavailable(entry, "基准收盘价异常，无法计算涨跌幅")

    change_pct = round((last_close - base_close) / base_close * 100, 2)
    covered = int((df["date"] > base_row["date"]).sum())

    # 方向一致性只作参考：利好出尽也会跌，故不做对错判定
    verdict = entry.get("verdict", "")
    if verdict == "bullish":
        direction_match = change_pct > 0
    elif verdict == "bearish":
        direction_match = change_pct < 0
    else:
        direction_match = None

    return {
        "available": True,
        "ts_code": ts_code,
        "target_name": entry.get("target_name", ""),
        "market": entry.get("market", "A"),
        "base_date": base_row["date"].strftime("%Y-%m-%d"),
        "base_close": round(base_close, 3),
        "last_date": last_row["date"].strftime("%Y-%m-%d"),
        "last_close": round(last_close, 3),
        "change_pct": change_pct,
        "trading_days_covered": covered,
        "horizon_days": horizon,
        "direction_match": direction_match,
        "fetched_at": pd.Timestamp.now().strftime("%Y-%m-%d %H:%M:%S"),
        "note": "行情仅供参考，不等于判断对错",
    }


# ===================== 人工裁决 =====================

def review_news_verdict(
    verdict_id: str = "",
    human_verdict: str = "",
    note: str = "",
    machine_confirmed: bool = False,
) -> Dict[str, Any]:
    """记录人工裁决：correct（判对）/ wrong（判错）/ inconclusive（无法判定）/
    unfermented（未发酵/被降温）/ superseded（被后续事件覆盖）。

    inconclusive/unfermented/superseded 不进命中率分母——不美化数字。
    machine_confirmed=True 表示一键确认了机器预裁决建议（review.machine_confirmed 留痕）。
    """
    try:
        entry = ledger.save_review(verdict_id, human_verdict, note, machine_confirmed=machine_confirmed)
    except ValueError as e:
        return {"error": str(e)}
    except Exception as e:
        logger.error(f"[review_news_verdict] 裁决失败: {e}")
        return {"error": str(e)}
    if not entry:
        return {"error": f"研判记录不存在: {verdict_id}"}
    return {"verdict_id": verdict_id, "entry": entry}


# ===================== 人工事件链 =====================

def link_verdict_chain(
    verdict_id: str = "",
    related_verdict_id: str = "",
    relation: str = "",
    reason: str = "",
) -> Dict[str, Any]:
    """人工关联事件链：本条研判指向一条前情（reinforce/weaken/override/independent）。

    机器注入漏连或判 independent 但人看出关系时的兜底；换链自动摘旧反向链接。
    已裁决条目也可关联（链是观测事实，不影响命中率）。
    """
    try:
        entry = ledger.link_chain(verdict_id, related_verdict_id, relation, reason)
    except ValueError as e:
        return {"error": str(e)}
    except Exception as e:
        logger.error(f"[link_verdict_chain] 关联失败: {e}")
        return {"error": str(e)}
    if not entry:
        return {"error": f"研判记录不存在: {verdict_id}"}
    return {"verdict_id": verdict_id, "entry": entry}


def unlink_verdict_chain(verdict_id: str = "") -> Dict[str, Any]:
    """人工解除事件链：清本条前情关联，并从目标条目摘掉反向链接。"""
    try:
        entry = ledger.unlink_chain(verdict_id)
    except Exception as e:
        logger.error(f"[unlink_verdict_chain] 解除失败: {e}")
        return {"error": str(e)}
    if not entry:
        return {"error": f"研判记录不存在: {verdict_id}"}
    return {"verdict_id": verdict_id, "entry": entry}


# ===================== 工具定义 =====================

VERDICT_TOOLS = [
    FunctionDef(
        name="record_news_verdict",
        description="把新闻解读的利好/利空研判存入复盘台账: 记录验证窗口、验证口径、"
                    "验证标的与到期日，供 X 天后回看裁决判断是否正确。",
        parameters={
            "type": "object",
            "properties": {
                "result": {"type": "object", "description": "新闻研判结果 dict"},
                "session_id": {"type": "string", "description": "关联会话 ID"},
                "news_text": {"type": "string", "description": "新闻原文"},
                "topic": {"type": "string", "description": "话题/公司名"},
            },
            "required": ["result"],
        },
        callback=record_news_verdict,
        category="analysis",
        timeout_sec=15.0,
        tags=["研判", "复盘", "建档", "闭环"],
    ),
    FunctionDef(
        name="fetch_verdict_price_ref",
        description="拉取研判日至今的科创50指数涨跌作为主口径验证（预测目标是指数）: "
                    "锚定研判日收盘、算窗口内涨跌与真实覆盖交易日数，并对照预期幅度区间；"
                    "phase=reaction 过程观察窗（默认，不计对错），phase=fermentation 终局结算窗"
                    "（预测与裁决主口径，做幅度对照）；个股涨跌作辅助参考。行情只作证据，对错由人裁决。",
        parameters={
            "type": "object",
            "properties": {
                "verdict_id": {"type": "string", "description": "台账记录 ID"},
                "index_code": {"type": "string", "description": "验证指数代码，默认 000688.SH 科创50"},
                "phase": {"type": "string", "enum": ["reaction", "fermentation"],
                          "description": "验证窗：reaction 过程观察窗 / fermentation 终局结算窗"},
            },
            "required": ["verdict_id"],
        },
        callback=fetch_verdict_price_ref,
        category="analysis",
        timeout_sec=60.0,
        tags=["研判", "复盘", "行情", "验证"],
    ),
    FunctionDef(
        name="review_news_verdict",
        description="记录人工裁决结果: correct(判对) / wrong(判错) / inconclusive(无法判定) / "
                    "unfermented(未发酵或被降温) / superseded(被后续事件覆盖)，"
                    "并计入命中率统计（无法判定/未发酵/被覆盖不进分母）。",
        parameters={
            "type": "object",
            "properties": {
                "verdict_id": {"type": "string", "description": "台账记录 ID"},
                "human_verdict": {"type": "string",
                                  "enum": ["correct", "wrong", "inconclusive", "unfermented", "superseded"],
                                  "description": "裁决结论"},
                "note": {"type": "string", "description": "裁决备注（可选）"},
                "machine_confirmed": {"type": "boolean", "description": "是否一键确认了机器预裁决建议（留痕，可选）"},
            },
            "required": ["verdict_id", "human_verdict"],
        },
        callback=review_news_verdict,
        category="analysis",
        timeout_sec=15.0,
        tags=["研判", "复盘", "裁决", "闭环"],
    ),
    FunctionDef(
        name="link_verdict_chain",
        description="人工关联事件链: 把一条研判指向观察期内的前情条目（增强/削弱/覆盖/独立），"
                    "机器漏连时人补上；双向落盘（前向 chain + 目标反向 chain_links），不影响命中率。",
        parameters={
            "type": "object",
            "properties": {
                "verdict_id": {"type": "string", "description": "本条台账记录 ID"},
                "related_verdict_id": {"type": "string", "description": "前情台账记录 ID（须真实存在）"},
                "relation": {"type": "string",
                             "enum": ["reinforce", "weaken", "override", "independent"],
                             "description": "本事件对前事件影响的关系"},
                "reason": {"type": "string", "description": "1句关联理由（可选）"},
            },
            "required": ["verdict_id", "related_verdict_id", "relation"],
        },
        callback=link_verdict_chain,
        category="analysis",
        timeout_sec=15.0,
        tags=["研判", "复盘", "事件链", "闭环"],
    ),
    FunctionDef(
        name="unlink_verdict_chain",
        description="人工解除事件链: 清掉本条研判的前情关联，并从目标条目摘掉反向链接。",
        parameters={
            "type": "object",
            "properties": {
                "verdict_id": {"type": "string", "description": "台账记录 ID"},
            },
            "required": ["verdict_id"],
        },
        callback=unlink_verdict_chain,
        category="analysis",
        timeout_sec=15.0,
        tags=["研判", "复盘", "事件链", "闭环"],
    ),
]