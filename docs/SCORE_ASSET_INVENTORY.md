-
# 评分资产归属盘点（Score Asset Inventory）

> 目的：把现有的「分数 / 评分标准 / 置信信号 / 口径数字 / 台账统计」逐项归位，作为
> 「scoring 后续拆分、改名、去词汇化」的依据。本文档只做盘点，不改变任何运行时行为。
>
> 背景（2026-12-23）：评分体系不再按「流程质检」定位，改为两条辅助主线——
> 线 1 去词汇化 / 朦胧边界感；线 2 实战验证的数字资产。
>
> 盘点范围：`financial_rag/`（agents / core / tools / judge / review / guard / pick_news /
> shared / prompts / api）与 `data/dictionaries/lexicon.json` 中与评分、口径、置信、
> 台账统计相关的部分。

---

## 1. 归属分类定义

| 类别 | 名称 | 性质 | 红线 |
|------|------|------|------|
| **L1** | 边界感信号（判断质量信号） | 软信号：方向 + 置信 + 依据（引文/逐字）+ 灰区 | 可朦胧、可存疑；**不直接当硬拦截、不直接写契约枚举、不直接定仓位** |
| **L2** | 实战数字资产（口径与校准） | 硬数字：阈值 / 权重 / 乘数 / 命中率 / Brier / 对账 / 基率 | 确定性可复算；样本不足必须如实标注（`None` / `reliable=False`）；LLM 不生成数字 |
| **G** | 防幻觉护栏（guard） | 确定性检验：L1-L4 来源锚定 / 数值一致 / 引用 / 结构 | 留在 `guard/`，不属于 scoring 两条主线 |
| **C** | 输出契约（枚举 / schema / 校验） | 前后端 / 台账 / 融合共享的枚举与字段形状 | 必须硬、可复现；不交给 LLM 自由发挥、不「朦胧化」 |
| **X** | 退役 / 待退（旧评分流程） | 与两主线无关的旧流程分、写死指标分、死代码 | 拆分/改名时优先退役或转内部遥测 |

两线闭环关系：**L1 产出朦胧判断和置信；L2 用实战结果检验这些置信准不准、边界阈值该定在哪。**
L1 输入也会进 L2 的对账样本（如 probability → Brier）。

---

## 2. 总体结论

1. **线 2 已是实质资产，但没被立成主线**：台账对账体系（命中率 / Brier 可靠性分箱 / 幅度
   对账 / 里程碑 / 手段 / 地域 / 行情分档 / 买卖点 / 基率）已有大量代码与落盘结构，
   但「数字资产」这个概念只散落在 `review/verdict.py`、`shared/calibration.py`、
   `judge/judgment/`、`verdict_tools.py` 里，没有统一归属与校准清单。
2. **线 1 只有碎片（热门四条试点后已有首个完整样本）**：已有置信度、`materiality_view`（置信 + basis + key_terms/key_numbers）、
   `key_signals.evidence` 逐字率、hot-quad 的 `confidence` + `reason/terms` + 灰区出口（`gray` 列表）、
   `validation_warnings`、`gate_mismatch`；仍缺置信校准（实战分箱）与其他模块的边界 eval；
   边界 eval 集已起步（`financial_rag/eval/golden/hot_news_boundary.json`）。
3. **旧 scoring 四工具中只有防幻觉是活的**：`check_hallucination` 归 guard；
   `evaluate_pipeline_quality`（阶段固定值）与 `score_extraction_quality`（写死 AI_METRICS 等）
   算完基本不进产品面，属退役候选；`IngestionScoreCard` 无调用方（已删除）。
4. **词汇类资产（lexicon 11 段 + hot_news 内嵌 9 组正则）全部是 L1 的「词表实现」**，
   不是 L2 的数字，也不是 C 的契约。按去词汇化方向：判断权归 LLM rubric，词表逐步退为
   兜底 / 诚实降级 / eval 资产，不在此表直接删除。

---

## 3. 逐项归属表

### 3.1 旧 scoring 链（`agents/scoring_agent.py` / `tools/analysis/scoring_tools.py` / `core/`）

