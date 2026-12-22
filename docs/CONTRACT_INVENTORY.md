# 契约散点盘点（Contract Inventory）

> 目的：查清哪些字段 / 枚举 / 数值口径当前处于「多文件手工同步」状态，标出已实锤的不一致，
> 给出按风险排序的收敛落点。本文档只是盘点，不改变任何运行时行为。
>
> 盘点范围：`financial_rag/` 全部 .py / .js / .html，`data/dictionaries/*.json`。
> 方法：静态读码 + 跨文件 token 统计 + 逐项比对唯一校验点与消费点。

---

## 1. 总体结论

- 研判输出契约（`NEWS_ASSESSMENT` JSON，约 27 个顶层字段）**没有单一 schema 真相源**：
  prompt 文本（`prompts/domain.py`）、校验（`judge/analysis_contract.py`）、
  降级（`judge/assessment_fallback.py`）、融合覆盖（`judge/judgment/synthesize.py`）、
  台账落盘（`review/verdict.py`）、响应组装（`api/analysis_router.py`）、
  前端渲染（`static/modules/*.js` 4 个模块）各自持有一份字段/枚举知识，典型字段同步点 5~8 处。
- 数值口径已有 `shared/calibration.py` 收了一部分（幅度/行情/重大性策略），
  但窗口类口径（5 / 30 / 60 / 1.0 / 3.0）仍散落在 `analysis_contract`、`review/verdict`、
  `calibration`、`prompts`、前端共 4~7 处。
- 枚举类（verdict / grade / confidence / review / chain_relation / trend_view / event_type）
  在后端校验、prompt 文本、前端字典三侧均手写；`event_type` 12 类改一次要动 5 处。
- 前端已发现 2 个明确的旧口径残留（终局窗默认 90 与后端 30 不一致）和 1 个标签用词不一致（"中等"vs"温和"）。

计数快照（同步点 = 维护该值的独立代码位置数）：

| # | 契约项 | 现状校验/真相点 | 同步点数 | 风险 |
|---|--------|----------------|---------|------|
| 1 | 研判输出 JSON 结构（27 字段） | `analysis_contract._validate_assessment` | 7 | 高 |
| 2 | `verdict` 枚举 bullish/bearish/neutral | `analysis_contract._VERDICT_ENUM` | 8+ | 中 |
| 3 | `verdict_grade` 枚举 major/moderate/minor | `analysis_contract._GRADE_ENUM` | 8+ | 中 |
| 4 | `confidence` 枚举 high/medium/low | `analysis_contract._CONFIDENCE_ENUM` | 5 | 中 |
| 5 | 过程观察窗（verification 天数/类型） | `analysis_contract` clamp 1-60 | 8 | 高 |
| 6 | 终局结算窗 30 自然日 | `analysis_contract._FERMENT_*` | 7 | 高 |
| 7 | 大波动阈值 3.0% / reaction_v1 1.0% | `analysis_contract._BIG_MOVE_PCT` | 3 | 中 |
| 8 | Prompt 原文截断 6000 字 | `assessment_fallback._PROMPT_TEXT_LIMIT` | 4 | 中 |
| 9 | 重大性门槛 40（prompt 锚点 70/40） | `calibration.MATERIALITY_THRESHOLD` | 2 | 低 |
| 10 | 概率上下限 0.05~0.95 / 幅度上限 ±20 | `analysis_contract._PROB_*` | 2 | 低 |
| 11 | `chain_relation` 四值 | `analysis_contract._CHAIN_RELATION_ENUM` | 6 | 中 |
| 12 | `human_verdict` 五值 + `status` 四值 | `review/verdict.py REVIEW_ENUM` | 5 | 中 |
| 13 | `trend_view` 三值 | `analysis_contract._TREND_VIEW_ENUM` | 6 | 中 |
| 14 | `news_meta` 三组枚举 + 新鲜度 20 天 | `analysis_contract._NEWS_META_*` | 4 | 中 |
| 15 | `event_type` 12 类 | `lexicon.json` + 3 个 playbook dict | 5 | 高 |
| 16 | `verdict_grade` 正向折算权重 1.0/0.5/0.25 | `verdict_tools._POS_GRADE_FACTOR` | 3 | 中 |
| 17 | 台账 entry 字段契约（约 50 字段） | `review/verdict.py record()` | 3 | 高 |
| 18 | API 请求枚举约束 | `api/models.py`（仅注释） | 2 | 中 |
| 19 | hot news 分类输出 | `HOT_NEWS_CLASSIFY_SYSTEM` | 3 | 中 |
| 20 | 行情分档 up/range/down | `calibration.REGIME_THRESHOLD_PCT` | 4 | 低 |

