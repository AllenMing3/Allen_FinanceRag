// FinRAG — graph.js | 研判时间线：指数点位走势 × 目标点位带 × 里程碑 (Vue)
//
// 回答的是「这条研判之后指数实际走到哪、目标在哪、路上有哪些节点」：
//   真实走向 = 用户每日 feed 的指数收盘点位（mock 兜底时显式标注，不冒充真实）
//   最后目标 = 建档锚点收盘 × 预期幅度区间 → 目标点位带，延伸到结算日
//   里程碑   = 建档 / 观察窗到期 / 下一节点 / 事件链关联 / 人工裁决 / 终局结算
// 不画当日涨跌幅（对研判无意义），只给点位与相对锚点的累计变化。
// 缺数据一律诚实缺席：无锚点不画带、建档后无行情画「待登记」区，绝不补造点位。
import { apiGet } from './api.js';
import { store, toast, gotoPanel } from './store.js';
import { star50Magnitude } from './render.js';

const { ref, reactive, computed, watch, onActivated, onMounted, onBeforeUnmount } = Vue;

// ── 画布几何（viewBox 逻辑坐标，随容器等比缩放）──
const VBW = 1240, VBH = 600;
// 绘图区：上=点位区(y0..py1)，下=成交量副图(vy0..y1)，共用 x 轴
const P = { x0: 76, x1: 1206, y0: 116, py1: 412, vy0: 428, y1: 544 };
const LANES = [24, 48, 72, 96];                      // 里程碑旗标四行（紧凑 22px 高，y 中心）
const DAY = 86400000;
const NS = 'http://www.w3.org/2000/svg';
const FONT = "'Segoe UI','PingFang SC','Microsoft YaHei',system-ui,sans-serif";