| 资产 | 位置 | 现状 | 归属 | 处置方向 |
|------|------|------|------|----------|
| `evaluate_pipeline_quality`（fetch 0.9/0.3、index 0.85/0.3、process 0.8/0.0、output 填槽率） | `tools/analysis/scoring_tools.py:21-96` | 每请求由 ScoringAgent 算；`analysis_router.py:151-182` 只取 `hallucination`，阶段分/grade 不回传 | X | 退役（或降为内部运维遥测，不进产品 score 概念） |
| `score_extraction_quality`（`AI_METRICS` 12 项、`entity_categories` 7 类、查询数/长度多样性公式） | `scoring_tools.py:184-227` | 仅 `AnalysisAgent._run_extraction_chain` 写进 `_scores`，同样不回传 | X | 退役；指标名清单是典型写死词汇，且无实战校准钩子 |
| `check_hallucination`（ReliabilityService 透传） | `scoring_tools.py:99-126` | 前端唯一实际消费的评分 | G | 保留，归 guard |
| `generate_score_report`（阶段条 + 报告拼接 + 未校验文案） | `scoring_tools.py:129-178` | 只进 ScoringAgent 的 `report`；前端只用 `hallucination_report` | X（展示壳 G） | 随旧评分退役；「未校验」文案属 G |
| `ScoringAgent`（编排 3 工具，恒 `can_handle=True`） | `agents/scoring_agent.py` | `AnalysisAgent → ScoringAgent` 链末端 | X（拆分） | 拆分后若保留 = guard 校验壳；`analysis_router.py:134` 链配置随之改 |
| `PipelineScoreCard` / `StageScore` / `ScoreGrade` / `StageGroup`（门槛 0.90/0.75/0.60/0.40；组权重 0.15/0.20/0.35/0.30） | `core/scorer.py`（已删除） | 打分卡容器；`scoring_tools` 只用其 `record/summary` | X | 已退役删除（2026-12 死代码清理） |
| `IngestionScoreCard`（预处理/切片/分词/索引 4 阶段） | `core/ingestion_scorer.py`（已删除） | 全仓无调用方 | X | 已退役删除（2026-12 死代码清理） |
| 新增审计/置信工具（尚未存在） | — | — | L1 / L2 | 后续拆分后的落点（不沿用 scoring 名称） |

### 3.2 线 1 边界感信号（判断质量 / 置信 / 依据 / 灰区）

