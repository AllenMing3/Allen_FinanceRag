"""
Financial RAG — 自研评判机制（重大新闻 → 科创50 影响量化）

产品定位：这不是 RAG 产品，知识库只是辅助证据源。最终研判按权重合成（2026-12 RAG 降级）：
  - KB 侧 20%：知识库佐证分（相关度 / 条数 / 一手数据 / 检索门控）；
    零命中弃权——没有证据 ≠ 证据弱，KB 无命中时不占权重，置信度与幅度全由自研+LLM 侧决定
  - 自研 + LLM 侧 80%：规则质量分与 LLM 结构化判断各半
方向由 LLM 判定、自研规则校验与降级；KB 矛盾降置信度但不翻转方向。

温度（幅度）只对科创50指数给预期区间，且只对通过重大性硬门槛的新闻给；
未达门槛 → 不出幅度、不建档复盘（小新闻不追求准确率）。

不做个股映射（2026-12 用户拍板）：只看指数这一个指标，不拆成分股。
传导强弱由「事件影响面」分档决定，不再依赖成分股命中与权重。

诚实边界（不可美化）：
  - 幅度 = 经验基线 × 强度 × 影响面分档 × grade 乘数，经 KB 佐证校准（零命中不校准）与 LLM 预期融合，非实测
  - 方向性区间非对称：下限承诺方向（不贴 0），上限随不确定度放宽（重大性裕度/硬数据/LLM 缺失）；中性对称
  - 影响面分档是粗粒度近似（板块级/硬数据/行业级措辞/弱），不区分龙头与尾部公司
  - 澄清/否认/传闻语境降重大性（未经证实不等于事件落地）；分类对标题/导语加权
  - LLM 没给幅度 → 只用规则侧并标 degraded；不编造精确数字
  - 尚未接入：实时市场波动状态调节（Tushare 指数/ETF 接口无权限）、
    台账实证自校准（命中率样本积累中），数据到位后再深化
"""
import os
import re
import json
import logging

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# 资产与常量
# ---------------------------------------------------------------------------

STAR50_PATH = os.path.normpath(os.path.join(
    os.path.dirname(__file__), "..", "..", "data", "dictionaries", "star50_members.json"
))

# 重大性硬门槛：低于此分不出温度、不建档
# 口径（不做个股映射后重算）：板块级事件裸命中即过（30+15=45）；
# 其他白名单事件需至少一个硬信号（量化数据 或 行业级措辞）才过 40。
# 不能沿用旧的 55：那套分数里成分股命中占 20 分，抽掉后短重大快讯会漏判。
MATERIALITY_THRESHOLD = 40
# 指数幅度绝对值上限（%）：超出视为不可信，丢弃而非截断成"看起来合理"的数字
MAGNITUDE_CAP = 20.0
# 融合权重（2026-12 RAG 降级）：KB 侧 20%，自研+LLM 侧 80%（侧内规则与 LLM 再各半）
# KB 零命中弃权：没有证据 ≠ 证据弱，零命中时 KB 不占权重（见 synthesize）
W_KB = 0.2
W_SELF = 0.8
W_RULE_IN_SELF = 0.5

