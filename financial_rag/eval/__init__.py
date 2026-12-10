"""
L2 输出层离线评估子系统 — 多模板 golden + 规则指标 + 区分度 + 基线对比。

对外公共接口：
- 指标与运行器（output_metrics / output_runner）：numerical_fidelity /
  source_grounding / field_completeness / output_quality + separation_gap + 基线锁
- AI 预分析（ai_analysis）：辅助观测层，失败不阻断评估退出码
- bad-case 回流（backflow）：会话档案 → golden_candidate.jsonl 待标注候选

CLI: python -m financial_rag.eval.output_runner [--ai-analysis]

注：L1 检索层离线评估（runner / metrics / qrels / RAGAS judge）已于 2026-12
减法中整体删除，本包不再提供检索测评能力。
"""