---

## 2. 研判输出契约（`NEWS_ASSESSMENT` JSON）

### 2.1 字段级同步链

| 环节 | 文件 | 对契约的职责 |
|------|------|-------------|
| Prompt schema | `financial_rag/prompts/domain.py:879-1124` | `<output_schema>` 文本定义全部 27 字段 |
| Prompt 约束文字 | `financial_rag/prompts/domain.py:1013,1019,1072-1073` 等 | 在 schema 外再次用文字写死数值边界（1-60、3-10、30 固定、0.05-0.95、±20） |
| 硬校验/归一 | `financial_rag/judge/analysis_contract.py:27-62` + `_validate_assessment` | 枚举集合、clamp、默认值、自洽规则；返回 `(hard_errors, warnings)` |
| 降级路径 | `financial_rag/judge/assessment_fallback.py:31-217` | free-text 标签映射（重大/温和/轻微→major/moderate/minor）、启发式分档 |
| 融合覆盖 | `financial_rag/judge/judgment/synthesize.py:506-508` | 覆盖 `star50_impact`/`event_type`，强制终端窗 30 |
| 编排出口 | `financial_rag/judge/analysis.py:80-297` | 返回 24 个字段，含 contract 常量 re-export |
| 落盘展开 | `financial_rag/review/verdict.py:1583-1780 record()` | 从 structured 展开约 50 字段写入 entry，并做 source_region/market_regime/trend_view 二次归一 |
| 响应组装 | `financial_rag/api/analysis_router.py:158-182, 267-353` | 新增 action_plan / verdict_id / verdict_due_at / terminal_due_at 等派生字段 |
| 前端读取 | `analyze.js`（27,52,263-295,387,432-472,520,539-873）、`graph.js`（92-108,307）、`verdict.js`（20-27,163,463,681,1009,1111）、`az_trend.js` | 各自维护一份枚举标签/权重/默认值 |

### 2.2 降级路径与主路径的字段差异（隐性契约）

- `assessment_fallback._text_to_structured_news` 只产出
  `verdict / confidence / degraded / key_signals / analysis / risks / verification / (可选)verdict_grade`。
- 其余字段（impact / news_meta / chain_relation / next_node / materiality_view /
  star50_impact / probabilities / trend_view / black_swan / fermentation）在降级路径下缺失，
  下游均靠 `.get()` 兜底 —— 即「字段可选」这一事实只存在于各消费点的 if 判断里，没有 schema 声明。
- `_heuristic_assessment` 自建分档阈值（`abs(score)>=4 / >=2`，不引用 `_GRADE_ENUM`），
  与 prompt 的七选一标签映射（`_GRADE_LABEL_MAP`）是两套独立逻辑。

---

## 3. 已实锤的不一致（漂移清单）

按严重度排序。前 4 条是当前就可能产生错误显示/错误口径的。

> 修复进展（2026-12-22）：**D1 / D2 / D3 / D4 / D6 已修复**（见下方「修复记录」）；
> D9 现有实现已有 `EVENT_TYPES` 警告级校验（原文「不校验」有误），playbook 键集当前与 lexicon 一致；
> D5 / D7 / D8 / D10 / D11 / D12 / D13 仍待处理。
>
> **修复记录**
> - D1：`static/modules/verdict.js` 三处终局窗默认 `90` → `30`（163 / 681 / 1009）。
> - D2：`prompts/domain.py` verification schema 改为 `3到10的整数` + `trading`，与窗口选择指引一致。
> - D3：`review/verdict.py` 顶部从 `judge/analysis_contract` 导入 `_BIG_MOVE_PCT`（别名 `_BIG_MOVE_PCT_TERMINAL`），
>   旧短期窗口径 1.0 提为命名常量 `_BIG_MOVE_PCT_REACTION_V1`，消除重复定义与内联。
> - D4：`analysis_contract._FERMENT_*` 改由 `shared/calibration.TERMINAL_DEFAULT_DAYS` 派生；
>   `review/verdict._TERMINAL_MIN/MAX_DAYS` 改由 `analysis_contract._FERMENT_*` 派生，30 天单一来源在 calibration。
> - D6：`static/modules/analyze.js` `GRADE_TEXT.moderate`「中等」→「温和」，与 graph.js / render.js / 降级 prompt 统一。

### D1. 前端终局窗默认值仍是旧口径 90，后端固定 30（高）

