// FinRAG — ingest.js | Data import section: files + upload + news (Vue)
import { api, apiGet } from './api.js';
import { store, toast, refreshKBStatus } from './store.js';

const { ref, reactive, onMounted, onUnmounted } = Vue;

const MODE_HINTS = {
  analyze: '🔍 深度分析：导入后后台 AI 提炼财务指标 / 实体（需数分钟、消耗 API 额度），结果可在知识库查看',
  quick: '⚡ 快速导入：仅清洗 + 去重 + 入库，立即可检索，不调用 AI 分析',
};

const FR_STATUS = {
  imported: ['✅', 'var(--ok)'],
  duplicate: ['🔁', 'var(--text2)'],
  rejected: ['🚫', 'var(--danger)'],
  empty: ['📭', 'var(--text3)'],
};

const ALLOWED_EXT = ['.pdf', '.png', '.jpg', '.jpeg', '.webp'];

export const IngestSection = {
  setup() {
    // ── 分析模式 ──
    const mode = ref('analyze');

    // ── 目录浏览 ──
    const dirs = ref([]);
    const dirsLoading = ref(true);
    const dirsError = ref('');

    async function loadDirs() {
      try {
        const d = await apiGet('/api/directories');
        dirs.value = (d.directories || []).map(dir => ({
          ...dir,
          _busy: false,
          files: (dir.files || []).map(f => ({
            ...f,
            // 默认只勾未导入的文件——已导入的重复导入只会跳过，不打扰用户
            selected: !(f.ingest && f.ingest.imported),
            preview: { open: false, loading: false, text: '' },
          })),
        }));
        dirsError.value = '';
      } catch (e) {
        dirsError.value = e.message;
      }
      dirsLoading.value = false;
    }

    const selCount = (dir) => dir.files.filter(f => f.selected).length;
    const allSelected = (dir) => dir.files.length > 0 && dir.files.every(f => f.selected);
    const newCount = (dir) => dir.files.filter(f => !(f.ingest && f.ingest.imported)).length;

    function toggleAll(dir, checked) { dir.files.forEach(f => { f.selected = checked; }); }
    function selectUnimported(dir) { dir.files.forEach(f => { f.selected = !(f.ingest && f.ingest.imported); }); }

    async function togglePreview(dir, f) {
      if (f.preview.open) { f.preview.open = false; return; }
      f.preview.open = true;
      if (f.preview.text) return;
      f.preview.loading = true;
      try {
        const d = await apiGet(`/api/file/preview?path=${encodeURIComponent(dir.path)}&file=${encodeURIComponent(f.name)}&lines=15`);
        f.preview.text = (d.lines && d.lines.length)
          ? d.lines.join('\n') + (d.truncated ? '\n... (更多内容省略)' : '')
          : '(空文件)';
      } catch (e) {
        f.preview.text = '预览失败: ' + e.message;
      }
      f.preview.loading = false;
    }

    // ── 导入结果 + 后台分析进度 ──
    const ingestResult = ref(null);
    const progress = ref(null);   // { current, total, errors, analyzed, running }
    let pollTimer = null;

    function resultTotals(d) {
      return (d.file_results || []).reduce((a, r) => ({ dup: a.dup + (r.duplicates || 0), rej: a.rej + (r.rejected || 0) }), { dup: 0, rej: 0 });
    }
    function frMeta(r) {
      const [icon, color] = FR_STATUS[r.status] || ['•', 'var(--text2)'];
      const nums = [];
      if (r.loaded > 0) nums.push(`新增 ${r.loaded}`);
      if (r.duplicates > 0) nums.push(`重复 ${r.duplicates}`);
      if (r.rejected > 0) nums.push(`拒绝 ${r.rejected}`);
      if (r.status === 'empty') nums.push('解析为空');
      return { icon, color, nums: nums.join(' · ') || '无变化' };
    }
    function rejectReasons(pp) {
      if (!pp) return '';
      const reasons = [];
      if (pp.rejected_short) reasons.push(`文本过短 ${pp.rejected_short}`);
      if (pp.rejected_irrelevant) reasons.push(`领域无关 ${pp.rejected_irrelevant}`);
      if (pp.rejected_empty) reasons.push(`空内容 ${pp.rejected_empty}`);
      return reasons.join(' · ');
    }

    function startPolling(dir) {
      if (pollTimer) clearInterval(pollTimer);
      progress.value = { current: 0, total: 0, errors: 0, analyzed: 0, running: true };
      pollTimer = setInterval(async () => {
        try {
          const p = await apiGet('/api/ingest/progress');
          progress.value = p;
          if (dir) dir._busy = true;
          if (!p.running) {
            clearInterval(pollTimer); pollTimer = null;
            if (dir) dir._busy = false;
            toast(`分析完成: ${p.analyzed}/${p.total}`, p.errors > 0 ? 'warning' : 'success');
            refreshKBStatus();
            loadDirs();  // 待分析 → 已导入，刷新徽章
          }
        } catch (e) { clearInterval(pollTimer); pollTimer = null; if (dir) dir._busy = false; }
      }, 2000);
    }

    async function afterIngest(d, dir) {
      ingestResult.value = d;
      const skipInfo = d.skipped_duplicates > 0 ? ` · 跳过 ${d.skipped_duplicates} 重复` : '';
      toast(`已导入 ${d.loaded || 0} 篇${skipInfo}`, 'success');
      if (d.status === 'analyzing_in_background') startPolling(dir);
      refreshKBStatus();
      loadDirs();  // 刷新文件状态徽章，默认勾选剩余未导入文件
    }

    async function ingestSelected(dir) {
      const files = dir.files.filter(f => f.selected).map(f => f.name);
      if (!files.length) { toast('请至少选择一个文件', 'warning'); return; }
      dir._busy = true;
      try {
        const d = await api('/api/ingest/files', { dir: dir.path, analyze: mode.value === 'analyze', files });
        await afterIngest(d, dir);
      } catch (e) {
        dir._busy = false;
        toast('导入失败: ' + e.message, 'error');
      }
    }

    // ── 自定义目录 ──
    const customDir = ref('');
    const customBusy = ref(false);

    function browseCustomDir() {
      if (!customDir.value.trim()) return;
      toast('输入路径后点击「导入」按钮', 'info');
    }

    async function ingestCustomDir() {
      const dir = customDir.value.trim();
      if (!dir) { toast('请输入目录路径', 'warning'); return; }
      customBusy.value = true;
      try {
        const d = await api('/api/ingest/files', { dir, analyze: mode.value === 'analyze' });
        await afterIngest(d, null);
      } catch (e) { toast('导入失败: ' + e.message, 'error'); }
      customBusy.value = false;
    }

    // ── 文件上传 ──
    const uploadFiles = ref([]);
    const dragover = ref(false);
    const uploading = ref(false);
    const uploadResult = ref(null);
    const uploadError = ref('');
    const fileInput = ref(null);

    function addFiles(fileList) {
      for (const f of fileList) {
        const ext = '.' + f.name.split('.').pop().toLowerCase();
        if (!ALLOWED_EXT.includes(ext)) { toast(`跳过 ${f.name}：不支持的类型`, 'warning'); continue; }
        if (uploadFiles.value.some(x => x.name === f.name)) continue;
        uploadFiles.value.push(f);
      }
    }
    function onDrop(e) {
      dragover.value = false;
      addFiles(e.dataTransfer.files);
    }
    function onPick(e) {
      if (e.target.files.length) addFiles(e.target.files);
      e.target.value = '';
    }
    function removeUpload(i) { uploadFiles.value.splice(i, 1); }

    async function doUpload() {
      if (!uploadFiles.value.length) { toast('请先选择文件', 'warning'); return; }
      uploading.value = true;
      uploadError.value = '';
      const formData = new FormData();
      uploadFiles.value.forEach(f => formData.append('files', f));
      try {
        const resp = await fetch('/api/ingest/upload', { method: 'POST', body: formData });
        if (!resp.ok) {
          const e = await resp.json().catch(() => ({ detail: resp.statusText }));
          throw new Error(e.detail || resp.statusText);
        }
        const d = await resp.json();
        uploadResult.value = d;
        uploadFiles.value = [];
        refreshKBStatus();
        toast(d.message || `已导入 ${d.loaded || 0} 篇`, 'success');
      } catch (e) {
        uploadResult.value = null;
        uploadError.value = e.message;
        toast('上传失败: ' + e.message, 'error');
      }
      uploading.value = false;
    }

    // ── 新闻抓取 ──
    const newsQ = ref('');
    const newsCount = ref(30);
    const newsBusy = ref(false);
    const newsResult = ref(null);
    const newsError = ref('');

    async function ingestNews() {
      const q = newsQ.value.trim();
      if (!q) { toast('请输入主题', 'warning'); return; }
      newsBusy.value = true;
      newsError.value = '';
      try {
        const d = await api('/api/ingest/news', { query: q, max_news: newsCount.value });
        newsResult.value = d;
        refreshKBStatus();
        toast(`抓取 ${d.fetched} 条新闻`, 'success');
      } catch (e) {
        newsResult.value = null;
        newsError.value = e.message;
        toast('抓取失败: ' + e.message, 'error');
      }
      newsBusy.value = false;
    }

    const fileIcon = (f) => f.ext === '.jsonl' ? '📝' : f.ext === '.json' ? '📦' : f.ext === '.txt' ? '📄' : '📎';
    const progressPct = () => progress.value && progress.value.total > 0
      ? Math.round(progress.value.current / progress.value.total * 100) : 0;

    onMounted(loadDirs);
    onUnmounted(() => { if (pollTimer) clearInterval(pollTimer); });

    return {
      store, mode, MODE_HINTS,
      dirs, dirsLoading, dirsError, selCount, allSelected, newCount,
      toggleAll, selectUnimported, togglePreview, ingestSelected, fileIcon,
      ingestResult, progress, progressPct, resultTotals, frMeta, rejectReasons,
      customDir, customBusy, browseCustomDir, ingestCustomDir,
      uploadFiles, dragover, uploading, uploadResult, uploadError, fileInput,
      onDrop, onPick, removeUpload, doUpload,
      newsQ, newsCount, newsBusy, newsResult, newsError, ingestNews,
    };
  },
  template: `
  <collapse-section title="数据导入" icon="📥" desc="将文件或新闻加载到系统" collapsible>
    <div class="flow-hint">
      <span class="fh-step">❶ 勾选文件（默认只选未导入）</span>
      <span class="fh-arrow">→</span>
      <span class="fh-step">❷ 点「导入所选」</span>
      <span class="fh-arrow">→</span>
      <span class="fh-step">❸ 自动清洗 + 去重入库</span>
      <span class="fh-arrow">→</span>
      <span class="fh-step">❹ 深度分析模式后台 AI 提炼</span>
    </div>

    <collapse-card title="文件导入" icon="📁" cid="card-ingest-files">
      <template #tag><span class="tag tag-ok" style="font-size:10px;margin-left:4px">→ 知识库</span></template>
      <p class="card-desc">勾选文件后点「导入所选」：自动清洗、去重后存入知识库。已导入的文件标 ✅，重复导入会自动跳过；导入后下方逐文件显示新增 / 重复 / 拒绝明细</p>
      <div class="mode-toggle">
        <span style="font-size:12px;font-weight:600">分析模式：</span>
        <label><input type="radio" value="analyze" v-model="mode" /> 🔍 深度分析</label>
        <label><input type="radio" value="quick" v-model="mode" /> ⚡ 快速导入</label>
      </div>
      <div class="mode-hint">{{ MODE_HINTS[mode] }}</div>

      <div v-if="dirsLoading" style="text-align:center;color:var(--text3);padding:16px"><div class="spinner" style="margin:0 auto"></div></div>
      <div v-else-if="dirsError" style="color:var(--danger)">加载目录失败: {{ dirsError }}</div>
      <template v-else>
        <div v-for="dir in dirs" :key="dir.path" class="dir-card">
          <div class="dir-header">
            <div class="dir-label"><span class="dir-icon">{{ dir.exists ? '📂' : '📭' }}</span> {{ dir.label }}<span class="dir-path">{{ dir.path }}</span></div>
            <span class="tag" :class="dir.file_count > 0 ? 'tag-info' : 'tag-off'">{{ !dir.exists ? '目录不存在' : (dir.imported_files || 0) + '/' + dir.file_count + ' 已导入 · ' + dir.total_size_kb + ' KB' }}</span>
          </div>
          <div v-if="dir.exists && dir.files.length" class="dir-files">
            <div class="dir-toolbar">
              <label class="dir-sel-all"><input type="checkbox" :checked="allSelected(dir)" @change="toggleAll(dir, $event.target.checked)" /> 全选</label>
              <button class="btn btn-secondary btn-xs" @click="selectUnimported(dir)">只选未导入{{ newCount(dir) ? ' (' + newCount(dir) + ')' : '' }}</button>
              <span class="dir-sel-count">{{ selCount(dir) }}/{{ dir.files.length }} 已选</span>
              <button class="btn btn-primary btn-sm" style="margin-left:auto" :disabled="dir._busy || selCount(dir) === 0" @click="ingestSelected(dir)">
                {{ dir._busy ? (progress && progress.running ? '分析中 ' + progressPct() + '%' : '导入中...') : (selCount(dir) > 0 ? '📥 导入所选 (' + selCount(dir) + ')' : '📥 导入所选') }}
              </button>
            </div>
            <div v-for="f in dir.files" :key="f.name" class="dir-file" :class="{ 'is-imported': f.ingest && f.ingest.imported }">
              <label style="display:flex;align-items:center;gap:6px;flex:1;cursor:pointer;min-width:0">
                <input type="checkbox" v-model="f.selected" />
                <span class="file-name">{{ fileIcon(f) }} {{ f.name }}</span>
              </label>
              <span class="file-size">{{ f.size_kb }} KB{{ f.line_count > 0 ? ' · ' + f.line_count + ' 条' : '' }}</span>
              <span v-if="f.ingest && f.ingest.imported" class="file-status" :class="f.ingest.analyzed_count >= f.ingest.doc_count ? 'fs-ok' : 'fs-warn'" :title="f.ingest.analyzed_count >= f.ingest.doc_count ? '已导入知识库，AI 分析完成' : '已导入知识库，AI 分析未完成'">
                {{ f.ingest.analyzed_count >= f.ingest.doc_count ? '✅ 已导入 ' + f.ingest.doc_count + ' 篇' : '🕓 已导入 ' + f.ingest.doc_count + ' 篇 · 待分析' }}
              </span>
              <span v-else class="file-status fs-new">○ 未导入</span>
              <button class="file-preview-btn" @click="togglePreview(dir, f)">👁</button>
              <div v-show="f.preview.open" class="file-preview" style="display:block">{{ f.preview.loading ? '加载中...' : f.preview.text }}</div>
            </div>
          </div>
        </div>
      </template>

      <div style="margin-top:14px">
        <div style="font-size:12px;font-weight:600;margin-bottom:6px">📂 自定义目录</div>
        <div class="form-row">
          <input class="input" v-model="customDir" placeholder="输入目录路径，如 D:\\docs\\reports" />
          <button class="btn btn-secondary btn-sm" @click="browseCustomDir">浏览</button>
          <button class="btn btn-primary btn-sm" :disabled="customBusy" @click="ingestCustomDir">导入</button>
        </div>
        <div v-if="ingestResult" class="ingest-result">
          <div class="ir-summary">
            <span style="color:var(--ok)">✅ 新增 {{ ingestResult.loaded || 0 }} 篇</span>
            <template v-if="resultTotals(ingestResult).dup > 0"> · <span style="color:var(--text2)">🔁 重复跳过 {{ resultTotals(ingestResult).dup }}</span></template>
            <template v-if="resultTotals(ingestResult).rej > 0"> · <span style="color:var(--danger)">🚫 质量拒绝 {{ resultTotals(ingestResult).rej }}</span></template>
            <span style="color:var(--text3)">（知识库共 {{ ingestResult.total || 0 }} 篇）</span>
          </div>
          <div v-if="ingestResult.message && (ingestResult.status === 'all_rejected' || ingestResult.status === 'no_new_docs')" class="ir-note">{{ ingestResult.message }}</div>
          <div v-for="(r, i) in ingestResult.file_results || []" :key="i" class="ir-file">
            <span>{{ frMeta(r).icon }}</span>
            <span class="ir-name" :style="{ color: frMeta(r).color }">{{ r.file }}</span>
            <span class="ir-nums">读 {{ r.read }} 篇 → {{ frMeta(r).nums }}</span>
          </div>
          <div v-if="rejectReasons(ingestResult.preprocessing)" class="ir-note">🚫 拒绝原因：{{ rejectReasons(ingestResult.preprocessing) }}（清洗 + 领域相关性门控 + 最小长度）</div>
          <div v-if="ingestResult.status === 'analyzing_in_background' && (!progress || progress.running)" class="ir-note">🔍 深度分析后台进行中，完成后徽章自动变为 ✅</div>
          <div v-if="progress && progress.running" class="ingest-progress">
            <div class="progress-text"><span>AI 分析中 <strong>{{ progress.current }}/{{ progress.total }}</strong></span><span>{{ progressPct() }}% · 失败 {{ progress.errors }}</span></div>
            <progress-bar :pct="progressPct()"></progress-bar>
          </div>
          <div v-if="progress && !progress.running" style="margin-top:8px"><span class="tag tag-ok">分析完成</span> {{ progress.analyzed }}/{{ progress.total }} 篇已分析，{{ progress.errors }} 篇失败</div>
        </div>
      </div>
    </collapse-card>

    <collapse-card title="文件上传" icon="📤" cid="card-ingest-upload">
      <template #tag><span class="tag tag-info" style="font-size:10px;margin-left:4px">PDF / 图片</span></template>
      <p class="card-desc">直接上传 PDF 或图片文件，系统自动解析内容并导入知识库</p>
      <div class="upload-zone" :class="{ dragover }"
           @click="fileInput && fileInput.click()"
           @dragover.prevent="dragover = true"
           @dragleave="dragover = false"
           @drop.prevent="onDrop">
        <div class="upload-hint">📎 拖拽文件到这里，或 <label class="upload-link" @click.stop>选择文件<input ref="fileInput" type="file" multiple accept=".pdf,.png,.jpg,.jpeg,.webp" hidden @change="onPick" /></label></div>
        <div class="upload-formats">支持: PDF, PNG, JPG, JPEG, WebP</div>
      </div>
      <div v-if="uploadFiles.length" style="margin-top:8px">
        <div v-for="(f, i) in uploadFiles" :key="f.name" class="upload-file">
          <span class="uf-name">{{ f.name }}</span>
          <span class="uf-size">{{ (f.size / 1024).toFixed(1) }} KB</span>
          <span class="uf-remove" @click="removeUpload(i)">✕</span>
        </div>
        <div style="margin-top:8px;display:flex;gap:8px;align-items:center">
          <button class="btn btn-primary btn-sm" :disabled="uploading" @click="doUpload">📥 上传并导入</button>
          <span style="font-size:11px;color:var(--text3)">{{ uploadFiles.length }} 个文件待上传</span>
        </div>
      </div>
      <div v-if="uploading" style="margin-top:8px;color:var(--text3)">解析中，请稍候...</div>
      <div v-if="uploadError" style="margin-top:8px"><span class="tag tag-fail">Error</span> {{ uploadError }}</div>
      <div v-if="uploadResult" class="ingest-result">
        <div class="ir-summary">✅ {{ uploadResult.message || '已导入 ' + (uploadResult.loaded || 0) + ' 篇' }}</div>
        <div v-for="(r, i) in uploadResult.file_results || []" :key="i" class="ir-file">
          <span>{{ frMeta(r).icon }}</span>
          <span class="ir-name" :style="{ color: frMeta(r).color }">{{ r.file }}</span>
          <span class="ir-nums">读 {{ r.read }} 篇 → {{ frMeta(r).nums }}</span>
        </div>
      </div>
    </collapse-card>

    <collapse-card title="新闻抓取" icon="📰" cid="card-ingest-news">
      <template #tag><span class="tag tag-warn" style="font-size:10px;margin-left:4px">→ 元数据 + 知识库</span></template>
      <p class="card-desc">从同花顺 / 新浪 / 东方财富拉取实时新闻：标题与摘要存元数据、入知识库供检索。⚠️ 接口只提供几十字平台概要（非全文），需要完整内容请自行打开原报道阅读</p>
      <div class="form-row">
        <input class="input" v-model="newsQ" placeholder="主题: AI、茅台、降准..." @keydown.enter="ingestNews" />
        <select class="input" v-model.number="newsCount" style="flex:none;width:80px">
          <option :value="10">10条</option><option :value="20">20条</option><option :value="30">30条</option><option :value="50">50条</option>
        </select>
        <button class="btn btn-primary" :disabled="newsBusy" @click="ingestNews">{{ newsBusy ? '抓取中...' : '抓取' }}</button>
      </div>
      <div v-if="newsError" style="margin-top:8px"><span class="tag tag-fail">Error</span> {{ newsError }}</div>
      <template v-if="newsResult">
        <div style="margin-top:8px">
          <span class="tag tag-ok">OK</span> 抓取 {{ newsResult.fetched }} 条新闻 → 元数据<template v-if="newsResult.has_summary"> + AI摘要</template> (累计: {{ newsResult.meta_total }} 条)
        </div>
        <div v-if="(newsResult.kb_added || 0) > 0 || (newsResult.kb_skipped_duplicates || 0) > 0" style="margin-top:6px;font-size:12px;color:var(--text2)">
          📚 优质正文自动入知识库：<strong style="color:var(--ok)">+{{ newsResult.kb_added || 0 }} 篇</strong><template v-if="newsResult.kb_skipped_duplicates"> · 跳过重复 {{ newsResult.kb_skipped_duplicates }}</template>（KB 共 {{ newsResult.kb_total }} 篇）
        </div>
        <div v-if="(newsResult.headlines || []).length" style="margin-top:8px">
          <div v-for="(item, i) in newsResult.headlines.slice(0, 8)" :key="i" class="news-item"><h4>{{ item.title }}</h4><div class="meta">{{ item.source }} · {{ item.publish_time }}</div></div>
          <div v-if="newsResult.headlines.length > 8" style="font-size:11px;color:var(--text3)">... 还有 {{ newsResult.headlines.length - 8 }} 条</div>
        </div>
      </template>
    </collapse-card>
  </collapse-section>`,
};