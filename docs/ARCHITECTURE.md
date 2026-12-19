# FinRAG 架构基准

> **本文件是项目唯一架构文档**（取代已删除的 ARCHITECTURE_CN / AGENT_TOOLS / PROJECT_QA / USER_GUIDE）。
> 纪律：**代码即真理**。本文与代码冲突时以代码为准，并立即修正本文。任何调度层/通路/口径改动必须同步本文件。
>
> **2026-12 重写说明**：预测口径改造为「终局结算」后，旧版以 RAG 检索为主视角的叙事已经失真（把辅助能力当主线写）。
> 本次重写把**研判闭环（新闻 → 终局预测 → 到期裁决）**提为主线，检索/知识库降为辅助能力；章节顺序随之调整，业务通路事实不变。

---

## 1. 项目定位

**重大新闻 → 科创50（000688.SH）终局影响研判**。不是 RAG 产品：知识库只是**辅助证据源**。

### 1.1 预测的定义（2026-12 用户拍板，改造的核心）

预测的是**到终局结算日的累计结果**，不是事件后几天的市场反馈：

- **主预测** = 到终局结算窗截止日的**累计方向 + 累计幅度区间**；裁决与统计只在终局日做。
- **短期反应窗**（`verification`，trading 3-10）降级为**过程观察**：只看市场是否即时定价，**不计对错**、不做幅度对照。
- **终局窗** = `fermentation`（30-180 自然日，缺失补默认 90，固定 calendar），复用到期日 / 行情快照 / 裁决链路。
- **终局幅度** = 短期规则基线 × 窗口系数 `min(3.0, sqrt(终局自然日 / 7))`，封顶 3.0 防撞 `MAGNITUDE_CAP`；经验设定、非实测，明示在 `magnitude_basis`。
- **旧台账零迁移零改写**：口径标记 `caliber` 读取时推导（新条目 `terminal` / 存量 `reaction_v1`），统计**按口径分列、不混算**。

### 1.2 硬口径

- 融合权重：KB 佐证 **20%**（零命中弃权：不占权重、不校准幅度）+ 自研评判与 LLM **80%**（侧内规则与 LLM 各半）。
- 只看科创50 这一个指标，**不做个股映射**（不拆成分股、不给个股权重与幅度）；成分股清单只用于词典注入与指数元信息。
- 只有通过**重大性硬门槛**（`MATERIALITY_THRESHOLD=40`）的新闻才给幅度区间（"温度"）并建档复盘；小新闻只给方向与简析。
- 每次判断给**下一个重要节点** `next_node`（相对窗口 + 事件 + 届时判据，**禁绝对日期**；无真实可期事件则 `null`，禁止把窗口包装成节点）。
- 诚实边界：涨跌 ≠ 判断对错（`direction_match` 仅参考），机器只给证据；到期窗口走完可按真实行情自动收集机器裁决（`source="machine"`），但人工裁决优先、随时可改判覆盖；拿不到行情只给 reason，不填 0、不猜代码。

业务优先级：**新闻解读 > 研判复盘闭环**（K线技术分析工具保留注册；知识库问答/数据管理 Web 入口已下线，2026-12）。
技术栈：FastAPI + DashScope(Qwen) + ChromaDB + 自研 HybridRetriever + 自研 judgment 评判机制。

---

## 2. 总体架构

```
┌─ 前端 (static/) ─────────────────────────────────────────────┐
│  6 页签: 深度分析 | 研判复盘 | 时间线 | 数据层 |               │
│          质量评估 | 系统概览                                  │
│  index.html + app.js(store 驱动 KeepAlive 面板) + modules/   │
│  (12 个 ES 模块，Vue 3 CDN，无构建步骤)                       │
└──────────────────────────┬───────────────────────────────────┘
┌─ API 层 (api/) ──────────▼───────────────────────────────────┐
│  analysis_router | verdict_router | kb_router |              │
│  chat_router | data_router                                   │
│  app_state: 全局状态 (_state: llm/registry/conversation_mgr  │
│             + kb_docs/meta_store)；重端点同步 def 走          │
│             FastAPI 线程池，orchestrator 每请求新建           │
└──────────────────────────┬───────────────────────────────────┘
┌─ 调度层 (core/) ─────────▼───────────────────────────────────┐
│  AgentRouter     意图分类(关键词+正则) → Agent 链             │
│  AgentOrchestrator  顺序执行链 + AgentContext 数据流          │
└──────────────────────────┬───────────────────────────────────┘
┌─ Agent 层 (agents/) ─────▼───────────────────────────────────┐
│  IngestionAgent → AnalysisAgent → ScoringAgent   (共3个)     │
│  Agent 只做编排，重活全部 call_tool() 委托                    │
└──────────────────────────┬───────────────────────────────────┘
┌─ 工具层 (tools/) ────────▼───────────────────────────────────┐
│  FunctionRegistry: 26 tools / 11 模块 / 3 分类               │
└──────────────────────────┬───────────────────────────────────┘
┌─ 基础设施 ───────────────▼───────────────────────────────────┐
│  services/judgment  自研评判机制（幅度/重大性/融合）          │
│  services/verdict   研判台账（终局窗/裁决/口径分列）          │
│  services/analysis* 新闻研判编排 + 输出契约校验               │
│  retrievers/ 混合检索(BM25 FTS5+Chroma+RRF+Rerank+扩词)      │
│  llm/ DashScope客户端+LLMCaller     guard/ L1-L4防幻觉        │
│  prompts/ 唯一 prompt 源             eval/ 离线尺子           │
└──────────────────────────────────────────────────────────────┘
```

