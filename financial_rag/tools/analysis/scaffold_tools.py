"""
脚手架工具 — 供 ScaffoldAgent 调用的确定性脚手架审计 + 防幻觉校验

AI 主导判断，脚手架负责程序化体检（零 LLM、零词表）:
- audit_analysis_scaffold: 契约终态复核 / 证据逐字覆盖 / 跨字段一致性 / 诚实降级标记
- check_hallucination: 防幻觉校验（ReliabilityService L1-L4 统一入口）

旧流程分工具（evaluate_pipeline_quality / generate_score_report）已退役（2026-12）：
流程分不反映 AI 判断质量，确定性事实由脚手架审计直接覆盖。
"""
import copy
import logging
from typing import Dict, Any, List

from financial_rag.tools.core import FunctionDef

logger = logging.getLogger(__name__)


# ===================== 工具实现 =====================


def check_hallucination(output_text: str, source_items: List = None, mode: str = "rag") -> Dict:
    """对最终输出进行防幻觉校验。

    检查维度:
    - 数值引用是否有来源支撑
    - 关键声明是否与源数据一致
    - 是否存在无源数据的具体数字

    Args:
        output_text: 最终生成的文本
        source_items: 源数据列表 [{"text": "...", ...}, ...]
        mode: Guard 模式 — "rag" 期望 [N] 引用 + # Markdown；"analysis" 期望 【关键信号】等括号段落
    """
    from financial_rag.guard.service import ReliabilityService

    result = ReliabilityService().check(output_text, source_items, mode=mode)

    return {
        "overall_score": result.get("overall_score", 1.0),
        "risk": result.get("risk", "low"),
        # passed 必须透出：丢失会让序列化默认 False，高分也显示"未通过"（与及格线解释矛盾）
        "passed": result.get("passed", False),
        "checks": result.get("checks", {}),
        "report": result.get("report", ""),
        "unverified": result.get("unverified", []),
        "skipped": result.get("skipped", False),
        "skip_reason": result.get("skip_reason", ""),
    }


