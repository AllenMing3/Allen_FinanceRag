// FinRAG — render.js | badge components (Vue)
//
// 纯展示助手：颜色/文案映射 + 小型徽章组件。模板插值天然转义，不再需要 escHtml。

const { computed } = Vue;

// ── 颜色/文案映射 ──

// 徽章类映射用真实 hex（模板里要拼 alpha 后缀，var() 无法参与拼接）
export const VERDICT_MAP = {
  bullish: ['利好', '#6bcb77'],
  bearish: ['利空', '#ff6b6b'],
  neutral: ['中性', '#8b8fa3'],
  unknown: ['分析失败', '#f59e0b'],
};

// 强度分层（verdict_grade）：方向×强度组合渲染，如"重大利好"；无 grade 回退三值
export const GRADE_MAP = { major: '重大', moderate: '温和', minor: '轻微' };

export const CONFIDENCE_MAP = {
  high: ['高置信', '#6bcb77'], medium: ['中置信', '#f59e0b'], low: ['低置信', '#ff6b6b'],
};

export const DIR_MAP = {
  bullish: ['↑', 'var(--ok)'], bearish: ['↓', 'var(--danger)'], neutral: ['→', 'var(--text2)'],
  positive: ['↑', 'var(--ok)'], negative: ['↓', 'var(--danger)'],
  improving: ['↑', 'var(--ok)'], deteriorating: ['↓', 'var(--danger)'],
  stable: ['→', 'var(--text2)'], mixed: ['↔', '#f59e0b'],
};

// ── 科创50 温度（指数预期幅度区间，只对重大新闻给）──

/**
 * 幅度区间 → 展示口径。中性给对称区间（不写成「波动 0.2%~0.2%」的假精确）。
 * 无合法区间返回 null（调用方据此降级，不编数字）。
 */
export function star50Magnitude(imp) {
  if (!imp || !Array.isArray(imp.magnitude_pct) || imp.magnitude_pct.length !== 2) return null;
  const lo = Number(imp.magnitude_pct[0]), hi = Number(imp.magnitude_pct[1]);
  if (!isFinite(lo) || !isFinite(hi)) return null;
  const dir = imp.direction;
  const color = dir === 'bullish' ? 'var(--ok)' : dir === 'bearish' ? 'var(--danger)' : 'var(--text2)';
  const move = dir === 'bullish' ? '涨' : dir === 'bearish' ? '跌' : '波动';
  let band;
  if (dir === 'neutral') {
    band = `${lo.toFixed(2)}% ~ ${hi.toFixed(2)}%`;
  } else {
    // 方向区间取绝对值表意「涨/跌多少」。后端存带符号升序，bearish 如 [-2.42, -1.0]：
    // 取绝对值后会变降序（跌 2.42% ~ 1.00%），必须按绝对值重排成 1.00% ~ 2.42%。
    const a = Math.abs(lo), b = Math.abs(hi);
    band = `${Math.min(a, b).toFixed(2)}% ~ ${Math.max(a, b).toFixed(2)}%`;
  }
  return { move, band, color, text: `预期${move} ${band}` };
}

// ── 幅度可归因分解（2026-12）：事件项 α + 市场项 g（建档时行情档位）──

const DECOMP_REGIME_LABELS = { up: '单边上涨', range: '常规震荡', down: '单边下跌', unknown: '未知' };

/**
 * 后端 star50_impact.decomposition → 展示口径（旧条目无分解返回 null，不补造）。
 */
export function star50Decomposition(imp) {
  const d = imp && imp.decomposition;
  if (!d || !Array.isArray(d.event_pct) || d.event_pct.length !== 2 || d.market_pct == null) return null;
  const e0 = Number(d.event_pct[0]), e1 = Number(d.event_pct[1]), g = Number(d.market_pct);
  if (![e0, e1, g].every(Number.isFinite)) return null;
  const signed = (v) => (v > 0 ? '+' : '') + v.toFixed(2);
  const chg = d.regime_change_pct == null ? NaN : Number(d.regime_change_pct);
  const tot = Array.isArray(d.total_pct) && d.total_pct.length === 2
    ? d.total_pct.map(Number) : null;
  // 方向保护封顶（2026-12）：g 与研判方向相反被封顶时 market_pct 是生效值，原值在 market_raw_pct；
  // 旧条目无 market_capped → 视为未封顶，行为不变。
  const raw = d.market_raw_pct == null ? NaN : Number(d.market_raw_pct);
  const capped = d.market_capped === true && Number.isFinite(raw);
  return {
    eventText: `${e0.toFixed(2)}% ~ ${e1.toFixed(2)}%`,
    marketPct: g,
    marketText: capped ? `${signed(raw)}%（方向保护封顶为 ${signed(g)}%）` : signed(g) + '%',
    regime: d.regime || 'unknown',
    regimeText: DECOMP_REGIME_LABELS[d.regime] || d.regime || '未知',
    changeText: Number.isFinite(chg) ? signed(chg) + '%' : '',
    totalText: tot && tot.every(Number.isFinite) ? `${tot[0].toFixed(2)}% ~ ${tot[1].toFixed(2)}%` : '',
    available: d.available !== false,
  };
}

