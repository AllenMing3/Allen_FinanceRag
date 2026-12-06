"""
报告工具 — 供 Agent 调用的报告生成与渲染能力

提供:
- synthesize_report: LLM 驱动的新闻综合分析报告生成
- render_analysis_markdown: 结构化分析结果 → Markdown（纯函数，无 LLM）
- build_fallback_report: 报告生成异常时的基础报告兑底（纯展示格式化）
"""
import json
import logging
from typing import Dict, Any, List, Optional

from financial_rag.tools.core import FunctionDef
from financial_rag.llm.caller import LLMCaller

logger = logging.getLogger(__name__)


# LLM 注入引用
_report_llm_ref = {"llm": None}


def inject_report_llm(llm):
    """注入 LLM 实例供报告工具使用"""
    _report_llm_ref["llm"] = llm


def synthesize_report(
    query: str = "",
    sources: List = None,
    metrics: Dict = None,
    entities: List = None,
) -> Dict:
    """使用 LLM 综合分析源数据，生成结构化新闻报告。

    无 LLM 时返回纯数据基础报告。

    Args:
        query: 用户查询
        sources: 源数据列表 [{"id": 1, "text": "...", "title": "...", "source": "...", "date": "..."}, ...]
        metrics: 抽取的财务指标
        entities: 抽取的实体列表
    """
    sources = sources or []
    metrics = metrics or {}
    entities = entities or []

    logger.info(f"[synthesize_report] 入口: query={query!r}, sources={len(sources)}, "
                f"metrics_keys={list(metrics.keys()) if isinstance(metrics, dict) else type(metrics).__name__}, "
                f"entities_type={type(entities).__name__}, entities_len={len(entities)}")

    # 归一化 entities: extract_entities 返回 dict，function-calling 可能返回 list
    if isinstance(entities, dict):
        logger.info(f"[synthesize_report] entities 归一化: dict→list ({len(entities)} keys)")
        entities = [{"type": k, "data": v} for k, v in entities.items() if not str(k).startswith("_")]

    llm = _report_llm_ref["llm"]

    if not sources and not metrics:
        return {"error": "无可用数据生成报告", "report": {}, "method": "none"}

    if llm is None:
        return _fallback_report(query, sources, metrics, entities)

    from financial_rag.prompts import NEWS_SYNTHESIS_SYSTEM, NEWS_SYNTHESIS_PROMPT

    # 格式化 sources
    source_block = _format_sources(sources)
    metrics_str = json.dumps(metrics, ensure_ascii=False, indent=2) if metrics else "无"
    entities_str = json.dumps(
        [{"type": e.get("type", ""), "data": e.get("data", {})} for e in entities[:10]],
        ensure_ascii=False, indent=2,
    ) if entities else "无"

    prompt = NEWS_SYNTHESIS_PROMPT.format(
        query=query or "综合新闻分析",
        sources=source_block,
        metrics=metrics_str,
        entities=entities_str,
    )

    try:
        caller = LLMCaller(llm)
        report_json = caller.call_json(
            prompt,
            system=NEWS_SYNTHESIS_SYSTEM,
            max_tokens=4096,
            temperature=0.1,
        )
        # 防御: call_json 可能返回 str/list，统一为 dict
        if not isinstance(report_json, dict):
            logger.warning(f"[synthesize_report] call_json 返回 {type(report_json).__name__}，兜底")
            report_json = None
        if not report_json:
            # JSON 解析失败，用纯文本内容兜底
            response = caller.call(
                prompt,
                system=NEWS_SYNTHESIS_SYSTEM,
                max_tokens=4096,
                temperature=0.1,
            )
            report_json = {"summary": response.content.strip(), "key_findings": [], "title": query}
    
        # 幻觉检查已移至 Pipeline Phase 5 (ScoringAgent)，此处不再重复 precheck
        return {
            "report": report_json,
            "hallucination_check": {},
            "method": "llm",
        }
    except Exception as e:
        logger.warning(f"LLM 报告生成失败: {e}")
        return _fallback_report(query, sources, metrics, entities)


def _format_sources(sources: List[Dict]) -> str:
    """格式化 sources 为 LLM prompt 文本"""
    parts = []
    for s in sources:
        if not isinstance(s, dict):
            continue
        header = f"[{s.get('id', '?')}] {s.get('title', '')}"
        if s.get("date"):
            header += f" ({s['date']})"
        if s.get("source"):
            header += f" — 来源: {s['source']}"
        text = s.get("text", "")[:800]
        parts.append(f"{header}\n{text}")
    result = "\n\n".join(parts)
    if len(result) > 12000:
        result = result[:12000] + "\n... (更多来源已截断)"
    return result


