// FinRAG — graph.js | 预判传导图谱：新闻事件 → 关键信号 → 四维影响 → 科创50 结论 (Vue)
//
// 只画台账里真实存在的结构化字段：信号与四维之间没有关联数据，
// 所以两层并列汇聚到指数，不按关键词硬造边；旧条目缺 key_signals / impact 时
// 诚实降级为「事件 → 指数」两层。传导路径（star50_impact.transmission）是散文，
// 本期只进详情侧栏，不拆成边。
//
// 布局：y 轴按层固定四档，x 轴力导向（重心牵引 + 同层斥力），初始位置与迭代顺序
// 完全确定（零随机数），同一条研判每次打开图都一样。
import { apiGet } from './api.js';
import { store, toast } from './store.js';
import { star50Magnitude } from './render.js';

const { ref, reactive, computed, watch, onActivated } = Vue;

const W = 1000;                 // 画布逻辑宽（viewBox 基准）
const H = 560;                  // 画布逻辑高
const GAP = 150;                // 同层初始间距
const ITER = 160;               // 力导向迭代次数（固定 → 结果可复现）
const X_MIN = 70, X_MAX = W - 70;
const LAYERS = [
  { id: 'event', label: '新闻事件', y: 76 },
  { id: 'signal', label: '关键信号', y: 218 },
  { id: 'impact', label: '影响维度', y: 360 },
  { id: 'index', label: '科创50', y: 500 },
];
const LAYER_Y = Object.fromEntries(LAYERS.map((l) => [l.id, l.y]));
const IMPACT_DIMS = [
  { key: 'industry', label: '行业' }, { key: 'company', label: '公司' },
  { key: 'tech', label: '技术' }, { key: 'market', label: '市场' },
];
const POS = new Set(['positive', 'bullish']);
const NEG = new Set(['negative', 'bearish']);

const signOf = (v) => (POS.has(v) ? 1 : NEG.has(v) ? -1 : 0);
const toneOf = (sign) => (sign > 0 ? 'pos' : sign < 0 ? 'neg' : 'neu');
const signText = (s) => (s > 0 ? '正向' : s < 0 ? '负向' : '中性');
const clip = (s, n) => {
  const t = String(s === null || s === undefined ? '' : s).replace(/\s+/g, ' ').trim();
  return t.length > n ? t.slice(0, n) + '…' : t;
};
const num = (v) => { const n = Number(v); return Number.isFinite(n) ? n : null; };
// 标签在 SVG 里没有自动换行/裁剪，宽度按字粗估（中日韩 12，其余 6.5）用于同层防重叠
const labelWidth = (s) => {
  let w = 0;
  for (const ch of String(s || '')) w += ch.charCodeAt(0) > 255 ? 12 : 6.5;
  return w;
};

