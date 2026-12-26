# FinRAG 架构基准

> 本文件是项目唯一架构文档（取代已删除的 ARCHITECTURE_CN / AGENT_TOOLS / PROJECT_QA / USER_GUIDE）。
> 纪律：**代码即真理**。本文与代码冲突时以代码为准，并立即修正本文。任何调度层 / 通路 / 口径改动必须同步本文件。

---

## 1. 产品定位与口径

FinRAG 是一个面向中国 AI / 科技板块的金融研判工作台，围绕一条主线运转：

```
重大新闻 → 深度分析（LLM 语义主导 + 规则基线）→ 自动建档 → 到期行情验证 → 机器 + 人工裁决 → 统计与事件链 → 历史回流
```

- 预测标的只有**科创50 指数（000688.SH）**，不做个股映射。
- 研判主体是**自研评判规则 + LLM**（80%）；知识库只作**辅助证据源**（20% 权重，零命中弃权），当前无 Web 入口。
- 重大性由 LLM 独立语义视图主导（默认 `MATERIALITY_POLICY=llm_primary`：`materiality_view` 的 `is_material` / `confidence` / `impact_scope` / `basis`）；判重大才给幅度区间并建档复盘，未达门槛只给方向与简析（无 LLM 离线降级 `rule_only` 才回落规则门槛 `MATERIALITY_THRESHOLD=40`）。

### 1.1 预测口径

预测的是**到终局结算日的累计结果**，不是事件后几天的市场反馈：

- **主预测** = 到终局结算窗截止日的**累计方向 + 累计幅度区间**；裁决与统计只在终局日做。
- **终局窗** = `fermentation`（固定 30 自然日，缺失补默认 30，固定 calendar），复用到期日 / 行情快照 / 裁决链路。
- **过程观察窗** = `verification`（trading 3–10 交易日），只看市场是否即时定价，**不计对错、不做幅度对照**。
- **终局幅度** = 短期经验基线 × 窗口系数 `min(3.0, sqrt(终局自然日 / 7))`，封顶 3.0 防撞 `MAGNITUDE_CAP`；经验设定、非实测，明示在 `magnitude_basis`。
- **幅度可归因分解**（2026-12）：事件项 α（上面融合结果）+ 市场项 g（建档时行情分档，`g = clip(0.3 × 近20交易日涨跌%, ±4%)` 动量延续项，加法非乘法，缺省/行情不足时 g=0）；落 `star50_impact.decomposition` 与 `judgment_trace.magnitude`；超额裁决对照取事件项 α（市场项 g 已单列）。经验初值、待 `by_regime` 分桶战绩校准。
- **口径分列**：新条目 `caliber="terminal"`；存量旧条目读取时推导为 `reaction_v1`（不回写历史文件）；统计按口径分列、不跨口径混算。

### 1.2 硬口径

- 融合权重：KB 佐证 **20%**（零命中弃权：不占权重、不校准幅度）+ 自研评判与 LLM **80%**（侧内规则与 LLM 各半）。
- 只看科创50 这一个指标，**不做个股映射**（不拆成分股、不给个股权重与幅度）；成分股清单只用于词典注入与指数元信息。
- 只有判**重大**（LLM 独立语义视图 `materiality_view.is_material`；无 LLM 离线降级为规则门槛 40 分）的新闻才给幅度区间并建档复盘；未达门槛只给方向与简析。
- 每次判断给**下一个重要节点** `next_node`（相对窗口 + 事件 + 届时判据，**禁绝对日期**；无真实可期事件则 `null`，禁止把窗口包装成节点）。
- 诚实边界：涨跌 ≠ 判断对错（`direction_match` 仅参考），机器只给证据；到期窗口走完 + 真实行情可自动收集机器裁决（`source="machine"`），但人工裁决优先、随时可改判覆盖；拿不到行情只给 reason，不填 0、不猜代码。

### 1.3 当前范围与边界

- **Web 5 页签**（侧栏三组）：核心研判（深度分析 / 研判复盘 / 时间线）· 数据（数据层）· 支撑工具（系统概览）；默认落在深度分析。
- **已下线（2026-12，不属当前系统）**：「数据管理」「智能查询」页签及其后端端点（`api/ingest_router.py`、`api/query_router.py`、`core/pipeline.py`、`core/router.py`、`output/`、`tools/data/news_tools.py`）、5 阶段 Pipeline、旧 CLI 子命令（仅保留 `web`）。「质量评估」示例页签（mock）与混合检索引擎 / 离线评估（`eval/`）已移除，KB 问答 / 管理 Web 入口移除，零命中弃权逻辑不变。
- **技术栈**：FastAPI + DeepSeek API + 自研 judgment 评判机制；前端 Vue 3 CDN + 原生 ES Modules；真相源为本地 JSON（PostgreSQL 迁移见 §11）。

---

## 2. 系统全景

### 2.1 分层架构

```
┌─ 前端 (static/) ────────────────────────────────────────────────┐
│ 5 页签：核心研判（深度分析 / 研判复盘 / 时间线）                  │
│         数据（数据层）· 支撑工具（系统概览）            │
│ index.html + app.js（store 驱动 KeepAlive 面板）+ 13 个 ES 模块   │
│ （Vue 3 CDN，无构建步骤）                                        │
└──────────────────────────────┬──────────────────────────────────┘
┌─ API 层 (api/) ──────────────▼──────────────────────────────────┐
│ analysis_router · chat_router · verdict_router · kb_router ·     │
│ data_router（共 25 个端点）                                       │
│ app_state：全局状态（llm / registry / conversation_mgr +         │
│            kb_docs / meta_store）；重端点同步 def 进线程池，      │
│            orchestrator 每请求新建                                │
└──────────────────────────────┬──────────────────────────────────┘
┌─ 调度层 (core/) ─────────────▼──────────────────────────────────┐
│ AgentOrchestrator：顺序执行 pipeline + AgentContext 数据流        │
│ AgentRouter：意图分类（关键词 + 正则）→ Agent 链映射              │
└──────────────────────────────┬──────────────────────────────────┘
┌─ Agent 层 (agents/) ─────────▼──────────────────────────────────┐
│ IngestionAgent · AnalysisAgent · ScaffoldAgent（共 3 个）         │
│ 只做编排，全部 call_tool() 委托                                   │
└──────────────────────────────┬──────────────────────────────────┘
┌─ 工具层 (tools/) ────────────▼──────────────────────────────────┐
│ FunctionRegistry：24 tools / 9 个工具模块 / 3 分类                │
└──────────────────────────────┬──────────────────────────────────┘
┌─ 领域主线（按产品步骤组织的六个包）▼───────────────────────────┐
│ ① pick_news/  筛选新闻：hot_news（热门四条）+ rss_fetcher（RSS源）│
│ ② judge/      判别涨跌幅：analysis*（编排/契约/LLM评估/规则兜底）│
│               + judgment/（重大性·幅度·融合·操作节奏）+ intercept │
│ ③ chart/      出图供数：market（指数日线/成交额/日历/状态）       │
│               + market_sync（同花顺日线自动同步）               │
│ ④ evidence/   依据：analysis_context（历史佐证/基率/前情/环境）   │
│               + context_builder（grounding 组装）+ persistence（KB）│
│ ⑤ review/     复盘回流：verdict（台账/到期/裁决/统计/历史回流）   │
│ shared/       共享支撑：lexicon（离线词表）· calibration（数值口径）  │
│               · conversation（追问会话）· data_layer（只读巡检）  │
├─ 基础设施 ────────────────────────────────────────────────────────┤
│ guard/ L1-L4 护栏 · llm/ DeepSeek · prompts/ · observability/    │
│ retrievers/ 词典 · datasources/ 外部数据源（tushare / mock）      │
└──────────────────────────────────────────────────────────────────┘
```

### 2.2 目录与职责速查

| 目录 | 职责 |
|------|------|
| `static/` | 单页工作台：`index.html`、`app.js`（导航 + KeepAlive 面板调度）、`modules/`（13 个 ES 模块：analyze / az_trend / verdict / graph / data_layer / overview / chat / chain / quality / render / ui / store / api）、`styles/` |
| `api/` | 5 组 FastAPI router + `app_state.py`（后台初始化、注册表、配置）+ `models.py`（请求模型） |
| `core/` | `orchestrator.py`（顺序执行 + 更新合并）· `agent_router.py`（意图映射）· `factory.py`（环境与依赖装配）· `base.py` · `scorer.py` · `ingestion_scorer.py` |
| `agents/` | 3 个 Agent：Ingestion / Analysis / Scaffold |
| `tools/` | 9 个工具模块（analysis 6 / data 1 / extraction 2）+ `core.py`（FunctionRegistry 与注册） |
| `pick_news/` | ① 筛选新闻：`hot_news.py`（今日热门四条：抓取 → 市场表现噪声过滤 → 分类 → 2×2 选槽）· `rss_fetcher.py`（权威快讯直连：新浪 7×24 / 金十 / 财联社电报·华尔街见闻聚合 + AI/科技媒体 RSS + 东方财富搜索） |
| `eval/` | 评测资产：`golden/hot_news_boundary.json`（热门四条边界样本集）· `hot_news_eval.py`（离线对照评分：过滤层 + LLM 分类字段/灰区） |
| `judge/` | ② 判别涨跌幅：`analysis.py`（研判编排入口）· `assessment.py`（LLM 评判）· `assessment_fallback.py`（规则兜底）· `analysis_contract.py`（输出契约）· `judgment/`（重大性 / 幅度 / 融合 / 操作节奏）· `intercept.py`（拦截观察簿） |
| `chart/` | ③ 出图（后端作图供数）：`market.py`（指数日线 + 两市成交额 + 交易日历 + 状态）· `market_sync.py`（同花顺日线同步）；供 `GET /api/market/index` → graph.js / az_trend.js |
| `evidence/` | ④ 依据：`analysis_context.py`（历史同类 / 基率 / 在途前情 / 市场环境 + `build_full_analysis_text`）· `context_builder.py`（证据 grounding 组装）· `persistence.py`（KB 存储） |
| `review/` | ⑤ 复盘回流：`verdict.py`（建档 / 到期 / 裁决 / 统计 / 事件链 + 历史回流 `find_similar_verdicts` / `base_rate` / `find_active_related`） |
| `shared/` | 共享资产与支撑：`lexicon.py`（语义词表，主链路不参与、仅 `rule_only` 降级与热门兜底）· `calibration.py`（数值口径）· `conversation.py`（追问会话）· `data_layer.py`（数据层只读巡检） |
| `guard/` | `service.py`（ReliabilityService 统一入口）· `reflector.py`（引擎）· `rule_layers.py`（L1-L4）· `serializer.py` |
| `llm/` | `dashscope_client.py`（DeepSeek 客户端，沿用历史文件名）· `caller.py`（重试 / 缓存 / JSON 解析） |
| `prompts/` | 全系统 prompt 唯一来源（按场景拆分子模块：extraction / synthesis / followup / playbooks / assessment / hot_news；`domain.py` 为兼容薄门面） |
| `retrievers/` | jieba 领域词典注册（dictionaries / dictionary_registry）；事件/情绪等语义词表已归 `shared/lexicon.py`；混合检索主链路已移除；证据 grounding 组装已移至 `evidence/context_builder.py` |
| `datasources/` | 外部数据源封装：tushare_client（K 线）、mock_data（兜底）；新闻 RSS 源已移至 `pick_news/rss_fetcher.py` |