# 事件类型 → (中文名, 识别关键词, 指数幅度经验基线绝对值区间 %)
# 基线是自研评判资产（经验值，非实测），符号由 LLM verdict 决定
# 关键词中英双语（2026-12 修复：AI 板块一手信息大量是英文，纯中文表对英文重大新闻系统性失明）
# 事件经验基线（2026-12 校准：用户实测"重大利好才 0.5%"）：硬科技事件（订单/产能/技术突破/
# 产品）基线上调对齐 prompt「板块级 major +2%~+5%」锚点；旧基线 mid≈0.55 经传导/强度衰减后
# 重大利好中心仅 0.5%，与科创50 实际弹性严重脱节。政策/制裁等板块级事件基线不动。
EVENT_TYPES = {
    "policy_regulation": ("政策/监管", ["政策", "新政", "监管", "工信部", "发改委", "国务院",
                                      "补贴", "试点", "规划", "立法", "新规", "指导意见",
                                      "policy", "regulation", "regulatory", "subsidy", "subsidies",
                                      "ministry", "MIIT", "NDRC", "State Council", "legislation"], (0.8, 2.5)),
    "sanction_restrict": ("制裁/管制", ["制裁", "管制", "禁售", "禁令", "实体清单", "出口限制",
                                       "断供", "封锁", "加征关税",
                                       "sanction", "entity list", "export ban", "export control",
                                       "export restriction", "embargo", "blacklist", "tariff"], (0.6, 2.5)),
    "earnings": ("财报/业绩", ["财报", "业绩", "营收", "净利润", "毛利", "季报", "年报",
                              "业绩预告", "超预期", "低于预期", "扭亏", "亏损",
                              "earnings", "revenue", "net income", "net profit", "gross margin",
                              "quarterly results", "annual results", "beat estimates",
                              "miss estimates", "profit warning", "losses"], (0.3, 1.2)),
    "order_contract": ("订单/中标", ["订单", "中标", "签约", "合同", "采购", "供货",
                                    "框架协议", "协议", "大客户", "定点",
                                    "order", "contract", "procurement", "supply agreement",
                                    "framework agreement", "purchase agreement"], (0.5, 1.9)),
    "capacity_production": ("产能/量产", ["产能", "量产", "投产", "扩产", "产线", "良率",
                                        "出货", "交付", "满产", "爬坡",
                                        "capacity", "mass production", "yield", "wafer",
                                        "shipment", "production line", "ramp"], (0.5, 1.9)),
    "tech_breakthrough": ("技术突破", ["突破", "研发成功", "流片", "首发", "全球首个", "国内首个",
                                      "专利", "制程", "性能提升", "迭代",
                                      "breakthrough", "tape-out", "tape out", "world first",
                                      "patent", "process node", "performance gain"], (0.6, 3.0)),
    "product_launch": ("产品/发布会", ["发布", "发布会", "新品", "上市", "推出", "上线",
                                      "开源", "商用",
                                      "launch", "release", "unveil", "debut",
                                      "open-source", "open source"], (0.3, 1.5)),
    "ma_restructure": ("并购/重组", ["并购", "收购", "重组", "合并", "增资", "入股",
                                    "借壳", "分拆", "股权转让",
                                    "acquisition", "acquire", "merger", "restructuring",
                                    "spin-off", "buyout"], (0.3, 1.5)),
    "accident_litigation": ("事故/诉讼", ["事故", "诉讼", "起诉", "处罚", "罚款", "违规",
                                        "立案", "召回", "爆炸", "停产", "调查",
                                        "lawsuit", "litigation", "fine", "penalty", "recall",
                                        "explosion", "investigation", "probe"], (0.4, 1.8)),
    "shareholding": ("减持/解禁", ["减持", "解禁", "增持", "回购", "质押", "平仓",
                                  "股东", "套现",
                                  "buyback", "share repurchase", "insider selling",
                                  "lock-up expiry", "pledge", "shareholder"], (0.2, 1.0)),
    "price_change": ("价格/价格战", ["降价", "涨价", "价格战", "调价", "提价", "杀价",
                                    "毛利率下滑",
                                    "price cut", "price hike", "price war", "pricing pressure"], (0.3, 1.2)),
    "other": ("其他", [], (0.1, 0.5)),
}

# 板块级事件：影响整个板块而非单一公司，重大性额外加分、传导按满档计
_SECTOR_LEVEL = {"policy_regulation", "sanction_restrict", "price_change"}

# 行业级措辞：替代旧的「清单行业关键词命中」，不依赖成分股资产（中英双语）
_SECTOR_WORDING_RE = re.compile(
    r"行业|产业链|全行业|国产|自主可控|板块|供应链|国产化"
    r"|(?<![A-Za-z])(?:industry|sector|supply[\s-]chain|domestic|self-sufficiency|chipmakers)(?![A-Za-z])",
    re.IGNORECASE)


def _kw_pattern(words: list) -> re.Pattern:
    """关键词 → 正则：英文词加字母边界防子串误命中（order 不误中 border），忽略大小写。"""
    parts = []
    for w in words:
        esc = re.escape(w)
        if re.search(r"[A-Za-z]", w):
            parts.append(r"(?<![A-Za-z])" + esc + r"(?![A-Za-z])")
        else:
            parts.append(esc)
    return re.compile("|".join(parts), re.IGNORECASE)


_EVENT_PATTERNS = {
    k: _kw_pattern(v[1])
    for k, v in EVENT_TYPES.items() if v[1]
}

# 量化数据识别（金额 / 比例 / 倍数与产能，中英双语：$35.1 billion / 5 billion yuan / 30,000 wafers 等）
_AMOUNT_RE = re.compile(
    r"\d+(?:\.\d+)?\s*(?:亿元|亿|万元|万|亿美元|百万|千万)"
    r"|[$¥￥]\s*\d+(?:\.\d+)?(?:\s*(?:billion|million|trillion|bn|mn|[BMT]))?"
    r"|\d+(?:\.\d+)?\s*(?:billion|million|trillion|bn|mn|yuan|RMB)",
    re.IGNORECASE)