// ── 台账条目 → 图（节点 / 边 / 降级说明）──
function buildGraph(entry) {
  const nodes = [];
  const edges = [];
  const notes = [];
  const mat = entry.materiality || {};
  const imp = entry.star50_impact && typeof entry.star50_impact === 'object' ? entry.star50_impact : {};
  const probs = entry.probabilities || {};
  const indexSign = signOf(imp.direction || entry.verdict);

  // L0 事件
  nodes.push({
    id: 'event', layer: 'event', kind: '新闻事件', sign: 0, r: 26,
    label: clip(entry.topic || entry.news_excerpt || '新闻事件', 12),
    title: entry.topic || clip(entry.news_excerpt, 60) || '新闻事件',
    rows: [
      { k: '事件类型', v: mat.event_label || mat.event_type || '—' },
      { k: '重大性', v: mat.score === undefined || mat.score === null ? '—' : `${mat.score} / ${mat.threshold || '—'} 分` },
      { k: '建档时间', v: (entry.created_at || '').slice(0, 16) || '—' },
      { k: '判定', v: [entry.verdict === 'bullish' ? '利好' : entry.verdict === 'bearish' ? '利空' : entry.verdict === 'neutral' ? '中性' : (entry.verdict || '—'), entry.verdict_grade ? `（${entry.verdict_grade}）` : ''].join('') },
    ],
    text: entry.news_excerpt ? `原文摘要：${entry.news_excerpt}` : '',
  });

  // L1 信号（降级解析可能给字符串数组，两种形状都接）
  const rawSignals = Array.isArray(entry.key_signals) ? entry.key_signals : [];
  const signals = rawSignals.map((s, i) => {
    const o = (s && typeof s === 'object') ? s : { signal: String(s || '') };
    const sev = num(o.severity);
    const sevN = sev === null ? 0 : Math.max(1, Math.min(5, Math.round(sev)));
    const sign = signOf(o.type);
    return {
      id: `sig-${i}`, layer: 'signal', kind: '关键信号', sign,
      r: sevN ? 10 + sevN * 3 : 16,
      w: sevN ? 1 + sevN * 0.5 : 2,
      label: clip(o.signal || `信号 ${i + 1}`, 12),
      title: o.signal || `信号 ${i + 1}`,
      rows: [
        { k: '方向', v: signText(sign) },
        { k: '严重度', v: sevN ? `${sevN} / 5` : '未给' },
      ],
      text: o.evidence ? `原文依据：“${o.evidence}”` : '（该条信号未附原文依据）',
    };
  });
  for (const s of signals) {
    nodes.push(s);
    edges.push({ id: `e-${s.id}`, from: 'event', to: s.id, sign: s.sign, w: s.w });
  }

  // L2 四维影响
  const rawImpact = entry.impact && typeof entry.impact === 'object' ? entry.impact : {};
  const dims = IMPACT_DIMS.filter((d) => rawImpact[d.key]).map((d) => {
    const o = rawImpact[d.key] || {};
    const sign = signOf(o.direction);
    return {
      id: `dim-${d.key}`, layer: 'impact', kind: '影响维度', sign, r: 18, w: 2,
      label: d.label,
      title: `${d.label}影响`,
      rows: [
        { k: '方向', v: signText(sign) },
        { k: '摘要', v: o.summary || '—' },
      ],
      text: '',
    };
  });
  for (const d of dims) {
    nodes.push(d);
    edges.push({ id: `e-${d.id}`, from: 'event', to: d.id, sign: d.sign, w: d.w });
  }

  // L3 指数结论
  const mag = star50Magnitude(imp);
  const horizon = imp.horizon_days ? `${imp.horizon_days} ${imp.horizon_type === 'calendar' ? '自然日' : '交易日'}累计` : '';
  nodes.push({
    id: 'index', layer: 'index', kind: '指数结论', sign: indexSign, r: 26,
    label: clip(imp.index_name || '科创50', 12),
    title: imp.index_name || '科创50',
    rows: [
      { k: '方向', v: signText(indexSign) },
      { k: '预期幅度', v: mag ? mag.text : '未给幅度区间' },
      { k: '结算窗', v: horizon || (entry.terminal_due_at ? `到期 ${entry.terminal_due_at}` : '—') },
      { k: '终局到期', v: entry.terminal_due_at || entry.ferment_due_at || '—' },
      { k: '命中概率', v: probs.p_hit === undefined || probs.p_hit === null ? '—' : `${Math.round(num(probs.p_hit) * 100)}%` },
      { k: '大波动概率', v: probs.p_big_move === undefined || probs.p_big_move === null ? '—' : `${Math.round(num(probs.p_big_move) * 100)}%` },
    ],
    text: imp.transmission ? `传导路径（散文，未拆成边）：${imp.transmission}` : '',
  });
  for (const s of signals) edges.push({ id: `e-${s.id}-index`, from: s.id, to: 'index', sign: s.sign, w: s.w });
  for (const d of dims) edges.push({ id: `e-${d.id}-index`, from: d.id, to: 'index', sign: d.sign, w: d.w });

  // 矛盾边：结论有方向、且上游节点方向与结论相反 —— 标出来，不隐藏不修饰
  for (const e of edges) {
    e.conflict = e.to === 'index' && indexSign !== 0 && e.sign !== 0 && e.sign === -indexSign;
  }

  if (!signals.length && !dims.length) {
    notes.push('该条研判未存结构化信号与影响维度（旧条目或降级解析），图上只画「事件 → 指数」两层，不补造节点。');
  } else if (!signals.length) {
    notes.push('该条研判未存关键信号，只画「事件 → 影响维度 → 指数」。');
  } else if (!dims.length) {
    notes.push('该条研判未存四维影响，只画「事件 → 关键信号 → 指数」。');
  }
  if (!edges.some((e) => e.to === 'index')) {
    edges.push({ id: 'e-event-index', from: 'event', to: 'index', sign: indexSign, w: 2, conflict: false });
  }
  return { nodes, edges, notes, indexSign };
}

