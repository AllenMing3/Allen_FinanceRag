"""今日热门四条：AI / 芯片方向 × 国内/国际 × 利好/利空 的 2×2 候选新闻。

数据源（2026-12-24 改）：主池为权威第一手快讯 + 东财时间序 + AI 垂媒 RSS 并发（新浪财经 7×24 /
金十快讯 / 财联社电报 / 华尔街见闻快讯 / 新浪财经滚动 / 东方财富搜索时间序 / AI 垂媒 RSS，
见 rss_fetcher）；LLM 联网搜索降为补充（若模型客户端提供 web_search，则用其原生
search_results，4 条 site: 限定权威财经站 query，只收 time_verified=True 的当天稿
并追加在主池后；DeepSeek 无联网搜索能力时自动跳过该路，仅用主池）；两路并发采集合并 → 过滤黑名单/UGC 自媒体/聚合页/首页/重复链接 → 聚类 →
LLM 分类 → 选槽。
不用兼容端点 enable_search：它只回正文不返回来源，模型自报 url 会编造。
UGC/自媒体/聚合域名过滤（搜狐号/百家号/东财财富号/网易号/风闻等）见 _UGC_HOST_PATHS。
- 方向/地域/情绪（2026-12 用户拍板去词典化）：候选聚类交 LLM 语义判断哪些新闻属于 AI/芯片方向、
  国内还是国际、利好还是利空及强度/置信度与关键要素（HOT_NEWS_CLASSIFY_*）；规则词典
  （data/dictionaries/lexicon.json 经 shared/lexicon.py）只做 LLM 缺失/调用失败时的兜底。
  2026-12-24 压耗时：两阶段——一阶段粗筛只回 ids（HOT_NEWS_FILTER_*，失败/超时保留整批），
  二阶段仅对入选候选按 10 条/批完整分类；采集/分类均改用 wait 超时 + shutdown(wait=False)
- 灰区合法出口（2026-12-23 线 1 试点）：LLM 判 neutral 或 confidence=low 的候选不占 4 槽，
  进 data["gray"] 透出供审计（宁空槽不塞假判）；边界样本集在 financial_rag/eval/golden/
- 市场表现类新闻不做候选（2026-12-16 用户拍板）：当天盘面播报 / 指数涨跌 / 个股涨跌停连板 /
  游资与资金流向等无产业事件增量（我们在做未来 1~2 周推测），先做确定性过滤再送 LLM 分类；
  但产品/材料价格涨跌（内存涨价、晶圆报价重挫）、供需/库存、上下游传导属产业信号，保留（2026-12-22）
- 当日优先：只收当天发布的新闻；当天池太小回退近 24 小时并标注 window
- 热度：五因子综合排序分 rank（符合度 30 + 影响度 30 + 实时性 15 + 权威度 15 − 二手/噪音扣分 10）；
  来源权威、一手/评论/传闻/标题党、旧闻重炒均由 LLM 分类语义判断（不堆关键词表），程序只做数学加权
- 多次取样（2026-12-30）：细分类 LLM 每批独立采样 3 次（temperature 0.5），逐条逐字段投票聚合
  （多数票 / 强度中位数 / 要素频次并集；平票取保守侧），再按 heat 排序取各槽 top1——单次 top1 不可靠
- 同事件按标题 bigram 包含度聚类；选 4 槽时同一事件（bigram 相似或 LLM 给的 event 归并名相同）最多占 1 槽
- 诚实缺席：某槽无达标样本返回 item=None + reason，不硬凑
"""
from __future__ import annotations

import html
import json
import logging
import math
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor, wait
from datetime import datetime, timedelta
from typing import Dict, List, Optional
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

import httpx

logger = logging.getLogger(__name__)

_CACHE: Dict[str, object] = {"ts": 0.0, "data": None}
_CACHE_TTL = 600.0  # 10 分钟缓存，避免反复抓外部源
_CACHE_LOCK = threading.Lock()  # ts/llm/data 同写同读，避免并发下键间不一致
# 搜索关键词 / 地域主体（公司名、机构、行业名）/ 情绪词 / AI 方向词统一来自词表资产
# （data/dictionaries/lexicon.json，见 shared/lexicon.py）：加公司名、行业名只改 JSON。
from financial_rag.shared.lexicon import (  # noqa: E402
    HOT_AI_TERMS as _AI_TERMS,
    HOT_BEAR_STRONG as _BEAR_STRONG,
    HOT_BEAR_WEAK as _BEAR_WEAK,
    HOT_BULL_STRONG as _BULL_STRONG,
    HOT_BULL_WEAK as _BULL_WEAK,
    HOT_DOM_STRONG as _DOM_STRONG,
    HOT_DOM_WEAK as _DOM_WEAK,
    HOT_INTL_STRONG as _INTL_STRONG,
    HOT_INTL_WEAK as _INTL_WEAK,
    HOT_REGION_SUPPRESS as _REGION_SUPPRESS,
)

_PUNCT_RE = re.compile(r"[\s\u3000，。、！？；：“”‘’（）()【】\[\]《》<>—\-_·,.;:!?\"'/\\|]+")
_SPACE_RE = re.compile(r"\s+")
# 短引号内容（如 “AI央行”“降准降息”）：标题党常用比喻写法，匹配词典前剥离
_SHORT_QUOTE_RE = re.compile(r"[“\"「『‘]([^”\"」』’]{1,16})[”\"」』’]")
# 缓释语境：「降低前期投入压力」「缓解风险」不是利空，情绪打分前删掉
_EASE_RE = re.compile(r"(降低|缓解|化解|减轻|消除)[^，。；！？]{0,8}(压力|风险|负担)")

_SLOT_META = [
    ("dom_bull", "domestic", "bullish", "国内 · 利好"),
    ("dom_bear", "domestic", "bearish", "国内 · 利空"),
    ("intl_bull", "international", "bullish", "国际 · 利好"),
    ("intl_bear", "international", "bearish", "国际 · 利空"),
]


# ===================== 文本/时间工具 =====================

def _norm(text: str) -> str:
    """归一化：去标点与空白、小写（标题聚类/词典匹配用）"""
    return _PUNCT_RE.sub("", str(text or "")).lower()


def _squash(text: str) -> str:
    """去掉全部空白，避免标题断词/排版空格导致关键词漏命中"""
    return _SPACE_RE.sub("", str(text or "")).lower()


def _strip_short_quotes(text: str) -> str:
    """剥离引号内的短内容（≤8 字，多为比喻/强调写法），长引语保留

    例：《当“AI央行”开始“降准降息”》剥后不再命中「央行/降准/降息」词典，
    避免比喻标题被误判成国内政策利好；真正政策新闻（不带引号）不受影响。
    """
    def _repl(m):
        inner = _PUNCT_RE.sub("", m.group(1))
        return "" if len(inner) <= 8 else m.group(0)
    return _SHORT_QUOTE_RE.sub(_repl, str(text or ""))


# ===================== 市场表现类新闻过滤（2026-12-16 引入，2026-12-22 重写） =====================
# 我们在做未来 1~2 周的影响推测，要的是能改变产业预期/情绪/上下游的新闻：政策监管、订单财报、
# 产品技术、产能供需、上游材料与产品价格、缺货涨价/库存/砍单、裁员/事故/制裁等；
# 不要的是「今天盘面怎么走」：盘面播报、指数涨跌、个股涨跌停/连板、游资与资金流向等，
# 只记录当日交易行为，没有产业增量 → 不进热门候选（LLM 不可用/超时也不靠它兜底）。
#
# 判断分四层（从硬到软），避免把「内存涨价、晶圆报价重挫」这类产业链量价信号当成股价涨跌误杀：
# 1. 盘面/指数播报 → 硬过滤
# 2. 标题或摘要里有实质产业事件（政策/订单/财报/供需/价格/风险扰动…）→ 保留
# 3. 个股交易行为（游资/涨跌停/资金流向/异动…）且无产业事件 → 过滤
# 4. 模糊涨跌词（大涨/暴跌/飙升/拉升/跳水…）看主语：
#    产业量价主语（内存/晶圆/报价/价格/出货量…）→ 上下游传导信号，保留；
#    股市主语（股价/概念股/板块/指数/市值…）或带涨跌幅数字 → 过滤；主语不明 → 保留交 LLM 判

