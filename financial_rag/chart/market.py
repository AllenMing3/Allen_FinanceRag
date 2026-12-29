"""
Financial RAG — 指数行情数据层（能力优先：mock + 用户每日数据 feed）

数据源优先级（唯一指数行情入口，换源不影响调用方）：
1. 用户每日 feed：data/market/market_daily.json（source 层，不可再生）——
   指数 OHLCV 与两市成交额合存一个文件（键为指数代码 / "turnover"），
   经 append_index_rows / append_turnover_rows 按日期 upsert 落盘
2. mock：mock_data.mock_index_kline（显式标 source="mock"，能力演示用）

背景：Tushare 指数接口当前账号无权限（2026-12 探针实测）；东财公开 K 线
探针已验证可用但未接入。真实源接入后在此替换兜底分支，调用方契约不变。

分层归属：feed 是用户提供的观测事实（不可再生）→ data/market/（独立于 KB 三层）。
"""
import json
import logging
import os
from datetime import datetime
from typing import Dict, List, Optional, Tuple

import pandas as pd

from financial_rag.shared.calibration import (
    BETA_BENCHMARK_INDEX, BETA_FACTOR, REGIME_THRESHOLD_PCT, TURNOVER_BASELINE_DAYS,
    TURNOVER_BASELINE_MIN_DAYS, TURNOVER_SUSTAINED_DAYS, TURNOVER_TREND_THRESHOLD_PCT,
)

logger = logging.getLogger(__name__)

# 用户每日数据 feed（相对项目根 CWD，与 config.data_dir 同约定；path 参数可覆盖供测试隔离）
# 指数与成交额合存一个文件：{"000688.SH": [OHLCV rows], "turnover": [{date, amount}]}
MARKET_FEED_PATH = os.path.join("data", "market", "market_daily.json")
# 成交额与指数同文件（保留常量名供调用方引用；读取入口仍显式传自己的默认路径，
# 不靠 _load_feed 兜底——写读路径不对称曾导致成交额恒回落 mock）
TURNOVER_FEED_PATH = MARKET_FEED_PATH

DEFAULT_INDEX = "000688.SH"
INDEX_NAMES = {
    "000688.SH": "科创50",
    "000300.SH": "沪深300",
    "000001.SH": "上证指数",
    "513100.SH": "纳指ETF",
}

# 外部引领市场槽位（2026-12 用户拍板）：科创50 与纳指ETF 关联较强，
# 2026 上半年涨幅疑为纳指带动。先通数据槽位（登记/feed/prompt 背景），
# 相关系数与 beta 剥离后续再接。登记走现有 POST /api/market-feed（index_code=513100.SH）。
EXTERNAL_LEAD_INDEX = "513100.SH"

# K 线必备列（与真实日线/mock 同构）
_NUM_FIELDS = ("open", "high", "low", "close", "volume", "amount")


def _load_feed(path: Optional[str] = None) -> Dict[str, List[dict]]:
    p = path or MARKET_FEED_PATH
    if os.path.exists(p):
        try:
            with open(p, "r", encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, dict):
                return data
        except Exception as e:
            logger.warning(f"[market] feed 读取失败 {p}: {e}")
    return {}


