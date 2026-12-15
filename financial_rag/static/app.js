// FinRAG — app.js | Vue root: shell + navigation + panel orchestration
//
// 架构：全局 reactive store（store.js）+ KeepAlive 动态面板组件。
// 面板切换不再直改 DOM class，而是 store.panel 驱动 <component :is>；
// 各面板 onActivated 自行刷新，跨面板联动走 store（openChat / verdictReload 等）。
import { apiGet } from './modules/api.js';
import { store, refreshKBStatus, gotoPanel } from './modules/store.js';
import {
  CollapseCard, CollapseSection, EmptyState, LoadingBox, ProgressBar, ToastHost, ConfirmHost,
} from './modules/ui.js';
import {
  VerdictBadge, ConfidenceBadge, DirectionArrow, SeverityBar, SentimentPill, Star50Chip,
} from './modules/render.js';
import {
  GuardLayers, IssueList, ScoreExplain, ScoreSuggestions, CredibilityDetails, CredibilityCard,
  ProvenanceNote, GuardBadge, GuardBadgeLite, EvidenceSources, FollowupQuality,
} from './modules/quality.js';
import { OverviewPanel } from './modules/overview.js';
import { IngestSection } from './modules/ingest.js';
import { KbSection } from './modules/kb.js';
import { QueryPanel } from './modules/query.js';
import { AnalyzePanel } from './modules/analyze.js';
import { ChatPanel } from './modules/chat.js';
import { VerdictPanel } from './modules/verdict.js';
import { GraphPanel } from './modules/graph.js';
import { DataLayerPanel } from './modules/data_layer.js';
import { EvalPanel } from './modules/eval_panel.js';

const { createApp, computed, onMounted } = Vue;

// ── 数据管理面板 = 导入 + 索引管理两个 section 组合 ──
const DataPanel = {
  components: { IngestSection, KbSection },
  template: `
  <div class="panel active">
    <div class="panel-header">
      <h2>数据管理</h2>
      <p>导入文件到知识库 · 抓取新闻元数据 · 构建检索索引</p>
    </div>
    <ingest-section></ingest-section>
    <kb-section></kb-section>
  </div>`,
};

const PANELS = {
  overview: OverviewPanel,
  data: DataPanel,
  query: QueryPanel,
  analyze: AnalyzePanel,
  verdict: VerdictPanel,
  graph: GraphPanel,
  datalayer: DataLayerPanel,
  eval: EvalPanel,
};

// ── 侧栏导航：主研判通路在上，RAG / 支撑工具在下（分组 / 分隔线 / 计数与旧版一致）──
const NAV = [
  { group: '核心研判' },
  { panel: 'analyze', icon: '🧠', label: '深度分析', sub: '新闻研判 · 科创50 温度 · 追问' },
  { panel: 'verdict', icon: '🎯', label: '研判复盘', sub: 'Verify · Review · Hit Rate', count: () => store.verdictDue },
  { panel: 'graph', icon: '📈', label: '时间线', sub: '点位走势 · 目标带 · 里程碑' },
  { divider: true },
  { group: '查询与数据' },
  { panel: 'query', icon: '🔍', label: '智能查询', sub: '知识库问答 · 深度调研 · K线', count: () => store.queryCount },
  { panel: 'datalayer', icon: '🗄️', label: '数据层', sub: 'Storage · Flow · Health' },
  { divider: true },
  { group: '支撑工具' },
  { panel: 'data', icon: '📚', label: '数据管理', sub: 'Import · Build · Manage', count: () => store.kb.doc_count },
  { panel: 'eval', icon: '🩺', label: '质量评估', sub: '离线体检 · AI 预分析' },
  { panel: 'overview', icon: '🤖', label: '系统概览', sub: 'Architecture & Tech' },
];

