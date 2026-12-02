// FinRAG — verdict.js | 研判复盘台账：验证窗口 · 行情参考 · 人工裁决
// 行情涨跌只作证据，判对/判错由人裁决；「无法判定」不进命中率分母。
import { api, apiGet, showLoading, hideLoading } from './api.js';
import { toast, escHtml, emptyState } from './ui.js';
import { verdictBadge, confidenceBadge, star50Chip } from './render.js';

let _status = 'all';
let _entries = [];
const _busy = new Set();        // 在途请求守卫：防重复点击
const _detailOpen = new Set();  // 展开的原文/会话详情
const _reReview = new Set();    // 已裁决但用户点了「改判」

const REVIEW_MAP = {
  correct: ['✅ 判对', 'var(--ok)'],
  wrong: ['❌ 判错', 'var(--danger)'],
  inconclusive: ['🤷 无法判定', 'var(--text2)'],
};
const STATUS_MAP = { pending: '窗口内', due: '已到期待裁决', reviewed: '已裁决' };
const MARKET_MAP = { A: 'A股', HK: '港股', UNLISTED: '未上市', UNKNOWN: '未识别标的' };

// ── 加载与筛选 ──

export async function loadVerdicts(status) {
  if (status) _status = status;
  const listEl = document.getElementById('verdictList');
  if (!listEl) return;
  showLoading('verdict-loading');
  try {
    const d = await apiGet(`/api/verdicts?status=${_status}&limit=100`);
    _entries = d.entries || [];
    const summary = d.summary || {};
    renderSummary(summary);
    document.querySelectorAll('.vd-filter').forEach(b => {
      b.classList.toggle('active', b.dataset.status === _status);
    });
    const dueEl = document.getElementById('verdictDueCount');
    if (dueEl) dueEl.textContent = summary.due || 0;
    listEl.innerHTML = _entries.length
      ? _entries.map(renderCard).join('')
      : emptyState('🎯', _status === 'all' ? '台账还没有研判记录' : '该状态下没有记录',
        '在「深度分析」解读一条重大新闻，结论会自动建档并给出验证窗口（非重大不建档）');
  } catch (e) {
    listEl.innerHTML = `<div class="vd-price-na">❌ 读取台账失败：${escHtml(e.message)}</div>`;
    toast('读取研判台账失败: ' + e.message, 'error');
  } finally {
    hideLoading('verdict-loading');
  }
}

export function filterVerdicts(status) { loadVerdicts(status); }

function renderSummary(s) {
  const el = document.getElementById('verdictSummary');
  if (!el) return;
  const rate = s.hit_rate == null ? '—' : `${(s.hit_rate * 100).toFixed(0)}%`;
  const rateSub = s.hit_rate == null ? '尚无明确裁决' : `${s.correct || 0}/${(s.correct || 0) + (s.wrong || 0)} 明确裁决`;
  el.innerHTML = `
    <div class="vd-chip">研判总数<strong>${s.total || 0}</strong></div>
    <div class="vd-chip vd-chip-due">已到期待裁决<strong>${s.due || 0}</strong></div>
    <div class="vd-chip">窗口内<strong>${s.pending || 0}</strong></div>
    <div class="vd-chip vd-chip-ok">判对<strong>${s.correct || 0}</strong></div>
    <div class="vd-chip vd-chip-bad">判错<strong>${s.wrong || 0}</strong></div>
    <div class="vd-chip">无法判定<strong>${s.inconclusive || 0}</strong></div>
    <div class="vd-chip vd-chip-rate">命中率<strong>${rate}</strong><span class="vd-chip-sub">${rateSub}</span></div>`;
}

// ── 单条卡片 ──

