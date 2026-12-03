// FinRAG — kb.js | Knowledge base management section (Vue)
import { api, apiGet, apiDelete } from './api.js';
import { store, toast, confirmDialog, refreshKBStatus } from './store.js';
import { scoreColor } from './render.js';

const { ref, computed } = Vue;

export const KbSection = {
  setup() {
    // ── Build ──
    const building = ref(false);
    const buildResult = ref(null);
    const buildError = ref('');

    async function buildKB() {
      building.value = true;
      buildError.value = '';
      try {
        const d = await api('/api/build', {});
        buildResult.value = d;
        toast('索引构建完成', 'success');
        refreshKBStatus();
      } catch (e) {
        buildResult.value = null;
        buildError.value = e.message;
        toast('构建失败: ' + e.message, 'error');
      }
      building.value = false;
    }

    async function clearKB() {
      const ok = await confirmDialog('清空知识库', '此操作将删除所有文档和索引，不可恢复。', { danger: true, confirmText: '清空' });
      if (!ok) return;
      try {
        await fetch('/api/kb/clear', { method: 'POST' });
        await fetch('/api/metadata/clear', { method: 'POST' });
      } catch (e) { /* silent */ }
      Object.assign(store.kb, { doc_count: 0, meta_count: 0, kb_built: false, file_size_kb: 0, analyzed_count: 0, sources: {} });
      buildResult.value = null;
      buildError.value = '';
      searchResult.value = null;
      toast('知识库已清空', 'info');
    }

    // ── Source manager ──
    const sortedSources = computed(() =>
      Object.entries(store.kb.sources || {}).sort((a, b) => b[1] - a[1]));

    async function removeSource(source) {
      const ok = await confirmDialog('删除来源', `确认删除来源「${source}」的所有文档？`, { danger: true, confirmText: '删除' });
      if (!ok) return;
      try {
        await apiDelete(`/api/kb/source/${encodeURIComponent(source)}`);
        toast(`已删除来源: ${source}`, 'success');
        refreshKBStatus();
      } catch (e) { toast('删除失败: ' + e.message, 'error'); }
    }

    // ── Keyword search / delete ──
    const keyword = ref('');
    const searchResult = ref(null);
    const searchError = ref('');

    async function searchKeyword() {
      const kw = keyword.value.trim();
      searchError.value = '';
      if (!kw) { searchResult.value = null; return; }
      try {
        searchResult.value = await apiGet(`/api/kb/search?keyword=${encodeURIComponent(kw)}`);
      } catch (e) {
        searchResult.value = null;
        searchError.value = e.message;
      }
    }

    async function deleteKeyword() {
      const kw = keyword.value.trim();
      if (!kw) return;
      try {
        const d = await apiGet(`/api/kb/search?keyword=${encodeURIComponent(kw)}`);
        if (d.matched === 0) { toast(`未找到包含「${kw}」的文档`, 'warning'); return; }
        const ok = await confirmDialog('删除匹配文档', `确认删除 ${d.matched} 篇包含「${kw}」的知识库文档？此操作不可恢复。`, { danger: true, confirmText: '删除' });
        if (!ok) return;
        const r = await apiDelete(`/api/kb/keyword/${encodeURIComponent(kw)}`);
        toast(`已删除 ${r.removed} 篇，剩余 ${r.remaining} 篇`, 'success');
        searchResult.value = null;
        keyword.value = '';
        refreshKBStatus();
      } catch (e) { toast('删除失败: ' + e.message, 'error'); }
    }

    return {
      store, building, buildResult, buildError, buildKB, clearKB,
      sortedSources, removeSource,
      keyword, searchResult, searchError, searchKeyword, deleteKeyword,
      scoreColor, refreshKBStatus,
    };
  },
  template: `
  <collapse-section title="索引与管理" icon="📚" desc="构建检索索引 · 管理知识库内容" collapsible>
    <collapse-card cid="card-kb-status" :card-style="{ borderColor: 'rgba(78,205,196,.2)' }">
      <template #header><h3 style="margin:0"><span class="card-icon">📚</span> KB Status</h3><button class="btn btn-secondary btn-xs" @click.stop="refreshKBStatus">刷新</button></template>
      <div class="stats" style="margin-bottom:0">
        <div class="stat">文档 <strong>{{ store.kb.doc_count }}</strong></div>
        <div class="stat">索引 <strong><span class="tag" :class="store.kb.kb_built ? 'tag-ok' : 'tag-warn'" style="font-size:10px">{{ store.kb.kb_built ? '✓ 已构建' : '未构建' }}</span></strong></div>
        <div class="stat">大小 <strong>{{ store.kb.file_size_kb }} KB</strong></div>
        <div class="stat">元数据 <strong>{{ store.kb.meta_count }}</strong></div>
      </div>
    </collapse-card>

    <collapse-card title="知识库构建" icon="🏗️" cid="card-kb-build">
      <template #tag><span class="tag tag-info" style="font-size:10px">BM25 + Embedding + RRF</span></template>
      <p class="card-desc">将已摄取的文档进行索引构建，支持混合检索</p>
      <div class="form-row">
        <button class="btn btn-primary" :disabled="building" @click="buildKB">构建索引</button>
        <button class="btn btn-secondary" @click="clearKB">清空知识库</button>
      </div>
      <loading-box :show="building" text="正在构建索引 (含 Embedding 预计算)..."></loading-box>
      <div v-if="buildError" style="margin-top:8px"><span class="tag tag-fail">Error</span> {{ buildError }}</div>
      <template v-if="buildResult">
        <div class="stats" style="margin-top:8px">
          <div class="stat">文档数 <strong>{{ buildResult.doc_count }}</strong></div>
          <div class="stat">BM25 <strong>{{ buildResult.bm25_terms || '-' }} terms</strong></div>
          <div class="stat">Embedding <strong>{{ buildResult.embedding_dim || 'N/A' }} 维</strong></div>
          <div class="stat">耗时 <strong>{{ buildResult.elapsed_ms }}ms</strong></div>
        </div>
        <template v-if="(buildResult.test_queries || []).length">
          <div style="margin-top:12px;font-size:12px;color:var(--text2)">验证检索:</div>
          <div v-for="(tq, i) in buildResult.test_queries" :key="i" style="margin-top:4px;font-size:12px">
            <strong>{{ tq.query }}</strong>:
            <span v-for="(r, j) in tq.results" :key="j" :style="{ color: scoreColor(r.score) }">[{{ r.score.toFixed(3) }}] </span>
          </div>
        </template>
      </template>
    </collapse-card>

    <collapse-card cid="card-kb-manager">
      <template #header><h3 style="margin:0"><span class="card-icon">🗂️</span> 知识库管理</h3><button class="btn btn-secondary btn-xs" @click.stop="refreshKBStatus">刷新</button></template>
      <p class="card-desc">按来源分组查看和删除知识库文档</p>
      <div class="form-row">
        <input type="text" class="input" v-model="keyword" placeholder="输入关键词搜索/删除" @keydown.enter="searchKeyword" />
        <button class="btn btn-secondary btn-sm" @click="searchKeyword">搜索</button>
        <button class="btn btn-sm btn-danger" @click="deleteKeyword">删除匹配</button>
      </div>
      <div v-if="searchError" style="padding:8px;color:var(--danger)">{{ searchError }}</div>
      <div v-if="searchResult" style="margin-bottom:8px">
        <div v-if="searchResult.matched === 0" style="padding:8px;font-size:12px;color:var(--text2)">未找到包含「{{ keyword }}」的文档</div>
        <template v-else>
          <div style="padding:8px;font-size:12px;color:var(--text2)">找到 <strong>{{ searchResult.matched }}</strong> 篇包含「{{ keyword }}」的文档：</div>
          <div style="max-height:160px;overflow-y:auto;padding:0 8px">
            <div v-for="(m, i) in searchResult.matches" :key="i" style="font-size:11px;padding:4px 0;border-bottom:1px solid var(--border)">
              <span style="color:var(--text3)">[{{ m.source }}]</span> {{ (m.preview || '').slice(0, 80) }}...
            </div>
          </div>
        </template>
      </div>
      <div v-if="!sortedSources.length" style="padding:12px;text-align:center;color:var(--text3);font-size:12px">知识库为空</div>
      <template v-else>
        <div style="font-size:12px;color:var(--text2);margin-bottom:8px">📚 {{ store.kb.doc_count }} 篇文档 · {{ store.kb.file_size_kb }} KB · {{ store.kb.analyzed_count }} 已分析</div>
        <div style="display:flex;flex-direction:column;gap:4px">
          <div v-for="[src, count] in sortedSources" :key="src" class="kb-source-item">
            <span class="src-name" :title="src">{{ src }}</span>
            <span class="tag tag-info" style="margin:0 8px">{{ count }} 篇</span>
            <button class="btn btn-xs btn-danger" @click="removeSource(src)">删除</button>
          </div>
        </div>
      </template>
    </collapse-card>

    <collapse-card title="知识库内容" icon="📚" cid="card-kb-docs" default-collapsed>
      <template #tag><span class="tag" :class="store.kb.doc_count > 0 ? 'tag-ok' : 'tag-info'">{{ store.kb.doc_count }} 篇文档</span></template>
      <div class="doc-list">
        <empty-state v-if="store.kb.doc_count === 0" icon="📭" text="知识库为空" hint="先在「数据管理」导入数据"></empty-state>
        <div v-else style="padding:12px;font-size:12px;color:var(--text2)">共 {{ store.kb.doc_count }} 篇文档 · {{ store.kb.analyzed_count }} 篇已完成 AI 分析，按来源分组明细见上方「知识库管理」</div>
      </div>
    </collapse-card>
  </collapse-section>`,
};