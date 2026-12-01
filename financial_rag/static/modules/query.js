// FinRAG — query.js | RAG query + Pipeline + K-line analysis
import { api, showLoading, hideLoading } from './api.js';
import { toast, escHtml, rankClass } from './ui.js';
import { renderCredibility } from './quality.js';

let _queryMode = 'kb';  // 'kb' | 'pipeline'

// ── Render: Retrieval sources ──
function renderSources(retrieval) {
  if (!retrieval?.length) return '';
  let h = `<div class="result-section">
    <div class="result-section-header"><span class="section-icon">📄</span> 知识库来源 <span class="section-count">${retrieval.length}</span></div>`;
  retrieval.forEach((r, i) => {
    h += `<div class="source-result">
      <div class="source-rank ${rankClass(r.score)}">${i + 1}</div>
      <div class="source-body">
        <div class="text">${escHtml(r.text)}</div>
        ${r.source ? `<div class="meta"><span>来源: ${escHtml(r.source)}</span></div>` : ''}
      </div>
    </div>`;
  });
  h += '</div>';
  return h;
}

// ── KB Query ──

export async function runKBQuery() {
  const q = document.getElementById('query-input')?.value.trim();
  if (!q) return;
  if (!window._kbBuilt && !(window._kbDocs?.length)) {
    toast('请先构建知识库', 'warning');
    return;
  }
  showLoading('query-loading');
  document.getElementById('query-result').innerHTML = '';
  try {
    const topK = parseInt(document.getElementById('query-topk')?.value) || 5;
    const d = await api('/api/kb-query', { query: q, top_k: topK });
    let h = '';

    // ── 1. Answer (most important) ──
    if (d.answer) {
      h += `<div class="answer-section"><h3>💡 回答</h3><div class="answer-text">${escHtml(d.answer)}</div></div>`;
    }

    // ── 2. Retrieval sources ──
    h += renderSources(d.retrieval);

    // ── 3. News context ──
    if (d.news_context && d.news_context.length) {
      h += `<div class="result-section">
        <div class="result-section-header"><span class="section-icon">📰</span> 相关新闻 <span class="section-count">${d.news_context.length}</span></div>`;
      d.news_context.forEach(n => {
        h += `<div class="news-item"><h4>${escHtml(n.title)}</h4><div class="meta">${escHtml(n.source)} · ${escHtml(n.publish_time)}</div></div>`;
      });
      h += '</div>';
    }

    // ── 4. 可信度 + 未核实项（默认只讲人话，技术明细在折叠里）──
    h += renderCredibility(d.hallucination);

    document.getElementById('query-result').innerHTML = h;
    const qcEl = document.getElementById('queryCount');
    if (qcEl) qcEl.textContent = (parseInt(qcEl.textContent) || 0) + 1;
  } catch (e) {
    document.getElementById('query-result').innerHTML = `<div class="card"><span class="tag tag-fail">Error</span> ${escHtml(e.message)}</div>`;
    toast('查询失败: ' + e.message, 'error');
  }
  hideLoading('query-loading');
}

// ── Mode switch ──

export function switchQueryMode(mode) {
  _queryMode = mode;
  const toggle = document.getElementById('query-mode-toggle');
  if (toggle) {
    toggle.querySelectorAll('label').forEach(l => {
      l.classList.toggle('active', l.dataset.mode === mode);
    });
  }
  // Show/hide pipeline info card
  const info = document.getElementById('pipeline-info');
  if (info) info.style.display = mode === 'pipeline' ? '' : 'none';
  // Show/hide mode-specific inputs
  document.querySelectorAll('.kb-option').forEach(el => {
    el.style.display = mode === 'kb' ? '' : 'none';
  });
  document.querySelectorAll('.pipeline-option').forEach(el => {
    el.style.display = mode === 'pipeline' ? '' : 'none';
  });
  // Update placeholder
  const input = document.getElementById('query-input');
  if (input) {
    input.placeholder = mode === 'pipeline'
      ? '输入调研话题，如：AI芯片行业最新动态'
      : '输入你的问题，如：商汤科技2024年营收多少？';
  }
  // Update flow hint
  const hint = document.getElementById('query-flow-hint');
  if (hint) {
    if (mode === 'pipeline') {
      hint.innerHTML =
        '<span class="fh-step">① 输入话题</span>' +
        '<span class="fh-arrow">→</span>' +
        '<span class="fh-step">② 系统自动抓新闻 + AI 深度分析</span>' +
        '<span class="fh-arrow">→</span>' +
        '<span class="fh-step">③ 生成结构化报告（带事实核查）</span>';
    } else {
      hint.innerHTML =
        '<span class="fh-step">① 输入问题</span>' +
        '<span class="fh-arrow">→</span>' +
        '<span class="fh-step">② 系统从知识库匹配答案</span>' +
        '<span class="fh-arrow">→</span>' +
        '<span class="fh-step">③ 点击查看来源原文</span>';
    }
  }
}

