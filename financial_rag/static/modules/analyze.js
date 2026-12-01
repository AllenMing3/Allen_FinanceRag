// FinRAG — analyze.js | News analysis + topic research + learning history
import { api, apiGet, showLoading, hideLoading } from './api.js';
import { toast, escHtml } from './ui.js';
import { verdictBadge, confidenceBadge, directionArrow, severityBar, sentimentPill, star50Magnitude } from './render.js';
import { renderHallucinationCard, renderKbSearchInfo, renderProvenance } from './quality.js';

// ── 判定依据（LLM 显式输出 reasoning；降级路径字段缺失时优雅降级）──

function renderVerdictBasis(s) {
  if (!s || !s.verdict) return '';
  let h = '';
  if (s.degraded) {
    h += '<div style="font-size:11px;color:var(--warn, #b45309);margin-bottom:8px">⚠️ 降级解析：仅展示真实解析出的字段，多维影响/严重度等结构化信息不完整</div>';
  }
  if (!s.verdict_reasoning && !s.confidence_reasoning) {
    return h + '<div style="font-size:11px;color:var(--text3);margin-bottom:10px">🧭 本次分析未提供结构化判定依据（降级路径）</div>';
  }
  h += '<div style="margin-bottom:12px;padding:8px 12px;background:var(--surface2);border-radius:var(--radius-sm);border-left:3px solid var(--accent);font-size:12px">';
  h += '<div style="font-weight:600;margin-bottom:4px">🧭 判定依据</div>';
  if (s.verdict_reasoning) h += `<div style="line-height:1.6">${escHtml(s.verdict_reasoning)}</div>`;
  if (s.confidence_reasoning) h += `<div style="color:var(--text2);margin-top:4px;font-size:11px">置信度依据：${escHtml(s.confidence_reasoning)}</div>`;
  h += '</div>';
  return h;
}

// ── 研判消耗摘要（耗时/重试/截断/校验警告 — 只保留影响“准”的信号）──

function renderAssessmentStats(stats) {
  if (!stats) return '';
  let h = '<div style="text-align:center;font-size:11px;color:var(--text3);margin-bottom:8px">';
  h += `⏱ ${((stats.elapsed_ms || 0) / 1000).toFixed(1)}s`;
  if (stats.attempts > 1) h += ` · <span style="color:var(--warn, #b45309)">🔁 重试 ${stats.attempts - 1} 次</span>`;
  if (stats.truncated) h += ' · <span style="color:var(--danger)">⚠️ 输出被截断(max_tokens)</span>';
  if (stats.input_truncated) h += ' · <span style="color:var(--warn, #b45309)">✂️ 输入超3000字已截断</span>';
  h += '</div>';
  const warns = stats.validation_warnings || [];
  if (warns.length) {
    h += '<div style="font-size:11px;color:var(--warn, #b45309);margin-bottom:8px;padding:6px 10px;background:var(--surface2);border-radius:var(--radius-sm)">';
    h += `🔍 输出校验警告 (${warns.length})：`;
    h += warns.map(w => `<div style="margin-top:2px">• ${escHtml(w)}</div>`).join('');
    h += '</div>';
  }
  return h;
}

// ── 科创50 影响温度（重大新闻才给指数幅度区间；非重大明说不做预测）──