_RATIO_RE = re.compile(r"\d+(?:\.\d+)?\s*%|百分之\d+|\d+(?:\.\d+)?\s*percent", re.IGNORECASE)
_MULTIPLE_RE = re.compile(
    r"\d+(?:\.\d+)?\s*(?:倍|纳米|nm|GW|MW|万片|万台|万套|颗|PFLOPS|TOPS"
    r"|wafers?|TFLOPS|GHz|MHz|fold|times|x)",
    re.IGNORECASE)
_FIRST_HAND_RE = re.compile(r"营收|净利|毛利|出货|产能|订单|研发|财报|同比|环比")
_NUM_RE = re.compile(r"\d")

# 澄清/否认/传闻语境：事件未经证实，重大性应降级
# （"公司澄清被制裁传闻" ≠ 制裁落地）。中英双语，英文词带字母边界。
_CLARIFICATION_RE = re.compile(
    r"澄清|否认|辟谣|谣言|不实|误传|传闻|假消息|子虚乌有|尚未证实|未经证实"
    r"|(?<![A-Za-z])(?:denies|denied|rumor|rumour|debunk|clarif\w*|unfounded|hoax|false report)(?![A-Za-z])",
    re.IGNORECASE)

_STAR50_CACHE: dict = {}


# ---------------------------------------------------------------------------
# 指数元信息 + 词典注入（清单不参与重大性/幅度计算）
# ---------------------------------------------------------------------------

def load_star50(path: str = STAR50_PATH) -> dict:
    """加载科创50 清单（惰性一次），只用于两件事：

    1. 指数元信息（index_name / index_code）
    2. 把成分股名注入词典，供实体识别与检索复用

    2026-12 起不做个股映射：members 不参与重大性计分，也不参与传导系数。
    清单缺失时返回空成员（诚实降级：不猜成分股）。
    """
    if _STAR50_CACHE:
        return _STAR50_CACHE

    meta, members, industry_keywords = {}, [], {}
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        meta = data.get("meta") or {}
        members = [m for m in (data.get("members") or [])
                 if isinstance(m, dict) and m.get("ts_code") and m.get("name")]
        industry_keywords = data.get("industry_keywords") or {}
    except FileNotFoundError:
        logger.warning(f"[Judgment] 科创50 清单不存在: {path}（映射降级为无命中）")
    except Exception as e:
        logger.warning(f"[Judgment] 科创50 清单加载失败: {e}")

    n = len(members)
    weight_pct = round(100.0 / n, 4) if n else 0.0
    name_map = {}
    for m in members:
        m["weight_pct"] = weight_pct
        name_map[m["name"]] = m["ts_code"]

    _STAR50_CACHE.update({
        "meta": meta, "members": members, "industry_keywords": industry_keywords,
        "name_map": name_map, "weight_pct": weight_pct,
    })

    # 注入词典：成分股名进入 stock_map / jieba，实体抽取与检索才能识别它们
    if name_map:
        try:
            from financial_rag.retrievers.dictionary_registry import get_registry
            get_registry().add_words(
                "stocks", {m["name"]: (m["ts_code"], m["name"]) for m in members},
                source="star50_members",
            )
        except Exception as e:
            logger.debug(f"[Judgment] 成分股注入词典跳过: {e}")

    logger.info(f"[Judgment] 科创50 清单: {n} 只，等权 {weight_pct}%，"
                f"官方={meta.get('authoritative', False)}")
    return _STAR50_CACHE


# ---------------------------------------------------------------------------
# 事件分类与重大性硬门槛
# ---------------------------------------------------------------------------

def classify_event(text: str, title: str = None) -> tuple:
    """事件类型识别：白名单关键词加权计分，最高者胜出，无命中 → other。

    计分原则（比纯命中计数更深）：
    - 标题/导语（title 或正文前 60 字）命中 ×3——编辑提炼的要点最能代表事件性质
    - 正文命中边际递减（封顶 3）——重复刷词不代表重要，正文顺带提"订单"不该劫持分类
    """
    text = text or ""
    lead = title if title else text[:60]
    best, best_score, matched = "other", 0, []
    for etype, pattern in _EVENT_PATTERNS.items():
        hits = pattern.findall(text)
        score = 3 * len(pattern.findall(lead)) + min(len(hits), 3)
        if score > best_score:
            best, best_score, matched = etype, score, sorted(set(hits))[:6]
    return best, matched


