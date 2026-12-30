# FinRAG 架构基准

> 本文件是项目唯一架构文档。纪律：**代码即真理**——与代码冲突时以代码为准，并立即修正本文；任何调度层 / 通路 / 口径改动必须同步本文件。

## 1. 产品定位与口径

FinRAG 是面向中国 AI / 科技板块的金融研判工作台，围绕一条主线运转：

```
重大新闻 → 深度分析（LLM 语义主导 + 规则基线）→ 自动建档 → 到期行情验证 → 机器 + 人工裁决 → 统计与历史回流
```

- 唯一预测标的：**科创50 指数（000688.SH）**，不做个股映射。
- 研判主体：**自研评判机制 + LLM**（80%）；知识库仅作**辅助证据源**（20%，零命中弃权，当前无 Web 入口）。
- 重大性：默认 `MATERIALITY_POLICY=llm_primary`，只认 LLM 独立语义视图 `materiality_view`；无有效视图诚实降级为非重大，不回落规则词表。`rule_only` 仅无 LLM 离线降级（规则词表 + 门槛 40）。
- 技术栈：FastAPI + DeepSeek API（OpenAI 兼容 Chat）+ 自研 `judge/judgment`；前端 Vue 3 CDN + 原生 ES Modules；真相源为本地 JSON。

### 1.1 预测口径

- **主预测**：到终局结算窗截止日的**累计方向 + 累计幅度区间**；裁决与统计只在终局日做。
- **终局结算窗** `fermentation`：固定 30 自然日（缺失补默认 30）。
- **过程观察窗** `verification`：trading 3–10 交易日，只看即时定价，**不计对错、不做幅度对照**。
- **幅度**：经验基线 × 强度 × 影响面传导 × grade 乘数 × 窗口系数 `min(3.0, sqrt(终局自然日 / 7))`；经验设定、非实测，明示在 `magnitude_basis`。LLM 幅度区间多次取样（2026-12）：主样本 + `MAGNITUDE_SAMPLE_EXTRA=2` 次轻量复核（temperature 0.5），`aggregate_magnitude_samples` 中位数聚合（主样本非法时复核样本作 retry 补位）；高分歧（`spread ≥ 0.6`）→ 远端不确定度上调至 `MAGNITUDE_SAMPLE_DISAGREE_U=0.6`（近端不动）；取样明细落 `star50_impact.magnitude_sampling` 与 `assessment_stats.magnitude_sampling`。
- **可归因分解**：事件项 α（上面融合结果）+ 市场项 g（`clip(0.3 × 近20交易日涨跌%, ±4%)`，缺省 / 行情不足为 0，加法非乘法），落 `star50_impact.decomposition` 与 `judgment_trace.magnitude`。**方向保护（2026-12）**：g 与研判方向相反时封顶——反向 g 最多吃掉事件项近端（方向承诺侧，bullish=下限 / bearish=上限）的 70%（`MARKET_TERM_OPPOSING_CAP_RATIO=0.7`，向下截断），总区间不翻向；同向 / 中性不封顶。`decomposition.market_pct` 与 `judgment_trace.magnitude.market_term` 是生效（封顶后）g，原始 g 与是否封顶落 `market_raw_pct` / `market_capped`（trace 同步 `market_term_raw` / `market_term_capped`）。
- **信号折扣**（`news_meta`）：旧闻重炒 ×0.6、传闻 ×0.5、匿名信源 ×0.6、对冲式投放 mild ×0.85 / strong ×0.6（下底 0.3），只作用于事件项 α 与置信度，不翻转方向；同事件旧闻重炒沿用最早起窗日。
- **地域 / 量能因子**：内地新闻整体折价（`domestic 0.8`，利好再 ×0.65）、国际 1.1；长期低量环境（近 5 交易日两市成交额均额较此前 20 日基线低于 −10%）×0.85，并在操作节奏卡 / 结论卡 / prompt 背景给出「交易价值偏低，持仓保持谨慎」警示（mock / 缺席不触发）；均为经验初值、待分桶校准。
- **建议仓位（单点规则 `judge/judgment/position.py`）**：止损 `max(5%, 1.5×ATR(14)%)`（封顶 15%，真实 feed high/low/close；不足缺省固定 5%）；基础仓位 = 单笔风险预算 3.5% ÷ 止损幅度（止损 5% 时恰为 70% 全仓上限），再受 `70% × 强度 × 置信度` 软上限约束；修正：长期低量 ×0.7、量价定性谨慎标签（缩量反弹 / 放量滞涨 / 放量杀跌）×0.8、利好追高位（距 MA20 ≥ +8%，或 20 日区间位置 ≥ 90% 且距 MA20 ≥ +3%）×0.8；硬封顶单边下跌 25%；取整 5%、下限 10%。mock / 数据缺席诚实降级回退固定 5% 止损与强度 × 置信度口径。结果随研判返回 `position_plan` 并建档落台账快照，前端直接消费（旧条目回退旧公式）。
- **事件链仓位比例（信息链 × 量）**：`chain_position_context` 沿 `chain` / `chain_links` 取在途同链同向条目，汇总已建议仓位（快照或旧公式）为链内已占（按链上限封顶）；链上限 = 70% × 长期低量 0.7 × 量价谨慎 0.8，单边下跌封顶 25%。关系分支：`reinforce` + 量能确认（量价定性「放量上攻 / 温和上涨」）→ 本次增量 = min(单条建议仓位, 链剩余空间)；`reinforce` + 真实量能不确认（如缩量反弹）且非长期低量 → 仅持有不追高；量能数据缺席/mock 不做量能惩罚；`weaken` → 不新增、链内仓位建议减半；`override` → 旧链仓位了结，本次按新事件独立定标（受链上限约束）。结果写入 `position_plan.chain_position`（`action` / 增量 / 合计 / 上限 / 量能确认状态 / 说明）并随台账快照落盘。
- **口径分列**：新条目 `caliber="terminal"`；存量旧条目读取时推导 `reaction_v1`（不回写）；统计按口径分列、不跨口径混算。

### 1.2 硬规则

- 融合权重：KB 佐证 20%（零命中弃权：不占权重、不校准幅度）+ 自研 / LLM 侧 80%（侧内规则与 LLM 各半）。
- 只看科创50，不做个股映射；成分股清单仅用于词典注入与指数元信息。
- 只有重大性达标的新闻才给幅度并建档；未达门槛只给方向与简析，并进拦截观察簿。
- `next_node` 只给相对窗口 + 事件 + 届时判据，**禁绝对日期**；无真实可期事件为 `null`。
- 诚实边界：涨跌 ≠ 判断对错；机器只给证据，人工优先且可改判；拿不到行情只给 reason，不填 0、不猜代码。
- 防幻觉 L1-L4 恒跑；guard 故障降级为显式 `skipped`，不拖累主分析。

### 1.3 当前范围与边界

- Web 5 页签（侧栏三组）：核心研判（深度分析 / 研判复盘 / 时间线）· 数据（数据层）· 支撑工具（系统概览）；默认深度分析。
- 已下线（不属当前系统）：旧「数据管理」「智能查询」页签及后端（ingest / query router、5 阶段 pipeline、旧 CLI 子命令，CLI 仅保留 `web`）、追问会话（`/api/chat/*`，2026-12）、混合检索引擎（BM25 / Chroma / RRF）、KB 问答与管理 Web 入口、旧 RAG 离线评估；`eval/` 仅保留热门四选边界评测。

## 2. 系统全景

### 2.1 分层架构

