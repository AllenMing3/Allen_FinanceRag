// FinRAG — analyze.js | News analysis + topic research + learning history (Vue)
//
// 布局：输入控制台（双 Tab）→ 结论卡（方向/幅度/一句话/行动）→ 吸顶阅读条 →
//       编号分段手风琴（为什么 → 影响面 → 怎么做 → 风险）→ 技术明细折叠 → 追问 → 学习积累。
// 一次只展开一段，段头自带一句话摘要（收起也拿得到要点）；长文按需「展开全文」；
// 内部机制（思考计划/融合系数/校验警告/抽取统计）全部收进技术明细，不占正文。
import { api, apiGet } from './api.js';
import { store, toast, openChat, gotoPanel } from './store.js';
import { star50Magnitude } from './render.js';

const { ref, reactive, computed, watch, onMounted, onActivated, onUnmounted, nextTick } = Vue;

// 可信度/置信度展示已隐藏（2026-12 用户拍板，仅新闻解读 + 话题调研）：
// 重大新闻大概率不在知识库里 → KB 佐证 0 分 → 融合置信度结构性偏低，展示出来反而误导。
// 后端仍照常计算并写入台账（研判复盘页保留），知识库问答仍保留，此处只是不渲染。

const IMPACT_DIMS = [
  { key: 'industry', icon: '🏢', label: '行业' }, { key: 'company', icon: '🏭', label: '公司' },
  { key: 'tech', icon: '⚡', label: '技术' }, { key: 'market', icon: '📈', label: '市场' },
];

const TREND_LABELS = { improving: '回暖', deteriorating: '恶化', stable: '稳定', mixed: '分化' };

// 行情分档（2026-12-15）：结果页显式展示当前行情档 + 下跌警示不依赖节奏卡；
// trend_view 只在单边上涨且本条为利空/回调信号时非空
const REGIME_LABELS = { up: '📈 单边上涨', range: '〰️ 常规震荡', down: '📉 单边下跌' };
const TREND_VIEW_LABELS = { pullback: '↩️ 回调·二次启动', reversal: '⚠️ 趋势反转', uncertain: '❓ 证据不足' };

// 阶段提示用用户语言（定时推进的软进度，不宣称与后端实际步骤一一对应）；内部机制（检索/融合/护栏）不暴露
const NEWS_STEPS = ['正在读懂新闻，找出关键信息...', '正在核对背景与历史研判...', '正在形成影响研判...', '正在整理结论与验证窗口...'];
const TOPIC_STEPS = ['正在理解调研话题...', '正在搜集近期新闻...', '正在核对背景资料...', '正在汇总成调研报告...'];

// Hero 底色按结论着色（var() 无法拼 alpha，这里用真实 hex）
const VERDICT_HEX = { bullish: '#6bcb77', bearish: '#ff6b6b', neutral: '#8b8fa3', unknown: '#f59e0b' };

// ── 结果阅读组件 ──
// 编号分段：段头 = 编号 + 标题 + 一句话摘要 + 计数徽标，收起时也能扫到要点。
const AzSection = {
  props: { num: String, icon: String, title: String, summary: String, badge: String, open: Boolean, tone: String },
  emits: ['toggle'],
  template: `
  <section class="az-sec" :class="[open ? 'az-sec-open' : '', tone ? 'az-sec-' + tone : '']">
    <div class="az-sec-head" @click="$emit('toggle')">
      <span class="az-sec-num">{{ num }}</span>
      <span class="az-sec-title">{{ icon }} {{ title }}</span>
      <span class="az-sec-summary">{{ summary }}</span>
      <span v-if="badge" class="az-sec-badge">{{ badge }}</span>
      <span class="az-sec-caret">▾</span>
    </div>
    <div v-if="open" class="az-sec-body"><slot></slot></div>
  </section>`,
};

// 长文按需展开：默认夹到 lines 行，实测溢出才给按钮（短文不显示多余控件）。
const AzClamp = {
  props: { text: String, lines: { type: Number, default: 7 } },
  setup(props) {
    const open = ref(false);
    const long = ref(false);
    const el = ref(null);
    const measure = () => {
      if (!open.value && el.value) long.value = el.value.scrollHeight > el.value.clientHeight + 2;
    };
    onMounted(() => nextTick(measure));
    watch(() => props.text, () => { open.value = false; nextTick(measure); });
    return { open, long, el };
  },
  template: `
  <div class="az-clamp" :class="{ 'az-clamp-open': open }">
    <div ref="el" class="az-clamp-text" :style="{ '--az-lines': lines }">{{ text }}</div>
    <button v-if="long" class="az-clamp-more" @click="open = !open">{{ open ? '收起 ▴' : '展开全文 ▾' }}</button>
  </div>`,
};