### 业务通路总览（Mermaid，IDE 预览可渲染）

```mermaid
graph TD
    U(["用户 · 前端 6 页签"])

    subgraph MAIN["① 主线：研判闭环（P0）"]
        A["A 新闻解读 ⭐P0<br/>POST /api/analyze/news"]
        F["F 研判复盘闭环<br/>GET/POST /api/verdicts/*"]
    end

    subgraph CORE["② 调度层 (core/)"]
        ORCH["AgentOrchestrator<br/>顺序执行 Agent 链"]
        ROUTER["AgentRouter<br/>意图 → Agent 链"]
    end

    subgraph CAP["③ 能力层"]
        AGENTS["3 Agent 链<br/>Ingestion → Analysis → Scoring"]
        TOOLS["26 工具 (tools/)<br/>分析·数据·抽取"]
    end

    subgraph INFRA["④ 基础设施"]
        JUDG["services/judgment<br/>重大性·幅度·融合"]
        LEDGER[("services/verdict<br/>终局台账")]
        LLM["DashScope Qwen"]
        GUARD["ReliabilityService<br/>L1-L4 防幻觉"]
    end

    OUT(["结构化结论 + 终局预测 + 建档"])

    U --> A
    U --> F

    A --> ORCH
    ROUTER --> ORCH
    F -. 直调台账工具·不走Agent链 .-> TOOLS

    ORCH --> AGENTS
    AGENTS --> TOOLS
    AGENTS --> JUDG
    JUDG --> LEDGER
    TOOLS --> LLM
    TOOLS --> GUARD
    AGENTS --> OUT
    A -. 研判结论自动建档 .-> LEDGER
    LEDGER -. 到期行情快照+机器自动收集裁决（可改判） .-> F

    classDef p0 fill:#ffe6e6,stroke:#d33,stroke-width:2px;
    class A,F p0;
```

> **看图说话**：红框是主线——A 新闻解读产出终局预测并自动建档，F 复盘闭环在终局日拉行情、窗口走完自动收集机器裁决（人可改判）；两者通过台账（`services/verdict`）闭环。
> 辅助通路（KB 问答 / 深度研究 Pipeline / 数据摄取 / K线分析）已随前端页签于 2026-12 下线（见 §4）；LLM / 防幻觉是**基础设施**，不是产品主线。

---

## 3. 主线：新闻研判 → 终局结算 → 复盘裁决

### 3.1 通路 A：新闻解读（`POST /api/analyze/news`）

```
analysis_router.api_analyze_news
  → _run_analysis_via_agent_chain(intent="news", parsed_data=[{text}])
    → orchestrator.set_pipeline(["AnalysisAgent","ScoringAgent"]).execute()
      → AnalysisAgent._run_deep_news_chain → call_tool("analyze_news_deep")
        → services/analysis.analyze_news_text:
         1  抽取：detect_document_type + ThreadPoolExecutor 并行
            extract_financial_metrics ‖ extract_entities
         1b 自研评判前置：judgment.classify_event + score_materiality
            → _build_star50_context（指数口径 / 传导分档 / 门槛结论 / 要不要给幅度）
            门槛决定要不要向 LLM 要幅度：小新闻不追求准确率，不做温度
         1c 判断增强（零编造）：
            prompts.render_event_framework      按事件类型给金融常识框架
            prompts.render_next_node_playbook   后续节点候选清单 + 何时给 null
            prompts.render_terminal_playbook    终局窗口常识区间 + 兑现节点 + 何时给 null
            verdict.find_similar_verdicts + verdict.base_rate
              → _build_historical_cases（同类历史佐证 + 同类基率，按口径分列渲染）
            verdict.find_active_related → _build_active_events（在途前情全量注入，不预筛）
         1d 市场环境：market.market_environment（regime 分档 + turnover 两市成交额 +
            index_volume 自身量能 + external 关联市场）→ _build_market_context
            （仅 user_feed 真实数据才渲染数字；mock 显式标"不可用"，假流动性调幅度是假精度；
             自身量能最新交易日未登记成交量时诚实缺席）
         2  KB 检索已摘除（2026-12 减负）：重大新闻大概率不在 KB、恒零命中；
            检索引擎资产保留备用（Web 入口已下线），judgment 侧零命中弃权逻辑不变
         3  LLM 结构化研判 _llm_news_assessment（JSON 主路径 + free-text 降级 +
            契约软错带违规清单修复一轮）；无 LLM → _heuristic_assessment
            输出 verdict / verdict_grade(major·moderate·minor) / key_signals / impact /
            risks / watch_next / verdict_reasoning / confidence_reasoning / reasoning_plan /
            event_type / star50_impact{magnitude_pct,basis,transmission} /
            verification{horizon_days,horizon_type,criteria,target}（过程观察窗）/
            fermentation{horizon_days,criteria,basis}（终局结算窗）/
            next_node{dimension,in_days,horizon_type,event,criteria,basis,evidence} 或 null /
            probabilities{p_hit,p_big_move} / chain_relation 或 null
         4  judgment.synthesize 融合（详见 §8 judgment）：
            KB 佐证 20%（零命中弃权）+ （规则质量 50% + LLM 置信 50%）80% → 置信度标签
            幅度 = 规则基线 × 强度 × 影响面分档 × grade 乘数 × 窗口系数（终局锚定）
              → KB 校准（零命中不校准）→ 与 LLM 预期加权融合 → ±MAGNITUDE_CAP 夹取
            覆盖 structured.star50_impact；未达门槛则删除该字段（不伪造幅度）
            前后置重大性结论翻转 → judgment_trace.gate_mismatch 留痕 + validation_warnings
         4b next_node 兜底：LLM 未给或 dimension=none → 优先提升 watch_next 首条，
            否则回落验证窗口到期节点（source=fallback + dimension=fallback）
         5  软校验 _validate_assessment（全软错：clamp / 回落 / 告警，不阻断）：
            _normalize_verification（trading 3-10）/ _normalize_fermentation（30-180、
            固定 calendar、basis 截断 200 字）/ _normalize_next_node（绝对日期告警、
            空转节点判无效、news_stated 需原文逐字 evidence）/ _check_star50_impact /
            _check_probabilities（p_big_move 与幅度区间自洽，终局阈值 3%）
      → ScoringAgent → evaluate_pipeline_quality ‖ check_hallucination → generate_score_report
  → 链失败 fallback：services/analysis.analyze_news_text + 独立 guard 校验
  → 后处理（两条路径汇合后只接线一处）：
    · judgment.build_action_plan → result["action_plan"]（操作节奏参考，纯规则、不含价位）
    · _finalize_analysis：创建会话 + provenance{model/provider/generated_at} + Guard
    · 委托 record_news_verdict 建档（**重大性达标才建**，非重大返回 skipped → verdict_skipped；
      失败只警告不阻断；同一资料复用既有建档 → verdict_reused）
    · 透出 verdict_id / verification / verdict_due_at / fermentation / ferment_due_at /
      caliber / terminal_due_at
```

