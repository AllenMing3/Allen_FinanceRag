// FinRAG — quality.js | 可信度与参考资料渲染（默认只讲人话，技术明细折叠）
//
// 产品目标：好用 + 信息准。默认视图只回答两件事：
//   1) 这条结论可信度如何（高/中/低）
//   2) 哪些数字/说法没核实上（必须显式列出，不能藏）
// 逐层得分、计分公式、检索诊断等技术细节全部收进折叠区，仅排查时展开。
import { escHtml, scoreColor } from './ui.js';

const LAYER_NAMES = {
  L1_source_grounding: '来源锚定', L2_numerical_fidelity: '数值一致',
  L3_citation_integrity: '引用完整', L4_structure_compliance: '结构规范',
};

// 风险 → 用户语言：低风险 = 可信度高
const CRED_MAP = {
  low: ['高', 'var(--ok)'], medium: ['中', 'var(--warn)'], high: ['低', 'var(--danger)'],
};

// 显式未校验（ReliabilityService skipped 契约）：未校验 ≠ 0 分，必须可区分
const SKIP_REASONS = { empty_answer: '无输出文本', no_sources: '无检索来源' };
const SKIPPED_BADGE = '<span class="fuq-badge" style="color:var(--text3);border-color:var(--border);background:var(--surface2)">⚪ 未校验</span>';

// ── Guard 层得分条（评分卡与追问详情共用）──

export function renderGuardLayers(hal) {
  if (!hal || !hal.layers || !Object.keys(hal.layers).length) return '';
  let h = '<div class="qs-layers">';
  for (const [key, val] of Object.entries(hal.layers)) {
    const label = LAYER_NAMES[key] || key;
    const lp = ((val.score || 0) * 100).toFixed(0);
    const c = scoreColor(val.score || 0);
    h += `<div class="qs-layer"><div class="qs-layer-name">${label}</div><div class="qs-layer-bar"><div class="qs-layer-bar-fill" style="width:${lp}%;background:${c}"></div></div><div class="qs-layer-score" style="color:${c}">${lp}%</div></div>`;
  }
  h += '</div>';
  return h;
}

// ── 可信度摘要（新闻解读 / 话题调研 / 知识库查询 / 深度调研共用）──
// 默认只展示：可信度等级 + 未核实的具体条目；技术明细折叠。

function collectIssues(hal) {
  if (!hal) return [];
  const layers = hal.layers || {};
  const issues = [];
  const l1 = layers.L1_source_grounding;
  if (l1 && l1.unanchored && l1.unanchored.length) {
    issues.push({ text: `${l1.unanchored.length} 句为模型推理，无直接来源支撑`, detail: l1.unanchored });
  }
  const l2 = layers.L2_numerical_fidelity;
  if (l2 && l2.unmatched && l2.unmatched.length) {
    issues.push({ text: `数字在来源中无法核实：${l2.unmatched.join('、')}` });
  }
  const l3 = layers.L3_citation_integrity;
  if (l3 && l3.invalid > 0) {
    issues.push({ text: `${l3.invalid} 处 [N] 引用指向不存在的来源` });
  }
  return issues;
}

function renderIssues(hal) {
  const issues = collectIssues(hal);
  if (!issues.length) return '';
  let h = '<div style="margin:2px 0 8px;font-size:12px;color:var(--warn);line-height:1.6">';
  issues.forEach(it => {
    h += `<div>⚠️ ${escHtml(it.text)}</div>`;
    (it.detail || []).slice(0, 3).forEach(s => {
      h += `<div style="color:var(--text3);padding-left:18px;font-size:11px">· ${escHtml(String(s).slice(0, 80))}</div>`;
    });
  });
  h += '</div>';
  return h;
}