def score_materiality(text: str, metrics: dict = None,
                      event_type: str = "other") -> dict:
    """重大性硬门槛（自研规则，不交给 LLM 主观判断，也不依赖成分股清单）。

    计分：白名单事件 +30；板块级事件 +15；行业级措辞 +10；
          量化数据最高 +30（正文正则 + 抽取到的数值型指标）；
          短文 -20（仅非板块级且无量化时）。
    门槛 40：板块级事件裸命中即过，其他白名单事件需至少一个硬信号。
    2026-12 修复：metrics 此前是死参数（收了不用），现在数值型指标真参与计分；
    非数值 value（原文片段/型号）不计分；entities 死参数已删。
    """
    text = text or ""
    reasons, score = [], 0

    label = EVENT_TYPES.get(event_type, EVENT_TYPES["other"])[0]
    if event_type != "other":
        score += 30
        reasons.append(f"命中重大事件类型「{label}」+30")
    else:
        reasons.append("未命中重大事件白名单 +0")

    if event_type in _SECTOR_LEVEL:
        score += 15
        reasons.append("板块级事件（影响整个板块而非单一公司）+15")

    sector_wording = bool(_SECTOR_WORDING_RE.search(text))
    if sector_wording:
        score += 10
        reasons.append("行业级措辞（行业/产业链/国产/供应链等）+10")

    quant = 0
    if _AMOUNT_RE.search(text):
        quant += 15
        reasons.append("含具体金额 +15")
    if _RATIO_RE.search(text):
        quant += 10
        reasons.append("含具体比例 +10")
    if _MULTIPLE_RE.search(text):
        quant += 10
        reasons.append("含倍数/产能/制程等硬指标 +10")
    # 抽取到的数值型指标也算硬数据（只认纯数字 value，非数值片段不计分）
    numeric_metrics = 0
    for v in (metrics or {}).values():
        val = v.get("value") if isinstance(v, dict) else v
        if isinstance(val, bool):
            continue
        if isinstance(val, (int, float)):
            numeric_metrics += 1
        elif isinstance(val, str):
            try:
                float(val)
                numeric_metrics += 1
            except ValueError:
                pass
    if numeric_metrics and quant < 30:
        bonus = min(10, 30 - quant)
        quant += bonus
        reasons.append(f"抽取到 {numeric_metrics} 项数值型指标 +{bonus}")
    quant = min(30, quant)
    score += quant
    if not quant:
        reasons.append("无量化数据 +0")

    # 短快讯惩罚只在「非板块级事件 且 无量化数据」时生效：
    # "寒武纪被纳入实体清单"这类十几个字的重大节点不能被字数门槛漏掉
    if len(text.strip()) < 80 and event_type not in _SECTOR_LEVEL and not quant:
        score -= 20
        reasons.append("正文不足 80 字且无量化数据，信息量不够 -20")

    # 澄清/否认/传闻语境：事件未经证实，不能凭关键词判重大
    # （"公司澄清被制裁传闻" ≠ 制裁落地）。LLM 语义覆盖 + gate_mismatch 兜底 nuanced 翻转。
    clarification = bool(_CLARIFICATION_RE.search(text))
    if clarification and event_type != "other":
        score -= 25
        reasons.append("事件处于澄清/否认/传闻语境，未经证实 -25")

    score = max(0, min(100, score))
    is_material = event_type != "other" and score >= MATERIALITY_THRESHOLD
    if not is_material:
        reasons.append(f"未达重大门槛（{score} < {MATERIALITY_THRESHOLD}）→ 不出幅度、不建档")
    return {
        "is_material": is_material,
        "score": score,
        "threshold": MATERIALITY_THRESHOLD,
        "event_type": event_type,
        "event_label": label,
        "quant_score": quant,
        "sector_wording": sector_wording,
        "clarification": clarification,
        "reasons": reasons,
    }


def transmission_factor(event_type: str, materiality: dict) -> float:
    """事件影响面 → 传导系数（可解释、有界，不依赖成分股清单）。

    板块级事件（政策/制裁/价格战）影响整个科创板 → 满档 1.0；
    硬数据（量化分 ≥10）或行业级措辞 → 0.8（2026-12 校准：影响面超出单公司，
    旧 0.6 把重大利好压到 0.5% 量级）；其余 → 0.5。
    粗粒度分档不区分龙头与尾部公司，此局限在 magnitude_basis 明示。
    """
    if event_type in _SECTOR_LEVEL:
        return 1.0
    quant = materiality.get("quant_score", 0) or 0
    if quant >= 10 or materiality.get("sector_wording"):
        return 0.8
    return 0.5


# ---------------------------------------------------------------------------
# KB 佐证分（占最终权重 20%，零命中弃权）
# ---------------------------------------------------------------------------