| 资产 | 位置 | 现状 | 归属 | 说明 / 方向 |
|------|------|------|------|-------------|
| `confidence` 三值（high/medium/low） | `prompts/domain.py`；`analysis_contract._CONFIDENCE_ENUM` | LLM 自评 + 硬校验 | C（枚举）+ L1（信号） | 已是边界信号输入（幅度/置信融合）；缺置信校准曲线 |
| `verdict_grade`（major/moderate/minor） | prompt + `_GRADE_ENUM` + `magnitude._GRADE_MAG_FACTOR` | 强度分层，进幅度乘数（乘数属 L2） | C（枚举）+ L1（强度判断） | 方向与强度判断本身是 L1 |
| `materiality_view`（`is_material` / `confidence` / `basis` / `key_terms` / `key_numbers`） | prompt；`judge/judgment/synthesize.py:78-161` | 默认 `MATERIALITY_POLICY=llm_primary` 主导重大性，规则只做 trace 对照 | **L1（标杆资产）** | 最接近「朦胧边界」：带置信 + 依据 + 自选关键要素；规则词表应退为兜底/trace |
| `key_signals.evidence` 逐字命中率 | `judge/judgment/rules.py:321-332`（`score_rule_quality`） | 依据逐字率 → 折算进规则质量分 | L1（依据质量信号） | 信号保留，0-100 分权重属 X |
| `verdict_reasoning` 非空 | `rules.py:340-344` | 计 15 分 | L1 | 同上 |
| `reasoning_plan` | prompt；`judge/analysis.py:276` 透传 | LLM 思考计划，前端可见 | L1 | 可解释性信号，保留 |
| `validation_warnings` / `gate_mismatch` / `decision`（rule vs LLM 分歧 + resolution） | `synthesize.py:386-431`；`judge/analysis.py:200-238` | 分歧留痕 | L1（对账留痕） | **去词汇化监控数据**：rule 与 LLM 分歧率反映词表何时该退场 |
| hot-quad LLM 分类（`is_ai/region/sentiment/strength/confidence/terms/reason`） | `pick_news/hot_news.py:535-575`；`HOT_NEWS_CLASSIFY_SYSTEM` | 已是主判（失败/无 LLM 才回落词典）；`terms` 经 `_verbatim_terms` 逐字核验；neutral / low 置信进 `gray` 不占 4 槽 | L1 | 已有 confidence + 灰区出口 + 逐字依据；缺置信校准（实战分箱） |
| `_verbatim_terms` / `_strip_short_quotes` / `_squash` | `hot_news.py:305` 等 | 依据逐字核验，确定性 | L1（依据校验工具） | 保留 |
| `probabilities`（`p_hit` / `p_big_move`） | prompt；`analysis_contract._check_probabilities` | LLM 概率输出，0.05-0.95 clamp | L1（预测信号）→ L2（Brier 校验） | 输入属 L1，兑现评估在 L2 `calibration()` |
| `trend_view`（pullback/reversal/uncertain） | prompt + `_TREND_VIEW_ENUM` | 上涨市回调 vs 反转判别 | L1（方向判别）+ C（枚举） | 已有 `uncertain` 灰区出口，保留 |
| `hedge_level` / `hedge_type` / `hedge_evidence` | prompt + `analysis_contract`；`synthesize._HEDGE_DISCOUNT` | LLM 语义字段 + 折扣系数 | L1（字段）+ L2（折扣 0.85/0.6） | 字段留 L1，系数归 L2 待校准 |
| hot_news 规则词典兜底：`lexicon.hot_news` 10 组词 + `_classify_region/_classify_sentiment/_ai_hits` | `hot_news.py:246-298`；`lexicon.json` | LLM 失败时兜底 | L1 词表先验（**待退场**） | 目标：判断权归 LLM；兜底改诚实降级（宁缺勿假）；不再手工补词 |
| hot_news 预 LLM 硬过滤：内嵌 9 组正则（`_SESSION_WRAP_RE` … `_EVENT_HINT_RE`） | `hot_news.py:103-193` | LLM 前硬拦"盘面播报" | L1 词表先验（**待退场**） | 只留毫无疑问格式闸门，边缘交 LLM；被拦项抽样审计 |
| `classify_event` 白名单关键词加权 12 类 | `judge/judgment/rules.py:75-90`；`lexicon.event_types` | LLM `event_type` 优先，规则做兜底/前置门槛 | L1 词表先验（**待迁移**） | `event_type` 12 键属 C；分类实现可从词表迁 LLM rubric |
| 语境词表：`sector_wording` / `moot` / `unconfirmed` / `clarification` / `contradiction` | `lexicon.json`；`rules.py:121-195, 286-296` | 规则匹配 | L1 词表先验（部分待退） | 澄清/未落地/传闻已有 LLM `news_meta` 近似字段；词表退兜底 |
| `first_hand`（一手数据词） | `lexicon.json`；`rules.py:273-277` | 数值佐证判断 | L2 邻接（确定性佐证） | 可留（数值型佐证，不是语义分界） |
| `_heuristic_assessment`（正负面词计数 → verdict/grade） | `judge/assessment_fallback.py:142-217` | 无 LLM 时规则研判 | X（诚实降级候选） | 用假精确冒充研判 → 改显式降级（不给方向/降低置信） |
| free-text 解析词表：`_parse_verdict`（利好/看空…）/ `_extract_confidence` / `_GRADE_LABEL_RE` / `_text_to_structured_news` 段落标记 | `assessment_fallback.py:49-139` | LLM 输出降级解析 | X（协议） | 改结构化输出（JSON schema / function calling）后整批退役，与词汇无关 |
| `llm_conf` 占位（`_LLM_CONF_SCORE` 85/60/30，缺省 40） | `rules.py:349-353` | confidence → 分 | L2 口径映射（输入 L1） | 阈值待校准 |
| `confidence_score` / `confidence_fused` 合成 + `confidence_label` 阈值 80/55 | `synthesize.py:456-466, 483`；`rules.py:356-362` | 多路加权 + 扣分项（矛盾 -20、缺幅度 -10、信号折扣 ×40） | L2 口径（输入 L1） | 权重/扣分数属 L2 待校准 |

