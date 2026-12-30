"""同事件聚类：同标题 / 相似标题合并，记录 sources 集合（多源共现 = 热度信号）。"""
from __future__ import annotations

from typing import Dict, List

from .text import bigrams, collapse_ws, norm, sim_big


def cluster(raw_items: List[Dict]) -> List[Dict]:
    """按标题 bigram 包含度（≥0.55）或归一化同题合并原始新闻项为事件聚类。"""
    clusters: List[Dict] = []
    for it in raw_items:
        title = collapse_ws(it.get("title") or "")
        if not title:
            continue
        content = collapse_ws(it.get("content") or "") or title
        src = str(it.get("source") or "未知").strip()
        dt = it["_dt"]
        tv = bool(it.get("time_verified", True))
        n = norm(title)
        big = bigrams(n)
        hit = None
        for c in clusters:
            if n == c["norm"] or sim_big(big, c["big"]) >= 0.55:
                hit = c
                break
        if hit is None:
            clusters.append({
                "norm": n, "big": big, "title": title, "content": content,
                "sources": {src}, "latest": dt, "url": it.get("url") or "",
                "time_verified": tv,
            })
        else:
            hit["sources"].add(src)
            hit["time_verified"] = bool(hit.get("time_verified", True)) and tv
            if dt > hit["latest"]:
                hit["latest"] = dt
                if it.get("url"):
                    hit["url"] = it["url"]
            if len(content) > len(hit["content"]):
                hit["content"] = content
                hit["title"] = title
    return clusters