def score_kb_support(kb_sources: list = None, kb_search_info: dict = None) -> dict:
    """知识库佐证强度：相关度 / 条数 / 一手数据 / 检索门控。

    用 top_score 相对 threshold 的倍数而非绝对分，避免不同检索标度失真。
    检索被硬拦截或零结果 → 佐证接近 0（诚实：没有证据就是没有）。
    """
    sources = kb_sources or []
    info = kb_search_info or {}
    reasons = []
    count = len(sources)

    if info.get("gate_blocked"):
        return {"score": 5, "count": count, "top_score": 0.0, "relevance_ratio": 0.0,
                "has_first_hand_data": False,
                "reasons": ["检索质量门控硬拦截，知识库无可用佐证 → 5 分"]}
    if not count:
        return {"score": 5, "count": 0, "top_score": 0.0, "relevance_ratio": 0.0,
                "has_first_hand_data": False,
                "reasons": ["知识库零结果，无佐证 → 5 分"]}

    tops = info.get("top_scores") or [s.get("score", 0) for s in sources]
    top = float(tops[0]) if tops else 0.0
    threshold = float(info.get("threshold") or 0) or 0.0
    ratio = (top / threshold) if threshold > 0 else 1.0
    ratio = max(0.0, min(2.0, ratio))

    score = 30
    reasons.append(f"检索到 {count} 条过阈值证据 → 基础 30")
    rel_bonus = round(15 * ratio)
    score += rel_bonus
    reasons.append(f"相关度 top/threshold={ratio:.2f} → +{rel_bonus}")
    cnt_bonus = round(20 * min(1.0, count / 3.0))
    score += cnt_bonus
    reasons.append(f"证据条数 {count}（3 条封顶）→ +{cnt_bonus}")

    joined = " ".join(str(s.get("text", ""))[:600] for s in sources[:5])
    has_data = bool(_NUM_RE.search(joined) and _FIRST_HAND_RE.search(joined))
    if has_data:
        score += 20
        reasons.append("证据含一手财务/经营数据 → +20")
    else:
        reasons.append("证据无一手数据 → +0")

    return {"score": max(0, min(100, score)), "count": count, "top_score": round(top, 4),
            "relevance_ratio": round(ratio, 3), "has_first_hand_data": has_data,
            "reasons": reasons}


def detect_contradiction(verdict: str, kb_sources: list = None) -> bool:
    """KB 与新闻方向是否明显矛盾（只降置信度，不翻转方向）。"""
    if verdict not in ("bullish", "bearish"):
        return False
    joined = " ".join(str(s.get("text", ""))[:800] for s in (kb_sources or [])[:5])
    if not joined:
        return False
    neg = len(re.findall(r"下降|亏损|裁员|下滑|制裁|暴跌|违规|退市|预警|不及预期", joined))
    pos = len(re.findall(r"增长|突破|超预期|创新高|获批|盈利|回暖|上调", joined))
    return (verdict == "bullish" and neg >= 2 and neg > pos) or \
           (verdict == "bearish" and pos >= 2 and pos > neg)


# ---------------------------------------------------------------------------
# 自研规则质量分 + LLM 置信度映射（合成侧内各 50%）
# ---------------------------------------------------------------------------

def score_rule_quality(text: str, metrics: dict = None, structured: dict = None) -> dict:
    """规则侧质量分：数据完备度 / 信号条数 / 证据逐字率 / 强度 / 判定依据。"""
    structured = structured or {}
    reasons, score = [], 0
    text = text or ""

    if metrics:
        score += 25
        reasons.append(f"抽取到 {len(metrics)} 项财务指标 → +25")
    else:
        reasons.append("未抽取到财务指标 → +0")

    sigs = structured.get("key_signals") or []
    if 2 <= len(sigs) <= 4:
        score += 20
        reasons.append(f"关键信号 {len(sigs)} 条（契约 2-4）→ +20")
    else:
        reasons.append(f"关键信号 {len(sigs)} 条越界 → +0")

    cited = [s for s in sigs if isinstance(s, dict) and (s.get("evidence") or "").strip()]
    verbatim = [s for s in cited
                if s["evidence"].startswith(("知识库:", "知识库：")) or s["evidence"] in text]
    if cited:
        rate = len(verbatim) / len(cited)
        bonus = round(25 * rate)
        score += bonus
        reasons.append(f"证据逐字命中率 {rate:.0%}（{len(verbatim)}/{len(cited)}）→ +{bonus}")
    else:
        reasons.append("信号无原文依据 → +0")

    sevs = [s.get("severity") for s in sigs
            if isinstance(s, dict) and isinstance(s.get("severity"), int)]
    if sevs and sum(sevs) / len(sevs) >= 3:
        score += 15
        reasons.append(f"平均信号强度 {sum(sevs) / len(sevs):.1f} ≥ 3 → +15")

    if (structured.get("verdict_reasoning") or "").strip():
        score += 15
        reasons.append("判定依据非空 → +15")
    else:
        reasons.append("判定依据缺失 → +0")

    return {"score": max(0, min(100, score)), "reasons": reasons}