- 后端终局窗固定 30：
  - `judge/analysis_contract.py:34-36` `_FERMENT_DEFAULT_DAYS = _FERMENT_MIN_DAYS = _FERMENT_MAX_DAYS = 30`
  - `prompts/domain.py:1019` `"horizon_days": 30（固定值…）`；`807-871` `TERMINAL_PLAYBOOK` 每项都重复写「终局窗固定 30 自然日」
  - `shared/calibration.py:39` `TERMINAL_DEFAULT_DAYS = 30`（synthesize 经此引用）
  - `review/verdict.py:57-58` `_TERMINAL_MIN_DAYS = _TERMINAL_MAX_DAYS = 30`
- 前端仍写 90：
  - `static/modules/verdict.js:163` `days: w.horizon_days || (term ? 90 : 5)`
  - `static/modules/verdict.js:681` 终局窗 `(focusEntry.fermentation || {}).horizon_days || 90`
  - `static/modules/verdict.js:1009` 终局窗 `(e.fermentation || {}).horizon_days || 90`
- 目前被后端恒返回 `horizon_days=30` 掩盖；一旦字段缺失（历史旧条目、降级路径）就会显示 90 自然日。

### D2. 过程观察窗长度在 prompt 内自相矛盾（高）

- `prompts/domain.py:1013`：`"horizon_days": 1到60的整数`
- `prompts/domain.py:1073`：`verification 一律给 trading 3-10`
- 校验放宽到 1-60：`analysis_contract.py:241` 仅在非法/缺失时回落，`132-134` 与 `290-294` clamp `1..60`
- 台账 `review/verdict.py:1920` 改窗 clamp `max(1, min(60, ...))`；`compute_due`（`149-185`）缺省 5、`max_days=60`

同一份 prompt 里给了两套区间，LLM 实际按「3-10」产出，校验按「1-60」放行 —— 边界口径缺单一来源。

### D3. 大波动阈值两份定义 + 一处内联（中）

- `judge/analysis_contract.py:38` `_BIG_MOVE_PCT = 3.0`
- `review/verdict.py:55` `_BIG_MOVE_PCT_TERMINAL = 3.0`（注释声明「与 analysis_contract 一致」，靠人记）
- `review/verdict.py:1099` `big_move_pct = _BIG_MOVE_PCT_TERMINAL if _caliber(e)==terminal else 1.0`
  —— `reaction_v1` 的 1.0 直接内联，第三处口径。
- 前端仅 `analyze.js:994` 从接口 `history.summary.big_move_pct || 3` 读取（这处是对的，接口驱动）。

### D4. 终局窗天数常量两份定义（中）

- `judge/analysis_contract.py:34-36` `_FERMENT_*`
- `shared/calibration.py:39` `TERMINAL_DEFAULT_DAYS = 30`
- `review/verdict.py:57-58` `_TERMINAL_MIN_DAYS / _TERMINAL_MAX_DAYS = 30`（注释「与 analysis_contract 一致」）

改口径要动 3 个文件；`contract` 没有 import `calibration`，两者是平行定义。

### D5. 截断上限 6000 在三处后端 + 两处前端硬编码（中）

- `judge/assessment_fallback.py:31` `_PROMPT_TEXT_LIMIT = 6000`（`assessment.py` / `analysis.py` 引用它）
- `evidence/context_builder.py:31` `"deep_analysis": 6000`（注释「与 _PROMPT_TEXT_LIMIT 同口径」）
- `static/modules/analyze.js:397, 927` 文案硬编码「6000 字已截断」

### D6. `verdict_grade` 中文标签不一致（中）

- `analyze.js:435` `GRADE_TEXT = { major:'重大', moderate:'中等', minor:'轻微' }`
- `graph.js:93` `GRADE = { major:'重大', moderate:'温和', minor:'轻微' }`
- `render.js:34` `GRADE_MAP = { major:'重大', moderate:'温和', minor:'轻微' }`
- `assessment_fallback.py:39` `_GRADE_LABEL_MAP = {'重大':'major','温和':'moderate','轻微':'minor'}`
- `prompts/domain.py:1195-1225` 降级 prompt 七选一用「重大/温和/轻微」

同一界面内「中等」与「温和」混用。

### D7. verification 默认 5 天分散 5 处（低）

`analysis_contract.py:31` `_VERIFICATION_DEFAULT_DAYS = 5`；
`review/verdict.py` `compute_due` 内默认 5；`judge/judgment/action.py:50` `or 5`；
`tools/analysis/verdict_tools.py:334, 478` `or 5`；前端 `verdict.js:163, 681, 1009, 1111` `|| 5`。

### D8. 正向折算权重 `POS_GRADE` 重复（中）

