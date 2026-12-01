"""
研判闭环工具 — 新闻解读结论建档 / 行情参考 / 人工裁决

提供:
- record_news_verdict: 研判结论建档（验证窗口 + 口径 + 标的 + 到期日），非重大新闻不建档
- fetch_verdict_price_ref: 拉 K 线算涨跌幅作客观参考（唯一碰网络的工具）
- review_news_verdict: 人工裁决落盘（判对/判错/无法判定）
- get_star50_members: 科创50 映射清单与评判口径（本地资产，不碰网络）

诚实性约束:
- 行情涨跌 ≠ 判断对错，direction_match 只作参考，最终裁决权在人
- 拿不到行情就说拿不到（港股/未上市/空数据），不填 0、不猜代码
"""
import logging
from typing import Dict, Any

import pandas as pd

from financial_rag.tools.core import FunctionDef
from financial_rag.services import verdict as ledger

logger = logging.getLogger(__name__)


# ===================== 建档 =====================

def record_news_verdict(
    result: Dict[str, Any] = None,
    session_id: str = "",
    news_text: str = "",
    topic: str = "",
) -> Dict[str, Any]:
    """把新闻研判结论存入台账，供到期复盘裁决。

    Args:
        result: /api/analyze/news 的结果 dict（含 structured/assessment/entities）
        session_id: 关联的追问会话 ID（供复盘页跳回原会话）
        news_text: 新闻原文（留前 300 字摘要作证据）
        topic: 会话话题（公司名/关键词）
    """
    result = result or {}
    structured = result.get("structured") or {}
    assessment = result.get("assessment", "")
    if not structured.get("verdict") and not assessment:
        return {"error": "研判结论为空，不建档"}

    # 重大性硬门槛：只复盘大节点，小新闻不往台账里灌水
    materiality = result.get("materiality") or {}
    if materiality and not materiality.get("is_material"):
        return {
            "skipped": True,
            "reason": (f"未达重大性门槛（{materiality.get('score')} < "
                       f"{materiality.get('threshold')}），只做大节点复盘"),
        }

    try:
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
        )
    except Exception as e:
        logger.error(f"[record_news_verdict] 建档失败: {e}")
        return {"error": str(e)}

    return {
        "verdict_id": entry["id"],
        "verification": entry["verification"],
        "due_at": entry["due_at"],
        "due_is_estimate": entry["due_is_estimate"],
        "target_name": entry["target_name"],
        "market": entry["market"],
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


def fetch_verdict_price_ref(verdict_id: str = "") -> Dict[str, Any]:
    """拉取研判日至今的行情，算涨跌幅作客观参考（不等于判断对错）。

    基准价 = 研判日当天或之前最近一个交易日收盘；现价 = 最新交易日收盘。
    K 线行即交易日，故 trading_days_covered 是真实覆盖数（校正到期日的近似值）。
    """
    entry = ledger.get_entry(verdict_id)
    if not entry:
        return {"error": f"研判记录不存在: {verdict_id}"}

    ts_code = entry.get("ts_code") or ""
    market = entry.get("market") or "UNKNOWN"
    target_name = entry.get("target_name", "")

    if not ts_code:
        reason = {
            "UNLISTED": f"{target_name or '标的'}未上市，无行情可核对",
            "UNKNOWN": "未能识别标的证券代码，无行情可核对",
        }.get(market, "无明确验证标的，无法拉取行情")
        ref = _unavailable(entry, reason)
    elif market == "HK":
        ref = _unavailable(entry, "港股标的，当前行情源（Tushare 日线）不覆盖")
    else:
        ref = _fetch_a_share_ref(entry, ts_code)

    saved = ledger.save_price_ref(verdict_id, ref)
    return {"verdict_id": verdict_id, "price_ref": ref, "entry": saved or entry}


def _fetch_a_share_ref(entry: dict, ts_code: str) -> dict:
    from financial_rag.tushare_client import fetch_stock_kline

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
) -> Dict[str, Any]:
    """记录人工裁决：correct（判对）/ wrong（判错）/ inconclusive（无法判定）。

    inconclusive 不进命中率分母——不美化数字。
    """
    try:
        entry = ledger.save_review(verdict_id, human_verdict, note)
    except ValueError as e:
        return {"error": str(e)}
    except Exception as e:
        logger.error(f"[review_news_verdict] 裁决失败: {e}")
        return {"error": str(e)}
    if not entry:
        return {"error": f"研判记录不存在: {verdict_id}"}
    return {"verdict_id": verdict_id, "entry": entry}


# ===================== 科创50 映射清单 =====================

def get_star50_members(industry: str = "") -> Dict[str, Any]:
    """返回科创50 成分股清单与评判口径（本地资产，不依赖指数接口）。

    Args:
        industry: 可选行业过滤（半导体/光伏/创新药 等）

    诚实口径：清单非官方最新、权重等权近似，meta 原样返回不美化。
    """
    from financial_rag.services import judgment

    star = judgment.load_star50()
    members = star["members"]
    if industry:
        members = [m for m in members if industry in (m.get("industry") or "")]
    return {
        "meta": star["meta"],
        "count": len(members),
        "members": members,
        "industry_keywords": star["industry_keywords"],
        "weight_pct": star["weight_pct"],
        "materiality_threshold": judgment.MATERIALITY_THRESHOLD,
        "magnitude_cap": judgment.MAGNITUDE_CAP,
        "weights": {"kb": judgment.W_KB, "self": judgment.W_SELF,
                    "rule_in_self": judgment.W_RULE_IN_SELF},
    }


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
        description="拉取研判日至今的股价涨跌幅作为客观参考: 锚定研判日收盘价、"
                    "计算区间涨跌与真实覆盖交易日数。行情只作证据，对错由人裁决。",
        parameters={
            "type": "object",
            "properties": {
                "verdict_id": {"type": "string", "description": "台账记录 ID"},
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
        description="记录人工裁决结果: correct(判对) / wrong(判错) / inconclusive(无法判定)，"
                    "并计入命中率统计（无法判定不进分母）。",
        parameters={
            "type": "object",
            "properties": {
                "verdict_id": {"type": "string", "description": "台账记录 ID"},
                "human_verdict": {"type": "string", "enum": ["correct", "wrong", "inconclusive"],
                                  "description": "裁决结论"},
                "note": {"type": "string", "description": "裁决备注（可选）"},
            },
            "required": ["verdict_id", "human_verdict"],
        },
        callback=review_news_verdict,
        category="analysis",
        timeout_sec=15.0,
        tags=["研判", "复盘", "裁决", "闭环"],
    ),
    FunctionDef(
        name="get_star50_members",
        description="查科创50 成分股映射清单与评判口径: 成分股名/代码/行业、等权近似权重、"
                    "重大性门槛与 KB/自研各 50% 的融合权重。清单为本地近似资产，非官方最新。",
        parameters={
            "type": "object",
            "properties": {
                "industry": {"type": "string", "description": "行业过滤（可选，如 半导体/光伏）"},
            },
        },
        callback=get_star50_members,
        category="analysis",
        timeout_sec=10.0,
        tags=["科创50", "映射", "成分股", "评判口径"],
    ),
]