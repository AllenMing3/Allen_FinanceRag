// FinRAG — verdict.js | 研判复盘台账：终局结算窗（主口径）+ 过程观察窗 · 行情参考 · 人工裁决 · 事件链 (Vue)
// 行情涨跌只作证据，判对/判错由人裁决；「无法判定/未发酵/被覆盖」不进命中率分母。
// 口径分列：新条目 caliber=terminal（裁决与统计锚终局窗），旧条目 reaction_v1（保留短期窗口径，零迁移）。
//
// 布局：「现在该做什么」行动条 → 裁决工作台（一次一条）→ 筛选 → 列表。
// 列表卡片默认只显一行摘要（方向/标题/幅度/状态/到期 + 主行动），点开看编号分段手风琴（默认只开①结论）；
// 统计与预测质量对账收进折叠区；事件关系（前情/后续/综合看法）仅作文字说明，不参与预测带计算；
// v3 单事件链模型（自动成链）：每条研判是独立影响段（不跨事件合成分组）；高影响（重大）事件为链头，
// 链头闭环周期内、事件链关系（增强/削弱/覆盖）归属于该链的一般/低影响事件自动并入该链（服务端派生 chain_id/chain_role/chain_end），链尾 = 链头闭环周期；
// 黑天鹅（LLM 判 + 人工可标 🌊）不开启链、不进统计，并触发熔断保护（在途重叠/保护期内新建条目熔断作废）。
// 单条卡片可 ✕ 隐藏（偏好存 localStorage，列表上方可一键恢复；纯展示偏好，不影响台账与命中率）；
// 🗑 废弃写入台账 deprecated 标记（保留原记录，不计入任何统计、不自动裁断、不注入分析，「已废弃」里可恢复）。
import { api, apiGet, apiDelete } from './api.js';
import { store, toast } from './store.js';
import { star50Magnitude, star50Decomposition, star50Sampling } from './render.js';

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
const STATUS_MAP = { pending: '窗口内', due: '已到期待裁决', reviewed: '已裁决', deprecated: '已废弃' };
const MARKET_MAP = { A: 'A股', HK: '港股', UNLISTED: '未上市', UNKNOWN: '未识别标的' };
// 重大性影响面（2026-12 拆墙）：llm_primary 纯语义口径无规则分，改用置信度 + 影响面展示
const MAT_SCOPE_MAP = { sector: '影响板块整体', industry: '影响细分赛道', company: '影响单一公司', unknown: '影响面未知' };
const FILTERS = [
  { status: 'all', label: '全部' },
  { status: 'due', label: '已到期待裁决' },
  { status: 'pending', label: '窗口内' },
  { status: 'reviewed', label: '已裁决' },
  { status: 'deprecated', label: '已废弃' },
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
    const manualOpen = reactive({});   // 机器预裁断确认前的「改判」展开态（默认折叠 5 按钮）
    const discardForm = reactive({});   // 卡片废弃原因输入（id → reason；undefined=未展开）
    const swanForm = reactive({});   // 黑天鹅标记依据输入（id → reason；undefined=未展开）
    const linkForm = reactive({});   // 手动关联前情表单（机器漏连时人补上）

    // ── 单条隐藏：卡片头部 ✕ 关掉这条，按条目 id 记住偏好（localStorage），列表上方可一键恢复 ──
    // 纯展示偏好：不改台账、不影响裁决与命中率统计，只是这条不再出现在列表与裁决流里。
    const HIDDEN_KEY = 'finrag-verdict-hidden';
    const hiddenIds = ref([]);
    try {
      const raw = JSON.parse(localStorage.getItem(HIDDEN_KEY) || '[]');
      if (Array.isArray(raw)) hiddenIds.value = raw.filter((x) => typeof x === 'string');
    } catch { /* 存储不可用或内容被污染：按未隐藏处理 */ }
    const persistHidden = () => { try { localStorage.setItem(HIDDEN_KEY, JSON.stringify(hiddenIds.value)); } catch { /* ignore */ } };
    const isHidden = (id) => hiddenIds.value.includes(id);
    // v3：黑天鹅 / 熔断作废条目（不计统计）只在「全部」里可见，不进待裁决/窗口内/已裁决筛选
    const isGuarded = (e) => !!(e && (e.is_black_swan || e.circuit_breaker));
    // 「全部」只展示有效研判（已废弃收进「已废弃」筛选，避免旧调试卡片干扰）；已废弃筛选只显废弃条目
    const visibleEntries = computed(() => entries.value.filter(e => !isHidden(e.id)
      && (status.value === 'deprecated'
        ? e.status === 'deprecated'
        : e.status !== 'deprecated' && (status.value === 'all' || !isGuarded(e)))));
    const hiddenCount = computed(() => entries.value.filter(e => isHidden(e.id)).length);
    function hideCard(id) {
      if (!isHidden(id)) { hiddenIds.value = [...hiddenIds.value, id]; persistHidden(); }
      if (focusId.value === id) focusId.value = null;
      toast('已隐藏这条研判，列表上方可一键恢复', 'info');
    }
    function restoreAll() {
      if (!hiddenIds.value.length) return;
      hiddenIds.value = [];
      persistHidden();
      toast('已恢复全部隐藏的研判', 'success');
    }

    // ── 卡片废弃（数据治理）：写台账 deprecated 标记；原记录保留，不计入任何统计，可恢复 ──
    function openDeprecate(id) { discardForm[id] = ''; }
    function cancelDeprecate(id) { delete discardForm[id]; }
    function confirmDeprecate(id) {
      const reason = (discardForm[id] || '').trim();
      return run(id, async () => {
        const d = await api(`/api/verdicts/${id}/deprecate`, { reason });
        if (d && d.detail) throw new Error(d.detail);
        delete discardForm[id];
        if (focusId.value === id) focusId.value = null;
        toast('已废弃这条研判：不计入统计与裁断，可在「已废弃」里恢复', 'success');
      });
    }
    function restoreDeprecated(id) {
      return run(id, async () => {
        const d = await apiDelete(`/api/verdicts/${id}/deprecate`);
        if (d && d.detail) throw new Error(d.detail);
        toast('已恢复这条研判：重新进入统计与裁断流程', 'success');
      });
    }

    // ── 黑天鹅（v3）：全球性/全行业系统性冲击 → 不开启链、不进统计，触发熔断保护 ──
    // 黑天鹅时在途重叠的预测与保护期内新建条目一律标「熔断作废」，直到下一条高影响事件重新开始
    function openBlackSwan(id) { swanForm[id] = ''; }
    function cancelBlackSwan(id) { delete swanForm[id]; }
    function confirmBlackSwan(id) {
      const reason = (swanForm[id] || '').trim();
      return run(id, async () => {
        const d = await api(`/api/verdicts/${id}/black-swan`, { reason });
        if (d && d.detail) throw new Error(d.detail);
        delete swanForm[id];
        toast('已标记黑天鹅：不开启链、不进统计，并触发熔断保护（在途重叠与保护期内新建条目标熔断作废，直到下一条高影响事件）', 'success');
      });
    }
    function unmarkBlackSwan(id) {
      return run(id, async () => {
        const d = await apiDelete(`/api/verdicts/${id}/black-swan`);
        if (d && d.detail) throw new Error(d.detail);
        toast('已取消黑天鹅标记：熔断保护随之解除，相关条目恢复参与统计', 'success');
      });
    }

    // ── 口径助手：终局口径（terminal）裁决与统计锚终局窗；旧条目（reaction_v1）行为不变 ──
    const isTerminal = (e) => !!e && e.caliber === 'terminal';
    const mainPhase = (e) => (isTerminal(e) ? 'fermentation' : 'reaction');
    const adjRef = (e) => (isTerminal(e) ? (e.ferment_price_ref || {}) : (e.price_ref || {}));
    const adjDue = (e) => (isTerminal(e)
      ? (e.terminal_due_at || e.ferment_due_at || e.due_at || '') : (e.due_at || ''));
    const adjCriteria = (e) => (isTerminal(e)
      ? ((e.fermentation || {}).criteria || '') : ((e.verification || {}).criteria || ''));

    // 到期条目先静默自动补当前口径行情（供机器预裁决，只补证据不写人工裁决），再读列表
    async function autoAdjudicate() {
      try {
        await api('/api/verdicts/auto-adjudicate', {});
      } catch { /* 静默：自动补行情失败不挡列表，仍可手动拉行情 */ }
    }

    async function load() {
      loading.value = true;
      error.value = '';
      try {
        const d = await apiGet(`/api/verdicts?status=${status.value}&limit=100`);
        entries.value = d.entries || [];
        summary.value = d.summary || {};
        store.verdictDue = summary.value.due || 0;
        for (const e of entries.value) {
          // 改窗口表单按口径取：终局条目改终局窗（自然日），旧条目改短期反应窗
          const term = isTerminal(e);
          const w = term ? (e.fermentation || {}) : (e.verification || {});
          forms[e.id] = {
            note: '',
            days: w.horizon_days || (term ? 30 : 5),
            type: term ? 'calendar' : (w.horizon_type === 'calendar' ? 'calendar' : 'trading'),
            criteria: w.criteria || '',
          };
        }
      } catch (e) {
        error.value = e.message;
        toast('读取研判台账失败: ' + e.message, 'error');
      }
      loading.value = false;
    }

    async function refreshAll() {
      await autoAdjudicate();
      await load();
    }

    function filter(s) { status.value = s; load(); }

    watch(() => store.verdictReload, refreshAll);
    onActivated(refreshAll);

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

    function fetchPriceRef(id, phase) {
      const e = entries.value.find(x => x.id === id) || {};
      const term = isTerminal(e);
      const ph = phase || mainPhase(e);
      const key = ph === 'fermentation' ? id + '_ferment' : id;
      fetching[key] = true;
      return run(id, async () => {
        const d = await api(`/api/verdicts/${id}/price-ref?phase=${ph}`, {});
        const p = d.price_ref || {};
        const src = p.data_source === 'mock' ? '（模拟数据）' : '';
        const label = ph === 'fermentation'
          ? (term ? '终局结算窗行情' : '发酵期行情')
          : (term ? '过程观察窗行情（不计对错）' : '指数验证');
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

    // ── 列表结构（v3 自动成链）：按链分组排序——同一链的卡片聚在一起，链头在前、成员按建档时间在后；
    //    待裁决浮顶（链内任一有效条目到期未裁即整组浮顶），其余按链头建档时间倒序 ──
    const chainLayout = computed(() => {
      const byKey = new Map();
      for (const e of visibleEntries.value) {
        const key = e.chain_id || e.id;
        let u = byKey.get(key);
        if (!u) { u = { key, cards: [], order: [], band: null }; byKey.set(key, u); }
        u.cards.push(e);
      }
      for (const u of byKey.values()) {
        u.cards.sort((a, b) => (a.created_at || '').localeCompare(b.created_at || '')
          || String(a.id).localeCompare(String(b.id)));
        const chain = u.cards.some((x) => x.chain_role === 'head' || x.chain_role === 'member');
        const headCard = u.cards.find((x) => x.chain_role === 'head') || null;
        const ref0 = headCard || (u.cards[0].chain_id
          ? (entries.value.find((x) => x.id === u.cards[0].chain_id) || u.cards[0]) : u.cards[0]);
        u.chain = chain;
        u.head = ref0;
        u.hasDue = u.cards.some((x) => x.status === 'due' && !x.review && !isGuarded(x));
        u.order = [...u.cards.filter((x) => x.chain_role === 'head'), ...u.cards.filter((x) => x.chain_role !== 'head')];
        if (chain) {
          u.band = {
            head: ref0, headHidden: !headCard,
            end: ref0.chain_end || '',
            members: u.cards.filter((x) => x.chain_role === 'member').length,
            hasDue: u.hasDue,
          };
        }
      }
      const units = [...byKey.values()].sort((a, b) => {
        const ad = a.hasDue ? 1 : 0, bd = b.hasDue ? 1 : 0;
        if (bd !== ad) return bd - ad;
        return (b.head.created_at || '').localeCompare(a.head.created_at || '')
          || String(b.head.id).localeCompare(String(a.head.id));
      });
      const ordered = [];
      const bandOf = {};
      const lastIds = new Set();
      for (const u of units) {
        u.order.forEach((e, i) => {
          ordered.push(e);
          if (i === 0 && u.band) bandOf[e.id] = u.band;
          if (u.chain && i === u.order.length - 1) lastIds.add(e.id);
        });
      }
      return { ordered, bandOf, lastIds };
    });
    const orderedEntries = computed(() => chainLayout.value.ordered);
    const chainBandOf = (e) => (e && chainLayout.value.bandOf[e.id]) || null;
    const isChainBlockEnd = (e) => !!(e && chainLayout.value.lastIds.has(e.id));
    const day = (s) => (s || '').slice(0, 10);

    // ── 串链引导：≥2 条且存在未串链条目时，顶部用大白话告诉用户怎么把同一件事的新闻串起来 ──
    // 「已串链」双向算：被别人当前情引用的那条也算在链上，不能拿它去催用户再串一次
    const linkedIds = computed(() => {
      const s = new Set();
      for (const e of visibleEntries.value) {
        if (e.chain && e.chain.related_verdict_id) { s.add(e.id); s.add(e.chain.related_verdict_id); }
        for (const l of (e.chain_links || [])) { s.add(e.id); s.add(l.id); }
      }
      return s;
    });
    const unlinkedCount = computed(() => visibleEntries.value.filter(e => !linkedIds.value.has(e.id)).length);
    const showChainHint = computed(() => visibleEntries.value.length >= 2 && unlinkedCount.value > 0);

    // ── 事件身份：topic 往往只是实体/关键词（「OpenAI」「美国」），同一天同实体会撞名分不清谁是谁；
    //    取新闻摘要首行做副名，卡片 / 关联标签 / 下拉 / 对账表一眼认出是哪条事件 ──
    const newsHead = (e, n = 32) => {
      const raw = String((e && e.news_excerpt) || '').replace(/[\u200b-\u200f\u202a-\u202e\ufeff]/g, '').trim();
      if (!raw) return '';
      const first = raw.split(/\r?\n/).map((s) => s.replace(/\s+/g, ' ').trim()).find(Boolean) || '';
      return first.length > n ? first.slice(0, n) + '…' : first;
    };
    const eventName = (e) => {
      if (!e) return '新闻研判';
      const topic = (e.topic || '').trim();
      const head = newsHead(e, 32);
      if (!head) return topic || e.id || '新闻研判';
      if (!topic) return head;
      // 摘要首句已含实体关键词就不重复前缀（如「OpenAI增长停滞」），否则「实体 · 摘要首句」
      return head.toLowerCase().includes(topic.toLowerCase()) ? head : `${topic} · ${head}`;
    };
    const circuitByLabel = (e) => {
      const s = entries.value.find((x) => x.id === (e && e.circuit_breaker_by));
      return s ? `${day(s.created_at)} ${eventName(s)}` : ((e && e.circuit_breaker_by) || '');
    };

    // ── 自动成链（服务端派生 chain_id / chain_role / chain_end）：高影响（重大）= 链头；
    //    链头闭环周期内、事件链关系（增强/削弱/覆盖）归属于该链的一般/低影响事件自动并入；链尾 = 链头闭环周期；黑天鹅/熔断作废不入链 ──
    const chainCount = computed(() => {
      const m = {};
      for (const e of entries.value) {
        if (e.chain_role === 'member' && e.chain_id) m[e.chain_id] = (m[e.chain_id] || 0) + 1;
      }
      return m;
    });
    const chainHeadOf = (e) => (e && e.chain_id ? (entries.value.find((x) => x.id === e.chain_id) || null) : null);

    // ── 手动关联/解除事件链（v3：关系仅作文字说明，不合并预测带）──
    const entryLabel = (e) => `${day(e.created_at)} ${eventName(e)}`;
    const entryLabelById = (id) => { const e = entries.value.find(x => x.id === id); return e ? entryLabel(e) : id; };
    const linkCandidates = (id) => visibleEntries.value.filter((x) => x.id !== id);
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

    function review(id, humanVerdict, fromMachine = false) {
      const note = (forms[id] || {}).note || '';
      const body = { human_verdict: humanVerdict, note: note.trim() };
      if (fromMachine) body.confirm_machine = true;
      return run(id, async () => {
        await api(`/api/verdicts/${id}/review`, body);
        delete reReview[id];
        delete manualOpen[id];
        const [label] = REVIEW_MAP[humanVerdict] || ['已裁决'];
        toast(fromMachine ? `已确认机器裁断：${label}` : `裁决已记录：${label}`, 'success');
      }).then(() => {
        // 工作台：裁决成功才自动跳下一条（失败留在原条，不静默前进）
        if (focusId.value !== id) return;
        const done = entries.value.find(x => x.id === id);
        if (!done || !done.review) return;
        const next = visibleEntries.value.find(e => !e.review && e.status !== 'deprecated' && !isGuarded(e) && e.id !== id);
        if (next) focusOn(next.id);
        else { focusId.value = null; toast('当前列表已全部裁决完成', 'success'); }
      });
    }

    // 一键确认机器预裁决建议：后端 review 留 machine_confirmed 痕
    function confirmMachine(id) {
      const e = entries.value.find(x => x.id === id) || {};
      const v = machineVerdictOf(e);
      if (!v) { toast('当前没有可确认的机器裁断', 'info'); return; }
      return review(id, v, true);
    }

    function saveWindow(id) {
      const f = forms[id] || {};
      const e = entries.value.find(x => x.id === id) || {};
      const term = isTerminal(e);
      const min = term ? 30 : 1, max = term ? 30 : 60;
      const days = parseInt(f.days, 10);
      if (!days || days < min || days > max) { toast(`窗口天数须为 ${min}-${max} 的整数`, 'error'); return; }
      return run(id, async () => {
        const d = await api(`/api/verdicts/${id}/window`, {
          horizon_days: days,
          horizon_type: term ? 'calendar' : (f.type || 'trading'),
          criteria: (f.criteria || '').trim(),
          target: term ? 'terminal' : 'observation',
        });
        const entry = d.entry || {};
        toast(`${term ? '终局窗' : '窗口'}已更新，到期日 ${entry.terminal_due_at || entry.due_at || ''}`, 'success');
      });
    }

    // 新旧快照兼容：旧 price_ref 是个股口径（无 index_code），新的是指数主口径
    const isIndexRef = (p) => !!(p && p.index_code);
    const winComplete = (p) => p.window_complete !== undefined ? p.window_complete
      : (p.trading_days_covered || 0) >= (p.horizon_days || 0);
    const fmtPct = (v) => `${(v || 0) > 0 ? '+' : ''}${v}`;

    const reviewMeta = (v) => REVIEW_MAP[v] || ['已裁决', 'var(--text2)'];
    const chainMeta = (r) => CHAIN_MAP[r] || [r || '关联', 'var(--text2)'];

    // ── 机器预裁决：后端按现有行情/预测/事件链裁断一次给建议（纯派生），人只需确认或改判 ──
    const machineOf = (e) => (e && e.machine_review) || null;
    const machineVerdictOf = (e) => (machineOf(e) || {}).verdict || null;
    const machineShort = (e) => {
      if (!e || e.review || e.status === 'deprecated' || isGuarded(e)) return null;
      const v = machineVerdictOf(e);
      return v ? { text: `🤖 机器裁断：${reviewMeta(v)[0]}`, color: reviewMeta(v)[1] } : null;
    };
    const machineReadyCount = computed(() => visibleEntries.value.filter(e => e.status === 'due' && !e.review && machineVerdictOf(e)).length);

    // ── 统计按口径分列：终局累计口径（新）与旧短期窗口径的窗口长度、幅度量级都不同，不混算 ──
    const byCal = computed(() => summary.value.by_caliber || {});
    const termStat = computed(() => byCal.value.terminal || {});
    const legacyStat = computed(() => byCal.value.reaction_v1 || {});
    const statGroups = computed(() => [
      { key: 'terminal', label: '终局累计口径', color: 'var(--ok)', stat: termStat.value },
      { key: 'reaction_v1', label: '旧短期窗口径', color: 'var(--text2)', stat: legacyStat.value },
    ].filter(g => (g.stat.total || 0) > 0));
    const hitRateOf = (s) => (s || {}).hit_rate == null ? '—' : `${(s.hit_rate * 100).toFixed(0)}%`;
    const rateSubOf = (s) => (s || {}).hit_rate == null ? '尚无明确裁决'
      : `${s.correct || 0}/${(s.correct || 0) + (s.wrong || 0)} 明确裁决`;

    // ── 预测质量对账：概率校准（Brier/可靠性分箱）+ 幅度区间命中（后端按口径算好，零编造）──
    const magStatOf = (s) => (s || {}).magnitude || {};
    const calibOf = (s) => (s || {}).calibration || {};
    const hasMagOf = (s) => (magStatOf(s).n || 0) > 0;
    const hasCalibOf = (s) => { const c = calibOf(s); return (c.n_hit || 0) > 0 || (c.n_move || 0) > 0; };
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

    // ── 里程碑对账 + 手段 breakdown：后端按口径聚合好，前端只渲染（零编造）──
    const MEANS_DIMS = [
      { key: 'kb', label: 'KB 佐证', buckets: { hit: 'KB 命中', abstain: '零命中弃权', no_trace: '无 trace（旧版）' } },
      { key: 'confidence', label: '置信度档', buckets: { high: '高', medium: '中', low: '低', unknown: '未给' } },
      { key: 'event', label: '事件类型', buckets: { no_trace: '无 trace（旧版）' } },
      { key: 'grade', label: '强度档', buckets: { major: '重大', moderate: '温和', minor: '轻微', unknown: '未给' } },
      { key: 'degraded', label: 'LLM 幅度', buckets: { full: '齐全', degraded: '降级（仅规则）' } },
      { key: 'news_lag', label: '新闻时效', buckets: { d0: '当日发生', d1_3: '滞后 1-3 天', d4_20: '滞后 4-20 天', gt20: '超 20 天（旧闻）', unknown: '未给线索（旧版）' } },
      { key: 'news_hedge', label: '对冲式投放', buckets: { none: '常规披露', mild: '疑似对冲/托市', strong: '明显对冲/托市', unknown: '未评估（旧版）' } },
      { key: 'chain', label: '事件链关系', buckets: { reinforce: '增强前情', weaken: '削弱前情', override: '覆盖前情', independent: '独立（判无关）', none: '未关联（旧版/无）' } },
      { key: 'chain_role', label: '成链角色', buckets: { head: '⛓ 链头（高影响）', member: '⛓ 链成员', none: '独立（不成链）' } },
    ];
    const meansRows = (s, dim) => ((s || {}).by_means || {})[dim] || [];
    const bucketLabel = (dim, key) => {
      const d = MEANS_DIMS.find(x => x.key === dim);
      return (d && d.buckets[key]) || key;
    };
    // 地域对比：国内/国际来源的利好占比与战绩（后端按口径聚合，前端只渲染）
    const REGION_LABELS = { domestic: '国内源', international: '国际源', unlabeled: '未标注（旧版）' };
    const regionRows = (s) => ((s || {}).by_region || {}).rows || [];
    const regionLabel = (key) => REGION_LABELS[key || 'unlabeled'] || key;
    // 行情分档对比：建档时行情（20日±10%）分桶战绩 + 上涨市回调判别胜率
    const REGIME_LABELS = { up: '📈 单边上涨', range: '〰️ 常规震荡', down: '📉 单边下跌', unknown: '❓ 未知（旧版/数据不足）' };
    const regimeRows = (s) => ((s || {}).by_regime || {}).rows || [];
    const regimeLabel = (key) => REGIME_LABELS[key || 'unknown'] || key;
    // 量价定性对比（2026-12-29）：建档时量价标签（放量上攻/缩量阴跌…）分桶战绩
    const volumeRows = (s) => ((s || {}).by_volume || {}).rows || [];
    const volumeLabel = (key) => (key === 'unknown' ? '❓ 未记录（旧版/数据不足）' : key);
    // 建议仓位档对比（2026-12 方案 A）：建档时 position_plan 建议仓位分档战绩
    const positionRows = (s) => ((s || {}).by_position || {}).rows || [];
    const positionLabel = (key) => (key === 'unknown' ? '❓ 未记录（旧版/数据不足）' : key);
    const TREND_VIEW_LABELS = { pullback: '↩️ 回调·二次启动', reversal: '⚠️ 趋势反转', uncertain: '❓ 证据不足' };
    const milestoneRows = (s) => {
      const m = (s || {}).milestones || {};
      const rows = [];
      if (m.reaction) rows.push({ key: 'reaction', label: '👁 过程观察窗', stat: m.reaction, note: '数据化区间命中率，无人工裁决' });
      if (m.terminal) rows.push({ key: 'terminal', label: '🏁 终局结算窗', stat: m.terminal, note: '预测与裁决主口径' });
      return rows;
    };

    // ── 手段构成卡：建档时落盘的 judgment_trace（旧条目无 trace 诚实降级）──
    const traceOf = (e) => e.judgment_trace || null;
    const traceWeights = (e) => {
      const t = traceOf(e);
      if (!t) return null;
      const w = t.weights || {};
      return {
        kb: Math.round((w.kb || 0) * 100),
        rule: Math.round(((t.rule || {}).weight || 0) * 100),
        llm: Math.round(((t.llm || {}).weight || 0) * 100),
        abstain: !!w.kb_abstain,
      };
    };
    const fmtRange = (r) => Array.isArray(r) && r.length === 2 ? r[0] + '% ~ ' + r[1] + '%' : '缺失';
    // 幅度可归因分解（2026-12）：事件项 α + 市场项 g；旧条目无 decomposition 返回 null（不补造）
    const decompOf = (e) => star50Decomposition(e && e.star50_impact);
    // 多次取样明细（2026-12 开诚布公）：各次独立取样区间 + 中位数综合结果；旧条目无字段返回 null
    const samplingOf = (e) => star50Sampling(e && e.star50_impact);

    // ── 列表瘦身：卡片默认只显一行摘要，点开才看详情 ──
    const cardOpen = reactive({});
    const statsOpen = ref(false);
    // 展开体编号分段手风琴：默认只开①当时怎么判，技术明细/改窗口按需展开（信息减负）
    const secOpen = reactive({});
    const toggleSec = (id, sec) => { const k = id + ':' + sec; secOpen[k] = !secOpen[k]; };
    const secIsOpen = (id, sec) => sec === 'verdict' ? secOpen[id + ':' + sec] !== false : !!secOpen[id + ':' + sec];
    const toggleCard = (id) => { cardOpen[id] = !cardOpen[id]; };
    function expandAll(v) { visibleEntries.value.forEach(e => { cardOpen[e.id] = v; }); }

    // ── 裁决工作台：一次一条，当时判断 vs 客观证据 vs 裁决按钮同屏 ──
    const focusId = ref(null);
    const focusEntry = computed(() => visibleEntries.value.find(e => e.id === focusId.value) || null);
    const focusIdx = computed(() => visibleEntries.value.findIndex(e => e.id === focusId.value));
    const todoCount = computed(() => visibleEntries.value.filter(e => e.status === 'due' && !e.review && !isGuarded(e)).length);
    const reviewedCount = computed(() => (summary.value.correct || 0) + (summary.value.wrong || 0)
      + (summary.value.inconclusive || 0) + (summary.value.unfermented || 0) + (summary.value.superseded || 0));
    // 终局口径条目的终局窗就是裁决窗（已计入待裁决），这里只统计旧口径的独立发酵窗
    const fermentDueCount = computed(() => visibleEntries.value.filter(e =>
      !isTerminal(e) && !e.review && e.ferment_days_left != null && e.ferment_days_left <= 0).length);
    const consoleSub = computed(() => {
      const parts = [`窗口内 ${summary.value.pending || 0} 条`, `已裁决 ${reviewedCount.value} 条`,
        `终局口径命中率 ${hitRateOf(termStat.value)}`];
      if (machineReadyCount.value) parts.unshift(`🤖 机器已预裁断 ${machineReadyCount.value} 条，待你确认`);
      return parts.join(' · ');
    });
    // 主行动按钮文案：到期条目一眼可见数量
    const reviewBtnLabel = computed(() => (todoCount.value > 0 ? `⚖️ 立即裁决（${todoCount.value} 条到期）` : '⚖️ 立即裁决'));
    function focusOn(id) {
      focusId.value = id;
      nextTick(() => {
        const el = document.getElementById('vd-focus');
        if (el) el.scrollIntoView({ behavior: 'smooth', block: 'start' });
      });
    }
    function startReview() {
      const t = visibleEntries.value.find(e => e.status === 'due' && !e.review && !isGuarded(e))
        || visibleEntries.value.find(e => !e.review && e.status !== 'deprecated' && !isGuarded(e));
      if (!t) { toast('当前列表没有待裁决的研判', 'info'); return; }
      focusOn(t.id);
    }
    function stepFocus(d) {
      const n = focusIdx.value + d;
      if (n >= 0 && n < visibleEntries.value.length) focusId.value = visibleEntries.value[n].id;
    }
    function closeFocus() { focusId.value = null; }
    const filterCount = (s) => {
      // v3：「全部」= 计入统计的有效条目 + 黑天鹅 + 熔断作废（后两者在「全部」可见但不计统计）
      if (s === 'all') return (summary.value.total || 0) + (summary.value.black_swan || 0) + (summary.value.circuit_breaker || 0);
      if (s === 'due') return summary.value.due || 0;
      if (s === 'pending') return summary.value.pending || 0;
      if (s === 'deprecated') return summary.value.deprecated || 0;
      return reviewedCount.value;
    };
    // 工作台证据区：已拉行情 / 未拉 / 不可用，三态都给下一步动作
    const refState = (p) => (p && p.available) ? 'ok' : p ? 'na' : 'none';
    // 证据块按口径排序：终局条目先看终局窗，短期反应窗降为过程观察（不计对错）；旧条目顺序不变
    const evidenceBlocks = (e) => {
      const term = isTerminal(e);
      const obs = {
        key: 'reaction', phase: 'reaction', ref: e.price_ref || null, busyKey: e.id, unit: '交易日',
        title: term ? '👁 过程观察窗' : '📈 短期反应窗',
        sub: term ? '只看市场是否即时定价，不计对错' : '',
        empty: term ? '尚未拉取——可选：看市场是否即时定价（不作为对错口径）'
          : '尚未拉取——裁决前先拉一次，才有客观对照',
        btn: term ? '拉取观察窗行情' : '拉取指数涨跌',
      };
      const fer = {
        key: 'fermentation', phase: 'fermentation', ref: e.ferment_price_ref || null,
        busyKey: e.id + '_ferment', unit: '自然日',
        title: term ? '🏁 终局结算窗' : '🌱 发酵窗',
        sub: term ? '预测与裁决主口径' : '',
        empty: term ? '尚未拉取——终局窗到期后拉一次，才是裁决的客观对照'
          : '发酵窗到期后拉指数涨跌，看影响是否真正兑现',
        btn: term ? '拉取终局窗行情' : '拉取发酵期行情',
      };
      return e.fermentation ? (term ? [fer, obs] : [obs, fer]) : [obs];
    };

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
    const dueText = (e) => leftText(e.days_left || 0);   // days_left 后端已按口径取裁决窗
    const fermentText = (e) => leftText(e.ferment_days_left || 0);
    const priceShort = (e) => {
      const p = adjRef(e);
      if (!p || !p.available) return null;
      return {
        text: `${isTerminal(e) ? '🏁' : '📈'} ${fmtPct(p.change_pct)}%${winComplete(p) ? '' : ' · 窗口未走完'}`,
        up: (p.change_pct || 0) > 0,
        mock: p.data_source === 'mock',
      };
    };
    // 主行动：未裁决 → 一律进工作台裁决（到期且有机器预裁断时一键确认/改判）；已裁决/已废弃 → 展开详情
    const cardAct = (e) => {
      if (cardOpen[e.id]) return { label: '▾ 收起', kind: 'ghost' };
      if (e.status === 'deprecated' || isGuarded(e)) return { label: '▸ 详情', kind: 'ghost' };
      if (!e.review) {
        return (e.status === 'due' && machineVerdictOf(e))
          ? { label: '🤖 确认裁断', kind: 'primary' }
          : { label: '⚖️ 裁决', kind: 'primary' };
      }
      return { label: '▸ 详情', kind: 'ghost' };
    };
    function runCardAct(e) {
      const a = cardAct(e);
      if (a.kind === 'primary') focusOn(e.id);
      else toggleCard(e.id);
    }

    return {
      status, entries, orderedEntries, chainBandOf, isChainBlockEnd, summary, loading, error, forms, detailOpen, reReview, busy, fetching, linkForm, manualOpen, discardForm, swanForm,
      load, refreshAll, filter, fetchPriceRef, review, confirmMachine, saveWindow, reviewMeta, chainMeta, jumpTo,
      openDeprecate, confirmDeprecate, cancelDeprecate, restoreDeprecated,
      openBlackSwan, cancelBlackSwan, confirmBlackSwan, unmarkBlackSwan, isGuarded, circuitByLabel, chainCount, chainHeadOf,
      machineOf, machineVerdictOf, machineShort, machineReadyCount,
      isTerminal, mainPhase, adjRef, adjDue, adjCriteria, evidenceBlocks,
      entryLabel, entryLabelById, linkCandidates, openLink, submitLink, unlink, eventName, newsHead,
      isIndexRef, winComplete, fmtPct, unlinkedCount, showChainHint, linkedIds,
      statGroups, termStat, legacyStat, hitRateOf, rateSubOf,
      magStatOf, calibOf, hasMagOf, hasCalibOf, fmt2, pct, brierHint, biasText,
      MEANS_DIMS, meansRows, bucketLabel, milestoneRows, traceOf, traceWeights, fmtRange, decompOf, samplingOf,
      regionRows, regionLabel, regimeRows, regimeLabel, volumeRows, volumeLabel,
      positionRows, positionLabel, TREND_VIEW_LABELS,
      FILTERS, STATUS_MAP, MARKET_MAP, MAT_SCOPE_MAP, CHAIN_MAP,
      cardOpen, statsOpen, toggleCard, day, filterCount, refState,
      secOpen, toggleSec, secIsOpen, expandAll,
      oneLine, magShort, dueText, fermentText, priceShort, cardAct, runCardAct,
      focusId, focusEntry, focusIdx, todoCount, consoleSub, reviewBtnLabel, fermentDueCount,
      focusOn, startReview, stepFocus, closeFocus,
      visibleEntries, hiddenCount, hideCard, restoreAll,
    };
  },
  template: `
  <div class="panel active vd-root">
    <div class="panel-header">
      <h2>研判复盘 <button class="btn btn-secondary btn-xs" style="margin-left:8px" @click="refreshAll">刷新</button></h2>
      <p>到期看证据，你确认或改判 · 行情涨跌 ≠ 判断对错 · 「无法判定 / 未发酵 / 被覆盖」不计入命中率</p>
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
        <button class="btn btn-primary vd-console-go" :disabled="!visibleEntries.some(e => !e.review && e.status !== 'deprecated' && !isGuarded(e))" @click="startReview">{{ reviewBtnLabel }}</button>
        <button class="vd-mini-btn" :class="{ active: statsOpen }" @click="statsOpen = !statsOpen">📐 统计与质量对账</button>
      </div>
    </div>

    <div v-if="showChainHint" class="vd-chain-hint">💡 自动成链无需手工：高影响事件是链头，链头闭环周期内、事件链关系（增强/削弱/覆盖）归属于该链的一般/低影响事件自动并入（独立/无链关系不并入）。还有 <b>{{ unlinkedCount }}</b> 条未手动标注事件关系：同一件事的进展可在较新那条卡片上点「🔗 关联前情」（关系仅作文字说明，不合并预测带）。</div>

    <!-- 裁决工作台：一次一条，当时判断 / 客观证据 / 裁决按钮同屏，判完自动跳下一条 -->
    <div v-if="focusEntry" id="vd-focus" class="vd-focus">
      <div class="vd-focus-head">
        <span class="vd-focus-title">⚖️ 裁决工作台</span>
        <span class="vd-focus-progress">{{ focusIdx + 1 }} / {{ visibleEntries.length }}</span>
        <span v-if="focusEntry.is_black_swan" class="vd-v3-badge vd-v3-swan">🌊 黑天鹅</span>
        <span v-else-if="focusEntry.circuit_breaker" class="vd-v3-badge vd-v3-circuit">⛔ 熔断作废</span>
        <span v-else class="vd-status" :class="'vd-status-' + focusEntry.status">{{ STATUS_MAP[focusEntry.status] || focusEntry.status }}</span>
        <span v-if="focusEntry.chain_role === 'head'" class="vd-v3-badge vd-v3-start" :title="'链头：高影响（重大）事件开启自动成链，链尾 = 链头闭环周期 ' + (focusEntry.chain_end || '—')">⛓ 链头</span>
        <span v-else-if="focusEntry.chain_role === 'member'" class="vd-v3-badge vd-v3-start" :title="'链成员：链头闭环周期内经事件链关系（增强/削弱/覆盖）归属于该链'">⛓ 链成员</span>
        <span class="vd-focus-spacer"></span>
        <button class="vd-mini-btn" @click="cardOpen[focusEntry.id] = true; jumpTo(focusEntry.id)">详情与改窗口</button>
        <button class="vd-mini-btn" :disabled="focusIdx <= 0" @click="stepFocus(-1)">← 上一条</button>
        <button class="vd-mini-btn" :disabled="focusIdx >= visibleEntries.length - 1" @click="stepFocus(1)">下一条 →</button>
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
          <div class="vd-focus-topic">{{ eventName(focusEntry) }}</div>
          <div class="vd-focus-meta">研判于 {{ day(focusEntry.created_at) }} · 标的 {{ focusEntry.target_name || '无明确标的' }} · <template v-if="isTerminal(focusEntry)">终局窗 {{ (focusEntry.fermentation || {}).horizon_days || 30 }} 自然日 · 到期 {{ day(adjDue(focusEntry)) }}</template><template v-else>窗口 {{ (focusEntry.verification || {}).horizon_days || 5 }} {{ (focusEntry.verification || {}).horizon_type === 'calendar' ? '自然日' : '交易日' }} · 到期 {{ day(focusEntry.due_at) }}<template v-if="focusEntry.due_is_estimate">（近似）</template></template></div>
          <div class="vd-focus-criteria">
            <template v-if="isTerminal(focusEntry)">
              <div class="vd-focus-criteria-label">🏁 终局到期看什么（累计兑现 · 主口径）</div>
              <div>{{ adjCriteria(focusEntry) || '模型未给判据——按你自己的判据裁决，也可在详情里补一句' }}</div>
            </template>
            <template v-else>
              <div class="vd-focus-criteria-label">🎯 到期看什么</div>
              <div>{{ (focusEntry.verification || {}).criteria || '模型未给口径——按你自己的判据裁决，也可在详情里补一句' }}</div>
            </template>
          </div>
          <div v-if="focusEntry.verdict_reasoning" class="vd-focus-reason">🧭 {{ focusEntry.verdict_reasoning }}</div>
          <div v-if="focusEntry.chain || (focusEntry.chain_links && focusEntry.chain_links.length)" class="vd-focus-chain">
            <template v-if="focusEntry.chain">
              🔗 前情 <span class="vd-chain-tag" :style="{ color: chainMeta(focusEntry.chain.relation)[1], borderColor: chainMeta(focusEntry.chain.relation)[1] }">{{ chainMeta(focusEntry.chain.relation)[0] }}</span>
              <button class="vd-link" @click="jumpTo(focusEntry.chain.related_verdict_id)">{{ entryLabelById(focusEntry.chain.related_verdict_id) }}</button>
            </template>
            <template v-for="l in (focusEntry.chain_links || [])" :key="l.id">
              🔗 后续 <span class="vd-chain-tag" :style="{ color: chainMeta(l.relation)[1], borderColor: chainMeta(l.relation)[1] }">{{ chainMeta(l.relation)[0] }}</span>
              <button class="vd-link" @click="jumpTo(l.id)">{{ entryLabelById(l.id) }}</button>
            </template>
            <div v-if="focusEntry.chain && focusEntry.chain.combined_view" class="vd-focus-combined">🧩 综合看法：{{ focusEntry.chain.combined_view }}</div>
          </div>
          <div v-else-if="linkedIds.has(focusEntry.id)" class="vd-focus-linked">🔗 其他研判在「前情」中引用了这条（关系仅作说明）</div>
          <div v-if="!focusEntry.chain && !linkedIds.has(focusEntry.id)" class="vd-focus-link">
            <div v-if="linkForm[focusEntry.id]" class="vd-chain-manual vd-link-inline" @click.stop>
              <select class="input vd-link-target" v-model="linkForm[focusEntry.id].target">
                <option value="" disabled>① 选更早的前情研判</option>
                <option v-for="c in linkCandidates(focusEntry.id)" :key="c.id" :value="c.id">{{ entryLabel(c) }}</option>
              </select>
              <select class="input vd-link-relation" v-model="linkForm[focusEntry.id].relation">
                <option value="reinforce">② 增强前事件</option>
                <option value="weaken">② 削弱前事件</option>
                <option value="override">② 覆盖前事件</option>
                <option value="independent">② 相关但独立</option>
              </select>
              <input class="input vd-link-reason" v-model="linkForm[focusEntry.id].reason" placeholder="③ 一句话说明关系（可选）" />
              <button class="btn btn-secondary btn-xs" :disabled="busy[focusEntry.id]" @click="submitLink(focusEntry.id)">确认关联</button>
              <button class="vd-toggle" @click="delete linkForm[focusEntry.id]">取消</button>
            </div>
            <button v-else class="vd-chain-cta" title="这条是某条旧研判的后续？关联前情作文字说明（不合并预测带）" @click="openLink(focusEntry.id)">🔗 关联前情<span class="vd-chain-cta-sub">这条是某条旧研判的后续？</span></button>
          </div>
        </div>

        <div class="vd-focus-col">
          <div class="vd-focus-sec">② 实际怎么走 <span class="vd-chip-sub">客观证据，不等于对错</span></div>
          <div v-for="b in evidenceBlocks(focusEntry)" :key="b.key" class="vd-evi" :class="{ 'vd-evi-ferment': b.key === 'fermentation' }">
            <div class="vd-evi-head">
              <span>{{ b.title }}（{{ (b.ref || {}).index_name || '科创50' }}）<template v-if="b.sub"> · <span class="vd-chip-sub">{{ b.sub }}</span></template></span>
              <span v-if="refState(b.ref) === 'ok'" class="vd-price-num" :class="(b.ref.change_pct || 0) > 0 ? 'vd-price-up' : 'vd-price-down'">{{ fmtPct(b.ref.change_pct) }}%</span>
              <span v-if="(b.ref || {}).data_source === 'mock'" class="vd-src vd-src-mock">模拟数据</span>
              <span v-else-if="(b.ref || {}).data_source === 'user_feed'" class="vd-src vd-src-feed">每日数据</span>
            </div>
            <template v-if="refState(b.ref) === 'ok'">
              <div class="vd-evi-line">{{ day(b.ref.base_date) }} 收盘 {{ b.ref.base_close }} → {{ day(b.ref.last_date) }} 收盘 {{ b.ref.last_close }} · 覆盖 {{ b.ref.trading_days_covered }}/{{ b.ref.horizon_days }} {{ b.unit }}<span v-if="!winComplete(b.ref)" class="vd-evi-warn"> · 窗口未走完</span></div>
              <div v-if="b.ref.magnitude_check" class="vd-evi-line">🎯 预期 [{{ b.ref.magnitude_check.expected[0] }}, {{ b.ref.magnitude_check.expected[1] }}]% · 实际 {{ fmtPct(b.ref.magnitude_check.actual) }}%
                <span :style="{ color: b.ref.magnitude_check.in_range ? 'var(--ok)' : 'var(--warn)' }">{{ b.ref.magnitude_check.in_range ? '✅ 落在区间' : '⚠️ 超出区间（偏差 ' + b.ref.magnitude_check.deviation_pp + 'pp）' }}</span>
              </div>
              <div v-if="b.ref.magnitude_check_excess" class="vd-evi-line">β 超额 {{ fmtPct(b.ref.excess_pct) }}%（剔除{{ (b.ref.benchmark || {}).index_name }}同窗 {{ fmtPct((b.ref.benchmark || {}).change_pct) }}%）
                <span :style="{ color: b.ref.magnitude_check_excess.in_range ? 'var(--ok)' : 'var(--warn)' }">{{ b.ref.magnitude_check_excess.in_range ? '✅ 落在区间' : '⚠️ 超出区间（偏差 ' + b.ref.magnitude_check_excess.deviation_pp + 'pp）' }}</span>
              </div>
              <div class="vd-evi-line">方向{{ b.ref.direction_match === true ? '一致' : b.ref.direction_match === false ? '不一致' : '—' }}<template v-if="b.ref.stock_ref && b.ref.stock_ref.available"> · 📊 个股辅助 {{ fmtPct(b.ref.stock_ref.change_pct) }}%</template></div>
              <button class="vd-mini-btn" :disabled="busy[focusEntry.id]" @click="fetchPriceRef(focusEntry.id, b.phase)">刷新行情</button>
            </template>
            <template v-else>
              <div class="vd-evi-na">{{ b.ref ? (b.ref.reason || '指数行情不可用') : b.empty }}</div>
              <button class="vd-mini-btn vd-mini-primary" :disabled="busy[focusEntry.id]" @click="fetchPriceRef(focusEntry.id, b.phase)">{{ fetching[b.busyKey] ? '⏳ 拉取中...' : b.btn }}</button>
            </template>
          </div>
        </div>
      </div>

      <div class="vd-focus-decide">
        <div class="vd-focus-sec">③ 你的裁决 <span class="vd-chip-sub">「无法判定/未发酵/被覆盖」不计入命中率</span></div>
        <div v-if="isGuarded(focusEntry)" class="vd-focus-pending">
          <template v-if="focusEntry.is_black_swan">🌊 黑天鹅事件：不开启链、不进统计，并已触发熔断保护——黑天鹅时在途重叠的预测与保护期内新建的条目一律标「熔断作废」，直到下一条高影响事件（重大）重新开始。可在下方列表卡片里取消标记。</template>
          <template v-else>⛔ 熔断作废（黑天鹅{{ circuitByLabel(focusEntry) ? '「' + circuitByLabel(focusEntry) + '」' : '' }}后的在途重叠/保护期新建）：不进统计、不自动裁断，无需也不可裁决。</template>
        </div>
        <template v-else>
        <div v-if="!focusEntry.review && focusEntry.status === 'pending'" class="vd-focus-pending">⏳ {{ isTerminal(focusEntry) ? '终局结算窗' : '窗口' }}还没走完：现在裁决算「提前判」，也会计入命中率。不确定的话先拉行情看走势，或等到期再判。</div>
        <div v-if="focusEntry.review && !reReview[focusEntry.id]" class="vd-focus-done">
          已裁决：<strong :style="{ color: reviewMeta(focusEntry.review.human_verdict)[1] }">{{ reviewMeta(focusEntry.review.human_verdict)[0] }}</strong>
          <span v-if="focusEntry.review.machine_confirmed" class="vd-machine-tag">🤖 机器预裁已确认</span>
          <span v-if="focusEntry.review.note"> · 📝 {{ focusEntry.review.note }}</span>
          <button class="vd-mini-btn" @click="reReview[focusEntry.id] = true">改判</button>
        </div>
        <template v-else>
          <!-- 机器预裁决建议：按已有行情+预测自动裁断一次，人只需确认（或展开手动改判） -->
          <div v-if="!focusEntry.review && machineVerdictOf(focusEntry) && !manualOpen[focusEntry.id]" class="vd-machine">
            <div class="vd-machine-head">
              <span class="vd-machine-tag">🤖 机器预裁决</span>
              <strong :style="{ color: reviewMeta(machineVerdictOf(focusEntry))[1] }">{{ reviewMeta(machineVerdictOf(focusEntry))[0] }}</strong>
              <span class="vd-chip-sub">已按当前口径行情与预测依据自动裁断一次，请你确认</span>
            </div>
            <div class="vd-machine-reason">{{ machineOf(focusEntry).reason }}</div>
            <div class="vd-focus-note-row">
              <input class="input" v-model="forms[focusEntry.id].note" placeholder="确认备注（可选）" />
              <button class="btn btn-primary btn-xs" :disabled="busy[focusEntry.id]" @click="confirmMachine(focusEntry.id)">✅ 确认机器裁断</button>
              <button class="vd-mini-btn" @click="manualOpen[focusEntry.id] = true">✏️ 改判（手动选择）</button>
            </div>
          </div>
          <template v-else>
            <div v-if="!focusEntry.review && focusEntry.status === 'due' && machineOf(focusEntry) && !machineVerdictOf(focusEntry)" class="vd-machine vd-machine-none">
              <span class="vd-machine-tag">🤖 机器裁断</span> {{ machineOf(focusEntry).reason }}
            </div>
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
              <button v-if="!focusEntry.review && machineVerdictOf(focusEntry)" class="vd-mini-btn" @click="manualOpen[focusEntry.id] = false">← 回到机器裁断</button>
            </div>
          </template>
        </template>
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
        <div v-if="summary.deprecated" class="vd-chip">已废弃（不计统计）<strong>{{ summary.deprecated }}</strong></div>
        <div v-if="summary.black_swan" class="vd-chip">黑天鹅（不计统计）<strong>{{ summary.black_swan }}</strong></div>
        <div v-if="summary.circuit_breaker" class="vd-chip">熔断作废（不计统计）<strong>{{ summary.circuit_breaker }}</strong></div>
        <div v-for="g in statGroups" :key="'hr-' + g.key" class="vd-chip vd-chip-rate">{{ g.label }}命中率<strong>{{ hitRateOf(g.stat) }}</strong><span class="vd-chip-sub">{{ rateSubOf(g.stat) }}</span></div>
      </div>

      <div class="vd-note">
        <div><b>📐 预测质量对账</b> <span class="vd-chip-sub">按口径分列、新旧不混算；只统计已兑现样本；概率与幅度均取自建档当时的判断</span></div>
        <div v-for="g in statGroups" :key="g.key" style="margin-top:8px">
          <div><b :style="{ color: g.color }">{{ g.label }}</b> <span class="vd-chip-sub">{{ g.stat.total || 0 }} 条建档 · {{ g.stat.reviewed || 0 }} 条已裁决 · 命中率 {{ hitRateOf(g.stat) }}</span></div>
          <div v-if="hasMagOf(g.stat)" class="vd-price-detail">
            <b>幅度区间</b>：{{ magStatOf(g.stat).n }} 条窗口走完 · 落在预期区间 <strong>{{ pct(magStatOf(g.stat).in_range_rate) }}</strong>（{{ magStatOf(g.stat).n_in_range }}/{{ magStatOf(g.stat).n }}）
            <template v-if="magStatOf(g.stat).n_bias"> · 实际 vs 预期中值 <strong>{{ fmt2(magStatOf(g.stat).bias_pct) }}pp</strong> {{ biasText(magStatOf(g.stat).bias_pct) }}</template>
            <template v-if="magStatOf(g.stat).excess_n"> · β超额口径 <strong>{{ pct(magStatOf(g.stat).excess_in_range_rate) }}</strong>（n={{ magStatOf(g.stat).excess_n }}）<template v-if="magStatOf(g.stat).excess_bias_pct != null"> · 偏差 {{ fmt2(magStatOf(g.stat).excess_bias_pct) }}pp</template></template>
            <template v-if="magStatOf(g.stat).median_width_pp != null"> · 区间宽度中位 {{ magStatOf(g.stat).median_width_pp }}pp vs 实际幅度中位 {{ magStatOf(g.stat).median_actual_abs_pct }}pp</template>
            <span v-if="magStatOf(g.stat).n_mock" style="color:var(--warn)"> · 其中 {{ magStatOf(g.stat).n_mock }} 条为模拟数据，不当真实校准</span>
          </div>
          <div v-else class="vd-price-detail">幅度对账：还没有「窗口走完 + 已拉行情」的样本——到期后拉一次该口径的行情即可积累。</div>

          <div v-if="hasCalibOf(g.stat)" class="vd-price-detail">
            <template v-if="calibOf(g.stat).n_hit"><b>方向概率</b>：{{ calibOf(g.stat).n_hit }} 条已裁决 · Brier <strong>{{ fmt2(calibOf(g.stat).brier_hit) }}</strong>（{{ brierHint(calibOf(g.stat).brier_hit, calibOf(g.stat).n_hit) }}）</template>
            <template v-if="calibOf(g.stat).n_move"> · 大波动概率 Brier {{ fmt2(calibOf(g.stat).brier_move) }}（n={{ calibOf(g.stat).n_move }}）</template>
            <div v-if="(calibOf(g.stat).reliability_hit || []).length" class="vd-price-detail">
              可靠性：<span v-for="b in calibOf(g.stat).reliability_hit" :key="b.range" style="margin-right:10px">预测 {{ b.range }} → 实际 {{ pct(b.observed_rate) }}（n={{ b.n }}）</span>
            </div>
          </div>
          <div v-else class="vd-price-detail">概率校准：还没有「已裁决 + 建档带概率」的样本——裁决后自动累积。</div>

          <!-- 里程碑对账：每个观察窗的数据化区间命中率（自动累积，不等人工裁决） -->
          <div class="vd-price-detail vd-milestones">
            <b>🚩 里程碑对账</b> <span class="vd-chip-sub">到了某个窗，历史区间命中率如何</span>
            <div v-for="mr in milestoneRows(g.stat)" :key="mr.key" class="vd-milestone-row">
              {{ mr.label }}：已到窗 <strong>{{ mr.stat.reached }}</strong> 条 · 采样 <strong>{{ mr.stat.n }}</strong> 条
              <template v-if="mr.stat.n"> · 区间命中率 <strong>{{ pct(mr.stat.in_range_rate) }}</strong>（{{ mr.stat.n_in_range }}/{{ mr.stat.n }}）
                <template v-if="mr.stat.n_bias"> · 偏差 {{ fmt2(mr.stat.bias_pct) }}pp {{ biasText(mr.stat.bias_pct) }}</template>
                <template v-if="mr.stat.excess_n"> · β超额 {{ pct(mr.stat.excess_in_range_rate) }}（n={{ mr.stat.excess_n }}）</template>
                <span v-if="mr.stat.n_mock" style="color:var(--warn)"> · 含 {{ mr.stat.n_mock }} 条模拟</span>
              </template>
              <span v-else class="vd-chip-sub"> · 尚无样本——到窗后拉一次该窗行情即可积累</span>
              <span class="vd-chip-sub"> · {{ mr.note }}</span>
            </div>
          </div>
          <!-- 手段 breakdown：建档时用了哪些手段 × 事后战绩，优化方向的直接读数 -->
          <div class="vd-price-detail vd-means-stats">
            <b>🧰 手段 breakdown</b> <span class="vd-chip-sub">裁决命中率 = 判对/(判对+判错)；区间命中率只统计窗口走完样本；无样本灰显</span>
            <div v-for="dim in MEANS_DIMS" :key="dim.key" class="vd-means-row">
              <span class="vd-means-dim">{{ dim.label }}</span>
              <span v-for="r in meansRows(g.stat, dim.key)" :key="r.key" class="vd-means-bucket">
                {{ bucketLabel(dim.key, r.key) }} <b>{{ r.n }}</b> 条<template v-if="r.reviewed"> · 裁决 <strong>{{ pct(r.hit_rate) }}</strong></template><template v-if="r.mag_n"> · 区间 {{ pct(r.in_range_rate) }}（n={{ r.mag_n }}）</template><span v-if="!r.reviewed && !r.mag_n" class="vd-chip-sub"> 样本不足</span>
              </span>
            </div>
          </div>
          <!-- 地域对比：国内 vs 国际来源的利好占比与战绩，量化国内利好偏向 -->
          <div class="vd-price-detail vd-means-stats">
            <b>🌏 地域对比</b> <span class="vd-chip-sub">国内 vs 国际来源：利好占比 + 命中率；旧条目未标注单列；无样本灰显</span>
            <div class="vd-means-row">
              <span class="vd-means-dim">新闻地域</span>
              <span v-for="r in regionRows(g.stat)" :key="r.key" class="vd-means-bucket">
                {{ regionLabel(r.key) }} <b>{{ r.n }}</b> 条<template v-if="r.n"> · 利好 <strong>{{ pct(r.bullish_ratio) }}</strong></template><template v-if="r.reviewed"> · 裁决 <strong>{{ pct(r.hit_rate) }}</strong></template><template v-if="r.mag_n"> · 区间 {{ pct(r.in_range_rate) }}（n={{ r.mag_n }}）</template><span v-if="!r.n" class="vd-chip-sub"> 样本不足</span>
              </span>
            </div>
          </div>
          <!-- 行情分档对比：上涨/常规/下跌分桶战绩，量化「下跌市新闻影响多有限」+ 回调判别胜率 -->
          <div class="vd-price-detail vd-means-stats">
            <b>🌡 行情分档对比</b> <span class="vd-chip-sub">建档时行情（20日±10%）：下跌市新闻影响多有限 + 上涨市回调判别胜率；窗内漂移=终局窗末档位≠建档档 / 有窗末分档样本；旧条目未知单列</span>
            <div class="vd-means-row">
              <span class="vd-means-dim">行情分档</span>
              <span v-for="r in regimeRows(g.stat)" :key="r.key" class="vd-means-bucket">
                {{ regimeLabel(r.key) }} <b>{{ r.n }}</b> 条<template v-if="r.n"> · 利好 <strong>{{ pct(r.bullish_ratio) }}</strong></template><template v-if="r.reviewed"> · 裁决 {{ pct(r.hit_rate) }}</template><template v-if="r.dir_n"> · 方向 {{ pct(r.dir_hit_rate) }}（n={{ r.dir_n }}）</template><template v-if="r.bull_n"> · 利好实际中位 <strong>{{ fmt2(r.bull_actual_median_pct) }}%</strong>（n={{ r.bull_n }}）</template><template v-if="r.mag_n"> · 区间 {{ pct(r.in_range_rate) }}（n={{ r.mag_n }}）</template><template v-if="r.excess_n"> · β超额 {{ pct(r.excess_in_range_rate) }}（n={{ r.excess_n }}）</template><template v-if="r.tv_n"> · 回调判别 {{ pct(r.tv_hit_rate) }}（n={{ r.tv_n }}）</template><template v-if="r.end_n"> · 窗内漂移 {{ r.migrated_n }}/{{ r.end_n }}</template><span v-if="!r.n" class="vd-chip-sub"> 样本不足</span>
              </span>
            </div>
          </div>
          <!-- 量价定性对比：建档时量能×价格 9 象限定性分桶战绩（2026-12-29） -->
          <div class="vd-price-detail vd-means-stats">
            <b>🧭 量价定性对比</b> <span class="vd-chip-sub">建档时 5日均量 vs 前20日均量方向 × 同窗涨跌：给量能因子校准攒样本；旧条目未记录单列</span>
            <div class="vd-means-row">
              <span class="vd-means-dim">量价定性</span>
              <span v-for="r in volumeRows(g.stat)" :key="r.key" class="vd-means-bucket">
                {{ volumeLabel(r.key) }} <b>{{ r.n }}</b> 条<template v-if="r.n"> · 利好 <strong>{{ pct(r.bullish_ratio) }}</strong></template><template v-if="r.reviewed"> · 裁决 {{ pct(r.hit_rate) }}</template><template v-if="r.dir_n"> · 方向 {{ pct(r.dir_hit_rate) }}（n={{ r.dir_n }}）</template><template v-if="r.bull_n"> · 利好实际中位 <strong>{{ fmt2(r.bull_actual_median_pct) }}%</strong>（n={{ r.bull_n }}）</template><template v-if="r.mag_n"> · 区间 {{ pct(r.in_range_rate) }}（n={{ r.mag_n }}）</template><template v-if="r.excess_n"> · β超额 {{ pct(r.excess_in_range_rate) }}（n={{ r.excess_n }}）</template><span v-if="!r.n" class="vd-chip-sub"> 样本不足</span>
              </span>
            </div>
          </div>
          <!-- 建议仓位档对比：建档时 position_plan 建议仓位档位分桶战绩（2026-12 方案 A） -->
          <div class="vd-price-detail vd-means-stats">
            <b>🎯 建议仓位档对比</b> <span class="vd-chip-sub">建档时建议仓位（ATR 止损 + 风险预算 + 量能/K线修正）分档战绩：给仓位定标校准攒样本；旧条目未记录单列</span>
            <div class="vd-means-row">
              <span class="vd-means-dim">建议仓位</span>
              <span v-for="r in positionRows(g.stat)" :key="r.key" class="vd-means-bucket">
                {{ positionLabel(r.key) }} <b>{{ r.n }}</b> 条<template v-if="r.reviewed"> · 裁决 {{ pct(r.hit_rate) }}</template><template v-if="r.dir_n"> · 方向 {{ pct(r.dir_hit_rate) }}（n={{ r.dir_n }}）</template><template v-if="r.mag_n"> · 区间 {{ pct(r.in_range_rate) }}（n={{ r.mag_n }}）</template><template v-if="r.excess_n"> · β超额 {{ pct(r.excess_in_range_rate) }}（n={{ r.excess_n }}）</template><template v-if="r.avg_position_pct != null"> · 均仓位 {{ r.avg_position_pct }}% / 止损 {{ r.avg_stop_pct }}%</template><span v-if="!r.n" class="vd-chip-sub"> 样本不足</span>
              </span>
            </div>
          </div>
        </div>
        <div v-if="!statGroups.length" class="vd-price-detail">台账暂无样本。</div>
      </div>
    </div>

    <div class="vd-filters">
      <button v-for="f in FILTERS" :key="f.status" class="vd-filter" :class="{ active: status === f.status }" @click="filter(f.status)">{{ f.label }}<span class="vd-filter-n">{{ filterCount(f.status) }}</span></button>
    </div>

    <div v-if="visibleEntries.length || hiddenCount" class="vd-list-tools">
      <span class="vd-chip-sub">共 {{ visibleEntries.length }} 条<template v-if="hiddenCount"> · 已隐藏 {{ hiddenCount }} 条（纯展示，可恢复）</template></span>
      <span class="vd-story-spacer"></span>
      <button v-if="hiddenCount" class="vd-mini-btn" @click="restoreAll">↺ 恢复隐藏</button>
      <button class="vd-mini-btn" @click="expandAll(true)">全部展开</button>
      <button class="vd-mini-btn" @click="expandAll(false)">全部收起</button>
    </div>

    <loading-box :show="loading" text="正在读取研判台账..."></loading-box>
    <div v-if="error" class="vd-price-na">❌ 读取台账失败：{{ error }}</div>

    <empty-state v-if="!loading && !visibleEntries.length && !error" icon="🎯"
      :text="hiddenCount ? '已隐藏 ' + hiddenCount + ' 条研判' : (status === 'deprecated' ? '没有已废弃的研判' : (status === 'all' ? '台账还没有研判记录' : '该状态下没有记录'))"
      :hint="hiddenCount ? '隐藏只是不再显示，台账与命中率不受影响' : (status === 'deprecated' ? '在「全部」里对前期调试试错、无意义的旧卡片点 🗑 废弃，废弃后不计入统计，可随时恢复' : '在「深度分析」解读一条重大新闻，结论会自动建档并给出终局结算窗（非重大不建档）')"></empty-state>
    <div v-if="!loading && !visibleEntries.length && hiddenCount" style="text-align:center;margin-top:8px">
      <button class="vd-mini-btn" @click="restoreAll">↺ 恢复全部隐藏</button>
    </div>

    <template v-for="e in orderedEntries" :key="e.id">
    <!-- 链组头带：链头 + 链尾（链头闭环周期）+ 成员数；下方依次是链头主卡与带竖轨缩进的成员卡 -->
    <div v-if="chainBandOf(e)" class="vd-chain-band" :class="{ 'vd-chain-band-due': chainBandOf(e).hasDue }">
      <span class="vd-chain-band-k">⛓ 自动成链</span>
      <span class="vd-chain-band-head"><template v-if="!chainBandOf(e).headHidden">链头 {{ day(chainBandOf(e).head.created_at) }} · {{ eventName(chainBandOf(e).head) }}</template><template v-else>链头不在当前筛选列表（切到「全部」查看链头卡）</template></span>
      <span class="vd-chain-band-end">链尾（链头闭环周期）{{ chainBandOf(e).end || '—' }}</span>
      <span class="vd-chain-band-n">{{ chainBandOf(e).members ? '链成员 ' + chainBandOf(e).members + ' 条' : '暂无一般影响事件并入' }}</span>
    </div>
    <div :id="'vd-' + e.id" class="vd-card" :class="{ 'vd-card-due': e.status === 'due' && !e.review && !isGuarded(e), 'vd-card-reviewed': !!e.review, 'vd-card-deprecated': e.status === 'deprecated', 'vd-card-open': cardOpen[e.id], 'vd-card-focus': focusId === e.id, 'vd-card-guarded': isGuarded(e), 'vd-card-chain-head': e.chain_role === 'head', 'vd-card-chain-member': e.chain_role === 'member', 'vd-card-chain-last': isChainBlockEnd(e) }">
      <div class="vd-card-head" @click="toggleCard(e.id)">
        <span class="vd-caret" :class="{ 'vd-caret-open': cardOpen[e.id] }">▸</span>
        <verdict-badge :value="e.verdict"></verdict-badge>
        <span class="vd-card-title" :title="eventName(e)">{{ eventName(e) }}</span>
        <span v-if="e.is_black_swan" class="vd-v3-badge vd-v3-swan" title="黑天鹅：全球性/全行业系统性冲击，不开启链、不进统计，并触发熔断保护">🌊 黑天鹅</span>
        <span v-else-if="e.circuit_breaker" class="vd-v3-badge vd-v3-circuit" title="熔断作废：黑天鹅时在途重叠或保护期内新建，不进统计、不自动裁断">⛔ 熔断作废</span>
        <span v-else-if="e.chain_role === 'head'" class="vd-v3-badge vd-v3-start" :title="'链头：高影响（重大）事件开启自动成链，链尾 = 链头闭环周期 ' + (e.chain_end || '—')">⛓ 链头<template v-if="chainCount[e.id]"> · {{ chainCount[e.id] }} 条</template></span>
        <span v-else-if="e.chain_role === 'member'" class="vd-v3-badge vd-v3-start" :title="'链成员：链头闭环周期内经事件链关系（增强/削弱/覆盖）归属于该链（链尾 ' + (e.chain_end || '—') + '）'">⛓ 链成员</span>
        <span v-else-if="e.chain_start" class="vd-v3-badge vd-v3-start" title="链起点：高影响（重大）事件开启一条独立预测链">⛓ 链起点</span>
        <span v-if="e.status === 'deprecated'" class="vd-status vd-status-deprecated" title="已废弃：保留原始记录，不计入任何统计、不自动裁断、不注入分析">🗑 已废弃</span>
        <template v-else>
          <span v-if="e.review" class="vd-card-result" :style="{ color: reviewMeta(e.review.human_verdict)[1] }">{{ reviewMeta(e.review.human_verdict)[0] }}</span>
          <span v-else-if="isGuarded(e)" class="vd-v3-guard-tag">{{ e.is_black_swan ? '不计统计' : '不计统计 · 已作废' }}</span>
          <span v-else class="vd-status" :class="'vd-status-' + e.status">{{ STATUS_MAP[e.status] || e.status }}</span>
          <span v-if="e.review && e.review.machine_confirmed" class="vd-machine-tag" title="人工一键确认了机器预裁决建议">🤖 机器预裁已确认</span>
        </template>
        <button class="vd-card-act" :class="'vd-card-act-' + cardAct(e).kind" :disabled="busy[e.id]" @click.stop="runCardAct(e)">{{ cardAct(e).label }}</button>
        <template v-if="e.status === 'deprecated'">
          <button class="vd-mini-btn vd-card-restore" title="恢复这条研判：摘掉废弃标记，重新进入统计与裁断流程" :disabled="busy[e.id]" @click.stop="restoreDeprecated(e.id)">↺ 恢复</button>
        </template>
        <template v-else>
          <button v-if="e.is_black_swan" class="vd-mini-btn vd-card-swan-off" title="取消黑天鹅标记：熔断保护随之解除，相关条目恢复参与统计" :disabled="busy[e.id]" @click.stop="unmarkBlackSwan(e.id)">🌊 取消黑天鹅</button>
          <button v-else class="vd-mini-btn vd-icon-btn vd-card-swan" title="标记黑天鹅（全球性/全行业系统性冲击）：不开启链、不进统计，并对在途重叠与保护期内条目触发熔断作废" @click.stop="openBlackSwan(e.id)">🌊</button>
          <button class="vd-mini-btn vd-icon-btn vd-card-deprecate" title="废弃这条卡片：前期调试试错样本不再计入统计，保留原记录可恢复" @click.stop="openDeprecate(e.id)">🗑</button>
          <button class="vd-mini-btn vd-icon-btn vd-card-hide" title="隐藏这条卡片：不再出现在列表与裁决流，列表上方可一键恢复；不影响台账与命中率" @click.stop="hideCard(e.id)">✕</button>
        </template>
      </div>
      <div v-if="linkForm[e.id]" class="vd-chain-manual vd-link-inline" @click.stop>
        <select class="input vd-link-target" v-model="linkForm[e.id].target">
          <option value="" disabled>① 选更早的前情研判</option>
          <option v-for="c in linkCandidates(e.id)" :key="c.id" :value="c.id">{{ entryLabel(c) }}</option>
        </select>
        <select class="input vd-link-relation" v-model="linkForm[e.id].relation">
          <option value="reinforce">② 增强前事件</option>
          <option value="weaken">② 削弱前事件</option>
          <option value="override">② 覆盖前事件</option>
          <option value="independent">② 相关但独立</option>
        </select>
        <input class="input vd-link-reason" v-model="linkForm[e.id].reason" placeholder="③ 一句话说明关系（可选）" @keyup.enter="submitLink(e.id)" />
        <button class="btn btn-secondary btn-xs" :disabled="busy[e.id]" @click="submitLink(e.id)">确认关联</button>
        <button class="vd-toggle" @click="delete linkForm[e.id]">取消</button>
      </div>
      <div v-if="discardForm[e.id] !== undefined" class="vd-discard-row" @click.stop>
        <input class="input" v-model="discardForm[e.id]" placeholder="废弃原因（可选）：例如 前期算法调试期样本 / 口径已过时" @keyup.enter="confirmDeprecate(e.id)" />
        <button class="btn btn-secondary btn-xs" :disabled="busy[e.id]" @click.stop="confirmDeprecate(e.id)">确认废弃</button>
        <button class="vd-mini-btn" @click.stop="cancelDeprecate(e.id)">取消</button>
      </div>
      <div v-if="swanForm[e.id] !== undefined" class="vd-discard-row vd-swan-row" @click.stop>
        <input class="input" v-model="swanForm[e.id]" placeholder="黑天鹅依据（可选）：为何是全球性/全行业系统性冲击" @keyup.enter="confirmBlackSwan(e.id)" />
        <button class="btn btn-secondary btn-xs" :disabled="busy[e.id]" @click.stop="confirmBlackSwan(e.id)">确认标记黑天鹅</button>
        <button class="vd-mini-btn" @click.stop="cancelBlackSwan(e.id)">取消</button>
      </div>
      <div v-if="!cardOpen[e.id]" class="vd-card-sub">
        <span v-if="magShort(e)" class="vd-card-mag" :style="{ color: magShort(e).color }" :title="magShort(e).title">{{ magShort(e).text }}</span>
        <span>🗓 {{ day(e.created_at) }} 研判 → {{ day(adjDue(e)) }} {{ isTerminal(e) ? '终局到期' : '到期' }}</span>
        <span v-if="!e.review && e.status !== 'deprecated' && !isGuarded(e)" class="vd-due-left">{{ dueText(e) }}</span>
        <span v-if="machineShort(e)" class="vd-card-machine" :style="{ color: machineShort(e).color }" :title="(machineOf(e) || {}).reason">{{ machineShort(e).text }}</span>
        <span v-if="priceShort(e)" class="vd-card-price" :class="priceShort(e).up ? 'vd-price-up' : 'vd-price-down'">{{ priceShort(e).text }}<template v-if="priceShort(e).mock"> · 模拟</template></span>
        <span v-if="!isTerminal(e) && e.fermentation && !e.review && !isGuarded(e) && e.ferment_days_left != null" class="vd-card-ferment">🌱 发酵窗{{ fermentText(e) }}</span>
        <span v-if="e.chain_role !== 'member' && e.chain" class="vd-card-chain">🔗 {{ chainMeta(e.chain.relation)[0] }}前情 <button class="vd-link" @click.stop="jumpTo(e.chain.related_verdict_id)">{{ entryLabelById(e.chain.related_verdict_id) }}</button></span>
        <span v-else-if="e.chain_role !== 'member' && linkedIds.has(e.id)" class="vd-card-chain vd-card-chain-muted" title="其他研判在「前情」中引用了这条（关系仅作说明，不合并预测带）">🔗 已关联其他研判</span>
        <button v-else-if="e.chain_role !== 'member' && e.status !== 'deprecated' && !linkForm[e.id]" class="vd-chain-cta vd-card-link-cta" title="这条是某条旧研判的后续？关联前情作文字说明（不合并预测带）" @click.stop="openLink(e.id)">🔗 关联前情</button>
        <span v-if="e.chain_role === 'head' && e.chain_end" class="vd-card-chain">⛓ 链头 · 自动成链{{ chainCount[e.id] ? ' ' + chainCount[e.id] + ' 条' : '（暂无并入）' }} · 链尾 {{ e.chain_end }}</span>
        <span class="vd-card-crit">{{ isTerminal(e) ? '🏁' : '🎯' }} {{ oneLine(adjCriteria(e)) || '口径未给，详情里可补' }}</span>
      </div>

      <div v-if="cardOpen[e.id]" class="vd-card-body">
      <div v-if="e.status === 'deprecated'" class="vd-deprecated-note">
        <span>🗑 已废弃（{{ (e.deprecated || {}).deprecated_at || '' }}）{{ (e.deprecated || {}).reason ? '：' + e.deprecated.reason : '（未填原因）' }} · 保留原始记录，不计入任何统计、不自动补行情/机器裁断、不注入分析</span>
        <button class="vd-mini-btn" :disabled="busy[e.id]" @click.stop="restoreDeprecated(e.id)">↺ 恢复</button>
      </div>
      <div v-if="e.is_black_swan" class="vd-guard-note vd-swan-note">🌊 黑天鹅（{{ (e.black_swan || {}).source === 'human' ? '人工标记' : 'LLM 判定' }} · {{ (e.black_swan || {}).marked_at || '' }}）{{ (e.black_swan || {}).reason ? '：' + e.black_swan.reason : '（未填依据）' }} · 不开启链、不进统计；已触发熔断保护（在途重叠与保护期内新条目作废，直到下一条高影响事件）</div>
      <div v-if="e.circuit_breaker" class="vd-guard-note vd-circuit-note">⛔ 熔断作废：受黑天鹅「{{ circuitByLabel(e) || '—' }}」熔断保护（在途重叠或保护期内新建），不进统计、不自动裁断、不注入分析</div>
      <!-- 编号分段手风琴：①当时怎么判默认展开，②行情证据/③技术明细/④裁决与改窗口按需展开（信息减负，数据都在） -->
      <div class="vd-sec">
        <div class="vd-sec-head" @click="toggleSec(e.id, 'verdict')">
          <span class="vd-caret" :class="{ 'vd-caret-open': secIsOpen(e.id, 'verdict') }">▸</span>① 当时怎么判
          <span class="vd-chip-sub">方向 · 幅度 · 到期判据</span>
        </div>
        <div v-show="secIsOpen(e.id, 'verdict')" class="vd-sec-body">
      <div class="vd-body-badges">
        <confidence-badge :value="e.confidence"></confidence-badge>
        <star50-chip :imp="e.star50_impact"></star50-chip>
      </div>
      <div class="vd-meta">
        研判于 {{ day(e.created_at) }} · 标的 {{ e.target_name || '无明确标的' }}<template v-if="e.ts_code"> <code>{{ e.ts_code }}</code></template>
        · <template v-if="isTerminal(e)">终局窗 {{ (e.fermentation || {}).horizon_days || 30 }} 自然日 · 到期 <code>{{ adjDue(e) || '' }}</code></template><template v-else>窗口 {{ (e.verification || {}).horizon_days || 5 }} {{ (e.verification || {}).horizon_type === 'calendar' ? '自然日' : '交易日' }} · 到期 <code>{{ e.due_at || '' }}</code></template>
        <template v-if="!e.review && !isGuarded(e)"> · <span class="vd-due-left">{{ dueText(e) }}</span></template>
        <template v-if="e.materiality && e.materiality.score != null"> · 重大性 <strong>{{ e.materiality.score }}/{{ e.materiality.threshold }}</strong></template>
        <template v-else-if="e.materiality && e.materiality.confidence"> · 重大性 <strong>置信 {{ e.materiality.confidence }}</strong><template v-if="e.materiality.impact_scope"> · {{ MAT_SCOPE_MAP[e.materiality.impact_scope] || e.materiality.impact_scope }}</template></template>
        <template v-if="e.degraded"> · <span style="color:var(--warn)">降级解析</span></template>
        <div class="vd-meta-sub">
          <span :style="{ color: isTerminal(e) ? 'var(--ok)' : 'var(--text3)' }">{{ isTerminal(e) ? '🏁 终局口径' : '🕰 旧短期口径' }}</span>
          · 🌏 {{ regionLabel(e.source_region) }}
          · 🌡 {{ regimeLabel(e.market_regime) }}
          <template v-if="e.volume_price && e.volume_price.label"> · 🧭 {{ e.volume_price.label }}（量能 {{ e.volume_price.volume_trend }} / 价格 {{ e.volume_price.price_dir }}）</template>
          <template v-if="e.trend_view && e.trend_view.stance"> · {{ TREND_VIEW_LABELS[e.trend_view.stance] || e.trend_view.stance }}</template>
        </div>
        <div class="vd-meta-sub" v-if="e.chain_role === 'head' || e.chain_role === 'member'">
          ⛓ <template v-if="e.chain_role === 'head'">链头（高影响事件）：开启自动成链，链头闭环周期内、事件链关系（增强/削弱/覆盖）归属于该链的一般/低影响事件自动并入；链尾 = 链头闭环周期 <strong>{{ e.chain_end || '—' }}</strong><template v-if="chainCount[e.id]">，当前已并入 {{ chainCount[e.id] }} 条</template></template>
          <template v-else>链成员：链头闭环周期内经事件链关系（增强/削弱/覆盖）归属于该链 · 链头 <button class="vd-link" @click="jumpTo(e.chain_id)">{{ chainHeadOf(e) ? day(chainHeadOf(e).created_at) + ' ' + eventName(chainHeadOf(e)) : e.chain_id }}</button> · 链尾 {{ e.chain_end || '—' }}</template>
        </div>
      </div>

      <div class="vd-criteria">
        <template v-if="isTerminal(e)">
          <div class="vd-criteria-label">🏁 终局到期判据（累计兑现 · 主口径）</div>
          <template v-if="adjCriteria(e)">{{ adjCriteria(e) }}</template>
          <span v-else class="vd-criteria-empty">模型未给具体判据，可在下方补一句「到期看什么才算兑现」</span>
          <div v-if="(e.fermentation || {}).basis" class="vd-chip-sub" style="margin-top:4px">为什么这么久：{{ e.fermentation.basis }}</div>
          <div v-if="(e.fermentation || {}).source === 'default'" class="vd-chip-sub" style="margin-top:4px">终局窗为系统默认（模型未给），建议按事件落地节奏调整</div>
          <div v-if="(e.fermentation || {}).source === 'user'" class="vd-chip-sub" style="margin-top:4px">终局窗/判据已由你手动调整</div>
          <div class="vd-criteria-label" style="margin-top:6px">👁 过程观察窗（只看市场是否即时定价，不计对错）</div>
          <template v-if="(e.verification || {}).criteria">{{ e.verification.criteria }}</template>
          <span v-else class="vd-criteria-empty">模型未给观察口径</span>
        </template>
        <template v-else>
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
        </template>
      </div>

      <div v-if="e.verdict_reasoning" class="vd-reason">🧭 {{ e.verdict_reasoning }}</div>
        </div>
      </div>

      <div class="vd-sec">
        <div class="vd-sec-head" @click="toggleSec(e.id, 'action')">
          <span class="vd-caret" :class="{ 'vd-caret-open': secIsOpen(e.id, 'action') }">▸</span>② 实际怎么走
          <span class="vd-chip-sub">行情只作证据 · 裁决在④段或工作台</span>
        </div>
        <div v-show="secIsOpen(e.id, 'action')" class="vd-sec-body">
      <!-- 行情参考按口径排序：终局条目先看终局窗（主口径，做幅度对照），短期反应窗降为过程观察 -->
      <div v-for="b in evidenceBlocks(e)" :key="b.key" class="vd-price" :class="{ 'vd-price-ferment': b.key === 'fermentation' }">
        <div v-if="fetching[b.busyKey]" class="vd-busy">⏳ 正在拉取{{ b.title }}科创50指数行情...</div>
        <template v-else-if="b.ref && b.ref.available">
          <div class="vd-price-head">{{ b.title }}（{{ isIndexRef(b.ref) ? (b.ref.index_name || '科创50') + ' · 研判日 → ' + (winComplete(b.ref) ? '窗口末' : '最新') : '个股 · 旧快照' }}）<template v-if="b.sub"> · <span class="vd-chip-sub">{{ b.sub }}</span></template>
            <span class="vd-price-num" :class="(b.ref.change_pct || 0) > 0 ? 'vd-price-up' : 'vd-price-down'">{{ fmtPct(b.ref.change_pct) }}%</span>
            <span v-if="b.ref.data_source === 'mock'" class="vd-src vd-src-mock">模拟数据</span>
            <span v-else-if="b.ref.data_source === 'user_feed'" class="vd-src vd-src-feed">每日数据</span>
            <span v-if="b.ref.direction_match === true" class="vd-match">方向一致 · 仅参考</span>
            <span v-else-if="b.ref.direction_match === false" class="vd-match">方向不一致 · 仅参考</span>
          </div>
          <div v-if="b.ref.magnitude_check" class="vd-price-detail">🎯 预期幅度 <strong>[{{ b.ref.magnitude_check.expected[0] }}, {{ b.ref.magnitude_check.expected[1] }}]%</strong> · 实际 <strong>{{ fmtPct(b.ref.magnitude_check.actual) }}%</strong>
            <span v-if="b.ref.magnitude_check.in_range" style="color:var(--ok)">✅ 落在预期区间</span>
            <span v-else style="color:var(--warn)">⚠️ 超出预期区间（偏差 {{ b.ref.magnitude_check.deviation_pp }} 个百分点）</span>
          </div>
          <div v-if="b.ref.magnitude_check_excess" class="vd-price-detail">β 超额 <strong>{{ fmtPct(b.ref.excess_pct) }}%</strong>（剔除{{ (b.ref.benchmark || {}).index_name }}同窗漂移 {{ fmtPct((b.ref.benchmark || {}).change_pct) }}%，与原始口径分列）
            <span v-if="b.ref.magnitude_check_excess.in_range" style="color:var(--ok)">✅ 落在预期区间</span>
            <span v-else style="color:var(--warn)">⚠️ 超出预期区间（偏差 {{ b.ref.magnitude_check_excess.deviation_pp }} 个百分点）</span>
          </div>
          <div class="vd-price-detail">{{ b.ref.base_date || '' }} 收盘 {{ b.ref.base_close }} → {{ b.ref.last_date || '' }} 收盘 {{ b.ref.last_close }}
            · 真实覆盖 {{ b.ref.trading_days_covered }} 个交易日（窗口 {{ b.ref.horizon_days }} {{ b.unit }}）
            <template v-if="!winComplete(b.ref)"> · <span style="color:var(--warn)">窗口尚未走完</span></template>
            · 拉取于 {{ b.ref.fetched_at || '' }}
          </div>
          <div v-if="b.ref.stock_ref" class="vd-price-detail">📊 个股辅助（{{ b.ref.stock_ref.target_name || e.target_name || '标的' }}）：
            <template v-if="b.ref.stock_ref.available"><span :class="(b.ref.stock_ref.change_pct || 0) > 0 ? 'vd-price-up' : 'vd-price-down'">{{ fmtPct(b.ref.stock_ref.change_pct) }}%</span>（{{ b.ref.stock_ref.base_date }} → {{ b.ref.stock_ref.last_date }}）</template>
            <span v-else class="vd-price-na">{{ b.ref.stock_ref.reason || '不可用' }}</span>
          </div>
          <div class="vd-price-detail">⚖️ {{ b.ref.note || '行情仅供参考，不等于判断对错' }}</div>
          <button class="btn btn-secondary btn-xs" style="margin-top:6px" :disabled="busy[e.id]" @click="fetchPriceRef(e.id, b.phase)">刷新行情</button>
        </template>
        <template v-else>
          <div class="vd-price-head">{{ b.title }} <span class="vd-price-na">{{ b.ref ? '不可用' : '尚未拉取' }}</span></div>
          <div class="vd-price-na">{{ b.ref ? (b.ref.reason || '指数行情不可用') : b.empty }}</div>
          <button class="btn btn-secondary btn-xs" style="margin-top:6px" :disabled="busy[e.id]" @click="fetchPriceRef(e.id, b.phase)">{{ b.ref ? '重试拉取' : b.btn }}</button>
        </template>
      </div>
        </div>
      </div>

      <div class="vd-sec">
        <div class="vd-sec-head" @click="toggleSec(e.id, 'tech')">
          <span class="vd-caret" :class="{ 'vd-caret-open': secIsOpen(e.id, 'tech') }">▸</span>③ 技术明细 · 事件关系
          <span class="vd-chip-sub">手段构成 / 幅度流水线 / 前情后续说明，按需展开</span>
        </div>
        <div v-show="secIsOpen(e.id, 'tech')" class="vd-sec-body">
      <div class="vd-meta">
        <span style="color:var(--text3)">[{{ MARKET_MAP[e.market] || e.market }}]</span>
        <template v-if="e.materiality && e.materiality.event_label"> · 事件「{{ e.materiality.event_label }}」</template>
        <template v-if="e.next_node && e.next_node.in_days"> · 下一节点 <strong>{{ e.next_node.in_days }} {{ e.next_node.horizon_type === 'calendar' ? '自然日' : '交易日' }}后</strong><template v-if="e.next_node.event">（{{ e.next_node.event }}）</template></template>
        <template v-if="isTerminal(e) && e.verification"> · 👁 过程观察窗 {{ e.verification.horizon_days || 5 }} {{ e.verification.horizon_type === 'calendar' ? '自然日' : '交易日' }} · 到期 <code>{{ e.due_at || '' }}</code>（不计对错）</template>
        <template v-else-if="e.fermentation"> · 🌱 发酵窗 {{ e.fermentation.horizon_days }} 自然日 · 到期 <code>{{ e.ferment_due_at || '' }}</code><template v-if="!e.review && e.ferment_days_left != null">（{{ fermentText(e) }}）</template></template>
        <template v-if="e.due_is_estimate"> · 交易日近似</template>
      </div>
      <!-- 手段构成：建档时落盘的权重/得分/幅度流水线，事后能回答「当时哪个手段在起作用」 -->
      <template v-if="traceOf(e)">
        <div class="vd-means">
          <div class="vd-means-bar">
            <span v-if="traceWeights(e).kb" class="vd-means-seg vd-seg-kb" :style="{ width: traceWeights(e).kb + '%' }">KB {{ traceWeights(e).kb }}%</span>
            <span class="vd-means-seg vd-seg-rule" :style="{ width: traceWeights(e).rule + '%' }">规则 {{ traceWeights(e).rule }}%</span>
            <span class="vd-means-seg vd-seg-llm" :style="{ width: traceWeights(e).llm + '%' }">LLM {{ traceWeights(e).llm }}%</span>
          </div>
          <div class="vd-chip-sub" style="margin-top:4px">
            <template v-if="traceWeights(e).abstain">KB 零命中弃权：没有证据 ≠ 证据弱，KB 不占权重不校准</template>
            <template v-else>KB 佐证 {{ (traceOf(e).kb || {}).count || 0 }} 条 · 得分 {{ (traceOf(e).kb || {}).score ?? '—' }}</template>
            · 规则质量 {{ (traceOf(e).rule || {}).score ?? '—' }} · LLM 置信 {{ (traceOf(e).llm || {}).score ?? '—' }}
            · 融合置信 {{ traceOf(e).confidence_score ?? '—' }} → {{ traceOf(e).confidence_fused || '—' }}
          </div>
          <div v-if="traceOf(e).magnitude && !traceOf(e).magnitude.skipped" class="vd-price-detail">
            幅度流水线：规则基线 {{ fmtRange(traceOf(e).magnitude.rule_range) }} → KB 校准 {{ fmtRange(traceOf(e).magnitude.kb_range) }}；LLM 预期 {{ fmtRange(traceOf(e).magnitude.llm_range) }} → 自研侧 {{ fmtRange(traceOf(e).magnitude.self_range) }} → <strong>融合 {{ fmtRange(traceOf(e).magnitude.fused_range) }}</strong>
          </div>
          <div v-if="decompOf(e)" class="vd-price-detail">
            幅度可归因分解：事件项 α {{ decompOf(e).eventText }} ＋ 市场项 g {{ decompOf(e).marketText }}（{{ decompOf(e).regimeText }}<template v-if="decompOf(e).changeText"> · 近20日 {{ decompOf(e).changeText }}</template>）→ <strong>合计 {{ decompOf(e).totalText }}</strong>
          </div>
          <div v-if="samplingOf(e)" class="vd-price-detail" :style="samplingOf(e).high ? { color: 'var(--warn)' } : null">
            🧪 {{ samplingOf(e).head }}：{{ samplingOf(e).samplesText }} → 综合取中位数 {{ samplingOf(e).medianText }}（分歧度 {{ samplingOf(e).spreadText }}<template v-if="samplingOf(e).high"> · 分歧大 → 区间远端放宽</template>）
          </div>
          <div class="vd-chip-sub" style="margin-top:2px">
            事件分类：{{ (traceOf(e).event || {}).label || '—' }}（{{ (traceOf(e).event || {}).source === 'llm' ? 'LLM 判定' : '规则兜底' }}）
            <template v-if="traceOf(e).gate_mismatch"> · <span style="color:var(--warn)">门槛不一致已留痕</span></template>
            <template v-if="traceOf(e).contradiction"> · <span style="color:var(--warn)">KB 矛盾（置信 −20）</span></template>
          </div>
        </div>
      </template>
      <div v-else class="vd-chip-sub">建档时未记录手段明细（旧版）——新建档会自动带上权重与各手段得分。</div>

      <div class="vd-body-sec">🔗 事件关系 <span class="vd-chip-sub">前情/后续/综合看法仅作文字说明，不参与预测带计算（v3 不再跨事件合成）</span></div>
      <!-- 事件关系：前情/后续/综合看法仅作文字说明（v3 每条研判独立成带，不按关系合成）+ 手动关联兜底 -->
      <div v-if="e.chain || (e.chain_links && e.chain_links.length)" class="vd-chain">
        <div v-if="e.chain" class="vd-chain-row">🔗 前情：
          <span class="vd-chain-tag" :style="{ color: chainMeta(e.chain.relation)[1], borderColor: chainMeta(e.chain.relation)[1] }">{{ chainMeta(e.chain.relation)[0] }}</span>
          <button class="vd-link" @click="jumpTo(e.chain.related_verdict_id)">{{ entryLabelById(e.chain.related_verdict_id) }}</button>
          <span v-if="e.chain.reason" class="vd-chip-sub">{{ e.chain.reason }}</span>
          <button class="vd-toggle" title="解除本条与前情的关联（不影响裁决与命中率）" :disabled="busy[e.id]" @click="unlink(e.id)">解除关联</button>
          <div v-if="e.chain.combined_view" class="vd-chain-combined">综合看法：{{ e.chain.combined_view }}</div>
        </div>
        <div v-for="l in (e.chain_links || [])" :key="l.id" class="vd-chain-row">后续事件：
          <span class="vd-chain-tag" :style="{ color: chainMeta(l.relation)[1], borderColor: chainMeta(l.relation)[1] }">{{ chainMeta(l.relation)[0] }}</span>
          <button class="vd-link" @click="jumpTo(l.id)">{{ entryLabelById(l.id) }}</button>
          <span class="vd-chip-sub">{{ (l.created_at || '').slice(0, 10) }}</span>
          <span v-if="l.relation === 'override'" class="vd-chip-sub" style="color:var(--warn)">前事件影响可能被取代，可裁决「被覆盖」</span>
        </div>
      </div>
      <div v-if="!e.chain && !(e.chain_links || []).length && linkedIds.has(e.id)" class="vd-chain-reverse">🔗 其他研判在「前情」中引用了这条（关系仅作文字说明，不参与预测带计算），说明见对方卡片。</div>
      <button v-if="!e.chain && !linkedIds.has(e.id) && e.status !== 'deprecated' && !linkForm[e.id]" class="vd-chain-cta" title="这条是某条旧研判的后续？关联前情作文字说明（不合并预测带）" @click="openLink(e.id)">🔗 关联前情<span class="vd-chain-cta-sub">这条是某条旧研判的后续？</span></button>
      <div v-else-if="linkForm[e.id]" class="vd-chip-sub">⬆ 关联表单已在本条卡片顶部打开</div>
        </div>
      </div>

      <div class="vd-sec">
        <div class="vd-sec-head" @click="toggleSec(e.id, 'misc')">
          <span class="vd-caret" :class="{ 'vd-caret-open': secIsOpen(e.id, 'misc') }">▸</span>④ 你的裁决 · 改窗口 · 原文
          <span class="vd-chip-sub">判对判错 / 调整到期口径 / 回看新闻原文</span>
        </div>
        <div v-show="secIsOpen(e.id, 'misc')" class="vd-sec-body">
      <!-- 改窗口：终局条目终局结算窗固定 30 自然日，旧条目改短期反应窗（1-60） -->
      <div v-if="e.status !== 'deprecated' && !isGuarded(e)" class="vd-review">
        <template v-if="e.review && !reReview[e.id]">
          <div class="vd-review-done">人工裁决：<span class="vd-review-verdict" :style="{ color: reviewMeta(e.review.human_verdict)[1] }">{{ reviewMeta(e.review.human_verdict)[0] }}</span>
            <span v-if="e.review.machine_confirmed" class="vd-machine-tag">🤖 机器预裁已确认</span>
            <button class="vd-toggle" @click="reReview[e.id] = true">改判</button>
          </div>
          <div v-if="e.review.note" class="vd-review-note">📝 {{ e.review.note }}</div>
          <div class="vd-review-time">裁决于 {{ e.review.reviewed_at || '' }}</div>
        </template>
        <template v-else>
          <div v-if="!e.review && machineVerdictOf(e)" class="vd-machine vd-machine-inline">
            <span class="vd-machine-tag">🤖 机器预裁</span>
            <strong :style="{ color: reviewMeta(machineVerdictOf(e))[1] }">{{ reviewMeta(machineVerdictOf(e))[0] }}</strong>
            <span class="vd-chip-sub">{{ machineOf(e).reason }}</span>
            <button class="btn btn-primary btn-xs" :disabled="busy[e.id]" @click="confirmMachine(e.id)">✅ 确认机器裁断</button>
            <button class="vd-mini-btn" @click="focusOn(e.id)">去工作台查看依据</button>
          </div>
          <button class="vd-mini-btn vd-mini-primary vd-review-cta" @click="focusOn(e.id)">⚖️ 去工作台裁决（当时判断与证据同屏）</button>
          <div v-if="e.review" class="vd-chip-sub" style="margin-bottom:6px">改判会覆盖原裁决，命中率随之重算</div>
          <div v-else-if="e.status === 'pending'" class="vd-chip-sub" style="margin-bottom:6px">{{ isTerminal(e) ? '终局窗' : '窗口' }}未走完，提前裁决也会计入命中率</div>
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

      <!-- 改窗口：终局条目终局结算窗固定 30 自然日，旧条目改短期反应窗（1-60） -->
      <div v-if="e.status === 'deprecated'" class="vd-chip-sub vd-deprecated-hint">🗑 已废弃：不参与裁决与统计，需要时点卡片右上「↺ 恢复」。</div>
      <div v-if="e.status !== 'deprecated' && isGuarded(e)" class="vd-guard-note">{{ e.is_black_swan ? '🌊 黑天鹅 / 熔断作废条目不参与裁决与统计。' : '⛔ 熔断作废条目不参与裁决与统计。' }}</div>
      <template v-if="!e.review && e.status !== 'deprecated' && !isGuarded(e)">
        <div class="vd-form">
          <span class="vd-form-label">{{ isTerminal(e) ? '改终局窗' : '改窗口' }}</span>
          <input class="input vd-days" type="number" :min="isTerminal(e) ? 30 : 1" :max="isTerminal(e) ? 30 : 60" v-model="forms[e.id].days" />
          <select v-if="!isTerminal(e)" class="input vd-type" v-model="forms[e.id].type">
            <option value="trading">交易日</option><option value="calendar">自然日</option>
          </select>
          <span v-else class="vd-chip-sub">自然日</span>
          <input class="input vd-criteria-input" v-model="forms[e.id].criteria" :placeholder="isTerminal(e) ? '终局到期看什么才算累计兑现' : '到期看什么才算兑现'" />
          <button class="btn btn-secondary btn-xs" :disabled="busy[e.id]" @click="saveWindow(e.id)">保存并重算到期日</button>
        </div>
        <div v-if="e.window_edited && isTerminal(e) && e.original_fermentation" class="vd-original">
          原终局窗：{{ e.original_fermentation.horizon_days }} 自然日<template v-if="e.original_fermentation.criteria"> · 判据「{{ e.original_fermentation.criteria }}」</template><template v-else> · 无判据</template>（留证，不覆盖）
        </div>
        <div v-else-if="e.window_edited && e.original_verification" class="vd-original">
          原窗口：{{ e.original_verification.horizon_days }} {{ e.original_verification.horizon_type === 'calendar' ? '自然日' : '交易日' }}<template v-if="e.original_verification.criteria"> · 口径「{{ e.original_verification.criteria }}」</template><template v-else> · 无口径</template>（留证，不覆盖）
        </div>
      </template>

      <!-- 新闻原文（收在④段内，随段展开） -->
      <button class="vd-toggle vd-body-detail" @click="detailOpen[e.id] = !detailOpen[e.id]">{{ detailOpen[e.id] ? '▾ 收起新闻原文' : '▸ 查看新闻原文' }}</button>
      <div v-if="detailOpen[e.id]" class="vd-detail">
        <div class="vd-excerpt">{{ e.news_excerpt || '（无原文摘要）' }}</div>
      </div>
      </div>
      </div>
      </div>
    </div>
    </template>
  </div>`,
};