- `tools/analysis/verdict_tools.py:241` `_POS_GRADE_FACTOR = {"major":1.0,"moderate":0.5,"minor":0.25}`
- `static/modules/analyze.js:432` `POS_GRADE` 同值
- `static/modules/graph.js:108` `POS_GRADE` 同值

注意与 `calibration.py:32` `GRADE_MAG_FACTOR = {major:2.0, moderate:1.0, minor:0.55}`（幅度乘数）是另一组语义相近的映射，名字需要区分以免误改。

### D9. `event_type` 12 类五处维护，且校验不覆盖枚举（高）

- `data/dictionaries/lexicon.json` `event_types`（12 键，含 label/baseline）
- `prompts/domain.py:666-730` `EVENT_REASONING_FRAMEWORK`（12 键）
- `prompts/domain.py:751-805` `NEXT_NODE_PLAYBOOK`（12 键）
- `prompts/domain.py:811-871` `TERMINAL_PLAYBOOK`（12 键）
- `prompts/domain.py:879-1124` `NEWS_ASSESSMENT_SYSTEM` 内 `event_type` 文本枚举清单
- `analysis_contract._validate_assessment` 不校验 `event_type` 枚举本身（仅在 `_check_star50_impact` 产生警告）

新增/改名一个事件类型需要同步 5 处，漏任一处不会报错，只会 LLM 输出落到 `other` 或 playbook 取不到。

### D10. 枚举只写在注释/文本里，代码层无约束（中）

- `api/models.py:28` `human_verdict`、`:46` `relation`、`:56` `horizon_type`、`:58` `target`
  都是注释枚举，Pydantic 字段为裸 `str` —— 非法值不会在入口被拒。
- `prompts/domain.py:1013, 1019, 1124` 等约束（0.05-0.95、±20、70/40 锚点、30 固定）
  与 `analysis_contract.py:46-52`（`_PROB_MIN, _PROB_MAX = 0.05, 0.95` 等）是两份文本。

### D11. `news_meta` 20 天与事件锚点 20 天同值不同义（低）

`analysis_contract.py:45` `_NEWS_META_STALE_DAYS = 20` 与
`review/verdict.py:62` `_EVENT_ANCHOR_MAX_AGE_DAYS = 20` —— 数值相同、含义不同，
若有人改一处会误以为两处都该改。

### D12. 台账 entry 字段契约无声明（高）

`review/verdict.py:1583-1780 record()` 手工展开约 50 个字段，`_decorate` 再派生
`status / days_left / terminal_due_at / ferment_due_at / chain_start` 等，
消费方是 `api/analysis_router.py` 与前端 4 个模块。新增字段必须同时改 record() 展开、
API 透出、前端读取，三处无 schema 校验。

### D13. `hot news` 分类输出校验内嵌（中）

`prompts/domain.py:1229-1268` 定义 `items[{id,is_ai,region,sentiment,strength,terms,reason}]`；
`pick_news/hot_news.py:362-388` 内嵌校验 `region in ("domestic","international")`、
`sentiment in ("bullish","bearish","neutral")`、`strength clamp 1-5`；
前端 `overview` 模块消费同名键。三处无共享定义。

---

## 4. 已有的收敛基础（复用时直接用，不造新轮子）

| 资产 | 位置 | 已收口内容 | 缺口 |
|------|------|-----------|------|
| 数值口径配置 | `financial_rag/shared/calibration.py` | 重大性门槛、行情分档、幅度融合权重、终局窗 30、重大性策略 | 未被 `analysis_contract` / `review.verdict` 引用；窗口/截断/大波动阈值不在其中 |
| 词表数据化 | `data/dictionaries/lexicon.json` + `shared/lexicon.py` | 事件类型、板块事件、澄清/证伪等词表，缺失键显式 RuntimeError | `event_type` 枚举本身未从 JSON 派生到 prompt/校验 |
| 校验集中点 | `financial_rag/judge/analysis_contract.py` | 全部硬校验、clamp、默认值 | 常量自持，未引用 calibration |
| Prompt 单文件 | `financial_rag/prompts/domain.py` | 所有 prompt 集中 | 文本内数字与枚举与代码重复 |
| LLM 入口统一 | `financial_rag/llm/hook.py` | 上轮完成，`llm_call/llm_json` 单点 | — |
| 前端字典同源 | `render.js` / `analyze.js` / `graph.js` / `verdict.js` | 模块化拆分 | 各模块自持字典，部分重复 |

---

## 5. 收敛建议（按性价比排序）

> 原则：先加「防止漂移的门禁」，再改运行路径。每一阶段独立可交付、不破坏现有行为。

### 阶段 1：常量与枚举收成单一来源（低风险，纯重构）