// 技术明细折叠：层得分条 + 计分解释 + 知识补充建议（供排查，不占默认视线）
function renderCredibilityDetails(hal, ctx = {}) {
  if (!hal || !hal.layers || !Object.keys(hal.layers).length) return '';
  let h = '<div data-collapsible="true" style="margin-top:8px;border-top:1px dashed var(--border)">';
  h += '<div class="collapsible-header" style="padding:6px 0;cursor:pointer;display:flex;justify-content:space-between;align-items:center;font-size:11px;color:var(--text2);font-weight:600"><span>🔬 校验明细（技术）</span><span class="collapse-arrow">▶</span></div>';
  h += '<div class="collapsible-body" style="display:none;font-size:11px;color:var(--text2)">';
  h += renderGuardLayers(hal);
  h += renderScoreExplain(hal);
  h += renderScoreSuggestions(hal, ctx);
  h += '</div></div>';
  return h;
}

export function renderCredibility(hal, ctx = {}) {
  if (!hal) return '';
  if (hal.skipped) {
    const reason = SKIP_REASONS[hal.skip_reason] || hal.skip_reason || '';
    return `<div class="quality-scorecard" style="margin-bottom:14px"><div class="qs-top" style="grid-template-columns:1fr">
      <div class="qs-cell"><div class="qs-label">可信度</div><div class="qs-value" style="font-size:14px;color:var(--text3)">⚪ 未校验${reason ? `（${escHtml(reason)}）` : ''}</div></div>
    </div></div>`;
  }
  const [label, color] = CRED_MAP[hal.risk] || ['—', 'var(--text3)'];
  const issues = collectIssues(hal);
  let h = '<div class="quality-scorecard" style="margin-bottom:14px">';
  h += `<div class="qs-top" style="grid-template-columns:1fr">
    <div class="qs-cell"><div class="qs-label">可信度</div><div class="qs-value" style="color:${color}">${label}<span style="font-size:12px;color:var(--text2);font-weight:400"> · ${issues.length ? `${issues.length} 项未核实` : '未发现无法核实的内容'}</span></div></div>
  </div>`;
  h += renderIssues(hal);
  h += renderCredibilityDetails(hal, ctx);
  h += '</div>';
  return h;
}

// 兼容旧调用名（analyze.js 两处仍在用）
export function renderHallucinationCard(hal, ctx = {}) {
  return renderCredibility(hal, ctx);
}

// ── 计分解释（确定性规则，与 guard/reflector.py 的权重/阈值保持一致）──

const LAYER_WEIGHTS_PCT = {
  L1_source_grounding: '41.7', L2_numerical_fidelity: '25',
  L3_citation_integrity: '16.7', L4_structure_compliance: '16.7',
};

