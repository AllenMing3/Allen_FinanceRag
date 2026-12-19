// FinRAG — data_layer.js | 数据层面板（金融真相源 · 行情每日登记 · 基建与索引折叠）(Vue)
//
// 正文只留金融数据：行情 feed / 研判台账 / 拦截观察簿 / 新闻档案与元数据 / 领域词典，以及写它们的操作流。
// KB 真相源与派生索引、运行状态、输入区、一致性体检、元数据覆盖率、基建数据流与依赖
// 全部收进默认收起的「基建与索引」折叠（数据一条不丢，体检有问题在折叠头直接报）。
// 后端 /api/data-layer 仍返回全量，本面板只做展示分层；巡检仍严格只读。
import { api, apiGet } from './api.js';
import { toast } from './store.js';

const { ref, reactive, computed, onActivated } = Vue;

const LAYER_ICON = { source: '🔒', index: '⚙️', state: '📊', input: '📥' };

// 金融真相源（正文展示，按阅读顺序）：行情 → 研判 → 拦截 → 新闻 → 词典
const FINANCE_IDS = ['market_feed', 'verdict_ledger', 'intercept_ledger', 'news_archive', 'news_metadata', 'dictionaries'];
const FINANCE_UNITS = {
  market_feed: '行', verdict_ledger: '条研判', intercept_ledger: '条拦截', news_archive: '条新闻',
  news_metadata: '条标题', dictionaries: '个词典文件',
};

