"""
Financial RAG — LLM Assessment Engine

新闻/话题研判的 LLM 评判引擎（从 services/analysis.py 拆出）。
两条通路共享同一套脚手架：call_json 两轮重试（重试禁缓存）→ 输出契约校验
→ free-text 降级 → 消耗诊断 stats，差异仅在 prompt 组 / 校验口径 / 降级解析器。

Functions:
    _llm_news_assessment  — 新闻研判（kind=news）
    _llm_topic_assessment — 话题研判（kind=topic）

Returns: (assessment, structured, confidence, path, stats) — path 透出生成路径
(llm_json / llm_freetext / llm_failed)，stats 为消耗诊断 (elapsed_ms/tokens/
attempts/truncated/cache_hit/validation_warnings/input_truncated/
repair_warnings/repaired)。
"""
import logging

from financial_rag.services.analysis_contract import _validate_assessment, _repairable_warnings
from financial_rag.services.assessment_fallback import (
    _PROMPT_TEXT_LIMIT, _truncate_for_prompt,
    _parse_verdict, _parse_verdict_grade, _extract_confidence,
    _text_to_structured_news, _text_to_structured_topic,
)

logger = logging.getLogger(__name__)


def _build_repair_hint(warns: list) -> str:
    """软错修复轮指令：把违规清单回灌给模型，只让它改这些问题并重出完整 JSON。

    不复述 schema、不要求重新分析——修复轮的目标是"改错"，不是"重判"。
    """
    items = "\n".join(f"{i + 1}. {w}" for i, w in enumerate(warns))
    return (
        "\n\n<repair>\n上一版输出存在以下问题，请只修正这些问题并重新输出完整 JSON"
        "（其余字段与判断保持不变，不要新增字段，不要解释修正过程）：\n"
        f"{items}\n</repair>"
    )