def _fallback_report(query, sources, metrics, entities) -> Dict:
    """无 LLM 时的基础报告"""
    findings = []
    for s in sources[:5]:
        findings.append({
            "finding": s.get("title", "")[:100],
            "importance": "medium",
            "source_refs": [s.get("id", 0)],
        })

    companies = []
    for e in entities:
        if isinstance(e, dict) and e.get("type") == "company":
            data = e.get("data", {})
            if isinstance(data, dict):
                name = data.get("name", "")
                if name:
                    companies.append(name)
            elif isinstance(data, list):
                for item in data:
                    if isinstance(item, dict) and item.get("name"):
                        companies.append(item["name"])

    return {
        "report": {
            "title": query or "新闻分析报告",
            "key_findings": findings,
            "trend_analysis": f"共收集 {len(sources)} 条相关新闻 (无 LLM)",
            "sentiment": {"overall": "neutral", "reasoning": "需要 LLM"},
            "affected_sectors": [],
            "affected_companies": companies[:5],
            "contradictions": [],
            "summary": f"基于 {len(sources)} 条新闻源的基础分析。",
        },
        "hallucination_check": {},
        "method": "fallback",
    }


SYNTHESIZE_REPORT_TOOL = FunctionDef(
    name="synthesize_report",
    description="使用 LLM 综合分析源数据，生成结构化新闻报告（含关键发现、趋势分析、情绪判断）。",
    parameters={
        "type": "object",
        "properties": {
            "query": {"type": "string", "description": "用户查询", "default": ""},
            "sources": {"type": "array", "description": "源数据列表"},
            "metrics": {"type": "object", "description": "抽取的财务指标"},
            "entities": {"type": "object", "description": "抽取的实体（字典，键为实体类别，值为实体列表）"},
        },
        "required": [],
    },
    callback=synthesize_report,
    category="analysis",
    tags=["报告", "LLM", "综合分析", "新闻"],
)


# ===================== 分析结果 Markdown 渲染（从 AnalysisAgent 迁入） =====================


def render_analysis_markdown(
    kind: str = "news",
    structured: Dict = None,
    analysis_text: str = "",
    report: Dict = None,
    sources: List = None,
    event_data: Dict = None,
) -> str:
    """将结构化分析结果渲染为 Markdown（纯函数，无 LLM）。

    Args:
        kind: 渲染类型 — news / topic / report / event
        structured: 深度分析结构化输出（news / topic）
        analysis_text: 综合分析正文（news / topic）
        report: synthesize_report 的报告 JSON（report）
        sources: 来源列表（report）
        event_data: 事件影响分析结果（event）
    """
    structured = structured or {}
    if kind == "news":
        return _render_structured_news(structured, analysis_text)
    if kind == "topic":
        return _render_structured_topic(structured, analysis_text)
    if kind == "report":
        return _render_report_markdown(report or {}, sources or [])
    if kind == "event":
        return _format_event_answer(event_data or {})
    logger.warning(f"[render_analysis_markdown] 未知 kind: {kind!r}，回落原文")
    return analysis_text


def build_fallback_report(query: str, sources: List[Dict]) -> Dict:
    """报告生成异常时的基础报告兑底（纯展示格式化，供 Agent 异常路径复用）。"""
    findings = [{"finding": s["title"][:100], "importance": "medium",
                  "source_refs": [s["id"]]} for s in sources[:5]]
    return {
        "title": query or "新闻分析报告",
        "key_findings": findings,
        "trend_analysis": f"共收集 {len(sources)} 条相关新闻",
        "sentiment": {"overall": "neutral", "reasoning": "需要 LLM"},
        "summary": f"基于 {len(sources)} 条新闻源的基础分析。",
    }


def _render_report_markdown(report: Dict, sources: List[Dict]) -> str:
    """将报告 JSON 渲染为带引用的 Markdown"""
    lines = []
    title = report.get("title", "新闻分析报告")
    lines.append(f"# {title}\n")

    findings = report.get("key_findings", [])
    if findings:
        lines.append("## 关键发现\n")
        for f in findings:
            importance = f.get("importance", "medium")
            icon = {"high": "🔴", "medium": "🟡", "low": "🟢"}.get(importance, "🟡")
            refs = f.get("source_refs", [])
            ref_str = " ".join(f"[{r}]" for r in refs) if refs else ""
            lines.append(f"- {icon} {f.get('finding', '')} {ref_str}")
        lines.append("")

    trend = report.get("trend_analysis", "")
    if trend:
        lines.append("## 趋势分析\n")
        lines.append(trend + "\n")

    sentiment = report.get("sentiment", {})
    if sentiment:
        overall = sentiment.get("overall", "neutral")
        label = {"positive": "📈 正面", "negative": "📉 负面",
                 "neutral": "➡️ 中性", "mixed": "↕️ 混合"}.get(overall, "❓ 未知")
        lines.append("## 市场情绪\n")
        lines.append(f"**整体情绪: {label}**\n")
        if sentiment.get("reasoning"):
            lines.append(sentiment["reasoning"] + "\n")

    summary = report.get("summary", "")
    if summary:
        lines.append("## 总结\n")
        lines.append(summary + "\n")

    if sources:
        lines.append("---\n")
        lines.append("## 来源\n")
        for s in sources:
            date_str = f" ({s['date']})" if s.get("date") else ""
            source_str = f" — {s['source']}" if s.get("source") else ""
            lines.append(f"[{s['id']}] {s['title'][:80]}{date_str}{source_str}")

    return "\n".join(lines)