```
前端 static/     5 页签 · index.html + app.js + 12 个 ES 模块（Vue 3 CDN，无构建）
      │
API api/         4 组 router · 22 个端点 · app_state 全局状态（llm / registry / kb_docs / meta_store）
      │
调度 core/       AgentOrchestrator（顺序执行 + AgentContext 数据流）· AgentRouter（意图 → 链，保留）
      │
Agent agents/    3 个：IngestionAgent · AnalysisAgent · ScaffoldAgent（只编排，全部 call_tool()）
      │
工具 tools/      23 个注册工具 / 9 个工具模块 / 3 分类
      │
领域包           ① pick_news ② judge ③ chart ④ evidence ⑤ review · shared
      │
基础设施         guard L1-L4 · llm DeepSeek · prompts · observability · retrievers · datasources
      │
数据             真相源（行情 feed / 研判台账 / 拦截观察簿 / 新闻档案 / 词典）→ 运行状态
```

### 2.2 目录与职责

| 目录 | 职责 |
|------|------|
| `static/` | 单页工作台：`index.html`、`app.js`（导航 + KeepAlive 面板）、`modules/`（10 个 ES 模块：analyze / az_trend / verdict / graph / data_layer / overview / render / ui / store / api）、`styles/` |
| `api/` | 4 组 router + `app_state.py`（懒初始化、注册表、配置）+ `models.py`（请求模型） |
| `core/` | `orchestrator.py`（顺序执行 + context 合并）· `agent_router.py`（意图映射）· `factory.py`（依赖装配）· `base.py` |
| `agents/` | Ingestion / Analysis / Scaffold |
| `tools/` | 9 个工具模块（analysis 6 / data 1 / extraction 2）+ `core.py`（FunctionRegistry 与注册） |
| `pick_news/` | ① 筛选新闻：`hot_news/`（热门四条包：采集 → 聚类 → LLM 分类 → 打分 → 2×2 选槽）· `rss_fetcher.py`（权威快讯 + RSS + 检索） |
| `judge/` | ② 判别涨跌幅：`analysis.py`（研判编排入口）· `assessment.py`（LLM 评判）· `assessment_fallback.py`（规则兜底）· `analysis_contract.py`（输出契约）· `judgment/`（重大性 / 幅度 / 融合 / 操作节奏 / 仓位定标）· `intercept.py`（拦截观察簿） |
| `chart/` | ③ 出图供数：`market.py`（指数日线 + 两市成交额 + 交易日历 + 市场环境）· `market_sync.py`（同花顺日线同步） |
| `evidence/` | ④ 依据：`analysis_context.py`（历史佐证 / 基率 / 前情 / 环境 + 完整文本重建）· `persistence.py`（KB 存储） |
| `review/` | ⑤ 复盘回流：`verdict.py`（台账 / 到期 / 裁决 / 统计 / 事件链 / 历史回流） |
| `shared/` | 共享支撑：`lexicon.py`（离线词表）· `calibration.py`（数值口径）· `data_layer.py`（只读巡检） |
| `guard/` | `service.py`（ReliabilityService 统一入口）· `reflector.py`（引擎）· `rule_layers.py`（L1-L4）· `serializer.py` |
| `llm/` | `dashscope_client.py`（DeepSeek 客户端，沿用历史文件名）· `caller.py`（重试 / 缓存 / JSON 解析）· `hook.py`（全局绑定） |
| `prompts/` | 全系统 prompt 唯一来源：extraction / synthesis / playbooks / assessment / hot_news；`domain.py` 兼容门面 |
| `retrievers/` | jieba 领域词典注册（dictionaries / dictionary_registry） |
| `datasources/` | `tushare_client.py`（K 线）· `mock_data.py`（兜底） |
| `eval/` | 热门四选边界样本集与离线对照评分（`golden/hot_news_boundary.json` + `hot_news_eval.py`） |

### 2.3 主通路

```mermaid
graph TD
    U(["浏览器 · 5 页签"])
    A["深度分析<br/>POST /api/analyze/news"]
    H["热门四选<br/>GET /api/analyze/hot-quad"]
    V["研判复盘<br/>/api/verdicts/*"]
    G["时间线<br/>/api/market/index"]
    D["数据层<br/>/api/data-layer · /api/market-feed*"]

    ORCH["AgentOrchestrator"]
    AGENTS["AnalysisAgent → ScaffoldAgent"]
    TOOLS["23 个注册工具"]
    JUDG["judge/judgment"]
    LEDGER[("研判台账")]
    ICEPT[("拦截观察簿")]
    MARKET[("行情 feed")]
    SYNC["market_sync"]
    HOT["pick_news/hot_news"]
    LLM["DeepSeek API"]
    GUARD["ReliabilityService L1-L4"]

    U --> A & H & V & G & D
    A --> ORCH --> AGENTS --> TOOLS
    TOOLS --> JUDG & LLM & GUARD
    H --> HOT --> LLM
    V --> LEDGER
    G --> MARKET
    D --> MARKET
    SYNC --> MARKET
    LEDGER -. 到期 + 真实行情 → 机器裁决 / 人工裁决 .-> V
    LEDGER -. 历史同类 / 在途前情 .-> A
    MARKET -. 指数对账 .-> LEDGER
    A -. 非重大拦截留档 .-> ICEPT
```

> 深度分析走 `AnalysisAgent → ScaffoldAgent`（每请求显式 `set_pipeline`，不经 AgentRouter）；复盘 / 数据层 / 时间线直调领域包，不走 Agent 链；台账通过历史佐证 / 在途前情回流进深度分析。

## 3. 深度分析：新闻研判 → 自动建档

### 3.1 端到端通路（`POST /api/analyze/news`）

```
analysis_router.api_analyze_news
  → _run_analysis_via_agent_chain(intent="news", parsed_data=[{text}])
    → AgentOrchestrator.set_pipeline(["AnalysisAgent", "ScaffoldAgent"]).execute()
      → AnalysisAgent._run_deep_news_chain → call_tool("analyze_news_deep")
        → judge/analysis.analyze_news_text（§3.2）
      → ScaffoldAgent → audit_analysis_scaffold ‖ check_hallucination
  → 链失败 / 无数据 fallback：直调 analyze_news_text + _run_hallucination_check + _attach_scaffold
  → 汇合后处理（只接线一处）：
    · build_action_plan → result["action_plan"]
    · _finalize_analysis：provenance（model / provider / path / kb_hits / generated_at）+ Guard
    · record_news_verdict：重大达标才建 verdict_ledger；
      非重大 → intercept_ledger + verdict_skipped + intercept_id；同资料复用 → verdict_reused
    · 透出 verdict_id / verification / verdict_due_at / fermentation / ferment_due_at /
      caliber / terminal_due_at / scaffold / assessment_stats 等
```

响应同时包含结构化结论与增强字段（`star50_impact` / `materiality` / `judgment_trace` / `next_node` / `base_rate` / `historical_cases` / `active_events` / `market_regime` / `market_turnover` / `volume_price` / `news_facts` / `probabilities` 等），Agent 链与直调路径同形。

### 3.2 研判内部阶段（`judge/analysis.analyze_news_text`）