function renderCard(e) {
  const v = e.verification || {};
  const days = v.horizon_days || 5;
  const unit = v.horizon_type === 'calendar' ? '自然日' : '交易日';
  const reviewed = !!e.review;
  const left = e.days_left || 0;
  const leftTxt = reviewed ? '' : left > 0
    ? ` · <span class="vd-due-left">还剩 ${left} 天</span>`
    : ` · <span class="vd-due-left">已到期 ${-left} 天</span>`;

  let h = `<div class="vd-card ${e.status === 'due' ? 'vd-card-due' : ''} ${reviewed ? 'vd-card-reviewed' : ''}">`;
  h += '<div class="vd-head">';
  h += verdictBadge(e.verdict) + confidenceBadge(e.confidence);
  h += star50Chip(e.star50_impact);   // 当时给的科创50 预期幅度（非实测）
  h += `<span class="vd-title">${escHtml(e.topic || '新闻研判')}</span>`;
  h += `<span class="vd-status vd-status-${e.status}">${STATUS_MAP[e.status] || e.status}</span>`;
  h += '</div>';

  h += `<div class="vd-meta">研判于 ${escHtml(e.created_at || '')} · 验证窗口 <strong>${days} ${unit}</strong>`;
  h += ` · 到期 <code>${escHtml(e.due_at || '')}</code>${e.due_is_estimate ? '（交易日近似）' : ''}${leftTxt}`;
  h += ` · 标的 ${escHtml(e.target_name || '无明确标的')}`;
  if (e.ts_code) h += ` <code>${escHtml(e.ts_code)}</code>`;
  h += ` <span style="color:var(--text3)">[${MARKET_MAP[e.market] || e.market}]</span>`;
  if (e.degraded) h += ' · <span style="color:var(--warn)">降级解析</span>';
  if (e.materiality && e.materiality.score != null) {
    h += ` · 重大性 <strong>${e.materiality.score}/${e.materiality.threshold}</strong>`;
    if (e.materiality.event_label) h += `（${escHtml(e.materiality.event_label)}）`;
  }
  if (e.next_node && e.next_node.in_days) {
    const nu = e.next_node.horizon_type === 'calendar' ? '自然日' : '交易日';
    h += ` · 下一节点 <strong>${e.next_node.in_days} ${nu}后</strong>`;
    if (e.next_node.event) h += `（${escHtml(e.next_node.event)}）`;
  }
  h += '</div>';

  // 验证口径：到期看什么才算兑现
  h += '<div class="vd-criteria"><div class="vd-criteria-label">🎯 到期验证口径</div>';
  h += v.criteria
    ? escHtml(v.criteria)
    : '<span class="vd-criteria-empty">模型未给具体口径，可在下方补一句「到期看什么」</span>';
  if (v.source === 'default') h += '<div class="vd-chip-sub" style="margin-top:4px">窗口为系统默认（模型未给），建议按事件落地节奏调整</div>';
  if (v.source === 'user') h += '<div class="vd-chip-sub" style="margin-top:4px">窗口/口径已由你手动调整</div>';
  h += '</div>';

  if (e.verdict_reasoning) h += `<div class="vd-reason">🧭 ${escHtml(e.verdict_reasoning)}</div>`;
  h += renderPrice(e);
  h += renderReview(e, reviewed);
  if (!reviewed) h += renderWindowForm(e, v, days);
  h += renderDetail(e);
  h += '</div>';
  return h;
}

function renderPrice(e) {
  const p = e.price_ref;
  const canFetch = e.market === 'A' && !!e.ts_code;
  let h = `<div class="vd-price" id="vd-price-${e.id}">`;
  if (p && p.available) {
    const up = (p.change_pct || 0) > 0;
    const sign = up ? '+' : '';
    h += '<div class="vd-price-head">📈 行情参考（研判日 → 最新交易日）';
    h += `<span class="vd-price-num ${up ? 'vd-price-up' : 'vd-price-down'}">${sign}${p.change_pct}%</span>`;
    if (p.direction_match === true) h += '<span class="vd-match">方向一致 · 仅参考</span>';
    else if (p.direction_match === false) h += '<span class="vd-match">方向不一致 · 仅参考</span>';
    h += '</div>';
    h += `<div class="vd-price-detail">${escHtml(p.base_date || '')} 收盘 ${p.base_close} → ${escHtml(p.last_date || '')} 收盘 ${p.last_close}`;
    h += ` · 真实覆盖 ${p.trading_days_covered} 个交易日（窗口 ${p.horizon_days}）`;
    if ((p.trading_days_covered || 0) < (p.horizon_days || 0)) h += ' · <span style="color:var(--warn)">窗口尚未走完</span>';
    h += ` · 拉取于 ${escHtml(p.fetched_at || '')}</div>`;
    h += `<div class="vd-price-detail">⚖️ ${escHtml(p.note || '行情仅供参考，不等于判断对错')}</div>`;
    if (canFetch) h += `<button class="btn btn-secondary btn-xs" style="margin-top:6px" onclick="window._fetchPriceRef('${e.id}')">刷新行情</button>`;
  } else {
    const reason = p ? (p.reason || '行情不可用') : marketReason(e);
    h += `<div class="vd-price-head">📈 行情参考 <span class="vd-price-na">${p ? '不可用' : '尚未拉取'}</span></div>`;
    h += `<div class="vd-price-na">${escHtml(reason)}</div>`;
    if (canFetch) h += `<button class="btn btn-secondary btn-xs" style="margin-top:6px" onclick="window._fetchPriceRef('${e.id}')">${p ? '重试拉取' : '拉取涨跌幅参考'}</button>`;
  }
  h += '</div>';
  return h;
}