### 3.2 通路 F：研判复盘闭环（`/api/verdicts/*`）

```
GET    /api/verdicts?status=&limit=     → verdict.list_entries + summarize（按口径分列；每条附 chain_plan 链级合成结果，全量台账口径不受筛选影响）
GET    /api/verdicts/{id}               → get_entry（status/days_left/terminal_* 读取时派生，不落盘）
POST   /api/verdicts/auto-adjudicate    → auto_adjudicate_verdicts（到期未裁决自动补当前口径行情 + 自动收集机器裁决 source=machine，人工可改判覆盖；同步 def 进线程池）
POST   /api/verdicts/{id}/price-ref     → fetch_verdict_price_ref（同步 def 进线程池，phase=reaction|fermentation）
POST   /api/verdicts/{id}/review        → review_news_verdict（correct/wrong/inconclusive/unfermented/superseded；confirm_machine 留痕机器预裁确认）
POST   /api/verdicts/{id}/window        → update_window（target=observation|terminal，重算到期日，人工裁决拒改，原窗口留证；机器收集裁决改窗即作废待重收）
POST   /api/verdicts/{id}/chain         → link_verdict_chain（人工关联前情，机器漏连时人补上）
DELETE /api/verdicts/{id}/chain         → unlink_verdict_chain（解除关联，双向摘链）
POST   /api/verdicts/{id}/deprecate     → deprecate（废弃卡片：记录与证据原样保留，只打 deprecated 标记；不计统计/不自动裁断/不注入分析，直调 service）
DELETE /api/verdicts/{id}/deprecate     → restore（恢复废弃：摘标记，重新计入统计与裁断）
```

**预测与裁决锚定终局窗**（`services/verdict.py`）：

| 维度 | 终局口径 `terminal`（新条目） | 旧短期口径 `reaction_v1`（存量） |
|------|------|------|
| 裁决窗到期日 | `ferment_due_at`（→ `terminal_due_at`） | `due_at` |
| 对账行情快照 | `ferment_price_ref` | `price_ref` |
| `magnitude_check` 所在窗 | `phase="fermentation"` | `phase="reaction"` |
| 过程观察窗 | `verification`（不计对错、不做幅度对照） | 即原裁决窗 |
| `p_big_move` 大波动阈值 | 累计 \|涨跌\| ≥ **3%** | ≥ 1% |

