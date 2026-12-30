"""
Financial RAG — LLM Assessment Engine

新闻研判的 LLM 评判引擎（从 judge/analysis.py 拆出）。
脚手架：call_json 两轮重试（重试禁缓存）→ 输出契约校验
→ free-text 降级 → 消耗诊断 stats。

Functions:
    _llm_news_assessment  — 新闻研判（kind=news）

Returns: (assessment, structured, confidence, path, stats) — path 透出生成路径
(llm_json / llm_freetext / llm_failed)，stats 为消耗诊断 (elapsed_ms/tokens/
attempts/truncated/cache_hit/validation_warnings/input_truncated/
repair_warnings/repaired)。
"""
import logging

from financial_rag.judge.analysis_contract import _validate_assessment, _repairable_warnings
from financial_rag.judge.assessment_fallback import (
    _PROMPT_TEXT_LIMIT, _truncate_for_prompt,
    _parse_verdict, _parse_verdict_grade, _extract_confidence,
    _text_to_structured_news,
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


def _resample_news_magnitude(llm, *, user_kwargs: dict, data: dict, stats: dict) -> None:
    """幅度多次独立取样聚合（2026-12）：单次采样不可靠 → 追加 K 次轻量复核，
    与主样本中位数聚合（抗离群）；主样本非法/缺失时复核样本即 retry 补位。

    Gate：verdict 有方向（bullish/bearish）且 materiality_view.is_material=True。
    写回：data["star50_impact"]["magnitude_pct"]（聚合值）+ magnitude_sampling meta；
    stats["magnitude_sampling"] 记子统计（tokens 并入 stats["tokens"]，复核 attempts 不并入
    stats["attempts"]——前端按 attempts>1 显示"重试 N 次"，不能污染主计数）。
    任何异常静默兜底，绝不影响主研判结果。
    """
    try:
        from financial_rag.judge.judgment.magnitude import (
            aggregate_magnitude_samples, normalize_llm_magnitude,
        )
        from financial_rag.prompts import MAGNITUDE_RESAMPLE_SYSTEM, MAGNITUDE_RESAMPLE_USER
        from financial_rag.shared.calibration import (
            MAGNITUDE_SAMPLE_EXTRA, MAGNITUDE_SAMPLE_MAX_TOKENS,
            MAGNITUDE_SAMPLE_TEMPERATURE, MAGNITUDE_SAMPLE_TEXT_LIMIT,
            TERMINAL_DEFAULT_DAYS,
        )
        from financial_rag.llm.hook import llm_json

        verdict = str(data.get("verdict") or "")
        if verdict not in ("bullish", "bearish"):
            return
        mv = data.get("materiality_view")
        if not isinstance(mv, dict) or mv.get("is_material") is not True:
            return

        impact = data.get("star50_impact") if isinstance(data.get("star50_impact"), dict) else {}
        raw_main = impact.get("magnitude_pct")
        main_valid = normalize_llm_magnitude(raw_main, verdict)[0] is not None

        terminal = data.get("fermentation") if isinstance(data.get("fermentation"), dict) else {}
        try:
            horizon_days = int(terminal.get("horizon_days") or TERMINAL_DEFAULT_DAYS)
        except (TypeError, ValueError):
            horizon_days = TERMINAL_DEFAULT_DAYS

        text = str(user_kwargs.get("text") or "")
        if len(text) > MAGNITUDE_SAMPLE_TEXT_LIMIT:
            text = text[:MAGNITUDE_SAMPLE_TEXT_LIMIT] + "\n\n[注：复核仅基于原文前段，尾部未展示]"
        user_msg = MAGNITUDE_RESAMPLE_USER.format(
            text=text,
            news_facts=user_kwargs.get("news_facts") or "（无）",
            verdict=verdict,
            grade=data.get("verdict_grade") or "（未给）",
            event_type=data.get("event_type") or "other",
            mat_confidence=mv.get("confidence") or "unknown",
            impact_scope=mv.get("impact_scope") or "unknown",
            mat_basis=(mv.get("basis") or "").strip() or "（未给）",
            horizon_days=horizon_days,
            historical_cases=user_kwargs.get("historical_cases") or "（暂无历史同类样本）",
            market_context=user_kwargs.get("market_context") or "（两市成交额数据暂缺）",
        )

        extras, extra_calls, extra_attempts = [], 0, 0
        extra_tokens = {"input_tokens": 0, "output_tokens": 0, "total_tokens": 0}
        for _ in range(MAGNITUDE_SAMPLE_EXTRA):
            try:
                out = llm_json(
                    user_msg, llm=llm, system=MAGNITUDE_RESAMPLE_SYSTEM,
                    max_tokens=MAGNITUDE_SAMPLE_MAX_TOKENS,
                    temperature=MAGNITUDE_SAMPLE_TEMPERATURE,
                    return_meta=True, use_cache=False, max_json_retries=1,
                )
                if out is None:
                    break  # 无可用 LLM：不重试
                res, m = out
                extra_calls += 1
                m = m if isinstance(m, dict) else {}
                extra_attempts += m.get("attempts", 0) or 0
                for k in ("input_tokens", "output_tokens", "total_tokens"):
                    tk = (m.get("usage") or {}).get(k, 0) or 0
                    extra_tokens[k] += tk
                    stats["tokens"][k] += tk
                if isinstance(res, dict) and res.get("magnitude_pct") is not None:
                    extras.append(res.get("magnitude_pct"))
            except Exception as e:
                logger.warning(f"[news_assessment] 幅度复核采样失败（跳过该样本）: {e}")

        agg, ameta = aggregate_magnitude_samples([raw_main] + extras, verdict)
        if agg is None:
            source = "none"
        elif not main_valid:
            source = "resampled_fill"
        elif ameta["n"] == 1:
            source = "main_only"
        else:
            source = f"median_of_{ameta['n']}"

        stats["magnitude_sampling"] = {
            "n": ameta["n"], "samples": ameta["samples"], "spread": ameta["spread"],
            "high_disagreement": ameta["high_disagreement"], "source": source,
            "aggregated": agg,
            "extra_calls": extra_calls, "attempts": extra_attempts,
            "tokens": extra_tokens, "warnings": ameta["warnings"],
        }
        if agg is not None:
            if not isinstance(data.get("star50_impact"), dict):
                data["star50_impact"] = {}
            data["star50_impact"]["magnitude_pct"] = agg
            data["star50_impact"]["magnitude_sampling"] = {
                "n": ameta["n"], "samples": ameta["samples"], "spread": ameta["spread"],
                "high_disagreement": ameta["high_disagreement"], "source": source,
                "median": agg,
            }
        logger.info(
            f"[news_assessment] 幅度多次取样: n={ameta['n']} source={source} agg={agg} "
            f"spread={ameta['spread']} high_disagreement={ameta['high_disagreement']} "
            f"extra_calls={extra_calls}")
    except Exception as e:
        logger.warning(f"[news_assessment] 幅度多次取样异常（已跳过，不影响主研判）: {e}")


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
    from financial_rag.llm.hook import llm_call, llm_json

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
        data, hard_errors = None, []
        candidate = None      # (data, warns, repairable, meta)：首个通过硬校验的结果（修复轮回落基线）
        repair_hint = ""
        for round_idx in range(2):
            try:
                data, meta = llm_json(
                    user + repair_hint, llm=llm, system=system, max_tokens=json_max_tokens,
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
                if kind == "news":
                    _resample_news_magnitude(llm, user_kwargs=user_kwargs, data=data, stats=stats)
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
            if kind == "news":
                _resample_news_magnitude(llm, user_kwargs=user_kwargs, data=data, stats=stats)
            return data["verdict"], data, data.get("confidence", ""), "llm_json", _finish("llm_json")
        if hard_errors:
            logger.warning(f"[{kind}_assessment] 重试后仍校验失败，降级到 free-text")
    except Exception as e:
        logger.warning(f"[{kind}_assessment] call_json 失败，降级到 free-text: {e}")

    # --- 降级路径: free-text 解析 ---
    try:
        fallback_user = user_template.format(instruction=fallback_instruction, **user_kwargs)
        resp = llm_call(fallback_user, llm=llm, system=fallback_system, max_tokens=fallback_max_tokens)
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
        terminal_playbook=terminal_playbook or "（无候选清单：终局结算窗固定 30 自然日）",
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
        json_max_tokens=3000, fallback_max_tokens=800,
        parse_freetext=_text_to_structured_news, input_text_len=len(text),
    )