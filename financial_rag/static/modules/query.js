// FinRAG — query.js | RAG query + Pipeline + K-line analysis (Vue)
import { api } from './api.js';
import { store, toast } from './store.js';
import { rankClass } from './render.js';

const { ref, computed } = Vue;

export const QueryPanel = {
  setup() {
    const mode = ref('kb');   // 'kb' | 'pipeline'
    const q = ref('');
    const topK = ref(5);
    const template = ref('quick');
    const maxFetch = ref(10);
    const loading = ref(false);
    const result = ref(null);
    const error = ref('');

    const placeholder = computed(() => mode.value === 'pipeline'
      ? '输入调研话题，如：AI芯片行业最新动态'
      : '输入你的问题，如：商汤科技2024年营收多少？');

    function dispatch() {
      if (mode.value === 'pipeline') runPipeline();
      else runKBQuery();
    }

    async function runKBQuery() {
      const query = q.value.trim();
      if (!query) return;
      if (!store.kb.kb_built && store.kb.doc_count === 0) {
        toast('请先构建知识库', 'warning');
        return;
      }
      loading.value = true;
      result.value = null;
      error.value = '';
      try {
        result.value = await api('/api/kb-query', { query, top_k: topK.value });
        store.queryCount++;
      } catch (e) {
        error.value = e.message;
        toast('查询失败: ' + e.message, 'error');
      }
      loading.value = false;
    }

    async function runPipeline() {
      const query = q.value.trim();
      if (!query) return;
      loading.value = true;
      result.value = null;
      error.value = '';
      try {
        result.value = await api('/api/pipeline', { query, template: template.value, max_fetch: maxFetch.value, verbose: false });
        store.queryCount++;
      } catch (e) {
        error.value = e.message;
        toast('深度调研失败: ' + e.message, 'error');
      }
      loading.value = false;
    }

    // ── K线分析 ──
    const klineQ = ref('');
    const klineDays = ref(60);
    const klinePeriod = ref('daily');
    const klineBusy = ref(false);
    const kline = ref(null);
    const klineError = ref('');

    async function runKline() {
      const query = klineQ.value.trim();
      if (!query) return;
      klineBusy.value = true;
      kline.value = null;
      klineError.value = '';
      try {
        const d = await api('/api/kline', { query, days: klineDays.value, period: klinePeriod.value });
        if (d.error) klineError.value = d.error;
        else kline.value = d;
      } catch (e) {
        klineError.value = e.message;
        toast('K线分析失败: ' + e.message, 'error');
      }
      klineBusy.value = false;
    }

    const chgColor = (s) => ((s || {}).period_change_pct || 0) >= 0 ? 'var(--ok)' : 'var(--danger)';

    return {
      mode, q, topK, template, maxFetch, loading, result, error, placeholder, dispatch,
      klineQ, klineDays, klinePeriod, klineBusy, kline, klineError, runKline,
      rankClass, chgColor,
    };
  },
  template: `
  <div class="panel active">
    <div class="panel-header">
      <h2>智能查询</h2>
      <p>提问即可，系统自动从知识库和实时新闻中找答案、做分析</p>
    </div>

    <div class="mode-toggle">
      <label :class="{ active: mode === 'kb' }" @click="mode = 'kb'">
        <input type="radio" value="kb" v-model="mode" /> 知识库问答
      </label>
      <label :class="{ active: mode === 'pipeline' }" @click="mode = 'pipeline'">
        <input type="radio" value="pipeline" v-model="mode" /> 深度调研
      </label>
    </div>

    <div class="flow-hint">
      <template v-if="mode === 'kb'">
        <span class="fh-step">❶ 输入问题</span><span class="fh-arrow">→</span>
        <span class="fh-step">❷ 系统从知识库匹配答案</span><span class="fh-arrow">→</span>
        <span class="fh-step">❸ 点击查看来源原文</span>
      </template>
      <template v-else>
        <span class="fh-step">① 输入话题</span><span class="fh-arrow">→</span>
        <span class="fh-step">② 系统自动抓新闻 + AI 深度分析</span><span class="fh-arrow">→</span>
        <span class="fh-step">③ 生成结构化报告（带事实核查）</span>
      </template>
    </div>

    <div v-show="mode === 'pipeline'" class="pipeline-info">
      <div class="pi-header">
        <span class="pi-title">深度调研模式</span>
        <span class="pi-badge">需要 DASHSCOPE_API_KEY</span>
      </div>
      <p class="pi-desc">不只是搜索 — 系统会自动抓取最新新闻、结合已有知识库、用 AI 做深度分析，最终生成一份经过事实核查的结构化报告。</p>
      <div class="pi-stages">
        <div class="pi-stage"><span class="pi-num">1</span><strong>抓新闻</strong><span>实时抓取相关资讯</span></div>
        <div class="pi-arrow">→</div>
        <div class="pi-stage"><span class="pi-num">2</span><strong>入知识库</strong><span>新知识自动归档</span></div>
        <div class="pi-arrow">→</div>
        <div class="pi-stage"><span class="pi-num">3</span><strong>AI 分析</strong><span>多维度深度研判</span></div>
        <div class="pi-arrow">→</div>
        <div class="pi-stage"><span class="pi-num">4</span><strong>生成报告</strong><span>结构化专业报告</span></div>
        <div class="pi-arrow">→</div>
        <div class="pi-stage"><span class="pi-num">5</span><strong>事实核查</strong><span>防幻觉质量评分</span></div>
      </div>
    </div>

    <div class="query-box">
      <input class="input" v-model="q" :placeholder="placeholder" @keydown.enter.prevent="dispatch" />
      <select v-if="mode === 'kb'" class="input" v-model.number="topK" style="flex:none;width:80px">
        <option :value="3">Top 3</option><option :value="5">Top 5</option><option :value="10">Top 10</option>
      </select>
      <template v-if="mode === 'pipeline'">
        <select class="input" v-model="template" style="flex:none;width:110px">
          <option value="quick">快速问答</option><option value="deep">深度分析</option>
          <option value="fin">财报模板</option><option value="news">新闻简报</option>
        </select>
        <input class="input" type="number" min="1" max="30" v-model.number="maxFetch" style="flex:none;width:70px" title="最大抓取新闻数" />
      </template>
      <button class="btn btn-primary" :disabled="loading" @click="dispatch">查询</button>
    </div>
    <loading-box :show="loading" text="正在查询，请稍候..."></loading-box>

    <div v-if="error" class="card"><span class="tag tag-fail">Error</span> {{ error }}</div>

    <template v-if="result">
      <!-- 知识库问答结果 -->
      <template v-if="mode === 'kb'">
        <div v-if="result.answer" class="answer-section"><h3>💡 回答</h3><div class="answer-text">{{ result.answer }}</div></div>
        <div v-if="(result.retrieval || []).length" class="result-section">
          <div class="result-section-header"><span class="section-icon">📄</span> 知识库来源 <span class="section-count">{{ result.retrieval.length }}</span></div>
          <div v-for="(r, i) in result.retrieval" :key="i" class="source-result">
            <div class="source-rank" :class="rankClass(r.score)">{{ i + 1 }}</div>
            <div class="source-body">
              <div class="text">{{ r.text }}</div>
              <div v-if="r.source" class="meta"><span>来源: {{ r.source }}</span></div>
            </div>
          </div>
        </div>
        <div v-if="(result.news_context || []).length" class="result-section">
          <div class="result-section-header"><span class="section-icon">📰</span> 相关新闻 <span class="section-count">{{ result.news_context.length }}</span></div>
          <div v-for="(n, i) in result.news_context" :key="i" class="news-item"><h4>{{ n.title }}</h4><div class="meta">{{ n.source }} · {{ n.publish_time }}</div></div>
        </div>
        <credibility-card :hal="result.hallucination"></credibility-card>
      </template>

      <!-- 深度调研结果 -->
      <template v-else>
        <div style="font-size:11px;color:var(--text3);margin-bottom:10px">⏱ 总耗时 {{ (result.total_ms / 1000).toFixed(1) }}s</div>
        <div v-if="result.final_output" class="answer-section"><h3>💡 调研结果</h3><div class="answer-text">{{ result.final_output }}</div></div>
        <credibility-card :hal="result.hallucination"></credibility-card>
        <div v-if="(result.errors || []).length" class="card" style="border-left:3px solid var(--danger)">
          <strong>⚠ 调研过程提示:</strong>
          <ul style="margin:8px 0;padding-left:20px;font-size:12px">
            <li v-for="(e, i) in result.errors" :key="i">{{ typeof e === 'string' ? e : JSON.stringify(e) }}</li>
          </ul>
        </div>
      </template>
    </template>

    <div class="section-divider" style="margin-top:32px"><span class="sd-icon">📈</span><span class="sd-title">K线分析</span><span class="sd-desc">查看个股技术走势</span></div>
    <div class="card" style="opacity:.9">
      <h3><span class="card-icon">📈</span> K线技术分析</h3>
      <p class="card-desc">输入股票名称或代码，查看 MACD / RSI / KDJ / 布林带等技术指标</p>
      <div class="form-row">
        <input class="input" v-model="klineQ" placeholder="股票名称或代码" @keydown.enter="runKline" />
        <select class="input" v-model.number="klineDays" style="flex:none;width:80px"><option :value="30">30天</option><option :value="60">60天</option><option :value="120">120天</option></select>
        <select class="input" v-model="klinePeriod" style="flex:none;width:80px"><option value="daily">日K</option><option value="weekly">周K</option></select>
        <button class="btn btn-primary btn-sm" :disabled="klineBusy" @click="runKline">分析</button>
      </div>
      <div class="dev-notice"><span>ℹ️</span><span>真实行情需配置 TUSHARE_TOKEN（.env）；MOCK 模式下使用示例数据</span></div>
      <div class="kline-result">
        <span v-if="klineBusy" style="color:var(--text2)">分析中...</span>
        <span v-else-if="klineError" class="tag tag-fail">{{ klineError }}</span>
        <template v-else-if="kline">
          <div class="kline-stats">
            <div class="kline-stat-card"><div class="label">名称</div><div class="value" style="font-size:13px">{{ kline.name }}</div></div>
            <div class="kline-stat-card"><div class="label">代码</div><div class="value" style="font-size:12px">{{ kline.ts_code }}</div></div>
            <div class="kline-stat-card"><div class="label">收盘</div><div class="value">{{ (kline.stats || {}).latest_close || '-' }}</div></div>
            <div class="kline-stat-card"><div class="label">涨跌</div><div class="value" :style="{ color: chgColor(kline.stats) }">{{ (kline.stats || {}).period_change_pct || '-' }}%</div></div>
          </div>
          <div v-if="kline.indicators && (kline.indicators.macd || kline.indicators.rsi || kline.indicators.bollinger || kline.indicators.kdj)" class="kline-stats">
            <div v-if="kline.indicators.macd" class="kline-stat-card"><div class="label">MACD</div><div class="value" style="font-size:12px">{{ kline.indicators.macd.signal }}</div></div>
            <div v-if="kline.indicators.rsi" class="kline-stat-card"><div class="label">RSI</div><div class="value">{{ kline.indicators.rsi.value }}</div><div class="label">{{ kline.indicators.rsi.signal }}</div></div>
            <div v-if="kline.indicators.kdj" class="kline-stat-card"><div class="label">KDJ</div><div class="value" style="font-size:12px">{{ kline.indicators.kdj.signal }}</div></div>
            <div v-if="kline.indicators.bollinger" class="kline-stat-card"><div class="label">布林</div><div class="value" style="font-size:12px">{{ kline.indicators.bollinger.position }}</div></div>
          </div>
          <div v-if="kline.analysis" style="margin-top:12px;padding:12px;background:var(--surface2);border-radius:var(--radius-sm);font-size:13px;line-height:1.7;white-space:pre-wrap">{{ kline.analysis }}</div>
        </template>
      </div>
    </div>
  </div>`,
};