### 3.3 线 2 实战数字资产

#### 3.3.1 已收拢到 `shared/calibration.py` 的口径参数（经验初值，待台账校准）

| 分组 | 参数（当前值） | 归属 | 状态 |
|------|----------------|------|------|
| 重大性门槛 | `MATERIALITY_THRESHOLD=40`、`MATERIALITY_NON_SECTOR_OFFSET=5`、`MATERIALITY_POLICY`（默认 `llm_primary`） | L2 | 经验值；策略开关已有，阈值待校准 |
| 行情 / 流动性 | `REGIME_THRESHOLD_PCT=10.0`、`TURNOVER_TREND_THRESHOLD_PCT=10.0`、`BETA_FACTOR=2.8` | L2 | 经验值 |
| 幅度融合 | `MAGNITUDE_CAP=20.0`、`W_KB=0.2`、`W_SELF=0.8`、`W_RULE_IN_SELF=0.5`、`LOW_CONF_RULE_IN_SELF=0.7`、`LOW_CONF_LLM_U=0.6` | L2 | 经验值；`by_means.confidence` 样本后校准 |
| 强度 / 地域 / 低量 / 信号乘数 | `GRADE_MAG_FACTOR={major:2.0, moderate:1.0, minor:0.55}`、`REGION_MAG_FACTOR={domestic:0.8, international:1.1}`、`DOMESTIC_BULLISH_FACTOR=0.65`、`LOW_TURNOVER_FACTOR=0.85`（长期低量判定：`TURNOVER_SUSTAINED_DAYS=5`、`TURNOVER_BASELINE_DAYS=20`、`TURNOVER_BASELINE_MIN_DAYS=10`，较基线低 `-TURNOVER_TREND_THRESHOLD_PCT`%，利好利空对称） | L2 | 经验值；`by_region` / 低量分桶样本后校准 |
| 窗口 | `SHORT_WINDOW_BASE_DAYS=7.0`、`WINDOW_FACTOR_CAP=3.0`、`TERMINAL_DEFAULT_DAYS=30` | L2 | 30 天已由用户拍板；窗口系数经验值 |
| 市场项 g(y) | `MARKET_TERM_COEF=0.3`、`MARKET_TERM_CAP_PCT=4.0`、`MARKET_TERM_OPPOSING_CAP_RATIO=0.7`（方向保护：反向 g 封顶为吃掉事件项近端≤70%，总区间不翻向） | L2 | 经验值；`by_regime` 样本后校准 |

#### 3.3.2 尚未收拢到 calibration 的散落口径（同为 L2，待登记）