function renderStar50Impact(d) {
  const m = d.materiality || null;
  const imp = d.star50_impact || null;
  const tr = d.judgment_trace || {};
  if (!m && !imp) return '';
  const mag = star50Magnitude(imp);
  const accent = mag ? mag.color : 'var(--border)';
  let h = `<div style="margin-bottom:12px;padding:10px 12px;background:var(--surface2);border-radius:var(--radius-sm);border-left:3px solid ${accent}">`;

  h += '<div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap;margin-bottom:6px">';
  h += '<span style="font-weight:600;font-size:13px">🌡 科创50 影响温度</span>';
  if (m && m.event_label) h += `<span style="font-size:10px;padding:1px 6px;border-radius:8px;background:var(--surface);border:1px solid var(--border);color:var(--accent)">${escHtml(m.event_label)}</span>`;
  if (m) {
    const mc = m.is_material ? 'var(--ok)' : 'var(--text3)';
    h += `<span style="font-size:10px;padding:1px 6px;border-radius:8px;background:var(--surface);border:1px solid var(--border);color:${mc}">${m.is_material ? '重大节点' : '非重大'} ${m.score}/${m.threshold}</span>`;
  }
  h += '</div>';

  if (!mag) {
    h += '<div style="font-size:12px;color:var(--text2);line-height:1.6">未达重大性门槛 → 只给方向与简析，不做指数幅度预测（小新闻不追求准确率，也不进复盘台账）</div>';
    h += renderMaterialityReasons(m);
    h += '</div>';
    return h;
  }

  const unit = imp.horizon_type === 'calendar' ? '自然日' : '交易日';
  h += '<div style="display:flex;align-items:baseline;gap:8px;flex-wrap:wrap">';
  h += `<span style="font-size:20px;font-weight:700;color:${mag.color}">${mag.text}</span>`;
  h += `<span style="font-size:11px;color:var(--text2)">${imp.horizon_days || '?'} ${unit}内 · ${escHtml(imp.index_name || '科创50')} <code>${escHtml(imp.index_code || '')}</code></span>`;
  h += confidenceBadge(imp.confidence);
  h += '</div>';

  if (imp.degraded) h += '<div style="font-size:11px;color:var(--warn, #b45309);margin-top:4px">⚠️ LLM 未给出可用幅度，仅用自研规则侧估算（降级）</div>';
  if (imp.basis) h += `<div style="font-size:12px;line-height:1.6;margin-top:6px">幅度依据：${escHtml(imp.basis)}</div>`;
  if (imp.transmission) h += `<div style="font-size:11px;color:var(--text2);margin-top:4px">传导：${escHtml(imp.transmission)}</div>`;

  const members = imp.exposed_members || [];
  if (members.length) {
    h += '<div style="display:flex;gap:6px;flex-wrap:wrap;margin-top:6px">';
    members.forEach(x => {
      h += `<span style="font-size:11px;padding:2px 8px;border-radius:10px;background:var(--surface);border:1px solid var(--border)">${escHtml(x.name || '')} <code>${escHtml(x.ts_code || '')}</code> <span style="color:var(--text3)">${x.weight_pct != null ? x.weight_pct + '%' : ''}</span></span>`;
    });
    h += '</div>';
  } else if ((tr.exposure || {}).industries?.length) {
    h += `<div style="font-size:11px;color:var(--text2);margin-top:6px">无个股直接命中，走板块传导：${escHtml(tr.exposure.industries.join('、'))}</div>`;
  }

  // 融合明细：KB 50% + （规则 50% / LLM 50%）50%，可逐项核对
  const mg = tr.magnitude || {};
  h += '<details style="margin-top:8px"><summary style="cursor:pointer;font-size:11px;color:var(--text3)">融合明细与重大性理由</summary>';
  h += '<div style="font-size:11px;color:var(--text2);line-height:1.7;margin-top:6px">';
  const fmt = r => Array.isArray(r) ? `${r[0]}% ~ ${r[1]}%` : '缺失';
  h += `<div>规则基线 ${fmt(mg.rule_range)} → KB 校准 ${fmt(mg.kb_range)}；LLM 预期 ${fmt(mg.llm_range)} → 自研侧 ${fmt(mg.self_range)} → <strong>融合 ${fmt(mg.fused_range)}</strong></div>`;
  h += `<div>系数：强度 ${mg.intensity_factor ?? '—'} · 暴露传导 ${mg.exposure_factor ?? '—'} · KB 佐证 ${mg.kb_factor ?? '—'}</div>`;
  const kb = tr.kb || {}, rule = tr.rule || {}, llm = tr.llm || {};
  h += `<div>置信度合成：KB 佐证 ${kb.score ?? '—'}×50% + （规则质量 ${rule.score ?? '—'}×50% + LLM ${llm.score ?? '—'}×50%）×50% = <strong>${tr.confidence_score ?? '—'}</strong> → ${escHtml(tr.confidence_fused || '')}</div>`;
  if (tr.contradiction) h += '<div style="color:var(--warn, #b45309)">⚠️ 知识库证据与新闻方向矛盾：置信度 -20（不翻转方向）</div>';
  h += '</div>';
  h += renderMaterialityReasons(m);
  h += '</details>';

  (imp.warnings || []).forEach(w => {
    h += `<div style="font-size:11px;color:var(--warn, #b45309);margin-top:4px">🔍 ${escHtml(w)}</div>`;
  });
  if (imp.magnitude_basis) h += `<div style="font-size:10px;color:var(--text3);margin-top:6px;line-height:1.5">⚖️ ${escHtml(imp.magnitude_basis)}</div>`;
  h += '</div>';
  return h;
}