### 2.3 业务通路图

```mermaid
graph TD
    U(["浏览器 · 5 页签"])

    subgraph MAIN["核心研判"]
        A["深度分析<br/>POST /api/analyze/news"]
        H["热门四选<br/>GET /api/analyze/hot-quad"]
        V["研判复盘<br/>/api/verdicts/*"]
        G["时间线<br/>/api/market/index"]
        D["数据层<br/>/api/data-layer · /api/market-feed*"]
    end

    subgraph CORE["调度层 core/"]
        ORCH["AgentOrchestrator<br/>顺序执行 pipeline"]
        ROUTER["AgentRouter<br/>意图 → 链（保留）"]
    end

    subgraph CAP["能力层"]
        AGENTS["AnalysisAgent → ScaffoldAgent<br/>（深度分析主线）"]
        TOOLS["24 个注册工具"]
    end

    subgraph INFRA["领域服务与基础设施"]
        JUDG["judge/judgment<br/>重大性 · 幅度 · 融合"]
        LEDGER[("review/verdict<br/>研判台账")]
        ICEPT[("judge/intercept<br/>拦截观察簿")]
        MARKET[("chart/market<br/>行情 feed")]
        SYNC["chart/market_sync<br/>同花顺日线自动同步"]
        HOT["pick_news/hot_news<br/>热门四条"]
        LLM["DeepSeek API"]
        GUARD["ReliabilityService<br/>L1-L4 护栏"]
    end

    U --> A
    U --> H
    U --> V
    U --> G
    U --> D

    A --> ORCH
    ROUTER -. 链映射保留，Web 主入口不走 .-> ORCH
    ORCH --> AGENTS
    AGENTS --> TOOLS
    TOOLS --> JUDG
    TOOLS --> LLM
    TOOLS --> GUARD
    AGENTS --> LEDGER
    H --> HOT
    V --> LEDGER
    G --> MARKET
    D --> MARKET
    SYNC --> MARKET
    LEDGER -. 到期 + 真实行情 → 机器裁决与人工裁决 .-> V
    A -. 非重大拦截留档 .-> ICEPT
    ICEPT -. 30 日科创50窗口观测（/api/analyze/intercepts） .-> A
    LEDGER -. 历史同类佐证 / 在途前情 .-> A
    MARKET -. 指数对账行情 .-> LEDGER

    classDef p0 fill:#ffe6e6,stroke:#d33,stroke-width:2px;
    class A,V p0;
```

> 看图说话：深度分析走 `AgentOrchestrator → AnalysisAgent → ScaffoldAgent`（每请求显式 `set_pipeline(["AnalysisAgent","ScaffoldAgent"])`，不经过 AgentRouter）；研判复盘、数据层、时间线直调领域包（pick_news / judge / chart / evidence / review），**不走 Agent 链**；台账既是复盘对象，也通过「历史同类佐证 / 在途前情」回流进深度分析。

---

## 3. 深度分析：新闻研判 → 自动建档

### 3.1 端到端通路（`POST /api/analyze/news`）

```
前端「深度分析」→ analysis_router.api_analyze_news
  → _run_analysis_via_agent_chain(intent="news", parsed_data=[{text}])
    → orchestrator.set_pipeline(["AnalysisAgent","ScaffoldAgent"]).execute()
      → AnalysisAgent._run_deep_news_chain → call_tool("analyze_news_deep")
        → judge/analysis.analyze_news_text（内部阶段见 §3.2）
      → ScaffoldAgent → audit_analysis_scaffold ‖ check_hallucination（并行）→ scaffold_report / guard 结果
  → 链失败 / 无数据 fallback：judge/analysis.analyze_news_text + 独立 _run_hallucination_check + _attach_scaffold
  → 汇合后处理（只接线一处）：
    · judgment.build_action_plan → result["action_plan"]（操作节奏参考，纯规则、不含价位）
    · _finalize_analysis：创建会话（供追问）+ provenance{model, provider, generated_at} + Guard
    · 委托 record_news_verdict 建档（重大性达标才建 verdict_ledger；非重大返回 skipped →
      同时记入拦截观察簿 intercept_ledger → verdict_skipped + intercept_id；
      失败只警告不阻断；同资料复用既有建档 → verdict_reused）
    · 透出 verdict_id / verification / verdict_due_at / fermentation / ferment_due_at /
      caliber / terminal_due_at
    · 透出 scaffold（脚手架体检报告：status/findings/summary）与 assessment_stats（重试/修复/校验警告/截断）
```

### 3.2 研判内部阶段（`judge/analysis.analyze_news_text`）

1. **抽取**：`detect_document_type` + `ThreadPoolExecutor` 并行 `extract_financial_metrics ‖ extract_entities`。
2. **事件预分类 + 语义口径上下文**：有 LLM → `_preclassify_event_llm`（轻量语义预分类 12 类，仅用于选事件框架 / 节点候选 / 历史同类路由，失败回落 `other`），重大性全交主研判 `materiality_view`；无 LLM → `judgment.classify_event` 离线降级且 `policy=rule_only`（词表仅此路径使用）。`_build_star50_context` 改注入语义口径（`materiality_view` / `impact_scope` / `confidence` 判定指引，不再注入规则分或二级信息）。
3. **判断增强（零编造）**：
   - `prompts.render_event_framework`：按事件类型给金融常识框架；
   - `prompts.render_next_node_playbook`：后续节点候选清单 + 何时给 null；
   - `prompts.render_terminal_playbook`：终局窗口常识区间 + 兑现节点 + 何时给 null；
   - `verdict.find_similar_verdicts` + `verdict.base_rate` → `_build_historical_cases`：同类历史佐证 + 同类基率（按口径分列渲染）；
   - `verdict.find_active_related` → `_build_active_events`：在途前情全量注入，不预筛。
4. **市场环境**：`market.market_environment`（regime 分档 + turnover 两市成交额 + index_volume 自身量能 + external 关联市场）→ `_build_market_context`（仅 `user_feed` 真实数据才渲染数字；mock 显式标「不可用」；自身量能最新交易日未登记成交量时诚实缺席）。
5. **KB 检索段已摘除**：重大新闻大概率不在 KB、恒零命中；混合检索引擎已于 2026-12 移除，judgment 侧零命中弃权逻辑不变。
6. **LLM 结构化研判**：`_llm_news_assessment`（JSON 主路径 + 修复一轮 + free-text 降级）；无 LLM → `_heuristic_assessment`。
7. **语义融合**：`judgment.synthesize`（默认 `policy=llm_primary`）：
   - 重大性只认 LLM 独立视图 `materiality_view`（`is_material` / `confidence` / `impact_scope` / `basis` / `key_terms` / `key_numbers`；`intensity_score` 由置信度档映射 `MATERIALITY_CONF_SCORE`，传导按 `IMPACT_SCOPE_TRANSMISSION`）；无视图（缺失/非法）→ 诚实降级 `llm_missing_view` 判未达门槛、不给幅度，不回落规则词表；`rule_only` 仅无 LLM 离线降级（规则词表 + 40 分门槛）；
   - KB 佐证 20%（零命中弃权）+（规则质量 50% + LLM 置信 50%）80% → 置信度标签；
   - 幅度 = 经验基线 × 强度 × 影响面传导 × grade 乘数 × 窗口系数（终局锚定）→ KB 校准（零命中不校准）→ 与 LLM 预期加权融合 → ±`MAGNITUDE_CAP` 夹取 → 叠市场项 g（加法，`clip(0.3 × 近20交易日涨跌%, ±4%)`，缺省/行情不足为 0）→ `star50_impact.decomposition`；
   - 覆盖 `structured.star50_impact`；未达门槛则删除该字段（不伪造幅度）；
   - `gate_mismatch` 仅 `rule_only` 降级路径可能产生（`llm_primary` 恒 None），只记日志不写 `validation_warnings`。