def append_index_rows(index_code: str, rows: List[dict], path: Optional[str] = None) -> dict:
    """写入用户提供的每日指数数据（按日期 upsert 合并，原子写）。

    rows: [{"date": "YYYY-MM-DD", "open": .., "high": .., "low": .., "close": ..,
            "volume": ..(可选), "amount": ..(可选)}]
    date 与 close 必填，缺失行跳过不伪造；open/high/low 缺省用 close 补齐。
    """
    p = path or MARKET_FEED_PATH
    feed = _load_feed(p)
    existing = {r["date"]: r for r in feed.get(index_code, []) if r.get("date")}
    added = updated = skipped = 0
    for r in rows or []:
        d = str(r.get("date", ""))[:10]
        if not d or r.get("close") is None:
            skipped += 1
            continue
        try:
            close = float(r["close"])
            rec = {
                "date": d,
                "open": float(r.get("open") if r.get("open") is not None else close),
                "high": float(r.get("high") if r.get("high") is not None else close),
                "low": float(r.get("low") if r.get("low") is not None else close),
                "close": close,
                "volume": int(r.get("volume") or 0),
                "amount": int(r.get("amount") or 0),
            }
        except (TypeError, ValueError):
            skipped += 1
            continue
        if d in existing:
            updated += 1
        else:
            added += 1
        existing[d] = rec
    feed[index_code] = sorted(existing.values(), key=lambda x: x["date"])
    os.makedirs(os.path.dirname(p) or ".", exist_ok=True)
    tmp = p + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(feed, f, ensure_ascii=False, indent=2)
    os.replace(tmp, p)
    logger.info(f"[market] feed 写入 {index_code}: +{added} ~{updated} 跳过{skipped} → {p}")
    return {"index_code": index_code, "added": added, "updated": updated,
            "skipped": skipped, "total": len(feed[index_code]), "path": p}


def get_index_kline(index_code: str = DEFAULT_INDEX, days: int = 120,
                    path: Optional[str] = None) -> Tuple[pd.DataFrame, str]:
    """指数日线唯一入口。返回 (DataFrame, 数据源标签)。

    feed 有该指数数据 → 用 feed（source="user_feed"）；否则 mock（source="mock"）。
    DataFrame 列：date(datetime64)/open/high/low/close/volume/amount，按日期升序。
    days 缺省/<=0 → 取全部 feed 行（历史回放与老条目对账需要覆盖研判日）。
    """
    feed = _load_feed(path)
    rows = feed.get(index_code) or []
    if rows:
        if days and days > 0:
            rows = rows[-days:]
        df = pd.DataFrame(rows)
        df["date"] = pd.to_datetime(df["date"])
        for c in _NUM_FIELDS:
            if c not in df.columns:
                df[c] = df["close"] if c in ("open", "high", "low") else 0
            df[c] = pd.to_numeric(df[c], errors="coerce").fillna(0.0)
        df = df.sort_values("date").reset_index(drop=True)
        return df, "user_feed"
    from financial_rag.datasources.mock_data import mock_index_kline
    return mock_index_kline(index_code, days=days), "mock"


def trading_calendar(past: int = 120, future: int = 60, path: Optional[str] = None) -> dict:
    """交易日历（指数 K 线行即交易日，反推无需 trade_cal API）。

    返回 {"dates": [YYYY-MM-DD 升序], "source": "user_feed"|"mock", "feed_max": 最后真实 feed 日}
    - past：feed 覆盖的实际交易日（mock 时为工作日近似，无节假日）
    - future：超出 feed/今日的部分统一按工作日投影（无节假日数据，诚实标 estimate）
    """
    df, source = get_index_kline(DEFAULT_INDEX, days=past, path=path)
    dates = sorted(df["date"].dt.strftime("%Y-%m-%d").tolist()) if not df.empty else []
    feed_max = dates[-1] if source == "user_feed" and dates else None
    start = pd.Timestamp(datetime.now().date())
    if dates:
        start = max(start, pd.Timestamp(dates[-1]))
    fut = pd.bdate_range(start=start + pd.Timedelta(days=1), periods=future)
    all_dates = sorted(set(dates) | set(fut.strftime("%Y-%m-%d")))
    return {"dates": all_dates, "source": source, "feed_max": feed_max}