function renderMaterialityReasons(m) {
  const reasons = (m && m.reasons) || [];
  if (!reasons.length) return '';
  let h = '<div style="font-size:11px;color:var(--text3);line-height:1.6;margin-top:6px">';
  reasons.forEach(r => { h += `<div>• ${escHtml(r)}</div>`; });
  return h + '</div>';
}

// ── 研判闭环：建档提示 + 验证窗口（到期去复盘页裁决）──

function renderVerdictRecord(d) {
  if (!d.verdict_id) {
    // 非重大新闻不建档：明说原因，不让用户以为闭环坏了
    return d.verdict_skipped
      ? `<div style="margin-bottom:12px;font-size:11px;color:var(--text3)">🎯 未进复盘台账：${escHtml(d.verdict_skipped)}</div>`
      : '';
  }
  const v = d.verification || {};
  const days = v.horizon_days || 5;
  const unit = v.horizon_type === 'calendar' ? '自然日' : '交易日';
  let h = '<div style="margin-bottom:12px;padding:8px 12px;background:var(--surface2);border-radius:var(--radius-sm);border-left:3px solid var(--warn, #f59e0b);font-size:12px">';
  h += `<div style="font-weight:600;margin-bottom:4px">🎯 已建档复盘 · ${days} ${unit}后验证（到期 ${escHtml(d.verdict_due_at || '')}）</div>`;
  h += v.criteria
    ? `<div style="line-height:1.6;color:var(--text2)">到期看：${escHtml(v.criteria)}</div>`
    : '<div style="color:var(--text3)">模型未给验证口径，可在复盘页补一句「到期看什么」</div>';
  if (v.source === 'default') h += '<div style="font-size:11px;color:var(--warn, #b45309);margin-top:4px">验证窗口为系统默认，可手动调整</div>';
  h += '<div style="margin-top:6px"><button class="vd-link" onclick="window._openVerdictPanel()">去研判复盘页裁决 →</button></div>';
  h += '</div>';
  return h;
}

// ── News analysis ──

