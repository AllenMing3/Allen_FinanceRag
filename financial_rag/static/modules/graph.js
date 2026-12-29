// FinRAG — graph.js | 研判时间线：指数点位走势 × 目标点位带 × 里程碑 (Vue)
//
// 回答的是「这条研判之后指数实际走到哪、目标在哪、路上有哪些节点」：
//   真实走向 = 用户每日 feed 的指数收盘点位（mock 兜底时显式标注，不冒充真实）
//   最后目标 = 建档锚点收盘 × 预期幅度区间 → 目标点位带，延伸到结算日
//   里程碑   = 链头 / 链成员 / 链条闭环 / 黑天鹅·熔断 / 下一节点 / 人工裁决 / 终局结算
// v3 单事件链模型（自动成链）：高影响事件（重大）为链头开启一条链；一般/低影响事件若在
// 链头闭环周期内、且事件链关系（增强/削弱/覆盖）归属于该链，自动并入该链（服务端派生 chain_id/chain_role/chain_end）；链尾 = 链头闭环周期，
// 下一个高影响事件另起新链，黑天鹅触发熔断保护。目标带按链头自身锚点/窗口/幅度绘制，不跨事件求和；
// 事件关系（前情/后续/综合看法）仅作文字说明。
// 不画当日涨跌幅（对研判无意义），只给点位与相对锚点的累计变化。
// 缺数据一律诚实缺席：无锚点不画带、建档后无行情画「待登记」区，绝不补造点位。
import { apiGet } from './api.js';
import { store, toast, gotoPanel } from './store.js';
import { star50Magnitude, star50Decomposition } from './render.js';

const { ref, reactive, computed, watch, onActivated, onMounted, onBeforeUnmount } = Vue;

// ── 画布几何（viewBox 逻辑坐标，随容器等比缩放）──
const VBW = 1240, VBH = 600;
// 绘图区：上=点位区(y0..py1，左轴点位 / 右轴量比%)，下=成交量副图(vy0..y1)，共用 x 轴
// x1 右侧留边给右轴刻度与「量比%」标题
const P = { x0: 76, x1: 1188, y0: 116, py1: 412, vy0: 428, y1: 544 };
// 右轴量比固定量程：-45% ~ +75%（不随窗口拉伸）；+10% 为放量阈值（与后端量能趋势同口径）
const QR_MIN = -45, QR_MAX = 75, QR_THRESHOLD = 10;
const QR_TICKS = [75, 50, 25, 0, -25];
const LANES = [24, 48, 72, 96];                      // 里程碑旗标四行（单行胶囊 20px 高，y 中心）
const DAY = 86400000;
const NS = 'http://www.w3.org/2000/svg';
const FONT = "'Segoe UI','PingFang SC','Microsoft YaHei',system-ui,sans-serif";

// 图专用色板：青蓝=实际走势，琥珀=目标，紫=锚点，品红=链头/链，玫红=黑天鹅，橙=熔断，酸绿=下一节点
const C = {
  bg: '#0a0d13', plot: '#0d1119', grid: 'rgba(148,163,184,.10)', gridStrong: 'rgba(148,163,184,.20)',
  axis: '#5b6678', text: '#e8ebf2', text2: '#98a2b6', text3: '#6a7488',
  line: '#38bdf8', lineEnd: '#6366f1', post: '#22d3ee', area: 'rgba(56,189,248,.20)',
  ratio: '#fde047',
  band: '#f5a524', bandFill: 'rgba(245,165,36,.14)', bandEdge: 'rgba(245,165,36,.55)',
  anchor: '#a78bfa', observe: 'rgba(100,116,139,.10)', pending: 'rgba(148,163,184,.07)',
  today: '#cbd5e1', node: '#a3e635', chain: '#f472b6', swan: '#fb7185', circuit: '#fb923c', review: '#34d399', due: '#f5a524',
  up: '#34d399', down: '#fb7185', flat: '#94a3b8',
};

// ── 小工具 ──
const pad2 = (n) => String(n).padStart(2, '0');
const toUTC = (s) => {
  const m = /^(\d{4})-(\d{2})-(\d{2})/.exec(String(s || ''));
  return m ? Date.UTC(+m[1], +m[2] - 1, +m[3]) : null;
};
const fromUTC = (t) => {
  const d = new Date(t);
  return `${d.getUTCFullYear()}-${pad2(d.getUTCMonth() + 1)}-${pad2(d.getUTCDate())}`;
};
const md = (t) => fromUTC(t).slice(5);
const num = (v) => { const n = Number(v); return Number.isFinite(n) ? n : null; };
const clip = (s, n) => {
  const t = String(s === null || s === undefined ? '' : s).replace(/\s+/g, ' ').trim();
  return t.length > n ? t.slice(0, n) + '…' : t;
};
// 事件身份（与 verdict.js 同口径）：topic 往往只是实体/关键词（OpenAI / 美国），同日同实体撞名分不清谁是谁；
// 取新闻摘要首行做副名，旗标 / 详情一眼认出是哪条事件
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
const price = (v) => (v === null || v === undefined ? '—' : Number(v).toFixed(2));
const signed = (v, d = 2) => (v > 0 ? '+' : '') + Number(v).toFixed(d);
// 成交量缩写（手/股）：≥亿用亿、≥万用万，0/缺失诚实显示 —
const fmtVol = (v) => {
  const n = Number(v);
  if (!Number.isFinite(n) || n <= 0) return '—';
  if (n >= 1e8) return (n / 1e8).toFixed(2) + '亿';
  if (n >= 1e4) return (n / 1e4).toFixed(0) + '万';
  return String(Math.round(n));
};
const textW = (s, fs = 11) => {
  let w = 0;
  for (const ch of String(s || '')) w += ch.charCodeAt(0) > 255 ? fs : fs * 0.56;
  return w;
};
const VERDICT = { bullish: '利好', bearish: '利空', neutral: '中性' };
const GRADE = { major: '重大', moderate: '温和', minor: '轻微' };
const RELATION = { reinforce: '增强', weaken: '削弱', override: '覆盖', independent: '独立' };
const REVIEW = {
  correct: '判对', wrong: '判错', inconclusive: '无法判定',
  unfermented: '未发酵/被降温', superseded: '被后续事件覆盖',
};
const DIMS = [
  { key: 'industry', label: '行业' }, { key: 'company', label: '公司' },
  { key: 'tech', label: '技术' }, { key: 'market', label: '市场' },
];

// 仓位定标（与后端 _position_pct 同规则）：用户相对保守，70% 即其股票全仓；
// 建议仓位 = 70 × 强度因子 × 置信因子，取整到 5%，下限 10%；单边下跌封顶 25%
const POS_FULL = 70;
const POS_DOWN_CAP = 25;
const POS_GRADE = { major: 1.0, moderate: 0.5, minor: 0.25 };
const POS_CONF = { high: 1.0, medium: 0.7, low: 0.4 };
// 止损线（经验初值待校准，与后端 verdict_tools.TRADE_STOP_PCT 同规则）：锚点 ∓5%
const POS_STOP_PCT = 5;

function niceStep(range, target) {
  if (!(range > 0)) return 1;
  const raw = range / target;
  const p = Math.pow(10, Math.floor(Math.log10(raw)));
  const n = raw / p;
  return (n <= 1 ? 1 : n <= 2 ? 2 : n <= 5 ? 5 : 10) * p;
}

// Catmull-Rom → 三次贝塞尔（平滑开关；关闭时纯折线，点位不失真）
function linePath(pts, smooth) {
  if (!pts.length) return '';
  const f = (p) => `${p.x.toFixed(1)},${p.y.toFixed(1)}`;
  if (!smooth || pts.length < 3) return 'M' + pts.map(f).join(' L');
  let d = `M${f(pts[0])}`;
  for (let i = 0; i < pts.length - 1; i++) {
    const p0 = pts[i - 1] || pts[i], p1 = pts[i], p2 = pts[i + 1], p3 = pts[i + 2] || p2;
    d += ` C${(p1.x + (p2.x - p0.x) / 6).toFixed(1)},${(p1.y + (p2.y - p0.y) / 6).toFixed(1)}`
      + ` ${(p2.x - (p3.x - p1.x) / 6).toFixed(1)},${(p2.y - (p3.y - p1.y) / 6).toFixed(1)} ${f(p2)}`;
  }
  return d;
}

// 「N 个交易日后」→ 日期：用后端日历（指数 K 线行即交易日）；超出日历按工作日投影并标近似
function addHorizon(startT, days, type, cal) {
  const n = Math.max(0, Math.round(num(days) || 0));
  if (!n) return { t: startT, estimate: false };
  if (type !== 'trading') return { t: startT + n * DAY, estimate: false };
  const dates = (cal && cal.dates) || [];
  const start = fromUTC(startT);
  let i = dates.findIndex((d) => d >= start);
  if (i < 0) i = dates.length;
  const hit = dates[i + n];
  if (hit) return { t: toUTC(hit), estimate: false };
  let t = startT, left = n;
  while (left > 0) {
    t += DAY;
    const dow = new Date(t).getUTCDay();
    if (dow !== 0 && dow !== 6) left--;
  }
  return { t, estimate: true };
}

// ── 锚点/目标口径：每条研判只按自身窗口/锚点/幅度画带（v3 不再跨事件合成）──
// 锚点优先用台账已落盘的行情快照（复盘同口径），否则取建档日前最近收盘。
function anchorOf(e, rows) {
  if (!e) return null;
  const created = toUTC(e.created_at);
  if (created === null) return null;
  const ref0 = e.ferment_price_ref || e.price_ref;
  if (ref0 && ref0.available && num(ref0.base_close) !== null && toUTC(ref0.base_date) !== null) {
    return { t: toUTC(ref0.base_date), close: num(ref0.base_close), date: ref0.base_date, from: '台账快照' };
  }
  const before = rows.filter((r) => r.t <= created);
  if (before.length) {
    const r = before[before.length - 1];
    const lag = Math.round((created - r.t) / DAY);
    return {
      t: created, close: r.close, date: fromUTC(created), from: lag ? `取建档前 ${lag} 天收盘` : '建档日收盘',
      closeDate: r.date,
    };
  }
  const after = rows.filter((r) => r.t > created);
  if (after.length) {
    return { t: created, close: after[0].close, date: fromUTC(created), from: '建档后首个收盘（建档前无行情）', closeDate: after[0].date };
  }
  return { t: created, close: null, date: fromUTC(created), from: '无行情数据' };
}

// 幅度区间 → 点位带；结算日优先终局窗，旧口径回落观察窗并标明。
// 区间缺失/非法一律 honest 缺席（loP/hiP = null），不让 NaN 流进 SVG。
function targetOf(e, a) {
  if (!e || !a) return null;
  const imp = e.star50_impact || {};
  const mag = star50Magnitude(imp);
  const raw = Array.isArray(imp.magnitude_pct) ? imp.magnitude_pct.map(num) : [];
  let lo = raw[0], hi = raw[1];
  if (!Number.isFinite(lo) || !Number.isFinite(hi)) {
    return { mag, lo: null, hi: null, dueT: null, kind: '', reason: '未给合法幅度区间（未达重大门槛或降级）' };
  }
  if (imp.direction === 'bearish' && lo > 0 && hi > 0) { lo = -lo; hi = -hi; }
  if (lo > hi) { const t = lo; lo = hi; hi = t; }
  const terminal = toUTC(e.terminal_due_at || e.ferment_due_at);
  const obs = toUTC(e.due_at);
  const dueT = terminal !== null ? terminal : obs;
  const kind = terminal !== null ? 'terminal' : (obs !== null ? 'observation' : '');
  const reason = terminal !== null ? '' : (obs !== null ? '旧短期口径条目：无终局结算窗，带只延伸到观察窗截止' : '无结算窗日期');
  if (a.close === null) return { mag, lo, hi, dueT, kind, reason: '无锚点收盘点位，无法换算目标点位', loP: null, hiP: null };
  return {
    mag, lo, hi, dueT, kind, reason,
    loP: a.close * (1 + lo / 100), hiP: a.close * (1 + hi / 100),
  };
}

// 条目自身的有符号预期幅度区间：bearish 若给的是正数取负；非法/缺失返回 null
function rangeOf(e) {
  const imp = (e && e.star50_impact) || {};
  const raw = Array.isArray(imp.magnitude_pct) ? imp.magnitude_pct.map(num) : [];
  let lo = raw[0], hi = raw[1];
  if (!Number.isFinite(lo) || !Number.isFinite(hi)) return null;
  if (imp.direction === 'bearish' && lo > 0 && hi > 0) { lo = -lo; hi = -hi; }
  if (lo > hi) { const t = lo; lo = hi; hi = t; }
  return [lo, hi];
}

