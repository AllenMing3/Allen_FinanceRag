"""
Financial RAG — Assessment Fallback

LLM 不可用/输出降级时的解析与规则兜底（从 services/analysis.py 拆出）。
诚实降级原则：只填真实解析出的字段，不伪造 impact 四维/severity/套话。

Functions:
    _parse_verdict            — free-text 提取 bullish/bearish/neutral
    _parse_verdict_grade      — free-text 提取强度分层 major/moderate/minor
    _extract_confidence       — free-text 提取置信度
    _text_to_structured_news  — 新闻 free-text → 结构化（降级解析器）
    _text_to_structured_topic — 话题 free-text → 结构化（降级解析器）
    _heuristic_assessment     — 无 LLM 时的规则研判
    _truncate_for_prompt      — 注入 LLM 的文本截断（显式标记）
"""
import re
import logging

from financial_rag.services.analysis_contract import _default_verification

logger = logging.getLogger(__name__)

# 模块级预编译正则 — 情绪关键词一次扫描替代多次 `kw in text`
_POSITIVE_KW = ["增长", "突破", "融资", "发布", "升级", "创新高", "超预期", "回暖", "获批", "盈利"]
_NEGATIVE_KW = ["下降", "亏损", "裁员", "下滑", "风险", "制裁", "暴跌", "违规", "退市", "预警"]
_POSITIVE_RE = re.compile("|".join(re.escape(k) for k in _POSITIVE_KW))
_NEGATIVE_RE = re.compile("|".join(re.escape(k) for k in _NEGATIVE_KW))

_PROMPT_TEXT_LIMIT = 6000  # 2026-12 模型升级（qwen3.8-flash）后放宽：3000→6000
_TRUNCATION_MARKER = (
    f"\n\n[注：原文超过{_PROMPT_TEXT_LIMIT}字已截断，以上为前{_PROMPT_TEXT_LIMIT}字；"
    "结论仅基于可见部分，信息不足时请降低置信度]"
)

# 强度分层标签：与降级 prompt 【判断】七选一对齐（中性无强度）
_GRADE_LABEL_RE = re.compile(r"(重大|温和|轻微)(?:利好|利空)")
_GRADE_LABEL_MAP = {"重大": "major", "温和": "moderate", "轻微": "minor"}


def _truncate_for_prompt(text: str) -> str:
    """注入 LLM 的文本截断：超限时追加显式标记，不再静默硬切。"""
    if len(text) <= _PROMPT_TEXT_LIMIT:
        return text
    return text[:_PROMPT_TEXT_LIMIT] + _TRUNCATION_MARKER


def _parse_verdict(text: str) -> str:
    """Extract bullish/bearish/neutral from LLM response text.

    Handles: 利好, 偏利好, 轻微利好, 利空, 偏利空, 看多, 看空, etc.
    Uses last-mentioned keyword for more accurate parsing in mixed-sentiment text.
    """
    bullish_keywords = ["利好", "看多", "偏多", "积极", "乐观"]
    bearish_keywords = ["利空", "看空", "偏空", "消极", "悲观"]

    # Find last occurrence of each type — final verdict usually appears last
    last_bull_pos = -1
    last_bear_pos = -1
    for kw in bullish_keywords:
        pos = text.rfind(kw)
        if pos > last_bull_pos:
            last_bull_pos = pos
    for kw in bearish_keywords:
        pos = text.rfind(kw)
        if pos > last_bear_pos:
            last_bear_pos = pos

    if last_bear_pos > last_bull_pos and last_bear_pos >= 0:
        return "bearish"
    elif last_bull_pos > last_bear_pos and last_bull_pos >= 0:
        return "bullish"
    return "neutral"


def _parse_verdict_grade(text: str) -> str:
    """Extract major/moderate/minor from free-text（七选一标签）.

    取最后一次出现的「重大/温和/轻微 + 利好/利空」组合（与 _parse_verdict 同口径）；
    解析不出返回空串，诚实降级不伪造强度。
    """
    matches = _GRADE_LABEL_RE.findall(text)
    return _GRADE_LABEL_MAP.get(matches[-1], "") if matches else ""


def _extract_confidence(text: str) -> str:
    """Extract confidence level from LLM response."""
    # Support both half-width colon (:), full-width colon (：), and bracket (】)
    if any(p in text for p in ["置信度】高", "置信度: 高", "置信度：高", "高置信"]):
        return "high"
    elif any(p in text for p in ["置信度】低", "置信度: 低", "置信度：低", "低置信"]):
        return "low"
    elif any(p in text for p in ["置信度】中", "置信度: 中", "置信度：中", "中置信"]):
        return "medium"
    return ""


def _text_to_structured_news(text: str, verdict: str, confidence: str, grade: str = "") -> dict:
    """Convert free-text LLM response to structured dict (fallback parser).

    诚实降级：只填真实解析出的字段，不伪造 impact 四维/severity/套话；
    degraded=True 供前端提示结构化不完整。
    """
    import re as _re
    # Extract key signals section（severity/type 未解析出就不填，不造假值）
    signals = []
    sig_match = _re.search(r'【关键信号】(.*?)(?=【|$)', text, _re.DOTALL)
    if sig_match:
        for line in sig_match.group(1).strip().split('\n'):
            line = line.strip().lstrip('-•·')
            if line.strip():
                signals.append({"signal": line.strip()[:80], "type": "neutral"})

    # Extract risks（无则空数组，不填套话）
    risks = []
    risk_match = _re.search(r'【风险提示】(.*?)(?=【|$)', text, _re.DOTALL)
    if risk_match:
        for line in risk_match.group(1).strip().split('\n'):
            line = line.strip().lstrip('-•·')
            if line.strip():
                risks.append(line.strip()[:80])

    # Extract analysis section
    analysis_match = _re.search(r'【(?:综合分析|影响分析)】(.*?)(?=【|$)', text, _re.DOTALL)
    analysis_text = analysis_match.group(1).strip() if analysis_match else text

    return {
        "verdict": verdict,
        "confidence": confidence,
        "degraded": True,
        "key_signals": signals[:4],
        "analysis": analysis_text,
        "risks": risks[:2],
        # 降级路径不解析验证窗口，只给诚实默认（criteria 空，不编造）
        "verification": _default_verification(),
        # 强度分层：解析出才填，不伪造
        **({"verdict_grade": grade} if grade else {}),
    }