export async function analyzeNews() {
  const text = document.getElementById('analyze-news-text')?.value.trim();
  if (!text) return;
  const query = document.getElementById('analyze-news-q')?.value.trim() || '';
  showLoading('analyze-news-loading');
  document.getElementById('analyze-news-result').innerHTML = '';
  const steps = ['① 抽取实体与指标...', '② 查询知识库...', '③ LLM 综合研判...', '④ 防幻觉校验...'];
  let stepIdx = 0;
  const loadingEl = document.querySelector('#analyze-news-loading p');
  if (loadingEl) loadingEl.textContent = steps[0];
  const progressTimer = setInterval(() => { stepIdx = Math.min(stepIdx + 1, steps.length - 1); if (loadingEl) loadingEl.textContent = steps[stepIdx]; }, 4000);
  try {
    const d = await api('/api/analyze/news', { text, query });
    const s = d.structured || {};
    let h = '<div style="margin-top:12px">';

    // Verdict
    h += `<div class="verdict-center">${verdictBadge(d.assessment)}${confidenceBadge(d.confidence)}</div>`;
    h += renderAssessmentStats(d.assessment_stats);
    if (d.saved_to_kb) h += `<div style="text-align:center;font-size:11px;color:var(--text3);margin-bottom:8px">💾 分析结论已存入知识库</div>`;
    h += renderStar50Impact(d);
    h += renderVerdictBasis(s);
    h += renderHallucinationCard(d.hallucination, { kbSearchInfo: d.kb_search_info, entities: d.entities });
    h += renderProvenance(d.provenance);
    h += renderVerdictRecord(d);

    // Multi-dim impact
    if (s.impact) {
      const dims = [
        { key: 'industry', icon: '🏢', label: '行业' }, { key: 'company', icon: '🏭', label: '公司' },
        { key: 'tech', icon: '⚡', label: '技术' }, { key: 'market', icon: '📈', label: '市场' }
      ];
      h += '<div class="impact-grid">';
      dims.forEach(dim => {
        const v = s.impact[dim.key] || {};
        h += `<div class="impact-card">
          <div class="impact-label">${dim.icon} ${dim.label} ${directionArrow(v.direction || 'neutral')}</div>
          <div class="impact-desc">${escHtml(v.summary || '')}</div>
        </div>`;
      });
      h += '</div>';
    }

    // Key signals
    if (s.key_signals && s.key_signals.length) {
      h += '<div class="signal-list"><div class="signal-header">🔔 关键信号</div>';
      s.key_signals.forEach(sig => {
        const typeColor = sig.type === 'positive' ? 'var(--ok)' : sig.type === 'negative' ? 'var(--danger)' : 'var(--text2)';
        h += `<div class="signal-item">
          <span style="flex-shrink:0">${severityBar(sig.severity)}</span>
          <span class="signal-text">${escHtml(sig.signal || '')}</span>
          <span class="signal-type" style="color:${typeColor}">${sig.type === 'positive' ? '▲' : sig.type === 'negative' ? '▼' : '●'}</span>
        </div>`;
        if (sig.evidence) h += `<div style="font-size:11px;color:var(--text3);padding:0 0 4px 26px">📎 原文依据：“${escHtml(sig.evidence)}”</div>`;
      });
      h += '</div>';
    }

    // Analysis text
    if (d.analysis) h += `<div class="answer-section" style="margin-bottom:12px"><h3>💡 综合分析</h3><div class="answer-text">${escHtml(d.analysis)}</div></div>`;

    // Extraction stats
    if (d.doc_type || d.entities || d.metrics) {
      h += '<div class="stats">';
      if (d.doc_type) h += `<div class="stat">文档类型 <strong>${escHtml(d.doc_type)}</strong></div>`;
      const ent = d.entities || {}, met = d.metrics || {};
      if (ent.companies?.length) h += `<div class="stat">公司 <strong>${ent.companies.map(c => escHtml(typeof c === 'string' ? c : c.name || c)).join(', ')}</strong></div>`;
      if (ent.persons?.length) h += `<div class="stat">人物 <strong>${ent.persons.map(p => escHtml(typeof p === 'string' ? p : p.name || p)).slice(0, 3).join(', ')}</strong></div>`;
      if (ent.ai_models?.length) h += `<div class="stat">AI模型 <strong>${ent.ai_models.map(m => escHtml(typeof m === 'string' ? m : m.name || m)).slice(0, 3).join(', ')}</strong></div>`;
      if (met.revenue) h += `<div class="stat">营收 <strong>${escHtml(String(met.revenue))}</strong></div>`;
      if (met.net_profit) h += `<div class="stat">净利润 <strong>${escHtml(String(met.net_profit))}</strong></div>`;
      h += '</div>';
    }

    // Risks + Watch
    if ((s.risks && s.risks.length) || (s.watch_next && s.watch_next.length)) {
      h += '<div class="risk-watch-grid">';
      if (s.risks && s.risks.length) {
        h += '<div class="risk-box"><div class="box-title">⚠️ 风险提示</div>';
        s.risks.forEach(r => { h += `<div class="box-item">• ${escHtml(r)}</div>`; });
        h += '</div>';
      }
      if (s.watch_next && s.watch_next.length) {
        h += '<div class="watch-box"><div class="box-title">👁️ 后续关注</div>';
        s.watch_next.forEach(w => { h += `<div class="box-item">• ${escHtml(w)}</div>`; });
        h += '</div>';
      }
      h += '</div>';
    }

    // KB retrieval & references (collapsed: counts by default, source text inside)
    h += renderKbSearchInfo(d.kb_search_info, d.kb_sources);

    h += '</div>';
    document.getElementById('analyze-news-result').innerHTML = h;
    if (d.saved_to_kb) refreshLearningHistory();
    if (d.verdict_id) window._loadVerdicts?.();   // 新建档立刻进台账，侧栏到期计数同步
    if (d.session_id) window._openChat?.(d.session_id);
  } catch (e) {
    document.getElementById('analyze-news-result').innerHTML = `<div style="margin-top:8px"><span class="tag tag-fail">Error</span> ${escHtml(e.message)}</div>`;
    toast('分析失败: ' + e.message, 'error');
  }
  clearInterval(progressTimer);
  hideLoading('analyze-news-loading');
}

