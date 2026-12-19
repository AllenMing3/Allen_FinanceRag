// FinRAG — az_trend.js | 深度分析结果页「走势主图」Vue SVG 组件
//
// 输入：r   = /api/analyze/news 结果（star50_impact 幅度 / next_node / verdict_due_at / terminal_due_at）
//       mkt = analyze.js 的行情状态 { loading, error, data }（data = /api/market/index 载荷）
// 画法：近 120 交易日科创50收盘折线 → 锚点（最新交易日收盘）→ 未来窗口（锚点 → 终局到期日）
//      叠加预判区间带（锚点 × (1 + magnitude_pct/100)）、目标位虚线（区间远端）、
//      需观察节点 / 过程观察窗 / 闭环节点 竖线旗标；图下一行补充说明（含数据源诚实标注）。
// 纯展示组件：不 fetch、不改状态；行情缺失/模拟行情如实标注，不编数字。
const { computed } = Vue;

const DAY = 86400000;
const LOOKBACK = 120;
const W = 1000, H = 300;
const PL = 52, PR = 18, PT = 46, PB = 24;     // 绘图区留白（顶部 46 给两行旗标）
const C = {
  line: '#38bdf8', anchor: '#a78bfa', node: '#a3e635', due: '#f5a524', obs: '#94a3b8',
  targetUp: '#34d399', targetDown: '#fb7185',
};

const pad2 = (n) => String(n).padStart(2, '0');
const toUTC = (s) => {
  const m = /^(\d{4})-(\d{2})-(\d{2})/.exec(String(s || ''));
  return m ? Date.UTC(+m[1], +m[2] - 1, +m[3]) : null;
};
const iso = (t) => {
  const d = new Date(t);
  return `${d.getUTCFullYear()}-${pad2(d.getUTCMonth() + 1)}-${pad2(d.getUTCDate())}`;
};
const md = (t) => iso(t).slice(5);
const num = (v) => { const n = Number(v); return Number.isFinite(n) ? n : null; };
const fmtP = (v) => Number(v).toFixed(2);
const signedPct = (v) => (v > 0 ? '+' : '') + fmtP(v) + '%';
const textW = (s, fs = 11) => {
  let w = 0;
  for (const ch of String(s || '')) w += ch.charCodeAt(0) > 255 ? fs : fs * 0.56;
  return w;
};

