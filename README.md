# FinRAG：重大新闻 → 科创50 影响研判

把中国 AI / 科技板块的**重大新闻**，变成一份**可核对、能复盘**的科创50（000688.SH）研判：
方向、终局累计幅度区间、传导路径、关键信号、四维影响、风险，以及下一个要盯的节点。
达标自动建档，到期用真实行情验证；机器自动收集裁决，人可随时改判覆盖；
历史同类研判回流为下一次判断的实证佐证。

![Python](https://img.shields.io/badge/python-3.11-blue)
![Tests](https://img.shields.io/badge/tests-385%20passing-brightgreen)
![License](https://img.shields.io/badge/license-MIT-gray)

> 不是知识库问答工具。研判主体是**自研评判机制 + LLM**（80%），知识库只作**辅助证据源**（20% 权重，零命中弃权；当前无 Web 入口）。重大性由 LLM 独立语义视图主导（`materiality_view`：是否重大 / 置信度 / 影响面 / 依据），判重大的新闻才给指数幅度并建档；未达门槛只给方向与简析，并记入「拦截观察」，到期用真实行情检验拦截是否精准（词表与规则分仅在无 LLM 离线降级时生效）。

---

## 研判闭环

```
新闻输入 ──► 研判 ──► 自动建档 ──► 到期行情验证 ──► 裁决复盘 ──► 历史回流
```

1. **输入** — 粘贴新闻全文，或一键抓「AI · 芯片热门四条」（国内/国际 × 利好/利空各 1 条）点选填入；可标记来源地域（国内媒体 / 国际媒体）并补充关注点。热门抓取只给标题 + 平台概要，界面会提示先打开原文、补全全文再分析。
2. **研判** — 文本抽取 → LLM 事件预分类 → 判断增强（事件金融常识框架 + 同类历史研判佐证与基率 + 在途前情 + 市场环境）→ LLM 结构化研判（含独立重大性视图）→ 语义融合（`judgment.synthesize`）→ 护栏校验；LLM 不可用时走规则离线降级（`rule_only`）。
3. **结论** — 首屏是结论卡：方向与强度、科创50 终局累计幅度区间、一句话依据、下一个重要节点；下接「一图看全」看板：科创50 走势主图（近 120 交易日 + 未来窗，叠加预判区间带 / 目标位 / 需观察节点 / 过程观察窗 / 闭环节点旗标，图下一行图注）+ 事件次序 / 持仓位置推荐 / 同类事件胜率三卡；再往下「为什么这么判 → 影响面 → 怎么做 · 跟踪细节 → 风险与观察」四段式阅读（手风琴，要点已上看板，「跟踪细节」只留依据与口径）；融合过程与运行信息收在默认折叠的技术明细里。文末可直接针对这条新闻追问（回答带 [N] 引用，后台 L1-L4 校验）。
4. **建档** — 重大新闻自动进入研判台账，锁定终局结算窗（固定 30 自然日）；同一份资料复用已有建档。小新闻只给拦截说明，不硬凑幅度、不进台账，但会记入「拦截观察」：拦截日起 30 自然日窗口，科创50 累计 |涨跌| ≥ 3% 标「疑似误杀」，用真实行情为后续校准重大性门槛积累样本。
5. **到期与裁决** — 终局结算窗到期提醒；窗口走完且拿到真实行情时，自动收集机器裁决（`source="machine"`），人工可随时改判覆盖（留 `overrode_machine`）。也可手动补行情快照、改窗口、关联前情、废弃/恢复。
6. **复盘与回流** — 按口径分列统计命中率、幅度对账、概率校准、里程碑对账、手段 breakdown、地域对比；事件链在服务端统一合成；历史同类研判回流进下一次研判的判断增强。

## 工作台 · 5 个页签

侧栏按三组排列，默认落在「深度分析」：

| 分组 | 页签 | 用来做什么 |
|------|------|-----------|
| 核心研判 | **深度分析** | 粘贴新闻全文 / 热门四选 → 结论卡、看板（走势主图 + 事件次序 / 持仓位置推荐 / 同类事件胜率）、四段解读、技术明细、追问对话；底部「拦截观察」：被拦信号留档 + 到期用科创50真实行情检验疑似误杀 |
| 核心研判 | **研判复盘** | 台账列表 + 到期提醒 + 机器自动裁决 / 人工裁决与改判 + 改窗口 + 事件链补链 + 废弃恢复 + 统计面板（命中率 / 幅度 / 里程碑 / 手段 / 地域） |
| 核心研判 | **时间线** | 已建档研判的科创50 点位走势、锚点收盘 × 预期幅度换算的目标点位带、里程碑旗标、事件链合成、成交量副图；滚轮缩放、拖拽平移、悬停读值、导出/复制 SVG；不画当日涨跌幅 |
| 数据 | **数据层** | 行情 / 研判 / 拦截 / 新闻 / 词典五类金融真相源与数据流；行情每日登记（唯一写入口）与「自动同步最新」；其他基建收进折叠（只读巡检） |
| 支撑工具 | **系统概览** | 架构与当前能力一页总览：动态统计、核心研判通路、Agent-Tool 映射、研判实证闭环 |

## 口径与诚实边界

- **预测的是终局，不是短期反应**：主预测 = 到终局结算日的累计方向 + 累计幅度区间；短期反应窗（3–10 交易日）只作过程观察，不计对错、不做幅度对照。
- **幅度是经验基线推算，不是实测**：经验基线 × 语义强度 × 影响面传导 × 强度分级乘数 × 窗口系数（`min(3.0, sqrt(终局自然日 / 7))`）；尚无实测校准，局限写在 `magnitude_basis` 里，不伪装成实测。
- **只看科创50（000688.SH）**：不拆成分股，不给个股映射与幅度。
- **涨跌 ≠ 判断对错**：机器只给证据，裁决权在人；拿不到行情只给原因，不填 0、不猜代码。
- **拦截不等于正确**：被重大性门槛拦下的新闻全部留档（拦截结论：语义重大性置信/依据或离线规则分数、原因、决策全貌），拦截日起 30 自然日窗口用科创50真实行情检验（|累计涨跌| ≥ 3% 标「疑似误杀」）；只读真实行情 feed，无 feed 诚实标缺席，用来找出「当时被拦、实际影响巨大」的信号。
- **下一个节点只给相对窗口**（N 个交易日 / 自然日后 + 届时判据），不给未经日历核实的绝对日期；没有真实可期事件就留空。
- **防幻觉在后台恒跑**：L1-L4 确定性规则（来源 / 数值 / 引用 / 结构，零 LLM、毫秒级、全软错不阻断）。新闻解读页不展示可信度分数（易误导），校验照常进行。
- **行情数据**：同花顺官方金融数据（指数日线 + 两市成交额）自动同步（服务启动补录 + 交易日 15:05 后，只写已收盘交易日）→ 数据层可手填兜底或修正 → mock 兜底；全程显式标 `data_source`，非实时源。
- **口径分列不混算**：旧台账条目保留原短期窗口径（`reaction_v1`），新条目走终局口径（`terminal`）；统计按口径分列，不迁移、不改写、不跨口径混算。

## 快速开始

需要 Python 3.11+（推荐用 uv 按 `uv.lock` 精确复现）；完整研判与追问需要 `DEEPSEEK_API_KEY`。

```bash
# 1. 克隆
git clone git@github.com:AllenMing3/Allen_FinanceRag.git && cd Allen_FinanceRag

# 2. 装依赖、建环境
uv sync --extra dev
.\.venv\Scripts\Activate.ps1        # Windows PowerShell；macOS/Linux: source .venv/bin/activate

# 3. 配置 API key
cp .env.example .env                # 编辑 .env 填入 DEEPSEEK_API_KEY

# 4. 启动 Web UI
python -m financial_rag.main web    # 打开 http://127.0.0.1:8000
```

```bash
python -m financial_rag.main                # 默认子命令即 web
python -m financial_rag.main web --port 8000
python -m financial_rag.web                 # 等价启动入口
```

> 无 uv 时的兼容方式：`python -m venv myenv` → 激活 → `pip install -r requirements.txt`。

### 配置（`.env`）

| 变量 | 说明 |
|------|------|
| `DEEPSEEK_API_KEY` | DeepSeek API Key；研判与追问用（无 Key 时研判走规则兜底，追问不可用；离线测试不需要） |
| `LLM_MODEL` | 主模型，默认 `deepseek-flash`（可选 `deepseek-v4-pro`） |
| `LLM_BASE_URL` | API 地址，默认 `https://api.deepseek.com`（中转平台可覆盖） |
| `TUSHARE_TOKEN` | 可选（K 线工具用；无 Token / 无权限自动回落模拟数据并显式标注） |
| `HITHINK_FINANCE_API_KEY` | 同花顺金融数据 API Key（指数日线自动同步用，https://fuyao.aicubes.cn/admin/ 申请；无 Key 时自动同步显式失败，feed 已有数据不受影响） |
| `MOCK_MODE` | `true` 时数据源 API 返回模拟数据；LLM 不 mock |
| `MARKET_AUTO_SYNC` | `0` 关闭行情自动同步线程（默认开启） |
| `PHOENIX_ENABLED` 等 | 可选可观测性（默认关闭，Phoenix 隔离在独立 `.venv-obs`） |
| `WEB_HOST` / `WEB_PORT` | 监听地址与端口，默认 `127.0.0.1:8000` |

## 研判结果里有什么

| 字段 | 含义 |
|------|------|
| `verdict` / `verdict_grade` | 方向（利多 / 利空 / 中性）与强度分级（major · moderate · minor） |
| `star50_impact` | 终局累计幅度区间、传导路径、结算窗与依据 |
| `key_signals` | 关键信号，逐条带严重度与原文证据 |
| `impact` | 四维影响：行业 / 公司 / 技术 / 市场 |
| `risks` / `watch_next` | 风险提示与后续观察点 |
| `next_node` | 下一个重要节点：相对窗口 + 事件 + 届时判据；无真实可期事件则留空 |
| `probabilities` | 命中概率与大波动概率 |
| `action_plan` | 操作节奏参考：关注窗口 / 兑现条件 / 离场条件（纯规则、不含价位） |
| `base_rate` | 同类事件基率（台账全量实证）：已裁决命中率 / 样本量 / 按口径分列的幅度中位；样本不足如实标注 |
| `verdict_id` / `terminal_due_at` | 建档后的台账条目与终局到期日；未达重大性门槛不给这两个字段（改为 `intercept_id` 进拦截观察簿） |

建档时关键信号、四维影响与手段明细（`judgment_trace`）一并落台账；新闻来源地域（`source_region`）随研判落盘，复盘页可按国内 / 国际对比战绩。旧条目缺字段时只展示已落盘内容，不补造。

## 系统怎么搭的

```
浏览器 · Vue 3 CDN + 原生 ES Modules（5 页签 · 13 个模块 · 无构建步骤）
   │
   ▼ FastAPI · 5 组 router · 25 个端点
AgentOrchestrator · 深度分析主线固定 Analysis(news) → Scoring
   │   agents 只做编排，全部 call_tool() 委托
   ▼
26 个注册工具 · 9 个工具模块 · 分析 16 / 数据 5 / 抽取 5
   │
   ▼
领域主线（按产品步骤组织的六个包，每个包 __init__.py 有导览）：
  ① pick_news 筛选新闻（hot_news 热门四条 · rss_fetcher 新闻源）· ② judge 判别涨跌幅（analysis* 研判编排 ·
  judgment 评判 · intercept 拦截观察）· ③ chart 出图供数（market 行情 feed · market_sync 日线同步）·
  ④ evidence 依据（analysis_context 佐证注入 · context_builder 证据组装 · persistence KB 存储）·
  ⑤ review 复盘回流（verdict 台账）· shared 共享支撑（lexicon 离线词表 · calibration 口径 · conversation 会话 · data_layer 巡检）
   │
   ▼
数据：真相源（行情 feed / 研判台账 / 拦截观察簿 / 新闻档案 / 词典）→ 运行状态
```

3 个 Agent（Ingestion / Analysis / Scoring）只做编排，业务逻辑全部委托注册工具（`call_tool()`），由架构守卫强制。深度分析入口固定走 `Analysis(news) → Scoring`；研判复盘与数据层端点直调服务，不走 Agent 链；`AgentRouter` 保留意图 → 链映射（Web 当前无自由查询入口）。

完整架构、业务通路、Agent / 工具清单、数据口径与 Backlog 见 **[docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)（唯一权威基准）**。

## 技术栈

| 层 | 选型 |
|----|------|
| 后端 | FastAPI + uvicorn；重端点同步 def 进线程池，orchestrator 每请求新建 |
| 前端 | Vue 3 CDN + 原生 JS ES Modules（13 个模块，含 chain.js / az_trend.js，无构建步骤）+ 暗色主题 |
| LLM | DeepSeek 官方 API（默认 `deepseek-flash`，`LLM_MODEL` 可覆盖；OpenAI 兼容 Chat Completions，含 function calling） |
| 行情与新闻源 | 同花顺官方金融数据（指数日线自动同步，非实时）· 量子位 / IT之家 / TechCrunch AI / The Verge AI / OpenAI News / Hacker News（热门四选 RSS）· Tushare（无权限自动回落） |
| 可观测性（可选，默认关闭） | Arize Phoenix（OpenInference / OTel，独立 `.venv-obs` + OTLP 外推） |
| 依赖管理 | uv + `pyproject.toml`（单一真相源）+ `uv.lock`（可复现） |

## 项目状态

**V1.0 · 活跃开发中**：功能与体验优先，测试作为质量保障安全网。

- 主链路是「新闻 → 终局研判 → 到期裁决 → 复盘迭代」闭环。
- 质量用测试度量：**385 个离线测试 / 19 个测试文件**（无需 API key）钉住已修复的回归。
- CI 门禁当前手动触发（`workflow_dispatch`）。
- 2026-12 已下线旧「数据管理」「智能查询」页签及其后端、5 阶段 Pipeline 与旧 CLI 子命令（仅保留 `web` 入口）；混合检索引擎（BM25/Chroma/RRF）、离线评估（`eval/`）与「质量评估」示例页签同期移除。

## 开发与测试

```bash
python -m pytest tests/ -q          # 385 passed，离线，无需 API key
python -m pytest -m critical -q     # P0 命脉快跑：静默正确性 / 防幻觉 / 主链 / 回归锁
```

用例双维分级：**重要性**（critical 命脉 / 普通）× **执行形态**（unit / integration / regression），收集期门禁强制每个用例带执行形态标记（见 `pytest.ini`）。

测试按能力模块组织；只 mock 数据源 API，conftest 删除 `DEEPSEEK_API_KEY` 避免误触真实 API；LLM 仅在测试显式调用时才真实。

依赖用 [uv](https://docs.astral.sh/uv/) 管理，`pyproject.toml` 是单一真相源：

```bash
uv sync --extra dev              # 建 .venv，装 core + dev
uv sync --extra observability    # 追加 OTLP 导出器（启用 Phoenix 埋点时需要）
uv run pytest tests/             # 在项目环境里跑测试
```

> 国内网络：uv 不读 pip 的镜像配置，需另配 `%APPDATA%\uv\uv.toml`（Linux/macOS：`~/.config/uv/uv.toml`）把默认索引设为清华镜像，否则直连 pypi.org 解析大依赖树会长时间卡住。

## 文档

- **[docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)** —— 唯一架构基准：产品定位、业务通路、Agent / 工具清单、数据口径、已知限制
- **[docs/OPTIMIZATION_ROADMAP.md](docs/OPTIMIZATION_ROADMAP.md)** —— 优化路线图

## 许可证

MIT