// ── Topic research ──

export async function analyzeTopic() {
  const topic = document.getElementById('analyze-topic-input')?.value.trim();
  if (!topic) return;
  const maxNews = parseInt(document.getElementById('analyze-topic-count')?.value) || 20;
  showLoading('analyze-topic-loading');
  document.getElementById('analyze-topic-result').innerHTML = '';
  const steps = ['① 提取关键词...', '② 抓取新闻...', '③ 查询知识库...', '④ LLM 综合研判...'];
  let stepIdx = 0;
  const loadingEl = document.querySelector('#analyze-topic-loading p');
  const progressTimer = setInterval(() => { stepIdx = Math.min(stepIdx + 1, steps.length - 1); if (loadingEl) loadingEl.textContent = steps[stepIdx]; }, 5000);
  try {
    const d = await api('/api/analyze/topic', { topic, max_news: maxNews });
    const s = d.structured || {};
    let h = '<div style="margin-top:12px">';
    h += `<div class="verdict-center">${verdictBadge(d.assessment)}${confidenceBadge(d.confidence)}</div>`;
    h += renderAssessmentStats(d.assessment_stats);
    if (d.saved_to_kb) h += `<div style="text-align:center;font-size:11px;color:var(--text3);margin-bottom:8px">💾 研判结论已存入知识库</div>`;
    h += renderVerdictBasis(s);
    h += renderHallucinationCard(d.hallucination, { kbSearchInfo: d.kb_search_info, topic: d.topic });
    h += renderProvenance(d.provenance);

    // Stats
    const trendDir = s.sentiment_trend || 'mixed';
    h += `<div class="stats" style="margin-bottom:14px">
      <div class="stat">话题 <strong>${escHtml(d.topic)}</strong></div>
      <div class="stat">新闻 <strong>${d.news_count}</strong></div>
      <div class="stat">情绪趋势 ${directionArrow(trendDir)} <strong style="font-size:11px">${escHtml({ improving: '回暖', deteriorating: '恶化', stable: '稳定', mixed: '分化' }[trendDir] || trendDir)}</strong></div>
    </div>`;

    // Sub-topics
    if (s.sub_topics && s.sub_topics.length) {
      h += '<div style="margin-bottom:14px"><div style="font-size:13px;font-weight:600;margin-bottom:6px">🧩 子话题聚类</div><div style="display:flex;flex-wrap:wrap;gap:8px">';
      s.sub_topics.forEach(st => {
        const sentColor = st.sentiment === 'positive' ? 'var(--ok)' : st.sentiment === 'negative' ? 'var(--danger)' : 'var(--text2)';
        h += `<div style="padding:8px 12px;background:var(--surface2);border-radius:var(--radius-sm);border-left:3px solid ${sentColor};font-size:12px;min-width:140px">
          <div style="font-weight:600;margin-bottom:3px">${escHtml(st.name || '')} ${sentimentPill(st.sentiment)}</div>
          <div style="color:var(--text2);font-size:11px">${escHtml(st.summary || '')}</div>
          ${st.evidence ? `<div style="color:var(--text3);font-size:10px;margin-top:3px">📎 ${escHtml(st.evidence)}</div>` : ''}
        </div>`;
      });
      h += '</div></div>';
    }

    // Key players
    if (s.key_players && s.key_players.length) {
      h += '<div style="margin-bottom:14px"><div style="font-size:13px;font-weight:600;margin-bottom:6px">👤 关键玩家</div>';
      s.key_players.forEach(p => {
        h += `<div style="display:flex;align-items:center;gap:8px;padding:6px 10px;background:var(--surface2);border-radius:var(--radius-sm);font-size:12px;margin-bottom:3px">
          <span style="font-weight:600;min-width:80px">${escHtml(p.name || '')}</span>
          <span style="flex:1;color:var(--text2);font-size:11px">${escHtml(p.role || '')}</span>
          ${p.mentions ? `<span class="tag tag-info">${p.mentions}次提及</span>` : ''}
        </div>`;
      });
      h += '</div>';
    }

    if (d.analysis) h += `<div class="answer-section" style="margin-bottom:12px"><h3>💡 综合分析</h3><div class="answer-text">${escHtml(d.analysis)}</div></div>`;

    if (s.investment_implication) {
      h += `<div style="padding:10px;background:rgba(78,205,196,.05);border-radius:var(--radius-sm);border:1px solid rgba(78,205,196,.15);margin-bottom:12px">
        <div style="font-size:12px;font-weight:600;color:var(--accent);margin-bottom:4px">💰 投资启示</div>
        <div style="font-size:12px">${escHtml(s.investment_implication)}</div>
      </div>`;
    }

    if (s.contrarian_signals && s.contrarian_signals.length) {
      h += `<div style="padding:10px;background:rgba(245,158,11,.05);border-radius:var(--radius-sm);border:1px solid rgba(245,158,11,.15);margin-bottom:12px">
        <div style="font-size:12px;font-weight:600;color:#f59e0b;margin-bottom:4px">🔄 逆向信号</div>`;
      s.contrarian_signals.forEach(c => { h += `<div style="font-size:11px;padding:2px 0">• ${escHtml(c)}</div>`; });
      h += '</div>';
    }

    if (s.risks && s.risks.length) {
      h += `<div style="padding:10px;background:rgba(217,48,37,.04);border-radius:var(--radius-sm);border:1px solid rgba(217,48,37,.12);margin-bottom:12px">
        <div style="font-size:12px;font-weight:600;color:var(--danger);margin-bottom:4px">⚠️ 风险提示</div>`;
      s.risks.forEach(r => { h += `<div style="font-size:11px;padding:2px 0">• ${escHtml(r)}</div>`; });
      h += '</div>';
    }

    if (d.news && d.news.length) {
      h += `<div style="margin-top:10px;font-size:12px;color:var(--text3)">📰 相关新闻</div>`;
      d.news.forEach(n => { h += `<div class="news-item"><h4>${escHtml(n.title)}</h4><div class="meta">${escHtml(n.source)} · ${escHtml(n.publish_time)}</div></div>`; });
    }

    // KB references (collapsed: counts by default, source text inside)
    h += renderKbSearchInfo(d.kb_search_info, d.kb_sources);

    h += '</div>';
    document.getElementById('analyze-topic-result').innerHTML = h;
    if (d.saved_to_kb) refreshLearningHistory();
    if (d.session_id) window._openChat?.(d.session_id);
  } catch (e) {
    document.getElementById('analyze-topic-result').innerHTML = `<div style="margin-top:8px"><span class="tag tag-fail">Error</span> ${escHtml(e.message)}</div>`;
    toast('调研失败: ' + e.message, 'error');
  }
  clearInterval(progressTimer);
  hideLoading('analyze-topic-loading');
}

