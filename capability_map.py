"""
能力地图 — 一键查看"我想改X → 去哪个文件"

用法: python capability_map.py
"""

# 能力域 → (tool名列表, 实现文件, 说明)
CAPABILITY_MAP = {
    "知识库管理": {
        "tools": ["(内部基础设施，不注册为 tool)"],
        "入口": "无 Web 入口（KB 管理端点已下线 2026-12；kb_router 仅留 GET /api/kb/status · /api/kb/history）",
        "实现": "financial_rag/evidence/persistence.py",
        "说明": "KB文档的增删改查、去重、版本管理。换存储格式只改 persistence.py",
    },
    "新闻/数据获取": {
        "tools": ["fetch_date_events", "fetch_kline_context"],
        "入口": "financial_rag/tools/analysis/event_impact_tools.py (日期事件 / K线上下文)",
        "实现": "financial_rag/pick_news/rss_fetcher.py (新闻) + datasources/tushare_client.py (K线)",
        "说明": "外部数据源。新闻源=AI/科技媒体 RSS（热门四选在 pick_news/hot_news/）+ 门户检索兜底，K线=Tushare（新闻采集流水线 news_tools 已随数据管理下线 2026-12）",
    },
    "热门新闻筛选（热门四条）": {
        "tools": ["(无 tool；GET /api/analyze/hot-quad)"],
        "入口": "financial_rag/api/analysis_router.py (hot-quad 端点)",
        "实现": "financial_rag/pick_news/hot_news/（包）  ← 采集→聚类→LLM 分类→打分→2×2 选槽",
        "说明": "筛选新闻主入口。盘面类语义过滤看 schema.py 字段 is_market_action（LLM 输出，过滤计数 market_action_llm_filtered）；字段/枚举/权重单一源在 hot_news/schema.py；分类 prompt 在 prompts/hot_news.py HOT_NEWS_CLASSIFY_*；换源改 pick_news/rss_fetcher.py AI_FEEDS；无 LLM 诚实空槽（无规则词典降级）",
    },
    "深度分析": {
        "tools": ["analyze_news_deep"],
        "入口": "financial_rag/tools/analysis/analysis_tools.py",
        "实现": "financial_rag/judge/analysis.py",
        "说明": "新闻解读。Agent链: AnalysisAgent → ScaffoldAgent；verdict 输出方向×强度分层（verdict_grade: major/moderate/minor），幅度区间非对称（下限承诺方向）且 grade 乘数传导进温度；注入两市成交额市场环境（chart/market.py 流动性背景支撑幅度判断）+ prompt 输出前 self_check 自检清单",
    },
    "研判复盘闭环": {
        "tools": ["record_news_verdict", "fetch_verdict_price_ref", "review_news_verdict",
                  "link_verdict_chain", "unlink_verdict_chain"],
        "入口": "financial_rag/tools/analysis/verdict_tools.py",
        "实现": "financial_rag/review/verdict.py  ← 台账状态机/到期计算/命中率",
        "子模块": {
            "验证窗口 schema": "prompts/assessment.py NEWS_ASSESSMENT_SYSTEM → verification（过程观察窗 trading 3-10）+ fermentation（终局结算窗 calendar 固定 30 自然日）+ chain_relation 字段",
            "窗口软校验": "judge/analysis_contract.py → _normalize_verification / _normalize_fermentation（越界 clamp，不重试）+ _normalize_chain_relation（非法丢弃）",
            "事件链": "review/verdict.py find_active_related（全量在途注入不预筛，相关性 LLM 判）→ analysis 注入 {active_events} → record 落盘 chain/chain_links（override 不自动关闭旧条目）；link_chain/unlink_chain 人工关联兜底，复盘页链组视图",
            "标的解析": "review/verdict.py resolve_target ← stocks_extended.json + STOCK_MAP",
            "行情参考": "datasources/tushare_client.fetch_stock_kline（港股/未上市诚实标不可用）；fetch_verdict_price_ref phase=reaction/fermentation 双阶段各自拉行情",
            "台账存储": "data/knowledge_base/source/verdict_ledger.json（不可再生）",
            "复盘页": "static/modules/verdict.js + styles/verdict.css",
        },
        "说明": "新闻研判自动建档 → 双阶段观察（短期反应窗 + 发酵窗）各自拉行情作参考 → 人工裁决 correct/wrong/inconclusive/unfermented（未发酵/被降温）/superseded（被后续事件覆盖）。涨跌≠对错，inconclusive/unfermented/superseded 不进命中率分母；观察期内相关新事件串联前情（增强/削弱/覆盖/独立）",
    },
    "信息抽取": {
        "tools": ["extract_financial_metrics", "extract_entities",
                  "extract_document_metadata", "detect_document_type", "generate_search_queries"],
        "入口": "financial_rag/tools/extraction/extraction_tools.py",
        "实现": "同上（LLM驱动）",
        "说明": "从文本中抽取指标/实体/元数据",
    },
    "K线技术分析": {
        "tools": ["analyze_kline", "generate_kline_analysis", "fetch_kline_report"],
        "入口": "financial_rag/tools/data/kline_tools.py",
        "实现": "同上 + datasources/tushare_client.py",
        "说明": "K线数据获取 + 技术指标计算 + LLM分析",
    },
    "事件影响评估": {
        "tools": ["fetch_date_events", "assess_event_impact"],
        "入口": "financial_rag/tools/analysis/event_impact_tools.py",
        "实现": "同上（LLM驱动）",
        "说明": "日期事件 → 利好/利空判断",
    },
    "报告生成": {
        "tools": ["synthesize_report", "render_analysis_markdown"],
        "入口": "financial_rag/tools/analysis/report_tools.py",
        "实现": "同上（LLM驱动）；render_analysis_markdown 为纯函数渲染",
        "说明": "将分析结果合成为Markdown报告",
    },
    "防幻觉校验": {
        "tools": ["check_hallucination"],
        "入口": "financial_rag/tools/analysis/scaffold_tools.py",
        "实现": "financial_rag/guard/reflector.py  ← L1-L4 规则层编排在这",
        "子模块": {
            "L1-L4规则层": "guard/rule_layers.py",
        },
        "说明": "改校验规则 → rule_layers.py; 运行时零 LLM(L1-L4恒跑); 离线 LLM 评判已删除",
    },
    "脚手架强化（ScaffoldAgent）": {
        "tools": ["audit_analysis_scaffold", "check_hallucination"],
        "入口": "financial_rag/tools/analysis/scaffold_tools.py",
        "实现": "financial_rag/agents/scaffold_agent.py + judge/analysis_contract.py（终态契约/证据/一致性/降级审计，零 LLM）",
        "说明": "AI 主导判断，脚手架只做确定性体检（契约终态复核/证据逐字覆盖/诚实降级标记/跨字段一致性），阶段总结写入 result.scaffold；旧流程分（evaluate_pipeline_quality / generate_score_report）已退役（2026-12）",
    },
    "文档解析（PDF）": {
        "tools": ["parse_pdf_file"],
        "入口": "financial_rag/tools/extraction/document_parse_tools.py",
        "实现": "PyMuPDF(PDF)",
        "说明": "非文本文件 → 文本。PDF 用 PyMuPDF 本地解析（不做图片/多模态）",
    },
    "LLM客户端": {
        "tools": ["(基础设施，不注册为tool)"],
        "入口": "financial_rag/llm/dashscope_client.py（DeepSeek 客户端，沿用历史文件名）",
        "实现": "同上 + llm/caller.py",
        "说明": "改模型/参数 → config.py; 改调用逻辑 → dashscope_client.py（DeepSeekLLM，OpenAI 兼容端点）",
    },
    "Agent编排": {
        "tools": ["(路由不是tool，见 core/agent_router.py)"],
        "入口": "financial_rag/agents/ 目录",
        "实现": {
            "意图路由": "core/agent_router.py  ← AgentRouter.classify/route",
            "分析Agent": "agents/analysis_agent.py  ← 最重的一个",
            "脚手架Agent": "agents/scaffold_agent.py",
            "摄取Agent": "agents/ingestion_agent.py",
            "编排器": "core/orchestrator.py",
            "工厂": "core/factory.py  ← Agent创建和接线",
        },
        "说明": "改Agent流程 → 对应agent文件; 改意图链/调度顺序 → agent_router.py + orchestrator.py",
    },
    "前端": {
        "tools": ["(无)"],
        "入口": "financial_rag/static/",
        "实现": {
            "HTML": "static/index.html",
            "JS模块": "static/modules/ (app.js, analyze.js, overview.js...)",
            "CSS": "static/styles/ (base.css, analyze.css...)",
        },
        "说明": "改页面 → index.html; 改交互 → modules/对应.js; 改样式 → styles/对应.css",
    },
    "API接口": {
        "tools": ["(无)"],
        "入口": "financial_rag/api/",
        "实现": {
            "KB状态/历史（只读）": "api/kb_router.py",
            "深度分析": "api/analysis_router.py  ← config/hot-quad/news",
            "研判复盘": "api/verdict_router.py",
            "数据层/行情": "api/data_router.py",
            "共享状态": "api/app_state.py  ← 启动初始化在这",
        },
        "说明": "改接口 → 对应router; 改启动逻辑 → app_state.py（ingest/query 路由已随数据管理、智能查询下线 2026-12）",
    },
    "领域字典": {
        "tools": ["(无)"],
        "入口": "data/dictionaries/lexicon.json（语义词表，shared/lexicon.py 读）+ stocks_extended.json（review/verdict.py 读）+ data/dictionaries/*.json 的 jieba_words（retrievers/dictionary_registry.py 读）",
        "数据": "data/dictionaries/: lexicon.json · stocks_extended.json · star50_members.json",
        "说明": "事件关键词/情绪词改 lexicon.json（热门四条已无词表兜底，语义全由 LLM 分类 schema 判断）；标的解析名→代码改 stocks_extended.json；加 jieba 领域词改 dictionaries.JIEBA_FINANCE_WORDS 或 JSON 的 jieba_words 键。重启生效",
    },
}


def print_map():
    """打印能力地图"""
    print("=" * 70)
    print("  FinRAG 能力地图 — 我想改X → 去哪个文件")
    print("=" * 70)

    for domain, info in CAPABILITY_MAP.items():
        tools_str = ", ".join(info["tools"][:4])
        if len(info["tools"]) > 4:
            tools_str += f" ... (+{len(info['tools'])-4})"

        print(f"\n{'─' * 70}")
        print(f"  【{domain}】")
        print(f"  Tools: {tools_str}")

        if isinstance(info.get("入口"), str):
            print(f"  入口:  {info['入口']}")
        if isinstance(info.get("实现"), str):
            print(f"  实现:  {info['实现']}")
        elif isinstance(info.get("实现"), dict):
            for k, v in info["实现"].items():
                print(f"         {k}: {v}")

        if "子模块" in info:
            for k, v in info["子模块"].items():
                print(f"         {k}: {v}")

        print(f"  >> {info['说明']}")

    print(f"\n{'=' * 70}")
    print(f"  总计: {sum(len(v['tools']) for v in CAPABILITY_MAP.values())} 个能力")
    print(f"  运行: python capability_map.py")
    print(f"{'=' * 70}")


if __name__ == "__main__":
    print_map()
