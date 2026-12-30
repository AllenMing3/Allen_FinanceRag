# FinRAG — 重大新闻 → 科创50 影响研判

把中国 AI / 科技板块的**重大新闻**，变成一份**可核对、能复盘**的科创50（000688.SH）研判：
方向、终局累计幅度区间、传导路径、关键信号、四维影响、风险，以及下一个要盯的节点。
达标自动建档，到期用真实行情验证；机器自动收集裁决，人可随时改判覆盖；历史同类研判回流为下一次判断的实证佐证。

![Python](https://img.shields.io/badge/python-3.11-blue)
![Tests](https://img.shields.io/badge/tests-360-blue)
![License](https://img.shields.io/badge/license-MIT-gray)

> 不是知识库问答工具。研判主体是**自研评判机制 + LLM**（80%），知识库只作**辅助证据源**（20% 权重，零命中弃权；当前无 Web 入口）。重大性由 LLM 独立语义视图主导（`materiality_view`：是否重大 / 置信度 / 影响面 / 依据），判重大的新闻才给指数幅度并建档；未达门槛只给方向与简析，并记入「拦截观察」，到期用真实行情检验拦截是否精准。无 LLM 时走规则离线降级（`rule_only`）。

## 研判闭环

```
新闻输入 ──► 研判 ──► 自动建档 ──► 到期行情验证 ──► 裁决复盘 ──► 历史回流
```

1. **输入** — 粘贴新闻全文，或一键抓「AI · 芯片热门四条」（国内/国际 × 利好/利空各 1 条）点选填入；可标记来源地域（国内 / 国际媒体）并补充关注点。热门抓取只给标题 + 平台概要，需打开原文补全全文再分析。热门分类由 LLM 3 次独立采样投票聚合（平票取保守侧），按五因子热度排序取各槽 top1，卡片标注取样一致度（x/y）。
2. **研判** — 文本抽取 → LLM 事件预分类 → 判断增强（事件金融常识框架 + 同类历史研判佐证与基率 + 在途前情 + 市场环境）→ LLM 结构化研判（含独立重大性视图）→ 语义融合（`judgment.synthesize`）→ 脚手架审计与护栏校验。
3. **结论** — 结论卡（方向与强度、科创50 终局累计幅度区间、一句话依据、下一个节点）→「一图看全」看板（走势主图 + 事件次序 / 持仓位置推荐 / 同类事件胜率）→ 四段式手风琴（为什么这么判 → 影响面 → 怎么做 · 跟踪细节 → 风险与观察）→ 技术明细（默认折叠，含幅度多次取样明细：各次区间 → 综合中位数）。
4. **建档** — 重大新闻自动进入研判台账，锁定终局结算窗（固定 30 自然日）；同一份资料复用已有建档。非重大只给拦截说明，记入「拦截观察」：拦截日起 30 自然日窗口，科创50 累计 |涨跌| ≥ 3% 标「疑似误杀」。
5. **到期与裁决** — 终局结算窗到期提醒；窗口走完且拿到真实行情时，自动收集机器裁决（`source="machine"`），人工可随时改判覆盖（留 `overrode_machine`）；也可补行情快照、改窗口、关联前情、废弃 / 恢复。
6. **复盘与回流** — 按口径分列统计命中率、幅度对账、概率校准、里程碑对账、手段 breakdown、地域对比、行情分档与量价定性；事件链在服务端统一合成；历史同类研判回流进下一次研判。

## 工作台 · 5 个页签

侧栏按三组排列，默认落在「深度分析」：

| 分组 | 页签 | 用来做什么 |
|------|------|-----------|
| 核心研判 | **深度分析** | 粘贴新闻全文 / 热门四选 → 结论卡、看板（走势主图 + 事件次序 / 持仓位置推荐 / 同类事件胜率）、四段解读、技术明细；底部「拦截观察」：被拦信号留档 + 到期用科创50真实行情检验疑似误杀 |
| 核心研判 | **研判复盘** | 台账列表 + 到期提醒 + 机器自动裁决 / 人工裁决与改判 + 改窗口 + 事件链补链 + 废弃恢复 + 统计面板（命中率 / 幅度 / 里程碑 / 手段 / 地域 / 行情分档 / 量价定性） |
| 核心研判 | **时间线** | 已建档研判的科创50 点位走势、锚点收盘 × 预期幅度换算的目标点位带、里程碑旗标、事件链合成、成交量副图；滚轮缩放、拖拽平移、悬停读值、导出 / 复制 SVG；不画当日涨跌幅 |
| 数据 | **数据层** | 行情 / 研判 / 拦截 / 新闻 / 词典五类金融真相源与数据流；行情每日登记（唯一写入口）与「自动同步最新」；其他基建收进折叠（只读巡检） |
| 支撑工具 | **系统概览** | 架构与当前能力一页总览：动态统计、核心研判通路、Agent-Tool 映射、研判实证闭环 |

## 核心口径与诚实边界

- **预测的是终局，不是短期反应**：主预测 = 到终局结算日的累计方向 + 累计幅度区间；短期反应窗（3–10 交易日）只作过程观察，不计对错、不做幅度对照。
- **幅度是经验基线推算，不是实测**：经验基线 × 语义强度 × 影响面传导 × 强度分级乘数 × 窗口系数（`min(3.0, sqrt(终局自然日 / 7))`），再叠有界市场项；无实测校准，局限写在 `magnitude_basis` 里，不伪装成实测。LLM 幅度区间取 3 次独立取样（主样本 + 2 次复核）中位数，高分歧抬远端不确定度；三次各自区间与综合中位数在结论卡 / 技术明细 / 复盘台账展示。
- **只看科创50（000688.SH）**：不拆成分股，不给个股映射与幅度。
- **重大性是门槛**：只有语义重大性达标（无 LLM 时为规则门槛 40 分）才给指数幅度区间并建档；未达门槛不硬凑幅度。
- **涨跌 ≠ 判断对错**：机器只给证据，裁决权在人；拿不到行情只给原因，不填 0、不猜代码。
- **建议仓位是经验规则，不是投资建议**：风险预算 ÷ ATR(14) 止损（`max(5%, 1.5×ATR%)`），再乘长期低量 / 量价定性 / 追高位修正，受「70% × 强度 × 置信度」软上限与单边下跌封顶 25% 约束；关联事件链时按链内已有在途仓位 + 量能确认给增量（增强放量可加、未确认持有、削弱减仓、覆盖重置）；无实测校准，随研判落盘供复盘按仓位档校准。
- **拦截不等于正确**：被重大性门槛拦下的新闻全部留档（拦截结论、原因、决策全貌），用 30 自然日科创50 真实行情检验 |累计涨跌| ≥ 3% 的「疑似误杀」；只读真实行情 feed，无 feed 诚实标缺席。
- **下一个节点只给相对窗口**（N 个交易日 / 自然日后 + 届时判据），不给未经日历核实的绝对日期；没有真实可期事件就留空。
- **防幻觉在后台恒跑**：L1-L4 确定性规则（来源 / 数值 / 引用 / 结构，零 LLM、毫秒级、全软错不阻断）。新闻解读页不展示可信度分数（易误导），校验照常进行。
- **行情数据**：同花顺官方金融数据（指数日线 + 两市成交额）自动同步（服务启动补录 + 交易日 15:05 后，只写已收盘交易日；间隔多日再开自动补齐中间缺口）→ 数据层可手填兜底或修正 → mock 兜底；全程显式标 `data_source`，非实时源。
- **口径分列不混算**：旧台账条目保留原短期窗口径（`reaction_v1`），新条目走终局口径（`terminal`）；统计按口径分列，不迁移、不改写、不跨口径混算。

## 快速开始

需要 Python 3.11+（推荐用 uv 按 `uv.lock` 精确复现）；完整研判需要 `DEEPSEEK_API_KEY`。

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
| `DEEPSEEK_API_KEY` | DeepSeek API Key；研判用（无 Key 时研判走规则兜底；离线测试不需要） |
| `LLM_MODEL` | 主模型，默认 `deepseek-flash`（可选 `deepseek-v4-pro`） |
| `LLM_BASE_URL` | API 地址，默认 `https://api.deepseek.com`（中转平台可覆盖） |
| `TUSHARE_TOKEN` | 可选（K 线工具用；无 Token / 无权限自动回落模拟数据并显式标注） |
| `HITHINK_FINANCE_API_KEY` | 同花顺金融数据 API Key（指数日线自动同步用，https://fuyao.aicubes.cn/admin/ 申请；无 Key 时自动同步显式失败，feed 已有数据不受影响） |
| `HITHINK_BASE_URL` | 同花顺金融数据基址，默认 `https://fuyao.aicubes.cn` |
| `MATERIALITY_POLICY` | 重大性判决策略，默认 `llm_primary`；无 LLM 离线时用 `rule_only` |
| `MOCK_MODE` | `true` 时数据源 API 返回模拟数据；LLM 不 mock |
| `MARKET_AUTO_SYNC` | `0` 关闭行情自动同步线程（默认开启） |
| `PHOENIX_ENABLED` 等 | 可选可观测性（默认关闭，Phoenix 隔离在独立 `.venv-obs`） |
| `WEB_HOST` / `WEB_PORT` | 监听地址与端口，默认 `127.0.0.1:8000` |

## 研判结果里有什么

| 字段 | 含义 |
|------|------|
| `verdict` / `verdict_grade` | 方向（利多 / 利空 / 中性）与强度分级（major · moderate · minor） |
| `star50_impact` | 终局累计幅度区间、事件/市场分解、传导路径、结算窗与依据、多次取样明细（`magnitude_sampling`：各次区间 / 中位数 / 分歧度） |
| `materiality_view` | LLM 独立重大性语义视图：是否重大 / 置信度 / 影响面 / 依据 / 关键实体与数字 |
| `key_signals` | 关键信号，逐条带严重度与原文证据 |
| `impact` | 四维影响：行业 / 公司 / 技术 / 市场 |
| `risks` / `watch_next` | 风险提示与后续观察点 |
| `next_node` | 下一个重要节点：相对窗口 + 事件 + 届时判据；无真实可期事件则留空 |
| `probabilities` | 命中概率与大波动概率 |
| `action_plan` | 操作节奏参考：关注窗口 / 兑现条件 / 离场条件（纯规则、不含价位） |
| `base_rate` | 同类事件基率（台账全量实证）：已裁决命中率 / 样本量 / 按口径分列的幅度中位；样本不足如实标注 |
| `verdict_id` / `terminal_due_at` | 建档后的台账条目与终局到期日；未达重大性门槛不给这两个字段（改为 `intercept_id` 进拦截观察簿） |

建档时关键信号、四维影响、手段明细（`judgment_trace`）与来源地域（`source_region`）一并落台账，复盘页可按国内 / 国际对比战绩。旧条目缺字段时只展示已落盘内容，不补造。

## 系统架构

```
浏览器 · Vue 3 CDN + 原生 ES Modules（5 页签 · 12 个模块 · 无构建步骤）
   │
   ▼ FastAPI · 4 组 router · 22 个端点
AgentOrchestrator · 深度分析主线固定 Analysis(news) → Scaffold
   │   agents 只做编排，全部 call_tool() 委托
   ▼
23 个注册工具 · 9 个工具模块 · 分析 14 / 数据 4 / 抽取 5
   │
   ▼
领域主线（六个包，每个包 __init__.py 有导览）：
  ① pick_news 筛选新闻 · ② judge 判别涨跌 · ③ chart 出图供数
  ④ evidence 依据 · ⑤ review 复盘回流 · shared 共享支撑
   │
   ▼
数据：真相源（行情 feed / 研判台账 / 拦截观察簿 / 新闻档案 / 词典）→ 运行状态
```

3 个 Agent（Ingestion / Analysis / Scaffold）只做编排，业务逻辑全部委托注册工具（`call_tool()`），由架构守卫强制。深度分析入口固定走 `Analysis(news) → Scaffold`；研判复盘与数据层端点直调服务，不走 Agent 链；`AgentRouter` 保留意图 → 链映射（Web 当前无自由查询入口）。

完整分层、业务通路、Agent / 工具清单、数据口径与 Backlog 见 **[docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)（唯一权威基准）**。

## 技术栈

| 层 | 选型 |
|----|------|
| 后端 | FastAPI + uvicorn；重端点同步 def 进线程池，orchestrator 每请求新建 |
| 前端 | Vue 3 CDN + 原生 JS ES Modules（10 个模块，含 az_trend.js，无构建步骤）+ 暗色主题 |
| LLM | DeepSeek 官方 API（默认 `deepseek-flash`，`LLM_MODEL` 可覆盖；OpenAI 兼容 Chat Completions，含 function calling） |
| 行情与新闻源 | 同花顺官方金融数据（指数日线自动同步，非实时）· 量子位 / IT之家 / TechCrunch AI / The Verge AI / OpenAI News / Hacker News（热门四选 RSS 源）· Tushare（无权限自动回落） |
| 可观测性（可选，默认关闭） | Arize Phoenix（OpenInference / OTel，独立 `.venv-obs` + OTLP 外推） |
| 依赖管理 | uv + `pyproject.toml`（单一真相源）+ `uv.lock`（可复现） |

## 项目状态

**V1.0 · 活跃开发中**：功能与体验优先，测试作为质量保障安全网。

- 主链路是「新闻 → 终局研判 → 到期裁决 → 复盘迭代」闭环。
- 质量用测试度量：**360 条离线测试 / 16 个测试文件**（`pytest tests/`，无需 API key）钉住已修复的回归。
- CI 门禁当前手动触发（`workflow_dispatch`）。
- 已下线（不属当前系统）：旧「数据管理」「智能查询」页签及其后端、追问会话（`/api/chat/*`，2026-12）、5 阶段 Pipeline 与旧 CLI 子命令（仅保留 `web` 入口）；混合检索引擎（BM25/Chroma/RRF）、KB 问答入口与旧 RAG 离线评估已移除（`eval/` 仅保留热门四选边界评测）。

## 开发与测试

```bash
python -m pytest tests/ -q          # 360 条离线用例，无需 API key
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
- **[data/README.md](data/README.md)** —— 数据目录与真相源分层

## 许可证

MIT