1. **抽取**：`detect_document_type` + `ThreadPoolExecutor` 并行 `extract_financial_metrics ‖ extract_entities`。
2. **事件预分类**：有 LLM → `_preclassify_event_llm`（轻量 12 类，仅用于选事件框架 / 节点候选 / 历史同类路由，失败回落 `other`）；无 LLM → `judgment.classify_event` 离线降级且 `policy=rule_only`。
3. **判断增强（零编造）**：
   - `prompts.render_event_framework` / `render_next_node_playbook` / `render_terminal_playbook`：按事件类型的常识框架、节点与终局窗口常识清单（常识候选非事实，禁编造日期）；
   - `verdict.find_similar_verdicts` + `verdict.base_rate` → 同类历史佐证与基率（按口径分列渲染）；
   - `verdict.find_active_related` → 在途前情全量注入，不预筛。
4. **市场环境**：`market.market_environment`（regime 分档 + turnover 两市成交额 + index_volume 自身量能 + volume_price 量价定性 + external 关联市场 + kline K 线结构：ATR(14) / MA20 偏离 / 20 日区间位置）→ `_build_market_context`。只有 `user_feed` 真实数据才渲染数字，mock 标「不可用」；自身量能缺失成交量时诚实缺席。量价定性 = 近 5 日均量 vs 前 20 日均量方向 × 同窗涨跌 9 象限，不改 regime，仅作背景。研判末尾用 `judgment.build_position_plan` 生成单点建议仓位（见 §1.1）随结果返回 `position_plan`。
5. **LLM 结构化研判**：`_llm_news_assessment`（JSON 主路径 + 修复一轮 + free-text 降级）；无 LLM → `_heuristic_assessment`。重大且有方向的研判追加 `MAGNITUDE_SAMPLE_EXTRA=2` 次轻量复核采样（`_resample_news_magnitude` → `aggregate_magnitude_samples`），幅度区间中位数聚合写回（见 §1.1）。
6. **语义融合**：`judgment.synthesize`（默认 `llm_primary`）：
   - 重大性只认 `materiality_view`（`is_material` / `confidence` → 强度分 / `impact_scope` → 传导系数 / `basis` / `key_terms` / `key_numbers`）；无有效视图 → 诚实降级 `llm_missing_view` 判非重大、不给幅度；
   - KB 佐证 20%（零命中弃权）+（规则质量 50% + LLM 置信 50%）80% → 置信度标签；
   - 幅度按 §1.1 计算并叠市场项 g，写 `star50_impact.decomposition`；未达门槛删除 `star50_impact`。
7. **next_node 兜底**：LLM 未给或 `dimension=none` → 优先提升 `watch_next` 首条，否则回落验证窗到期节点（`source=fallback`）。
8. **软校验**（`_validate_assessment`，全软错：clamp / 回落 / 告警，不阻断）：
   - 窗口：`_normalize_verification`（trading 3–10）/ `_normalize_fermentation`（固定 30 自然日，basis 截断 200 字）；
   - 节点：`_normalize_next_node`（绝对日期告警、空转节点判无效、`news_stated` 需原文逐字 evidence）；
   - 重大性视图：`_check_materiality_view`（枚举规范化、`key_terms` / `key_numbers` 形态校验；传闻 / 预期语境按 `news_meta` 语义字段处理）；
   - 其他：`_check_star50_impact` / `_check_probabilities`（`p_big_move` 与幅度区间自洽，终局阈值 3%）/ `_check_news_meta`（时效 / 来源 / 存货对冲语义守门）/ `_direction_anchor_warning`（方向锚定留痕，不翻转方向）。

### 3.3 结构化输出契约

| 字段 | 含义 |
|------|------|
| `verdict` / `verdict_grade` | 方向（bullish / bearish / neutral）与强度（major / moderate / minor） |
| `materiality_view` | LLM 独立重大性语义视图：`is_material` / `confidence` / `impact_scope` / `basis` / `key_terms` / `key_numbers` |
| `star50_impact` | `magnitude_pct`（总幅度 α+g）/ `decomposition`（event_pct / market_pct（生效 g）/ market_raw_pct / market_capped / total_pct）/ `basis` / `transmission` / `horizon_days` / `horizon_type` / `magnitude_sampling`（多次取样：n / samples / spread / high_disagreement） |
| `verification` / `fermentation` | 过程观察窗 / 终局结算窗（horizon_days / horizon_type / criteria / source） |
| `next_node` | `dimension` / `in_days` / `horizon_type` / `event` / `criteria` / `basis` / `evidence`，或 `null` |
| `key_signals` / `impact` / `risks` / `watch_next` | 关键信号 / 四维影响（industry / company / tech / market）/ 风险 / 观察点 |
| `probabilities` / `chain_relation` | 命中与大波动概率 / 事件链关系（reinforce / weaken / override / independent，或 `null`） |
| 顶层附加 | `materiality` / `judgment_trace` / `historical_cases` / `base_rate` / `active_events` / `action_plan` / `verdict_id` 等 |

### 3.4 热门四选（`GET /api/analyze/hot-quad`）

`pick_news/hot_news/`（包：`schema` 单一源 / `collect` / `cluster` / `classify` / `score` / `service`）生成当天「AI / 芯片方向 × 国内 / 国际 × 利好 / 利空」2×2 候选（每槽 1 条）：

- **数据源**：主池并发抓取新浪 7×24 / 金十 / 财联社电报 / 华尔街见闻 / 新浪滚动 / 东财搜索 / AI 垂媒 RSS（`rss_fetcher`）；其中新浪 7×24 与新浪滚动波次并发翻页到今日 0 点（覆盖凌晨 / 上午 / 中午稿），建池时按 3 小时时段配额（全天 8 桶；每桶 ≤36 名额按源条数占比分配、每源保底 1；源名额内 AI/芯片召回词命中稿优先占 ≤70%（召回词只决定哪些稿进 LLM 候选，不做语义判断），余下名额时间均匀兜底；总量 ≤288 条；白天只有新浪快讯独供时独得整桶 36 条），防晚间多源高密度快讯挤掉白天稿；主池与联网搜索都过滤黑名单站点、UGC / 自媒体 / 聚合域名与聚合 / 盘点标题（晚报 / 日报 / 汇总 / 一览 / 报纸头版等非单一事件标题），同链 / 同题去重；补充为 LLM 联网搜索（模型不支持联网时自动跳过），只收 `time_verified=True` 的当天稿，主池为空才整体回退；缓存 10 分钟，`?refresh=1` 强制重抓。
- **筛选**：当天优先（不足回退近 24 小时并标注 `window`）；盘面表现类（盘面播报 / 指数与个股涨跌 / 资金流向等无产业增量）由 LLM 分类 schema 字段 `is_market_action` 硬过滤（语义全交 LLM，无正则层）；同事件按标题 bigram 聚类，同一事件最多占 1 槽。
- **分类**：候选聚类交 LLM 语义判断 AI 方向 / 盘面表现 / 方向 / 地域 / 情绪强度 / 置信度 / 关键要素 / `event` 事件归并名（字段表与枚举是 `hot_news/schema.py` 单一源，prompt 契约测试对照锁定）；细分类每批独立采样 3 次（temperature 0.5）后逐字段投票聚合——多数票（is_ai / is_market_action / region / sentiment / confidence / recycled / event）、strength 中位数、terms / categories 频次并集，平票取保守侧（sentiment 平票归 neutral 进灰区）；单次失败只少一票，全失败该批无分类结果（候选不占槽，不提供规则词典降级）。候选 >40 条时先粗筛再完整分类（粗筛失败保留整批，宁多勿漏）；跨境事件按更直接受影响一方归地域。占槽项与灰区项均带 12 类内容标签 `categories`；取样一致度透出：item `sampling_votes`（x/y）、`heat_why`「N 次取样 x/y 一致」、响应顶层 `llm_sampling`。
- **灰区出口**：LLM 判 `neutral` 或 `confidence=low` 的候选不占 4 槽，进响应 `gray` 列表透出供审计；宁空槽不塞假判。
- **排序分**（写入 `heat`，仅同槽候选排序，不设门槛）：符合度 30（30 × 置信权重，terms 数与核心类别加成）+ 影响度 30（`5×strength ≤25` + 多源共现 ≤6 + 硬类别 +2，封顶 30）+ 实时性 15（当天稿平权满分 15、`time_verified=False` 封顶 7.5；非当天旧闻按 `15×exp(−age_h/12)` 衰减，未验证再取 `min(7.5, decay)`；旧闻重炒 ×0.6）+ 权威度 15 − 二手 / 噪音扣分 10；分项写入 `rank_parts`，可读说明写入 `heat_why`。
- **诚实缺席**：某槽无达标样本返回 `item=None` + `reason`，不硬凑；无 LLM 或分类全失败同样诚实空槽（`classifier="none"`，不提供规则降级）；界面提示先打开原文、补全全文再分析。
- **边界样本集**：`financial_rag/eval/golden/hot_news_boundary.json` + `eval/hot_news_eval.py` 离线对照评分（LLM 分类字段 + 灰区判定），测试锁定。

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