function renderScoreExplain(hal) {
  const layers = hal.layers || {};
  let h = `<div style="margin-bottom:8px;line-height:1.6">总分 = 四层加权平均（来源锚定 ${LAYER_WEIGHTS_PCT.L1_source_grounding}% · 数值一致 ${LAYER_WEIGHTS_PCT.L2_numerical_fidelity}% · 引用完整 ${LAYER_WEIGHTS_PCT.L3_citation_integrity}% · 结构规范 ${LAYER_WEIGHTS_PCT.L4_structure_compliance}%）。<strong>≥60% 判"通过"</strong>。风险分级：≥80% 且无未锚定句 = 低；≥60% 且未锚定≤2句 = 中；其余 = 高。</div>`;

  const l1 = layers.L1_source_grounding;
  if (l1) {
    h += `<div style="margin-bottom:6px"><strong>来源锚定 ${((l1.score || 0) * 100).toFixed(0)}%</strong> = 有来源支撑的句子 ÷ 总句数（${l1.anchored || 0}/${l1.total || 0}）。每句与新闻/知识库做分词重叠比对，重叠率≥30% 记为有支撑。`;
    if (l1.unanchored && l1.unanchored.length) {
      h += '<div style="color:var(--warn);margin-top:3px">无直接支撑的句子（多为模型推理）：</div>';
      l1.unanchored.forEach(s => { h += `<div style="color:var(--text3);padding-left:8px">· ${escHtml(s)}</div>`; });
    }
    h += '</div>';
  }

  const l2 = layers.L2_numerical_fidelity;
  if (l2) {
    h += `<div style="margin-bottom:6px"><strong>数值一致 ${((l2.score || 0) * 100).toFixed(0)}%</strong> = 能在来源中核实的数字 ÷ 数字总数（${l2.verified || 0}/${l2.total || 0}）。`;
    if (l2.unmatched && l2.unmatched.length) {
      h += `<div style="color:var(--warn);margin-top:3px">对不上的数字：<strong>${l2.unmatched.map(escHtml).join('、')}</strong></div>`;
    }
    h += '</div>';
  }

  const l3 = layers.L3_citation_integrity;
  if (l3) {
    h += `<div style="margin-bottom:6px"><strong>引用完整 ${((l3.score || 0) * 100).toFixed(0)}%</strong>：`;
    if (l3.citations_found > 0) {
      h += `有效引用 ÷ 引用总数（${l3.valid || 0}/${l3.citations_found}）。`;
    } else {
      h += `深度分析不强制 [N] 引用标记，${l3.has_text_reference ? '检测到文字引用表述，计 80%' : '未检测到引用表述，计 60%'}。`;
    }
    h += '</div>';
  }

  const l4 = layers.L4_structure_compliance;
  if (l4) {
    h += `<div style="margin-bottom:6px"><strong>结构规范 ${((l4.score || 0) * 100).toFixed(0)}%</strong> = 命中的期望段落 ÷ 4（关键信号/影响分析/风险提示/后续关注），命中≥2段额外加 20%（封顶 100%）。`;
    if (l4.missing_sections && l4.missing_sections.length) {
      h += `<div style="color:var(--warn);margin-top:3px">缺失段落：${l4.missing_sections.map(escHtml).join('、')}</div>`;
    }
    h += '</div>';
  }
  return h;
}

// ── 低分归因与知识补充建议（纯确定性推导，不调 LLM）──

export function renderScoreSuggestions(hal, ctx = {}) {
  const tips = [];
  const info = ctx.kbSearchInfo;
  const companies = (ctx.entities || {}).companies || [];
  const firstCompany = companies.length ? (typeof companies[0] === 'string' ? companies[0] : companies[0].name || '') : '';
  const subject = ctx.topic || firstCompany || '本话题';

  if (info) {
    if (!info.kb_built) {
      tips.push('知识库尚未构建，本次分析完全没有背景资料支撑。请在「数据管理」导入文档并构建索引。');
    } else if ((info.total_results || 0) === 0) {
      tips.push(`知识库检索不到与「${subject}」相关的背景资料，结论只能依赖输入内容本身。建议导入相关公司/行业文档。`);
    } else if ((info.above_threshold || 0) === 0) {
      tips.push(`检索到 ${info.total_results} 条资料但相关度全部低于阈值 ${info.threshold || 0.4}，未被采纳。可补充与「${subject}」更直接相关的文档。`);
    }
  }

  const l2 = (hal.layers || {}).L2_numerical_fidelity;
  if (l2 && l2.unmatched && l2.unmatched.length) {
    tips.push(`以下数字在新闻与知识库中均无法核实：${l2.unmatched.join('、')}。可能是模型推算，补充含这些数据的原始资料可提升可信度。`);
  }
  const l1 = (hal.layers || {}).L1_source_grounding;
  if (l1 && l1.unanchored && l1.unanchored.length) {
    tips.push(`有 ${l1.unanchored.length} 句分析找不到直接来源支撑（明细见上），属于模型推理，建议人工复核或补充佐证资料。`);
  }

  if (!tips.length) return '';
  let h = '<div style="margin-top:8px;padding-top:6px;border-top:1px dashed var(--border)"><strong>🧩 低分原因与可补充的知识</strong>';
  tips.forEach(t => { h += `<div style="margin-top:3px;line-height:1.5">💡 ${escHtml(t)}</div>`; });
  h += '</div>';
  return h;
}

// ── 结论出处（一句话：参考了什么 / 是否降级 / 时间）──