def _run_llm_assessment(
    llm, *, kind: str, user_kwargs: dict, source_text: str,
    system: str, user_template: str, fallback_system: str,
    json_instruction: str, fallback_instruction: str,
    json_max_tokens: int, fallback_max_tokens: int,
    parse_freetext, input_text_len: int,
) -> tuple:
    """共享评判脚手架：JSON 主路径（硬错重试一次 / 高价值软错修复一轮）+ free-text 降级。

    parse_freetext: (content, verdict, confidence, grade) -> structured dict
    source_text: 契约校验的原文依据（evidence 逐字比对）

    调用上限恒为 2 次 JSON 调用：第 2 次要么是硬错重试（同 prompt、禁缓存），
    要么是软错修复轮（带违规清单）；修复轮结果"可修复项减少且总警告不增加"才采纳，
    否则保留首轮——修复不该让结果变差。诊断字段随采纳的那一轮走（不取最后一次调用）。
    """
    from financial_rag.llm.caller import LLMCaller

    import time as _time
    t0 = _time.time()
    stats = {"path": "llm_failed", "elapsed_ms": 0.0, "attempts": 0,
             "tokens": {"input_tokens": 0, "output_tokens": 0, "total_tokens": 0},
             "finish_reason": "", "truncated": False, "cache_hit": False, "model": "",
             "validation_warnings": [], "input_truncated": input_text_len > _PROMPT_TEXT_LIMIT,
             "repair_warnings": [], "repaired": False}

    def _finish(path):
        stats["path"] = path
        stats["elapsed_ms"] = round((_time.time() - t0) * 1000, 1)
        stats["truncated"] = stats["finish_reason"] == "length"
        return stats

    user = user_template.format(instruction=json_instruction, **user_kwargs)

    # --- 主路径: call_json 结构化输出（硬错重试一次 / 高价值软错修复一轮）---
    try:
        caller = LLMCaller(llm)
        data, hard_errors = None, []
        candidate = None      # (data, warns, repairable, meta)：首个通过硬校验的结果（修复轮回落基线）
        repair_hint = ""
        for round_idx in range(2):
            try:
                data, meta = caller.call_json(
                    user + repair_hint, system=system, max_tokens=json_max_tokens,
                    temperature=0.0, return_meta=True,
                    use_cache=(round_idx == 0),  # 重试/修复禁缓存：避免命中同一错误响应
                )
            except Exception:
                if candidate is not None:
                    logger.warning(f"[{kind}_assessment] 修复轮调用失败，回落首轮结果")
                    break
                raise
            stats["attempts"] += meta["attempts"]
            for k in ("input_tokens", "output_tokens", "total_tokens"):
                stats["tokens"][k] += meta["usage"].get(k, 0) or 0
            stats["finish_reason"] = meta["finish_reason"]
            stats["cache_hit"] = meta["cache_hit"]
            stats["model"] = meta["model"]
            if not (data and isinstance(data, dict) and "verdict" in data):
                break
            hard_errors, warns = _validate_assessment(data, source_text, kind=kind)
            if hard_errors:
                logger.warning(f"[{kind}_assessment] 输出校验硬错 (round {round_idx + 1}): {hard_errors}")
                continue
            repairable = _repairable_warnings(warns)
            if candidate is None:
                if repairable and round_idx == 0:
                    candidate = (data, warns, repairable, meta)
                    stats["repair_warnings"] = repairable
                    repair_hint = _build_repair_hint(repairable)
                    logger.info(f"[{kind}_assessment] 高价值软错 {len(repairable)} 项 → 修复轮: {repairable}")
                    continue
                stats["validation_warnings"] = warns
                logger.info(f"[{kind}_assessment] JSON 结构化成功: verdict={data.get('verdict')}, "
                            f"tokens={stats['tokens']['total_tokens']}, attempts={stats['attempts']}, "
                            f"finish={meta['finish_reason']}, warns={len(warns)}")
                return data["verdict"], data, data.get("confidence", ""), "llm_json", _finish("llm_json")
            # 修复轮返回：可修复项必须减少 且 总警告不增加才采纳
            # （只看总数会漏掉"修好幻觉证据但新增一条别的警告"——打平就等于白跑一轮还留着幻觉证据）
            if len(repairable) < len(candidate[2]) and len(warns) <= len(candidate[1]):
                candidate = (data, warns, repairable, meta)
                stats["repaired"] = True
            break
        if candidate is not None:
            data, warns, _, adopted_meta = candidate
            # 诊断字段跟采纳的那一轮走：修复轮截断/未命中缓存不该污染首轮结果的诊断
            stats["finish_reason"] = adopted_meta["finish_reason"]
            stats["cache_hit"] = adopted_meta["cache_hit"]
            stats["validation_warnings"] = warns
            logger.info(f"[{kind}_assessment] JSON 结构化成功(修复轮 adopted={stats['repaired']}): "
                        f"verdict={data.get('verdict')}, tokens={stats['tokens']['total_tokens']}, "
                        f"attempts={stats['attempts']}, warns={len(warns)}")
            return data["verdict"], data, data.get("confidence", ""), "llm_json", _finish("llm_json")
        if hard_errors:
            logger.warning(f"[{kind}_assessment] 重试后仍校验失败，降级到 free-text")
    except Exception as e:
        logger.warning(f"[{kind}_assessment] call_json 失败，降级到 free-text: {e}")

    # --- 降级路径: free-text 解析 ---
    try:
        caller = LLMCaller(llm)
        fallback_user = user_template.format(instruction=fallback_instruction, **user_kwargs)
        resp = caller.call(fallback_user, system=fallback_system, max_tokens=fallback_max_tokens)
        usage = getattr(resp, "usage", None) or {}
        stats["attempts"] += 1
        for k in ("input_tokens", "output_tokens", "total_tokens"):
            stats["tokens"][k] += usage.get(k, 0) or 0
        stats["finish_reason"] = getattr(resp, "finish_reason", "") or stats["finish_reason"]
        stats["model"] = getattr(resp, "model", "") or stats["model"]
        verdict = _parse_verdict(resp.content)
        grade = _parse_verdict_grade(resp.content)
        confidence = _extract_confidence(resp.content)
        # 包装为结构化格式（grade 解析不出为空串，解析器不填该字段）
        structured = parse_freetext(resp.content, verdict, confidence, grade)
        return verdict, structured, confidence, "llm_freetext", _finish("llm_freetext")
    except Exception as e:
        logger.warning(f"LLM {kind} analysis failed: {e}")
        return "unknown", {"analysis": f"LLM 分析失败: {e}", "verdict": "unknown"}, "", "llm_failed", _finish("llm_failed")