const Root = {
  setup() {
    const currentPanel = computed(() => PANELS[store.panel] || OverviewPanel);

    // ── 顶栏 ──
    const kbDot = computed(() => (store.kb.kb_built ? 'dot-ok' : 'dot-off'));
    const kbText = computed(() => {
      const kbs = (store.config && store.config.kb_status) || {};
      if (kbs.state === 'failed') return '索引失败';
      return store.kb.kb_built ? `${store.kb.doc_count} 篇文档` : '未构建知识库';
    });
    const modelInfo = computed(() => {
      const c = store.config;
      return c ? `${c.llm_model} | ${c.embedding_model} | ${c.rerank_model}` : 'Loading...';
    });

    // ── 健康横幅（config.kb_status + init_errors；kb_build 错误已由 kb_status 覆盖，跳过避免重复）──
    const banners = computed(() => {
      const list = [];
      if (store.configError) {
        list.push({ cls: 'hb-error', icon: '🚨', msg: `配置加载失败：${store.configError}`, action: null });
      }
      const cfg = store.config;
      if (cfg) {
        const kbs = cfg.kb_status || {};
        if (kbs.state === 'failed') {
          list.push({ cls: 'hb-error', icon: '🚨', msg: `知识库索引构建失败：${kbs.reason || '未知原因'}`, action: 'data' });
        } else if (kbs.state === 'empty') {
          list.push({ cls: 'hb-warn', icon: '⚠️', msg: kbs.reason || '知识库为空，请先导入数据', action: 'data' });
        }
        for (const err of cfg.init_errors || []) {
          if (err.component === 'kb_build') continue;
          const critical = err.severity === 'critical';
          list.push({
            cls: critical ? 'hb-error' : 'hb-warn',
            icon: critical ? '🚨' : '⚠️',
            msg: `${err.component}: ${err.error}`,
            action: null,
          });
        }
      }
      return list;
    });

    // ── 初始化 ──
    onMounted(async () => {
      try {
        store.config = await apiGet('/api/config');
      } catch (e) {
        console.error('[Init] Config load failed:', e);
        store.configError = e.message;
      }
      refreshKBStatus();
      // 侧栏「已到期待裁决」计数：summary 为全量计算，limit=1 轻量拉取即可
      try {
        const v = await apiGet('/api/verdicts?status=all&limit=1');
        store.verdictDue = (v.summary && v.summary.due) || 0;
      } catch (e) { /* silent — 进入台账面板时会再刷 */ }
    });

    return { store, NAV, currentPanel, kbDot, kbText, modelInfo, banners, gotoPanel };
  },
  template: `
  <div class="topbar">
    <div class="logo">FinRAG <small>重大新闻 · 科创50 影响研判</small></div>
    <div class="kb-badge"><span class="dot" :class="kbDot"></span> <span>{{ kbText }}</span></div>
    <div class="kb-badge" style="background:rgba(255,217,61,.08)"><span style="font-size:13px">📰</span> <span>元数据: {{ store.kb.meta_count }}</span></div>
    <div class="mock-badge" :class="{ active: store.config && store.config.mock_mode }"><span class="mock-dot"></span> MOCK</div>
    <div class="spacer"></div>
    <div class="model-info">{{ modelInfo }}</div>
  </div>

  <div id="healthBanners" :class="{ active: banners.length }">
    <div v-for="(b, i) in banners" :key="i" class="health-banner" :class="b.cls">
      <span class="hb-icon">{{ b.icon }}</span>
      <span class="hb-msg">{{ b.msg }}</span>
      <button v-if="b.action" class="hb-action" @click="gotoPanel(b.action)">前往数据管理</button>
    </div>
  </div>

  <div class="app-shell">
    <div class="sidebar">
      <template v-for="(item, i) in NAV" :key="i">
        <div v-if="item.divider" class="nav-divider"></div>
        <div v-else-if="item.group" class="nav-group-label">{{ item.group }}</div>
        <div v-else class="nav-item" :class="{ active: store.panel === item.panel }" @click="gotoPanel(item.panel)">
          <span class="nav-icon">{{ item.icon }}</span>
          <span class="nav-label">{{ item.label }}<span class="nav-sub">{{ item.sub }}</span></span>
          <span v-if="item.count" class="nav-count">{{ item.count() }}</span>
        </div>
      </template>
      <div class="sidebar-footer">
        Multi-Agent Orchestration<br>
        Function Calling Tools<br>
        Hybrid Retrieval Support
      </div>
    </div>

    <div class="main-content">
      <keep-alive>
        <component :is="currentPanel" :key="store.panel"></component>
      </keep-alive>
    </div>
  </div>

  <toast-host></toast-host>
  <confirm-host></confirm-host>`,
};

// ── 全局注册共享组件（面板模板以 kebab-case 直接引用）──
const app = createApp(Root);
const GLOBAL_COMPONENTS = {
  'collapse-card': CollapseCard,
  'collapse-section': CollapseSection,
  'empty-state': EmptyState,
  'loading-box': LoadingBox,
  'progress-bar': ProgressBar,
  'toast-host': ToastHost,
  'confirm-host': ConfirmHost,
  'verdict-badge': VerdictBadge,
  'confidence-badge': ConfidenceBadge,
  'direction-arrow': DirectionArrow,
  'severity-bar': SeverityBar,
  'sentiment-pill': SentimentPill,
  'star50-chip': Star50Chip,
  'guard-layers': GuardLayers,
  'issue-list': IssueList,
  'score-explain': ScoreExplain,
  'score-suggestions': ScoreSuggestions,
  'credibility-details': CredibilityDetails,
  'credibility-card': CredibilityCard,
  'provenance-note': ProvenanceNote,
  'guard-badge': GuardBadge,
  'guard-badge-lite': GuardBadgeLite,
  'evidence-sources': EvidenceSources,
  'followup-quality': FollowupQuality,
  'chat-panel': ChatPanel,
};
for (const [name, comp] of Object.entries(GLOBAL_COMPONENTS)) app.component(name, comp);
app.mount('#app');

export { Root, DataPanel };