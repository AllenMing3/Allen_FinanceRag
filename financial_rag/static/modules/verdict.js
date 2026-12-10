// FinRAG — verdict.js | 研判复盘台账：双阶段观察（短期反应窗+发酵窗）· 行情参考 · 人工裁决 · 事件链 (Vue)
// 行情涨跌只作证据，判对/判错由人裁决；「无法判定/未发酵/被覆盖」不进命中率分母。
import { api, apiGet, apiDelete } from './api.js';
import { store, toast, openChat } from './store.js';

const { ref, reactive, computed, watch, onActivated } = Vue;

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

    // ── 链组视图：chain/chain_links 连通分量成组，一眼看出一条故事线 ──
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
        .map((list) => ({ key: list[0].id, list }))
        .sort((a, b) => (b.list[0].created_at || '').localeCompare(a.list[0].created_at || ''));
    });

    // ── 串链引导：≥2 条且存在未串链条目时，顶部用大白话告诉用户怎么把同一件事的新闻串起来 ──
    const unlinkedCount = computed(() => entries.value.filter(e =>
      !e.chain && !(e.chain_links && e.chain_links.length)).length);
    const showChainHint = computed(() => entries.value.length >= 2 && unlinkedCount.value > 0);

    // ── 手动关联/解除事件链 ──
    const entryLabel = (e) => `${(e.created_at || '').slice(0, 10)} ${e.topic || e.id}`;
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

    return {
      status, entries, groups, summary, loading, error, forms, detailOpen, reReview, busy, fetching, linkForm,
      load, filter, fetchPriceRef, review, saveWindow, reviewMeta, chainMeta, jumpTo, hitRate, rateSub,
      entryLabel, linkCandidates, openLink, submitLink, unlink,
      isIndexRef, winComplete, fmtPct, unlinkedCount, showChainHint,
      calib, mag, hasMag, hasCalib, fmt2, pct, brierHint, biasText,
      FILTERS, STATUS_MAP, MARKET_MAP, CHAIN_MAP, openChat,
    };
  },
  template: `
  <div class="panel active">
    <div class="panel-header">
      <h2>研判复盘 <button class="btn btn-secondary btn-xs" style="margin-left:8px" @click="load">刷新</button></h2>
      <p>重大新闻研判留了短期反应窗与发酵窗（非重大不建档）· 到期拉科创50指数涨跌作客观参考 · 判对/判错由你裁决</p>
    </div>

    <div class="vd-note">⚖️ 指数涨跌 ≠ 判断对错：利好出尽也会跌，短期没反应也可能是未发酵或被降温。行情只作证据，最终裁决权在你；「无法判定/未发酵/被覆盖」不计入命中率分母。</div>

    <div v-if="showChainHint" class="vd-note vd-note-chain">💡 <b>同一件事的新闻可以串起来看</b>：还有 {{ unlinkedCount }} 条研判没串进事件链。如果两条新闻是同一件事的进展（比如先出政策、后出细则，或先报订单、后报取消），在<b>较新那条</b>卡片上点「🔗 关联前情」，选较早那条，两条就会成组显示。分析时系统也会自动尝试串链，没串上的才需要你手动补。</div>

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

    <!-- 预测质量对账：把「当时给的概率/幅度区间」与「实际结果」摆在一起（样本不足时诚实说没有） -->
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

    <div class="vd-filters">
      <button v-for="f in FILTERS" :key="f.status" class="vd-filter" :class="{ active: status === f.status }" @click="filter(f.status)">{{ f.label }}</button>
    </div>

    <loading-box :show="loading" text="正在读取研判台账..."></loading-box>
    <div v-if="error" class="vd-price-na">❌ 读取台账失败：{{ error }}</div>

    <empty-state v-if="!loading && !entries.length && !error" icon="🎯"
      :text="status === 'all' ? '台账还没有研判记录' : '该状态下没有记录'"
      hint="在「深度分析」解读一条重大新闻，结论会自动建档并给出验证窗口（非重大不建档）"></empty-state>

    <template v-for="g in groups" :key="g.key">
    <div class="vd-group" :class="{ 'vd-group-multi': g.list.length > 1 }">
      <div v-if="g.list.length > 1" class="vd-group-head">🔗 事件链组 · {{ g.list.length }} 条相关研判（同一条故事线，增强/削弱/覆盖关系见各卡）</div>
    <div v-for="e in g.list" :key="e.id" :id="'vd-' + e.id" class="vd-card" :class="{ 'vd-card-due': e.status === 'due', 'vd-card-reviewed': !!e.review }">
      <div class="vd-head">
        <verdict-badge :value="e.verdict"></verdict-badge>
        <confidence-badge :value="e.confidence"></confidence-badge>
        <star50-chip :imp="e.star50_impact"></star50-chip>
        <span class="vd-title">{{ e.topic || '新闻研判' }}</span>
        <span class="vd-status" :class="'vd-status-' + e.status">{{ STATUS_MAP[e.status] || e.status }}</span>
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

      <!-- 事件链：前情关联与后续事件（增强/削弱/覆盖/独立）+ 手动关联兜底 -->
      <div v-if="e.chain || (e.chain_links && e.chain_links.length)" class="vd-chain">
        <div v-if="e.chain" class="vd-chain-row">🔗 前情：
          <span class="vd-chain-tag" :style="{ color: chainMeta(e.chain.relation)[1], borderColor: chainMeta(e.chain.relation)[1] }">{{ chainMeta(e.chain.relation)[0] }}</span>
          <button class="vd-link" @click="jumpTo(e.chain.related_verdict_id)">{{ e.chain.related_verdict_id }}</button>
          <span v-if="e.chain.reason" class="vd-chip-sub">{{ e.chain.reason }}</span>
          <button class="vd-toggle" title="解除本条与前情的关联（不影响裁决与命中率）" :disabled="busy[e.id]" @click="unlink(e.id)">解除关联</button>
          <div v-if="e.chain.combined_view" class="vd-chain-combined">合成看法：{{ e.chain.combined_view }}</div>
        </div>
        <div v-for="l in (e.chain_links || [])" :key="l.id" class="vd-chain-row">后续事件：
          <span class="vd-chain-tag" :style="{ color: chainMeta(l.relation)[1], borderColor: chainMeta(l.relation)[1] }">{{ chainMeta(l.relation)[0] }}</span>
          <button class="vd-link" @click="jumpTo(l.id)">{{ l.id }}</button>
          <span class="vd-chip-sub">{{ (l.created_at || '').slice(0, 10) }}</span>
          <span v-if="l.relation === 'override'" class="vd-chip-sub" style="color:var(--warn)">前事件影响可能被取代，可裁决「被覆盖」</span>
        </div>
      </div>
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
        <button v-else-if="!e.chain" class="vd-chain-cta" title="两条新闻讲同一件事的进展？串成一条故事线，成组查看" @click="openLink(e.id)">🔗 关联前情<span class="vd-chain-cta-sub">这条是上面某条新闻的后续？串起来</span></button>
      </div>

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

      <!-- 原文与会话 -->
      <button class="vd-toggle" style="margin-top:8px" @click="detailOpen[e.id] = !detailOpen[e.id]">{{ detailOpen[e.id] ? '▾ 收起原文与会话' : '▸ 查看新闻原文与会话' }}</button>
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
  </div>`,
};