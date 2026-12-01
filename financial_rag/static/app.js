// FinRAG — app.js | Entry point

import { apiGet } from './modules/api.js';
import { initCollapsibleCards } from './modules/ui.js';
import { initQualityCollapsibles } from './modules/quality.js';
import { renderHealthBanners, loadOverviewStats, refreshKBStatus } from './modules/overview.js';
import { refreshKBManager, buildKB, clearKB, searchKBKeyword, deleteKBKeyword, renderDocList } from './modules/kb.js';
import { loadDirBrowser, browseCustomDir, ingestCustomDir, ingestNews, initUploadZone } from './modules/ingest.js';
import { runKBQuery, runKlineTool, switchQueryMode, dispatchQuery, runPipelineQuery } from './modules/query.js';
import { analyzeNews, analyzeTopic, refreshLearningHistory, loadStar50Members } from './modules/analyze.js';
import { loadChatSessions, sendFollowup } from './modules/chat.js';
import { loadDataLayer } from './modules/data_layer.js';
import { loadEvalPanel } from './modules/eval_panel.js';
import {
  loadVerdicts, filterVerdicts, fetchPriceRef, reviewVerdict, saveWindow,
  toggleVerdictDetail, reReviewVerdict, cancelReReview, gotoVerdictSession, openVerdictPanel,
} from './modules/verdict.js';

// ── Expose to global (for onclick handlers in HTML) ──
window._loadOverviewStats = loadOverviewStats;
window._refreshKBStatus = refreshKBStatus;
window._refreshKBManager = refreshKBManager;
window._buildKB = buildKB;
window._clearKB = clearKB;
window._searchKBKeyword = searchKBKeyword;
window._deleteKBKeyword = deleteKBKeyword;
window._browseCustomDir = browseCustomDir;
window._ingestCustomDir = ingestCustomDir;
window._ingestNews = ingestNews;
window._runKBQuery = runKBQuery;
window._runKlineTool = runKlineTool;
window._switchQueryMode = switchQueryMode;
window._dispatchQuery = dispatchQuery;
window._runPipelineQuery = runPipelineQuery;
window._analyzeNews = analyzeNews;
window._analyzeTopic = analyzeTopic;
window._refreshLearningHistory = refreshLearningHistory;
window._loadStar50Members = loadStar50Members;
window._loadChatSessions = loadChatSessions;
window._sendFollowup = sendFollowup;
window._loadDataLayer = loadDataLayer;
window._loadEvalPanel = loadEvalPanel;
window._loadVerdicts = loadVerdicts;
window._filterVerdicts = filterVerdicts;
window._fetchPriceRef = fetchPriceRef;
window._reviewVerdict = reviewVerdict;
window._saveWindow = saveWindow;
window._toggleVerdictDetail = toggleVerdictDetail;
window._reReviewVerdict = reReviewVerdict;
window._cancelReReview = cancelReReview;
window._gotoVerdictSession = gotoVerdictSession;
window._openVerdictPanel = openVerdictPanel;

// ── Global state ──
window._kbDocs = [];
window._kbBuilt = false;

// ── Navigation ──
document.querySelectorAll('.nav-item').forEach(el => {
  el.addEventListener('click', () => {
    document.querySelectorAll('.nav-item').forEach(n => n.classList.remove('active'));
    document.querySelectorAll('.panel').forEach(p => p.classList.remove('active'));
    el.classList.add('active');
    const panel = document.getElementById('panel-' + el.dataset.panel);
    if (panel) panel.classList.add('active');
    // Auto-refresh on panel switch
    if (el.dataset.panel === 'analyze') { refreshLearningHistory(); loadStar50Members(); }
    if (el.dataset.panel === 'overview') loadOverviewStats();
    if (el.dataset.panel === 'datalayer') loadDataLayer();
    if (el.dataset.panel === 'eval') loadEvalPanel();
    if (el.dataset.panel === 'verdict') loadVerdicts();
  });
});

// ── Init ──
apiGet('/api/config').then(d => {
  document.getElementById('modelInfo').textContent = `${d.llm_model} | ${d.embedding_model} | ${d.rerank_model}`;
  if (d.mock_mode) document.getElementById('mockBadge').classList.add('active');
  const kbs = d.kb_status || {};
  if (kbs.state === 'ready') {
    document.getElementById('kbBadge').querySelector('.dot').className = 'dot dot-ok';
    document.getElementById('kbStatus').textContent = `${kbs.doc_count} 篇文档`;
  } else if (kbs.state === 'failed') {
    document.getElementById('kbBadge').querySelector('.dot').className = 'dot dot-off';
    document.getElementById('kbStatus').textContent = '索引失败';
  }
  renderHealthBanners(d.kb_status, d.init_errors || []);
  refreshKBStatus();
  refreshKBManager();
  loadDirBrowser();
  initUploadZone();
  renderDocList([]);
}).catch(e => {
  console.error('[Init] Config load failed:', e);
  renderHealthBanners(null, [{ component: 'config', error: e.message, severity: 'critical' }]);
});

loadOverviewStats();
loadVerdicts();   // 台账是本地 JSON，顺手刷出侧栏「已到期待裁决」计数
initCollapsibleCards();
initQualityCollapsibles();