_LLM_CONF_SCORE = {"high": 85, "medium": 60, "low": 30}


def llm_confidence_score(confidence: str) -> int:
    return _LLM_CONF_SCORE.get((confidence or "").strip().lower(), 40)


def confidence_label(score: float) -> str:
    """融合分 → 置信度标签。阈值偏严：证据与输出质量高不等于判断一定对。"""
    if score >= 80:
        return "high"
    if score >= 55:
        return "medium"
    return "low"


# ---------------------------------------------------------------------------
# 幅度：规则基线 / KB 校准 / LLM 预期 → 20-80 融合（零命中弃权）
# ---------------------------------------------------------------------------

def _sign(verdict: str) -> int:
    return 1 if verdict == "bullish" else (-1 if verdict == "bearish" else 0)


# verdict_grade → 幅度强度乘数：强度分层传导进温度，重大利好与轻微利好必须拉开差距
# 与重大性强度系数并存不合并：重大性 = 证据硬度（规则量），grade = LLM 综合强度判断
# major 1.6→2.0（2026-12 校准：对齐 prompt「major 中心≈moderate 1.5-2 倍」锚点上沿）
_GRADE_MAG_FACTOR = {"major": 2.0, "moderate": 1.0, "minor": 0.55}


def rule_magnitude(event_type: str, verdict: str, materiality: dict,
                   uncertainty: float = 0.0, grade: str = "") -> list:
    """自研规则幅度：经验基线 × 强度系数 × 影响面传导系数 × grade 乘数，符号取自 verdict。

    方向性区间非对称：方向已由 verdict 判定，不确定的是"动多少"不是"往哪动"——
    近端（方向承诺侧）固定 0.65c 不随不确定度放宽，远端随 u 放宽（0.4c → 0.8c）。
    下限是方向兑现的保守估计（不贴 0），上限宽度传达"我们有多确定"。
    grade 缺失/非法 → 乘数 1.0，回落纯重大性口径（降级路径诚实）。
    中性保持对称 ±0.3(1+u)：无方向承诺，两侧同等放宽。
    """
    lo, hi = EVENT_TYPES.get(event_type, EVENT_TYPES["other"])[2]
    mid = (lo + hi) / 2.0
    intensity = 0.6 + 0.7 * (materiality.get("score", 0) / 100.0)
    factor = transmission_factor(event_type, materiality)
    grade_factor = _GRADE_MAG_FACTOR.get(grade, 1.0)
    u = max(0.0, min(1.0, uncertainty))
    s = _sign(verdict)
    if s == 0:
        w = 0.3 * (1 + u)
        return [round(-w, 2), round(w, 2)]
    center = mid * intensity * factor * grade_factor * s
    half_near = abs(center) * 0.35
    half_far = abs(center) * 0.4 * (1 + u)
    # 负方向时近/远端翻转，排序保证 [下限, 上限] 语义
    return sorted([round(center - half_near * s, 2), round(center + half_far * s, 2)])


def kb_magnitude(rule_range: list, kb_support: dict) -> list:
    """KB 侧幅度：规则基线经佐证强度校准（佐证弱 → 保守收窄）。

    零命中不校准（f=1.0）：没有证据 ≠ 利空证据，不应无理由收窄幅度。
    知识库无结构化的历史事件实证幅度，故 KB 侧以校准系数参与，
    此局限在 magnitude_basis 中明示，不假装有历史实证。
    """
    if not kb_support.get("count", 0):
        return list(rule_range)
    f = 0.6 + 0.6 * (kb_support.get("score", 0) / 100.0)
    return [round(v * f, 2) for v in rule_range]


def normalize_llm_magnitude(raw, verdict: str) -> tuple:
    """校验 LLM 给的幅度区间：非法/越界 → 丢弃（不截断成看似合理的数字）。

    Returns: (range or None, warnings)
    """
    warns = []
    if raw is None:
        return None, warns
    if not isinstance(raw, (list, tuple)) or len(raw) != 2:
        return None, ["star50_impact.magnitude_pct 非二元区间，已丢弃"]
    try:
        lo, hi = float(raw[0]), float(raw[1])
    except (TypeError, ValueError):
        return None, ["star50_impact.magnitude_pct 含非数值，已丢弃"]
    if lo > hi:
        lo, hi = hi, lo
        warns.append("magnitude_pct 上下限颠倒，已交换")
    if max(abs(lo), abs(hi)) > MAGNITUDE_CAP:
        return None, [f"magnitude_pct 超出 ±{MAGNITUDE_CAP}% 常识上限，已丢弃"]
    s = _sign(verdict)
    if s and (lo * s < 0 or hi * s < 0):
        warns.append("magnitude_pct 符号与 verdict 方向不一致，融合时以方向为准")
        lo, hi = abs(lo) * s, abs(hi) * s
        if lo > hi:
            lo, hi = hi, lo
    return [round(lo, 2), round(hi, 2)], warns


