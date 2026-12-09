# FinRAG 架构基准

> **本文件是项目唯一架构文档**（2026-10 重写，取代已删除的 ARCHITECTURE_CN / AGENT_TOOLS / PROJECT_QA / USER_GUIDE）。
> 纪律：**代码即真理**。本文与代码冲突时以代码为准，并立即修正本文。任何调度层/通路改动必须同步本文件。

---

## 1. 项目定位

**重大新闻 → 科创50 影响研判**（2026-12 用户拍板转向）。不再是 RAG 产品：
知识库只是**辅助证据源**（佐证权重 20%，零命中弃权不占权重），主体由自研评判机制 + LLM 承担（80%）。
利好利空只看**科创50（000688.SH）这一个指标**，**不做个股映射**（不拆成分股、不给个股
权重与幅度）；只对**通过重大性硬门槛**（MATERIALITY_THRESHOLD=40）的新闻给
「温度」= 指数预期幅度区间；小新闻只给方向与简析，不出幅度、不建档复盘。
每次判断完成后给**下一个重要节点**（相对窗口 + 事件 + 届时判据，不给绝对日期）。
核心业务：**新闻解读**（最高优先级）、话题调研、K线技术分析、知识库问答。
技术栈：FastAPI + DashScope(Qwen) + ChromaDB + 自研 HybridRetriever + 自研 judgment 评判机制。

## 2. 总体架构

```
┌─ 前端 (static/) ─────────────────────────────────────────────┐
│  7 页签: 系统概览 | 数据管理 | 智能查询 | 深度分析 | 研判复盘 | 数据层 | 质量评估 │
│  index.html + app.js + modules/(14个ES模块)                  │
│  质量评估页签(eval_panel.js): AI 预分析卡片，当前示例数据(mock) │
└──────────────────────────┬───────────────────────────────────┘
┌─ API 层 (api/) ──────────▼───────────────────────────────────┐
│  analysis_router | chat_router | kb_router | ingest_router   │
│  query_router                                              │
│  app_state: 全局单例 (_state: llm/retriever/registry/        │
│             filler/conversation_mgr)；重端点同步 def 走       │
│             FastAPI 线程池，orchestrator/scheduler 每请求新建 │
└──────────────────────────┬───────────────────────────────────┘
┌─ 调度层 (core/) ─────────▼───────────────────────────────────┐
│  AgentRouter     意图分类(关键词+正则) → Agent 链             │
│  PipelineScheduler  5阶段: Fetch→Index→Process→Output→Evolve │
│  AgentOrchestrator  顺序执行链 + AgentContext 数据流          │
└──────────────────────────┬───────────────────────────────────┘
┌─ Agent 层 (agents/) ─────▼───────────────────────────────────┐
│  IngestionAgent → AnalysisAgent → ScoringAgent   (共3个)     │
│  Agent 只做编排，重活全部 call_tool() 委托                    │
└──────────────────────────┬───────────────────────────────────┘
┌─ 工具层 (tools/) ────────▼───────────────────────────────────┐
│  FunctionRegistry: 43 tools / 14 模块 / 5 分类               │
└──────────────────────────┬───────────────────────────────────┘
┌─ 基础设施 ───────────────▼───────────────────────────────────┐
│  retrievers/ 混合检索(BM25 FTS5+Chroma+RRF+Rerank+扩词)      │
│  llm/ DashScope客户端+ModelRouter   guard/ L1-L4防幻觉        │
│  services/ 分析·会话·持久化          output/ 槽位+模板        │
└──────────────────────────────────────────────────────────────┘
```

## 3. 业务通路（P0 — 一切工作围绕这些通路）

### 业务实现总览图（Mermaid，IDE 预览可渲染）

```mermaid
graph TD
    U(["用户 · 前端 7 页签"])

    subgraph BIZ["① 业务通路层 (api/) — 沟通重点"]
        A["A 新闻解读 ⭐P0<br/>POST /api/analyze/news"]
        Bq["B 智能查询·KB问答<br/>POST /api/kb-query"]
        Bp["B 智能查询·深度研究<br/>POST /api/pipeline"]
        C["C 话题调研<br/>POST /api/analyze/topic"]
        D["D 数据摄取<br/>POST /api/ingest/*"]
        E["E K线分析<br/>POST /api/kline"]
        F["F 研判复盘闭环<br/>GET/POST /api/verdicts/*"]
    end

    subgraph CORE["② 调度层 (core/)"]
        ORCH["AgentOrchestrator<br/>顺序执行 Agent 链"]
        ROUTER["AgentRouter<br/>意图 → Agent 链"]
        PIPE["PipelineScheduler<br/>5 阶段编排"]
    end

    subgraph CAP["③ 能力层"]
        AGENTS["3 Agent 链<br/>Ingestion → Analysis → Scoring"]
        TOOLS["45 工具 (tools/)<br/>分析·数据·KB·抽取·检索"]
    end

    subgraph INFRA["④ 基础设施"]
        RETR["HybridRetriever<br/>BM25+向量+RRF+Rerank"]
        LLM["DashScope Qwen"]
        GUARD["HallucinationGuard L1-L4"]
        KB[("KB · ChromaDB")]
    end

    OUT(["结构化结论 + 评分 + 防幻觉报告"])

    U --> A
    U --> Bq
    U --> Bp
    U --> C
    U --> D
    U --> E
    U --> F

    A --> ORCH
    C --> ORCH
    Bp --> PIPE
    PIPE --> ROUTER
    ROUTER --> ORCH
    D --> AGENTS
    E -. 直连Analysis·不经Orch .-> AGENTS
    Bq -. 直连检索·不走Agent链 .-> RETR
    F -. 直调台账工具·不走Agent链 .-> TOOLS
    A -. 研判结论自动建档 .-> F

    ORCH --> AGENTS
    AGENTS --> TOOLS
    TOOLS --> RETR
    TOOLS --> LLM
    TOOLS --> GUARD
    RETR --> KB
    AGENTS --> OUT

    classDef p0 fill:#ffe6e6,stroke:#d33,stroke-width:2px;
    class A p0;
```