def _text_to_structured_topic(text: str, verdict: str, confidence: str, items: list, grade: str = "") -> dict:
    """Convert free-text LLM response to structured dict (fallback parser)."""
    import re as _re

    # Extract key events（sentiment 未解析出就不填，不造假值）
    events = []
    event_match = _re.search(r'【行业动态】(.*?)(?=【|$)', text, _re.DOTALL)
    if event_match:
        for line in event_match.group(1).strip().split('\n'):
            line = line.strip().lstrip('-•·')
            if line.strip():
                events.append({"name": line.strip()[:50], "summary": line.strip()[:80]})

    # Extract risks（无则空数组，不填套话）
    risks = []
    risk_match = _re.search(r'【风险提示】(.*?)(?=【|$)', text, _re.DOTALL)
    if risk_match:
        for line in risk_match.group(1).strip().split('\n'):
            line = line.strip().lstrip('-•·')
            if line.strip():
                risks.append(line.strip()[:80])

    # Extract investment implication（无则空，不填误导文案）
    invest_match = _re.search(r'【投资启示】(.*?)(?=【|$)', text, _re.DOTALL)
    investment = invest_match.group(1).strip() if invest_match else ""

    # Extract analysis
    analysis_match = _re.search(r'【综合分析】(.*?)(?=【|$)', text, _re.DOTALL)
    analysis_text = analysis_match.group(1).strip() if analysis_match else text

    return {
        "verdict": verdict,
        "confidence": confidence,
        "degraded": True,
        "sub_topics": events[:4],
        "key_players": [],
        "sentiment_trend": "mixed",
        "contrarian_signals": [],
        "analysis": analysis_text,
        "investment_implication": investment,
        "risks": risks[:2],
        **({"verdict_grade": grade} if grade else {}),
    }


def _heuristic_assessment(text: str, doc_type: str, metrics: dict, entities: dict) -> tuple:
    """Rule-based fallback when LLM is unavailable — returns structured dict."""
    # 用预编译正则一次扫描替代 20 次 `kw in text`
    pos_hits = len(_POSITIVE_RE.findall(text))
    neg_hits = len(_NEGATIVE_RE.findall(text))

    lines = [f"文档类型: {doc_type}"]
    companies_list = []
    if metrics:
        lines.append(f"抽取指标: {', '.join(metrics.keys())}")
    if entities:
        companies = entities.get("companies", [])
        if companies and isinstance(companies, list):
            if isinstance(companies[0], dict):
                companies_list = [c.get("name", "") for c in companies[:5]]
            else:
                companies_list = [str(c) for c in companies[:5]]
            lines.append(f"涉及公司: {', '.join(companies_list)}")

    signal_list = []
    for k, v in metrics.items():
        if isinstance(v, dict):
            yoy = v.get("yoy_growth")
            if yoy and isinstance(yoy, (int, float)):
                if yoy > 20:
                    pos_hits += 1
                    signal_list.append({"signal": f"{k}同比增长{yoy}%", "severity": 3, "type": "positive"})
                elif yoy < -20:
                    neg_hits += 1
                    signal_list.append({"signal": f"{k}同比下降{abs(yoy)}%", "severity": 3, "type": "negative"})

    score = pos_hits - neg_hits
    if score > 1:
        assessment = "bullish"
    elif score < -1:
        assessment = "bearish"
    else:
        assessment = "neutral"

    # 强度分层（规则路径）：信号强度分档，neutral 不填（诚实降级）
    grade = ""
    if assessment != "neutral":
        if abs(score) >= 4 or any(s.get("severity", 0) >= 4 for s in signal_list):
            grade = "major"
        elif abs(score) >= 2:
            grade = "moderate"
        else:
            grade = "minor"

    if not signal_list:
        if assessment == "bullish":
            signal_list.append({"signal": "整体指标偏向积极", "severity": 2, "type": "positive"})
        elif assessment == "bearish":
            signal_list.append({"signal": "整体指标偏向消极", "severity": 2, "type": "negative"})
        else:
            signal_list.append({"signal": "指标信号不明确，需更多信息", "severity": 1, "type": "neutral"})

    impact = {
        "industry": {"direction": assessment, "summary": "需 LLM 深度分析"},
        "company": {"direction": assessment, "summary": ", ".join(companies_list[:2]) or "未知"},
        "tech": {"direction": "neutral", "summary": "需 LLM 深度分析"},
        "market": {"direction": assessment, "summary": "需 LLM 深度分析"},
    }

    structured = {
        "verdict": assessment,
        "confidence": "low",
        "impact": impact,
        "key_signals": signal_list,
        "analysis": "\n".join(lines) + f"\n\n基础研判: {'利好' if assessment == 'bullish' else '利空' if assessment == 'bearish' else '中性'}\n(注: 无 LLM 时仅提供规则分析，配置 API Key 可获得多维深度分析)",
        "risks": ["无 LLM 时分析深度有限"],
        # 规则路径无真实观察点，不填套话（避免被提升为 next_node 节点事件）
        "verification": _default_verification(),
        **({"verdict_grade": grade} if grade else {}),
    }
    return assessment, structured