// FinRAG — overview.js | System overview panel (Vue)
// 只做架构说明：分层图 + 一次研判流程 + 事件链/实证闭环 + 页签导览；工具与路由细节收进折叠区。
import { apiGet } from './api.js';
import { refreshKBStatus, gotoPanel } from './store.js';

const { reactive, onActivated } = Vue;

const TABS = [
  { panel: 'analyze', icon: '🧠', title: '深度分析', desc: '粘贴新闻 / 热门四选 → 结论、看板、操作节奏、拦截观察' },
  { panel: 'verdict', icon: '🎯', title: '研判复盘', desc: '台账、到期裁决、事件链、分口径统计' },
  { panel: 'graph', icon: '📈', title: '时间线', desc: '指数点位、目标带、里程碑、成交量' },
  { panel: 'datalayer', icon: '🗄️', title: '数据层', desc: '五大真相源、行情登记与自动同步' },
  { panel: 'overview', icon: '🤖', title: '系统概览', desc: '架构与实现一页看懂' },
];

export const OverviewPanel = {
  setup() {
    const stats = reactive({
      agents: 3, tools: 24, model: '-', docs: '-', index: '-', mode: '—',
    });

    async function load() {
      try {
        const [cfg, kb] = await Promise.all([
          apiGet('/api/config').catch(() => null),
          apiGet('/api/kb/status').catch(() => null),
        ]);
        if (cfg) {
          stats.model = cfg.llm_model || '-';
          if (cfg.tool_count) stats.tools = cfg.tool_count;
          if (cfg.agent_count) stats.agents = cfg.agent_count;
          stats.mode = cfg.mock_mode ? 'MOCK 模拟' : '真实数据';
        }
        if (kb) {
          stats.docs = kb.doc_count ?? 0;
          stats.index = kb.kb_built ? '已就绪' : '未构建';
        }
        refreshKBStatus();
      } catch (e) {
        console.warn('Overview stats load failed:', e);
      }
    }

    onActivated(load);
    return { stats, load, tabs: TABS, gotoPanel };
  },
  template: `
  <div class="panel active ov-page">
    <div class="panel-header ov-head">
      <h2>系统概览</h2>
      <p>FinRAG —— 把 AI / 科技板块的<b>重大新闻</b>，变成一份<b>可核对、能复盘</b>的科创50（000688.SH）研判。</p>
    </div>

    <!-- 实时状态条 -->
    <div class="overview-stats">
      <div class="stat-chip"><span class="stat-num">{{ stats.agents }}</span><span class="stat-label">Agents</span></div>
      <div class="stat-chip"><span class="stat-num">{{ stats.tools }}</span><span class="stat-label">Tools</span></div>
      <div class="stat-chip"><span class="stat-num stat-num-sm">{{ stats.model }}</span><span class="stat-label">LLM 模型</span></div>
      <div class="stat-chip"><span class="stat-num">{{ stats.docs }}</span><span class="stat-label">KB 文档</span></div>
      <div class="stat-chip"><span class="stat-num stat-num-sm" :style="{ color: stats.index === '已就绪' ? 'var(--ok)' : 'var(--text2)' }">{{ stats.index }}</span><span class="stat-label">KB 状态</span></div>
      <div class="stat-chip"><span class="stat-num stat-num-sm" :style="{ color: stats.mode.indexOf('MOCK') === 0 ? 'var(--warn)' : 'var(--ok)' }">{{ stats.mode }}</span><span class="stat-label">数据模式</span></div>
    </div>

    <!-- 01 架构分层 -->
    <section class="ov-section">
      <h3 class="ov-title"><span class="ov-title-no">01</span>架构分层 · 从上到下六层</h3>
      <div class="arch-stack">
        <div class="arch-row">
          <div class="arch-layer"><b>前端工作台</b><small>Vue 3 · 无构建 ES Modules</small></div>
          <div class="arch-cells">
            <span class="arch-cell primary">深度分析</span>
            <span class="arch-cell">研判复盘</span>
            <span class="arch-cell">时间线</span>
            <span class="arch-cell">数据层</span>
            <span class="arch-cell">系统概览</span>
            <span class="arch-cell tail">5 个页签</span>
          </div>
        </div>
        <div class="arch-link">↓</div>
        <div class="arch-row">
          <div class="arch-layer"><b>API 接口层</b><small>FastAPI · 4 组 Router</small></div>
          <div class="arch-cells">
            <span class="arch-cell">研判 <code>/api/analyze</code></span>
            <span class="arch-cell">复盘 <code>/api/verdicts</code></span>
            <span class="arch-cell">数据 <code>/api/data-layer</code></span>
            <span class="arch-cell">知识库 <code>/api/kb</code></span>
          </div>
        </div>
        <div class="arch-link">↓</div>
        <div class="arch-row">
          <div class="arch-layer"><b>Agent 编排</b><small>每请求独立 · 只做编排</small></div>
          <div class="arch-cells">
            <span class="arch-cell primary">Analysis(news)</span>
            <span class="arch-arrow-in">→</span>
            <span class="arch-cell">Scaffold</span>
            <span class="arch-cell muted">Ingestion（文件 / 非新闻链路）</span>
            <span class="arch-cell tail">全部 <code>call_tool()</code> 委托</span>
          </div>
        </div>
        <div class="arch-link">↓</div>
        <div class="arch-row">
          <div class="arch-layer"><b>工具层</b><small>Function Calling · 注册表</small></div>
          <div class="arch-cells">
            <span class="arch-cell primary">{{ stats.tools }} 个注册工具</span>
            <span class="arch-cell">分析 / 数据 / 抽取 三组</span>
            <span class="arch-cell">统一入参校验与回调注册</span>
          </div>
        </div>
        <div class="arch-link">↓</div>
        <div class="arch-row">
          <div class="arch-layer"><b>领域能力</b><small>六个包 · 业务逻辑都在这里</small></div>
          <div class="arch-cells">
            <span class="arch-cell">pick_news 选新闻</span>
            <span class="arch-cell primary">judge 研判</span>
            <span class="arch-cell">chart 行情与量价</span>
            <span class="arch-cell">evidence 依据回流</span>
            <span class="arch-cell">review 台账复盘</span>
            <span class="arch-cell">shared 口径词典</span>
          </div>
        </div>
        <div class="arch-link">↓</div>
        <div class="arch-row">
          <div class="arch-layer"><b>数据与真相源</b><small>本地 JSON / JSONL · 原子写</small></div>
          <div class="arch-cells">
            <span class="arch-cell">行情 feed</span>
            <span class="arch-cell">研判台账</span>
            <span class="arch-cell">拦截观察簿</span>
            <span class="arch-cell">新闻档案</span>
            <span class="arch-cell">词典</span>
            <span class="arch-cell tail">+ 运行状态</span>
          </div>
        </div>
      </div>
      <div class="ov-note"><b>分工原则</b>：Agent 只编排，工具做动作，领域包管业务，台账记事实。深度分析固定走 <code>Analysis(news) → Scaffold</code>；复盘 / 时间线 / 数据层直调领域服务，不绕 Agent 链。</div>
    </section>

    <!-- 02 一次新闻研判 -->
    <section class="ov-section">
      <h3 class="ov-title"><span class="ov-title-no">02</span>一次新闻研判，系统做了什么</h3>
      <div class="flow-row">
        <div class="flow-step">
          <div class="flow-n">1</div>
          <div class="flow-name">输入预处理</div>
          <div class="flow-desc">新闻正文 / 热门四选 → 文档类型识别；指标与实体并行抽取</div>
        </div>
        <div class="flow-step">
          <div class="flow-n">2</div>
          <div class="flow-name">研判上下文</div>
          <div class="flow-desc">在途前情（事件链）· 同类历史与基率 · 市场环境（分档 / 成交额 / 量价 / K 线）</div>
        </div>
        <div class="flow-step">
          <div class="flow-n">3</div>
          <div class="flow-name">LLM 结构化研判</div>
          <div class="flow-desc">方向、终局幅度区间、四维影响、关键信号、风险、下一个节点</div>
        </div>
        <div class="flow-step">
          <div class="flow-n">4</div>
          <div class="flow-name">规则融合与护栏</div>
          <div class="flow-desc">重大性门控 + 幅度定档（事件项 α + 市场项 g）；L1–L4 与脚手架审计</div>
        </div>
        <div class="flow-step">
          <div class="flow-n">5</div>
          <div class="flow-name">落地与闭环</div>
          <div class="flow-desc">重大 → 建台账（终局 30 日）；非重大 → 拦截观察簿；到期验证 → 裁决 → 回流</div>
        </div>
      </div>
      <div class="ov-chips">
        <span class="ov-chip accent">LLM 语义主导 + 规则融合</span>
        <span class="ov-chip">重大性硬门槛</span>
        <span class="ov-chip">终局窗 30 自然日</span>
        <span class="ov-chip">过程观察窗 3–10 交易日</span>
        <span class="ov-chip">护栏 L1–L4 恒跑</span>
        <span class="ov-chip">无 LLM → 规则离线降级</span>
      </div>
    </section>

    <!-- 03 事件链与实证闭环 -->
    <section class="ov-section">
      <h3 class="ov-title"><span class="ov-title-no">03</span>两条关键回路：事件链 × 实证闭环</h3>
      <div class="loop-grid">
        <div class="loop-card">
          <div class="loop-head">⛓ 事件链 · 新闻不是孤立的</div>
          <ul class="loop-list">
            <li><b>前情注入</b>：观察期内的在途重大研判全量进入研判 prompt</li>
            <li><b>关系判定</b>：增强 / 削弱 / 覆盖 / 独立，建档时双向留痕</li>
            <li><b>自动成链</b>：重大事件为链头，链尾 = 链头终局到期日；链关系可追溯的后续事件才并入</li>
            <li><b>链内仓位</b>：按链内已占仓位 + 量能确认，给加仓 / 持有 / 减仓 / 重置</li>
          </ul>
        </div>
        <div class="loop-card">
          <div class="loop-head">📒 实证闭环 · 靠结果校准判断</div>
          <ul class="loop-list">
            <li><b>自动建档</b>：重大性达标才入研判台账，同资料复用已有建档</li>
            <li><b>到期验证</b>：科创50 累计涨跌对账方向、幅度区间、止损目标与 Brier</li>
            <li><b>裁决</b>：机器按证据给预裁，人工可改判覆盖并留痕</li>
            <li><b>复盘回流</b>：按口径分列统计；同类历史研判回流进下一次判断</li>
          </ul>
        </div>
      </div>
      <div class="ov-note">边界：幅度为经验基线（α+g），明示未校准；涨跌 ≠ 判断对错；拿不到行情只给原因不猜数；新闻研判页不展示可信度分数，但护栏仍在后台恒跑。</div>
    </section>

    <!-- 04 页签导览 -->
    <section class="ov-section">
      <h3 class="ov-title"><span class="ov-title-no">04</span>工作台导览</h3>
      <div class="tab-grid">
        <button v-for="t in tabs" :key="t.panel" type="button" class="tab-card" :class="{ current: t.panel === 'overview' }" @click="gotoPanel(t.panel)">
          <span class="tab-icon">{{ t.icon }}</span>
          <span class="tab-body">
            <span class="tab-name">{{ t.title }}</span>
            <span class="tab-desc">{{ t.desc }}</span>
          </span>
          <span class="tab-go">→</span>
        </button>
      </div>
    </section>

    <!-- 技术明细（默认折叠） -->
    <details class="ov-details">
      <summary>技术明细 · 意图路由与工具清单</summary>
      <div class="ov-details-body">
        <div class="ov-kv"><span>Web 主入口</span><code>POST /api/analyze/news → Analysis(news) → Scaffold</code></div>
        <div class="ov-kv"><span>意图 → 链</span><code>kline / event_impact：Analysis → Scaffold；report / news / general：Ingestion → Analysis → Scaffold</code></div>
        <div class="ov-kv"><span>Ingestion</span><code>extract_document_metadata · detect_document_type · parse_pdf_file</code></div>
        <div class="ov-kv"><span>Analysis</span><code>news：analyze_news_deep → render_analysis_markdown；kline：analyze_kline → generate_kline_analysis；event_impact：fetch_date_events ‖ fetch_kline_context → assess_event_impact → render_analysis_markdown</code></div>
        <div class="ov-kv"><span>Scaffold</span><code>audit_analysis_scaffold ‖ check_hallucination（独立降级）</code></div>
        <div class="ov-kv"><span>技术栈</span><code>FastAPI · Vue 3 CDN · DeepSeek Chat Completions（含 function calling）· 本地 JSON 真相源</code></div>
      </div>
    </details>

    <div class="ov-foot">
      <span>{{ stats.agents }} Agents · {{ stats.tools }} Tools · 唯一标的 科创50（000688.SH）</span>
      <span>研判为经验规则 + LLM 辅助，不构成投资建议</span>
    </div>
  </div>`,
};
