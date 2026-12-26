"""
Shared test fixtures — AI sector sample data + tool registry setup
"""
import os

# 双保险：确保测试永不启用 Phoenix 埋点（必须在导入 financial_rag 前设置，
# 因为 config 在导入期即读 env 实例化单例）。生产默认亦为 false。
os.environ.setdefault("PHOENIX_ENABLED", "false")

import pytest

from financial_rag.config import config as _config
from financial_rag.observability import tracing as _tracing
from financial_rag.tools.core import FunctionRegistry, ToolExecutor, create_financial_registry
from financial_rag.datasources.mock_data import MOCK_LONG_ARTICLES

# setdefault 会被 config 导入期的 load_dotenv(override=True) 用 .env 的值覆盖：
# 若本地 .env 设了 PHOENIX_ENABLED=true，测试会误启用埋点。故导入后强制关闭并
# 复位缓存，让“测试永不启用 Phoenix”这一契约与本地 .env 开关彻底解耦
# （与下方 _force_local_retrieval 对抗 DEEPSEEK_API_KEY 同理）。仅测试层生效。
_config.observability.enable = False
_tracing._reset_cache()


# ===================== 治理门禁（分级体系） =====================

# 执行形态 marker：每个用例必须带至少一个（pytest.ini 注册）。
# critical 是重要性维度（P0 命脉快跑），slow 是耗时辅助标签，均不替代门禁。
_EXEC_FORM_MARKERS = ("unit", "integration", "regression")


def find_unmarked(items):
    """返回缺少执行形态 marker 的用例 nodeid 列表（纯函数，供 meta 测试）。"""
    return [
        item.nodeid for item in items
        if not any(item.get_closest_marker(m) for m in _EXEC_FORM_MARKERS)
    ]


def pytest_collection_modifyitems(config, items):
    """收集期硬拦截：无执行形态标记的用例直接拒绝（防用例无序膨胀）。

    背景：治理前 216/430（50%）用例无任何标记，无法回答"哪些是命脉"。
    门禁自身由 tests/test_governance.py 钉死。
    """
    bad = find_unmarked(items)
    if bad:
        preview = "\n  ".join(bad[:10])
        more = f"\n  …共 {len(bad)} 个" if len(bad) > 10 else ""
        raise pytest.UsageError(
            f"治理门禁：以下用例缺执行形态 marker（unit/integration/regression）："
            f"\n  {preview}{more}\n"
            f"补标后重跑；判定标准见 pytest.ini 注释。"
        )


# ===================== AI Sector Sample Texts =====================

SAMPLE_AI_FINANCIAL_REPORT = """
商汤科技集团股份有限公司2024年年度报告

一、经营业绩
2024年度，商汤科技实现营业收入50.3亿元，同比增长36.4%。其中，生成式AI业务收入占比达60%，
成为公司核心增长引擎。全年净亏损42.1亿元，同比收窄28.3%。研发投入18.7亿元，占营收比例37.2%。

二、算力基础设施
公司训练集群规模达4万卡A100，算力利用率提升至85%。推理成本降至0.5元/百万token，
较上年下降65%。日日新大模型API日均调用量突破2000万次，同比增长400%。

三、商业化进展
企业客户数达5800家，同比增长120%。智慧商业、智慧城市、智慧生活三大板块营收占比分别为
45%、30%、25%。年度经常性收入（ARR）达28亿元。

四、模型能力
日日新大模型5.5版本在多项benchmark评测中排名前列，上下文窗口支持128K tokens，
推理延迟优化至200ms以内。
"""

SAMPLE_AI_NEWS = """
英伟达正式发布Blackwell B200 GPU，单卡AI训练性能较上一代H100提升4倍，
推理效率提升30倍。微软Azure已部署10万张B200用于训练GPT-5，
OpenAI表示新一代模型推理成本将显著降低。谷歌同步宣布TPU v6将于Q4量产，
直接对标Blackwell架构。全球AI算力投资预计2025年超3000亿美元。
"""