8. **next_node 兜底**：LLM 未给或 `dimension=none` → 优先提升 `watch_next` 首条，否则回落验证窗口到期节点（`source=fallback` + `dimension=fallback`）。
9. **软校验**：`_validate_assessment`（全软错：clamp / 回落 / 告警，不阻断）——`_normalize_verification`（trading 3–10）/ `_normalize_fermentation`（固定 30、固定 calendar、basis 截断 200 字）/ `_normalize_next_node`（绝对日期告警、空转节点判无效、`news_stated` 需原文逐字 evidence）/ `_check_materiality_view`（`is_material` / `confidence` / `impact_scope` 枚举规范化，非法回落 unknown；`key_terms` / `key_numbers` 形态校验；语境未落地改按 `news_meta` 语义字段：`freshness=rumor` 或 `claim_type=expectation/rumor`）/ `_check_star50_impact` / `_check_probabilities`（`p_big_move` 与幅度区间自洽，终局阈值 3%）/ `_direction_anchor_warning`（方向锚定软校验：制裁/管制类判 bullish 且 confidence=high 或 grade=major → `validation_warnings` 留痕，不翻转方向）。

### 3.3 结构化输出契约

- `verdict` / `verdict_grade`（major · moderate · minor）
- `key_signals` / `impact`（industry / company / tech / market）
- `risks` / `watch_next` / `verdict_reasoning` / `confidence_reasoning` / `reasoning_plan`
- `event_type`
- `materiality_view`：LLM 独立重大性语义视图——`is_material` / `confidence`（high/medium/low）/ `impact_scope`（sector/industry/company）/ `basis` / `key_terms` / `key_numbers`
- `star50_impact`：`magnitude_pct`（总幅度 α+g）/ `decomposition`（`event_pct` / `market_pct` / `total_pct`）/ `basis` / `transmission`；终局锚定后 `horizon_days` / `horizon_type` 取自终局窗
- `verification`（过程观察窗）/ `fermentation`（终局结算窗）
- `next_node`：`dimension` / `in_days` / `horizon_type` / `event` / `criteria` / `basis` / `evidence`，或 `null`
- `probabilities`：`p_hit` / `p_big_move`
- `chain_relation`：reinforce / weaken / override / independent，或 `null`
- 顶层还包含：`materiality`（重大性结论：语义字段或离线规则分数与原因）、`judgment_trace`（决策与幅度流水线）、`historical_cases`、`base_rate`（同类基率，按口径分列）、`active_events`（在途前情）、`action_plan`、`verdict_id` / `verdict_skipped` / `verdict_reused` / `intercept_id` 等。

### 3.4 热门四选（`GET /api/analyze/hot-quad`）

`pick_news/hot_news.py` 生成当天 AI / 芯片方向 × 国内/国际 × 利好/利空的 2×2 候选（每槽 1 条）：

- **数据源**（2026-12-24 改）：**主池 = 权威第一手快讯 + 东财时间序 + AI 垂媒 RSS 并发**（`rss_fetcher`）：新浪财经 7×24 直播快讯（直连 Sina zhibo API，时间到秒）、金十快讯（直连 flash-api，带 important 标记）、财联社电报 + 华尔街见闻快讯（newsnow 公共聚合 API，带原文 url；财联社电报约 30 分钟缓存延迟）、新浪财经滚动、东方财富搜索（`sort=time`，关键词「AI 芯片」「半导体 大模型 算力」各 20 条）、AI 垂媒 RSS（量子位 / IT之家 / TechCrunch AI / The Verge AI / OpenAI News / Hacker News，`rss_fetcher.AI_FEEDS`）。**补充 = LLM 联网搜索**（`DashScopeLLM.web_search`，模型 `qwen-plus-latest` 原生端点 `search_info.search_results`；4 条 `site:` 限定权威财经站 query：cls.cn / wallstreetcn.com / stcn.com / 21jingji.com），只收 `time_verified=True` 的当天稿追加在主池后，主池为空时才整体回退联网结果，无 LLM 时不联网。联网候选过滤黑名单站点（微博/B 站/抖音等）、**UGC/自媒体/聚合域名**（搜狐号 `/a/`、网易号 `/dy/`、百家号、百度移动聚合、东财财富号、观察者网风闻、头条、快手、雪球，见 `_UGC_HOST_PATHS` / `_is_ugc_url`，采集后解析循环同样过一遍）、聚合页标题（小时报/早报/汇总…）、站点首页与畸形链接，同链/同题去重后并发抓原文页 `<meta>` description 与发布时间做丰富（拿不到时间/异常用抓取时刻占位并标 `time_verified=False`，最多 16 条）。不用兼容端点 `enable_search`（只回正文不返来源，模型自报 url 会编造）。缓存 10 分钟；`?refresh=1` 强制重抓。
- **筛选**：当天发布优先（当天池不足回退近 24 小时并标注 `window`）；**先做市场表现类新闻过滤**（盘面播报 / 指数涨跌 / 个股涨跌停连板 / 资金流向等无产业增量；含产业事件词则保留）；同事件按标题 bigram 包含度聚类；选槽时同一事件最多占 1 槽（标题 bigram 相似 或 LLM 给的 `event` 事件归并名相同都算同事件，防止多家媒体/不同角度报道同一件事占多个槽）。
- **分类**：候选聚类交 LLM 语义判断方向 / 地域 / 情绪强度 / **置信度**、关键要素与 **`event` 事件归并名**（同事件不同报道要求给完全相同的 event 字符串，供选槽去重用）；规则词典（`data/dictionaries/lexicon.json` 经 `shared/lexicon.py`）只做 LLM 缺失 / 失败兜底。**两阶段分类（2026-12-24 压耗时）**：候选 >40 条时先一阶段粗筛（`_llm_filter_ids` + `HOT_NEWS_FILTER_*`，60 条/批、4 并发、总等 8s、max_tokens 400，只回 `{"ids":[...]}`，不确定一律保留），粗筛明确剔除的候选直接丢弃（不回落规则词典）；粗筛失败/超时/输出非法则保留整批（宁多勿漏不丢新闻）。二阶段只对入选候选按 10 条/批、10 并发、总等 25s、max_tokens 3000 做完整分类（实测 20 条/批输出 ~3100 tokens 撞 3200 上限导致整批失败，10 条/批 ~1600 tokens 稳定）。跨境事件按更直接受影响的一方归地域（对华出口管制 / 实体清单 / 制裁 / 关税直接冲击国内产业链 → domestic；投行调查 / 海外监管 / 海外公司裁员等 → international）；兜底词典同样把国际投行与机构（巴克莱 / 高盛 / 摩根大通等）归 international，避免伪「国内·利空」。
- **采集超时（2026-12-24）**：主池 `_collect_live` 多源并发 `wait(timeout=8s)`，慢源超时丢弃、`shutdown(wait=False)` 不阻塞请求（之前 `with ThreadPoolExecutor` 退出 wait 导致单个 TLS 卡死源拖到 12s）；主池 + 联网补充两路并发总等 `_COLLECT_TOTAL_TIMEOUT=12s`；newsnow 单源 timeout 5s；联网搜索总等 10s、抓页 4s×8 并发。实测 `fetch_hot_quad` 总耗时从 52.2s → ~24s。
- **灰区合法出口（线 1 边界感试点）**：LLM 判 `neutral`（多空真正对冲/方向不可判）或 `confidence=low`（线索不足）的候选**不占 4 槽**，进响应 `gray` 列表（含 `gray_reason` / `terms` / `reason` / `confidence`）透出供审计；宁空槽不塞假判。占槽项 `item` 带 `confidence`（high/medium/low；规则兜底为空串）。占槽项与灰区项均带 `categories` 内容分类标签（固定 12 类：模型/算法/芯片/算力/政策/营收/融资/产能/价格/合作/人事/终端；LLM 优先、白名单校验，规则词典兜底，不参与方向与选槽）。前端热门卡片下方渲染「灰区待观察」区块（`title` / `gray_reason` / `confidence` / `terms` / `categories`，最多展示前 3 条），卡片标题下展示分类标签，空槽照常展示。
- **边界样本集**：`financial_rag/eval/golden/hot_news_boundary.json`（来自已暴露误判：对华管制 / 巴克莱调查 / 调查软词误伤 / 内存涨价 vs 概念股大跌 / 多空对冲 / 盘面播报）+ `eval/hot_news_eval.py` 离线对照评分（过滤层 + 分类字段 + 灰区判定），测试锁定。
- **综合排序分（rank，写入原 `heat` 字段）**：五因子数学公式 `rank = 符合度 30 + 影响度 30 + 实时性 15 + 权威度 15 − 二手/噪音扣分 10`，仅用于同槽候选排序（不设门槛，灰区/空槽规则不变）。符合度 = 置信度权重（high 1.0 / medium 0.75 / low 0.45）×（0.6 + 0.1×逐字关键要素数≤3 + 0.1 核心类目录命中）；影响度 = 6×情绪强度 + 2×(独特源数−1)≤6 + 2 硬事件类别（政策/价格/产能/营收/融资）封顶 30；实时性 = 15×exp(−age_h/12)，时间未验证（页面拿不到发布时间/异常）固定半档 7.5，LLM 判旧闻重炒 `recycled` 再 ×0.6；权威度 = 15×权威权重（official 1.0 / finance_media 0.85 / ai_tech_media 0.7 / portal 0.5 / unknown 0.3）；二手扣分：commentary/rumor 扣 6、clickbait 扣 4、primary 不扣。来源权威层级 `authority`、内容性质 `content_type`、旧闻重炒 `recycled` 均由 LLM 分类语义输出（白名单校验，缺失回落 unknown/primary/false），程序只做枚举→权重映射与纯数学加权，不堆关键词表。分项写入 `item.rank_parts`，可读分项串写入 `heat_why`（前端 tooltip 展示）。
- **压时间修复（2026-12-24）**：原文页时间可信度必须区分——时间在 [now−36h, now+6h] 内保留并标 `time_verified=True`；>36h 旧文**保留真实发布时间**并标 `time_verified=False`（不再压成 now 冒充刚发布，自然落选当天池）；无时间/时间异常用抓取时刻占位但标 `time_verified=False`（排序时效固定 7.5，不按 now 满分）。直连快讯/RSS/mock 项默认 `time_verified=True`，聚类内多源时全部验证才为 True。
- **诚实缺席**：某槽无达标样本返回 `item=None` + `reason`，不硬凑。
- **前端提示**：接口只返回标题 + 平台概要，点卡片填入后提示用户打开原文补全全文再分析。**抓取过程交互（2026-12-24）**：`loadHot` 阶段提示（`HOT_STEPS`：抓取权威快讯 → 联网补充 → AI 筛选分类 → 排序选槽，每 3.5s 推进）+ 已等待秒数计时（200ms 刷新）+ 首次抓取时 4 卡骨架屏（复用 `.skeleton`）；首次抓取展示阶段状态条，重抓时保留上一次四条并置为半透明「刷新中」，完成后 toast 带耗时。