def external_lead_state(lookback: int = 20, path: Optional[str] = None) -> dict:
    """外部引领市场（纳指ETF）快照槽位：只读真实 feed，未登记诚实缺席。

    不走 get_index_kline（避免 mock 兑底给假外盘数字）；feed 补录后自动接入。
    返回 available/data_source/latest_close/last_date/lookback_days/change_pct。
    """
    feed = _load_feed(path or MARKET_FEED_PATH)
    rows = sorted((r for r in feed.get(EXTERNAL_LEAD_INDEX, [])
                   if r.get("date") and r.get("close") is not None),
                  key=lambda x: x["date"])
    name = INDEX_NAMES.get(EXTERNAL_LEAD_INDEX, EXTERNAL_LEAD_INDEX)
    if len(rows) < 2:
        return {"available": False, "index_code": EXTERNAL_LEAD_INDEX, "index_name": name,
                "data_source": "absent", "reason": "纳指ETF行情未登记（数据层 feed 补录后自动接入）"}
    tail = rows[-(lookback + 1):]
    try:
        last = float(tail[-1]["close"])
        prev = float(tail[0]["close"])
    except (TypeError, ValueError):
        return {"available": False, "index_code": EXTERNAL_LEAD_INDEX, "index_name": name,
                "data_source": "absent", "reason": "纳指ETF feed 收盘价非法"}
    change = (last / prev - 1) * 100 if prev else 0.0
    return {
        "available": True, "data_source": "user_feed",
        "index_code": EXTERNAL_LEAD_INDEX, "index_name": name,
        "latest_close": round(last, 2), "last_date": tail[-1]["date"],
        "lookback_days": len(tail) - 1, "change_pct": round(change, 2),
    }


# 行情分档（2026-12-14 用户拍板）：近 20 日涨跌 ≥+10% 单边上涨 / ≤−10% 单边下跌 /
# 其间常规震荡；feed 数据不足诚实判 unknown 按常规处理。只读真实 feed，mock 永不判档。
# 阈值统一收拢到 calibration.py（REGIME_THRESHOLD_PCT），本模块同名字段供旧调用方零破坏。


def market_regime(index_code: str = DEFAULT_INDEX, lookback: int = 20,
                  path: Optional[str] = None, as_of: Optional[str] = None) -> dict:
    """行情分档快照：up(单边上涨)/range(常规)/down(单边下跌)/unknown(数据不足)。

    只读真实 feed（不走 get_index_kline，避免 mock 兜底判档）；要求完整
    lookback+1 行，不足返回 unknown——宁可诚实说「判不了」，不给短窗假分档。
    分档决定研判任务重点与仓位上限，不直接改融合数学。
    as_of：截止日（YYYY-MM-DD），只用该日及之前的收盘重算分档——供结算时
    取「窗末分档」统计窗内 regime 迁移（2026-12-15）；缺省取 feed 最新。
    """
    feed = _load_feed(path or MARKET_FEED_PATH)
    rows = sorted((r for r in feed.get(index_code, [])
                   if r.get("date") and r.get("close") is not None),
                  key=lambda x: x["date"])
    if as_of:
        rows = [r for r in rows if r["date"] <= as_of]
    name = INDEX_NAMES.get(index_code, index_code)
    base = {"index_code": index_code, "index_name": name}
    if len(rows) < lookback + 1:
        return {**base, "regime": "unknown", "available": False, "data_source": "absent",
                "reason": f"指数行情不足 {lookback + 1} 天（当前 {len(rows)} 天），无法判定行情分档"}
    tail = rows[-(lookback + 1):]
    try:
        last = float(tail[-1]["close"])
        prev = float(tail[0]["close"])
    except (TypeError, ValueError):
        return {**base, "regime": "unknown", "available": False, "data_source": "absent",
                "reason": "指数 feed 收盘价非法，无法判定行情分档"}
    change = round((last / prev - 1) * 100, 2) if prev else 0.0
    # 先 round 再判档：与展示精度一致，避免 ±10% 边界被浮点误差甩进 range
    regime = ("up" if change >= REGIME_THRESHOLD_PCT
              else "down" if change <= -REGIME_THRESHOLD_PCT else "range")
    return {**base, "regime": regime, "available": True, "data_source": "user_feed",
            "change_pct": change, "lookback_days": lookback,
            "last_date": tail[-1]["date"]}