# 盘面/时段综述：标题以市场名+时段词开头（如「美股开盘：…」「港股午盘：…」），排除「开盘前/收盘后」
_SESSION_WRAP_RE = re.compile(
    r"^(?:美股|港股|A股|欧股|日股|韩股|亚太(?:股市)?|两市|沪深)"
    r"[^，。；:：]{0,6}?"
    r"(?:开盘(?!前)|盘中|早盘|午盘|尾盘|收盘(?!后)|午评|收评|(?<!开)盘前|(?<!收)盘后)"
)
# 指数涨跌综述：三大指数涨跌不一/沪指涨0.5%/纳指收涨（不拦「AI芯片股集体大涨」这类无指数主语的）
_INDEX_MOVE_RE = re.compile(
    r"(?:三大指数|三大股指|主要股指|主要指数|美股(?:三大)?指数|A股(?:三大)?指数|港股(?:三大)?指数|"
    r"沪指|深成指|创业板指|科创50|纳指|道指|标普(?:500)?|恒指|恒生(?:科技)?指数|日经225|指数|股指)"
    r"[^，。；]{0,8}?"
    r"(?:涨跌不一|涨跌互现|涨跌参半|集体(?:收涨|收跌|高开|低开|上涨|下跌|收平)|"
    r"收涨|收跌|收平|收报|报收|涨超|跌超|涨逾|跌逾|高开|低开|上涨|下跌|"
    r"(?:小|微)?(?:涨|跌)\d+(?:\.\d+)?%)"
)
# 个股交易行为词：只记录二级市场怎么交易，本身不含产业增量
_STOCK_TRADING_RE = re.compile(
    r"游资|龙虎榜|连板|涨停|跌停|炸板|封板|打板|地天板|天地板|主力资金|净流入|净流出|"
    r"北向资金|南向资金|融资余额|换手率|股价异动|盘中异动|异动拉升|题材炒作|概念炒作|"
    r"妖股|获利盘|套牢盘|解套|砸盘|护盘|抢筹|资金出逃|遭抛售|被抛售|抛压|冲高回落|"
    r"翻红|翻绿|市值蒸发|市值缩水"
)
# 模糊涨跌词：既可说股价，也可说产品/材料价格（内存暴涨、运价飙升、芯片价格大跌…）
_PRICE_MOVE_RE = re.compile(
    r"大涨|大跌|飙升|重挫|暴涨|暴跌|涨超|跌超|涨逾|跌逾|收涨|收跌|高开|低开|"
    r"走强|走弱|走高|走低|拉升|跳水|微涨|微跌"
)
# 股市主语：涨跌说的是股价/指数/板块，而非产品、材料价格
_STOCK_SUBJECT_RE = re.compile(
    r"股价|个股|股票|[\u4e00-\u9fa5A-Za-z0-9]{1,6}股(?!价|份|东|权|息|利|市)|"
    r"概念|题材|板块|指数|股指|市值|A股|港股|美股|中概股|沪深|两市|ETF|"
    r"收报|报收|开盘|收盘|午盘|尾盘|盘前|盘中|涨跌停|涨停板|跌停板"
)
# 产业量价主语：产品/原材料/供需量价变化 → 上下游传导与情绪信号，必须保留
_INDUSTRY_SIGNAL_RE = re.compile(
    r"价格|报价|售价|出厂价|现货价|成交价|单价|金价|油价|锂价|铜价|硅价|运价|"
    r"内存|存储|颗粒|DRAM|NAND|HBM|闪存|晶圆|硅片|硅料|光刻胶|面板|屏幕|显卡|"
    r"芯片|处理器|服务器|光模块|电池|锂|钴|镍|铜|铝|稀土|钢材|水泥|原油|天然气|"
    r"海运费|运费|租金|出货量|销量|产量|产能|出口量|进口量|渗透率|市占率|份额"
)
# 明确量价词：即使标题带「芯片股/板块」等股市主语，有这些词也说明发生了产品量价变化
_PRICE_VOLUME_RE = re.compile(
    r"价格|报价|售价|出厂价|现货价|成交价|单价|出货量|销量|产量|出口量|进口量|"
    r"产能利用率|渗透率|市占率|份额"
)
# 带涨跌幅数字的行情式表述（英伟达大跌5%/飙升30%）
_QUOTE_PCT_RE = re.compile(r"(?:涨|跌|升|降|挫)[^，。；]{0,2}?\d+(?:\.\d+)?%")
# 实质产业事件词：供需/订单/政策/风险扰动等有产业增量的硬事件；
# 软词（计划/拟/传闻/回应/澄清/否认/辟谣）不再用来放行行情标题
_EVENT_HINT_RE = re.compile(
    r"政策|新规|监管|证监会|交易所|国务院|发改委|工信部|财政部|商务部|央行|白宫|国会|法案|"
    r"审查|调查(?!显示|发现)|约谈|反垄断|补贴|配额|出口管制|出口限制|关税|反倾销|制裁|管制|禁令|实体清单|"
    r"发布|推出|首发|上市(?!公司)|获批|中标|签约|签订|订单|合同|采购|招标|定点|供货|合作|协议|"
    r"财报|业绩|营收|净利|毛利|预增|预亏|亏损|超预期|不及预期|指引|下调|上调|预警|警告|"
    r"分红|回购|增持|减持|质押|注资|"
    r"并购|收购|重组|增资|入股|分拆|融资|募资|投资(?!者)|扩产|增产|投产|量产|试产|产能|出货|交付|装机|"
    r"研发|突破|专利|流片|送样|认证|验证|开源|适配|"
    r"涨价|提价|降价|调价|涨价函|价格战|缺货|断货|断供|库存|去库|补库|累库|砍单|加单|"
    r"排产|开工率|稼动率|良率|交期|出货量|市占率|份额|渗透率|减产|限产|停产|复产|检修|"
    r"立案|处罚|罚款|诉讼|召回|事故|爆炸|火灾|停电|罢工|裁员|降本|造假|暴雷|"
    r"人事|辞职|辞任|任命|离职|换帅"
)


def _is_market_action_news(title: str, content: str = "") -> bool:
    """是否为「当天市场表现/交易行为」类新闻（无产业事件增量，不进热门候选）。

    1. 盘面/时段综述、指数涨跌综述 → 直接过滤
    2. 标题/摘要含实质产业事件（政策、订单、财报、供需、涨价、事故…）→ 保留
    3. 个股交易行为词（游资、连板、涨跌停、资金流向…）→ 过滤
    4. 模糊涨跌词：产业量价主语保留（内存涨价/晶圆报价下跌=上下游信号）；
       股市主语或带涨跌幅数字则过滤；主语不明保留交 LLM 判断
    """
    t = _SPACE_RE.sub("", str(title or ""))
    if not t:
        return False
    if _SESSION_WRAP_RE.search(t) or _INDEX_MOVE_RE.search(t):
        return True
    full = t + _SPACE_RE.sub("", str(content or "")[:200])
    if _EVENT_HINT_RE.search(full):
        return False
    if _STOCK_TRADING_RE.search(t):
        return True
    if _PRICE_MOVE_RE.search(t):
        if _STOCK_SUBJECT_RE.search(t):
            # 股市主语：只有明确量价词（内存价格暴涨，芯片股大涨）才算产业信号
            return not _PRICE_VOLUME_RE.search(t)
        if _INDUSTRY_SIGNAL_RE.search(t):
            return False  # 产业主语：内存/晶圆/运价等涨跌 = 上下游传导信号
        if _QUOTE_PCT_RE.search(t):
            return True  # 仅「某公司大涨5%」式行情表述
    return False


def _bigrams(norm: str):
    if len(norm) < 2:
        return frozenset([norm]) if norm else frozenset()
    return frozenset(norm[i:i + 2] for i in range(len(norm) - 1))


def _sim_big(a, b) -> float:
    """字符 bigram 包含度（短标题被长标题包含即视为同事件）

    极短标题（<8 个 bigram，约 9 字以内）共性短语太多，必须完全包含才算同事件：
    「美股短线跳水」与「港股大模型概念股短线跳水…」共享 4/5，但主谓不同。
    """
    if not a or not b:
        return 0.0
    m = min(len(a), len(b))
    shared = len(a & b)
    if not m or not shared:
        return 0.0
    if m < 8 and shared < m:
        return 0.0
    return shared / m


def _parse_time(raw) -> Optional[datetime]:
    """兼容 Unix 时间戳（同花顺 ctime）与 'YYYY-MM-DD HH:MM[:SS]' 字符串"""
    if raw is None:
        return None
    s = str(raw).strip()
    if not s:
        return None
    if s.isdigit():
        try:
            v = int(s)
            if v > 1e12:
                v = v / 1000.0
            return datetime.fromtimestamp(v)
        except (ValueError, OSError, OverflowError):
            return None
    m = re.match(r"(\d{4})[-/](\d{1,2})[-/](\d{1,2})(?:[ T](\d{1,2}):(\d{2})(?::(\d{2}))?)?", s)
    if m:
        try:
            return datetime(int(m[1]), int(m[2]), int(m[3]),
                            int(m[4] or 0), int(m[5] or 0), int(m[6] or 0))
        except ValueError:
            return None
    return None


# ===================== 分类与打分 =====================

_ASCII_TERM_RE: Dict[str, re.Pattern] = {}


def _has_term(text: str, term: str) -> bool:
    """词典命中：中文词子串匹配；ASCII 词按小写字母边界匹配（避免 ai 命中 said 等）"""
    t = term.lower()
    if t.isascii() and t.replace("-", "").replace("_", "").isalnum():
        pat = _ASCII_TERM_RE.get(t)
        if pat is None:
            pat = re.compile(r"(?<![a-z0-9])" + re.escape(t) + r"(?![a-z0-9])")
            _ASCII_TERM_RE[t] = pat
        return bool(pat.search(text))
    return t in text


def _hits(text: str, words: List[str]) -> int:
    return sum(1 for w in words if _has_term(text, w))


def _ai_hits(text: str) -> List[str]:
    return [w for w in _AI_TERMS if _has_term(text, w)]


def _classify_region(text: str) -> str:
    # 地域误伤例（如「博通集成」是 A 股公司，不能被国际词典的「博通」误伤）配在 lexicon.json
    for _w in _REGION_SUPPRESS:
        text = text.replace(_w, "")
    intl = 2 * _hits(text, _INTL_STRONG) + _hits(text, _INTL_WEAK)
    dom = 2 * _hits(text, _DOM_STRONG) + _hits(text, _DOM_WEAK)
    if intl > dom or (intl == dom and intl > 0):
        return "international"
    return "domestic"