> **看图说话**：6 条业务通路从 API 入口进来 → 调度层决定走哪条 Agent 链 → 3 Agent 顺序执行、把重活委托给 45 工具 → 工具落在检索/LLM/防幻觉/KB 基础设施上 → 产出结构化结论+评分+防幻觉报告。
> ⭐ **A 新闻解读是 P0**（红框）；实线=走 Orchestrator 编排，虚线=旁路（KB问答直连检索、K线直连 AnalysisAgent、复盘直调台账工具）；深度研究(Bp) 独有 5 阶段 Pipeline；F 是 A 的验证回路（建档→到期→人工裁决）。

### 通路 A：新闻解读 ⭐ 最高优先级
```
POST /api/analyze/news (analysis_router.py)
  → _run_analysis_via_agent_chain(intent="news", parsed_data=[{text}])
    → orchestrator.set_pipeline(["AnalysisAgent","ScoringAgent"]).execute()
      → AnalysisAgent._run_deep_news_chain → call_tool("analyze_news_deep")
        (services/analysis.analyze_news_text:
         1  抽取 metrics/entities
         1b 自研评判前置 judgment.classify_event + score_materiality（中英双语规则表，
            数值型抽取指标也计硬数据；不做个股映射）
            → _build_star50_context（指数口径/传导分档/重大性得分/要不要给幅度）
         1c 判断增强：prompts.render_event_framework（按事件类型给金融常识框架：
            分析维度/传导链条/常见陷阱/幅度参考）+ prompts.render_next_node_playbook
            （按事件类型给「后续节点候选清单 + 何时该给 null」，给 LLM 找节点的维度）
            + verdict.find_similar_verdicts
            （台账同类历史研判佐证，零编造：同 event_type、排除同资料、同标的/有实证优先）
         1d 市场环境：market.market_turnover_state（两市成交额 feed→mock，最新/近20日均值/放量缩量）
            → _build_market_context 渲染流动性背景（仅 user_feed 真实数据才渲染并供判幅度参考；
              mock 只提示"模拟数据不可用"、不注入数字——假流动性调幅度是假精度；非新闻事件不得当 evidence）
         2  （KB 检索已摘除，2026-12 减负：重大新闻大概率不在 KB、恒零命中；
             检索引擎与 KB 管理保留可恢复，judgment 侧零命中弃权逻辑不变）
         3  LLM 结构化分析（star50_context + event_framework + historical_cases + market_context 注入 USER；
            SYSTEM 含 <self_check> 输出前自检清单）→ verdict/verdict_grade
            （强度分层 major/moderate/minor，四维判据：影响面×数据硬度×预期差×确认状态；neutral 时 null，
            前端组合渲染"重大利好/温和利好/轻微利好"；缺量化数据只降置信度不强推中性）/key_signals/impact/
            risks/watch_next + verdict_reasoning/confidence_reasoning/reasoning_plan（50-100字思考步骤）/原文 evidence
            + event_type + star50_impact{magnitude_pct,basis,transmission}
            + verification{horizon_days,horizon_type,criteria,target}
            + next_node{dimension,in_days,horizon_type,event,criteria,basis,evidence} 或 null
            （dimension=news_stated 原文明示 / type_norm 类型惯例推演 / ledger_chain 在途事件链 / none 无节点；
             只给相对窗口，news_stated 需原文逐字 evidence）
         4  judgment.synthesize 融合：KB 佐证 20%（零命中弃权）+ (规则质量 50% + LLM 置信 50%) 80%
            → 置信度标签；幅度 = 规则基线×强度×影响面分档×grade乘数 → KB 校准（零命中不校准）→ 与 LLM 预期加权融合
            → 覆盖 structured.star50_impact；未达门槛则删除该字段（不伪造幅度）
         4b next_node 兜底：LLM 未给或 dimension=none 则优先提升 watch_next 首条观察点，否则回落验证窗口到期节点
            （source=fallback + dimension=fallback，规则路径也有）
         5  软校验 _validate_assessment（_normalize_next_node：越界 clamp/绝对日期告警/
            dimension 非法按 type_norm、basis 空话判无效回落、news_stated 的 evidence 非原文逐字则降级 type_norm/
            空转节点判无效——窗口到期类措辞或与验证窗口同窗同型且判据雷同；
            _check_star50_impact：非法幅度丢弃并告警）；前后置重大性结论翻转
            → judgment_trace.gate_mismatch 留痕 + validation_warnings 透出
      → ScoringAgent → evaluate_pipeline_quality ‖ check_hallucination → generate_score_report
  → 链失败 fallback: services/analysis.analyze_news_text + 独立 guard 校验
  → 后处理: 创建会话(conversation_manager)（分析结论不再写回 KB）
    + 委托 record_news_verdict 建档（**重大性达标才建**，非重大返回 skipped → verdict_skipped；
      失败只警告不阻断）+ _attach_provenance
    (返回附 analysis_path + provenance{model/provider/kb_hits/kb_documents/generated_at}
     + materiality/star50_impact/judgment_trace/next_node/reasoning_plan/historical_cases/market_turnover
     + verdict_id/verification/verdict_due_at)
```

