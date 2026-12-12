// FinRAG — overview.js | System overview panel (Vue)
import { apiGet } from './api.js';
import { refreshKBStatus } from './store.js';

const { ref, reactive, onActivated } = Vue;

export const OverviewPanel = {
  setup() {
    const stats = reactive({ agents: 3, tools: 43, tests: 521, docs: '-', index: '-', model: '-' });

    async function load() {
      try {
        const [cfg, kb] = await Promise.all([
          apiGet('/api/config').catch(() => null),
          apiGet('/api/kb/status').catch(() => null),
        ]);
        if (cfg) {
          stats.model = (cfg.llm_model || '-').replace('qwen-', 'QW-');
          if (cfg.tool_count) stats.tools = cfg.tool_count;
          if (cfg.agent_count) stats.agents = cfg.agent_count;
        }
        if (kb) {
          stats.docs = kb.doc_count ?? 0;
          stats.index = kb.kb_built ? 'Built' : 'Not built';
        }
        refreshKBStatus();
      } catch (e) {
        console.warn('Overview stats load failed:', e);
      }
    }

    onActivated(load);
    return { stats, load };
  },
  template: `
  <div class="panel active">
    <div class="panel-header">
      <h2>系统概览</h2>
      <p>FinRAG — 金融研判 Agent：<strong>重大新闻 → 科创50（000688.SH）影响研判</strong>。AgentRouter 理解意图，编排 Ingestion / Analysis / Scoring 三个 Agent 协作，通过 Function Calling 自主调度数据获取、K线技术分析、新闻研判与知识校验。每次研判经规则护栏校验后建档复盘，历史研判回流为下一次判断的实证佐证</p>
    </div>

    <div class="overview-stats">
      <div class="stat-chip"><span class="stat-num">{{ stats.agents }}</span><span class="stat-label">Agents</span></div>
      <div class="stat-chip"><span class="stat-num">{{ stats.tools }}</span><span class="stat-label">Tools</span></div>
      <div class="stat-chip"><span class="stat-num">{{ stats.tests }}</span><span class="stat-label">Tests</span></div>
      <div class="stat-chip"><span class="stat-num">{{ stats.docs }}</span><span class="stat-label">KB Docs</span></div>
      <div class="stat-chip"><span class="stat-num">{{ stats.index }}</span><span class="stat-label">Index</span></div>
      <div class="stat-chip"><span class="stat-num">{{ stats.model }}</span><span class="stat-label">LLM</span></div>
    </div>

    <div class="ov-section">
      <h3 class="ov-title">核心研判通路 · 重大新闻 → 科创50</h3>
      <div class="pipeline-vis">
        <div class="pv-step"><div class="pv-icon">📰</div><div class="pv-name">新闻输入</div><div class="pv-desc">粘贴 / 抓取 · 多格式解析（PDF / 图片）</div></div>
        <div class="pv-arrow">→</div>
        <div class="pv-step"><div class="pv-icon">🚦</div><div class="pv-name">重大性门控</div><div class="pv-desc">自研中英双语规则 · 硬门槛 40 分<br>只做大节点，不硬凑数字</div></div>
        <div class="pv-arrow">→</div>
        <div class="pv-step"><div class="pv-icon">🧭</div><div class="pv-name">判断增强</div><div class="pv-desc">事件金融常识框架（维度/传导/陷阱）<br>+ 台账历史同类佐证（零编造）</div></div>
        <div class="pv-arrow">→</div>
        <div class="pv-step"><div class="pv-icon">🧠</div><div class="pv-name">LLM 研判</div><div class="pv-desc">方向 / 终局累计幅度区间 / 思考计划<br>/ 下一个重要节点</div></div>
        <div class="pv-arrow">→</div>
        <div class="pv-step"><div class="pv-icon">⚖️</div><div class="pv-name">规则融合</div><div class="pv-desc">自研规则 + 模型判断融合<br>非法幅度丢弃</div></div>
        <div class="pv-arrow">→</div>
        <div class="pv-step"><div class="pv-icon">🛡️</div><div class="pv-name">护栏校验</div><div class="pv-desc">L1-L4 确定性规则<br>零 LLM · 毫秒级</div></div>
      </div>
      <div class="pipe-caption">🚦 重大性是硬门槛：达标新闻才给指数幅度区间并建档复盘；小新闻只给方向与简析。<strong>幅度区间与裁决锚定终局结算窗</strong>（到终局日的累计方向 + 累计幅度），短期反应窗仅作过程观察、不计对错。每次判断后给<strong>下一个重要节点</strong>（相对窗口 + 事件 + 届时判据，不给绝对日期）。</div>
    </div>

    <div class="ov-section">
      <h3 class="ov-title">Agent-Tool 协作映射（系统核心）</h3>
      <div class="agent-row">
        <div class="agent-card">
          <div class="agent-icon">📥</div><div class="agent-name">Ingestion</div>
          <div class="agent-role">数据加载 + 预处理 + 多格式解析</div>
          <div class="agent-tools">
            <span class="tool-tag">extract_document_metadata</span><span class="tool-tag">detect_document_type</span>
            <span class="tool-tag">parse_pdf_file</span><span class="tool-tag">describe_image_file</span>
          </div>
        </div>
        <div class="agent-arrow">→</div>
        <div class="agent-card">
          <div class="agent-icon">🧠</div><div class="agent-name">Analysis</div>
          <div class="agent-role">统一分析引擎 (按 intent 路由)</div>
          <div class="agent-tools">
            <div class="intent-chain"><span class="ic-label">kline:</span> fetch_kline_report → analyze_kline → generate_kline_analysis</div>
            <div class="intent-chain"><span class="ic-label">event:</span> fetch_date_events → assess_event_impact → fetch_kline_context</div>
            <div class="intent-chain"><span class="ic-label">news:</span> analyze_news_deep (多维影响 + 关键信号 + 风险)</div>
            <div class="intent-chain"><span class="ic-label">deep_topic:</span> analyze_topic_deep (子话题聚类 + 综合研判)</div>
            <div class="intent-chain"><span class="ic-label">general:</span> extract_metrics → extract_entities → synthesize_report</div>
          </div>
        </div>
        <div class="agent-arrow">→</div>
        <div class="agent-card">
          <div class="agent-icon">🛡️</div><div class="agent-name">Scoring</div>
          <div class="agent-role">质量校验 + 幻觉防护</div>
          <div class="agent-tools"><span class="tool-tag">evaluate_pipeline_quality</span><span class="tool-tag">check_hallucination</span><span class="tool-tag">generate_score_report</span></div>
        </div>
      </div>
      <div class="routing-examples" style="margin-top:10px">
        <strong>🔀 意图路由示例</strong> — 用户只需输入问题，AgentRouter 自动决定执行路径<br>
        "茅台走势" → K线分析链 &nbsp;|&nbsp; "收购是利好还是利空" → 事件影响链 &nbsp;|&nbsp; "最新AI动态" → 完整分析链
      </div>
    </div>

    <div class="ov-section">
      <h3 class="ov-title">研判实证闭环 · 台账</h3>
      <div class="pipeline-vis">
        <div class="pv-step"><div class="pv-icon">📒</div><div class="pv-name">建档</div><div class="pv-desc">重大性达标才建 · 同一份资料去重<br>终局累计幅度 + 终局结算窗留证</div></div>
        <div class="pv-arrow">→</div>
        <div class="pv-step"><div class="pv-icon">⏳</div><div class="pv-name">到期</div><div class="pv-desc">终局窗按自然日截止<br>到期自动提醒待裁决</div></div>
        <div class="pv-arrow">→</div>
        <div class="pv-step"><div class="pv-icon">📈</div><div class="pv-name">行情验证</div><div class="pv-desc">科创50 指数主口径（个股仅辅助）<br>终局累计预期 vs 实际涨跌对照</div></div>
        <div class="pv-arrow">→</div>
        <div class="pv-step"><div class="pv-icon">👤</div><div class="pv-name">人工裁决</div><div class="pv-desc">判对 / 判错 / 无法判定<br>涨跌 ≠ 判断对错</div></div>
        <div class="pv-arrow">→</div>
        <div class="pv-step"><div class="pv-icon">🎯</div><div class="pv-name">命中率</div><div class="pv-desc">correct / (correct + wrong)<br>新旧口径分列，不混算</div></div>
      </div>
      <div class="loop-back">↺ 历史同类研判（当时预测 vs 指数实际走势 + 人工裁决）回流进新新闻的「判断增强」环节——样本越积越准，零编造，空样本诚实标「暂无」</div>
      <div class="pipe-caption">行情口径：用户每日 feed 优先 → mock 兜底，全程显式标注数据来源，不伪装实时行情；拿不到行情只给原因不填 0。<strong>幅度区间与裁决锚定终局结算窗；短期反应窗仅作过程观察</strong>——旧台账条目保留原短期窗口径，新旧分列统计、不迁移不改写。</div>
    </div>

  </div>`,
};