SAMPLE_AI_FUNDING = """
智谱AI宣布完成B+轮融资，融资金额超50亿元，投后估值超200亿元。
本轮融资由社保基金、北京市政府引导基金等联合投资。
智谱AI是国内领先的大模型创业公司，旗下GLM系列模型累计服务企业客户超3000家，
API日均调用量超500万次。GLM-5系列模型将于2025年Q2正式发布，
参数量达万亿级别，支持多模态理解与生成。
"""

SAMPLE_AI_PRODUCT_LAUNCH = """
科大讯飞重磅发布星火大模型V4.0，新版本在数学推理、代码生成、多模态理解等方面
实现全面升级。星火V4.0数学推理能力超越GPT-4，代码生成准确率提升至92%。
新版本API已开放调用，内测期间免费使用。科大讯飞董事长刘庆峰表示，
星火大模型将全面赋能教育、医疗、办公三大场景。
"""

SAMPLE_AI_TECH_REPORT = """
本文提出了一种基于MoE（Mixture of Experts）架构的高效大模型训练方法。
通过消融实验（ablation study）验证了各组件的有效性。在MMLU、GSM8K、
HumanEval等benchmark评测中，我们的模型（70B参数）在推理任务上达到GPT-4的95%性能，
同时训练成本降低60%。数据集包含1.2万亿token，使用8000卡A100集群训练14天。
模型架构采用Transformer + MoE，每个token仅激活16个专家中的2个。
"""


# ===================== Fixtures =====================

@pytest.fixture(autouse=True)
def _force_local_retrieval(monkeypatch):
    """测试期删除 DEEPSEEK_API_KEY（及旧 DASHSCOPE_API_KEY），不碰真实 LLM API。

    根因：config.py 导入期 load_dotenv(override=True) 会把 .env 里的 DEEPSEEK_API_KEY
    注入 os.environ，而各客户端在调用时读 env → 测试会误走真实 API。
    此处在每个用例前删除该 key，使测试确定性、离线、可复现。仅测试层生效，不改生产代码。
    """
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    monkeypatch.delenv("DASHSCOPE_API_KEY", raising=False)


@pytest.fixture(autouse=True)
def _reset_llm_hook():
    """每个用例前后解绑全局 LLM（llm.hook），避免跨用例污染。"""
    from financial_rag.llm.hook import bind_llm
    bind_llm(None)
    yield
    bind_llm(None)


@pytest.fixture
def registry():
    """Create a financial registry without LLM (regex fallback mode)"""
    return create_financial_registry(retriever=None, llm=None)


@pytest.fixture
def executor(registry):
    """Create a tool executor bound to the registry"""
    return ToolExecutor(registry)


@pytest.fixture
def ai_financial_text():
    return SAMPLE_AI_FINANCIAL_REPORT


@pytest.fixture
def ai_news_text():
    return SAMPLE_AI_NEWS


@pytest.fixture
def ai_funding_text():
    return SAMPLE_AI_FUNDING


@pytest.fixture
def ai_product_text():
    return SAMPLE_AI_PRODUCT_LAUNCH


@pytest.fixture
def ai_tech_text():
    return SAMPLE_AI_TECH_REPORT


@pytest.fixture
def long_article_sensetime():
    """商汤科技年报深度解读 — ~2000字"""
    return MOCK_LONG_ARTICLES[0]["content"]


@pytest.fixture
def long_article_nvidia():
    """英伟达 Blackwell 架构解析 — ~2000字"""
    return MOCK_LONG_ARTICLES[1]["content"]


@pytest.fixture
def long_article_funding():
    """AI大模型行业融资盘点 — ~1500字"""
    return MOCK_LONG_ARTICLES[2]["content"]


@pytest.fixture
def all_long_articles():
    return [a["content"] for a in MOCK_LONG_ARTICLES]


@pytest.fixture
def all_sample_texts():
    return [
        SAMPLE_AI_FINANCIAL_REPORT,
        SAMPLE_AI_NEWS,
        SAMPLE_AI_FUNDING,
        SAMPLE_AI_PRODUCT_LAUNCH,
        SAMPLE_AI_TECH_REPORT,
    ]