// ── 布局：y 固定分层，x 力导向（零随机 → 可复现）──
function layout(nodes, edges) {
  const layers = {};
  for (const n of nodes) (layers[n.layer] = layers[n.layer] || []).push(n);
  for (const l of LAYERS) {
    const list = layers[l.id] || [];
    list.forEach((nd, i) => {
      nd.x = W / 2 + (i - (list.length - 1) / 2) * GAP;   // 初始等距铺开，顺序即数据顺序
      nd.y = l.y;
    });
  }
  const byId = {};
  for (const n of nodes) { byId[n.id] = n; n.wl = labelWidth(n.label); }
  const adj = {};
  for (const e of edges) {
    (adj[e.from] = adj[e.from] || []).push(e.to);
    (adj[e.to] = adj[e.to] || []).push(e.from);
  }
  for (let it = 0; it < ITER; it++) {
    // 重心牵引：往邻居平均 x 靠
    for (const n of nodes) {
      const nbrs = adj[n.id] || [];
      if (!nbrs.length) continue;
      let sum = 0;
      for (const id of nbrs) sum += byId[id].x;
      n.x += (sum / nbrs.length - n.x) * 0.2;
    }
    for (const n of nodes) n.x = Math.max(X_MIN, Math.min(X_MAX, n.x));
    // 同层斥力：圆心距不足最小间距就对称推开（同时保证标签不互压）。
    // 一趟只解一对约束会互相破坏，多走几趟直到不再有节点被推（上限 12，仍是确定性的）。
    for (let pass = 0; pass < 12; pass++) {
      let moved = false;
      for (const l of LAYERS) {
        const list = layers[l.id] || [];
        for (let i = 0; i < list.length; i++) {
          for (let j = i + 1; j < list.length; j++) {
            const a = list[i], b = list[j];
            const min = Math.max(a.r + b.r + 40, (a.wl + b.wl) / 2 + 18);
            const dx = b.x - a.x;
            if (Math.abs(dx) < min - 0.01) {
              const push = (min - Math.abs(dx)) / 2;
              const dir = dx === 0 ? 1 : Math.sign(dx);
              a.x -= dir * push;
              b.x += dir * push;
              moved = true;
            }
          }
        }
      }
      if (!moved) break;
    }
  }
}