export const DataLayerPanel = {
  setup() {
    const m = ref(null);
    const loading = ref(false);
    const error = ref('');

    async function load() {
      loading.value = true;
      error.value = '';
      try {
        m.value = await apiGet('/api/data-layer');
      } catch (e) {
        error.value = e.message;
      }
      loading.value = false;
    }

    onActivated(load);

    // ── 展示分层：金融真相源上正文，其余（KB / 索引 / 状态 / 输入区）进折叠 ──
    const isFinance = (id) => FINANCE_IDS.includes(id);
    const financeStores = computed(() => {
      const by = {};
      for (const s of (m.value || {}).stores || []) by[s.id] = s;
      return FINANCE_IDS.map(id => by[id]).filter(Boolean);
    });
    const infraStoresByLayer = computed(() => {
      const out = {};
      for (const s of (m.value || {}).stores || []) {
        if (isFinance(s.id)) continue;
        (out[s.layer] = out[s.layer] || []).push(s);
      }
      return out;
    });
    const infraLayers = computed(() => ((m.value || {}).layers || [])
      .filter(ly => (infraStoresByLayer.value[ly.id] || []).length));
    const infraStoreCount = computed(() => Object.values(infraStoresByLayer.value)
      .reduce((n, list) => n + list.length, 0));
    // 数据流按「是否写金融库」分流，不硬编 flow id，后端新增流也不会漏归类
    const writesFinance = (f) => (f.writes_to || []).some(isFinance);
    const financeFlows = computed(() => ((m.value || {}).flows || []).filter(writesFinance));
    const infraFlows = computed(() => ((m.value || {}).flows || []).filter(f => !writesFinance(f)));
    // 上游依赖同理：指向金融库的那条留在正文，指向 KB/索引的进折叠
    const financeDeps = computed(() => ((m.value || {}).dependencies || []).filter(d => isFinance(d.to)));
    const infraDeps = computed(() => ((m.value || {}).dependencies || []).filter(d => !isFinance(d.to)));
    // 折叠头把体检异常直接报出来，不让问题藏在收起的区块里
    const infraDesc = computed(() => {
      const c = (m.value || {}).consistency || {};
      const warn = c.ok === false ? `🚨 体检 ${(c.issues || []).length} 个问题 · ` : '';
      return `${warn}${infraStoreCount.value} 个库 · 一致性体检 · 元数据覆盖率 · ${infraFlows.value.length} 条基建数据流与依赖`;
    });
    const unitOf = (id) => FINANCE_UNITS[id] || '条';
    const nameOf = computed(() => {
      const out = {};
      for (const s of (m.value || {}).stores || []) out[s.id] = s.name;
      return out;
    });
    const metaRows = computed(() => {
      const cov = (m.value || {}).metadata_coverage;
      if (!cov || !cov.total) return [];
      return Object.entries(cov.fields).map(([f, v]) => ({
        field: f, pct: v.pct, filled: v.filled,
        cls: v.pct >= 80 ? 'ok' : v.pct >= 50 ? 'warn' : 'bad',
      }));
    });
    const countChips = computed(() => Object.entries(((m.value || {}).consistency || {}).counts || {}));

    const liveCount = (live) => live.count === null || live.count === undefined ? '—' : live.count;

    // ── 行情每日登记：本页唯一写入口（其余仍只读巡检）；同一天重复登记 = 更新不新增 ──
    const feedForm = reactive({
      date: new Date().toISOString().slice(0, 10),
      close: '', open: '', high: '', low: '', volume: '', turnover: '',
    });
    const saving = ref(false);
    const syncing = ref(false);
    const marketFeed = computed(() => ((m.value || {}).stores || []).find(s => s.id === 'market_feed') || null);
    const numOrUndef = (v) => {
      const s = String(v === null || v === undefined ? '' : v).trim();
      if (!s) return undefined;
      const n = Number(s);
      return Number.isFinite(n) ? n : undefined;
    };
    async function submitFeed() {
      const date = (feedForm.date || '').trim();
      const close = numOrUndef(feedForm.close);
      if (!/^\d{4}-\d{2}-\d{2}$/.test(date)) { toast('日期须为 YYYY-MM-DD', 'error'); return; }
      if (close === undefined) { toast('科创50收盘必填（数值）', 'error'); return; }
      const row = { date, close };
      for (const k of ['open', 'high', 'low', 'volume']) {
        const v = numOrUndef(feedForm[k]);
        if (v !== undefined) row[k] = v;
      }
      const body = { index_rows: [row] };
      const amt = numOrUndef(feedForm.turnover);
      if (amt !== undefined) body.turnover_rows = [{ date, amount: amt }];
      saving.value = true;
      try {
        const d = await api('/api/market-feed', body);
        const i = d.index || {}, t = d.turnover || {};
        const parts = [`指数 +${i.added || 0} 改${i.updated || 0}`];
        if (d.turnover) parts.push(`成交额 +${t.added || 0} 改${t.updated || 0}`);
        const skipped = (i.skipped || 0) + (t.skipped || 0);
        if (skipped) parts.push(`跳过 ${skipped} 行（缺日期或数值）`);
        toast(`${date} 已登记：${parts.join(' · ')}`, 'success');
        feedForm.close = feedForm.open = feedForm.high = feedForm.low = feedForm.volume = feedForm.turnover = '';
        await load();
      } catch (e) {
        toast('登记失败: ' + e.message, 'error');
      }
      saving.value = false;
    }
    // 自动同步：后端从腾讯公开日线拉最近交易日（指数 + 两市成交额），只写已收盘交易日
    async function syncFeed() {
      syncing.value = true;
      try {
        const d = await api('/api/market-feed/sync', { days: 10 });
        const parts = Object.entries(d.index || {})
          .filter(([, r]) => !r.error)
          .map(([code, r]) => `${code} +${r.added || 0} 改${r.updated || 0}`);
        const t = d.turnover || {};
        if (t.latest) parts.push(`两市成交额 ${t.latest} ${t.latest_amount} 亿`);
        if (d.ok === false) {
          toast(`自动同步部分失败：${parts.join(' · ')}；${(d.errors || []).join('；')}`, 'error');
          await load();
        } else {
          toast(`已同步至 ${d.cutoff_date}：${parts.join(' · ') || '无变化'}`, 'success');
          await load();
        }
      } catch (e) {
        toast('自动同步失败: ' + e.message, 'error');
      }
      syncing.value = false;
    }

    return {
      m, loading, error, load, nameOf, metaRows, countChips, liveCount, LAYER_ICON,
      financeStores, infraStoresByLayer, infraLayers, infraDesc, financeFlows, infraFlows, unitOf,
      financeDeps, infraDeps,
      feedForm, saving, syncing, marketFeed, submitFeed, syncFeed,
    };
  },
  template: `
  <div class="panel active">
    <div class="panel-header">
      <h2>数据层 <button class="btn btn-secondary btn-xs" style="margin-left:8px" @click="load">刷新</button></h2>
      <p>行情 / 研判 / 拦截 / 新闻 / 词典五类金融真相源 · 行情每日登记是本页唯一写入口 · KB 与索引基建收在折叠里（巡检只读，不触发重建）</p>
    </div>
    <loading-box :show="loading" text="正在巡检数据层..."></loading-box>
    <div v-if="error" class="dl-health dl-health-bad">🚨 数据层加载失败: {{ error }} — 请确认服务已启动后点「刷新」</div>

    <div class="section-divider"><span class="sd-icon">📝</span><span class="sd-title">行情每日登记</span><span class="sd-desc">指数收盘 + 成交量 + 两市成交额 · 按日期 upsert 写进同一个 feed</span></div>
    <div class="dl-feed">
      <div class="dl-feed-form">
        <label class="dl-feed-field"><span>日期</span><input class="input" type="date" v-model="feedForm.date" /></label>
        <label class="dl-feed-field"><span>科创50收盘 *</span><input class="input" type="number" step="0.01" v-model="feedForm.close" placeholder="如 1381.00" /></label>
        <label class="dl-feed-field"><span>开盘</span><input class="input" type="number" step="0.01" v-model="feedForm.open" placeholder="缺省用收盘" /></label>
        <label class="dl-feed-field"><span>最高</span><input class="input" type="number" step="0.01" v-model="feedForm.high" placeholder="缺省用收盘" /></label>
        <label class="dl-feed-field"><span>最低</span><input class="input" type="number" step="0.01" v-model="feedForm.low" placeholder="缺省用收盘" /></label>
        <label class="dl-feed-field"><span>科创50成交量</span><input class="input" type="number" step="1" v-model="feedForm.volume" placeholder="可选，如 16921513" /></label>
        <label class="dl-feed-field"><span>两市成交额（亿）</span><input class="input" type="number" step="1" v-model="feedForm.turnover" placeholder="如 14200" /></label>
        <button class="btn btn-primary btn-xs" :disabled="saving" @click="submitFeed">{{ saving ? '⏳ 写入中...' : '登记这一天' }}</button>
        <button class="btn btn-secondary btn-xs" :disabled="syncing" @click="syncFeed" title="从腾讯公开日线拉最近交易日：feed 已登记的全部指数 OHLCV + 两市成交额">{{ syncing ? '⏳ 同步中...' : '⬇ 自动同步最新' }}</button>
      </div>
      <div class="dl-feed-note">
        收盘必填；开/高/低留空则用收盘补齐，不伪造。同一天重复登记是更新而非新增。成交额只有登记了真实值才注入研判的流动性背景，否则回落模拟数据且不注入数字。成交量只有登记了真实值才参与研判的自身量能背景与时间线量能副图（缺省 0 = 未登记，诚实缺席）。服务启动时与交易日收盘后（15:05 起）也会自动从腾讯公开日线同步（只写已收盘交易日，未变化不重写）；手填仍可用于兜底或修正。
        <template v-if="marketFeed"> 当前 feed：<strong>{{ liveCount(marketFeed.live) }}</strong> 行 · {{ marketFeed.live.mtime || '' }} · <code>{{ marketFeed.path }}</code></template>
      </div>
    </div>

    <template v-if="m">
      <div class="section-divider"><span class="sd-icon">💰</span><span class="sd-title">金融真相源</span><span class="sd-desc">不可再生 · 务必备份 · 行情 / 研判 / 拦截 / 新闻 / 词典</span></div>
      <div class="dl-store-grid">
        <div v-for="s in financeStores" :key="s.id" class="dl-store dl-store-fin" :class="{ 'dl-store-missing': !(s.live && s.live.exists) }">
          <div class="dl-store-head">
            <strong>{{ s.name }}</strong>
            <span class="tag" :class="s.regenerable ? 'tag-info' : 'tag-warn'">{{ s.regenerable ? '可再生' : '真相源' }}</span>
          </div>
          <div class="dl-store-live">
            <span v-if="!s.live || !s.live.exists" class="dl-missing">未创建</span>
            <template v-else><span class="dl-count">{{ liveCount(s.live) }}</span> {{ unitOf(s.id) }} · {{ s.live.size_kb }} KB · {{ s.live.mtime || '' }}<span v-if="s.live.error" class="dl-err" :title="s.live.error">读取失败</span></template>
          </div>
          <div class="dl-store-desc">{{ s.desc }}</div>
          <details class="dl-store-more">
            <summary>归属与写入路径</summary>
            <div class="dl-store-meta">
              <div>归属 <code>{{ s.owner }}</code></div>
              <div>写入 <code>{{ (s.writers || []).join(' / ') || '（代码只读不写）' }}</code></div>
              <div class="dl-path" :title="s.path">{{ s.path }}</div>
            </div>
          </details>
        </div>
      </div>

      <div class="section-divider"><span class="sd-icon">🔀</span><span class="sd-title">金融数据流</span><span class="sd-desc">每个操作落进哪几个金融库</span></div>
      <div v-for="(f, i) in financeFlows" :key="i" class="dl-flow">
        <div class="dl-flow-head">
          <strong>{{ f.name }}</strong>
          <span class="dl-flow-trigger">{{ f.trigger }}</span>
        </div>
        <div class="dl-flow-chain">
          <template v-for="(id, j) in f.writes_to" :key="id">
            <span v-if="j > 0" class="dl-flow-sep">·</span>
            <span class="tag tag-info dl-flow-tag">{{ nameOf[id] || id }}</span>
          </template>
        </div>
        <div class="dl-flow-note">{{ f.note || '' }}</div>
      </div>
      <template v-if="financeDeps.length">
        <div class="dl-dep-title">上游依赖（读，非写入）</div>
        <div v-for="(d, i) in financeDeps" :key="i" class="dl-dep">
          <span class="dl-dep-edge"><code>{{ nameOf[d.from] || d.from }}</code> → <code>{{ nameOf[d.to] || d.to }}</code></span>
          <span class="dl-dep-note">{{ d.note }}</span>
        </div>
      </template>

      <collapse-section title="基建与索引" icon="⚙️" :desc="infraDesc" collapsible default-collapsed>
        <div class="dl-infra">
          <div class="dl-sub-title">🩺 一致性体检 <span>真相源 vs 派生索引四方计数</span></div>
          <template v-if="m.consistency.ok">
            <div class="dl-health dl-health-ok">✅ 三存储一致性体检通过 — 真相源与派生索引计数对齐</div>
          </template>
          <template v-else>
            <div class="dl-health dl-health-bad">🚨 一致性体检发现 {{ m.consistency.issues.length }} 个问题</div>
            <ul class="dl-issues"><li v-for="(i, idx) in m.consistency.issues" :key="idx">{{ i }}</li></ul>
          </template>
          <div class="dl-chips"><span v-for="[id, n] in countChips" :key="id" class="dl-chip">{{ id }} <strong>{{ n === null || n === undefined ? '缺失' : n }}</strong></span></div>

          <div class="dl-sub-title">🏷️ 元数据覆盖率 <span>文档 meta 字段非空占比 · 以真相源 kb_docs 为准</span></div>
          <div v-if="!metaRows.length" class="dl-meta-empty">知识库为空，暂无元数据可统计</div>
          <template v-else>
            <div class="dl-meta-total">文档总数 <strong>{{ m.metadata_coverage.total }}</strong> — 各字段非空占比（入库时正则抽取，漏抽是静默的；偏低即词典/正则待补）</div>
            <div v-for="r in metaRows" :key="r.field" class="dl-meta-row">
              <span class="dl-meta-field">{{ r.field }}</span>
              <div class="dl-meta-bar"><div class="dl-meta-fill" :class="'dl-meta-' + r.cls" :style="{ width: r.pct + '%' }"></div></div>
              <span class="dl-meta-num">{{ r.filled }}/{{ m.metadata_coverage.total }} · {{ r.pct }}%</span>
            </div>
          </template>

          <div class="dl-sub-title">🗄️ 基建存储 <span>归属 · 路径 · 可再生 · 实时状态</span></div>
          <div v-for="ly in infraLayers" :key="ly.id" class="dl-layer">
            <div class="dl-layer-head">
              <span>{{ LAYER_ICON[ly.id] || '📁' }} {{ ly.name }}</span>
              <span class="dl-layer-desc">{{ ly.desc }}</span>
              <code class="dl-layer-dir">{{ ly.dir }}</code>
            </div>
            <div class="dl-store-grid">
              <div v-for="s in infraStoresByLayer[ly.id] || []" :key="s.id" class="dl-store" :class="{ 'dl-store-missing': !(s.live && s.live.exists) }">
                <div class="dl-store-head">
                  <strong>{{ s.name }}</strong>
                  <span class="tag" :class="s.regenerable ? 'tag-info' : 'tag-warn'">{{ s.regenerable ? '可再生' : '真相源' }}</span>
                </div>
                <div class="dl-store-live">
                  <span v-if="!s.live || !s.live.exists" class="dl-missing">未创建</span>
                  <template v-else><span class="dl-count">{{ liveCount(s.live) }}</span> 条 · {{ s.live.size_kb }} KB · {{ s.live.mtime || '' }}<span v-if="s.live.error" class="dl-err" :title="s.live.error">读取失败</span></template>
                </div>
                <div class="dl-store-meta">
                  <div>归属 <code>{{ s.owner }}</code></div>
                  <div>写入 <code>{{ (s.writers || []).join(' / ') || '（代码只读不写）' }}</code></div>
                  <div class="dl-path" :title="s.path">{{ s.path }}</div>
                  <div v-if="s.rebuild_source">重建自 {{ s.rebuild_source }}</div>
                </div>
                <div class="dl-store-desc">{{ s.desc }}</div>
              </div>
            </div>
          </div>

          <div class="dl-sub-title">🔀 基建数据流 <span>KB 导入 / 建索引 / 删文档 / 清空 / 会话</span></div>
          <div v-for="(f, i) in infraFlows" :key="i" class="dl-flow">
            <div class="dl-flow-head">
              <strong>{{ f.name }}</strong>
              <span class="dl-flow-trigger">{{ f.trigger }}</span>
            </div>
            <div class="dl-flow-chain">
              <template v-for="(id, j) in f.writes_to" :key="id">
                <span v-if="j > 0" class="dl-flow-sep">·</span>
                <span class="tag tag-info dl-flow-tag">{{ nameOf[id] || id }}</span>
              </template>
            </div>
            <div class="dl-flow-note">{{ f.note || '' }}</div>
          </div>
          <template v-if="infraDeps.length">
            <div class="dl-dep-title">上游依赖（读，非写入）</div>
            <div v-for="(d, i) in infraDeps" :key="i" class="dl-dep">
              <span class="dl-dep-edge"><code>{{ nameOf[d.from] || d.from }}</code> → <code>{{ nameOf[d.to] || d.to }}</code></span>
              <span class="dl-dep-note">{{ d.note }}</span>
            </div>
          </template>
        </div>
      </collapse-section>
    </template>
  </div>`,
};