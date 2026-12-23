"""热门四条边界样本集：加载 + 离线对照评分（L1 边界感 eval）。

样本集：financial_rag/eval/golden/hot_news_boundary.json（来自已暴露的真实误判，不是穷举词表）。
- prefilter 对照 `hot_news._is_market_action_news`（确定性过滤层）
- expected 对照 LLM 分类输出（is_ai / region / sentiment / confidence / gray 灰区判定）

灰区口径：sentiment==neutral 或 confidence==low → 不占热门四槽，进 gray 列表。
本模块确定性、离线、零 LLM，可直接作为评测基线调用。
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Dict, Iterable, List

GOLDEN_PATH = Path(__file__).resolve().parent / "golden" / "hot_news_boundary.json"

_VALID_PREFILTER = {"keep", "filter"}


def load_golden(path: Path | str | None = None) -> List[Dict]:
    """加载热门四条边界样本集（cases 列表）。"""
    p = Path(path) if path else GOLDEN_PATH
    with open(p, "r", encoding="utf-8") as f:
        data = json.load(f)
    cases = data.get("cases") if isinstance(data, dict) else data
    if not isinstance(cases, list):
        raise ValueError(f"golden 格式非法（缺少 cases 数组）: {p}")
    return cases


def _as_set(v) -> set:
    if v is None:
        return set()
    if isinstance(v, (list, tuple, set)):
        return {str(x).strip().lower() for x in v}
    return {str(v).strip().lower()}


def is_gray_prediction(pred: Dict) -> bool:
    """灰区判定（与 hot_news.fetch_hot_quad 的灰区出口同口径）：
    方向不可判（neutral）或低置信（low）→ 不占 4 槽，进 gray。"""
    sent = str(pred.get("sentiment") or "").strip().lower()
    conf = str(pred.get("confidence") or "").strip().lower()
    return sent == "neutral" or conf == "low"


def score_prefilter(case: Dict) -> bool:
    """确定性过滤层对照：`_is_market_action_news` 是否与 golden 的 prefilter 期望一致。"""
    from financial_rag.pick_news.hot_news import _is_market_action_news
    want = str(case.get("prefilter") or "").strip().lower()
    if want not in _VALID_PREFILTER:
        return False
    got = "filter" if _is_market_action_news(case.get("title", ""), case.get("summary", "")) else "keep"
    return got == want


def score_prediction(case: Dict, pred: Dict) -> List[str]:
    """单条 LLM 分类输出对照 golden，返回失败原因列表（空列表=通过）。"""
    exp = case.get("expected") or {}
    failures: List[str] = []
    if not isinstance(pred, dict):
        return ["输出不是对象"]
    if "is_ai" in exp and bool(pred.get("is_ai")) != bool(exp["is_ai"]):
        failures.append(f"is_ai 期望 {exp['is_ai']} 实得 {pred.get('is_ai')}")
    if not exp.get("is_ai"):
        return failures  # 非 AI 项不校验地域/情绪/灰区
    for field in ("region", "sentiment", "confidence"):
        if field not in exp:
            continue
        allowed = _as_set(exp[field])
        got = str(pred.get(field) or "").strip().lower()
        if got not in allowed:
            failures.append(f"{field} 期望 {sorted(allowed)} 实得 {got!r}")
    if "gray" in exp:
        got_gray = is_gray_prediction(pred)
        if got_gray != bool(exp["gray"]):
            failures.append(f"gray 期望 {bool(exp['gray'])} 实得 {got_gray}")
    return failures


def summarize(cases: Iterable[Dict], preds: Dict[str, Dict]) -> Dict:
    """汇总对照结果：preds 为 {case_id: LLM 分类输出}。

    - prefilter 对所有样本对照确定性过滤层
    - classified 只统计 prefilter=keep 的样本（被过滤的样本不会送 LLM 分类）
    """
    total = prefilter_ok = classified = passed = 0
    failed: Dict[str, List[str]] = {}
    missing: List[str] = []
    for c in cases:
        total += 1
        if score_prefilter(c):
            prefilter_ok += 1
        if (c.get("prefilter") or "keep") != "keep":
            continue
        cid = str(c.get("id"))
        if cid not in preds:
            missing.append(cid)
            continue
        classified += 1
        fails = score_prediction(c, preds[cid])
        if fails:
            failed[cid] = fails
        else:
            passed += 1
    return {
        "total": total,
        "prefilter_pass": prefilter_ok,
        "classified": classified,
        "classified_pass": passed,
        "failed": failed,
        "missing": missing,
    }