### 3.5 追问对话（`/api/chat/*`）

- 5 个端点：会话列表 / 创建 / 详情 / 删除 / `POST /api/chat/followup`。
- `followup` 委托注册工具 `answer_followup`：会话档案组装（`shared/conversation.py`，会话 JSON 持久化在 `state/conversations/`）+ LLM 回答 + L1-L4 防护校验（回答带 `[N]` 引用）。需 `DEEPSEEK_API_KEY`。

---

## 4. 研判复盘：台账、行情与统计

### 4.1 台账模型与口径（`review/verdict.py`）

存储：`data/knowledge_base/source/verdict_ledger.json`（source 层 · 不可再生：人工裁决与行情快照是观测事实），单文件 JSON + RLock + 原子写。

| 维度 | 终局口径 `terminal`（新条目） | 旧短期口径 `reaction_v1`（存量） |
|------|------|------|
| 裁决窗到期日 | `ferment_due_at`（→ `terminal_due_at`） | `due_at` |
| 对账行情快照 | `ferment_price_ref` | `price_ref` |
| `magnitude_check` 所在窗 | `phase="fermentation"` | `phase="reaction"` |
| 过程观察窗 | `verification`（不计对错、不做幅度对照） | 即原裁决窗 |
| `p_big_move` 大波动阈值 | 累计 \|涨跌\| ≥ **3%** | ≥ 1% |

- `record()`：新条目一律 `caliber="terminal"`；`fermentation` 缺失补默认 30 自然日（`source="default"`，criteria 留空不编造兑现判据）；去重只在同口径内复用；建档落 `judgment_trace` / `source_region` / `key_signals` / `impact` 等留证字段。
- **新闻时效 / 存货对冲式投放干扰（`news_meta`，2026-12）**：语义按用户澄清——媒体/公司早已掌握的利好“存货”不按常规节奏发布，重大利空时放出对冲、或市场长期低迷时放出托市（不是同一篇稿子里正反两面）。LLM 核验 `event_time` / `freshness` / `source_grade` / `claim_type` / `hedge_level`（none/mild/strong）/ `hedge_type`（none/counter_negative 对冲利空/market_stimulus 低迷托市/both）/ `hedge_evidence`（原文或系统背景依据摘录）；`_check_news_meta` 全软错规范化，超 20 天且标 `new` 强制回落 `recycled`；语义守门：仅 `verdict=bullish` 可标对冲，`hedge_level` 非 none 必须有 `hedge_evidence`（无依据不折扣），`hedge_type` 非 none 必须有 `hedge_level`。折扣：`recycled×0.6 / rumor×0.5 / anonymous×0.6 / hedge mild×0.85・strong×0.6`（下底 0.3，只打事件项 α 与置信度，不翻转方向）；事件时间回拨起窗（上限 20 天）；**同事件旧闻重炒**（台账已有同事件建档、含已裁决）沿用最早 `window_anchor_date`（`anchor_inherited_from` 记来源，回拨仍在年龄上限内才继承），不重启冷静期。**大利空后短期大利好（系统交叉核验，经验初值待校准）**：`recent_major_negatives` 找近 7 自然日内重大利空建档（含已裁决，排除废弃/同资料），`apply_recent_negative_hedge` 在本条为大利好（bullish+major）时强制 `hedge_level=strong` / `hedge_type=counter_negative`（原托市则 `both`）并在 `hedge_evidence` 追加系统检测依据——折扣×0.6 / `machine_suggest` inconclusive / `news_hedge` 分桶自动生效，不靠 LLM 自觉。
- `_decorate()` 派生：`caliber` / `status` / `days_left` / `ferment_days_left` / `terminal_due_at` / `terminal_days_left`；未裁决且未废弃条目附 `machine_review`（机器预裁决建议，纯派生不落盘）；`caliber` 缺失的旧条目推导为 `reaction_v1`，不回写历史文件。
- 废弃（`deprecate` / `restore`）：人工数据治理标记 `entry.deprecated`（时间 + 原因），派生状态 `deprecated`（优先于 reviewed / due / pending）；废弃条目不进 `summarize` 任何统计（仅 `summary.deprecated` 计数）、不自动补行情 / 机器裁断、不进历史佐证 / 在途前情 / 同资料去重，也不可裁决 / 改窗口（需先恢复）；原记录与证据保留，可恢复。
- 标的：`resolve_target` 反查 `stocks_extended.json` + `STOCK_MAP` → A / HK / UNLISTED / UNKNOWN（不猜代码）。

### 4.2 到期计算与行情验证

- `compute_due(created_at, window, calendar, max_days)`：`calendar` 精确加天数；`trading` 用交易日历（`market.trading_calendar`，指数 K 线行反推）数真实交易日；`user_feed` 覆盖到期日 → 精确；mock 日历 / 无日历 → `ceil(days*7/5)+1` 近似 + `due_is_estimate` 标记。`max_days` 默认 60（过程观察窗），终局窗传 `_TERMINAL_MAX_DAYS`（固定 30）。
- 行情来源：`chart/market.py` 用户每日 feed → mock 兜底，显式标 `data_source`。feed 文件 `data/market/market_daily.json`（指数 OHLCV + 两市成交额，按日期 upsert）。
- 自动同步：`chart/market_sync.py` 用同花顺官方金融数据 API（`fuyao.aicubes.cn`，需 `HITHINK_FINANCE_API_KEY`）抓指数/ETF 日线 + 两市成交额（上证指数 + 深证综指成交额之和；volume 股÷100→手、turnover→amount 元）→ `append_index_rows` / `append_turnover_rows` 写入同一 feed；`web.py` 后台线程启动补录 + 每 5 分钟轮询（交易日 15:05 后每日同步一次；`MARKET_AUTO_SYNC=0` 可关）；另有 `POST /api/market-feed/sync` 与 `python -m financial_rag.chart.market_sync`。盘中不采今天半截 bar、未变化行不重写。
- `POST /api/verdicts/{id}/price-ref` → `fetch_verdict_price_ref`（`phase=reaction|fermentation`）补到期行情快照。
- `POST /api/verdicts/{id}/window` → `update_window(target=observation|terminal)`：缺省按条目口径，终局窗固定自然日、固定 30 天，留 `original_fermentation` 作证；人工裁决拒改；机器收集裁决改窗即作废待重收。
- `POST /api/verdicts/auto-adjudicate` → `auto_adjudicate_verdicts`：到期未裁决自动补当前口径行情 + 自动收集机器裁决（同步 def 进线程池）。

### 4.3 机器裁决与人工裁决

- `machine_suggest(entry)`（派生建议 `machine_review`）：仅对已到期未裁决条目给建议——方向相反 → `wrong`；方向一致且落在预期区间 → `correct`；幅度低于预期近端 → `unfermented`；超出预期远端 ≤2× 远端仍 `correct`（basis 记 `overshoot_ratio`）、>2× 远端 → `inconclusive`（可能含市场 beta，机器不判对，交人工）；`hedge_level=strong`（明显存货对冲式投放：重大利空时放存货对冲/低迷市放存货托市）→ `inconclusive`（信号被削弱，机器不判方向对错，交人工）；中性 → `inconclusive`；同链 override → `superseded`；行情不可用 / mock / 窗口未走完 → `verdict=None` + 诚实原因。
- `collect_machine_reviews()`（挂 `auto-adjudicate`，前端打开台账静默触发）：到期 + 窗口走完 + 真实行情 → 用 `machine_suggest` 落盘 `review`（`source="machine"`，`note`=裁断理由，`machine_basis`=证据快照）；mock / 窗口未走完 / 证据不足诚实跳过，不硬判。
- 人工裁决 `save_review`（`POST /api/verdicts/{id}/review`）：`correct` / `wrong` / `inconclusive` / `unfermented` / `superseded`；落 `source="human"`（优先级最高，可覆盖机器裁决并留 `overrode_machine`）；`confirm_machine` 留痕机器预裁确认。

### 4.4 事件链与黑天鹅熔断（v3 单事件链模型）

