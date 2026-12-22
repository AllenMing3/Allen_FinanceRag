// FinRAG — overview.js | System overview panel (Vue)
import { apiGet } from './api.js';
import { refreshKBStatus } from './store.js';

const { reactive, onActivated } = Vue;

export const OverviewPanel = {
  setup() {
    // tests 为静态口径（无后端字段，随用例数手动同步）；agents / tools / model 与 KB 状态以 API 实时值为准
    const stats = reactive({ agents: 3, tools: 26, tests: 341, docs: '-', index: '-', model: '-' });

    async function load() {
      try {
        const [cfg, kb] = await Promise.all([
          apiGet('/api/config').catch(() => null),
          apiGet('/api/kb/status').catch(() => null),
        ]);
        if (cfg) {
          stats.model = (cfg.llm_model || '-').replace('qwen-', 'QW-');
          if (cfg.tool_count) stats.tools = cfg.tool_count;
          if (cfg.agent_count) stats.agents = cfg.agent_count;
        }
        if (kb) {
          stats.docs = kb.doc_count ?? 0;
          stats.index = kb.kb_built ? 'Built' : 'Not built';
        }
        refreshKBStatus();
      } catch (e) {
        console.warn('Overview stats load failed:', e);
      }
    }

    onActivated(load);
    return { stats, load };
  },
  template: `
  <div class="panel active">
    <div class="panel-header">
      <h2>系统概览</h2>
      <p>FinRAG — 金融研判 Agent：<strong>重大新闻 → 科创50（000688.SH）终局影响研判</strong>。主线是「深度分析 → 自动建档 → 到期行情验证 → 裁决复盘」闭环：深度分析页（粘贴新闻 / 热门四选）走 Agent 链 Analysis → Scoring，AnalysisAgent 按 intent 调用注册工具（自研 judgment 规则 + LLM 融合研判、L1-L4 护栏校验，重大性达标才建档），ScoringAgent 做质量与防幻觉评分；台账到期自动收集机器裁决、人工可改判，历史同类研判回流为下一次判断的实证佐证</p>
    </div>

    <div class="overview-stats">
      <div class="stat-chip"><span class="stat-num">{{ stats.agents }}</span><span class="stat-label">Agents</span></div>
      <div class="stat-chip"><span class="stat-num">{{ stats.tools }}</span><span class="stat-label">Tools</span></div>
      <div class="stat-chip"><span class="stat-num">{{ stats.tests }}</span><span class="stat-label">Tests</span></div>
      <div class="stat-chip"><span class="stat-num">{{ stats.docs }}</span><span class="stat-label">KB Docs</span></div>
      <div class="stat-chip"><span class="stat-num">{{ stats.index }}</span><span class="stat-label">Index</span></div>
      <div class="stat-chip"><span class="stat-num">{{ stats.model }}</span><span class="stat-label">LLM</span></div>
    </div>

    <div class="ov-section">
      <h3 class="ov-title">核心研判通路 · 重大新闻 → 科创50</h3>
      <div class="pipeline-vis">
        <div class="pv-step"><div class="pv-icon">📰</div><div class="pv-name">新闻输入</div><div class="pv-desc">粘贴新闻正文 / 热门四选（国内·国际 × 利好·利空）<br>手动标记来源地域</div></div>
        <div class="pv-arrow">→</div>
        <div class="pv-step"><div class="pv-icon">🧩</div><div class="pv-name">抽取 + 重大性门控</div><div class="pv-desc">文档类型识别 + 指标 ‖ 实体并行抽取<br>自研中英双语规则 · 硬门槛 40 分，只做大节点不硬凑数字</div></div>
        <div class="pv-arrow">→</div>
        <div class="pv-step"><div class="pv-icon">🧭</div><div class="pv-name">判断增强</div><div class="pv-desc">事件金融常识框架 + 终局窗口径/节点候选<br>+ 台账同类历史佐证与基率 + 在途前情 + 市场环境（零编造）</div></div>
        <div class="pv-arrow">→</div>
        <div class="pv-step"><div class="pv-icon">🧠</div><div class="pv-name">LLM 研判</div><div class="pv-desc">方向 / 终局累计幅度区间 / 强度分级 / 四维影响<br>/ 关键信号 / 风险 / 下一个重要节点（无 LLM 走规则兜底）</div></div>
        <div class="pv-arrow">→</div>
        <div class="pv-step"><div class="pv-icon">⚖️</div><div class="pv-name">规则融合</div><div class="pv-desc">KB 佐证 20%（零命中弃权）+ 规则/LLM 80%<br>终局锚定：基线 × 强度 × 影响面 × grade × 窗口系数；非法幅度丢弃</div></div>
        <div class="pv-arrow">→</div>
        <div class="pv-step"><div class="pv-icon">🛡️</div><div class="pv-name">护栏校验</div><div class="pv-desc">L1-L4 确定性规则（来源/数值/引用/结构）<br>零 LLM · 毫秒级 · 全软错不阻断</div></div>
      </div>
      <div class="pipe-caption">🚦 重大性是硬门槛：达标新闻才给指数幅度区间并建档复盘；小新闻只给方向与简析。<strong>幅度区间与裁决锚定终局结算窗</strong>（30-180 自然日，缺失补默认 90；到终局日的累计方向 + 累计幅度），短期反应窗（3-10 交易日）仅作过程观察、不计对错。每次判断后给<strong>下一个重要节点</strong>（相对窗口 + 事件 + 届时判据，不给绝对日期）。深度分析主路径的 KB 检索段已摘除（2026-12 减负），20% 零命中弃权口径不变。</div>
    </div>

    <div class="ov-section">
      <h3 class="ov-title">Agent-Tool 协作映射（系统核心）</h3>
      <div class="agent-row">
        <div class="agent-card">
          <div class="agent-icon">📥</div><div class="agent-name">Ingestion</div>
          <div class="agent-role">数据摄取：清洗 + 门控 + 分类 + 元数据</div>
          <div class="agent-tools">
            <span class="tool-tag">extract_document_metadata</span><span class="tool-tag">detect_document_type</span>
            <span class="tool-tag">parse_pdf_file</span><span class="tool-tag">describe_image_file</span>
          </div>
        </div>
        <div class="agent-arrow">→</div>
        <div class="agent-card">
          <div class="agent-icon">🧠</div><div class="agent-name">Analysis</div>
          <div class="agent-role">统一分析引擎（按 metadata.intent 分发 4 条工具链）</div>
          <div class="agent-tools">
            <div class="intent-chain"><span class="ic-label">news（Web 主线）:</span> analyze_news_deep → render_analysis_markdown</div>
            <div class="intent-chain"><span class="ic-label">kline:</span> analyze_kline → generate_kline_analysis</div>
            <div class="intent-chain"><span class="ic-label">event_impact:</span> fetch_date_events ‖ fetch_kline_context → assess_event_impact → render_analysis_markdown</div>
            <div class="intent-chain"><span class="ic-label">report / general:</span> extract_financial_metrics ‖ extract_entities → generate_search_queries → score_extraction_quality → synthesize_report → render_analysis_markdown</div>
          </div>
        </div>
        <div class="agent-arrow">→</div>
        <div class="agent-card">
          <div class="agent-icon">🛡️</div><div class="agent-name">Scoring</div>
          <div class="agent-role">质量校验 + 防幻觉（链末端）</div>
          <div class="agent-tools"><span class="tool-tag">evaluate_pipeline_quality</span><span class="tool-tag">check_hallucination</span><span class="tool-tag">generate_score_report</span></div>
        </div>
      </div>
      <div class="routing-examples" style="margin-top:10px">
        <strong>🔀 链路与意图路由</strong> — Web 深度分析入口固定走 <code>POST /api/analyze/news → Analysis(news) → Scoring</code>（链失败或无 LLM 时回落直调服务 + 独立 Guard）。AgentRouter 维护意图→链映射：kline / event_impact → Analysis → Scoring；report / news / general → Ingestion → Analysis → Scoring（链差异由 metadata.intent 驱动 AnalysisAgent 内部分发）。研判台账与复盘操作直调 verdict 工具，不走 Agent 链。
      </div>
    </div>

    <div class="ov-section">
      <h3 class="ov-title">研判实证闭环 · 台账与事件链</h3>
      <div class="pipeline-vis">
        <div class="pv-step"><div class="pv-icon">📒</div><div class="pv-name">建档</div><div class="pv-desc">重大性达标才建 · 同口径资料去重<br>终局累计幅度 + 终局结算窗留证（judgment_trace 落盘）</div></div>
        <div class="pv-arrow">→</div>
        <div class="pv-step"><div class="pv-icon">⏳</div><div class="pv-name">到期</div><div class="pv-desc">终局窗按自然日截止 · 到期提醒<br>窗口走完 + 真实行情 → 自动收集机器裁决（source=machine）</div></div>
        <div class="pv-arrow">→</div>
        <div class="pv-step"><div class="pv-icon">📈</div><div class="pv-name">行情验证</div><div class="pv-desc">科创50 指数主口径（个股仅辅助）<br>终局累计预期 vs 实际涨跌 · 里程碑对账（观察窗区间命中率）</div></div>
        <div class="pv-arrow">→</div>
        <div class="pv-step"><div class="pv-icon">👤</div><div class="pv-name">裁决</div><div class="pv-desc">人工优先、可改判覆盖机器收集（overrode_machine）<br>判对 / 判错 / 无法判定 / 未发酵 / 被覆盖 · 涨跌 ≠ 判断对错</div></div>
        <div class="pv-arrow">→</div>
        <div class="pv-step"><div class="pv-icon">🎯</div><div class="pv-name">统计</div><div class="pv-desc">命中率 = correct / (correct + wrong)<br>新旧口径分列 · 人工/机器来源分列 · 手段 breakdown · 地域对比</div></div>
        <div class="pv-arrow">→</div>
        <div class="pv-step"><div class="pv-icon">🔗</div><div class="pv-name">事件关系</div><div class="pv-desc">新事件增强/削弱/覆盖前情（机器连 + 人工补链）<br>v3 自动成链：高影响（重大）事件为链头，链头闭环周期内的一般/低影响事件自动并入，链尾 = 链头闭环周期；黑天鹅触发熔断保护</div></div>
      </div>
      <div class="loop-back">↺ 历史同类研判（当时预测 vs 指数实际走势 + 裁决）回流进新新闻的「判断增强」环节——样本越积越准，零编造，空样本诚实标「暂无」。v3 每条研判按自身锚点与窗口独立画带，不跨事件合成；事件关系（前情/后续/综合看法）仅作文字说明。</div>
      <div class="pipe-caption">行情口径：用户每日 feed 优先 → mock 兜底，全程显式标注数据来源；feed 由腾讯公开日线自动同步（服务启动 + 交易日 15:05 后，只写已收盘交易日），数据层可手填兜底或修正；拿不到行情只给原因不填 0。<strong>幅度区间与裁决锚定终局结算窗；短期反应窗仅作过程观察</strong>——旧台账条目保留原短期窗口径，新旧分列统计、不迁移不改写。</div>
    </div>

    <div class="ov-section">
      <h3 class="ov-title">页签与能力现状</h3>
      <div class="routing-examples">
        <strong>🧭 5 个页签 · 侧栏三组</strong>：核心研判（深度分析 / 研判复盘 / 时间线）· 数据（数据层）· 支撑工具（系统概览），默认落在深度分析。<br>
        <strong>深度分析</strong>：粘贴新闻研判（四段结论 + 操作节奏 + 追问）· 热门四选（/api/analyze/hot-quad）· 拦截观察（被拦信号留档 + 30 自然日科创50行情检验是否误杀）<br>
        <strong>研判复盘</strong>：台账列表 + 到期自动收集机器裁决 + 人工裁决 / 改窗口 / 事件链补链 / 废弃恢复 + 按口径分列统计（命中率 / 里程碑 / 手段 / 地域）<br>
        <strong>时间线</strong>：指数点位 + 目标点位带 + 里程碑旗标 + 事件关系说明 + 成交量副图（可导出 SVG）<br>
        <strong>数据层</strong>：金融真相源（行情 / 研判 / 拦截 / 新闻 / 词典）+ 行情每日登记与自动同步（唯一写入口）+ 其他基建折叠（只读巡检）<br>
        <strong>系统概览</strong>：架构与当前能力一页总览（动态统计 / 核心研判通路 / Agent-Tool 映射 / 研判实证闭环与当前边界）<br>
        <strong>已下线（2026-12）</strong>：「数据管理」「智能查询」页签及后端端点 · 「质量评估」示例页签（mock）· 5 阶段 Pipeline · 旧 CLI 子命令（仅保留 web）· 混合检索引擎与离线评估（eval/）；知识库问答 / 管理 Web 入口已移除，知识库降级为辅助证据源（20%，零命中弃权）
      </div>
    </div>

  </div>`,
};
