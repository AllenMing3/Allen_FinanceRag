"""
新闻工具 — 可注册到 FunctionRegistry 的新闻能力

提供:
- fetch_news_report: 搜索财经新闻、过滤、保存为 Markdown 报告（纯数据操作）
- run_news_pipeline: 端到端新闻流水线（关键词 LLM 提取 + 拉取 + AI 摘要 + 拼接 Markdown）
  供 CLI 命令直接调起，coordinator 只需路由。
"""

import os
import logging
from datetime import datetime
from typing import Dict, List, Optional

from financial_rag.tools.core import FunctionDef

logger = logging.getLogger(__name__)


def fetch_news_report(
    keyword: str,
    max_news: int = 30,
    output_dir: str = "",
    filename: str = "",
    filter_keywords: str = "",
) -> Dict:
    """搜索财经新闻并保存为 Markdown 格式化报告。

    从东方财富全球财经快讯中按关键词搜索，过滤匹配项，
    保存为结构化的 .md 文件，返回摘要信息。

    Args:
        keyword: 搜索关键词，如 '央行降准'、'AI人工智能'、'茅台'
        max_news: 最大返回条数，默认 30
        output_dir: 输出目录，默认系统 output 目录
        filename: 自定义文件名（不含扩展名），默认自动生成
        filter_keywords: 过滤关键词（可选，默认同 keyword）
    """
    from financial_rag.config import config
    from financial_rag.datasources.rss_fetcher import search_news

    # 确定输出目录
    out_dir = output_dir or config.output_dir
    os.makedirs(out_dir, exist_ok=True)

    # 获取新闻（国内直连 API）
    raw = search_news(keyword=keyword, max_news=max_news * 2)
    items = raw.get("items", [])

    # 按关键词过滤（二次过滤，RSS 有时返回宽泛结果）
    filter_kw = filter_keywords or keyword
    # 拆分关键词提到循环外，避免每个 item 重复 split
    kw_parts = [kw.strip() for kw in filter_kw.replace("、", ",").replace("，", ",").split(",") if kw.strip()]
    kw_parts = [p for p in kw_parts if len(p) >= 2]

    filtered = []
    for item in items:
        title = item.get("title", "")
        content = item.get("content", "")
        text = title + " " + content
        # 分词式匹配：至少匹配一个子词
        if any(p in text for p in kw_parts):
            filtered.append(item)
        elif not kw_parts:
            filtered.append(item)

    filtered = filtered[:max_news]

    # 生成文件名
    today = datetime.now().strftime("%Y-%m-%d")
    safe_kw = keyword.replace("/", "_").replace("\\", "_").replace("、", "").replace("，", "")[:15]
    fname = filename or f"{today}_{safe_kw}_新闻汇总.md"
    filepath = os.path.join(out_dir, fname)

    # 构建 Markdown
    lines = [
        f"# {keyword} 新闻汇总", "",
        f"> 查询: {keyword}",
        f"> 日期: {today}",
        f"> 条数: {len(filtered)}",
        f"> 数据源: 同花顺 / 新浪财经 / 东方财富（国内直连 API）",
        "", "---", "",
    ]

    for i, item in enumerate(filtered, 1):
        title = item.get("title", "无标题")
        content = item.get("content", "")
        source = item.get("source", "未知")
        pub_time = item.get("publish_time", "")
        url = item.get("url", "")
        lines.extend([
            f"## {i}. {title}", "",
            f"- **来源**: {source}",
            f"- **时间**: {pub_time}",
            f"- **链接**: {url}", "",
            f">{content}", "",
            "---", "",
        ])

    with open(filepath, "w", encoding="utf-8") as f:
        f.write("\n".join(lines))

    return {
        "keyword": keyword,
        "total_found": len(filtered),
        "filepath": filepath,
        "headlines": [
            {
                "title": item.get("title", ""),
                "source": item.get("source", ""),
                "publish_time": item.get("publish_time", ""),
                "sentiment": item.get("sentiment", ""),
            }
            for item in filtered[:20]
        ],
        "items": [
            {
                "title": item.get("title", ""),
                "content": item.get("content", ""),
                "source": item.get("source", ""),
                "publish_time": item.get("publish_time", ""),
                "url": item.get("url", ""),
                "sentiment": item.get("sentiment", ""),
            }
            for item in filtered[:10]
        ],
    }