def _render_structured_news(structured: Dict, analysis_text: str) -> str:
    """将深度新闻分析结构化数据渲染为 Markdown"""
    lines = []
    verdict = structured.get("verdict", "N/A")
    v_icon = {"bullish": "📈", "bearish": "📉", "neutral": "➡️"}.get(verdict, "❓")
    # 置信度不写进报告（2026-12 用户拍板隐藏：重大新闻 KB 无佐证 → 结构性偏低，误导）
    # 后端仍计算 confidence 并写入台账，只是不向用户展示
    lines.append(f"## 综合研判: {v_icon} {verdict}\n")

    # 科创50 温度：只对通过重大性门槛的新闻给幅度，未达门槛明说不做预测
    star50 = structured.get("star50_impact") or {}
    if star50.get("magnitude_pct"):
        lo, hi = star50["magnitude_pct"]
        move = {"bullish": "涨", "bearish": "跌"}.get(star50.get("direction"), "波动")
        unit = "自然日" if star50.get("horizon_type") == "calendar" else "交易日"
        # 中性给对称区间（±），不写成「波动 0.24%~0.24%」这种假精确
        band = (f"{lo:+.2f}% ~ {hi:+.2f}%" if move == "波动"
                else f"{abs(lo):.2f}% ~ {abs(hi):.2f}%")
        lines.append("### 科创50 影响温度\n")
        lines.append(f"- **{star50.get('index_name', '科创50')}**: 预期{move} {band}"
                     f"（{star50.get('horizon_days') or '?'} {unit}内）")
        if star50.get("transmission"):
            lines.append(f"- 传导: {star50['transmission']}")
        if star50.get("degraded"):
            lines.append("- ⚠️ LLM 未给出可用幅度，仅用规则侧估算（降级）")
        lines.append(f"- 口径: {star50.get('magnitude_basis', '')}\n")
    elif structured.get("event_type"):
        lines.append("### 科创50 影响温度\n")
        lines.append("- 未达重大性门槛，不做指数幅度预测（只给方向与简析）\n")

    # 下一个重要节点：判断完成后明确告知该盯什么、多久之后盯
    node = structured.get("next_node") or {}
    if node.get("in_days"):
        n_unit = "自然日" if node.get("horizon_type") == "calendar" else "交易日"
        lines.append("### 下一个重要节点\n")
        lines.append(f"- **{node['in_days']} {n_unit}后**: {node.get('event') or '待补充'}")
        if node.get("criteria"):
            lines.append(f"- 届时看: {node['criteria']}")
        if node.get("source") == "fallback":
            lines.append("- （系统兑底节点：沿用验证窗口，未给出更值得盯的事件）")
        lines.append("")

    # 多维影响
    impact = structured.get("impact", {})
    if impact:
        lines.append("### 多维影响\n")
        for dim in ["industry", "company", "tech", "market"]:
            d = impact.get(dim, {})
            if d:
                dir_label = {"bullish": "📈 利好", "bearish": "📉 利空", "neutral": "➡️ 中性"}.get(d.get("direction", ""), "❓")
                dim_cn = {"industry": "行业", "company": "公司", "tech": "技术", "market": "市场"}.get(dim, dim)
                lines.append(f"- **{dim_cn}**: {dir_label} — {d.get('summary', '')}")
        lines.append("")

    # 关键信号
    signals = structured.get("key_signals", [])
    if signals:
        lines.append("### 关键信号\n")
        for s in signals:
            sev = s.get("severity", 3)
            bar = "■" * sev + "□" * (5 - sev)
            sig_type = {"positive": "✅", "negative": "⚠️", "neutral": "ℹ️"}.get(s.get("type", ""), "•")
            lines.append(f"- {sig_type} [{bar}] {s.get('signal', '')}")
        lines.append("")

    # 综合分析
    if analysis_text:
        lines.append("### 综合分析\n")
        lines.append(analysis_text + "\n")

    # 风险 + 后续关注
    risks = structured.get("risks", [])
    watch = structured.get("watch_next", [])
    if risks:
        lines.append("### 风险提示\n")
        for r in risks:
            lines.append(f"- ⚠️ {r}")
        lines.append("")
    if watch:
        lines.append("### 后续关注\n")
        for w in watch:
            lines.append(f"- 👀 {w}")
        lines.append("")

    return "\n".join(lines)