- `record()`：新条目一律 `caliber="terminal"`；`fermentation` 缺失补默认 30 自然日（`source="default"`）；去重只在同口径内复用；建档落 `judgment_trace` / `source_region` / `key_signals` / `impact` / `news_meta` / `volume_price` / `position_plan`（建议仓位快照：仓位 / 止损 / 目标 / 修正项 / ATR·MA20·量能因子 / 事件链仓位 `chain_position`）等留证字段。
- `news_meta`（新闻时效 / 存货对冲式投放干扰）：LLM 核验 `event_time` / `freshness` / `source_grade` / `claim_type` / `hedge_level` / `hedge_type` / `hedge_evidence`；`_check_news_meta` 软校验；超 20 天且标 `new` 强制回落 `recycled`；仅 `bullish` 可标对冲，非 none 必须有依据。系统交叉核验：近 7 自然日有大利空建档时，本条大利好强制标记强对冲（`strong` / `counter_negative`）。
- `_decorate()` 派生：`caliber` / `status` / `days_left` / `ferment_days_left` / `terminal_due_at` / `terminal_days_left`；未裁决且未废弃附 `machine_review`（纯派生不落盘）。
- 废弃（`deprecate` / `restore`）：`deprecated` 优先于其他状态；不进任何统计、不自动裁断、不进历史佐证 / 在途前情 / 同资料去重，不可裁决 / 改窗口（需先恢复），可恢复。
- 标的：`resolve_target` 反查 `stocks_extended.json` + `STOCK_MAP` → A / HK / UNLISTED / UNKNOWN（不猜代码）。

### 4.2 到期计算与行情验证

- `compute_due(created_at, window, calendar, max_days)`：`calendar` 精确加天；`trading` 用交易日历（`market.trading_calendar`，指数 K 线行反推）数真实交易日；`user_feed` 覆盖到期日 → 精确；无日历 → `ceil(days*7/5)+1` 近似 + `due_is_estimate`。终局窗用 `_TERMINAL_MAX_DAYS`（固定 30）。
- 行情来源：`chart/market.py` 用户每日 feed → mock 兜底，显式标 `data_source`；feed 文件 `data/market/market_daily.json`（指数 OHLCV + 两市成交额，按日期 upsert）。
- 自动同步（`chart/market_sync.py`，机制见 §7.4）：同花顺官方金融数据抓指数 / ETF 日线 + 两市成交额 → 写同一 feed；`web.py` 后台线程启动补录 + 每 5 分钟轮询（交易日 15:05 后每日同步一次；`MARKET_AUTO_SYNC=0` 可关），另有 `POST /api/market-feed/sync` 与 `python -m financial_rag.chart.market_sync`（含 `--backfill-turnover YYYY-MM-DD`）手动触发。
- `POST /api/verdicts/{id}/price-ref` → 补到期行情快照（`phase=reaction|fermentation`）。
- `POST /api/verdicts/{id}/window` → 改观察窗 / 终局窗（终局窗固定自然日、固定 30 天，留 `original_fermentation`；人工裁决拒改；机器收集裁决改窗即作废待重收）。
- `POST /api/verdicts/auto-adjudicate` → 到期未裁决自动补当前口径行情 + 自动收集机器裁决。

### 4.3 机器裁决与人工裁决

- `machine_suggest(entry)`（派生建议 `machine_review`）：仅对已到期未裁决条目——方向相反 → `wrong`；方向一致且落在预期区间 → `correct`；幅度低于近端 → `unfermented`；超出远端 ≤2× 仍 `correct`（记 `overshoot_ratio`）、>2× → `inconclusive`；`hedge_level=strong` / 中性 / 同链 override → `inconclusive` / `superseded`；行情不可用 / mock / 窗口未走完 → `verdict=None` + 诚实原因。
- `collect_machine_reviews()`（挂 `auto-adjudicate`）：到期 + 窗口走完 + 真实行情 → 用 `machine_suggest` 落盘 `review`（`source="machine"` + 证据快照）；不硬判。
- 人工裁决 `save_review`（`POST /api/verdicts/{id}/review`）：`correct` / `wrong` / `inconclusive` / `unfermented` / `superseded`；落 `source="human"`（优先级最高，覆盖机器裁决留 `overrode_machine`），可 `confirm_machine`。

### 4.4 事件链与黑天鹅熔断

- 分析时 `find_active_related` 全量注入在途前情 → LLM 给 `chain_relation`（reinforce / weaken / override / independent）→ 建档落 `chain` + 反向 `chain_links`；override 不自动关闭旧条目。人工 link / unlink 兜底。
- 事件关系（前情 / 后续 / `combined_view`）仅作文字说明，**不参与预测带计算**；每条研判按自身锚点 / 窗口独立画带。
- **自动成链**（读取时派生，`_compute_guards`）：高影响事件（`verdict_grade=="major"` 且非废弃 / 非黑天鹅 / 非熔断）= 链头（`chain_start=True`，链尾 = 链头终局到期日）；一般 / 低影响条目须同时满足「建档时刻落在链头闭环周期（链头建档日 → 链头终局到期日）内」且「其事件链关系 `chain.relation` 为 reinforce / weaken / override 并沿 `related_verdict_id` 可追溯到该链头（直接或经成员传递）」，才自动并入该链（派生 `chain_id` / `chain_role` / `chain_end`）；无链关系 / `independent` / 指向已排除或独立条目的条目为独立条目不进链；黑天鹅与熔断作废条目不进链。
- **黑天鹅**：LLM 输出 `black_swan`（人工可标 / 取消）；黑天鹅不开启链、不进统计、不自动裁断 / 注入分析。
- **熔断保护**：对每个非废弃黑天鹅，黑天鹅时在途的未裁决条目、以及熔断期内新建条目（直到下一条非废弃 / 非黑天鹅 major 重启）标 `circuit_breaker=True`，不进统计 / 裁断。
- **排除与写保护**：`_active_entries` 排除 deprecated / 黑天鹅 / 熔断作废 → 接入 `summarize`、基率、`find_similar_verdicts`、`find_active_related`；`save_review` / `update_window` 对黑天鹅与熔断作废抛 `ValueError`。

### 4.5 口径分列统计（`summarize`）