def _sentiment_score(text: str, strong: List[str], weak: List[str]) -> int:
    return 2 * _hits(text, strong) + _hits(text, weak)


def _classify_sentiment(title: str, body: str):
    """标题权重 2、摘要权重 1；返回 (bullish|bearish|'', 强度, 命中词)"""
    bull = 2 * _sentiment_score(title, _BULL_STRONG, _BULL_WEAK) + _sentiment_score(body, _BULL_STRONG, _BULL_WEAK)
    bear = 2 * _sentiment_score(title, _BEAR_STRONG, _BEAR_WEAK) + _sentiment_score(body, _BEAR_STRONG, _BEAR_WEAK)
    if bull > bear:
        matched = [w for w in _BULL_STRONG + _BULL_WEAK if _has_term(title, w)][:2]
        return "bullish", bull - bear, matched
    if bear > bull:
        matched = [w for w in _BEAR_STRONG + _BEAR_WEAK if _has_term(title, w)][:2]
        return "bearish", bear - bull, matched
    return "", 0, []


# ===================== 分类标签（2026-12-23 用户拍板：热门卡片透出内容分类） =====================
# 固定标签体系（LLM 优先产出、白名单校验；LLM 缺失/无 LLM 时规则词典兜底）：
# 只做新闻「是什么类型」的轻量归类，不参与方向/地域/强度判断，也不影响选槽。
HOT_CATEGORIES = ("模型", "算法", "芯片", "算力", "政策", "营收", "融资", "产能", "价格", "合作", "人事", "终端")

_CATEGORY_KEYWORDS: Dict[str, List[str]] = {
    "模型": ["大模型", "模型", "gpt", "llm", "开源模型", "多模态", "推理模型", "智能体", "agent",
             "deepseek", "qwen", "kimi", "claude", "gemini", "llama", "文心", "通义", "豆包", "混元", "sora"],
    "算法": ["算法", "架构", "推理速度", "训练方法", "论文", "评测", "基准", "benchmark", "蒸馏", "微调",
             "强化学习", "神经网络", "transformer", "开源框架", "技术路线", "预训练"],
    "芯片": ["芯片", "半导体", "晶圆", "光刻", "封装", "制程", "gpu", "cpu", "asic", "fpga", "hbm",
             "存储", "dram", "nand", "闪存", "处理器", "soc", "硅片", "光刻胶", "流片", "英伟达", "amd",
             "台积电", "中芯", "海力士", "美光", "三星", "asml", "阿斯麦", "英特尔", "高通", "博通", "华为"],
    "算力": ["算力", "数据中心", "智算", "服务器", "集群", "云计算", "公有云", "光模块", "交换机", "网络",
             "液冷", "供电", "电力", "机柜", "超算"],
    "政策": ["政策", "监管", "法案", "法规", "新规", "管制", "制裁", "关税", "补贴", "配额", "审查",
             "调查", "反垄断", "约谈", "处罚", "禁令", "实体清单", "出口限制", "标准", "征求意见", "试点",
             "国务院", "工信部", "发改委", "财政部", "商务部", "证监会", "白宫", "国会", "欧盟", "反倾销"],
    "营收": ["财报", "营收", "净利", "利润", "毛利", "业绩", "收入", "预增", "预亏", "亏损", "超预期",
             "不及预期", "指引", "季报", "年报", "毛利率"],
    "融资": ["融资", "募资", "ipo", "上市", "估值", "投资", "收购", "并购", "重组", "入股", "分拆",
             "领投", "参投"],
    "产能": ["产能", "扩产", "增产", "投产", "量产", "试产", "减产", "停产", "限产", "复产", "工厂",
             "产线", "供应链", "库存", "出货", "交付", "良率", "排产", "开工率", "稼动率", "交期"],
    "价格": ["涨价", "提价", "降价", "调价", "报价", "售价", "价格", "合约价", "现货价", "缺货",
             "断供", "砍单", "加单", "价格战"],
    "合作": ["合作", "签约", "订单", "中标", "采购", "供货", "协议", "合同", "生态", "客户", "定点", "招标"],
    "人事": ["人事", "辞职", "离职", "裁员", "任命", "换帅", "高管", "组织调整", "加盟", "挖角"],
    "终端": ["机器人", "手机", "pc", "汽车", "智能眼镜", "可穿戴", "硬件", "终端", "具身智能", "自动驾驶",
             "消费电子", "ai硬件", "ai手机"],
}


def _normalize_categories(raw) -> List[str]:
    """分类标签白名单校验：只收固定标签、去重保序、最多 3 个；非法/缺失 → 空列表。"""
    if isinstance(raw, str):
        raw = [raw]
    if not isinstance(raw, list):
        return []
    out: List[str] = []
    for v in raw:
        if not isinstance(v, str):
            continue
        c = v.strip()
        if c in HOT_CATEGORIES and c not in out:
            out.append(c)
        if len(out) >= 3:
            break
    return out


def _classify_categories(title: str, content: str = "") -> List[str]:
    """规则词典兜底分类：标题权重 2、摘要权重 1，取分高前 2 个标签；无命中 → 空列表。"""
    t = _squash(title)
    b = _squash(content)[:200]
    scores: Dict[str, int] = {}
    for cat in HOT_CATEGORIES:
        s = 0
        for kw in _CATEGORY_KEYWORDS.get(cat, []):
            if _has_term(t, kw):
                s += 2
            if _has_term(b, kw):
                s += 1
        if s > 0:
            scores[cat] = s
    if not scores:
        return []
    ranked = sorted(scores.items(), key=lambda kv: (-kv[1], HOT_CATEGORIES.index(kv[0])))
    return [c for c, _ in ranked[:2]]


# ===================== 综合评分（2026-12-24：五因子数学公式） =====================
# rank = 符合度 R(≤30) + 影响度 I(≤30) + 实时性 T(≤15) + 权威度 A(≤15) − 二手/噪音扣分 H(≤10)
# 仅用于同槽候选排序（不设门槛：灰区出口 / 空槽诚实缺席规则不变）。
# 语义判断（source 权威层级、一手/评论/传闻/标题党、旧闻重炒）一律由 LLM 分类输出枚举，
# 下面只是枚举→权重映射与纯数学加权，不做关键词表匹配（符合 2026-12 去词典化方针）。
# - 符合度 R：LLM 置信度权重 × (0.6 基础 + 0.1×逐字关键要素数[≤3] + 0.1 核心类目录命中)
# - 影响度 I：5×情绪强度(1~5)[≤25] + 2×(独特源数−1)[≤6] + 2 硬事件类别（政策/价格/产能/营收/融资）→ 封顶 30
#   （2026-12-30 修复：原 6×强度在 strength=5 时直接顶满 30，多源共现/硬类别加分完全失效）
# - 实时性 T：15×exp(−age_h/12)；时间未验证（拿不到发布时间/异常）封顶半档 7.5、但仍随时间衰减；
#   LLM 判旧闻重炒（recycled）再 ×0.6
#   （2026-12-30 修复：原未验证恒 7.5，3 天前旧闻反超 24h 内真新闻 ≈2.0，与「实时性」因子相悖）
# - 权威度 A：15×权威权重（official 1.0 / finance_media 0.85 / ai_tech_media 0.7 / portal 0.5 / unknown 0.3）
# - 二手扣分 H：commentary/rumor 扣 6，clickbait 扣 4，primary 不扣
_CONF_WEIGHT = {"high": 1.0, "medium": 0.75, "low": 0.45}
_AUTHORITY_WEIGHT = {
    "official": 1.0, "finance_media": 0.85, "ai_tech_media": 0.7,
    "portal": 0.5, "unknown": 0.3,
}
_AUTHORITY_DEFAULT = "unknown"
_CONTENT_TYPE_PENALTY = {"primary": 0.0, "commentary": 6.0, "rumor": 6.0, "clickbait": 4.0}
_CONTENT_TYPE_DEFAULT = "primary"
_RECYCLED_FACTOR = 0.6
_CORE_CATEGORIES = {"芯片", "算力", "模型", "算法", "政策", "价格", "产能", "营收", "融资"}
_HARD_CATEGORIES = {"政策", "价格", "产能", "营收", "融资"}
_RECENCY_TAU_H = 12.0
_UNVERIFIED_RECENCY = 7.5