def _render_structured_topic(structured: Dict, analysis_text: str) -> str:
    """将深度话题调研结构化数据渲染为 Markdown"""
    lines = []
    verdict = structured.get("verdict", "N/A")
    trend = structured.get("sentiment_trend", "unknown")
    trend_icon = {"improving": "📈", "deteriorating": "📉", "stable": "➡️", "mixed": "↕️"}.get(trend, "❓")
    lines.append(f"## 话题调研: {verdict} (情绪趋势: {trend_icon} {trend})\n")

    # 子话题
    subs = structured.get("sub_topics", [])
    if subs:
        lines.append("### 子话题聚类\n")
        for s in subs:
            sent = {"positive": "🟢", "negative": "🔴", "neutral": "🟡"}.get(s.get("sentiment", ""), "⚪")
            lines.append(f"- {sent} **{s.get('name', '')}**: {s.get('summary', '')}")
        lines.append("")

    # 关键参与者
    players = structured.get("key_players", [])
    if players:
        lines.append("### 关键参与者\n")
        lines.append("| 名称 | 角色 | 提及次数 |")
        lines.append("|------|------|---------|")
        for p in players:
            lines.append(f"| {p.get('name', '')} | {p.get('role', '')} | {p.get('mentions', 0)} |")
        lines.append("")

    # 综合分析
    if analysis_text:
        lines.append("### 综合分析\n")
        lines.append(analysis_text + "\n")

    # 投资启示
    implication = structured.get("investment_implication", "")
    if implication:
        lines.append("### 投资启示\n")
        lines.append(implication + "\n")

    # 反向信号
    contra = structured.get("contrarian_signals", [])
    if contra:
        lines.append("### 反向信号\n")
        for c in contra:
            lines.append(f"- 🔍 {c}")
        lines.append("")

    # 风险
    risks = structured.get("risks", [])
    if risks:
        lines.append("### 风险提示\n")
        for r in risks:
            lines.append(f"- ⚠️ {r}")
        lines.append("")

    return "\n".join(lines)


def _format_event_answer(data: Dict) -> str:
    """事件影响分析格式化"""
    lines = []
    date = data.get("date", "未知日期")
    stock = data.get("stock_name", "") or data.get("stock_code", "")
    assessment = data.get("assessment", {})

    lines.append(f"## 事件影响分析: {date}")
    if stock:
        lines.append(f"标的: {stock}")
    lines.append("")

    events = data.get("events", [])
    lines.append(f"### 当日事件 ({len(events)} 条)")
    for i, e in enumerate(events[:5], 1):
        lines.append(f"{i}. {e.get('title', '')[:60]}")
    lines.append("")

    lines.append("### 综合判断")
    overall = assessment.get("overall_label", "未知")
    overall_factor = assessment.get("overall_factor", 0)
    lines.append(f"**{overall}** (综合影响力: {overall_factor}/10)")
    if assessment.get("summary"):
        lines.append(f"> {assessment['summary']}")
    lines.append("\n*以上分析仅供参考，不构成投资建议。*")

    return "\n".join(lines)


RENDER_ANALYSIS_MARKDOWN_TOOL = FunctionDef(
    name="render_analysis_markdown",
    description="将结构化分析结果渲染为 Markdown。kind: news(新闻研判) / topic(话题调研) / report(综合报告) / event(事件影响)。",
    parameters={
        "type": "object",
        "properties": {
            "kind": {"type": "string", "description": "渲染类型: news / topic / report / event", "default": "news"},
            "structured": {"type": "object", "description": "深度分析结构化输出（news / topic）"},
            "analysis_text": {"type": "string", "description": "综合分析正文", "default": ""},
            "report": {"type": "object", "description": "synthesize_report 的报告 JSON（report）"},
            "sources": {"type": "array", "description": "来源列表（report）"},
            "event_data": {"type": "object", "description": "事件影响分析结果（event）"},
        },
        "required": ["kind"],
    },
    callback=render_analysis_markdown,
    category="analysis",
    tags=["渲染", "Markdown", "报告"],
)

REPORT_TOOLS = [SYNTHESIZE_REPORT_TOOL, RENDER_ANALYSIS_MARKDOWN_TOOL]