顶层 `hit_rate` / `calibration` / `magnitude` 恒为 `None`；统计读 `by_caliber.terminal` 与 `by_caliber.reaction_v1`（废弃 / 黑天鹅 / 熔断作废只在 `summary` 单列计数）：

- **命中率** = `correct / (correct + wrong)`；`inconclusive` / `unfermented` / `superseded` 单列不进分母；`review_sources` 分列 human / machine。
- **概率校准**：Brier + 可靠性分箱，只用已兑现样本；`p_big_move` 阈值按口径取（终局 3% / 旧 1%）；空样本 `brier=None`。
- **幅度对账**（`magnitude_stats`）：只统计裁决窗走完且有 `magnitude_check` 的样本；`bias_pct` = 实际 − 预期区间中值按方向归一后的中位数。
- **里程碑对账**（`milestone_stats`）：按观察窗取快照（reaction → `price_ref` / terminal → `ferment_price_ref`，仅终局口径出 terminal 窗）；`n` / `in_range_rate` / `bias_pct` / `n_mock` 只统计窗口走完样本。
- **买卖点对账**（`trade_stats`）：建档锚点进、区间远端止盈、锚点 ∓5% 止损；按收盘价逐日先到先判 `hit` / `stopped` / `miss` / `pending`，胜率 = `hit/(hit+stopped+miss)`；窗末守住 `hold` / `fade` 另算 `hold_rate`；`max_adverse_pct` 供校准止损。
- **行情分档 × 回调判别**（`regime_stats`）：窗末累计涨跌落 ±1% 中性带或 `uncertain` → 不进 `tv_hit_rate` 胜负分母；`trend_view_check` 记 `path_min_pct` / `path_max_pct`。
- **量价定性 × 战绩**（`volume_stats`）：按建档落盘的 `volume_price.label` 分桶（放量上攻 / 缩量反弹 / 温和上涨 / 放量滞涨 / 量价平稳 / 缩量整理 / 放量杀跌 / 温和下跌 / 缩量阴跌 / unknown）；旧条目归 unknown 不回填。
- **建议仓位档 × 战绩**（`position_stats`）：按建档落盘的 `position_plan.position_pct` 分档（轻仓试探 <25 / 中仓 25–49 / 重仓 50–69 / 全仓 ≥70 / unknown），附档内均仓位与均止损；旧条目归 unknown 不回填。
- **手段 breakdown**（`means_stats`）：九维分桶（KB 命中 / 置信度档 / 事件类型 / 强度档 / 是否降级 / 新闻时效 `news_lag` / 存货对冲 `news_hedge` / 事件链关系 `chain`（reinforce / weaken / override / independent / none）/ 成链角色 `chain_role`（head / member / none））；旧条目归 `no_trace` / `unknown` / `none`。
- **地域对比**（`region_stats`）：按 `source_region`（domestic / international / unlabeled）分桶。
- **注入 prompt 的同类基率**：按口径分列渲染，优先终局口径，无样本时回落旧口径并显式标注。

### 4.6 重大性拦截观察簿（`judge/intercept.py`）

被重大性门槛拦下的新闻不入台账，但拦截是否精准要有据可查：

- **存储**：`data/knowledge_base/source/intercept_ledger.json`（source 层 · 不可再生），单文件 JSON + RLock + 原子写。
- **留档 `record()`**：拦截时的 `materiality`（语义重大性置信 / 影响面 / 依据，离线降级为分数 / 门槛；原因 / 事件类型）+ `gate` 决策全貌 + 方向 / 置信度 / 摘要前 300 字 / 指纹 / 地域 / 市场分档；同资料重析复用既有条并保留首次拦截日锚点。
- **窗口观测 `_observe()`（读取时派生，不落盘）**：拦截日起 30 自然日，锚点 → `min(截止日, 真实 feed 最新交易日)` 科创50 累计涨跌；窗走完且 |涨跌| ≥ 3% → `suspected_miss`（疑似误杀）；窗走完未达 → `cleared`；窗未走完 → `observing`（已现大波动标 `early_warning`）；真实 feed 缺席 → `no_data` 诚实给原因（mock 永不参与）。
- **汇总 `summarize()`**：走完数 / 疑似误杀数 / 拦截成立数 / 观察中 / 缺席数 / 大波动率（只统计窗走完样本）。
- **端点**：`GET /api/analyze/intercepts`；非重大分析返回 `intercept_id`。

### 4.7 前端展示约束

- 时间线（`graph.js`）：点位取自 `GET /api/market/index`（feed → mock 兜底，显式标 source）；无锚点不画目标带；建档后无行情画「行情待登记」区，不补造点位；不画当日涨跌幅；里程碑旗标带同口径历史区间命中率；可导出 / 复制 SVG；已废弃条目不入图；v3 自动成链按链展示（目标带按链头自身锚点与窗口绘制，不跨事件合成）。
- 复盘（`verdict.js`）：卡片展示四维影响 / 关键信号（旧条目不补造）、手段构成、事件关系（仅文字说明）、幅度多次取样明细（③ 技术明细：三次各自区间 → 综合中位数 + 分歧度，高分歧警示）；按链分组展示（链头 / 链尾闭环日 / 成员数，链组到期未裁整组浮顶）；黑天鹅 / 熔断作废徽标与人工标记；二者不进待裁决计数与自动裁断、仅「全部」筛选可见。
- 深度分析（`analyze.js` + `az_trend.js`）：结论卡 → 看板（走势主图 + 事件次序 / 持仓位置推荐 / 同类事件胜率）→ 吸顶阅读条 → 四段手风琴 → 技术明细。走势主图取 `GET /api/market/index?days=140`（近 120 交易日 + 未来窗，叠加预判区间带 / 目标位 / 需观察节点 / 过程观察窗 / 闭环节点，图注显式标 mock），底部成交量副图 + 量比线；结论卡附两市成交额 / 科创50 量能 / 量价定性 chip（仅真实 feed），长期低量时额外给「交易价值偏低，持仓保持谨慎」警示条；持仓位置推荐直接消费后端返回的 `position_plan`（新条目不再前端镜像计算，旧结果无该字段时回退旧公式）。结论卡与技术明细展示幅度多次取样（各自区间 → 中位数、分歧度，高分歧警示）；热门卡片底部展示取样一致度（x/y）。

## 5. API 一览（22 个端点）

| 模块 | 方法 路径 | 用途 |
|------|-----------|------|
| `analysis_router` | `GET /api/config` | 前端启动配置（模型 / 工具数 / Agent 数 / mock / kb_status / init_errors） |
| | `GET /api/analyze/hot-quad` | 今日 AI·芯片热门四条（`?refresh=1` 重抓） |
| | `GET /api/analyze/intercepts` | 重大性拦截观察簿（留档 + 30 日窗口观测） |
| | `POST /api/analyze/news` | 新闻研判主入口（text / query / source_region） |
| `verdict_router` | `GET /api/verdicts?status=&limit=` | 台账列表 + 统计（附派生标记与自动成链字段） |
| | `GET /api/verdicts/{id}` | 条目详情（状态 / 天数派生） |
| | `POST /api/verdicts/auto-adjudicate` | 到期自动补行情 + 自动收集机器裁决 |
| | `POST /api/verdicts/{id}/price-ref` | 补到期行情快照（phase=reaction\|fermentation） |
| | `POST /api/verdicts/{id}/review` | 人工裁决 / 确认机器预裁 |
| | `POST /api/verdicts/{id}/window` | 改观察窗 / 终局窗 |
| | `POST` `DELETE /api/verdicts/{id}/chain` | 人工关联 / 解除前情 |
| | `POST` `DELETE /api/verdicts/{id}/deprecate` | 废弃 / 恢复条目 |
| | `POST` `DELETE /api/verdicts/{id}/black-swan` | 人工标记 / 取消黑天鹅 |
| `data_router` | `GET /api/data-layer` | 数据层全景（存储归属 / 数据流 / 元数据覆盖率，只读） |
| | `GET /api/market/index` | 指数点位序列 + 交易日历（只读） |
| | `POST /api/market-feed` | 行情每日登记（指数 OHLCV + 两市成交额，按日期 upsert） |
| | `POST /api/market-feed/sync` | 同花顺官方数据自动同步最近交易日 + 缺口补齐 |
| `kb_router` | `GET /api/kb/status` | 知识库状态（顶栏 / 概览） |
| | `GET /api/kb/history` | 历史存量学习记录（前端已不消费，保留兼容） |