def _rank_candidate(strength, terms_n: int, categories, sources, latest: datetime, now: datetime,
                    time_verified: bool = True, conf: str = "",
                    authority: str = _AUTHORITY_DEFAULT, content_type: str = _CONTENT_TYPE_DEFAULT,
                    recycled: bool = False):
    """热门候选综合排序分（0~100）+ 分项 + 可读说明。返回 (rank, parts, why)。"""
    cw = _CONF_WEIGHT.get(str(conf or "").lower(), 0.75)
    cats = list(categories or [])
    core = any(c in _CORE_CATEGORIES for c in cats)
    r = 30.0 * cw * min(1.0, 0.6 + 0.1 * min(3, max(0, int(terms_n))) + (0.1 if core else 0.0))
    raw_sources = {s.split("财经")[0].strip() or s for s in (sources or [])}
    hard = any(c in _HARD_CATEGORIES for c in cats)
    i = min(30.0, 5.0 * max(1, min(5, int(strength)))
            + min(6.0, 2.0 * max(0, len(raw_sources) - 1)) + (2.0 if hard else 0.0))
    age_h = max(0.0, (now - latest).total_seconds() / 3600.0)
    decay = 15.0 * math.exp(-age_h / _RECENCY_TAU_H)
    t = decay if time_verified else min(_UNVERIFIED_RECENCY, decay)
    if recycled:
        t *= _RECYCLED_FACTOR  # LLM 判旧闻重炒/盘点回顾：压时间旧闻再降一档
    auth = str(authority or _AUTHORITY_DEFAULT).lower()
    auth_w = _AUTHORITY_WEIGHT.get(auth, _AUTHORITY_WEIGHT[_AUTHORITY_DEFAULT])
    a = 15.0 * auth_w
    ctype = str(content_type or _CONTENT_TYPE_DEFAULT).lower()
    h = _CONTENT_TYPE_PENALTY.get(ctype, 0.0)
    rank = max(0.0, min(100.0, r + i + t + a - h))
    parts = {
        "relevance": round(r, 1), "impact": round(i, 1), "recency": round(t, 1),
        "authority": round(a, 1), "penalty": h,
        "authority_tier": auth if auth in _AUTHORITY_WEIGHT else _AUTHORITY_DEFAULT,
        "content_type": ctype if ctype in _CONTENT_TYPE_PENALTY else _CONTENT_TYPE_DEFAULT,
        "recycled": bool(recycled), "time_verified": bool(time_verified),
        "age_h": round(age_h, 1),
    }
    why = f"符合 {r:.1f} · 影响 {i:.1f} · 时效 {t:.1f} · 权威 {a:.1f}({parts['authority_tier']})"
    if h > 0:
        why += f" · 二手 -{h:.0f}({parts['content_type']})"
    return round(rank, 1), parts, why


# ===================== LLM 分类（语义判断，规则词典只兜底） =====================
# 两阶段（2026-12-24 压耗时）：
# 1) 粗筛：候选多时先把 百条级 聚类按 60 条/批 交 LLM 只回 {"ids":[...]}（极短输出），
#    挑出与 AI/芯片/算力产业链相关的 id；调用失败/超时/输出非法 → 保留整批（宁多勿漏不丢新闻）
# 2) 细分类：只对入选候选按 10 条/批 做完整分类（实测 20 条/批输出 ~3100 tokens 撞
#    max_tokens=3200 导致整批失败；10 条/批 ~1600 tokens 稳定成功）

_LLM_BATCH_SIZE = 10
_LLM_MAX_WORKERS = 10       # 细分类并发：实测入选约 80 条→9 批一波跑完（不拖第二波）
_LLM_JSON_RETRIES = 1        # JSON 解析失败最多重试 1 次（内部 API 重试另计）
_LLM_TOTAL_TIMEOUT = 40.0    # 细分类全部批次总等待上限（秒）：三次取样 ×3 调用量，放宽到 40s；超时批次回落规则词典
_LLM_MAX_TOKENS = 3000       # 10 条/批实测 ~1600 tokens，留充足余量防截断
_LLM_SAMPLE_COUNT = 3        # 细分类独立采样次数（2026-12-30：单次 top1 不可靠，三次取样投票取排序靠前）
_LLM_SAMPLE_TEMPERATURE = 0.5  # 三次独立取样必须非零温度（原 0.0 确定性输出，重复采样毫无意义）
_FILTER_BATCH_SIZE = 60
_FILTER_MAX_WORKERS = 4
_FILTER_TOTAL_TIMEOUT = 8.0  # 粗筛总等待上限（秒）：超时批保留全部候选
_FILTER_MAX_TOKENS = 400     # 只回 id 列表，极短输出
_FILTER_MIN_CLUSTERS = 40    # 候选少于此数不走粗筛，直接完整分类


def _verbatim_terms(terms, text: str) -> List[str]:
    """保留逐字出现在给定文本中的 LLM 关键要素词（程序逐字核验，虚构/改写的丢弃）。"""
    out: List[str] = []
    hay = _squash(text)
    for t in terms or []:
        if not isinstance(t, str):
            continue
        w = _SPACE_RE.sub(" ", t).strip()
        if not w or len(w) > 20:
            continue
        if _squash(w) in hay and w not in out:
            out.append(w)
        if len(out) >= 3:
            break
    return out


def _parse_classify_items(data, valid_ids) -> Dict[int, Dict]:
    """解析单次 LLM 分类输出（items 数组）→ {id: 分类结果}；非法条目丢弃。

    confidence 缺失/非法回落 medium（不凭空制造灰区，也不冒充高置信）；
    categories 按固定标签白名单校验（缺失/非法 → 空列表，调用方回落规则词典兜底）；
    event 为 LLM 给出的事件归并名（缺失/非法 → 空串）；
    authority / content_type 为排序用语义枚举（白名单校验，缺失/非法 → unknown / primary）；
    recycled 为是否旧闻重炒（仅收 bool，缺失/非法 → False）。
    """
    if not isinstance(data, dict) or not isinstance(data.get("items"), list):
        return {}
    out: Dict[int, Dict] = {}
    for it in data["items"]:
        if not isinstance(it, dict):
            continue
        raw_id = it.get("id")
        if isinstance(raw_id, (bool, dict, list)):
            continue
        if isinstance(raw_id, float) and not raw_id.is_integer():
            continue
        try:
            idx = int(raw_id)
        except (TypeError, ValueError):
            continue
        if idx not in valid_ids:
            continue  # 跨批串号/本批不存在的 id 丢弃
        is_ai = it.get("is_ai")
        if not isinstance(is_ai, bool):
            continue
        region = it.get("region")
        region = region.strip().lower() if isinstance(region, str) else ""
        if region not in ("domestic", "international"):
            continue
        sent = it.get("sentiment")
        sent = sent.strip().lower() if isinstance(sent, str) else ""
        if sent not in ("bullish", "bearish", "neutral"):
            continue
        raw_s = it.get("strength", 3)
        if isinstance(raw_s, bool):
            raw_s = 3
        try:
            sf = float(raw_s)
            if not math.isfinite(sf):
                sf = 3.0
        except (TypeError, ValueError):
            sf = 3.0
        strength = max(1, min(5, int(round(sf))))
        terms = it.get("terms")
        terms = terms if isinstance(terms, list) else []
        reason = it.get("reason")
        reason = reason.strip()[:100] if isinstance(reason, str) else ""
        conf = it.get("confidence")
        conf = conf.strip().lower() if isinstance(conf, str) else ""
        if conf not in ("high", "medium", "low"):
            conf = "medium"
        cats = _normalize_categories(it.get("categories"))
        ev = it.get("event")
        ev = _SPACE_RE.sub(" ", ev).strip()[:40] if isinstance(ev, str) else ""
        auth = it.get("authority")
        auth = auth.strip().lower() if isinstance(auth, str) else ""
        if auth not in _AUTHORITY_WEIGHT:
            auth = _AUTHORITY_DEFAULT
        ctype = it.get("content_type")
        ctype = ctype.strip().lower() if isinstance(ctype, str) else ""
        if ctype not in _CONTENT_TYPE_PENALTY:
            ctype = _CONTENT_TYPE_DEFAULT
        raw_recycled = it.get("recycled")
        recycled = raw_recycled if isinstance(raw_recycled, bool) else False
        out[idx] = {"is_ai": is_ai, "region": region, "sentiment": sent,
                    "strength": strength, "terms": terms, "reason": reason,
                    "confidence": conf, "categories": cats, "event": ev,
                    "authority": auth, "content_type": ctype, "recycled": recycled}
    return out


# ===== 多次取样投票聚合（2026-12-30） =====

_CONF_RANK = {"low": 0, "medium": 1, "high": 2}


def _vote_majority(values, tie_default=None, tie_pick=None):
    """多数票聚合（多次取样投票用）。values: 每次采样对同一字段的取值列表。

    唯一最高票 → 该值；平票（含全异）→ tie_pick(并列值列表) 或 tie_default。
    返回 (值, 多数票数, 有效票数)。幂等：全部一致（含单票）→ 原值。
    """
    vals = list(values or [])
    total = len(vals)
    if not total:
        return tie_default, 0, 0
    counts: Dict = {}
    for v in vals:
        counts[v] = counts.get(v, 0) + 1
    top = max(counts.values())
    winners = [k for k, c in counts.items() if c == top]
    if len(winners) == 1:
        return winners[0], top, total
    if tie_pick is not None:
        return tie_pick(winners), top, total
    return tie_default, top, total


def _vote_union(per_vote_lists, limit: int) -> List[str]:
    """多次取样的列表字段聚合：字符串按出现票数降序（同票按首次出现顺序）取前 limit 个。"""
    counts: Dict[str, int] = {}
    order: List[str] = []
    for lst in per_vote_lists:
        for t in (lst or []):
            if not isinstance(t, str):
                continue
            if t not in counts:
                counts[t] = 0
                order.append(t)
            counts[t] += 1
    return sorted(order, key=lambda t: -counts[t])[:limit]