export const AzTrendChart = {
  props: { r: Object, mkt: Object },
  setup(props) {
    const chart = computed(() => {
      const mkt = props.mkt || {};
      const data = mkt.data || null;
      if (!data) {
        return {
          ok: false,
          msg: mkt.loading ? '行情加载中…' : (mkt.error
            ? '行情加载失败：' + mkt.error
            : '暂无行情数据（/api/market/index 未返回），无法绘制走势'),
        };
      }
      const all = ((data.rows || [])
        .map((x) => ({ d: x.date, t: toUTC(x.date), c: num(x.close) }))
        .filter((x) => x.t !== null && x.c !== null))
        .sort((a, b) => a.t - b.t);
      if (!all.length) return { ok: false, msg: '指数行情为空，无法绘制走势' };
      const rows = all.slice(-LOOKBACK);
      const anchor = rows[rows.length - 1];
      const todayT = toUTC(data.today || anchor.d) ?? anchor.t;
      const r = props.r || {};
      const imp = r.star50_impact || {};
      const dir = imp.direction || r.assessment || '';

      // 预判区间带 / 目标位：锚点收盘 × (1 + 区间%)
      let band = null, target = null;
      const magRaw = Array.isArray(imp.magnitude_pct) && imp.magnitude_pct.length === 2
        ? imp.magnitude_pct.map(num) : null;
      if (magRaw && magRaw[0] !== null && magRaw[1] !== null && anchor.c > 0) {
        const lo = Math.min(magRaw[0], magRaw[1]), hi = Math.max(magRaw[0], magRaw[1]);
        const a = anchor.c * (1 + lo / 100), b = anchor.c * (1 + hi / 100);
        band = { lo, hi, loP: Math.min(a, b), hiP: Math.max(a, b) };
        if (dir === 'bullish' || dir === 'bearish') {
          const s = dir === 'bullish' ? 1 : -1;
          const far = Math.max(Math.abs(lo), Math.abs(hi));
          if (far > 0) target = { price: Math.round(anchor.c * (1 + s * far / 100) * 100) / 100, pct: s * far };
        }
      }

      // 未来窗口终点：终局到期日（已建档）→ 否则锚点 +30 自然日
      const dueStr = r.terminal_due_at || r.ferment_due_at || '';
      const dueT = toUTC(dueStr) || (anchor.t + 30 * DAY);

      // 节点标记：需观察节点 / 过程观察窗 / 闭环节点（同日去重：观察节点优先，不画两条重叠竖线）
      const marks = [];
      let nextT = null;
      const nn = r.next_node || (r.structured && r.structured.next_node) || null;
      if (nn && nn.in_days) {
        const n = Math.max(1, Math.round(num(nn.in_days) || 0));
        let t = null;
        if (nn.horizon_type === 'calendar') t = todayT + n * DAY;
        else {
          const dates = ((data.calendar || {}).dates) || [];
          const startStr = data.today || anchor.d;
          let i = dates.findIndex((x) => x >= startStr);
          if (i < 0) i = dates.length;
          const hit = dates[i + n];
          t = hit ? toUTC(hit) : todayT + Math.round(n * 1.5) * DAY;   // 日历未覆盖：工作日近似
        }
        if (t) {
          nextT = t;
          marks.push({ kind: 'next', t, color: C.node, label: '⏭ 观察节点 ' + md(t), dash: '4 3' });
        }
      }
      if (r.verdict_id && r.verdict_due_at) {
        const t = toUTC(r.verdict_due_at);
        if (t && t !== nextT) marks.push({ kind: 'obs', t, color: C.obs, label: '👁 过程窗 ' + md(t), dash: '2 3' });
      }
      if (r.verdict_id && dueStr && toUTC(dueStr)) {
        marks.push({ kind: 'due', t: dueT, color: C.due, label: '🏁 闭环节点 ' + md(dueT), dash: '4 3' });
      }

      // 值域
      const t0 = rows[0].t;
      const t1 = Math.max(dueT, anchor.t + DAY, ...marks.map((m) => m.t));
      let pMin = Math.min(...rows.map((x) => x.c));
      let pMax = Math.max(...rows.map((x) => x.c));
      if (band) { pMin = Math.min(pMin, band.loP); pMax = Math.max(pMax, band.hiP); }
      if (target) { pMin = Math.min(pMin, target.price); pMax = Math.max(pMax, target.price); }
      const padP = Math.max((pMax - pMin) * 0.07, anchor.c * 0.004);
      pMin -= padP; pMax += padP;
      const plotW = W - PL - PR, plotH = H - PT - PB;
      const xOf = (t) => PL + ((t - t0) / Math.max(1, t1 - t0)) * plotW;
      const yOf = (p) => PT + ((pMax - p) / Math.max(1e-9, pMax - pMin)) * plotH;

      const pts = rows.map((x) => ({ x: xOf(x.t), y: yOf(x.c) }));
      const lineD = 'M' + pts.map((p) => `${p.x.toFixed(1)},${p.y.toFixed(1)}`).join(' L');
      const bottom = PT + plotH;
      const areaD = lineD
        + ` L${pts[pts.length - 1].x.toFixed(1)},${bottom.toFixed(1)} L${pts[0].x.toFixed(1)},${bottom.toFixed(1)} Z`;

      const ax = xOf(anchor.t), ay = yOf(anchor.c);
      const dx = xOf(dueT);
      const futureRect = { x: ax, y: PT, w: Math.max(0, dx - ax), h: plotH };

      let bandPoly = '';
      if (band) {
        const yHi = yOf(band.hiP), yLo = yOf(band.loP);
        bandPoly = [[ax, yHi], [dx, yHi], [dx, yLo], [ax, yLo]]
          .map((p) => `${p[0].toFixed(1)},${p[1].toFixed(1)}`).join(' ');
      }
      let targetLine = null, targetLabel = null;
      if (target) {
        const ty = yOf(target.price);
        targetLine = { x1: ax, y1: ay, x2: dx, y2: ty };
        targetLabel = {
          x: Math.min(dx, W - PR) - 4, y: Math.max(PT + 10, ty - 8), anchor: 'end',
          text: `目标位 ${fmtP(target.price)} (${signedPct(target.pct)})`,
          color: target.pct >= 0 ? C.targetUp : C.targetDown,
        };
      }

      // 竖线 + 顶部旗标（两车道避让）
      const vlines = [{ x: ax, y1: PT, y2: bottom, color: C.anchor, dash: '3 3' }];
      for (const m of marks) vlines.push({ x: xOf(m.t), y1: PT, y2: bottom, color: m.color, dash: m.dash });

      const laneY = [12, 30];
      const laneEnd = [-999, -999];
      const flagItems = [{ t: anchor.t, label: `锚点 ${anchor.d} 收 ${fmtP(anchor.c)}`, color: C.anchor }]
        .concat(marks.map((m) => ({ t: m.t, label: m.label, color: m.color })))
        .sort((a, b) => a.t - b.t);
      const flags = [];
      for (const f of flagItems) {
        const fx = xOf(f.t);
        const w = textW(f.label, 11) + 14;
        const left = Math.min(Math.max(PL, fx - w / 2), W - PR - w);
        const lane = (laneEnd[0] > left - 8) ? 1 : 0;
        laneEnd[lane] = left + w;
        flags.push({
          rectX: left, rectY: laneY[lane] - 9, w, h: 18,
          tx: left + w / 2, ty: laneY[lane] + 4, text: f.label, color: f.color,
        });
      }

      // 网格与刻度
      const grid = [];
      for (let i = 0; i <= 4; i++) {
        const p = pMin + (pMax - pMin) * (i / 4);
        grid.push({ y: yOf(p), label: fmtP(p) });
      }
      const xTicks = [];
      for (let i = 0; i <= 4; i++) {
        const t = t0 + ((t1 - t0) * i) / 4;
        xTicks.push({ x: xOf(t), label: md(t) });
      }

      // 图注：锚点 / 预判带 / 目标位 / 节点 / 数据源（诚实标注）
      const cap = [`锚点 ${anchor.d} 收盘 ${fmtP(anchor.c)}`];
      if (band) cap.push(`预判区间 ${signedPct(band.lo)} ~ ${signedPct(band.hi)}（点位 ${fmtP(band.loP)} ~ ${fmtP(band.hiP)}）`);
      else cap.push('无幅度区间（不画目标带）');
      if (target) cap.push(`目标位 ${fmtP(target.price)}（${signedPct(target.pct)}）`);
      if (marks.length) {
        cap.push(marks.map((m) => m.label.replace(/^[^\s]+\s*/, '')).join(' · '));
      }
      cap.push(data.source === 'mock'
        ? '⚠️ 模拟行情（非真实 feed，仅供演示）'
        : `数据源：每日真实 feed（最新 ${anchor.d}）`);

      return {
        ok: true, W, H, PL, PR, PT, PB,
        n: rows.length, lineD, areaD, grid, xTicks, vlines, flags,
        futureRect, bandPoly, targetLine, targetLabel,
        ax, ay,
        mock: data.source === 'mock',
        caption: cap.join(' · '),
      };
    });
    return { chart };
  },
  template: `
  <div class="az-chart">
    <div class="az-chart-head">
      <span class="az-chart-title">📈 科创50 走势与节点</span>
      <span class="az-chart-sub">近 {{ chart.n || 120 }} 交易日 + 未来窗口（锚点 → 终局结算）</span>
      <span v-if="chart.ok && chart.mock" class="az-chart-mock">⚠️ 模拟行情</span>
    </div>
    <div v-if="!chart.ok" class="az-chart-empty">{{ chart.msg }}</div>
    <template v-else>
      <svg class="az-chart-svg" :viewBox="\`0 0 \${chart.W} \${chart.H}\`" preserveAspectRatio="xMidYMid meet"
           role="img" aria-label="科创50走势与节点主图">
        <rect :x="chart.futureRect.x" :y="chart.futureRect.y" :width="chart.futureRect.w" :height="chart.futureRect.h" fill="rgba(148,163,184,.06)" />
        <g v-for="(g, i) in chart.grid" :key="'g' + i">
          <line :x1="chart.PL" :y1="g.y" :x2="chart.W - chart.PR" :y2="g.y" stroke="rgba(148,163,184,.10)" stroke-width="1" />
          <text :x="chart.PL - 6" :y="g.y + 3.5" text-anchor="end" font-size="10" fill="#6a7488">{{ g.label }}</text>
        </g>
        <polygon v-if="chart.bandPoly" :points="chart.bandPoly" fill="rgba(245,165,36,.14)" stroke="rgba(245,165,36,.55)" stroke-width="1" stroke-dasharray="3 2" />
        <line v-if="chart.targetLine" :x1="chart.targetLine.x1" :y1="chart.targetLine.y1" :x2="chart.targetLine.x2" :y2="chart.targetLine.y2" stroke="#f5a524" stroke-width="1.5" stroke-dasharray="5 3" />
        <text v-if="chart.targetLabel" :x="chart.targetLabel.x" :y="chart.targetLabel.y" text-anchor="end" font-size="11" font-weight="600" :fill="chart.targetLabel.color">{{ chart.targetLabel.text }}</text>
        <line v-for="(v, i) in chart.vlines" :key="'v' + i" :x1="v.x" :y1="v.y1" :x2="v.x" :y2="v.y2" :stroke="v.color" stroke-width="1" :stroke-dasharray="v.dash" opacity=".8" />
        <path :d="chart.areaD" fill="rgba(56,189,248,.08)" />
        <path :d="chart.lineD" fill="none" stroke="#38bdf8" stroke-width="2" stroke-linejoin="round" stroke-linecap="round" />
        <circle :cx="chart.ax" :cy="chart.ay" r="4" fill="#a78bfa" stroke="#0d1119" stroke-width="1.5" />
        <text v-for="(t, i) in chart.xTicks" :key="'x' + i" :x="t.x" :y="chart.H - 6" text-anchor="middle" font-size="10" fill="#6a7488">{{ t.label }}</text>
        <g v-for="(f, i) in chart.flags" :key="'f' + i">
          <rect :x="f.rectX" :y="f.rectY" :width="f.w" :height="f.h" rx="4" fill="#0d1119" stroke="rgba(148,163,184,.25)" stroke-width="1" />
          <text :x="f.tx" :y="f.ty" text-anchor="middle" font-size="11" font-weight="600" :fill="f.color">{{ f.text }}</text>
        </g>
      </svg>
      <div class="az-chart-cap">{{ chart.caption }}</div>
    </template>
  </div>`,
};
