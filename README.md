# FinRAG —— 重大新闻 → 科创50 影响研判

把中国市场的 AI / 科技板块**重大新闻**，转化为**有据可查、经防幻觉校验**的结构化研判，
并给出对**科创50（000688.SH）的预期影响幅度区间**（「温度」）。

不是 RAG 产品：知识库只是**辅助证据源**（佐证权重 20%，零命中弃权），主体由**自研评判机制 + LLM**承担（80%）。
重大性走**自研规则硬门槛**：只做大节点，小新闻只给方向与简析，不出幅度、不建档复盘。
判断不再黑盒：按事件类型注入**金融常识框架**（分析维度/传导链条/常见陷阱/幅度参考），并用**台账历史同类研判**做实证佐证（零编造，随积累变准）；注入**两市成交额市场环境**（流动性背景，feed→mock）辅助判幅度，LLM 输出 50-100 字**思考计划**并带**输出前自检清单**，让判断路径可见、可优化。

输入一条新闻或一个自然语言问题，系统自动完成：意图路由 → 混合检索 → LLM 分析 → 评判融合 → 防幻觉校验 → 打分。

![Python](https://img.shields.io/badge/python-3.11-blue)
![Tests](https://img.shields.io/badge/tests-633%20passing-brightgreen)
![License](https://img.shields.io/badge/license-MIT-gray)

---

## 它能做什么

| 场景 | 你输入 | 系统产出 |
|------|--------|----------|
| **新闻解读**（最高优先级） | 一条 AI 板块新闻 | 结论(利好/利空) + **科创50 温度**(指数预期幅度区间 + 传导路径) + 重大性得分 + 判定依据 + 关键信号(附原文证据) + 影响/风险/后续观察 + 验证窗口 + **下一个重要节点**(多久之后盯什么事件、届时看什么) + **思考计划**(50-100字分析步骤与维度) + 历史同类佐证(台账实证)，结论附模型/知识库出处 |
| **研判复盘** | 到期回看已建档的重大新闻研判 | 双阶段观察（短期反应窗 + 发酵窗）各自到期/口径 + 当时预期幅度 + **科创50指数涨跌主口径**（预期幅度偏差对照 + 个股辅助参考） + 人工裁决(判对/判错/无法判定/未发酵被降温/被后续事件覆盖) + 命中率 + 事件链（观察期内相关新事件增强/削弱/覆盖前情，机器漏连可手动关联，链上条目成组展示） |
| **智能问答** | 自然语言问题 | 基于知识库、带 `[N]` 引用的有据回答 |
| **话题调研** | 一个赛道话题（如"AI 芯片"） | 多源综合的结构化调研报告（同稿转载自动合并为一条代表，N 家同报计热度不算独立证据；台账已研判旧闻剔除） |
| **K线技术分析** | 一个股票代码（如 600519） | MACD/RSI/KDJ/BOLL 指标 + LLM 走势解读 |
| **文档入库** | 拖拽 PDF / 图片 / 文本 | 解析 → 切分 → 建索引，进入可检索知识库 |
| **质量评估** | 离线体检 + AI 预分析 | 检索/输出质量指标 + AI 先给出结论、证据与修复线索（Web 页签当前为示例数据） |

所有结论都经 **L1-L4 确定性防幻觉护栏**校验（来源有据 / 数值保真 / 引用完整 / 结构合规，零 LLM、毫秒级），并附质量评分——计分公式、扣分明细与知识补充建议可展开查看，不是黑盒分数。（新闻解读与话题调研页暂不展示可信度/置信度：置信度展示易误导，产品决定隐藏；校验照常跑，研判复盘与知识库问答页仍可见。）

科创50 温度的口径诚实明示：**不做个股映射**（只看指数这一个指标，不拆成分股、不给个股权重与幅度），传导按事件影响面粗粒度分档、不区分龙头与尾部；幅度为经验基线推算而非实测（指数行情走用户每日 feed → mock 兜底，实时真实源未接入）；LLM 没给可用幅度时只用规则侧并标降级，非法幅度直接丢弃而不截断成「看起来合理」的数字。下一个节点**只给相对窗口**（N 个交易日/自然日后），不给未经日历核实的绝对日期；只包装验证窗口的「空转节点」会被内容校验判无效；LLM 未给时优先提升后续观察点、否则回落验证窗口并标明系统兜底。

<p align="center">
  <img src="docs/screenshots/tab4_analyze.png" alt="深度分析面板" width="100%">
  <em>深度分析面板：新闻解读 / 话题调研的结构化结论</em>
</p>

<p align="center">
  <img src="docs/screenshots/kb_management.png" alt="知识库管理" width="100%">
  <em>知识库管理：导入文件、构建索引（BM25 + embedding + RRF）、搜索 / 删除</em>
</p>

---

## 快速开始

```bash
# 1. 克隆
git clone <your-fork-url> && cd financial-rag

# 2. 装依赖、建环境（推荐 uv，按 uv.lock 精确复现）
uv sync --extra dev
.\.venv\Scripts\Activate.ps1        # Windows PowerShell；macOS/Linux: source .venv/bin/activate

# 3. 配置 API key
cp .env.example .env                # 编辑 .env 填入 DASHSCOPE_API_KEY

# 4. 启动 Web UI
python -m financial_rag.main web    # 打开 http://127.0.0.1:8000（暗色主题，7 页签侧边栏导航）
```

命令行方式：

```bash
python -m financial_rag.main pipeline "这周 AI 圈发生了什么？"
python -m financial_rag.main pipeline "看下 600519 的 MACD" -v
python -m financial_rag.main toolcall -l    # 列出全部已注册工具
```

> 无 uv 时的兼容旧流程：`python -m venv myenv` → 激活 → `pip install -r requirements.txt`。

---

## 一个真实示例

**输入**：`这周 AI 圈发生了什么？`

**系统流程**：意图路由（新闻深读）→ 混合检索知识库做 grounding → LLM 结构化分析 → 防幻觉护栏校验 → 质量打分

**输出**（结构化结论）：

- `verdict` —— 本周基调（利好 / 利空 / 中性）
- `key_signals` —— 关键信号，逐条列出
- `impact` —— 影响面分析
- `risks` —— 风险提示
- `watch_next` —— 后续观察点
- 每条结论附 `[N]` 来源引用 + 一份防幻觉校验报告

<p align="center">
  <img src="docs/screenshots/analysis.png" alt="智能查询面板" width="100%">
  <em>智能查询面板：混合检索 + K 线技术分析</em>
</p>

---

## 架构概览

```
用户层     FastAPI Web UI（7 页签：系统概览 / 数据管理 / 智能查询 / 深度分析 / 研判复盘 / 数据层 / 质量评估）+ CLI
   │
调度层     AgentRouter（意图 → Agent 链） · PipelineScheduler（5 阶段执行）
   │
Agent 层   Ingestion（摄取） → Analysis（分析） → Scoring（评分 + 防幻觉）
   │
能力层     45 个已注册工具（分析 / 数据 / KB / 抽取 / 检索）
   │
基础设施   混合检索(BM25 + Chroma + RRF + Rerank) · DashScope Qwen · L1-L4 防幻觉 · 自研 judgment 评判 · KB
```

Agent 只做编排，业务逻辑全部委托给工具（`call_tool()`），由架构守卫规则强制。深度分析的 KB 检索段已降为单发轻量检索（2026-12 RAG 降级，新闻/话题同口径）；多轮自主循证循环与 QueryPlanner 等未接线死代码已移除。

<p align="center">
  <img src="docs/screenshots/agent_architecture.png" alt="Agent 架构" width="100%">
  <em>3-Agent 链：Ingestion → Analysis → Scoring，由 AgentRouter 做意图路由</em>
</p>

**完整架构、五条业务通路、Agent / 工具清单、Backlog 见 [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)（唯一权威基准）。**

---

## 技术栈

| 层 | 选型 |
|----|------|
| LLM / Embedding / Rerank | DashScope Qwen（默认 qwen3.8-flash，LLM_MODEL 可覆盖）· text-embedding-v3 · qwen3-rerank |
| 检索 | BM25(SQLite FTS5) + ChromaDB 向量 + RRF 融合 + Rerank + 查询扩展 |
| 后端 / 前端 | FastAPI + async 路由 · 原生 JS ES Modules + 暗色主题 UI |
| 数据源 | Tushare · 同花顺 · 新浪 · 东方财富；指数行情：用户每日 feed → mock（真实源未接入） |
| 可观测性（可选，默认关闭） | Arize Phoenix（OpenInference/OTel，独立 `.venv-obs` + OTLP 外推） |
| 依赖管理 | uv + `pyproject.toml`（单一真相源）+ `uv.lock`（可复现） |

---

## 项目状态

**V1.0 —— 转向成熟产品开发：新功能与体验优先，测试作为质量保障安全网。**

功能面已铺开（多 Agent 路由、混合检索、Web UI），质量用测试度量、而非用文字断言：RAG 流水线 Step 0-7 已逐步验证，**633 个离线测试**（无需 API key）钉住已修复的回归。加固期内 CI 门禁临时改为手动触发。

---

## 开发与测试

```bash
python -m pytest tests/ -q          # 633 passed，离线，无需 API key
python -m pytest -m critical -q     # P0 命脉快跑：静默正确性/防幻觉/主链/评估尺子/回归锁
python -m financial_rag.eval.runner # L1 检索评估：分通道 IR 指标 + 基线回归锁
python -m financial_rag.eval.output_runner          # L2 输出评估：质量指标 + 区分度 + 基线锁
# 两个评估 CLI 均可加 --ai-analysis：LLM 预分析报告（结论/证据/根因/下一步，需 API key，不改退出码）
```

用例双维分级：**重要性**（critical 命脉 / 普通）× **执行形态**（unit/integration/regression/eval），收集期门禁强制每个用例带执行形态标记（判定标准见 pytest.ini）。

测试按 RAG 流水线步骤组织，每条遵循「从代码契约推导应然 → 探针对真实组件观测实然 → 对照修复 → 固化为永久回归测试」。只 mock 数据源 API；检索被强制离线(BM25 + Jaccard)保证确定性；LLM / embedding / rerank 仅在测试显式调用时才真实。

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