- 分析时 `find_active_related` 全量注入在途前情（不预筛，相关性由 LLM 判）→ `chain_relation`（reinforce / weaken / override / independent）→ 建档落 `chain` + 被关联条目 `chain_links` 反向链接；override 不自动关闭旧条目（机器仅给 superseded 建议，人确认）。
- 人工 link / unlink（`POST|DELETE /api/verdicts/{id}/chain`）兜底，已裁决条目也可关联（不影响命中率）。**事件关系（前情 / 后续 / `combined_view` 综合看法）仅作文字说明，不参与预测带计算**；`_decorate` 的 `chain_plan` 恒为 `None`，`graph.js` / `verdict.js` 每条研判按自身锚点 / 窗口独立画带，不再跨事件合成。
- **自动成链（读取时派生不落盘，`_compute_guards`）**：高影响事件（`verdict_grade=="major"` 且非废弃 / 非黑天鹅 / 非熔断作废）= 链头（`chain_start=True`），开启一条链；一般 / 低影响条目若建档时刻落在某条链头闭环周期（链头建档 → 链头终局到期日 `_adjudicate_due`）内（链头建档时刻 ≤ 本条建档时刻，且本条建档日 ≤ 链头闭环截止日），自动并入覆盖它的最近一条链成为链成员（派生 `chain_id` 链头 id / `chain_role` `head\|member\|""` / `chain_end` 链尾 = 链头闭环截止日）；链尾即链头闭环周期；下一个高影响事件另起新链；不在任何链头周期内的一般 / 低影响条目与废弃 / 黑天鹅 / 熔断作废条目不进任何链（三字段置空）。
- **黑天鹅（LLM 判 + 人工可标 🌊）**：分析输出 `black_swan: {is_black_swan, reason}`（`_check_black_swan` 软校验，false 归一 `None`）→ `record()` 落 `entry["black_swan"]={is_black_swan, reason, source:"llm", marked_at}`；人工 `POST|DELETE /api/verdicts/{id}/black-swan`（`mark_black_swan` / `unmark_black_swan`，`source:"human"`，重析刷新时人工标记优先保留）。黑天鹅本身不开启链、不进任何统计、不自动裁断 / 注入分析。
- **熔断保护（`_compute_guards` 派生，只增不减粘性）**：对每个非废弃黑天鹅 S（建档时刻 D=S.created_at）——(a) 黑天鹅时在途：建于 D 之前、未裁决、自身裁决窗到期日 ≥ D；(b) 熔断期内新建：D < 建档 < 重启点（重启点 = 最早一条建于 D 之后、非废弃 / 非黑天鹅的 major 条目，无则 D 之后全部）→ 标 `circuit_breaker=True`（`circuit_breaker_by` 记首个命中的黑天鹅 id，多黑天鹅取并集），不进统计 / 裁断，直到下一条高影响事件重新开始。
- **排除与写保护**：`_active_entries` 排除 deprecated / 黑天鹅 / 熔断作废 → 接入 `summarize` 全部统计与同类基率、`find_similar_verdicts`、`find_active_related`；`summarize` 单列 `deprecated` / `black_swan` / `circuit_breaker` 计数；`save_review` / `update_window` 对黑天鹅与熔断作废抛 `ValueError`；`collect_machine_reviews` 跳过；`machine_suggest` 早退 `verdict=None`；`auto_adjudicate_verdicts` 的到期清单同样跳过。

### 4.5 口径分列统计（`summarize`）

顶层 `hit_rate` / `calibration` / `magnitude` 一律为 `None`；统计读 `by_caliber.terminal` 与 `by_caliber.reaction_v1`（废弃 / 黑天鹅 / 熔断作废条目不进任何统计，只在 `summary.deprecated` / `summary.black_swan` / `summary.circuit_breaker` 单列计数）：

- **命中率** = `correct / (correct + wrong)`；`inconclusive` / `unfermented` / `superseded` 单列不进分母，无裁决时为 `null`。
- **裁决来源分列**（`review_sources`）：`human`（含存量无 source）/ `machine`（自动收集），两者均计入命中率；前端显式标注「人工 X · 机器收集 Y」，机器收集裁决标注「可改判」。
- **概率校准**：Brier + 可靠性分箱，只用已兑现样本；`p_big_move` 阈值按口径取（终局 3% / 旧 1%）；样本为空 `brier=None`。
- **幅度对账**（`magnitude_stats`）：只统计裁决窗走完且有 `magnitude_check` 的样本；`bias_pct` = 「实际 − 预期区间中值」按判断方向归一后的中位数；mock 样本计入但由 `data_source` 标记。
- **里程碑对账**（`milestone_stats`，挂 `by_caliber.<cal>.milestones`）：按观察窗显式取快照（reaction → `price_ref` / terminal → `ferment_price_ref`，仅终局口径出 terminal 窗）；`reached` = 该窗到期已过的条目数，`n` / `in_range_rate` / `bias_pct` / `n_mock` 只统计窗口走完样本；过程窗区间命中率即数据化胜率，无样本全 `null`。
- **买卖点对账**（`trade_stats`，挂 `by_caliber.<cal>.trades`）：建档锚点进、区间远端止盈、锚点 ∓5% 止损（经验初值待校准）；按收盘价逐日先到先判：`hit` 先触目标 / `stopped` 先触止损 / `miss` 到窗未触 / `pending` 进行中，首触及胜率 = `hit/(hit+stopped+miss)`；第二口径窗末守住 `hold` / `fade` 另算 `hold_rate = hold/(hold+fade)`（旧快照无 `hold` 不进分母）；`max_adverse_pct` 落窗内最差收盘不利偏移供校准止损。
- **行情分档 × 回调判别**（`regime_stats`，挂 `by_caliber.<cal>.by_regime`）：窗末累计涨跌落 ±1% 中性带或 `uncertain` → `uncertain`（不进 `tv_hit_rate` 胜负分母），`trend_view_check` 另记 `path_min_pct` / `path_max_pct` 供复核。
- **手段 breakdown**（`means_stats`，挂 `by_caliber.<cal>.by_means`）：七维分桶（KB 命中 / 零命中弃权 / 无 trace、置信度档、事件类型、强度档、是否降级、新闻时效 `news_lag` d0/d1_3/d4_20/gt20/unknown、存货对冲式投放 `news_hedge` none/mild/strong/unknown），每桶 `n` / `reviewed` / `hit_rate` / `mag_n` / `in_range_rate`；依赖建档落盘的 `judgment_trace` 与 `news_meta`，旧条目无字段归 `no_trace` / `unknown` 单列。
- **地域对比**（`region_stats`，挂 `by_caliber.<cal>.by_region`）：按 `source_region`（domestic / international / unlabeled）分桶，每桶 `n` / `bullish_ratio` / `reviewed` / `hit_rate` / `mag_n` / `in_range_rate`；旧条目无标记归 unlabeled 单列不回填。
- **注入 prompt 的同类基率**（`base_rate` / `find_similar_verdicts`）：按口径分列渲染，优先终局口径，终局无样本时回落旧口径并显式标注「幅度勿与终局累计直接对比」。

### 4.6 前端展示约束

- 时间线（`graph.js`）：点位序列取自 `GET /api/market/index`（feed → mock 兜底，显式标 source）；无锚点不画目标带；建档后无行情画「行情待登记」区，绝不补造点位；不画当日涨跌幅；里程碑旗标带同口径历史区间命中率（仅有样本时显示）；可导出 / 复制当前状态 SVG；已废弃研判不画入时间线；v3 自动成链：下拉与图以链为单位（链头代表整条链，成员 id 归一到链头），目标带按链头自身锚点与窗口绘制（不跨事件合成、不求和）；图上画链条区间（链头建档 → 链尾闭环日）+ 链成员建档旗标 + 链条闭环旗标；建档日旗标区分链头 / 黑天鹅 / 熔断作废；事件关系（前情 / 后续 / 综合看法）仅作文字说明。
- 复盘（verdict.js）：卡片展示四维影响 / 关键信号（旧条目缺字段只展示已落盘内容，不补造）、手段构成、事件关系（仅文字说明）；v3 自动成链按链分组展示：同一链卡片聚在一起，链组头带（链头 / 链尾闭环日 / 成员数）→ 链头主卡 → 带竖轨缩进的链成员卡（成员按建档时间升序，链组任一有效条目到期未裁则整组浮顶，其余按链头建档时间倒序）；徽标标链头 / 链成员（成员标所属链头链接与链尾闭环日），黑天鹅 / 熔断作废徽标，卡片可人工标记 / 取消黑天鹅 🌊；黑天鹅与熔断作废条目不进待裁决计数与自动裁断、仅在「全部」筛选可见（不计统计）。
- 深度分析（`analyze.js` + `az_trend.js`）：结论卡 → 看板（走势主图 + 图注 + 事件次序 / 持仓位置推荐 / 同类事件胜率三卡）→ 吸顶阅读条 → 四段手风琴（「怎么做 · 跟踪细节」只留依据与口径）。走势主图取 `GET /api/market/index?days=140`（近 120 交易日 + 未来窗，叠加预判区间带 / 目标位 / 需观察节点 / 过程观察窗 / 闭环节点旗标，同日节点去重，图注显式标 mock）；持仓位置推荐前端镜像 `verdict_tools._trade_check/_position_pct` 同规则（锚点取最新收盘，中性 / 无幅度 / 无行情只给原因不给数字）；同类事件胜率读 `base_rate`（样本不足标 warn，幅度中位只在当前口径里读）。

### 4.7 重大性拦截观察簿（`judge/intercept.py`）

被重大性门槛拦下的新闻不入研判台账，但「拦截是否精准」不能只靠感觉：深度分析页底部「拦截观察」展示全部被拦信号，到期用真实行情回验，为后续校准门槛积累样本。

- **存储**：`data/knowledge_base/source/intercept_ledger.json`（source 层 · 不可再生：拦截时判定与后续行情观测是观测事实），单文件 JSON + RLock + 原子写，与 verdict_ledger 同模式。
- **留档 `record()`**：拦截时的 `materiality`（语义重大性：置信度 / 影响面 / 依据，离线降级为分数 / 门槛；原因 / 事件类型）+ `gate` 决策全貌（policy / source / reason / flipped / rule / llm / final / mismatch）+ 判定方向 / 置信度 / 摘要前 300 字 / 指纹 / 地域 / 市场分档；去重口径同 verdict（精确指纹 + 10-gram shingle 包含度 ≥ 0.55），同资料重析复用既有条并保留首次拦截日锚点（`reanalyze_count+1`）。
- **窗口观测 `_observe()`（读取时派生，不落盘）**：拦截日起 30 自然日（与终局结算窗同口径），锚点 → `min(截止日, 真实 feed 最新交易日)` 科创50 累计涨跌；窗走完且 |涨跌| ≥ 3%（与终局 `p_big_move` 阈值一致）→ `suspected_miss`（疑似误杀）；窗走完未达 → `cleared`（拦截成立）；窗未走完 → `observing`（已现大波动标 `early_warning`）；真实 feed 缺席 → `no_data` 诚实给原因（mock 永不参与）。
- **汇总 `summarize()`**：走完数 / 疑似误杀数 / 拦截成立数 / 观察中 / 缺席数 / 大波动率（只统计窗走完样本）。
- **端点**：`GET /api/analyze/intercepts`（前端「深度分析 → 拦截观察」卡片消费）；`POST /api/analyze/news` 非重大时返回 `intercept_id`。

