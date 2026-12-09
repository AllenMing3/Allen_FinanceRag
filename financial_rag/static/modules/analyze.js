// FinRAG — analyze.js | News analysis + topic research + learning history (Vue)
//
// 布局：输入控制台（双 Tab）→ 结论 Hero（左结论/右行动）→ 分层结果区 → 追问 → 学习积累。
// 技术噪声（融合明细/系数）收进折叠的「技术明细」，结论与依据永远第一屏可见。
import { api, apiGet } from './api.js';
import { store, toast, openChat, gotoPanel } from './store.js';
import { star50Magnitude } from './render.js';

const { ref, reactive, watch, onActivated, onUnmounted, nextTick } = Vue;

// 可信度/置信度展示已隐藏（2026-12 用户拍板，仅新闻解读 + 话题调研）：
// 重大新闻大概率不在知识库里 → KB 佐证 0 分 → 融合置信度结构性偏低，展示出来反而误导。
// 后端仍照常计算并写入台账（研判复盘页保留），知识库问答仍保留，此处只是不渲染。

const IMPACT_DIMS = [
  { key: 'industry', icon: '🏢', label: '行业' }, { key: 'company', icon: '🏭', label: '公司' },
  { key: 'tech', icon: '⚡', label: '技术' }, { key: 'market', icon: '📈', label: '市场' },
];

const TREND_LABELS = { improving: '回暖', deteriorating: '恶化', stable: '稳定', mixed: '分化' };

// 阶段提示用用户语言（定时推进的软进度，不宣称与后端实际步骤一一对应）；内部机制（检索/融合/护栏）不暴露
const NEWS_STEPS = ['正在读懂新闻，找出关键信息...', '正在核对背景与历史研判...', '正在形成影响研判...', '正在整理结论与验证窗口...'];
const TOPIC_STEPS = ['正在理解调研话题...', '正在搜集近期新闻...', '正在核对背景资料...', '正在汇总成调研报告...'];

// Hero 底色按结论着色（var() 无法拼 alpha，这里用真实 hex）
const VERDICT_HEX = { bullish: '#6bcb77', bearish: '#ff6b6b', neutral: '#8b8fa3', unknown: '#f59e0b' };