- `record()`：新条目一律落 `caliber="terminal"`；`fermentation` 缺失补默认 90 自然日（`source="default"`，criteria 留空不编造兑现判据）；去重只在**同口径内**复用（旧条目幅度是短期量级，拿终局结论刷新会造成口径错位）。
- `_decorate()` 派生：`caliber` / `status` / `days_left` / `ferment_days_left` / `terminal_due_at` / `terminal_days_left`，未裁决且未废弃条目另附 `machine_review`（机器预裁决建议，纯派生不落盘）；`caliber` 缺失的旧条目推导为 `reaction_v1`，**不回写历史文件**。
- 废弃（`deprecate`/`restore`）：人工数据治理标记 `entry.deprecated`（时间+原因），派生状态 `deprecated`（优先于 reviewed/due/pending）；废弃条目不进 `summarize` 任何统计（仅 `summary.deprecated` 计数）、不自动补行情/机器裁断、不进历史佐证/在途前情/同资料去重，也不可裁决/改窗口（需先恢复）；原记录与证据保留，可恢复。
- 机器预裁决 `machine_suggest(entry)`：仅对已到期未裁决条目给建议（方向相反→wrong；方向一致且落在预期区间→correct；幅度低于预期近端→unfermented；中性→inconclusive；同链 override→superseded）；行情不可用/mock/窗口未走完 → `verdict=None` + 诚实原因；派生建议附在 `machine_review`，人一键确认（`review.machine_confirmed` 留痕）或改判。
- 自动收集机器裁决 `collect_machine_reviews()`（挂 `auto-adjudicate`，前端打开台账静默触发）：到期 + 窗口走完 + 真实行情 → 用 `machine_suggest` 落盘 `review`（`source="machine"`，`note`=裁断理由，`machine_basis`=证据快照），无人工点击也自动积累命中率/Brier 样本；mock/窗口未走完/证据不足诚实跳过，不硬判。人工裁决 `save_review` 落 `source="human"`（优先级最高，可覆盖机器裁决并留 `overrode_machine`）；`summarize` 各口径出 `review_sources{human,machine}` 透明分列（两者均计入命中率）；改窗口对机器裁决条目作废该裁决，人工裁决仍拒改。
- `update_window(target=...)`：缺省按条目口径（终局条目 → terminal，旧条目 → observation）；终局窗固定自然日、clamp 30-180，留 `original_fermentation` 作证。
- 到期计算 `compute_due(created_at, window, calendar, max_days)`：`calendar` 精确加天数；`trading` 用交易日历（`market.trading_calendar`，指数 K 线行反推）数真实交易日，`user_feed` 覆盖到期日 → 精确，mock 日历/无日历 → `ceil(days*7/5)+1` 近似 + `due_is_estimate` 标记。`max_days` 默认 60（过程观察窗），终局窗传 180。
- 事件链：分析时 `find_active_related` 全量注入在途前情（不预筛，相关性由 LLM 判）→ `chain_relation`（reinforce/weaken/override/independent）→ 建档落 `chain` + 被关联条目 `chain_links` 反向链接；override 不自动关闭旧条目（机器仅给 superseded 建议，人确认）；人工 link/unlink 兜底（已裁决条目也可关联，不影响命中率）。
- 链级合成（唯一口径在服务端 `synthesize_chain`，`list_entries` 全量成组后给组内每条附 `chain_plan`，不落盘）：override=以新代旧（被覆盖项不计入；覆盖后新条无幅度则合成带缺席）；reinforce/independent=区间相加；weaken=前项累计 ×0.5 后相加；多根各自求值后相加；deprecated 条目贡献按 0 计（不截断链结构、不进 counted）；结算日取链上最晚终局；各事件百分比相对各自建档日锚点，跨期相加为非复利近似（rule_text 如实标注）；方向冲突/循环引用/废弃条数写入 `rule_text`；合成看法取链上最新非空 `combined_view` 并附来源条目 `combined_view_source`（不回退已废弃或旧条目而不标注）。前端共享模块 `static/modules/chain.js` 只负责并查集成组与关系读取，`graph.js` / `verdict.js` 只展示不重算（锚点收盘→目标点位带仍由前端按行情序列换算）。
- 标的：`resolve_target` 反查 `stocks_extended.json` + `STOCK_MAP` → A / HK / UNLISTED / UNKNOWN（不猜代码）。
- 存储：`source/verdict_ledger.json`（source 层·不可再生：人工裁决与行情快照是观测事实），单文件 JSON + RLock + 原子写。

### 3.3 口径分列统计（不跨口径混算）

`summarize()` 顶层 `hit_rate` / `calibration` / `magnitude` 一律为 `None`，统计读 `by_caliber.terminal` 与 `by_caliber.reaction_v1`（已废弃条目不进任何统计，仅 `deprecated` 字段计数）：

- **命中率** = `correct / (correct + wrong)`；`inconclusive` / `unfermented` / `superseded` 单列不进分母（不美化数字），无裁决时为 `null`。
- **裁决来源分列**（`review_sources`）：按 `review.source` 归 `human`（含存量无 source）/ `machine`（自动收集），两者均计入命中率口径不变；前端统计面板显式标注「人工 X · 机器收集 Y」，机器收集裁决标注「可改判」，人工改判即覆盖并留 `overrode_machine`。
- **概率校准**：Brier + 可靠性分箱，只用已兑现样本；`p_big_move` 的大波动阈值按口径取（终局 3% / 旧 1%）；样本为空时 `brier=None`，不给虚假精度。
- **幅度对账**（`magnitude_stats`）：只统计裁决窗走完且有 `magnitude_check` 的样本；`bias_pct` = 「实际 − 预期区间中值」按判断方向归一后的中位数（>0 低估影响、<0 高估影响）；mock 样本计入但由 `data_source` 标记。
- **里程碑对账**（`milestone_stats`，挂 `by_caliber.<cal>.milestones`）：按观察窗显式取快照（reaction→`price_ref` / terminal→`ferment_price_ref`，仅终局口径出 terminal 窗）；`reached` = 该窗到期已过的条目数，`n`/`in_range_rate`/`bias_pct`/`n_mock` 只统计窗口走完样本；过程窗无人工裁决，区间命中率即数据化胜率，无样本全 `null`。
- **手段 breakdown**（`means_stats`，挂 `by_caliber.<cal>.by_means`）：五维分桶（KB 命中/零命中弃权/无 trace、置信度档、事件类型、强度档、是否降级），每桶 `n`/`reviewed`/`hit_rate`/`mag_n`/`in_range_rate`；依赖建档落盘的 `judgment_trace`（`record()` 参数，同资料复用刷新），旧条目无 trace 归 `no_trace` 桶单列；置信度/强度/降级三维旧条目可回溯。
- **地域对比**（`region_stats`，挂 `by_caliber.<cal>.by_region`）：按新闻来源地域（domestic/international/unlabeled）分桶，每桶 `n`/方向分布（`bullish_ratio`）/`reviewed`/`hit_rate`/`mag_n`/`in_range_rate`；地域来自手动输入标记 `source_region`（`record()` 参数，同资料复用刷新），旧条目无标记归 unlabeled 单列不回填；固定行序便于国内 vs 国际对比，量化国内利好偏向，无样本全 `null`。
- **注入 prompt 的同类基率**（`base_rate` / `find_similar_verdicts`）：按口径分列渲染，优先终局口径，终局无样本时回落旧口径并显式标注"幅度勿与终局累计直接对比"。