---

## 5. API 一览（27 个端点）

| 模块 | 方法 路径 | 用途 |
|------|-----------|------|
| `analysis_router` | `GET /api/config` | 前端启动配置（模型 / 工具数 / Agent 数 / mock / kb_status / init_errors） |
| | `GET /api/analyze/hot-quad` | 今日 AI·芯片热门四条（`?refresh=1` 重抓） |
| | `GET /api/analyze/intercepts` | 重大性拦截观察簿（被拦信号留档 + 科创50 30 日窗口观测，只读真实 feed） |
| | `POST /api/analyze/news` | 新闻研判主入口（text / query / source_region） |
| `chat_router` | `GET` `POST /api/chat/sessions`；`GET` `DELETE /api/chat/sessions/{id}` | 追问会话管理 |
| | `POST /api/chat/followup` | 追问（委托 `answer_followup` 工具） |
| `verdict_router` | `GET /api/verdicts?status=&limit=` | 台账列表 + 统计（每条附 v3 派生标记 is_black_swan / circuit_breaker / chain_start 与自动成链 chain_id / chain_role / chain_end；chain_plan 恒为 None；全量口径不受筛选影响） |
| | `GET /api/verdicts/{id}` | 条目详情（status / days_left / terminal_* 读取时派生） |
| | `POST /api/verdicts/auto-adjudicate` | 到期自动补行情 + 自动收集机器裁决 |
| | `POST /api/verdicts/{id}/price-ref` | 补到期行情快照（phase=reaction\|fermentation） |
| | `POST /api/verdicts/{id}/review` | 人工裁决 / 确认机器预裁 |
| | `POST /api/verdicts/{id}/window` | 改观察窗 / 终局窗 |
| | `POST` `DELETE /api/verdicts/{id}/chain` | 人工关联 / 解除前情 |
| | `POST` `DELETE /api/verdicts/{id}/deprecate` | 废弃 / 恢复条目 |
| | `POST` `DELETE /api/verdicts/{id}/black-swan` | 人工标记 / 取消黑天鹅（触发熔断保护派生） |
| `data_router` | `GET /api/data-layer` | 数据层全景（存储归属 / 数据流 / 元数据覆盖率，严格只读） |
| | `GET /api/market/index` | 指数点位序列 + 交易日历（只读，供时间线） |
| | `POST /api/market-feed` | 行情每日登记（指数 OHLCV + 两市成交额，按日期 upsert） |
| | `POST /api/market-feed/sync` | 同花顺官方金融数据自动同步最近交易日 |
| `kb_router` | `GET /api/kb/status` | 知识库状态（顶栏 / 概览） |
| | `GET /api/kb/history` | 历史存量学习记录（前端已不消费，保留兼容） |

端点计数：analysis 4 · chat 5 · verdict 12 · data 4 · kb 2 = 27。

---

## 6. 调度、Agent 与工具

### 6.1 执行语义

- **AgentContext**：`raw_input` / `parsed_data` / `extracted_features` / `intermediate_findings` / `final_answer` / `metadata`，Agent 间唯一数据通道。
- **context_updates 合并规则**（`orchestrator._apply_updates`）：dict 字段 merge、list 字段 extend、标量覆盖；未知 key 落入 metadata。
- **主入口不走 AgentRouter**：`analysis_router._run_analysis_via_agent_chain` 每请求新建 orchestrator 并显式 `set_pipeline(["AnalysisAgent","ScaffoldAgent"])`、`metadata={"intent": "news", ...}`；`orchestrator.execute` 只按 `self.pipeline` 顺序执行。`AgentRouter` 作为意图→链映射保留在 `orchestrator.agent_router`（Web 当前无自由查询入口）；研判台账 / 复盘端点直调 verdict 工具，不走 Agent 链。
- **ScaffoldAgent 通用接口**：上游经 metadata 传 `scaffold_structured`（终态结构化输出）/ `scaffold_stats`（assessment_stats）/ `scaffold_materiality`（可选）/ `scaffold_source_text` / `scaffold_source_items` / `scaffold_mode`（"rag" | "analysis"）/ `scaffold_text` 即可接入脚手架体检与防幻觉校验。

### 6.2 Agent 清单（3 个，`agents/`）

| Agent | 职责 | 调用的工具 |
|-------|------|-----------|
| IngestionAgent | 文件/文本/目录摄取，清洗 + 门控 + 分类 + 元数据 | extract_document_metadata, detect_document_type, parse_pdf_file |
| AnalysisAgent | 按 intent 分发 4 条工具链，渲染 Markdown | news（Web 主线）：analyze_news_deep → render_analysis_markdown；kline：analyze_kline → generate_kline_analysis；event_impact：fetch_date_events ‖ fetch_kline_context → assess_event_impact → render_analysis_markdown；report/general：extract_financial_metrics ‖ extract_entities → generate_search_queries → score_extraction_quality → synthesize_report → render_analysis_markdown |
| ScaffoldAgent | 脚手架强化：AI 输出契约/证据/一致性/降级审计 + 防幻觉（链末端，零 LLM 审计） | audit_analysis_scaffold ‖ check_hallucination |

（‖ = ThreadPoolExecutor 并行调用）

### 6.3 意图 → Agent 链映射（`core/agent_router.py`）

| intent | 触发 | 链 |
|--------|------|----|
| kline | 走势 / MACD / 涨跌… | Analysis → Scaffold |
| event_impact | 利好 / 利空 / 大事… | Analysis → Scaffold |
| report | 财报 / 营收 / 净利润… | Ingestion → Analysis → Scaffold |
| news | 新闻 / 资讯 / 公告… | Ingestion → Analysis → Scaffold |
| general | 兜底（`_DEFAULT_CHAIN`） | Ingestion → Analysis → Scaffold |

链的真实区分度只有「是否带 Ingestion」；行为差异由 `metadata.intent` 驱动 AnalysisAgent 内部分发（`_run_kline_chain` / `_run_event_chain` / `_run_deep_news_chain` / `_run_extraction_chain`）。

### 6.4 工具清单（24 个 / 9 个工具模块 / 3 分类，`tools/`）

| 分类 | 数量 | 工具 |
|------|------|------|
| analysis | 15 | analyze_news_deep, analyze_kline, generate_kline_analysis, assess_event_impact, synthesize_report, render_analysis_markdown, audit_analysis_scaffold, check_hallucination, score_extraction_quality, answer_followup, record_news_verdict, fetch_verdict_price_ref, review_news_verdict, link_verdict_chain, unlink_verdict_chain |
| data | 4 | fetch_date_events, fetch_kline_context, fetch_kline_report, parse_pdf_file |
| extraction | 5 | extract_document_metadata, detect_document_type, extract_financial_metrics, extract_entities, generate_search_queries |