def _llm_news_assessment(llm, text: str, doc_type: str, metrics: dict, entities: dict, star50_context: str = "", event_framework: str = "", historical_cases: str = "", market_context: str = "", active_events: str = "", next_node_playbook: str = "", terminal_playbook: str = "", news_facts: str = "") -> tuple:
    """LLM-powered news assessment with structured JSON output — via LLMCaller.

    Returns: (assessment, structured, confidence, path, stats) — 见模块 docstring。
    """
    import json as _json

    from financial_rag.prompts import (
        NEWS_ASSESSMENT_SYSTEM, NEWS_ASSESSMENT_USER, NEWS_ASSESSMENT_FALLBACK_SYSTEM,
    )

    metrics_str = _json.dumps(metrics, ensure_ascii=False, indent=2) if metrics else "无"
    entities_str = _json.dumps(entities, ensure_ascii=False, indent=2) if entities else "无"

    user_kwargs = dict(
        text=_truncate_for_prompt(text), doc_type=doc_type, metrics=metrics_str,
        entities=entities_str,
        star50_context=star50_context or "（无映射信息）",
        event_framework=event_framework or "（无专项框架，按通用维度分析）",
        next_node_playbook=next_node_playbook or "（无候选清单：先看新闻原文有无后续事件，无则 next_node 输出 null）",
        terminal_playbook=terminal_playbook or "（无候选清单：按事件类型惯例给 30-180 自然日的终局结算窗）",
        historical_cases=historical_cases or "（暂无历史同类样本）",
        active_events=active_events or "（当前无在途重大事件研判）",
        market_context=market_context or "（两市成交额数据暂缺）",
        news_facts=news_facts or "（无：原文未超限全文可见，或长文压缩不可用）",
    )
    return _run_llm_assessment(
        llm, kind="news", user_kwargs=user_kwargs,
        # 有事实清单时证据可对全文核验：清单覆盖被截断尾部，quote 出自尾部不算幻觉
        source_text=text if news_facts else user_kwargs["text"],
        system=NEWS_ASSESSMENT_SYSTEM, user_template=NEWS_ASSESSMENT_USER,
        fallback_system=NEWS_ASSESSMENT_FALLBACK_SYSTEM,
        json_instruction="请输出 JSON 分析结果。", fallback_instruction="请给出你的分析。",
        json_max_tokens=2000, fallback_max_tokens=800,
        parse_freetext=_text_to_structured_news, input_text_len=len(text),
    )


def _llm_topic_assessment(llm, topic: str, items: list, combined_text: str) -> tuple:
    """LLM-powered topic research assessment with structured JSON output — via LLMCaller.

    Returns: (assessment, structured, confidence, path, stats) — 同 _llm_news_assessment。
    """
    from financial_rag.prompts import (
        TOPIC_ASSESSMENT_SYSTEM, TOPIC_ASSESSMENT_USER, TOPIC_ASSESSMENT_FALLBACK_SYSTEM,
    )

    news_preview = "\n".join(
        f"  - [{item.get('source', '')}] {item.get('title', '')}"
        + (f"（{item['coverage_count']}家同报）" if item.get("coverage_count", 1) > 1 else "")
        for item in items[:20]
    ) or "  (未获取到相关新闻)"

    user_kwargs = dict(
        topic=topic, news_count=len(items), news_preview=news_preview,
        combined_text=_truncate_for_prompt(combined_text),
    )
    return _run_llm_assessment(
        llm, kind="topic", user_kwargs=user_kwargs, source_text=user_kwargs["combined_text"],
        system=TOPIC_ASSESSMENT_SYSTEM, user_template=TOPIC_ASSESSMENT_USER,
        fallback_system=TOPIC_ASSESSMENT_FALLBACK_SYSTEM,
        json_instruction="请输出 JSON 研判结果。", fallback_instruction="请给出综合研判。",
        json_max_tokens=2000, fallback_max_tokens=1000,
        parse_freetext=lambda content, v, c, g="": _text_to_structured_topic(content, v, c, items, grade=g),
        input_text_len=len(combined_text),
    )