// ── Learning history ──

export async function refreshLearningHistory() {
  const container = document.getElementById('learningHistoryList');
  if (!container) return;
  try {
    const d = await apiGet('/api/kb/history');
    if (d.count === 0) {
      container.innerHTML = `<div class="empty-state" style="padding:16px">
        <div class="icon">🧠</div><p>尚未积累学习记录</p>
        <div class="hint">每次新闻解读或话题调研的结论会自动存入知识库</div>
      </div>`;
      return;
    }
    let h = `<div style="font-size:12px;color:var(--text2);margin-bottom:10px">已积累 <strong>${d.count}</strong> 条分析结论</div>`;
    for (const item of d.history) {
      const type = (item.analysis_type || '').startsWith('news') ? '📰 新闻解读' : '🔍 话题调研';
      const verdictColor = (item.assessment || '').includes('利好') ? '#0d8a3e' : (item.assessment || '').includes('利空') ? '#d93025' : 'var(--text2)';
      h += `<div class="history-item">
        <div class="history-header">
          <span class="history-topic">${type}：${escHtml(item.topic || '未知话题')}</span>
          <span class="history-verdict" style="color:${verdictColor}">${escHtml(item.assessment || '')}</span>
        </div>
        <div class="history-time">⏱️ ${escHtml(item.timestamp || '')}</div>
      </div>`;
    }
    container.innerHTML = h;
  } catch (e) {
    container.innerHTML = `<div style="color:var(--danger);font-size:12px">加载失败: ${escHtml(e.message)}</div>`;
  }
}