# beta 剥离基准（2026-12-14 实测定标）：沪深300 与科创50 的 30 日窗漂移相关 0.810、
# OLS β≈2.78（纳指ETF 仅 0.439，方向引领成立但幅度解释力弱）→ 基准取沪深300，
# β 取整 2.8 作经验初值。超额 = 科创50涨跌 − β×基准同窗漂移；样本积累后校准。
# 常数统一收拢到 calibration.py（BETA_BENCHMARK_INDEX / BETA_FACTOR），本模块同名字段供旧调用方零破坏。


def index_window_change(index_code: str, start_date: str, end_date: str,
                        path: Optional[str] = None) -> dict:
    """指数同窗漂移：start_date 当日或之前最近收盘 → end_date 当日或之前最近收盘。

    只读真实 feed（不走 get_index_kline，mock 永不参与 beta 剥离）；
    基准锚点与 _fetch_index_ref 同口径（研判日当天或之前最近交易日）。
    两端任一缺失/非法 → available=False 诚实缺席，不给假漂移。
    """
    feed = _load_feed(path or MARKET_FEED_PATH)
    rows = sorted((r for r in feed.get(index_code, [])
                   if r.get("date") and r.get("close") is not None),
                  key=lambda x: x["date"])
    name = INDEX_NAMES.get(index_code, index_code)
    base = {"index_code": index_code, "index_name": name}
    head = [r for r in rows if r["date"] <= start_date]
    tail = [r for r in rows if r["date"] <= end_date]
    if not head or not tail or tail[-1]["date"] <= head[-1]["date"]:
        return {**base, "available": False, "data_source": "absent",
                "reason": f"{name} feed 未覆盖该窗口（需 {start_date} 与 {end_date} 两端收盘）"}
    try:
        c0, c1 = float(head[-1]["close"]), float(tail[-1]["close"])
    except (TypeError, ValueError):
        return {**base, "available": False, "data_source": "absent",
                "reason": f"{name} feed 收盘价非法"}
    if c0 <= 0:
        return {**base, "available": False, "data_source": "absent",
                "reason": f"{name} 基准收盘价异常"}
    return {**base, "available": True, "data_source": "user_feed",
            "base_date": head[-1]["date"], "end_date": tail[-1]["date"],
            "change_pct": round((c1 / c0 - 1) * 100, 2)}


# ---------------------------------------------------------------------------
# 两市成交额（沪深合计，流动性环境）——与指数同策略：user_feed → mock
# ---------------------------------------------------------------------------

def append_turnover_rows(rows: List[dict], path: Optional[str] = None) -> dict:
    """写入用户提供的每日两市成交额（亿元，按日期 upsert 合并，原子写）。

    rows: [{"date": "YYYY-MM-DD", "amount": 亿元}]。date 与 amount 必填，
    缺失行跳过不伪造。与指数同文件，本函数只动 {"turnover": [rows]} 这一个键。
    """
    p = path or TURNOVER_FEED_PATH
    feed = _load_feed(p)
    existing = {r["date"]: r for r in feed.get("turnover", []) if r.get("date")}
    added = updated = skipped = 0
    for r in rows or []:
        d = str(r.get("date", ""))[:10]
        if not d or r.get("amount") is None:
            skipped += 1
            continue
        try:
            amt = float(r["amount"])
        except (TypeError, ValueError):
            skipped += 1
            continue
        if d in existing:
            updated += 1
        else:
            added += 1
        existing[d] = {"date": d, "amount": round(amt, 2)}
    feed["turnover"] = sorted(existing.values(), key=lambda x: x["date"])
    os.makedirs(os.path.dirname(p) or ".", exist_ok=True)
    tmp = p + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(feed, f, ensure_ascii=False, indent=2)
    os.replace(tmp, p)
    logger.info(f"[market] 成交额 feed 写入: +{added} ~{updated} 跳过{skipped} → {p}")
    return {"added": added, "updated": updated, "skipped": skipped,
            "total": len(feed["turnover"]), "path": p}