计数：analysis 4 · verdict 12 · data 4 · kb 2 = **22**。

## 6. 调度、Agent 与工具

### 6.1 执行语义

- **AgentContext**：`raw_input` / `parsed_data` / `extracted_features` / `intermediate_findings` / `final_answer` / `metadata`，Agent 间唯一数据通道。
- **context_updates 合并**（`orchestrator._apply_updates`）：dict 字段 merge、list 字段 extend、标量覆盖；未知 key 落入 metadata。
- **orchestrator 每请求新建**：pipeline / context 是实例级可变状态，共享会串台；`_run_analysis_via_agent_chain` 显式 `set_pipeline(["AnalysisAgent","ScaffoldAgent"])`、`metadata={"intent": "news", ...}`。`AgentRouter` 只保留意图 → 链映射（Web 无自由查询入口）；台账 / 复盘端点直调 verdict 工具，不走 Agent 链。
- **ScaffoldAgent 通用接口**（metadata 传入）：`scaffold_structured` / `scaffold_stats` / `scaffold_materiality` / `scaffold_source_text` / `scaffold_source_items` / `scaffold_mode`（"rag" | "analysis"）/ `scaffold_text`；无通用字段时 fallback 到 `retrieved_items` / `final_answer`。
- **守卫**：`scripts/check_agent_delegation.py` + CI `arch-guard` 禁止 Agent 直接调用 LLM / API / Guard / tushare 等，强制 `call_tool()`。

### 6.2 Agent 清单（3 个，`agents/`）

| Agent | 职责 | 调用的工具 |
|-------|------|-----------|
| IngestionAgent | 文件 / 文本 / 目录摄取，清洗 + 门控 + 分类 + 元数据 | extract_document_metadata, detect_document_type, parse_pdf_file |
| AnalysisAgent | 按 intent 分发 4 条工具链，渲染 Markdown | news（Web 主线）：analyze_news_deep → render_analysis_markdown；kline：analyze_kline → generate_kline_analysis；event_impact：fetch_date_events ‖ fetch_kline_context → assess_event_impact → render_analysis_markdown；report / general：extract_financial_metrics ‖ extract_entities → generate_search_queries → score_extraction_quality → synthesize_report → render_analysis_markdown |
| ScaffoldAgent | 脚手架强化：确定性契约 / 证据 / 一致性 / 降级审计 + 防幻觉（链末端，零 LLM） | audit_analysis_scaffold ‖ check_hallucination |

（‖ = ThreadPoolExecutor 并行；ScaffoldAgent 两个工具独立降级，互不连累。）

### 6.3 意图 → Agent 链（`core/agent_router.py`）

| intent | 触发 | 链 |
|--------|------|----|
| kline | 走势 / MACD / 涨跌… | Analysis → Scaffold |
| event_impact | 利好 / 利空 / 大事… | Analysis → Scaffold |
| report | 财报 / 营收 / 净利润… | Ingestion → Analysis → Scaffold |
| news | 新闻 / 资讯 / 公告… | Ingestion → Analysis → Scaffold |
| general | 兜底（`_DEFAULT_CHAIN`） | Ingestion → Analysis → Scaffold |

链的区分度只有「是否带 Ingestion」；行为差异由 `metadata.intent` 驱动 AnalysisAgent 内部分发。

### 6.4 工具清单（23 个 / 9 个模块 / 3 分类，`tools/`）

| 分类 | 数量 | 工具 |
|------|------|------|
| analysis | 14 | analyze_news_deep, analyze_kline, generate_kline_analysis, assess_event_impact, synthesize_report, render_analysis_markdown, audit_analysis_scaffold, check_hallucination, score_extraction_quality, record_news_verdict, fetch_verdict_price_ref, review_news_verdict, link_verdict_chain, unlink_verdict_chain |
| data | 4 | fetch_date_events, fetch_kline_context, fetch_kline_report, parse_pdf_file |
| extraction | 5 | extract_document_metadata, detect_document_type, extract_financial_metrics, extract_entities, generate_search_queries |

模块结构：`core.py` 基础设施 + `__init__.py` 门面；`data/` kline_tools；`analysis/` analysis_tools / event_impact_tools / report_tools / scaffold_tools / scoring_tools / verdict_tools；`extraction/` extraction_tools / document_parse_tools。

LLM 依赖经 `llm/hook.py` 全局单点绑定：`create_financial_registry()` 启动时 `bind_llm(llm)`，工具内 `bound_llm()` 取实例、`llm_call` / `llm_json` 统一调用（显式 `llm=` 优先，无 LLM 返回 None）；verdict_tools 无 LLM 依赖。

### 6.5 护栏与质量校验统一入口

- `guard/service.py` 的 `ReliabilityService` 是唯一入口：source 归一 + mode 显式传参 + `check` + **空输入显式 `skipped`**（`empty_answer` / `no_sources`）。所有调用点必须经由它，禁止直接实例化 `HallucinationGuard`。
- **guard 链路保护**：guard 是增益不是主链依赖——`serialize_guard_result` / `check_hallucination` / `_run_hallucination_check` / `_extract_hallucination` 异常或结果缺失，均降级为显式 `skipped`（`skip_reason=guard_error`，前端显示「未校验（防幻觉校验不可用）」）；`audit_analysis_scaffold` 失败降级为 `scaffold=None`，两者互不连累。
- 引擎侧 `reflector.HallucinationGuard` 运行时 L1-L4 确定性规则层恒跑（来源 / 数值 / 引用 / 结构，零 LLM、毫秒级、全软错不阻断）；L5/L6 LLM 层与离线 RAGAS judge 已删除。
- 诊断明细经 `serializer` 白名单透出；前端默认只展示「可信度 高/中/低 + 未核实条目」，层得分 / 计分公式折叠在「校验明细」。
- 新闻解读页隐藏可信度与融合置信度展示（易误导）；后端仍四层恒跑、写台账。

## 7. 领域主线包与基础设施

产品主线按「筛新闻 → 判涨跌 → 出图 → 依据 → 复盘」组织为 `pick_news` / `judge` / `chart` / `evidence` / `review` 五个包及 `shared` 共享支撑（文件组成见 §2.2，每个包 `__init__.py` 有导览）。以下只列包内规则与机制。

### 7.1 `judge/judgment/`（自研评判机制，零 LLM、零网络）