function marketReason(e) {
  if (e.market === 'UNLISTED') return `${e.target_name || '标的'}未上市，无行情可核对`;
  if (e.market === 'HK') return '港股标的，当前行情源（Tushare 日线）不覆盖';
  if (!e.target_name) return '无明确验证标的，无法拉取行情';
  return '未能识别标的证券代码，无行情可核对';
}

function renderReview(e, reviewed) {
  let h = '<div class="vd-review">';
  if (reviewed && !_reReview.has(e.id)) {
    const [label, color] = REVIEW_MAP[e.review.human_verdict] || ['已裁决', 'var(--text2)'];
    h += `<div class="vd-review-done">人工裁决：<span class="vd-review-verdict" style="color:${color}">${label}</span>`;
    h += ` <button class="vd-toggle" onclick="window._reReviewVerdict('${e.id}')">改判</button></div>`;
    if (e.review.note) h += `<div class="vd-review-note">📝 ${escHtml(e.review.note)}</div>`;
    h += `<div class="vd-review-time">裁决于 ${escHtml(e.review.reviewed_at || '')}</div>`;
  } else {
    if (reviewed) h += '<div class="vd-chip-sub" style="margin-bottom:6px">改判会覆盖原裁决，命中率随之重算</div>';
    else if (e.status === 'pending') h += '<div class="vd-chip-sub" style="margin-bottom:6px">窗口未走完，提前裁决也会计入命中率</div>';
    h += `<div class="vd-actions"><input class="input vd-note-input" id="vd-note-${e.id}" placeholder="裁决备注（可选）：兑现了什么 / 为什么判错" />`;
    h += `<button class="btn btn-secondary btn-xs" onclick="window._reviewVerdict('${e.id}','correct')">✅ 判对</button>`;
    h += `<button class="btn btn-secondary btn-xs" onclick="window._reviewVerdict('${e.id}','wrong')">❌ 判错</button>`;
    h += `<button class="btn btn-secondary btn-xs" onclick="window._reviewVerdict('${e.id}','inconclusive')">🤷 无法判定</button>`;
    if (reviewed) h += `<button class="vd-toggle" onclick="window._cancelReReview('${e.id}')">取消</button>`;
    h += '</div>';
  }
  h += '</div>';
  return h;
}

function renderWindowForm(e, v, days) {
  let h = '<div class="vd-form">';
  h += '<span class="vd-form-label">改窗口</span>';
  h += `<input class="input vd-days" type="number" min="1" max="60" id="vd-days-${e.id}" value="${days}" />`;
  h += `<select class="input vd-type" id="vd-type-${e.id}">`;
  h += `<option value="trading"${v.horizon_type !== 'calendar' ? ' selected' : ''}>交易日</option>`;
  h += `<option value="calendar"${v.horizon_type === 'calendar' ? ' selected' : ''}>自然日</option></select>`;
  h += `<input class="input vd-criteria-input" id="vd-criteria-${e.id}" placeholder="到期看什么才算兑现" value="${escHtml(v.criteria || '')}" />`;
  h += `<button class="btn btn-secondary btn-xs" onclick="window._saveWindow('${e.id}')">保存并重算到期日</button>`;
  h += '</div>';
  if (e.window_edited && e.original_verification) {
    const o = e.original_verification;
    h += `<div class="vd-original">原窗口：${o.horizon_days} ${o.horizon_type === 'calendar' ? '自然日' : '交易日'}`;
    h += o.criteria ? ` · 口径「${escHtml(o.criteria)}」` : ' · 无口径';
    h += '（留证，不覆盖）</div>';
  }
  return h;
}