// ── 科创50 映射清单（本地近似资产，口径必须明示）──

export async function loadStar50Members() {
  const box = document.getElementById('star50MembersBox');
  if (!box) return;
  try {
    const d = await apiGet('/api/star50/members');
    const meta = d.meta || {}, members = d.members || [], w = d.weights || {};
    let h = '<div class="stats" style="margin-bottom:10px">';
    h += `<div class="stat">成分股 <strong>${d.count || members.length} 只</strong></div>`;
    h += `<div class="stat">单只权重 <strong>${d.weight_pct}%（等权近似）</strong></div>`;
    h += `<div class="stat">重大性门槛 <strong>${d.materiality_threshold} 分</strong></div>`;
    h += `<div class="stat">融合权重 <strong>KB ${(w.kb * 100) || 50}% / 自研+LLM ${(w.self * 100) || 50}%</strong></div>`;
    h += '</div>';
    if (!meta.authoritative) {
      h += `<div style="font-size:11px;color:var(--warn, #b45309);line-height:1.6;margin-bottom:6px">⚠️ ${escHtml(meta.membership_note || '清单非交易所官方最新，需人工核对')}</div>`;
    }
    if (meta.weight_note) {
      h += `<div style="font-size:11px;color:var(--text3);line-height:1.6;margin-bottom:6px">⚖️ ${escHtml(meta.weight_note)}</div>`;
    }
    const groups = {};
    members.forEach(m => { const k = m.industry || '其他'; (groups[k] = groups[k] || []).push(m); });
    Object.keys(groups).sort().forEach(k => {
      h += `<div style="margin-top:8px"><div style="font-size:11px;font-weight:600;color:var(--text2);margin-bottom:4px">${escHtml(k)} · ${groups[k].length} 只</div>`;
      h += '<div style="display:flex;gap:6px;flex-wrap:wrap">';
      groups[k].forEach(m => {
        h += `<span style="font-size:11px;padding:2px 8px;border-radius:10px;background:var(--surface2);border:1px solid var(--border)">${escHtml(m.name || '')} <code>${escHtml(m.ts_code || '')}</code></span>`;
      });
      h += '</div></div>';
    });
    box.innerHTML = h;
  } catch (e) {
    box.innerHTML = `<div style="color:var(--danger);font-size:12px">清单加载失败: ${escHtml(e.message)}</div>`;
  }
}