export const AnalyzePanel = {
  setup() {
    // ── 输入控制台 ──
    const mode = ref('news');   // news | topic

    // ── 新闻解读 ──
    const newsText = ref('');
    const newsQuery = ref('');
    const newsRegion = ref('domestic');   // 新闻来源地域：domestic | international
    const newsLoading = ref(false);
    const newsStep = ref(NEWS_STEPS[0]);
    const newsResult = ref(null);
    const newsError = ref('');

    // ── 话题调研 ──
    const topicInput = ref('');
    const topicCount = ref(20);
    const topicLoading = ref(false);
    const topicStep = ref(TOPIC_STEPS[0]);
    const topicResult = ref(null);
    const topicError = ref('');

    // ── 学习历史 ──
    const history = reactive({ count: 0, items: [] });
    const historyError = ref('');

    let stepTimer = null;
    function startSteps(steps, stepRef, interval) {
      let idx = 0;
      stepRef.value = steps[0];
      if (stepTimer) clearInterval(stepTimer);
      stepTimer = setInterval(() => {
        idx = Math.min(idx + 1, steps.length - 1);
        stepRef.value = steps[idx];
      }, interval);
    }
    function stopSteps() { if (stepTimer) { clearInterval(stepTimer); stepTimer = null; } }

    function scrollToResult() {
      nextTick(() => {
        const el = document.getElementById('az-result-anchor');
        if (el) el.scrollIntoView({ behavior: 'smooth', block: 'start' });
      });
    }

    async function analyzeNews() {
      const text = newsText.value.trim();
      if (!text || newsLoading.value) return;
      newsLoading.value = true;
      newsResult.value = null;
      newsError.value = '';
      startSteps(NEWS_STEPS, newsStep, 4000);
      try {
        const d = await api('/api/analyze/news', { text, query: newsQuery.value.trim(), source_region: newsRegion.value });
        newsResult.value = d;
        openSec.value = 'why'; allOpen.value = false; techOpen.value = false;
        if (d.verdict_id) store.verdictReload++;   // 新建档立刻进台账，侧栏到期计数同步
        if (d.session_id) openChat(d.session_id);
        scrollToResult();
      } catch (e) {
        newsError.value = e.message;
        toast('分析失败: ' + e.message, 'error');
      }
      stopSteps();
      newsLoading.value = false;
    }

    async function analyzeTopic() {
      const topic = topicInput.value.trim();
      if (!topic || topicLoading.value) return;
      topicLoading.value = true;
      topicResult.value = null;
      topicError.value = '';
      startSteps(TOPIC_STEPS, topicStep, 5000);
      try {
        const d = await api('/api/analyze/topic', { topic, max_news: topicCount.value });
        topicResult.value = d;
        openSec.value = 'basis'; allOpen.value = false; techOpen.value = false;
        if (d.session_id) openChat(d.session_id);
        scrollToResult();
      } catch (e) {
        topicError.value = e.message;
        toast('调研失败: ' + e.message, 'error');
      }
      stopSteps();
      topicLoading.value = false;
    }

    async function loadHistory() {
      try {
        const d = await apiGet('/api/kb/history');
        history.count = d.count || 0;
        history.items = d.history || [];
        historyError.value = '';
      } catch (e) {
        historyError.value = e.message;
      }
    }

    watch(() => store.learningReload, loadHistory);
    onActivated(loadHistory);
    onUnmounted(stopSteps);

    // ── 展示助手 ──
    const sOf = (d) => (d && d.structured) || {};
    const magOf = (d) => star50Magnitude(d && d.star50_impact);
    const nextNodeOf = (d) => (d && d.next_node) || sOf(d).next_node;
    // 节点依据维度：原文明示（强）/ 类型惯例推演（弱）/ 在途事件链 / 系统兜底
    const NODE_DIM = {
      news_stated: ['新闻原文提到', 'var(--ok)'],
      type_norm: ['按事件类型惯例推演', 'var(--text3)'],
      ledger_chain: ['在途事件链', 'var(--text2)'],
      fallback: ['系统兜底', 'var(--text3)'],
    };
    const nodeDimMeta = (n) => {
      const key = (n && n.dimension) || (n && n.source === 'fallback' ? 'fallback' : 'type_norm');
      return NODE_DIM[key] || ['依据未标注', 'var(--text3)'];
    };
    const fmtRange = (r) => Array.isArray(r) ? `${r[0]}% ~ ${r[1]}%` : '缺失';
    // 历史同类佐证一行（台账实证）：预测幅度 vs 实际行情 + 人工裁决，mock 显式标注
    const histCase = (c) => {
      const pred = Array.isArray(c.predicted_pct) ? `[${c.predicted_pct[0]}, ${c.predicted_pct[1]}]%` : '未给幅度';
      const v = { bullish: '利好', bearish: '利空', neutral: '中性' }[c.verdict] || c.verdict || '';
      let act = '尚无行情验证';
      if (c.actual_pct != null) {
        const src = c.data_source === 'mock' ? '（模拟）' : '';
        act = `实际 ${c.actual_pct > 0 ? '+' : ''}${c.actual_pct}%${src}·${c.window_complete ? '窗口走完' : '未走完'}`;
      }
      const hv = { correct: '人判对', wrong: '人判错', inconclusive: '无法判定' }[c.human_verdict] || '未裁决';
      return `${c.created_at || ''} ${c.target_name || '无标的'} ${v}：预测 ${pred}；${act}；${hv}`;
    };
    const entName = (x) => typeof x === 'string' ? x : (x && x.name) || String(x);
    // 事件链：本事件与在途前情的关系（增强/削弱/覆盖/独立），前情从 active_events 注入列表查
    const CHAIN_LABEL = { reinforce: ['增强', 'var(--ok)'], weaken: ['削弱', 'var(--warn)'], override: ['覆盖', 'var(--danger)'], independent: ['独立', 'var(--text2)'] };
    const chainRelOf = (d) => sOf(d).chain_relation || null;
    const chainMeta = (r) => CHAIN_LABEL[r] || [r || '关联', 'var(--text2)'];
    const chainPrior = (d) => { const c = chainRelOf(d); return c ? (((d && d.active_events) || []).find(x => x.id === c.related_verdict_id) || null) : null; };
    const signalColor = (t) => t === 'positive' ? 'var(--ok)' : t === 'negative' ? 'var(--danger)' : 'var(--text2)';
    const signalArrow = (t) => t === 'positive' ? '▲' : t === 'negative' ? '▼' : '●';
    const sentColor = (s) => s === 'positive' ? 'var(--ok)' : s === 'negative' ? 'var(--danger)' : 'var(--text2)';
    const histType = (item) => (item.analysis_type || '').startsWith('news') ? '📰 新闻解读' : '🔍 话题调研';
    const histColor = (a) => (a || '').includes('利好') ? '#0d8a3e' : (a || '').includes('利空') ? '#d93025' : 'var(--text2)';
    const secs = (ms) => ((ms || 0) / 1000).toFixed(1);
    const heroStyle = (a) => {
      const hex = VERDICT_HEX[a] || VERDICT_HEX.neutral;
      return { background: `linear-gradient(135deg, ${hex}16, var(--surface) 58%)`, borderColor: hex + '3d' };
    };
    const hasAction = (d) => !!((nextNodeOf(d) && nextNodeOf(d).in_days) || d.verdict_id || d.verdict_skipped
      || (d.market_turnover || {}).data_source === 'user_feed');
    const dirColor = (dir) => dir === 'bullish' || dir === 'positive' ? 'var(--ok)'
      : dir === 'bearish' || dir === 'negative' ? 'var(--danger)' : 'var(--border-hover)';
    // ── 结果阅读：单开手风琴 + 全部展开 + 技术明细 ──
    const openSec = ref('why');
    const allOpen = ref(false);
    const techOpen = ref(false);
    const isOpen = (id) => allOpen.value || openSec.value === id;
    function toggleSec(id) {
      if (allOpen.value) { allOpen.value = false; openSec.value = id; return; }
      openSec.value = openSec.value === id ? '' : id;
    }
    function jumpSec(id) {
      allOpen.value = false;
      openSec.value = id;
      nextTick(() => {
        const el = document.getElementById('az-sec-' + id);
        if (el) el.scrollIntoView({ behavior: 'smooth', block: 'start' });
      });
    }
    function openTech() {
      techOpen.value = true;
      nextTick(() => {
        const el = document.getElementById('az-tech');
        if (el) el.scrollIntoView({ behavior: 'smooth', block: 'start' });
      });
    }
    const backToTop = () => {
      const el = document.getElementById('az-result-anchor');
      if (el) el.scrollIntoView({ behavior: 'smooth', block: 'start' });
    };

    // 一句话摘要：取首句（中英句读切分），超长截断；结论卡与段头共用
    const NUMS = ['①', '②', '③', '④', '⑤'];
    const firstSentence = (t, n = 78) => {
      if (!t) return '';
      const s = String(t).replace(/\s+/g, ' ').trim();
      const m = s.match(/^[^。；;！!？?]+[。；;！!？?]?/);
      const out = ((m && m[0]) || s).trim();
      return out.length > n ? out.slice(0, n) + '…' : out;
    };
    const impactSummary = (s) => {
      const im = s.impact || {};
      return IMPACT_DIMS.filter(d => im[d.key]).map(d => {
        const dir = (im[d.key] || {}).direction;
        const a = (dir === 'bullish' || dir === 'positive') ? '↑' : (dir === 'bearish' || dir === 'negative') ? '↓' : '→';
        return d.label + a;
      }).join(' · ');
    };
    const withNums = (list) => list.filter(x => x.has).map((x, i) => ({ ...x, num: NUMS[i] || '·' }));

    // 新闻解读四段：为什么 → 影响面 → 怎么做 → 风险（无内容的段不占位，编号自动顺移）
    const newsSections = computed(() => {
      const d = newsResult.value;
      if (!d) return [];
      const s = sOf(d);
      const sig = s.key_signals || [], risks = s.risks || [], watch = s.watch_next || [];
      const nn = nextNodeOf(d), ap = d.action_plan;
      return withNums([
        { id: 'why', icon: '🧭', title: '为什么这么判', tone: 'accent',
          summary: firstSentence(s.verdict_reasoning) || (s.verdict ? '已给出方向判定（本次无结构化依据）' : '本次未提供结构化依据'),
          badge: sig.length ? sig.length + ' 条原文信号' : '',
          has: !!(s.verdict || sig.length || (!magOf(d) && ((d.materiality || {}).reasons || []).length)) },
        { id: 'impact', icon: '📊', title: '影响面', tone: '',
          summary: impactSummary(s) || firstSentence((d.star50_impact || {}).transmission) || firstSentence(d.analysis),
          badge: s.impact ? '4 个维度' : '',
          has: !!(s.impact || d.analysis || (d.star50_impact || {}).transmission) },
        { id: 'action', icon: '⏱', title: '怎么做 · 跟踪节奏', tone: 'warn',
          summary: [(d.terminal_due_at || d.ferment_due_at) ? '终局到期 ' + (d.terminal_due_at || d.ferment_due_at) : '',
            (nn && nn.in_days) ? nn.in_days + ' 日后看节点' : '',
            ap ? (ap.stance === 'bullish' ? '利好节奏' : '利空节奏') : ''].filter(Boolean).join(' · ') || '终局窗与节点',
          badge: ap ? '关注 / 兑现 / 离场' : '',
          has: !!(ap || d.verdict_id || d.verdict_skipped || (nn && nn.in_days) || chainRelOf(d) || d.fermentation) },
        { id: 'risk', icon: '⚠️', title: '风险与观察', tone: 'danger',
          summary: firstSentence(risks[0]) || firstSentence(watch[0]) || '无额外风险提示',
          badge: (risks.length || watch.length) ? risks.length + ' 风险 · ' + watch.length + ' 关注' : '',
          has: !!(risks.length || watch.length) },
      ]);
    });

    // 话题调研四段：结论依据 → 子话题与玩家 → 研判参考 → 相关新闻
    const topicSections = computed(() => {
      const d = topicResult.value;
      if (!d) return [];
      const s = sOf(d);
      const subs = s.sub_topics || [], players = s.key_players || [], news = d.news || [];
      const contra = s.contrarian_signals || [], risks = s.risks || [];
      return withNums([
        { id: 'basis', icon: '🧭', title: '结论与依据', tone: 'accent',
          summary: firstSentence(s.verdict_reasoning) || firstSentence(d.analysis) || '方向判定',
          badge: '', has: !!(s.verdict || d.analysis) },
        { id: 'map', icon: '🧩', title: '子话题与关键玩家', tone: '',
          summary: subs.slice(0, 3).map(x => x.name).filter(Boolean).join(' · ') || '聚类与玩家清单',
          badge: (subs.length + players.length) ? subs.length + ' 子话题 · ' + players.length + ' 玩家' : '',
          has: !!(subs.length || players.length) },
        { id: 'view', icon: '💰', title: '研判参考', tone: 'warn',
          summary: firstSentence(s.investment_implication) || firstSentence(contra[0]) || '投资启示 / 逆向信号 / 风险',
          badge: (contra.length || risks.length) ? contra.length + ' 逆向 · ' + risks.length + ' 风险' : '',
          has: hasTopicSide(d) },
        { id: 'news', icon: '📰', title: '相关新闻', tone: '',
          summary: '本次调研引用的新闻清单', badge: news.length + ' 条', has: news.length > 0 },
      ]);
    });

    // 结论卡一句话：幅度依据优先，其次判定依据首句
    const heroLine = (d) => firstSentence((d.star50_impact || {}).basis, 110) || firstSentence(sOf(d).verdict_reasoning, 110);
    const regimeOf = (d) => { const r = d && d.market_regime; return (r === 'up' || r === 'range' || r === 'down') ? r : ''; };
    const tvOf = (d) => {
      const tv = sOf(d).trend_view;
      return (tv && (tv.stance === 'pullback' || tv.stance === 'reversal' || tv.stance === 'uncertain')) ? tv : null;
    };
    // 影响可信度的异常压成一行（明细在技术明细里，不在正文铺开）
    const heroFlags = (d) => {
      const st = d.assessment_stats || {}, out = [];
      if ((d.star50_impact || {}).degraded) out.push('幅度为规则侧估算（降级）');
      if (sOf(d).degraded) out.push('结构化解析降级');
      if (st.truncated) out.push('输出被截断');
      if (st.input_truncated) out.push('输入超 6000 字已截断');
      if ((st.validation_warnings || []).length) out.push(st.validation_warnings.length + ' 条输出校验警告');
      if (st.attempts > 1) out.push('重试 ' + (st.attempts - 1) + ' 次');
      return out;
    };
    const hasTopicSide = (d) => { const s = sOf(d); return !!(s.investment_implication || (s.contrarian_signals || []).length || (s.risks || []).length); };

    return {
      mode,
      newsText, newsQuery, newsRegion, newsLoading, newsStep, newsResult, newsError, analyzeNews,
      topicInput, topicCount, topicLoading, topicStep, topicResult, topicError, analyzeTopic,
      history, historyError, loadHistory,
      IMPACT_DIMS, TREND_LABELS, REGIME_LABELS, TREND_VIEW_LABELS,
      sOf, magOf, nextNodeOf, nodeDimMeta, fmtRange, histCase, entName, signalColor, signalArrow, sentColor,
      chainRelOf, chainMeta, chainPrior,
      histType, histColor, secs, gotoPanel, heroStyle, hasAction, dirColor, hasTopicSide,
      openSec, allOpen, techOpen, isOpen, toggleSec, jumpSec, openTech, backToTop,
      newsSections, topicSections, heroLine, heroFlags, regimeOf, tvOf,
    };
  },
  components: { AzSection, AzClamp },
  template: `
  <div class="panel active">
    <div class="panel-header">
      <h2>深度分析</h2>
      <p>粘贴新闻全文或输入话题：重大节点给科创50 影响温度（幅度区间）· 开卷追问 · 学习积累</p>
    </div>

    <!-- ══ 输入控制台 ══ -->
    <div class="az-console">
      <div class="az-tabs">
        <div class="az-tab" :class="{ active: mode === 'news' }" @click="mode = 'news'">
          📰 新闻解读<span class="az-tab-sub">全文 → 判断是否重大节点 → 利好利空 + 科创50 温度</span>
        </div>
        <div class="az-tab" :class="{ active: mode === 'topic' }" @click="mode = 'topic'">
          🔍 话题调研<span class="az-tab-sub">话题 → 自动抓新闻 → 综合研判</span>
        </div>
      </div>

      <div v-show="mode === 'news'" class="az-input-body">
        <textarea class="input" v-model="newsText" rows="6" placeholder="粘贴新闻全文..."></textarea>
        <div class="az-run-row">
          <input class="input" v-model="newsQuery" placeholder="补充说明（可选）：想重点看什么" />
          <select class="input" v-model="newsRegion" style="flex:none;width:120px" title="标记新闻来源，复盘时按国内/国际对比研判战绩">
            <option value="domestic">国内媒体</option>
            <option value="international">国际媒体</option>
          </select>
          <button class="btn btn-primary az-run-btn" :disabled="newsLoading || !newsText.trim()" @click="analyzeNews">🧠 开始分析</button>
        </div>
        <div class="az-hint">重大新闻给 <strong>科创50 终局累计幅度</strong>（到终局结算日的方向 + 区间）与下一个重要节点，自动建档跟踪；小新闻只给方向与简析。只看科创50 指数，不做个股映射</div>
        <loading-box :show="newsLoading" :text="newsStep"></loading-box>
        <div v-if="newsError" style="margin-top:8px"><span class="tag tag-fail">Error</span> {{ newsError }}</div>
      </div>

      <div v-show="mode === 'topic'" class="az-input-body">
        <div class="az-run-row" style="margin-top:0">
          <input class="input" v-model="topicInput" placeholder="话题：如 DeepSeek、半导体、国产算力..." @keydown.enter="analyzeTopic" />
          <select class="input" v-model.number="topicCount" style="flex:none;width:90px"><option :value="10">10 条新闻</option><option :value="20">20 条新闻</option><option :value="30">30 条新闻</option></select>
          <button class="btn btn-primary az-run-btn" :disabled="topicLoading || !topicInput.trim()" @click="analyzeTopic">🔍 开始调研</button>
        </div>
        <div class="az-hint">自动搜集近期新闻、核对背景资料，输出含<strong>子话题聚类 + 关键玩家 + 情绪趋势 + 投资启示</strong>的调研报告</div>
        <loading-box :show="topicLoading" :text="topicStep"></loading-box>
        <div v-if="topicError" style="margin-top:8px"><span class="tag tag-fail">Error</span> {{ topicError }}</div>
      </div>
    </div>

    <!-- ══ 新闻解读结果 ══ -->
    <div v-if="mode === 'news' && newsResult" id="az-result-anchor" class="az-result">

      <!-- 结论卡：方向 + 幅度 + 一句话 + 行动（第一屏只放这些） -->
      <div class="az-hero" :class="{ 'az-hero-single': !hasAction(newsResult) }" :style="heroStyle(newsResult.assessment)">
        <div class="az-hero-main">
          <div class="az-verdict-row">
            <verdict-badge :value="newsResult.assessment" :grade="sOf(newsResult).verdict_grade || ''"></verdict-badge>
            <span v-if="newsResult.materiality && newsResult.materiality.event_label" class="az-chip" style="color:var(--accent)">{{ newsResult.materiality.event_label }}</span>
            <span v-if="newsResult.materiality" class="az-chip" :style="{ color: newsResult.materiality.is_material ? 'var(--ok)' : 'var(--text3)' }">{{ newsResult.materiality.is_material ? '重大节点' : '非重大' }} {{ newsResult.materiality.score }}/{{ newsResult.materiality.threshold }}</span>
            <span v-if="regimeOf(newsResult)" class="az-chip" :style="{ color: regimeOf(newsResult) === 'down' ? 'var(--danger)' : regimeOf(newsResult) === 'up' ? 'var(--ok)' : 'var(--text3)' }" title="建档时行情分档（近20日涨跌±10%）；单边下跌建议仓位封顶 25%">{{ REGIME_LABELS[regimeOf(newsResult)] }}</span>
          </div>
      
          <template v-if="magOf(newsResult)">
            <div class="az-mag" :style="{ color: magOf(newsResult).color }">{{ magOf(newsResult).text }}</div>
            <div class="az-mag-sub">终局结算窗 · {{ newsResult.star50_impact.horizon_days || '?' }} {{ newsResult.star50_impact.horizon_type === 'calendar' ? '自然日' : '交易日' }}累计 · {{ newsResult.star50_impact.index_name || '科创50' }} <code>{{ newsResult.star50_impact.index_code || '' }}</code></div>
          </template>
          <div v-else class="az-minor-note">未达重大性门槛 → 只给方向与简析，不做指数幅度预测（小新闻不进复盘台账）</div>
      
          <div v-if="heroLine(newsResult)" class="az-hero-line">{{ heroLine(newsResult) }}</div>

          <div v-if="regimeOf(newsResult) === 'down'" class="az-regime-note az-regime-down">⚠️ 当前单边下跌行情：建议仓位封顶 25%，勿因单条利好重仓抄底</div>
          <div v-else-if="tvOf(newsResult)" class="az-regime-note">📈 单边上涨 · 趋势判别：{{ TREND_VIEW_LABELS[tvOf(newsResult).stance] || tvOf(newsResult).stance }}<template v-if="tvOf(newsResult).basis"> · {{ tvOf(newsResult).basis }}</template></div>
      
          <div v-if="heroFlags(newsResult).length" class="az-flags">
            <span>⚠️ {{ heroFlags(newsResult).join(' · ') }}</span>
            <button class="az-flags-btn" @click="openTech">看明细</button>
          </div>
        </div>
      
        <div v-if="hasAction(newsResult)" class="az-hero-side">
          <div class="az-action">
            <div class="az-action-title">🎯 跟踪与裁决</div>
            <div v-if="newsResult.verdict_id" class="az-action-due">
              终局到期 <strong>{{ newsResult.terminal_due_at || newsResult.ferment_due_at || '—' }}</strong>
              <span>{{ (newsResult.fermentation || {}).horizon_days || 90 }} 自然日累计结算</span>
            </div>
            <div v-if="newsResult.verdict_id && newsResult.verdict_due_at" class="az-side-note" style="margin-top:4px">👁 过程观察窗 {{ newsResult.verdict_due_at }}（只看市场是否即时定价，不计对错）</div>
            <div v-if="nextNodeOf(newsResult) && nextNodeOf(newsResult).in_days" class="az-action-node">⏭ {{ nextNodeOf(newsResult).in_days }} 日后：{{ nextNodeOf(newsResult).event || '待补充' }}</div>
            <div v-if="newsResult.verdict_reused" class="az-side-note" style="margin-top:4px">♻️ 同一份资料已建档：复用并刷新结论</div>
            <div v-if="newsResult.verdict_skipped" class="az-side-note" style="margin-top:4px">{{ newsResult.verdict_skipped }}</div>
            <button v-if="newsResult.verdict_id" class="btn btn-primary btn-xs az-action-btn" @click="gotoPanel('verdict')">去复盘裁决 →</button>
            <div v-if="(newsResult.market_turnover || {}).data_source === 'user_feed'" class="az-action-mkt"
                 :title="'近'+newsResult.market_turnover.lookback_days+'日均值 '+newsResult.market_turnover.avg_amount+'亿 · 用户每日feed'">
              💹 两市 {{ newsResult.market_turnover.latest_amount }}亿 · {{ newsResult.market_turnover.trend }} {{ newsResult.market_turnover.ratio_vs_avg_pct > 0 ? '+' : ''}}{{ newsResult.market_turnover.ratio_vs_avg_pct }}%
            </div>
          </div>
        </div>
      </div>
      
      <!-- 吸顶阅读条：结论常驻 + 编号导航，滚到哪里都知道自己在看什么 -->
      <div class="az-navbar">
        <verdict-badge class="az-nav-badge" :value="newsResult.assessment" :grade="sOf(newsResult).verdict_grade || ''"></verdict-badge>
        <span v-if="magOf(newsResult)" class="az-nav-mag" :style="{ color: magOf(newsResult).color }">{{ magOf(newsResult).text }}</span>
        <span v-if="newsResult.terminal_due_at || newsResult.ferment_due_at" class="az-nav-due">终局到期 {{ newsResult.terminal_due_at || newsResult.ferment_due_at }}</span>
        <span class="az-nav-secs">
          <button v-for="sec in newsSections" :key="sec.id" class="az-nav-sec" :class="{ active: isOpen(sec.id) }"
                  :title="sec.title + '：' + sec.summary" @click="jumpSec(sec.id)">{{ sec.num }}</button>
        </span>
        <button class="az-nav-all" @click="allOpen = !allOpen">{{ allOpen ? '收起全部' : '展开全部' }}</button>
        <button class="az-nav-top" title="回到结论" @click="backToTop">↑</button>
      </div>
      
      <div class="az-readpath">按编号顺序看：<strong>为什么 → 影响面 → 怎么做 → 风险</strong>。点段头展开，一次只看一段；段头那行字就是该段要点。</div>
      
      <!-- 编号分段（单开手风琴）：正文不再平铺，长文按需展开 -->
      <az-section v-for="sec in newsSections" :key="sec.id" :id="'az-sec-' + sec.id"
                  :num="sec.num" :icon="sec.icon" :title="sec.title" :summary="sec.summary"
                  :badge="sec.badge" :tone="sec.tone" :open="isOpen(sec.id)" @toggle="toggleSec(sec.id)">
      
        <template v-if="sec.id === 'why'">
          <div v-if="sOf(newsResult).degraded" class="az-warn" style="margin:0 0 10px">⚠️ 降级解析：仅展示真实解析出的字段，多维影响/严重度等结构化信息不完整</div>
          <div v-if="sOf(newsResult).verdict_reasoning" class="az-block">
            <div class="az-block-title">🧭 判定依据</div>
            <az-clamp class="az-reasoning" :text="sOf(newsResult).verdict_reasoning" :lines="7"></az-clamp>
          </div>
          <div v-else-if="sOf(newsResult).verdict" class="az-side-note" style="margin:0 0 12px">🧭 本次分析未提供结构化判定依据（降级路径）</div>
          <div v-if="(sOf(newsResult).key_signals || []).length" class="az-block">
            <div class="az-block-title">🔔 关键信号 · 原文依据</div>
            <div v-for="(sig, i) in sOf(newsResult).key_signals" :key="i" class="az-signal">
              <span style="flex-shrink:0;padding-top:3px"><severity-bar :level="sig.severity"></severity-bar></span>
              <div class="az-signal-text">
                {{ sig.signal || '' }}
                <div v-if="sig.evidence" class="az-signal-evidence">📎 原文依据：“{{ sig.evidence }}”</div>
              </div>
              <span class="az-signal-arrow" :style="{ color: signalColor(sig.type) }">{{ signalArrow(sig.type) }}</span>
            </div>
          </div>
          <div v-if="!magOf(newsResult) && ((newsResult.materiality || {}).reasons || []).length" class="az-block">
            <div class="az-block-title">🚦 为什么不算重大节点</div>
            <div v-for="(r, i) in newsResult.materiality.reasons" :key="i" class="az-watch-item">• {{ r }}</div>
          </div>
        </template>
      
        <template v-if="sec.id === 'impact'">
          <div v-if="sOf(newsResult).impact" class="az-block">
            <div class="az-block-title">📊 多维影响</div>
            <div class="az-impact-grid">
              <div v-for="dim in IMPACT_DIMS" :key="dim.key" class="az-impact-card" :style="{ borderTopColor: dirColor((sOf(newsResult).impact[dim.key] || {}).direction) }">
                <div class="az-impact-head"><span>{{ dim.icon }} {{ dim.label }}</span><direction-arrow :dir="(sOf(newsResult).impact[dim.key] || {}).direction || 'neutral'"></direction-arrow></div>
                <div class="az-impact-desc">{{ (sOf(newsResult).impact[dim.key] || {}).summary || '—' }}</div>
              </div>
            </div>
          </div>
          <div v-if="(newsResult.star50_impact || {}).transmission" class="az-block">
            <div class="az-block-title">🔀 传导路径</div>
            <az-clamp class="az-reasoning" :text="newsResult.star50_impact.transmission" :lines="5"></az-clamp>
          </div>
          <div v-if="newsResult.analysis" class="az-block">
            <div class="az-block-title">💡 综合分析</div>
            <az-clamp class="az-reasoning az-prose" :text="newsResult.analysis" :lines="9"></az-clamp>
          </div>
        </template>
      
        <template v-if="sec.id === 'action'">
          <div v-if="newsResult.action_plan" class="az-plan">
            <div class="az-plan-head">
              <span class="az-plan-title">🧭 操作节奏参考</span>
              <span class="az-plan-stance" :style="{ color: newsResult.action_plan.stance === 'bullish' ? 'var(--ok)' : 'var(--danger)' }">{{ newsResult.action_plan.stance === 'bullish' ? '利好节奏' : '利空节奏' }}</span>
            </div>
            <div class="az-plan-grid">
              <div class="az-plan-col">
                <div class="az-plan-col-title">👀 关注窗口</div>
                <div v-for="(t, i) in newsResult.action_plan.watch.items" :key="'w' + i" class="az-plan-item">{{ t }}</div>
              </div>
              <div class="az-plan-col">
                <div class="az-plan-col-title">🎯 兑现条件</div>
                <div v-for="(t, i) in newsResult.action_plan.realize.items" :key="'r' + i" class="az-plan-item">{{ t }}</div>
              </div>
              <div class="az-plan-col">
                <div class="az-plan-col-title">🚪 离场条件</div>
                <div v-for="(t, i) in newsResult.action_plan.exit.items" :key="'e' + i" class="az-plan-item">{{ t }}</div>
              </div>
            </div>
            <div class="az-plan-basis">
              <span v-for="(b, i) in newsResult.action_plan.basis" :key="'b' + i" class="az-chip">{{ b }}</span>
            </div>
            <div class="az-plan-bound">⚠️ {{ newsResult.action_plan.boundaries.join(' ') }}</div>
          </div>
      
          <div class="az-track-grid">
            <div v-if="nextNodeOf(newsResult) && nextNodeOf(newsResult).in_days" class="az-side-card" style="border-left:3px solid var(--accent)">
              <div class="az-side-title">⏭ 下一个重要节点
                <span class="az-chip" style="color:var(--accent)">{{ nextNodeOf(newsResult).in_days }} {{ nextNodeOf(newsResult).horizon_type === 'calendar' ? '自然日' : '交易日' }}后</span>
              </div>
              <div class="az-side-event">{{ nextNodeOf(newsResult).event || '待补充' }}</div>
              <div v-if="nextNodeOf(newsResult).criteria" class="az-side-sub">届时看：{{ nextNodeOf(newsResult).criteria }}</div>
              <div v-if="nextNodeOf(newsResult).basis" class="az-side-sub">依据：<span :style="{ color: nodeDimMeta(nextNodeOf(newsResult))[1] }">{{ nodeDimMeta(nextNodeOf(newsResult))[0] }}</span> · {{ nextNodeOf(newsResult).basis }}</div>
              <div class="az-side-note">相对窗口，非公告日历日期</div>
            </div>
      
            <div v-if="newsResult.verdict_id" class="az-side-card" style="border-left:3px solid var(--warn)">
              <div class="az-side-title">🏁 终局结算窗 · {{ (newsResult.fermentation || {}).horizon_days || 90 }} 自然日</div>
              <div class="az-side-sub">到期 {{ newsResult.terminal_due_at || newsResult.ferment_due_at || '' }} · 累计幅度区间与裁决都锚在这一天</div>
              <div v-if="(newsResult.fermentation || {}).criteria" class="az-side-sub">到期看：{{ newsResult.fermentation.criteria }}</div>
              <div v-else class="az-side-note">系统默认终局窗（模型未给判据），到期看累计影响是否真正兑现</div>
              <div v-if="(newsResult.fermentation || {}).basis" class="az-side-sub">为什么这么久：{{ newsResult.fermentation.basis }}</div>
              <div class="az-side-note" style="margin-top:6px">👁 过程观察窗 {{ (newsResult.verification || {}).horizon_days || 5 }} {{ (newsResult.verification || {}).horizon_type === 'calendar' ? '自然日' : '交易日' }} · 到期 {{ newsResult.verdict_due_at || '' }}（只看市场是否即时定价，不计对错）</div>
              <div v-if="!chainRelOf(newsResult) && (newsResult.active_events || []).length" class="az-side-note">已对照 {{ newsResult.active_events.length }} 条在途前情，未建立关联（判为独立）；若你看出两条是同一件事的进展，到复盘页点「🔗 关联前情」手动串起来</div>
            </div>
            <div v-else-if="newsResult.verdict_skipped" class="az-side-card">
              <div class="az-side-title" style="margin-bottom:2px">🎯 未进复盘台账</div>
              <div class="az-side-note" style="margin-top:0">{{ newsResult.verdict_skipped }}</div>
            </div>
      
            <div v-if="chainRelOf(newsResult)" class="az-side-card" style="border-left:3px solid var(--accent)">
              <div class="az-side-title">🔗 事件链
                <span class="az-chip" :style="{ color: chainMeta(chainRelOf(newsResult).relation)[1] }">{{ chainMeta(chainRelOf(newsResult).relation)[0] }}前事件</span>
              </div>
              <div v-if="chainPrior(newsResult)" class="az-side-event">前情：{{ chainPrior(newsResult).topic || chainPrior(newsResult).news_excerpt || chainRelOf(newsResult).related_verdict_id }}</div>
              <div v-else class="az-side-sub">前情建档 <code>{{ chainRelOf(newsResult).related_verdict_id }}</code></div>
              <div v-if="chainRelOf(newsResult).reason" class="az-side-sub">{{ chainRelOf(newsResult).reason }}</div>
              <div v-if="chainRelOf(newsResult).combined_view" class="az-side-sub" style="color:var(--text1)">合成看法：{{ chainRelOf(newsResult).combined_view }}</div>
              <div class="az-side-note">已串联进台账，复盘页可按链回看；覆盖不自动关闭前事件，由你裁决</div>
            </div>
          </div>
        </template>
      
        <template v-if="sec.id === 'risk'">
          <div class="az-track-grid">
            <div v-if="(sOf(newsResult).risks || []).length" class="az-side-card" style="border-left:3px solid var(--danger)">
              <div class="az-side-title" style="color:var(--danger)">⚠️ 风险提示</div>
              <div v-for="(r, i) in sOf(newsResult).risks" :key="i" class="az-watch-item">• {{ r }}</div>
            </div>
            <div v-if="(sOf(newsResult).watch_next || []).length" class="az-side-card">
              <div class="az-side-title">👁 后续关注</div>
              <div v-for="(w, i) in sOf(newsResult).watch_next" :key="i" class="az-watch-item">• {{ w }}</div>
            </div>
          </div>
        </template>
      </az-section>

      <!-- 技术明细：内部机制与运行信息统一收纳（默认收起，不占正文） -->
      <details id="az-tech" class="az-tech az-tech-all" :open="techOpen" @toggle="techOpen = $event.target.open">
        <summary>🔬 技术明细与运行信息 · 耗时 / 校验 / 思考计划 / 抽取 / 融合口径 / 历史佐证</summary>
        <div class="az-tech-body">
          <div v-if="newsResult.assessment_stats" class="az-meta-strip" style="margin:0 0 8px">
            <span>⏱ {{ secs(newsResult.assessment_stats.elapsed_ms) }}s</span>
            <span v-if="newsResult.assessment_stats.attempts > 1" style="color:var(--warn)">🔁 重试 {{ newsResult.assessment_stats.attempts - 1 }} 次</span>
            <span v-if="newsResult.assessment_stats.truncated" style="color:var(--danger)">⚠️ 输出被截断(max_tokens)</span>
            <span v-if="newsResult.assessment_stats.input_truncated" style="color:var(--warn)">✂️ 输入超6000字已截断</span>
          </div>
          <div v-if="((newsResult.assessment_stats || {}).validation_warnings || []).length" class="az-warn-box">
            🔍 输出校验警告 ({{ newsResult.assessment_stats.validation_warnings.length }})：
            <div v-for="(w, i) in newsResult.assessment_stats.validation_warnings" :key="i" style="margin-top:2px">• {{ w }}</div>
          </div>
          <div v-for="(w, i) in (newsResult.star50_impact || {}).warnings || []" :key="'sw' + i" class="az-warn" style="margin-top:0">🔍 {{ w }}</div>
    
          <div v-if="sOf(newsResult).reasoning_plan" class="az-tech-sec">
            <div class="az-tech-sec-title">🧠 思考计划</div>
            <div class="az-reasoning">{{ sOf(newsResult).reasoning_plan }}</div>
          </div>
    
          <div v-if="newsResult.doc_type || newsResult.entities || newsResult.metrics" class="az-tech-sec">
            <div class="az-tech-sec-title">🧾 抽取统计：文档类型 / 实体 / 财务指标</div>
            <div class="stats">
              <div v-if="newsResult.doc_type" class="stat">文档类型 <strong>{{ newsResult.doc_type }}</strong></div>
              <div v-if="((newsResult.entities || {}).companies || []).length" class="stat">公司 <strong>{{ newsResult.entities.companies.map(entName).join(', ') }}</strong></div>
              <div v-if="((newsResult.entities || {}).persons || []).length" class="stat">人物 <strong>{{ newsResult.entities.persons.slice(0, 3).map(entName).join(', ') }}</strong></div>
              <div v-if="((newsResult.entities || {}).ai_models || []).length" class="stat">AI模型 <strong>{{ newsResult.entities.ai_models.slice(0, 3).map(entName).join(', ') }}</strong></div>
              <div v-if="(newsResult.metrics || {}).revenue" class="stat">营收 <strong>{{ newsResult.metrics.revenue }}</strong></div>
              <div v-if="(newsResult.metrics || {}).net_profit" class="stat">净利润 <strong>{{ newsResult.metrics.net_profit }}</strong></div>
            </div>
          </div>
    
          <div v-if="newsResult.judgment_trace || (newsResult.star50_impact || {}).magnitude_basis" class="az-tech-sec">
            <div class="az-tech-sec-title">⚖️ 融合过程与幅度口径</div>
            <template v-if="(newsResult.judgment_trace || {}).magnitude">
              <div>规则基线 {{ fmtRange(newsResult.judgment_trace.magnitude.rule_range) }} → KB 校准 {{ fmtRange(newsResult.judgment_trace.magnitude.kb_range) }}；LLM 预期 {{ fmtRange(newsResult.judgment_trace.magnitude.llm_range) }} → 自研侧 {{ fmtRange(newsResult.judgment_trace.magnitude.self_range) }} → <strong>融合 {{ fmtRange(newsResult.judgment_trace.magnitude.fused_range) }}</strong></div>
              <div>系数：强度 {{ newsResult.judgment_trace.magnitude.intensity_factor ?? '—' }} · 影响面传导 {{ newsResult.judgment_trace.magnitude.transmission_factor ?? '—' }} · KB 佐证 {{ newsResult.judgment_trace.magnitude.kb_factor ?? '—' }}</div>
            </template>
            <div v-if="(newsResult.star50_impact || {}).magnitude_basis">⚖️ {{ newsResult.star50_impact.magnitude_basis }}</div>
            <template v-if="magOf(newsResult) && ((newsResult.materiality || {}).reasons || []).length">
              <div v-for="(r, i) in newsResult.materiality.reasons" :key="i">• {{ r }}</div>
            </template>
          </div>
    
          <div v-if="(newsResult.historical_cases || []).length" class="az-tech-sec">
            <div class="az-tech-sec-title">📚 历史同类研判佐证（台账实证，仅供参考校准）</div>
            <div v-for="(c, i) in newsResult.historical_cases" :key="i">• {{ histCase(c) }}</div>
          </div>
        </div>
      </details>
    </div>

    <!-- ══ 话题调研结果 ══ -->
    <div v-if="mode === 'topic' && topicResult" id="az-result-anchor" class="az-result">

      <div class="az-hero az-hero-single" :style="heroStyle(topicResult.assessment)">
        <div class="az-hero-main">
          <div class="az-verdict-row">
            <verdict-badge :value="topicResult.assessment" :grade="sOf(topicResult).verdict_grade || ''"></verdict-badge>
            <span class="az-chip">📰 {{ topicResult.news_count }} 条新闻</span>
            <span class="az-chip">情绪趋势 <direction-arrow :dir="sOf(topicResult).sentiment_trend || 'mixed'"></direction-arrow> {{ TREND_LABELS[sOf(topicResult).sentiment_trend || 'mixed'] || (sOf(topicResult).sentiment_trend || 'mixed') }}</span>
          </div>
          <div class="az-mag" style="font-size:22px">{{ topicResult.topic }}</div>
          <div v-if="heroLine(topicResult)" class="az-hero-line">{{ heroLine(topicResult) }}</div>
          <div v-if="heroFlags(topicResult).length" class="az-flags">
            <span>⚠️ {{ heroFlags(topicResult).join(' · ') }}</span>
            <button class="az-flags-btn" @click="openTech">看明细</button>
          </div>
        </div>
      </div>

      <div class="az-navbar">
        <verdict-badge class="az-nav-badge" :value="topicResult.assessment" :grade="sOf(topicResult).verdict_grade || ''"></verdict-badge>
        <span class="az-nav-due">📰 {{ topicResult.news_count }} 条新闻</span>
        <span class="az-nav-secs">
          <button v-for="sec in topicSections" :key="sec.id" class="az-nav-sec" :class="{ active: isOpen(sec.id) }"
                  :title="sec.title + '：' + sec.summary" @click="jumpSec(sec.id)">{{ sec.num }}</button>
        </span>
        <button class="az-nav-all" @click="allOpen = !allOpen">{{ allOpen ? '收起全部' : '展开全部' }}</button>
        <button class="az-nav-top" title="回到结论" @click="backToTop">↑</button>
      </div>

      <div class="az-readpath">按编号顺序看：<strong>结论依据 → 子话题与玩家 → 研判参考 → 相关新闻</strong>。点段头展开，一次只看一段。</div>

      <az-section v-for="sec in topicSections" :key="sec.id" :id="'az-sec-' + sec.id"
                  :num="sec.num" :icon="sec.icon" :title="sec.title" :summary="sec.summary"
                  :badge="sec.badge" :tone="sec.tone" :open="isOpen(sec.id)" @toggle="toggleSec(sec.id)">

        <template v-if="sec.id === 'basis'">
          <div v-if="sOf(topicResult).degraded" class="az-warn" style="margin:0 0 10px">⚠️ 降级解析：仅展示真实解析出的字段，多维影响/严重度等结构化信息不完整</div>
          <div v-if="sOf(topicResult).verdict_reasoning" class="az-block">
            <div class="az-block-title">🧭 判定依据</div>
            <az-clamp class="az-reasoning" :text="sOf(topicResult).verdict_reasoning" :lines="7"></az-clamp>
          </div>
          <div v-else-if="sOf(topicResult).verdict" class="az-side-note" style="margin:0 0 12px">🧭 本次分析未提供结构化判定依据（降级路径）</div>
          <provenance-note :prov="topicResult.provenance"></provenance-note>
          <div v-if="topicResult.analysis" class="az-block">
            <div class="az-block-title">💡 综合分析</div>
            <az-clamp class="az-reasoning az-prose" :text="topicResult.analysis" :lines="9"></az-clamp>
          </div>
        </template>

        <template v-if="sec.id === 'map'">
          <div v-if="(sOf(topicResult).sub_topics || []).length" class="az-block">
            <div class="az-block-title">🧩 子话题聚类</div>
            <div class="az-subtopics">
              <div v-for="(st, i) in sOf(topicResult).sub_topics" :key="i" class="az-subtopic" :style="{ borderLeftColor: sentColor(st.sentiment) }">
                <div class="az-subtopic-name">{{ st.name || '' }} <sentiment-pill :value="st.sentiment"></sentiment-pill></div>
                <div class="az-subtopic-desc">{{ st.summary || '' }}</div>
                <div v-if="st.evidence" class="az-subtopic-evidence">📎 {{ st.evidence }}</div>
              </div>
            </div>
          </div>
          <div v-if="(sOf(topicResult).key_players || []).length" class="az-block">
            <div class="az-block-title">👤 关键玩家</div>
            <div v-for="(p, i) in sOf(topicResult).key_players" :key="i" class="az-player">
              <span class="az-player-name">{{ p.name || '' }}</span>
              <span class="az-player-role">{{ p.role || '' }}</span>
              <span v-if="p.mentions" class="tag tag-info">{{ p.mentions }}次提及</span>
            </div>
          </div>
        </template>

        <template v-if="sec.id === 'view'">
          <div class="az-track-grid">
            <div v-if="sOf(topicResult).investment_implication" class="az-side-card" style="border-left:3px solid var(--accent2)">
              <div class="az-side-title" style="color:var(--accent2)">💰 投资启示</div>
              <div class="az-watch-item">{{ sOf(topicResult).investment_implication }}</div>
            </div>
            <div v-if="(sOf(topicResult).contrarian_signals || []).length" class="az-side-card" style="border-left:3px solid #f59e0b">
              <div class="az-side-title" style="color:#f59e0b">🔄 逆向信号</div>
              <div v-for="(c, i) in sOf(topicResult).contrarian_signals" :key="i" class="az-watch-item">• {{ c }}</div>
            </div>
            <div v-if="(sOf(topicResult).risks || []).length" class="az-side-card" style="border-left:3px solid var(--danger)">
              <div class="az-side-title" style="color:var(--danger)">⚠️ 风险提示</div>
              <div v-for="(r, i) in sOf(topicResult).risks" :key="i" class="az-watch-item">• {{ r }}</div>
            </div>
          </div>
        </template>

        <template v-if="sec.id === 'news'">
          <div v-for="(n, i) in topicResult.news" :key="i" class="news-item"><h4>{{ n.title }}</h4><div class="meta">{{ n.source }} · {{ n.publish_time }}</div></div>
        </template>
      </az-section>

      <details id="az-tech" class="az-tech az-tech-all" :open="techOpen" @toggle="techOpen = $event.target.open">
        <summary>🔬 技术明细与运行信息 · 耗时 / 重试 / 截断 / 输出校验</summary>
        <div class="az-tech-body">
          <div v-if="topicResult.assessment_stats" class="az-meta-strip" style="margin:0 0 8px">
            <span>⏱ {{ secs(topicResult.assessment_stats.elapsed_ms) }}s</span>
            <span v-if="topicResult.assessment_stats.attempts > 1" style="color:var(--warn)">🔁 重试 {{ topicResult.assessment_stats.attempts - 1 }} 次</span>
            <span v-if="topicResult.assessment_stats.truncated" style="color:var(--danger)">⚠️ 输出被截断(max_tokens)</span>
            <span v-if="topicResult.assessment_stats.input_truncated" style="color:var(--warn)">✂️ 输入超6000字已截断</span>
          </div>
          <div v-if="((topicResult.assessment_stats || {}).validation_warnings || []).length" class="az-warn-box">
            🔍 输出校验警告 ({{ topicResult.assessment_stats.validation_warnings.length }})：
            <div v-for="(w, i) in topicResult.assessment_stats.validation_warnings" :key="i" style="margin-top:2px">• {{ w }}</div>
          </div>
        </div>
      </details>
    </div>

    <div class="section-divider"><span class="sd-icon">💬</span><span class="sd-title">追问对话</span><span class="sd-desc">基于案件档案作答 · 回答带 [N] 引用 · L1-L4 防幻觉校验</span></div>
    <chat-panel></chat-panel>

    <collapse-section title="学习积累" icon="📚" desc="系统从分析中自动积累的知识" collapsible default-collapsed>
      <collapse-card cid="card-learning-history">
        <template #header><h3 style="margin:0"><span class="card-icon">📖</span> 学习历史</h3><button class="btn btn-secondary btn-xs" @click.stop="loadHistory">刷新</button></template>
        <div v-if="historyError" style="color:var(--danger);font-size:12px">加载失败: {{ historyError }}</div>
        <empty-state v-else-if="history.count === 0" icon="🧠" text="尚未积累学习记录" hint="历史存量记录（结论已不再自动写入知识库）" compact></empty-state>
        <template v-else>
          <div style="font-size:12px;color:var(--text2);margin-bottom:10px">已积累 <strong>{{ history.count }}</strong> 条分析结论</div>
          <div v-for="(item, i) in history.items" :key="i" class="history-item">
            <div class="history-header">
              <span class="history-topic">{{ histType(item) }}：{{ item.topic || '未知话题' }}</span>
              <span class="history-verdict" :style="{ color: histColor(item.assessment) }">{{ item.assessment || '' }}</span>
            </div>
            <div class="history-time">⏱️ {{ item.timestamp || '' }}</div>
          </div>
        </template>
      </collapse-card>
    </collapse-section>
  </div>`,
};