---

## 4. 辅助通路（已下线，2026-12）

前端「数据管理」「智能查询」页签移除后，对应后端能力同步下线：

```
智能查询: POST /api/kb-query (KB问答) · POST /api/pipeline (5阶段深度研究)
         → api/query_router.py、core/pipeline.py、output/(templates+slot_filler) 已删除
数据摄取: POST /api/ingest/files|upload|news · GET /api/file/preview · /api/directories · /api/ingest/progress
         → api/ingest_router.py、tools/data/news_tools.py 已删除
K线分析:  POST /api/kline → 原直连 AnalysisAgent 入口已删除（K线工具仍注册，可由 Agent 链调用）
KB管理:   POST /api/build · /api/kb/clear · GET /api/kb/search · DELETE /api/kb/source/{name} ·
          DELETE /api/kb/keyword/{kw} · POST /api/metadata/clear 已删除
CLI:      core/router.py (CommandRouter) 已删除；financial_rag/main.py 仅保留 web 子命令
资产保留: retrievers/ 混合检索引擎（词典/context_builder 仍被复用，零命中弃权逻辑不变，当前无 Web 入口）
```

### 其他端点
```
analysis_router: GET /api/config · GET /api/analyze/hot-quad · POST /api/analyze/news
chat_router:     GET|POST /api/chat/sessions · GET|DELETE /api/chat/sessions/{id} · POST /api/chat/followup
data_router:     GET /api/data-layer（存储归属 / 写入流向 / 一致性体检，只读）·
                 GET /api/market/index（指数点位序列：feed → mock 兜底，显式标 source）·
                 POST /api/market-feed（行情每日登记：指数 OHLCV + 两市成交额按日期 upsert 同一 feed）·
                 POST /api/market-feed/sync（腾讯公开日线自动同步最近交易日：指数 + 两市成交额，只写已收盘交易日）
kb_router:       GET /api/kb/status · GET /api/kb/history（只读，供顶栏状态与学习历史卡片）
verdict_router:  /api/verdicts/*（见 §3.2）
```

### 意图 → Agent 链映射（`core/agent_router.py`）
| intent | 触发 | 链 |
|--------|------|----|
| kline | 走势/MACD/涨跌… | Analysis → Scoring |
| event_impact | 利好/利空/大事… | Analysis → Scoring |
| report | 财报/营收/净利润… | Ingestion → Analysis → Scoring |
| news | 新闻/资讯/公告… | Ingestion → Analysis → Scoring |
| general | 兜底（`_DEFAULT_CHAIN`） | Ingestion → Analysis → Scoring |

链的真实区分度只有"是否带 Ingestion"；行为差异由 `metadata.intent` 驱动 AnalysisAgent 内部分发
（`_run_kline_chain` / `_run_event_chain` / `_run_deep_news_chain` / `_run_extraction_chain`）。

---

## 5. 调度层执行语义

- **AgentContext**：raw_input / parsed_data / extracted_features / intermediate_findings / final_answer / metadata，Agent 间唯一数据通道。
- **context_updates 合并规则**（`orchestrator._apply_updates`）：dict 字段 merge、list 字段 extend、标量覆盖；未知 key 落入 metadata。
- **ScoringAgent 通用接口**：上游经 metadata 传 `scoring_source_items` / `scoring_mode`("rag"|"analysis") / `scoring_text` 三字段即可接入评分。
- **防幻觉统一入口**：`guard/service.py` 的 `ReliabilityService` —— source 归一 + mode 显式传参 + `check` + **空输入显式 `skipped`**（`empty_answer` / `no_sources`，不再 `return {}` 静默消失）。所有调用点（scoring_tools / analysis_router / conversation_tools）必须经由它，禁止直接实例化 `HallucinationGuard`，保证同一输出走任何入口分数可复现。
  引擎侧 `reflector.HallucinationGuard` 运行时 L1-L4 确定性规则层恒跑（零 LLM）；旧 L5/L6 LLM 层与离线 RAGAS judge 已删除。
  诊断明细经 `serializer` 白名单透出，前端默认只展示"可信度 高/中/低 + 未核实条目"，层得分/计分公式折叠在"校验明细"里。
  **新闻解读页隐藏可信度与融合置信度展示**（置信度展示易误导；后端仍四层恒跑、仍计算 confidence 并写台账，研判复盘页与追问照常展示）。