### 通路 B：智能查询（双模式）
```
KB问答:   POST /api/kb-query (kb_router.py)
  → retriever.search 混合检索 → LLM 生成带 [N] 引用答案
  → PipelineScoreCard + HallucinationGuard(mode=rag) 直连（不走 Agent 链）
深度研究: POST /api/pipeline (query_router.py)
  → scheduler.run() 5阶段:
    1 Fetch   FC会话选数据工具拉新闻 (需 LLM)
    2 Index   TextPreprocessor 清洗 → retriever 入库+检索
    3 Process AgentRouter.route(query) → 动态链 → orchestrator.execute()
    4 Output  SlotFiller 槽位填充（Agent 已有输出则跳过）
    5 Evolve  ScoreCard 打分 + Guard 防幻觉（结果结构化透出，不拼进最终输出）
```

### 通路 C：话题调研
```
POST /api/analyze/topic → _run_analysis_via_agent_chain(intent="deep_topic")
  → AnalysisAgent._run_deep_topic_chain → call_tool("analyze_topic_deep")
  ⚠️ deep_topic 不在 AgentRouter 意图表里，由 API 直接注入（历史旁路）
  信息减法层（services/info_filter.py，2026-12）：抓取的新闻批次先做减法再进 LLM——
  批内同稿转载合并为一条代表 + coverage_count（N 家同报=热度信号非 N 条独立证据），
  台账已研判旧闻整簇剔除（shingle 包含度 0.55 与台账同口径，比对用全集不受存储采样 cap 拖累）；
  保 combined_text 6000 字预算给独立增量信息；stats 恒等式 raw=kept+merged+stale 透出
```

### 通路 D：数据摄取
```
新闻:  POST /api/ingest/news → tools/news_tools.run_news_pipeline
       (RSS/同花顺/新浪/东财 → 元数据 news_metadata.json；优质新闻入 KB)
文件:  POST /api/ingest/files | /api/ingest/upload (拖拽上传)
       → IngestionAgent: JSONL/TXT/PDF(PyMuPDF)/图片(qwen-vl) →
         清洗 → 相关性门控 → 分类 → extract_document_metadata → KB
```

### 通路 E：K线技术分析
```
POST /api/kline → 直接实例化 AnalysisAgent (intent=kline)
  → analyze_kline(Tushare/模拟数据 + MACD/RSI/KDJ/BOLL) → generate_kline_analysis(LLM)
  ⚠️ 第三条编排入口（不经 orchestrator/不评分）
```

### 通路 F：研判复盘闭环（A 的验证回路）
```
GET  /api/verdicts?status=&limit=   → services/verdict.list_entries + summarize
GET  /api/verdicts/{id}             → get_entry（status/days_left 读取时派生，不落盘）
POST /api/verdicts/{id}/price-ref   → 委托 fetch_verdict_price_ref（同步 def 进线程池，phase=reaction/fermentation）
                                       → 主口径：科创50指数（market.get_index_kline）→ 基准价/窗口末涨跌/真实覆盖交易日数
                                         + magnitude_check（预期幅度区间 vs 指数实际涨跌偏差，仅反应窗）；个股降为辅助参考 stock_ref
POST /api/verdicts/{id}/review      → 委托 review_news_verdict（correct/wrong/inconclusive/unfermented/superseded）
POST /api/verdicts/{id}/window      → update_window（重算 due_at，已裁决拒改，原窗口留证）
POST /api/verdicts/{id}/chain       → 委托 link_verdict_chain（人工关联前情，机器漏连时人补上）
DELETE /api/verdicts/{id}/chain     → 委托 unlink_verdict_chain（解除关联，双向摘链）

台账: source/verdict_ledger.json（不可再生：人工裁决与行情快照是观测事实）
双阶段: verification 短期反应窗（trading 3-10）+ fermentation 发酵窗（calendar 15-60，缺失补默认 30），
        各自到期日与行情快照（price_ref / ferment_price_ref）；发酵窗锚定首次建档日，重析不漂移
事件链: 分析时 find_active_related 全量注入在途前情（不预筛，相关性由 LLM 判）→ chain_relation（reinforce/weaken/override/independent）
        → 建档落盘 chain + 被关联条目 chain_links 反向链接；override 不自动关闭旧条目（人裁决 superseded）；
        人工 link/unlink 兜底（已裁决条目也可关联，不影响命中率）；复盘页连通分量成链组视图
标的: resolve_target 反查 stocks_extended.json + STOCK_MAP → A/HK/UNLISTED/UNKNOWN（不猜代码）
到期: calendar 精确加天数；trading 用交易日历（market.trading_calendar，指数 K 线行反推）数真实交易日；
      user_feed 覆盖到期日→精确，mock 日历/无日历→ceil(days*7/5)+1 近似 + due_is_estimate 标记
诚实约束: 涨跌≠判断对错（direction_match 仅参考）；拿不到行情只给 reason 不填 0；
          命中率 = correct/(correct+wrong)，inconclusive/unfermented/superseded 不进分母，无裁决时为 null
```

