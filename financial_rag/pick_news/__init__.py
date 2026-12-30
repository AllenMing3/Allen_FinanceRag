"""① 筛选新闻 — 抓取 → 过滤 → 分类 → 热门四选

入口：hot_news.fetch_hot_quad()（GET /api/analyze/hot-quad）

文件：
    hot_news/      — 今日热门四条包：schema（单一真相源）/ text / collect / cluster / classify / score / service
                     service.fetch_hot_quad = 采集 → 聚类 → LLM 语义分类 → 打分 → 2×2 选槽（无 LLM 诚实空槽）
    rss_fetcher.py — 外部新闻源：AI/科技媒体 RSS（AI_FEEDS / fetch_ai_feed）+ 门户检索（search_news / fetch_all_news）
"""