def get_market_turnover(days: int = 120, path: Optional[str] = None) -> Tuple[pd.DataFrame, str]:
    """两市成交额日线唯一入口。返回 (DataFrame[date/amount（亿元）], 数据源标签)。

    feed 有数据 → user_feed；否则 mock。按日期升序。
    """
    feed = _load_feed(path or TURNOVER_FEED_PATH)
    rows = feed.get("turnover") or []
    if rows:
        df = pd.DataFrame(rows[-days:])
        df["date"] = pd.to_datetime(df["date"])
        df["amount"] = pd.to_numeric(df["amount"], errors="coerce").fillna(0.0)
        df = df.sort_values("date").reset_index(drop=True)
        return df, "user_feed"
    from financial_rag.datasources.mock_data import mock_market_turnover
    return mock_market_turnover(days=days), "mock"


def market_turnover_state(lookback: int = 20, path: Optional[str] = None) -> dict:
    """两市成交额快照：最新成交额 / 近 lookback 日均值 / 较均值放缩量 + 长期低量判定（研判流动性背景）。

    长期低量判定（2026-12-23）：近 TURNOVER_SUSTAINED_DAYS 交易日均额 vs 此前
    TURNOVER_BASELINE_DAYS 日均额，低于 -阈值% → sustained_low=True（利好利空影响均下调）；
    基线有效日不足 TURNOVER_BASELINE_MIN_DAYS → sustained_available=False、不触发。
    """
    fetch_days = max(lookback + 1, TURNOVER_SUSTAINED_DAYS + TURNOVER_BASELINE_DAYS)
    df, source = get_market_turnover(days=fetch_days, path=path)
    if df.empty or len(df) < 2:
        return {"available": False, "data_source": source,
                "reason": "两市成交额数据不足，无法计算流动性环境"}
    amts = df["amount"].astype(float)
    latest = float(amts.iloc[-1])
    prev_avg_rows = amts.iloc[:-1].iloc[-lookback:]  # 旧口径：最新前一日起最多 lookback 行
    avg = float(prev_avg_rows.mean())
    ratio = (latest / avg - 1) * 100 if avg else 0.0
    trend = ("放量" if ratio > TURNOVER_TREND_THRESHOLD_PCT
             else "缩量" if ratio < -TURNOVER_TREND_THRESHOLD_PCT else "持平")
    # 长期低量：近 N 日均额 vs 此前基线均额（不拿未来/当日混算，基线窗口最多 BASELINE_DAYS）
    recent_mean = baseline_mean = sustained_ratio = None
    sustained_available = False
    if len(amts) >= TURNOVER_SUSTAINED_DAYS + TURNOVER_BASELINE_MIN_DAYS:
        recent_mean = float(amts.iloc[-TURNOVER_SUSTAINED_DAYS:].mean())
        baseline_rows = amts.iloc[:-TURNOVER_SUSTAINED_DAYS].iloc[-TURNOVER_BASELINE_DAYS:]
        if len(baseline_rows) >= TURNOVER_BASELINE_MIN_DAYS:
            baseline_mean = float(baseline_rows.mean())
            sustained_available = True
            if baseline_mean:
                sustained_ratio = (recent_mean / baseline_mean - 1) * 100
    sustained_low = bool(
        sustained_available and sustained_ratio is not None
        and sustained_ratio < -TURNOVER_TREND_THRESHOLD_PCT)
    return {
        "available": True,
        "data_source": source,
        "last_date": df["date"].iloc[-1].strftime("%Y-%m-%d"),
        "latest_amount": round(latest, 0),
        "avg_amount": round(avg, 0),
        "ratio_vs_avg_pct": round(ratio, 1),
        "trend": trend,
        "lookback_days": len(prev_avg_rows),
        "sustained_days": TURNOVER_SUSTAINED_DAYS,
        "sustained_available": sustained_available,
        "sustained_low": sustained_low,
        "recent_avg_amount": round(recent_mean, 0) if recent_mean is not None else None,
        "baseline_avg_amount": round(baseline_mean, 0) if baseline_mean is not None else None,
        "sustained_ratio_pct": round(sustained_ratio, 1) if sustained_ratio is not None else None,
    }


