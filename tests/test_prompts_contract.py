"""
Prompt 契约回归锁 — prompts.py 质量加固

离线验证（无 LLM / 无网络 / 无 Phoenix）：
- 占位符契约：活模板用调用方实际参数 .format() 不抛 KeyError，且注入值真实出现在结果里
- schema 字段锁：输出 JSON 字段名不得漂移（调用方解析依赖）
- 引用编号契约：NEWS_SYNTHESIS 沿用来源 id 不得重编号；FOLLOWUP [N] 从 1 开始
- 死代码锁：FINANCIAL_NEWS_EXTRACTION_* 已删除，防复活
- FOLLOWUP 两件套：<edge_cases> / <negative_examples>

运行: python -m pytest tests/test_prompts_contract.py -v
"""
import pytest

from financial_rag import prompts

pytestmark = pytest.mark.unit


# ===================== 占位符契约（调用方实际参数） =====================

class TestPlaceholderContract:
    def test_metadata_prompt_formats(self):
        out = prompts.METADATA_EXTRACTION_PROMPT.format(text="样例文本注入")
        assert "样例文本注入" in out

    def test_metrics_prompt_formats(self):
        out = prompts.FINANCIAL_METRICS_EXTRACTION_PROMPT.format(text="样例文本注入")
        assert "样例文本注入" in out

    def test_entity_prompt_formats(self):
        out = prompts.ENTITY_EXTRACTION_PROMPT.format(text="样例文本注入")
        assert "样例文本注入" in out

    def test_synthesis_prompt_formats(self):
        out = prompts.NEWS_SYNTHESIS_PROMPT.format(
            query="算力查询注入", sources="[1] 来源注入", metrics="{}", entities="{}",
        )
        assert "算力查询注入" in out
        assert "[1] 来源注入" in out

    def test_followup_system_formats(self):
        out = prompts.FOLLOWUP_ANSWER_SYSTEM.format(
            assessment="利好注入", confidence="high",
            structured="{}", grounding="[1] 证据注入",
        )
        assert "利好注入" in out
        assert "[1] 证据注入" in out


# ===================== schema 字段锁（调用方解析依赖） =====================

@pytest.mark.critical
class TestSchemaFieldLock:
    def test_synthesis_schema_fields(self):
        tpl = prompts.NEWS_SYNTHESIS_SYSTEM
        for field in ("key_findings", "source_refs", "trend_analysis",
                      "sentiment", "contradictions", "summary"):
            assert field in tpl, f"NEWS_SYNTHESIS 缺字段 {field}"

    def test_metrics_schema_fields(self):
        tpl = prompts.FINANCIAL_METRICS_EXTRACTION_PROMPT
        for field in ("value", "unit", "yoy_growth", "period"):
            assert field in tpl, f"METRICS 缺字段 {field}"

    def test_entity_schema_fields(self):
        tpl = prompts.ENTITY_EXTRACTION_PROMPT
        for field in ("companies", "persons", "ai_models",
                      "chips_hardware", "event"):
            assert field in tpl, f"ENTITY 缺字段 {field}"

    def test_metadata_schema_fields(self):
        tpl = prompts.METADATA_EXTRACTION_PROMPT
        for field in ("source", "company", "date",
                      "fiscal_period", "currency", "doc_type"):
            assert field in tpl, f"METADATA 缺字段 {field}"


# ===================== 引用编号契约 =====================

@pytest.mark.critical
class TestCitationContract:
    def test_synthesis_uses_source_ids(self):
        # report_tools._format_sources 用 [{id}] 标注来源，
        # prompt 必须要求沿用该编号，不得自行重编号
        assert "不得自行重新编号" in prompts.NEWS_SYNTHESIS_SYSTEM

    def test_followup_citations_one_based(self):
        tpl = prompts.FOLLOWUP_ANSWER_SYSTEM
        assert "[N]" in tpl
        assert "从 1 开始" in tpl


# ===================== 死代码锁（防复活） =====================

class TestDeadCodeRemoved:
    def test_financial_news_extraction_removed(self):
        assert not hasattr(prompts, "FINANCIAL_NEWS_EXTRACTION_SYSTEM")
        assert not hasattr(prompts, "FINANCIAL_NEWS_EXTRACTION_PROMPT")

    def test_image_understanding_removed(self):
        # 不做多模态：图片理解 prompt 已删除，防复活
        assert not hasattr(prompts, "IMAGE_UNDERSTANDING_SYSTEM")
        assert not hasattr(prompts, "IMAGE_UNDERSTANDING_PROMPT")

    def test_slot_filler_removed(self):
        assert not hasattr(prompts, "SLOT_FILLER_SYSTEM")