| 资产 | 位置 | 归属 |
|------|------|------|
| `score_materiality` 分项：白名单 +30 / 板块级 +15 / 行业措辞 +10；金额 ≥1 亿 +8 小额 +5；比例 ≥50% +18 / ≥20% +15 / ≥5% +8 / 其他 +2；倍数 +10；量化封顶 30；短文 -20；澄清 -25；未落地 -15 | `judge/judgment/rules.py:93-216` | L2（经验口径，待校准；词表匹配部分属 L1 待迁移） |
| `transmission_factor`：板块级 1.0 / 硬数据或行业措辞 0.8 / 其余 0.5 | `rules.py:219-232` | L2 |
| `score_kb_support`：门控/零命中 5；基础 30 + 相关度 15 + 条数 20（3 条封顶）+ 一手数据 20 | `rules.py:238-283` | L2 |
| `score_rule_quality`：指标 +25 / 信号条数 +20 / 证据逐字 +25 / 平均强度 +15 / 判定依据 +15 | `rules.py:302-346` | L2（评分权重；其中逐字率/依据信号本身是 L1） |
| 规则幅度：`intensity=0.6+0.7×(score/100)`；近端 0.35c、远端 0.4c×(1+u)；中性 ±0.3(1+u)；`kb f=0.6+0.6×(score/100)`；区间上限 ±20 | `judge/judgment/magnitude.py:63-109` | L2 |
| 不确定度合成：`0.5×margin_u + 0.2×quant_u + 0.3×llm_u`（margin/40、quant/30） | `synthesize.py:497-503` | L2 |
| 信号折扣：`recycled 0.6 / rumor 0.5 / anonymous 0.6 / claim_rumor 0.6 / hedge mild 0.85 / strong 0.6`，乘积下限 0.3 | `synthesize.py:48-75` | L2（待台账分桶校准） |
| 置信度扣分：KB 矛盾 -20；重大但缺幅度 -10；信号折扣 `(1-factor)×40` | `synthesize.py:456-466` | L2 |
| 仓位 / 止损 / 中性带：`FULL_POSITION_PCT=70`、`DOWN_REGIME_POSITION_CAP=25`、`_POS_GRADE_FACTOR={1.0,0.5,0.25}`、`_POS_CONF_FACTOR={1.0,0.7,0.4}`、`TRADE_STOP_PCT=5.0`、`TREND_VIEW_FLAT_PCT=1.0`、取整到 5% 下限 10% | `tools/analysis/verdict_tools.py:235-257, 326-328` | L2 |
| 对账口径：`_OVERSHOOT_TOLERANCE=2.0`、`RECENT_NEGATIVE_HEDGE_DAYS=7`、`_EVENT_ANCHOR_MAX_AGE_DAYS=20`、`_BIG_MOVE_PCT_REACTION_V1=1.0`、`_BIG_MOVE_PCT=3.0` | `review/verdict.py:60-72`；`analysis_contract.py:40-41` | L2（部分与 C 交叉：3.0 属契约常量） |
| 契约内数值口径：验证窗默认 5 天、终局 30、概率 0.05-0.95、stale 20 天、可修复软错标记 | `judge/analysis_contract.py:29-78` | C（数字口径与契约绑定，单列） |
| hot-quad 热度：`3.0×源共现 + 0.5×strength + 1.0×要素数(≤3) + 新鲜度(≤12h 2.0 / ≤24h 1.0) + 摘要≥40 字 0.5`；去重包含度 0.5；缓存 600s；分类 batch 20 / 4 线程 / 总超时 40s | `pick_news/hot_news.py:32, 299-302, 563-572, 600` | L2（经验口径，待审计/校准；非词汇） |
| 去重 / 采样（邻接）：`_DUP_CONTAINMENT=0.55`、shingle k=10 / cap=48、`_SHINGLE_CAP` | `review/verdict.py:1221-1224` | L2（数据治理口径，非评分） |

#### 3.3.3 实战沉淀的统计资产（台账 outcome，线 2 核心）

| 资产 | 位置 | 内容 / 口径 | 归属 |
|------|------|------------|------|
| `summarize()` → `by_caliber`（terminal / reaction_v1） | `review/verdict.py:608-691` | 口径分列不混算；命中率 = correct / (correct + wrong)，inconclusive / unfermented / superseded 不进分母；deprecated / 黑天鹅 / 熔断作废单列不进统计 | L2 |
| `calibration()`（Brier + 可靠性分箱） | `verdict.py:1153-1215` | `brier_hit`（p_hit ↔ 人工裁决）、`brier_move`（p_big_move ↔ \|涨跌\|≥阈值）；分箱 0-0.2-0.4-0.6-0.8-1.0 输出 `n / mean_pred / observed_rate`；无样本 `None` | L2（线 1 置信的校准器） |
| `magnitude_stats()`（幅度对账） | `verdict.py:694-777` | 预期区间 vs 指数实际涨跌：区间命中率 + `bias_pct` 中位；只统计窗口走完样本；中性排除 | L2 |
| `milestone_stats(phase)`（里程碑对账） | `verdict.py:827-937` | 观察窗（reaction / terminal）数据化区间命中率自动累积，不等人工裁决；图谱/工作台「里程碑对账」展示 | L2 |
| `means_stats()`（手段 × 战绩） | `verdict.py:962-1002` | 按预测手段维度（kb/rule/llm 等 trace 来源）分桶命中率 | L2 |
| `region_stats()`（地域 × 战绩） | `verdict.py:1004-1052` | 国内 / 国际来源命中率 + 利好占比；量化国内利好偏向 | L2 |
| `regime_stats()`（行情分档 × 战绩） | `verdict.py:1054-1151` | up / range / down 分桶 + 回调判别胜率；校准 g(y) 与下跌仓位封顶 | L2 |
| `trade_stats()`（买卖点推荐胜率） | `verdict.py:778-825`；`verdict_tools._trade_check:260-323` | 四态 hit / stopped / miss / pending；hold / fade 第二口径；`max_adverse_pct`；胜率 = hit/(hit+stopped+miss) | L2 |
| `base_rate(event_type, min_resolved=3)` | `verdict.py:1381-1421` | 同类事件基率（命中率 / 幅度中位 / 样本量），样本不足 `reliable=False`；结果页「同类事件胜率」 | L2 |
| `historical_cases` / `active_events` | `judge/analysis.py:277-279` | 台账实证佐证 / 在途事件链 | L2（注入到 L1 判断的实证输入） |
| `_magnitude_check` / `_trend_view_check` / `machine_suggest` / `auto_adjudicate_verdicts` | `verdict_tools.py:156-233, 331-360`；`verdict.py:382-` | 到期行情取证 → 机器裁决（可人工改判）；零编造跳过 | L2（对账 / 样本生产） |
| `probabilities` 落盘 + `p_hit` / `p_big_move` 校验 | prompt + `analysis_contract` + 台账 entry | Brier 的输入 | L1 生产 → L2 评估 |
| `judgment_trace`（weights / kb / rule / llm / decision / gate_mismatch / magnitude / signal_discount） | `synthesize.py:468-488, 638-659`；台账落盘 | 每次研判的完整口径快照——校准的「原始凭证」 | L2（审计凭证；含 L1 信号） |
| `eval/golden/` 评测集 | `financial_rag/eval/` | 已起步：`golden/hot_news_boundary.json`（热门四条 16 条边界样本，含过滤层/分类/灰区期望）+ `hot_news_eval.py` 离线对照评分 | L2（回归基线；其余模块待建） |