def index_volume_state(index_code: str = DEFAULT_INDEX, lookback: int = 20,
                       path: Optional[str] = None) -> dict:
    """指数自身量能快照：最新成交量 / 近 lookback 日均量 / 较均量放缩量（研判量价背景）。

    只读真实 feed（不走 get_index_kline，mock 永不参与量能）；最新行成交量 <= 0 视为
    该日未登记，诚实缺席、不拿旧日量冒充。均量只用之前有效（>0）的交易日，阈值复用
    TURNOVER_TREND_THRESHOLD_PCT。
    """
    feed = _load_feed(path or MARKET_FEED_PATH)
    rows = sorted((r for r in feed.get(index_code, []) if r.get("date")),
                  key=lambda x: x["date"])
    name = INDEX_NAMES.get(index_code, index_code)
    base = {"index_code": index_code, "index_name": name}
    if not rows:
        return {**base, "available": False, "data_source": "absent",
                "reason": f"{name}行情未登记（数据层 feed 补录后自动接入）"}
    last_date = rows[-1]["date"]
    try:
        latest = float(rows[-1].get("volume") or 0)
    except (TypeError, ValueError):
        latest = 0.0
    if latest <= 0:
        return {**base, "available": False, "data_source": "absent", "last_date": last_date,
                "reason": f"{name}最近交易日（{last_date}）成交量未登记，无法计算量能"}
    prev_vols: List[float] = []
    for r in rows[:-1]:
        try:
            v = float(r.get("volume") or 0)
        except (TypeError, ValueError):
            continue
        if v > 0:
            prev_vols.append(v)
    prev_vols = prev_vols[-lookback:]
    if not prev_vols:
        return {**base, "available": False, "data_source": "absent", "last_date": last_date,
                "reason": f"{name}历史成交量不足，无法计算量能"}
    avg = sum(prev_vols) / len(prev_vols)
    ratio = (latest / avg - 1) * 100 if avg else 0.0
    trend = ("放量" if ratio > TURNOVER_TREND_THRESHOLD_PCT
             else "缩量" if ratio < -TURNOVER_TREND_THRESHOLD_PCT else "持平")
    return {
        **base,
        "available": True,
        "data_source": "user_feed",
        "last_date": last_date,
        "latest_volume": round(latest, 0),
        "avg_volume": round(avg, 0),
        "ratio_vs_avg_pct": round(ratio, 1),
        "trend": trend,
        "lookback_days": len(prev_vols),
    }


# 量价定性（2026-12-29）：均量方向（滤单日噪音）× 同窗价格方向 → 9 象限结构化定性。
# 只读真实 feed；不改 regime（regime 是仓位封顶与 by_regime 统计的锁），仅作背景定性。
_VOLUME_PRICE_LABELS = {
    ("放量", "上涨"): "放量上攻", ("放量", "横盘"): "放量滞涨", ("放量", "下跌"): "放量杀跌",
    ("持平", "上涨"): "温和上涨", ("持平", "横盘"): "量价平稳", ("持平", "下跌"): "温和下跌",
    ("缩量", "上涨"): "缩量反弹", ("缩量", "横盘"): "缩量整理", ("缩量", "下跌"): "缩量阴跌",
}