def _mid(r: list) -> float:
    return (r[0] + r[1]) / 2.0


def _blend(a: list, b: list, wa: float) -> list:
    """按权重混合两个区间（端点分别加权）。"""
    return [round(a[0] * wa + b[0] * (1 - wa), 2),
            round(a[1] * wa + b[1] * (1 - wa), 2)]


# ---------------------------------------------------------------------------
# 总装：重大性 → 温度 → 置信度融合
# ---------------------------------------------------------------------------

def synthesize(text: str, structured: dict, assessment: str, confidence: str, *,
               metrics: dict = None, entities: dict = None,
               kb_sources: list = None, kb_search_info: dict = None) -> dict:
    """自研评判机制总入口。

    Returns: {materiality, star50_impact, judgment_trace, confidence_fused}
    star50_impact 为 None 表示未达重大门槛（诚实：不给幅度）。
    """
    structured = structured or {}
    rule_event, matched = classify_event(text)
    event_type = rule_event
    # LLM 给的 event_type 优先（它读得懂语义），但必须在白名单内
    llm_event = (structured.get("event_type") or "").strip()
    if llm_event in EVENT_TYPES:
        event_type = llm_event
    materiality = score_materiality(text, metrics, event_type)

    # 前后置口径一致性（2026-12 修复）：前置门槛（注入 prompt 的那份）用规则分类，
    # 后置采纳 LLM 事件类型；两者重大性结论翻转时留痕告警，不再静默不一致。
    gate_mismatch = None
    if event_type != rule_event:
        rule_only = score_materiality(text, metrics, rule_event)
        if rule_only["is_material"] != materiality["is_material"]:
            gate_mismatch = {
                "rule_event": rule_event, "rule_score": rule_only["score"],
                "rule_material": rule_only["is_material"],
                "final_event": event_type, "final_score": materiality["score"],
                "final_material": materiality["is_material"],
            }
            logger.warning(
                f"[Judgment] 重大性前后置口径不一致: 规则「{rule_event}」"
                f"{rule_only['score']}分(material={rule_only['is_material']}) → "
                f"LLM「{event_type}」{materiality['score']}分(material={materiality['is_material']})")

    kb_support = score_kb_support(kb_sources, kb_search_info)
    rule_quality = score_rule_quality(text, metrics, structured)
    llm_conf = llm_confidence_score(confidence)
    contradiction = detect_contradiction(assessment, kb_sources)

    verdict = structured.get("verdict") or assessment or "neutral"
    raw_llm = (structured.get("star50_impact") or {}).get("magnitude_pct") \
        if isinstance(structured.get("star50_impact"), dict) else None
    l_range, mag_warns = normalize_llm_magnitude(raw_llm, verdict)

    # KB 零命中弃权：没有证据 ≠ 证据弱，零命中时不让 KB 拖低置信度/幅度
    kb_abstain = kb_support["count"] == 0
    w_kb = 0.0 if kb_abstain else W_KB
    w_self = 1.0 - w_kb
    conf_score = w_kb * kb_support["score"] + w_self * (
        W_RULE_IN_SELF * rule_quality["score"] + (1 - W_RULE_IN_SELF) * llm_conf)
    if contradiction:
        conf_score = max(0.0, conf_score - 20)
    # 重大新闻但 LLM 没给出可用幅度 → 结构化输出不完整，置信度下调
    if materiality["is_material"] and l_range is None:
        conf_score = max(0.0, conf_score - 10)
    conf_score = round(conf_score, 1)

    trace = {
        "weights": {"kb": w_kb, "self": w_self, "rule_in_self": W_RULE_IN_SELF,
                    "kb_abstain": kb_abstain},
        "kb": dict(kb_support, weight=w_kb),
        "rule": dict(rule_quality, weight=w_self * W_RULE_IN_SELF),
        "llm": {"confidence_input": confidence, "score": llm_conf,
                "weight": w_self * (1 - W_RULE_IN_SELF)},
        "event": {"type": event_type, "label": EVENT_TYPES.get(event_type, ("其他",))[0],
                  "matched_keywords": matched, "source": "llm" if llm_event in EVENT_TYPES else "rule",
                  "rule_type": rule_event, "clarification": materiality.get("clarification", False)},
        "gate_mismatch": gate_mismatch,
        "contradiction": contradiction,
        "confidence_score": conf_score,
        "confidence_fused": confidence_label(conf_score),
        "transmission_factor": transmission_factor(event_type, materiality),
    }

    if not materiality["is_material"]:
        trace["magnitude"] = {"skipped": True,
                              "reason": "未达重大性硬门槛，不做幅度预测"}
        return {"materiality": materiality,
                "star50_impact": None, "judgment_trace": trace,
                "confidence_fused": confidence_label(conf_score)}

    # 不确定度（0~1）：重大性裕度小 + 无硬数据 + LLM 缺幅度 → 区间诚实放宽
    # KB 佐证弱由 kb_magnitude 单独校准，不在此重复计入
    margin_u = 1 - max(0.0, min(1.0, (materiality["score"] - MATERIALITY_THRESHOLD) / 40.0))
    quant_u = 1 - min(1.0, (materiality.get("quant_score", 0) or 0) / 30.0)
    llm_u = 1.0 if l_range is None else 0.0
    uncertainty = round(0.5 * margin_u + 0.2 * quant_u + 0.3 * llm_u, 3)

    grade = structured.get("verdict_grade") or ""
    grade_factor = _GRADE_MAG_FACTOR.get(grade, 1.0)
    r_range = rule_magnitude(event_type, verdict, materiality, uncertainty, grade=grade)
    k_range = kb_magnitude(r_range, kb_support)

    degraded = l_range is None
    self_range = _blend(r_range, l_range, W_RULE_IN_SELF) if l_range else r_range
    fused = _blend(k_range, self_range, w_kb)
    fused = [max(-MAGNITUDE_CAP, min(MAGNITUDE_CAP, v)) for v in fused]
    if fused[0] > fused[1]:
        fused = [fused[1], fused[0]]

    star = load_star50()
    verification = structured.get("verification") or {}
    llm_impact = structured.get("star50_impact") if isinstance(
        structured.get("star50_impact"), dict) else {}

    basis = (llm_impact.get("basis") or "").strip()
    transmission = (llm_impact.get("transmission") or "").strip()
    if not transmission:
        scope = ("科创板整体" if event_type in _SECTOR_LEVEL
                 else "相关产业链" if materiality.get("sector_wording")
                 else "板块情绪")
        transmission = f"事件「{materiality['event_label']}」→ {scope} → 科创50指数"

    impact = {
        "index_code": star["meta"].get("index_code", "000688.SH"),
        "index_name": star["meta"].get("index_name", "科创50"),
        "direction": verdict,
        "magnitude_pct": fused,
        "horizon_days": verification.get("horizon_days"),
        "horizon_type": verification.get("horizon_type", "trading"),
        "transmission": transmission,
        "basis": basis,
        "confidence": confidence_label(conf_score),
        "degraded": degraded,
        "magnitude_basis": (
            f"经验基线×强度×影响面分档×grade乘数({grade_factor})（规则侧 {r_range}）经 KB 佐证校准（{k_range}），"
            f"与 LLM 预期（{l_range if l_range else '缺失，仅用规则侧'}）按 {w_kb:.0%}/{w_self:.0%} 融合"
            + ("（KB 零命中弃权：不校准、不占权重）" if kb_abstain else "") + "；"
            f"方向性区间非对称：下限承诺方向、上限随不确定度放宽（u={uncertainty}：重大性裕度/硬数据/LLM 幅度缺失）；"
            "非实测。不做个股映射，传导按事件影响面粗粒度分档，不区分龙头与尾部公司"
        ),
        "warnings": mag_warns,
    }
    trace["magnitude"] = {
        "skipped": False, "rule_range": r_range, "kb_range": k_range,
        "llm_range": l_range, "self_range": self_range, "fused_range": fused,
        "intensity_factor": round(0.6 + 0.7 * (materiality["score"] / 100.0), 4),
        "grade_factor": grade_factor,
        "transmission_factor": transmission_factor(event_type, materiality),
        "kb_factor": round(0.6 + 0.6 * (kb_support["score"] / 100.0), 4),
        "uncertainty": uncertainty,
        "degraded": degraded, "warnings": mag_warns,
    }
    logger.info(f"[Judgment] 重大性={materiality['score']}({materiality['is_material']}) "
                f"事件={event_type} 传导={transmission_factor(event_type, materiality)} "
                f"幅度={fused}% 置信度={conf_score}→{confidence_label(conf_score)} "
                f"KB={kb_support['score']} 规则={rule_quality['score']} LLM={llm_conf}"
                + (" [降级:无LLM幅度]" if degraded else ""))
    return {"materiality": materiality,
            "star50_impact": impact, "judgment_trace": trace,
            "confidence_fused": confidence_label(conf_score)}