### 意图 → Agent 链映射（AgentRouter，core/agent_router.py）
| intent | 触发 | 链 |
|--------|------|-----|
| kline | 走势/MACD/涨跌… | Analysis → Scoring |
| event_impact | 利好/利空/大事… | Analysis → Scoring |
| report | 财报/营收/净利润… | Ingestion → Analysis → Scoring |
| news | 新闻/资讯/公告… | Ingestion → Analysis → Scoring |
| general | 兜底 (conf=0.5) | Ingestion → Analysis → Scoring |
| deep_topic | ⚠️ 仅 API 注入 | Analysis → Scoring |

链的真实区分度只有"是否带 Ingestion"；行为差异由 `metadata.intent` 驱动
AnalysisAgent 内部工具链分发（`_run_kline_chain` / `_run_event_chain` /
`_run_deep_news_chain` / `_run_deep_topic_chain` / `_run_extraction_chain`）。

## 4. 调度层执行语义

- **AgentContext**：raw_input / parsed_data / extracted_features /
  intermediate_findings / final_answer / metadata，Agent 间唯一数据通道。
- **context_updates 合并规则**（orchestrator._apply_updates）：
  dict 字段 merge、list 字段 extend、标量覆盖；未知 key 落入 metadata。
- **ScoringAgent 通用接口**：上游经 metadata 传
  `scoring_source_items` / `scoring_mode`("rag"|"analysis") / `scoring_text` 三字段即可接入评分。
- **防幻觉**：guard/reflector.HallucinationGuard，运行时 L1-L4 确定性规则层（零 LLM、四层恒跑），
  RAG 模式查 `[N]` 引用，analysis 模式查 `【】` 结构；深度语义评判（LLM-as-judge）已前移到
  离线 eval/ragas_judge.py（RAGAS faithfulness），旧 L5/L6 LLM 层已淘汰删除。
  诊断明细（unanchored 句/unmatched 数字/invalid 引用）经 serializer 白名单透出，
  前端默认只展示“可信度 高/中/低 + 未核实条目”，层得分/计分公式/知识补充建议折叠在“校验明细”里
  （quality.js，确定性解释不调 LLM）；**2026-12 起新闻解读/话题调研页隐藏可信度与融合置信度展示**
  （置信度展示易误导；后端仍四层恒跑、仍计算 confidence
  并写台账，研判复盘页与知识库问答/追问照常展示）；
  check_hallucination 恒透出 passed（丢失曾致高分也显示"未通过"，已修+回归锁）。
- **可观测性**：observability/tracing.observe_span —— Phoenix/OpenInference 埋点收口（横切关注点，
  默认关闭走 no-op、未装 OTLP 导出器不报错）。第一期覆盖核心 RAG 链路：LLM(`llm/caller`)、
  检索(`retrievers/hybrid_engine.search`)、embedding/rerank(`llm/dashscope_client`)；
  启动挂载在 `core/factory.setup_environment`（PHOENIX_ENABLED=true 时 `init_phoenix` 配置
  OTLP/HTTP 导出器，把 span 推到**外部独立运行**的 Phoenix collector `/v1/traces`）。Phoenix
  服务隔离在独立 `.venv-obs`（`arize-phoenix` 与主运行时硬性冲突，不进主环境）；主环境仅需
  opentelemetry-sdk（core）+ otlp-http-exporter（`observability` extra）。

## 5. Agent 清单（3 个，agents/）

| Agent | 职责 | 调用的工具 |
|-------|------|-----------|
| IngestionAgent | 文件/文本/目录摄取，清洗+门控+分类+元数据 | extract_document_metadata, detect_document_type, parse_pdf_file, describe_image_file |
| AnalysisAgent | 按 intent 分发 5 条工具链，渲染 Markdown | analyze_kline, generate_kline_analysis, fetch_date_events ‖ fetch_kline_context, assess_event_impact, analyze_news_deep, analyze_topic_deep, extract_financial_metrics ‖ extract_entities, generate_search_queries, synthesize_report |
| ScoringAgent | 全链路评分 + 防幻觉（所有链末端） | evaluate_pipeline_quality ‖ check_hallucination, generate_score_report |

（‖ = ThreadPoolExecutor 并行调用）

## 6. 工具清单（43 个 / 4 子包 + core / 5 分类，tools/）