- **assets.py**：硬口径常量与规则资产——`MATERIALITY_THRESHOLD=40`（仅 `rule_only`）、`MAGNITUDE_CAP=20.0`、`W_KB=0.2 / W_SELF=0.8 / W_RULE_IN_SELF=0.5`、12 类事件白名单（`llm_primary` 不参与）、指数幅度经验基线区间、`load_star50()`（只做指数元信息与词典注入）。
- **rules.py**（`rule_only` 离线降级）：`classify_event` / `score_materiality`（板块级事件裸命中即过；其他需量化或行业级措辞；澄清 / 否认 / 传闻 −25；盘面行情句不计硬分，按三级分级参考）/ `transmission_factor`（1.0 / 0.8 / 0.6 / 0.5）/ `score_kb_support` / `score_rule_quality` / `llm_confidence_score` / `detect_contradiction` / `confidence_label`。
- **magnitude.py**：`rule_magnitude`（方向性区间非对称；grade 乘数 major 2.0 / moderate 1.0 / minor 0.55；`window_factor`）、`kb_magnitude`（零命中不校准）、`normalize_llm_magnitude`（非法 / 越界丢弃）、`aggregate_magnitude_samples`（多次取样中位数聚合 + spread / high_disagreement meta）、`market_term`（市场项 g）等。
- **synthesize.py**：融合总装。重大性策略：`llm_primary` 只认 `materiality_view`，无视图诚实降级 `llm_missing_view`；`rule_only` 仅无 LLM 离线降级。终局锚定：`window_factor = min(3.0, sqrt(终局自然日 / 7))`；`star50_impact.horizon_*` 取自终局窗；`trace.magnitude` 记 `window_factor` / `terminal_days` / `grade_factor`。
- **action.py**：`build_action_plan`——关注窗口 / 兑现条件 / 离场条件三段式操作节奏参考（纯规则、不含价位、不编造日期）；未达门槛或方向中性返回 `None`。
- **position.py**：`build_position_plan`——建议仓位单点定标（ATR 止损 + 风险预算 + 量能 / K 线修正，见 §1.1）；前端与结算对账统一消费该结果，旧条目由 `verdict_tools._position_pct` / `TRADE_STOP_PCT` 回退兜底。

### 7.2 `judge/analysis*` 与 `evidence/`

- `analysis.py` 编排入口与门面；`assessment.py` 为 LLM 评判引擎（JSON 主路径 + 修复一轮 + free-text 降级 + `_resample_news_magnitude` 幅度复核采样）；`assessment_fallback.py` 提供降级解析器、规则兜底与 prompt 截断（`_PROMPT_TEXT_LIMIT` 单一截断真相源）。
- `analysis_contract.py`：输出契约软校验（verification / fermentation / next_node / star50_impact / probabilities / verdict_grade）。
- `evidence/analysis_context.py`：prompt 上下文构造 + `build_full_analysis_text`（API Guard 与 ScaffoldAgent 共用的唯一文本真相源）。
- `evidence/persistence.py`：KB / 元数据 / 学习记录 / 台账原子写与目录派生。

### 7.3 `review/verdict.py` · `judge/intercept.py`

verdict 见 §4；intercept 见 §4.6。

### 7.4 `chart/market.py` · `market_sync.py`

- `market.py`：指数行情 + 两市成交额，用户每日 feed → mock 兜底，显式标 `data_source`；交易日历由 K 线行反推；`market_environment` 产出 regime 分档 / turnover / index_volume / volume_price（量价定性：5 日均量 vs 前 20 日均量 × 同窗涨跌 9 象限）/ external / kline（`kline_position_state`：ATR(14)%、MA20 偏离、20 日区间位置，只读真实 feed）供研判与仓位定标。
- `market_sync.py`：同花顺官方金融数据自动同步（`fuyao.aicubes.cn`；指数 `/api/a-share-index/prices/historical`，ETF `/api/fund/market/historical`；需 `HITHINK_FINANCE_API_KEY`）——只写已收盘交易日、未变化不重写、失败不阻断服务；多日未启动按本地最新日期回退抓取起点并一次补齐缺口（`_sync_start` + `_select_rows` 最近窗口 ∪ 缺口行）。限制：指数历史仅近 5 年、无分钟 K；源非实时。

### 7.5 `pick_news/hot_news/` · `shared/lexicon.py` · `shared/calibration.py`