- **可观测性**：`observability/tracing.observe_span` —— Phoenix/OpenInference 埋点收口（默认关闭走 no-op，未装 OTLP 导出器不报错）。第一期覆盖 LLM(`llm/caller`)、检索(`retrievers/hybrid_engine.search`)、embedding/rerank(`llm/dashscope_client`)；启动挂载在 `core/factory.setup_environment`（`PHOENIX_ENABLED=true` 时把 span 推到**外部独立运行**的 Phoenix collector）。Phoenix 隔离在独立 `.venv-obs`（与主运行时硬性冲突），主环境仅需 `opentelemetry-sdk` + otlp-http-exporter。

---

## 6. Agent 清单（3 个，`agents/`）

| Agent | 职责 | 调用的工具 |
|-------|------|-----------|
| IngestionAgent | 文件/文本/目录摄取，清洗+门控+分类+元数据 | extract_document_metadata, detect_document_type, parse_pdf_file, describe_image_file |
| AnalysisAgent | 按 intent 分发 4 条工具链，渲染 Markdown | analyze_kline, generate_kline_analysis, fetch_date_events ‖ fetch_kline_context, assess_event_impact, analyze_news_deep, extract_financial_metrics ‖ extract_entities, generate_search_queries, synthesize_report |
| ScoringAgent | 全链路评分 + 防幻觉（所有链末端） | evaluate_pipeline_quality ‖ check_hallucination, generate_score_report |

（‖ = ThreadPoolExecutor 并行调用）

---

## 7. 工具清单（26 个 / 9 个工具模块 / 3 分类，`tools/`）

| 分类 | 数量 | 工具 |
|------|------|------|
| analysis | 16 | analyze_news_deep, analyze_kline, generate_kline_analysis, assess_event_impact, synthesize_report, render_analysis_markdown, evaluate_pipeline_quality, check_hallucination, generate_score_report, score_extraction_quality, answer_followup, **record_news_verdict, fetch_verdict_price_ref, review_news_verdict, link_verdict_chain, unlink_verdict_chain** |
| data | 5 | fetch_date_events, fetch_kline_context, fetch_kline_report, parse_pdf_file, describe_image_file |
| extraction | 5 | extract_document_metadata, detect_document_type, extract_financial_metrics, extract_entities, generate_search_queries |