| 分类 | 数量 | 工具 |
|------|------|------|
| analysis | 19 | analyze_news_deep, analyze_topic_deep, analyze_kline, generate_kline_analysis, assess_event_impact, synthesize_report, render_analysis_markdown, calculate_growth_rate, calculate_financial_ratio, compare_metrics, summarize_financials, evaluate_pipeline_quality, check_hallucination, generate_score_report, score_extraction_quality, answer_followup, record_news_verdict, fetch_verdict_price_ref, review_news_verdict |
| data | 11 | fetch_stock_news, fetch_financial_news, fetch_announcements, fetch_news_report, fetch_date_events, fetch_kline_context, fetch_kline_report, parse_pdf_file, describe_image_file, fetch_index_kline, fetch_market_turnover |
| kb | 7 | kb_load, kb_save, kb_add, kb_remove, kb_stats, chunk_document, chunk_documents_batch |
| extraction | 5 | extract_document_metadata, detect_document_type, extract_financial_metrics, extract_entities, generate_search_queries |
| retrieval | 1 | search_financial_data |

模块结构（按功能分子包，core.py 基础设施 + __init__.py 门面留根）：
- **data/**：news_tools / kline_tools / market_tools（数据获取）
- **analysis/**：analysis_tools / event_impact_tools / report_tools / scoring_tools /
  conversation_tools / verdict_tools（分析研判）
- **extraction/**：extraction_tools / document_parse_tools（信息抽取）
- **kb/**：kb_tools / chunk_tools（知识库管理）

LLM 依赖经 inject_* 函数注入；verdict_tools / market_tools 无 LLM 依赖，不需注入。

## 7. 基础设施

- **retrievers/**（详见模块内 README）：HybridRetriever = BM25(SQLite FTS5 增量) +
  Chroma 向量 + RRF 融合 + qwen3-rerank + 查询扩展(词典 64 同义组/35 概念映射)；
  TextChunker 按 doc_type 选策略
  (news 不切/长文按段落)；metadata.py 定义 DocMetadata schema + Chroma 白名单；
  context_builder.py 检索召回后的 grounding 统一组装（同一份同时供 LLM 生成与 Guard 打分，
  产出 ContextAssemblyTrace 保真率/取舍可观测）。
- **llm/**：DashScopeLLM + LLMCaller(重试/缓存/JSON 平衡括号解析) + ModelRouter(4 档模型)。
  主模型 qwen3.8-flash（2026-12 用户指定，LLM_MODEL 环境变量可覆盖；主链路走 cfg.llm.model，不经 ModelRouter）。
  Chat 传输（chat/chat_with_tools/chat_stream）走 OpenAI 兼容端点（httpx，enable_thinking 默认关，
  防思考模型 reasoning 吃掉 max_tokens 致 JSON 截断）：qwen3.8-flash 等新多模态模型不在原生文本
  Generation 端点提供服务（400 "url error"），兼容端点新旧模型全支持。
  Embedding/Rerank/图片理解仍走原生 SDK 端点。
- **services/**：analysis(新闻/话题分析编排入口 + 门面 re-export，职责拆至 assessment(LLM 评判引擎)/
  assessment_fallback(降级兜底)/analysis_contract(输出契约校验)/analysis_context(prompt 上下文与完整文本组装))、
  conversation(会话管理)、persistence(KB 持久化)、
  info_filter(信息减法层：话题批次转载合并 + 台账旧闻剔除，复用 verdict shingle 资产)、
  market(指数行情+两市成交额数据层：用户每日 feed→mock 兜底，交易日历反推 + 市场状态快照 + 成交额放量/缩量，source 层 data/market/)、
  verdict(研判台账：标的解析/到期计算/状态派生/命中率，source 层单文件 JSON + RLock + 原子写)、
  **judgment(自研评判机制，2026-12 新增)**：12 类事件白名单（中英双语关键词，英文词带字母边界防误命中）
  / 事件分类 classify_event（标题/导语命中 ×3 + 正文命中边际递减封顶 3，重复刷词不劫持分类）
  / 重大性硬门槛
  (MATERIALITY_THRESHOLD=40：板块级事件裸命中即过，其他白名单事件需量化数据或行业级措辞；
  量化识别中英双语，抽取到的数值型指标也计硬数据，非数值 value 不计分；
  澄清/否认/传闻语境 −25，未经证实不等于事件落地)
  / 影响面传导分档 transmission_factor(板块级 1.0 / 多项硬数据 0.8 / 单项硬数据或行业级措辞 0.6 / 其余 0.5)
  / KB 佐证分 / 规则质量分 / 20-80 置信度与幅度融合（KB 零命中弃权：不占权重、不校准）
  (MAGNITUDE_CAP=20%，非法幅度丢弃不截断；方向性区间非对称：下限承诺方向恒为 0.65×中心不贴 0，
  上限随不确定度放宽（重大性裕度小/无硬数据/LLM 缺幅度）；中性对称；
  verdict_grade 乘数 major 1.6 / moderate 1.0 / minor 0.55，缺失回落 1.0)；
  前后置重大性结论翻转留痕 gate_mismatch；零 LLM、零网络。
  **不做个股映射**：清单资产只用于指数元信息与词典注入，不参与计分与传导。
  指数行情已接入（services/market.py，2026-12）：用户每日 feed 优先 → mock 兜底（显式标 data_source），
  验证主口径对齐科创50指数 + 预期幅度偏差对照；交易日历由 K 线行反推。
  尚未接入（数据到位后深化）：真实行情源（Tushare 全接口无权限，东财公开行情源探针已验证可用、未接入）、
  研判时市场状态调节（market_state 已备，未接进 prompt）、台账实证自校准（命中率样本积累中）。
- **datasources/**（数据源层，2026-12 从包根归拢）：rss_fetcher(同花顺/新浪/东财新闻) +
  tushare_client(K线/技术指标/标的搜索) + mock_data(无 Key/无权限时兜底，显式标 data_source)。
- **output/**（槽位输出层，Pipeline Phase 4）：templates(模板定义) + slot_filler(SlotFiller 填充引擎)。
- **prompts/**（prompt 域）：全系统 LLM prompt 唯一来源，现内容在 domain.py，__init__.py 门面
  保证 `from financial_rag.prompts import X` 不变；占位符/输出 schema 由 test_prompts_contract 锁定。
- **eval/**（离线质量尺子，不进运行时路径）：L1 检索 IR 评估(runner.py，分通道+基线回归锁) +
  L2 输出规则指标(output_runner.py，多模板 golden+区分度+关键用例锁) + L3 RAGAS judge(ragas_judge.py，辅助观测) +
  **AI 预分析(ai_analysis.py，2026-11 新增)**：两个评估 CLI 加 `--ai-analysis` 后，digest 纯函数压缩报告
  （macro/回归明细/低分 case 证据）喂 LLMCaller.call_json 产出结论/发现/根因/下一步，落盘
  ai_analysis_results.json；辅助观测层，失败仅告警跳过、不改评估退出码，不进 baseline/CI。
  Web 质量评估页签当前为示例数据(mock)，接真实后端为后续项。
- **数据**（data/knowledge_base/ 按“能否再生”分三层，路径统一由 config.kb_dir 派生，详见 data/README.md）：
  source/(真相源·不可再生·入库) kb_docs.json、news_metadata.json、news_archive.jsonl、verdict_ledger.json；
  index/(派生索引·可删重建·不入库) kb_index.json、bm25_index.db、chroma/、embedding_cache.json；
  state/(运行状态·可删·不入库) stats.json、.kb_version、conversations/、learning/。
  **词典资产**（data/dictionaries/）：ai_domain / company_knowledge / stocks_extended +
  **star50_members.json**（50 只成分股 + 16 组行业关键词 + meta 诚实口径
  authoritative=false / membership_basis=manual_approx / weight_basis=equal_weight）。
  该文件不是词典格式，`dictionary_registry.load_external` 只认已知键故忽略它；
  成分股名由 `judgment.load_star50()` 运行时 `add_words("stocks", ...)` 注入 stock_map/jieba。
  **2026-12 起只做词典注入与指数元信息两件事**：不做个股映射后，members 不参与
  重大性计分与传导系数，也不再有清单展示端点/工具/前端卡片。

## 8. 已知问题 & Backlog（业务通路优先，其余降级）

### P0 — 影响通路正确性（新架构跑通前必须处理）
1. **防幻觉静默跳过**（可靠性层会被无痕绕过）：① `ScoringAgent.can_handle=bool(final_answer or intermediate_findings)`（scoring_agent.py L51-53），上游忘写回 final_answer → orchestrator 无痕 continue，整层评分+防幻觉消失且无"未校验"提示；② `check_hallucination` 中 `if not check_text: return {}`（L101-102）→ 空文本静默跳过。方向：can_handle 兜底 + 空文本走显式 skipped 标记。**用户 2026-10 拍板：先记录，暂不动代码。**
2. **检索 grounding 被腰斩，RAG 名不副实**（探针实测）：深度分析路径把 KB 背景砍到 `kb_sources[:3]` 且每条 `s['text'][:150]`（analysis.py L388/L512）—— 实测 3286 字 chunk 只喂 450 字（**保真率 13.7%**）且断在半句。后果：AI 拿不到真实上下文 → 幻觉温床；Guard 又用同一批残片当 grounding 打分 → **防幻觉分数系统性虚高、自我欺骗**。方向：grounding 统一走 ReliabilityService（见 P1-5），按 token 预算而非固定 150 字截断。
3. **embedding 缓存 `text[:500]` 撞键 → 向量污染**（探针实测，静默数据损坏）：缓存键 `MD5(text[:500])`（embedding_cache.py L200），两 chunk 前 500 字相同（模板抬头/免责声明）即同 hash → 后者复用前者 embedding → 存进错误向量、检索召回错内容。方向：hash 用全文或 (source_id+chunk_id)。
4. **科创50 温度是经验推算，非实测**（2026-12 探针实测）：Tushare 全接口无访问权限。
   2026-12 用户拍板**不做个股映射**后，成分股清单退出计算（只留词典注入与指数元信息），
   幅度 = 事件经验基线 × 强度 × **影响面粗粒度分档**（板块级 1.0 / 多项硬数据 0.8 / 单项硬数据或
   行业级措辞 0.6 / 其余 0.5）× grade 乘数，**不区分龙头与尾部公司**，无历史实证校准；重大性硬门槛因此从 55 重算为 40
   （旧分数里成分股命中占 20 分，抽掉会漏判短重大快讯）。
   指数行情数据层已接入（services/market.py：用户每日 feed 优先 → mock 兜底，显式标 data_source），
   复盘验证主口径已对齐科创50指数（个股降为辅助参考）；但 feed/mock 非实时真实源，
   幅度基线仍无实测校准。当前已把局限写进 `magnitude_basis` / 前端卡片，不伪装成实测。
   方向：用户拍板长期 mock + 每日 feed 积累真实样本，台账实证样本充足后再启动幅度自校准
   （东财公开行情源探针已验证可用，接入只换 market.py 兜底分支，调用方契约不变）。

### P1 — 通路跑通后第一批清理
5. **可靠性入口收敛 → 抽 ReliabilityService**（用户 2026-10 拍板·待开工）：`HallucinationGuard.check()` 现有 **4 个各自为政的调用点**（① scoring_tools.check_hallucination ② analysis_router._run_hallucination_check 硬编码 mode=analysis ③ kb_router /kb-query 默认 mode=rag ④ pipeline._phase_evolve），每处自拼 sources+自定 mode+自决触发 → 同一输出分数不可复现、通路 B 上双重评分、改策略需同步 4 处易漂移。方向：抽 `ReliabilityService` 封装 check()+mode 决策+source 组装+序列化，其余 3 处及 ScoringAgent 均复用。
6. **假分数 + L1 语义反转盲点**：`evaluate_pipeline_quality`/`_phase_evolve` 硬编码 0.9/0.85/0.8（scoring_tools.py L63/70/79，"有数据即高分"）→ pipeline_grade 系统性虚高，应换真实质量信号（RAGAS 基线已建）。另 L1 来源锚定 token 重叠 ≥0.30 即算锚定（rule_layers.py GROUNDING_THRESHOLD，Step7 已从 0.15 提到 0.30），但**语义反转仍未解**（"下降15%"vs"增长15%"因 token 高度重叠被误判已锚定）；方向：词级极性/方向校验。
7. 重试机制失效：BaseAgent.run 吞掉所有异常，orchestrator 的 max_retries 永不触发。
8. 三条 AnalysisAgent 入口（链 / _run_analysis_via_agent_chain / api_kline 直连）收敛为一条。
9. **数据存储迁移到 PostgreSQL**（用户 2026-10 拍板·待开工）：根治内存单例整表重写+无锁并发丢数据（news_metadata 曾 -1361 行）与四份真相计数校验。核心先行——kb_docs/news_meta/stats/version 入 PG 做唯一真相，Chroma/bm25 降为可重建派生索引；`persistence.py` 换实现留签名（~18 处调用点零改动）；前置需 PG 实例+驱动+Alembic+config/.env。
10. **检索→组装三套截断 + 三套 prompt 不一致**（探针实测）：同一 KB chunk 走不同通路信息量差 5 倍以上（KB问答不截断 / 深度分析每条 150 / 新闻综合每条 800 总 12000）；prompt 亦分裂三套（prompts.py 富模板 / analysis.py 内联 L390-448 / slot_filler 极简 L96-99）→ 输出不可复现+维护漂移。方向：截断收敛到统一 context-builder，prompt 统一到 prompts.py。
11. **槽位填充碎片化推理**（"快"换"深"的副作用）：QUICK_QA 每槽 `max_tokens` 30-100、独立并行、system 极简（templates.py L178-211），首 token 延迟压到 0.3-0.8s，但 100 token 预算**承载不了连贯深度分析**。方向：区分"快答/深度"两档，深度档放开 token 或改单次长生成。
12. **分块配置三处散落**：factory(1500/100/80/skip500) vs chunk_tools "default"(500/50, L28-44) vs kb_router(`TextChunker(chunk_size=req.chunk_size)` 直接 `.split`, L555)，`chunk_document` 工具与真正入库用的 size 不同。方向：单一 chunk 配置源（并入 config.py）。

### P2 — 历史债（明确降级，不阻塞业务）
13. **chunk 边界/位置追溯损坏**（探针实测）：`_add_overlap` 拼接后 `text.find(chunk[:20])` 定位失效（内容重复指向错误位置、位移返回 -1，chunker.py L117-124）；`_merge_small_chunks` 无分隔符拼残片（L273）；overlap 后 chunk 超 chunk_size（实测 1534>1500）；news=(500,0) 无重叠致长新闻边界断裂。
14. 死代码：ExecutionMode.PARALLEL/CONDITIONAL、MessageBus(protocol.py)、data_orchestrator 多Pool分支、_route_query fetched_date 死信号。
15. orchestrator.history 无界增长；tool call ID 秒级时间戳会撞。
16. verbose print → logger（并发模型已定型：重端点同步 def + FastAPI 线程池，orchestrator/scheduler 每请求新建，不再追求 async 化；回归锁 tests/test_concurrency_model.py）。
17. IngestionAgent EXPECTED_METADATA_FIELDS 与 DocMetadata schema 脱节（fiscal_period/currency 财报时代残留）。
18. AgentRouter 关键词正则分类 → LLM/Planner 路由；公司名硬编码正则与 STOCK_MAP 双份维护。
19. 测试套件对齐：旧架构约 594 用例全量套已废弃，替换为护栏驱动按 RAG 流水线步骤测试（当前 633，覆盖预处理/入库/查询解析/召回/RRF融合/过滤门控/生成有据化 + 上下文组装 + 追问质量闭环 + Prompt契约锁 + 槽位输出引擎 + 导入状态可观测性 + 护栏统一入口(ReliabilityService) + Chroma ANN路径质量锁 + 深度分析自主检索节点(ToolCallSession 受限工具循环) + L1检索评估 + L2输出评估(多源多模板 golden + per-case 关键用例锁) + L3 LLM-as-judge(RAGAS) + eval AI预分析(digest纯函数+失败语义) + bad-case 回流通道 + 分析结论可解释性(生成路径/出处声明/passed透出) + 并发模型回归锁(重端点同步def/无共享单例/每请求隔离) + 可观测性埋点，Step 0-7 已闭环，详见 README）；用例双维分级（critical 命脉 × 执行形态）+ 收集期门禁防无标记膨胀（tests/test_governance.py 钉死）；仍待按 5 条业务通路对齐端到端；加固期 CI 门禁手动触发。
20. 可观测性：Phoenix 选型已定（OpenInference/OTel，独立 `.venv-obs` + 主应用 OTLP/HTTP 外推，默认关闭）；第一期核心 RAG 链路（LLM/检索/embedding/rerank）已落地，第二期（Agent 链/Pipeline 5 阶段/工具调用/护栏）尚未埋点。
21. 依赖治理：已迁移 uv + PEP 621 `pyproject.toml`（单一真相源）+ `uv.lock`（可复现）；移除全项目 0 引用的 `llama-index`（曾拖进 openai<3 生态、与 Phoenix 冲突）；分 core/dev/observability 三组 extras；`arize-phoenix` 隔离独立 `.venv-obs`；`requirements.txt` 为 `uv export` 锁定产物；CI 用 setup-uv + `uv sync --frozen`。
22. **RAGAS LLM-as-judge 辅助观测**（六层防护退役后新增，用户 2026-11 拍板降级为辅助观测）：① **judge 区分度已修复**——原默认英文 prompt 致中文声明翻译扭曲（主语错绑/过度拆分）、good−defect mean-gap 仅 0.04-0.06（远低于 0.15）；中文化两步 prompt 后 gap 抬到 **0.18 越过 0.15 阈值**（good_mean 0.87/defect_mean 0.68，两次复现，见 `eval/ragas_judge.py` `_build_cn_faithfulness_prompts`）。仍定位辅助观测（跑通 exit 0、区分度仅报告不阻断），主门禁靠 L1/L2 规则尺子 + step7。② **golden 集已扩多源多模板**（P0-1 已修）——`output_news_brief.jsonl` 22 case（9 正 13 负）覆盖 3 源（d_sensetime_long/d_cambricon_2024/d_zhipu_funding）× 3 模板（news_brief/quick_qa/deep_analysis），L2 尺子按 `_TEMPLATE_SPECS` 注册表分模板评估；baseline 另锁 critical_cases 逐 case 下界（P0-2，9 正例 pin 0.95）；线上坏 case 经 `eval/backflow.py` 回流 golden_candidate.jsonl 待标注（P0-3）。③ `extract_brief_claims` 已按模板提取声明（与 L2 尺子字段规格同源），quick_qa 取回答/数据支撑、deep_analysis 取全部段落。④ RAGAS 需 API key+重依赖、不进 CI、在线评判无回归保护。方向：gap 在线波动取多次均值 + 查 compute_03 中文化后退步(1.0→0.667)。

## 9. 测试与运行

```cmd
uv sync --extra dev                       # 建 .venv，按 uv.lock 精确复现
.venv\Scripts\activate.bat
python -m financial_rag.main web        # Web UI: http://127.0.0.1:8000
pytest tests -q                          # 633 用例, 护栏驱动按流水线步骤, 离线
pytest -m critical -q                    # P0 命脉快跑（重要性维度，与执行形态正交）
python -m financial_rag.eval.runner [--ai-analysis]          # L1 检索评估 + 基线锁
python -m financial_rag.eval.output_runner [--ai-analysis]   # L2 输出评估 + 基线锁
# --ai-analysis: LLM 预分析报告（需 DASHSCOPE_API_KEY，辅助观测不改退出码，见 §7 eval/）
```

Mock 约定：只 mock 数据源 API（Tushare/RSS/指数行情 mock_index_kline）；conftest 的 autouse fixture `_force_local_retrieval` 删除 DASHSCOPE_API_KEY，强制检索走本地（BM25+Jaccard），保证确定性、离线、可复现。LLM/Embedding/Rerank 仅在测试显式调用时才真实。

> 迭代期约定：暂停把全量 `pytest` 当改动门禁（见 §8 P2-19）；需要验证时只对当前正在改的通路做轻量探针（`python -c` 导入/冒烟）。