def volume_price_state(index_code: str = DEFAULT_INDEX, path: Optional[str] = None) -> dict:
    """量价定性快照：近5日均量 vs 前20日均量方向 + 同窗收盘涨跌 → 结构化定性标签。

    与 index_volume_state 的区别：后者是「单日量 vs 均量」（噪音大），本快照用
    「5日均量 vs 前20日均量」看量能趋势方向，再与同窗价格方向组合成 9 象限定性：
    放量上攻/缩量反弹/放量杀跌/缩量阴跌/放量滞涨等。只读真实 feed（mock 永不参与）；
    近5日量或前20日基线有效日不足 → available=False 诚实缺席。
    """
    from financial_rag.shared.calibration import (
        VOLUME_PRICE_BASELINE_DAYS, VOLUME_PRICE_BASELINE_MIN_DAYS,
        VOLUME_PRICE_PRICE_THRESHOLD_PCT, VOLUME_PRICE_RECENT_DAYS,
    )
    feed = _load_feed(path or MARKET_FEED_PATH)
    rows = sorted((r for r in feed.get(index_code, [])
                   if r.get("date") and r.get("close") is not None),
                  key=lambda x: x["date"])
    name = INDEX_NAMES.get(index_code, index_code)
    base = {"index_code": index_code, "index_name": name}
    need = VOLUME_PRICE_RECENT_DAYS + VOLUME_PRICE_BASELINE_DAYS
    if len(rows) < need:
        return {**base, "available": False, "data_source": "absent",
                "reason": f"{name}行情不足 {need} 天（当前 {len(rows)} 天），无法量价定性"}
    recent = rows[-VOLUME_PRICE_RECENT_DAYS:]
    baseline = rows[-need:-VOLUME_PRICE_RECENT_DAYS]  # 近5日前的前20日基线（5日涨跌基准=baseline 末行）

    def _valid_vols(rs: List[dict]) -> List[float]:
        out: List[float] = []
        for r in rs:
            try:
                v = float(r.get("volume") or 0)
            except (TypeError, ValueError):
                continue
            if v > 0:
                out.append(v)
        return out

    recent_vols = _valid_vols(recent)
    base_vols = _valid_vols(baseline)
    if len(recent_vols) < VOLUME_PRICE_RECENT_DAYS or len(base_vols) < VOLUME_PRICE_BASELINE_MIN_DAYS:
        return {**base, "available": False, "data_source": "absent",
                "reason": f"{name}成交量登记不足（近{VOLUME_PRICE_RECENT_DAYS}日 {len(recent_vols)} 天、"
                          f"前{VOLUME_PRICE_BASELINE_DAYS}日 {len(base_vols)} 天有效），无法量价定性"}
    try:
        c_last = float(recent[-1]["close"])
        c_prev = float(baseline[-1]["close"])
    except (TypeError, ValueError):
        return {**base, "available": False, "data_source": "absent",
                "reason": f"{name} feed 收盘价非法，无法量价定性"}
    if c_prev <= 0:
        return {**base, "available": False, "data_source": "absent",
                "reason": f"{name}基准收盘价异常，无法量价定性"}
    rv = sum(recent_vols) / len(recent_vols)
    bv = sum(base_vols) / len(base_vols)
    vol_ratio = (rv / bv - 1) * 100 if bv else 0.0
    vol_trend = ("放量" if vol_ratio > TURNOVER_TREND_THRESHOLD_PCT
                 else "缩量" if vol_ratio < -TURNOVER_TREND_THRESHOLD_PCT else "持平")
    price_pct = round((c_last / c_prev - 1) * 100, 2)
    price_dir = ("上涨" if price_pct > VOLUME_PRICE_PRICE_THRESHOLD_PCT
                 else "下跌" if price_pct < -VOLUME_PRICE_PRICE_THRESHOLD_PCT else "横盘")
    return {
        **base,
        "available": True,
        "data_source": "user_feed",
        "last_date": rows[-1]["date"],
        "label": _VOLUME_PRICE_LABELS[(vol_trend, price_dir)],
        "volume_trend": vol_trend,
        "volume_ratio_pct": round(vol_ratio, 1),
        "recent_avg_volume": round(rv, 0),
        "baseline_avg_volume": round(bv, 0),
        "price_dir": price_dir,
        "price_change_pct": price_pct,
        "recent_days": VOLUME_PRICE_RECENT_DAYS,
        "baseline_days": len(base_vols),
    }