const PATH_LABELS = {
  llm_json: 'LLM 结构化分析', llm_freetext: 'LLM 降级分析（自由文本解析）',
  llm_failed: 'LLM 分析失败', rule: '规则研判（无 LLM）', no_llm: '基础摘要（无 LLM）',
};

export function renderProvenance(prov) {
  if (!prov || !Object.keys(prov).length) return '';
  const kbHits = prov.kb_hits || 0;
  let h = '<div style="margin-bottom:12px;font-size:11px;color:var(--text3)">';
  if (kbHits > 0) {
    const docs = (prov.kb_documents || []).slice(0, 3).map(escHtml).join('、');
    h += `📚 参考知识库 ${kbHits} 条${docs ? `（${docs}）` : ''}`;
  } else {
    h += '<span style="color:var(--warn)">⚠️ 未参考知识库背景，仅基于输入内容</span>';
  }
  if (prov.path && prov.path !== 'llm_json') {
    h += ` · ⚠️ ${escHtml(PATH_LABELS[prov.path] || '降级生成')}`;
  }
  if (prov.generated_at) h += ` · ${escHtml(prov.generated_at)}`;
  h += '</div>';
  return h;
}

// ── 可信度徽章（追问质量条 / 历史消息）──

export function guardBadge(hal) {
  if (!hal) return '';
  if (hal.skipped) return SKIPPED_BADGE;
  const [label, color] = CRED_MAP[hal.risk] || ['—', 'var(--text3)'];
  return `<span class="fuq-badge" style="color:${color};border-color:${color}44;background:${color}14">🛡️ 可信度 ${label}</span>`;
}

// 历史消息只存了 risk + score 摘要（无完整 layers），用轻量徽章还原
export function guardBadgeLite(risk, score) {
  if (!risk) return '';
  if (risk === 'skipped') return SKIPPED_BADGE;
  const [label, color] = CRED_MAP[risk] || ['—', 'var(--text3)'];
  return `<span class="fuq-badge fuq-badge-sm" style="color:${color};border-color:${color}44;background:${color}14">🛡️ 可信度 ${label}</span>`;
}

// ── 回答引用的证据（1-based 编号，与回答中的 [N] 引用对齐）──

export function renderSources(sources) {
  if (!sources || !sources.length) {
    return '<div class="fuq-empty">本次回答未引用知识库证据（基于案件档案与模型知识生成）</div>';
  }
  let h = '<div class="fuq-sources">';
  sources.forEach((s, i) => {
    const text = s.text || '';
    h += `<div class="fuq-source">
      <span class="fuq-src-idx">[${i + 1}]</span>
      <div class="fuq-src-body">
        <div class="fuq-src-text">${escHtml(text.slice(0, 220))}${text.length > 220 ? '…' : ''}</div>
        <div class="fuq-src-meta"><span>📄 ${escHtml(s.source || '知识库')}</span></div>
      </div>
    </div>`;
  });
  h += '</div>';
  return h;
}

// ── 知识库参考资料（折叠：默认只显示参考了几条，展开看原文）──
// opts.showSourceList=false 用于追问场景（证据已在回答下方单独列出，避免重复）。