// 图专用色板：青蓝=实际走势，琥珀=目标，紫=锚点，品红=关联事件，酸绿=下一节点
const C = {
  bg: '#0a0d13', plot: '#0d1119', grid: 'rgba(148,163,184,.10)', gridStrong: 'rgba(148,163,184,.20)',
  axis: '#5b6678', text: '#e8ebf2', text2: '#98a2b6', text3: '#6a7488',
  line: '#38bdf8', lineEnd: '#6366f1', post: '#22d3ee', area: 'rgba(56,189,248,.20)',
  band: '#f5a524', bandFill: 'rgba(245,165,36,.14)', bandEdge: 'rgba(245,165,36,.55)',
  anchor: '#a78bfa', observe: 'rgba(100,116,139,.10)', pending: 'rgba(148,163,184,.07)',
  today: '#cbd5e1', node: '#a3e635', chain: '#f472b6', review: '#34d399', due: '#f5a524',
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
// 取新闻摘要首行做副名，旗标 / 下拉 / 对比表一眼认出是哪条事件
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

// ── 锚点/目标口径：抽成纯函数，单条与多条对比共用同一套算法（不另立口径）──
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

// 对比色板：避开单条模式语义色（目标带琥珀/关联事件品红/跌色红/锚点紫）的精确同色；
// 颜色按条目在台账中的固定位置分配（不随勾选顺序变），图例/带/表格/悬浮同色对应
const CMP_COLORS = ['#fb923c', '#e879f9', '#84cc16', '#14b8a6', '#facc15', '#a855f7', '#f43f5e', '#3b82f6'];

const regionOf = (e) => {
  const r = e && (e.source_region || (e.materiality || {}).source_region);
  return r === 'international' ? '国际' : r === 'domestic' ? '国内' : '—';
};
// 图内短标签：同一公司可能利好利空各一条，光看名字分不出来，带上地域+方向
const cmpTag = (r) => `${r.label} · ${r.region === '—' ? '' : r.region}${VERDICT[r.dir] || '—'}`;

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
    const tip = reactive({ show: false, left: 0, top: 0, date: '', close: null, pts: null, pct: null, band: '', extra: '', volume: null, volRatio: null, cmp: [] });

    const view = reactive({
      span: 60, center: 0, yMode: 'auto', lineWidth: 2.4,
      smooth: true, grid: true, band: true, volume: false, miles: true, labels: false, trades: false,
      compare: false,
    });
    const showGuide = ref(true);       // 「怎么看这张图」展开（默认开，读懂后可收起）
    const moreOpen = ref(false);       // 「更多设置」折叠区
    const showImpact = ref(false);     // 下方「影响与依据」卡片展开
    const showChain = ref(false);      // 下方「事件链」卡片展开
    const compareIds = ref([]);        // 对比模式下参与同屏的条目
    const cmpOpen = ref(false);        // 对比条目下拉勾选面板展开
    const focusId = ref('');           // 对比模式逐条高亮（hover 表格行 / 图例 / chip）

    const entry = computed(() => entries.value.find((e) => e.id === selectedId.value) || null);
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

    // 事件链（整条链一个研判单元）：锚点取链首、目标带取链合成结果；单条退回各自口径
    const anchor = computed(() => {
      const plan = chainPlan.value;
      if (plan && plan.anchor) return plan.anchor;
      return anchorOf(entry.value, series.value);
    });
    const target = computed(() => {
      const plan = chainPlan.value;
      if (plan) return plan.target;
      return targetOf(entry.value, anchor.value);
    });

    // 建议仓位（与后端 _position_pct 同规则；已结算条目优先读快照落盘值，旧快照同规则补算）
    function posOf(e) {
      const ref0 = e.ferment_price_ref || e.price_ref;
      const tc = (ref0 && ref0.trade_check) || null;
      const gf = POS_GRADE[e.verdict_grade] !== undefined ? POS_GRADE[e.verdict_grade] : 0.5;
      const cf = POS_CONF[String(e.confidence || '').trim().toLowerCase()] !== undefined
        ? POS_CONF[String(e.confidence || '').trim().toLowerCase()] : 0.7;
      const posCap = e.market_regime === 'down' ? POS_DOWN_CAP : POS_FULL;
      const posPct = (tc && tc.position_pct) || Math.max(10, Math.min(posCap, Math.round(POS_FULL * gf * cf / 5) * 5));
      const posTier = posPct >= 70 ? '全仓' : posPct >= 50 ? '重仓' : posPct >= 25 ? '中仓' : '轻仓试探';
      return { tc, posPct, posTier };
    }

    // ── 多条对比：指数只有一条真实走向，目标带每条一个（各自锚点 → 各自结算日）──
    const compareRows = computed(() => {
      if (!view.compare) return [];
      const out = [];
      for (const id of compareIds.value) {
        const e = entries.value.find((x) => x.id === id);
        if (!e) continue;
        const a = anchorOf(e, series.value);
        const tg = targetOf(e, a);
        const post = a ? series.value.filter((r) => r.t >= a.t) : [];
        const last = post.length ? post[post.length - 1] : null;
        const dir = (e.star50_impact || {}).direction || e.verdict;
        const hasBand = !!(tg && a && a.close !== null && Number.isFinite(tg.loP)
          && Number.isFinite(tg.hiP) && tg.dueT !== null && tg.dueT > a.t);
        let state = '无目标带', stateTone = 'na';
        if (hasBand) {
          // 建档当日最新收盘就是锚点本身，一天没过——不能说「已超/已破」让人误以为判断已失败
          if (!last) state = '建档后无行情';
          else if (!(last.t > a.t)) state = '建档当日 · 待发酵';
          else if (last.close > tg.hiP) {
            // 位置按方向说话：利空带在上沿之上=没跌到位，利好带在上沿之上=超预期
            state = dir === 'bearish' ? '高于带 · 未跌到位' : dir === 'bullish' ? '高于带 · 超预期' : '高于目标带';
            stateTone = 'out';
          } else if (last.close < tg.loP) {
            state = dir === 'bearish' ? '低于带 · 跌超预期' : dir === 'bullish' ? '低于带 · 未达预期' : '低于目标带';
            stateTone = 'out';
          } else { state = '仍在带内'; stateTone = 'in'; }
        }
        const pos = posOf(e);
        const name = eventName(e);
        const region = regionOf(e);
        const idx = entries.value.findIndex((x) => x.id === id);
        out.push({
          id, e, a, tg, hasBand, state, stateTone, last, dir,
          // 色相固定跟条目走（按台账顺序取色），勾选/取消其他条目不会让颜色平移；超过色板容量才循环
          color: CMP_COLORS[(idx >= 0 ? idx : out.length) % CMP_COLORS.length],
          label: clip(name, 16),
          shortTag: `${clip(name, 12)} · ${region === '—' ? '' : region}${VERDICT[dir] || '—'}`,
          region,
          posPct: pos.posPct, posTier: pos.posTier,
          deltaPct: (a && a.close !== null && last) ? (last.close - a.close) / a.close * 100 : null,
        });
      }
      return out;
    });
    // 锚点去重：同一天建的多条共用一个锚点标记，不叠成一团彩点；
    // 文字从锚点 x+8 起向右排，按行错开（lane）避免相邻锚点文字叠压
    const compareAnchors = computed(() => {
      const seen = new Map();
      for (const r of compareRows.value) {
        if (!r.a || r.a.close === null) continue;
        const k = `${r.a.t}|${r.a.close}`;
        if (!seen.has(k)) seen.set(k, { t: r.a.t, close: r.a.close, date: r.a.date, n: 0 });
        seen.get(k).n++;
      }
      const list = [...seen.values()].sort((p, q) => p.t - q.t);
      const laneRight = [];
      for (const a of list) {
        a.x = X(a.t); a.y = Y(a.close);
        const txtW = textW(`建档 ${md(a.t)} · ${price(a.close)}`, 11) + (a.n > 1 ? 56 : 0);
        let lane = laneRight.findIndex((r) => a.x + 8 > r + 14);
        if (lane < 0) { lane = laneRight.length; laneRight.push(-1e9); }
        laneRight[lane] = a.x + 8 + txtW;
        a.lane = lane;
      }
      return list;
    });
    const compareMixed = computed(() => new Set(compareRows.value.map((r) => r.e.caliber || 'reaction_v1')).size > 1);
    const compareAnchorMixed = computed(() => new Set(compareRows.value.map((r) => (r.a ? r.a.date : ''))).size > 1);
    const colorOf = (id) => { const r = compareRows.value.find((x) => x.id === id); return r ? r.color : '#6a7488'; };

    // ── 买卖点推荐（2026-12 用户拍板）：建档锚点进、区间远端出；纯规则推导，
    // 推荐可能错——落盘就是为了统计胜率；中性/无幅度诚实缺席 ──
    const trade = computed(() => {
      if (view.compare) return null;   // 买卖点是单条口径，对比模式下不画（见下表）
      const e = entry.value, a = anchor.value, tg = target.value;
      if (!e || !a || a.close === null || !tg || tg.loP === null || tg.loP === undefined) return null;
      const dir = chainPlan.value ? chainPlan.value.direction : (((e.star50_impact || {}).direction) || e.verdict);
      if (dir !== 'bullish' && dir !== 'bearish') return null;
      const buySide = dir === 'bullish';
      // 已结算条目优先读快照落盘值；旧快照无仓位字段时前端同规则补算（含单边下跌封顶）
      const { tc, posPct, posTier } = posOf(e);
      return {
        buySide, entryP: a.close, targetP: buySide ? tg.hiP : tg.loP, dueT: tg.dueT,
        tc, posPct, posTier,
        entryLabel: buySide ? '买点' : '卖点',
        targetLabel: buySide ? '卖点（止盈）' : '买点（回补）',
      };
    });
    const tradeOutcomeText = computed(() => {
      const tr = trade.value;
      if (!tr) return '';
      const tc = tr.tc;
      if (!tc) return '待拉行情（拉后结算）';
      if (tc.outcome === 'hit') return `✓ 触及目标${tc.hit_date ? ' · ' + tc.hit_date : ''}`;
      if (tc.outcome === 'miss') return '✗ 到窗未触及';
      return '进行中';
    });
    // 同口径历史胜率：读后端已聚合的 trades（仅有样本时显示，零编造）
    const tradeWinRate = computed(() => {
      const e = entry.value;
      const cal = summary.value && summary.value.by_caliber;
      const s = e && cal && cal[e.caliber] && cal[e.caliber].trades;
      if (!s || s.win_rate == null) return '';
      return `${(s.win_rate * 100).toFixed(0)}% · 触及 ${s.n_hit} / 未触 ${s.n_miss} / 进行中 ${s.n_pending}`;
    });

    // ── 事件链组：与复盘台账同口径（chain / chain_links 用并查集求连通分量）──
    // 复盘把一条链合成一张故事线卡片；时间线同样把整条链的里程碑合画在一张图里，不拆成多张
    const chainGroups = computed(() => {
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
      return [...byRoot.values()].map((list) => {
        const members = [...list].sort((a, b) => (a.created_at || '').localeCompare(b.created_at || '')
          || String(a.id).localeCompare(String(b.id)));
        return { key: members[0].id, members, multi: members.length > 1 };
      });
    });
    const chainGroup = computed(() => {
      const e = entry.value;
      return e ? (chainGroups.value.find((g) => g.members.some((m) => m.id === e.id)) || null) : null;
    });
    // 链上条目对前情的关系：先读自身 chain，反向兜底从组内 chain_links 读回（与复盘链组同口径）
    function relationOf(group, m) {
      const c = m.chain || {};
      let rel = c.relation, reason = c.reason || '';
      if (!rel) {
        for (const p of ((group && group.members) || [])) {
          const l = (p.chain_links || []).find((x) => x.id === m.id);
          if (l) { rel = l.relation; reason = l.reason || ''; break; }
        }
      }
      return { rel: rel || 'independent', reason };
    }

    // ── 事件链合成：整条链作为一个研判单元（一张目标带、一个结算日、一条串联线）──
    // 关系语义（子条目相对前情）：override=以新代旧，前项全部被覆盖不再计入；
    // reinforce/independent=幅度区间相加；weaken=前项 × 0.5 + 本条；多根（链首）各自求值后相加。
    const chainPlan = computed(() => {
      const grp = chainGroup.value;
      if (!grp || !grp.multi) return null;
      const members = grp.members;
      const idSet = new Set(members.map((m) => m.id));
      // 父节点：优先本条 chain 指向组内前情，否则从组内他条 chain_links 反查兜底
      const parentOf = new Map();
      for (const m of members) {
        const rid = (m.chain || {}).related_verdict_id;
        if (rid && rid !== m.id && idSet.has(rid)) { parentOf.set(m.id, rid); continue; }
        for (const p of members) {
          if (p.id !== m.id && (p.chain_links || []).some((l) => l.id === m.id)) { parentOf.set(m.id, p.id); break; }
        }
      }
      const children = new Map();
      const roots = [];
      for (const m of members) {
        const pid = parentOf.get(m.id);
        if (pid) { if (!children.has(pid)) children.set(pid, []); children.get(pid).push(m); }
        else roots.push(m);
      }
      // 防环：每条都有父节点（成环）时退化为全部并列根，不再沿链传递
      if (!roots.length) { children.clear(); roots.push(...members); }
      const rootIds = new Set(roots.map((m) => m.id));
      const superseded = new Set();   // 被 override 取代、不计入合成的条目
      const ownHas = new Map();       // 自身是否有合法幅度
      const visit = (m, stack) => {
        const rg = rangeOf(m);
        ownHas.set(m.id, !!rg);
        let cur = rg ? { lo: rg[0], hi: rg[1], ids: [m.id], has: true } : { lo: 0, hi: 0, ids: [], has: false };
        if (stack.has(m.id)) return cur;
        stack.add(m.id);
        for (const c of (children.get(m.id) || [])) {
          const cr = visit(c, stack);
          const rel = relationOf(grp, c).rel;
          if (rel === 'override') {
            for (const id of cur.ids) superseded.add(id);
            cur = cr;
          } else if (rel === 'weaken') {
            cur = { lo: cur.lo * 0.5 + cr.lo, hi: cur.hi * 0.5 + cr.hi, ids: cur.ids.concat(cr.ids), has: cur.has || cr.has };
          } else {
            cur = { lo: cur.lo + cr.lo, hi: cur.hi + cr.hi, ids: cur.ids.concat(cr.ids), has: cur.has || cr.has };
          }
        }
        stack.delete(m.id);
        return cur;
      };
      let tot = { lo: 0, hi: 0, has: false };
      for (const r of roots) {
        const res = visit(r, new Set());
        tot = { lo: tot.lo + res.lo, hi: tot.hi + res.hi, has: tot.has || res.has };
      }
      // 锚点 = 链首建档日；结算日 = 链上最晚终局窗；观察窗 = 链上最早观察窗截止
      const anchor = anchorOf(members[0], series.value);
      let termT = null, obsDueT = null;
      for (const m of members) {
        const tt = toUTC(m.terminal_due_at || m.ferment_due_at);
        const to = toUTC(m.due_at);
        if (tt !== null && (termT === null || tt > termT)) termT = tt;
        if (to !== null && (obsDueT === null || to < obsDueT)) obsDueT = to;
      }
      const dueT = termT !== null ? termT : obsDueT;
      const kind = termT !== null ? 'terminal' : (obsDueT !== null ? 'observation' : '');
      const lo = tot.has ? tot.lo : null, hi = tot.has ? tot.hi : null;
      const direction = !tot.has ? 'neutral'
        : (lo >= 0 && hi > 0 ? 'bullish' : (hi <= 0 && lo < 0 ? 'bearish' : 'neutral'));
      let mag = null;
      if (tot.has) {
        const a0 = Math.abs(lo), b0 = Math.abs(hi);
        const bandTxt = direction === 'neutral'
          ? `${lo.toFixed(2)}% ~ ${hi.toFixed(2)}%`
          : `${Math.min(a0, b0).toFixed(2)}% ~ ${Math.max(a0, b0).toFixed(2)}%`;
        const move = direction === 'bullish' ? '涨' : direction === 'bearish' ? '跌' : '波动';
        mag = { move, band: bandTxt, text: `预期${move} ${bandTxt}` };
      }
      let loP = null, hiP = null;
      if (tot.has && anchor && anchor.close !== null) {
        loP = anchor.close * (1 + lo / 100);
        hiP = anchor.close * (1 + hi / 100);
      }
      let reason = '';
      if (!tot.has) reason = '链上各条均未给合法幅度区间，链合成目标带缺席（不补造）';
      else if (!anchor || anchor.close === null) reason = '无锚点收盘点位，无法换算目标点位';
      else if (!kind) reason = '无结算窗日期';
      else if (kind === 'observation') reason = '链上条目均无终局结算窗，带只延伸到最晚观察窗截止';
      const remainingDays = dueT !== null ? Math.max(0, Math.ceil((dueT - todayT.value) / DAY)) : null;
      // 合成看法：链上最新一条非空 combined_view（后写的覆盖前写的）
      let combinedView = '';
      for (let i = members.length - 1; i >= 0; i--) {
        const cv = ((members[i].chain || {}).combined_view || '').trim();
        if (cv) { combinedView = cv; break; }
      }
      // 链标题：成员 topic 去重串起来（如「OpenAI / 美国」）
      const topics = [];
      for (const m of members) {
        const t = (m.topic || '').trim();
        if (t && !topics.includes(t)) topics.push(t);
      }
      const title = topics.length ? topics.join(' / ') : eventName(members[members.length - 1]);
      const nodeInfo = new Map();
      const relCount = { override: 0, reinforce: 0, weaken: 0, independent: 0 };
      for (const m of members) {
        const rel = relationOf(grp, m);
        const isRoot = rootIds.has(m.id);
        nodeInfo.set(m.id, {
          rel: rel.rel, reason: rel.reason || '', root: isRoot,
          overridden: superseded.has(m.id), hasRange: !!ownHas.get(m.id), range: rangeOf(m),
        });
        if (!isRoot && relCount[rel.rel] !== undefined) relCount[rel.rel]++;
      }
      const counted = members.filter((m) => !superseded.has(m.id) && ownHas.get(m.id));
      const overriddenCount = members.filter((m) => superseded.has(m.id)).length;
      const ruleParts = [];
      if (relCount.override) ruleParts.push(`覆盖 ×${relCount.override}（以新代旧，被覆盖项不计入）`);
      if (relCount.reinforce) ruleParts.push(`增强 ×${relCount.reinforce}（幅度区间相加）`);
      if (relCount.weaken) ruleParts.push(`削弱 ×${relCount.weaken}（前项减半后相加）`);
      if (relCount.independent) ruleParts.push(`独立 ×${relCount.independent}（幅度区间相加）`);
      const ruleText = `按事件链关系合成：${ruleParts.length ? ruleParts.join('，') : '同链并列'}；计入 ${counted.length} 条${overriddenCount ? `，已被覆盖 ${overriddenCount} 条` : ''}，结算日取链上最晚终局（${dueT !== null ? fromUTC(dueT) : '—'}）`;
      return {
        anchor, termT, obsDueT, dueT, kind, lo, hi, direction, mag, loP, hiP, reason,
        remainingDays, combinedView, title, ruleText, members, nodeInfo, rootIds, superseded,
        target: { mag, lo, hi, dueT, kind, reason, loP, hiP },
      };
    });

    // 事件链卡：整条链成员一览（日期 + 链上位置 + 自身幅度），点一条只切换聚焦成员
    const chainMembers = computed(() => {
      const grp = chainGroup.value;
      if (!grp) return [];
      const plan = chainPlan.value;
      const curId = entry.value ? entry.value.id : '';
      return grp.members.map((m) => {
        const rel = relationOf(grp, m);
        const isCur = m.id === curId;
        const ni = plan ? plan.nodeInfo.get(m.id) : null;
        const rg = rangeOf(m);
        let relText;
        if (ni && ni.root) relText = '起链';
        else relText = rel.rel === 'independent' ? '独立前情' : `${RELATION[rel.rel] || rel.rel}前情`;
        if (ni && ni.overridden) relText = '已被覆盖';
        return {
          id: m.id, cur: isCur,
          date: (m.created_at || '').slice(0, 10),
          name: eventName(m),
          verdict: m.verdict || '',
          rel: relText,
          overridden: !!(ni && ni.overridden),
          amp: rg ? `${signed(rg[0])}% ~ ${signed(rg[1])}%` : '无幅度',
          reason: rel.reason || '',
        };
      });
    });

    // ── 里程碑：只来自台账真实字段；单条模式按事件链组合并整组条目 ──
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
      if (view.compare) return [];   // 对比模式只画带与锚点，逐条里程碑/判据回单条模式看
      const e = entry.value;
      if (!e) return [];
      const grp = chainGroup.value;
      const plan = chainPlan.value;
      const raw = [];
      const push = (o) => { if (o.t !== null && o.t !== undefined) raw.push(o); };
      const mtag = (m) => clip(eventName(m), 22);
      // 聚焦成员自己的决定性节点（下一节点 / 人工裁决）；链条的终局不再逐条画，统一归为一个链终局
      const addFocused = (m) => {
        const created = toUTC(m.created_at);
        const nn = m.next_node;
        if (nn && num(nn.in_days) !== null && nn.event) {
          const h = addHorizon(created, nn.in_days, nn.horizon_type, cal.value);
          push({ id: `node-${m.id}`, kind: 'node', t: h.t, label: '下一节点', sub: clip(nn.event, 16), color: C.node, estimate: h.estimate,
            memberId: m.id, memberTitle: mtag(m), baseLabel: '下一节点',
            detail: { 归属: mtag(m), 事件: nn.event, 届时判据: clip(nn.criteria || '（未给）', 150), 依据: clip(nn.basis || '—', 120),
              维度: nn.dimension || (nn.source === 'fallback' ? '系统兜底' : '—'),
              窗口: `${nn.in_days} ${nn.horizon_type === 'trading' ? '交易日' : '自然日'}${h.estimate ? '（日历外，工作日近似）' : ''}`,
              原文依据: clip(nn.evidence || '', 120) } });
        }
        if (m.review && m.review.reviewed_at) {
          push({ id: `review-${m.id}`, kind: 'review', t: toUTC(m.review.reviewed_at), label: '人工裁决', sub: REVIEW[m.review.human_verdict] || m.review.human_verdict,
            color: m.review.human_verdict === 'correct' ? C.up : m.review.human_verdict === 'wrong' ? C.down : C.review,
            memberId: m.id, memberTitle: mtag(m), baseLabel: '人工裁决',
            detail: { 归属: mtag(m), 裁决: REVIEW[m.review.human_verdict] || m.review.human_verdict, 备注: m.review.note || '—', 时间: m.review.reviewed_at } });
        }
      };
      if (plan) {
        // 事件链模式：整条链的所有成员都是链上的一个位置，按时间串成一串旗标（永不合并）；
        // 目标带只画一条链合成带，终局只画链最晚的一个「链终局结算」
        const relTagOf = (m) => {
          const ni = plan.nodeInfo.get(m.id);
          if (!ni) return '链上';
          if (ni.root) return '起链';
          return RELATION[ni.rel] || ni.rel || '链上';
        };
        for (const m of plan.members) {
          const ni = plan.nodeInfo.get(m.id);
          const rg = ni ? ni.range : rangeOf(m);
          const rel = relationOf(grp, m);
          const isCur = m.id === e.id;
          const relName = ni && ni.root ? '起链（链上最早一条）' : `${RELATION[ni.rel] || ni.rel || '独立'}前情`;
          push({ id: `mem-${m.id}`, kind: 'chain', t: toUTC(m.created_at),
            label: `${VERDICT[m.verdict] || '—'} · ${relTagOf(m)}`,
            sub: eventName(m), color: C.chain, mid: m.id, goto: m.id,
            dim: !!(ni && ni.overridden),
            detail: {
              事件: eventName(m),
              判定: `${VERDICT[m.verdict] || m.verdict || '—'}${m.verdict_grade ? ' · ' + (GRADE[m.verdict_grade] || m.verdict_grade) : ''}`,
              预期幅度: rg ? `${signed(rg[0])}% ~ ${signed(rg[1])}%` : '未给幅度',
              链上关系: relName + (rel.reason ? ' · ' + rel.reason : ''),
              合成状态: ni && ni.overridden ? '已被后续事件覆盖（不计入链合成）' : (rg ? '计入链合成' : '无幅度（不纳入合成）'),
              当前查看: isCur ? '是（聚焦条目）' : '否（点旗标切到该条）',
              事件类型: (m.materiality && (m.materiality.event_label || m.materiality.event_type)) || '—',
              原文: clip(m.news_excerpt, 150),
            } });
        }
        addFocused(e);
        if (plan.dueT !== null) {
          const termLeft = plan.remainingDays !== null ? plan.remainingDays : '—';
          const termHit = phaseHit('terminal', e);
          push({ id: 'chain-term', kind: 'terminal', t: plan.dueT, label: '链终局结算',
            sub: termHit || `剩 ${termLeft} 天`, color: C.due,
            detail: {
              涉及条目: plan.members.map((m) => eventName(m)).join('；'),
              合成幅度: plan.mag ? plan.mag.text : '未给合法幅度区间',
              合成目标点位: plan.loP !== null && plan.loP !== undefined ? `${price(plan.loP)} ~ ${price(plan.hiP)}` : '—',
              最晚终局日: fromUTC(plan.dueT),
              剩余: `${termLeft} 天`,
              合成口径: plan.ruleText,
              合成看法: plan.combinedView || '（链上尚未生成合成看法）',
              历史区间命中: termHit ? `${termHit}（同口径）` : '尚无样本——终局窗到期后拉行情即可积累',
              说明: '裁决与幅度对账只在终局日做；涨跌不等于判断对错，裁决权在人',
            } });
        }
      } else {
        // 单条（不在链上）：只画本条自己的下一节点 / 裁决 / 终局结算
        addFocused(e);
        const term = toUTC(e.terminal_due_at || e.ferment_due_at);
        const termHit = phaseHit('terminal', e);
        const termLeft = e.terminal_days_left !== undefined && e.terminal_days_left !== null ? e.terminal_days_left : e.ferment_days_left;
        if (term !== null) push({ id: `terminal-${e.id}`, kind: 'terminal', t: term, label: '终局结算', sub: termHit || `剩 ${termLeft} 天`,
          color: C.due, memberId: e.id, memberTitle: mtag(e), baseLabel: '终局结算',
          detail: { 归属: mtag(e), 兑现判据: clip((e.fermentation && e.fermentation.criteria) || '（未给判据）', 150),
            窗口: e.fermentation ? `${e.fermentation.horizon_days} 自然日` : '—',
            剩余: `${termLeft} 天`,
            口径: e.caliber === 'terminal' ? '终局结算（主口径）' : '旧短期口径 reaction_v1',
            历史区间命中: termHit ? `${termHit}（数据化，同口径）` : '尚无样本——终局窗到期后拉行情即可积累',
            说明: '裁决与幅度对账只在终局日做；涨跌不等于判断对错，裁决权在人' } });
      }
      // 同日期同类的派生节点（下一节点/终局/裁决）合并成一个旗标；事件链成员旗标是链上位置，永不合并
      const merged = [];
      const byKey = new Map();
      const titleOf = (x) => (x.memberRel ? `${x.memberTitle}（${x.memberRel}）` : x.memberTitle);
      for (const o of raw) {
        if (o.kind === 'chain') { merged.push(o); continue; }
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
          hit.sub = `${n} 条研判`;
          const uniq = [...new Set(hit._subs)];
          hit.detail = { ...hit.detail, 涉及条目: hit._titles.join('；'),
            ...(uniq.length > 1 ? { 各条要点: uniq.join('；') } : {}) };
          hit.goto = '';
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
      if (view.compare) {
        for (const r of compareRows.value) {
          if (r.a) fts.push(r.a.t);
          if (r.tg && r.tg.dueT !== null) fts.push(r.tg.dueT);
        }
      } else {
        if (a) fts.push(a.t);
        if (tg && tg.dueT !== null) fts.push(tg.dueT);
        // 事件链组：视野覆盖整条链的里程碑（建档/下一节点/到期/终局），否则同图多个 milestone 会被裁到屏外
        if (chainGroup.value && chainGroup.value.multi) {
          for (const m of milestones.value) fts.push(m.t);
        }
      }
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
        if (view.compare) {
          for (const r of compareRows.value) {
            if (r.a && r.a.close !== null) vals.push(r.a.close);
            if (view.band && r.hasBand) vals.push(r.tg.loP, r.tg.hiP);
          }
        } else {
          if (a && a.close !== null) vals.push(a.close);
          if (useBand) vals.push(tg.loP, tg.hiP);
          if (view.trades && trade.value) vals.push(trade.value.entryP, trade.value.targetP);
        }
      }
      const cmpT = view.compare && compareRows.value.length
        ? Math.min(...compareRows.value.map((r) => (r.a ? r.a.t : Infinity))) : null;
      const pool = view.yMode === 'tight'
        ? series.value.filter((r) => (view.compare ? cmpT !== null && r.t >= cmpT : a && r.t >= a.t))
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

    // 建档前/后的分界：单条用该条锚点，对比用最早那条锚点（真实走向只有一条）
    const postT = computed(() => {
      if (view.compare) {
        const ts = compareRows.value.map((r) => (r.a ? r.a.t : null)).filter((t) => t !== null);
        return ts.length ? Math.min(...ts) : null;
      }
      return anchor.value ? anchor.value.t : null;
    });
    // 折线：建档前=背景（暗），建档后=真实走向（亮）
    const pts = computed(() => visible.value.map((r) => ({ ...r, x: X(r.t), y: Y(r.close), post: postT.value !== null ? r.t >= postT.value : false })));
    const pathPre = computed(() => linePath(pts.value.filter((p) => !p.post), view.smooth));
    const pathPost = computed(() => {
      const a = view.compare ? null : anchor.value;   // 对比模式锚点不唯一，不强行接笔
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
      const a = view.compare ? null : anchor.value;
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

    // 对比带几何：每条用自己的锚点→自己的结算日，颜色区分；
    // 标签两行文本块高约 27px，按「水平区间真正重叠才上下让位」避让（旧版 15px 顺延既不够高又串行）
    const compareBands = computed(() => {
      if (!view.compare || !view.band) return [];
      const out = [];
      for (const r of compareRows.value) {
        if (!r.hasBand) continue;
        const xa = Math.max(P.x0, Math.min(P.x1, X(r.a.t)));
        const xb = Math.max(P.x0, Math.min(P.x1, X(r.tg.dueT)));
        if (xb - xa < 2) continue;
        const yh = Y(r.tg.hiP), yl = Y(r.tg.loP);
        const tagTxt = cmpTag(r);
        const rangeTxt = `${price(r.tg.loP)} ~ ${price(r.tg.hiP)} · 结算 ${md(r.tg.dueT)}`;
        const labelW = Math.max(textW(tagTxt, 11), textW(rangeTxt, 10)) + 8;
        const labelX = xb - 8;
        out.push({ ...r, xa, xb, yh, yl, poly: `${xa},${yh} ${xb},${yh} ${xb},${yl} ${xa},${yl}`,
          tagTxt, rangeTxt, labelX, labelW, lx0: labelX - labelW, lx1: labelX,
          labelY: Math.max(P.y0 + 14, Math.min(P.y1 - 6, (yh + yl) / 2)) });
      }
      const LBL_H = 27;
      const ls = out.slice().sort((p, q) => p.labelY - q.labelY);
      for (let i = 1; i < ls.length; i++) {
        for (let j = 0; j < i; j++) {
          const p = ls[j], l = ls[i];
          if (l.lx0 < p.lx1 && l.lx1 > p.lx0 && l.labelY < p.labelY + LBL_H) l.labelY = p.labelY + LBL_H;
        }
      }
      const over = ls.length ? ls[ls.length - 1].labelY - (P.y1 - 6) : 0;
      if (over > 0) for (const l of ls) l.labelY -= over;
      return out;
    });

    // 买卖点几何：进场三角标在锚点，目标虚线延伸到结算日；hit 时标实际触及日
    const tradeMarks = computed(() => {
      const tr = trade.value;
      if (!view.trades || !tr || tr.dueT === null) return null;
      const a = anchor.value;
      if (!a || tr.dueT <= a.t) return null;
      const xa = Math.max(P.x0, Math.min(P.x1, X(a.t)));
      const xb = Math.max(P.x0, Math.min(P.x1, X(tr.dueT)));
      if (xb - xa < 2) return null;
      const ye = Y(tr.entryP), yt = Y(tr.targetP);
      const tri = tr.buySide
        ? `M${xa},${ye - 8} L${xa - 6},${ye + 4} L${xa + 6},${ye + 4} Z`
        : `M${xa},${ye + 8} L${xa - 6},${ye - 4} L${xa + 6},${ye - 4} Z`;
      let hit = null;
      if (tr.tc && tr.tc.outcome === 'hit' && tr.tc.hit_date) {
        const p = series.value.find((r) => r.date === tr.tc.hit_date);
        if (p && inX(p.t)) hit = { x: X(p.t), y: Y(p.close), date: p.date };
      }
      return { ...tr, xa, xb, ye, yt, tri, hit,
        entryColor: tr.buySide ? C.up : C.down, targetColor: tr.buySide ? C.down : C.up };
    });

    // 观察窗 / 待登记区 / 今日线
    const regions = computed(() => {
      const e = entry.value, a = anchor.value;
      const out = { obs: null, pending: null, todayX: null, termX: null, future: null };
      if (!view.compare && (!e || !a)) return out;
      const clampX = (t) => Math.max(P.x0, Math.min(P.x1, X(t)));
      const plan = chainPlan.value;
      const obs = plan ? plan.obsDueT : (e ? toUTC(e.due_at) : null);
      const term = plan ? plan.termT : (e ? toUTC(e.terminal_due_at || e.ferment_due_at) : null);
      // 观察窗/结算线是单条口径，对比模式下不画（每条带自己的右端即其结算日）
      if (!view.compare && a && obs !== null && term !== null && obs > a.t && obs < term) {
        const x1 = clampX(a.t), x2 = clampX(obs);
        if (x2 - x1 > 2) out.obs = { x: x1, w: x2 - x1, label: '过程观察窗 · 不计对错' };
      }
      const last = series.value.length ? series.value[series.value.length - 1].t : null;
      if (last !== null && todayT.value > last) {
        const x1 = clampX(last), x2 = clampX(todayT.value);
        if (x2 - x1 > 2) out.pending = { x: x1, w: x2 - x1, label: `行情待登记 · ${md(last)} → ${md(todayT.value)}` };
      }
      if (inX(todayT.value)) out.todayX = X(todayT.value);
      if (!view.compare && term !== null && inX(term)) out.termX = X(term);
      if (todayT.value < domain.value.t1) {
        const x1 = clampX(todayT.value);
        if (P.x1 - x1 > 2) out.future = { x: x1, w: P.x1 - x1 };
      }
      return out;
    });

    // 里程碑旗标：三行贪心避让，标签宽度参与碰撞
    const flags = computed(() => {
      if (!view.miles) return [];
      const used = LANES.map(() => -1e9);
      const out = [];
      for (const m of milestones.value) {
        if (!inX(m.t)) continue;
        const x = X(m.t);
        const subTxt = `${md(m.t)} · ${clip(m.sub, 12)}`;
        const w = Math.max(72, Math.max(textW(m.label, 11), textW(subTxt, 9.5)) + 18);
        // 逐行找空位；4 行都挤不下时在末行向右错开并画引线，绝不叠在别的旗标上
        let lane = -1, dx = x;
        for (let i = 0; i < LANES.length; i++) { if (x - w / 2 > used[i] + 6) { lane = i; break; } }
        if (lane < 0) {
          lane = LANES.length - 1;
          dx = Math.max(x, used[lane] + 6 + w / 2);
        }
        used[lane] = dx + w / 2;
        const bx = Math.max(P.x0 - 30, Math.min(P.x1 - w + 30, dx - w / 2));
        out.push({ ...m, x, dx, y: LANES[lane], w, bx, lane });
      }
      return out;
    });

    // 事件链串联线：按成员时间顺序把链上旗标卡片连起来；水平不重叠走「右边→左边」折线，
    // 水平重叠（同日/邻进被错行）就从两卡行间的缝隙垂直穿过，保证整条链在图上是一串
    const chainTrailLinks = computed(() => {
      const plan = chainPlan.value;
      if (!plan || view.compare || !view.miles) return [];
      const fmap = new Map(flags.value.filter((f) => f.kind === 'chain').map((f) => [f.mid, f]));
      const seq = plan.members.map((m) => fmap.get(m.id)).filter(Boolean);
      const out = [];
      for (let i = 0; i < seq.length - 1; i++) {
        const a = seq[i], b = seq[i + 1];
        const ax1 = a.bx + a.w;
        let d;
        if (b.bx >= ax1 + 2) {
          if (Math.abs(b.y - a.y) < 1) d = `M${ax1.toFixed(1)},${a.y} L${b.bx.toFixed(1)},${b.y}`;
          else {
            const mx = (ax1 + b.bx) / 2;
            d = `M${ax1.toFixed(1)},${a.y} L${mx.toFixed(1)},${a.y} L${mx.toFixed(1)},${b.y} L${b.bx.toFixed(1)},${b.y}`;
          }
        } else if (Math.abs(b.y - a.y) < 1) {
          d = `M${a.bx.toFixed(1)},${a.y} L${(b.bx + b.w).toFixed(1)},${b.y}`;
        } else {
          const acx = a.bx + a.w / 2, bcx = b.bx + b.w / 2;
          const down = b.y > a.y;
          const y1 = down ? a.y + 11 : a.y - 11;
          const y2 = down ? b.y - 11 : b.y + 11;
          const my = (y1 + y2) / 2;
          d = `M${acx.toFixed(1)},${y1} L${acx.toFixed(1)},${my.toFixed(1)} L${bcx.toFixed(1)},${my.toFixed(1)} L${bcx.toFixed(1)},${y2}`;
        }
        out.push({ id: `${a.mid}>${b.mid}`, d });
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
      if (view.compare) {
        if (!compareRows.value.length) out.push({ tone: 'warn', text: '对比模式已开，但没选任何条目。点上方「对比条目」下拉勾选，或点「同一天」一键选中最新建档日那批。' });
        if (compareMixed.value) out.push({ tone: 'warn', text: '选中的条目口径不同（终局累计 vs 旧短期反应）：幅度与目标带不可直接比大小，统计也按口径分列不混算。' });
        if (compareAnchorMixed.value) out.push({ tone: 'warn', text: '各条建档日不同 → 锚点收盘不同：目标带的绝对点位高低不可直接比，要比就比「相对锚点 %」列。' });
        if (isMock.value) out.push({ tone: 'warn', text: '当前点位为 MOCK 演示数据（未登记真实行情），对照仅供界面验证。到「数据层 · 行情每日登记」补真实收盘。' });
        return out;
      }
      const grp = chainGroup.value;
      const plan = chainPlan.value;
      if (grp && grp.multi) out.push({ tone: 'info', text: `当前是事件链（共 ${grp.members.length} 条）：图上把整条链按时间串起来，目标带按链关系合成一条（${plan ? plan.ruleText : ''}）。点链上旗标或在下方「事件链」里切换聚焦成员，链的合成目标不变。` });
      if (isMock.value) out.push({ tone: 'warn', text: '当前点位为 MOCK 演示数据（未登记真实行情），走势与目标带对照仅供界面验证，不可当实证。到「数据层 · 行情每日登记」补真实收盘。' });
      if (tg && tg.reason) out.push({ tone: 'warn', text: tg.reason });
      if (a && a.close === null) out.push({ tone: 'warn', text: '该条研判取不到锚点收盘点位，目标带与累计变化缺席（不编造点位）。' });
      if (e && !e.key_signals && !e.impact) out.push({ tone: 'info', text: '该条为旧台账条目，未存结构化关键信号与四维影响；下方「影响与依据」只展示已落盘字段。新做一次深度分析即会补齐。' });
      if (view.trades && trade.value) out.push({ tone: 'info', text: '买卖点为规则推导的指数点位参考（建档锚点收盘进、区间远端目标出），建议仓位按 70% 全仓上限 × 强度 × 置信度折算，可能错——落盘是为了统计胜率，不是投资建议。' });
      const lastP = lastSeries.value;
      if (view.volume && lastP && !isMock.value && (lastP.volume === null || lastP.volume <= 0)) {
        out.push({ tone: 'warn', text: `最新交易日（${lastP.date}）成交量未登记，量能柱在该日缺席；到「数据层 · 行情每日登记」补成交量即可补齐。` });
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
      if (view.compare) {
        const vrows = { 收盘点位: price(p.close) };
        if (p.volume !== null && p.volume > 0) {
          const vr = volRatioOf(p);
          vrows['成交量'] = fmtVol(p.volume) + (vr !== null ? `（较20日均量 ${signed(vr, 1)}%）` : '');
        }
        return { kind: '交易日', title: p.date, date: p.date, color: C.post, sub: '指数收盘点位（对比模式：各条目标带见下表）', rows: vrows };
      }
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
        // 已废弃卡片不画：废弃是数据治理标记，目标带 / 里程碑 / 对比项都没有意义
        entries.value = (v.entries || []).filter((e) => e.status !== 'deprecated');
        summary.value = v.summary || null;
        market.value = m;
        const alive = new Set(entries.value.map((e) => e.id));
        compareIds.value = compareIds.value.filter((id) => alive.has(id));
        if (!entries.value.some((e) => e.id === selectedId.value)) {
          selectedId.value = pickDefault();
        }
        resetView();
      } catch (e) {
        error.value = e.message;
        toast('读取研判台账失败: ' + e.message, 'error');
      }
      loading.value = false;
    }
    function select(id) { focusId.value = ''; selectedId.value = id; pinned.value = null; hover.value = null; resetView(); }
    // 选「事件链」：一条链就是一个选项，默认聚焦链上最新成员（代表当前链状态）
    function selectChain(key) {
      const g = chainGroups.value.find((x) => x.key === key || x.members.some((m) => m.id === key));
      if (!g) return;
      const t = g.multi ? g.members[g.members.length - 1] : g.members[0];
      if (t && t.id !== selectedId.value) select(t.id);
      else resetView();
    }
    function resetView() {
      const a = autoDomain.value;
      // 全量跨度超上限时不能沿用全量中心：一年行情 + 240 天上限会把锚点/目标带甩出视野。
      // 改为对齐「锚点→结算日」这段真正要看的窗口，其余历史用滑杆/滚轮拉出来。
      const over = a.span > 240;
      view.span = Math.min(240, Math.max(14, over ? a.focusSpan : a.span));
      view.center = over ? a.focusCenter : a.center;
      // 对比模式默认看「最早锚点之后」的紧凑 Y 轴：auto 会把建档前的历史极值算进来，把目标带压成一条线
      view.yMode = view.compare ? 'tight' : 'auto';
      pinned.value = null;
      tip.show = false;
    }
    function resetAll() {
      view.lineWidth = 2.4; view.smooth = true; view.grid = true;
      view.band = true; view.volume = false; view.miles = true; view.labels = false; view.trades = false;
      view.compare = false; compareIds.value = []; cmpOpen.value = false;
      resetView();
      toast('已重置视图与显示选项', 'info', 1800);
    }
    function toggle(k) { view[k] = !view[k]; }

    // ── 对比模式：默认选中最新建档日那批（「当天国内国际利好利空各一条」就是这个场景）──
    const sameDayDate = computed(() => {
      const newest = entries.value.map((e) => (e.created_at || '').slice(0, 10)).filter(Boolean).sort().pop();
      return newest ? newest.slice(5) : '';
    });
    function sameDayIds() {
      const day = (e) => (e.created_at || '').slice(0, 10);
      const newest = entries.value.map(day).filter(Boolean).sort().pop();
      const ids = entries.value.filter((e) => day(e) === newest).map((e) => e.id);
      return (ids.length ? ids : entries.value.map((e) => e.id)).slice(0, CMP_COLORS.length);
    }
    function toggleCompare() {
      view.compare = !view.compare;
      if (view.compare && !compareIds.value.length) compareIds.value = sameDayIds();
      cmpOpen.value = false;
      pinned.value = null; hover.value = null; tip.show = false; focusId.value = '';
      resetView();
    }
    function toggleCompareId(id) {
      const i = compareIds.value.indexOf(id);
      const wasOn = i >= 0;
      if (wasOn) compareIds.value.splice(i, 1);
      else if (compareIds.value.length >= CMP_COLORS.length) {
        toast(`同屏对比最多 ${CMP_COLORS.length} 条（色板容量），先取消一条再选`, 'warning');
        return;
      } else compareIds.value.push(id);
      pinned.value = null;
      focusId.value = '';
      if (wasOn) return;
      // 新加入的条目若落在当前视野外（锚点/结算日超出），重新适配视野——否则图上「点了没变化」
      const e = entries.value.find((x) => x.id === id);
      const a = e ? anchorOf(e, series.value) : null;
      const tg = e ? targetOf(e, a) : null;
      const { t0, t1 } = domain.value;
      const out = (a && (a.t < t0 || a.t > t1)) || (tg && tg.dueT !== null && (tg.dueT < t0 || tg.dueT > t1));
      if (out) resetView();
    }
    function onCmpToggle(id, ev) {
      toggleCompareId(id);
      // 达到同屏上限时 toggleCompareId 拒绝添加：把浏览器已切换的勾选框状态改回真实状态
      if (ev && ev.target) ev.target.checked = compareIds.value.includes(id);
    }
    function comparePick(mode) {
      if (mode === 'all') {
        const all = entries.value.map((e) => e.id);
        if (all.length > CMP_COLORS.length) toast(`同屏最多对比 ${CMP_COLORS.length} 条，已选前 ${CMP_COLORS.length} 条`, 'warning');
        compareIds.value = all.slice(0, CMP_COLORS.length);
      } else if (mode === 'day') compareIds.value = sameDayIds();
      else compareIds.value = [];
      pinned.value = null; focusId.value = '';
      resetView();
    }
    // 从对比回到单条（看该条的里程碑/判据/买卖点）
    function soloEntry(id) { focusId.value = ''; view.compare = false; select(id); }
    function onSpan(v) { view.span = Math.max(14, Math.min(240, Number(v) || 60)); }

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
      const k = ev.deltaY > 0 ? 1.18 : 1 / 1.18;
      const span = Math.max(14, Math.min(240, view.span * k));
      const frac = (sx - P.x0) / (P.x1 - P.x0);
      view.center = tAt + (0.5 - frac) * span * DAY;
      view.span = span;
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
        if (Math.abs(dxSvg) > 2) drag.moved = true;
        if (drag.moved) {
          view.center = drag.center - dxSvg / (P.x1 - P.x0) * (domain.value.t1 - domain.value.t0);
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
      if (view.compare) {
        // 对比模式：不拿单条锚点冒充全局，直接列该日落在哪些带里/外
        tip.pts = null; tip.pct = null; tip.band = '';
        tip.cmp = near ? compareBands.value.filter((b) => near.x >= b.xa - 1 && near.x <= b.xb + 1)
          .map((b) => ({ label: b.shortTag, color: b.color, range: `${price(b.tg.loP)} ~ ${price(b.tg.hiP)}`,
            state: near.t <= b.a.t ? '建档日' : near.close > b.tg.hiP ? '高于带' : near.close < b.tg.loP ? '低于带' : '带内' })) : [];
        tip.extra = near ? '对比模式 · 该日与各条目标带' : '该日无行情登记';
      } else {
        tip.cmp = [];
        tip.pts = near && a && a.close !== null ? near.close - a.close : null;
        tip.pct = near && a && a.close !== null ? (near.close - a.close) / a.close * 100 : null;
        tip.band = tg && tg.loP !== null && tg.loP !== undefined ? `${price(tg.loP)} ~ ${price(tg.hiP)}` : '';
        tip.extra = near ? (a && near.t >= a.t ? '建档后 · 真实走向' : '建档前 · 背景') : '该日无行情登记';
      }
      const r = canvas.getBoundingClientRect();
      const scale = r.width / VBW;
      tip.show = true;
      // 对比模式 tooltip 更宽（整行显示「条目·地域·方向」与区间）；高度按命中带数估算，
      // 不再固定预留 214px——否则选 7 条时会被 .gp-canvas{overflow:hidden} 底部裁掉
      const tipW = view.compare ? 312 : 220;
      const tipH = view.compare ? 96 + Math.max(1, tip.cmp.length) * 18 : (tip.volume !== null ? 150 : 132);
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
      const shift = view.span * DAY * 0.12;
      if (k === 'ArrowLeft') { view.center -= shift; ev.preventDefault(); }
      else if (k === 'ArrowRight') { view.center += shift; ev.preventDefault(); }
      else if (k === '+' || k === '=') { view.span = Math.max(14, view.span / 1.2); ev.preventDefault(); }
      else if (k === '-' || k === '_') { view.span = Math.min(240, view.span * 1.2); ev.preventDefault(); }
      else if (k === '0') { resetView(); ev.preventDefault(); }
      else if (k === 'Escape') { pinned.value = null; }
    }
    function pickFlag(id) { pinned.value = pinned.value && pinned.value.id === id ? null : { kind: 'flag', id }; }
    function gotoEntry(id) {
      const t = entries.value.find((e) => e.id === id);
      if (!t) return;
      const cur = chainGroup.value;
      const tg = chainGroups.value.find((g) => g.members.some((m) => m.id === id));
      if (cur && tg && cur.key === tg.key && cur.multi) {
        // 同一条事件链内切换聚焦成员：合成目标带与串联线不变，不重置视野
        focusId.value = '';
        selectedId.value = id;
        pinned.value = null;
        hover.value = null;
      } else select(id);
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
      clone.appendChild(mk(VBH + 26, view.compare
        ? `研判时间线 · 对比 ${compareRows.value.length} 条目标带`
        : `研判时间线 · ${chainPlan.value ? '事件链 · ' + clip(chainPlan.value.title, 50) : (e.id ? clip(eventName(e), 60) : '')}`, C.text, 15, '600'));
      clone.appendChild(mk(VBH + 48,
        `${fromUTC(domain.value.t0)} → ${fromUTC(domain.value.t1)} · 锚点 ${view.compare ? compareAnchors.value.map((x) => `${x.date} ${price(x.close)}`).join(' / ') : `${stats.value.anchorDate} ${price(stats.value.anchorClose)}`} · `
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

    const optionLabel = (e) => `${(e.created_at || '').slice(0, 10)} · ${clip(eventName(e), 30)} · ${VERDICT[e.verdict] || '—'}`;
    // 下拉按「事件链」为单位：一条链一个选项（成员事件名去重串起来，如「OpenAI / 美国」）
    const selectedGroupKey = computed(() => {
      const grp = chainGroup.value;
      return grp && grp.multi ? grp.key : selectedId.value;
    });
    const groupLabel = (g) => {
      if (!g.multi) return optionLabel(g.members[0]);
      const topics = [];
      for (const m of g.members) {
        const t = (m.topic || '').trim();
        if (t && !topics.includes(t)) topics.push(t);
      }
      const name = topics.length ? topics.join(' / ') : clip(eventName(g.members[g.members.length - 1]), 24);
      const start = (g.members[0].created_at || '').slice(5, 10);
      return `事件链 ${g.members.length} 条 · ${clip(name, 26)}（${start} 起）`;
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

    // 折叠卡片头摘要：收起时也能一眼知道里面有多少内容
    const impactSummary = computed(() => {
      const e = entry.value;
      if (!e) return '';
      const dims = DIMS.filter((d) => e.impact && e.impact[d.key]).length;
      const sigs = (e.key_signals || []).length;
      return [dims ? `${dims} 维影响` : '', sigs ? `${sigs} 条信号` : ''].filter(Boolean).join(' · ');
    });
    const chainSummary = computed(() => {
      const grp = chainGroup.value;
      if (grp && grp.multi) return `事件链 · ${grp.members.length} 条`;
      const e = entry.value;
      if (!e) return '';
      const n = (e.chain ? 1 : 0) + ((e.chain_links || []).length);
      return n ? `${n} 个关联节点` : '';
    });

    return {
      VBW, VBH, P, C, entries, selectedId, loading, error, market, marketError, view, entry,
      series, anchor, target, milestones, chainGroups, chainGroup, chainPlan, chainTrailLinks, chainMembers, flags, pts, pathPre, pathPost, pathArea, band, regions,
      volInfo, volumeBars, fmtVol,
      compareIds, cmpOpen, compareRows, compareBands, compareAnchors, compareMixed, compareAnchorMixed,
      focusId, sameDayDate, lastSeries,
      toggleCompare, toggleCompareId, onCmpToggle, comparePick, soloEntry, CMP_COLORS, colorOf, regionOf, cmpTag,
      impactSummary, chainSummary,
      trade, tradeMarks, tradeOutcomeText, tradeWinRate,
      domain, yDomain, xTicks, yTicks, stats, notes, detail, pinned, hover, tip, svgEl, canvasEl,
      crossX, crossY, source, isMock, todayT, lastPost,
      showGuide, moreOpen, showImpact, showChain,
      loadAll, select, selectChain, resetView, resetAll, toggle, onSpan, onWheel, onDown, onMove, onUp, onLeave, onKey,
      pickFlag, gotoEntry, gotoData, exportSVG, copySVG, optionLabel, groupLabel, selectedGroupKey, verdictTone, meansChips,
      fromUTC, md, price, signed, clip, eventName, newsHead, VERDICT, GRADE, RELATION, REVIEW, DIMS,
      bandOn: computed(() => view.band), milesOn: computed(() => view.miles),
    };
  },
  template: `
  <div class="panel active gp-panel">
    <div class="panel-header gp-head">
      <div class="gp-head-txt">
        <h2>研判时间线 <span class="gp-kicker">科创50 真实走势 · 目标点位带 · 里程碑</span></h2>
        <p>每条研判之后，指数实际走到哪个点位、目标点位带在哪、路上有哪些关键节点。只画台账与行情里真实存在的数据，缺数据就留空不补造。</p>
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
      <!-- 控制区：主行只选条目 + 4 个核心显示开关；视图微调全部收进「更多设置」 -->
      <div class="gp-controls">
        <div class="gp-ctl-row gp-ctl-pick">
          <label class="gp-ctl gp-ctl-entry" v-if="!view.compare">
            <span class="gp-ctl-k">研判条目</span>
            <select class="input" :value="selectedGroupKey" @change="selectChain($event.target.value)">
              <option v-for="g in chainGroups" :key="g.key" :value="g.multi ? g.key : g.members[0].id">{{ groupLabel(g) }}</option>
            </select>
          </label>
          <div class="gp-ctl gp-ctl-entry" v-else>
            <span class="gp-ctl-k">对比条目 <b>{{ compareIds.length }} / {{ entries.length }}</b>
              <button class="gp-mini" :title="sameDayDate ? '选中 ' + sameDayDate + ' 建档的那批' : '选中最新建档日那批'" @click="comparePick('day')">同一天{{ sameDayDate ? ' ' + sameDayDate : '' }}</button>
              <button class="gp-mini" @click="comparePick('none')">清空</button>
            </span>
            <div class="gp-cmp-select">
              <button class="gp-cmp-trigger" :class="{ open: cmpOpen }" :aria-expanded="cmpOpen" @click="cmpOpen = !cmpOpen">
                <span class="gp-cmp-chips" v-if="compareRows.length">
                  <span v-for="r in compareRows" :key="r.id" class="gp-cmp-chip"
                        :style="{ borderColor: r.color, color: r.color }" role="button" tabindex="0"
                        :title="'移出对比：' + r.shortTag"
                        @click.stop="toggleCompareId(r.id)" @keydown.enter.stop="toggleCompareId(r.id)"
                        @mouseenter="focusId = r.id" @mouseleave="focusId = ''">
                    <i :style="{ background: r.color }"></i>{{ r.label }}<em>×</em>
                  </span>
                </span>
                <span class="gp-cmp-ph" v-else>选择要对比的条目…</span>
                <span class="gp-caret" :class="{ open: cmpOpen }">▾</span>
              </button>
              <div class="gp-cmp-backdrop" v-if="cmpOpen" @click="cmpOpen = false"></div>
              <div class="gp-cmp-pop" v-if="cmpOpen">
                <div class="gp-cmp-pop-head">
                  <span>勾选要同屏的条目 <b>{{ compareIds.length }} / {{ CMP_COLORS.length }}</b></span>
                  <button class="gp-mini" title="最多同屏 8 条（色板容量）" @click="comparePick('all')">全选</button>
                </div>
                <label v-for="e in entries" :key="e.id" class="gp-cmp-opt" :class="{ on: compareIds.includes(e.id) }"
                       @mouseenter="focusId = compareIds.includes(e.id) ? e.id : ''" @mouseleave="focusId = ''">
                  <input type="checkbox" :checked="compareIds.includes(e.id)" @change="onCmpToggle(e.id, $event)">
                  <i :style="{ background: compareIds.includes(e.id) ? colorOf(e.id) : 'transparent' }"></i>
                  <span class="gp-cmp-opt-main">
                    <b :title="eventName(e)">{{ clip(eventName(e), 30) }}</b>
                    <small>{{ (e.created_at || '').slice(0, 10) }} · {{ regionOf(e) }} · {{ e.caliber === 'terminal' ? '终局口径' : '旧短期口径' }}</small>
                  </span>
                  <span class="gp-vbadge" :class="verdictTone(e.verdict)">{{ VERDICT[e.verdict] || '—' }}</span>
                </label>
              </div>
            </div>
          </div>
          <button class="gp-sw gp-sw-cmp" :class="{ on: view.compare }" :aria-pressed="view.compare" @click="toggleCompare"><i></i>多条对比</button>
        </div>
        <div class="gp-ctl-row gp-ctl-toggles">
          <span class="gp-ctl-label">图上显示</span>
          <button class="gp-sw" :class="{ on: view.band }" :aria-pressed="view.band" @click="toggle('band')"><i></i>目标带</button>
          <button class="gp-sw" :class="{ on: view.miles }" :aria-pressed="view.miles" :disabled="view.compare" :title="view.compare ? '里程碑是单条口径：关掉「多条对比」即可看' : ''" @click="toggle('miles')"><i></i>里程碑</button>
          <button class="gp-sw" :class="{ on: view.trades }" :aria-pressed="view.trades" :disabled="view.compare" :title="view.compare ? '买卖点是单条口径：关掉「多条对比」即可看' : ''" @click="toggle('trades')"><i></i>买卖点</button>
          <button class="gp-sw" :class="{ on: view.volume }" :aria-pressed="view.volume" @click="toggle('volume')"><i></i>成交量</button>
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
          <span class="gp-guide-sub">6 条规则，30 秒看懂</span>
          <span class="gp-caret" :class="{ open: showGuide }">▾</span>
        </button>
        <div class="gp-guide-body" v-show="showGuide">
          <div class="gp-guide-grid">
            <div class="gp-rule"><i class="gp-rule-sw line"></i>
              <div><b>真实走势（蓝线）</b><p>科创50 每日收盘点位。亮蓝 = 建档之后，暗灰 = 建档之前。</p></div></div>
            <div class="gp-rule"><i class="gp-rule-sw anchor"></i>
              <div><b>建档锚点（紫线）</b><p>建档日收盘点位，是目标带与「相对锚点涨跌」的计算基准。</p></div></div>
            <div class="gp-rule"><i class="gp-rule-sw band"></i>
              <div><b>目标点位带（琥珀带）</b><p>锚点 × (1 + 预期幅度区间)，从建档日横向延伸到结算日；带右端即结算日。</p></div></div>
            <div class="gp-rule"><i class="gp-rule-sw flag"></i>
              <div><b>里程碑旗标（顶部）</b><p>决定性节点：下一节点 / 人工裁决 / 终局结算。事件链会把整条链的成员旗标串成一串，目标带按链上关系合成一条（覆盖/增强/削弱/独立）。点旗标看判据与依据。</p></div></div>
            <div class="gp-rule"><i class="gp-rule-sw trade"></i>
              <div><b>买卖点（可选开关）</b><p>三角 = 锚点进场，虚线 = 区间远端出场；仓位 = 70% × 强度 × 置信度。规则推导，可能错。</p></div></div>
            <div class="gp-rule"><i class="gp-rule-sw hatch"></i>
              <div><b>斜纹区（观察窗 / 待登记）</b><p>斜纹 = 过程观察窗或行情待登记段；缺行情、无锚点、无幅度一律留空，不补造点位。</p></div></div>
          </div>
          <p class="gp-guide-foot">幅度区间为经验基线推算（非实测）；涨跌不等于判断对错，裁决权在人。终局口径 = 长窗口累计，旧短期口径 reaction_v1 与之不混算。</p>
        </div>
      </div>

      <div class="gp-stage">
        <div class="gp-canvas" ref="canvasEl">
          <svg ref="svgEl" class="gp-svg" :viewBox="'0 0 ' + VBW + ' ' + VBH" preserveAspectRatio="xMidYMid meet"
               :font-family="'Segoe UI,PingFang SC,Microsoft YaHei,system-ui,sans-serif'" tabindex="0"
               @wheel.prevent="onWheel" @pointerdown="onDown" @pointermove="onMove"
               @pointerup="onUp" @pointercancel="onLeave" @pointerleave="onLeave" @keydown="onKey">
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
            </defs>

            <rect x="0" y="0" :width="VBW" :height="VBH" :fill="C.bg"></rect>
            <rect x="0" y="0" :width="VBW" :height="VBH" fill="url(#gpGlow)"></rect>
            <rect :x="P.x0" :y="P.y0" :width="P.x1 - P.x0" :height="P.y1 - P.y0" :fill="C.plot" rx="6"></rect>

            <!-- 观察窗 / 待登记区 / 今日之后 -->
            <rect v-if="regions.future" :x="regions.future.x" :y="P.y0" :width="regions.future.w" :height="P.y1 - P.y0" fill="rgba(99,102,241,.05)"></rect>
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
            <text :x="P.x1" :y="P.y1 + 40" :fill="C.text3" font-size="10" text-anchor="end">{{ fromUTC(domain.t0) }} → {{ fromUTC(domain.t1) }}</text>

            <!-- 成交量副图（真实 feed volume；缺失/0 诚实留空） -->
            <g v-if="view.volume">
              <line :x1="P.x0" :x2="P.x1" :y1="P.vy0" :y2="P.vy0" :stroke="C.gridStrong" stroke-width="1"></line>
              <rect v-for="b in volumeBars" :key="'vol' + b.date" :x="b.x - b.w / 2" :y="b.y" :width="b.w" :height="b.h" :fill="b.color" opacity="0.75"></rect>
              <text :x="P.x0 - 10" :y="P.vy0 + 12" :fill="C.text3" font-size="10" text-anchor="end">成交量</text>
              <text v-if="volInfo.max" :x="P.x0 - 10" :y="P.vy0 + 28" :fill="C.text3" font-size="9.5" text-anchor="end">{{ fmtVol(volInfo.max) }}</text>
              <text v-if="!volumeBars.length && !isMock" :x="(P.x0 + P.x1) / 2" :y="(P.vy0 + P.y1) / 2" :fill="C.text3" font-size="11" text-anchor="middle">当前视野内无成交量登记（在数据层登记成交量后显示）</text>
            </g>

            <!-- 目标点位带 -->
            <g v-if="band && !view.compare">
              <polygon :points="band.poly" fill="url(#gpBand)"></polygon>
              <line :x1="band.xa" :x2="band.xb" :y1="band.yh" :y2="band.yh" :stroke="C.bandEdge" stroke-width="1.4" stroke-dasharray="6 4"></line>
              <line :x1="band.xa" :x2="band.xb" :y1="band.yl" :y2="band.yl" :stroke="C.bandEdge" stroke-width="1.4" stroke-dasharray="6 4"></line>
              <text v-if="!(tradeMarks && tradeMarks.buySide)" :x="band.xb - 6" :y="band.yh - 7" :fill="C.band" font-size="11" text-anchor="end" font-weight="600">{{ chainPlan ? '链合成目标带' : '目标带' }} {{ price(band.loP) }} ~ {{ price(band.hiP) }}</text>
            </g>

            <!-- 多条对比：每条一个目标带（各自锚点→各自结算日），真实走向仍只有一条 -->
            <g v-if="view.compare">
              <g v-for="b in compareBands" :key="'cb' + b.id" :opacity="focusId && b.id !== focusId ? 0.12 : 1">
                <polygon :points="b.poly" :fill="b.color" fill-opacity=".10"></polygon>
                <line :x1="b.xa" :x2="b.xb" :y1="b.yh" :y2="b.yh" :stroke="b.color" stroke-width="1.4" stroke-dasharray="6 4" opacity=".85"></line>
                <line :x1="b.xa" :x2="b.xb" :y1="b.yl" :y2="b.yl" :stroke="b.color" stroke-width="1.4" stroke-dasharray="6 4" opacity=".85"></line>
                <line :x1="b.xb" :x2="b.xb" :y1="b.yh" :y2="b.yl" :stroke="b.color" stroke-width="1.6" opacity=".7"></line>
                <text :x="b.labelX" :y="b.labelY - 3" :fill="b.color" font-size="11" font-weight="600" text-anchor="end" paint-order="stroke" :stroke="C.plot" stroke-width="3.5" stroke-linejoin="round">{{ b.tagTxt }}</text>
                <text :x="b.labelX" :y="b.labelY + 10" :fill="b.color" font-size="10" text-anchor="end" opacity=".85" paint-order="stroke" :stroke="C.plot" stroke-width="3.5" stroke-linejoin="round">{{ b.rangeTxt }}</text>
              </g>
            </g>

            <!-- 真实走向 -->
            <path v-if="pathArea" :d="pathArea" fill="url(#gpArea)"></path>
            <path v-if="pathPre" :d="pathPre" fill="none" :stroke="C.axis" :stroke-width="view.lineWidth * 0.7" stroke-linecap="round" stroke-linejoin="round" opacity=".55"></path>
            <path v-if="pathPost" :d="pathPost" fill="none" stroke="url(#gpLine)" :stroke-width="view.lineWidth" stroke-linecap="round" stroke-linejoin="round" filter="url(#gpSoft)"></path>
            <g v-for="p in pts" :key="p.date">
              <circle :cx="p.x" :cy="p.y" :r="p.post ? 4 : 3" :fill="p.post ? C.post : C.plot" :stroke="p.post ? C.post : C.axis" stroke-width="1.6"></circle>
              <text v-if="view.labels" :x="p.x" :y="p.y - 10" :fill="p.post ? C.text : C.text3" font-size="10" text-anchor="middle">{{ price(p.close) }}</text>
            </g>

            <g v-if="lastPost">
              <circle :cx="lastPost.x" :cy="lastPost.y" r="8" fill="none" :stroke="C.post" stroke-width="1.4" opacity=".55"></circle>
              <text :x="lastPost.right ? lastPost.x - 12 : lastPost.x + 12" :y="lastPost.y - 12" :fill="C.post" font-size="11" font-weight="600" :text-anchor="lastPost.right ? 'end' : 'start'" paint-order="stroke" :stroke="C.plot" stroke-width="3.5" stroke-linejoin="round">{{ lastPost.label }}</text>
            </g>

            <!-- 锚点 / 结算日 / 今日 -->
            <g v-if="!view.compare && anchor && anchor.close !== null">
              <line :x1="P.x0 + (anchor.t - domain.t0) / (domain.t1 - domain.t0) * (P.x1 - P.x0)" :x2="P.x0 + (anchor.t - domain.t0) / (domain.t1 - domain.t0) * (P.x1 - P.x0)"
                    :y1="P.y0" :y2="P.y1" :stroke="C.anchor" stroke-width="1.2" stroke-dasharray="4 4" opacity=".75"></line>
              <circle :cx="P.x0 + (anchor.t - domain.t0) / (domain.t1 - domain.t0) * (P.x1 - P.x0)" :cy="P.py1 - (anchor.close - yDomain.v0) / (yDomain.v1 - yDomain.v0) * (P.py1 - P.y0)"
                      r="6" :fill="C.bg" :stroke="C.anchor" stroke-width="2.4"></circle>
              <text :x="P.x0 + (anchor.t - domain.t0) / (domain.t1 - domain.t0) * (P.x1 - P.x0) + 8" :y="P.y0 + 16" :fill="C.anchor" font-size="11" font-weight="600">{{ chainPlan ? '链起点' : '建档' }} {{ md(anchor.t) }} · {{ price(anchor.close) }}</text>
            </g>
            <!-- 对比锚点：放在真实走向与数据点之后画（避免锚点圆被数据点盖住）；文字按 lane 错行 -->
            <g v-if="view.compare">
              <g v-for="a in compareAnchors" :key="'ca' + a.t + '-' + a.close">
                <line :x1="a.x" :x2="a.x" :y1="P.y0" :y2="P.y1" :stroke="C.anchor" stroke-width="1.2" stroke-dasharray="4 4" opacity=".55"></line>
                <circle :cx="a.x" :cy="a.y" r="6" :fill="C.bg" :stroke="C.anchor" stroke-width="2.4"></circle>
                <text :x="a.x + 8" :y="P.y0 + 16 + a.lane * 15" :fill="C.anchor" font-size="11" font-weight="600" paint-order="stroke" :stroke="C.plot" stroke-width="3.5" stroke-linejoin="round">建档 {{ md(a.t) }} · {{ price(a.close) }}<tspan v-if="a.n > 1" :fill="C.text3"> ×{{ a.n }} 条共用</tspan></text>
              </g>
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
              <path :d="tradeMarks.tri" :fill="tradeMarks.entryColor" :stroke="C.bg" stroke-width="1.2"></path>
              <text :x="tradeMarks.xa + 10" :y="tradeMarks.ye + (tradeMarks.buySide ? -10 : 18)" :fill="tradeMarks.entryColor" font-size="11" font-weight="600">{{ tradeMarks.entryLabel }} {{ price(tradeMarks.entryP) }} · {{ tradeMarks.posPct }}%仓</text>
              <g v-if="tradeMarks.hit">
                <path :d="'M' + tradeMarks.hit.x + ',' + (tradeMarks.hit.y - 7) + ' L' + (tradeMarks.hit.x + 7) + ',' + tradeMarks.hit.y + ' L' + tradeMarks.hit.x + ',' + (tradeMarks.hit.y + 7) + ' L' + (tradeMarks.hit.x - 7) + ',' + tradeMarks.hit.y + ' Z'" :fill="C.review" :stroke="C.bg" stroke-width="1.2"></path>
                <text :x="tradeMarks.hit.x" :y="tradeMarks.hit.y - 12" :fill="C.review" font-size="10.5" text-anchor="middle" font-weight="600">✓ 触及 {{ tradeMarks.hit.date.slice(5) }}</text>
              </g>
            </g>

            <!-- 事件链串联线：把链上成员旗标按时间连成一串 -->
            <g v-if="chainTrailLinks.length" class="gp-trail">
              <path v-for="l in chainTrailLinks" :key="l.id" :d="l.d" fill="none" :stroke="C.chain" stroke-width="1.6" stroke-linejoin="round" stroke-linecap="round" opacity=".8"></path>
            </g>

            <!-- 里程碑旗标（22px 紧凑双行；同行拥挤时右移并画引线，不叠压） -->
            <g v-for="m in flags" :key="m.id" class="gp-flag" :class="{ active: pinned && pinned.id === m.id }" :opacity="m.dim ? 0.5 : 1" @click.stop="pickFlag(m.id)">
              <line :x1="m.x" :x2="m.x" :y1="m.y + 16" :y2="P.y1" :stroke="m.color" stroke-width="1" stroke-dasharray="2 5" opacity=".28"></line>
              <line v-if="Math.abs(m.dx - m.x) > 2" :x1="m.x" :x2="m.dx" :y1="m.y + 11" :y2="m.y + 11" :stroke="m.color" stroke-width="1" opacity=".55"></line>
              <rect :x="m.bx" :y="m.y - 11" :width="m.w" height="22" rx="6" :fill="C.plot" :stroke="m.color" stroke-width="1.2" :stroke-dasharray="m.dim ? '4 3' : null" opacity=".96"></rect>
              <rect :x="m.bx" :y="m.y - 11" width="3" height="22" rx="1.5" :fill="m.color"></rect>
              <text :x="m.bx + 9" :y="m.y - 2" :fill="C.text" font-size="11" font-weight="600">{{ m.label }}</text>
              <text :x="m.bx + 9" :y="m.y + 8.5" :fill="C.text3" font-size="9.5">{{ md(m.t) }} · {{ clip(m.sub, 12) }}</text>
              <circle :cx="m.x" :cy="P.y1" r="3.4" :fill="m.color"></circle>
            </g>

            <!-- 十字线（导出时剔除） -->
            <g data-transient="1" v-if="tip.show">
              <line :x1="crossX" :x2="crossX" :y1="P.y0" :y2="P.y1" :stroke="C.text2" stroke-width="1" opacity=".45"></line>
              <circle v-if="crossY !== null" :cx="crossX" :cy="crossY" r="7" fill="none" :stroke="C.post" stroke-width="2" opacity=".9"></circle>
            </g>
            <text v-if="!series.length" :x="(P.x0 + P.x1) / 2" :y="(P.y0 + P.y1) / 2" :fill="C.text3" font-size="14" text-anchor="middle">暂无指数点位数据 · 到「数据层」登记每日收盘后即可看到真实走向</text>
          </svg>

          <div class="gp-tip" :class="{ wide: view.compare }" v-if="tip.show" :style="{ left: tip.left + 'px', top: tip.top + 'px' }">
            <div class="gp-tip-d">{{ tip.date }}<span>{{ tip.extra }}</span></div>
            <div class="gp-tip-v" v-if="tip.close !== null">{{ price(tip.close) }}<small>点位</small></div>
            <div class="gp-tip-b" v-if="tip.volume !== null">成交量 {{ fmtVol(tip.volume) }}<template v-if="tip.volRatio !== null"> · 较20日均量 {{ signed(tip.volRatio, 1) }}%</template></div>
            <div class="gp-tip-r" v-if="tip.pts !== null">相对锚点 <b :class="tip.pts > 0 ? 'up' : tip.pts < 0 ? 'down' : ''">{{ signed(tip.pts) }} 点 / {{ signed(tip.pct) }}%</b></div>
            <div class="gp-tip-b" v-if="tip.band">目标带 {{ tip.band }}</div>
            <div class="gp-tip-cmp" v-if="tip.cmp.length">
              <div v-for="c in tip.cmp" :key="c.color" class="gp-tip-cmp-row">
                <i :style="{ background: c.color }"></i><b>{{ c.label }}</b><span>{{ c.range }}</span><em :class="c.state === '带内' ? 'in' : c.state === '建档日' ? '' : 'out'">{{ c.state }}</em>
              </div>
            </div>
          </div>
          <div class="gp-canvas-hint">滚轮缩放 · 拖拽平移 · 悬停看点位 · 点旗标 / 圆点固定详情</div>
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

      <!-- 对比表：同一指数一条真实走向，逐条锚点/目标带/结算日/当前位置对齐比 -->
      <div class="gp-cmp" v-if="view.compare">
        <div class="gp-cmp-head">
          <b>同屏对比 {{ compareRows.length }} 条</b>
          <span>指数只有一条真实走向（最新收盘 {{ lastSeries ? price(lastSeries.close) + ' · ' + lastSeries.date : '—' }}）；每条带从<b>各自建档锚点</b>起算、到<b>各自结算日</b>结束。锚点不同则绝对点位不可直接比高低，看「相对锚点」列。</span>
        </div>
        <div class="gp-cmp-scroll" v-if="compareRows.length">
          <table class="gp-cmp-table">
            <thead>
              <tr><th>条目</th><th>判定</th><th>锚点收盘</th><th>预期幅度</th><th>目标点位带</th><th>结算日</th><th>相对锚点</th><th>建议仓位</th><th>当前位置</th><th></th></tr>
            </thead>
            <tbody>
              <tr v-for="r in compareRows" :key="r.id" @mouseenter="focusId = r.id" @mouseleave="focusId = ''">
                <td>
                  <div class="gp-cmp-topic">
                    <i :style="{ background: r.color }"></i>
                    <div><b :title="eventName(r.e)">{{ eventName(r.e) }}</b><small>{{ (r.e.created_at || '').slice(0, 10) }} · {{ regionOf(r.e) }} · {{ r.e.materiality && r.e.materiality.event_label ? r.e.materiality.event_label : '—' }}</small></div>
                  </div>
                </td>
                <td><span class="gp-vbadge" :class="verdictTone(r.e.verdict)">{{ VERDICT[r.e.verdict] || '—' }}</span><small class="gp-cmp-cal">{{ r.e.caliber === 'terminal' ? '终局' : '旧短期' }}</small></td>
                <td>{{ r.a && r.a.close !== null ? price(r.a.close) : '—' }}<small v-if="r.a"> · {{ r.a.date }}</small></td>
                <td>{{ r.tg && r.tg.mag ? r.tg.mag.text : '未给幅度' }}</td>
                <td class="gp-cmp-band" :style="{ color: r.color }">{{ r.hasBand ? price(r.tg.loP) + ' ~ ' + price(r.tg.hiP) : '—' }}</td>
                <td>{{ r.tg && r.tg.dueT !== null ? fromUTC(r.tg.dueT) : '—' }}</td>
                <td :class="r.deltaPct === null ? '' : r.deltaPct > 0 ? 'gp-up' : r.deltaPct < 0 ? 'gp-down' : ''">{{ r.deltaPct === null ? '—' : signed(r.deltaPct) + '%' }}</td>
                <td>{{ r.posPct }}%<small> · {{ r.posTier }}</small></td>
                <td><span class="gp-cmp-state" :class="r.stateTone">{{ r.state }}</span></td>
                <td><button class="btn btn-secondary btn-xs" @click="soloEntry(r.id)">单条</button></td>
              </tr>
            </tbody>
          </table>
        </div>
        <p class="gp-cmp-empty" v-else>还没选条目 —— 点上方「对比条目」下拉勾选，或点「同一天」一键选中最新建档日那批。</p>
      </div>

      <div class="gp-cards" v-if="!view.compare">
        <div class="gp-card gp-verdict" v-if="entry">
          <div class="gp-card-k">{{ chainPlan ? '事件链 · 合成结论' : '研判结论' }}</div>
          <template v-if="chainPlan">
            <div class="gp-vrow">
              <span class="gp-vbadge" :class="verdictTone(chainPlan.direction)">{{ VERDICT[chainPlan.direction] || '—' }}</span>
              <span class="gp-cal gp-cal-chain">链合成</span>
              <span class="gp-cal">{{ chainPlan.members.length }} 条事件</span>
            </div>
            <div class="gp-topic">{{ chainPlan.title }}</div>
            <div class="gp-chain-view" v-if="chainPlan.combinedView"><span>合成看法</span>{{ chainPlan.combinedView }}</div>
            <div class="gp-kv"><span>当前查看</span><b class="gp-dim">{{ eventName(entry) }}</b></div>
            <div class="gp-means" v-if="meansChips.length">
              <span v-for="c in meansChips" :key="c.label" class="gp-mean-chip" :class="c.tone">{{ c.label }}</span>
            </div>
            <div class="gp-kv"><span>合成幅度</span><b>{{ target && target.mag ? target.mag.text : '未给合法幅度区间' }}</b></div>
            <div class="gp-kv"><span>目标点位</span><b class="gp-amber" v-if="target && target.loP !== null && target.loP !== undefined">{{ price(target.loP) }} ~ {{ price(target.hiP) }}</b><b v-else>—</b></div>
            <div class="gp-kv" v-if="trade && view.trades"><span>{{ trade.entryLabel }}</span><b :class="trade.buySide ? 'gp-up' : 'gp-down'">{{ price(trade.entryP) }} · 链起点</b></div>
            <div class="gp-kv" v-if="trade && view.trades"><span>{{ trade.targetLabel }}</span><b :class="trade.buySide ? 'gp-down' : 'gp-up'">{{ price(trade.targetP) }}</b></div>
            <div class="gp-kv" v-if="trade && view.trades"><span>建议仓位</span><b>{{ trade.posPct }}% · {{ trade.posTier }}（按聚焦条目）</b></div>
            <div class="gp-kv"><span>最晚结算</span><b>{{ target && target.dueT !== null ? fromUTC(target.dueT) : '—' }}</b></div>
            <div class="gp-kv"><span>剩余</span><b>{{ chainPlan.remainingDays !== null ? chainPlan.remainingDays + ' 天' : '—' }}</b></div>
            <div class="gp-kv"><span>合成规则</span><b class="gp-dim">{{ chainPlan.ruleText }}</b></div>
          </template>
          <template v-else>
          <div class="gp-vrow">
            <span class="gp-vbadge" :class="verdictTone(entry.verdict)">{{ VERDICT[entry.verdict] || entry.verdict || '—' }}</span>
            <span class="gp-grade" v-if="entry.verdict_grade">{{ GRADE[entry.verdict_grade] || entry.verdict_grade }}</span>
            <span class="gp-cal">{{ entry.caliber === 'terminal' ? '终局口径' : '旧短期口径' }}</span>
          </div>
          <div class="gp-means" v-if="meansChips.length">
            <span v-for="c in meansChips" :key="c.label" class="gp-mean-chip" :class="c.tone">{{ c.label }}</span>
          </div>
          <div class="gp-topic">{{ eventName(entry) }}</div>
          <div class="gp-kv"><span>预期幅度</span><b>{{ target && target.mag ? target.mag.text : '未给幅度区间' }}</b></div>
          <div class="gp-kv"><span>目标点位</span><b class="gp-amber" v-if="target && target.loP !== null && target.loP !== undefined">{{ price(target.loP) }} ~ {{ price(target.hiP) }}</b><b v-else>—</b></div>
          <div class="gp-kv" v-if="trade && view.trades"><span>{{ trade.entryLabel }}</span><b :class="trade.buySide ? 'gp-up' : 'gp-down'">{{ price(trade.entryP) }} · 建档锚点</b></div>
          <div class="gp-kv" v-if="trade && view.trades"><span>{{ trade.targetLabel }}</span><b :class="trade.buySide ? 'gp-down' : 'gp-up'">{{ price(trade.targetP) }}</b></div>
          <div class="gp-kv" v-if="trade && view.trades"><span>建议仓位</span><b>{{ trade.posPct }}% · {{ trade.posTier }}（全仓=70%）</b></div>
          <div class="gp-kv" v-if="trade && view.trades"><span>推荐结果</span><b>{{ tradeOutcomeText }}</b></div>
          <div class="gp-kv" v-if="tradeWinRate && view.trades"><span>推荐胜率</span><b class="gp-amber">{{ tradeWinRate }}</b></div>
          <div class="gp-kv"><span>结算日</span><b>{{ target && target.dueT !== null ? fromUTC(target.dueT) : '—' }}</b></div>
          <div class="gp-kv"><span>剩余</span><b>{{ entry.terminal_days_left !== undefined && entry.terminal_days_left !== null ? entry.terminal_days_left + ' 天' : (entry.days_left !== undefined && entry.days_left !== null ? entry.days_left + ' 天（观察窗）' : '—') }}</b></div>
          </template>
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
            <div class="gp-kv" v-if="entry.materiality && entry.materiality.reasons && entry.materiality.reasons.length"><span>重大性</span><b class="gp-dim">{{ entry.materiality.score }}/{{ entry.materiality.threshold }} 分 · {{ clip(entry.materiality.reasons.join('；'), 130) }}</b></div>
            <div class="gp-kv" v-if="entry.star50_impact && entry.star50_impact.magnitude_basis"><span>幅度口径</span><b class="gp-dim">{{ clip(entry.star50_impact.magnitude_basis, 170) }}</b></div>
          </div>
        </div>

        <div class="gp-card" :class="{ 'gp-card-wide': showChain }" v-if="chainMembers.length > 1">
          <button class="gp-card-k gp-card-toggle" @click="showChain = !showChain" :aria-expanded="showChain">
            <span>事件链</span>
            <span class="gp-card-sum" v-if="chainSummary">{{ chainSummary }}</span>
            <span class="gp-caret" :class="{ open: showChain }">▾</span>
          </button>
          <div v-show="showChain">
            <button v-for="c in chainMembers" :key="c.id" class="gp-chain" :class="{ cur: c.cur, over: c.overridden }"
                    :title="c.reason || c.name" @click="!c.cur && gotoEntry(c.id)">
              <i :style="{ background: c.cur ? 'transparent' : (c.overridden ? 'var(--text3)' : C.chain) }"></i>
              <span class="gp-chain-date">{{ c.date }}</span>
              <span class="gp-chain-rel">{{ c.rel }}</span>
              <span class="gp-chain-name">{{ c.name }}<small class="gp-chain-amp">{{ c.amp }}</small></span>
              <span class="gp-vbadge" :class="verdictTone(c.verdict)">{{ VERDICT[c.verdict] || '—' }}</span>
            </button>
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