export const GraphPanel = {
  setup() {
    const entries = ref([]);
    const selectedId = ref('');
    const loading = ref(false);
    const error = ref('');
    const market = ref(null);
    const marketError = ref('');
    const summary = ref(null);       // /api/verdicts 的汇总（里程碑历史命中率用）
    const svgEl = ref(null);
    const canvasEl = ref(null);
    const pinned = ref(null);          // {kind:'flag'|'point', id}
    const hover = ref(null);           // 同上，鼠标悬停
    const tip = reactive({ show: false, left: 0, top: 0, date: '', close: null, pts: null, pct: null, band: '', extra: '', volume: null, volRatio: null });

    const view = reactive({
      span: 60, center: 0, yMode: 'auto', lineWidth: 2.4,
      smooth: true, grid: true, band: true, qratio: true, volume: false, miles: true, labels: false, trades: false,
    });
    const showGuide = ref(true);       // 「怎么看这张图」展开（默认开，读懂后可收起）
    const moreOpen = ref(false);       // 「更多设置」折叠区
    const showImpact = ref(false);     // 下方「影响与依据」卡片展开
    const showChain = ref(false);      // 下方「事件关系」卡片展开

    // ── 自动成链（服务端派生 chain_id / chain_role / chain_end，读取时算）──
    // 高影响（major）条目 = 链头，开启一条链；链头闭环周期内经事件链关系（增强/削弱/覆盖）归属于该链的一般/低影响条目自动并入
    // 成为链成员；下一个高影响事件另起新链；废弃 / 黑天鹅 / 熔断作废不入任何链（各自独立可选）。
    const chainGroups = computed(() => {
      const map = new Map();
      for (const e of (entries.value || [])) {
        const key = e.chain_id || e.id;
        let g = map.get(key);
        if (!g) { g = { key, head: null, members: [], isChain: false, end: '' }; map.set(key, g); }
        g.members.push(e);
      }
      for (const g of map.values()) {
        g.members.sort((a, b) => (a.created_at || '').localeCompare(b.created_at || '')
          || String(a.id).localeCompare(String(b.id)));
        g.head = g.members.find((m) => m.chain_role === 'head') || g.members[0];
        g.isChain = g.members.some((m) => m.chain_role === 'head');
        g.end = g.head.chain_end || '';
      }
      return [...map.values()].sort((a, b) => (b.head.created_at || '').localeCompare(a.head.created_at || '')
        || String(b.head.id).localeCompare(String(a.head.id)));
    });
    const chainGroup = computed(() => {
      const sel = entries.value.find((e) => e.id === selectedId.value);
      if (!sel) return null;
      return chainGroups.value.find((g) => g.members.some((m) => m.id === sel.id)) || null;
    });
    // 选中的是链成员时，图按链头（高影响事件）绘制目标带，成员只作链内节点
    const entry = computed(() => {
      const g = chainGroup.value;
      if (!g) return null;
      return g.isChain ? g.head : (entries.value.find((e) => e.id === selectedId.value) || null);
    });
    const chainMembers = computed(() => {
      const g = chainGroup.value;
      if (!g || !g.isChain) return [];
      return g.members.filter((m) => m.id !== g.head.id).map((m) => ({
        id: m.id, date: (m.created_at || '').slice(0, 10),
        grade: GRADE[m.verdict_grade] || m.verdict_grade || '',
        verdict: VERDICT[m.verdict] || '—',
        name: eventName(m),
        due: (m.terminal_due_at || m.ferment_due_at || m.due_at || '').slice(0, 10),
      }));
    });
    const cal = computed(() => (market.value && market.value.calendar) || null);
    const todayT = computed(() => toUTC((market.value && market.value.today) || fromUTC(Date.now())) || Date.now());
    const source = computed(() => (market.value && market.value.source) || '');
    const isMock = computed(() => source.value === 'mock');

    // 全部点位（升序），带 UTC 时间戳；附成交量与前一交易日收盘（量能柱颜色按涨跌）
    const series = computed(() => {
      const rows = ((market.value && market.value.rows) || [])
        .map((r) => ({ date: r.date, t: toUTC(r.date), close: num(r.close), high: num(r.high), low: num(r.low), volume: num(r.volume) }))
        .filter((r) => r.t !== null && r.close !== null)
        .sort((a, b) => a.t - b.t);
      for (let i = 0; i < rows.length; i++) rows[i].prevClose = i > 0 ? rows[i - 1].close : null;
      return rows;
    });

    const lastSeries = computed(() => (series.value.length ? series.value[series.value.length - 1] : null));

    // v3 单事件链模型：成链时按链头（高影响事件）自身的窗口/锚点/幅度绘制目标带，不跨事件求和
    const anchor = computed(() => anchorOf(entry.value, series.value));
    const target = computed(() => targetOf(entry.value, anchor.value));

    // 建议仓位（2026-12 方案 A）：已结算条目优先读 trade_check 快照，其次建档落盘的
    // position_plan（ATR 止损 + 风险预算 + 量能/K线修正）；旧条目才回退旧公式
    function posOf(e) {
      const ref0 = e.ferment_price_ref || e.price_ref;
      const tc = (ref0 && ref0.trade_check) || null;
      const plan = (e.position_plan && typeof e.position_plan === 'object' && e.position_plan.ok === true)
        ? e.position_plan : null;
      const gf = POS_GRADE[e.verdict_grade] !== undefined ? POS_GRADE[e.verdict_grade] : 0.5;
      const cf = POS_CONF[String(e.confidence || '').trim().toLowerCase()] !== undefined
        ? POS_CONF[String(e.confidence || '').trim().toLowerCase()] : 0.7;
      const posCap = e.market_regime === 'down' ? POS_DOWN_CAP : POS_FULL;
      const posPct = (tc && tc.position_pct) || (plan && plan.position_pct)
        || Math.max(10, Math.min(posCap, Math.round(POS_FULL * gf * cf / 5) * 5));
      const posTier = (plan && plan.tier) || (posPct >= 70 ? '全仓' : posPct >= 50 ? '重仓' : posPct >= 25 ? '中仓' : '轻仓试探');
      return { tc, plan, posPct, posTier };
    }

    // ── 买卖点推荐（2026-12 用户拍板）：建档锚点进、区间远端出；纯规则推导，
    // 推荐可能错——落盘就是为了统计胜率；中性/无幅度诚实缺席 ──
    const trade = computed(() => {
      const e = entry.value, a = anchor.value, tg = target.value;
      if (!e || !a || a.close === null || !tg || tg.loP === null || tg.loP === undefined) return null;
      const dir = ((e.star50_impact || {}).direction) || e.verdict;
      if (dir !== 'bullish' && dir !== 'bearish') return null;
      const buySide = dir === 'bullish';
      // 已结算条目优先读快照落盘值；新条目读 position_plan；旧条目回退前端旧规则补算
      const pos = posOf(e);
      const stopPct = (pos.tc && pos.tc.stop_pct) || (pos.plan && pos.plan.stop_pct) || POS_STOP_PCT;
      return {
        buySide, entryP: a.close, targetP: buySide ? tg.hiP : tg.loP, dueT: tg.dueT,
        stopPct, stopP: Math.round(a.close * (1 - (buySide ? 1 : -1) * stopPct / 100) * 100) / 100,
        tc: pos.tc, posPct: pos.posPct, posTier: pos.posTier,
        entryLabel: buySide ? '买点' : '卖点',
        targetLabel: buySide ? '卖点（止盈）' : '买点（回补）',
      };
    });
    const tradeOutcomeText = computed(() => {
      const tr = trade.value;
      if (!tr) return '';
      const tc = tr.tc;
      if (!tc) return '待拉行情（拉后结算）';
      if (tc.outcome === 'hit') {
        const hold = tc.hold === 'hold' ? ' · 窗末守住' : tc.hold === 'fade' ? ' · 窗末回落未守住' : '';
        return `✓ 首触及目标${tc.hit_date ? ' · ' + tc.hit_date : ''}${hold}`;
      }
      if (tc.outcome === 'stopped') return `✗ 触发止损${tc.stop_date ? ' · ' + tc.stop_date : ''}（锚点 ${tc.stop_pct || tr.stopPct}%）`;
      if (tc.outcome === 'miss') return '✗ 到窗未触及';
      return '进行中';
    });
    // 同口径历史胜率：读后端已聚合的 trades（仅有样本时显示，零编造）
    const tradeWinRate = computed(() => {
      const e = entry.value;
      const cal = summary.value && summary.value.by_caliber;
      const s = e && cal && cal[e.caliber] && cal[e.caliber].trades;
      if (!s || s.win_rate == null) return '';
      const hold = s.hold_rate != null
        ? ` · 窗末守住 ${(s.hold_rate * 100).toFixed(0)}%（${s.n_hold}/${s.n_hold + s.n_fade}）` : '';
      return `${(s.win_rate * 100).toFixed(0)}% · 触及 ${s.n_hit} / 止损 ${s.n_stopped || 0} / 未触 ${s.n_miss} / 进行中 ${s.n_pending}${hold}`;
    });

    // ── 事件关系（v3）：仅作文字说明，不参与预测带计算、不按关系成组 ──
    const relations = computed(() => {
      const e = entry.value;
      if (!e) return { prev: null, next: [], combined: '' };
      const byId = (id) => entries.value.find((x) => x.id === id);
      const fmt = (x, id) => (x ? `${(x.created_at || '').slice(5, 10)} ${eventName(x)}` : (id || ''));
      const prev = e.chain ? {
        id: e.chain.related_verdict_id || '',
        label: fmt(byId(e.chain.related_verdict_id), e.chain.related_verdict_id),
        rel: RELATION[e.chain.relation] || e.chain.relation || '关联',
        reason: e.chain.reason || '',
        combined: e.chain.combined_view || '',
      } : null;
      const next = (e.chain_links || []).map((l) => {
        const t = byId(l.id);
        return {
          id: l.id, label: fmt(t, l.id),
          rel: RELATION[l.relation] || l.relation || '关联',
          reason: l.reason || '',
          date: (l.created_at || '').slice(0, 10),
        };
      });
      return { prev, next, combined: (prev && prev.combined) || '' };
    });

    // ── 里程碑（v3）：只来自台账真实字段；成链时按链头成带，同时画链成员建档与链条闭环节点 ──
    // 里程碑历史胜率：读后端已聚合的里程碑对账（同口径，仅有样本时显示，零编造）
    const phaseHit = (phase, e0) => {
      const e = e0 || entry.value;
      const cal = summary.value && summary.value.by_caliber;
      const m = e && cal && cal[e.caliber] && cal[e.caliber].milestones;
      const s = m && m[phase];
      if (!s || !s.n || s.in_range_rate == null) return '';
      return `历史命中 ${(s.in_range_rate * 100).toFixed(0)}%·n=${s.n}`;
    };
    const milestones = computed(() => {
      const e = entry.value;
      if (!e) return [];
      const raw = [];
      const push = (o) => { if (o.t !== null && o.t !== undefined) raw.push(o); };
      const mtag = (m) => clip(eventName(m), 22);
      const created = toUTC(e.created_at);
      // v3 事件旗标（建档日）：链头 / 黑天鹅 / 熔断作废
      if (e.is_black_swan) {
        const bs = e.black_swan || {};
        push({ id: `swan-${e.id}`, kind: 'swan', t: created, label: '黑天鹅 · 熔断起点', sub: '不开启链 · 不进统计', color: C.swan,
          memberId: e.id, memberTitle: mtag(e), baseLabel: '黑天鹅',
          detail: { 归属: mtag(e), 判定来源: bs.source === 'human' ? '人工标记' : 'LLM 判定', 判定依据: clip(bs.reason || '—', 150),
            标记时间: bs.marked_at || '—',
            熔断保护: '黑天鹅时在途重叠 + 保护期内新建条目 → 熔断作废（不进统计 / 不自动裁断）',
            重启条件: '直到下一条高影响事件（重大）重新开始' } });
      } else if (e.circuit_breaker) {
        const swan = entries.value.find((x) => x.id === e.circuit_breaker_by);
        push({ id: `cb-${e.id}`, kind: 'circuit', t: created, label: '熔断作废', sub: swan ? mtag(swan) : '', color: C.circuit,
          memberId: e.id, memberTitle: mtag(e), baseLabel: '熔断作废',
          detail: { 归属: mtag(e), 熔断来源: swan ? eventName(swan) : (e.circuit_breaker_by || '—'),
            说明: '黑天鹅时在途重叠或保护期内新建：预测作废，不进统计 / 不自动裁断 / 不注入分析',
            重启条件: '下一条高影响事件（重大）开始新链' } });
      } else if (e.chain_start) {
        const cg0 = chainGroup.value;
        const cnt = cg0 && cg0.isChain ? cg0.members.length : 1;
        push({ id: `start-${e.id}`, kind: 'start', t: created, label: '链头', sub: GRADE[e.verdict_grade] || '', color: C.chain,
          memberId: e.id, memberTitle: mtag(e), baseLabel: '链头',
          detail: { 归属: mtag(e),
            判定: `${VERDICT[e.verdict] || e.verdict || '—'}${e.verdict_grade ? ' · ' + (GRADE[e.verdict_grade] || e.verdict_grade) : ''}`,
            成链规则: '高影响事件（重大）= 链头，开启一条链；一般/低影响事件在链头闭环周期内经事件链关系（增强/削弱/覆盖）归属于该链时自动成链',
            闭环周期: `链尾 = 链头闭环周期（${e.chain_end || '—'}）`,
            本条数: `${cnt} 条（链头 1 + 自动成链 ${cnt - 1}）`,
            带口径: '目标带按链头自身锚点/窗口/幅度绘制，不与其他事件求和；低影响事件只作链内节点' } });
      }
      // 自动成链：链成员建档旗标（一般/低影响事件落在链头闭环周期内 → 自动并入本链）+ 链条闭环终点
      const cg = chainGroup.value;
      if (cg && cg.isChain) {
        const h = cg.head;
        for (const m of cg.members) {
          if (m.id === h.id) continue;
          push({ id: `member-${m.id}`, kind: 'member', t: toUTC(m.created_at), label: '链成员',
            sub: `${GRADE[m.verdict_grade] || '一般'} · ${mtag(m)}`, color: C.chain,
            memberId: m.id, memberTitle: mtag(m), baseLabel: '链成员',
            detail: { 归属: mtag(m),
              分级: `${GRADE[m.verdict_grade] || m.verdict_grade || '—'}${m.verdict ? ' · ' + (VERDICT[m.verdict] || m.verdict) : ''}`,
              归属链: `链头 ${(h.created_at || '').slice(0, 10)} ${clip(eventName(h), 22)}`,
              成链规则: '一般/低影响事件在链头闭环周期内经事件链关系（增强/削弱/覆盖）归属于该链，自动并入（无需人工关联）',
              链头闭环: cg.end || '—',
              本条到期: (m.terminal_due_at || m.ferment_due_at || m.due_at || '').slice(0, 10) || '—' } });
        }
        push({ id: `chainend-${h.id}`, kind: 'chainend', t: toUTC(cg.end), label: '链条闭环',
          sub: `链头闭环周期 · 共 ${cg.members.length} 条`, color: C.chain,
          memberId: h.id, memberTitle: mtag(h), baseLabel: '链条闭环',
          detail: { 链头: mtag(h),
            链条终点: cg.end || '—',
            成链范围: `${(h.created_at || '').slice(0, 10)} → ${cg.end || '—'}（链头闭环周期）`,
            含事件: `${cg.members.length} 条（链头 1 + 自动成链 ${cg.members.length - 1}）`,
            规则: '链的结尾是链头的闭环周期；下一个高影响事件另起新链，黑天鹅触发熔断' } });
      }
      // 本条自身决定性节点：下一节点 / 人工裁决 / 终局结算
      const nn = e.next_node;
      if (nn && num(nn.in_days) !== null && nn.event) {
        const h = addHorizon(created, nn.in_days, nn.horizon_type, cal.value);
        push({ id: `node-${e.id}`, kind: 'node', t: h.t, label: '下一节点', sub: clip(nn.event, 16), color: C.node, estimate: h.estimate,
          memberId: e.id, memberTitle: mtag(e), baseLabel: '下一节点',
          detail: { 归属: mtag(e), 事件: nn.event, 届时判据: clip(nn.criteria || '（未给）', 150), 依据: clip(nn.basis || '—', 120),
            维度: nn.dimension || (nn.source === 'fallback' ? '系统兜底' : '—'),
            窗口: `${nn.in_days} ${nn.horizon_type === 'trading' ? '交易日' : '自然日'}${h.estimate ? '（日历外，工作日近似）' : ''}`,
            原文依据: clip(nn.evidence || '', 120) } });
      }
      if (e.review && e.review.reviewed_at) {
        push({ id: `review-${e.id}`, kind: 'review', t: toUTC(e.review.reviewed_at), label: '人工裁决', sub: REVIEW[e.review.human_verdict] || e.review.human_verdict,
          color: e.review.human_verdict === 'correct' ? C.up : e.review.human_verdict === 'wrong' ? C.down : C.review,
          memberId: e.id, memberTitle: mtag(e), baseLabel: '人工裁决',
          detail: { 归属: mtag(e), 裁决: REVIEW[e.review.human_verdict] || e.review.human_verdict, 备注: e.review.note || '—', 时间: e.review.reviewed_at } });
      }
      const term = toUTC(e.terminal_due_at || e.ferment_due_at);
      const termHit = phaseHit('terminal', e);
      const termLeft = e.terminal_days_left !== undefined && e.terminal_days_left !== null ? e.terminal_days_left : e.ferment_days_left;
      if (term !== null) {
        push({ id: `terminal-${e.id}`, kind: 'terminal', t: term, label: '终局结算', sub: termHit || `剩 ${termLeft} 天`,
          color: C.due, memberId: e.id, memberTitle: mtag(e), baseLabel: '终局结算',
          detail: { 归属: mtag(e), 兑现判据: clip((e.fermentation && e.fermentation.criteria) || '（未给判据）', 150),
            窗口: e.fermentation ? `${e.fermentation.horizon_days} 自然日` : '—',
            剩余: `${termLeft} 天`,
            口径: e.caliber === 'terminal' ? '终局结算（主口径）' : '旧短期口径 reaction_v1',
            历史区间命中: termHit ? `${termHit}（数据化，同口径）` : '尚无样本——终局窗到期后拉行情即可积累',
            说明: '裁决与幅度对账只在终局日做；涨跌不等于判断对错，裁决权在人' } });
      }
      // 同日期同类的派生节点合并成一个旗标（兼容同窗多条历史数据）
      const merged = [];
      const byKey = new Map();
      const titleOf = (x) => x.memberTitle;
      for (const o of raw) {
        const k = `${o.kind}|${o.t}`;
        const hit = byKey.get(k);
        if (!hit) {
          o._titles = [titleOf(o)];
          o._subs = [o.sub];
          byKey.set(k, o);
          merged.push(o);
        } else {
          hit._titles.push(titleOf(o));
          hit._subs.push(o.sub);
          const n = hit._titles.length;
          hit.label = `${hit.baseLabel} ×${n}`;
          hit.sub = `${n} 条`;
          const uniq = [...new Set(hit._subs)];
          hit.detail = { ...hit.detail, 涉及条目: hit._titles.join('；'),
            ...(uniq.length > 1 ? { 各条要点: uniq.join('；') } : {}) };
        }
      }
      for (const o of merged) {
        delete o._titles; delete o._subs; delete o.memberId; delete o.memberTitle;
        delete o.memberRel; delete o.baseLabel;
      }
      return merged.sort((a, b) => a.t - b.t);
    });

    // ── 视野：默认覆盖锚点→结算日与全部点位；超上限时优先保住锚点→结算日 ──
    const autoDomain = computed(() => {
      const a = anchor.value, tg = target.value;
      const fts = [];   // 真正要看的窗口：锚点→结算日
      if (a) fts.push(a.t);
      if (tg && tg.dueT !== null) fts.push(tg.dueT);
      const ts = fts.slice();
      for (const m of milestones.value) ts.push(m.t);
      for (const r of series.value) ts.push(r.t);
      ts.push(todayT.value);
      const lo = Math.min(...ts), hi = Math.max(...ts);
      const span = Math.max(14, Math.ceil((hi - lo) / DAY) + 7);
      const flo = fts.length ? Math.min(...fts) : lo;
      const fhi = fts.length ? Math.max(...fts) : hi;
      const fspan = Math.max(30, Math.ceil((fhi - flo) / DAY) + 14);
      return {
        t0: lo - 3 * DAY, t1: lo - 3 * DAY + span * DAY, span, center: lo - 3 * DAY + span * DAY / 2,
        focusSpan: fspan, focusCenter: flo - 7 * DAY + fspan * DAY / 2,
      };
    });
    // 可浏览时间边界：点位 + 里程碑 + 锚点/结算日 + 今日（外扩 3 天）。
    // 缩放/平移统一夹在边界内，避免拖一下/滚一下把视野用到空白区、找不到自己在哪。
    const timeBounds = computed(() => {
      const ts = [];
      const a = anchor.value, tg = target.value;
      if (a) ts.push(a.t);
      if (tg && tg.dueT !== null && tg.dueT !== undefined) ts.push(tg.dueT);
      for (const m of milestones.value) ts.push(m.t);
      for (const r of series.value) ts.push(r.t);
      ts.push(todayT.value);
      const lo = Math.min(...ts) - 3 * DAY, hi = Math.max(...ts) + 3 * DAY;
      return { lo, hi };
    });
    function clampView() {
      const b = timeBounds.value;
      view.span = Math.max(14, Math.min(240, view.span));
      if (!b) return;
      const full = Math.max(14, (b.hi - b.lo) / DAY);
      if (view.span > full) view.span = Math.min(240, full);
      const half = view.span * DAY / 2;
      if (b.hi - b.lo <= view.span * DAY) {
        view.center = (b.lo + b.hi) / 2;
      } else {
        view.center = Math.max(b.lo + half, Math.min(b.hi - half, view.center));
      }
    }
    const domain = computed(() => {
      const half = Math.max(7, view.span) * DAY / 2;
      return { t0: view.center - half, t1: view.center + half };
    });
    const X = (t) => P.x0 + (t - domain.value.t0) / (domain.value.t1 - domain.value.t0) * (P.x1 - P.x0);
    const inX = (t) => t >= domain.value.t0 && t <= domain.value.t1;

    const visible = computed(() => series.value.filter((r) => inX(r.t)));
    const yDomain = computed(() => {
      const vals = [];
      const a = anchor.value, tg = target.value;
      const useBand = view.band && tg && tg.loP !== null && tg.loP !== undefined;
      if (view.yMode !== 'actual') {
        if (a && a.close !== null) vals.push(a.close);
        if (useBand) vals.push(tg.loP, tg.hiP);
        if (view.trades && trade.value) vals.push(trade.value.entryP, trade.value.targetP, trade.value.stopP);
      }
      const pool = view.yMode === 'tight'
        ? series.value.filter((r) => a && r.t >= a.t)
        : visible.value;
      for (const r of (pool.length ? pool : visible.value)) vals.push(r.close);
      if (!vals.length && a && a.close !== null) vals.push(a.close);
      if (!vals.length) return { v0: 0, v1: 1, empty: true };
      let lo = Math.min(...vals), hi = Math.max(...vals);
      if (hi - lo < 1e-6) { lo -= 1; hi += 1; }
      const padY = (hi - lo) * 0.12;
      return { v0: lo - padY, v1: hi + padY, empty: false };
    });
    const Y = (v) => P.py1 - (v - yDomain.value.v0) / (yDomain.value.v1 - yDomain.value.v0) * (P.py1 - P.y0);
    // ── 右轴量比（%）：固定量程 [-45%, +75%]，映射到点位区 py1..y0（不随窗口拉伸）──
    const YR = (v) => {
      const c = Math.max(QR_MIN, Math.min(QR_MAX, Number(v)));
      return P.py1 - (c - QR_MIN) / (QR_MAX - QR_MIN) * (P.py1 - P.y0);
    };

    // ── 成交量副图（2026-12-16）：只画真实登记的 volume（>0）；缺失/0 诚实留空，不拿均量补造 ──
    // 量比 = 当日成交量 vs 之前 20 个有效交易日均量（与后端 index_volume_state 同口径）
    function volRatioOf(r) {
      if (!r || r.volume === null || !(r.volume > 0)) return null;
      const idx = series.value.findIndex((x) => x.date === r.date);
      if (idx <= 0) return null;
      const prev = [];
      for (let i = idx - 1; i >= 0 && prev.length < 20; i--) {
        const v = series.value[i].volume;
        if (v !== null && v > 0) prev.push(v);
      }
      if (!prev.length) return null;
      const avg = prev.reduce((s, v) => s + v, 0) / prev.length;
      return avg > 0 ? (r.volume / avg - 1) * 100 : null;
    }
    const volInfo = computed(() => {
      if (!view.volume) return { bars: [], max: 0 };
      const rows = visible.value.filter((r) => r.volume !== null && r.volume > 0);
      if (!rows.length) return { bars: [], max: 0 };
      const max = Math.max(...rows.map((r) => r.volume));
      if (!(max > 0)) return { bars: [], max: 0 };
      const dxPx = DAY / (domain.value.t1 - domain.value.t0) * (P.x1 - P.x0);
      const w = Math.max(1.2, Math.min(18, dxPx * 0.62));
      const h = P.y1 - P.vy0;
      const bars = rows.map((r) => {
        const bh = Math.max(1, r.volume / max * (h - 4));
        const chg = r.prevClose !== null && r.prevClose > 0 ? r.close - r.prevClose : 0;
        return {
          date: r.date, x: X(r.t), y: P.y1 - bh, w, h: bh, volume: r.volume,
          color: chg > 0 ? C.up : chg < 0 ? C.down : C.flat,
        };
      });
      return { bars, max };
    });
    const volumeBars = computed(() => volInfo.value.bars);

    // ── 成交量量比线（右轴，默认开）：只连有成交量登记的交易日，缺失日诚实缺席不补点 ──
    const ratioPts = computed(() => {
      if (!view.qratio) return [];
      const out = [];
      for (const r of visible.value) {
        const vr = volRatioOf(r);
        if (vr === null) continue;
        out.push({ date: r.date, x: X(r.t), y: YR(vr), v: vr });
      }
      return out;
    });
    const ratioPath = computed(() => linePath(ratioPts.value, view.smooth));

    const yTicks = computed(() => {
      const d = yDomain.value;
      if (d.empty) return [];
      const step = niceStep(d.v1 - d.v0, 5);
      const out = [];
      for (let v = Math.ceil(d.v0 / step) * step; v <= d.v1 + 1e-9; v += step) out.push({ v, y: Y(v) });
      return out;
    });
    const xTicks = computed(() => {
      const { t0, t1 } = domain.value;
      const span = (t1 - t0) / DAY;
      const step = span <= 16 ? 1 : span <= 40 ? 3 : span <= 90 ? 7 : span <= 200 ? 14 : 30;
      const out = [];
      let t = Math.ceil(t0 / DAY) * DAY;
      const anchorT = anchor.value ? anchor.value.t : t;
      t = anchorT + Math.ceil((t - anchorT) / (step * DAY)) * step * DAY;
      for (; t <= t1; t += step * DAY) out.push({ t, x: X(t), label: span > 200 ? fromUTC(t).slice(0, 7) : md(t) });
      return out;
    });

    // 建档前/后的分界：用该条锚点
    const postT = computed(() => (anchor.value ? anchor.value.t : null));
    // 折线：建档前=背景（暗），建档后=真实走向（亮）
    const pts = computed(() => visible.value.map((r) => ({ ...r, x: X(r.t), y: Y(r.close), post: postT.value !== null ? r.t >= postT.value : false })));
    const pathPre = computed(() => linePath(pts.value.filter((p) => !p.post), view.smooth));
    const pathPost = computed(() => {
      const a = anchor.value;
      const post = pts.value.filter((p) => p.post);
      if (!post.length) return '';
      // 从锚点起笔（锚点日常无行情，用锚点收盘接上，保证线与锚点相连而非凭空开始）
      const head = a && a.close !== null && post[0].t > a.t ? [{ x: X(a.t), y: Y(a.close) }] : [];
      return linePath(head.concat(post), view.smooth);
    });
    const pathArea = computed(() => {
      const d = pathPost.value;
      if (!d) return '';
      const post = pts.value.filter((p) => p.post);
      const a = anchor.value;
      const x0 = a && a.close !== null && post.length && post[0].t > a.t ? X(a.t) : (post[0] ? post[0].x : P.x0);
      const xn = post.length ? post[post.length - 1].x : x0;
      return `${d} L${xn.toFixed(1)},${P.py1} L${x0.toFixed(1)},${P.py1} Z`;
    });

    // 最新一个建档后交易日：直接标在图上，不用悬停就能读到「真实走向」的终点
    const lastPost = computed(() => {
      if (postT.value === null) return null;
      const post = pts.value.filter((p) => p.post);
      if (!post.length) return null;
      const p = post[post.length - 1];
      return { ...p, right: p.x > P.x1 - 160, label: `最新 ${md(p.t)} · ${price(p.close)}` };
    });

    // 目标带几何
    const band = computed(() => {
      const tg = target.value, a = anchor.value;
      if (!view.band || !tg || !a || a.close === null || tg.loP === null || tg.loP === undefined || tg.dueT === null) return null;
      if (tg.dueT <= a.t) return null;
      const xa = Math.max(P.x0, Math.min(P.x1, X(a.t)));
      const xb = Math.max(P.x0, Math.min(P.x1, X(tg.dueT)));
      if (xb - xa < 2) return null;
      const yh = Y(tg.hiP), yl = Y(tg.loP);
      return { xa, xb, yh, yl, poly: `${xa},${yh} ${xb},${yh} ${xb},${yl} ${xa},${yl}`, hiP: tg.hiP, loP: tg.loP, dueT: tg.dueT, kind: tg.kind };
    });

    // 买卖点几何：进场三角标在锚点，目标虚线延伸到结算日，止损虚线在锚点另一侧；
    // hit / stopped 时标实际触发日
    const tradeMarks = computed(() => {
      const tr = trade.value;
      if (!view.trades || !tr || tr.dueT === null) return null;
      const a = anchor.value;
      if (!a || tr.dueT <= a.t) return null;
      const xa = Math.max(P.x0, Math.min(P.x1, X(a.t)));
      const xb = Math.max(P.x0, Math.min(P.x1, X(tr.dueT)));
      if (xb - xa < 2) return null;
      const ye = Y(tr.entryP), yt = Y(tr.targetP), yStop = Y(tr.stopP);
      const tri = tr.buySide
        ? `M${xa},${ye - 8} L${xa - 6},${ye + 4} L${xa + 6},${ye + 4} Z`
        : `M${xa},${ye + 8} L${xa - 6},${ye - 4} L${xa + 6},${ye - 4} Z`;
      const markAt = (date) => {
        if (!date) return null;
        const p = series.value.find((r) => r.date === date);
        return p && inX(p.t) ? { x: X(p.t), y: Y(p.close), date: p.date } : null;
      };
      const hit = tr.tc && tr.tc.outcome === 'hit' ? markAt(tr.tc.hit_date) : null;
      const stopped = tr.tc && tr.tc.outcome === 'stopped' ? markAt(tr.tc.stop_date) : null;
      return { ...tr, xa, xb, ye, yt, yStop, tri, hit, stopped,
        entryColor: tr.buySide ? C.up : C.down, targetColor: tr.buySide ? C.down : C.up };
    });

    // 观察窗 / 待登记区 / 今日线
    const regions = computed(() => {
      const e = entry.value, a = anchor.value;
      const out = { obs: null, pending: null, todayX: null, termX: null, future: null, chainSpan: null };
      if (!e || !a) return out;
      const clampX = (t) => Math.max(P.x0, Math.min(P.x1, X(t)));
      const obs = toUTC(e.due_at);
      const term = toUTC(e.terminal_due_at || e.ferment_due_at);
      if (a && obs !== null && term !== null && obs > a.t && obs < term) {
        const x1 = clampX(a.t), x2 = clampX(obs);
        if (x2 - x1 > 2) out.obs = { x: x1, w: x2 - x1, label: '过程观察窗 · 不计对错' };
      }
      const last = series.value.length ? series.value[series.value.length - 1].t : null;
      if (last !== null && todayT.value > last) {
        const x1 = clampX(last), x2 = clampX(todayT.value);
        if (x2 - x1 > 2) out.pending = { x: x1, w: x2 - x1, label: `行情待登记 · ${md(last)} → ${md(todayT.value)}` };
      }
      if (inX(todayT.value)) out.todayX = X(todayT.value);
      if (term !== null && inX(term)) out.termX = X(term);
      if (todayT.value < domain.value.t1) {
        const x1 = clampX(todayT.value);
        if (P.x1 - x1 > 2) out.future = { x: x1, w: P.x1 - x1 };
      }
      // 自动成链区间：链头建档 → 链头闭环周期终点（链尾）
      const cg = chainGroup.value;
      if (cg && cg.isChain) {
        const c0 = toUTC(cg.head.created_at), c1 = toUTC(cg.end);
        if (c0 !== null && c1 !== null && c1 > c0) {
          const x1 = clampX(c0), x2 = clampX(c1);
          if (x2 - x1 > 2) out.chainSpan = { x: x1, w: x2 - x1, label: `⛓ 链条 · 链头闭环周期至 ${cg.end}（共 ${cg.members.length} 条）` };
        }
      }
      return out;
    });

    // 里程碑旗标：单行紧凑胶囊（标签 · 日期），贴在对应日期线旁（近右边缘时改贴左侧），
    // 四行贪心避让；放不下时在末行向右错开，用引线指回日期线，绝不叠在别的旗标上
    const flags = computed(() => {
      if (!view.miles) return [];
      const used = LANES.map(() => -1e9);
      const out = [];
      for (const m of milestones.value) {
        if (!inX(m.t)) continue;
        const x = X(m.t);
        const txt = `${m.label} · ${md(m.t)}`;
        const w = Math.max(46, textW(txt, 11) + 22);
        const prefer = x + 8 + w <= P.x1 ? x + 8 : x - 8 - w;
        let lane = -1, bx = prefer;
        for (let i = 0; i < LANES.length; i++) { if (prefer > used[i] + 6) { lane = i; break; } }
        if (lane < 0) {
          lane = LANES.length - 1;
          bx = Math.max(prefer, used[lane] + 6);
        }
        bx = Math.max(P.x0 - 30, Math.min(P.x1 - w + 30, bx));
        used[lane] = bx + w;
        const lead = bx > x + 2 ? { x1: x, x2: bx } : (bx + w < x - 2 ? { x1: bx + w, x2: x } : null);
        out.push({ ...m, x, y: LANES[lane], w, bx, lane, txt, lead });
      }
      return out;
    });

    // ── 走向摘要（只给点位与相对锚点累计，不给当日涨跌幅）──
    const stats = computed(() => {
      const a = anchor.value, tg = target.value;
      const post = a ? series.value.filter((r) => r.t >= a.t) : [];
      const last = post.length ? post[post.length - 1] : null;
      const out = {
        anchorClose: a ? a.close : null, anchorDate: a ? a.date : '—', anchorFrom: a ? a.from : '',
        lastClose: last ? last.close : null, lastDate: last ? last.date : '—',
        covered: post.length, deltaPts: null, deltaPct: null, position: '', positionTone: 'flat',
      };
      if (a && a.close !== null && last) {
        out.deltaPts = last.close - a.close;
        out.deltaPct = out.deltaPts / a.close * 100;
        if (tg && tg.loP !== null && tg.loP !== undefined) {
          if (!(last.t > a.t)) { out.position = '建档当日 · 尚未发酵（最新收盘即锚点）'; out.positionTone = 'flat'; }
          else if (last.close > tg.hiP) { out.position = `高于目标带上沿 ${signed(last.close - tg.hiP)} 点`; out.positionTone = 'up'; }
          else if (last.close < tg.loP) { out.position = `低于目标带下沿 ${signed(last.close - tg.loP)} 点`; out.positionTone = 'down'; }
          else { out.position = '仍在目标带内'; out.positionTone = 'flat'; }
        } else out.position = '无目标带可对照';
      } else if (a && a.close !== null) {
        out.position = '建档后暂无行情登记';
      } else out.position = '无锚点点位';
      return out;
    });

    const notes = computed(() => {
      const out = [];
      const e = entry.value, tg = target.value, a = anchor.value;
      if (e && e.is_black_swan) {
        const bs = e.black_swan || {};
        out.push({ tone: 'warn', text: `当前条目是黑天鹅（${bs.source === 'human' ? '人工标记' : 'LLM 判定'}${bs.reason ? '：' + bs.reason : ''}）：本身不开启链、不进统计，并触发熔断保护——黑天鹅时在途重叠的预测与保护期内新建的条目一律标「熔断作废」，直到下一条高影响事件（重大）重新开始。` });
      } else if (e && e.circuit_breaker) {
        const swan = entries.value.find((x) => x.id === e.circuit_breaker_by);
        out.push({ tone: 'warn', text: `当前条目为熔断作废（黑天鹅${swan ? '「' + eventName(swan) + '」' : ''}后的保护期/在途重叠）：不进统计、不自动裁断、不注入分析；图上目标带仅作对照。` });
      } else if (e && e.chain_start) {
        const cg0 = chainGroup.value;
        const mList = cg0 && cg0.isChain ? cg0.members.filter((m) => m.id !== e.id) : [];
        const mTxt = mList.length
          ? `链头闭环周期内经事件链关系归属于该链的 ${mList.length} 条一般/低影响事件已自动并入（${mList.map((m) => (m.created_at || '').slice(5, 10)).join('、')}），只作本图链内节点、不另画带。`
          : '链头闭环周期内还没有事件链关系归属于该链的一般/低影响事件并入。';
        out.push({ tone: 'info', text: `当前条目为链头（高影响事件）：开启一条自动成链，链尾 = 链头闭环周期（${e.chain_end || '—'}）。${mTxt}下一个高影响事件另起新链，黑天鹅触发熔断；目标带按链头自身锚点/窗口/幅度绘制，不跨事件求和。` });
      }
      if (isMock.value) out.push({ tone: 'warn', text: '当前点位为 MOCK 演示数据（未登记真实行情），走势与目标带对照仅供界面验证，不可当实证。到「数据层 · 行情每日登记」补真实收盘。' });
      if (tg && tg.reason) out.push({ tone: 'warn', text: tg.reason });
      if (a && a.close === null) out.push({ tone: 'warn', text: '该条研判取不到锚点收盘点位，目标带与累计变化缺席（不编造点位）。' });
      if (e && !e.key_signals && !e.impact) out.push({ tone: 'info', text: '该条为旧台账条目，未存结构化关键信号与四维影响；下方「影响与依据」只展示已落盘字段。新做一次深度分析即会补齐。' });
      if (view.trades && trade.value) out.push({ tone: 'info', text: '买卖点为规则推导的指数点位参考（建档锚点收盘进、区间远端目标出；止损按 ATR(14) 推导，旧条目固定 ∓5% 为经验初值待校准）；「窗内首触及」与「窗末守住」分列统计，建议仓位按 风险预算 × 强度 × 置信度 × 量能/K线修正推导，可能错——落盘是为了统计胜率，不是投资建议。' });
      const lastP = lastSeries.value;
      if ((view.volume || view.qratio) && lastP && !isMock.value && (lastP.volume === null || lastP.volume <= 0)) {
        out.push({ tone: 'warn', text: `最新交易日（${lastP.date}）成交量未登记，量能柱与量比线在该日缺席；到「数据层 · 行情每日登记」补成交量即可补齐。` });
      }
      return out;
    });

    const detail = computed(() => {
      const sel = pinned.value || hover.value;
      if (!sel) return null;
      if (sel.kind === 'flag') {
        const m = milestones.value.find((x) => x.id === sel.id);
        if (!m) return null;
        return { kind: '里程碑', title: m.label, date: fromUTC(m.t), color: m.color, sub: m.sub, rows: m.detail || {}, goto: m.goto || '', estimate: m.estimate };
      }
      const p = series.value.find((r) => r.date === sel.id);
      if (!p) return null;
      const a = anchor.value;
      const rows = { 收盘点位: price(p.close) };
      if (p.volume !== null && p.volume > 0) {
        const vr = volRatioOf(p);
        rows['成交量'] = fmtVol(p.volume) + (vr !== null ? `（较20日均量 ${signed(vr, 1)}%）` : '');
      }
      if (p.high !== null && p.low !== null && (p.high !== p.close || p.low !== p.close)) { rows['当日区间'] = `${price(p.low)} ~ ${price(p.high)}`; }
      if (a && a.close !== null) {
        rows['相对锚点'] = `${signed(p.close - a.close)} 点 / ${signed((p.close - a.close) / a.close * 100)}%`;
        rows['位置'] = p.t >= a.t ? '建档后（真实走向）' : '建档前（背景）';
      }
      const tg = target.value;
      if (tg && tg.loP !== null && tg.loP !== undefined) rows['目标带'] = `${price(tg.loP)} ~ ${price(tg.hiP)}`;
      return { kind: '交易日', title: p.date, date: p.date, color: p.t >= (a ? a.t : 0) ? C.post : C.axis, sub: '指数收盘点位', rows };
    });

    // 成员 id → 所属链头 id（成链时下拉与图统一以链头为代表）
    function headIdOf(id) {
      const g = chainGroups.value.find((x) => x.members.some((m) => m.id === id));
      return (g && g.isChain) ? g.head.id : id;
    }
    // ── 数据加载 ──
    // 默认选「建档后行情覆盖最多」的一条：进来就能看到真实走向，而不是一张空图
    function pickDefault() {
      const rows = series.value;
      let best = '', bestScore = -1;
      for (const e of entries.value) {
        const c = toUTC(e.created_at);
        if (c === null) continue;
        const score = rows.filter((r) => r.t >= c).length * 1e13 + c;
        if (score > bestScore) { bestScore = score; best = e.id; }
      }
      return best || (entries.value[0] || {}).id || '';
    }
    async function loadAll() {
      loading.value = true;
      error.value = '';
      marketError.value = '';
      try {
        const [v, m] = await Promise.all([
          apiGet('/api/verdicts?status=all&limit=100'),
          apiGet('/api/market/index?days=365').catch((e) => { marketError.value = e.message; return null; }),
        ]);
        // 已废弃卡片不画：废弃是数据治理标记，目标带 / 里程碑都没有意义
        entries.value = (v.entries || []).filter((e) => e.status !== 'deprecated');
        summary.value = v.summary || null;
        market.value = m;
        const keep = entries.value.some((e) => e.id === selectedId.value);
        selectedId.value = headIdOf(keep ? selectedId.value : pickDefault());
        resetView();
      } catch (e) {
        error.value = e.message;
        toast('读取研判台账失败: ' + e.message, 'error');
      }
      loading.value = false;
    }
    function select(id) { selectedId.value = headIdOf(id); pinned.value = null; hover.value = null; resetView(); }
    function resetView() {
      const a = autoDomain.value;
      // 全量跨度超上限时不能沿用全量中心：一年行情 + 240 天上限会把锚点/目标带甩出视野。
      // 改为对齐「锚点→结算日」这段真正要看的窗口，其余历史用滑杆/滚轮拉出来。
      const over = a.span > 240;
      view.span = Math.min(240, Math.max(14, over ? a.focusSpan : a.span));
      view.center = over ? a.focusCenter : a.center;
      clampView();
      view.yMode = 'auto';
      pinned.value = null;
      tip.show = false;
    }
    function resetAll() {
      view.lineWidth = 2.4; view.smooth = true; view.grid = true;
      view.band = true; view.qratio = true; view.volume = false; view.miles = true; view.labels = false; view.trades = false;
      resetView();
      toast('已重置视图与显示选项', 'info', 1800);
    }
    function toggle(k) { view[k] = !view[k]; }

    function onSpan(v) { view.span = Math.max(14, Math.min(240, Number(v) || 60)); clampView(); }

    // K 线式视角操作：按钮/键盘围绕视野中心缩放（不跳轴），左右按视野比例步进；都夹在数据边界内
    function zoomBy(f) {
      view.span = Math.max(14, Math.min(240, view.span * f));
      clampView();
      tip.show = false;
    }
    function panBy(dir, frac = 0.25) {
      view.center += dir * view.span * DAY * frac;
      clampView();
      tip.show = false;
    }

    // ── 交互：滚轮缩放（以光标为锚）/ 拖拽平移 / 悬停十字线 / 点击固定 ──
    let drag = null;
    const toSvgX = (clientX) => {
      const el = svgEl.value;
      if (!el) return 0;
      const r = el.getBoundingClientRect();
      return (clientX - r.left) / (r.width || 1) * VBW;
    };
    const svgXToT = (sx) => domain.value.t0 + (sx - P.x0) / (P.x1 - P.x0) * (domain.value.t1 - domain.value.t0);
    function onWheel(ev) {
      const sx = toSvgX(ev.clientX);
      const tAt = svgXToT(sx);
      // 平滑缩放：按滚轮增量取连续倍率（夹在 0.8~1.25），避免一次滚格就跳太远
      const k = Math.max(0.8, Math.min(1.25, Math.exp((ev.deltaY || 0) * 0.0015)));
      const span = Math.max(14, Math.min(240, view.span * k));
      const frac = Math.max(0, Math.min(1, (sx - P.x0) / (P.x1 - P.x0)));
      view.center = tAt + (0.5 - frac) * span * DAY;
      view.span = span;
      clampView();
      tip.show = false;
    }
    function onDown(ev) {
      if (ev.button !== undefined && ev.button !== 0) return;
      drag = { sx: ev.clientX, center: view.center, moved: false };
      if (ev.currentTarget.setPointerCapture && ev.pointerId !== undefined) {
        try { ev.currentTarget.setPointerCapture(ev.pointerId); } catch (e) { /* 忽略 */ }
      }
    }
    function onMove(ev) {
      const sx = toSvgX(ev.clientX);
      if (drag) {
        const dxSvg = sx - toSvgX(drag.sx);
        if (Math.abs(dxSvg) > 4) drag.moved = true;
        if (drag.moved) {
          view.center = drag.center - dxSvg / (P.x1 - P.x0) * (domain.value.t1 - domain.value.t0);
          clampView();
          tip.show = false;
          return;
        }
      }
      updateTip(ev, sx);
    }
    function updateTip(ev, sx) {
      const canvas = canvasEl.value;
      if (!canvas || sx < P.x0 || sx > P.x1) { tip.show = false; hover.value = null; return; }
      const t = svgXToT(sx);
      let best = null, bd = Infinity;
      for (const p of pts.value) { const d = Math.abs(p.x - sx); if (d < bd) { bd = d; best = p; } }
      const near = best && bd < 26 ? best : null;
      tip.volume = near && near.volume !== null && near.volume > 0 ? near.volume : null;
      tip.volRatio = near ? volRatioOf(near) : null;
      const a = anchor.value, tg = target.value;
      tip.pts = near && a && a.close !== null ? near.close - a.close : null;
      tip.pct = near && a && a.close !== null ? (near.close - a.close) / a.close * 100 : null;
      tip.band = tg && tg.loP !== null && tg.loP !== undefined ? `${price(tg.loP)} ~ ${price(tg.hiP)}` : '';
      tip.extra = near ? (a && near.t >= a.t ? '建档后 · 真实走向' : '建档前 · 背景') : '该日无行情登记';
      const r = canvas.getBoundingClientRect();
      const scale = r.width / VBW;
      tip.show = true;
      const tipW = 220;
      const tipH = tip.volume !== null ? 150 : 132;
      tip.left = Math.max(8, Math.min(r.width - tipW - 12, (near ? near.x : sx) * scale + 14));
      tip.top = Math.max(8, Math.min(r.height - tipH, (near ? near.y : (P.y0 + P.y1) / 2) * scale - 20));
      tip.date = near ? near.date : fromUTC(t);
      tip.close = near ? near.close : null;
      hover.value = near ? { kind: 'point', id: near.date } : null;
      crossX.value = near ? near.x : sx;
      crossY.value = near ? near.y : null;
    }
    const crossX = ref(0), crossY = ref(null);
    function onUp(ev) {
      if (drag && !drag.moved) {
        const sx = toSvgX(ev.clientX);
        const f = flags.value.find((m) => Math.abs(m.x - sx) < m.w / 2 + 4 && ev.clientY !== undefined && isOnLane(ev, m));
        if (f) { pinned.value = pinned.value && pinned.value.id === f.id ? null : { kind: 'flag', id: f.id }; }
        else {
          let best = null, bd = Infinity;
          for (const p of pts.value) { const d = Math.abs(p.x - sx); if (d < bd) { bd = d; best = p; } }
          if (best && bd < 20) pinned.value = pinned.value && pinned.value.id === best.date ? null : { kind: 'point', id: best.date };
          else pinned.value = null;
        }
      }
      drag = null;
    }
    function isOnLane(ev, m) {
      const el = svgEl.value;
      if (!el) return false;
      const r = el.getBoundingClientRect();
      const sy = (ev.clientY - r.top) / (r.height || 1) * VBH;
      return sy >= m.y - 14 && sy <= m.y + 20;
    }
    function onLeave() { drag = null; tip.show = false; hover.value = null; crossY.value = null; }
    function onKey(ev) {
      const k = ev.key;
      if (k === 'ArrowLeft') { panBy(-1, 0.12); ev.preventDefault(); }
      else if (k === 'ArrowRight') { panBy(1, 0.12); ev.preventDefault(); }
      else if (k === '+' || k === '=') { zoomBy(1 / 1.25); ev.preventDefault(); }
      else if (k === '-' || k === '_') { zoomBy(1.25); ev.preventDefault(); }
      else if (k === '0' || k === 'Home') { resetView(); ev.preventDefault(); }
      else if (k === 'Escape') { pinned.value = null; }
    }
    function onDblClick(ev) {
      const t = ev.target;
      if (t && t.closest && t.closest('.gp-flag')) return;   // 双击旗标不误触复位
      resetView();
    }
    function pickFlag(id) { pinned.value = pinned.value && pinned.value.id === id ? null : { kind: 'flag', id }; }
    function gotoEntry(id) {
      if (entries.value.some((e) => e.id === id)) select(id);
    }
    function gotoData() { gotoPanel('datalayer'); }

    // ── 导出：把当前状态（视野/开关/线宽）序列化成立体 SVG，内联样式不依赖外部 CSS ──
    function buildExport() {
      const svg = svgEl.value;
      if (!svg) return '';
      const clone = svg.cloneNode(true);
      clone.querySelectorAll('[data-transient]').forEach((n) => n.remove());
      clone.setAttribute('xmlns', NS);
      clone.setAttribute('width', String(VBW));
      clone.setAttribute('height', String(VBH + 72));
      clone.setAttribute('viewBox', `0 0 ${VBW} ${VBH + 72}`);
      clone.setAttribute('font-family', FONT);
      const bg = document.createElementNS(NS, 'rect');
      bg.setAttribute('x', '0'); bg.setAttribute('y', '0');
      bg.setAttribute('width', String(VBW)); bg.setAttribute('height', String(VBH + 72));
      bg.setAttribute('fill', C.bg);
      clone.insertBefore(bg, clone.firstChild);
      const e = entry.value || {};
      const mk = (y, text, fill, size, weight) => {
        const t = document.createElementNS(NS, 'text');
        t.setAttribute('x', String(P.x0)); t.setAttribute('y', String(y));
        t.setAttribute('fill', fill); t.setAttribute('font-size', String(size));
        if (weight) t.setAttribute('font-weight', weight);
        t.textContent = text;
        return t;
      };
      clone.appendChild(mk(VBH + 26, `研判时间线 · ${e.id ? clip(eventName(e), 60) : ''}`, C.text, 15, '600'));
      clone.appendChild(mk(VBH + 48,
        `${fromUTC(domain.value.t0)} → ${fromUTC(domain.value.t1)} · 锚点 ${stats.value.anchorDate} ${price(stats.value.anchorClose)} · `
        + `数据源 ${source.value === 'user_feed' ? '用户每日 feed' : source.value === 'mock' ? 'MOCK 演示' : '无'} · 导出 ${new Date().toISOString().slice(0, 16).replace('T', ' ')}`,
        C.text3, 11));
      return '<?xml version="1.0" encoding="UTF-8"?>\n' + new XMLSerializer().serializeToString(clone);
    }
    function exportSVG() {
      const s = buildExport();
      if (!s) { toast('图尚未渲染，无法导出', 'error'); return; }
      const e = entry.value || {};
      const blob = new Blob([s], { type: 'image/svg+xml;charset=utf-8' });
      const url = URL.createObjectURL(blob);
      const a = document.createElement('a');
      a.href = url;
      a.download = `研判时间线_${(e.id ? clip(eventName(e), 24) : 'export').replace(/[\\/:*?"<>|\s]+/g, '_')}_${fromUTC(Date.now())}.svg`;
      document.body.appendChild(a); a.click(); a.remove();
      setTimeout(() => URL.revokeObjectURL(url), 2000);
      toast('已导出当前状态的 SVG', 'success');
    }
    async function copySVG() {
      const s = buildExport();
      if (!s) { toast('图尚未渲染，无法复制', 'error'); return; }
      try {
        await navigator.clipboard.writeText(s);
        toast('SVG 源码已复制到剪贴板', 'success');
      } catch (err) {
        toast('复制失败（浏览器未授权剪贴板），已改为下载', 'warning');
        exportSVG();
      }
    }

    watch(() => store.verdictReload, loadAll);
    onActivated(loadAll);
    onMounted(() => { if (!entries.value.length) loadAll(); });
    onBeforeUnmount(() => { drag = null; });

    // 下拉按链分组展示（自动成链）：链头代表整条链（标注链尾闭环日），独立条目单独一项
    const optionLabel = (e) => {
      const tag = e.is_black_swan ? '黑天鹅' : e.circuit_breaker ? '熔断作废' : e.chain_role === 'head' ? '链头' : '';
      return [(e.created_at || '').slice(0, 10), tag, clip(eventName(e), 30), VERDICT[e.verdict] || '—'].filter(Boolean).join(' · ');
    };
    const groupLabel = (g) => {
      if (!g.isChain) return optionLabel(g.head);
      const n = g.members.length - 1;
      return `⛓ ${(g.head.created_at || '').slice(5, 10)} ${clip(eventName(g.head), 26)}`
        + `（链头${n ? ` · 含 ${n} 条自动成链` : ''} · 闭环至 ${g.end || '—'}）`;
    };
    const verdictTone = (v) => (v === 'bullish' ? 'up' : v === 'bearish' ? 'down' : 'flat');

    // 手段 chips：建档时落盘的 judgment_trace（旧条目缺失时隐藏，不补造）
    const meansChips = computed(() => {
      const e = entry.value;
      const t = e && e.judgment_trace;
      if (!t) return [];
      const w = t.weights || {};
      const pct = (x) => Math.round((x || 0) * 100) + '%';
      const out = [
        { label: w.kb_abstain ? 'KB 零命中弃权' : `KB 佐证 ${pct(w.kb)}`, tone: w.kb_abstain ? 'abstain' : 'hit' },
        { label: `规则基线 ${pct((t.rule || {}).weight)}`, tone: 'rule' },
        { label: `LLM 研判 ${pct((t.llm || {}).weight)}`, tone: 'llm' },
      ];
      if (e.degraded) out.push({ label: 'LLM 缺幅度 · 仅规则', tone: 'warn' });
      return out;
    });

    // 幅度可归因分解（2026-12）：事件项 α + 市场项 g；旧条目无 decomposition 返回 null（不补造）
    const decompOf = (e) => star50Decomposition(e && e.star50_impact);

    // 折叠卡片头摘要：收起时也能一眼知道里面有多少内容
    const impactSummary = computed(() => {
      const e = entry.value;
      if (!e) return '';
      const dims = DIMS.filter((d) => e.impact && e.impact[d.key]).length;
      const sigs = (e.key_signals || []).length;
      return [dims ? `${dims} 维影响` : '', sigs ? `${sigs} 条信号` : ''].filter(Boolean).join(' · ');
    });
    const relationSummary = computed(() => {
      const r = relations.value;
      const n = (r.prev ? 1 : 0) + r.next.length;
      return n ? `${n} 个关联事件` : '';
    });
    const circuitByLabel = (e) => {
      const s = entries.value.find((x) => x.id === (e && e.circuit_breaker_by));
      return s ? `${(s.created_at || '').slice(0, 10)} ${eventName(s)}` : ((e && e.circuit_breaker_by) || '');
    };

    return {
      VBW, VBH, P, C, entries, selectedId, loading, error, market, marketError, view, entry,
      chainGroups, chainGroup, chainMembers,
      series, anchor, target, milestones, relations, flags, pts, pathPre, pathPost, pathArea, band, regions,
      volInfo, volumeBars, fmtVol,
      YR, ratioPts, ratioPath, QR_MIN, QR_MAX, QR_THRESHOLD, QR_TICKS,
      lastSeries,
      impactSummary, relationSummary, circuitByLabel,
      trade, tradeMarks, tradeOutcomeText, tradeWinRate,
      domain, yDomain, xTicks, yTicks, stats, notes, detail, pinned, hover, tip, svgEl, canvasEl,
      crossX, crossY, source, isMock, todayT, lastPost,
      showGuide, moreOpen, showImpact, showChain,
      loadAll, select, resetView, resetAll, toggle, onSpan, zoomBy, panBy, onWheel, onDown, onMove, onUp, onLeave, onKey, onDblClick,
      pickFlag, gotoEntry, gotoData, exportSVG, copySVG, optionLabel, groupLabel, verdictTone, meansChips,
      decompOf,
      fromUTC, md, price, signed, clip, eventName, newsHead, VERDICT, GRADE, RELATION, REVIEW, DIMS,
      bandOn: computed(() => view.band), milesOn: computed(() => view.miles),
    };
  },
  template: `
  <div class="panel active gp-panel">
    <div class="panel-header gp-head">
      <div class="gp-head-txt">
        <h2>研判时间线 <span class="gp-kicker">科创50 真实走势 · 目标点位带 · 里程碑</span></h2>
        <p>每条研判（或自动成链的整条链）之后，指数实际走到哪个点位、目标点位带在哪、路上有哪些关键节点。高影响事件（重大）为链头，链头闭环周期内经事件链关系（增强/削弱/覆盖）归属于该链的一般/低影响事件自动并入同一条链、链尾即链头闭环周期；下一个高影响事件另起新链，黑天鹅触发熔断。只画台账与行情里真实存在的数据，缺数据就留空不补造。</p>
      </div>
      <div class="gp-head-act">
        <span class="gp-src" :class="isMock ? 'mock' : (source === 'user_feed' ? 'real' : 'none')">
          <i class="gp-src-dot"></i>{{ source === 'user_feed' ? '真实 feed' : source === 'mock' ? 'MOCK 演示' : '无行情' }}
        </span>
        <button class="btn btn-secondary btn-xs" @click="loadAll">刷新</button>
      </div>
    </div>

    <loading-box :show="loading" text="正在读取研判台账与指数点位..."></loading-box>
    <div v-if="error" class="gp-error">读取研判台账失败：{{ error }}</div>
    <div v-if="marketError" class="gp-error">指数点位接口失败：{{ marketError }}（目标带与里程碑仍可显示）</div>

    <template v-if="entries.length">
      <!-- 控制区：主行只选条目 + 5 个核心显示开关；视图微调全部收进「更多设置」 -->
      <div class="gp-controls">
        <div class="gp-ctl-row gp-ctl-pick">
          <label class="gp-ctl gp-ctl-entry">
            <span class="gp-ctl-k">研判 / 链</span>
            <select class="input" :value="selectedId" @change="select($event.target.value)">
              <option v-for="g in chainGroups" :key="g.key" :value="g.head.id">{{ groupLabel(g) }}</option>
            </select>
          </label>
        </div>
        <div class="gp-ctl-row gp-ctl-toggles">
          <span class="gp-ctl-label">图上显示</span>
          <button class="gp-sw" :class="{ on: view.band }" :aria-pressed="view.band" @click="toggle('band')"><i></i>目标带</button>
          <button class="gp-sw" :class="{ on: view.miles }" :aria-pressed="view.miles" @click="toggle('miles')"><i></i>里程碑</button>
          <button class="gp-sw" :class="{ on: view.trades }" :aria-pressed="view.trades" @click="toggle('trades')"><i></i>买卖点</button>
          <button class="gp-sw" :class="{ on: view.volume }" :aria-pressed="view.volume" @click="toggle('volume')"><i></i>成交量</button>
          <button class="gp-sw" :class="{ on: view.qratio }" :aria-pressed="view.qratio" @click="toggle('qratio')"><i></i>量比</button>
          <button class="gp-more-btn" :class="{ open: moreOpen }" :aria-expanded="moreOpen" @click="moreOpen = !moreOpen">更多设置<span class="gp-caret" :class="{ open: moreOpen }">▾</span></button>
        </div>
        <div class="gp-more" v-show="moreOpen">
          <label class="gp-ctl">
            <span class="gp-ctl-k">视野跨度 <b>{{ Math.round(view.span) }} 天</b></span>
            <input type="range" min="14" max="240" step="1" :value="view.span" @input="onSpan($event.target.value)">
          </label>
          <label class="gp-ctl">
            <span class="gp-ctl-k">线宽 <b>{{ view.lineWidth.toFixed(1) }}</b></span>
            <input type="range" min="1" max="5" step="0.2" v-model.number="view.lineWidth">
          </label>
          <label class="gp-ctl gp-ctl-sel">
            <span class="gp-ctl-k">Y 轴范围</span>
            <select class="input" v-model="view.yMode">
              <option value="auto">自适应（含目标带）</option>
              <option value="actual">仅实际走势</option>
              <option value="tight">紧凑（建档后）</option>
            </select>
          </label>
          <div class="gp-more-sw">
            <button class="gp-sw" :class="{ on: view.grid }" :aria-pressed="view.grid" @click="toggle('grid')"><i></i>网格</button>
            <button class="gp-sw" :class="{ on: view.smooth }" :aria-pressed="view.smooth" @click="toggle('smooth')"><i></i>平滑曲线</button>
            <button class="gp-sw" :class="{ on: view.labels }" :aria-pressed="view.labels" @click="toggle('labels')"><i></i>点位标签</button>
          </div>
          <div class="gp-more-act">
            <button class="btn btn-secondary btn-xs" @click="resetAll">重置</button>
            <button class="btn btn-secondary btn-xs" @click="exportSVG">导出 SVG</button>
            <button class="btn btn-secondary btn-xs" @click="copySVG">复制 SVG</button>
            <button class="btn btn-primary btn-xs" @click="gotoData">去登记行情</button>
          </div>
        </div>
      </div>

      <!-- 怎么看这张图：规则 + 图例合一，可收起 -->
      <div class="gp-guide">
        <button class="gp-guide-head" @click="showGuide = !showGuide" :aria-expanded="showGuide">
          <span class="gp-guide-title">怎么看这张图</span>
          <span class="gp-guide-sub">7 条规则，30 秒看懂</span>
          <span class="gp-caret" :class="{ open: showGuide }">▾</span>
        </button>
        <div class="gp-guide-body" v-show="showGuide">
          <div class="gp-guide-grid">
            <div class="gp-rule"><i class="gp-rule-sw line"></i>
              <div><b>真实走势（蓝线）</b><p>科创50 每日收盘点位。亮蓝 = 建档之后，暗灰 = 建档之前。</p></div></div>
            <div class="gp-rule"><i class="gp-rule-sw ratio"></i>
              <div><b>量比线（右轴黄线）</b><p>当日成交量较前 20 个有效交易日均量的增减幅%；右轴固定量程 −45% ~ +75%，0% 灰虚线为基准，+10% 黄虚线为放量阈值。成交量缺失的日期诚实缺席。</p></div></div>
            <div class="gp-rule"><i class="gp-rule-sw anchor"></i>
              <div><b>建档锚点（紫线）</b><p>建档日收盘点位，是目标带与「相对锚点涨跌」的计算基准。</p></div></div>
            <div class="gp-rule"><i class="gp-rule-sw band"></i>
              <div><b>目标点位带（琥珀带）</b><p>锚点 × (1 + 预期幅度区间)，从建档日横向延伸到结算日；带右端即结算日。</p></div></div>
            <div class="gp-rule"><i class="gp-rule-sw flag"></i>
              <div><b>里程碑旗标（顶部）</b><p>链头（高影响事件）/ 链成员（链头闭环周期内经事件链关系归属于该链的一般影响事件）/ 链条闭环（链头闭环周期终点）/ 下一节点 / 人工裁决 / 终局结算；黑天鹅 / 熔断作废各有旗标。成链时目标带按链头自身口径绘制，低影响事件只作链内节点。点旗标看判据与依据。</p></div></div>
            <div class="gp-rule"><i class="gp-rule-sw trade"></i>
              <div><b>买卖点（可选开关）</b><p>三角 = 锚点进场，上方/下方虚线 = 区间远端出场，另一侧短虚线 = 止损（新条目按 ATR(14) 推导，旧条目 ∓5% 经验初值）；仓位 = 风险预算 × 强度 × 置信度 × 量能/K线修正。规则推导，可能错。</p></div></div>
            <div class="gp-rule"><i class="gp-rule-sw hatch"></i>
              <div><b>斜纹区（观察窗 / 待登记）</b><p>斜纹 = 过程观察窗或行情待登记段；缺行情、无锚点、无幅度一律留空，不补造点位。</p></div></div>
          </div>
          <p class="gp-guide-foot">幅度区间为经验基线推算（非实测）；涨跌不等于判断对错，裁决权在人。终局口径 = 长窗口累计，旧短期口径 reaction_v1 与之不混算。</p>
        </div>
      </div>

      <div class="gp-stage">
        <div class="gp-chart-bar">
          <span class="gp-chart-range">视野 <b>{{ fromUTC(domain.t0) }} → {{ fromUTC(domain.t1) }}</b> · {{ Math.round(view.span) }} 天</span>
          <span class="gp-chart-bar-hint">按钮或方向键平移 · 按钮 / 滚轮缩放 · 双击画布复位</span>
          <div class="gp-toolbar" role="toolbar" aria-label="走势图视野控制">
            <button class="gp-tool" @click="panBy(-1)" title="左移视野（←）" aria-label="左移视野">◀ 左移</button>
            <button class="gp-tool" @click="panBy(1)" title="右移视野（→）" aria-label="右移视野">右移 ▶</button>
            <span class="gp-tool-sep"></span>
            <button class="gp-tool" @click="zoomBy(1 / 1.25)" title="放大（+ / 滚轮向上）" aria-label="放大">＋ 放大</button>
            <button class="gp-tool" @click="zoomBy(1.25)" title="缩小（- / 滚轮向下）" aria-label="缩小">－ 缩小</button>
            <span class="gp-tool-sep"></span>
            <button class="gp-tool" @click="resetView" title="复位到默认视野（0 / Home / 双击画布）" aria-label="复位视野">⤢ 复位</button>
          </div>
        </div>
        <div class="gp-canvas" ref="canvasEl">
          <svg ref="svgEl" class="gp-svg" :viewBox="'0 0 ' + VBW + ' ' + VBH" preserveAspectRatio="xMidYMid meet"
               :font-family="'Segoe UI,PingFang SC,Microsoft YaHei,system-ui,sans-serif'" tabindex="0"
               @wheel.prevent="onWheel" @pointerdown="onDown" @pointermove="onMove"
               @pointerup="onUp" @pointercancel="onLeave" @pointerleave="onLeave" @keydown="onKey"
               @dblclick="onDblClick">
            <defs>
              <linearGradient id="gpLine" x1="0" y1="0" x2="1" y2="0">
                <stop offset="0%" :stop-color="C.line"></stop>
                <stop offset="100%" :stop-color="C.lineEnd"></stop>
              </linearGradient>
              <linearGradient id="gpArea" x1="0" y1="0" x2="0" y2="1">
                <stop offset="0%" stop-color="rgba(56,189,248,.28)"></stop>
                <stop offset="100%" stop-color="rgba(56,189,248,0)"></stop>
              </linearGradient>
              <linearGradient id="gpBand" x1="0" y1="0" x2="0" y2="1">
                <stop offset="0%" stop-color="rgba(245,165,36,.22)"></stop>
                <stop offset="100%" stop-color="rgba(245,165,36,.05)"></stop>
              </linearGradient>
              <radialGradient id="gpGlow" cx="18%" cy="0%" r="72%">
                <stop offset="0%" stop-color="rgba(99,102,241,.16)"></stop>
                <stop offset="100%" stop-color="rgba(99,102,241,0)"></stop>
              </radialGradient>
              <pattern id="gpHatch" width="7" height="7" patternTransform="rotate(45)" patternUnits="userSpaceOnUse">
                <line x1="0" y1="0" x2="0" y2="7" stroke="rgba(148,163,184,.16)" stroke-width="2"></line>
              </pattern>
              <filter id="gpSoft" x="-40%" y="-40%" width="180%" height="180%">
                <feGaussianBlur stdDeviation="4" result="b"></feGaussianBlur>
                <feMerge><feMergeNode in="b"></feMergeNode><feMergeNode in="SourceGraphic"></feMergeNode></feMerge>
              </filter>
              <clipPath id="gpPlotClip">
                <rect :x="P.x0" :y="P.y0" :width="P.x1 - P.x0" :height="P.py1 - P.y0"></rect>
              </clipPath>
            </defs>

            <rect x="0" y="0" :width="VBW" :height="VBH" :fill="C.bg"></rect>
            <rect x="0" y="0" :width="VBW" :height="VBH" fill="url(#gpGlow)"></rect>
            <rect :x="P.x0" :y="P.y0" :width="P.x1 - P.x0" :height="P.y1 - P.y0" :fill="C.plot" rx="6"></rect>

            <!-- 观察窗 / 待登记区 / 今日之后 -->
            <rect v-if="regions.future" :x="regions.future.x" :y="P.y0" :width="regions.future.w" :height="P.y1 - P.y0" fill="rgba(99,102,241,.05)"></rect>
            <!-- 自动成链区间：链头建档 → 链头闭环周期终点（链尾） -->
            <g v-if="regions.chainSpan">
              <rect :x="regions.chainSpan.x" :y="P.y0" :width="regions.chainSpan.w" :height="P.y1 - P.y0" fill="rgba(244,114,182,.055)"></rect>
              <line :x1="regions.chainSpan.x" :x2="regions.chainSpan.x" :y1="P.y0" :y2="P.y1" :stroke="C.chain" stroke-width="1" stroke-dasharray="3 4" opacity=".5"></line>
              <line :x1="regions.chainSpan.x + regions.chainSpan.w" :x2="regions.chainSpan.x + regions.chainSpan.w" :y1="P.y0" :y2="P.y1" :stroke="C.chain" stroke-width="1" stroke-dasharray="3 4" opacity=".5"></line>
              <text :x="regions.chainSpan.x + 8" :y="P.py1 - 44" :fill="C.chain" font-size="10" opacity=".85">{{ regions.chainSpan.label }}</text>
            </g>
            <g v-if="regions.obs">
              <rect :x="regions.obs.x" :y="P.y0" :width="regions.obs.w" :height="P.y1 - P.y0" :fill="C.observe"></rect>
              <rect :x="regions.obs.x" :y="P.y0" :width="regions.obs.w" :height="P.y1 - P.y0" fill="url(#gpHatch)" opacity=".5"></rect>
              <text :x="regions.obs.x + 8" :y="P.py1 - 26" :fill="C.text3" font-size="10">{{ regions.obs.label }}</text>
            </g>
            <g v-if="regions.pending">
              <rect :x="regions.pending.x" :y="P.y0" :width="regions.pending.w" :height="P.y1 - P.y0" :fill="C.pending"></rect>
              <rect :x="regions.pending.x" :y="P.y0" :width="regions.pending.w" :height="P.y1 - P.y0" fill="url(#gpHatch)"></rect>
              <text :x="regions.pending.x + 8" :y="P.py1 - 10" :fill="C.text3" font-size="10">{{ regions.pending.label }}</text>
            </g>

            <!-- 网格与坐标 -->
            <g v-if="view.grid">
              <line v-for="t in yTicks" :key="'gy' + t.v" :x1="P.x0" :x2="P.x1" :y1="t.y" :y2="t.y" :stroke="C.grid" stroke-width="1"></line>
              <line v-for="t in xTicks" :key="'gx' + t.t" :x1="t.x" :x2="t.x" :y1="P.y0" :y2="P.y1" :stroke="C.grid" stroke-width="1"></line>
            </g>
            <line :x1="P.x0" :x2="P.x1" :y1="P.y1" :y2="P.y1" :stroke="C.gridStrong" stroke-width="1"></line>
            <line :x1="P.x0" :x2="P.x0" :y1="P.y0" :y2="P.y1" :stroke="C.gridStrong" stroke-width="1"></line>
            <text v-for="t in yTicks" :key="'yl' + t.v" :x="P.x0 - 10" :y="t.y + 4" :fill="C.text2" font-size="11" text-anchor="end">{{ t.v.toFixed(0) }}</text>
            <text v-for="t in xTicks" :key="'xl' + t.t" :x="t.x" :y="P.y1 + 20" :fill="C.text2" font-size="11" text-anchor="middle">{{ t.label }}</text>
            <text :x="P.x0 - 10" :y="P.y0 - 12" :fill="C.text3" font-size="10" text-anchor="end">点位</text>
            <g v-if="view.qratio">
              <line :x1="P.x1" :x2="P.x1" :y1="P.y0" :y2="P.y1" :stroke="C.gridStrong" stroke-width="1"></line>
              <text v-for="t in QR_TICKS" :key="'qrl' + t" :x="P.x1 + 8" :y="YR(t) + 4" :fill="C.ratio" opacity=".85" font-size="10" text-anchor="start">{{ (t > 0 ? '+' : '') + t }}%</text>
              <text :x="P.x1 + 8" :y="P.y0 - 12" :fill="C.ratio" font-size="10" text-anchor="start">量比%</text>
            </g>
            <text :x="P.x1" :y="P.y1 + 40" :fill="C.text3" font-size="10" text-anchor="end">{{ fromUTC(domain.t0) }} → {{ fromUTC(domain.t1) }}</text>

            <!-- 成交量副图（真实 feed volume；缺失/0 诚实留空） -->
            <g v-if="view.volume">
              <line :x1="P.x0" :x2="P.x1" :y1="P.vy0" :y2="P.vy0" :stroke="C.gridStrong" stroke-width="1"></line>
              <rect v-for="b in volumeBars" :key="'vol' + b.date" :x="b.x - b.w / 2" :y="b.y" :width="b.w" :height="b.h" :fill="b.color" opacity="0.75"></rect>
              <text :x="P.x0 - 10" :y="P.vy0 + 12" :fill="C.text3" font-size="10" text-anchor="end">成交量</text>
              <text v-if="volInfo.max" :x="P.x0 - 10" :y="P.vy0 + 28" :fill="C.text3" font-size="9.5" text-anchor="end">{{ fmtVol(volInfo.max) }}</text>
              <text v-if="!volumeBars.length && !isMock" :x="(P.x0 + P.x1) / 2" :y="(P.vy0 + P.y1) / 2" :fill="C.text3" font-size="11" text-anchor="middle">当前视野内无成交量登记（在数据层登记成交量后显示）</text>
            </g>

            <!-- 量比参照线：0% 基准（灰虚线）与 +10% 放量阈值（黄虚线） -->
            <g v-if="view.qratio">
              <line :x1="P.x0" :x2="P.x1" :y1="YR(0)" :y2="YR(0)" :stroke="C.text2" stroke-width="1" stroke-dasharray="4 4" opacity=".5"></line>
              <line :x1="P.x0" :x2="P.x1" :y1="YR(QR_THRESHOLD)" :y2="YR(QR_THRESHOLD)" :stroke="C.ratio" stroke-width="1" stroke-dasharray="6 4" opacity=".45"></line>
              <text :x="P.x0 + 8" :y="YR(QR_THRESHOLD) - 5" :fill="C.ratio" font-size="10" opacity=".9" paint-order="stroke" :stroke="C.plot" stroke-width="3" stroke-linejoin="round">放量阈值 +{{ QR_THRESHOLD }}%</text>
            </g>

            <!-- 目标点位带 -->
            <g v-if="band">
              <polygon :points="band.poly" fill="url(#gpBand)"></polygon>
              <line :x1="band.xa" :x2="band.xb" :y1="band.yh" :y2="band.yh" :stroke="C.bandEdge" stroke-width="1.4" stroke-dasharray="6 4"></line>
              <line :x1="band.xa" :x2="band.xb" :y1="band.yl" :y2="band.yl" :stroke="C.bandEdge" stroke-width="1.4" stroke-dasharray="6 4"></line>
              <text v-if="!(tradeMarks && tradeMarks.buySide)" :x="band.xb - 6" :y="band.yh - 7" :fill="C.band" font-size="11" text-anchor="end" font-weight="600">目标带 {{ price(band.loP) }} ~ {{ price(band.hiP) }}</text>
            </g>

            <!-- 真实走向 -->
            <path v-if="pathArea" :d="pathArea" fill="url(#gpArea)"></path>
            <path v-if="pathPre" :d="pathPre" fill="none" :stroke="C.axis" :stroke-width="view.lineWidth * 0.7" stroke-linecap="round" stroke-linejoin="round" opacity=".55"></path>
            <path v-if="pathPost" :d="pathPost" fill="none" stroke="url(#gpLine)" :stroke-width="view.lineWidth" stroke-linecap="round" stroke-linejoin="round" filter="url(#gpSoft)"></path>
            <g v-for="p in pts" :key="p.date">
              <circle :cx="p.x" :cy="p.y" :r="p.post ? 4 : 3" :fill="p.post ? C.post : C.plot" :stroke="p.post ? C.post : C.axis" stroke-width="1.6"></circle>
              <text v-if="view.labels" :x="p.x" :y="p.y - 10" :fill="p.post ? C.text : C.text3" font-size="10" text-anchor="middle">{{ price(p.close) }}</text>
            </g>

            <!-- 成交量量比线（右轴黄线，固定量程 -45% ~ +75%） -->
            <g v-if="view.qratio">
              <path v-if="ratioPts.length > 1" :d="ratioPath" fill="none" :stroke="C.ratio" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" opacity=".92" clip-path="url(#gpPlotClip)"></path>
              <circle v-if="ratioPts.length === 1" :cx="ratioPts[0].x" :cy="ratioPts[0].y" r="2.6" :fill="C.ratio"></circle>
            </g>

            <g v-if="lastPost">
              <circle :cx="lastPost.x" :cy="lastPost.y" r="8" fill="none" :stroke="C.post" stroke-width="1.4" opacity=".55"></circle>
              <text :x="lastPost.right ? lastPost.x - 12 : lastPost.x + 12" :y="lastPost.y - 12" :fill="C.post" font-size="11" font-weight="600" :text-anchor="lastPost.right ? 'end' : 'start'" paint-order="stroke" :stroke="C.plot" stroke-width="3.5" stroke-linejoin="round">{{ lastPost.label }}</text>
            </g>

            <!-- 锚点 / 结算日 / 今日 -->
            <g v-if="anchor && anchor.close !== null">
              <line :x1="P.x0 + (anchor.t - domain.t0) / (domain.t1 - domain.t0) * (P.x1 - P.x0)" :x2="P.x0 + (anchor.t - domain.t0) / (domain.t1 - domain.t0) * (P.x1 - P.x0)"
                    :y1="P.y0" :y2="P.y1" :stroke="C.anchor" stroke-width="1.2" stroke-dasharray="4 4" opacity=".75"></line>
              <circle :cx="P.x0 + (anchor.t - domain.t0) / (domain.t1 - domain.t0) * (P.x1 - P.x0)" :cy="P.py1 - (anchor.close - yDomain.v0) / (yDomain.v1 - yDomain.v0) * (P.py1 - P.y0)"
                      r="6" :fill="C.bg" :stroke="C.anchor" stroke-width="2.4"></circle>
              <text :x="P.x0 + (anchor.t - domain.t0) / (domain.t1 - domain.t0) * (P.x1 - P.x0) + 8" :y="P.y0 + 16" :fill="C.anchor" font-size="11" font-weight="600">建档 {{ md(anchor.t) }} · {{ price(anchor.close) }}</text>
            </g>
            <g v-if="regions.termX !== null">
              <line :x1="regions.termX" :x2="regions.termX" :y1="P.y0" :y2="P.y1" :stroke="C.due" stroke-width="1.4" stroke-dasharray="7 5" opacity=".85"></line>
              <text :x="regions.termX - 6" :y="P.y0 + 34" :fill="C.due" font-size="11" text-anchor="end" font-weight="600">{{ target && target.kind === 'terminal' ? '终局结算' : '观察窗截止' }}</text>
            </g>
            <g v-if="regions.todayX !== null">
              <line :x1="regions.todayX" :x2="regions.todayX" :y1="P.y0" :y2="P.y1" :stroke="C.today" stroke-width="1" stroke-dasharray="2 4" opacity=".6"></line>
              <text :x="regions.todayX" :y="P.y0 + 13" :fill="C.today" font-size="10" opacity=".8" text-anchor="middle" paint-order="stroke" :stroke="C.plot" stroke-width="3" stroke-linejoin="round">今日</text>
            </g>

            <!-- 买卖点推荐：建档锚点进（三角）、区间远端出（虚线）；可能错，落盘供胜率统计 -->
            <g v-if="tradeMarks">
              <line :x1="tradeMarks.xa" :x2="tradeMarks.xb" :y1="tradeMarks.yt" :y2="tradeMarks.yt" :stroke="tradeMarks.targetColor" stroke-width="1.6" stroke-dasharray="8 4" opacity=".9"></line>
              <text :x="tradeMarks.xb - 6" :y="tradeMarks.yt + (tradeMarks.buySide ? -7 : 15)" :fill="tradeMarks.targetColor" font-size="11" text-anchor="end" font-weight="600">{{ tradeMarks.targetLabel }} {{ price(tradeMarks.targetP) }}</text>
              <line :x1="tradeMarks.xa" :x2="tradeMarks.xb" :y1="tradeMarks.yStop" :y2="tradeMarks.yStop" :stroke="C.swan" stroke-width="1.2" stroke-dasharray="3 4" opacity=".8"></line>
              <text :x="tradeMarks.xb - 6" :y="tradeMarks.yStop + (tradeMarks.buySide ? 15 : -7)" :fill="C.swan" font-size="10.5" text-anchor="end" font-weight="600">止损 {{ price(tradeMarks.stopP) }}（{{ tradeMarks.stopPct }}%）</text>
              <path :d="tradeMarks.tri" :fill="tradeMarks.entryColor" :stroke="C.bg" stroke-width="1.2"></path>
              <text :x="tradeMarks.xa + 10" :y="tradeMarks.ye + (tradeMarks.buySide ? -10 : 18)" :fill="tradeMarks.entryColor" font-size="11" font-weight="600">{{ tradeMarks.entryLabel }} {{ price(tradeMarks.entryP) }} · {{ tradeMarks.posPct }}%仓</text>
              <g v-if="tradeMarks.hit">
                <path :d="'M' + tradeMarks.hit.x + ',' + (tradeMarks.hit.y - 7) + ' L' + (tradeMarks.hit.x + 7) + ',' + tradeMarks.hit.y + ' L' + tradeMarks.hit.x + ',' + (tradeMarks.hit.y + 7) + ' L' + (tradeMarks.hit.x - 7) + ',' + tradeMarks.hit.y + ' Z'" :fill="C.review" :stroke="C.bg" stroke-width="1.2"></path>
                <text :x="tradeMarks.hit.x" :y="tradeMarks.hit.y - 12" :fill="C.review" font-size="10.5" text-anchor="middle" font-weight="600">✓ 触及 {{ tradeMarks.hit.date.slice(5) }}</text>
              </g>
              <g v-if="tradeMarks.stopped">
                <circle :cx="tradeMarks.stopped.x" :cy="tradeMarks.stopped.y" r="5" :fill="C.swan" :stroke="C.bg" stroke-width="1.2"></circle>
                <text :x="tradeMarks.stopped.x" :y="tradeMarks.stopped.y + (tradeMarks.buySide ? 20 : -12)" :fill="C.swan" font-size="10.5" text-anchor="middle" font-weight="600">✗ 止损 {{ tradeMarks.stopped.date.slice(5) }}</text>
              </g>
            </g>

            <!-- 里程碑旗标（单行紧凑胶囊；贴在日期线旁，同行拥挤时错行避让，引线指回日期线） -->
            <g v-for="m in flags" :key="m.id" class="gp-flag" :class="{ active: pinned && pinned.id === m.id }" :opacity="m.dim ? 0.5 : 1" @click.stop="pickFlag(m.id)">
              <line :x1="m.x" :x2="m.x" :y1="m.lead ? m.y : m.y + 12" :y2="P.y1" :stroke="m.color" stroke-width="1" stroke-dasharray="2 5" opacity=".28"></line>
              <line v-if="m.lead" :x1="m.lead.x1" :x2="m.lead.x2" :y1="m.y" :y2="m.y" :stroke="m.color" stroke-width="1" opacity=".55"></line>
              <rect :x="m.bx" :y="m.y - 10" :width="m.w" height="20" rx="5" :fill="C.plot" :stroke="m.color" stroke-width="1.2" :stroke-dasharray="m.dim ? '4 3' : null" opacity=".96"></rect>
              <rect :x="m.bx" :y="m.y - 10" width="3" height="20" rx="1.5" :fill="m.color"></rect>
              <text :x="m.bx + 9" :y="m.y + 4" :fill="C.text" font-size="11" font-weight="600">{{ m.txt }}</text>
              <circle :cx="m.x" :cy="P.y1" r="3.4" :fill="m.color"></circle>
            </g>

            <!-- 十字线（导出时剔除） -->
            <g data-transient="1" v-if="tip.show">
              <line :x1="crossX" :x2="crossX" :y1="P.y0" :y2="P.y1" :stroke="C.text2" stroke-width="1" opacity=".45"></line>
              <circle v-if="crossY !== null" :cx="crossX" :cy="crossY" r="7" fill="none" :stroke="C.post" stroke-width="2" opacity=".9"></circle>
            </g>
            <text v-if="!series.length" :x="(P.x0 + P.x1) / 2" :y="(P.y0 + P.y1) / 2" :fill="C.text3" font-size="14" text-anchor="middle">暂无指数点位数据 · 到「数据层」登记每日收盘后即可看到真实走向</text>
          </svg>

          <div class="gp-tip" v-if="tip.show" :style="{ left: tip.left + 'px', top: tip.top + 'px' }">
            <div class="gp-tip-d">{{ tip.date }}<span>{{ tip.extra }}</span></div>
            <div class="gp-tip-v" v-if="tip.close !== null">{{ price(tip.close) }}<small>点位</small></div>
            <div class="gp-tip-b" v-if="tip.volume !== null">成交量 {{ fmtVol(tip.volume) }}<template v-if="tip.volRatio !== null"> · 较20日均量 {{ signed(tip.volRatio, 1) }}%</template></div>
            <div class="gp-tip-r" v-if="tip.pts !== null">相对锚点 <b :class="tip.pts > 0 ? 'up' : tip.pts < 0 ? 'down' : ''">{{ signed(tip.pts) }} 点 / {{ signed(tip.pct) }}%</b></div>
            <div class="gp-tip-b" v-if="tip.band">目标带 {{ tip.band }}</div>
          </div>
          <div class="gp-canvas-hint">拖拽平移（已限数据范围）· 滚轮以光标为中心缩放 · 悬停看点位 · 点旗标 / 圆点固定详情</div>
        </div>

        <div class="gp-readout" :class="{ idle: !detail }">
          <template v-if="detail">
            <span class="gp-ro-dot" :style="{ background: detail.color }"></span>
            <div class="gp-ro-main">
              <div class="gp-ro-h">
                <b :style="{ color: detail.color }">{{ detail.title }}</b>
                <span class="gp-ro-kind">{{ detail.kind }}</span>
                <span class="gp-ro-date">{{ detail.date }} · {{ detail.sub }}<i v-if="detail.estimate"> · 日期近似</i></span>
                <span class="gp-pin" v-if="pinned">已固定</span>
              </div>
              <div class="gp-ro-kvs">
                <span class="gp-ro-kv" v-for="(v, k) in detail.rows" :key="k" v-show="v"><i>{{ k }}</i><b>{{ v }}</b></span>
              </div>
            </div>
            <div class="gp-ro-act">
              <button class="btn btn-secondary btn-xs" v-if="detail.goto" @click="gotoEntry(detail.goto)">切到这条研判</button>
              <button class="btn btn-secondary btn-xs" v-if="pinned" @click="pinned = null">取消固定</button>
            </div>
          </template>
          <p v-else>把鼠标移到图上读点位；点顶部旗标或交易日圆点，这里固定显示事件、判据与依据。</p>
        </div>
      </div>

      <div class="gp-cards">
        <div class="gp-card gp-verdict" v-if="entry">
          <div class="gp-card-k">研判结论</div>
          <div class="gp-vrow">
            <span class="gp-vbadge" :class="verdictTone(entry.verdict)">{{ VERDICT[entry.verdict] || entry.verdict || '—' }}</span>
            <span class="gp-grade" v-if="entry.verdict_grade">{{ GRADE[entry.verdict_grade] || entry.verdict_grade }}</span>
            <span class="gp-cal">{{ entry.caliber === 'terminal' ? '终局口径' : '旧短期口径' }}</span>
            <span v-if="entry.is_black_swan" class="gp-cal gp-cal-swan" title="黑天鹅：全球性/全行业系统性冲击，不开启链、不进统计，触发熔断保护">🌊 黑天鹅</span>
            <span v-else-if="entry.circuit_breaker" class="gp-cal gp-cal-circuit" title="熔断作废：黑天鹅后保护期/在途重叠，不进统计">⛔ 熔断作废</span>
            <span v-else-if="entry.chain_role === 'head'" class="gp-cal gp-cal-start" :title="'链头：高影响（重大）事件开启自动成链，链尾 = 链头闭环周期 ' + (entry.chain_end || '—')">⛓ 链头</span>
            <span v-else-if="entry.chain_start" class="gp-cal gp-cal-start" title="链起点：高影响事件开启一条预测链">⛓ 链起点</span>
          </div>
          <div class="gp-means" v-if="meansChips.length">
            <span v-for="c in meansChips" :key="c.label" class="gp-mean-chip" :class="c.tone">{{ c.label }}</span>
          </div>
          <div class="gp-topic">{{ eventName(entry) }}</div>
          <div class="gp-kv" v-if="entry.is_black_swan"><span>黑天鹅依据</span><b class="gp-dim">{{ (entry.black_swan || {}).reason || '—' }} · {{ (entry.black_swan || {}).source === 'human' ? '人工标记' : 'LLM 判定' }}</b></div>
          <div class="gp-kv" v-if="entry.circuit_breaker"><span>熔断来源</span><b class="gp-dim">{{ circuitByLabel(entry) || '黑天鹅' }}</b></div>
          <div class="gp-kv" v-if="entry.chain_role === 'head' && entry.chain_end"><span>自动成链</span><b>{{ chainMembers.length ? '含 ' + chainMembers.length + ' 条一般影响事件 · ' : '暂无一般影响事件并入 · ' }}链尾 {{ entry.chain_end }}</b></div>
          <div class="gp-kv"><span>预期幅度</span><b>{{ target && target.mag ? target.mag.text : '未给幅度区间' }}</b></div>
          <div class="gp-kv" v-if="decompOf(entry)"><span>幅度分解</span><b class="gp-dim">事件项 α {{ decompOf(entry).eventText }} ＋ 市场项 g {{ decompOf(entry).marketText }}（{{ decompOf(entry).regimeText }}<template v-if="decompOf(entry).changeText"> · 近20日 {{ decompOf(entry).changeText }}</template>）</b></div>
          <div class="gp-kv"><span>目标点位</span><b class="gp-amber" v-if="target && target.loP !== null && target.loP !== undefined">{{ price(target.loP) }} ~ {{ price(target.hiP) }}</b><b v-else>—</b></div>
          <div class="gp-kv" v-if="trade && view.trades"><span>{{ trade.entryLabel }}</span><b :class="trade.buySide ? 'gp-up' : 'gp-down'">{{ price(trade.entryP) }} · 建档锚点</b></div>
          <div class="gp-kv" v-if="trade && view.trades"><span>{{ trade.targetLabel }}</span><b :class="trade.buySide ? 'gp-down' : 'gp-up'">{{ price(trade.targetP) }}</b></div>
          <div class="gp-kv" v-if="trade && view.trades"><span>止损位</span><b>{{ price(trade.stopP) }}（锚点 {{ trade.buySide ? '−' : '+' }}{{ trade.stopPct }}%）</b></div>
          <div class="gp-kv" v-if="trade && view.trades"><span>建议仓位</span><b>{{ trade.posPct }}% · {{ trade.posTier }}（全仓=70%）</b></div>
          <div class="gp-kv" v-if="trade && view.trades"><span>推荐结果</span><b>{{ tradeOutcomeText }}</b></div>
          <div class="gp-kv" v-if="tradeWinRate && view.trades"><span>推荐胜率</span><b class="gp-amber">{{ tradeWinRate }}</b></div>
          <div class="gp-kv"><span>结算日</span><b>{{ target && target.dueT !== null ? fromUTC(target.dueT) : '—' }}</b></div>
          <div class="gp-kv"><span>剩余</span><b>{{ entry.terminal_days_left !== undefined && entry.terminal_days_left !== null ? entry.terminal_days_left + ' 天' : (entry.days_left !== undefined && entry.days_left !== null ? entry.days_left + ' 天（观察窗）' : '—') }}</b></div>
        </div>

        <div class="gp-card">
          <div class="gp-card-k">真实走向 <span class="gp-srcmini" :class="isMock ? 'mock' : 'real'">{{ isMock ? 'MOCK' : 'feed' }}</span></div>
          <div class="gp-kv"><span>锚点收盘</span><b>{{ price(stats.anchorClose) }}<small v-if="stats.anchorClose !== null"> · {{ stats.anchorDate }}</small></b></div>
          <div class="gp-kv" v-if="stats.anchorFrom"><span>锚点来源</span><b class="gp-dim">{{ stats.anchorFrom }}</b></div>
          <div class="gp-kv"><span>最新收盘</span><b>{{ price(stats.lastClose) }}<small v-if="stats.lastClose !== null"> · {{ stats.lastDate }}</small></b></div>
          <div class="gp-kv"><span>累计变化</span><b v-if="stats.deltaPts !== null" :class="stats.deltaPts > 0 ? 'gp-up' : stats.deltaPts < 0 ? 'gp-down' : ''">{{ signed(stats.deltaPts) }} 点 / {{ signed(stats.deltaPct) }}%</b><b v-else>—</b></div>
          <div class="gp-kv"><span>覆盖交易日</span><b>{{ stats.covered }} 天</b></div>
          <div class="gp-pos" :class="stats.positionTone">{{ stats.position }}</div>
        </div>

        <div class="gp-card" :class="{ 'gp-card-wide': showImpact }" v-if="entry">
          <button class="gp-card-k gp-card-toggle" @click="showImpact = !showImpact" :aria-expanded="showImpact">
            <span>影响与依据</span>
            <span class="gp-card-sum" v-if="impactSummary">{{ impactSummary }}</span>
            <span class="gp-caret" :class="{ open: showImpact }">▾</span>
          </button>
          <div v-show="showImpact">
            <div class="gp-dims" v-if="entry.impact">
              <template v-for="d in DIMS" :key="d.key">
                <span class="gp-dim-chip" v-if="entry.impact[d.key]"
                      :class="(entry.impact[d.key].direction === 'positive' || entry.impact[d.key].direction === 'bullish') ? 'up' : (entry.impact[d.key].direction === 'negative' || entry.impact[d.key].direction === 'bearish') ? 'down' : 'flat'">
                  {{ d.label }} · {{ clip(entry.impact[d.key].summary, 18) }}
                </span>
              </template>
            </div>
            <ul class="gp-sigs" v-if="entry.key_signals && entry.key_signals.length">
              <li v-for="(s, i) in entry.key_signals" :key="i">
                <b>{{ typeof s === 'string' ? clip(s, 26) : clip(s.signal, 26) }}</b>
                <span v-if="s && s.severity">严重度 {{ s.severity }}/5</span>
              </li>
            </ul>
            <div class="gp-kv" v-if="entry.star50_impact && entry.star50_impact.transmission"><span>传导路径</span><b class="gp-dim">{{ entry.star50_impact.transmission }}</b></div>
            <div class="gp-kv" v-if="entry.verdict_reasoning"><span>判断依据</span><b class="gp-dim">{{ clip(entry.verdict_reasoning, 170) }}</b></div>
            <div class="gp-kv" v-if="entry.materiality && entry.materiality.reasons && entry.materiality.reasons.length"><span>重大性</span><b class="gp-dim"><template v-if="entry.materiality.score != null">{{ entry.materiality.score }}/{{ entry.materiality.threshold }} 分 · </template>{{ clip(entry.materiality.reasons.join('；'), 130) }}</b></div>
            <div class="gp-kv" v-if="entry.star50_impact && entry.star50_impact.magnitude_basis"><span>幅度口径</span><b class="gp-dim">{{ clip(entry.star50_impact.magnitude_basis, 170) }}</b></div>
            <div class="gp-kv" v-if="decompOf(entry)"><span>幅度分解</span><b class="gp-dim">事件项 α {{ decompOf(entry).eventText }} ＋ 市场项 g {{ decompOf(entry).marketText }}（{{ decompOf(entry).regimeText }}<template v-if="decompOf(entry).changeText"> · 近20日 {{ decompOf(entry).changeText }}</template>）</b></div>
          </div>
        </div>

        <div class="gp-card" v-if="chainMembers.length">
          <div class="gp-card-k">链成员 <span class="gp-card-sum">一般影响 · 链头闭环周期内经事件链关系并入</span></div>
          <div class="gp-clist">
            <div v-for="m in chainMembers" :key="m.id" class="gp-citem">
              <span class="gp-cdate">{{ m.date }}</span>
              <span class="gp-cgrade">{{ m.grade }}</span>
              <span class="gp-cname" :title="m.name">{{ clip(m.name, 34) }}</span>
              <span class="gp-cvd">{{ m.verdict }}</span>
            </div>
          </div>
        </div>

        <div class="gp-card" :class="{ 'gp-card-wide': showChain }" v-if="relations.prev || relations.next.length">
          <button class="gp-card-k gp-card-toggle" @click="showChain = !showChain" :aria-expanded="showChain">
            <span>事件关系</span>
            <span class="gp-card-sum" v-if="relationSummary">{{ relationSummary }}</span>
            <span class="gp-caret" :class="{ open: showChain }">▾</span>
          </button>
          <div v-show="showChain">
            <div class="gp-rel-note">关系仅作文字说明，不参与预测带计算</div>
            <div v-if="relations.prev" class="gp-rel-row">
              <span class="gp-rel-tag">前情 · {{ relations.prev.rel }}</span>
              <button class="gp-link" :disabled="!relations.prev.id" @click="gotoEntry(relations.prev.id)">{{ relations.prev.label }}</button>
              <span v-if="relations.prev.reason" class="gp-rel-reason">{{ relations.prev.reason }}</span>
            </div>
            <div v-if="relations.combined" class="gp-chain-view"><span>综合看法（文字说明）</span>{{ relations.combined }}</div>
            <div v-for="l in relations.next" :key="l.id" class="gp-rel-row">
              <span class="gp-rel-tag">后续 · {{ l.rel }}</span>
              <button class="gp-link" @click="gotoEntry(l.id)">{{ l.label }}</button>
              <span v-if="l.reason" class="gp-rel-reason">{{ l.reason }}</span>
            </div>
          </div>
        </div>
      </div>

      <div class="gp-notes" v-if="notes.length">
        <div v-for="(n, i) in notes" :key="i" class="gp-note" :class="n.tone">{{ n.text }}</div>
      </div>
    </template>

    <empty-state v-else-if="!loading && !error" icon="📈" text="研判台账还没有记录"
                 hint="先到「深度分析」做一次新闻解读，达标后自动建档，这里就能看点位走势与目标带"></empty-state>
  </div>`,
};
