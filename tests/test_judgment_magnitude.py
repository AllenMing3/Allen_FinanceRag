"""
幅度区间语义锁 — 非对称方向区间 + verdict_grade 强度传导。

病根（2026-12 用户实测"波动范围非常生硬"）：
  1. 区间绕中心对称放宽 → 不确定度高时下限塌到 0.2c 贴 0，
     "预期涨 0.15%~1.31%" 读起来像涨跌随缘的波动带，没有方向承诺
  2. 强度系数有效区间仅 0.88~1.3，verdict_grade 完全未参与幅度生成，
     重大利好与轻微利好的区间重度重叠（政策 45 分 [0.60,2.42] vs 85 分 [1.02,2.92]）

契约：
  - rule_magnitude 方向性区间：近端固定 0.65c（不随 u 放宽），远端 0.4c→0.8c 随 u 放宽
  - bearish 镜像两端恒负且有序；neutral 保持对称 ±0.3(1+u)
  - grade 乘数 major 2.0 / moderate 1.0 / minor 0.55；缺失/非法 → 1.0 回落旧行为
  - synthesize 透传 verdict_grade，trace.magnitude 记 grade_factor，
    major/minor 融合区间中心显著分离（≥1.5 倍）
  - NEWS prompt 幅度指引：两端同号禁跨零 / 下限不贴 0 / grade 幅度锚点

纯单元，零 LLM、零网络。
"""
import pytest

from financial_rag.services import judgment
from financial_rag.prompts.domain import NEWS_ASSESSMENT_SYSTEM

pytestmark = pytest.mark.unit

_MAT = {"score": 45}  # 政策板块级裸命中过门槛口径
_CENTER = 1.65 * (0.6 + 0.7 * 0.45)  # policy 基线 mid × 强度系数（传导满档 1.0）


def _mid(r):
    return (r[0] + r[1]) / 2.0


class TestAsymmetricBand:
    def test_bullish_floor_commits_direction(self):
        """u=1 时下限仍为 0.65c，不塌到旧口径的 0.2c 贴 0。"""
        lo, hi = judgment.rule_magnitude("policy_regulation", "bullish", _MAT, uncertainty=1.0)
        assert lo == pytest.approx(0.65 * _CENTER, abs=0.01)
        assert lo > 0.9  # 旧口径此时 lo≈0.30，方向承诺消失

    def test_uncertainty_widens_far_end_only(self):
        """不确定度只放宽远端：下限不动，上限随 u 增大。"""
        lo0, hi0 = judgment.rule_magnitude("policy_regulation", "bullish", _MAT, uncertainty=0.0)
        lo1, hi1 = judgment.rule_magnitude("policy_regulation", "bullish", _MAT, uncertainty=1.0)
        assert lo0 == lo1
        assert hi1 > hi0
        assert hi1 == pytest.approx(1.8 * _CENTER, abs=0.01)

    def test_bearish_mirror_negative_ordered(self):
        """利空镜像：两端恒负、有序，近端（绝对值小）在上限侧。"""
        lo, hi = judgment.rule_magnitude("policy_regulation", "bearish", _MAT, uncertainty=0.5)
        assert lo < hi < 0
        assert hi == pytest.approx(-0.65 * _CENTER, abs=0.01)

    def test_neutral_stays_symmetric(self):
        """中性无方向承诺，保持对称口径不变。"""
        lo, hi = judgment.rule_magnitude("policy_regulation", "neutral", _MAT, uncertainty=1.0)
        assert lo == -hi
        assert hi == pytest.approx(0.6, abs=0.001)


class TestGradeFactor:
    def test_grade_spread_major_vs_minor(self):
        """同重大性下 major/minor 区间中心比 ≈ 2.0/0.55，分层真正传导进温度。"""
        maj = judgment.rule_magnitude("policy_regulation", "bullish", _MAT, grade="major")
        mnr = judgment.rule_magnitude("policy_regulation", "bullish", _MAT, grade="minor")
        assert _mid(maj) / _mid(mnr) == pytest.approx(2.0 / 0.55, rel=0.01)

    def test_grade_missing_or_illegal_fallback(self):
        """缺失/非法 grade → 乘数 1.0，与 moderate 一样回落纯重大性口径。"""
        base = judgment.rule_magnitude("policy_regulation", "bullish", _MAT)
        assert judgment.rule_magnitude("policy_regulation", "bullish", _MAT, grade="") == base
        assert judgment.rule_magnitude("policy_regulation", "bullish", _MAT, grade="bogus") == base
        assert judgment.rule_magnitude("policy_regulation", "bullish", _MAT, grade="moderate") == base


class TestSynthesizeGradeSeparation:
    def test_major_minor_fused_centers_separate(self):
        """端到端：同类政策新闻 grade=major vs minor，融合区间中心显著分离。"""
        text = "国务院发布人工智能产业新政，部署全产业链补贴与试点。"

        def run(grade):
            structured = {"verdict": "bullish", "verdict_grade": grade,
                          "event_type": "policy_regulation"}
            out = judgment.synthesize(text, structured, "bullish", "high")
            assert out["star50_impact"] is not None  # 板块级政策裸命中过门槛
            return out

        maj, mnr = run("major"), run("minor")
        assert _mid(maj["star50_impact"]["magnitude_pct"]) >= 1.5 * _mid(mnr["star50_impact"]["magnitude_pct"])
        assert maj["judgment_trace"]["magnitude"]["grade_factor"] == 2.0
        assert mnr["judgment_trace"]["magnitude"]["grade_factor"] == 0.55
        assert "grade乘数" in maj["star50_impact"]["magnitude_basis"]


class TestPromptMagnitudeGuidance:
    def test_news_guidance_same_sign_and_grade_anchor(self):
        """LLM 侧幅度指引与代码侧口径对齐：同号禁跨零 / 下限不贴 0 / grade 锚点。"""
        assert "同号" in NEWS_ASSESSMENT_SYSTEM
        assert "跨零区间" in NEWS_ASSESSMENT_SYSTEM
        assert "不要贴 0" in NEWS_ASSESSMENT_SYSTEM
        assert "verdict_grade 强度拉开差距" in NEWS_ASSESSMENT_SYSTEM