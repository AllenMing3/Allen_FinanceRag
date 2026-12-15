"""规则资产与硬口径常量：事件基线表 / 关键词正则 / 门槛与权重 / 科创50 元信息。

本文件只放数据与常量，不含打分逻辑（打分见 rules.py，幅度见 magnitude.py，融合见 synthesize.py）。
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
    os.path.dirname(__file__), "..", "..", "..", "data", "dictionaries", "star50_members.json"
))

# 重大性硬门槛：低于此分不出温度、不建档
# 口径（不做个股映射后重算）：板块级事件裸命中即过（30+15=45）；
# 其他白名单事件门槛上浮 5 分（45），单个小比例/小额或泛泛行业措辞不再够格。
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
# 2026-12 收窄：裸「行业」太泛（行业标准/行业协会/各行业），只认明确指向全行业影响面的措辞
_SECTOR_WORDING_RE = re.compile(
    r"产业链|全行业|行业级|跨行业|行业整体|行业普遍|行业性|行业供需|行业格局|行业景气|行业景气度"
    r"|国产|自主可控|板块|供应链|国产化"
    r"|(?<![A-Za-z])(?:sector[\s-]wide|industry[\s-]wide|whole\s+industry|across\s+(?:the\s+)?(?:industry|sector)"
    r"|supply[\s-]chain|domestic|self-sufficiency|chipmakers)(?![A-Za-z])",
    re.IGNORECASE)

# 未落地语境：拟议/草案/计划类表述——事件尚未正式落地，重大性应降级
# （"征求意见稿"/"计划收购"/"媒体报道拟上市" ≠ 政策落地/交易完成）。
# 注意排除「行动计划/发展规划」等正式文件名中的「计划」。
_MOOT_RE = re.compile(
    r"征求意见|意见稿|草案|拟议|传闻|据传|消息人士|知情人士|媒体报道|据外媒|据报道"
    r"|寻求|考虑|酝酿|若成真|若落地|尚未落地|未落地"
    r"|拟(?:收购|投资|建设|建|上市|发布|推出|设立|募资|增发|分拆|合作|签署|启动|开展"
    r"|采购|购买|出售|减持|回购|申请|引入|扩产|投产|新建|研发|于)"
    r"|计划(?:收购|投资|建设|建|上市|发布|推出|设立|募资|增发|分拆|合作|签署|启动|开展"
    r"|采购|购买|出售|减持|回购|申请|引入|扩产|投产|新建|研发)"
    r"|(?<![A-Za-z])(?:rumou?r|reportedly|proposed|draft|planned|plans\s+to|seeking|considering)(?![A-Za-z])",
    re.IGNORECASE)

# 强未证实语境（传闻/拟议/草案/征求意见）：契约侧要求 verdict_grade 最高 minor、置信度降档
_UNCONFIRMED_RE = re.compile(
    r"传闻|据传|消息人士|知情人士|拟议|草案|征求意见|意见稿|若成真|若落地|尚未落地|未落地"
    r"|(?<![A-Za-z])(?:rumou?r|reportedly|proposed|draft|unconfirmed)(?![A-Za-z])",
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
