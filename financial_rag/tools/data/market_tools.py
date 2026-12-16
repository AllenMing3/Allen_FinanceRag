"""
指数行情工具 — 把指数 K 线 / 市场状态暴露为注册工具（Agent function-calling 可调）

数据源：用户每日 feed → mock（显式标 data_source），真实源后续接入。
重活全部在 services/market.py，工具只做包装与 JSON 安全序列化。
"""
import logging
from typing import Dict, Any

from financial_rag.tools.core import FunctionDef
from financial_rag.services import market

logger = logging.getLogger(__name__)


def fetch_index_kline(index_code: str = "000688.SH", days: int = 60) -> Dict[str, Any]:
    """拉取指数日线 + 市场状态快照（最新收盘 / 近 20 日涨跌 / 日波动率）+ 自身量能快照。

    Args:
        index_code: 指数代码，默认 000688.SH 科创50（另支持 000300.SH / 000001.SH）
        days: 回溯交易日数（1-250）
    """
    days = max(1, min(250, int(days or 60)))
    try:
        df, source = market.get_index_kline(index_code, days=days)
    except Exception as e:
        logger.warning(f"[fetch_index_kline] 获取失败 ({index_code}): {e}")
        return {"error": f"指数行情获取失败: {e}"}
    if df is None or df.empty:
        return {"error": f"指数 K 线为空: {index_code}"}

    # JSON 安全：date 转字符串、数值转 Python 原生类型
    rows = []
    for _, r in df.iterrows():
        rows.append({
            "date": r["date"].strftime("%Y-%m-%d"),
            "open": float(r["open"]), "high": float(r["high"]),
            "low": float(r["low"]), "close": float(r["close"]),
            "volume": int(r["volume"]), "amount": int(r["amount"]),
        })
    return {
        "index_code": index_code,
        "index_name": market.INDEX_NAMES.get(index_code, index_code),
        "data_source": source,
        "count": len(rows),
        "kline": rows,
        "market_state": market.market_state(index_code),
        "volume_state": market.index_volume_state(index_code),
        "note": ("模拟数据（source=mock），仅演示能力" if source == "mock"
                 else "用户每日数据 feed"),
    }


def fetch_market_turnover(days: int = 60) -> Dict[str, Any]:
    """拉取沪深两市成交额日线 + 流动性快照（最新成交额 / 近 20 日均值 / 放量缩量）。

    Args:
        days: 回溯交易日数（1-250）
    """
    days = max(1, min(250, int(days or 60)))
    try:
        df, source = market.get_market_turnover(days=days)
    except Exception as e:
        logger.warning(f"[fetch_market_turnover] 获取失败: {e}")
        return {"error": f"两市成交额获取失败: {e}"}
    if df is None or df.empty:
        return {"error": "两市成交额数据为空"}
    rows = [{"date": r["date"].strftime("%Y-%m-%d"), "amount": float(r["amount"])}
            for _, r in df.iterrows()]
    return {
        "data_source": source,
        "count": len(rows),
        "unit": "亿元",
        "turnover": rows,
        "market_turnover_state": market.market_turnover_state(),
        "note": ("模拟数据（source=mock），仅演示能力" if source == "mock"
                 else "用户每日数据 feed"),
    }


def fetch_market_environment(index_code: str = "000688.SH", lookback: int = 20) -> Dict[str, Any]:
    """拉取市场环境统一快照：行情分档 + 两市成交额 + 指数自身量能 + 关联市场。

    Args:
        index_code: 指数代码，默认 000688.SH 科创50
        lookback: 回溯交易日数（5-60，默认 20）
    """
    lookback = max(5, min(60, int(lookback or 20)))
    try:
        env = market.market_environment(index_code=index_code, lookback=lookback)
    except Exception as e:
        logger.warning(f"[fetch_market_environment] 获取失败 ({index_code}): {e}")
        return {"error": f"市场环境获取失败: {e}"}
    return {
        "index_code": index_code,
        "index_name": market.INDEX_NAMES.get(index_code, index_code),
        "lookback": lookback,
        **env,
    }


MARKET_TOOLS = [
    FunctionDef(
        name="fetch_index_kline",
        description="拉取指数日线行情与市场状态（默认科创50 000688.SH）: 返回 OHLCV 序列、"
                    "最新收盘、近 20 日涨跌、日波动率与自身量能快照（最新成交量/近20日均量/放缩量，仅真实 feed）。"
                    "数据源为用户每日 feed 或 mock（显式标注）。"
                    "用于研判时了解市场状态与量价背景、复盘时核对指数实际走势。",
        parameters={
            "type": "object",
            "properties": {
                "index_code": {"type": "string",
                               "description": "指数代码: 000688.SH 科创50 / 000300.SH 沪深300 / 000001.SH 上证指数"},
                "days": {"type": "integer", "description": "回溯交易日数（1-250，默认 60）"},
            },
            "required": [],
        },
        callback=fetch_index_kline,
        category="data",
        timeout_sec=30.0,
        tags=["指数", "行情", "科创50", "市场状态", "量能"],
    ),
    FunctionDef(
        name="fetch_market_turnover",
        description="拉取沪深两市成交额（亿元）与流动性环境: 返回日成交额序列、最新值、"
                    "近20日均值、放量/缩量判断。数据源为用户每日 feed 或 mock（显式标注）。"
                    "用于研判时了解市场流动性背景（放量利好易放大、缩量利好易受抑）。",
        parameters={
            "type": "object",
            "properties": {
                "days": {"type": "integer", "description": "回溯交易日数（1-250，默认 60）"},
            },
            "required": [],
        },
        callback=fetch_market_turnover,
        category="data",
        timeout_sec=30.0,
        tags=["成交额", "流动性", "两市", "市场环境"],
    ),
    FunctionDef(
        name="fetch_market_environment",
        description="拉取市场环境统一快照（研判背景一站式取数）: 行情分档（单边上涨/常规/单边下跌）、"
                    "两市成交额放缩量、指数自身量能（最新成交量 vs 均量）、关联市场（纳指ETF）。"
                    "各块只读真实 feed 并诚实地标明是否缺席；mock 永不冒充量能/分档数字。",
        parameters={
            "type": "object",
            "properties": {
                "index_code": {"type": "string",
                               "description": "指数代码，默认 000688.SH 科创50"},
                "lookback": {"type": "integer", "description": "回溯交易日数（5-60，默认 20）"},
            },
            "required": [],
        },
        callback=fetch_market_environment,
        category="data",
        timeout_sec=30.0,
        tags=["市场环境", "行情分档", "成交额", "量能", "流动性"],
    ),
]