def kline_position_state(index_code: str = DEFAULT_INDEX, path: Optional[str] = None) -> dict:
    """K 线结构快照（持仓定标用）：ATR(14%) / MA20 偏离 / 近 20 日区间位置。

    只读真实 feed（mock 永不参与）；行情不足 20 行或价格非法 → 诚实缺席。
    ATR = 最近 14 个交易日真实波幅（max(高-低, |高-昨收|, |低-昨收|)）的简单均值。
    """
    from financial_rag.shared.calibration import POSITION_ATR_LOOKBACK, POSITION_MA20_LOOKBACK
    feed = _load_feed(path or MARKET_FEED_PATH)
    rows = sorted((r for r in feed.get(index_code, [])
                   if r.get("date") and r.get("close") is not None),
                  key=lambda x: x["date"])
    name = INDEX_NAMES.get(index_code, index_code)
    base = {"index_code": index_code, "index_name": name}
    need = max(POSITION_MA20_LOOKBACK, POSITION_ATR_LOOKBACK + 1)
    if len(rows) < need:
        return {**base, "available": False, "data_source": "absent",
                "reason": f"{name}行情不足 {need} 行（当前 {len(rows)} 行），无法计算 K 线结构"}
    try:
        closes = [float(r["close"]) for r in rows]
        highs = [float(r.get("high") if r.get("high") is not None else r["close"]) for r in rows]
        lows = [float(r.get("low") if r.get("low") is not None else r["close"]) for r in rows]
    except (TypeError, ValueError):
        return {**base, "available": False, "data_source": "absent",
                "reason": f"{name}行情价格非法，无法计算 K 线结构"}
    close = closes[-1]
    if close <= 0:
        return {**base, "available": False, "data_source": "absent",
                "reason": f"{name}最新收盘价异常，无法计算 K 线结构"}
    trs = []
    for i in range(len(rows) - POSITION_ATR_LOOKBACK, len(rows)):
        if i <= 0:
            continue
        trs.append(max(highs[i] - lows[i], abs(highs[i] - closes[i - 1]), abs(lows[i] - closes[i - 1])))
    atr = sum(trs) / len(trs) if trs else 0.0
    atr_pct = atr / close * 100 if close else 0.0
    ma20 = sum(closes[-POSITION_MA20_LOOKBACK:]) / POSITION_MA20_LOOKBACK
    ma20_dev_pct = (close / ma20 - 1) * 100 if ma20 else 0.0
    hi20 = max(highs[-POSITION_MA20_LOOKBACK:])
    lo20 = min(lows[-POSITION_MA20_LOOKBACK:])
    rng = hi20 - lo20
    range_pos_pct = ((close - lo20) / rng * 100) if rng > 0 else 50.0
    return {
        **base,
        "available": True,
        "data_source": "user_feed",
        "last_date": rows[-1]["date"],
        "close": round(close, 2),
        "atr": round(atr, 2),
        "atr_pct": round(atr_pct, 2),
        "atr_days": len(trs),
        "ma20": round(ma20, 2),
        "ma20_dev_pct": round(ma20_dev_pct, 2),
        "high20": round(hi20, 2),
        "low20": round(lo20, 2),
        "range_pos_pct": round(range_pos_pct, 1),
    }


def market_environment(index_code: str = DEFAULT_INDEX, lookback: int = 20,
                       path: Optional[str] = None) -> dict:
    """市场环境统一快照（研判背景 / 工具 / API 共用入口，MCP-ready）。

    聚合六块：regime（行情分档）+ turnover（两市成交额）+ index_volume（指数自身量能）
    + volume_price（量价定性）+ external（关联市场）+ kline（K 线结构：ATR / MA20 / 区间位置）。
    各块契约与独立入口一致，缺省参数即可整体取用。
    """
    return {
        "regime": market_regime(index_code=index_code, lookback=lookback, path=path),
        "turnover": market_turnover_state(lookback=lookback, path=path),
        "index_volume": index_volume_state(index_code=index_code, lookback=lookback, path=path),
        "volume_price": volume_price_state(index_code=index_code, path=path),
        "external": external_lead_state(lookback=lookback, path=path),
        "kline": kline_position_state(index_code=index_code, path=path),
    }