# ===================== FOLLOWUP 两件套补齐 =====================

class TestFollowupSections:
    def test_has_edge_cases(self):
        assert "<edge_cases>" in prompts.FOLLOWUP_ANSWER_SYSTEM

    def test_has_negative_examples(self):
        assert "<negative_examples>" in prompts.FOLLOWUP_ANSWER_SYSTEM


# ===================== 深度研判 prompt 契约（analysis.py 迁移） =====================

class TestAssessmentPlaceholderContract:
    def test_news_user_formats(self):
        kwargs = dict(text="新闻注入样例", doc_type="新闻报道", metrics="{}",
                      entities="{}", star50_context="(无映射)",
                      event_framework="事件框架注入", historical_cases="历史佐证注入",
                      active_events="在途前情注入样例",
                      next_node_playbook="节点清单注入样例",
                      terminal_playbook="终局清单注入样例",
                      market_context="市场环境注入样例",
                      news_facts="事实清单注入样例")
        for instruction in ("请输出 JSON 分析结果。", "请给出你的分析。"):
            out = prompts.NEWS_ASSESSMENT_USER.format(instruction=instruction, **kwargs)
            assert "新闻注入样例" in out
            assert "事件框架注入" in out
            assert "节点清单注入样例" in out
            assert "终局清单注入样例" in out
            assert "历史佐证注入" in out
            assert "在途前情注入样例" in out
            assert "市场环境注入样例" in out
            assert "事实清单注入样例" in out
            assert instruction in out


@pytest.mark.critical
class TestAssessmentSchemaLock:
    def test_news_schema_fields(self):
        tpl = prompts.NEWS_ASSESSMENT_SYSTEM
        for field in ("verdict", "verdict_grade", "confidence", "impact", "key_signals",
                      "analysis", "risks", "watch_next",
                      "news_meta", "event_time", "freshness", "source_grade", "claim_type",
                      "hedge_level", "hedge_type", "hedge_evidence",
                      "probabilities", "p_hit", "p_big_move",
                      "trend_view", "stance", "black_swan", "is_black_swan",
                      "event_type", "materiality_view", "impact_scope", "key_terms", "key_numbers",
                      "star50_impact", "next_node", "dimension", "reasoning_plan",
                      "verification", "target", "criteria", "basis",
                      "fermentation", "chain_relation"):
            assert field in tpl, f"NEWS_ASSESSMENT 缺字段 {field}"

    def test_terminal_caliber_contract(self):
        """终局口径契约：fermentation 固定 30 自然日、幅度是终局累计、p_big_move 阈值 3%"""
        tpl = prompts.NEWS_ASSESSMENT_SYSTEM
        assert "统一 30 自然日" in tpl, "fermentation 终局窗契约应固定 30 自然日"
        assert "固定 30 自然日" in tpl, "窗口选择指引应明示终局窗固定 30"
        assert "终局累计" in tpl, "幅度口径应明示为终局累计"
        assert "≥3%" in tpl, "p_big_move 阈值应为终局 3%"
        assert "过程观察" in tpl, "verification 应降级为过程观察窗"

    def test_terminal_playbook_render(self):
        """终局清单按事件类型给窗内兑现参考（窗固定 30）；未知类型回落 other"""
        assert hasattr(prompts, "render_terminal_playbook")
        assert "终局窗固定 30 自然日" in prompts.render_terminal_playbook("policy_regulation")
        assert prompts.render_terminal_playbook("不存在的类型") == prompts.render_terminal_playbook("other")


@pytest.mark.critical
class TestAssessmentExplainability:
    """可解释性契约：判定依据必须显式输出，证据必须逐字摘录（前端展示依赖）"""

    def test_news_reasoning_fields(self):
        tpl = prompts.NEWS_ASSESSMENT_SYSTEM
        for field in ("verdict_reasoning", "confidence_reasoning", "evidence", "reasoning_plan"):
            assert field in tpl, f"NEWS_ASSESSMENT 缺可解释性字段 {field}"

    def test_news_evidence_verbatim_discipline(self):
        tpl = prompts.NEWS_ASSESSMENT_SYSTEM
        assert "逐字摘录" in tpl
        assert "禁止编造" in tpl


@pytest.mark.critical
class TestAssessmentFallbackMarkers:
    """降级路径【】标记是 _text_to_structured_* 解析器契约，逐字不动"""

    def test_news_fallback_markers(self):
        tpl = prompts.NEWS_ASSESSMENT_FALLBACK_SYSTEM
        for marker in ("【判断】", "【置信度】", "【关键信号】", "【影响分析】", "【风险提示】"):
            assert marker in tpl, f"news 降级缺标记 {marker}"


