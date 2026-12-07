"""
Financial RAG — 信息减法层

数学的第一用途是做减法：删除新闻批次里的无效信息，不堆精度。
复用台账 shingle 资产（verdict.news_shingles / shingle_containment，包含度 0.55 同口径）：
  - 批内同稿转载合并为一条代表 + coverage_count（N 家同报 = 热度信号，不是 N 条独立证据）
  - 已研判旧闻（命中台账 shingle）剔出 LLM 输入——翻炒不构成信息增量
粗粒度三分类（保留/合并/剔除），零校准、零 LLM、零网络，不输出假精度分数。

Functions:
    filter_news_batch — 批次减法，返回 (kept, stats)
"""
import re

from financial_rag.services.verdict import news_shingles, shingle_containment

_DUP_CONTAINMENT = 0.55  # 与台账同一资料判定同口径，不新造参数

# 量化信息量（代表选取用）：数字/金额/比例出现次数，judgment 量化口径的简化版
_QUANT_RE = re.compile(r"\d+(?:\.\d+)?")


def _rep_key(item: dict) -> tuple:
    """代表选取排序键：量化信息多 > 内容更长 > publish_time 更早（未知时间排后）。"""
    content = item.get("content", "") or ""
    return (-len(_QUANT_RE.findall(content)), -len(content),
            item.get("publish_time", "") or "9999")


def filter_news_batch(items: list, known_shingles: list = None) -> tuple:
    """批次信息减法：转载合并 + 旧闻剔除。

    Args:
        items: 新闻列表（title/content/source/publish_time）
        known_shingles: 台账已建档资料的 shingle 列表（空 → 仅批内去重）
    Returns:
        (kept, stats)：kept = 代表列表（附 coverage_count，保持原始相对顺序）；
        stats = {"raw", "kept", "merged", "stale"}，恒等式 raw = kept + merged + stale。
    """
    items = [it for it in (items or []) if isinstance(it, dict)]
    known = [s for s in (known_shingles or []) if s]

    clusters = []  # [{"sh": 锚点 shingle, "members": [(原始序号, item)]}]
    singles = []   # 短文本无 shingle：不参与合并、原样保留（不误杀）
    for idx, it in enumerate(items):
        sh = news_shingles(f"{it.get('title', '')} {it.get('content', '')}", cap=None)
        if not sh:
            singles.append((idx, it))
            continue
        for c in clusters:
            if shingle_containment(sh, c["sh"]) >= _DUP_CONTAINMENT:
                c["members"].append((idx, it))
                break
        else:
            clusters.append({"sh": sh, "members": [(idx, it)]})

    out = []  # [(簇首序号, 代表 item)]
    merged = stale = 0
    for c in clusters:
        members = c["members"]
        if any(shingle_containment(c["sh"], ks) >= _DUP_CONTAINMENT for ks in known):
            stale += len(members)  # 整簇剔除（含其转载），不再计 merged，保恒等式
            continue
        merged += len(members) - 1
        rep = dict(sorted((it for _, it in members), key=_rep_key)[0])
        rep["coverage_count"] = len(members)
        out.append((members[0][0], rep))
    out.extend((idx, dict(it)) for idx, it in singles)

    kept = [it for _, it in sorted(out, key=lambda p: p[0])]
    stats = {"raw": len(items), "kept": len(kept), "merged": merged, "stale": stale}
    return kept, stats