export const AnalyzePanel = {
  setup() {
    // ── 输入控制台 ──
    const mode = ref('news');   // news | topic

    // ── 新闻解读 ──
    const newsText = ref('');
    const newsQuery = ref('');
    const newsLoading = ref(false);
    const newsStep = ref(NEWS_STEPS[0]);
    const newsResult = ref(null);
    const newsError = ref('');

    // ── 话题调研 ──
    const topicInput = ref('');
    const topicCount = ref(20);
    const topicLoading = ref(false);
    const topicStep = ref(TOPIC_STEPS[0]);
    const topicResult = ref(null);
    const topicError = ref('');

    // ── 学习历史 ──
    const history = reactive({ count: 0, items: [] });
    const historyError = ref('');

    let stepTimer = null;
    function startSteps(steps, stepRef, interval) {
      let idx = 0;
      stepRef.value = steps[0];
      if (stepTimer) clearInterval(stepTimer);
      stepTimer = setInterval(() => {
        idx = Math.min(idx + 1, steps.length - 1);
        stepRef.value = steps[idx];
      }, interval);
    }
    function stopSteps() { if (stepTimer) { clearInterval(stepTimer); stepTimer = null; } }

    function scrollToResult() {
      nextTick(() => {
        const el = document.getElementById('az-result-anchor');
        if (el) el.scrollIntoView({ behavior: 'smooth', block: 'start' });
      });
    }

    async function analyzeNews() {
      const text = newsText.value.trim();
      if (!text || newsLoading.value) return;
      newsLoading.value = true;
      newsResult.value = null;
      newsError.value = '';
      startSteps(NEWS_STEPS, newsStep, 4000);
      try {
        const d = await api('/api/analyze/news', { text, query: newsQuery.value.trim() });
        newsResult.value = d;
        if (d.verdict_id) store.verdictReload++;   // 新建档立刻进台账，侧栏到期计数同步
        if (d.session_id) openChat(d.session_id);
        scrollToResult();
      } catch (e) {
        newsError.value = e.message;
        toast('分析失败: ' + e.message, 'error');
      }
      stopSteps();
      newsLoading.value = false;
    }

    async function analyzeTopic() {
      const topic = topicInput.value.trim();
      if (!topic || topicLoading.value) return;
      topicLoading.value = true;
      topicResult.value = null;
      topicError.value = '';
      startSteps(TOPIC_STEPS, topicStep, 5000);
      try {
        const d = await api('/api/analyze/topic', { topic, max_news: topicCount.value });
        topicResult.value = d;
        if (d.session_id) openChat(d.session_id);
        scrollToResult();
      } catch (e) {
        topicError.value = e.message;
        toast('调研失败: ' + e.message, 'error');
      }
      stopSteps();
      topicLoading.value = false;
    }

    async function loadHistory() {
      try {
        const d = await apiGet('/api/kb/history');
        history.count = d.count || 0;
        history.items = d.history || [];
        historyError.value = '';
      } catch (e) {
        historyError.value = e.message;
      }
    }

    watch(() => store.learningReload, loadHistory);
    onActivated(loadHistory);
    onUnmounted(stopSteps);

    // ── 展示助手 ──
    const sOf = (d) => (d && d.structured) || {};
    const magOf = (d) => star50Magnitude(d && d.star50_impact);
    const nextNodeOf = (d) => (d && d.next_node) || sOf(d).next_node;
    // 节点依据维度：原文明示（强）/ 类型惯例推演（弱）/ 在途事件链 / 系统兜底
    const NODE_DIM = {
      news_stated: ['新闻原文提到', 'var(--ok)'],
      type_norm: ['按事件类型惯例推演', 'var(--text3)'],
      ledger_chain: ['在途事件链', 'var(--text2)'],
      fallback: ['系统兜底', 'var(--text3)'],
    };
    const nodeDimMeta = (n) => {
      const key = (n && n.dimension) || (n && n.source === 'fallback' ? 'fallback' : 'type_norm');
      return NODE_DIM[key] || ['依据未标注', 'var(--text3)'];
    };
    const fmtRange = (r) => Array.isArray(r) ? `${r[0]}% ~ ${r[1]}%` : '缺失';
    // 历史同类佐证一行（台账实证）：预测幅度 vs 实际行情 + 人工裁决，mock 显式标注
    const histCase = (c) => {
      const pred = Array.isArray(c.predicted_pct) ? `[${c.predicted_pct[0]}, ${c.predicted_pct[1]}]%` : '未给幅度';
      const v = { bullish: '利好', bearish: '利空', neutral: '中性' }[c.verdict] || c.verdict || '';
      let act = '尚无行情验证';
      if (c.actual_pct != null) {
        const src = c.data_source === 'mock' ? '（模拟）' : '';
        act = `实际 ${c.actual_pct > 0 ? '+' : ''}${c.actual_pct}%${src}·${c.window_complete ? '窗口走完' : '未走完'}`;
      }
      const hv = { correct: '人判对', wrong: '人判错', inconclusive: '无法判定' }[c.human_verdict] || '未裁决';
      return `${c.created_at || ''} ${c.target_name || '无标的'} ${v}：预测 ${pred}；${act}；${hv}`;
    };
    const entName = (x) => typeof x === 'string' ? x : (x && x.name) || String(x);
    // 事件链：本事件与在途前情的关系（增强/削弱/覆盖/独立），前情从 active_events 注入列表查
    const CHAIN_LABEL = { reinforce: ['增强', 'var(--ok)'], weaken: ['削弱', 'var(--warn)'], override: ['覆盖', 'var(--danger)'], independent: ['独立', 'var(--text2)'] };
    const chainRelOf = (d) => sOf(d).chain_relation || null;
    const chainMeta = (r) => CHAIN_LABEL[r] || [r || '关联', 'var(--text2)'];
    const chainPrior = (d) => { const c = chainRelOf(d); return c ? (((d && d.active_events) || []).find(x => x.id === c.related_verdict_id) || null) : null; };
    const signalColor = (t) => t === 'positive' ? 'var(--ok)' : t === 'negative' ? 'var(--danger)' : 'var(--text2)';
    const signalArrow = (t) => t === 'positive' ? '▲' : t === 'negative' ? '▼' : '●';
    const sentColor = (s) => s === 'positive' ? 'var(--ok)' : s === 'negative' ? 'var(--danger)' : 'var(--text2)';
    const histType = (item) => (item.analysis_type || '').startsWith('news') ? '📰 新闻解读' : '🔍 话题调研';
    const histColor = (a) => (a || '').includes('利好') ? '#0d8a3e' : (a || '').includes('利空') ? '#d93025' : 'var(--text2)';
    const secs = (ms) => ((ms || 0) / 1000).toFixed(1);
    const heroStyle = (a) => {
      const hex = VERDICT_HEX[a] || VERDICT_HEX.neutral;
      return { background: `linear-gradient(135deg, ${hex}16, var(--surface) 58%)`, borderColor: hex + '3d' };
    };
    const hasHeroSide = (d) => !!((nextNodeOf(d) && nextNodeOf(d).in_days) || d.verdict_id || d.verdict_skipped || chainRelOf(d));
    const dirColor = (dir) => dir === 'bullish' || dir === 'positive' ? 'var(--ok)'
      : dir === 'bearish' || dir === 'negative' ? 'var(--danger)' : 'var(--border-hover)';
    // 右栏「信号与风险」卡：有任一内容才占列，否则左栏独占全宽
    const hasWatch = (d) => { const s = sOf(d); return !!((s.key_signals || []).length || (s.risks || []).length || (s.watch_next || []).length); };
    const hasTopicSide = (d) => { const s = sOf(d); return !!(s.investment_implication || (s.contrarian_signals || []).length || (s.risks || []).length); };

    return {
      mode,
      newsText, newsQuery, newsLoading, newsStep, newsResult, newsError, analyzeNews,
      topicInput, topicCount, topicLoading, topicStep, topicResult, topicError, analyzeTopic,
      history, historyError, loadHistory,
      IMPACT_DIMS, TREND_LABELS,
      sOf, magOf, nextNodeOf, nodeDimMeta, fmtRange, histCase, entName, signalColor, signalArrow, sentColor,
      chainRelOf, chainMeta, chainPrior,
      histType, histColor, secs, gotoPanel, heroStyle, hasHeroSide, dirColor, hasWatch, hasTopicSide,
    };
  },
  template: `
  <div class="panel active">
    <div class="panel-header">
      <h2>深度分析</h2>
      <p>粘贴新闻全文或输入话题：重大节点给科创50 影响温度（幅度区间）· 开卷追问 · 学习积累</p>
    </div>

    <!-- ══ 输入控制台 ══ -->
    <div class="az-console">
      <div class="az-tabs">
        <div class="az-tab" :class="{ active: mode === 'news' }" @click="mode = 'news'">
          📰 新闻解读<span class="az-tab-sub">全文 → 判断是否重大节点 → 利好利空 + 科创50 温度</span>
        </div>
        <div class="az-tab" :class="{ active: mode === 'topic' }" @click="mode = 'topic'">
          🔍 话题调研<span class="az-tab-sub">话题 → 自动抓新闻 → 综合研判</span>
        </div>
      </div>

      <div v-show="mode === 'news'" class="az-input-body">
        <textarea class="input" v-model="newsText" rows="6" placeholder="粘贴新闻全文..."></textarea>
        <div class="az-run-row">
          <input class="input" v-model="newsQuery" placeholder="补充说明（可选）：想重点看什么" />
          <button class="btn btn-primary az-run-btn" :disabled="newsLoading || !newsText.trim()" @click="analyzeNews">🧠 开始分析</button>
        </div>
        <div class="az-hint">重大新闻给 <strong>科创50 预期幅度</strong>与下一个重要节点，自动建档跟踪；小新闻只给方向与简析。只看科创50 指数，不做个股映射</div>
        <loading-box :show="newsLoading" :text="newsStep"></loading-box>
        <div v-if="newsError" style="margin-top:8px"><span class="tag tag-fail">Error</span> {{ newsError }}</div>
      </div>

      <div v-show="mode === 'topic'" class="az-input-body">
        <div class="az-run-row" style="margin-top:0">
          <input class="input" v-model="topicInput" placeholder="话题：如 DeepSeek、半导体、国产算力..." @keydown.enter="analyzeTopic" />
          <select class="input" v-model.number="topicCount" style="flex:none;width:90px"><option :value="10">10 条新闻</option><option :value="20">20 条新闻</option><option :value="30">30 条新闻</option></select>
          <button class="btn btn-primary az-run-btn" :disabled="topicLoading || !topicInput.trim()" @click="analyzeTopic">🔍 开始调研</button>
        </div>
        <div class="az-hint">自动搜集近期新闻、核对背景资料，输出含<strong>子话题聚类 + 关键玩家 + 情绪趋势 + 投资启示</strong>的调研报告</div>
        <loading-box :show="topicLoading" :text="topicStep"></loading-box>
        <div v-if="topicError" style="margin-top:8px"><span class="tag tag-fail">Error</span> {{ topicError }}</div>
      </div>
    </div>

    <!-- ══ 新闻解读结果 ══ -->
    <div v-if="mode === 'news' && newsResult" id="az-result-anchor" class="az-result">

      <!-- 结论 Hero：左结论 / 右行动 -->
      <div class="az-hero" :class="{ 'az-hero-single': !hasHeroSide(newsResult) }" :style="heroStyle(newsResult.assessment)">
        <div class="az-hero-main">
          <div class="az-verdict-row">
            <verdict-badge :value="newsResult.assessment" :grade="sOf(newsResult).verdict_grade || ''"></verdict-badge>
            <span v-if="newsResult.materiality && newsResult.materiality.event_label" class="az-chip" style="color:var(--accent)">{{ newsResult.materiality.event_label }}</span>
            <span v-if="newsResult.materiality" class="az-chip" :style="{ color: newsResult.materiality.is_material ? 'var(--ok)' : 'var(--text3)' }">{{ newsResult.materiality.is_material ? '重大节点' : '非重大' }} {{ newsResult.materiality.score }}/{{ newsResult.materiality.threshold }}</span>
          </div>

          <template v-if="magOf(newsResult)">
            <div class="az-mag" :style="{ color: magOf(newsResult).color }">{{ magOf(newsResult).text }}</div>
            <div class="az-mag-sub">{{ newsResult.star50_impact.horizon_days || '?' }} {{ newsResult.star50_impact.horizon_type === 'calendar' ? '自然日' : '交易日' }}内 · {{ newsResult.star50_impact.index_name || '科创50' }} <code>{{ newsResult.star50_impact.index_code || '' }}</code></div>
            <div v-if="newsResult.star50_impact.degraded" class="az-warn">⚠️ LLM 未给出可用幅度，仅用自研规则侧估算（降级）</div>
            <div v-if="newsResult.star50_impact.basis" class="az-basis">幅度依据：{{ newsResult.star50_impact.basis }}</div>
            <div v-if="newsResult.star50_impact.transmission" class="az-trans">传导：{{ newsResult.star50_impact.transmission }}</div>
            <div v-for="(w, i) in newsResult.star50_impact.warnings || []" :key="i" class="az-warn">🔍 {{ w }}</div>
          </template>
          <template v-else>
            <div class="az-minor-note">未达重大性门槛 → 只给方向与简析，不做指数幅度预测（小新闻不追求准确率，也不进复盘台账）</div>
            <div v-if="((newsResult.materiality || {}).reasons || []).length" class="az-reasons">
              <div v-for="(r, i) in newsResult.materiality.reasons" :key="i">• {{ r }}</div>
            </div>
          </template>
        </div>

        <div v-if="hasHeroSide(newsResult)" class="az-hero-side">
          <div v-if="nextNodeOf(newsResult) && nextNodeOf(newsResult).in_days" class="az-side-card" style="border-left:3px solid var(--accent)">
            <div class="az-side-title">⏭ 下一个重要节点
              <span class="az-chip" style="color:var(--accent)">{{ nextNodeOf(newsResult).in_days }} {{ nextNodeOf(newsResult).horizon_type === 'calendar' ? '自然日' : '交易日' }}后</span>
              <span v-if="nextNodeOf(newsResult).source === 'fallback'" style="font-size:10px;color:var(--text3);font-weight:400">系统兜底</span>
            </div>
            <div class="az-side-event">{{ nextNodeOf(newsResult).event || '待补充' }}</div>
            <div v-if="nextNodeOf(newsResult).criteria" class="az-side-sub">届时看：{{ nextNodeOf(newsResult).criteria }}</div>
            <div v-if="nextNodeOf(newsResult).basis" class="az-side-sub">依据：<span :style="{ color: nodeDimMeta(nextNodeOf(newsResult))[1] }">{{ nodeDimMeta(nextNodeOf(newsResult))[0] }}</span> · {{ nextNodeOf(newsResult).basis }}</div>
            <div class="az-side-note">相对窗口，非公告日历日期；到期去「研判复盘」页裁决</div>
          </div>

          <div v-if="newsResult.verdict_id" class="az-side-card" style="border-left:3px solid var(--warn)">
            <div class="az-side-title">🎯 已建档复盘 · {{ (newsResult.verification || {}).horizon_days || 5 }} {{ (newsResult.verification || {}).horizon_type === 'calendar' ? '自然日' : '交易日' }}后验证</div>
            <div v-if="newsResult.verdict_reused" class="az-side-note" style="margin-top:0">♻️ 同一份资料已建档：复用并刷新结论，不新增条目</div>
            <div class="az-side-sub">到期 {{ newsResult.verdict_due_at || '' }}</div>
            <div v-if="(newsResult.verification || {}).criteria" class="az-side-sub">到期看：{{ newsResult.verification.criteria }}</div>
            <div v-else class="az-side-note">模型未给验证口径，可在复盘页补一句「到期看什么」</div>
            <div v-if="(newsResult.verification || {}).source === 'default'" class="az-warn">验证窗口为系统默认，可手动调整</div>
            <template v-if="newsResult.fermentation">
              <div class="az-side-sub" style="margin-top:4px">🌱 发酵窗 {{ newsResult.fermentation.horizon_days }} 自然日 · 到期 {{ newsResult.ferment_due_at || '' }}</div>
              <div v-if="newsResult.fermentation.criteria" class="az-side-sub">发酵看：{{ newsResult.fermentation.criteria }}</div>
              <div v-else class="az-side-note">发酵窗为系统默认，到期看影响是否真正兑现（未发酵/被降温与判错分开裁决）</div>
            </template>
            <div v-if="!chainRelOf(newsResult) && (newsResult.active_events || []).length" class="az-side-note">已对照 {{ newsResult.active_events.length }} 条在途前情，未建立关联（判为独立）；若你看出两条是同一件事的进展，到复盘页点「🔗 关联前情」手动串起来</div>
            <div style="margin-top:8px"><button class="vd-link" @click="gotoPanel('verdict')">去研判复盘页裁决 →</button></div>
          </div>
          <div v-else-if="newsResult.verdict_skipped" class="az-side-card">
            <div class="az-side-title" style="margin-bottom:2px">🎯 未进复盘台账</div>
            <div class="az-side-note" style="margin-top:0">{{ newsResult.verdict_skipped }}</div>
          </div>

          <div v-if="chainRelOf(newsResult)" class="az-side-card" style="border-left:3px solid var(--accent)">
            <div class="az-side-title">🔗 事件链
              <span class="az-chip" :style="{ color: chainMeta(chainRelOf(newsResult).relation)[1] }">{{ chainMeta(chainRelOf(newsResult).relation)[0] }}前事件</span>
            </div>
            <div v-if="chainPrior(newsResult)" class="az-side-event">前情：{{ chainPrior(newsResult).topic || chainPrior(newsResult).news_excerpt || chainRelOf(newsResult).related_verdict_id }}</div>
            <div v-else class="az-side-sub">前情建档 <code>{{ chainRelOf(newsResult).related_verdict_id }}</code></div>
            <div v-if="chainRelOf(newsResult).reason" class="az-side-sub">{{ chainRelOf(newsResult).reason }}</div>
            <div v-if="chainRelOf(newsResult).combined_view" class="az-side-sub" style="color:var(--text1)">合成看法：{{ chainRelOf(newsResult).combined_view }}</div>
            <div class="az-side-note">已串联进台账，复盘页可按链回看；覆盖不自动关闭前事件，由你裁决</div>
          </div>
        </div>
      </div>

      <!-- 操作节奏参考：把研判翻译成「什么时候看 / 什么时候算兑现 / 什么时候离场」 -->
      <div v-if="newsResult.action_plan" class="az-plan">
        <div class="az-plan-head">
          <span class="az-plan-title">🧭 操作节奏参考</span>
          <span class="az-plan-stance" :style="{ color: newsResult.action_plan.stance === 'bullish' ? 'var(--ok)' : 'var(--danger)' }">{{ newsResult.action_plan.stance === 'bullish' ? '利好节奏' : '利空节奏' }}</span>
        </div>
        <div class="az-plan-grid">
          <div class="az-plan-col">
            <div class="az-plan-col-title">👀 关注窗口</div>
            <div v-for="(t, i) in newsResult.action_plan.watch.items" :key="'w' + i" class="az-plan-item">{{ t }}</div>
          </div>
          <div class="az-plan-col">
            <div class="az-plan-col-title">🎯 兑现条件</div>
            <div v-for="(t, i) in newsResult.action_plan.realize.items" :key="'r' + i" class="az-plan-item">{{ t }}</div>
          </div>
          <div class="az-plan-col">
            <div class="az-plan-col-title">🚪 离场条件</div>
            <div v-for="(t, i) in newsResult.action_plan.exit.items" :key="'e' + i" class="az-plan-item">{{ t }}</div>
          </div>
        </div>
        <div class="az-plan-basis">
          <span v-for="(b, i) in newsResult.action_plan.basis" :key="'b' + i" class="az-chip">{{ b }}</span>
        </div>
        <div class="az-plan-bound">⚠️ {{ newsResult.action_plan.boundaries.join(' ') }}</div>
      </div>

      <!-- 元信息条 -->
      <div class="az-meta-strip">
        <template v-if="newsResult.assessment_stats">
          <span>⏱ {{ secs(newsResult.assessment_stats.elapsed_ms) }}s</span>
          <span v-if="newsResult.assessment_stats.attempts > 1" style="color:var(--warn)">🔁 重试 {{ newsResult.assessment_stats.attempts - 1 }} 次</span>
          <span v-if="newsResult.assessment_stats.truncated" style="color:var(--danger)">⚠️ 输出被截断(max_tokens)</span>
          <span v-if="newsResult.assessment_stats.input_truncated" style="color:var(--warn)">✂️ 输入超6000字已截断</span>
        </template>
        <!-- 仅真实 feed 才显示：mock 成交额数字不冒充真实流动性 -->
        <span v-if="(newsResult.market_turnover || {}).data_source === 'user_feed'"
              :title="'近'+newsResult.market_turnover.lookback_days+'日均值 '+newsResult.market_turnover.avg_amount+'亿 · 用户每日feed'">
          💹 两市成交额 {{ newsResult.market_turnover.latest_amount }}亿 · {{ newsResult.market_turnover.trend }} {{ newsResult.market_turnover.ratio_vs_avg_pct > 0 ? '+' : '' }}{{ newsResult.market_turnover.ratio_vs_avg_pct }}%
        </span>
      </div>

      <div v-if="((newsResult.assessment_stats || {}).validation_warnings || []).length" class="az-warn-box">
        🔍 输出校验警告 ({{ newsResult.assessment_stats.validation_warnings.length }})：
        <div v-for="(w, i) in newsResult.assessment_stats.validation_warnings" :key="i" style="margin-top:2px">• {{ w }}</div>
      </div>

      <!-- 双栏正文：左分析主线（依据→影响→综合）/ 右信号与风险 -->
      <div class="az-columns" :class="{ 'az-columns-single': !hasWatch(newsResult) }">
        <div class="az-col-main">
          <!-- 判定依据 -->
          <template v-if="sOf(newsResult).verdict">
            <div v-if="sOf(newsResult).degraded" class="az-warn" style="margin-bottom:10px">⚠️ 降级解析：仅展示真实解析出的字段，多维影响/严重度等结构化信息不完整</div>
            <div v-if="!sOf(newsResult).verdict_reasoning" style="font-size:11px;color:var(--text3);margin-bottom:14px">🧭 本次分析未提供结构化判定依据（降级路径）</div>
            <div v-else class="az-block">
              <div class="az-block-title">🧭 判定依据</div>
              <div class="az-reasoning">{{ sOf(newsResult).verdict_reasoning }}</div>
            </div>
          </template>

          <!-- 思考计划（LLM 分析步骤与维度，可见 + 优化抓手）-->
          <div v-if="sOf(newsResult).reasoning_plan" class="az-block">
            <div class="az-block-title">🧠 思考计划</div>
            <div class="az-reasoning">{{ sOf(newsResult).reasoning_plan }}</div>
          </div>

          <!-- 多维影响 -->
          <div v-if="sOf(newsResult).impact" class="az-block">
            <div class="az-block-title">🧭 多维影响</div>
            <div class="az-impact-grid">
              <div v-for="dim in IMPACT_DIMS" :key="dim.key" class="az-impact-card" :style="{ borderTopColor: dirColor((sOf(newsResult).impact[dim.key] || {}).direction) }">
                <div class="az-impact-head"><span>{{ dim.icon }} {{ dim.label }}</span><direction-arrow :dir="(sOf(newsResult).impact[dim.key] || {}).direction || 'neutral'"></direction-arrow></div>
                <div class="az-impact-desc">{{ (sOf(newsResult).impact[dim.key] || {}).summary || '—' }}</div>
              </div>
            </div>
          </div>

          <!-- 综合分析 -->
          <div v-if="newsResult.analysis" class="answer-section"><h3>💡 综合分析</h3><div class="answer-text">{{ newsResult.analysis }}</div></div>
        </div>

        <div v-if="hasWatch(newsResult)" class="az-col-side">
          <div class="az-watch-card">
            <div class="az-watch-title">👁 信号与风险</div>
            <div v-if="(sOf(newsResult).key_signals || []).length" class="az-watch-sec">
              <div class="az-watch-sub">🔔 关键信号</div>
              <div v-for="(sig, i) in sOf(newsResult).key_signals" :key="i" class="az-signal">
                <span style="flex-shrink:0;padding-top:3px"><severity-bar :level="sig.severity"></severity-bar></span>
                <div class="az-signal-text">
                  {{ sig.signal || '' }}
                  <div v-if="sig.evidence" class="az-signal-evidence">📎 原文依据：“{{ sig.evidence }}”</div>
                </div>
                <span class="az-signal-arrow" :style="{ color: signalColor(sig.type) }">{{ signalArrow(sig.type) }}</span>
              </div>
            </div>
            <div v-if="(sOf(newsResult).risks || []).length" class="az-watch-sec">
              <div class="az-watch-sub" style="color:var(--danger)">⚠️ 风险提示</div>
              <div v-for="(r, i) in sOf(newsResult).risks" :key="i" class="az-watch-item">• {{ r }}</div>
            </div>
            <div v-if="(sOf(newsResult).watch_next || []).length" class="az-watch-sec">
              <div class="az-watch-sub">👁 后续关注</div>
              <div v-for="(w, i) in sOf(newsResult).watch_next" :key="i" class="az-watch-item">• {{ w }}</div>
            </div>
          </div>
        </div>
      </div>

      <!-- 抽取统计（原始抽取数据，默认收起）-->
      <details v-if="newsResult.doc_type || newsResult.entities || newsResult.metrics" class="az-tech">
        <summary>🧾 抽取统计：文档类型 / 实体 / 财务指标</summary>
        <div class="az-tech-body">
          <div class="stats">
            <div v-if="newsResult.doc_type" class="stat">文档类型 <strong>{{ newsResult.doc_type }}</strong></div>
            <div v-if="((newsResult.entities || {}).companies || []).length" class="stat">公司 <strong>{{ newsResult.entities.companies.map(entName).join(', ') }}</strong></div>
            <div v-if="((newsResult.entities || {}).persons || []).length" class="stat">人物 <strong>{{ newsResult.entities.persons.slice(0, 3).map(entName).join(', ') }}</strong></div>
            <div v-if="((newsResult.entities || {}).ai_models || []).length" class="stat">AI模型 <strong>{{ newsResult.entities.ai_models.slice(0, 3).map(entName).join(', ') }}</strong></div>
            <div v-if="(newsResult.metrics || {}).revenue" class="stat">营收 <strong>{{ newsResult.metrics.revenue }}</strong></div>
            <div v-if="(newsResult.metrics || {}).net_profit" class="stat">净利润 <strong>{{ newsResult.metrics.net_profit }}</strong></div>
          </div>
        </div>
      </details>

      <!-- 技术明细（融合过程 + 幅度口径，默认收起，不干扰主结论）-->
      <details v-if="newsResult.judgment_trace || (newsResult.star50_impact || {}).magnitude_basis" class="az-tech">
        <summary>🔬 技术明细：融合过程与幅度口径</summary>
        <div class="az-tech-body">
          <template v-if="(newsResult.judgment_trace || {}).magnitude">
            <div>规则基线 {{ fmtRange(newsResult.judgment_trace.magnitude.rule_range) }} → KB 校准 {{ fmtRange(newsResult.judgment_trace.magnitude.kb_range) }}；LLM 预期 {{ fmtRange(newsResult.judgment_trace.magnitude.llm_range) }} → 自研侧 {{ fmtRange(newsResult.judgment_trace.magnitude.self_range) }} → <strong>融合 {{ fmtRange(newsResult.judgment_trace.magnitude.fused_range) }}</strong></div>
            <div>系数：强度 {{ newsResult.judgment_trace.magnitude.intensity_factor ?? '—' }} · 影响面传导 {{ newsResult.judgment_trace.magnitude.transmission_factor ?? '—' }} · KB 佐证 {{ newsResult.judgment_trace.magnitude.kb_factor ?? '—' }}</div>
          </template>
          <div v-if="(newsResult.star50_impact || {}).magnitude_basis">⚖️ {{ newsResult.star50_impact.magnitude_basis }}</div>
          <template v-if="magOf(newsResult) && ((newsResult.materiality || {}).reasons || []).length">
            <div v-for="(r, i) in newsResult.materiality.reasons" :key="i">• {{ r }}</div>
          </template>
          <template v-if="(newsResult.historical_cases || []).length">
            <div style="margin-top:6px">📚 历史同类研判佐证（台账实证，仅供参考校准）：</div>
            <div v-for="(c, i) in newsResult.historical_cases" :key="i">• {{ histCase(c) }}</div>
          </template>
        </div>
      </details>
    </div>

    <!-- ══ 话题调研结果 ══ -->
    <div v-if="mode === 'topic' && topicResult" id="az-result-anchor" class="az-result">

      <div class="az-hero az-hero-single" :style="heroStyle(topicResult.assessment)">
        <div class="az-hero-main">
          <div class="az-verdict-row">
            <verdict-badge :value="topicResult.assessment" :grade="sOf(topicResult).verdict_grade || ''"></verdict-badge>
            <span class="az-chip">📰 {{ topicResult.news_count }} 条新闻</span>
            <span class="az-chip">情绪趋势 <direction-arrow :dir="sOf(topicResult).sentiment_trend || 'mixed'"></direction-arrow> {{ TREND_LABELS[sOf(topicResult).sentiment_trend || 'mixed'] || (sOf(topicResult).sentiment_trend || 'mixed') }}</span>
          </div>
          <div class="az-mag" style="font-size:22px">{{ topicResult.topic }}</div>
        </div>
      </div>

      <div class="az-meta-strip">
        <template v-if="topicResult.assessment_stats">
          <span>⏱ {{ secs(topicResult.assessment_stats.elapsed_ms) }}s</span>
          <span v-if="topicResult.assessment_stats.attempts > 1" style="color:var(--warn)">🔁 重试 {{ topicResult.assessment_stats.attempts - 1 }} 次</span>
          <span v-if="topicResult.assessment_stats.truncated" style="color:var(--danger)">⚠️ 输出被截断(max_tokens)</span>
          <span v-if="topicResult.assessment_stats.input_truncated" style="color:var(--warn)">✂️ 输入超6000字已截断</span>
        </template>
      </div>

      <div v-if="((topicResult.assessment_stats || {}).validation_warnings || []).length" class="az-warn-box">
        🔍 输出校验警告 ({{ topicResult.assessment_stats.validation_warnings.length }})：
        <div v-for="(w, i) in topicResult.assessment_stats.validation_warnings" :key="i" style="margin-top:2px">• {{ w }}</div>
      </div>

      <!-- 双栏正文：左调研主线 / 右研判参考 -->
      <div class="az-columns" :class="{ 'az-columns-single': !hasTopicSide(topicResult) }">
        <div class="az-col-main">
          <template v-if="sOf(topicResult).verdict">
            <div v-if="sOf(topicResult).degraded" class="az-warn" style="margin-bottom:10px">⚠️ 降级解析：仅展示真实解析出的字段，多维影响/严重度等结构化信息不完整</div>
            <div v-if="!sOf(topicResult).verdict_reasoning" style="font-size:11px;color:var(--text3);margin-bottom:14px">🧭 本次分析未提供结构化判定依据（降级路径）</div>
            <div v-else class="az-block">
              <div class="az-block-title">🧭 判定依据</div>
              <div class="az-reasoning">{{ sOf(topicResult).verdict_reasoning }}</div>
            </div>
          </template>

          <provenance-note :prov="topicResult.provenance"></provenance-note>

          <!-- 子话题聚类 -->
          <div v-if="(sOf(topicResult).sub_topics || []).length" class="az-block">
            <div class="az-block-title">🧩 子话题聚类</div>
            <div class="az-subtopics">
              <div v-for="(st, i) in sOf(topicResult).sub_topics" :key="i" class="az-subtopic" :style="{ borderLeftColor: sentColor(st.sentiment) }">
                <div class="az-subtopic-name">{{ st.name || '' }} <sentiment-pill :value="st.sentiment"></sentiment-pill></div>
                <div class="az-subtopic-desc">{{ st.summary || '' }}</div>
                <div v-if="st.evidence" class="az-subtopic-evidence">📎 {{ st.evidence }}</div>
              </div>
            </div>
          </div>

          <!-- 关键玩家 -->
          <div v-if="(sOf(topicResult).key_players || []).length" class="az-block">
            <div class="az-block-title">👤 关键玩家</div>
            <div v-for="(p, i) in sOf(topicResult).key_players" :key="i" class="az-player">
              <span class="az-player-name">{{ p.name || '' }}</span>
              <span class="az-player-role">{{ p.role || '' }}</span>
              <span v-if="p.mentions" class="tag tag-info">{{ p.mentions }}次提及</span>
            </div>
          </div>

          <!-- 综合分析 -->
          <div v-if="topicResult.analysis" class="answer-section"><h3>💡 综合分析</h3><div class="answer-text">{{ topicResult.analysis }}</div></div>
        </div>

        <div v-if="hasTopicSide(topicResult)" class="az-col-side">
          <div class="az-watch-card">
            <div class="az-watch-title">💰 研判参考</div>
            <div v-if="sOf(topicResult).investment_implication" class="az-watch-sec">
              <div class="az-watch-sub" style="color:var(--accent2)">💰 投资启示</div>
              <div class="az-watch-item">{{ sOf(topicResult).investment_implication }}</div>
            </div>
            <div v-if="(sOf(topicResult).contrarian_signals || []).length" class="az-watch-sec">
              <div class="az-watch-sub" style="color:#f59e0b">🔄 逆向信号</div>
              <div v-for="(c, i) in sOf(topicResult).contrarian_signals" :key="i" class="az-watch-item">• {{ c }}</div>
            </div>
            <div v-if="(sOf(topicResult).risks || []).length" class="az-watch-sec">
              <div class="az-watch-sub" style="color:var(--danger)">⚠️ 风险提示</div>
              <div v-for="(r, i) in sOf(topicResult).risks" :key="i" class="az-watch-item">• {{ r }}</div>
            </div>
          </div>
        </div>
      </div>

      <!-- 相关新闻（原始清单，默认收起）-->
      <details v-if="(topicResult.news || []).length" class="az-tech">
        <summary>📰 相关新闻（{{ topicResult.news.length }} 条，点击展开）</summary>
        <div class="az-tech-body">
          <div v-for="(n, i) in topicResult.news" :key="i" class="news-item"><h4>{{ n.title }}</h4><div class="meta">{{ n.source }} · {{ n.publish_time }}</div></div>
        </div>
      </details>
    </div>

    <div class="section-divider"><span class="sd-icon">💬</span><span class="sd-title">追问对话</span><span class="sd-desc">基于案件档案作答 · 回答带 [N] 引用 · L1-L4 防幻觉校验</span></div>
    <chat-panel></chat-panel>

    <collapse-section title="学习积累" icon="📚" desc="系统从分析中自动积累的知识" collapsible default-collapsed>
      <collapse-card cid="card-learning-history">
        <template #header><h3 style="margin:0"><span class="card-icon">📖</span> 学习历史</h3><button class="btn btn-secondary btn-xs" @click.stop="loadHistory">刷新</button></template>
        <div v-if="historyError" style="color:var(--danger);font-size:12px">加载失败: {{ historyError }}</div>
        <empty-state v-else-if="history.count === 0" icon="🧠" text="尚未积累学习记录" hint="历史存量记录（结论已不再自动写入知识库）" compact></empty-state>
        <template v-else>
          <div style="font-size:12px;color:var(--text2);margin-bottom:10px">已积累 <strong>{{ history.count }}</strong> 条分析结论</div>
          <div v-for="(item, i) in history.items" :key="i" class="history-item">
            <div class="history-header">
              <span class="history-topic">{{ histType(item) }}：{{ item.topic || '未知话题' }}</span>
              <span class="history-verdict" :style="{ color: histColor(item.assessment) }">{{ item.assessment || '' }}</span>
            </div>
            <div class="history-time">⏱️ {{ item.timestamp || '' }}</div>
          </div>
        </template>
      </collapse-card>
    </collapse-section>
  </div>`,
};