"""⑤ 复盘回流 — 研判建档 → 到期行情验证 → 裁决 → 统计 → 历史回流依据

文件：
    verdict.py — 台账状态机：建档 / 双阶段到期计算 / 机器裁决 + 人工裁决 / 口径分列统计 / 事件链合成；
                 历史回流：find_similar_verdicts / base_rate / find_active_related（供 evidence/analysis_context.py 注入）
"""
