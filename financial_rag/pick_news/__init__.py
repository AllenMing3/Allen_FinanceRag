"""① 筛选新闻 — 抓取 → 过滤 → 分类 → 热门四选

入口：hot_news.fetch_hot_quad()（GET /api/analyze/hot-quad）

文件：
    hot_news.py    — 今日热门四条：RSS 抓取 → 市场表现噪声过滤 → LLM/词表分类 → 聚类落槽
    rss_fetcher.py — 外部新闻源：AI/科技媒体 RSS（AI_FEEDS / fetch_ai_feed）+ 门户检索（search_news / fetch_all_news）
"""