# ===================== 端到端流水线（吞掉 coordinator 里的业务逻辑） =====================

EN_TO_CN = {
    "ai": "人工智能", "AI": "人工智能", "robot": "机器人",
    "blockchain": "区块链", "meta": "元宇宙", "ev": "新能源",
}

TOPIC_MAP = {
    "AI": "人工智能", "ai": "人工智能", "芯片": "芯片", "半导体": "半导体",
    "5G": "5G", "通信": "通信", "云计算": "云计算", "大数据": "大数据",
    "新能源": "新能源", "智能汽车": "智能汽车", "智能驾驶": "智能驾驶",
    "机器人": "机器人", "智能制造": "智能制造",
}


# 过于宽泛的关键词黑名单 — 搜索这些会拉回大量无关结果
_GENERIC_KEYWORDS = {
    "AI", "ai", "人工智能", "科技", "行业", "发展", "动态", "最新", "新闻",
    "市场", "公司", "企业", "投资", "分析", "趋势", "技术", "产品",
}


def _extract_keywords(llm, query: str) -> List[str]:
    """用 LLM 从用户查询中提取搜索关键词 — via LLMCaller

    始终保留原始查询作为第一个关键词，确保搜索不会偏离主题。
    """
    keywords = [query]
    if llm is None:
        return keywords

    try:
        from financial_rag.llm.caller import LLMCaller
        caller = LLMCaller(llm)
        resp = caller.call(
            f"用户问：{query}\n\n"
            f"请提取用于搜索财经新闻的2-4个具体关键词。\n"
            f"<rules>\n"
            f"1. 只提取查询中明确出现的实体（公司名、产品名、人名、事件名）\n"
            f"2. 不要联想扩展（如查询说'茅台'不要扩展为'茅台五粮液'）\n"
            f"3. 不要提取'AI''科技''行业'等宽泛词\n"
            f"4. 如果查询本身就是具体公司名，直接输出该公司名\n"
            f"5. 只输出逗号分隔的关键词，不要其他内容\n"
            f"</rules>",
            max_tokens=40,
        )
        raw = [k.strip() for k in resp.content.replace("\n", "").replace("、", ",").split(",") if k.strip()]
        # 过滤宽泛词
        filtered = [k for k in raw if k not in _GENERIC_KEYWORDS and len(k) >= 2]
        if filtered:
            # 原始查询始终排第一
            keywords = [query] + [k for k in filtered if k != query]
        logger.info(f"[extract_keywords] query={query!r}, raw={raw}, filtered={filtered}, final={keywords[:3]}")
    except Exception:
        pass

    # 英译中映射
    mapped = []
    for kw in keywords:
        mapped.append(kw)
        for en, cn in EN_TO_CN.items():
            if en.lower() in kw.lower() and cn not in mapped:
                mapped.append(cn)
    return list(dict.fromkeys(mapped))


def _generate_summary(llm, headlines: List[Dict], topic: str) -> str:
    """用 LLM 对新闻标题列表做摘要 — via LLMCaller"""
    if llm is None or not headlines:
        return ""

    try:
        from financial_rag.llm.caller import LLMCaller
        hl_text = "\n".join(
            f"- [{h.get('publish_time', '')[:10]}] {h['title']}"
            for h in headlines[:30]
        )
        caller = LLMCaller(llm)
        resp = caller.call(
            f"以下是关于{topic}的最新财经新闻标题。请用300字以内做摘要。\n\n"
            f"<instructions>\n"
            f"分析框架：按时间线梳理 → 识别关键事件 → 概括趋势方向\n"
            f"要求：覆盖主要事件 + 有时间线感 + 有趋势判断\n"
            f"禁止：不要添加新闻标题中没有的信息，不要简单重复标题\n"
            f"</instructions>\n\n"
            f"新闻标题：\n{hl_text}",
            max_tokens=400,
        )
        return resp.content
    except Exception:
        return ""


