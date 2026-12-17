"""
Pydantic request/response models for the Web API
"""
from typing import Optional

from pydantic import BaseModel


class QueryRequest(BaseModel):
    query: str
    template: str = "quick"
    top_k: int = 5
    max_fetch: int = 10
    max_retrieve: int = 5
    verbose: bool = False


class NewsRequest(BaseModel):
    query: str
    summarize: bool = True
    max_news: int = 30


class KlineRequest(BaseModel):
    query: str
    ts_code: str = ""
    name: str = ""
    days: int = 60
    period: str = "daily"


class SlotRequest(BaseModel):
    query: str
    template: str = "quick_qa"
    top_k: int = 5
    no_freeform: bool = False


class ScoreRequest(BaseModel):
    query: str
    top_k: int = 5


class IngestFilesRequest(BaseModel):
    dir: str = "./data/financial"
    analyze: bool = False
    files: list = []  # Optional: specific filenames to import (empty = all)


class IngestNewsRequest(BaseModel):
    query: str
    max_news: int = 30


class BuildRequest(BaseModel):
    documents: list = []
    skip_test_queries: bool = False  # 跳过 build 后的测试查询（节省 token）


class AnalyzeNewsRequest(BaseModel):
    text: str
    query: str = ""
    source_region: str = "domestic"   # domestic | international（新闻来源地域，供分地域战绩对比）


class ChatFollowupRequest(BaseModel):
    session_id: str
    message: str


class CreateSessionRequest(BaseModel):
    session_type: str = "news"  # "news" | "topic"
    title: str = ""
    initial_analysis: str = ""
    context: dict = {}


class CleanReportRequest(BaseModel):
    text: str = ""          # 直接传文本（与 doc_index 二选一）
    doc_index: int = -1     # >= 0 时从 KB 取第 N 篇文档


class ChunkDemoRequest(BaseModel):
    text: str = ""          # 直接传文本（与 doc_index 二选一）
    doc_index: int = -1     # >= 0 时从 KB 取第 N 篇文档
    chunk_size: int = 500   # 切片大小


class VerdictReviewRequest(BaseModel):
    human_verdict: str      # correct | wrong | inconclusive | unfermented | superseded
    note: str = ""
    confirm_machine: bool = False   # 一键确认机器预裁决建议（review.machine_confirmed 留痕）


class VerdictDeprecateRequest(BaseModel):
    """废弃研判卡片（人工数据治理）：保留原记录，不计入统计/不注入分析，可恢复。"""
    reason: str = ""


class VerdictChainLinkRequest(BaseModel):
    """人工关联事件链：本条 → 前情条目（机器漏连时人补上）。"""
    related_verdict_id: str
    relation: str           # reinforce | weaken | override | independent
    reason: str = ""


class VerdictWindowRequest(BaseModel):
    """改窗口/口径：None 表示该项不改（部分更新）。

    target：observation 改过程观察窗，terminal 改终局结算窗；None 按条目口径自动判定。
    """
    horizon_days: Optional[int] = None
    horizon_type: Optional[str] = None   # trading | calendar（终局窗固定 calendar，传入忽略）
    criteria: Optional[str] = None
    target: Optional[str] = None         # observation | terminal
