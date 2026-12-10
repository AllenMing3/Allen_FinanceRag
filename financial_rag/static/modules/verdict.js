// FinRAG — verdict.js | 研判复盘台账：双阶段观察（短期反应窗+发酵窗）· 行情参考 · 人工裁决 · 事件链 (Vue)
// 行情涨跌只作证据，判对/判错由人裁决；「无法判定/未发酵/被覆盖」不进命中率分母。
//
// 布局：「现在该做什么」行动条 → 裁决工作台（一次一条）→ 筛选 → 列表。
// 列表卡片默认只显一行摘要（方向/标题/幅度/状态/到期 + 主行动），点开才看详情；
// 统计与预测质量对账收进折叠区；事件链渲染成带关系标签的时间轴，不是两张卡粘一起。
import { api, apiGet, apiDelete } from './api.js';
import { store, toast, openChat } from './store.js';
import { star50Magnitude } from './render.js';

const { ref, reactive, computed, watch, onActivated, nextTick } = Vue;

const REVIEW_MAP = {
  correct: ['✅ 判对', 'var(--ok)'],
  wrong: ['❌ 判错', 'var(--danger)'],
  inconclusive: ['🤷 无法判定', 'var(--text2)'],
  unfermented: ['🧊 未发酵/被降温', 'var(--warn)'],
  superseded: ['🔁 被后续事件覆盖', 'var(--text2)'],
};
const CHAIN_MAP = {
  reinforce: ['增强', 'var(--ok)'],
  weaken: ['削弱', 'var(--warn)'],
  override: ['覆盖', 'var(--danger)'],
  independent: ['独立', 'var(--text2)'],
};
const STATUS_MAP = { pending: '窗口内', due: '已到期待裁决', reviewed: '已裁决' };
const MARKET_MAP = { A: 'A股', HK: '港股', UNLISTED: '未上市', UNKNOWN: '未识别标的' };
const FILTERS = [
  { status: 'all', label: '全部' },
  { status: 'due', label: '已到期待裁决' },
  { status: 'pending', label: '窗口内' },
  { status: 'reviewed', label: '已裁决' },
];