export function dispatchQuery() {
  if (_queryMode === 'pipeline') runPipelineQuery();
  else runKBQuery();
}

// ── Pipeline query ──

export async function runPipelineQuery() {
  const q = document.getElementById('query-input')?.value.trim();
  if (!q) return;
  showLoading('query-loading');
  document.getElementById('query-result').innerHTML = '';
  try {
    const template = document.getElementById('pipeline-template')?.value || 'quick';
    const maxFetch = parseInt(document.getElementById('pipeline-max-fetch')?.value) || 10;
    const d = await api('/api/pipeline', { query: q, template, max_fetch: maxFetch, verbose: false });
    let h = '';

    // ── 1. 总耗时（阶段明细不再打扰用户）──
    h += `<div style="font-size:11px;color:var(--text3);margin-bottom:10px">⏱ 总耗时 ${(d.total_ms / 1000).toFixed(1)}s</div>`;

    // ── 2. Final output (most important) ──
    if (d.final_output) {
      h += `<div class="answer-section"><h3>💡 调研结果</h3><div class="answer-text">${escHtml(d.final_output)}</div></div>`;
    }

    // ── 3. 可信度 + 未核实项 ──
    h += renderCredibility(d.hallucination);

    // ── 4. Errors ──
    if (d.errors && d.errors.length) {
      h += `<div class="card" style="border-left:3px solid var(--danger)"><strong>⚠ 调研过程提示:</strong><ul style="margin:8px 0;padding-left:20px;font-size:12px">`;
      d.errors.forEach(e => { h += `<li>${escHtml(typeof e === 'string' ? e : JSON.stringify(e))}</li>`; });
      h += '</ul></div>';
    }

    document.getElementById('query-result').innerHTML = h;
    const qcEl = document.getElementById('queryCount');
    if (qcEl) qcEl.textContent = (parseInt(qcEl.textContent) || 0) + 1;
  } catch (e) {
    document.getElementById('query-result').innerHTML = `<div class="card"><span class="tag tag-fail">Error</span> ${escHtml(e.message)}</div>`;
    toast('深度调研失败: ' + e.message, 'error');
  }
  hideLoading('query-loading');
}

// ── K-line analysis ──

export async function runKlineTool() {
  const q = document.getElementById('tool-kline-q')?.value.trim();
  if (!q) return;
  const resultDiv = document.getElementById('tool-kline-result');
  resultDiv.innerHTML = '<span style="color:var(--text2)">分析中...</span>';
  try {
    const d = await api('/api/kline', {
      query: q,
      days: parseInt(document.getElementById('tool-kline-days')?.value) || 60,
      period: document.getElementById('tool-kline-period')?.value || 'daily',
    });
    if (d.error) { resultDiv.innerHTML = `<span class="tag tag-fail">${escHtml(d.error)}</span>`; return; }
    const s = d.stats || {}, ind = d.indicators || {};
    const chgColor = (s.period_change_pct || 0) >= 0 ? 'var(--ok)' : 'var(--danger)';
    let h = `<div class="kline-stats">
      <div class="kline-stat-card"><div class="label">名称</div><div class="value" style="font-size:13px">${escHtml(d.name)}</div></div>
      <div class="kline-stat-card"><div class="label">代码</div><div class="value" style="font-size:12px">${escHtml(d.ts_code)}</div></div>
      <div class="kline-stat-card"><div class="label">收盘</div><div class="value">${s.latest_close || '-'}</div></div>
      <div class="kline-stat-card"><div class="label">涨跌</div><div class="value" style="color:${chgColor}">${s.period_change_pct || '-'}%</div></div>
    </div>`;
    if (ind.macd || ind.rsi || ind.bollinger || ind.kdj) {
      h += '<div class="kline-stats">';
      if (ind.macd) h += `<div class="kline-stat-card"><div class="label">MACD</div><div class="value" style="font-size:12px">${ind.macd.signal}</div></div>`;
      if (ind.rsi) h += `<div class="kline-stat-card"><div class="label">RSI</div><div class="value">${ind.rsi.value}</div><div class="label">${ind.rsi.signal}</div></div>`;
      if (ind.kdj) h += `<div class="kline-stat-card"><div class="label">KDJ</div><div class="value" style="font-size:12px">${ind.kdj.signal}</div></div>`;
      if (ind.bollinger) h += `<div class="kline-stat-card"><div class="label">布林</div><div class="value" style="font-size:12px">${ind.bollinger.position}</div></div>`;
      h += '</div>';
    }
    if (d.analysis) h += `<div style="margin-top:12px;padding:12px;background:var(--surface2);border-radius:var(--radius-sm);font-size:13px;line-height:1.7;white-space:pre-wrap">${escHtml(d.analysis)}</div>`;
    resultDiv.innerHTML = h;
  } catch (e) {
    resultDiv.innerHTML = `<span class="tag tag-fail">${escHtml(e.message)}</span>`;
    toast('K线分析失败: ' + e.message, 'error');
  }
}
