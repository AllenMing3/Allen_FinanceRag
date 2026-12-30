// FinRAG — analyze.js | News analysis + intercept observation (Vue)
//
// 布局：输入控制台（热门四条 + 新闻全文）→ 结论卡（方向/幅度/一句话/行动）→
//       看板（走势主图 + 事件次序 / 持仓位置推荐 / 同类事件胜率 三卡）→ 吸顶阅读条 →
//       编号分段手风琴（为什么 → 影响面 → 跟踪细节 → 风险）→ 技术明细折叠 → 拦截观察。
// 一次只展开一段，段头自带一句话摘要（收起也拿得到要点）；长文按需「展开全文」；
// 内部机制（思考计划/融合系数/校验警告/抽取统计）全部收进技术明细，不占正文。
import { api, apiGet } from './api.js';
import { store, toast, gotoPanel } from './store.js';
import { star50Magnitude, star50Decomposition, star50Sampling } from './render.js';
import { AzTrendChart } from './az_trend.js';

const { ref, reactive, computed, watch, onMounted, onActivated, onUnmounted, nextTick } = Vue;

// 可信度/置信度展示已隐藏（2026-12 用户拍板，仅新闻解读）：
// 重大新闻大概率不在知识库里 → KB 佐证 0 分 → 融合置信度结构性偏低，展示出来反而误导。
// 后端仍照常计算并写入台账（研判复盘页保留），知识库问答仍保留，此处只是不渲染。

const IMPACT_DIMS = [
  { key: 'industry', icon: '🏢', label: '行业' }, { key: 'company', icon: '🏭', label: '公司' },
  { key: 'tech', icon: '⚡', label: '技术' }, { key: 'market', icon: '📈', label: '市场' },
];

// 行情分档（2026-12-15）：结果页显式展示当前行情档 + 下跌警示不依赖节奏卡；
// trend_view 只在单边上涨且本条为利空/回调信号时非空
const REGIME_LABELS = { up: '📈 单边上涨', range: '〰️ 常规震荡', down: '📉 单边下跌' };
const TREND_VIEW_LABELS = { pullback: '↩️ 回调·二次启动', reversal: '⚠️ 趋势反转', uncertain: '❓ 证据不足' };
// 重大性影响面（2026-12 拆墙）：llm_primary 纯语义口径无规则分，用置信度 + 影响面传导档位展示
const MAT_SCOPE_LABELS = { sector: '影响板块整体', industry: '影响细分赛道', company: '影响单一公司', unknown: '影响面未知' };

// 信息时效与来源（2026-12 反提线木偶）：LLM 核验的事件时间线/新鲜度/来源层级/事实类型；
// 旧闻重炒/传闻/匿名信源会被后端自动折扣幅度与置信度（折扣已写进幅度依据）
const FRESHNESS_META = {
  new: ['🆕 新事件', 'var(--ok)'],
  update: ['🔁 事件新进展', 'var(--accent)'],
  recycled: ['♻️ 旧闻重炒 · 可能部分定价', 'var(--warn)'],
  rumor: ['⚠️ 传闻未证实', 'var(--danger)'],
};
const SOURCE_META = {
  primary: ['📄 一手来源', 'var(--ok)'],
  media: ['📰 媒体转述', 'var(--text2)'],
  anonymous: ['❓ 匿名/未具名信源', 'var(--warn)'],
};
const CLAIM_META = {
  fact: ['✅ 已发生事实', 'var(--text2)'],
  expectation: ['🗓 计划/预期', 'var(--text3)'],
  rumor: ['⚠️ 待证实传闻', 'var(--warn)'],
};
// 存货择时投放式对冲（2026-12 用户澄清语义）：把早已掌握的利好存货压在重大利空时放出对冲、
// 或市场长期低迷时放出托市 → 系统自动折扣幅度与置信度（不翻转方向）
const HEDGE_META = {
  none: ['🎯 常规披露', 'var(--text3)'],
  mild: ['⚖️ 疑似对冲式投放', 'var(--warn)'],
  strong: ['🚨 明显对冲式投放', 'var(--danger)'],
};
const HEDGE_TYPE_META = {
  none: '',
  counter_negative: '对冲利空',
  market_stimulus: '低迷托市',
  both: '对冲利空 + 低迷托市',
};