export const VerdictPanel = {
  setup() {
    const status = ref('all');
    const entries = ref([]);
    const summary = ref({});
    const loading = ref(false);
    const error = ref('');

    // 每条研判的本地 UI 状态（表单值 / 展开 / 改判 / 在途守卫）
    const forms = reactive({});
    const detailOpen = reactive({});
    const reReview = reactive({});
    const busy = reactive({});
    const fetching = reactive({});
    const linkForm = reactive({});   // 手动关联前情表单（机器漏连时人补上）

    async function load() {
      loading.value = true;
      error.value = '';
      try {
        const d = await apiGet(`/api/verdicts?status=${status.value}&limit=100`);
        entries.value = d.entries || [];
        summary.value = d.summary || {};
        store.verdictDue = summary.value.due || 0;
        for (const e of entries.value) {
          const v = e.verification || {};
          forms[e.id] = {
            note: '',
            days: v.horizon_days || 5,
            type: v.horizon_type === 'calendar' ? 'calendar' : 'trading',
            criteria: v.criteria || '',
          };
        }
      } catch (e) {
        error.value = e.message;
        toast('读取研判台账失败: ' + e.message, 'error');
      }
      loading.value = false;
    }

    function filter(s) { status.value = s; load(); }

    watch(() => store.verdictReload, load);
    onActivated(load);

    // ── 动作（在途守卫防重复点击）──
    async function run(id, fn) {
      if (busy[id]) return;
      busy[id] = true;
      try {
        await fn();
        await load();
      } catch (e) {
        toast(e.message, 'error');
      } finally {
        busy[id] = false;
      }
    }

    function fetchPriceRef(id, phase = 'reaction') {
      const key = phase === 'fermentation' ? id + '_ferment' : id;
      fetching[key] = true;
      return run(id, async () => {
        const d = await api(`/api/verdicts/${id}/price-ref?phase=${phase}`, {});
        const p = d.price_ref || {};
        const src = p.data_source === 'mock' ? '（模拟数据）' : '';
        const label = phase === 'fermentation' ? '发酵期验证' : '指数验证';
        toast(p.available ? `${label}已更新：${p.index_name || '科创50'} ${p.change_pct > 0 ? '+' : ''}${p.change_pct}%${src}` : (p.reason || '指数行情不可用'),
          p.available ? 'success' : 'info');
      }).finally(() => { fetching[key] = false; });
    }

    // 事件链跳转：目标条目在当前列表则滚动定位，否则诚实提示
    function jumpTo(id) {
      const el = document.getElementById('vd-' + id);
      if (el) { el.scrollIntoView({ behavior: 'smooth', block: 'center' }); }
      else { toast('关联条目不在当前筛选列表，切到「全部」可见', 'info'); }
    }

    // ── 链组视图：chain/chain_links 连通分量成组，组内按时间升序 → 一条故事线时间轴 ──
    const groups = computed(() => {
      const es = entries.value;
      const idx = new Map(es.map((e, i) => [e.id, i]));
      const parent = es.map((_, i) => i);
      const find = (i) => { while (parent[i] !== i) { parent[i] = parent[parent[i]]; i = parent[i]; } return i; };
      const union = (a, b) => { const ra = find(a), rb = find(b); if (ra !== rb) parent[rb] = ra; };
      for (let i = 0; i < es.length; i++) {
        const rid = ((es[i].chain || {}).related_verdict_id);
        if (rid && idx.has(rid)) union(i, idx.get(rid));
        for (const l of (es[i].chain_links || [])) if (idx.has(l.id)) union(i, idx.get(l.id));
      }
      const byRoot = new Map();
      es.forEach((e, i) => { const r = find(i); if (!byRoot.has(r)) byRoot.set(r, []); byRoot.get(r).push(e); });
      return [...byRoot.values()]
        .map((list) => {
          const sorted = [...list].sort((a, b) => (a.created_at || '').localeCompare(b.created_at || ''));
          // 合成看法取链上最新一条（后端只在较新那条写 combined_view）
          const combined = [...sorted].reverse().map(e => (e.chain || {}).combined_view).find(Boolean) || '';
          const g = {
            key: sorted[0].id, list: sorted, multi: sorted.length > 1, combined,
            dueCount: sorted.filter(e => e.status === 'due' && !e.review).length,
          };
          // 时间轴节点：每条自带「接前情的关系」标签，渲染成一条故事线而不是两张卡粘一起
          g.nodes = sorted.map((e, i) => ({ ...e, edge: i > 0 ? edgeInfo(g, e) : null }));
          return g;
        })
        // 有待裁决的链优先浮顶，其余按最新一条时间倒序
        .sort((a, b) => ((b.dueCount > 0) - (a.dueCount > 0))
          || (b.list[b.list.length - 1].created_at || '').localeCompare(a.list[a.list.length - 1].created_at || ''));
    });

    // 时间轴连接段：本条对前情的关系（增强/削弱/覆盖/独立）+ 一句理由；
    // 若前情不是时间轴上的上一条（分支链），诚实标出它接的是哪一天，不假装线性。
    const day = (s) => (s || '').slice(0, 10);
    const edgeInfo = (g, e) => {
      const c = e.chain || {};
      let rel = c.relation, reason = c.reason || '', relatedId = c.related_verdict_id;
      // 反向兜底：较新那条没写 chain 时，从较早那条的 chain_links 里把关系读回来，不冤枉成「独立」
      if (!rel) {
        for (const p of g.list) {
          const l = (p.chain_links || []).find(x => x.id === e.id);
          if (l) { rel = l.relation; reason = l.reason || ''; relatedId = p.id; break; }
        }
      }
      rel = rel || 'independent';
      const meta = chainMeta(rel);
      const i = g.list.findIndex(x => x.id === e.id);
      const prev = i > 0 ? g.list[i - 1] : null;
      const branch = (relatedId && prev && relatedId !== prev.id)
        ? ((g.list.find(x => x.id === relatedId) || {}).created_at) : null;
      return {
        rel, label: meta[0], color: meta[1], reason,
        tag: rel === 'independent' ? '相关但独立' : meta[0] + '前情',
        branch: branch ? day(branch) : '',
      };
    };

    // ── 串链引导：≥2 条且存在未串链条目时，顶部用大白话告诉用户怎么把同一件事的新闻串起来 ──
    // 「已串链」双向算：被别人当前情引用的那条也算在链上，不能拿它去催用户再串一次
    const linkedIds = computed(() => {
      const s = new Set();
      for (const e of entries.value) {
        if (e.chain && e.chain.related_verdict_id) { s.add(e.id); s.add(e.chain.related_verdict_id); }
        for (const l of (e.chain_links || [])) { s.add(e.id); s.add(l.id); }
      }
      return s;
    });
    const unlinkedCount = computed(() => entries.value.filter(e => !linkedIds.value.has(e.id)).length);
    const showChainHint = computed(() => entries.value.length >= 2 && unlinkedCount.value > 0);

    // ── 手动关联/解除事件链 ──
    const entryLabel = (e) => `${(e.created_at || '').slice(0, 10)} ${e.topic || e.id}`;
    const entryLabelById = (id) => { const e = entries.value.find(x => x.id === id); return e ? entryLabel(e) : id; };
    const linkCandidates = (id) => entries.value.filter((x) => x.id !== id);
    function openLink(id) {
      linkForm[id] = { target: '', relation: 'reinforce', reason: '' };
    }
    function submitLink(id) {
      const f = linkForm[id] || {};
      if (!f.target) { toast('先选一条前情研判', 'error'); return; }
      return run(id, async () => {
        await api(`/api/verdicts/${id}/chain`, { related_verdict_id: f.target, relation: f.relation, reason: (f.reason || '').trim() });
        delete linkForm[id];
        toast('事件链已关联', 'success');
      });
    }
    function unlink(id) {
      return run(id, async () => {
        const d = await apiDelete(`/api/verdicts/${id}/chain`);
        if (d && d.detail) throw new Error(d.detail);
        toast('已解除事件链关联', 'success');
      });
    }

    function review(id, humanVerdict) {
      const note = (forms[id] || {}).note || '';
      return run(id, async () => {
        await api(`/api/verdicts/${id}/review`, { human_verdict: humanVerdict, note: note.trim() });
        delete reReview[id];
        const [label] = REVIEW_MAP[humanVerdict] || ['已裁决'];
        toast(`裁决已记录：${label}`, 'success');
      }).then(() => {
        // 工作台：裁决成功才自动跳下一条（失败留在原条，不静默前进）
        if (focusId.value !== id) return;
        const done = entries.value.find(x => x.id === id);
        if (!done || !done.review) return;
        const next = entries.value.find(e => !e.review && e.id !== id);
        if (next) focusOn(next.id);
        else { focusId.value = null; toast('当前列表已全部裁决完成', 'success'); }
      });
    }

    function saveWindow(id) {
      const f = forms[id] || {};
      const days = parseInt(f.days, 10);
      if (!days || days < 1 || days > 60) { toast('窗口天数须为 1-60 的整数', 'error'); return; }
      return run(id, async () => {
        const d = await api(`/api/verdicts/${id}/window`, { horizon_days: days, horizon_type: f.type || 'trading', criteria: (f.criteria || '').trim() });
        toast(`窗口已更新，到期日 ${(d.entry || {}).due_at || ''}`, 'success');
      });
    }

    // 新旧快照兼容：旧 price_ref 是个股口径（无 index_code），新的是指数主口径
    const isIndexRef = (p) => !!(p && p.index_code);
    const winComplete = (p) => p.window_complete !== undefined ? p.window_complete
      : (p.trading_days_covered || 0) >= (p.horizon_days || 0);
    const fmtPct = (v) => `${(v || 0) > 0 ? '+' : ''}${v}`;

    const reviewMeta = (v) => REVIEW_MAP[v] || ['已裁决', 'var(--text2)'];
    const chainMeta = (r) => CHAIN_MAP[r] || [r || '关联', 'var(--text2)'];
    const hitRate = () => summary.value.hit_rate == null ? '—' : `${(summary.value.hit_rate * 100).toFixed(0)}%`;
    const rateSub = () => summary.value.hit_rate == null ? '尚无明确裁决'
      : `${summary.value.correct || 0}/${(summary.value.correct || 0) + (summary.value.wrong || 0)} 明确裁决`;

    // ── 预测质量对账：概率校准（Brier/可靠性分箱）+ 幅度区间命中（后端 summary 已算好，零编造）──
    const calib = computed(() => summary.value.calibration || {});
    const mag = computed(() => summary.value.magnitude || {});
    const hasMag = computed(() => (mag.value.n || 0) > 0);
    const hasCalib = computed(() => (calib.value.n_hit || 0) > 0 || (calib.value.n_move || 0) > 0);
    const fmt2 = (v) => v == null ? '—' : Number(v).toFixed(2);
    const pct = (v) => v == null ? '—' : `${(Number(v) * 100).toFixed(0)}%`;
    // Brier 参照系：0=完美，0.25=全猜 0.5（不拿单条样本下结论，n 太小时前端不解读）
    const brierHint = (b, n) => b == null || (n || 0) < 5 ? '样本不足，不下结论'
      : b <= 0.18 ? '优于「全猜 0.5」' : b <= 0.25 ? '与「全猜 0.5」相当' : '差于「全猜 0.5」';
    // bias 已按判断方向归一（后端口径）：>0 一律表示「实际比我们预期的更偏向判断方向」
    const biasText = (b) => b == null ? ''
      : b > 0.15 ? '实际比预期更偏向判断方向（系统性低估影响）'
      : b < -0.15 ? '实际不如预期偏向判断方向（系统性高估影响）'
      : '基本无偏';

    // ── 列表瘦身：卡片默认只显一行摘要，点开才看详情 ──
    const cardOpen = reactive({});
    const groupOpen = reactive({});
    const statsOpen = ref(false);
    const toggleCard = (id) => { cardOpen[id] = !cardOpen[id]; };
    const toggleGroup = (key) => { groupOpen[key] = groupOpen[key] === false; };
    const groupAllOpen = (g) => g.list.every(e => cardOpen[e.id]);
    function toggleGroupCards(g) {
      const v = !groupAllOpen(g);
      g.list.forEach(e => { cardOpen[e.id] = v; });
    }
    function expandAll(v) { entries.value.forEach(e => { cardOpen[e.id] = v; }); }

    // ── 裁决工作台：一次一条，当时判断 vs 客观证据 vs 裁决按钮同屏 ──
    const focusId = ref(null);
    const focusEntry = computed(() => entries.value.find(e => e.id === focusId.value) || null);
    const focusIdx = computed(() => entries.value.findIndex(e => e.id === focusId.value));
    const todoCount = computed(() => entries.value.filter(e => e.status === 'due' && !e.review).length);
    const reviewedCount = computed(() => (summary.value.correct || 0) + (summary.value.wrong || 0)
      + (summary.value.inconclusive || 0) + (summary.value.unfermented || 0) + (summary.value.superseded || 0));
    const fermentDueCount = computed(() => entries.value.filter(e =>
      !e.review && e.ferment_days_left != null && e.ferment_days_left <= 0).length);
    const consoleSub = computed(() => {
      const parts = [`窗口内 ${summary.value.pending || 0} 条`, `已裁决 ${reviewedCount.value} 条`, `命中率 ${hitRate()}`];
      if (fermentDueCount.value) parts.push(`🌱 ${fermentDueCount.value} 条发酵窗已到期`);
      return parts.join(' · ');
    });
    function focusOn(id) {
      focusId.value = id;
      nextTick(() => {
        const el = document.getElementById('vd-focus');
        if (el) el.scrollIntoView({ behavior: 'smooth', block: 'start' });
      });
    }
    function startReview() {
      const t = entries.value.find(e => e.status === 'due' && !e.review) || entries.value.find(e => !e.review);
      if (!t) { toast('当前列表没有待裁决的研判', 'info'); return; }
      focusOn(t.id);
    }
    function stepFocus(d) {
      const n = focusIdx.value + d;
      if (n >= 0 && n < entries.value.length) focusId.value = entries.value[n].id;
    }
    function closeFocus() { focusId.value = null; }
    const filterCount = (s) => {
      if (s === 'all') return summary.value.total || 0;
      if (s === 'due') return summary.value.due || 0;
      if (s === 'pending') return summary.value.pending || 0;
      return reviewedCount.value;
    };
    // 工作台证据区：已拉行情 / 未拉 / 不可用，三态都给下一步动作
    const refState = (p) => (p && p.available) ? 'ok' : p ? 'na' : 'none';

    // ── 一行摘要助手：收起时只留「方向 / 标题 / 幅度 / 到期 / 状态 / 主行动」──
    const oneLine = (t, n = 44) => {
      if (!t) return '';
      const s = String(t).replace(/\s+/g, ' ').trim();
      return s.length > n ? s.slice(0, n) + '…' : s;
    };
    const magShort = (e) => {
      const m = star50Magnitude(e.star50_impact);
      if (!m) return null;
      const arrow = m.move === '涨' ? '↑' : m.move === '跌' ? '↓' : '↔';
      return { text: `${arrow} ${m.band}`, color: m.color, title: m.text };
    };
    const leftText = (n) => n > 0 ? `还剩 ${n} 天` : `已到期 ${-n} 天`;
    const dueText = (e) => leftText(e.days_left || 0);
    const fermentText = (e) => leftText(e.ferment_days_left || 0);
    const priceShort = (e) => {
      const p = e.price_ref;
      if (!p || !p.available) return null;
      return {
        text: `📈 ${fmtPct(p.change_pct)}%${winComplete(p) ? '' : ' · 窗口未走完'}`,
        up: (p.change_pct || 0) > 0,
        mock: p.data_source === 'mock',
      };
    };
    // 主行动：到期待裁决 → 进工作台；还没客观证据 → 先拉行情；其余 → 展开详情
    const cardAct = (e) => {
      if (cardOpen[e.id]) return { label: '▾ 收起', kind: 'ghost' };
      if (!e.review && e.status === 'due') return { label: '⚖️ 裁决', kind: 'primary' };
      if (!e.review && !(e.price_ref || {}).available) return { label: '📈 拉行情', kind: 'warn' };
      return { label: '▸ 详情', kind: 'ghost' };
    };
    function runCardAct(e) {
      const a = cardAct(e);
      if (a.kind === 'primary') focusOn(e.id);
      else if (a.kind === 'warn') fetchPriceRef(e.id);
      else toggleCard(e.id);
    }

    return {
      status, entries, groups, summary, loading, error, forms, detailOpen, reReview, busy, fetching, linkForm,
      load, filter, fetchPriceRef, review, saveWindow, reviewMeta, chainMeta, jumpTo, hitRate, rateSub,
      entryLabel, entryLabelById, linkCandidates, openLink, submitLink, unlink,
      isIndexRef, winComplete, fmtPct, unlinkedCount, showChainHint, linkedIds,
      calib, mag, hasMag, hasCalib, fmt2, pct, brierHint, biasText,
      FILTERS, STATUS_MAP, MARKET_MAP, CHAIN_MAP, openChat,
      cardOpen, groupOpen, statsOpen, toggleCard, toggleGroup, day, edgeInfo, filterCount, refState,
      groupAllOpen, toggleGroupCards, expandAll,
      oneLine, magShort, dueText, fermentText, priceShort, cardAct, runCardAct,
      focusId, focusEntry, focusIdx, todoCount, consoleSub, fermentDueCount,
      focusOn, startReview, stepFocus, closeFocus,
    };
  },
  template: `
  <div class="panel active">
    <div class="panel-header">
      <h2>研判复盘 <button class="btn btn-secondary btn-xs" style="margin-left:8px" @click="load">刷新</button></h2>
      <p>重大新闻研判建档 · 短期反应窗 + 发酵窗 · 到期拉科创50涨跌作证据 · 判对判错由你裁决</p>
    </div>

    <!-- 现在该做什么：一个主行动，统计与对账收进折叠 -->
    <div class="vd-console">
      <div class="vd-console-main">
        <div class="vd-console-label">现在该做什么</div>
        <div class="vd-console-count" :class="{ 'vd-console-clear': !todoCount }">
          <strong>{{ todoCount }}</strong><span>条到期待你裁决</span>
        </div>
        <div class="vd-console-sub">{{ consoleSub }}</div>
      </div>
      <div class="vd-console-act">
        <button class="btn btn-primary vd-console-go" :disabled="!entries.some(e => !e.review)" @click="startReview">⚖️ 开始裁决</button>
        <button class="vd-mini-btn" @click="filter('due')">只看待裁决</button>
        <button class="vd-mini-btn" :class="{ active: statsOpen }" @click="statsOpen = !statsOpen">📐 统计与质量对账</button>
      </div>
    </div>

    <div class="vd-oneliner">⚖️ 指数涨跌 ≠ 判断对错（利好出尽也会跌）。行情只作证据，裁决权在你；「无法判定/未发酵/被覆盖」不计入命中率。</div>
    <div v-if="showChainHint" class="vd-oneliner vd-oneliner-chain">💡 还有 <b>{{ unlinkedCount }}</b> 条没串进事件链：同一件事的进展（先政策后细则、先订单后取消），在<b>较新那条</b>上点「🔗 关联前情」。</div>

    <!-- 裁决工作台：一次一条，当时判断 / 客观证据 / 裁决按钮同屏，判完自动跳下一条 -->
    <div v-if="focusEntry" id="vd-focus" class="vd-focus">
      <div class="vd-focus-head">
        <span class="vd-focus-title">⚖️ 裁决工作台</span>
        <span class="vd-focus-progress">{{ focusIdx + 1 }} / {{ entries.length }}</span>
        <span class="vd-status" :class="'vd-status-' + focusEntry.status">{{ STATUS_MAP[focusEntry.status] || focusEntry.status }}</span>
        <span class="vd-focus-spacer"></span>
        <button class="vd-mini-btn" @click="cardOpen[focusEntry.id] = true; jumpTo(focusEntry.id)">详情与改窗口</button>
        <button class="vd-mini-btn" :disabled="focusIdx <= 0" @click="stepFocus(-1)">← 上一条</button>
        <button class="vd-mini-btn" :disabled="focusIdx >= entries.length - 1" @click="stepFocus(1)">下一条 →</button>
        <button class="vd-mini-btn" @click="closeFocus">✕ 关闭</button>
      </div>

      <div class="vd-focus-grid">
        <div class="vd-focus-col">
          <div class="vd-focus-sec">① 当时怎么判</div>
          <div class="vd-focus-verdict">
            <verdict-badge :value="focusEntry.verdict"></verdict-badge>
            <star50-chip :imp="focusEntry.star50_impact"></star50-chip>
            <confidence-badge :value="focusEntry.confidence"></confidence-badge>
          </div>
          <div class="vd-focus-topic">{{ focusEntry.topic || '新闻研判' }}</div>
          <div class="vd-focus-meta">研判于 {{ day(focusEntry.created_at) }} · 标的 {{ focusEntry.target_name || '无明确标的' }} · 窗口 {{ (focusEntry.verification || {}).horizon_days || 5 }} {{ (focusEntry.verification || {}).horizon_type === 'calendar' ? '自然日' : '交易日' }} · 到期 {{ day(focusEntry.due_at) }}<template v-if="focusEntry.due_is_estimate">（近似）</template></div>
          <div class="vd-focus-criteria">
            <div class="vd-focus-criteria-label">🎯 到期看什么</div>
            <div>{{ (focusEntry.verification || {}).criteria || '模型未给口径——按你自己的判据裁决，也可在详情里补一句' }}</div>
            <template v-if="focusEntry.fermentation">
              <div class="vd-focus-criteria-label" style="margin-top:6px">🌱 发酵窗 {{ focusEntry.fermentation.horizon_days }} 自然日 · 到期 {{ day(focusEntry.ferment_due_at) }}</div>
              <div>{{ focusEntry.fermentation.criteria || '看影响是否真正兑现；未发酵/被降温与判错分开裁决' }}</div>
            </template>
          </div>
          <div v-if="focusEntry.verdict_reasoning" class="vd-focus-reason">🧭 {{ focusEntry.verdict_reasoning }}</div>
          <div v-if="focusEntry.chain" class="vd-focus-chain">
            🔗 <span class="vd-chain-tag" :style="{ color: chainMeta(focusEntry.chain.relation)[1], borderColor: chainMeta(focusEntry.chain.relation)[1] }">{{ chainMeta(focusEntry.chain.relation)[0] }}前情</span>
            <button class="vd-link" @click="jumpTo(focusEntry.chain.related_verdict_id)">{{ entryLabelById(focusEntry.chain.related_verdict_id) }}</button>
            <div v-if="focusEntry.chain.combined_view" class="vd-focus-combined">🧩 合成看法：{{ focusEntry.chain.combined_view }}</div>
          </div>
        </div>

        <div class="vd-focus-col">
          <div class="vd-focus-sec">② 实际怎么走 <span class="vd-chip-sub">客观证据，不等于对错</span></div>
          <div class="vd-evi">
            <div class="vd-evi-head">
              <span>📈 短期反应窗（{{ (focusEntry.price_ref || {}).index_name || '科创50' }}）</span>
              <span v-if="refState(focusEntry.price_ref) === 'ok'" class="vd-price-num" :class="(focusEntry.price_ref.change_pct || 0) > 0 ? 'vd-price-up' : 'vd-price-down'">{{ fmtPct(focusEntry.price_ref.change_pct) }}%</span>
              <span v-if="(focusEntry.price_ref || {}).data_source === 'mock'" class="vd-src vd-src-mock">模拟数据</span>
              <span v-else-if="(focusEntry.price_ref || {}).data_source === 'user_feed'" class="vd-src vd-src-feed">每日数据</span>
            </div>
            <template v-if="refState(focusEntry.price_ref) === 'ok'">
              <div class="vd-evi-line">{{ day(focusEntry.price_ref.base_date) }} 收盘 {{ focusEntry.price_ref.base_close }} → {{ day(focusEntry.price_ref.last_date) }} 收盘 {{ focusEntry.price_ref.last_close }} · 覆盖 {{ focusEntry.price_ref.trading_days_covered }}/{{ focusEntry.price_ref.horizon_days }} 交易日<span v-if="!winComplete(focusEntry.price_ref)" class="vd-evi-warn"> · 窗口未走完</span></div>
              <div v-if="focusEntry.price_ref.magnitude_check" class="vd-evi-line">🎯 预期 [{{ focusEntry.price_ref.magnitude_check.expected[0] }}, {{ focusEntry.price_ref.magnitude_check.expected[1] }}]% · 实际 {{ fmtPct(focusEntry.price_ref.magnitude_check.actual) }}%
                <span :style="{ color: focusEntry.price_ref.magnitude_check.in_range ? 'var(--ok)' : 'var(--warn)' }">{{ focusEntry.price_ref.magnitude_check.in_range ? '✅ 落在区间' : '⚠️ 超出区间（偏差 ' + focusEntry.price_ref.magnitude_check.deviation_pp + 'pp）' }}</span>
              </div>
              <div class="vd-evi-line">方向{{ focusEntry.price_ref.direction_match === true ? '一致' : focusEntry.price_ref.direction_match === false ? '不一致' : '—' }}<template v-if="focusEntry.price_ref.stock_ref && focusEntry.price_ref.stock_ref.available"> · 📊 个股辅助 {{ fmtPct(focusEntry.price_ref.stock_ref.change_pct) }}%</template></div>
              <button class="vd-mini-btn" :disabled="busy[focusEntry.id]" @click="fetchPriceRef(focusEntry.id)">刷新行情</button>
            </template>
            <template v-else>
              <div class="vd-evi-na">{{ focusEntry.price_ref ? (focusEntry.price_ref.reason || '指数行情不可用') : '尚未拉取——裁决前先拉一次，才有客观对照' }}</div>
              <button class="vd-mini-btn vd-mini-primary" :disabled="busy[focusEntry.id]" @click="fetchPriceRef(focusEntry.id)">{{ fetching[focusEntry.id] ? '⏳ 拉取中...' : '📈 拉取指数涨跌' }}</button>
            </template>
          </div>

          <div v-if="focusEntry.fermentation" class="vd-evi vd-evi-ferment">
            <div class="vd-evi-head">
              <span>🌱 发酵窗（{{ (focusEntry.ferment_price_ref || {}).index_name || '科创50' }}）</span>
              <span v-if="refState(focusEntry.ferment_price_ref) === 'ok'" class="vd-price-num" :class="(focusEntry.ferment_price_ref.change_pct || 0) > 0 ? 'vd-price-up' : 'vd-price-down'">{{ fmtPct(focusEntry.ferment_price_ref.change_pct) }}%</span>
              <span v-if="(focusEntry.ferment_price_ref || {}).data_source === 'mock'" class="vd-src vd-src-mock">模拟数据</span>
              <span v-else-if="(focusEntry.ferment_price_ref || {}).data_source === 'user_feed'" class="vd-src vd-src-feed">每日数据</span>
            </div>
            <template v-if="refState(focusEntry.ferment_price_ref) === 'ok'">
              <div class="vd-evi-line">{{ day(focusEntry.ferment_price_ref.base_date) }} → {{ day(focusEntry.ferment_price_ref.last_date) }} · 覆盖 {{ focusEntry.ferment_price_ref.trading_days_covered }} 个交易日<span v-if="!winComplete(focusEntry.ferment_price_ref)" class="vd-evi-warn"> · 发酵窗未走完</span></div>
              <button class="vd-mini-btn" :disabled="busy[focusEntry.id]" @click="fetchPriceRef(focusEntry.id, 'fermentation')">刷新发酵期行情</button>
            </template>
            <template v-else>
              <div class="vd-evi-na">{{ focusEntry.ferment_price_ref ? (focusEntry.ferment_price_ref.reason || '不可用') : '发酵窗到期后拉指数涨跌，看影响是否真正兑现' }}</div>
              <button class="vd-mini-btn" :disabled="busy[focusEntry.id]" @click="fetchPriceRef(focusEntry.id, 'fermentation')">{{ fetching[focusEntry.id + '_ferment'] ? '⏳ 拉取中...' : '🌱 拉取发酵期行情' }}</button>
            </template>
          </div>
        </div>
      </div>

      <div class="vd-focus-decide">
        <div class="vd-focus-sec">③ 你的裁决 <span class="vd-chip-sub">「无法判定/未发酵/被覆盖」不计入命中率</span></div>
        <div v-if="!focusEntry.review && focusEntry.status === 'pending'" class="vd-focus-pending">⏳ 窗口还没走完：现在裁决算「提前判」，也会计入命中率。不确定的话先拉行情看走势，或等到期再判。</div>
        <div v-if="focusEntry.review && !reReview[focusEntry.id]" class="vd-focus-done">
          已裁决：<strong :style="{ color: reviewMeta(focusEntry.review.human_verdict)[1] }">{{ reviewMeta(focusEntry.review.human_verdict)[0] }}</strong>
          <span v-if="focusEntry.review.note"> · 📝 {{ focusEntry.review.note }}</span>
          <button class="vd-mini-btn" @click="reReview[focusEntry.id] = true">改判</button>
        </div>
        <template v-else>
          <div class="vd-focus-btns">
            <button class="vd-decide vd-decide-ok" :disabled="busy[focusEntry.id]" @click="review(focusEntry.id, 'correct')"><b>✅ 判对</b><span>影响按预期兑现</span></button>
            <button class="vd-decide vd-decide-bad" :disabled="busy[focusEntry.id]" @click="review(focusEntry.id, 'wrong')"><b>❌ 判错</b><span>方向或幅度明显不符</span></button>
            <button class="vd-decide" :disabled="busy[focusEntry.id]" @click="review(focusEntry.id, 'inconclusive')"><b>🤷 无法判定</b><span>证据不足，不计命中率</span></button>
            <button class="vd-decide vd-decide-warn" :disabled="busy[focusEntry.id]" @click="review(focusEntry.id, 'unfermented')"><b>🧊 未发酵</b><span>没兑现/被降温，不计命中率</span></button>
            <button class="vd-decide" :disabled="busy[focusEntry.id]" @click="review(focusEntry.id, 'superseded')"><b>🔁 被覆盖</b><span>被同链后续事件取代</span></button>
          </div>
          <div class="vd-focus-note-row">
            <input class="input" v-model="forms[focusEntry.id].note" placeholder="裁决备注（可选）：兑现了什么 / 为什么判错" />
            <button v-if="focusEntry.review" class="vd-mini-btn" @click="delete reReview[focusEntry.id]">取消改判</button>
          </div>
        </template>
      </div>
    </div>

    <!-- 统计与预测质量对账（默认收起，不占正文） -->
    <div v-if="statsOpen" class="vd-stats">
      <div class="vd-summary">
        <div class="vd-chip">研判总数<strong>{{ summary.total || 0 }}</strong></div>
        <div class="vd-chip vd-chip-due">已到期待裁决<strong>{{ summary.due || 0 }}</strong></div>
        <div class="vd-chip">窗口内<strong>{{ summary.pending || 0 }}</strong></div>
        <div class="vd-chip vd-chip-ok">判对<strong>{{ summary.correct || 0 }}</strong></div>
        <div class="vd-chip vd-chip-bad">判错<strong>{{ summary.wrong || 0 }}</strong></div>
        <div class="vd-chip">无法判定<strong>{{ summary.inconclusive || 0 }}</strong></div>
        <div class="vd-chip">未发酵<strong>{{ summary.unfermented || 0 }}</strong></div>
        <div class="vd-chip">被覆盖<strong>{{ summary.superseded || 0 }}</strong></div>
        <div class="vd-chip vd-chip-rate">命中率<strong>{{ hitRate() }}</strong><span class="vd-chip-sub">{{ rateSub() }}</span></div>
      </div>

      <div class="vd-note">
        <div><b>📐 预测质量对账</b> <span class="vd-chip-sub">只统计已兑现样本；概率与幅度均取自建档当时的判断</span></div>
        <div v-if="hasMag" class="vd-price-detail">
          <b>幅度区间</b>：{{ mag.n }} 条窗口走完 · 落在预期区间 <strong>{{ pct(mag.in_range_rate) }}</strong>（{{ mag.n_in_range }}/{{ mag.n }}）
          <template v-if="mag.n_bias"> · 实际 vs 预期中值 <strong>{{ fmt2(mag.bias_pct) }}pp</strong> {{ biasText(mag.bias_pct) }}</template>
          <template v-if="mag.median_width_pp != null"> · 区间宽度中位 {{ mag.median_width_pp }}pp vs 实际幅度中位 {{ mag.median_actual_abs_pct }}pp</template>
          <span v-if="mag.n_mock" style="color:var(--warn)"> · 其中 {{ mag.n_mock }} 条为模拟数据，不当真实校准</span>
        </div>
        <div v-else class="vd-price-detail">幅度对账：还没有「窗口走完 + 已拉行情」的样本——到期后点卡片上的「拉取指数涨跌参考」即可积累。</div>

        <div v-if="hasCalib" class="vd-price-detail">
          <template v-if="calib.n_hit"><b>方向概率</b>：{{ calib.n_hit }} 条已裁决 · Brier <strong>{{ fmt2(calib.brier_hit) }}</strong>（{{ brierHint(calib.brier_hit, calib.n_hit) }}）</template>
          <template v-if="calib.n_move"> · 大波动概率 Brier {{ fmt2(calib.brier_move) }}（n={{ calib.n_move }}）</template>
          <div v-if="(calib.reliability_hit || []).length" class="vd-price-detail">
            可靠性：<span v-for="b in calib.reliability_hit" :key="b.range" style="margin-right:10px">预测 {{ b.range }} → 实际 {{ pct(b.observed_rate) }}（n={{ b.n }}）</span>
          </div>
        </div>
        <div v-else class="vd-price-detail">概率校准：还没有「已裁决 + 建档带概率」的样本——裁决后自动累积。</div>
      </div>
    </div>

    <div class="vd-filters">
      <button v-for="f in FILTERS" :key="f.status" class="vd-filter" :class="{ active: status === f.status }" @click="filter(f.status)">{{ f.label }}<span class="vd-filter-n">{{ filterCount(f.status) }}</span></button>
    </div>

    <div v-if="entries.length" class="vd-list-tools">
      <span class="vd-chip-sub">当前 {{ entries.length }} 条 · 点卡片看详情，「⚖️ 裁决」进工作台一次判一条</span>
      <span class="vd-story-spacer"></span>
      <button class="vd-mini-btn" @click="expandAll(true)">全部展开</button>
      <button class="vd-mini-btn" @click="expandAll(false)">全部收起</button>
    </div>

    <loading-box :show="loading" text="正在读取研判台账..."></loading-box>
    <div v-if="error" class="vd-price-na">❌ 读取台账失败：{{ error }}</div>

    <empty-state v-if="!loading && !entries.length && !error" icon="🎯"
      :text="status === 'all' ? '台账还没有研判记录' : '该状态下没有记录'"
      hint="在「深度分析」解读一条重大新闻，结论会自动建档并给出验证窗口（非重大不建档）"></empty-state>

    <div v-for="g in groups" :key="g.key" class="vd-group" :class="{ 'vd-story': g.multi }">
      <div v-if="g.multi" class="vd-story-head" @click="toggleGroup(g.key)">
        <span class="vd-caret" :class="{ 'vd-caret-open': groupOpen[g.key] !== false }">▸</span>
        <span class="vd-story-title">🔗 事件链 · {{ g.list.length }} 条讲同一件事</span>
        <span class="vd-story-range">{{ day(g.list[0].created_at) }} → {{ day(g.list[g.list.length - 1].created_at) }}</span>
        <span v-if="g.dueCount" class="vd-story-due">{{ g.dueCount }} 条待裁决</span>
        <span class="vd-story-spacer"></span>
        <button class="vd-mini-btn" @click.stop="toggleGroupCards(g)">{{ groupAllOpen(g) ? '收起全部' : '展开全部' }}</button>
      </div>
      <div v-if="g.multi && g.combined" class="vd-story-combined">🧩 合成看法：{{ g.combined }}</div>

      <div v-show="!g.multi || groupOpen[g.key] !== false" class="vd-story-body">
      <template v-for="e in g.nodes" :key="e.id">
      <div v-if="e.edge" class="vd-edge" :style="{ '--vd-edge-color': e.edge.color }">
        <span class="vd-edge-rail"></span>
        <span class="vd-edge-tag">{{ e.edge.tag }}</span>
        <span class="vd-edge-reason">{{ e.edge.reason || '未给关系说明' }}</span>
        <span v-if="e.edge.branch" class="vd-edge-branch">↳ 接 {{ e.edge.branch }} 那条（分支，不是上一条）</span>
      </div>
      <div :id="'vd-' + e.id" class="vd-card" :class="{ 'vd-card-due': e.status === 'due' && !e.review, 'vd-card-reviewed': !!e.review, 'vd-card-open': cardOpen[e.id], 'vd-card-focus': focusId === e.id }">
      <div class="vd-card-head" @click="toggleCard(e.id)">
        <span class="vd-caret" :class="{ 'vd-caret-open': cardOpen[e.id] }">▸</span>
        <verdict-badge :value="e.verdict"></verdict-badge>
        <span class="vd-card-title">{{ e.topic || '新闻研判' }}</span>
        <span v-if="e.review" class="vd-card-result" :style="{ color: reviewMeta(e.review.human_verdict)[1] }">{{ reviewMeta(e.review.human_verdict)[0] }}</span>
        <span v-else class="vd-status" :class="'vd-status-' + e.status">{{ STATUS_MAP[e.status] || e.status }}</span>
        <button class="vd-card-act" :class="'vd-card-act-' + cardAct(e).kind" :disabled="busy[e.id]" @click.stop="runCardAct(e)">{{ cardAct(e).label }}</button>
      </div>
      <div v-if="!cardOpen[e.id]" class="vd-card-sub">
        <span v-if="magShort(e)" class="vd-card-mag" :style="{ color: magShort(e).color }" :title="magShort(e).title">{{ magShort(e).text }}</span>
        <span>🗓 {{ day(e.created_at) }} 研判 → {{ day(e.due_at) }} 到期<template v-if="e.due_is_estimate">（近似）</template></span>
        <span v-if="!e.review" class="vd-due-left">{{ dueText(e) }}</span>
        <span v-if="priceShort(e)" class="vd-card-price" :class="priceShort(e).up ? 'vd-price-up' : 'vd-price-down'">{{ priceShort(e).text }}<template v-if="priceShort(e).mock"> · 模拟</template></span>
        <span v-if="e.fermentation && !e.review && e.ferment_days_left != null" class="vd-card-ferment">🌱 发酵窗{{ fermentText(e) }}</span>
        <span class="vd-card-crit">🎯 {{ oneLine((e.verification || {}).criteria) || '口径未给，详情里可补' }}</span>
      </div>

      <div v-if="cardOpen[e.id]" class="vd-card-body">
      <div class="vd-body-grid">
      <div class="vd-body-col">
      <div class="vd-body-sec">📋 当时怎么判</div>
      <div class="vd-body-badges">
        <confidence-badge :value="e.confidence"></confidence-badge>
        <star50-chip :imp="e.star50_impact"></star50-chip>
      </div>
      <div class="vd-meta">
        研判于 {{ e.created_at || '' }} · 验证窗口 <strong>{{ (e.verification || {}).horizon_days || 5 }} {{ (e.verification || {}).horizon_type === 'calendar' ? '自然日' : '交易日' }}</strong>
        · 到期 <code>{{ e.due_at || '' }}</code><template v-if="e.due_is_estimate">（交易日近似）</template>
        <template v-if="!e.review"> · <span class="vd-due-left">{{ (e.days_left || 0) > 0 ? '还剩 ' + e.days_left + ' 天' : '已到期 ' + (-(e.days_left || 0)) + ' 天' }}</span></template>
        · 标的 {{ e.target_name || '无明确标的' }}<template v-if="e.ts_code"> <code>{{ e.ts_code }}</code></template>
        <span style="color:var(--text3)">[{{ MARKET_MAP[e.market] || e.market }}]</span>
        <template v-if="e.degraded"> · <span style="color:var(--warn)">降级解析</span></template>
        <template v-if="e.materiality && e.materiality.score != null"> · 重大性 <strong>{{ e.materiality.score }}/{{ e.materiality.threshold }}</strong><template v-if="e.materiality.event_label">（{{ e.materiality.event_label }}）</template></template>
        <template v-if="e.next_node && e.next_node.in_days"> · 下一节点 <strong>{{ e.next_node.in_days }} {{ e.next_node.horizon_type === 'calendar' ? '自然日' : '交易日' }}后</strong><template v-if="e.next_node.event">（{{ e.next_node.event }}）</template></template>
        <template v-if="e.fermentation"> · 🌱 发酵窗 <strong>{{ e.fermentation.horizon_days }} 自然日</strong> · 到期 <code>{{ e.ferment_due_at || '' }}</code><template v-if="!e.review && e.ferment_days_left != null">（{{ e.ferment_days_left > 0 ? '还剩 ' + e.ferment_days_left + ' 天' : '已到期 ' + (-e.ferment_days_left) + ' 天' }}）</template></template>
      </div>

      <div class="vd-criteria">
        <div class="vd-criteria-label">🎯 短期反应窗口径</div>
        <template v-if="(e.verification || {}).criteria">{{ e.verification.criteria }}</template>
        <span v-else class="vd-criteria-empty">模型未给具体口径，可在下方补一句「到期看什么」</span>
        <div v-if="(e.verification || {}).source === 'default'" class="vd-chip-sub" style="margin-top:4px">窗口为系统默认（模型未给），建议按事件落地节奏调整</div>
        <div v-if="(e.verification || {}).source === 'user'" class="vd-chip-sub" style="margin-top:4px">窗口/口径已由你手动调整</div>
        <template v-if="e.fermentation">
          <div class="vd-criteria-label" style="margin-top:6px">🌱 发酵期兑现判据（中期，区别于短期情绪）</div>
          <template v-if="e.fermentation.criteria">{{ e.fermentation.criteria }}</template>
          <span v-else class="vd-criteria-empty">系统默认发酵窗（模型未给判据），到期看影响是否真正兑现</span>
        </template>
      </div>

      <div v-if="e.verdict_reasoning" class="vd-reason">🧭 {{ e.verdict_reasoning }}</div>

      <div class="vd-body-sec">🔗 事件链 <span class="vd-chip-sub">同一件事的进展串成一条故事线</span></div>
      <!-- 事件链：前情关联与后续事件（增强/削弱/覆盖/独立）+ 手动关联兜底 -->
      <div v-if="e.chain || (e.chain_links && e.chain_links.length)" class="vd-chain">
        <div v-if="e.chain" class="vd-chain-row">🔗 前情：
          <span class="vd-chain-tag" :style="{ color: chainMeta(e.chain.relation)[1], borderColor: chainMeta(e.chain.relation)[1] }">{{ chainMeta(e.chain.relation)[0] }}</span>
          <button class="vd-link" @click="jumpTo(e.chain.related_verdict_id)">{{ entryLabelById(e.chain.related_verdict_id) }}</button>
          <span v-if="e.chain.reason" class="vd-chip-sub">{{ e.chain.reason }}</span>
          <button class="vd-toggle" title="解除本条与前情的关联（不影响裁决与命中率）" :disabled="busy[e.id]" @click="unlink(e.id)">解除关联</button>
          <div v-if="e.chain.combined_view" class="vd-chain-combined">合成看法：{{ e.chain.combined_view }}</div>
        </div>
        <div v-for="l in (e.chain_links || [])" :key="l.id" class="vd-chain-row">后续事件：
          <span class="vd-chain-tag" :style="{ color: chainMeta(l.relation)[1], borderColor: chainMeta(l.relation)[1] }">{{ chainMeta(l.relation)[0] }}</span>
          <button class="vd-link" @click="jumpTo(l.id)">{{ entryLabelById(l.id) }}</button>
          <span class="vd-chip-sub">{{ (l.created_at || '').slice(0, 10) }}</span>
          <span v-if="l.relation === 'override'" class="vd-chip-sub" style="color:var(--warn)">前事件影响可能被取代，可裁决「被覆盖」</span>
        </div>
      </div>
      <div v-if="!e.chain && !(e.chain_links || []).length && linkedIds.has(e.id)" class="vd-chain-reverse">🔗 这条已在事件链上：前情那条把它记为后续事件，关系与理由见上方故事线连接段。</div>
      <div class="vd-chain-manual">
        <template v-if="linkForm[e.id]">
          <div class="vd-chain-guide">串链三步：① 选一条<b>更早的</b>研判当前情 → ② 选本条新闻对它的影响（新证据支持=增强 / 矛盾=削弱 / 取代=覆盖）→ ③ 确认。串好后两条成组显示，随时可解除。</div>
          <select class="input vd-link-target" v-model="linkForm[e.id].target">
            <option value="" disabled>① 前情选哪条？（更早的那条）</option>
            <option v-for="c in linkCandidates(e.id)" :key="c.id" :value="c.id">{{ entryLabel(c) }}</option>
          </select>
          <select class="input vd-link-relation" v-model="linkForm[e.id].relation">
            <option value="reinforce">② 增强前事件</option>
            <option value="weaken">② 削弱前事件</option>
            <option value="override">② 覆盖前事件</option>
            <option value="independent">② 相关但独立</option>
          </select>
          <input class="input vd-link-reason" v-model="linkForm[e.id].reason" placeholder="③ 一句话说明两条新闻的关系（可选）" />
          <button class="btn btn-secondary btn-xs" :disabled="busy[e.id]" @click="submitLink(e.id)">确认串链</button>
          <button class="vd-toggle" @click="delete linkForm[e.id]">取消</button>
        </template>
        <button v-else-if="!e.chain && !linkedIds.has(e.id)" class="vd-chain-cta" title="两条新闻讲同一件事的进展？串成一条故事线，成组查看" @click="openLink(e.id)">🔗 关联前情<span class="vd-chain-cta-sub">这条是上面某条新闻的后续？串起来</span></button>
      </div>
      </div>

      <div class="vd-body-col">
      <div class="vd-body-sec">📈 实际怎么走 <span class="vd-chip-sub">客观证据，不等于对错</span></div>
      <!-- 行情参考：指数主口径 + 预期幅度偏差 + 个股辅助 -->
      <div class="vd-price">
        <div v-if="fetching[e.id]" class="vd-busy">⏳ 正在拉取研判日至今的科创50指数行情...</div>
        <template v-else-if="e.price_ref && e.price_ref.available">
          <div class="vd-price-head">📈 {{ isIndexRef(e.price_ref) ? '指数验证（' + (e.price_ref.index_name || '科创50') + ' · 研判日 → ' + (winComplete(e.price_ref) ? '窗口末' : '最新') + '）' : '行情参考（个股 · 旧快照）' }}
            <span class="vd-price-num" :class="(e.price_ref.change_pct || 0) > 0 ? 'vd-price-up' : 'vd-price-down'">{{ fmtPct(e.price_ref.change_pct) }}%</span>
            <span v-if="e.price_ref.data_source === 'mock'" style="font-size:11px;padding:1px 7px;border-radius:9px;border:1px solid var(--warn);color:var(--warn)">模拟数据</span>
            <span v-else-if="e.price_ref.data_source === 'user_feed'" style="font-size:11px;padding:1px 7px;border-radius:9px;border:1px solid var(--ok);color:var(--ok)">每日数据</span>
            <span v-if="e.price_ref.direction_match === true" class="vd-match">方向一致 · 仅参考</span>
            <span v-else-if="e.price_ref.direction_match === false" class="vd-match">方向不一致 · 仅参考</span>
          </div>
          <div v-if="e.price_ref.magnitude_check" class="vd-price-detail">🎯 预期幅度 <strong>[{{ e.price_ref.magnitude_check.expected[0] }}, {{ e.price_ref.magnitude_check.expected[1] }}]%</strong> · 实际 <strong>{{ fmtPct(e.price_ref.magnitude_check.actual) }}%</strong>
            <span v-if="e.price_ref.magnitude_check.in_range" style="color:var(--ok)">✅ 落在预期区间</span>
            <span v-else style="color:var(--warn)">⚠️ 超出预期区间（偏差 {{ e.price_ref.magnitude_check.deviation_pp }} 个百分点）</span>
          </div>
          <div class="vd-price-detail">{{ e.price_ref.base_date || '' }} 收盘 {{ e.price_ref.base_close }} → {{ e.price_ref.last_date || '' }} 收盘 {{ e.price_ref.last_close }}
            · 真实覆盖 {{ e.price_ref.trading_days_covered }} 个交易日（窗口 {{ e.price_ref.horizon_days }}）
            <template v-if="!winComplete(e.price_ref)"> · <span style="color:var(--warn)">窗口尚未走完</span></template>
            · 拉取于 {{ e.price_ref.fetched_at || '' }}
          </div>
          <div v-if="e.price_ref.stock_ref" class="vd-price-detail">📊 个股辅助（{{ e.price_ref.stock_ref.target_name || e.target_name || '标的' }}）：
            <template v-if="e.price_ref.stock_ref.available"><span :class="(e.price_ref.stock_ref.change_pct || 0) > 0 ? 'vd-price-up' : 'vd-price-down'">{{ fmtPct(e.price_ref.stock_ref.change_pct) }}%</span>（{{ e.price_ref.stock_ref.base_date }} → {{ e.price_ref.stock_ref.last_date }}）</template>
            <span v-else class="vd-price-na">{{ e.price_ref.stock_ref.reason || '不可用' }}</span>
          </div>
          <div class="vd-price-detail">⚖️ {{ e.price_ref.note || '行情仅供参考，不等于判断对错' }}</div>
          <button class="btn btn-secondary btn-xs" style="margin-top:6px" :disabled="busy[e.id]" @click="fetchPriceRef(e.id)">刷新行情</button>
        </template>
        <template v-else>
          <div class="vd-price-head">📈 指数验证 <span class="vd-price-na">{{ e.price_ref ? '不可用' : '尚未拉取' }}</span></div>
          <div class="vd-price-na">{{ e.price_ref ? (e.price_ref.reason || '指数行情不可用') : '可拉取科创50指数涨跌作客观参考（任何标的都适用，个股作辅助）' }}</div>
          <button class="btn btn-secondary btn-xs" style="margin-top:6px" :disabled="busy[e.id]" @click="fetchPriceRef(e.id)">{{ e.price_ref ? '重试拉取' : '拉取指数涨跌参考' }}</button>
        </template>
      </div>

      <!-- 发酵期行情参考（中期兑现，自然日截止） -->
      <div v-if="e.fermentation" class="vd-price vd-price-ferment">
        <div v-if="fetching[e.id + '_ferment']" class="vd-busy">⏳ 正在拉取发酵期科创50指数行情...</div>
        <template v-else-if="e.ferment_price_ref && e.ferment_price_ref.available">
          <div class="vd-price-head">🌱 发酵期验证（{{ e.ferment_price_ref.index_name || '科创50' }} · 研判日 → {{ winComplete(e.ferment_price_ref) ? '发酵窗截止' : '最新' }}）
            <span class="vd-price-num" :class="(e.ferment_price_ref.change_pct || 0) > 0 ? 'vd-price-up' : 'vd-price-down'">{{ fmtPct(e.ferment_price_ref.change_pct) }}%</span>
            <span v-if="e.ferment_price_ref.data_source === 'mock'" style="font-size:11px;padding:1px 7px;border-radius:9px;border:1px solid var(--warn);color:var(--warn)">模拟数据</span>
            <span v-else-if="e.ferment_price_ref.data_source === 'user_feed'" style="font-size:11px;padding:1px 7px;border-radius:9px;border:1px solid var(--ok);color:var(--ok)">每日数据</span>
          </div>
          <div class="vd-price-detail">{{ e.ferment_price_ref.base_date || '' }} 收盘 {{ e.ferment_price_ref.base_close }} → {{ e.ferment_price_ref.last_date || '' }} 收盘 {{ e.ferment_price_ref.last_close }}
            · 覆盖 {{ e.ferment_price_ref.trading_days_covered }} 个交易日（发酵窗 {{ e.ferment_price_ref.horizon_days }} 自然日）
            <template v-if="!winComplete(e.ferment_price_ref)"> · <span style="color:var(--warn)">发酵窗尚未走完</span></template>
            · 拉取于 {{ e.ferment_price_ref.fetched_at || '' }}
          </div>
          <div class="vd-price-detail">⚖️ {{ e.ferment_price_ref.note || '发酵期看中期兑现，短期没反应不代表判错' }}</div>
          <button class="btn btn-secondary btn-xs" style="margin-top:6px" :disabled="busy[e.id]" @click="fetchPriceRef(e.id, 'fermentation')">刷新发酵期行情</button>
        </template>
        <template v-else>
          <div class="vd-price-head">🌱 发酵期验证 <span class="vd-price-na">{{ e.ferment_price_ref ? '不可用' : '尚未拉取' }}</span></div>
          <div class="vd-price-na">{{ e.ferment_price_ref ? (e.ferment_price_ref.reason || '指数行情不可用') : '发酵窗到期后拉指数涨跌，看影响是否真正兑现（未发酵/被降温与判错分开裁决）' }}</div>
          <button class="btn btn-secondary btn-xs" style="margin-top:6px" :disabled="busy[e.id]" @click="fetchPriceRef(e.id, 'fermentation')">{{ e.ferment_price_ref ? '重试拉取' : '拉取发酵期行情' }}</button>
        </template>
      </div>

      <div class="vd-body-sec">⚖️ 你的裁决 <span class="vd-chip-sub">「无法判定/未发酵/被覆盖」不计命中率</span></div>
      <!-- 人工裁决 -->
      <div class="vd-review">
        <template v-if="e.review && !reReview[e.id]">
          <div class="vd-review-done">人工裁决：<span class="vd-review-verdict" :style="{ color: reviewMeta(e.review.human_verdict)[1] }">{{ reviewMeta(e.review.human_verdict)[0] }}</span>
            <button class="vd-toggle" @click="reReview[e.id] = true">改判</button>
          </div>
          <div v-if="e.review.note" class="vd-review-note">📝 {{ e.review.note }}</div>
          <div class="vd-review-time">裁决于 {{ e.review.reviewed_at || '' }}</div>
        </template>
        <template v-else>
          <button class="vd-mini-btn vd-mini-primary vd-review-cta" @click="focusOn(e.id)">⚖️ 去工作台裁决（当时判断与证据同屏）</button>
          <div v-if="e.review" class="vd-chip-sub" style="margin-bottom:6px">改判会覆盖原裁决，命中率随之重算</div>
          <div v-else-if="e.status === 'pending'" class="vd-chip-sub" style="margin-bottom:6px">窗口未走完，提前裁决也会计入命中率</div>
          <div class="vd-actions">
            <input class="input vd-note-input" v-model="forms[e.id].note" placeholder="裁决备注（可选）：兑现了什么 / 为什么判错" />
            <button class="btn btn-secondary btn-xs" :disabled="busy[e.id]" @click="review(e.id, 'correct')">✅ 判对</button>
            <button class="btn btn-secondary btn-xs" :disabled="busy[e.id]" @click="review(e.id, 'wrong')">❌ 判错</button>
            <button class="btn btn-secondary btn-xs" :disabled="busy[e.id]" @click="review(e.id, 'inconclusive')">🤷 无法判定</button>
            <button class="btn btn-secondary btn-xs" title="方向可能对但影响未兑现/被人为降温，不计入命中率" :disabled="busy[e.id]" @click="review(e.id, 'unfermented')">🧊 未发酵</button>
            <button class="btn btn-secondary btn-xs" title="影响被后续同链事件取代，不计入命中率" :disabled="busy[e.id]" @click="review(e.id, 'superseded')">🔁 被覆盖</button>
            <button v-if="e.review" class="vd-toggle" @click="delete reReview[e.id]">取消</button>
          </div>
        </template>
      </div>

      <!-- 改窗口 -->
      <template v-if="!e.review">
        <div class="vd-form">
          <span class="vd-form-label">改窗口</span>
          <input class="input vd-days" type="number" min="1" max="60" v-model="forms[e.id].days" />
          <select class="input vd-type" v-model="forms[e.id].type">
            <option value="trading">交易日</option><option value="calendar">自然日</option>
          </select>
          <input class="input vd-criteria-input" v-model="forms[e.id].criteria" placeholder="到期看什么才算兑现" />
          <button class="btn btn-secondary btn-xs" :disabled="busy[e.id]" @click="saveWindow(e.id)">保存并重算到期日</button>
        </div>
        <div v-if="e.window_edited && e.original_verification" class="vd-original">
          原窗口：{{ e.original_verification.horizon_days }} {{ e.original_verification.horizon_type === 'calendar' ? '自然日' : '交易日' }}<template v-if="e.original_verification.criteria"> · 口径「{{ e.original_verification.criteria }}」</template><template v-else> · 无口径</template>（留证，不覆盖）
        </div>
      </template>
      </div>
      </div>

      <!-- 原文与会话 -->
      <button class="vd-toggle vd-body-detail" @click="detailOpen[e.id] = !detailOpen[e.id]">{{ detailOpen[e.id] ? '▾ 收起原文与会话' : '▸ 查看新闻原文与会话' }}</button>
      <div v-if="detailOpen[e.id]" class="vd-detail">
        <template v-if="e.session_id">
          <button class="vd-link" @click="openChat(e.session_id)">💬 回看原会话并继续追问</button>
          <div class="vd-chip-sub" style="margin:4px 0 6px">session <code>{{ e.session_id }}</code></div>
        </template>
        <div v-else class="vd-chip-sub" style="margin-bottom:6px">该研判未关联会话</div>
        <div class="vd-excerpt">{{ e.news_excerpt || '（无原文摘要）' }}</div>
      </div>
      </div>
    </div>
    </template>
    </div>
    </div>
  </div>`,
};