模块结构（`core.py` 基础设施 + `__init__.py` 门面）：
- **data/**：kline_tools
- **analysis/**：analysis_tools / event_impact_tools / report_tools / scaffold_tools / scoring_tools / conversation_tools / verdict_tools
- **extraction/**：extraction_tools / document_parse_tools

LLM 依赖经 `llm/hook.py` 全局单点绑定：`create_financial_registry()` 启动时 `bind_llm(llm)`，工具内 `bound_llm()` 取实例、`llm_call` / `llm_json` 统一调用（显式 `llm=` 优先，无 LLM 返回 None）；verdict_tools 无 LLM 依赖。

### 6.5 护栏与质量校验统一入口

- `guard/service.py` 的 `ReliabilityService` 是唯一入口：source 归一 + mode 显式传参 + `check` + **空输入显式 `skipped`**（`empty_answer` / `no_sources`，不再 `return {}` 静默消失）。所有调用点（scaffold_tools / analysis_router / conversation_tools）必须经由它，禁止直接实例化 `HallucinationGuard`，保证同一输出走任何入口分数可复现。
- **guard 链路保护（2026-12）**：guard 是增益不是主链依赖——`serialize_guard_result` / `ScaffoldAgent` 的 `check_hallucination` / `_run_hallucination_check` / `_extract_hallucination` 异常或结果缺失，均降级为**显式 `skipped`（`skip_reason=guard_error`，前端显示「未校验（防幻觉校验不可用）」）**，不连累主分析（不再因序列化异常回落 direct service 重跑整条分析）；`audit_analysis_scaffold` 失败降级为无审计报告（`scaffold=None`），也不连累 guard（反之亦然）。
- 引擎侧 `reflector.HallucinationGuard` 运行时 L1-L4 确定性规则层恒跑（零 LLM、毫秒级、全软错不阻断）；旧 L5/L6 LLM 层与离线 RAGAS judge 已删除。
- 诊断明细经 `serializer` 白名单透出；前端默认只展示「可信度 高/中/低 + 未核实条目」，层得分 / 计分公式折叠在「校验明细」里。
- **新闻解读页隐藏可信度与融合置信度展示**（置信度展示易误导；后端仍四层恒跑、仍计算 confidence 并写台账，研判复盘页与追问照常展示）。

---

## 7. 领域主线包与基础设施

产品主线按「筛新闻 → 判涨跌 → 出图 → 依据 → 复盘」组织为六个包，每个包的 `__init__.py` 都有导览：

| 包 | 步骤 | 文件 |
|----|------|------|
| `pick_news/` | ① 筛选新闻 | `hot_news.py` · `rss_fetcher.py` |
| `judge/` | ② 判别涨跌幅 | `analysis.py` · `analysis_contract.py` · `assessment.py` · `assessment_fallback.py` · `judgment/` · `intercept.py` |
| `chart/` | ③ 出图（后端作图供数） | `market.py` · `market_sync.py` |
| `evidence/` | ④ 依据 | `analysis_context.py` · `context_builder.py` · `persistence.py` |
| `review/` | ⑤ 复盘回流 | `verdict.py` |
| `shared/` | 共享资产与支撑 | `lexicon.py` · `calibration.py` · `conversation.py` · `data_layer.py` |

### 7.1 `judge/judgment/`（自研评判机制，零 LLM、零网络）

`__init__.py` 薄门面 re-export；子模块：

- **assets.py**：硬口径常量与规则资产——`MATERIALITY_THRESHOLD=40`（仅 `rule_only` 离线降级门槛）、`MAGNITUDE_CAP=20.0`、`W_KB=0.2 / W_SELF=0.8 / W_RULE_IN_SELF=0.5`、12 类事件白名单（中英双语关键词，`llm_primary` 主链路不参与、仅 `rule_only` 降级使用；英文词带字母边界防子串误命中）+ 指数幅度经验基线区间、`load_star50()`（只做指数元信息与词典注入）。
- **rules.py**（`rule_only` 离线降级用规则）：`classify_event`（标题 / 导语命中 ×3 + 正文边际递减封顶 3）/ `score_materiality`（板块级事件裸命中即过；其他白名单事件需量化数据或行业级措辞；澄清·否认·传闻语境 −25；盘面行情涨跌幅句与行情类 metric 键不计量化硬分但保留为二级参考——`_grade_information` 三级分级（一级事件硬数据计量化分；二级带数字盘面行情句/行情指标键不计硬分，经 `info_tiers` 注入 prompt 供预期差/已定价参考；无数字盘面情绪归无效噪音），产业量价仍计分）/ `transmission_factor`（板块级 1.0 / 多项硬数据 0.8 / 单项硬数据或行业级措辞 0.6 / 其余 0.5）/ `score_kb_support` / `score_rule_quality` / `llm_confidence_score` / `detect_contradiction` / `confidence_label`。
- **magnitude.py**：`rule_magnitude(event_type, verdict, materiality, uncertainty, grade, window_factor=1.0)`——方向性区间非对称（下限承诺方向恒 0.65×中心，上限随不确定度放宽 0.4c→0.8c；中性对称 ±0.3(1+u)）；grade 乘数 major 2.0 / moderate 1.0 / minor 0.55；`window_factor` 缺省 1.0，非法/非正回落 1.0。另有 `kb_magnitude`（零命中不校准）与 `normalize_llm_magnitude`（非法/越界丢弃，不截断成看似合理的数字）。
- **synthesize.py**：融合总装。重大性策略：`llm_primary`（默认）只认 `materiality_view` 语义视图（`is_material` / `confidence`→`intensity_score` / `impact_scope`→传导；无视图诚实降级 `llm_missing_view` 不给幅度）；`rule_only` 仅无 LLM 离线降级。终局锚定：`window_factor = min(3.0, sqrt(终局自然日 / 7))`，终局天数取 `structured.fermentation.horizon_days`、缺失回落 30；`star50_impact.horizon_days / horizon_type` 取自终局窗；`magnitude_basis` 明示窗口系数为经验设定；`trace.magnitude` 记 `window_factor` / `terminal_days` / `grade_factor`；`gate_mismatch` 仅 `rule_only` 产生（`llm_primary` 恒 None）。
- **action.py**：`build_action_plan`——关注窗口 / 兑现条件 / 离场条件三段式操作节奏参考（纯规则、不含价位、不编造日期）；未达重大门槛或方向中性 → 诚实缺席返回 `None`。

### 7.2 `judge/analysis*`（新闻研判编排）

- **analysis.py**：编排入口 + 门面 re-export。
- **assessment.py**：LLM 评判引擎（JSON 主路径 + 修复一轮 + free-text 降级）。
- **assessment_fallback.py**：降级解析器 + 规则兜底 + prompt 截断（`_PROMPT_TEXT_LIMIT` 单一截断真相源）。
- **analysis_contract.py**：输出契约校验（全软错）——verification / fermentation / next_node / star50_impact / probabilities / verdict_grade。
- **analysis_context.py**（`evidence/analysis_context.py`）：prompt 上下文构造（star50 / 历史佐证 + 基率 / 在途前情 / 市场环境）+ `build_full_analysis_text`（API Guard 与 ScaffoldAgent 共用的唯一文本真相源）。
- 另有 **conversation.py**（`shared/conversation.py`，追问会话）与 **persistence.py**（`evidence/persistence.py`，KB / 元数据 / 学习记录持久化）；**context_builder.py**（`evidence/context_builder.py`，证据 grounding 统一组装，同一份同时供 LLM 与 Guard 打分，产出 ContextAssemblyTrace；追问通路在用）。

### 7.3 `review/verdict.py` · `judge/intercept.py`

verdict 见 §4；intercept（重大性拦截观察簿）见 §4.7。

### 7.4 `chart/market.py` · `market_sync.py`

- `market.py`：指数行情 + 两市成交额，用户每日 feed → mock 兜底，显式标 `data_source`；交易日历由 K 线行反推；`market_environment` 产出 regime 分档 / turnover / index_volume / external 供研判增强。
- `market_sync.py`：同花顺官方金融数据自动同步（`fuyao.aicubes.cn`；指数走 `/api/a-share-index/prices/historical`，ETF 走 `/api/fund/market/historical`；需 `HITHINK_FINANCE_API_KEY`）——只写已收盘交易日、未变化不重写、失败不阻断服务。当前限制：Tushare 全接口无权限，同花顺指数历史仅近 5 年、无分钟 K；源非实时。

### 7.5 `pick_news/hot_news.py` · `shared/lexicon.py` · `shared/calibration.py`

- **hot_news**：今日热门四条（详见 §3.4）；边界样本集与离线对照评分见 `eval/`（`hot_news_eval.py` + `golden/hot_news_boundary.json`）。
- **lexicon**：关键词 / 公司名 / 行业名语义词表统一配置（读 `data/dictionaries/lexicon.json`），加词只改 JSON；`llm_primary` 主链路不再消费（仅 `rule_only` 离线降级与热门四条兜底）。
- **calibration**：数值口径统一配置。

### 7.6 `shared/data_layer.py`

纯加层、零侵入只读巡检：`STORE_REGISTRY`（存储归属 / 路径 / 可否再生 / 重建来源）+ `FLOW_MAP`（基于真实写入调用链的「操作 → 落库」数据流）+ `inspect_live_state` + `metadata_coverage`。硬约束：严格只读，不写任何文件、不触发重建，独立于 `app_state._state`，服务启动前也可用；路径运行时从 config 派生。`GET /api/data-layer` 返回全量，前端正文只展示金融真相源与行情登记，其余收进「其他基建」折叠。

### 7.7 `retrievers/`（仅 jieba 领域词注册，混合检索已移除）

2026-12 移除混合检索主链路（BM25 / Chroma 向量 / RRF 融合 / Rerank / 切分 / 预处理 / 索引持久化）。目录仅保留现役通路仍在消费的 2 个模块：`dictionaries.py`（内置 jieba 领域词 `JIEBA_FINANCE_WORDS`）+ `dictionary_registry.py`（把内置词与 `data/dictionaries/*.json` 的 `jieba_words` 键合并注入 jieba，供 Guard L1 来源锚定分词；`judgment.load_star50()` 运行时追加成分股名）。事件/情绪/公司名等语义词表统一在 `data/dictionaries/lexicon.json`（见 `shared/lexicon.py`），标的解析映射在 `stocks_extended.json`（见 `review/verdict.py`）。证据 grounding 组装（`context_builder.py`）已移至 `evidence/context_builder.py`（同一份同时供 LLM 与 Guard 打分，产出 ContextAssemblyTrace；追问通路在用）。

### 7.8 `llm/` · `prompts/` · `observability/`

- **llm/**：`DeepSeekLLM`（`dashscope_client.py`，兼容别名 `DashScopeLLM`）+ `LLMCaller`（重试 / 缓存 / JSON 平衡括号解析）+ `hook.py`（全局单点绑定 `bind_llm` / `bound_llm`，统一调用封装 `llm_call` / `llm_json`，显式 llm 优先、无 LLM 返回 None）。主模型 `deepseek-flash`（`LLM_MODEL` 可覆盖，主链路走 `cfg.llm.model`；`LLM_BASE_URL` 默认 `https://api.deepseek.com`）。Chat 走 DeepSeek OpenAI 兼容端点（httpx，代码内 `enable_thinking` 默认关，请求时翻译为 `thinking: {"type": "disabled"}`，防思考模型 reasoning 吃掉 max_tokens 致 JSON 截断）。DeepSeek 仅提供 Chat（含 function calling）：无 Embedding / Rerank / 联网搜索；`hot_news._collect_web` 无联网能力时自动跳过。
- **prompts/**：全系统 LLM prompt 唯一来源，按场景拆分为同目录子模块（`extraction` / `synthesis` / `followup` / `playbooks` / `assessment` / `hot_news`），`domain.py` 为兼容薄门面，`__init__.py` 聚合导出保证 `from financial_rag.prompts import X` 不变；占位符与输出 schema 由 `tests/test_prompts_contract.py` 锁定。含 `EVENT_REASONING_FRAMEWORK` / `NEXT_NODE_PLAYBOOK` / `TERMINAL_PLAYBOOK` 三套按事件类型渲染的常识清单（常识候选非事实，禁编造日期）。
- **observability/**：`tracing.observe_span` 收口 Phoenix/OpenInference 埋点（默认关闭走 no-op，未装 OTLP 导出器不报错）；覆盖 LLM 调用；挂载在 `core/factory.setup_environment`；Phoenix 隔离在独立 `.venv-obs`。

### 7.9 `datasources/`

`tushare_client`（K 线 / 技术指标 / 标的搜索）+ `mock_data`（无 Key / 无权限兜底，显式标 `data_source`）。新闻抓取源（AI/科技媒体 RSS 热门源 + 同花顺 / 新浪 / 东财新闻供事件检索）已移至 `pick_news/rss_fetcher.py`。

---

## 8. 数据与存储

### 8.1 分层（`data/knowledge_base/`，路径由 `config.kb_dir` 派生，详见 `data/README.md`）

| 层 | 性质 | 内容 |
|----|------|------|
| `source/` | 真相源 · 不可再生 · 入库 | `kb_docs.json` / `news_metadata.json` / `news_archive.jsonl` / `verdict_ledger.json` / `intercept_ledger.json` |
| `state/` | 运行状态 · 可删 · 不入库 | `stats.json` / `.kb_version` / `conversations/` / `learning/` |

> 旧 `index/` 派生索引层已随 2026-12 混合检索移除，目录不再创建。

另有：

- **行情 feed**：`data/market/market_daily.json`（指数 OHLCV + 两市成交额，按日期 upsert；独立于 KB 分层，是复盘指数验证与时间线的真实源）。
- **词典资产**：`data/dictionaries/`——`lexicon.json`（语义词表：12 类事件关键词与幅度基线 / 板块级措辞 / 未落地（moot）·澄清语境 / 热门兜底 AI·地域·情绪词 / 降级启发式正负词，由 `shared/lexicon.py` 直接读取；主链路不参与、仅 `rule_only` 离线降级与热门兜底使用）、`stocks_extended.json`（`review/verdict.resolve_target` 标的解析 名→ts_code 映射 + 同义词组）、`star50_members.json`（成分股 + meta 诚实口径 `authoritative=false`；`judgment.load_star50()` 只取指数元信息并把成员名运行时注入 jieba，不参与重大性计分与传导系数）。`dictionary_registry.load_external` 只读取各 JSON 的 `jieba_words` 键（领域词热扩展）。
- **输入区**：`data/financial/`（人工资料目录，代码只读不写；旧数据管理入口已下线）。

### 8.2 写入与一致性

- 研判建档 / 裁决 / 行情快照写 `verdict_ledger.json`（单文件 + RLock + 原子写）；非重大拦截留档写 `intercept_ledger.json`（同模式，窗口观测读取时派生不落盘）。
- 行情 feed 唯一写入口为 `POST /api/market-feed`（及内部 `market_sync`）；数据层页签可手工登记兜底。
- `shared/data_layer.py` 只读巡检各存储计数 / 大小 / mtime 与元数据覆盖率，不写任何文件。

---

## 9. 前端

- `index.html` + `app.js`（Vue 3 CDN，全局 reactive store + `<keep-alive>` 动态面板；面板切换由 `store.panel` 驱动，各面板 `onActivated` 自行刷新，跨面板联动走 store）。
- 13 个 ES 模块：`analyze` / `az_trend` / `verdict` / `graph` / `data_layer` / `overview` / `chat` / `chain` / `quality` / `render` / `ui` / `store` / `api`；无构建步骤。
- 导航（`app.js` NAV）：核心研判（深度分析 / 研判复盘（带已到期计数）/ 时间线）→ 数据（数据层）→ 支撑工具（系统概览）；`store.panel` 默认 `'analyze'`。
- 顶栏：知识库状态徽章、元数据计数、MOCK 标识、模型信息；健康横幅展示初始化错误（critical / warning）。
- 静态资源 `RevalidateStaticFiles` 强制 `Cache-Control: no-cache`（回源 304），避免前端重构后老访客看到旧资源。
- 各页签功能见 §5 端点表与 `static/modules/overview.js`。

---

## 10. 运行、配置与质量保障

### 10.1 启动

```cmd
uv sync --extra dev
.venv\Scripts\activate.bat
python -m financial_rag.main web          # http://127.0.0.1:8000（默认命令）
```

`financial_rag/web.py` 启动时后台线程做 `_ensure_init()`，并按 `MARKET_AUTO_SYNC != "0"` 启动行情自动同步线程。

### 10.2 环境变量

| 变量 | 默认 | 说明 |
|------|------|------|
| `DEEPSEEK_API_KEY` | 空 | DeepSeek API 凭证（LLM Chat）；无 Key 时研判走规则离线降级（rule_only）、追问不可用 |
| `LLM_MODEL` | `deepseek-flash` | 主模型 |
| `LLM_BASE_URL` | `https://api.deepseek.com` | DeepSeek 兼容端点基址 |
| `TUSHARE_TOKEN` | 空 | Tushare Token（无权限自动回落 mock） |
| `HITHINK_FINANCE_API_KEY` | 空 | 同花顺金融数据 API Key（指数日线自动同步；无 Key 时同步显式失败、feed 不受影响） |
| `MOCK_MODE` | `false` | 数据源 API 全面 mock（LLM 不 mock） |
| `MARKET_AUTO_SYNC` | `1` | `0` 关闭行情自动同步线程 |
| `PHOENIX_ENABLED` / `PHOENIX_ENDPOINT` / `PHOENIX_PROJECT` | `false` / `http://localhost:6006` / `financial-rag` | 可观测性（默认关闭） |
| `WEB_HOST` / `WEB_PORT` | `127.0.0.1` / `8000` | 监听地址 |

### 10.3 测试与评估

```cmd
pytest -q                                 # 385 用例 / 19 个测试文件，离线
pytest -m critical -q                     # P0 命脉快跑（重要性维度，与执行形态正交）
```

- **用例分级**（`pytest.ini`）：执行形态 `unit` / `integration` / `regression` / `slow`，重要性 `critical`；`--strict-markers` + `tests/conftest.py` 收集期门禁（每个用例必须带至少一个执行形态 marker）。
- **Mock 约定**：只 mock 数据源 API（Tushare / RSS / 指数行情）；conftest autouse fixture `_force_local_retrieval` 删除 `DEEPSEEK_API_KEY`（及旧 `DASHSCOPE_API_KEY`），避免误触真实 API，保证确定性、离线、可复现。LLM 仅在测试显式调用时才真实。
- **契约锁**：prompt 占位符与输出 schema 由 `tests/test_prompts_contract.py` 钉死；台账口径由 `tests/test_verdict_ledger.py` 钉死；幅度语义由 `tests/test_judgment_magnitude.py` 钉死。
- **迭代期约定**：不把全量 `pytest` 当改动门禁；需要验证时对正在改的通路做轻量探针（导入 / 冒烟 + 一次性端到端探针）。

### 10.4 架构守卫与 CI

- `scripts/check_agent_delegation.py` 与 `.github/workflows/ci.yml` 的 `arch-guard`：Agent 不直接调用 LLM / API（禁止 `llm.chat` / `HallucinationGuard(` / `tushare_client` 等）→ 强制 `call_tool()` 委托；全量 Python 语法扫描。
- CI 三个 job：`lint`（核心模块导入检查）、`test`（pytest + 覆盖率，`COVERAGE_THRESHOLD=0` 临时值）、`arch-guard`；当前 `workflow_dispatch` 手动触发。

---

## 11. 已知限制与后续路线

### P0 — 影响研判闭环正确性
1. **真实行情源已接入自动同步，但非实时源**：同花顺官方金融数据（指数日线 + 两市成交额）经 `market_sync` 写入 feed（需 `HITHINK_FINANCE_API_KEY`；指数历史仅近 5 年）；Tushare 全接口无权限。盘中不采今日半截 bar。
2. **终局口径全是经验初值、无实测校准**：窗口系数 `sqrt(d/7)` 封顶 3.0、`p_big_move` 阈值 3%、终局窗固定 30 天。台账终局样本积累中，样本充足后再实证校准；局限已写进 `magnitude_basis` 与前端卡片。
3. **操作节奏参考卡口径未同步**（`judge/judgment/action.py`）：关注窗口 / 兑现条件 / 离场条件仍锚短期验证窗，与终局结算口径冲突；且 `star50_impact.horizon_days` 现在是终局天数，`verification` 缺失时会回落成终局窗天数（30）却标成验证窗。

### P1 — 通路跑通后清理
4. **存储迁移 PostgreSQL**（已拍板·待开工）：KB / news_metadata / stats / verdict 均为 JSON 单文件 + RLock + 原子写，整表重写、无跨进程锁；`pyproject.toml` 尚无 psycopg / SQLAlchemy / Alembic。方向：真相源入 PG，未来如需检索索引则缓为可重建派生层，`persistence.py` 换实现留签名。
5. **AnalysisAgent 两条入口未收敛**：Agent 链 / `_run_analysis_via_agent_chain`。
6. **AgentRouter 关键词正则分类 → LLM / Planner 路由**；公司名硬编码正则与 `STOCK_MAP` 双份维护。

### P2 — 历史债（明确降级，不阻塞业务）
7. `orchestrator.history` 无界增长；tool call ID 秒级时间戳会撞。
8. **测试端到端对齐**：当前 272 用例按模块组织，仍待按业务通路对齐端到端。
9. **已清理项（2026-12 留档）**：死代码模块与 20 个僵尸注册工具（46→26）已删除；旧「数据管理」「智能查询」页签、5 阶段 Pipeline 与旧 CLI 子命令已下线（见 §1.3）。
