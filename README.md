# FinRAG —— 重大新闻 → 科创50 影响研判

把中国 AI / 科技板块的**重大新闻**，变成一条**可核对、能复盘**的科创50（000688.SH）影响研判：
给方向、给终局幅度区间、给传导路径、给下一个要盯的节点，并自动建档；到期拉行情，由人裁决对错。

不是 RAG 产品。知识库只是**辅助证据源**（佐证权重 20%，零命中弃权），主体是**自研评判规则 + LLM**（80%）。
只有过了**重大性硬门槛**（40 分）的新闻才给幅度区间并建档；小新闻只给方向与简析。

![Python](https://img.shields.io/badge/python-3.11-blue)
![Tests](https://img.shields.io/badge/tests-531%20passing-brightgreen)
![License](https://img.shields.io/badge/license-MIT-gray)

---

## 它能做什么

| 场景 | 你输入 | 系统产出 |
|------|--------|----------|
| **新闻解读**（主线） | 一条 AI 板块新闻 | 结论（利好/利空）+ 强度分级 + **科创50 终局幅度区间**与传导路径 + 关键信号（附原文证据）+ 四维影响（行业/公司/技术/市场）+ 风险 + 后续观察 + **下一个重要节点**（多久之后盯什么、届时看什么）+ 操作节奏参考；达标自动建档 |
| **时间线** | 选一条已建档研判 | 科创50 **指数点位线型图**：建档前背景线 + 建档后真实走向、锚点收盘 × 预期幅度换算的**目标点位带**（延伸到结算日）、里程碑旗标（下一节点 / 事件链前情 / 人工裁决 / 终局结算）；页内「怎么看这张图」6 条规则说明，默认只开目标带与里程碑（买卖点、成交量、网格等收在「更多设置」）；滚轮缩放、拖拽平移、悬停读点位与相对锚点累计变化，可导出/复制当前状态 SVG。**不画当日涨跌幅** |
| **研判复盘** | 到期回看已建档研判 | 终局结算窗到期提醒 + 科创50 实际涨跌对照预期区间 + 人工裁决（判对/判错/无法判定/未发酵被降温/被后续事件覆盖）+ 按口径分列的命中率与幅度偏差 + **里程碑对账**（各观察窗的数据化区间命中率）+ **手段 breakdown**（KB/置信度/事件/强度/降级 × 战绩，优化方向读数）+ **地域对比**（国内/国际来源 × 利好占比与命中率，量化国内利好偏向）+ 事件链（观察期内相关新事件增强/削弱/覆盖前情，机器漏连可手动关联） |
| **热门四选** | 一键抓取 | 当天 AI / 芯片 / 算力方向 国内·利好 / 国内·利空 / 国际·利好 / 国际·利空 各 1 条（同稿转载合并计热度），点卡片自动填入新闻解读 |
| **智能问答** | 自然语言问题 | 知识库问答（带 `[N]` 引用）· 深度调研 · K 线技术分析（MACD/RSI/KDJ/BOLL + 走势解读） |
| **文档入库** | 拖拽 PDF / 图片 / 文本 | 解析 → 切分 → 建索引，进入可检索知识库 |
| **质量评估** | 离线体检 + AI 预分析 | 输出质量指标 + AI 先给结论、证据与修复线索（Web 页签当前为示例数据） |

Web UI 共 **8 个页签**，侧栏按「核心研判 / 查询与数据 / 支撑工具」三组排列，默认落在**深度分析**。

### 口径：哪些是实测，哪些是经验

- **预测的是终局，不是几天后的反应**：主预测 = 到终局结算窗截止日的累计方向 + 累计幅度区间；短期反应窗（3-10 交易日）只作过程观察，**不计对错、不做幅度对照**。
- **终局窗** 30-180 自然日，缺失补默认 90；旧台账零迁移零改写，统计按口径分列（新 `terminal` / 存量 `reaction_v1`），**不跨口径混算**。
- **幅度是经验基线推算，不是实测**：规则基线 × 强度 × 影响面分档 × 强度分级乘数 × 窗口系数（`min(3.0, sqrt(终局自然日 / 7))`）；尚无实测校准，局限写在 `magnitude_basis` 里，不伪装成实测。
- **不做个股映射**：只看科创50 这一个指标，不拆成分股、不给个股权重与幅度。
- **行情数据**：指数日线与两市成交额走 feed → mock 兜底，显式标 `data_source`；feed 每日自动从腾讯公开日线同步（服务启动补录 + 交易日 15:05 后，另有数据层「自动同步最新」与手填兜底；非实时源，Tushare 无权限，东财公开源限流不可依赖）。
- **下一个节点只给相对窗口**（N 个交易日 / 自然日后），不给未经日历核实的绝对日期；没有真实可期事件就留空，不把验证窗口包装成节点。
- **涨跌 ≠ 判断对错**：机器只给证据，裁决权在人；拿不到行情只给原因，不填 0、不猜代码。
- **防幻觉在后台跑**：L1-L4 确定性规则层（来源有据 / 数值保真 / 引用完整 / 结构合规，零 LLM、毫秒级）恒跑并拦截。新闻解读页**不展示**可信度分数（易误导），校验照常进行。

---

## 快速开始

```bash
# 1. 克隆
git clone git@github.com:AllenMing3/Allen_FinanceRag.git && cd Allen_FinanceRag

# 2. 装依赖、建环境（推荐 uv，按 uv.lock 精确复现）
uv sync --extra dev
.\.venv\Scripts\Activate.ps1        # Windows PowerShell；macOS/Linux: source .venv/bin/activate

# 3. 配置 API key
cp .env.example .env                # 编辑 .env 填入 DASHSCOPE_API_KEY

# 4. 启动 Web UI
python -m financial_rag.main web    # 打开 http://127.0.0.1:8000（暗色主题，8 页签侧边栏导航）
```

命令行方式：

```bash
python -m financial_rag.main pipeline "这周 AI 圈发生了什么？"   # 端到端 5 阶段 Pipeline
python -m financial_rag.main kline 600519 --days 30             # K 线技术分析
python -m financial_rag.main analyze data/financial/test_article.txt   # Multi-Agent 财报分析（收文件路径）
python -m financial_rag.main news "AI 芯片" -s                  # 拉取新闻并汇总
python -m financial_rag.main toolcall -l                        # 列出全部已注册工具
```

全部子命令：`web` / `pipeline` / `query` / `build` / `news` / `kline` / `analyze` / `score` / `slot` / `toolcall`。

> 无 uv 时的兼容旧流程：`python -m venv myenv` → 激活 → `pip install -r requirements.txt`。

---

## 一个真实示例

**输入**：一条 AI 板块重大新闻正文。

**系统流程**（深度分析主路径，2026-12 起不再做 KB 检索）：

1. 抽取：文档类型识别 + 财务指标 ‖ 实体并行提取
2. **自研评判前置**：事件分类 + 重大性打分（门槛 40）→ 决定要不要向 LLM 要幅度
3. 判断增强（零编造）：按事件类型注入金融常识框架 + 台账同类历史佐证与基率 + 在途前情 + 两市成交额市场环境
4. LLM 结构化研判（JSON 主路径 + 修复一轮 + free-text 降级；无 LLM 走规则兜底）
5. 融合与校验：KB 佐证 20%（零命中弃权）+ 规则/LLM 80% → 幅度区间；全软错校验不阻断
6. L1-L4 防幻觉规则层校验；重大性达标才建档

**输出**（结构化结论）：

- `verdict` / `verdict_grade` —— 方向与强度分级（major · moderate · minor）
- `star50_impact` —— 终局幅度区间、传导路径、结算窗与依据
- `probabilities` —— 命中概率与大波动概率
- `key_signals` —— 关键信号，逐条带严重度与原文证据
- `impact` —— 四维影响（行业 / 公司 / 技术 / 市场）
- `risks` / `watch_next` —— 风险提示与后续观察点
- `next_node` —— 下一个重要节点（相对窗口 + 届时判据）
- `reasoning_plan` —— 50-100 字分析步骤与维度

建档时 `key_signals` 与 `impact` 一并落台账，**时间线**页签在侧边卡片展示四维影响与关键信号；旧条目没有这两个字段时只展示已落盘内容，不补造。手段明细 `judgment_trace`（KB/规则/LLM 权重与得分、幅度流水线）自 2026-12 起一并落盘：复盘页展示每条的手段构成，统计可按手段切分战绩，时间线里程碑旗标带同口径历史区间命中率（仅有样本时显示）；旧条目无 trace 诚实标注。新闻来源地域 `source_region`（国内/国际，手动输入时标记）自 2026-12 起落盘，复盘页按地域对比利好占比与命中率；旧条目无标记归「未标注」单列，不回填。点位序列取自 `GET /api/market/index`（用户每日 feed → mock 兜底，显式标 source）；无锚点不画目标带、建档后无行情画「行情待登记」区，绝不补造点位。

<p align="center">
  <img src="docs/screenshots/agent_architecture.png" alt="Agent 架构" width="100%">
  <em>3-Agent 链：Ingestion → Analysis → Scoring，由 AgentRouter 做意图路由</em>
</p>

---

## 架构概览

```
用户层     FastAPI Web UI（8 页签：深度分析 / 研判复盘 / 时间线 / 智能查询 / 数据层 /
                                  数据管理 / 质量评估 / 系统概览）+ CLI
   │
调度层     AgentRouter（意图 → Agent 链） · PipelineScheduler（5 阶段执行）
   │
Agent 层   Ingestion（摄取） → Analysis（分析） → Scoring（评分 + 防幻觉）
   │
能力层     26 个已注册工具（分析 16 / 数据 5 / 抽取 5）
   │
基础设施   自研 judgment 评判 · 研判台账 · 混合检索(BM25 FTS5 + Chroma + RRF + Rerank)
           · DashScope Qwen · L1-L4 防幻觉
```

Agent 只做编排，业务逻辑全部委托给工具（`call_tool()`），由架构守卫规则强制。
深度分析的 KB 检索段已摘除（2026-12 减负：重大新闻大概率不在 KB、恒零命中）；检索引擎与 KB 管理保留可恢复，零命中弃权逻辑不变。多轮自主循证循环与 QueryPlanner 等未接线死代码已移除。

**完整架构、业务通路、Agent / 工具清单、Backlog 见 [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)（唯一权威基准）。**

---

## 技术栈

| 层 | 选型 |
|----|------|
| LLM / Embedding / Rerank | DashScope Qwen（默认 qwen3.8-flash，`LLM_MODEL` 可覆盖）· text-embedding-v3 · qwen3-rerank |
| 检索 | BM25(SQLite FTS5 增量) + ChromaDB 向量 + RRF 融合（各 0.5）+ Rerank + 查询扩展 + 质量门控 |
| 后端 / 前端 | FastAPI + async 路由 · Vue 3 CDN + 原生 JS ES Modules（15 个模块，无构建步骤）+ 暗色主题 |
| 数据源 | Tushare · 同花顺 · 新浪 · 东方财富；指数行情与两市成交额：腾讯公开日线每日自动同步 → feed → mock（非实时源） |
| 可观测性（可选，默认关闭） | Arize Phoenix（OpenInference/OTel，独立 `.venv-obs` + OTLP 外推） |
| 依赖管理 | uv + `pyproject.toml`（单一真相源）+ `uv.lock`（可复现） |

---

## 项目状态

**V1.0 —— 转向成熟产品开发：新功能与体验优先，测试作为质量保障安全网。**

主链路是「新闻 → 终局预测 → 到期裁决」的闭环，检索与知识库是辅助能力。
质量用测试度量、而非用文字断言：**507 个离线测试 / 29 个测试文件**（无需 API key）钉住已修复的回归。
加固期内 CI 门禁临时改为手动触发（`workflow_dispatch`）。

---

## 开发与测试

```bash
python -m pytest tests/ -q          # 507 passed，离线，无需 API key
python -m pytest -m critical -q     # P0 命脉快跑：静默正确性/防幻觉/主链/评估尺子/回归锁
python -m financial_rag.eval.output_runner          # L2 输出评估：质量指标 + 区分度 + 基线锁
# 评估 CLI 可加 --ai-analysis：LLM 预分析报告（结论/证据/根因/下一步，需 API key，不改退出码）
```

用例双维分级：**重要性**（critical 命脉 / 普通）× **执行形态**（unit/integration/regression/eval），收集期门禁强制每个用例带执行形态标记（判定标准见 `pytest.ini`）。

测试按 RAG 流水线步骤组织，每条遵循「从代码契约推导应然 → 探针对真实组件观测实然 → 对照修复 → 固化为永久回归测试」。只 mock 数据源 API；检索被强制离线（BM25 + Jaccard）保证确定性；LLM / embedding / rerank 仅在测试显式调用时才真实。

依赖用 [uv](https://docs.astral.sh/uv/) 管理，`pyproject.toml` 是单一真相源：

```bash
uv sync --extra dev              # 建 .venv，装 core + dev
uv sync --extra observability    # 追加 OTLP 导出器（启用 Phoenix 埋点时需要）
uv run pytest tests/             # 在项目环境里跑测试
```

> 国内网络：uv **不读** pip 的镜像配置，需另配 `%APPDATA%\uv\uv.toml`（Linux/macOS：`~/.config/uv/uv.toml`）把默认索引设为清华镜像，否则直连 pypi.org 解析大依赖树会长时间卡住。

---

## 文档

- **[docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)** —— 唯一架构基准：业务通路、Agent / 工具清单、Backlog
- **[docs/OPTIMIZATION_ROADMAP.md](docs/OPTIMIZATION_ROADMAP.md)** —— 优化路线图

---

## 许可证

MIT