function renderDetail(e) {
  const open = _detailOpen.has(e.id);
  let h = `<button class="vd-toggle" style="margin-top:8px" onclick="window._toggleVerdictDetail('${e.id}')">${open ? '▾ 收起原文与会话' : '▸ 查看新闻原文与会话'}</button>`;
  if (!open) return h;
  h += '<div class="vd-detail">';
  if (e.session_id) {
    h += `<button class="vd-link" onclick="window._gotoVerdictSession('${e.session_id}')">💬 回看原会话并继续追问</button>`;
    h += `<div class="vd-chip-sub" style="margin:4px 0 6px">session <code>${escHtml(e.session_id)}</code></div>`;
  } else {
    h += '<div class="vd-chip-sub" style="margin-bottom:6px">该研判未关联会话</div>';
  }
  h += `<div class="vd-excerpt">${escHtml(e.news_excerpt || '（无原文摘要）')}</div>`;
  h += '</div>';
  return h;
}

// ── 动作 ──

async function _run(id, fn, busyMsg) {
  if (_busy.has(id)) return;
  _busy.add(id);
  if (busyMsg) toast(busyMsg, 'info');
  try {
    await fn();
    await loadVerdicts();
  } catch (e) {
    toast(e.message, 'error');
  } finally {
    _busy.delete(id);
  }
}

export function fetchPriceRef(id) {
  const box = document.getElementById('vd-price-' + id);
  if (box) box.innerHTML = '<div class="vd-busy">⏳ 正在拉取研判日至今的行情...</div>';
  return _run(id, async () => {
    const d = await api(`/api/verdicts/${id}/price-ref`, {});
    const p = d.price_ref || {};
    toast(p.available ? `行情参考已更新：${p.change_pct > 0 ? '+' : ''}${p.change_pct}%` : (p.reason || '行情不可用'),
      p.available ? 'success' : 'info');
  });
}

export function reviewVerdict(id, humanVerdict) {
  const note = document.getElementById('vd-note-' + id)?.value.trim() || '';
  return _run(id, async () => {
    await api(`/api/verdicts/${id}/review`, { human_verdict: humanVerdict, note });
    _reReview.delete(id);
    const [label] = REVIEW_MAP[humanVerdict] || ['已裁决'];
    toast(`裁决已记录：${label}`, 'success');
  });
}

export function saveWindow(id) {
  const days = parseInt(document.getElementById('vd-days-' + id)?.value, 10);
  const type = document.getElementById('vd-type-' + id)?.value || 'trading';
  const criteria = document.getElementById('vd-criteria-' + id)?.value.trim() || '';
  if (!days || days < 1 || days > 60) return toast('窗口天数须为 1-60 的整数', 'error');
  return _run(id, async () => {
    const d = await api(`/api/verdicts/${id}/window`, { horizon_days: days, horizon_type: type, criteria });
    toast(`窗口已更新，到期日 ${(d.entry || {}).due_at || ''}`, 'success');
  });
}

export function toggleVerdictDetail(id) {
  if (_detailOpen.has(id)) _detailOpen.delete(id); else _detailOpen.add(id);
  _rerender();
}

export function reReviewVerdict(id) { _reReview.add(id); _rerender(); }
export function cancelReReview(id) { _reReview.delete(id); _rerender(); }

function _rerender() {
  const el = document.getElementById('verdictList');
  if (el && _entries.length) el.innerHTML = _entries.map(renderCard).join('');
}

export function gotoVerdictSession(sessionId) {
  const nav = document.querySelector('.nav-item[data-panel="analyze"]');
  if (nav) nav.click();
  if (window._openChat) window._openChat(sessionId);
  else toast('会话入口未就绪', 'error');
}

// 供新闻结果页一键跳到复盘台账
export function openVerdictPanel() {
  const nav = document.querySelector('.nav-item[data-panel="verdict"]');
  if (nav) nav.click();
}