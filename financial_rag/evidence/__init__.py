"""④ 依据 — 研判结论的佐证采集 / 组装 / 存储

文件：
    analysis_context.py — 注入 prompt 的依据：历史同类佐证 + 同类基率 + 在途前情 + 市场环境 + star50 框架；
                          build_full_analysis_text（输出全文重建，API Guard 与 ScaffoldAgent 共用）
    context_builder.py  — 证据 grounding 统一组装（追问通路；同一份同时供 LLM 生成与 Guard 打分）
    persistence.py      — KB 依据存储（文档 / 元数据 / 学习记录）

另：依据核验（引用 / 数字 / 来源）在 guard/；历史回流（同类 / 基率 / 在途）在 review/verdict.py。
"""
