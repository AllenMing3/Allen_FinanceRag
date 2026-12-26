"""
Financial RAG 配置 — 与业务完全脱钩，默认使用 DeepSeek API
"""
import os
from pathlib import Path
from dataclasses import dataclass, field
from typing import List, Dict, Optional
from dotenv import load_dotenv

# 确保从任意 CWD 运行都能找到项目根目录的 .env
_project_root = Path(__file__).resolve().parent.parent
load_dotenv(dotenv_path=_project_root / ".env", override=True)


@dataclass
class LLMConfig:
    """LLM 配置 — DeepSeek API"""
    # DeepSeek 官方 API（默认）
    api_key: str = field(default_factory=lambda: os.getenv("DEEPSEEK_API_KEY", ""))
    provider: str = "deepseek"                                    # deepseek（OpenAI 兼容协议）
    base_url: str = field(
        default_factory=lambda: os.getenv("LLM_BASE_URL", "https://api.deepseek.com")
    )

    # 模型选择（2026-12 用户指定 deepseek-flash；可用 LLM_MODEL 环境变量覆盖，如 deepseek-v4-pro）
    model: str = field(default_factory=lambda: os.getenv("LLM_MODEL", "deepseek-flash"))
    # DeepSeek 不提供 embedding / rerank（KB 混合检索已下线，字段保留供配置接口兼容）
    embedding_model: str = ""
    rerank_model: str = ""

    # 生成参数
    temperature: float = 0.0
    max_tokens: int = 4096
    top_p: float = 0.9


@dataclass
class RAGConfig:
    """RAG 配置"""
    vector_store_path: str = "./storage/financial_vector_store"
    similarity_top_k: int = 5
    response_mode: str = "compact"
    chunk_size: int = 512
    chunk_overlap: int = 50


@dataclass
class PipelineConfig:
    """Indexer 架构配置"""
    hybrid_top_k: int = 10
    rrf_k: int = 60
    bm25_weight: float = 0.3
    vector_weight: float = 0.7
    min_faithfulness: float = 0.7
    min_source_count: int = 2


@dataclass
class ReflectionConfig:
    """Reflection 架构配置"""
    max_retrievals: int = 3
    max_steps: int = 6
    min_confidence: float = 0.6
    enable_self_reflection: bool = True
    hallucination_threshold: float = 0.6


@dataclass
class MockConfig:
    """Mock 模式配置 — 仅模拟数据源 API（Tushare/RSS），LLM 始终使用真实 API"""
    # 总开关: MOCK_MODE=true 时数据源 API 返回模拟数据
    enable: bool = field(
        default_factory=lambda: os.getenv("MOCK_MODE", "false").lower() == "true"
    )


@dataclass
class ObservabilityConfig:
    """可观测性配置 — Arize Phoenix 全链路可视化（OpenInference/OTel）

    默认关闭：PHOENIX_ENABLED!=true 时埋点走 no-op，零副作用、不联网，
    保证离线测试与 MOCK_MODE 不受影响。重依赖（arize-phoenix）为可选，
    见 requirements-observability.txt。
    """
    # 总开关: PHOENIX_ENABLED=true 时进程内拉起 Phoenix 并推送 trace
    enable: bool = field(
        default_factory=lambda: os.getenv("PHOENIX_ENABLED", "false").lower() == "true"
    )
    # Phoenix collector/UI 端点（进程内 launch_app 默认 6006）
    endpoint: str = field(
        default_factory=lambda: os.getenv("PHOENIX_ENDPOINT", "http://localhost:6006")
    )
    # trace 归属的项目名
    project_name: str = field(
        default_factory=lambda: os.getenv("PHOENIX_PROJECT", "financial-rag")
    )


@dataclass
class TushareConfig:
    """Tushare API 配置"""
    token: str = field(default_factory=lambda: os.getenv("TUSHARE_TOKEN", ""))
    # 默认关注股票列表
    default_stocks: List[str] = field(default_factory=lambda: [
        "600519.SH",  # 贵州茅台
        "000858.SZ",  # 五粮液
        "300750.SZ",  # 宁德时代
        "002594.SZ",  # 比亚迪
        "600036.SH",  # 招商银行
    ])


@dataclass
class HithinkConfig:
    """同花顺官方金融数据 API（fuyao.aicubes.cn）配置 — 指数日线自动同步用

    Key 在 https://fuyao.aicubes.cn/admin/ 申请；无 Key 时自动同步显式失败，
    feed 已有数据不受影响。
    """
    api_key: str = field(default_factory=lambda: os.getenv("HITHINK_FINANCE_API_KEY", ""))
    base_url: str = field(
        default_factory=lambda: os.getenv("HITHINK_BASE_URL", "https://fuyao.aicubes.cn")
    )


@dataclass
class AppConfig:
    """应用总配置"""
    # 路径
    data_dir: str = "./data/financial"
    kb_dir: str = "./data/knowledge_base"
    output_dir: str = "./output"

    # 子配置
    llm: LLMConfig = field(default_factory=LLMConfig)
    rag: RAGConfig = field(default_factory=RAGConfig)
    pipeline: PipelineConfig = field(default_factory=PipelineConfig)
    reflection: ReflectionConfig = field(default_factory=ReflectionConfig)
    tushare: TushareConfig = field(default_factory=TushareConfig)
    hithink: HithinkConfig = field(default_factory=HithinkConfig)
    mock: MockConfig = field(default_factory=MockConfig)
    observability: ObservabilityConfig = field(default_factory=ObservabilityConfig)

    # ---- KB 分层目录（动态派生自 kb_dir；monkeypatch kb_dir 后自动跟随）----
    @property
    def source_dir(self) -> str:
        """真相源层：不可再生数据（kb_docs / news_metadata / news_archive）。"""
        return os.path.join(self.kb_dir, "source")

    @property
    def state_dir(self) -> str:
        """运行状态层：可删（stats / .kb_version / conversations / learning）。"""
        return os.path.join(self.kb_dir, "state")

    def __post_init__(self):
        for d in [self.data_dir, self.kb_dir, self.output_dir,
                  self.source_dir, self.state_dir]:
            os.makedirs(d, exist_ok=True)


# 全局配置
config = AppConfig()


def is_mock_enabled() -> bool:
    """快捷判断是否启用 mock 模式"""
    return config.mock.enable
