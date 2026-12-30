"""今日热门四条（AI / 芯片方向 × 国内 / 国际 × 利好 / 利空 2×2）。

管道（各阶段独立模块）：
    collect  → 多源采集（直连快讯主池 + LLM 联网搜索补充；mock 模式走 mock 池）
    cluster  → 同事件标题 bigram 聚类（多源共现 = 热度信号）
    classify → LLM 两阶段语义分类（粗筛 ids → 三次独立采样 + schema 投票聚合）
    score    → 五因子综合排序分（纯数学加权）
    service  → 选槽 / 灰区 / 诚实缺席 / 响应组装（fetch_hot_quad）

语义判断（is_market_action 盘面表现类 / is_ai / region / sentiment / 权重枚举）全部来自
LLM 分类 schema（schema.py）；无 LLM 或分类失败时不占槽，不做规则词典降级。

对外入口：fetch_hot_quad(refresh=False, llm=None) → GET /api/analyze/hot-quad 响应。
"""
from .service import fetch_hot_quad

__all__ = ["fetch_hot_quad"]