// ── 幅度多次取样聚合（2026-12）：试三次、取中位数，过程公开 ──

/**
 * 后端 star50_impact.magnitude_sampling → 展示口径（有效样本 <2 或旧数据无此字段返回 null，不补造）。
 * 公开各次独立取样区间、中位数综合结果与分歧度。
 */
export function star50Sampling(imp) {
  const s = imp && imp.magnitude_sampling;
  if (!s || !Array.isArray(s.samples) || s.samples.length < 2) return null;
  const fmt = (r) => (Array.isArray(r) && r.length === 2 ? `${r[0]}% ~ ${r[1]}%` : '—');
  const spread = s.spread == null ? NaN : Number(s.spread);
  const median = Array.isArray(s.median) && s.median.length === 2 ? fmt(s.median) : '—';
  return {
    head: s.source === 'resampled_fill'
      ? `主样本非法，复核补位（${s.samples.length} 个有效样本）`
      : `${s.samples.length} 次独立取样`,
    samplesText: s.samples.map(fmt).join(' · '),
    medianText: median,
    spreadText: Number.isFinite(spread) ? spread.toFixed(2) : '—',
    high: !!s.high_disagreement,
  };
}

// ── 徽章组件（全局注册，模板里直接用）──

export const VerdictBadge = {
  props: { value: String, grade: { type: String, default: '' } },
  setup(props) {
    const meta = computed(() => {
      const base = VERDICT_MAP[props.value] || VERDICT_MAP.neutral;
      const g = GRADE_MAP[props.grade];
      const label = (g && props.value !== 'neutral' && props.value !== 'unknown') ? g + base[0] : base[0];
      // 强度越高底色/描边越饱和（hex 拼 alpha，major 深、minor 浅）
      const alpha = props.grade === 'major' ? ['2e', '77'] : props.grade === 'minor' ? ['0d', '33'] : ['18', '44'];
      return { label, hex: base[1], bg: alpha[0], border: alpha[1] };
    });
    return { meta };
  },
  template: `<span class="verdict-badge" :style="{ background: meta.hex+meta.bg, color: meta.hex, borderColor: meta.hex+meta.border }">{{ meta.label }}</span>`,
};

export const ConfidenceBadge = {
  props: { value: String },
  setup(props) {
    const meta = computed(() => CONFIDENCE_MAP[props.value] || null);
    return { meta };
  },
  template: `<span v-if="meta" class="confidence-badge" :style="{ background: meta[1]+'18', color: meta[1], borderColor: meta[1]+'44' }">{{ meta[0] }}</span>`,
};

export const DirectionArrow = {
  props: { dir: String },
  setup(props) {
    const meta = computed(() => DIR_MAP[props.dir] || ['→', 'var(--text2)']);
    return { meta };
  },
  template: `<span :style="{ color: meta[1], fontWeight: 700 }">{{ meta[0] }}</span>`,
};

export const SeverityBar = {
  props: { level: Number },
  setup(props) {
    const bars = computed(() => {
      const n = Math.min(5, Math.max(1, props.level || 1));
      return Array.from({ length: 5 }, (_, i) => ({
        color: i < n ? (n >= 4 ? 'var(--danger)' : n >= 3 ? '#f59e0b' : 'var(--ok)') : 'var(--border)',
      }));
    });
    return { bars };
  },
  template: `<span style="display:inline-flex;gap:2px"><span v-for="(b, i) in bars" :key="i" style="display:inline-block;width:3px;height:12px;border-radius:2px" :style="{ background: b.color }"></span></span>`,
};

// 台账/列表用的紧凑温度 chip（无幅度时不渲染）
export const Star50Chip = {
  props: { imp: Object },
  setup(props) {
    const mag = computed(() => star50Magnitude(props.imp));
    const name = computed(() => (props.imp && props.imp.index_name) || '科创50');
    const basis = computed(() => (props.imp && props.imp.magnitude_basis) || '');
    return { mag, name, basis };
  },
  template: `<span v-if="mag" class="confidence-badge" style="margin-left:0;background:var(--surface2)" :style="{ color: mag.color, borderColor: mag.color }" :title="basis">🌡 {{ name }} {{ mag.text }}</span>`,
};