@pytest.mark.critical
class TestAssessmentNoKBResidue:
    """KB 检索已摘除：研判 prompt 不得再提知识库背景（避免误导 LLM）"""

    def test_news_prompt_has_no_kb_reference(self):
        assert "知识库" not in prompts.NEWS_ASSESSMENT_SYSTEM

    def test_fallback_prompt_has_no_kb_reference(self):
        assert "知识库" not in prompts.NEWS_ASSESSMENT_FALLBACK_SYSTEM


class TestInstructionPlaceholder:
    def test_news_user_has_instruction(self):
        assert "{instruction}" in prompts.NEWS_ASSESSMENT_USER


# ===================== 热门新闻 LLM 分类 prompt 锁 =====================

class TestHotNewsClassifyPrompt:
    def test_user_formats(self):
        out = prompts.HOT_NEWS_CLASSIFY_USER.format(items="[]")
        assert "[]" in out

    def test_classify_fields_and_verbatim(self):
        tpl = prompts.HOT_NEWS_CLASSIFY_SYSTEM
        for field in ("is_ai", "region", "sentiment", "strength", "terms", "reason", "categories", "event"):
            assert field in tpl, f"HOT_NEWS_CLASSIFY 缺字段 {field}"
        assert "逐字" in tpl

    def test_event_dedup_contract(self):
        """事件去重：prompt 要求同事件给完全相同 event，且说明同事件最多占 1 槽。"""
        tpl = prompts.HOT_NEWS_CLASSIFY_SYSTEM
        assert "完全相同" in tpl
        assert "同一事件" in tpl
        assert "最多占 1 槽" in tpl

    def test_region_cross_border_rule(self):
        """跨境事件按更直接被冲击方归地域：对华出口管制直接冲击国内产业链 → domestic。"""
        tpl = prompts.HOT_NEWS_CLASSIFY_SYSTEM
        assert "对华出口管制" in tpl
        assert "更直接受影响的一方" in tpl
        assert "出口管制现代化法案" in tpl

    def test_rank_semantic_fields(self):
        """排序语义字段契约：来源权威/内容性质/旧闻重炒由 LLM 语义判断，不靠关键词表。"""
        tpl = prompts.HOT_NEWS_CLASSIFY_SYSTEM
        for field in ("authority", "content_type", "recycled"):
            assert field in tpl, f"HOT_NEWS_CLASSIFY 缺字段 {field}"
        for enum_v in ("official", "finance_media", "ai_tech_media", "portal", "unknown",
                       "primary", "commentary", "rumor", "clickbait"):
            assert enum_v in tpl, f"HOT_NEWS_CLASSIFY 缺枚举 {enum_v}"

    def test_confidence_and_gray_zone(self):
        """线 1 边界感：confidence 三档 + 灰区合法出口（neutral/low 不占槽）+ 原则锚例。"""
        tpl = prompts.HOT_NEWS_CLASSIFY_SYSTEM
        assert "confidence" in tpl
        for level in ("high", "medium", "low"):
            assert level in tpl
        assert "灰区" in tpl
        assert "不占" in tpl
        assert "巴克莱" in tpl and "高盛" in tpl  # 软词误伤锚例（调查 ≠ 利空）


class TestHotNewsFilterPrompt:
    """一阶段粗筛 prompt（2026-12-24 压耗时）：只回 ids，宁多勿漏。"""

    def test_user_formats(self):
        out = prompts.HOT_NEWS_FILTER_USER.format(items="[]")
        assert "[]" in out

    def test_ids_only_and_keep_uncertain(self):
        tpl = prompts.HOT_NEWS_FILTER_SYSTEM
        assert "ids" in tpl
        assert "宁多勿漏" in tpl
        assert "AI/芯片/算力" in tpl
        assert "不得输出解释" in tpl


# ===================== 研判方向锚定契约（2026-12 错判修复） =====================