### 3.4 G 防幻觉护栏（独立于两主线）

| 资产 | 位置 | 内容 | 归属 |
|------|------|------|------|
| `ReliabilityService`（normalize_sources + skipped 契约） | `guard/service.py` | `skipped` / `skip_reason`（empty_answer / no_sources）；结果透传前端 | G |
| `HallucinationGuard`（L1-L4 权重 0.417/0.25/0.167/0.167；阈值 0.6；risk 0.8/0.6；报告 A/B/C 刻度） | `guard/reflector.py` | 确定性 L1-L4 综合 | G |
| 规则层内容：`GROUNDING_THRESHOLD=0.30`、L1 重叠率、L2 数字匹配 ≥0.5、L3 引用比例、L4 段落关键词表（【关键信号】等） | `guard/rule_layers.py` | 含少量格式词表（`来源/引用/根据…`、段落名），属协议检查不是语义分界 | G |
| `analysis_router.py` 消费的 `hallucination` 字段 | `api/analysis_router.py:151-163` | 前端唯一展示的评分相关结果 | G（展示） |

### 3.5 C 输出契约（不模糊化）

| 资产 | 位置 | 内容 |
|------|------|------|
| 枚举：`_VERDICT_ENUM`、`_GRADE_ENUM`、`_CONFIDENCE_ENUM`、`_HORIZON_TYPE_ENUM`、`_CHAIN_RELATION_ENUM`、`_NEWS_META_*_ENUM`（freshness/source/claim/hedge_level/hedge_type）、`_NODE_DIMENSION_ENUM`、`event_type` 12 键 | `judge/analysis_contract.py:29-65`；`lexicon.json event_types` | 硬枚举；prompt / 校验 / 前端三侧手写（见 `CONTRACT_INVENTORY.md`） |
| 台账枚举：`REVIEW_ENUM`（5 值）、`STATUS_ENUM`（4 值）、`_CALIBERS`（terminal / reaction_v1） | `review/verdict.py:49-59` | 硬枚举 |
| `probabilities` 上下限 0.05-0.95、`fermentation` 固定 30、`verification` clamp 1-60、`_PROB_FIELDS` | `analysis_contract.py:33-78` | 契约数值 |
| `_validate_assessment` / `_repairable_warnings` / `_default_verification` / `_fallback_next_node` | `analysis_contract.py` | 校验与诚实默认 |
| `key_terms` kind 枚举（company/industry/policy/tech/other） | `synthesize.py:102` | 契约枚举 |