1. 新建 `financial_rag/shared/contract_constants.py`（或直接并入 `shared/calibration.py` 新增段落），
   定义：`VERDICT_VALUES` / `GRADE_VALUES` / `CONFIDENCE_VALUES` / `REVIEW_VALUES` /
   `STATUS_VALUES` / `CHAIN_RELATION_VALUES` / `TREND_VIEW_VALUES` /
   `VERIFICATION_DEFAULT_DAYS` / `VERIFICATION_MIN/MAX_DAYS` / `TERMINAL_WINDOW_DAYS` /
   `BIG_MOVE_PCT_TERMINAL` / `BIG_MOVE_PCT_REACTION` / `PROMPT_TEXT_LIMIT` / `PROB_MIN/MAX`。
2. 让 `analysis_contract.py`、`review/verdict.py`、`assessment_fallback.py`、
   `calibration.py` 中的同名常量改为从该模块导入（保留原名别名，零破坏）。
3. `review/verdict.py:1099` 的 `1.0` 改为 `BIG_MOVE_PCT_REACTION`。

### 阶段 2：契约一致性测试（把「人肉同步」变成测试失败）

新建 `tests/test_contract_sync.py`，断言：
- 后端各文件中的枚举集合 == 单一来源枚举；
- `prompts/domain.py` 中 `EVENT_REASONING_FRAMEWORK` / `NEXT_NODE_PLAYBOOK` /
  `TERMINAL_PLAYBOOK` 的键集合 == `lexicon.json` 的 `event_types` 键集合；
- 前端 JS 中的枚举字典键集合（用正则提取 `const GRADE = {...}` 等）== 后端枚举；
- 前端出现的关键数字（90、30、6000）与后端常量一致（或标记为白名单说明）。

这样后续任何新增事件类型/调口径，漏同步会立即红灯。

### 阶段 3：Prompt 约束从常量注入（消除 prompt 内自相矛盾）

把 `NEWS_ASSESSMENT_SYSTEM` 中写死的 `1到60` / `3-10` / `30 固定` / `0.05-0.95` / `±20`
改成从阶段 1 的常量 f-string 派生，同时解决 D2（3-10 vs 1-60）的口径分裂，
统一为「prompt 与 clamp 同一区间」。

### 阶段 4：入口与落盘的类型化（消除注释枚举与隐性可选字段）

- `api/models.py` 中 `human_verdict` / `relation` / `horizon_type` / `target` 改为 `Literal[...]`，
  非法值在入口 422 拒绝。
- 为 `record()` 的 entry 建立 `TypedDict`（或 Pydantic 模型），前端消费字段在其上标注，
  降级路径缺失字段显式声明为 `NotRequired`。

### 阶段 5：前端字典接口化（可选，视前端改动成本）

让 `/api/config`（已有端点）或新增 `/api/meta/enums` 下发枚举与中文标签，
前端启动时拉取；至少把 90 → 30 的三处硬编码修正为接口字段或与后端一致的默认值。
按 minimal-change 原则可先只修 D1 的三处 `|| 90`。

### 阶段 6：架构门禁（承接上一轮技术盘点）

- 引入 `import-linter` 锁定依赖方向：
  `api → services/judge → tools → llm/guard/datasources`，禁止反向 import。
- `capability_map.py` 改为从 `create_financial_registry()` 自动汇总，消除手写漂移。

---

## 6. 附：证据索引

- 契约校验：`financial_rag/judge/analysis_contract.py:27-62, 106-134, 161-187, 241-242, 290-294, 576-581`
- 校验入口：`financial_rag/judge/assessment.py`、`financial_rag/judge/assessment_fallback.py:31-217`
- 编排与融合：`financial_rag/judge/analysis.py:80-297`、`financial_rag/judge/judgment/synthesize.py:40, 506-508`
- Prompt：`financial_rag/prompts/domain.py:666-871, 879-1124, 1128-1272`
- 台账：`financial_rag/review/verdict.py:43-62, 149-185, 1099, 1583-1780, 1920`
- API：`financial_rag/api/analysis_router.py:158-182, 267-353`、`financial_rag/api/models.py:12, 28, 46, 56-58`
- 工具：`financial_rag/tools/analysis/verdict_tools.py:241, 334, 478`
- 前端：`static/modules/analyze.js:27, 52, 263-295, 387, 397, 432-435, 539, 688, 868, 927, 994`、
  `static/modules/verdict.js:20-27, 163, 463, 681, 1009, 1111`、
  `static/modules/graph.js:92-97, 108, 307`、`static/modules/render.js:26, 34`
- 数据：`data/dictionaries/lexicon.json`（`event_types` 12 键）