class TestAssessmentDirectionContract:
    """2026-12-23 美国出口管制法案被误判 bullish major 的回归锁：
    对华管制以被管制方受损为方向；盘面涨跌幅不是方向/量化证据；reinforce 不翻方向。
    """

    def test_sanction_framework_direction_anchor(self):
        fw = prompts.EVENT_REASONING_FRAMEWORK["sanction_restrict"]
        assert "方向锚定" in fw
        assert "被管制" in fw and "bearish" in fw
        assert "不得据此把指数方向翻转成 bullish" in fw
        assert "国产替代逻辑再获强化" in fw  # 本次错判叙事锚例

    def test_market_move_not_direction_evidence(self):
        tpl = prompts.NEWS_ASSESSMENT_SYSTEM
        assert "盘面行情涨跌幅属二级信息" in tpl
        assert "验证市场定价" in tpl
        assert "盘面涨跌是二级信息不是方向证据" in tpl

    def test_verdict_grading_direction_anchor(self):
        tpl = prompts.NEWS_ASSESSMENT_SYSTEM
        assert "方向锚定（通用）" in tpl
        assert "直接受影响主体的净损益" in tpl
        assert "对华管制以被管制、被断供方即国内产业链/科创板权重股的受损为准→bearish" in tpl
        assert "只作结构性对冲，不能据此把方向翻成相反" in tpl

    def test_chain_relation_reinforce_same_direction(self):
        tpl = prompts.NEWS_ASSESSMENT_SYSTEM
        assert "reinforce 要求方向一致" in tpl
        assert "override/weaken" in tpl

    def test_key_signals_type_by_index_direction(self):
        tpl = prompts.NEWS_ASSESSMENT_SYSTEM
        assert "按对科创50指数方向标注" in tpl
        assert "管制/断供/受损事实=negative" in tpl
        assert "盘面行情涨跌幅（如\"板块涨3%\"）不算事件量级" in tpl

    def test_information_tiers_contract(self):
        """信息三级分级：一级硬证据支撑结论，二级盘面作预期差/已定价参考，无效噪音忽略。"""
        tpl = prompts.NEWS_ASSESSMENT_SYSTEM
        assert "<information_tiers>" in tpl
        for token in ("一级信息（硬证据）", "二级信息（参考背景）", "无效信息（噪音）"):
            assert token in tpl, f"信息分级缺 {token}"
        assert "预期差" in tpl and "提前定价" in tpl
        assert "光刻机概念板块以约3%的涨幅领涨" in tpl
        assert "无效噪音" in tpl

    def test_self_check_has_direction_guard(self):
        tpl = prompts.NEWS_ASSESSMENT_SYSTEM
        assert "信息分级：方向/grade/幅度只由一级信息" in tpl
        assert "二级信息（盘面行情涨跌）只作情绪/已定价参考" in tpl


# ===================== 枚举同步锁（代码校验口径 ↔ prompt 声明） =====================

@pytest.mark.critical
class TestAssessmentEnumSync:
    """声明/执法防漂移：contract 每个枚举值都必须出现在研判 prompt 的 schema 里。"""

    def test_contract_enums_in_prompt(self):
        from financial_rag.judge import analysis_contract as ac
        tpl = prompts.NEWS_ASSESSMENT_SYSTEM
        for name in (
            "_VERDICT_ENUM", "_GRADE_ENUM", "_CONFIDENCE_ENUM", "_HORIZON_TYPE_ENUM",
            "_CHAIN_RELATION_ENUM", "_NODE_DIMENSION_ENUM",
            "_NEWS_META_FRESHNESS_ENUM", "_NEWS_META_SOURCE_ENUM", "_NEWS_META_CLAIM_ENUM",
            "_NEWS_META_HEDGE_LEVEL_ENUM", "_NEWS_META_HEDGE_TYPE_ENUM",
            "_MATERIALITY_VIEW_CONF_ENUM", "_MATERIALITY_VIEW_SCOPE_ENUM",
            "_MATERIALITY_TERM_KIND_ENUM", "_TREND_VIEW_ENUM",
            "_SIGNAL_TYPE_ENUM", "_IMPACT_DIRECTION_ENUM",
        ):
            for v in getattr(ac, name):
                assert v in tpl, f"{name} 枚举 {v!r} 未出现在 NEWS_ASSESSMENT_SYSTEM"

    def test_event_types_in_prompt(self):
        from financial_rag.judge.judgment import EVENT_TYPES
        tpl = prompts.NEWS_ASSESSMENT_SYSTEM
        for et in EVENT_TYPES:
            assert et in tpl, f"EVENT_TYPES 枚举 {et!r} 未出现在 NEWS_ASSESSMENT_SYSTEM"

    def test_verification_horizon_bounds_in_prompt(self):
        from financial_rag.judge import analysis_contract as ac
        tpl = prompts.NEWS_ASSESSMENT_SYSTEM
        assert f"{ac._VERIFICATION_MIN_DAYS}到{ac._VERIFICATION_MAX_DAYS}的整数" in tpl