// 阶段提示用用户语言（定时推进的软进度，不宣称与后端实际步骤一一对应）；内部机制（检索/融合/护栏）不暴露
const NEWS_STEPS = ['正在读懂新闻，找出关键信息...', '正在核对历史同类研判与市场环境...', '正在形成影响研判...', '正在整理结论与验证窗口...'];
// 热门四条抓取阶段提示（多源并发采集 → 联网补充 → 两阶段 AI 分类 → 排序选槽）
const HOT_STEPS = [
  '正在抓取权威快讯（财联社 / 金十 / 华尔街见闻 / 新浪 7×24 / AI 垂媒）...',
  '正在联网补充当天权威报道并校验发布时间...',
  '正在让 AI 粗筛 AI/芯片/算力产业链候选并逐条判断方向与强度...',
  '正在按热度综合排序，选出国内/国际 × 利好/利空四条...',
];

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
    // ── 新闻解读 ──
    const newsText = ref('');
    const newsQuery = ref('');
    const newsRegion = ref('domestic');   // 新闻来源地域：domestic | international
    const newsLoading = ref(false);
    const newsStep = ref(NEWS_STEPS[0]);
    const newsResult = ref(null);
    const newsError = ref('');

    // AI/芯片热门四条：国内/国际 × 利好/利空 各 1 条，点卡片自动填入
    const hot = reactive({ loading: false, error: '', step: '', elapsed: 0, slots: [], gray: [], date: '', window: '' });
    const hotPickKey = ref('');
    // 新闻源接口只返回平台概要（非全文）：记录本次填入的概要，提示用户补全原文
    const hotFill = ref(null);   // { key, url, chars, source, label }
    // 输入仍是刚填入的概要（未明显补入全文）→ 显示警示；粘贴全文后提示自动消失
    const hotFillDraft = computed(() => {
      const f = hotFill.value;
      if (!f) return false;
      const cur = newsText.value.trim().length;
      return cur > 0 && cur <= f.chars + 30;
    });

    // ── 拦截观察（被重大性门槛拦下的信号留档 + 到期行情检验）──
    const history = reactive({ count: 0, items: [], summary: {} });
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
      if (hotFillDraft.value) {
        toast(`当前只是平台概要 ${text.length} 字，不是新闻全文；建议点「原文 ↗」补全后再分析`, 'warning');
      }
      newsLoading.value = true;
      newsResult.value = null;
      newsError.value = '';
      startSteps(NEWS_STEPS, newsStep, 4000);
      try {
        const d = await api('/api/analyze/news', { text, query: newsQuery.value.trim(), source_region: newsRegion.value });
        newsResult.value = d;
        openSec.value = 'why'; allOpen.value = false; techOpen.value = false;
        if (d.verdict_id) store.verdictReload++;   // 新建档立刻进台账，侧栏到期计数同步
        if (d.intercept_id) store.learningReload++;   // 被拦截即进观察簿，底部拦截观察同步
        loadMarket();   // 看板：走势主图 + 持仓位置推荐锚点
        scrollToResult();
      } catch (e) {
        newsError.value = e.message;
        toast('分析失败: ' + e.message, 'error');
      }
      stopSteps();
      newsLoading.value = false;
    }

    let hotStepTimer = null;
    let hotTickTimer = null;
    function stopHotTimers() {
      if (hotStepTimer) { clearInterval(hotStepTimer); hotStepTimer = null; }
      if (hotTickTimer) { clearInterval(hotTickTimer); hotTickTimer = null; }
    }

    async function loadHot() {
      if (hot.loading) return;
      hot.loading = true;
      hot.error = '';
      hot.elapsed = 0;
      const t0 = Date.now();
      const elapsedSecs = () => ((Date.now() - t0) / 1000).toFixed(1);
      let si = 0;
      hot.step = HOT_STEPS[0];
      stopHotTimers();
      hotStepTimer = setInterval(() => {
        si = Math.min(si + 1, HOT_STEPS.length - 1);
        hot.step = HOT_STEPS[si];
      }, 3500);
      hotTickTimer = setInterval(() => { hot.elapsed = elapsedSecs(); }, 200);
      try {
        const d = await apiGet('/api/analyze/hot-quad' + (hot.slots.length ? '?refresh=1' : ''));
        hot.slots = d.slots || [];
        hot.gray = d.gray || [];
        hot.date = d.date || '';
        hot.window = d.window || '';
        hotPickKey.value = '';
        const hit = hot.slots.filter((s) => s.item).length;
        const grayTip = hot.gray.length ? ` · 灰区待观察 ${hot.gray.length} 条（不占槽）` : '';
        if (hit) toast(`已抓到 AI/芯片 热门 ${hit}/4 条${grayTip}（耗时 ${elapsedSecs()}s），点卡片填入`, 'success');
        else toast(`今天暂未抓到 AI/芯片方向达标的四条${grayTip}（耗时 ${elapsedSecs()}s），可稍后重试或直接粘贴新闻`, 'warning');
      } catch (e) {
        hot.error = e.message;
        toast('抓取热门新闻失败: ' + e.message, 'error');
      } finally {
        stopHotTimers();
        hot.loading = false;
        hot.step = '';
      }
    }

    function pickHot(s) {
      const it = s.item;
      if (!it) return;
      hotPickKey.value = s.key;
      newsRegion.value = s.region;
      const title = (it.title || '').trim();
      const body = (it.content || '').trim();
      const text = title + (body && body !== title ? '\n\n' + body : '');
      newsText.value = text;
      hotFill.value = { key: s.key, url: it.url || '', chars: text.length, source: it.source || '', label: s.label || '' };
      toast(`已填入「${s.label}」标题+概要（${text.length} 字，非全文）；建议点「原文 ↗」补全全文再分析`, 'warning');
    }

    function clearNews() {
      newsText.value = '';
      hotPickKey.value = '';
      hotFill.value = null;
    }

    async function loadHistory() {
      try {
        const d = await apiGet('/api/analyze/intercepts');
        history.count = d.count || 0;
        history.items = d.items || [];
        history.summary = d.summary || {};
        historyError.value = '';
      } catch (e) {
        historyError.value = e.message;
      }
    }

    // ── 看板行情：走势主图 + 持仓位置推荐锚点（/api/market/index 最新收盘 + 交易日历）──
    const market = reactive({ loading: false, error: '', data: null });
    async function loadMarket() {
      if (market.loading) return;
      market.loading = true;
      market.error = '';
      try {
        market.data = await apiGet('/api/market/index?days=140');
      } catch (e) {
        market.error = e.message;
      }
      market.loading = false;
    }

    watch(() => store.learningReload, loadHistory);
    onActivated(() => { loadHistory(); if (newsResult.value) loadMarket(); });
    onMounted(() => { if (newsResult.value) loadMarket(); });
    onUnmounted(() => { stopSteps(); stopHotTimers(); });

    // ── 展示助手 ──
    const sOf = (d) => (d && d.structured) || {};
    const magOf = (d) => star50Magnitude(d && d.star50_impact);
    const decompOf = (d) => star50Decomposition(d && d.star50_impact);
    // 多次取样明细（2026-12 开诚布公：三次取样各自区间 + 中位数综合结果）
    const sampleOf = (d) => star50Sampling(d && d.star50_impact);
    const statsSampleOf = (d) => {
      const s = ((d.assessment_stats || {}).magnitude_sampling) || null;
      if (!s) return '';
      return `${s.n || 0} 个有效样本 · 额外调用 ${s.extra_calls || 0} 次 · ${(s.tokens || {}).total_tokens || 0} tokens`;
    };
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
    // 拦截观察：观测状态 → [标签, 颜色]；观测行文字；当时判定方向标签
    const IC_META = {
      suspected_miss: ['⚠️ 疑似误杀', 'var(--danger)'],
      cleared: ['✅ 拦截成立', 'var(--ok)'],
      observing: ['👁 观察中', 'var(--text2)'],
      no_data: ['— 行情缺席', 'var(--text3)'],
    };
    const icMeta = (o) => IC_META[(o || {}).status] || ['—', 'var(--text3)'];
    const dirLabel = (a) => a === 'bullish' ? '利好' : a === 'bearish' ? '利空' : a === 'neutral' ? '中性' : (a || '未判');
    const icObs = (it) => {
      const o = (it && it.observation) || {};
      if (!o.available) return '行情缺席：' + (o.reason || '真实行情 feed 未覆盖');
      const pct = (o.change_pct > 0 ? '+' : '') + o.change_pct + '%';
      const head = `科创50 ${o.base_date || '—'} → ${o.end_date || '—'} 累计 ${pct}`;
      if (o.status === 'suspected_miss') return `⚠️ 窗口走完（${o.window_days} 自然日内）${head}，|涨跌| ≥ ${o.big_move_pct}% → 疑似误杀，值得回看`;
      if (o.status === 'cleared') return `✅ 窗口走完，${head}，未达 ${o.big_move_pct}% 大波动 → 拦截成立`;
      const tail = o.early_warning ? ' · ⚠️ 已现大波动，到期确认是否误杀' : '';
      return `👁 观察中（还剩 ${o.days_left} 天 / ${o.window_days} 自然日）：${head}${tail}`;
    };
    const secs = (ms) => ((ms || 0) / 1000).toFixed(1);
    const heroStyle = (a) => {
      const hex = VERDICT_HEX[a] || VERDICT_HEX.neutral;
      return { background: `linear-gradient(135deg, ${hex}16, var(--surface) 58%)`, borderColor: hex + '3d' };
    };
    const hasAction = (d) => !!((nextNodeOf(d) && nextNodeOf(d).in_days) || d.verdict_id || d.verdict_skipped
      || (d.market_turnover || {}).data_source === 'user_feed'
      || ((d.index_volume || {}).data_source === 'user_feed' && d.index_volume.available)
      || ((d.volume_price || {}).data_source === 'user_feed' && d.volume_price.available));
    // 非重大信息（拦截侧修复 2026-12）：不参与结论卡片渲染，只展示拦截告知
    const isMinor = (d) => !!(d && d.materiality && d.materiality.is_material === false);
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
        { id: 'action', icon: '⏱', title: '怎么做 · 跟踪细节', tone: 'warn',
          summary: [(nn && nn.in_days) ? nn.in_days + ' 日后看节点' : '',
            (d.terminal_due_at || d.ferment_due_at) ? '终局到期 ' + (d.terminal_due_at || d.ferment_due_at) : '',
            chainRelOf(d) ? '事件链' : '',
            ap ? '节奏依据与边界' : ''].filter(Boolean).join(' · ') || '依据与口径细节（要点见上方看板）',
          badge: '',
          has: !!(ap || d.verdict_id || d.verdict_skipped || (nn && nn.in_days) || chainRelOf(d) || d.fermentation) },
        { id: 'risk', icon: '⚠️', title: '风险与观察', tone: 'danger',
          summary: firstSentence(risks[0]) || firstSentence(watch[0]) || '无额外风险提示',
          badge: (risks.length || watch.length) ? risks.length + ' 风险 · ' + watch.length + ' 关注' : '',
          has: !!(risks.length || watch.length) },
      ]);
    });

    // 结论卡一句话：幅度依据优先，其次判定依据首句
    const heroLine = (d) => firstSentence((d.star50_impact || {}).basis, 110) || firstSentence(sOf(d).verdict_reasoning, 110);
    const regimeOf = (d) => { const r = d && d.market_regime; return (r === 'up' || r === 'range' || r === 'down') ? r : ''; };
    // 长期低量环境（真实 feed 且 sustained_low）：交易价值偏低、持仓谨慎警示
    const sustainedLowOf = (d) => {
      const t = (d && d.market_turnover) || {};
      return (t.available === true && t.sustained_low === true && t.data_source !== 'mock') ? t : null;
    };
    const sustainedLowText = (d) => {
      const t = sustainedLowOf(d);
      if (!t) return '';
      const parts = [];
      if (typeof t.recent_avg_amount === 'number') parts.push(`近${t.sustained_days || '数'}交易日均额 ${Math.round(t.recent_avg_amount)} 亿元`);
      if (typeof t.sustained_ratio_pct === 'number') parts.push(`较此前基线 ${t.sustained_ratio_pct > 0 ? '+' : ''}${t.sustained_ratio_pct}%`);
      return parts.length ? `（${parts.join('，')}）` : '';
    };
    const tvOf = (d) => {
      const tv = sOf(d).trend_view;
      return (tv && (tv.stance === 'pullback' || tv.stance === 'reversal' || tv.stance === 'uncertain')) ? tv : null;
    };
    // 信息时效与来源：news_meta（旧输出/降级路径无此字段 → null，不渲染）
    const metaOf = (d) => { const m = sOf(d).news_meta; return (m && typeof m === 'object') ? m : null; };
    // 影响可信度的异常压成一行（明细在技术明细里，不在正文铺开）
    const heroFlags = (d) => {
      const st = d.assessment_stats || {}, out = [];
      if ((d.star50_impact || {}).degraded) out.push('幅度为规则侧估算（降级）');
      if (sOf(d).degraded) out.push('结构化解析降级');
      if (st.truncated) out.push('输出被截断');
      if (st.input_truncated) out.push('输入超 6000 字已截断');
      if ((st.validation_warnings || []).length) out.push(st.validation_warnings.length + ' 条输出校验警告');
      if (st.attempts > 1) out.push('重试 ' + (st.attempts - 1) + ' 次');
      if ((d.scaffold || {}).status === 'degraded') out.push('脚手架体检：存在降级项');
      return out;
    };

    // ── 看板三卡：事件次序 / 持仓位置推荐 / 同类事件胜率 ──
    const DAY_MS = 86400000;
    const pad2 = (n) => String(n).padStart(2, '0');
    const isoDay = (t) => { const d = new Date(t); return `${d.getUTCFullYear()}-${pad2(d.getUTCMonth() + 1)}-${pad2(d.getUTCDate())}`; };
    const isoToUTC = (s) => {
      const m = /^(\d{4})-(\d{2})-(\d{2})/.exec(String(s || ''));
      return m ? Date.UTC(+m[1], +m[2] - 1, +m[3]) : null;
    };
    // 需观察节点日期：自然日 → 今日 + n 天；交易日 → 行情返回的交易日历（未覆盖按工作日近似）
    const nextNodeDate = (d) => {
      const nn = nextNodeOf(d);
      if (!nn || !nn.in_days) return '';
      const n = Math.max(1, Math.round(Number(nn.in_days) || 0));
      const data = market.data || {};
      const today = data.today || isoDay(Date.now());
      const todayT = isoToUTC(today) ?? Date.now();
      if (nn.horizon_type === 'calendar') return isoDay(todayT + n * DAY_MS);
      const dates = ((data.calendar || {}).dates) || [];
      let i = dates.findIndex((x) => x >= today);
      if (i < 0) i = dates.length;
      return dates[i + n] || `约 ${isoDay(todayT + Math.round(n * 1.5) * DAY_MS)}（工作日近似）`;
    };
    const anchorRow = () => {
      const rows = (((market.data || {}).rows) || []).filter((x) => x && x.date && Number.isFinite(Number(x.close)));
      return rows.length ? rows[rows.length - 1] : null;
    };
    // 持仓位置推荐（2026-12 方案 A）：优先直读后端单点定标的 position_plan（ATR 止损 +
    // 风险预算 + 量能/K线修正）；仅旧历史结果无该字段时回退旧公式（强度×置信度，单边下跌封顶）
    const POS_FULL = 70;       // 全仓上限（%）——70% 仓位即用户口径的「全仓」
    const POS_DOWN_CAP = 25;   // 单边下跌行情封顶
    const POS_GRADE = { major: 1.0, moderate: 0.5, minor: 0.25 };
    const POS_CONF = { high: 1.0, medium: 0.7, low: 0.4 };
    const posTierOf = (n) => n >= 70 ? '全仓' : n >= 50 ? '重仓' : n >= 25 ? '中仓' : '轻仓试探';
    const GRADE_TEXT = { major: '重大', moderate: '温和', minor: '轻微' };
    const CONF_TEXT = { high: '高置信', medium: '中置信', low: '低置信' };
    const posRec = (d) => {
      const imp = (d && d.star50_impact) || {};
      const dir = imp.direction || (d && d.assessment) || '';
      const grade = String(sOf(d).verdict_grade || '').toLowerCase();
      const conf = String((d && d.confidence) || '').trim().toLowerCase();
      const gradeText = GRADE_TEXT[grade] || '强度未标（按中等保守折算）';
      const confText = CONF_TEXT[conf] || '置信未标（按中置信保守折算）';
      if (d && d.position_plan !== undefined) {
        const p = d.position_plan;
        if (!p) {
          if (dir !== 'bullish' && dir !== 'bearish') {
            return { ok: false, reason: '方向判为中性：不给进出场基准与仓位建议（无方向不硬给数字）' };
          }
          return { ok: false, reason: '本次无幅度区间：不给目标位与仓位建议（依据不足，不编数字）' };
        }
        if (p.ok !== true) return { ok: false, reason: p.reason || '行情缺失：暂不给价位与仓位' };
        const pos = Number(p.position_pct) || 0;
        const tgtPct = Number(p.target_pct) || 0;
        const mods = Array.isArray(p.modifiers) ? p.modifiers : [];
        return {
          ok: true, up: p.direction === 'bullish', side: p.side,
          anchorDate: String(p.anchor_date || ''), anchor: Number(p.anchor_price).toFixed(2),
          target: Number(p.target_price).toFixed(2),
          targetPct: (tgtPct > 0 ? '+' : '') + tgtPct.toFixed(2) + '%',
          pos, tier: p.tier || posTierOf(pos), down: !!p.down_regime_capped, cap: p.cap_pct,
          stop: p.stop_price != null ? Number(p.stop_price).toFixed(2) : '—',
          stopPct: p.stop_pct, stopBasis: p.stop_basis || 'fixed',
          baseCap: p.base_soft_cap, riskPos: p.risk_position_pct, riskBudget: p.risk_budget_pct,
          modText: mods.map((m) => m.label).filter(Boolean).join(' · '),
          chain: (p.chain_position && typeof p.chain_position === 'object') ? p.chain_position : null,
          degraded: !!p.degraded, degradedReason: p.degraded_reason || '',
          barPct: Math.min(100, Math.round((pos / POS_FULL) * 100)),
          gradeText, confText,
          mock: p.anchor_source === 'mock',
        };
      }
      const mag = Array.isArray(imp.magnitude_pct) && imp.magnitude_pct.length === 2
        ? imp.magnitude_pct.map((v) => Number(v)) : null;
      if (dir !== 'bullish' && dir !== 'bearish') {
        return { ok: false, reason: '方向判为中性：不给进出场基准与仓位建议（无方向不硬给数字）' };
      }
      if (!mag || !Number.isFinite(mag[0]) || !Number.isFinite(mag[1])) {
        return { ok: false, reason: '本次无幅度区间：不给目标位与仓位建议（依据不足，不编数字）' };
      }
      const row = anchorRow();
      if (!row) {
        return { ok: false, reason: market.error ? ('行情加载失败：' + market.error) : '行情缺失：取不到科创50最新收盘，暂不给价位与仓位' };
      }
      const anchor = Number(row.close);
      const far = Math.max(Math.abs(mag[0]), Math.abs(mag[1]));
      if (!(anchor > 0) || !(far > 0)) return { ok: false, reason: '锚点或幅度无效：不给价位与仓位建议' };
      const up = dir === 'bullish';
      const s = up ? 1 : -1;
      const target = Math.round(anchor * (1 + (s * far) / 100) * 100) / 100;
      const pct = Math.round(s * far * 100) / 100;
      const gf = POS_GRADE[grade] ?? 0.5;
      const cf = POS_CONF[conf] ?? 0.7;
      const down = regimeOf(d) === 'down';
      const cap = down ? POS_DOWN_CAP : POS_FULL;
      const pos = Math.max(10, Math.min(cap, Math.round((POS_FULL * gf * cf) / 5) * 5));
      return {
        ok: true, up, side: up ? 'buy' : 'sell',
        anchorDate: String(row.date), anchor: anchor.toFixed(2),
        target: target.toFixed(2), targetPct: (pct > 0 ? '+' : '') + pct.toFixed(2) + '%',
        pos, tier: posTierOf(pos), down, cap,
        stop: '—', stopPct: null, stopBasis: 'fixed',
        baseCap: null, riskPos: null, riskBudget: null, modText: '', chain: null,
        degraded: false, degradedReason: '',
        barPct: Math.min(100, Math.round((pos / POS_FULL) * 100)),
        gradeText, confText,
        mock: ((market.data || {}).source === 'mock'),
      };
    };
    // 同类事件胜率：读后端 base_rate（台账全量实证）；幅度中位只在当前口径里读（不跨口径混算）
    const CAL_LABEL = { terminal: '终局结算口径', reaction_v1: '旧短期反应口径' };
    const rateRec = (d) => {
      const br = d && d.base_rate;
      if (!br) return { ok: false, reason: '本次结果未带同类基率（后端未返回 base_rate）' };
      const et = br.event_type || ((d.materiality || {}).event_type) || '';
      if (!et || et === 'other' || !br.n_total) {
        return { ok: false, reason: `台账里暂无同类事件样本（事件类型：${(d.materiality || {}).event_label || et || '未识别'}）——不编胜率，等样本积累` };
      }
      const cal = d.caliber || 'terminal';
      const bc = ((br.by_caliber || {})[cal]) || {};
      return {
        ok: true,
        label: (d.materiality || {}).event_label || et,
        calLabel: CAL_LABEL[cal] || cal,
        hit: br.hit_rate == null ? null : Math.round(br.hit_rate * 100),
        reliable: !!br.reliable,
        nResolved: br.n_resolved || 0, nTotal: br.n_total || 0,
        minResolved: br.min_resolved || 3,
        medianPred: bc.median_pred_abs_pct ?? null,
        medianActual: bc.median_actual_abs_pct ?? null,
        nActual: bc.n_actual ?? br.n_actual ?? 0,
        nActualMock: bc.n_actual_mock ?? br.n_actual_mock ?? 0,
        cases: (d.historical_cases || []).slice(0, 3),
      };
    };
    const eventSteps = computed(() => {
      const d = newsResult.value;
      if (!d || isMinor(d)) return null;
      const nn = nextNodeOf(d), steps = [];
      const cr = chainRelOf(d);
      if (cr) {
        const p = chainPrior(d), cm = chainMeta(cr.relation);
        steps.push({
          cls: 'past', color: cm[1], date: (p && p.created_at) || '',
          title: '前情 · ' + ((p && (p.topic || p.news_excerpt)) || cr.related_verdict_id || '关联前情'),
          sub: cm[0] + '关系' + (cr.reason ? ' · ' + cr.reason : ''),
        });
      }
      const mag = magOf(d), gr = String(sOf(d).verdict_grade || '').toLowerCase();
      steps.push({
        cls: 'now', color: dirColor(d.assessment), date: (market.data || {}).today || '当前',
        title: '本事件 · ' + ((d.materiality || {}).event_label || '新闻解读'),
        sub: [dirLabel(d.assessment), GRADE_TEXT[gr] || '', mag ? mag.text : ''].filter(Boolean).join(' · '),
      });
      if (nn && nn.in_days) {
        steps.push({
          cls: 'node', color: 'var(--accent)', date: nextNodeDate(d),
          title: '⏭ 需观察节点 · 约 ' + nn.in_days + ' ' + (nn.horizon_type === 'calendar' ? '自然日' : '交易日') + '后',
          sub: [nn.event || '待补充', nn.criteria ? '届时看：' + nn.criteria : ''].filter(Boolean).join(' · '),
        });
      }
      if (d.verdict_id && d.verdict_due_at) {
        steps.push({
          cls: 'obs', color: 'var(--text2)', date: d.verdict_due_at,
          title: '👁 过程观察窗到期', sub: '只看市场是否即时定价，不计对错',
        });
      }
      if (d.verdict_id) {
        steps.push({
          cls: 'due', color: 'var(--warn)', date: d.terminal_due_at || d.ferment_due_at || '',
          title: '🏁 闭环节点 · 终局结算',
          sub: [(((d.fermentation || {}).horizon_days) || 30) + ' 自然日累计结算',
            ((d.fermentation || {}).criteria) ? '到期看：' + d.fermentation.criteria : ''].filter(Boolean).join(' · '),
        });
      } else {
        steps.push({
          cls: 'skip', color: 'var(--text3)', date: '',
          title: '未进复盘台账', sub: d.verdict_skipped || '未建档（不参与终局裁决）',
        });
      }
      return steps;
    });
    const board = computed(() => {
      const d = newsResult.value;
      if (!d || isMinor(d)) return null;
      return { trade: posRec(d), rate: rateRec(d) };
    });
    return {
      newsText, newsQuery, newsRegion, newsLoading, newsStep, newsResult, newsError, analyzeNews, clearNews,
      hot, hotPickKey, hotFill, hotFillDraft, loadHot, pickHot,
      history, historyError, loadHistory, market, board, eventSteps, nextNodeDate,
      IMPACT_DIMS, REGIME_LABELS, TREND_VIEW_LABELS, MAT_SCOPE_LABELS,
      FRESHNESS_META, SOURCE_META, CLAIM_META, HEDGE_META, HEDGE_TYPE_META, metaOf,
      sOf, magOf, decompOf, sampleOf, statsSampleOf, nextNodeOf, nodeDimMeta, fmtRange, histCase, entName, signalColor, signalArrow,
      chainRelOf, chainMeta, chainPrior,
      icMeta, icObs, dirLabel, secs, gotoPanel, heroStyle, hasAction, isMinor, dirColor,
      openSec, allOpen, techOpen, isOpen, toggleSec, jumpSec, openTech, backToTop,
      newsSections, heroLine, heroFlags, regimeOf, tvOf, sustainedLowOf, sustainedLowText,
    };
  },
  components: { AzSection, AzClamp, AzTrendChart },
  template: `
  <div class="panel active">
    <div class="panel-header">
      <h2>深度分析</h2>
      <p>粘贴新闻全文或一键抓取 AI·芯片热门四条：重大节点给科创50 影响温度（幅度区间）· 拦截观察</p>
    </div>

    <!-- ══ 输入控制台 ══ -->
    <div class="az-console">
      <div class="az-console-head">
        <span class="az-console-icon">📰</span>
        <div class="az-console-title">新闻解读<span class="az-console-sub">全文 → 判断是否重大节点 → 利好/利空 + 科创50 影响温度</span></div>
      </div>
      <div class="az-input-body">
        <div class="az-hot">
          <div class="az-hot-bar">
            <button class="btn az-hot-btn" type="button" :disabled="hot.loading" @click="loadHot">{{ hot.loading ? '⏳ 正在抓取 AI/芯片热闻…' : (hot.slots.length ? '🔄 重抓 AI·芯片热门四条' : '🔥 抓 AI·芯片热门四条') }}</button>
            <span v-if="hot.date" class="az-hot-meta">{{ hot.window }} · 国内/国际 × 利好/利空 各 1 条 · 点卡片自动填入下方 ↧</span>
            <span v-else class="az-hot-meta">一键抓当天 AI / 芯片 / 算力方向最热新闻：国内·利好 / 国内·利空 / 国际·利好 / 国际·利空，各挑 1 条，点卡片自动填入</span>
          </div>
          <div v-if="hot.loading" class="az-hot-status">
            <span class="spinner az-hot-spinner"></span>
            <div class="az-hot-status-txt">
              <span class="az-hot-status-stage">{{ hot.step }}</span>
              <span class="az-hot-status-sub">已等待 {{ hot.elapsed }}s · 多源并发抓取 + AI 筛选通常 15~30 秒，完成后自动展示四条<template v-if="hot.slots.length">（下方为上一次结果，刷新后替换）</template></span>
            </div>
          </div>
          <div class="az-hot-note">⚠️ 抓取接口只返回<b>标题 + 平台概要（通常几十字）</b>，不是新闻全文。点卡片填入后，请点「原文 ↗」看完整报道，把全文粘贴替换到下方再分析，结论才不易失真。</div>
          <div class="az-hot-note">⚖️ 信息源提示：默认抓取的新闻<b>偏国内媒体、报道口径偏乐观</b>，容易高估利好。鼓励你去找新闻——外媒报道、公司公告、不同立场来源——粘贴到下方交叉验证分析。</div>
          <div v-if="hot.error" class="az-hot-err"><span class="tag tag-fail">Error</span> {{ hot.error }}</div>
          <div v-if="hot.loading && !hot.slots.length" class="az-hot-grid az-hot-grid-skel" aria-hidden="true">
            <div v-for="n in 4" :key="'hsk' + n" class="az-hot-card az-hot-empty az-hot-skel">
              <span class="az-hot-skel-tag skeleton"></span>
              <span class="az-hot-skel-line skeleton"></span>
              <span class="az-hot-skel-line skeleton short"></span>
              <span class="az-hot-skel-foot skeleton"></span>
            </div>
          </div>
          <div v-if="hot.slots.length" class="az-hot-grid" :class="{ 'az-hot-refreshing': hot.loading }">
            <div v-for="s in hot.slots" :key="s.key" class="az-hot-card" :class="[s.item ? 'az-hot-' + s.sentiment : 'az-hot-empty', { on: hotPickKey === s.key }]" :role="s.item ? 'button' : null" :tabindex="s.item ? 0 : -1" :title="s.item ? (s.item.heat_why || '') : ''" @click="s.item && pickHot(s)" @keydown.enter.self="s.item && pickHot(s)">
              <span class="az-hot-tag"><i class="az-hot-dot" :class="s.sentiment"></i>{{ s.label }}<em v-if="s.item" class="az-hot-heat">🔥 {{ s.item.heat }}</em></span>
              <template v-if="s.item">
                <span class="az-hot-title">{{ s.item.title }}</span>
                <span v-if="(s.item.categories || []).length" class="az-hot-cats">
                  <span v-for="(c, ci) in s.item.categories" :key="'hc-' + ci" class="az-hot-cat">{{ c }}</span>
                </span>
                <span class="az-hot-foot">
                  <span class="az-hot-sub">{{ s.item.source }} · {{ (s.item.publish_time || '').slice(5, 16) }}<template v-if="s.item.sampling_votes"> · 取样 {{ s.item.sampling_votes }}</template></span>
                  <a v-if="s.item.url" class="az-hot-origin" :href="s.item.url" target="_blank" rel="noopener noreferrer" title="打开原报道看全文" @click.stop>原文 ↗</a>
                </span>
              </template>
              <span v-else class="az-hot-none">{{ s.reason }}</span>
            </div>
          </div>
          <div v-if="hot.gray.length" class="az-hot-gray">
            <div class="az-hot-gray-head">
              <strong>🟡 灰区待观察（{{ hot.gray.length }} 条）</strong>
              <span>方向不可判（neutral）或低置信（low）的 AI/芯片候选，按口径不占上方 4 槽（宁空槽不塞假判），仅供人工回看<template v-if="hot.gray.length > 3">；仅展示前 3 条</template></span>
            </div>
            <div v-for="(g, gi) in hot.gray.slice(0, 3)" :key="'gray-' + gi" class="az-hot-gray-item">
              <div class="az-hot-gray-row">
                <span class="az-hot-gray-why">{{ g.gray_reason }}</span>
                <span class="az-hot-gray-conf" :class="g.confidence">confidence: {{ g.confidence || '—' }}</span>
                <span class="az-hot-gray-meta">{{ g.region === 'domestic' ? '国内' : '国际' }} · {{ dirLabel(g.sentiment) }} · {{ g.source }} · {{ (g.publish_time || '').slice(5, 16) }}</span>
                <a v-if="g.url" class="az-hot-origin" :href="g.url" target="_blank" rel="noopener noreferrer">原文 ↗</a>
              </div>
              <div class="az-hot-gray-title">{{ g.title }}</div>
              <div v-if="(g.categories || []).length" class="az-hot-gray-terms">
                <span class="az-hot-term-label">分类</span>
                <span v-for="(c, ci) in g.categories" :key="'gc-' + ci" class="az-hot-term">{{ c }}</span>
              </div>
              <div v-if="g.terms && g.terms.length" class="az-hot-gray-terms">
                <span class="az-hot-term-label">terms</span>
                <span v-for="(t, ti) in g.terms" :key="ti" class="az-hot-term">{{ t }}</span>
              </div>
            </div>
          </div>
        </div>
        <textarea class="input az-news-input" v-model="newsText" rows="6" placeholder="粘贴新闻全文（比标题+概要准得多）；鼓励自己找新闻（外媒/公告/不同立场来源）直接粘进来，或点上方热门卡片自动填入标题+概要..." @keydown.ctrl.enter="analyzeNews" @keydown.meta.enter="analyzeNews"></textarea>
        <div class="az-input-meta">
          <span>{{ newsText.trim().length ? newsText.trim().length + ' 字 · Ctrl + Enter 快速分析' : '等待输入新闻全文' }}</span>
          <button v-if="newsText" type="button" class="az-input-clear" @click="clearNews">清空</button>
        </div>
        <div v-if="hotFillDraft" class="az-hot-fill-note">
          ⚠️ 当前填入的是平台概要（{{ hotFill.chars }} 字），<b>不是新闻全文</b>，直接分析容易失真。
          <a v-if="hotFill.url" class="az-hot-origin" :href="hotFill.url" target="_blank" rel="noopener noreferrer">打开原文 ↗</a>
          读完把正文粘贴替换到上方输入框，再点「开始分析」。
        </div>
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
    </div>

    <!-- ══ 新闻解读结果 ══ -->
    <div v-if="newsResult" id="az-result-anchor" class="az-result">

      <!-- 非重大信息（拦截侧）：不渲染正式结论卡；方向明确时给弱幅度参考；拦截原因保留 -->
      <div v-if="isMinor(newsResult)" class="az-hero az-hero-single" style="border-color:var(--border);background:var(--surface)">
        <div class="az-hero-main">
          <div class="az-verdict-row">
            <span class="az-chip" style="color:var(--text3)">非重大信息</span>
            <verdict-badge v-if="newsResult.reference_impact" class="az-ref-badge" :value="newsResult.reference_impact.direction" :grade="newsResult.reference_impact.grade || ''"></verdict-badge>
            <span v-if="newsResult.materiality.event_label" class="az-chip" style="color:var(--accent)">{{ newsResult.materiality.event_label }}</span>
            <span class="az-chip" style="color:var(--text3)"><template v-if="newsResult.materiality.score != null">影响力 {{ newsResult.materiality.score }}/{{ newsResult.materiality.threshold }}</template><template v-else>重大性置信 {{ newsResult.materiality.confidence || '—' }}<template v-if="newsResult.materiality.impact_scope"> · {{ MAT_SCOPE_LABELS[newsResult.materiality.impact_scope] || newsResult.materiality.impact_scope }}</template></template></span>
          </div>
          <template v-if="newsResult.reference_impact">
            <div class="az-ref-mag" :style="{ color: dirColor(newsResult.reference_impact.direction) }">弱幅度参考 {{ fmtRange(newsResult.reference_impact.magnitude_pct) }}<span class="az-chip" style="color:var(--text3);margin-left:10px;vertical-align:middle">非重大 · 不建档不入台账 · 仅供参考</span></div>
            <div class="az-mag-sub">规则侧轻量估算（强度×传导×grade×窗口系数 × 地域/低量/信号折扣），未做 LLM 融合、未叠市场项 g，非正式预测</div>
          </template>
          <div class="az-minor-note"><template v-if="newsResult.reference_impact">影响力未达重大门槛 → 不进入正式结论卡与建档（小新闻不进复盘台账，不消耗研判与复盘统计），上方仅为方向性弱参考；已记入底部「拦截观察」，到期用科创50真实行情检验是否误杀</template><template v-else>影响力未达重大门槛 → 不参与结论卡片与幅度预测（小新闻不进复盘台账，不消耗研判与复盘统计）；已记入底部「拦截观察」，到期用科创50真实行情检验是否误杀</template></div>
          <div v-if="((newsResult.materiality || {}).reasons || []).length" class="az-block" style="margin-bottom:0">
            <div class="az-block-title">🚦 拦截原因</div>
            <div v-for="(r, i) in newsResult.materiality.reasons" :key="i" class="az-watch-item">• {{ r }}</div>
          </div>
        </div>
      </div>
      <template v-else>
      <!-- 结论卡：方向 + 幅度 + 一句话 + 行动（第一屏只放这些） -->
      <div class="az-hero" :class="{ 'az-hero-single': !hasAction(newsResult) }" :style="heroStyle(newsResult.assessment)">
        <div class="az-hero-main">
          <div class="az-verdict-row">
            <verdict-badge :value="newsResult.assessment" :grade="sOf(newsResult).verdict_grade || ''"></verdict-badge>
            <span v-if="newsResult.materiality && newsResult.materiality.event_label" class="az-chip" style="color:var(--accent)">{{ newsResult.materiality.event_label }}</span>
            <span v-if="newsResult.materiality" class="az-chip" :style="{ color: newsResult.materiality.is_material ? 'var(--ok)' : 'var(--text3)' }">{{ newsResult.materiality.is_material ? '重大节点' : '非重大' }}<template v-if="newsResult.materiality.score != null"> {{ newsResult.materiality.score }}/{{ newsResult.materiality.threshold }}</template><template v-else> · 置信 {{ newsResult.materiality.confidence || '—' }}<template v-if="newsResult.materiality.impact_scope"> · {{ MAT_SCOPE_LABELS[newsResult.materiality.impact_scope] || newsResult.materiality.impact_scope }}</template></template></span>
            <span v-if="regimeOf(newsResult)" class="az-chip" :style="{ color: regimeOf(newsResult) === 'down' ? 'var(--danger)' : regimeOf(newsResult) === 'up' ? 'var(--ok)' : 'var(--text3)' }" title="建档时行情分档（近20日涨跌±10%）；单边下跌建议仓位封顶 25%">{{ REGIME_LABELS[regimeOf(newsResult)] }}</span>
          </div>
          <div v-if="metaOf(newsResult)" class="az-meta-strip" style="margin:0 0 10px">
            <span v-if="FRESHNESS_META[metaOf(newsResult).freshness]" class="az-chip" :style="{ color: FRESHNESS_META[metaOf(newsResult).freshness][1], borderColor: FRESHNESS_META[metaOf(newsResult).freshness][1] }" title="信息新鲜度：旧闻重炒/传闻会被系统自动折扣幅度与置信度">{{ FRESHNESS_META[metaOf(newsResult).freshness][0] }}</span>
            <span v-if="SOURCE_META[metaOf(newsResult).source_grade]" class="az-chip" :style="{ color: SOURCE_META[metaOf(newsResult).source_grade][1] }" title="消息来源层级：匿名信源会被系统自动折扣幅度与置信度">{{ SOURCE_META[metaOf(newsResult).source_grade][0] }}</span>
            <span v-if="CLAIM_META[metaOf(newsResult).claim_type]" class="az-chip" :style="{ color: CLAIM_META[metaOf(newsResult).claim_type][1] }" title="事实类型：已发生事实/计划预期/待证实传闻">{{ CLAIM_META[metaOf(newsResult).claim_type][0] }}</span>
            <span v-if="metaOf(newsResult).hedge_level && metaOf(newsResult).hedge_level !== 'none' && HEDGE_META[metaOf(newsResult).hedge_level]" class="az-chip" :style="{ color: HEDGE_META[metaOf(newsResult).hedge_level][1], borderColor: HEDGE_META[metaOf(newsResult).hedge_level][1] }" title="存货择时投放式对冲：媒体/公司把早掌握的利好存货压在重大利空时放出对冲、或市场长期低迷时放出托市，会被系统自动折扣幅度与置信度（不翻转方向）">{{ HEDGE_META[metaOf(newsResult).hedge_level][0] }}</span>
            <span v-if="metaOf(newsResult).event_time" class="az-chip" style="color:var(--text2)" title="原文时间线索（逐字摘录）；窗口从事件发生日起锚">🕰 {{ metaOf(newsResult).event_time }}<template v-if="metaOf(newsResult).event_age_days != null"> · 约 {{ metaOf(newsResult).event_age_days }} 天前</template></span>
            <span v-else-if="metaOf(newsResult).event_age_days != null" class="az-chip" style="color:var(--text2)" title="窗口从事件发生日起锚">🕰 事件约 {{ metaOf(newsResult).event_age_days }} 天前</span>
          </div>
      
          <template v-if="magOf(newsResult)">
            <div class="az-mag" :style="{ color: magOf(newsResult).color }">{{ magOf(newsResult).text }}</div>
            <div class="az-mag-sub">终局结算窗 · {{ newsResult.star50_impact.horizon_days || '?' }} {{ newsResult.star50_impact.horizon_type === 'calendar' ? '自然日' : '交易日' }}累计 · {{ newsResult.star50_impact.index_name || '科创50' }} <code>{{ newsResult.star50_impact.index_code || '' }}</code></div>
            <div v-if="decompOf(newsResult)" class="az-mag-sub">🧩 幅度分解：事件项 α {{ decompOf(newsResult).eventText }} ＋ 市场项 g {{ decompOf(newsResult).marketText }}（{{ decompOf(newsResult).regimeText }}<template v-if="decompOf(newsResult).changeText"> · 近20日 {{ decompOf(newsResult).changeText }}</template>）</div>
            <div v-if="sampleOf(newsResult)" class="az-mag-sub" :style="sampleOf(newsResult).high ? { color: 'var(--warn)' } : null">🧪 {{ sampleOf(newsResult).head }}：{{ sampleOf(newsResult).samplesText }} → 综合取中位数 {{ sampleOf(newsResult).medianText }}（分歧度 {{ sampleOf(newsResult).spreadText }}<template v-if="sampleOf(newsResult).high"> · 分歧大 → 区间远端放宽</template>）</div>
          </template>
          <div v-else class="az-minor-note">未达重大性门槛 → 只给方向与简析，不做指数幅度预测（小新闻不进复盘台账）</div>
      
          <div v-if="heroLine(newsResult)" class="az-hero-line">{{ heroLine(newsResult) }}</div>

          <div v-if="regimeOf(newsResult) === 'down'" class="az-regime-note az-regime-down">⚠️ 当前单边下跌行情：建议仓位封顶 25%，勿因单条利好重仓抄底</div>
          <div v-else-if="tvOf(newsResult)" class="az-regime-note">📈 单边上涨 · 趋势判别：{{ TREND_VIEW_LABELS[tvOf(newsResult).stance] || tvOf(newsResult).stance }}<template v-if="tvOf(newsResult).basis"> · {{ tvOf(newsResult).basis }}</template></div>
          <div v-if="sustainedLowOf(newsResult)" class="az-regime-note az-regime-lowvol">⚠️ 长期低量环境{{ sustainedLowText(newsResult) }}：交易价值偏低，持仓保持谨慎，勿追高重仓</div>
      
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
              <span>{{ (newsResult.fermentation || {}).horizon_days || 30 }} 自然日累计结算</span>
            </div>
            <div v-if="newsResult.verdict_id && newsResult.verdict_due_at" class="az-side-note" style="margin-top:4px">👁 过程观察窗 {{ newsResult.verdict_due_at }}（只看市场是否即时定价，不计对错）</div>
            <div v-if="nextNodeOf(newsResult) && nextNodeOf(newsResult).in_days" class="az-action-node">⏭ {{ nextNodeOf(newsResult).in_days }} 日后：{{ nextNodeOf(newsResult).event || '待补充' }}</div>
            <div v-if="newsResult.verdict_reused" class="az-side-note" style="margin-top:4px">♻️ 同一份资料已建档：复用并刷新结论</div>
            <div v-if="newsResult.verdict_skipped" class="az-side-note" style="margin-top:4px">{{ newsResult.verdict_skipped }}</div>
            <button v-if="newsResult.verdict_id" class="btn btn-primary btn-xs az-action-btn" @click="gotoPanel('verdict')">去复盘裁决 →</button>
            <div v-if="(newsResult.market_turnover || {}).data_source === 'user_feed' || ((newsResult.index_volume || {}).data_source === 'user_feed' && newsResult.index_volume.available) || ((newsResult.volume_price || {}).data_source === 'user_feed' && newsResult.volume_price.available)" class="az-action-mkt">
              <div v-if="(newsResult.market_turnover || {}).data_source === 'user_feed'"
                   :title="'近'+newsResult.market_turnover.lookback_days+'日均值 '+newsResult.market_turnover.avg_amount+'亿 · 用户每日feed'">
                💹 两市 {{ newsResult.market_turnover.latest_amount }}亿 · {{ newsResult.market_turnover.trend }} {{ newsResult.market_turnover.ratio_vs_avg_pct > 0 ? '+' : ''}}{{ newsResult.market_turnover.ratio_vs_avg_pct }}%<template v-if="sustainedLowOf(newsResult)"> · 长期低量</template>
              </div>
              <div v-if="(newsResult.index_volume || {}).data_source === 'user_feed' && newsResult.index_volume.available"
                   :title="'最新成交量 '+newsResult.index_volume.latest_volume+'（'+newsResult.index_volume.last_date+'）· 近'+newsResult.index_volume.lookback_days+'日均量 '+newsResult.index_volume.avg_volume+' · 用户每日feed'">
                📊 科创50 量能 {{ newsResult.index_volume.trend }} {{ newsResult.index_volume.ratio_vs_avg_pct > 0 ? '+' : ''}}{{ newsResult.index_volume.ratio_vs_avg_pct }}%
              </div>
              <div v-if="(newsResult.volume_price || {}).data_source === 'user_feed' && newsResult.volume_price.available"
                   :title="'近'+newsResult.volume_price.recent_days+'日均量较前'+newsResult.volume_price.baseline_days+'日 '+newsResult.volume_price.volume_ratio_pct+'% · 同窗收盘 '+newsResult.volume_price.price_change_pct+'% · 用户每日feed'">
                🧭 量价定性 {{ newsResult.volume_price.label }}
              </div>
            </div>
          </div>
        </div>
      </div>
      
      <!-- 看板：走势主图 + 图注 + 三卡（事件次序 / 持仓位置推荐 / 同类事件胜率） -->
      <div v-if="board" class="az-board">
        <div class="az-board-head">
          <span class="az-board-title">🧭 一图看全</span>
          <span class="az-board-sub">走势主图 → 事件次序 / 持仓位置推荐 / 同类事件胜率 · 文字依据在下方四段手风琴</span>
        </div>
        <az-trend-chart :r="newsResult" :mkt="market"></az-trend-chart>
        <div class="az-board-grid">
          <!-- ① 事件次序 -->
          <div v-if="eventSteps" class="az-bcard">
            <div class="az-bcard-head"><span class="az-bcard-title">⏳ 事件次序</span><span class="az-bcard-sub">前情 → 本事件 → 节点 → 闭环</span></div>
            <div class="az-steps">
              <div v-for="(st, i) in eventSteps" :key="i" class="az-step" :class="'az-step-' + st.cls">
                <span class="az-step-dot" :style="{ borderColor: st.color }"></span>
                <div class="az-step-body">
                  <div class="az-step-head"><span class="az-step-title">{{ st.title }}</span><span v-if="st.date" class="az-step-date">{{ st.date }}</span></div>
                  <div v-if="st.sub" class="az-step-sub">{{ st.sub }}</div>
                </div>
              </div>
            </div>
            <div v-if="!chainRelOf(newsResult) && (newsResult.active_events || []).length" class="az-bcard-note">已对照 {{ newsResult.active_events.length }} 条在途前情，未建立关联（判为独立）</div>
            <div v-if="newsResult.verdict_reused" class="az-bcard-note">♻️ 同一份资料已建档：复用并刷新结论</div>
          </div>

          <!-- ② 持仓位置推荐 -->
          <div class="az-bcard">
            <div class="az-bcard-head"><span class="az-bcard-title">🎯 持仓位置推荐</span><span class="az-bcard-sub">规则推导 · 同台账口径</span></div>
            <template v-if="board.trade.ok">
              <div class="az-pos-pair">
                <div class="az-pos-cell">
                  <div class="az-pos-k">{{ board.trade.up ? '进场基准（买点思路）' : '离场基准（卖点思路）' }} · {{ board.trade.anchorDate }} 收盘</div>
                  <div class="az-pos-v">{{ board.trade.anchor }}</div>
                </div>
                <div class="az-pos-cell">
                  <div class="az-pos-k">{{ board.trade.up ? '目标位（区间远端）' : '回补目标（区间远端）' }}</div>
                  <div class="az-pos-v" :style="{ color: board.trade.up ? 'var(--ok)' : 'var(--danger)' }">{{ board.trade.target }} <span class="az-pos-pct">{{ board.trade.targetPct }}</span></div>
                </div>
              </div>
              <div class="az-pos-meter">
                <div class="az-pos-bar"><span :style="{ width: board.trade.barPct + '%', background: board.trade.up ? 'var(--ok)' : 'var(--danger)' }"></span></div>
                <div class="az-pos-meter-txt">建议仓位 <strong>{{ board.trade.pos }}%</strong> · {{ board.trade.tier }}<template v-if="board.trade.down">（单边下跌封顶 {{ board.trade.cap }}%）</template></div>
              </div>
              <div v-if="board.trade.chain" class="az-pos-chain">⛓ 事件链仓位：{{ board.trade.chain.note }}</div>
              <div v-if="newsResult.action_plan" class="az-pos-plan">
                <div><span>👀 关注</span>{{ newsResult.action_plan.watch.items.join('；') }}</div>
                <div><span>🎯 兑现</span>{{ newsResult.action_plan.realize.items.join('；') }}</div>
                <div><span>🚪 离场</span>{{ newsResult.action_plan.exit.items.join('；') }}</div>
              </div>
              <div class="az-bcard-note"><template v-if="board.trade.baseCap != null">{{ board.trade.gradeText }}强度 × {{ board.trade.confText }} → 上限 {{ board.trade.baseCap }}% · 风险定仓 {{ board.trade.riskPos }}%（止损 {{ board.trade.stop }} / {{ board.trade.stopPct }}%{{ board.trade.stopBasis === 'atr' ? '，ATR 推导' : '，固定' }}）<template v-if="board.trade.modText"> · {{ board.trade.modText }}</template></template><template v-else>{{ board.trade.gradeText }}强度 × {{ board.trade.confText }} → 70% 全仓上限折算</template><template v-if="board.trade.mock"> · ⚠️ 模拟行情锚点（非真实 feed）</template><template v-if="board.trade.degraded && board.trade.degradedReason"> · ⚠️ {{ board.trade.degradedReason }}</template> · 仅供参考，可能错</div>
            </template>
            <div v-else class="az-bcard-empty">{{ board.trade.reason }}</div>
          </div>

          <!-- ③ 同类事件胜率 -->
          <div class="az-bcard">
            <div class="az-bcard-head"><span class="az-bcard-title">📊 历史依据 · 同类事件胜率</span><span class="az-bcard-sub">同类历史事件判断得怎么样 · 台账实证</span></div>
            <template v-if="board.rate.ok">
              <div class="az-win-top">
                <span class="az-win-big" :style="{ color: board.rate.hit == null ? 'var(--text3)' : board.rate.reliable ? 'var(--ok)' : 'var(--warn)' }">{{ board.rate.hit == null ? '—' : board.rate.hit + '%' }}</span>
                <span class="az-win-side">已裁决 {{ board.rate.nResolved }} / 同类 {{ board.rate.nTotal }} 条</span>
              </div>
              <div class="az-win-bar"><span :style="{ width: (board.rate.hit || 0) + '%', background: board.rate.reliable ? 'var(--ok)' : 'var(--warn)' }"></span></div>
              <div class="az-win-meta">
                <span class="az-chip">{{ board.rate.label }}</span>
                <span class="az-chip">{{ board.rate.calLabel }}</span>
                <span v-if="board.rate.hit == null" class="az-win-warn">尚无人工裁决</span>
                <span v-else-if="!board.rate.reliable" class="az-win-warn">样本不足（{{ board.rate.nResolved }}/{{ board.rate.minResolved }}），仅供参考</span>
                <span v-else class="az-win-ok">样本可靠（≥{{ board.rate.minResolved }} 条裁决）</span>
              </div>
              <div v-if="board.rate.nActual" class="az-win-line">幅度中位：预测 {{ board.rate.medianPred != null ? board.rate.medianPred + '%' : '—' }} vs 实际 {{ board.rate.medianActual != null ? board.rate.medianActual + '%' : '—' }}<template v-if="board.rate.nActualMock">（含模拟 {{ board.rate.nActualMock }} 条）</template> · 样本 {{ board.rate.nActual }} 条</div>
              <div v-if="board.rate.cases.length" class="az-win-cases">
                <div v-for="(c, i) in board.rate.cases" :key="i" class="az-win-case">• {{ histCase(c) }}</div>
              </div>
              <div class="az-bcard-note">{{ (newsResult.base_rate || {}).note || '命中率只用人工裁决样本；幅度中位按口径分列' }}</div>
            </template>
            <div v-else class="az-bcard-empty">{{ board.rate.reason }}</div>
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
          <div v-if="metaOf(newsResult)" class="az-block">
            <div class="az-block-title">🕰 信息时效与来源</div>
            <div v-if="metaOf(newsResult).basis" class="az-watch-item">• 判定依据：{{ metaOf(newsResult).basis }}</div>
            <div v-if="metaOf(newsResult).hedge_level" class="az-watch-item">• 对冲式投放：{{ HEDGE_META[metaOf(newsResult).hedge_level] ? HEDGE_META[metaOf(newsResult).hedge_level][0] : metaOf(newsResult).hedge_level }}<template v-if="HEDGE_TYPE_META[metaOf(newsResult).hedge_type]">（{{ HEDGE_TYPE_META[metaOf(newsResult).hedge_type] }}）</template><template v-if="metaOf(newsResult).hedge_evidence"> — 依据：{{ metaOf(newsResult).hedge_evidence }}</template></div>
            <div class="az-watch-item">• 判定：{{ FRESHNESS_META[metaOf(newsResult).freshness] ? FRESHNESS_META[metaOf(newsResult).freshness][0] : metaOf(newsResult).freshness }} · {{ SOURCE_META[metaOf(newsResult).source_grade] ? SOURCE_META[metaOf(newsResult).source_grade][0] : metaOf(newsResult).source_grade }} · {{ CLAIM_META[metaOf(newsResult).claim_type] ? CLAIM_META[metaOf(newsResult).claim_type][0] : metaOf(newsResult).claim_type }}<template v-if="metaOf(newsResult).event_time">（原文时间线索：{{ metaOf(newsResult).event_time }}）</template></div>
            <div class="az-watch-item" style="color:var(--text3)">旧闻重炒/传闻/匿名信源/对冲式投放（存货利好被用于对冲利空或托市）→ 系统自动折扣事件项幅度与置信度（折扣已并入「幅度依据」）；复盘窗口从事件发生日起锚</div>
          </div>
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
          <div v-if="(newsResult.star50_impact || {}).basis" class="az-block">
            <div class="az-block-title">⚖️ 幅度依据</div>
            <az-clamp class="az-reasoning" :text="newsResult.star50_impact.basis" :lines="6"></az-clamp>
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
          <div class="az-side-note" style="margin:0 0 10px">要点已在上方看板（事件次序 / 持仓位置推荐）；这里保留节点、终局、事件链与节奏的依据口径细节。</div>
          <div class="az-track-grid">
            <div v-if="nextNodeOf(newsResult) && nextNodeOf(newsResult).in_days" class="az-side-card" style="border-left:3px solid var(--accent)">
              <div class="az-side-title">⏭ 节点依据 · {{ nextNodeOf(newsResult).in_days }} {{ nextNodeOf(newsResult).horizon_type === 'calendar' ? '自然日' : '交易日' }}后<template v-if="nextNodeDate(newsResult)">（{{ nextNodeDate(newsResult) }}）</template></div>
              <div class="az-side-event">{{ nextNodeOf(newsResult).event || '待补充' }}</div>
              <div v-if="nextNodeOf(newsResult).criteria" class="az-side-sub">届时看：{{ nextNodeOf(newsResult).criteria }}</div>
              <div v-if="nextNodeOf(newsResult).basis" class="az-side-sub">依据：<span :style="{ color: nodeDimMeta(nextNodeOf(newsResult))[1] }">{{ nodeDimMeta(nextNodeOf(newsResult))[0] }}</span> · {{ nextNodeOf(newsResult).basis }}</div>
              <div class="az-side-note">相对窗口，非公告日历日期</div>
            </div>
      
            <div v-if="newsResult.verdict_id" class="az-side-card" style="border-left:3px solid var(--warn)">
              <div class="az-side-title">🏁 终局窗口径 · {{ (newsResult.fermentation || {}).horizon_days || 30 }} 自然日</div>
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
              <div v-if="newsResult.intercept_id" class="az-side-note">🛡️ 已记入底部「拦截观察」：30 自然日后用科创50真实行情检验这次拦截是否误杀</div>
            </div>
      
            <div v-if="chainRelOf(newsResult)" class="az-side-card" style="border-left:3px solid var(--accent)">
              <div class="az-side-title">🔗 事件链细节
                <span class="az-chip" :style="{ color: chainMeta(chainRelOf(newsResult).relation)[1] }">{{ chainMeta(chainRelOf(newsResult).relation)[0] }}前事件</span>
              </div>
              <div v-if="chainPrior(newsResult)" class="az-side-event">前情：{{ chainPrior(newsResult).topic || chainPrior(newsResult).news_excerpt || chainRelOf(newsResult).related_verdict_id }}</div>
              <div v-else class="az-side-sub">前情建档 <code>{{ chainRelOf(newsResult).related_verdict_id }}</code></div>
              <div v-if="chainRelOf(newsResult).reason" class="az-side-sub">{{ chainRelOf(newsResult).reason }}</div>
              <div v-if="chainRelOf(newsResult).combined_view" class="az-side-sub" style="color:var(--text1)">合成看法：{{ chainRelOf(newsResult).combined_view }}</div>
              <div class="az-side-note">已串联进台账，复盘页可按链回看；覆盖不自动关闭前事件，由你裁决</div>
            </div>

            <div v-if="newsResult.action_plan" class="az-side-card" style="border-left:3px solid var(--accent)">
              <div class="az-side-title">🧭 节奏依据与边界
                <span class="az-chip" :style="{ color: newsResult.action_plan.stance === 'bullish' ? 'var(--ok)' : 'var(--danger)' }">{{ newsResult.action_plan.stance === 'bullish' ? '利好节奏' : '利空节奏' }}</span>
              </div>
              <div v-if="(newsResult.action_plan.basis || []).length" class="az-plan-basis" style="margin-top:0;padding-top:0;border-top:none">
                <span v-for="(b, i) in newsResult.action_plan.basis" :key="'b' + i" class="az-chip">{{ b }}</span>
              </div>
              <div class="az-plan-bound">⚠️ {{ (newsResult.action_plan.boundaries || []).join(' ') }}</div>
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
            <span v-if="statsSampleOf(newsResult)">🧪 幅度取样：{{ statsSampleOf(newsResult) }}</span>
          </div>
          <div v-if="((newsResult.assessment_stats || {}).validation_warnings || []).length" class="az-warn-box">
            🔍 输出校验警告 ({{ newsResult.assessment_stats.validation_warnings.length }})：
            <div v-for="(w, i) in newsResult.assessment_stats.validation_warnings" :key="i" style="margin-top:2px">• {{ w }}</div>
          </div>
          <div v-if="newsResult.scaffold" class="az-warn-box">
            🔬 脚手架体检 ({{ newsResult.scaffold.status || 'unknown' }})：{{ newsResult.scaffold.summary }}
            <div v-for="(f, i) in newsResult.scaffold.findings || []" :key="'sf' + i" style="margin-top:2px">• [{{ f.severity }}] {{ f.message }}</div>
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
            <template v-if="newsResult.judgment_trace && newsResult.judgment_trace.decision">
              <div>重大性决策：[{{ newsResult.judgment_trace.decision.policy }}] 来源 {{ newsResult.judgment_trace.decision.source }}<template v-if="newsResult.judgment_trace.decision.rule"> · 规则 {{ newsResult.judgment_trace.decision.rule.score }}/{{ newsResult.judgment_trace.decision.rule.threshold }}({{ newsResult.judgment_trace.decision.rule.is_material ? '重大' : '非重大' }}) → 最终 {{ newsResult.judgment_trace.decision.final.score }}/{{ newsResult.judgment_trace.decision.final.threshold }}({{ newsResult.judgment_trace.decision.final.is_material ? '重大' : '非重大' }})</template><template v-else> · 最终 {{ newsResult.judgment_trace.decision.final.event_type || '—' }}（{{ newsResult.judgment_trace.decision.final.is_material ? '重大' : '非重大' }}<template v-if="newsResult.judgment_trace.decision.final.impact_scope"> · {{ MAT_SCOPE_LABELS[newsResult.judgment_trace.decision.final.impact_scope] || newsResult.judgment_trace.decision.final.impact_scope }}</template>）</template><template v-if="newsResult.judgment_trace.decision.reason"> · {{ newsResult.judgment_trace.decision.reason }}</template></div>
            </template>
            <template v-if="(newsResult.judgment_trace || {}).magnitude">
              <div>规则基线 {{ fmtRange(newsResult.judgment_trace.magnitude.rule_range) }} → KB 校准 {{ fmtRange(newsResult.judgment_trace.magnitude.kb_range) }}；LLM 预期 {{ fmtRange(newsResult.judgment_trace.magnitude.llm_range) }} → 自研侧 {{ fmtRange(newsResult.judgment_trace.magnitude.self_range) }} → <strong>融合 {{ fmtRange(newsResult.judgment_trace.magnitude.fused_range) }}</strong></div>
              <div>系数：强度 {{ newsResult.judgment_trace.magnitude.intensity_factor ?? '—' }} · 影响面传导 {{ newsResult.judgment_trace.magnitude.transmission_factor ?? '—' }} · KB 佐证 {{ newsResult.judgment_trace.magnitude.kb_factor ?? '—' }}</div>
              <div v-if="decompOf(newsResult)">幅度可归因分解：事件项 α {{ decompOf(newsResult).eventText }} ＋ 市场项 g {{ decompOf(newsResult).marketText }}（行情档位 {{ decompOf(newsResult).regimeText }}<template v-if="decompOf(newsResult).changeText">，近20交易日 {{ decompOf(newsResult).changeText }}</template>）= <strong>合计 {{ decompOf(newsResult).totalText }}</strong></div>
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
      </template>
    </div>

    <collapse-section title="拦截观察" icon="🛡️" desc="被重大性门槛拦下的信号 · 到期用科创50真实行情检验是否误杀" collapsible default-collapsed>
      <collapse-card cid="card-intercept-ledger">
        <template #header><h3 style="margin:0"><span class="card-icon">🛡️</span> 拦截观察簿</h3><button class="btn btn-secondary btn-xs" @click.stop="loadHistory">刷新</button></template>
        <div v-if="historyError" style="color:var(--danger);font-size:12px">加载失败: {{ historyError }}</div>
        <empty-state v-else-if="history.count === 0" icon="🛡️" text="尚无被拦截的信号" hint="被重大性门槛拦下的新闻会自动留档于此，30 自然日后用科创50真实行情检验拦截是否精准" compact></empty-state>
        <template v-else>
          <div class="ic-summary">
            <span>累计拦截 <strong>{{ history.count }}</strong></span>
            <span>窗口走完 <strong>{{ history.summary.complete || 0 }}</strong></span>
            <span style="color:var(--danger)">⚠️ 疑似误杀 <strong>{{ history.summary.suspected_miss || 0 }}</strong></span>
            <span>👁 观察中 <strong>{{ history.summary.observing || 0 }}</strong></span>
            <span v-if="history.summary.no_data">行情缺席 <strong>{{ history.summary.no_data }}</strong></span>
            <span v-if="history.summary.big_move_rate_pct != null">大波动率 <strong>{{ history.summary.big_move_rate_pct }}%</strong></span>
          </div>
          <div class="ic-note">口径：拦截日起 {{ history.summary.window_days || 30 }} 自然日窗口，科创50 累计 |涨跌| ≥ {{ history.summary.big_move_pct || 3 }}% 标「疑似误杀」（与终局结算同口径）；只读真实行情 feed，无 feed 诚实标缺席。</div>
          <div v-for="item in history.items" :key="item.id" class="history-item">
            <div class="history-header">
              <span class="history-topic">{{ item.topic || (item.news_excerpt || '').slice(0, 24) || '未知话题' }}</span>
              <span class="history-verdict" :style="{ color: icMeta(item.observation)[1] }">{{ icMeta(item.observation)[0] }}</span>
            </div>
            <div class="ic-meta">
              <template v-if="(item.materiality || {}).score != null">影响力 {{ item.materiality.score }}/{{ item.materiality.threshold }}</template><template v-else>重大性置信 {{ (item.materiality || {}).confidence || '—' }}<template v-if="(item.materiality || {}).impact_scope"> · {{ MAT_SCOPE_LABELS[(item.materiality || {}).impact_scope] || item.materiality.impact_scope }}</template></template>
              <template v-if="(item.materiality || {}).event_label"> · {{ item.materiality.event_label }}</template>
              · 当时判定 {{ dirLabel(item.assessment) }}
              · 拦截于 {{ (item.created_at || '').slice(0, 10) }}
              <template v-if="item.reanalyze_count"> · 重析 {{ item.reanalyze_count }} 次</template>
            </div>
            <div v-if="((item.materiality || {}).reasons || []).length" class="ic-reasons">拦截原因：{{ item.materiality.reasons.join('；') }}</div>
            <div class="ic-obs">{{ icObs(item) }}</div>
            <details v-if="item.news_excerpt" class="ic-excerpt">
              <summary>原文摘要</summary>
              <div>{{ item.news_excerpt }}</div>
            </details>
          </div>
        </template>
      </collapse-card>
    </collapse-section>
  </div>`,
};