def audit_analysis_scaffold(
    structured: Dict = None,
    assessment_stats: Dict = None,
    source_text: str = "",
    analysis_path: str = "",
    materiality: Dict = None,
) -> Dict:
    """对深度分析终态输出做确定性脚手架审计（零 LLM / 零词表 / 不改写真实数据）。

    四项检查:
    1. 契约终态复核: 对融合后的终态 structured 深拷贝后重跑 _validate_assessment，
       与 LLM 评估阶段已记录的 validation_warnings 去重合并。
    2. 证据逐字覆盖: 统计 key_signals / materiality_view / next_node 的 evidence 字段。
    3. 诚实降级标记: analysis_path / decision / 截断 / degraded 等显式降级信号。
    4. 跨字段一致性: 重大性与幅度是否成对等。

    Args:
        structured: 终态结构化输出（analyze_news_deep 的 structured）
        assessment_stats: LLM 评估统计（validation_warnings / repaired / truncated / path）
        source_text: 原始新闻文本（契约逐字核验基准）
        analysis_path: 生成路径（llm_json / llm_freetext / llm_failed / rule）
        materiality: 重大性判定（顶层 materiality；缺省读 structured.materiality）

    Returns:
        {"status": "ok"|"warn"|"degraded", "findings": [{code,severity,field,message,source}],
         "counts": {high,medium,low,total}, "checks": {contract,evidence,degradation}, "summary": str}
    """
    structured = structured if isinstance(structured, dict) else {}
    stats = assessment_stats if isinstance(assessment_stats, dict) else {}
    source_text = source_text or ""
    path = analysis_path or stats.get("path", "") or ""
    if isinstance(materiality, dict):
        mat = materiality
    else:
        mat = structured.get("materiality") if isinstance(structured.get("materiality"), dict) else {}

    findings: List[Dict[str, Any]] = []

    def add(code: str, severity: str, message: str, field: str = "", source: str = "scaffold") -> None:
        findings.append({
            "code": code, "severity": severity, "field": field,
            "message": message, "source": source,
        })

    llm_warnings = [str(w) for w in (stats.get("validation_warnings") or []) if w]
    repair_warnings = [str(w) for w in (stats.get("repair_warnings") or []) if w]
    repaired = bool(stats.get("repaired"))
    attempts = stats.get("attempts", 0) or 0

    # ---- 1. 契约终态复核（deepcopy 避免改写真实数据）----
    final_hard_errors: List[str] = []
    final_new_warnings: List[str] = []
    if not structured:
        add("empty_structured", "high", "结构化输出为空，脚手架无法体检", field="structured")
    else:
        try:
            from financial_rag.judge.analysis_contract import _validate_assessment
            hard, warns = _validate_assessment(copy.deepcopy(structured), source_text, kind="news")
            final_hard_errors = [str(e) for e in (hard or [])]
            seen = set(llm_warnings)
            final_new_warnings = [str(w) for w in (warns or []) if str(w) not in seen]
        except Exception as e:
            logger.warning(f"[audit_analysis_scaffold] 终态契约复核异常，本次跳过: {e}")
            add("contract_audit_error", "low", f"终态契约复核异常（已跳过）: {e}", field="structured")

    for err in final_hard_errors:
        add("contract_hard_error", "high", err, field="verdict/confidence", source="final_contract")
    for w in llm_warnings:
        add("llm_validation_warning", "medium", w, field="contract", source="llm_assessment")
    for w in final_new_warnings:
        add("contract_warning", "medium", w, field="contract", source="final_contract")

    # ---- 2. 证据逐字覆盖 ----
    signals = structured.get("key_signals")
    signals = signals if isinstance(signals, list) else []
    sig_dicts = [s for s in signals if isinstance(s, dict)]
    sig_with_ev = sum(1 for s in sig_dicts if (s.get("evidence") or "").strip())
    mv = structured.get("materiality_view") if isinstance(structured.get("materiality_view"), dict) else {}
    mat_terms = len([t for t in (mv.get("key_terms") or []) if isinstance(t, dict)])
    mat_numbers = len([t for t in (mv.get("key_numbers") or []) if isinstance(t, dict)])
    next_node = structured.get("next_node") if isinstance(structured.get("next_node"), dict) else {}
    next_ev = bool((next_node.get("evidence") or "").strip())
    # prompt 允许找不到原文依据时 evidence 留空 → 仅低级别提示，不误报为错误
    if sig_dicts and sig_with_ev == 0:
        add("no_verbatim_evidence", "low",
            f"key_signals 共 {len(sig_dicts)} 条均未附原文逐字 evidence（无依据时允许留空，仅提示）",
            field="key_signals")

    # ---- 3. 诚实降级标记 ----
    if path == "llm_freetext":
        add("path_llm_freetext", "medium", "LLM 输出非 JSON，已降级为自由文本解析",
            field="analysis_path", source="degradation")
    elif path == "llm_failed":
        add("path_llm_failed", "high", "LLM 评估失败，输出为降级兜底",
            field="analysis_path", source="degradation")
    elif path == "rule":
        add("path_rule_only", "medium", "未走 LLM 研判（纯规则兜底产出）",
            field="analysis_path", source="degradation")

    trace = structured.get("judgment_trace") if isinstance(structured.get("judgment_trace"), dict) else {}
    decision = trace.get("decision") if isinstance(trace.get("decision"), dict) else {}
    if decision.get("source") == "llm_missing_view":
        add("decision_llm_missing_view", "high",
            f"重大性决策缺 LLM 独立视图（{decision.get('reason', '')}）",
            field="judgment_trace.decision", source="degradation")
    if decision.get("policy") == "rule_only" and path != "rule":
        add("decision_rule_only", "medium", "重大性判决策略为 rule_only（未采用 LLM 主导）",
            field="judgment_trace.decision", source="degradation")

    if stats.get("truncated"):
        add("output_truncated", "high", "LLM 输出被 max_tokens 截断",
            field="assessment_stats.truncated", source="degradation")
    if stats.get("input_truncated"):
        add("input_truncated", "low", "输入超长已截断",
            field="assessment_stats.input_truncated", source="degradation")
    impact = structured.get("star50_impact") if isinstance(structured.get("star50_impact"), dict) else {}
    if impact.get("degraded"):
        add("impact_degraded", "medium", "科创50 幅度为规则侧估算（降级）",
            field="star50_impact.degraded", source="degradation")
    if structured.get("degraded"):
        add("structured_degraded", "medium", "结构化输出解析降级",
            field="structured.degraded", source="degradation")

    # ---- 4. 跨字段一致性 ----
    if mat.get("is_material") is True and not impact:
        add("material_without_magnitude", "medium",
            "重大性判为达标但无 star50_impact 幅度（融合层丢弃或未生成）",
            field="materiality/star50_impact", source="consistency")
    if mat.get("is_material") is False and impact:
        add("magnitude_without_material", "medium",
            "重大性判为未达标但仍带 star50_impact 幅度（字段口径矛盾）",
            field="materiality/star50_impact", source="consistency")

    # ---- 汇总 ----
    counts = {
        "high": sum(1 for f in findings if f["severity"] == "high"),
        "medium": sum(1 for f in findings if f["severity"] == "medium"),
        "low": sum(1 for f in findings if f["severity"] == "low"),
        "total": len(findings),
    }
    if counts["high"]:
        status = "degraded"
        summary = f"脚手架体检：{counts['high']} 项降级/硬错，共 {counts['total']} 项发现，需关注"
    elif counts["total"]:
        status = "warn"
        summary = f"脚手架体检：{counts['total']} 项提示（无硬错/降级）"
    else:
        status = "ok"
        summary = "脚手架体检通过：契约/证据/降级标记无异常"

    return {
        "status": status,
        "findings": findings,
        "counts": counts,
        "checks": {
            "contract": {
                "attempts": attempts,
                "repaired": repaired,
                "repair_warnings": len(repair_warnings),
                "llm_warnings": len(llm_warnings),
                "final_hard_errors": final_hard_errors,
                "final_new_warnings": final_new_warnings,
            },
            "evidence": {
                "key_signals_total": len(sig_dicts),
                "key_signals_with_evidence": sig_with_ev,
                "materiality_key_terms": mat_terms,
                "materiality_key_numbers": mat_numbers,
                "next_node_evidence": next_ev,
            },
            "degradation": {
                "analysis_path": path,
                "policy": decision.get("policy", ""),
                "decision_source": decision.get("source", ""),
                "truncated": bool(stats.get("truncated")),
                "input_truncated": bool(stats.get("input_truncated")),
                "impact_degraded": bool(impact.get("degraded")),
                "structured_degraded": bool(structured.get("degraded")),
            },
        },
        "summary": summary,
    }