模块结构（`core.py` 基础设施 + `__init__.py` 门面留根）：
- **data/**：kline_tools
- **analysis/**：analysis_tools / event_impact_tools / report_tools / scoring_tools / conversation_tools / verdict_tools
- **extraction/**：extraction_tools / document_parse_tools

LLM 依赖经 `inject_*` 函数注入；verdict_tools 无 LLM 依赖，不需注入。

---

## 8. 基础设施

### services/judgment（自研评判机制，零 LLM、零网络）
子包拆分（`__init__.py` 薄门面 re-export，调用方导入路径不变）：
- **assets.py**：硬口径常量与规则资产 —— `MATERIALITY_THRESHOLD=40`、`MAGNITUDE_CAP=20.0`、`W_KB=0.2 / W_SELF=0.8 / W_RULE_IN_SELF=0.5`、12 类事件白名单（中英双语关键词，英文词带字母边界防子串误命中）+ 指数幅度经验基线区间、`load_star50()`（只做指数元信息与词典注入）。
- **rules.py**：`classify_event`（标题/导语命中 ×3 + 正文边际递减封顶 3，重复刷词不劫持分类）/ `score_materiality`（板块级事件裸命中即过，其他白名单事件需量化数据或行业级措辞；澄清·否认·传闻语境 −25）/ `transmission_factor`（板块级 1.0 / 多项硬数据 0.8 / 单项硬数据或行业级措辞 0.6 / 其余 0.5）/ `score_kb_support` / `score_rule_quality` / `llm_confidence_score` / `detect_contradiction` / `confidence_label`。
- **magnitude.py**：`rule_magnitude(event_type, verdict, materiality, uncertainty, grade, window_factor=1.0)` —— 方向性区间非对称（下限承诺方向恒 0.65×中心不贴 0，上限随不确定度放宽 0.4c→0.8c；中性对称 ±0.3(1+u)）；grade 乘数 major **2.0** / moderate 1.0 / minor 0.55，缺失或非法回落 1.0；`window_factor` 缺省 1.0 = 旧行为，非法/非正回落 1.0。另有 `kb_magnitude`（零命中不校准）与 `normalize_llm_magnitude`（非法/越界丢弃，不截断成看似合理的数字）。
- **synthesize.py**：融合总装。终局锚定：`window_factor = min(3.0, sqrt(终局自然日 / 7))`，终局天数取 `structured.fermentation.horizon_days`、缺失回落 90；`star50_impact.horizon_days/horizon_type` 取自终局窗；`magnitude_basis` 明示窗口系数为经验设定；`trace.magnitude` 记 `window_factor` / `terminal_days` / `grade_factor`。前后置重大性结论翻转留痕 `gate_mismatch`。
- **action.py**：`build_action_plan` —— 关注窗口 / 兑现条件 / 离场条件三段式操作节奏参考（纯规则、不含价位、不编造日期）；未达重大门槛或方向中性 → 诚实缺席返回 `None`。

### services/verdict（研判台账）
见 §3.2 / §3.3。source 层单文件 JSON + RLock + 原子写。

### services/analysis*（新闻研判编排）
- **analysis.py**：编排入口 + 门面 re-export（既有 import 路径兼容）。
- **assessment.py**：LLM 评判引擎（JSON 主路径 + 修复一轮 + free-text 降级）。
- **assessment_fallback.py**：降级解析器 + 规则兜底 + prompt 截断（`_PROMPT_TEXT_LIMIT` 单一截断真相源）。
- **analysis_contract.py**：输出契约校验（全软错）—— verification / fermentation / next_node / star50_impact / probabilities / verdict_grade。
- **analysis_context.py**：prompt 上下文构造（star50 / 历史佐证+基率 / 在途前情 / 市场环境）+ `build_full_analysis_text`（API Guard 与 ScoringAgent 共用的唯一文本真相源）。
- 另有 **conversation**（会话管理）、**persistence**（KB 持久化）、**market**（指数行情 + 两市成交额：用户每日 feed → mock 兜底，显式标 `data_source`；交易日历由 K 线行反推）、**data_layer**（存储归属 `STORE_REGISTRY` / 写入流向 / 一致性体检）。

### retrievers/（混合检索，辅助能力）
HybridRetriever = BM25(SQLite FTS5 增量) + Chroma 向量 + RRF 融合（**bm25 / vector 权重各 0.5**，权重不从磁盘索引恢复）+ qwen3-rerank + 查询扩展（词典 `synonym_lookup` 205 词条 / `concept_map` 35 概念映射）+ 质量门控（rerank 分低于阈值拦截）。
`TextChunker` 按 doc_type 选策略（news 500 无重叠 / 财报研报 1500+100 / 概念 1000+80）；`metadata.py` 定义 DocMetadata schema + Chroma 白名单；`context_builder.py` 统一 grounding 组装（同一份同时供 LLM 生成与 Guard 打分，产出 ContextAssemblyTrace 保真率可观测）；`embedding_cache.py` 按**全文 MD5** 做键（曾用 `text[:500]` 撞键污染向量，已修）。
Web 侧不再实例化 retriever：知识库问答/管理端点已随前端页签下线（2026-12），检索资产保留备用（零命中弃权逻辑不变）；入库/解析/过滤专项测试已随能力下线移除。

### llm/
DashScopeLLM + LLMCaller（重试/缓存/JSON 平衡括号解析）。主模型 qwen3.8-flash（`LLM_MODEL` 可覆盖，主链路走 `cfg.llm.model`）。Chat 传输走 OpenAI 兼容端点（httpx，`enable_thinking` 默认关，防思考模型 reasoning 吃掉 max_tokens 致 JSON 截断）；Embedding/Rerank/图片理解仍走原生 SDK 端点。

### guard/
`service.py`（ReliabilityService 统一入口）+ `reflector.py`（HallucinationGuard 引擎）+ `rule_layers.py`（L1-L4 确定性规则层）+ `serializer.py`（前端白名单序列化）。

### 其他
- **datasources/**：rss_fetcher（同花顺/新浪/东财新闻）+ tushare_client（K线/技术指标/标的搜索）+ mock_data（无 Key/无权限兜底，显式标 `data_source`）。
- **prompts/**：全系统 LLM prompt 唯一来源，内容在 `domain.py`，`__init__.py` 门面保证 `from financial_rag.prompts import X` 不变；占位符与输出 schema 由 `tests/test_prompts_contract.py` 锁定。含 `EVENT_REASONING_FRAMEWORK` / `NEXT_NODE_PLAYBOOK` / `TERMINAL_PLAYBOOK` 三套按事件类型渲染的常识清单（常识候选非事实，禁编造日期）。
- **eval/**（离线质量尺子，不进运行时路径）：L2 输出规则指标（`output_runner.py`，多模板 golden + 区分度 + per-case 关键用例锁）+ AI 预分析（`ai_analysis.py`，`--ai-analysis` 后 digest 压缩报告喂 LLM 产出结论/根因/下一步，失败仅告警不改退出码）+ bad-case 回流（`backflow.py`）。L1 检索 IR 评估与 L3 RAGAS judge 已删除。Web 质量评估页签当前为示例数据（mock）。
- **数据**（`data/knowledge_base/` 按"能否再生"分三层，路径由 `config.kb_dir` 派生，详见 `data/README.md`）：
  source/(真相源·不可再生·入库) `kb_docs.json` / `news_metadata.json` / `news_archive.jsonl` / `verdict_ledger.json`；
  index/(派生索引·可删重建·不入库) `kb_index.json` / `bm25_index.db` / `chroma/` / `embedding_cache.json`；
  state/(运行状态·可删·不入库) `stats.json` / `.kb_version` / `conversations/` / `learning/`。
  **词典资产**（`data/dictionaries/`）：ai_domain / company_knowledge / stocks_extended + `star50_members.json`（成分股 + 行业关键词 + meta 诚实口径 `authoritative=false`）。该文件不是词典格式，`dictionary_registry.load_external` 只认已知键故忽略它；成分股名由 `judgment.load_star50()` 运行时注入 stock_map/jieba。**只做词典注入与指数元信息两件事**：members 不参与重大性计分与传导系数。

---

## 9. 已知问题 & Backlog（业务通路优先，其余降级）

### P0 — 影响研判闭环正确性
1. **真实行情源已接入自动同步，但非实时源**：`services/market.py` 走 feed → mock 兜底（显式标 `data_source`）。`services/market_sync.py` 用腾讯公开日线（`newfqkline`，无需 token）抓指数 OHLCV + 两市成交额（上证指数 + 深证综指成交额之和），经 `append_index_rows` / `append_turnover_rows` 按日期 upsert 进同一 feed；`web.py` 后台线程启动补录 + 交易日收盘后（15:05 起）每日一次（`MARKET_AUTO_SYNC=0` 可关），另有 `POST /api/market-feed/sync` 与 `python -m financial_rag.services.market_sync`。盘中不采今天半截 bar、未变化行不重写。Tushare 全接口无权限，东财公开源连续请求即限流（RemoteDisconnected）不可依赖。
2. **终局口径全是经验初值、无实测校准**：窗口系数 `sqrt(d/7)` 封顶 3.0、`p_big_move` 阈值 3%、12 类事件终局窗口区间、默认 90 天。台账终局样本积累中，样本充足后再实证校准。局限已写进 `magnitude_basis` 与前端卡片，不伪装成实测。
3. **操作节奏参考卡口径未同步**（`services/judgment/action.py`）：关注窗口 / 兑现条件 / 离场条件仍锚短期验证窗，与终局结算口径冲突；且 `star50_impact.horizon_days` 现在是终局天数，`verification` 缺失时会回落成"90 自然日"却标成验证窗。

### P1 — 通路跑通后清理
4. **存储迁移 PostgreSQL**（用户 2026-10 拍板·待开工）：KB / news_metadata / stats / verdict 均为 JSON 单文件 + RLock + 原子写，整表重写、无跨进程锁；`pyproject.toml` 尚无 psycopg / SQLAlchemy / Alembic 依赖。方向：真相源入 PG，Chroma/BM25 降为可重建派生索引，`persistence.py` 换实现留签名。
5. **AnalysisAgent 两条入口未收敛**：Agent 链 / `_run_analysis_via_agent_chain`（原 `api_kline` 直连入口已随端点下线，2026-12）。
6. **AgentRouter 关键词正则分类 → LLM/Planner 路由**；公司名硬编码正则与 `STOCK_MAP` 双份维护。

### P2 — 历史债（明确降级，不阻塞业务）
7. **死代码**：`core/data_orchestrator.py`、`core/protocol.py`（MessageBus）、`llm/model_router.py`（ModelRouter）、`agents/utils.py`、`services/info_filter.py`（及测试）、`tools/kb/`、`tools/data/market_tools.py` 已删除（2026-12）；同轮摘除 20 个僵尸注册工具（46→26，Tushare `fetch_kline_report` 保留）与 8 个无前端端点（slot/score/news/metadata-status/learning-stats/pipeline 白盒诊断）。此前刻意保留的 `core/router.py`（CLI）及「数据管理」「智能查询」后端已随前端页签下线一并删除（2026-12）：`api/ingest_router.py`、`api/query_router.py`、`core/pipeline.py`、`core/router.py`、`output/`（templates + slot_filler）、`tools/data/news_tools.py`；kb_router 仅留 status/history，analysis_router 仅留 config/hot-quad/news。
8. `orchestrator.history` 无界增长；tool call ID 秒级时间戳会撞。
9. **测试端到端对齐**：当前 341 用例按模块组织，仍待按业务通路对齐端到端。

> **已修复并从 Backlog 移除**（避免误导）：ReliabilityService 统一入口已落地（`guard/service.py`，空输入显式 skipped）；embedding 缓存键已改全文 MD5；KB 主路径与追问检索已摘除、研判结论不再写回 KB；L1 检索 IR 评估与 L3 RAGAS judge 已删除；Web「数据管理」「智能查询」页签及其后端端点 / 5 阶段 Pipeline / CLI 子命令已下线（2026-12），检索资产保留备用。

---

## 10. 测试与运行

```cmd
uv sync --extra dev                       # 建 .venv，按 uv.lock 精确复现
.venv\Scripts\activate.bat
python -m financial_rag.main web          # Web UI: http://127.0.0.1:8000（默认命令）
pytest -q                                 # 341 用例 / 20 个测试文件，离线
pytest -m critical -q                     # P0 命脉快跑（重要性维度，与执行形态正交）
python -m financial_rag.eval.output_runner [--ai-analysis]   # L2 输出评估 + 基线锁
```

- **用例分级**（`pytest.ini`）：执行形态 `unit` / `integration` / `regression` / `eval` / `slow`，重要性 `critical`；`--strict-markers` + `tests/conftest.py` 收集期门禁（每个用例必须带至少一个执行形态 marker，防无序膨胀）。
- **Mock 约定**：只 mock 数据源 API（Tushare / RSS / 指数行情）；conftest 的 autouse fixture `_force_local_retrieval` 删除 `DASHSCOPE_API_KEY`，强制检索走本地（BM25 + Jaccard），保证确定性、离线、可复现。LLM / Embedding / Rerank 仅在测试显式调用时才真实。
- **契约锁**：prompt 占位符与输出 schema 由 `tests/test_prompts_contract.py` 钉死；台账口径（caliber 分列 / 终局到期派生 / 终局窗 `magnitude_check`）由 `tests/test_verdict_ledger.py` 钉死；幅度语义（方向性区间 / grade 乘数 / `window_factor` 终局系数）由 `tests/test_judgment_magnitude.py` 钉死。
- **迭代期约定**：不把全量 `pytest` 当改动门禁；需要验证时只对当前正在改的通路做轻量探针（`python -c` 导入/冒烟 + 一次性端到端探针，用完即删）。