def _append_summary_to_md(filepath: str, summary: str) -> None:
    """将 AI 摘要插入到已保存 Markdown 的第一个 --- 之后"""
    if not summary or not filepath or not os.path.exists(filepath):
        return
    with open(filepath, "r", encoding="utf-8") as f:
        content = f.read()
    parts = content.split("---", 1)
    if len(parts) == 2:
        new_content = parts[0] + "---\n\n" + summary + "\n\n## AI 摘要\n\n---" + parts[1]
        with open(filepath, "w", encoding="utf-8") as f:
            f.write(new_content)


def run_news_pipeline(
    llm=None,
    *,
    query: str = "",
    output_dir: str = "",
    filename: str = "",
    summarize: bool = False,
    max_news: int = 30,
) -> Dict:
    """端到端新闻流水线：LLM 提取关键词 → 拉取新闻 → 保存 Markdown → 可选 AI 摘要。

    调用方（CLI coordinator）只需传参 + 读返回值 + 打印，
    所有业务逻辑内聚在此函数中。

    Args:
        llm: DashScope LLM 实例（可选，无则跳过关键词提取和摘要）
        query: 用户原始查询
        output_dir: 输出目录
        filename: 自定义文件名
        summarize: 是否生成 AI 摘要
        max_news: 最大新闻条数

    Returns:
        dict 包含 filepath, total_found, keywords, summary, 等
    """
    from financial_rag.config import config

    out_dir = output_dir or config.output_dir

    # 1. 关键词提取
    keywords = _extract_keywords(llm, query)
    # 只用第一个关键词搜索（多个关键词拼接会导致搜索匹配率低）
    search_kw = keywords[0] if keywords else query
    main_kw = "、".join(keywords[:3])  # 用于过滤
    logger.info(f"新闻流水线: query='{query}' search='{search_kw}' filter='{main_kw}'")

    # 2. 拉取（用第一个关键词搜索）+ 保存（用所有关键词过滤）
    data = fetch_news_report(
        keyword=search_kw, filter_keywords=main_kw,
        max_news=max_news,
        output_dir=out_dir, filename=filename,
    )

    # 3. 可选 AI 摘要
    summary = ""
    if summarize:
        summary = _generate_summary(llm, data.get("headlines", []), main_kw)
        _append_summary_to_md(data.get("filepath", ""), summary)

    return {
        **data,
        "keywords": keywords,
        "main_keyword": main_kw,
        "summary": summary,
        "has_summary": bool(summary),
    }


# ===================== FunctionDef 定义 =====================

NEWS_REPORT_TOOL = FunctionDef(
    name="fetch_news_report",
    description="搜索财经新闻并保存为 Markdown 格式化报告。"
                "当用户问'最近有什么XX新闻'、'搜索XX相关新闻'、'帮我找XX的新闻'时使用。"
                "返回文件路径和新闻列表，LLM 拿到后可进一步总结分析。",
    parameters={
        "type": "object",
        "properties": {
            "keyword": {
                "type": "string",
                "description": "搜索关键词（中文），如 '央行降准'、'AI人工智能'、'茅台财报'",
            },
            "max_news": {
                "type": "integer",
                "description": "最大返回条数，默认 30",
                "default": 30,
            },
            "output_dir": {
                "type": "string",
                "description": "输出目录路径，默认系统 output 目录",
                "default": "",
            },
            "filename": {
                "type": "string",
                "description": "自定义文件名（不含扩展名），默认自动生成",
                "default": "",
            },
        },
        "required": ["keyword"],
    },
    callback=fetch_news_report,
    category="data",
    tags=["新闻", "搜索", "报告", "快讯"],
)