# ===================== FunctionDef 定义 =====================

AUDIT_SCAFFOLD_TOOL = FunctionDef(
    name="audit_analysis_scaffold",
    description="对深度分析终态输出做确定性脚手架审计（零 LLM、零词表）：契约终态复核 / 证据逐字覆盖 / 诚实降级标记 / 跨字段一致性，返回体检报告。",
    parameters={
        "type": "object",
        "properties": {
            "structured": {"type": "object", "description": "终态结构化输出"},
            "assessment_stats": {"type": "object", "description": "LLM 评估统计（validation_warnings / repaired / truncated / path）"},
            "source_text": {"type": "string", "description": "原始新闻文本（契约逐字核验基准）", "default": ""},
            "analysis_path": {"type": "string", "description": "生成路径 llm_json / llm_freetext / llm_failed / rule", "default": ""},
            "materiality": {"type": "object", "description": "重大性判定（跨字段一致性用）"},
        },
        "required": [],
    },
    callback=audit_analysis_scaffold,
    category="analysis",
    tags=["脚手架", "审计", "契约", "一致性"],
)

CHECK_HALLUCINATION_TOOL = FunctionDef(
    name="check_hallucination",
    description="对最终输出进行防幻觉校验，检查数值引用是否有来源支撑。支持 rag/analysis 双模式。",
    parameters={
        "type": "object",
        "properties": {
            "output_text": {"type": "string", "description": "最终生成的文本"},
            "source_items": {"type": "array", "description": "源数据列表"},
            "mode": {"type": "string", "description": "Guard 模式: rag 或 analysis", "default": "rag"},
        },
        "required": ["output_text"],
    },
    callback=check_hallucination,
    category="analysis",
    tags=["防幻觉", "校验", "guard"],
)

SCAFFOLD_TOOLS = [AUDIT_SCAFFOLD_TOOL, CHECK_HALLUCINATION_TOOL]
