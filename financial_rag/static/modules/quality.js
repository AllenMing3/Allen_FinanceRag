// FinRAG — quality.js | 可信度与参考资料组件（Vue）
//
// 产品目标：好用 + 信息准。默认视图只回答两件事：
//   1) 这条结论可信度如何（高/中/低）
//   2) 哪些数字/说法没核实上（必须显式列出，不能藏）
// 逐层得分、计分公式、检索诊断等技术细节全部收进折叠区，仅排查时展开。
import { scoreColor } from './render.js';

const { ref, computed } = Vue;

export const LAYER_NAMES = {
  L1_source_grounding: '来源锚定', L2_numerical_fidelity: '数值一致',
  L3_citation_integrity: '引用完整', L4_structure_compliance: '结构规范',
};

// 风险 → 用户语言：低风险 = 可信度高（hex 供徽章拼 alpha 后缀）
export const CRED_MAP = {
  low: ['高', '#6bcb77'], medium: ['中', '#ffd93d'], high: ['低', '#ff6b6b'],
};

// 显式未校验（ReliabilityService skipped 契约）：未校验 ≠ 0 分，必须可区分
const SKIP_REASONS = { empty_answer: '无输出文本', no_sources: '无检索来源' };

// ── 未核实项收集（纯数据）──

export function collectIssues(hal) {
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

// ── Guard 层得分条（评分卡与追问详情共用）──

export const GuardLayers = {
  props: { hal: Object },
  setup(props) {
    const rows = computed(() => Object.entries((props.hal && props.hal.layers) || {}).map(([key, val]) => ({
      key,
      label: LAYER_NAMES[key] || key,
      pct: ((val.score || 0) * 100).toFixed(0),
      color: scoreColor(val.score || 0),
    })));
    return { rows };
  },
  template: `
  <div v-if="rows.length" class="qs-layers">
    <div v-for="r in rows" :key="r.key" class="qs-layer">
      <div class="qs-layer-name">{{ r.label }}</div>
      <div class="qs-layer-bar"><div class="qs-layer-bar-fill" :style="{ width: r.pct + '%', background: r.color }"></div></div>
      <div class="qs-layer-score" :style="{ color: r.color }">{{ r.pct }}%</div>
    </div>
  </div>`,
};

// ── 未核实项列表 ──

export const IssueList = {
  props: { hal: Object },
  setup(props) {
    const issues = computed(() => collectIssues(props.hal));
    return { issues };
  },
  template: `
  <div v-if="issues.length" style="margin:2px 0 8px;font-size:12px;color:var(--warn);line-height:1.6">
    <div v-for="(it, i) in issues" :key="i">
      <div>⚠️ {{ it.text }}</div>
      <div v-for="(s, j) in (it.detail || []).slice(0, 3)" :key="j" style="color:var(--text3);padding-left:18px;font-size:11px">· {{ String(s).slice(0, 80) }}</div>
    </div>
  </div>`,
};

// ── 计分解释（确定性规则，与 guard/reflector.py 的权重/阈值保持一致）──

export const ScoreExplain = {
  props: { hal: Object },
  setup(props) {
    const layers = computed(() => (props.hal && props.hal.layers) || {});
    const pct = (v) => ((v || 0) * 100).toFixed(0);
    return { layers, pct };
  },
  template: `
  <div style="margin-bottom:8px;line-height:1.6">总分 = 四层加权平均（来源锚定 41.7% · 数值一致 25% · 引用完整 16.7% · 结构规范 16.7%）。<strong>≥60% 判"通过"</strong>。风险分级：≥80% 且无未锚定句 = 低；≥60% 且未锚定≤2句 = 中；其余 = 高。</div>
  <div v-if="layers.L1_source_grounding" style="margin-bottom:6px">
    <strong>来源锚定 {{ pct(layers.L1_source_grounding.score) }}%</strong> = 有来源支撑的句子 ÷ 总句数（{{ layers.L1_source_grounding.anchored || 0 }}/{{ layers.L1_source_grounding.total || 0 }}）。每句与新闻/知识库做分词重叠比对，重叠率≥30% 记为有支撑。
    <template v-if="(layers.L1_source_grounding.unanchored || []).length">
      <div style="color:var(--warn);margin-top:3px">无直接支撑的句子（多为模型推理）：</div>
      <div v-for="(s, i) in layers.L1_source_grounding.unanchored" :key="i" style="color:var(--text3);padding-left:8px">· {{ s }}</div>
    </template>
  </div>
  <div v-if="layers.L2_numerical_fidelity" style="margin-bottom:6px">
    <strong>数值一致 {{ pct(layers.L2_numerical_fidelity.score) }}%</strong> = 能在来源中核实的数字 ÷ 数字总数（{{ layers.L2_numerical_fidelity.verified || 0 }}/{{ layers.L2_numerical_fidelity.total || 0 }}）。
    <div v-if="(layers.L2_numerical_fidelity.unmatched || []).length" style="color:var(--warn);margin-top:3px">对不上的数字：<strong>{{ layers.L2_numerical_fidelity.unmatched.join('、') }}</strong></div>
  </div>
  <div v-if="layers.L3_citation_integrity" style="margin-bottom:6px">
    <strong>引用完整 {{ pct(layers.L3_citation_integrity.score) }}%</strong>：
    <template v-if="layers.L3_citation_integrity.citations_found > 0">有效引用 ÷ 引用总数（{{ layers.L3_citation_integrity.valid || 0 }}/{{ layers.L3_citation_integrity.citations_found }}）。</template>
    <template v-else>深度分析不强制 [N] 引用标记，{{ layers.L3_citation_integrity.has_text_reference ? '检测到文字引用表述，计 80%' : '未检测到引用表述，计 60%' }}。</template>
  </div>
  <div v-if="layers.L4_structure_compliance" style="margin-bottom:6px">
    <strong>结构规范 {{ pct(layers.L4_structure_compliance.score) }}%</strong> = 命中的期望段落 ÷ 4（关键信号/影响分析/风险提示/后续关注），命中≥2段额外加 20%（封顶 100%）。
    <div v-if="(layers.L4_structure_compliance.missing_sections || []).length" style="color:var(--warn);margin-top:3px">缺失段落：{{ layers.L4_structure_compliance.missing_sections.join('、') }}</div>
  </div>`,
};

// ── 低分归因与知识补充建议（纯确定性推导，不调 LLM）──

export const ScoreSuggestions = {
  props: { hal: Object, ctx: Object },
  setup(props) {
    const tips = computed(() => {
      const out = [];
      const hal = props.hal || {};
      const ctx = props.ctx || {};
      const info = ctx.kbSearchInfo;
      const companies = (ctx.entities || {}).companies || [];
      const firstCompany = companies.length ? (typeof companies[0] === 'string' ? companies[0] : companies[0].name || '') : '';
      const subject = ctx.topic || firstCompany || '本话题';
      if (info) {
        if (!info.kb_built) {
          out.push('知识库尚未构建，本次分析完全没有背景资料支撑。请在「数据管理」导入文档并构建索引。');
        } else if ((info.total_results || 0) === 0) {
          out.push(`知识库检索不到与「${subject}」相关的背景资料，结论只能依赖输入内容本身。建议导入相关公司/行业文档。`);
        } else if ((info.above_threshold || 0) === 0) {
          out.push(`检索到 ${info.total_results} 条资料但相关度全部低于阈值 ${info.threshold || 0.4}，未被采纳。可补充与「${subject}」更直接相关的文档。`);
        }
      }
      const l2 = (hal.layers || {}).L2_numerical_fidelity;
      if (l2 && l2.unmatched && l2.unmatched.length) {
        out.push(`以下数字在新闻与知识库中均无法核实：${l2.unmatched.join('、')}。可能是模型推算，补充含这些数据的原始资料可提升可信度。`);
      }
      const l1 = (hal.layers || {}).L1_source_grounding;
      if (l1 && l1.unanchored && l1.unanchored.length) {
        out.push(`有 ${l1.unanchored.length} 句分析找不到直接来源支撑（明细见上），属于模型推理，建议人工复核或补充佐证资料。`);
      }
      return out;
    });
    return { tips };
  },
  template: `
  <div v-if="tips.length" style="margin-top:8px;padding-top:6px;border-top:1px dashed var(--border)">
    <strong>🧩 低分原因与可补充的知识</strong>
    <div v-for="(t, i) in tips" :key="i" style="margin-top:3px;line-height:1.5">💡 {{ t }}</div>
  </div>`,
};

// ── 技术明细折叠（层得分条 + 计分解释 + 建议）──

export const CredibilityDetails = {
  props: { hal: Object, ctx: Object },
  setup() { return { open: ref(false) }; },
  template: `
  <div v-if="hal && hal.layers && Object.keys(hal.layers).length" style="margin-top:8px;border-top:1px dashed var(--border)">
    <div class="collapsible-header" :class="{ open }" style="padding:6px 0;cursor:pointer;display:flex;justify-content:space-between;align-items:center;font-size:11px;color:var(--text2);font-weight:600" @click="open = !open">
      <span>🔬 校验明细（技术）</span><span class="collapse-arrow">{{ open ? '▼' : '▶' }}</span>
    </div>
    <div v-show="open" class="collapsible-body" style="font-size:11px;color:var(--text2)">
      <guard-layers :hal="hal"></guard-layers>
      <score-explain :hal="hal"></score-explain>
      <score-suggestions :hal="hal" :ctx="ctx || {}"></score-suggestions>
    </div>
  </div>`,
};

// ── 可信度摘要卡（知识库查询 / 深度调研共用）──

export const CredibilityCard = {
  props: { hal: Object, ctx: Object },
  setup(props) {
    const cred = computed(() => CRED_MAP[(props.hal || {}).risk] || ['—', 'var(--text3)']);
    const issues = computed(() => collectIssues(props.hal));
    const skipReason = computed(() => {
      const h = props.hal || {};
      return SKIP_REASONS[h.skip_reason] || h.skip_reason || '';
    });
    return { cred, issues, skipReason };
  },
  template: `
  <div v-if="hal" class="quality-scorecard" style="margin-bottom:14px">
    <div v-if="hal.skipped" class="qs-top" style="grid-template-columns:1fr">
      <div class="qs-cell"><div class="qs-label">可信度</div><div class="qs-value" style="font-size:14px;color:var(--text3)">⚪ 未校验<template v-if="skipReason">（{{ skipReason }}）</template></div></div>
    </div>
    <template v-else>
      <div class="qs-top" style="grid-template-columns:1fr">
        <div class="qs-cell"><div class="qs-label">可信度</div><div class="qs-value" :style="{ color: cred[1] }">{{ cred[0] }}<span style="font-size:12px;color:var(--text2);font-weight:400"> · {{ issues.length ? issues.length + ' 项未核实' : '未发现无法核实的内容' }}</span></div></div>
      </div>
      <issue-list :hal="hal"></issue-list>
      <credibility-details :hal="hal" :ctx="ctx || {}"></credibility-details>
    </template>
  </div>`,
};

// ── 结论出处（一句话：参考了什么 / 是否降级 / 时间）──

const PATH_LABELS = {
  llm_json: 'LLM 结构化分析', llm_freetext: 'LLM 降级分析（自由文本解析）',
  llm_failed: 'LLM 分析失败', rule: '规则研判（无 LLM）', no_llm: '基础摘要（无 LLM）',
};

export const ProvenanceNote = {
  props: { prov: Object },
  setup(props) {
    const kbHits = computed(() => (props.prov || {}).kb_hits || 0);
    const docs = computed(() => ((props.prov || {}).kb_documents || []).slice(0, 3).join('、'));
    const pathLabel = computed(() => {
      const p = (props.prov || {}).path;
      return p && p !== 'llm_json' ? (PATH_LABELS[p] || '降级生成') : '';
    });
    const hasContent = computed(() => props.prov && Object.keys(props.prov).length > 0);
    return { kbHits, docs, pathLabel, hasContent };
  },
  template: `
  <div v-if="hasContent" style="margin-bottom:12px;font-size:11px;color:var(--text3)">
    <template v-if="kbHits > 0">📚 参考知识库 {{ kbHits }} 条<template v-if="docs">（{{ docs }}）</template></template>
    <span v-else style="color:var(--warn)">⚠️ 未参考知识库背景，仅基于输入内容</span>
    <template v-if="pathLabel"> · ⚠️ {{ pathLabel }}</template>
    <template v-if="prov.generated_at"> · {{ prov.generated_at }}</template>
  </div>`,
};

// ── 可信度徽章（追问质量条 / 历史消息）──

export const GuardBadge = {
  props: { hal: Object },
  setup(props) {
    const meta = computed(() => CRED_MAP[(props.hal || {}).risk] || ['—', 'var(--text3)']);
    return { meta };
  },
  template: `
  <span v-if="hal">
    <span v-if="hal.skipped" class="fuq-badge" style="color:var(--text3);border-color:var(--border);background:var(--surface2)">⚪ 未校验</span>
    <span v-else class="fuq-badge" :style="{ color: meta[1], borderColor: meta[1]+'44', background: meta[1]+'14' }">🛡️ 可信度 {{ meta[0] }}</span>
  </span>`,
};

// 历史消息只存了 risk + score 摘要（无完整 layers），用轻量徽章还原
export const GuardBadgeLite = {
  props: { risk: String },
  setup(props) {
    const meta = computed(() => CRED_MAP[props.risk] || ['—', 'var(--text3)']);
    return { meta };
  },
  template: `
  <span v-if="risk">
    <span v-if="risk === 'skipped'" class="fuq-badge" style="color:var(--text3);border-color:var(--border);background:var(--surface2)">⚪ 未校验</span>
    <span v-else class="fuq-badge fuq-badge-sm" :style="{ color: meta[1], borderColor: meta[1]+'44', background: meta[1]+'14' }">🛡️ 可信度 {{ meta[0] }}</span>
  </span>`,
};

// ── 回答引用的证据（1-based 编号，与回答中的 [N] 引用对齐）──

export const EvidenceSources = {
  props: { sources: Array },
  template: `
  <div v-if="!(sources || []).length" class="fuq-empty">本次回答未引用知识库证据（基于案件档案与模型知识生成）</div>
  <div v-else class="fuq-sources">
    <div v-for="(s, i) in sources" :key="i" class="fuq-source">
      <span class="fuq-src-idx">[{{ i + 1 }}]</span>
      <div class="fuq-src-body">
        <div class="fuq-src-text">{{ (s.text || '').slice(0, 220) }}{{ (s.text || '').length > 220 ? '…' : '' }}</div>
        <div class="fuq-src-meta"><span>📄 {{ s.source || '知识库' }}</span></div>
      </div>
    </div>
  </div>`,
};

// ── 知识库参考资料（折叠：默认只显示参考了几条，展开看原文）──
// showSourceList=false 用于追问场景（证据已在回答下方单独列出，避免重复）。

export const KbRefPanel = {
  props: { info: Object, sources: Array, showSourceList: { type: Boolean, default: true } },
  setup(props) {
    const open = ref(false);
    const srcCount = computed(() => (props.sources || []).length);
    const rawCount = computed(() => (props.info || {}).total_results || 0);
    const statusIcon = computed(() => srcCount.value > 0 ? '✅' : ((props.info || {}).kb_built ? '⚠️' : '❌'));
    return { open, srcCount, rawCount, statusIcon };
  },
  template: `
  <div v-if="info" style="margin-top:12px;border:1px solid var(--border);border-radius:var(--radius-sm);overflow:hidden">
    <div class="collapsible-header" :class="{ open }" style="padding:8px 12px;cursor:pointer;display:flex;justify-content:space-between;align-items:center;background:var(--surface2);font-size:12px;font-weight:600" @click="open = !open">
      <span>{{ statusIcon }} 知识库参考：{{ srcCount }} 条<template v-if="srcCount === 0 && rawCount > 0">（{{ rawCount }} 条检索结果相关度不足，未采纳）</template></span>
      <span class="collapse-arrow">{{ open ? '▼' : '▶' }}</span>
    </div>
    <div v-show="open" class="collapsible-body" style="padding:8px 12px;font-size:11px;color:var(--text2)">
      <template v-if="showSourceList && srcCount">
        <div v-for="(s, i) in sources" :key="i" style="margin-bottom:6px">
          <strong>[{{ i + 1 }}]</strong> {{ (s.text || '').slice(0, 180) }}{{ (s.text || '').length > 180 ? '…' : '' }}<span style="color:var(--text3)"> · {{ s.source || '知识库' }}</span>
        </div>
      </template>
      <div style="margin-bottom:4px"><strong>检索词:</strong> {{ (info.query || '').slice(0, 100) }}</div>
      <div v-if="!info.kb_built" style="color:var(--danger)">❌ {{ info.reason || 'KB 未构建，请先导入数据并构建索引' }}</div>
      <div v-else-if="info.reason" style="color:var(--danger)">❌ {{ info.reason }}</div>
      <div v-else-if="rawCount === 0" style="color:var(--text3)">💡 检索无结果。可能原因：KB 中没有相关内容，或检索词与 KB 文档重叠度低</div>
      <div v-else-if="(info.above_threshold || 0) === 0" style="color:var(--warn)">💡 {{ rawCount }} 条结果相关度均低于阈值，未被采纳。可补充与该话题更直接的文档</div>
    </div>
  </div>`,
};

// ── 追问质量条（开卷追问专属）──
// 折叠态一眼看到：可信度 / 引用来源数 / 耗时；展开看证据 + 未核实项 + 校验明细。

export const FollowupQuality = {
  props: { d: Object },
  setup(props) {
    const open = ref(false);
    const visible = computed(() => props.d && (props.d.hallucination || props.d.sources || props.d.context_trace));
    const srcCount = computed(() => ((props.d || {}).sources || []).length);
    const secs = computed(() => (props.d || {}).elapsed_ms ? ((props.d || {}).elapsed_ms / 1000).toFixed(1) : null);
    return { open, visible, srcCount, secs };
  },
  template: `
  <div v-if="visible" class="fu-quality">
    <div class="collapsible-header fu-quality-header" :class="{ open }" @click="open = !open">
      <span class="fuq-badges">
        <guard-badge :hal="d.hallucination"></guard-badge>
        <span class="fuq-badge fuq-badge-neutral">📚 {{ srcCount }} 来源</span>
        <span v-if="secs" class="fuq-badge fuq-badge-neutral">⏱ {{ secs }}s</span>
      </span>
      <span class="fuq-expand">参考资料与校验 <span class="collapse-arrow">{{ open ? '▼' : '▶' }}</span></span>
    </div>
    <div v-show="open" class="collapsible-body fu-quality-body">
      <issue-list :hal="d.hallucination"></issue-list>
      <div class="fuq-section-title">📚 回答引用的证据 ({{ srcCount }})</div>
      <evidence-sources :sources="d.sources"></evidence-sources>
      <credibility-details :hal="d.hallucination" :ctx="{ kbSearchInfo: d.kb_search_info }"></credibility-details>
      <kb-ref-panel :info="d.kb_search_info" :sources="d.sources" :show-source-list="false"></kb-ref-panel>
    </div>
  </div>`,
};