def _aggregate_classify_samples(maps: List[Dict[int, Dict]]) -> Dict[int, Dict]:
    """多次独立采样的分类结果 → 逐条逐字段投票聚合（2026-12-30）。

    幂等：所有样本一致（或仅 1 票）时输出与原字段完全相同。
    聚合规则：is_ai/region/sentiment/confidence/recycled/event 多数票；strength 中位数；
    terms/categories 按出现票数降序取前 N；reason 多数票（无则取首个非空）。
    平票取保守侧：sentiment→neutral（进灰区）、confidence→已出现里的低档、
    authority→低权重档、content_type→高扣分档、recycled→True、is_ai→True（不静默丢）、
    region→international（与 prompt 口径一致）、event→空串（归并不稳定，不参与同事件去重）。
    每条附加 votes_agree/votes_total（sentiment 多数票一致度），供 heat_why 透明度展示。
    """
    order: List[int] = []
    seen = set()
    for m in maps:
        for idx in m:
            if idx not in seen:
                seen.add(idx)
                order.append(idx)
    out: Dict[int, Dict] = {}
    for idx in order:
        votes = [m[idx] for m in maps if idx in m]
        if len(votes) == 1:
            rec = dict(votes[0])
            rec["votes_agree"], rec["votes_total"] = 1, 1
            out[idx] = rec
            continue
        is_ai, _, _ = _vote_majority([bool(v.get("is_ai")) for v in votes], tie_default=True)
        region, _, _ = _vote_majority([v.get("region") for v in votes],
                                      tie_default="international")
        sent, s_top, s_total = _vote_majority([v.get("sentiment") for v in votes],
                                              tie_default="neutral")
        conf, _, _ = _vote_majority(
            [v.get("confidence") for v in votes],
            tie_pick=lambda ws: min(ws, key=lambda x: _CONF_RANK.get(x, 1)))
        auth, _, _ = _vote_majority(
            [v.get("authority") for v in votes],
            tie_pick=lambda ws: min(ws, key=lambda x: _AUTHORITY_WEIGHT.get(x, 0.3)))
        ctype, _, _ = _vote_majority(
            [v.get("content_type") for v in votes],
            tie_pick=lambda ws: max(ws, key=lambda x: _CONTENT_TYPE_PENALTY.get(x, 0.0)))
        recycled, _, _ = _vote_majority([bool(v.get("recycled")) for v in votes],
                                        tie_default=True)
        ev, _, _ = _vote_majority([v.get("event") or "" for v in votes], tie_default="")
        sv = sorted(max(1, min(5, int(v.get("strength") or 3))) for v in votes)
        mid = sv[len(sv) // 2] if len(sv) % 2 else int(round(
            (sv[len(sv) // 2 - 1] + sv[len(sv) // 2]) / 2.0))
        reason, _, _ = _vote_majority([v.get("reason") or "" for v in votes], tie_default="")
        if not reason:
            reason = next((v.get("reason") for v in votes if v.get("reason")), "")
        out[idx] = {
            "is_ai": is_ai, "region": region, "sentiment": sent, "strength": mid,
            "terms": _vote_union([v.get("terms") for v in votes], 3),
            "reason": reason, "confidence": conf,
            "categories": _vote_union([v.get("categories") for v in votes], 3),
            "event": ev, "authority": auth, "content_type": ctype, "recycled": recycled,
            "votes_agree": s_top, "votes_total": s_total,
        }
    return out


def _llm_classify_batch(llm, batch: List[Dict]) -> Dict[int, Dict]:
    """LLM 批量分类候选聚类：每批独立采样 _LLM_SAMPLE_COUNT 次 + 逐字段投票聚合（2026-12-30）。

    返回 {id: {is_ai, region, sentiment, strength, terms, reason, confidence, categories, event,
    authority, content_type, recycled, votes_agree, votes_total}}；
    单次采样失败只是少一票（不足 3 票仍按可用票聚合）；全部失败返回空 dict
    （调用方逐条回落规则词典，不静默丢新闻）。单次采样语义/白名单见 _parse_classify_items，
    聚合与平票保守侧规则见 _aggregate_classify_samples。
    """
    if not llm or not batch:
        return {}
    try:
        from financial_rag.llm.hook import llm_json
        from financial_rag.prompts import HOT_NEWS_CLASSIFY_SYSTEM, HOT_NEWS_CLASSIFY_USER
    except Exception as e:
        logger.warning(f"[hot-news] LLM 分类依赖导入失败，回落规则词典: {e}")
        return {}
    valid_ids = {b.get("id") for b in batch if isinstance(b, dict)}
    user_msg = HOT_NEWS_CLASSIFY_USER.format(items=json.dumps(batch, ensure_ascii=False))
    maps: List[Dict[int, Dict]] = []
    for i in range(_LLM_SAMPLE_COUNT):
        try:
            data = llm_json(
                user_msg, llm=llm, system=HOT_NEWS_CLASSIFY_SYSTEM,
                temperature=_LLM_SAMPLE_TEMPERATURE, max_tokens=_LLM_MAX_TOKENS,
                use_cache=False, max_json_retries=_LLM_JSON_RETRIES,
            )
        except Exception as e:
            logger.warning(f"[hot-news] LLM 分类采样 {i + 1}/{_LLM_SAMPLE_COUNT} 调用失败（跳过该票）: {e}")
            continue
        if not isinstance(data, dict) or not isinstance(data.get("items"), list):
            logger.warning(f"[hot-news] LLM 分类采样 {i + 1}/{_LLM_SAMPLE_COUNT} 输出非法（缺少 items 数组），跳过该票")
            continue
        parsed = _parse_classify_items(data, valid_ids)
        if parsed:
            maps.append(parsed)
    if not maps:
        logger.warning("[hot-news] LLM 分类全部采样失败，回落规则词典")
        return {}
    return _aggregate_classify_samples(maps)


def _llm_filter_ids(llm, batch: List[Dict]):
    """LLM 一阶段粗筛：返回与 AI/芯片/算力产业链相关的候选 id 集合（极短输出，只回 ids）。

    调用失败 / 输出非法 / 缺 ids 数组返回 None → 调用方保留该批全部 id（宁多勿漏，不静默丢新闻）。
    """
    if not llm or not batch:
        return None
    try:
        from financial_rag.llm.hook import llm_json
        from financial_rag.prompts import HOT_NEWS_FILTER_SYSTEM, HOT_NEWS_FILTER_USER
        data = llm_json(
            HOT_NEWS_FILTER_USER.format(items=json.dumps(batch, ensure_ascii=False)),
            llm=llm,
            system=HOT_NEWS_FILTER_SYSTEM,
            temperature=0.0, max_tokens=_FILTER_MAX_TOKENS, use_cache=False,
            max_json_retries=0,
        )
    except Exception as e:
        logger.warning(f"[hot-news] LLM 粗筛调用失败，保留该批全部候选: {e}")
        return None
    if not isinstance(data, dict) or not isinstance(data.get("ids"), list):
        logger.warning("[hot-news] LLM 粗筛输出非法（缺少 ids 数组），保留该批全部候选")
        return None
    valid_ids = {b.get("id") for b in batch if isinstance(b, dict)}
    out = set()
    for raw_id in data["ids"]:
        if isinstance(raw_id, (bool, dict, list)):
            continue
        if isinstance(raw_id, float) and not raw_id.is_integer():
            continue
        try:
            idx = int(raw_id)
        except (TypeError, ValueError):
            continue
        if idx in valid_ids:
            out.add(idx)
    return out


# ===================== 采集 =====================

_WEB_SEARCH_MAX_ITEMS = 16  # 联网搜索候选上限（够覆盖 4 槽 + 灰区，控制分类/抓页成本）
_WEB_SEARCH_TOTAL_TIMEOUT = 10.0  # 4 条 query 并发搜索总等待上限（秒）
_PAGE_FETCH_TIMEOUT = 4.0         # 单原文页 meta 抓取超时（秒），失败不影响候选
_WEB_PAGE_MAX_WORKERS = 8
_LIVE_TOTAL_TIMEOUT = 8.0         # 主池多源并发采样总等待上限（秒）
_COLLECT_TOTAL_TIMEOUT = 12.0     # 主池 + 联网补充两路并发采集总等待上限（秒）
_WEB_SEARCH_QUERIES = (
    "{date} site:cls.cn 芯片 半导体 算力 订单 政策",
    "{date} site:wallstreetcn.com 芯片 半导体 AI 算力",
    "{date} site:stcn.com 半导体 芯片 算力 大模型",
    "{date} site:21jingji.com AI 芯片 半导体 算力 大模型",
)
# 社交/视频/示例站与首页聚合：不是产业新闻原文页，丢弃
_WEB_BLOCKED_HOSTS = (
    "weibo.com", "weibo.cn", "bilibili.com", "haokan.baidu.com", "douyin.com",
    "xiaohongshu.com", "example.com", "example.org", "zhihu.com",
)
# 自媒体/UGC/聚合域名（2026-12-24 加入）：泛 query 联网搜索几乎全是这些号的文章，丢弃
# (host, path 前缀)；path=="/" 表示整站属 UGC/聚合
_UGC_HOST_PATHS = (
    ("sohu.com", "/a/"),             # 搜狐号自媒体
    ("163.com", "/dy/"),             # 网易号
    ("baijiahao.baidu.com", "/"),    # 百家号
    ("mbd.baidu.com", "/"),          # 百度移动聚合页
    ("caifuhao.eastmoney.com", "/"), # 东财财富号
    ("user.guancha.cn", "/"),        # 观察者网风闻 UGC
    ("toutiao.com", "/"),            # 今日头条自媒体
    ("kuaishou.com", "/"),
    ("xueqiu.com", "/"),             # 雪球用户贴
)
# 聚合/滚动/早报类页面标题：不是单一事件，丢弃
_AGG_TITLE_RE = re.compile(
    r"热点小时报|小时报|日报|早报|晚报|周报|汇总|一览|速递|播报|滚动|实时更新"
)
# 长串 0 的畸形链接（搜索结果里出现的伪造/占位 URL）
_ZERO_RUN_RE = re.compile(r"0{8,}")
_META_TAG_RE = re.compile(r"<meta\b[^>]*>", re.I)
_ATTR_RE = re.compile(r"([a-zA-Z:_-]+)\s*=\s*(?:\"([^\"]*)\"|'([^']*)'|([^\s>]+))")
_DESC_KEYS = ("description", "og:description", "twitter:description")
_TIME_KEYS = ("article:published_time", "og:release_date", "publishdate", "pubdate", "publish_time")
_PAGE_HEADERS = {"User-Agent": "Mozilla/5.0 (compatible; FinRAG/1.0)"}


def _canonical_url(url: str) -> str:
    """规范化链接用于去重：小写 host、去 fragment、去 utm_/spm 跟踪参数、去尾斜杠"""
    try:
        p = urlsplit(url.strip())
    except ValueError:
        return url.strip()
    host = (p.hostname or "").lower()
    query = [(k, v) for k, v in parse_qsl(p.query, keep_blank_values=True)
             if not k.lower().startswith(("utm_", "spm"))]
    path = p.path.rstrip("/") or "/"
    return urlunsplit((p.scheme.lower(), host, path, urlencode(query), ""))


def _clean_title(title: str, site: str) -> str:
    """剥离搜索标题末尾的站点名后缀（“标题 _ 东方财富网”“标题-虎嗅网”），已带 site 时直接用"""
    if site:
        stripped = re.sub(rf"\s*[_\-|—]\s*{re.escape(site)}\s*$", "", title).strip()
        if len(stripped) >= 6 and stripped != title:
            return stripped
    return title


def _is_ugc_url(url: str) -> bool:
    """自媒体/UGC/聚合页链接（按域名+路径判定，不查 _WEB_BLOCKED_HOSTS）"""
    try:
        p = urlsplit(str(url or "").strip())
    except ValueError:
        return False
    host = (p.hostname or "").lower()
    if not host:
        return False
    path = p.path or "/"
    for h, prefix in _UGC_HOST_PATHS:
        if host == h or host.endswith("." + h):
            if prefix == "/" or path.startswith(prefix):
                return True
    return False


def _web_result_usable(url: str, title: str) -> bool:
    """搜索命中是否可用作候选：真实 http(s) 原文页、非黑名单站点、非UGC、非首页、非聚合标题"""
    if not title or len(title) < 6:
        return False
    if not url.startswith(("http://", "https://")) or _ZERO_RUN_RE.search(url):
        return False
    try:
        p = urlsplit(url)
    except ValueError:
        return False
    host = (p.hostname or "").lower()
    if not host or host in _WEB_BLOCKED_HOSTS or any(host.endswith("." + h) for h in _WEB_BLOCKED_HOSTS):
        return False
    if p.path in ("", "/"):
        return False  # 站点首页/栏目页不是单一新闻
    if _is_ugc_url(url):
        return False
    if _AGG_TITLE_RE.search(title):
        return False
    return True


def _parse_meta_tags(html_text: str):
    """从 HTML 提取 meta description 与发布时间（兼容 name/property 与属性顺序任意）"""
    desc, pub = "", ""
    for tag in _META_TAG_RE.findall(html_text):
        attrs: Dict[str, str] = {}
        for m in _ATTR_RE.finditer(tag):
            v = m.group(2) if m.group(2) is not None else (
                m.group(3) if m.group(3) is not None else m.group(4))
            attrs[m.group(1).lower()] = html.unescape(v or "")
        key = (attrs.get("name") or attrs.get("property") or attrs.get("itemprop") or "").lower()
        content = (attrs.get("content") or "").strip()
        if not content:
            continue
        if not desc and key in _DESC_KEYS:
            desc = content
        elif not pub and key in _TIME_KEYS:
            pub = content
        if desc and pub:
            break
    return desc, pub


def _fetch_web_page(url: str):
    """抓原文页 meta description 与发布时间；网络异常/反爬（403 等）返回空串，不抛异常"""
    try:
        r = httpx.get(url, headers=_PAGE_HEADERS, timeout=_PAGE_FETCH_TIMEOUT,
                      follow_redirects=True)
        if r.status_code != 200:
            return "", ""
        return _parse_meta_tags(r.text[:200_000])
    except Exception:
        return "", ""


def _collect_web(llm) -> List[Dict]:
    """联网搜索采集（可选能力）：模型客户端提供 web_search 时才生效（DeepSeek 无此能力直接返回 []）。

    流程：4 条定向 query 并发 llm.web_search（每条 query 结果带真实 url/title/site_name）→
    黑名单/聚合页/首页/畸形链接/重复链接过滤 → 并发抓原文页 meta description 与发布时间。
    返回与 RSS 采集同构的原始项（title/content/source/publish_time/url）；
    无 LLM / 无 web_search 能力 / 全部搜索失败 / 无有效条目返回 []（本路仅作补充源）。
    """
    if not llm or not callable(getattr(llm, "web_search", None)):
        return []
    now = datetime.now()
    date_label = f"{now.year}年{now.month}月{now.day}日"
    queries = [q.format(date=date_label) for q in _WEB_SEARCH_QUERIES]
    results: List[Dict] = []
    ex = ThreadPoolExecutor(max_workers=len(queries))
    try:
        futs = [ex.submit(llm.web_search, q) for q in queries]
        done, not_done = wait(futs, timeout=_WEB_SEARCH_TOTAL_TIMEOUT)
        if not_done:
            logger.warning(f"[hot-news] 联网搜索 {len(not_done)}/{len(futs)} 条 query 超时"
                           f"（>{_WEB_SEARCH_TOTAL_TIMEOUT:.0f}s），丢弃超时结果")
        for fut in done:
            try:
                results.extend(fut.result() or [])
            except Exception as e:
                logger.warning(f"[hot-news] 联网搜索 query 失败: {e}")
    finally:
        ex.shutdown(wait=False, cancel_futures=True)
    if not results:
        logger.warning("[hot-news] 联网搜索无结果，跳过联网补充")
        return []
    candidates: List[tuple] = []
    seen_urls, seen_titles = set(), set()
    for r in results:
        if not isinstance(r, dict):
            continue
        title = _SPACE_RE.sub(" ", html.unescape(str(r.get("title") or ""))).strip()
        url = str(r.get("url") or "").strip()
        site = _SPACE_RE.sub(" ", str(r.get("site_name") or "")).strip() or "联网搜索"
        title = _clean_title(title, site if site != "联网搜索" else "")
        if not _web_result_usable(url, title):
            continue
        cu = _canonical_url(url)
        nt = _norm(title)
        if cu in seen_urls or nt in seen_titles:
            continue
        seen_urls.add(cu)
        seen_titles.add(nt)
        candidates.append((title, url, site))
        if len(candidates) >= _WEB_SEARCH_MAX_ITEMS:
            break
    if not candidates:
        logger.warning("[hot-news] 联网搜索结果全部被过滤，跳过联网补充")
        return []

    now_ts = now.timestamp()

    def _build(cand):
        title, url, site = cand
        desc, pub = _fetch_web_page(url)
        desc = _SPACE_RE.sub(" ", html.unescape(desc)).strip()
        dt = _parse_time(pub) if pub else None
        if dt is None or dt.timestamp() > now_ts + 6 * 3600:
            # 拿不到发布时间 / 时间异常：用抓取时刻占位但标未验证（不冒充刚发布）
            pub_str = now.strftime("%Y-%m-%d %H:%M:%S")
            verified = False
        elif (now_ts - dt.timestamp()) > 36 * 3600:
            # 旧文（>36h）：保留真实发布时间，不再压成 now 冒充新文（排序固定半档时效，旧文自然落选）
            pub_str = dt.strftime("%Y-%m-%d %H:%M:%S")
            verified = False
        else:
            pub_str = dt.strftime("%Y-%m-%d %H:%M:%S")
            verified = True
        return {
            "title": title,
            "content": (desc if len(desc) >= 20 else title)[:500],
            "source": site,
            "publish_time": pub_str,
            "url": url,
            "time_verified": verified,
        }

    with ThreadPoolExecutor(max_workers=min(_WEB_PAGE_MAX_WORKERS, len(candidates))) as ex2:
        out = list(ex2.map(_build, candidates))
    logger.info(f"[hot-news] 联网搜索: {len(out)}/{len(results)} 条候选")
    return out


def _collect_live() -> List[Dict]:
    """直连快讯主池并发采集：权威快讯（新浪7x24 / 金十 / 财联社 / 华尔街见闻）+ AI 垂媒 RSS + 东财时间序

    总等待上限 _LIVE_TOTAL_TIMEOUT 秒：慢源超时丢弃，不再被单个 TLS 卡死源拖到 10s+；
    未完成线程交给 executor 自行结束（shutdown(wait=False)），不阻塞请求。
    """
    from financial_rag.pick_news.rss_fetcher import (
        AI_FEEDS,
        NEWSNOW_SOURCES,
        fetch_ai_feed,
        fetch_eastmoney_search,
        fetch_jin10_flash,
        fetch_newsnow,
        fetch_sina_finance,
        fetch_sina_zhibo,
    )
    tasks = [(name, (lambda n=name, u=url: fetch_ai_feed(n, u, 30))) for name, url in AI_FEEDS]
    tasks.append(("新浪7x24", lambda: fetch_sina_zhibo(80)))
    tasks.append(("新浪财经", lambda: fetch_sina_finance(50)))
    tasks.append(("金十数据", lambda: fetch_jin10_flash(30)))
    for name, sid in NEWSNOW_SOURCES:
        tasks.append((name, (lambda n=name, s=sid: fetch_newsnow(n, s, 30))))
    for kw in ("AI 芯片", "半导体 大模型 算力"):
        tasks.append((f"东方财富搜索:{kw}", (lambda k=kw: fetch_eastmoney_search(k, 20, sort="time"))))
    out: List[Dict] = []
    ex = ThreadPoolExecutor(max_workers=min(12, len(tasks)))
    try:
        futs = [(name, ex.submit(fn)) for name, fn in tasks]
        done, not_done = wait([f for _, f in futs], timeout=_LIVE_TOTAL_TIMEOUT)
        for name, fut in futs:
            if fut not in done:
                logger.warning(f"[hot-news] 新闻源 {name} 超时（>{_LIVE_TOTAL_TIMEOUT:.0f}s），丢弃")
                continue
            try:
                out.extend(fut.result() or [])
            except Exception as e:
                logger.warning(f"[hot-news] 新闻源 {name} 抓取失败: {e}")
    finally:
        ex.shutdown(wait=False, cancel_futures=True)
    return out


def _collect_mock() -> List[Dict]:
    from financial_rag.datasources.mock_data import mock_search_news
    res = mock_search_news("", max_news=40)
    return list(res.get("items", []))


# ===================== 聚类 =====================

def _cluster(raw_items: List[Dict]) -> List[Dict]:
    """同事件聚类：同标题/相似标题合并，记录 sources 集合（多源共现=热度信号）"""
    clusters: List[Dict] = []
    for it in raw_items:
        title = _SPACE_RE.sub(" ", str(it.get("title") or "")).strip()
        if not title:
            continue
        content = _SPACE_RE.sub(" ", str(it.get("content") or "")).strip() or title
        src = str(it.get("source") or "未知").strip()
        dt = it["_dt"]
        tv = bool(it.get("time_verified", True))
        norm = _norm(title)
        big = _bigrams(norm)
        hit = None
        for c in clusters:
            if norm == c["norm"] or _sim_big(big, c["big"]) >= 0.55:
                hit = c
                break
        if hit is None:
            clusters.append({
                "norm": norm, "big": big, "title": title, "content": content,
                "sources": {src}, "latest": dt, "url": it.get("url") or "",
                "time_verified": tv,
            })
        else:
            hit["sources"].add(src)
            hit["time_verified"] = bool(hit.get("time_verified", True)) and tv
            if dt > hit["latest"]:
                hit["latest"] = dt
                if it.get("url"):
                    hit["url"] = it["url"]
            if len(content) > len(hit["content"]):
                hit["content"] = content
                hit["title"] = title
    return clusters


# ===================== 主入口 =====================

def fetch_hot_quad(refresh: bool = False, llm=None) -> Dict:
    """抓今日热门四条（AI/芯片方向，2×2：国内/国际 × 利好/利空）。带 10 分钟进程内缓存。

    llm：给定则判候选聚类的 AI 方向/地域/情绪与强度/关键要素；None 或调用失败时
    逐条回落规则词典兜底。
    """
    now_ts = time.time()
    cached_data = None
    with _CACHE_LOCK:
        if (not refresh and _CACHE["data"] and now_ts - _CACHE["ts"] < _CACHE_TTL
                and _CACHE.get("llm") == bool(llm)):
            cached_data = dict(_CACHE["data"])
    if cached_data is not None:
        cached_data["cached"] = True
        return cached_data

    from financial_rag.config import is_mock_enabled
    mock = is_mock_enabled()
    if mock:
        raw = _collect_mock()
    else:
        # 主池：直连快讯多源（新浪7x24 / 新浪滚动 / 东财时间序 / AI垂媒 RSS）；
        # 补充：LLM 联网搜索（site 限定权威站），只收 time_verified=True 的当天稿追加在主池后
        web: List[Dict] = []
        if llm:
            ex_collect = ThreadPoolExecutor(max_workers=2)
            try:
                f_live = ex_collect.submit(_collect_live)
                f_web = ex_collect.submit(_collect_web, llm)
                done, not_done = wait([f_live, f_web], timeout=_COLLECT_TOTAL_TIMEOUT)
                if f_live in done:
                    try:
                        raw = f_live.result() or []
                    except Exception as e:
                        logger.warning(f"[hot-news] 直连快讯主池采集失败: {e}")
                        raw = []
                else:
                    logger.warning(f"[hot-news] 直连快讯主池采集超时（>{_COLLECT_TOTAL_TIMEOUT:.0f}s），丢弃")
                    raw = []
                if f_web in done:
                    try:
                        web = f_web.result() or []
                    except Exception as e:
                        logger.warning(f"[hot-news] 联网搜索补充采集失败: {e}")
                        web = []
                else:
                    logger.warning(f"[hot-news] 联网搜索补充采集超时（>{_COLLECT_TOTAL_TIMEOUT:.0f}s），丢弃")
                    web = []
            finally:
                ex_collect.shutdown(wait=False, cancel_futures=True)
        else:
            raw = _collect_live()
        fresh_web = [w for w in web if w.get("time_verified")]
        raw = (raw + fresh_web) if raw else web

    now = datetime.now()
    today = now.date()

    parsed: List[Dict] = []
    for it in raw:
        dt = _parse_time(it.get("publish_time"))
        title = (it.get("title") or "").strip()
        if not title or dt is None or _is_ugc_url(it.get("url") or ""):
            continue
        parsed.append({**it, "_dt": dt})

    today_items = [x for x in parsed if x["_dt"].date() == today]
    if len(today_items) >= 12:
        pool, window = today_items, f"今日 {today.strftime('%m-%d')}"
    else:
        cut = now - timedelta(hours=24)
        pool, window = [x for x in parsed if x["_dt"] >= cut], "近 24 小时"

    clusters = _cluster(pool)
    # 市场表现类新闻（盘面播报/涨跌停/游资/资金流向，无产业事件）不进候选（2026-12-16）
    market_action_filtered = 0
    kept_clusters: List[Dict] = []
    for c in clusters:
        if _is_market_action_news(c["title"], c["content"]):
            market_action_filtered += 1
            logger.debug(f"[hot-news] 过滤市场表现类新闻: {c['title'][:40]}")
            continue
        kept_clusters.append(c)
    clusters = kept_clusters
    # LLM 语义分类（2026-12 用户拍板：哪些词算 AI/芯片、地域主体与情绪词改由 LLM 判断）：
    # 两阶段：候选多时先极短输出粗筛出 AI/芯片/算力产业链相关 id，再只对入选候选完整分类；
    # 粗筛明确剔除的候选不再进候选（不进规则兜底）；粗筛/细分类失败或超时的候选回落规则词典（不静默丢新闻）
    llm_map: Dict[int, Dict] = {}
    stage1_dropped: set = set()
    if llm and clusters:
        candidate_ids = list(range(len(clusters)))
        if len(clusters) > _FILTER_MIN_CLUSTERS:
            filter_batches = [
                [{"id": idx, "title": clusters[idx]["title"],
                  "summary": clusters[idx]["content"][:120]}
                 for idx in range(start, min(start + _FILTER_BATCH_SIZE, len(clusters)))]
                for start in range(0, len(clusters), _FILTER_BATCH_SIZE)
            ]
            f_ex = ThreadPoolExecutor(max_workers=min(_FILTER_MAX_WORKERS, len(filter_batches)))
            kept_ids: set = set()
            try:
                f_futs = [f_ex.submit(_llm_filter_ids, llm, payload) for payload in filter_batches]
                f_done, f_not_done = wait(f_futs, timeout=_FILTER_TOTAL_TIMEOUT)
                if f_not_done:
                    logger.warning(f"[hot-news] LLM 粗筛 {len(f_not_done)}/{len(f_futs)} 批超时"
                                   f"（>{_FILTER_TOTAL_TIMEOUT:.0f}s），超时批保留全部候选")
                for payload, fut in zip(filter_batches, f_futs):
                    if fut not in f_done:
                        kept_ids.update(p["id"] for p in payload)
                        continue
                    try:
                        ids = fut.result()
                    except Exception as e:
                        logger.warning(f"[hot-news] LLM 粗筛批次异常，保留该批候选: {e}")
                        ids = None
                    kept_ids.update((p["id"] for p in payload) if ids is None else ids)
            finally:
                f_ex.shutdown(wait=False, cancel_futures=True)
            stage1_dropped = {idx for idx in range(len(clusters)) if idx not in kept_ids}
            candidate_ids = [idx for idx in range(len(clusters)) if idx in kept_ids]
            logger.info(f"[hot-news] LLM 粗筛: {len(clusters)} → {len(candidate_ids)} 条候选")
        class_batches = [
            [{"id": idx, "title": clusters[idx]["title"],
              "summary": clusters[idx]["content"][:240],
              "sources": sorted(clusters[idx]["sources"])[:4]}
             for idx in candidate_ids[start:start + _LLM_BATCH_SIZE]]
            for start in range(0, len(candidate_ids), _LLM_BATCH_SIZE)
        ]
        if class_batches:
            ex = ThreadPoolExecutor(max_workers=min(_LLM_MAX_WORKERS, len(class_batches)))
            try:
                futs = [ex.submit(_llm_classify_batch, llm, payload) for payload in class_batches]
                done, not_done = wait(futs, timeout=_LLM_TOTAL_TIMEOUT)
                if not_done:
                    logger.warning(f"[hot-news] LLM 分类 {len(not_done)}/{len(futs)} 批超时"
                                   f"（>{_LLM_TOTAL_TIMEOUT:.0f}s），该批回落规则词典")
                for fut in done:
                    try:
                        llm_map.update(fut.result())
                    except Exception as e:
                        logger.warning(f"[hot-news] LLM 分类批次异常，该批回落规则词典: {e}")
            finally:
                ex.shutdown(wait=False, cancel_futures=True)

    buckets: Dict[tuple, List[Dict]] = {}
    gray: List[Dict] = []
    ai_events = 0
    for ci, c in enumerate(clusters):
        if ci in stage1_dropped:
            continue  # 粗筛明确判定与 AI/芯片/算力产业链无关（语义判断，不回落规则词典）
        cls = llm_map.get(ci)
        t_raw = _squash(c["title"])
        b_raw = _squash(c["content"][:160])
        t_sq = _strip_short_quotes(t_raw) or t_raw
        b_sq = _strip_short_quotes(b_raw) or b_raw
        if cls is not None:
            # LLM 语义判定：AI 方向 / 地域 / 情绪与强度 / 置信度 / 关键要素 / 事件归并名
            if not cls["is_ai"]:
                continue  # 非 AI / 芯片方向：对科创50 综合影响有限，不进候选
            ai_events += 1
            conf = cls.get("confidence") or "medium"
            event = cls.get("event") or ""
            matched = _verbatim_terms(cls.get("terms"), c["title"] + " " + c["content"])
            ai_all = matched[:3]
            cats = cls.get("categories") or _classify_categories(c["title"], c["content"])
            authority = cls.get("authority") or _AUTHORITY_DEFAULT
            content_type = cls.get("content_type") or _CONTENT_TYPE_DEFAULT
            recycled = bool(cls.get("recycled"))
            # 灰区合法出口（2026-12-23）：方向不可判（neutral）或低置信（low）不占 4 槽，
            # 进 gray 透出供审计；宁空槽不塞假判
            gray_why = "方向不可判（neutral）" if cls["sentiment"] == "neutral" else (
                "低置信（low）" if conf == "low" else "")
            if gray_why:
                gray.append({
                    "title": c["title"],
                    "source": " / ".join(sorted(c["sources"])),
                    "publish_time": c["latest"].strftime("%Y-%m-%d %H:%M"),
                    "url": c["url"],
                    "region": cls["region"],
                    "sentiment": cls["sentiment"],
                    "confidence": conf,
                    "terms": matched,
                    "categories": cats,
                    "reason": cls.get("reason") or "",
                    "gray_reason": gray_why,
                })
                continue
            region = cls["region"]
            sent = cls["sentiment"]
            strength = cls["strength"]
            classifier = "llm"
        else:
            # 规则词典兜底（原逻辑，零行为变化）
            ai_title = _ai_hits(t_sq)
            ai_body = [w for w in _ai_hits(b_sq) if w not in ai_title]
            if not ai_title and not ai_body:
                continue  # 非 AI / 芯片方向：对科创50 综合影响有限，不进候选
            ai_events += 1
            region = _classify_region(t_sq + " " + b_sq[:80])
            # 情绪只看标题 + 摘要第一句（快讯首句是核心，避免技术描述/后文被误判方向）
            b_first = _EASE_RE.sub("", b_sq.split("。")[0])
            sent, strength, matched = _classify_sentiment(t_sq, b_first)
            if not sent:
                continue
            ai_all = (ai_title + ai_body)[:3]
            classifier = "rule"
            conf = ""
            event = ""
            cats = _classify_categories(c["title"], c["content"])
            authority = _AUTHORITY_DEFAULT
            content_type = _CONTENT_TYPE_DEFAULT
            recycled = False
        raw_sources = {s.split("财经")[0].strip() or s for s in c["sources"]}
        heat, rank_parts, rank_why = _rank_candidate(
            strength, len(ai_all), cats, c["sources"], c["latest"], now,
            time_verified=c.get("time_verified", True), conf=conf,
            authority=authority, content_type=content_type, recycled=recycled,
        )
        why = [rank_why]
        if len(raw_sources) > 1:
            why.append(f"{len(raw_sources)} 源共现")
        if classifier == "llm":
            if cls.get("votes_total", 0) >= 2:
                why.append(f"{cls['votes_total']} 次取样 {cls['votes_agree']}/{cls['votes_total']} 一致")
            if matched:
                why.append("关键要素 " + "/".join(matched[:2]))
            if cls.get("reason"):
                why.append(cls["reason"])
        else:
            if matched:
                why.append("命中 " + "/".join(matched[:2]))
            if ai_all:
                why.append("AI/芯片 " + "/".join(ai_all[:2]))
        c.update({
            "region": region, "sentiment": sent, "heat": heat,
            "heat_why": " · ".join(why) or rank_why,
            "rank_parts": rank_parts,
            "classifier": classifier,
            "confidence": conf if classifier == "llm" else "",
            "categories": cats,
            "event": event,
            "sampling_votes": (f"{cls.get('votes_agree')}/{cls.get('votes_total')}"
                               if classifier == "llm" and cls.get("votes_total") else ""),
        })
        buckets.setdefault((region, sent), []).append(c)

    picked: List[Dict] = []
    picked_events: set = set()
    slots: List[Dict] = []
    for key, region, sent, label in _SLOT_META:
        cands = sorted(buckets.get((region, sent), []),
                       key=lambda c: (-c["heat"], -c["latest"].timestamp()))
        chosen = None
        for c in cands:
            # 同一事件（LLM 事件归并名相同）在热门四条里最多占 1 槽，不同媒体/角度的重复报道不占两槽
            ev_n = _norm(c.get("event") or "")
            if ev_n and ev_n in picked_events:
                continue
            if any(_sim_big(c["big"], p["big"]) >= 0.5 for p in picked):
                continue  # 与已选槽同事件：跳过，避免四条其实是同一件事
            chosen = c
            break
        if chosen:
            picked.append(chosen)
            ev_n = _norm(chosen.get("event") or "")
            if ev_n:
                picked_events.add(ev_n)
            slots.append({
                "key": key, "region": region, "sentiment": sent, "label": label, "reason": "",
                "item": {
                    "title": chosen["title"],
                    "content": chosen["content"],
                    "source": " / ".join(sorted(chosen["sources"])),
                    "publish_time": chosen["latest"].strftime("%Y-%m-%d %H:%M"),
                    "url": chosen["url"],
                    "region": region,
                    "sentiment": sent,
                    "heat": chosen["heat"],
                    "heat_why": chosen["heat_why"],
                    "rank_parts": chosen.get("rank_parts") or {},
                    "classifier": chosen.get("classifier", "rule"),
                    "confidence": chosen.get("confidence", ""),
                    "categories": chosen.get("categories") or [],
                    "sampling_votes": chosen.get("sampling_votes", ""),
                },
            })
        else:
            slots.append({
                "key": key, "region": region, "sentiment": sent, "label": label, "item": None,
                "reason": f"今天抓到的 AI/芯片新闻里暂无「{label.replace(' · ', '')}」达标样本，可点按钮重抓或直接粘贴新闻",
            })

    data = {
        "date": today.isoformat(),
        "window": window,
        "fetched_at": now.strftime("%Y-%m-%d %H:%M:%S"),
        "raw_count": len(parsed),
        "pool_size": len(clusters),
        "market_action_filtered": market_action_filtered,
        "ai_size": ai_events,
        "scored_size": sum(len(v) for v in buckets.values()),
        "source": "mock" if mock else "live",
        "classifier": "llm" if llm_map else "rule",
        "llm_classified": len(llm_map),
        "llm_sampling": {"samples": _LLM_SAMPLE_COUNT, "temperature": _LLM_SAMPLE_TEMPERATURE},
        "gray": gray,
        "cached": False,
        "slots": slots,
    }
    if mock:
        logger.info(f"[hot-news] mock 模式返回：{sum(1 for s in slots if s['item'])}/4 槽有候选")
    else:
        logger.info(f"[hot-news] 原始 {len(parsed)} 条 → 聚类 {len(clusters) + market_action_filtered} 事件（过滤市场表现 {market_action_filtered}）→ "
                    f"有效候选 {len(clusters)} → AI/芯片 {ai_events} 条 → "
                    f"{data['scored_size']} 条带方向 · 灰区 {len(gray)} 条 → {sum(1 for s in slots if s['item'])}/4 槽命中"
                    f"（分类器={data['classifier']}，LLM 判定 {len(llm_map)}/{len(clusters)}，粗筛剔除 {len(stage1_dropped)}）")
    with _CACHE_LOCK:
        _CACHE["ts"] = now_ts
        # 全批失败不标记 llm 缓存（降级结果不占 10 分钟缓存，下次请求可重试）
        _CACHE["llm"] = bool(llm) and (not clusters or bool(llm_map))
        _CACHE["data"] = data
    return data