- **hot_news/**：今日热门四条包（`schema` 单一源 / `collect` / `cluster` / `classify` / `score` / `service`，详见 §3.4）；边界样本集与离线对照评分见 `eval/`。
- **lexicon**：关键词 / 公司名 / 行业名语义词表统一配置（读 `data/dictionaries/lexicon.json`），加词只改 JSON；`llm_primary` 主链路不消费（仅 `rule_only` 降级使用，热门四条已无词典兜底）。
- **calibration**：研判数值口径单点配置（门槛 / 权重 / 乘数 / 窗口 / 折扣 / 策略开关），可调可校准。

### 7.6 `shared/data_layer.py`

纯加层、零侵入只读巡检：`STORE_REGISTRY`（存储归属 / 路径 / 可否再生 / 重建来源）+ `FLOW_MAP`（操作 → 落库数据流）+ `inspect_live_state` + `metadata_coverage`。硬约束：严格只读，不写文件、不触发重建，独立于 `app_state._state`，服务启动前可用；路径运行时从 config 派生。`GET /api/data-layer` 返回全量；前端正文只展示金融真相源与行情登记，其余收进「其他基建」折叠。

### 7.7 `retrievers/`

混合检索主链路已移除，仅保留现役 2 个模块：`dictionaries.py`（内置 jieba 领域词 `JIEBA_FINANCE_WORDS`）+ `dictionary_registry.py`（内置词与 `data/dictionaries/*.json` 的 `jieba_words` 合并注入 jieba；`load_star50()` 运行时追加成分股名）。

### 7.8 `llm/` · `prompts/` · `observability/`

- **llm/**：`DeepSeekLLM`（`dashscope_client.py`，兼容别名 `DashScopeLLM`）+ `LLMCaller`（重试 / 缓存 / JSON 平衡括号解析）+ `hook.py`（`bind_llm` / `bound_llm` / `llm_call` / `llm_json`）。主模型 `deepseek-flash`（`LLM_MODEL` 可覆盖）；`LLM_BASE_URL` 默认 `https://api.deepseek.com`。Chat 走 OpenAI 兼容端点（httpx，默认 `enable_thinking` 关闭，翻译为 `thinking: {"type": "disabled"}`，防推理 token 挤占 JSON 输出）。DeepSeek 仅提供 Chat（含 function calling）：无 Embedding / Rerank / 联网搜索。
- **prompts/**：全系统 LLM prompt 唯一来源，按场景拆分为 `extraction` / `synthesis` / `playbooks` / `assessment` / `hot_news`，`domain.py` 兼容门面，`__init__.py` 聚合导出；占位符与输出 schema 由 `tests/test_prompts_contract.py` 锁定。含 `EVENT_REASONING_FRAMEWORK` / `NEXT_NODE_PLAYBOOK` / `TERMINAL_PLAYBOOK` 三套按事件类型渲染的常识清单。
- **observability/**：`tracing.observe_span` 收口 Phoenix / OpenInference 埋点（默认关闭走 no-op，未装 OTLP 导出器不报错）；覆盖 LLM 调用；Phoenix 隔离在独立 `.venv-obs`。

### 7.9 `datasources/`

`tushare_client`（K 线 / 技术指标 / 标的搜索）+ `mock_data`（无 Key / 无权限兜底，显式标 `data_source`）。新闻抓取源在 `pick_news/rss_fetcher.py`。

## 8. 数据与存储

### 8.1 分层（`data/knowledge_base/`，路径由 `config.kb_dir` 派生，详见 `data/README.md`）

| 层 | 性质 | 内容 |
|----|------|------|
| `source/` | 真相源 · 不可再生 · 入库 | `kb_docs.json` / `news_metadata.json` / `news_archive.jsonl` / `verdict_ledger.json` / `intercept_ledger.json` |
| `state/` | 运行状态 · 可删 · 不入库 | `stats.json` / `.kb_version` / `conversations/` / `learning/` |

另有：

- **行情 feed**：`data/market/market_daily.json`（指数 OHLCV + 两市成交额，按日期 upsert；独立于 KB 分层，是复盘指数验证与时间线的真实源）。
- **词典资产**：`data/dictionaries/`——`lexicon.json`（语义词表：12 类事件关键词与幅度基线 / 板块级措辞 / 语境词 / 降级启发式正负词，`shared/lexicon.py` 读取；仅 `rule_only` 降级使用）、`stocks_extended.json`（`resolve_target` 标的映射 + 同义词组）、`star50_members.json`（成分股 + meta 诚实口径 `authoritative=false`；只取指数元信息并把成员名注入 jieba，不参与重大性计分与传导系数）。
- **输入区**：`data/financial/`（人工资料目录，代码只读不写；旧数据管理入口已下线）。

### 8.2 写入与一致性

- 研判建档 / 裁决 / 行情快照写 `verdict_ledger.json`（单文件 + RLock + 原子写）；非重大拦截留档写 `intercept_ledger.json`（同模式，窗口观测读取时派生不落盘）。
- 行情 feed 唯一写入口为 `POST /api/market-feed`（及内部 `market_sync`）；数据层页签可手工登记兜底。
- `shared/data_layer.py` 只读巡检，不写任何文件。
- 旧 `index/` 派生索引层不再创建（混合检索已移除）。

## 9. 前端

- `index.html` + `app.js`：Vue 3 CDN，全局 reactive store + `<keep-alive>` 动态面板；面板切换由 `store.panel` 驱动，各面板 `onActivated` 刷新，跨面板联动走 store。
- 13 个 ES 模块：`analyze` / `az_trend` / `verdict` / `graph` / `data_layer` / `overview` / `chat` / `chain` / `quality` / `render` / `ui` / `store` / `api`；无构建步骤。
- 导航（`app.js` NAV）：核心研判（深度分析 / 研判复盘（带已到期计数）/ 时间线）→ 数据（数据层）→ 支撑工具（系统概览）；`store.panel` 默认 `'analyze'`。
- 顶栏：知识库状态徽章、元数据计数、MOCK 标识、模型信息；健康横幅展示初始化错误。
- 静态资源 `RevalidateStaticFiles` 强制 `Cache-Control: no-cache`（回源 304），避免前端重构后老访客看到旧资源。
- 各页签功能见 §5 端点表与 `static/modules/overview.js`。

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
| `DEEPSEEK_API_KEY` | 空 | DeepSeek API 凭证；无 Key 时研判走 `rule_only`、追问不可用 |
| `LLM_MODEL` | `deepseek-flash` | 主模型 |
| `LLM_BASE_URL` | `https://api.deepseek.com` | DeepSeek 兼容端点基址 |
| `TUSHARE_TOKEN` | 空 | Tushare Token（无权限自动回落 mock） |
| `HITHINK_FINANCE_API_KEY` | 空 | 同花顺金融数据 API Key（指数日线自动同步） |
| `HITHINK_BASE_URL` | `https://fuyao.aicubes.cn` | 同花顺金融数据基址 |
| `MATERIALITY_POLICY` | `llm_primary` | 重大性判决策略（`llm_primary` / `rule_only`） |
| `MOCK_MODE` | `false` | 数据源 API 全面 mock（LLM 不 mock） |
| `MARKET_AUTO_SYNC` | `1` | `0` 关闭行情自动同步线程 |
| `PHOENIX_ENABLED` / `PHOENIX_ENDPOINT` / `PHOENIX_PROJECT` | `false` / `http://localhost:6006` / `financial-rag` | 可观测性（默认关闭） |
| `WEB_HOST` / `WEB_PORT` | `127.0.0.1` / `8000` | 监听地址 |

### 10.3 测试与评估

```cmd
python -m pytest tests/ -q                # 16 个测试文件 / 360 条离线用例
python -m pytest -m critical -q           # P0 命脉快跑
```

- **用例分级**（`pytest.ini`）：执行形态 `unit` / `integration` / `regression` / `slow`，重要性 `critical`；`--strict-markers` + `tests/conftest.py` 收集期门禁（每个用例必须带至少一个执行形态 marker）。
- **Mock 约定**：只 mock 数据源 API（Tushare / RSS / 指数行情）；conftest autouse fixture 删除 `DEEPSEEK_API_KEY`，避免误触真实 API；LLM 仅在测试显式调用时才真实。
- **契约锁**：prompt 占位符与输出 schema 由 `tests/test_prompts_contract.py` 钉死；台账口径由 `tests/test_verdict_ledger.py` 钉死；幅度语义由 `tests/test_judgment_magnitude.py` 钉死。
- **迭代期约定**：不把全量 `pytest` 当改动门禁；需要验证时对正在改的通路做轻量探针。

### 10.4 架构守卫与 CI

- `scripts/check_agent_delegation.py` 与 `.github/workflows/ci.yml` 的 `arch-guard`：Agent 不得直接调用 LLM / API（`llm.chat` / `HallucinationGuard(` / `tushare_client` 等），强制 `call_tool()` 委托；全量 Python 语法扫描。
- CI 三个 job：`lint`（核心模块导入检查）、`test`（pytest + 覆盖率）、`arch-guard`；当前 `workflow_dispatch` 手动触发。

## 11. 已知限制与后续路线

### P0 — 影响研判闭环正确性
1. **真实行情源非实时**：同花顺官方金融数据自动同步指数日线 + 两市成交额（需 API Key；指数历史仅近 5 年），盘中不采今日半截 bar；Tushare 全接口无权限。
2. **终局口径为经验初值、无实测校准**：窗口系数 `sqrt(d/7)` 封顶 3.0、`p_big_move` 阈值 3%、终局窗固定 30 天、地域 / 量能 / 市场项系数均为经验值；待台账样本充足后实证校准。
3. **操作节奏参考卡口径未同步**（`judge/judgment/action.py`）：关注窗口 / 兑现条件 / 离场条件仍锚短期验证窗，与终局结算口径冲突；`verification` 缺失时幅度窗天数回落可能被标成验证窗。

### P1 — 通路跑通后清理
4. **存储迁移 PostgreSQL**（已拍板 · 待开工）：当前 JSON 单文件 + RLock + 原子写，整表重写、无跨进程锁；方向：真相源入 PG，派生检索索引可重建，`persistence.py` 换实现留签名。
5. **AnalysisAgent 两条入口未收敛**：Agent 链与 `_run_analysis_via_agent_chain` 直调并存。
6. **AgentRouter 关键词正则分类** → LLM / Planner 路由；公司名硬编码正则与 `STOCK_MAP` 双份维护。

### P2 — 历史债（明确降级，不阻塞业务）
7. `orchestrator.history` 无界增长；tool call ID 秒级时间戳会撞。
8. **测试端到端对齐**：当前按模块组织，仍待按业务通路对齐端到端。
9. 已清理项：死代码模块与僵尸注册工具已删除；旧页签 / 5 阶段 Pipeline / 旧 CLI 子命令 / 混合检索已下线（见 §1.3）。
