// FinRAG — overview.js | System overview panel (Vue)
import { apiGet } from './api.js';
import { store, refreshKBStatus } from './store.js';

const { ref, reactive, computed, onActivated } = Vue;

export const OverviewPanel = {
  setup() {
    const stats = reactive({ agents: 3, tools: 39, tests: 615, docs: '-', index: '-', model: '-' });
    const live = reactive({ docs: '-', index: '-', chroma: '-', meta: '-' });

    const sources = computed(() => store.kb.sources || {});
    const sourceKeys = computed(() => Object.keys(sources.value));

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
          const docCount = kb.doc_count ?? 0;
          stats.docs = docCount;
          stats.index = kb.kb_built ? 'Built' : 'Not built';
          live.docs = docCount + ' 篇';
          live.index = kb.kb_built ? '✅ 已构建' : '⏳ 未构建';
          live.chroma = kb.kb_built ? '✅ Active' : '⏳ Inactive';
          live.meta = (kb.meta_count ?? 0) + ' 条';
        }
        refreshKBStatus();
      } catch (e) {
        console.warn('Overview stats load failed:', e);
      }
    }

    onActivated(load);
    return { store, stats, live, sources, sourceKeys, load };
  },
  template: `
  <div class="panel active">
    <div class="panel-header">
      <h2>系统概览</h2>
      <p>FinRAG — 多 Agent 金融分析系统：AgentRouter 理解意图，编排 Ingestion / Analysis / Scoring 三个 Agent 协作，通过 Function Calling 自主调度数据获取、K线技术分析、新闻研判与知识校验 · 核心场景：重大新闻 → 科创50 影响研判（自研评判 + LLM 80% + 知识库佐证 20%，零命中弃权）· 混合检索与 L1-L4 规则护栏作为支撑能力，配合复盘闭环持续进化</p>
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
        <div class="agent-card" style="border-color:#7c3aed">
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
        <div class="agent-card" style="border-color:var(--danger)">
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
      <h3 class="ov-title">5-Phase Pipeline（Agent 执行流程）</h3>
      <div class="pipeline-vis">
        <div class="pv-step"><div class="pv-icon">📡</div><div class="pv-name">Fetch</div><div class="pv-desc">Function Calling 自动选择数据源获取数据</div></div>
        <div class="pv-arrow">→</div>
        <div class="pv-step"><div class="pv-icon">📚</div><div class="pv-name">Index</div><div class="pv-desc">BM25 + ChromaDB 双通道索引 + 文本预处理</div></div>
        <div class="pv-arrow">→</div>
        <div class="pv-step"><div class="pv-icon">🧠</div><div class="pv-name">Process</div><div class="pv-desc">AgentRouter 意图分类 → Agent 链执行分析</div></div>
        <div class="pv-arrow">→</div>
        <div class="pv-step"><div class="pv-icon">📝</div><div class="pv-name">Output</div><div class="pv-desc">SlotFiller 槽位填充（Agent 已有输出时跳过）</div></div>
        <div class="pv-arrow">→</div>
        <div class="pv-step"><div class="pv-icon">🛡️</div><div class="pv-name">Evolve</div><div class="pv-desc">ScoreCard 全链路评分 + L1-L4 防幻觉校验</div></div>
      </div>
    </div>

    <div class="ov-section">
      <h3 class="ov-title">知识支撑 · Hybrid Retrieval</h3>
      <div class="retrieval-chain">
        <div class="rc-node"><div class="rc-icon">🔤</div><div class="rc-name">BM25</div><div class="rc-detail">jieba 分词 · FTS5 增量索引<br>权重 0.5</div></div>
        <div class="rc-plus">+</div>
        <div class="rc-node"><div class="rc-icon">🧮</div><div class="rc-name">ChromaDB</div><div class="rc-detail">HNSW ANN 语义检索<br>1024-dim · 权重 0.5</div></div>
        <div class="rc-arrow">→</div>
        <div class="rc-node"><div class="rc-icon">🔀</div><div class="rc-name">RRF Fusion</div><div class="rc-detail">Reciprocal Rank Fusion<br>k=60 · MD5 去重</div></div>
        <div class="rc-arrow">→</div>
        <div class="rc-node"><div class="rc-icon">🎯</div><div class="rc-name">qwen3-rerank</div><div class="rc-detail">精排重排序<br>无 API 时降级 RRF</div></div>
        <div class="rc-arrow">→</div>
        <div class="rc-node"><div class="rc-icon">🏷️</div><div class="rc-name">Metadata Filter</div><div class="rc-detail">来源/日期/类型<br>QueryParser 自动提取</div></div>
      </div>
      <p style="font-size:10px;color:var(--text3);margin-top:8px">混合检索是 Agent 按需调用的工具能力之一，为研判提供知识库佐证（20% 权重，零命中弃权）——系统主体是多 Agent 协作，而非检索本身</p>
    </div>

    <div class="ov-section">
      <h3 class="ov-title">4-Layer Rule-Based Hallucination Guard</h3>
      <div class="guard-layers">
        <div class="gl-row"><div class="gl-bar-wrap"><div class="gl-bar" style="width:100%;background:var(--accent)"></div></div><div class="gl-info"><span class="gl-name">L1 来源锚定</span><span class="gl-weight">42%</span><span class="gl-desc">jieba 分词 → 逐句 token 重叠率 ≥ 30% 视为有来源支撑</span></div></div>
        <div class="gl-row"><div class="gl-bar-wrap"><div class="gl-bar" style="width:60%;background:var(--accent2)"></div></div><div class="gl-info"><span class="gl-name">L2 数值一致</span><span class="gl-weight">25%</span><span class="gl-desc">提取「数字+单位」对，交叉比对检索源，防止编造数据</span></div></div>
        <div class="gl-row"><div class="gl-bar-wrap"><div class="gl-bar" style="width:40%;background:var(--ok)"></div></div><div class="gl-info"><span class="gl-name">L3 引用完整</span><span class="gl-weight">17%</span><span class="gl-desc">[N] 标记存在且 N 对应有效来源，防止伪引用（深度分析接受文字引用）</span></div></div>
        <div class="gl-row"><div class="gl-bar-wrap"><div class="gl-bar" style="width:40%;background:var(--warn)"></div></div><div class="gl-info"><span class="gl-name">L4 结构规范</span><span class="gl-weight">17%</span><span class="gl-desc">检测摘要/要点/分析/风险等预期段落是否存在</span></div></div>
      </div>
      <p style="font-size:10px;color:var(--text3);margin-top:8px">L1-L4 确定性规则层（零 LLM、毫秒级）每层得分透明嵌入最终输出 · 深度语义评判由离线 RAGAS faithfulness 评估承担</p>
    </div>

    <div class="ov-section">
      <h3 class="ov-title">Knowledge Base <button class="btn btn-secondary btn-xs" style="margin-left:8px" @click="load">刷新</button></h3>
      <div>
        <div class="kb-live-grid">
          <div class="kbl-item"><span class="kbl-label">文档总数</span><strong>{{ live.docs }}</strong></div>
          <div class="kbl-item"><span class="kbl-label">索引状态</span><strong>{{ live.index }}</strong></div>
          <div class="kbl-item"><span class="kbl-label">ChromaDB</span><strong>{{ live.chroma }}</strong></div>
          <div class="kbl-item"><span class="kbl-label">元数据</span><strong>{{ live.meta }}</strong></div>
        </div>
        <div style="margin-top:10px;font-size:11px;color:var(--text3)">
          <template v-if="sourceKeys.length"><strong style="color:var(--text1)">来源分布：</strong> <template v-for="(k, i) in sourceKeys" :key="k">{{ k }}: {{ sources[k] }}<template v-if="i < sourceKeys.length - 1"> · </template></template></template>
          <span v-else style="color:var(--text3)">暂无文档来源</span>
        </div>
      </div>
    </div>

  </div>`,
};