### 3.6 词汇资产清单（全部归 L1 词表实现，去词汇化对象）

| 位置 | 内容 | 当前角色 |
|------|------|----------|
| `data/dictionaries/lexicon.json` `event_types` | 12 类事件关键词正则 | 事件分类规则兜底 + 重大性计分 |
| 同上 `sector_wording` / `moot` / `unconfirmed` / `clarification` | 行业措辞、未落地、未证实、澄清语境 | 重大性加减分 / 契约 |
| 同上 `first_hand` / `contradiction` | 一手数据词 / 正负面矛盾词 | KB 佐证 / 矛盾检测 |
| 同上 `hot_news` 10 组（intl/dom × strong/weak、bull/bear × strong/weak、ai_terms、region_suppress） | 地域 / 情绪 / AI 词表 | hot-quad 词典兜底（LLM 失败时） |
| 同上 `fallback` positive / negative | 正负面词 | `_heuristic_assessment` 无 LLM 兜底 |
| `pick_news/hot_news.py:103-193` | 9 组内嵌正则 | LLM 前市场表现硬过滤 |
| `guard/rule_layers.py` L3/L4 结构词 | 引用/段落关键词 | G（格式协议，保留） |
| `assessment_fallback.py` 解析词表 | 利好/看空、置信度、重大利好等 | X（改结构化输出后退役） |

---

## 4. 拆分红线（拆分 / 改名 / 改代码时必须遵守）

1. **L1 可朦胧，但必须有据可查**：任何语义判断必须带依据（`basis` / 原文引句 / `evidence` 逐字），允许 `uncertain` / 存疑 / 不归类；存疑项不得被硬塞进确定桶（如热门四条宁空槽也不塞伪国内利空）。
2. **L1 不得直接决定**：硬拦截、契约枚举、仓位 / 止损 / 资金动作、`is_material` 的最终裁决（`llm_primary` 下 LLM 视图可主导 `is_material`，但必须带 `confidence` + `basis` 并落 trace，属已批准的受控例外）。
3. **L2 必须确定性可复算**：每个数字能追到样本、口径、时间窗；样本不足必须 `None` / `reliable=False`，禁止用预测冒充已验证资产；LLM 只可体检口径是否自洽，不生成数字。
4. **C 不参与朦胧化**：枚举与 schema 校验保持硬；要「释放 LLM」的是「什么算重大 / 情绪 / 地域 / 盘面噪音」这类语义边界，不是输出形状。
5. **词汇退场顺序**：先建 eval 集与 rubric（含正反锚例 + 灰区处理）→ 再迁移判断权 → 最后删/缩词表；每次迁移跑同一套 eval 对照，无评估不删词。
6. **旧 scoring 不藕断丝连**：拆分时 `check_hallucination` 留 guard，其余流程分明确退役或降内部遥测；不给「score」这个总名继续背两套语义。

---

## 5. 建议推进顺序

1. **线 1 试点**：热门四条（盘面过滤 + 地域 / 情绪）——✅ 第一阶段已完成（2026-12-23）：加 `confidence` 与灰区出口（neutral/low 不占槽，进 `gray`）、rubric 原则 + 锚例；建 `financial_rag/eval/golden/hot_news_boundary.json`（对华出口管制、巴克莱调查、调查软词误伤、内存涨价 vs 概念股大跌、对冲灰区等 16 条）+ `hot_news_eval.py`；词表仍作兜底（待后续按 eval 结果删/缩）。
2. **线 2 立账**：把 3.3.2 的散落口径登记进「待校准清单」（逐步收拢到 `calibration.py` 或独立口径表），每条标明来源 / 是否实测 / 用哪个台账分桶校准（`by_means.confidence`、`by_region`、`by_regime`、`calibration()` 等）。
3. **旧 scoring 收尾**：退役 `evaluate_pipeline_quality` / `score_extraction_quality`（`IngestionScoreCard` / `PipelineScoreCard` 已删除）；`analysis_router` 只保留 guard 结果；ScoringAgent 改名或并入 guard 壳。
4. **拆分 / 改名**：两主线各自独立命名（如 `judgment_signals` / `calibration`），`scoring` 总名退役。
