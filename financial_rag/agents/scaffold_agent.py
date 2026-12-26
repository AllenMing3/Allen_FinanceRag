"""ScaffoldAgent — 强化脚手架 Agent（链末端）

AI 主导判断，脚手架负责程序化体检：
- 确定性审计：契约终态复核 / 证据逐字覆盖 / 跨字段一致性 / 诚实降级标记（零 LLM、零词表）
- 防幻觉校验：ReliabilityService L1-L4（guard）

设计原则:
- 公共能力，任何 feature 都能接入
- 只做 2 个 tool call，不写实现逻辑
- 所有预加工由上游通过 context.metadata 传入

通用接口字段 (通过 metadata 传入):
- scaffold_structured: 终态结构化输出（契约/一致性审计）
- scaffold_stats: assessment_stats（validation_warnings / 降级信号）
- scaffold_materiality: 重大性判定（可选，跨字段一致性用）
- scaffold_source_text: 原始新闻文本（证据逐字核验基准）
- scaffold_source_items: 防幻觉 grounding 源
- scaffold_mode: Guard 模式 ("rag" / "analysis")
- scaffold_text: 待校验的完整文本

RAG 场景兼容: 如果没有通用字段，自动 fallback 到 retrieved_items / final_answer。

Agent 只做编排决策，所有逻辑委托给 tools:
- audit_analysis_scaffold: 确定性脚手架审计
- check_hallucination: 防幻觉校验
"""
import logging
from concurrent.futures import ThreadPoolExecutor
from typing import Dict, Any

from financial_rag.core.base import BaseAgent, AgentContext, AgentResult
from financial_rag.guard.service import SKIP_GUARD_ERROR, skipped_guard_result

logger = logging.getLogger(__name__)


class ScaffoldAgent(BaseAgent):
    """
    脚手架强化 Agent（链末端）

    轻量级编排者:
    1. 从 context.metadata 获取上游预加工的终态输出与统计
    2. 调用 audit_analysis_scaffold 做确定性体检
    3. 调用 check_hallucination 做防幻觉校验
    4. 组装 scaffold_report / guard 结果
    """

    def __init__(self):
        super().__init__(
            name="ScaffoldAgent",
            description="脚手架强化: AI 输出契约/证据/一致性审计 + 防幻觉校验",
        )

    def can_handle(self, context: AgentContext) -> bool:
        """恒 True 兜底：空输入也运行体检，产出显式「未校验/空审计」标记，禁止静默消失。

        曾按 final_answer/intermediate_findings 判断 → 上游忘写回 final_answer 时
        orchestrator 静默 continue，整层体检+防幻觉无痕消失（P1-2 静默跳过）。
        """
        return True

    def process(self, context: AgentContext) -> AgentResult:
        """执行脚手架体检与防幻觉校验 — 全部委托给工具

        读取通用接口字段（优先）或 RAG 场景字段（fallback），然后调用 2 个工具。
        """
        metadata = context.metadata

        # --- 读取通用接口字段（任何 feature 都能传入）---
        structured = metadata.get("scaffold_structured")
        stats = metadata.get("scaffold_stats")
        materiality = metadata.get("scaffold_materiality")
        source_text = metadata.get("scaffold_source_text") or ""
        source_items = metadata.get("scaffold_source_items")
        guard_mode = metadata.get("scaffold_mode", "rag")
        check_text = metadata.get("scaffold_text") or context.final_answer or ""

        # --- RAG 场景 fallback ---
        retrieved_items = metadata.get("retrieved_items", [])
        if not source_items:
            source_items = [
                {"text": it["text"]}
                for it in retrieved_items
                if isinstance(it, dict) and it.get("text")
            ]
        if not source_text and source_items:
            source_text = "\n\n".join(
                str(it.get("text", "")) for it in source_items if isinstance(it, dict)
            )

        # Parallel: audit_analysis_scaffold ‖ check_hallucination (no data dependency)
        # 两者独立降级：guard 故障不连累脚手架审计、脚手架审计故障不连累 guard
        def _audit():
            try:
                return self.call_tool(
                    "audit_analysis_scaffold",
                    structured=structured if isinstance(structured, dict) else {},
                    assessment_stats=stats if isinstance(stats, dict) else {},
                    source_text=source_text,
                    analysis_path=(stats.get("path", "") if isinstance(stats, dict) else ""),
                    materiality=materiality if isinstance(materiality, dict) else None,
                )
            except Exception as e:
                # 脚手架审计是增益层：失败降级为无审计报告，不影响防幻觉与主分析
                logger.warning(f"[ScaffoldAgent] audit_analysis_scaffold 失败，降级为无审计报告: {e}")
                return None

        def _check_hallucination():
            # 空文本不在此拦截：工具/ReliabilityService 会返回显式 skipped 标记
            try:
                return self.call_tool(
                    "check_hallucination",
                    output_text=check_text,
                    source_items=source_items if source_items else None,
                    mode=guard_mode,
                )
            except Exception as e:
                # guard 故障不能拖垮 ScaffoldAgent：降级为显式未校验（禁止静默消失）
                logger.warning(f"[ScaffoldAgent] check_hallucination 失败，降级为显式未校验: {e}")
                return skipped_guard_result(SKIP_GUARD_ERROR)

        with ThreadPoolExecutor(max_workers=2) as ex:
            f_audit = ex.submit(_audit)
            f_hall = ex.submit(_check_hallucination)
            try:
                scaffold_report = f_audit.result()
            except Exception as e:
                logger.warning(f"[ScaffoldAgent] 脚手架审计结果异常，降级为无审计报告: {e}")
                scaffold_report = None
            hallucination_check = f_hall.result()

        # Build user-visible hallucination report from guard
        hallucination_report = ""
        if isinstance(hallucination_check, dict):
            hallucination_report = hallucination_check.get("report", "")

        hallucination_risk = (
            hallucination_check.get("risk", "unknown")
            if isinstance(hallucination_check, dict) else "unknown"
        )
        scaffold_status = (
            scaffold_report.get("status", "unknown")
            if isinstance(scaffold_report, dict) else "unknown"
        )
        scaffold_summary = (
            scaffold_report.get("summary", "")
            if isinstance(scaffold_report, dict) else ""
        )

        # Success = 审计跑完（体检结论写进 data），不因发现降级项而失败
        return AgentResult(
            success=isinstance(scaffold_report, dict),
            message=scaffold_summary or "脚手架体检未产出",
            data={
                "scaffold_report": scaffold_report,
                "hallucination_check": hallucination_check,
                "hallucination_report": hallucination_report,
            },
            context_updates={
                "metadata": {
                    "scaffold_report": scaffold_report,
                    "scaffold_status": scaffold_status,
                    "scaffold_summary": scaffold_summary,
                    "hallucination_risk": hallucination_risk,
                    "hallucination_report": hallucination_report,
                },
            },
        )