export function renderKbSearchInfo(info, sources, opts = {}) {
  if (!info) return '';
  const showSourceList = opts.showSourceList !== false;
  const srcCount = (sources || []).length;
  const rawCount = info.total_results || 0;
  const statusIcon = srcCount > 0 ? '✅' : (info.kb_built ? '⚠️' : '❌');
  let h = '<div data-collapsible="true" style="margin-top:12px;border:1px solid var(--border);border-radius:var(--radius-sm);overflow:hidden">';
  h += '<div class="collapsible-header" style="padding:8px 12px;cursor:pointer;display:flex;justify-content:space-between;align-items:center;background:var(--surface2);font-size:12px;font-weight:600">';
  h += `<span>${statusIcon} 知识库参考：${srcCount} 条${srcCount === 0 && rawCount > 0 ? `（${rawCount} 条检索结果相关度不足，未采纳）` : ''}</span>`;
  h += '<span class="collapse-arrow">▶</span>';
  h += '</div>';
  h += '<div class="collapsible-body" style="padding:8px 12px;font-size:11px;color:var(--text2);display:none">';

  // 参考资料原文（证据在折叠里，不占默认视线）
  if (showSourceList && srcCount) {
    sources.forEach((s, i) => {
      const text = s.text || '';
      h += `<div style="margin-bottom:6px"><strong>[${i + 1}]</strong> ${escHtml(text.slice(0, 180))}${text.length > 180 ? '…' : ''}<span style="color:var(--text3)"> · ${escHtml(s.source || '知识库')}</span></div>`;
    });
  }
  h += `<div style="margin-bottom:4px"><strong>检索词:</strong> ${escHtml((info.query || '').slice(0, 100))}</div>`;

  // KB status
  if (!info.kb_built) {
    h += `<div style="color:var(--danger)">❌ ${escHtml(info.reason || 'KB 未构建，请先导入数据并构建索引')}</div>`;
  } else if (info.reason) {
    h += `<div style="color:var(--danger)">❌ ${escHtml(info.reason)}</div>`;
  } else if (rawCount === 0) {
    h += '<div style="color:var(--text3)">💡 检索无结果。可能原因：KB 中没有相关内容，或检索词与 KB 文档重叠度低</div>';
  } else if ((info.above_threshold || 0) === 0) {
    h += `<div style="color:var(--warn)">💡 ${rawCount} 条结果相关度均低于阈值，未被采纳。可补充与该话题更直接的文档</div>`;
  }
  h += '</div></div>';
  return h;
}

// ── 追问质量条（开卷追问专属）──
// 折叠态一眼看到：可信度 / 引用来源数 / 耗时；展开看证据 + 未核实项 + 校验明细。
export function renderFollowupQuality(d) {
  if (!d || (!d.hallucination && !d.sources && !d.context_trace)) return '';
  const hal = d.hallucination;
  const srcCount = (d.sources || []).length;
  const secs = d.elapsed_ms ? (d.elapsed_ms / 1000).toFixed(1) : null;

  let h = '<div class="fu-quality" data-collapsible="true">';
  h += '<div class="collapsible-header fu-quality-header">';
  h += '<span class="fuq-badges">';
  h += guardBadge(hal);
  h += `<span class="fuq-badge fuq-badge-neutral">📚 ${srcCount} 来源</span>`;
  if (secs) h += `<span class="fuq-badge fuq-badge-neutral">⏱ ${secs}s</span>`;
  h += '</span>';
  h += '<span class="fuq-expand">参考资料与校验 <span class="collapse-arrow">▶</span></span>';
  h += '</div>';

  h += '<div class="collapsible-body fu-quality-body">';
  h += renderIssues(hal);
  h += `<div class="fuq-section-title">📚 回答引用的证据 (${srcCount})</div>`;
  h += renderSources(d.sources);
  h += renderCredibilityDetails(hal, { kbSearchInfo: d.kb_search_info });
  h += renderKbSearchInfo(d.kb_search_info, d.sources, { showSourceList: false });
  h += '</div></div>';
  return h;
}

// ── 通用折叠面板点击委托 ──
// 修复历史遗留：.collapsible-header / .collapsible-body 结构此前没有任何点击处理器，
// KB 检索诊断面板渲染后永远无法展开。这里用事件委托统一接管（含动态插入的追问质量条）。
export function initQualityCollapsibles() {
  document.addEventListener('click', (e) => {
    const header = e.target.closest('.collapsible-header');
    if (!header) return;
    const body = header.nextElementSibling;
    if (!body || !body.classList.contains('collapsible-body')) return;
    const open = body.style.display !== 'none';
    body.style.display = open ? 'none' : 'block';
    const arrow = header.querySelector('.collapse-arrow');
    if (arrow) arrow.textContent = open ? '▶' : '▼';
    header.classList.toggle('open', !open);
  });
}