export const GraphPanel = {
  setup() {
    const entries = ref([]);
    const selectedId = ref('');
    const loading = ref(false);
    const error = ref('');
    const nodes = ref([]);
    const edges = ref([]);
    const notes = ref([]);
    const indexSign = ref(0);
    const hoverId = ref('');
    const pinnedId = ref('');
    const svgEl = ref(null);
    const vb = reactive({ x: 0, y: 0, w: W, h: H });

    const current = computed(() => entries.value.find((e) => e.id === selectedId.value) || null);
    const viewBox = computed(() => `${vb.x} ${vb.y} ${vb.w} ${vb.h}`);
    const activeNode = computed(() => {
      const id = hoverId.value || pinnedId.value;
      return id ? (nodes.value.find((n) => n.id === id) || null) : null;
    });
    const layerGuides = computed(() => LAYERS.map((l) => ({
      id: l.id, label: l.label, y: l.y,
      empty: !nodes.value.some((n) => n.layer === l.id),
    })));
    const drawnEdges = computed(() => {
      const byId = {};
      for (const n of nodes.value) byId[n.id] = n;
      return edges.value.map((e) => {
        const s = byId[e.from], t = byId[e.to];
        if (!s || !t) return null;
        const dx = t.x - s.x, dy = t.y - s.y;
        const len = Math.hypot(dx, dy) || 1;
        const ux = dx / len, uy = dy / len;
        return {
          id: e.id, conflict: !!e.conflict, tone: toneOf(e.sign), w: e.w,
          x1: s.x + ux * s.r, y1: s.y + uy * s.r,
          x2: t.x - ux * (t.r + 3), y2: t.y - uy * (t.r + 3),
          mx: (s.x + t.x) / 2, my: (s.y + t.y) / 2,
        };
      }).filter(Boolean);
    });

    // ── 数学锚点：只做可核对的计数，不做精度模型 ──
    const math = computed(() => {
      const sigs = nodes.value.filter((n) => n.layer === 'signal');
      const dims = nodes.value.filter((n) => n.layer === 'impact');
      const idx = indexSign.value;
      const pos = sigs.filter((n) => n.sign > 0).length;
      const neg = sigs.filter((n) => n.sign < 0).length;
      const neu = sigs.filter((n) => n.sign === 0).length;
      const same = idx === 0 ? 0 : dims.filter((n) => n.sign === idx).length;
      const opp = idx === 0 ? 0 : dims.filter((n) => n.sign === -idx).length;
      const conflicts = edges.value.filter((e) => e.conflict).length;
      return { pos, neg, neu, sigTotal: sigs.length, dimTotal: dims.length, same, opp, conflicts, idx };
    });
    const indexNote = computed(() => {
      const m = math.value;
      const parts = [];
      if (m.sigTotal) parts.push(`信号 +${m.pos} −${m.neg}${m.neu ? ` · 中${m.neu}` : ''}`);
      if (m.dimTotal) parts.push(m.idx === 0 ? `四维 ${m.dimTotal} 个` : `四维同号 ${m.same}/${m.dimTotal}`);
      if (m.conflicts) parts.push(`矛盾 ${m.conflicts}`);
      return parts.join(' · ');
    });

    function rebuild() {
      hoverId.value = '';
      pinnedId.value = '';
      const e = current.value;
      if (!e) { nodes.value = []; edges.value = []; notes.value = []; indexSign.value = 0; return; }
      const g = buildGraph(e);
      layout(g.nodes, g.edges);
      nodes.value = g.nodes;
      edges.value = g.edges;
      notes.value = g.notes;
      indexSign.value = g.indexSign;
      resetView();
    }

    function select(id) { selectedId.value = id; rebuild(); }

    async function load() {
      loading.value = true;
      error.value = '';
      try {
        const d = await apiGet('/api/verdicts?status=all&limit=100');
        entries.value = d.entries || [];
        if (!entries.value.some((e) => e.id === selectedId.value)) {
          selectedId.value = (entries.value[0] || {}).id || '';   // 默认最新一条
        }
        rebuild();
      } catch (e) {
        error.value = e.message;
        toast('读取研判台账失败: ' + e.message, 'error');
      }
      loading.value = false;
    }

    const optionLabel = (e) => `${(e.created_at || '').slice(0, 16)} · ${clip(e.topic || e.news_excerpt || e.id, 26)}`;

    // ── 视图：滚轮缩放 / 拖空白平移 / 拖节点移动 / 点节点固定 ──
    let drag = null;
    const pxScale = () => {
      const el = svgEl.value;
      if (!el) return 1;
      const r = el.getBoundingClientRect();
      return r.width ? vb.w / r.width : 1;
    };
    function onWheel(ev) {
      const el = svgEl.value;
      if (!el) return;
      const r = el.getBoundingClientRect();
      const k = ev.deltaY > 0 ? 1.15 : 1 / 1.15;
      const nw = Math.max(W * 0.4, Math.min(W * 2.2, vb.w * k));
      const nh = nw * (H / W);
      const px = (ev.clientX - r.left) / (r.width || 1);
      const py = (ev.clientY - r.top) / (r.height || 1);
      vb.x += (vb.w - nw) * px;
      vb.y += (vb.h - nh) * py;
      vb.w = nw;
      vb.h = nh;
    }
    function onPanStart(ev) {
      drag = { mode: 'pan', sx: ev.clientX, sy: ev.clientY, vx: vb.x, vy: vb.y };
    }
    function onNodeDown(ev, node) {
      drag = { mode: 'node', node, sx: ev.clientX, sy: ev.clientY, ox: node.x, oy: node.y, moved: false };
    }
    function onMove(ev) {
      if (!drag) return;
      const k = pxScale();
      const dx = (ev.clientX - drag.sx) * k, dy = (ev.clientY - drag.sy) * k;
      if (drag.mode === 'pan') {
        vb.x = drag.vx - dx;
        vb.y = drag.vy - dy;
        return;
      }
      if (Math.abs(dx) + Math.abs(dy) > 3) drag.moved = true;
      if (drag.moved) { drag.node.x = drag.ox + dx; drag.node.y = drag.oy + dy; }
    }
    function onEnd() {
      if (drag && drag.mode === 'node' && !drag.moved) {
        pinnedId.value = pinnedId.value === drag.node.id ? '' : drag.node.id;   // 点一下固定，再点取消
      }
      drag = null;
    }
    function resetView() { vb.x = 0; vb.y = 0; vb.w = W; vb.h = H; }

    watch(() => store.verdictReload, load);
    onActivated(load);

    return {
      W, H, entries, selectedId, loading, error, nodes, edges, notes, hoverId, pinnedId, svgEl,
      current, viewBox, activeNode, layerGuides, drawnEdges, math, indexNote,
      load, select, rebuild, optionLabel, resetView,
      onWheel, onPanStart, onNodeDown, onMove, onEnd, toneOf, signText,
    };
  },
  template: `
  <div class="panel active">
    <div class="panel-header">
      <h2>图谱 <button class="btn btn-secondary btn-xs" style="margin-left:8px" @click="load">刷新</button></h2>
      <p>把单条研判的传导结构画出来：新闻事件 → 关键信号 → 四维影响 → 科创50 结论。节点与边只来自台账里的真实字段；信号与四维之间没有关联数据时并列汇聚，不按关键词硬造边。</p>
    </div>

    <loading-box :show="loading" text="正在读取研判台账..."></loading-box>
    <div v-if="error" class="gp-error">读取研判台账失败：{{ error }}</div>

    <template v-if="entries.length">
      <div class="gp-toolbar">
        <select class="input gp-select" :value="selectedId" @change="select($event.target.value)">
          <option v-for="e in entries" :key="e.id" :value="e.id">{{ optionLabel(e) }}</option>
        </select>
        <button class="btn btn-secondary btn-xs" @click="rebuild">重置布局</button>
        <button class="btn btn-secondary btn-xs" @click="resetView">重置视图</button>
        <span class="gp-hint">滚轮缩放 · 拖空白平移 · 拖节点移动 · 点节点固定详情</span>
      </div>

      <div v-for="(n, i) in notes" :key="i" class="gp-note">{{ n }}</div>

      <div class="gp-body">
        <div class="gp-canvas">
          <svg ref="svgEl" class="gp-svg" :viewBox="viewBox" preserveAspectRatio="xMidYMid meet"
               @wheel.prevent="onWheel" @mousedown="onPanStart" @mousemove="onMove"
               @mouseup="onEnd" @mouseleave="onEnd">
            <g v-for="ly in layerGuides" :key="ly.id">
              <line class="gp-layer-line" x1="0" :y1="ly.y" :x2="W" :y2="ly.y"></line>
              <text class="gp-layer-text" :class="{ empty: ly.empty }" x="14" :y="ly.y - 10">{{ ly.label }}{{ ly.empty ? ' · 未存' : '' }}</text>
            </g>

            <g v-for="e in drawnEdges" :key="e.id">
              <line class="gp-edge" :class="['tone-' + e.tone, { conflict: e.conflict }]"
                    :x1="e.x1" :y1="e.y1" :x2="e.x2" :y2="e.y2" :stroke-width="e.w"></line>
              <text v-if="e.conflict" class="gp-edge-tag" :x="e.mx" :y="e.my">矛盾</text>
            </g>

            <g v-for="n in nodes" :key="n.id" class="gp-node" :class="['tone-' + toneOf(n.sign), { active: activeNode && activeNode.id === n.id }]"
               @mousedown.stop="onNodeDown($event, n)" @mouseenter="hoverId = n.id" @mouseleave="hoverId = ''">
              <circle class="gp-node-circle" :cx="n.x" :cy="n.y" :r="n.r"></circle>
              <text class="gp-node-label" :x="n.x" :y="n.y + n.r + 16" text-anchor="middle">{{ n.label }}</text>
              <text v-if="n.id === 'index' && indexNote" class="gp-node-note" :x="n.x" :y="n.y + n.r + 32" text-anchor="middle">{{ indexNote }}</text>
            </g>
          </svg>
        </div>

        <div class="gp-side">
          <div class="gp-side-title">{{ activeNode ? activeNode.kind : '节点详情' }}</div>
          <template v-if="activeNode">
            <div class="gp-side-head">{{ activeNode.title }}</div>
            <div v-for="(r, i) in activeNode.rows" :key="i" class="gp-side-row">
              <span class="gp-side-k">{{ r.k }}</span>
              <span class="gp-side-v">{{ r.v }}</span>
            </div>
            <div v-if="activeNode.text" class="gp-side-text">{{ activeNode.text }}</div>
            <div v-if="pinnedId === activeNode.id" class="gp-side-pin">已固定 · 再点一次该节点取消</div>
          </template>
          <div v-else class="gp-side-empty">把鼠标移到节点上看详情，点一下固定。</div>
        </div>
      </div>

      <div class="gp-legend">
        <span class="gp-legend-item"><span class="gp-dot tone-pos"></span>正向</span>
        <span class="gp-legend-item"><span class="gp-dot tone-neg"></span>负向</span>
        <span class="gp-legend-item"><span class="gp-dot tone-neu"></span>中性</span>
        <span class="gp-legend-sep"></span>
        <span class="gp-legend-item">信号圆越大 = 严重度越高</span>
        <span class="gp-legend-item">边越粗 = 强度越高</span>
        <span class="gp-legend-item"><span class="gp-dash"></span>与结论方向矛盾</span>
        <span class="gp-legend-item">事件本身无方向，事件出边按对端信号 / 维度着色</span>
      </div>

      <div class="gp-math">
        <div class="gp-math-title">符号一致性（只计数，不做精度模型）</div>
        <div class="gp-math-row">
          <span>信号：正向 <strong>{{ math.pos }}</strong> · 负向 <strong>{{ math.neg }}</strong> · 中性 <strong>{{ math.neu }}</strong></span>
          <span v-if="math.dimTotal">四维：与结论同号 <strong>{{ math.same }}</strong> / {{ math.dimTotal }}<template v-if="math.idx !== 0"> · 反向 <strong>{{ math.opp }}</strong></template></span>
          <span v-else>四维：未存</span>
          <span>矛盾边：<strong>{{ math.conflicts }}</strong> 条</span>
        </div>
        <div class="gp-math-note">{{ math.idx === 0 ? '结论为中性，不判矛盾。' : '矛盾边照实标出，不隐藏也不修饰——它正是下次校准的入口。' }}</div>
      </div>
    </template>

    <empty-state v-else-if="!loading && !error" icon="🕸️" text="研判台账还没有记录"
                 hint="先到「深度分析」做一次新闻解读，达标后自动建档，这里就能画图"></empty-state>
  </div>`,
};
