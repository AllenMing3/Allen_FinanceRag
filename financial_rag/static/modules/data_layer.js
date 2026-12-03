// FinRAG — data_layer.js | 数据层可观测面板（存储归属 · 数据流 · 一致性体检）(Vue)
import { apiGet } from './api.js';

const { ref, computed, onActivated } = Vue;

const LAYER_ICON = { source: '🔒', index: '⚙️', state: '📊', input: '📥' };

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

    const storesByLayer = computed(() => {
      const out = {};
      for (const s of (m.value || {}).stores || []) (out[s.layer] = out[s.layer] || []).push(s);
      return out;
    });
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

    return { m, loading, error, load, storesByLayer, nameOf, metaRows, countChips, liveCount, LAYER_ICON };
  },
  template: `
  <div class="panel active">
    <div class="panel-header">
      <h2>数据层 <button class="btn btn-secondary btn-xs" style="margin-left:8px" @click="load">刷新</button></h2>
      <p>哪个库归谁管 · 每个操作落进哪几个库 · 各库当下状态与一致性体检（纯只读，不触发重建）</p>
    </div>
    <loading-box :show="loading" text="正在巡检数据层..."></loading-box>

    <div class="section-divider"><span class="sd-icon">🩺</span><span class="sd-title">一致性体检</span><span class="sd-desc">真相源 vs 派生索引四方计数</span></div>
    <div v-if="error" class="dl-health dl-health-bad">🚨 数据层加载失败: {{ error }} — 请确认服务已启动后点「刷新」</div>
    <template v-if="m">
      <template v-if="m.consistency.ok">
        <div class="dl-health dl-health-ok">✅ 三存储一致性体检通过 — 真相源与派生索引计数对齐</div>
        <div class="dl-chips"><span v-for="[id, n] in countChips" :key="id" class="dl-chip">{{ id }} <strong>{{ n === null || n === undefined ? '缺失' : n }}</strong></span></div>
      </template>
      <template v-else>
        <div class="dl-health dl-health-bad">🚨 一致性体检发现 {{ m.consistency.issues.length }} 个问题</div>
        <div class="dl-chips"><span v-for="[id, n] in countChips" :key="id" class="dl-chip">{{ id }} <strong>{{ n === null || n === undefined ? '缺失' : n }}</strong></span></div>
        <ul class="dl-issues"><li v-for="(i, idx) in m.consistency.issues" :key="idx">{{ i }}</li></ul>
      </template>

      <div class="section-divider"><span class="sd-icon">🏷️</span><span class="sd-title">元数据覆盖率</span><span class="sd-desc">文档 meta 字段非空占比 · 以真相源 kb_docs 为准</span></div>
      <div v-if="!metaRows.length" class="dl-meta-empty">知识库为空，暂无元数据可统计</div>
      <template v-else>
        <div class="dl-meta-total">文档总数 <strong>{{ m.metadata_coverage.total }}</strong> — 各字段非空占比（入库时正则抽取，漏抽是静默的；偏低即词典/正则待补）</div>
        <div v-for="r in metaRows" :key="r.field" class="dl-meta-row">
          <span class="dl-meta-field">{{ r.field }}</span>
          <div class="dl-meta-bar"><div class="dl-meta-fill" :class="'dl-meta-' + r.cls" :style="{ width: r.pct + '%' }"></div></div>
          <span class="dl-meta-num">{{ r.filled }}/{{ m.metadata_coverage.total }} · {{ r.pct }}%</span>
        </div>
      </template>

      <div class="section-divider"><span class="sd-icon">🗄️</span><span class="sd-title">三层存储</span><span class="sd-desc">归属 · 路径 · 可再生 · 实时状态</span></div>
      <div v-for="ly in m.layers" :key="ly.id" class="dl-layer">
        <div class="dl-layer-head">
          <span>{{ LAYER_ICON[ly.id] || '📁' }} {{ ly.name }}</span>
          <span class="dl-layer-desc">{{ ly.desc }}</span>
          <code class="dl-layer-dir">{{ ly.dir }}</code>
        </div>
        <div class="dl-store-grid">
          <div v-for="s in storesByLayer[ly.id] || []" :key="s.id" class="dl-store" :class="{ 'dl-store-missing': !(s.live && s.live.exists) }">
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

      <div class="section-divider"><span class="sd-icon">🔀</span><span class="sd-title">数据流</span><span class="sd-desc">每个操作落进哪几个库</span></div>
      <div v-for="(f, i) in m.flows" :key="i" class="dl-flow">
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
      <template v-if="(m.dependencies || []).length">
        <div class="dl-dep-title">上游依赖（读，非写入）</div>
        <div v-for="(d, i) in m.dependencies" :key="i" class="dl-dep">
          <span class="dl-dep-edge"><code>{{ nameOf[d.from] || d.from }}</code> → <code>{{ nameOf[d.to] || d.to }}</code></span>
          <span class="dl-dep-note">{{ d.note }}</span>
        </div>
      </template>
    </template>
  </div>`,
};