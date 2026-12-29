"""
Financial RAG — 研判台账（新闻解读闭环）

新闻解读给出利好/利空后自动建档：验证窗口 + 验证口径 + 标的 + 到期日。
到期后可由机器按行情证据自动收集裁决（review.source=machine，自动积累战绩
样本），也可由人工裁决/改判覆盖（source=human，优先级最高）；行情涨跌幅只作
客观参考——利好出尽也会跌，涨跌不等于判断对错。

存储归 source 层（不可再生）：人工裁决与行情快照是观测事实，
state 层"可删"会丢证据。单文件 JSON dict + RLock + 原子写，与 kb_docs 同模式。

status 不落盘，读取时派生（reviewed / due / pending / deprecated），避免状态漂移。
废弃（deprecated）是人工数据治理标记：保留原记录与证据，但不进任何统计、
不自动补行情/机器裁断、不注入分析与同资料去重；可恢复。
v3 单事件链模型（2026-12）：每条研判是独立事件影响段，不再跨事件合成链级目标带；
高影响事件（verdict_grade=major）为链头 chain_start，开启一条链（链尾 = 链头终局到期日）；
一般/低影响事件须在链头闭环周期内、且其事件链关系（chain.relation 为 reinforce/weaken/override）
可沿 related_verdict_id 追溯到该链头（直接或经成员传递）才自动并入成为链成员
（派生 chain_id / chain_role / chain_end）；无链关系 / independent 条目为独立条目不进链；
下一个高影响事件另起新链；
黑天鹅（全球性/全行业系统性冲击，LLM 判定或人工标记）本身不开启链、不进统计，
并触发熔断保护（黑天鹅时在途重叠 + 熔断期内新建条目标 circuit_breaker 熔断作废），
熔断作废条目不进统计/不自动裁断/不注入分析，直到下一条高影响事件重启。
"""
import os
import json
import math
import uuid
import hashlib
import logging
import statistics
import threading
from datetime import datetime, date, timedelta

from financial_rag.evidence.persistence import (
    VERDICT_LEDGER_PATH, _atomic_write_json,
)
# 数值口径单一来源：大波动阈值与终局窗范围直接从 analysis_contract 引用，不再本地复制
from financial_rag.judge.analysis_contract import (
    _BIG_MOVE_PCT as _BIG_MOVE_PCT_TERMINAL,
    _FERMENT_MIN_DAYS as _TERMINAL_MIN_DAYS,
    _FERMENT_MAX_DAYS as _TERMINAL_MAX_DAYS,
)

logger = logging.getLogger(__name__)

_lock = threading.RLock()

# 裁决枚举：inconclusive/unfermented/superseded 单列，不进命中率分母（不美化数字）
# unfermented=未发酵/被降温（方向可能对但影响未兑现）；superseded=被后续事件覆盖
REVIEW_ENUM = {"correct", "wrong", "inconclusive", "unfermented", "superseded"}
STATUS_ENUM = {"pending", "due", "reviewed", "deprecated"}
_CHAIN_RELATION_ENUM = {"reinforce", "weaken", "override", "independent"}

_DT_FORMATS = ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d")

# 预测口径：terminal=终局结算窗口径（2026-12 起，预测与裁决锚定终局日）；
# reaction_v1=旧短期反应窗口径（存量条目，零迁移、零改写）
CALIBER_TERMINAL = "terminal"
CALIBER_REACTION_V1 = "reaction_v1"
_CALIBERS = (CALIBER_TERMINAL, CALIBER_REACTION_V1)
# p_big_move 的大波动阈值：终局窗沿用 analysis_contract._BIG_MOVE_PCT（≥3%，见顶部别名），
# 旧短期窗沿用存量 1%（不再本地复制 3.0，避免两份定义漂移）
_BIG_MOVE_PCT_REACTION_V1 = 1.0
# 事件时间起锚（2026-12 反提线木偶）：LLM 核验出事件发生在 N 天前（0<age≤20）时，
# 观察窗与终局窗从事件日（建档日 - age）起算，旧闻不再享受完整冷静期；
# 上限 20 保证终局窗至少余 10 天
_EVENT_ANCHOR_MAX_AGE_DAYS = 20
# machine_suggest 超界容差（2026-12 P1 拍板）：方向一致但幅度超出预期远端 ≤2× 远端
# 仍记 correct；超过 2× 远端无法区分事件驱动与市场 beta → inconclusive 交人工，不把 beta 记成判对。
_OVERSHOOT_TOLERANCE = 2.0
# 大利空后短期大利好的对冲防备（2026-12 用户追加）：近 N 自然日内台账有重大利空而本条为大利好 →
# 系统侧确定性标记存货对冲式投放（经验初值待校准）
RECENT_NEGATIVE_HEDGE_DAYS = 7


# ---------------------------------------------------------------------------
# 标的解析：公司名 → ts_code（词典唯一裁决，不猜代码）
# ---------------------------------------------------------------------------

_TARGET_MAP: dict = {}   # {公司名/关键词: ts_code}，空串代表未上市


def _load_target_map():
    """反查内置 STOCK_MAP + stocks_extended.json，建 名→代码 映射（惰性一次）。

    与 metadata._COMPANY_KEYWORDS 不同：那边只到规范名，这里要拿到 ts_code。
    """
    global _TARGET_MAP
    if _TARGET_MAP:
        return

    try:
        from financial_rag.tools.data.kline_tools import STOCK_MAP
        for keyword, (code, name) in STOCK_MAP.items():
            _TARGET_MAP[keyword] = code
            if name:
                _TARGET_MAP[name] = code
    except Exception as e:
        logger.warning(f"加载内置 STOCK_MAP 失败: {e}")

    ext_path = os.path.normpath(os.path.join(
        os.path.dirname(__file__), "..", "..", "data", "dictionaries", "stocks_extended.json"
    ))
    if os.path.exists(ext_path):
        try:
            with open(ext_path, "r", encoding="utf-8") as f:
                data = json.load(f)
            for keyword, pair in (data.get("stocks") or {}).items():
                if not isinstance(pair, (list, tuple)) or len(pair) < 2:
                    continue
                code, name = pair[0], pair[1]
                _TARGET_MAP[keyword] = code
                if name:
                    _TARGET_MAP[name] = code
            # 同义词组：所有别名指向首个规范名对应的代码
            for group in (data.get("synonym_groups") or []):
                if len(group) >= 2 and group[0] in _TARGET_MAP:
                    code = _TARGET_MAP[group[0]]
                    for syn in group[1:]:
                        _TARGET_MAP[syn] = code
        except Exception as e:
            logger.warning(f"加载 stocks_extended.json 失败: {e}")

    logger.debug(f"研判标的词典加载完成: {len(_TARGET_MAP)} 个关键词")


def resolve_target(name: str) -> tuple:
    """公司名 → (ts_code, market)。

    market: A（沪深，可拉行情）/ HK（港股，tushare daily 不覆盖）/
            UNLISTED（未上市，无行情）/ UNKNOWN（词典查不到，不猜代码）
    """
    name = (name or "").strip()
    if not name:
        return "", "UNKNOWN"
    _load_target_map()
    if name not in _TARGET_MAP:
        return "", "UNKNOWN"
    code = _TARGET_MAP[name] or ""
    if not code:
        return "", "UNLISTED"
    if code.endswith(".HK"):
        return code, "HK"
    return code, "A"


# ---------------------------------------------------------------------------
# 到期日与状态派生
# ---------------------------------------------------------------------------

def _parse_dt(value: str) -> datetime:
    for fmt in _DT_FORMATS:
        try:
            return datetime.strptime(value, fmt)
        except (ValueError, TypeError):
            continue
    return datetime.now()


def compute_due(created_at: str, verification: dict, calendar: dict = None,
                max_days: int = 60) -> tuple:
    """算到期日 → (due_at 'YYYY-MM-DD', is_estimate)。

    calendar 类型精确加天数；trading 类型：
    - 传入交易日历（market.trading_calendar）时按日历数真实交易日；
      日历来自 user_feed 且到期日在 feed 覆盖内 → 精确（is_estimate=False），
      mock 日历（工作日近似、无节假日）或超出 feed 覆盖 → 仍标近似。
    - 无日历时回落 5 交易日≈7 自然日近似 +1 天缓冲，显式标 is_estimate=True。

    max_days：窗口上限。过程观察窗沿用 60（旧行为不变）；终局结算窗传
    _TERMINAL_MAX_DAYS（固定 30），否则终局窗会被截成 60 天。
    """
    verification = verification or {}
    raw = verification.get("horizon_days")
    try:
        # 缺失才回落默认 5；显式给 0 属越界，应 clamp 到 1 而不是被当成缺失
        days = int(raw) if raw is not None else 5
    except (TypeError, ValueError):
        days = 5
    days = max(1, min(max_days, days))
    base = _parse_dt(created_at)

    if verification.get("horizon_type") == "calendar":
        return (base + timedelta(days=days)).strftime("%Y-%m-%d"), False

    if calendar and calendar.get("dates"):
        base_day = base.strftime("%Y-%m-%d")
        after = [d for d in calendar["dates"] if d > base_day]
        if len(after) >= days:
            due = after[days - 1]
            feed_max = calendar.get("feed_max")
            precise = calendar.get("source") == "user_feed" and (not feed_max or due <= feed_max)
            return due, (not precise)

    approx = math.ceil(days * 7 / 5) + 1
    return (base + timedelta(days=approx)).strftime("%Y-%m-%d"), True


def _trading_calendar_safe() -> dict:
    """取交易日历（指数 K 线反推）；失败不阻断建档，回落近似公式。"""
    try:
        from financial_rag.chart import market
        return market.trading_calendar()
    except Exception as e:
        logger.warning(f"[Verdict] 交易日历不可用，到期日回落近似: {e}")
        return None


def _caliber(entry: dict) -> str:
    """口径推导：显式 caliber 优先；缺失一律按旧条目处理（不回写历史文件）。"""
    c = (entry.get("caliber") or "").strip()
    return c if c in _CALIBERS else CALIBER_REACTION_V1


def _adjudicate_due(entry: dict) -> str:
    """裁决窗到期日：终局口径看 ferment_due_at，旧口径看 due_at。"""
    if _caliber(entry) == CALIBER_TERMINAL:
        return entry.get("ferment_due_at") or entry.get("due_at") or ""
    return entry.get("due_at") or ""


def _price_ref(entry: dict) -> dict:
    """对账用行情快照：终局口径用 ferment_price_ref，旧口径用 price_ref。"""
    if _caliber(entry) == CALIBER_TERMINAL:
        return entry.get("ferment_price_ref") or {}
    return entry.get("price_ref") or {}


def _review_source(entry: dict) -> str:
    """裁决来源：machine=自动收集的机器裁断；其余（含旧条目无 source）归 human。"""
    return "machine" if (entry.get("review") or {}).get("source") == "machine" else "human"


def derive_status(entry: dict, today: str = None) -> str:
    """deprecated（已废弃）> reviewed（已裁决）> due（裁决窗到期）> pending（未到期）。today == 裁决窗算到期。"""
    if entry.get("deprecated"):
        return "deprecated"
    if entry.get("review"):
        return "reviewed"
    due = _adjudicate_due(entry)
    today = today or date.today().strftime("%Y-%m-%d")
    return "due" if due and today >= due else "pending"


def days_left(entry: dict, today: str = None) -> int:
    """距裁决窗到期天数：正数=还剩，负数=已逾期。"""
    due = _adjudicate_due(entry)
    if not due:
        return 0
    today = today or date.today().strftime("%Y-%m-%d")
    return (_parse_dt(due).date() - _parse_dt(today).date()).days


def _win_complete(ref: dict) -> bool:
    """行情快照窗口是否走完：显式 window_complete 优先，旧快照按覆盖交易日数兜底。"""
    wc = ref.get("window_complete")
    if wc is not None:
        return bool(wc)
    return (ref.get("trading_days_covered") or 0) >= (ref.get("horizon_days") or 0)


# ---------------------------------------------------------------------------
# v3 单事件链模型 + 黑天鹅熔断保护（2026-12，取代 v2 多事件链合成）
# ---------------------------------------------------------------------------
# 1) 每条研判是独立事件影响段：只按自身窗口/锚点/幅度画自己的预测带，不跨事件求和、
#    不重定锚、不乘关系权重；chain_relation（接前情/原因/combined_view）仅保留为文字说明；
# 2) 链起点 chain_start：verdict_grade == "major" 且未被排除；下一个高影响事件开启下一条链；
#    自动成链（派生 chain_id / chain_role / chain_end）：高影响事件 = 链头开启一条链，链尾 = 链头
#    闭环周期（_adjudicate_due 到期日）；一般/低影响事件须在链头闭环周期内，且其事件链关系
#    （chain.relation ∈ reinforce/weaken/override）可沿 related_verdict_id 追溯到该链头
#    （直接或经成员传递）才自动并入成为链成员（信息链优先，时间窗不再吞并无关事件）；
#    无链关系 / independent / 指向已排除或独立条目的条目为独立条目（chain_id/chain_role/chain_end 为空）；
# 3) 黑天鹅（全球性/全行业系统性冲击，LLM 判定或人工标记）：本身不开启链、不参与统计；
# 4) 熔断保护（派生，不落盘）：黑天鹅时刻 D 起熔断，直到下一条高影响事件（major 且非废弃/
#    非黑天鹅、建于 D 之后）重新开启；黑天鹅时在途（未裁决且自身裁决窗到期日 >= D）与熔断
#    期内新建的条目标 circuit_breaker（熔断作废，circuit_breaker_by 记黑天鹅 id），不进任何
#    统计/裁断/注入；多黑天鹅取并集。

def _is_black_swan(entry: dict) -> bool:
    """黑天鹅标记判定：black_swan 为对象且 is_black_swan 为真。"""
    bs = entry.get("black_swan")
    return bool(isinstance(bs, dict) and bs.get("is_black_swan"))


def _compute_guards(entries: list) -> None:
    """给条目原地写入 v3 派生标记：is_black_swan / circuit_breaker / circuit_breaker_by / chain_start，
    以及自动成链派生 chain_id / chain_role（head|member|""）/ chain_end（链头闭环周期截止日）。

    纯派生不落盘；只增不减（已标 True 的熔断作废对子集重算保持粘性），可重复调用。
    """
    swans = sorted(
        [e for e in entries if _is_black_swan(e) and not e.get("deprecated")],
        key=lambda e: (str(e.get("created_at") or ""), str(e.get("id") or "")),
    )
    for e in entries:
        e["is_black_swan"] = _is_black_swan(e)
        e["circuit_breaker"] = bool(e.get("circuit_breaker")) and not e["is_black_swan"]
        e["circuit_breaker_by"] = e.get("circuit_breaker_by") or ""
    for s in swans:
        d_ts = str(s.get("created_at") or "")
        d_day = d_ts[:10]
        # 重启点：最早一条建于黑天鹅之后的 non-deprecated/non-black-swan 高影响事件
        restart_ts = None
        for e in entries:
            if e is s or e.get("deprecated") or _is_black_swan(e):
                continue
            if e.get("verdict_grade") != "major":
                continue
            ts = str(e.get("created_at") or "")
            if ts > d_ts and (restart_ts is None or ts < restart_ts):
                restart_ts = ts
        for e in entries:
            if e is s or e.get("deprecated") or _is_black_swan(e):
                continue
            ts = str(e.get("created_at") or "")
            due = (_adjudicate_due(e) or "")[:10]
            # (a) 黑天鹅时在途：建于 D 之前、未裁决、自身裁决窗到期日 >= D（窗与 D 重叠）
            in_flight = bool(due) and ts < d_ts and not e.get("review") and due >= d_day
            # (b) 建于熔断期内：D < created_at < 重启点（无重启则 D 之后全部）
            in_window = ts > d_ts and (restart_ts is None or ts < restart_ts)
            if in_flight or in_window:
                if not e.get("circuit_breaker"):
                    e["circuit_breaker_by"] = s.get("id") or ""
                e["circuit_breaker"] = True
    for e in entries:
        e["chain_start"] = bool(e.get("verdict_grade") == "major"
                                and not e.get("deprecated") and not e["is_black_swan"]
                                and not e.get("circuit_breaker"))
    # 自动成链（派生，不落盘）：信息链优先——高影响事件（major，有效）= 链头开启一条链，
    # 链尾 = 链头闭环周期（_adjudicate_due 到期日）；一般/低影响条目须同时满足：
    # ① 建档时刻落在某链头闭环周期内（链头建档日 <= 本条建档日 <= 链尾），
    # ② 其事件链关系（chain.relation ∈ reinforce/weaken/override）指向链内条目并沿
    #    related_verdict_id 追溯到该链头（直接或经成员传递），
    # 才自动并入该链成为链成员；无链关系 / independent / 指向已排除或独立条目的条目保持独立
    # （chain_id/chain_role/chain_end 为空）；下一个高影响事件另起新链；
    # 废弃 / 黑天鹅 / 熔断作废不入任何链。
    for e in entries:
        e["chain_id"] = ""
        e["chain_role"] = ""
        e["chain_end"] = ""
    active = sorted(
        [e for e in entries
         if not e.get("deprecated") and not e["is_black_swan"] and not e.get("circuit_breaker")],
        key=lambda e: (str(e.get("created_at") or ""), str(e.get("id") or "")),
    )
    id_map = {e.get("id"): e for e in active if e.get("id")}
    for e in active:
        if not e.get("chain_start"):
            continue
        end = (_adjudicate_due(e) or "")[:10]
        e["chain_id"] = e.get("id") or ""
        e["chain_role"] = "head"
        e["chain_end"] = end
    changed = True
    while changed:   # 允许经成员传递：目标先归链后再传导给引用它的条目
        changed = False
        for e in active:
            if e.get("chain_start") or e.get("chain_role"):
                continue
            ch = e.get("chain") if isinstance(e.get("chain"), dict) else {}
            rel = str(ch.get("relation") or "").strip().lower()
            rid = ch.get("related_verdict_id") or ""
            if rel not in ("reinforce", "weaken", "override") or not rid or rid == e.get("id"):
                continue
            target = id_map.get(rid)
            if not target:
                continue
            cid = target.get("chain_id") or ""
            h_end = target.get("chain_end") or ""
            if not cid or not h_end:
                continue
            head = id_map.get(cid) or {}
            day = str(e.get("created_at") or "")[:10]
            h_start = str(head.get("created_at") or "")[:10]
            if not day or (h_start and day < h_start) or day > h_end:
                continue
            e["chain_id"], e["chain_end"], e["chain_role"] = cid, h_end, "member"
            changed = True


def _guarded_view(entries: list) -> list:
    """浅拷贝 + v3 派生标记（统计/判定用，不污染落盘数据）。"""
    out = [dict(e) for e in entries]
    _compute_guards(out)
    return out


def _active_entries(entries: list) -> list:
    """统计/裁断/注入的有效条目：先补全派生标记，再排除已废弃、黑天鹅、熔断作废。"""
    if not entries:
        return []
    if any("circuit_breaker" not in e for e in entries):
        entries = _guarded_view(entries)
    else:
        _compute_guards(entries)
    return [e for e in entries
            if not e.get("deprecated") and not _is_black_swan(e) and not e.get("circuit_breaker")]


def machine_suggest(entry: dict) -> dict:
    """机器预裁决建议（纯派生，不落盘）：按已有行情证据 + 预测方向/幅度 + 事件链裁断一次。

    返回 {"verdict": str|None, "reason": str, "basis": {...}}。
    - 只对「已到期未裁决」给建议；窗口未走完/行情不可用/mock 行情/证据不足 →
      verdict=None + 诚实原因（不硬判）；
    - 只给建议、不写人工裁决：人一键确认或改判，最终裁决权在人。
    """
    if entry.get("deprecated"):
        return {"verdict": None, "reason": "已废弃（不参与统计与机器裁断）", "basis": {}}
    if _is_black_swan(entry):
        return {"verdict": None, "reason": "黑天鹅事件（不参与统计与机器裁断）", "basis": {}}
    if entry.get("circuit_breaker"):
        return {"verdict": None, "reason": "熔断作废（黑天鹅后保护期内，不参与统计与机器裁断）", "basis": {}}
    if entry.get("review"):
        return {"verdict": None, "reason": "已有人工裁决，不再机器裁断", "basis": {}}
    status = entry.get("status") or derive_status(entry)
    if status != "due":
        due = _adjudicate_due(entry)
        return {"verdict": None,
                "reason": f"窗口未走完（到期 {due or '—'}，还剩 {days_left(entry)} 天），到期后自动裁断",
                "basis": {}}

    # 事件链被后续覆盖：结构性事实优先（仍只作建议，由人确认 superseded）
    for link in (entry.get("chain_links") or []):
        if isinstance(link, dict) and link.get("relation") == "override":
            basis = {"override_id": link.get("id", ""),
                     "override_date": (link.get("created_at") or "")[:10],
                     "override_reason": link.get("reason", "")}
            reason = "同链后续事件覆盖前情"
            if basis["override_date"]:
                reason += f"（{basis['override_date']} {basis['override_reason'] or '无说明'}）"
            return {"verdict": "superseded", "reason": reason, "basis": basis}

    ref = _price_ref(entry)
    if not ref or not ref.get("available"):
        return {"verdict": None,
                "reason": (ref.get("reason") or "行情证据尚未拉取") + "——拉取行情后再裁断",
                "basis": {}}
    if ref.get("data_source") == "mock":
        return {"verdict": None,
                "reason": "当前仅有模拟行情（source=mock），不用于机器裁断——接入真实每日数据后自动裁断",
                "basis": {"data_source": "mock"}}
    if not _win_complete(ref):
        got, need = ref.get("trading_days_covered"), ref.get("horizon_days")
        return {"verdict": None,
                "reason": f"行情窗口未走完（覆盖 {got}/{need}，数据止于 {(ref.get('last_date') or '')[:10] or '—'}），窗口走完后再裁断",
                "basis": {"data_source": ref.get("data_source", ""), "last_date": ref.get("last_date", ""),
                          "trading_days_covered": got, "horizon_days": need}}

    verdict = entry.get("verdict") or ""
    actual = ref.get("change_pct")
    mc = ref.get("magnitude_check")
    direction = 1 if verdict == "bullish" else -1 if verdict == "bearish" else 0
    signed = round(actual * direction, 2) if (actual is not None and direction) else None
    basis = {
        "phase": ref.get("phase") or ("fermentation" if _caliber(entry) == CALIBER_TERMINAL else "reaction"),
        "index_name": ref.get("index_name", ""),
        "base_date": ref.get("base_date", ""),
        "last_date": ref.get("last_date", ""),
        "change_pct": actual,
        "direction_match": (signed > 0) if signed is not None else None,
        "magnitude_check": mc,
        "data_source": ref.get("data_source", ""),
    }
    if actual is None:
        return {"verdict": None, "reason": "行情快照缺少涨跌幅，无法裁断", "basis": basis}
    if verdict == "neutral":
        return {"verdict": "inconclusive",
                "reason": f"中性研判不做方向/区间机械对照（指数累计 {actual:+.2f}% 含市场 beta），请按判据确认或改判",
                "basis": basis}
    if direction == 0:
        return {"verdict": None, "reason": f"预测方向缺失（verdict={verdict!r}），无法机械裁断", "basis": basis}
    # 存货择时投放式对冲（2026-12 用户澄清语义）：明显对冲/托市投放（hedge_level=strong）
    # 的单条利好信号被削弱，机器不判方向对错，交人工（不让被对冲样本污染机器命中率）
    nm = entry.get("news_meta") if isinstance(entry.get("news_meta"), dict) else {}
    hedge_level = nm.get("hedge_level")
    if hedge_level in ("none", "mild", "strong"):
        basis["hedge_level"] = hedge_level
    if hedge_level == "strong":
        return {"verdict": "inconclusive",
                "reason": (f"本条利好属存货择时投放式对冲（hedge_level=strong，"
                           f"疑似在重大利空/低迷市况下放出存货对冲或托市），单条方向信号被削弱；"
                           f"窗口累计 {actual:+.2f}%，机器不判方向对错，请人工确认"),
                "basis": basis}
    if signed == 0:
        return {"verdict": "inconclusive",
                "reason": f"窗口累计涨跌 0.00%（{basis['base_date']} → {basis['last_date']}），方向无变化，请人工确认",
                "basis": basis}
    if signed < 0:
        return {"verdict": "wrong",
                "reason": (f"预测{'看多' if direction > 0 else '看空'}但窗口累计涨跌 {actual:+.2f}%"
                           f"（{basis['base_date']} → {basis['last_date']}），方向相反"),
                "basis": basis}
    # 方向一致：按预期幅度区间细化
    rng = (mc or {}).get("expected")
    if not isinstance(rng, (list, tuple)) or len(rng) != 2:
        return {"verdict": "correct",
                "reason": f"方向一致（实际 {actual:+.2f}%，无预期幅度区间，仅按方向核对）",
                "basis": basis}
    if mc.get("in_range"):
        return {"verdict": "correct",
                "reason": f"方向一致且落在预期区间 [{rng[0]}, {rng[1]}]%（实际 {actual:+.2f}%）",
                "basis": basis}
    near = min(abs(float(rng[0])), abs(float(rng[1])))
    far = max(abs(float(rng[0])), abs(float(rng[1])))
    if abs(actual) < near:
        return {"verdict": "unfermented",
                "reason": f"方向一致但幅度 {actual:+.2f}% 低于预期区间 [{rng[0]}, {rng[1]}]%，影响未充分兑现（被降温）",
                "basis": basis}
    if abs(actual) > far:
        ratio = (abs(actual) / far) if far > 0 else float("inf")
        basis["overshoot_ratio"] = round(ratio, 2) if far > 0 else None
        if ratio <= _OVERSHOOT_TOLERANCE:
            return {"verdict": "correct",
                    "reason": (f"方向一致且幅度 {actual:+.2f}% 超出预期区间 [{rng[0]}, {rng[1]}]%"
                               f"（{ratio:.2f}× 远端，幅度对账另记偏差）"),
                    "basis": basis}
        return {"verdict": "inconclusive",
                "reason": (f"方向一致但幅度 {actual:+.2f}% 显著超出预期区间 [{rng[0]}, {rng[1]}]%"
                           f"（{ratio:.2f}× 远端，可能含市场 beta），机器不判对，请人工确认"),
                "basis": basis}
    return {"verdict": "correct",
            "reason": f"方向一致（实际 {actual:+.2f}%，预期区间 [{rng[0]}, {rng[1]}]%）",
            "basis": basis}


def _decorate(entry: dict, today: str = None) -> dict:
    """给条目附派生字段（不落盘）。"""
    out = dict(entry)
    out["chain_plan"] = None   # v3：不再跨事件合成链级目标带（关系仅保留文字说明）
    out["is_black_swan"] = _is_black_swan(entry)
    out["circuit_breaker"] = False        # 熔断作废由 _compute_guards 全量派生后覆盖
    out["circuit_breaker_by"] = ""
    out["chain_start"] = bool(entry.get("verdict_grade") == "major"
                              and not entry.get("deprecated") and not out["is_black_swan"])
    out["chain_id"] = ""    # 自动成链派生字段由 _compute_guards 全量派生后覆盖
    out["chain_role"] = ""
    out["chain_end"] = ""
    out["caliber"] = _caliber(entry)
    out["status"] = derive_status(entry, today)
    out["days_left"] = days_left(entry, today)
    ferment_due = entry.get("ferment_due_at") or ""
    if ferment_due:
        t = today or date.today().strftime("%Y-%m-%d")
        out["ferment_days_left"] = (_parse_dt(ferment_due).date() - _parse_dt(t).date()).days
    else:
        out["ferment_days_left"] = None
    # 终局口径的裁决窗（前端主展示口径）；旧条目无终局窗 → 空
    is_terminal = out["caliber"] == CALIBER_TERMINAL
    out["terminal_due_at"] = ferment_due if is_terminal else ""
    out["terminal_days_left"] = out["ferment_days_left"] if is_terminal else None
    # 机器预裁决建议（纯派生，不落盘）：到期条目自动裁断一次，人只需确认或改判
    out["machine_review"] = None if (entry.get("review") or entry.get("deprecated")
                                     or out["is_black_swan"]) else machine_suggest(out)
    return out


def _decorate_all(entries: list, today: str = None) -> list:
    """装饰全量条目并附 v3 派生标记（熔断作废/黑天鹅不保留机器预裁建议）。"""
    today = today or date.today().strftime("%Y-%m-%d")
    decorated = [_decorate(e, today) for e in entries]
    _compute_guards(decorated)
    for e in decorated:
        if (e.get("circuit_breaker") or e.get("is_black_swan")) and e.get("machine_review"):
            e["machine_review"] = None
    return decorated


def _decorate_with_ledger(entry: dict, data: dict, today: str = None) -> dict:
    """单条装饰 + v3 派生标记：基于全量台账副本派生（熔断/链起点口径与列表一致）。"""
    for e in _decorate_all(list(data["entries"].values()), today):
        if e.get("id") == entry.get("id"):
            return e
    return _decorate(entry, today)


# ---------------------------------------------------------------------------
# 台账 I/O
# ---------------------------------------------------------------------------

def load_ledger(path: str = VERDICT_LEDGER_PATH) -> dict:
    if os.path.exists(path):
        try:
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, dict) and isinstance(data.get("entries"), dict):
                return data
        except Exception as e:
            logger.warning(f"读取研判台账失败: {e}")
    return {"entries": {}}


def _save_ledger(data: dict, path: str):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    _atomic_write_json(path, data)


def get_entry(verdict_id: str, path: str = VERDICT_LEDGER_PATH) -> dict:
    """取单条（附派生字段与 v3 熔断/链起点标记）；不存在返回 {}。"""
    with _lock:
        entries = list(load_ledger(path)["entries"].values())
    today = date.today().strftime("%Y-%m-%d")
    for e in _decorate_all(entries, today):
        if e.get("id") == verdict_id:
            return e
    return {}


def list_entries(status: str = "all", limit: int = 50,
                 path: str = VERDICT_LEDGER_PATH) -> list:
    """按创建时间倒序列出，可按派生状态筛选。

    v3 派生标记（黑天鹅 / 熔断作废 / 链起点）由全量台账统一计算后再筛/截断：
    熔断期判定依赖全量黑天鹅与重启高影响事件，筛选单条时口径仍一致。
    """
    with _lock:
        entries = list(load_ledger(path)["entries"].values())
    today = date.today().strftime("%Y-%m-%d")
    decorated = _decorate_all(entries, today)
    if status in STATUS_ENUM:
        decorated = [e for e in decorated if e["status"] == status]
    decorated.sort(key=lambda e: e.get("created_at", ""), reverse=True)
    return decorated[:limit] if limit else decorated


def _summarize_group(entries: list, caliber: str = None) -> dict:
    """单一口径的汇总（命中率/校准/幅度对账都在同口径内算）。"""
    counts = {"pending": 0, "due": 0, "reviewed": 0}
    reviews = {"correct": 0, "wrong": 0, "inconclusive": 0, "unfermented": 0, "superseded": 0}
    sources = {"human": 0, "machine": 0}
    for e in entries:
        st = e.get("status") or derive_status(e)
        if st in counts:
            counts[st] += 1
        hv = (e.get("review") or {}).get("human_verdict")
        if hv in reviews:
            reviews[hv] += 1
            sources[_review_source(e)] += 1
    denom = reviews["correct"] + reviews["wrong"]
    caliber = caliber or (_caliber(entries[0]) if entries else CALIBER_REACTION_V1)
    # 里程碑对账：过程观察窗始终有；终局结算窗仅终局口径（旧口径的过程窗即结算窗）
    milestones = {"reaction": milestone_stats(entries, "reaction")}
    if caliber == CALIBER_TERMINAL:
        milestones["terminal"] = milestone_stats(entries, "terminal")
    return {
        "total": len(entries),
        **counts,
        **reviews,
        "review_sources": sources,
        "hit_rate": round(reviews["correct"] / denom, 4) if denom else None,
        # 概率校准（2026-12 P0）：Brier + 可靠性分箱，无样本时为 None
        "calibration": calibration(entries),
        # 幅度对账：预期区间 vs 指数实际涨跌（区间命中率 + 偏差方向）
        "magnitude": magnitude_stats(entries),
        # 里程碑 × 胜率：按观察窗分列的数据化区间对账（自动累积，不等人工裁决）
        "milestones": milestones,
        # 手段 × 战绩：按预测手段维度分桶，给优化方向提供读数
        "by_means": means_stats(entries),
        # 地域 × 战绩：国内/国际来源对比（利好占比 + 命中率），量化国内利好偏向
        "by_region": region_stats(entries),
        # 行情分档战绩：上涨/常规/下跌分桶，量化「下跌市新闻影响多有限」+ 回调判别胜率
        "by_regime": regime_stats(entries),
        # 量价定性战绩（2026-12-29）：放量上攻/缩量阴跌…分桶，给量能校准/因子入库攒样本
        "by_volume": volume_stats(entries),
        # 建议仓位档战绩（2026-12 方案 A）：轻仓试探/中仓/重仓/全仓分桶，给仓位定标校准攒样本
        "by_position": position_stats(entries),
        # 买卖点推荐胜率：建档锚点进、区间远端出，推荐错了也是样本
        "trades": trade_stats(entries),
    }


def summarize(entries: list) -> dict:
    """汇总 + 命中率，**按口径分列**（by_caliber），不跨口径混算。

    命中率 = correct/(correct+wrong)，inconclusive/unfermented/superseded 不进分母。
    终局口径（terminal）与旧短期口径（reaction_v1）窗口长度与幅度量级都不同，
    混算命中率、Brier 与幅度中位会失真 → 顶层只给计数，统计一律读 by_caliber。
    已废弃（deprecated）/黑天鹅/熔断作废（circuit_breaker）条目不进任何统计，
    各自只在计数里单列（deprecated / black_swan / circuit_breaker）。
    """
    active = _active_entries(entries)
    n_deprecated = sum(1 for e in entries if e.get("deprecated"))
    n_black_swan = sum(1 for e in entries if not e.get("deprecated") and _is_black_swan(e))
    n_circuit = sum(1 for e in entries
                    if not e.get("deprecated") and not _is_black_swan(e) and e.get("circuit_breaker"))
    by_caliber = {cal: _summarize_group([e for e in active if _caliber(e) == cal], cal)
                  for cal in _CALIBERS}
    counts = {"pending": 0, "due": 0, "reviewed": 0}
    reviews = {"correct": 0, "wrong": 0, "inconclusive": 0, "unfermented": 0, "superseded": 0}
    sources = {"human": 0, "machine": 0}
    for e in active:
        st = e.get("status") or derive_status(e)
        if st in counts:
            counts[st] += 1
        hv = (e.get("review") or {}).get("human_verdict")
        if hv in reviews:
            reviews[hv] += 1
            sources[_review_source(e)] += 1
    return {
        "total": len(active),
        "deprecated": n_deprecated,
        "black_swan": n_black_swan,
        "circuit_breaker": n_circuit,
        **counts,
        **reviews,
        "review_sources": sources,
        # 跨口径命中率无意义 → 顶层不给，调用方读 by_caliber
        "hit_rate": None,
        "calibration": None,
        "magnitude": None,
        "by_caliber": by_caliber,
        "note": "命中率/Brier/幅度对账按口径分列（by_caliber.terminal / by_caliber.reaction_v1），不跨口径混算；已废弃/黑天鹅/熔断作废条目不进任何统计",
    }


def magnitude_stats(entries: list = None, path: str = VERDICT_LEDGER_PATH) -> dict:
    """幅度对账（预期区间 vs 指数实际涨跌）：区间命中率 + 偏差方向，零编造。

    只统计裁决窗走完且有 magnitude_check 的样本——窗口未走完的区间对照是噪声。
    中性研判不生成 magnitude_check（无方向≠指数不动），自然退出区间对账。
    行情快照按口径取（终局口径 ferment_price_ref / 旧口径 price_ref）。
    bias_pct = 「实际 - 预期区间中值」按判断方向归一后的中位数（bullish ×1 / bearish ×-1，
    neutral 无方向不计入）：>0 统一表示"实际比我们预期的更偏向判断方向"（低估影响），
    <0 表示高估影响。无样本时全为 None，不给虚假精度。
    """
    if entries is None:
        with _lock:
            entries = list(load_ledger(path)["entries"].values())
    entries = _active_entries(entries)

    devs, biases, widths, actuals = [], [], [], []
    n = n_in = n_mock = n_bias = 0
    nx = nx_in = nx_bias = 0
    biases_x, actuals_x = [], []
    for e in entries:
        ref = _price_ref(e)
        mc = ref.get("magnitude_check")
        if not (ref.get("available") and ref.get("window_complete") and isinstance(mc, dict)):
            continue
        try:
            lo, hi = float(mc["expected"][0]), float(mc["expected"][1])
            actual = float(mc["actual"])
        except (KeyError, IndexError, TypeError, ValueError):
            continue
        n += 1
        if mc.get("in_range"):
            n_in += 1
        else:
            try:
                devs.append(float(mc.get("deviation_pp") or 0.0))
            except (TypeError, ValueError):
                pass
        widths.append(abs(hi - lo))
        actuals.append(abs(actual))
        if ref.get("data_source") == "mock":
            n_mock += 1
        # 方向归一：不归一的话利空事件符号含义与利好相反（跌得少会被读成“低估”）
        sign = {"bullish": 1.0, "bearish": -1.0}.get(e.get("verdict", ""))
        if sign is not None:
            biases.append((actual - (lo + hi) / 2.0) * sign)
            n_bias += 1
        # beta 剥离超额口径（2026-12-14）：与原始分列不混算；基准未覆盖时无 mc_excess 自然退出
        mcx = ref.get("magnitude_check_excess")
        if isinstance(mcx, dict):
            try:
                lox, hix = float(mcx["expected"][0]), float(mcx["expected"][1])
                ax = float(mcx["actual"])
            except (KeyError, IndexError, TypeError, ValueError):
                continue
            nx += 1
            if mcx.get("in_range"):
                nx_in += 1
            actuals_x.append(abs(ax))
            if sign is not None:
                biases_x.append((ax - (lox + hix) / 2.0) * sign)
                nx_bias += 1

    def _med(xs):
        return round(statistics.median(xs), 2) if xs else None

    return {
        "n": n,
        "n_in_range": n_in,
        "in_range_rate": round(n_in / n, 4) if n else None,
        "median_deviation_pp": _med(devs),        # 仅超区间样本：超了多少个百分点
        "n_bias": n_bias,                         # 参与方向归一 bias 的样本（neutral 除外）
        "bias_pct": _med(biases),                 # 归一后：>0 低估影响，<0 高估影响
        "median_width_pp": _med(widths),          # 预期区间宽度中位
        "median_actual_abs_pct": _med(actuals),   # 实际绝对幅度中位
        "n_mock": n_mock,
        # 超额口径（beta 剥离）：与原始分列不混算；excess_n=0 即基准未覆盖或无样本
        "excess_n": nx,
        "excess_in_range_rate": round(nx_in / nx, 4) if nx else None,
        "excess_bias_pct": _med(biases_x),
        "excess_median_actual_abs_pct": _med(actuals_x),
        "note": "只统计窗口走完的样本；bias 已按判断方向归一（>0=低估影响，<0=高估影响）；无样本为 None",
    }


def trade_stats(entries: list) -> dict:
    """买卖点推荐胜率（2026-12）：建档锚点进、区间远端出，窗内收盘先触目标 = hit。

    只统计快照里有 trade_check 的样本（拉行情才生成，旧快照重拉才有）。
    P1 补止损与第二口径：
    - 首触及：hit = 先触目标 / stopped = 先触止损（锚点 ∓5%，经验初值待校准）/
      miss = 到窗未触 / pending = 进行中；胜率 = hit/(hit+stopped+miss)，pending 不进分母。
    - 窗末守住（hit_hold）：hold = 窗末收盘仍达目标 / fade = 窗末未达（冲高回落）；
      守住率 = hold/(hold+fade)；旧快照无 hold 字段 → 不进守住率分母。
    无样本全 None，零编造；推荐可能错——落盘就是为了统计胜率，不是投资建议。
    """
    entries = _active_entries(entries)
    n_hit = n_stopped = n_miss = n_pending = 0
    n_hold = n_fade = 0
    for e in entries:
        tc = _price_ref(e).get("trade_check")
        if not isinstance(tc, dict):
            continue
        oc = tc.get("outcome")
        if oc == "hit":
            n_hit += 1
        elif oc == "stopped":
            n_stopped += 1
        elif oc == "miss":
            n_miss += 1
        elif oc == "pending":
            n_pending += 1
        hd = tc.get("hold")
        if hd == "hold":
            n_hold += 1
        elif hd == "fade":
            n_fade += 1
    settled = n_hit + n_stopped + n_miss
    hold_settled = n_hold + n_fade
    return {
        "n_hit": n_hit,
        "n_stopped": n_stopped,
        "n_miss": n_miss,
        "n_pending": n_pending,
        "win_rate": round(n_hit / settled, 4) if settled else None,
        "n_hold": n_hold,
        "n_fade": n_fade,
        "hold_rate": round(n_hold / hold_settled, 4) if hold_settled else None,
        "note": ("买卖点推荐：建档锚点进、区间远端出、止损 5%（经验初值待校准）；"
                 "首触及胜率=触及/(触及+止损+未触)；守住率=窗末仍达目标/(守住+回落)，"
                 "进行中与无 hold 字段的旧快照不计；无样本为 None"),
    }


def milestone_stats(entries: list, phase: str, today: str = None) -> dict:
    """里程碑对账：指定观察窗的行情快照统计（reaction=过程观察窗 / terminal=终局结算窗）。

    与 magnitude_stats（按口径自动选快照）不同，这里按 phase 显式取：
    reaction→price_ref，terminal→ferment_price_ref，让终局口径的过程窗也能对账。
    reached = 该窗到期日已过的条目数（不管有没有拉行情）；
    n 只统计窗口走完且有 magnitude_check 的样本；无样本全 None，零编造。
    人工裁决只锚定终局口径，过程窗没有独立裁决 → 这里只给数据化区间命中率。
    """
    entries = _active_entries(entries)
    today = today or date.today().strftime("%Y-%m-%d")
    due_key = "ferment_due_at" if phase == "terminal" else "due_at"
    ref_key = "ferment_price_ref" if phase == "terminal" else "price_ref"
    reached = 0
    devs, biases = [], []
    n = n_in = n_mock = n_bias = 0
    nx = nx_in = nx_bias = 0
    biases_x = []
    for e in entries:
        due = e.get(due_key) or ""
        if due and today >= due:
            reached += 1
        ref = e.get(ref_key) or {}
        mc = ref.get("magnitude_check")
        if not (ref.get("available") and ref.get("window_complete") and isinstance(mc, dict)):
            continue
        try:
            lo, hi = float(mc["expected"][0]), float(mc["expected"][1])
            actual = float(mc["actual"])
        except (KeyError, IndexError, TypeError, ValueError):
            continue
        n += 1
        if mc.get("in_range"):
            n_in += 1
        else:
            try:
                devs.append(float(mc.get("deviation_pp") or 0.0))
            except (TypeError, ValueError):
                pass
        if ref.get("data_source") == "mock":
            n_mock += 1
        # 方向归一（与 magnitude_stats 同口径）：>0 低估影响，<0 高估影响
        sign = {"bullish": 1.0, "bearish": -1.0}.get(e.get("verdict", ""))
        if sign is not None:
            biases.append((actual - (lo + hi) / 2.0) * sign)
            n_bias += 1
        # 超额口径（beta 剥离）：与原始分列不混算
        mcx = ref.get("magnitude_check_excess")
        if isinstance(mcx, dict):
            try:
                lox, hix = float(mcx["expected"][0]), float(mcx["expected"][1])
                ax = float(mcx["actual"])
            except (KeyError, IndexError, TypeError, ValueError):
                continue
            nx += 1
            if mcx.get("in_range"):
                nx_in += 1
            if sign is not None:
                biases_x.append((ax - (lox + hix) / 2.0) * sign)
                nx_bias += 1

    def _med(xs):
        return round(statistics.median(xs), 2) if xs else None

    return {
        "phase": phase,
        "reached": reached,
        "n": n,
        "n_in_range": n_in,
        "in_range_rate": round(n_in / n, 4) if n else None,
        "median_deviation_pp": _med(devs),
        "n_bias": n_bias,
        "bias_pct": _med(biases),
        "n_mock": n_mock,
        "excess_n": nx,
        "excess_in_range_rate": round(nx_in / nx, 4) if nx else None,
        "excess_bias_pct": _med(biases_x),
        "note": "只统计该窗走完且已拉行情的样本；过程窗无人工裁决，区间命中率即数据化胜率",
    }


# 手段分桶维度（前端表头顺序）：KB 佐证 / 置信度档 / 事件类型 / 强度档 / 是否降级
# + 新闻时效分档 / 存货对冲式投放档（2026-12 干扰可观测：发布滞后与存货择时投放进战绩统计）
# + 事件链关系档 / 自动成链角色档（2026-12：信息链是核心能力，reinforce/weaken/override/
#   independent 与 链头/链成员/独立 按战绩校准）
_MEANS_DIMS = ("kb", "confidence", "event", "grade", "degraded", "news_lag", "news_hedge",
               "chain", "chain_role")


def _chain_relation_bucket(entry: dict) -> str:
    """事件链关系档：reinforce / weaken / override / independent / none（未关联/旧条目）。"""
    ch = entry.get("chain") if isinstance(entry.get("chain"), dict) else {}
    rel = ch.get("relation")
    return rel if rel in ("reinforce", "weaken", "override", "independent") else "none"


def _chain_role_bucket(entry: dict) -> str:
    """自动成链角色档：head / member / none（独立/旧条目）。"""
    role = entry.get("chain_role")
    return role if role in ("head", "member") else "none"


def _news_lag_bucket(news_meta) -> str:
    """事件发生距建档天数分档：d0 / d1_3 / d4_20 / gt20 / unknown（旧条目无字段归 unknown）。"""
    if not isinstance(news_meta, dict):
        return "unknown"
    age = news_meta.get("event_age_days")
    if not isinstance(age, int) or isinstance(age, bool) or age < 0:
        return "unknown"
    if age == 0:
        return "d0"
    if age <= 3:
        return "d1_3"
    if age <= 20:
        return "d4_20"
    return "gt20"


def _news_hedge_bucket(news_meta) -> str:
    """存货择时投放式对冲档：none / mild / strong / unknown。"""
    if not isinstance(news_meta, dict):
        return "unknown"
    hl = news_meta.get("hedge_level")
    return hl if hl in ("none", "mild", "strong") else "unknown"


def _means_buckets(entry: dict) -> dict:
    """单条目的手段桶归属。confidence/grade/degraded 旧条目也有 → 可回溯；
    kb/event 依赖 judgment_trace，无 trace 的旧条目归 no_trace 桶单列，不静默丢弃。
    新闻时效/存货对冲来自 news_meta（缺失归 unknown 单列）。"""
    trace = entry.get("judgment_trace") or {}
    weights = trace.get("weights") or {}
    if not trace:
        kb = "no_trace"
    elif weights.get("kb_abstain"):
        kb = "abstain"
    else:
        kb = "hit"
    event = (trace.get("event") or {}).get("label") or ("no_trace" if not trace else "未知")
    nm = entry.get("news_meta")
    return {
        "kb": kb,
        "confidence": (entry.get("confidence") or "").lower() or "unknown",
        "event": event,
        "grade": entry.get("verdict_grade") or "unknown",
        "degraded": "degraded" if entry.get("degraded") else "full",
        "news_lag": _news_lag_bucket(nm),
        "news_hedge": _news_hedge_bucket(nm),
        "chain": _chain_relation_bucket(entry),
        "chain_role": _chain_role_bucket(entry),
    }


def means_stats(entries: list) -> dict:
    """手段 × 战绩：按预测手段维度分桶，每桶给样本数/裁决命中率/区间命中率。

    命中率分母只含 correct+wrong（与 summarize 同纪律）；区间命中率只统计
    窗口走完且有 magnitude_check 的样本（快照按口径取，与 magnitude_stats 一致）。
    无样本的比率一律 None，前端灰显「样本不足」，零编造。
    """
    entries = _active_entries(entries)
    dims = {d: {} for d in _MEANS_DIMS}
    for e in entries:
        buckets = _means_buckets(e)
        hv = (e.get("review") or {}).get("human_verdict")
        ref = _price_ref(e)
        mc = ref.get("magnitude_check")
        has_mag = bool(ref.get("available") and ref.get("window_complete") and isinstance(mc, dict))
        for dim, key in buckets.items():
            s = dims[dim].setdefault(key, {"n": 0, "correct": 0, "wrong": 0, "mag_n": 0, "mag_in": 0})
            s["n"] += 1
            if hv in ("correct", "wrong"):
                s[hv] += 1
            if has_mag:
                s["mag_n"] += 1
                if mc.get("in_range"):
                    s["mag_in"] += 1
    out = {}
    for dim in _MEANS_DIMS:
        rows = []
        for key, s in dims[dim].items():
            denom = s["correct"] + s["wrong"]
            rows.append({
                "key": key,
                "n": s["n"],
                "reviewed": denom,
                "hit_rate": round(s["correct"] / denom, 4) if denom else None,
                "mag_n": s["mag_n"],
                "in_range_rate": round(s["mag_in"] / s["mag_n"], 4) if s["mag_n"] else None,
            })
        rows.sort(key=lambda r: (-r["n"], r["key"]))
        out[dim] = rows
    return out


def region_stats(entries: list) -> dict:
    """地域 × 战绩：按新闻来源地域（国内/国际/未标注）分桶，量化国内利好偏向。

    每桶给样本数/方向分布（利好占比）/裁决命中率/区间命中率。
    命中率分母只含 correct+wrong（与 summarize 同纪律）；区间命中率只统计
    窗口走完且有 magnitude_check 的样本（快照按口径取，与 means_stats 一致）。
    固定行序 domestic→international→unlabeled 便于对比；旧条目无 source_region
    归 unlabeled 单列，不回填国内；无样本比率全 None，零编造。
    """
    entries = _active_entries(entries)
    order = ("domestic", "international", "unlabeled")
    buckets = {k: {"n": 0, "bullish": 0, "bearish": 0, "neutral": 0,
                   "correct": 0, "wrong": 0, "mag_n": 0, "mag_in": 0} for k in order}
    for e in entries:
        key = e.get("source_region") or "unlabeled"
        if key not in buckets:
            key = "unlabeled"
        s = buckets[key]
        s["n"] += 1
        direction = e.get("verdict", "")
        if direction in ("bullish", "bearish", "neutral"):
            s[direction] += 1
        hv = (e.get("review") or {}).get("human_verdict")
        if hv in ("correct", "wrong"):
            s[hv] += 1
        ref = _price_ref(e)
        mc = ref.get("magnitude_check")
        if ref.get("available") and ref.get("window_complete") and isinstance(mc, dict):
            s["mag_n"] += 1
            if mc.get("in_range"):
                s["mag_in"] += 1
    rows = []
    for key in order:
        s = buckets[key]
        denom = s["correct"] + s["wrong"]
        rows.append({
            "key": key,
            "n": s["n"],
            "bullish": s["bullish"],
            "bearish": s["bearish"],
            "neutral": s["neutral"],
            "bullish_ratio": round(s["bullish"] / s["n"], 4) if s["n"] else None,
            "reviewed": denom,
            "hit_rate": round(s["correct"] / denom, 4) if denom else None,
            "mag_n": s["mag_n"],
            "in_range_rate": round(s["mag_in"] / s["mag_n"], 4) if s["mag_n"] else None,
        })
    return {"rows": rows}


def regime_stats(entries: list) -> dict:
    """行情分档 × 战绩：按建档时行情（上涨/常规/下跌/未知）分桶。

    与 region_stats 同纪律：命中率分母只含 correct+wrong；区间命中率只统计
    窗口走完且有 magnitude_check 的样本。另聚 trend_view 判别胜率（仅 pullback/reversal
    进分母，uncertain/pending 不算）：correct=窗末累计涨跌与判别一致。
    2026-12-14 review 补齐「下跌市密集利好实际效果」直接数字：自动方向命中率
    （direction_match，不依赖人工裁决）+ 利好样本窗末实际涨跌中位数（bull_actual_median_pct）。
    2026-12-15：加窗内 regime 迁移（end_n=有窗末分档样本数，migrated_n=窗末档≠建档档），
    窗末分档由结算侧写入 price_ref.regime_end（仅终局窗走完时）。
    固定行序 up→range→down→unknown；旧条目无 market_regime 归 unknown 单列不回填；
    无样本比率全 None，零编造。
    """
    entries = _active_entries(entries)
    order = ("up", "range", "down", "unknown")
    buckets = {k: {"n": 0, "bullish": 0, "bearish": 0, "neutral": 0,
                   "correct": 0, "wrong": 0, "mag_n": 0, "mag_in": 0,
                   "mag_x_n": 0, "mag_x_in": 0,
                   "dir_n": 0, "dir_hit": 0, "bull_actuals": [],
                   "tv_n": 0, "tv_correct": 0,
                   "end_n": 0, "migrated_n": 0} for k in order}
    for e in entries:
        key = e.get("market_regime") or "unknown"
        if key not in buckets:
            key = "unknown"
        s = buckets[key]
        s["n"] += 1
        direction = e.get("verdict", "")
        if direction in ("bullish", "bearish", "neutral"):
            s[direction] += 1
        hv = (e.get("review") or {}).get("human_verdict")
        if hv in ("correct", "wrong"):
            s[hv] += 1
        ref = _price_ref(e)
        mc = ref.get("magnitude_check")
        if ref.get("available") and ref.get("window_complete") and isinstance(mc, dict):
            s["mag_n"] += 1
            if mc.get("in_range"):
                s["mag_in"] += 1
        mcx = ref.get("magnitude_check_excess")
        if ref.get("available") and ref.get("window_complete") and isinstance(mcx, dict):
            s["mag_x_n"] += 1
            if mcx.get("in_range"):
                s["mag_x_in"] += 1
        dm = ref.get("direction_match")
        if ref.get("available") and ref.get("window_complete") and isinstance(dm, bool):
            s["dir_n"] += 1
            if dm:
                s["dir_hit"] += 1
        if direction == "bullish" and ref.get("available") and ref.get("window_complete"):
            a = ref.get("change_pct")
            if isinstance(a, (int, float)):
                s["bull_actuals"].append(float(a))
        tv = ref.get("trend_view_check")
        if isinstance(tv, dict) and tv.get("outcome") in ("correct", "wrong"):
            s["tv_n"] += 1
            if tv["outcome"] == "correct":
                s["tv_correct"] += 1
        # 窗内 regime 迁移（2026-12-15）：建档时有效档位 + 窗末分档已知的终局样本
        re_end = ref.get("regime_end")
        if (key in ("up", "range", "down")
                and ref.get("available") and ref.get("window_complete")
                and isinstance(re_end, dict)
                and re_end.get("regime") in ("up", "range", "down")):
            s["end_n"] += 1
            if re_end["regime"] != key:
                s["migrated_n"] += 1
    rows = []
    for key in order:
        s = buckets[key]
        denom = s["correct"] + s["wrong"]
        ba = sorted(s["bull_actuals"])
        bn = len(ba)
        bull_med = round(ba[bn // 2] if bn % 2 else (ba[bn // 2 - 1] + ba[bn // 2]) / 2, 2) if bn else None
        rows.append({
            "key": key,
            "n": s["n"],
            "bullish": s["bullish"],
            "bearish": s["bearish"],
            "neutral": s["neutral"],
            "bullish_ratio": round(s["bullish"] / s["n"], 4) if s["n"] else None,
            "reviewed": denom,
            "hit_rate": round(s["correct"] / denom, 4) if denom else None,
            "mag_n": s["mag_n"],
            "in_range_rate": round(s["mag_in"] / s["mag_n"], 4) if s["mag_n"] else None,
            "excess_n": s["mag_x_n"],
            "excess_in_range_rate": round(s["mag_x_in"] / s["mag_x_n"], 4) if s["mag_x_n"] else None,
            "dir_n": s["dir_n"],
            "dir_hit_rate": round(s["dir_hit"] / s["dir_n"], 4) if s["dir_n"] else None,
            "bull_n": bn,
            "bull_actual_median_pct": bull_med,
            "tv_n": s["tv_n"],
            "tv_hit_rate": round(s["tv_correct"] / s["tv_n"], 4) if s["tv_n"] else None,
            "end_n": s["end_n"],
            "migrated_n": s["migrated_n"],
        })
    return {"rows": rows}


# 量价定性分桶固定行序（放量→持平→缩量 × 上攻/滞涨/杀跌语义序；旧条目 unknown 单列）
_VOLUME_PRICE_ORDER = (
    "放量上攻", "缩量反弹", "温和上涨", "放量滞涨", "量价平稳",
    "缩量整理", "放量杀跌", "温和下跌", "缩量阴跌", "unknown",
)


def volume_stats(entries: list) -> dict:
    """量价定性 × 战绩：按建档时量价定性标签（放量上攻/缩量阴跌…）分桶。

    与 regime_stats 同纪律：命中率分母只含 correct+wrong；区间命中率只统计
    窗口走完且有 magnitude_check 的样本；旧条目无 volume_price 归 unknown 单列
    不回填；无样本比率全 None，零编造。
    """
    entries = _active_entries(entries)
    buckets = {k: {"n": 0, "bullish": 0, "bearish": 0, "neutral": 0,
                   "correct": 0, "wrong": 0, "mag_n": 0, "mag_in": 0,
                   "mag_x_n": 0, "mag_x_in": 0,
                   "dir_n": 0, "dir_hit": 0, "bull_actuals": []}
               for k in _VOLUME_PRICE_ORDER}
    for e in entries:
        vp = e.get("volume_price") if isinstance(e.get("volume_price"), dict) else {}
        key = vp.get("label")
        if key not in buckets:
            key = "unknown"
        s = buckets[key]
        s["n"] += 1
        direction = e.get("verdict", "")
        if direction in ("bullish", "bearish", "neutral"):
            s[direction] += 1
        hv = (e.get("review") or {}).get("human_verdict")
        if hv in ("correct", "wrong"):
            s[hv] += 1
        ref = _price_ref(e)
        mc = ref.get("magnitude_check")
        if ref.get("available") and ref.get("window_complete") and isinstance(mc, dict):
            s["mag_n"] += 1
            if mc.get("in_range"):
                s["mag_in"] += 1
        mcx = ref.get("magnitude_check_excess")
        if ref.get("available") and ref.get("window_complete") and isinstance(mcx, dict):
            s["mag_x_n"] += 1
            if mcx.get("in_range"):
                s["mag_x_in"] += 1
        dm = ref.get("direction_match")
        if ref.get("available") and ref.get("window_complete") and isinstance(dm, bool):
            s["dir_n"] += 1
            if dm:
                s["dir_hit"] += 1
        if direction == "bullish" and ref.get("available") and ref.get("window_complete"):
            a = ref.get("change_pct")
            if isinstance(a, (int, float)):
                s["bull_actuals"].append(float(a))
    rows = []
    for key in _VOLUME_PRICE_ORDER:
        s = buckets[key]
        denom = s["correct"] + s["wrong"]
        ba = sorted(s["bull_actuals"])
        bn = len(ba)
        bull_med = round(ba[bn // 2] if bn % 2 else (ba[bn // 2 - 1] + ba[bn // 2]) / 2, 2) if bn else None
        rows.append({
            "key": key,
            "n": s["n"],
            "bullish": s["bullish"],
            "bearish": s["bearish"],
            "neutral": s["neutral"],
            "bullish_ratio": round(s["bullish"] / s["n"], 4) if s["n"] else None,
            "reviewed": denom,
            "hit_rate": round(s["correct"] / denom, 4) if denom else None,
            "mag_n": s["mag_n"],
            "in_range_rate": round(s["mag_in"] / s["mag_n"], 4) if s["mag_n"] else None,
            "excess_n": s["mag_x_n"],
            "excess_in_range_rate": round(s["mag_x_in"] / s["mag_x_n"], 4) if s["mag_x_n"] else None,
            "dir_n": s["dir_n"],
            "dir_hit_rate": round(s["dir_hit"] / s["dir_n"], 4) if s["dir_n"] else None,
            "bull_n": bn,
            "bull_actual_median_pct": bull_med,
        })
    return {"rows": rows}


_POSITION_BUCKET_ORDER = ("轻仓试探", "中仓", "重仓", "全仓", "unknown")


def _position_bucket(entry: dict) -> str:
    plan = entry.get("position_plan") if isinstance(entry.get("position_plan"), dict) else {}
    pct = plan.get("position_pct")
    if not isinstance(pct, (int, float)) or isinstance(pct, bool):
        return "unknown"
    if pct >= 70:
        return "全仓"
    if pct >= 50:
        return "重仓"
    if pct >= 25:
        return "中仓"
    return "轻仓试探"


def position_stats(entries: list) -> dict:
    """建议仓位档 × 战绩（2026-12 方案 A）：按建档时 position_plan.position_pct 分档。

    档位：轻仓试探(<25) / 中仓(25-49) / 重仓(50-69) / 全仓(≥70)；旧条目无 position_plan
    归 unknown 单列不回填。与 volume_stats 同纪律：命中率分母只含 correct+wrong；
    区间命中率只统计窗口走完且有 magnitude_check 的样本；附档内均仓位 / 均止损供校准。
    """
    entries = _active_entries(entries)
    buckets = {k: {"n": 0, "correct": 0, "wrong": 0, "mag_n": 0, "mag_in": 0,
                   "mag_x_n": 0, "mag_x_in": 0, "dir_n": 0, "dir_hit": 0,
                   "pos_sum": 0.0, "pos_n": 0, "stop_sum": 0.0, "stop_n": 0}
               for k in _POSITION_BUCKET_ORDER}
    for e in entries:
        s = buckets[_position_bucket(e)]
        s["n"] += 1
        plan = e.get("position_plan") if isinstance(e.get("position_plan"), dict) else {}
        for field, acc in (("position_pct", "pos"), ("stop_pct", "stop")):
            v = plan.get(field)
            if isinstance(v, (int, float)) and not isinstance(v, bool):
                s[acc + "_sum"] += float(v)
                s[acc + "_n"] += 1
        hv = (e.get("review") or {}).get("human_verdict")
        if hv in ("correct", "wrong"):
            s[hv] += 1
        ref = _price_ref(e)
        mc = ref.get("magnitude_check")
        if ref.get("available") and ref.get("window_complete") and isinstance(mc, dict):
            s["mag_n"] += 1
            if mc.get("in_range"):
                s["mag_in"] += 1
        mcx = ref.get("magnitude_check_excess")
        if ref.get("available") and ref.get("window_complete") and isinstance(mcx, dict):
            s["mag_x_n"] += 1
            if mcx.get("in_range"):
                s["mag_x_in"] += 1
        dm = ref.get("direction_match")
        if ref.get("available") and ref.get("window_complete") and isinstance(dm, bool):
            s["dir_n"] += 1
            if dm:
                s["dir_hit"] += 1
    rows = []
    for key in _POSITION_BUCKET_ORDER:
        s = buckets[key]
        denom = s["correct"] + s["wrong"]
        rows.append({
            "key": key,
            "n": s["n"],
            "reviewed": denom,
            "hit_rate": round(s["correct"] / denom, 4) if denom else None,
            "mag_n": s["mag_n"],
            "in_range_rate": round(s["mag_in"] / s["mag_n"], 4) if s["mag_n"] else None,
            "excess_n": s["mag_x_n"],
            "excess_in_range_rate": round(s["mag_x_in"] / s["mag_x_n"], 4) if s["mag_x_n"] else None,
            "dir_n": s["dir_n"],
            "dir_hit_rate": round(s["dir_hit"] / s["dir_n"], 4) if s["dir_n"] else None,
            "avg_position_pct": round(s["pos_sum"] / s["pos_n"], 1) if s["pos_n"] else None,
            "avg_stop_pct": round(s["stop_sum"] / s["stop_n"], 2) if s["stop_n"] else None,
        })
    return {"rows": rows}


def calibration(entries: list = None, path: str = VERDICT_LEDGER_PATH) -> dict:
    """概率校准统计：Brier 分数 + 可靠性分箱（只用已兑现样本，零编造）。

    p_hit      ↔ 人工裁决 correct=1 / wrong=0（inconclusive/unfermented/superseded 不进分母）
    p_big_move ↔ |实际涨跌| ≥ 大波动阈值（终局口径 3% / 旧短期口径 1%；需裁决窗走完且有行情；
                 mock 数据也计入但由 data_source 标记）
    样本为空时 brier=None：1-2 条样本算不出"校准"，不给虚假精度。
    """
    if entries is None:
        with _lock:
            entries = list(load_ledger(path)["entries"].values())
    entries = _active_entries(entries)

    hit_pairs, move_pairs = [], []
    for e in entries:
        probs = e.get("probabilities") or {}
        review = e.get("review") or {}
        hv = review.get("human_verdict")
        p_hit = probs.get("p_hit")
        if isinstance(p_hit, (int, float)) and not isinstance(p_hit, bool) \
                and hv in ("correct", "wrong"):
            hit_pairs.append((float(p_hit), 1.0 if hv == "correct" else 0.0))
        p_big = probs.get("p_big_move")
        ref = _price_ref(e)
        big_move_pct = (_BIG_MOVE_PCT_TERMINAL if _caliber(e) == CALIBER_TERMINAL
                        else _BIG_MOVE_PCT_REACTION_V1)
        if (isinstance(p_big, (int, float)) and not isinstance(p_big, bool)
                and ref.get("available") and ref.get("window_complete")
                and ref.get("change_pct") is not None):
            try:
                change = float(ref["change_pct"])
            except (TypeError, ValueError):
                continue
            move_pairs.append((float(p_big), 1.0 if abs(change) >= big_move_pct else 0.0))

    def _brier(pairs):
        if not pairs:
            return None
        return round(sum((p - y) ** 2 for p, y in pairs) / len(pairs), 4)

    def _bins(pairs, edges=(0.0, 0.2, 0.4, 0.6, 0.8, 1.01)):
        out = []
        for lo, hi in zip(edges[:-1], edges[1:]):
            sel = [(p, y) for p, y in pairs if lo <= p < hi]
            if not sel:
                continue
            out.append({
                "range": f"{lo:.1f}-{min(hi, 1.0):.1f}",
                "n": len(sel),
                "mean_pred": round(sum(p for p, _ in sel) / len(sel), 3),
                "observed_rate": round(sum(y for _, y in sel) / len(sel), 3),
            })
        return out

    return {
        "n_hit": len(hit_pairs),
        "brier_hit": _brier(hit_pairs),
        "reliability_hit": _bins(hit_pairs),
        "n_move": len(move_pairs),
        "brier_move": _brier(move_pairs),
        "reliability_move": _bins(move_pairs),
        "note": "Brier 越低越好（0=完美，0.25=全猜 0.5）；无样本为 None，不做校准结论",
    }


# ---------------------------------------------------------------------------
# 同一份资料去重：精确指纹 + 内容 shingle 包含度（对标题/网页样板不敏感）
# ---------------------------------------------------------------------------

_SHINGLE_K = 10
_SHINGLE_CAP = 48
_DUP_CONTAINMENT = 0.55


def _norm_text(text: str) -> str:
    return "".join((text or "").split()).lower()


def _news_fingerprint(text: str) -> str:
    norm = _norm_text(text)
    return hashlib.sha1(norm.encode("utf-8")).hexdigest()[:16] if norm else ""


def _news_shingles(text: str, cap=_SHINGLE_CAP) -> list:
    """内容 10-gram 的 min-hash 采样：与位置无关，同一资料加了标题/样板仍可匹配。

    cap 是台账存储的采样上限；传 None 取全集（信息减法层批次比对用，
    长样板变体在采样下会稀释包含度，比对不该受存储优化拖累）。
    """
    norm = _norm_text(text)
    if len(norm) < _SHINGLE_K:
        return []
    grams = {hashlib.sha1(norm[i:i + _SHINGLE_K].encode("utf-8")).hexdigest()[:10]
             for i in range(len(norm) - _SHINGLE_K + 1)}
    return sorted(grams)[:cap]


def news_shingles(text: str, cap=_SHINGLE_CAP) -> list:
    """公共包装：内容 shingle 采样（与台账同口径）。"""
    return _news_shingles(text, cap)


def shingle_containment(a: list, b: list) -> float:
    """公共包装：shingle 包含度 |A∩B|/min(|A|,|B|)，空集 → 0（无证据 ≠ 重复）。"""
    return len(set(a) & set(b)) / min(len(a), len(b)) if a and b else 0.0


def _same_material(entry: dict, fingerprint: str, shingles: list, excerpt: str) -> bool:
    """同一份资料判定：精确指纹 > shingle 包含度 > 旧条目摘要完全一致。"""
    if fingerprint and entry.get("news_fingerprint") == fingerprint:
        return True
    old_sh = entry.get("news_shingles") or []
    if shingles and old_sh:
        inter = len(set(shingles) & set(old_sh))
        if inter / min(len(shingles), len(old_sh)) >= _DUP_CONTAINMENT:
            return True
    # 旧条目无指纹/shingle：退回摘要精确匹配（只抓完全相同的粘贴）
    return bool(excerpt) and entry.get("news_excerpt") == excerpt


def find_similar_verdicts(event_type: str, target_name: str = "", news_text: str = "",
                          limit: int = 3, path: str = VERDICT_LEDGER_PATH) -> list:
    """从台账找同类历史研判做佐证（零编造：只回真实建档 + 行情快照 + 人工裁决）。

    匹配口径：同 event_type（other 太泛，跳过）；排除同一份资料（指纹/shingle/摘要）；
    同标的优先、有实际行情或已裁决的优先（实证价值高），按创建时间倒序兜底。
    返回 cases：每条含预测幅度/实际幅度/数据来源/裁决/窗口是否走完，供 LLM 校准与前端展示。
    台账为空或无同类 → 返回 []（诚实：不编造历史样本）。
    """
    et = (event_type or "").strip()
    if not et or et == "other":
        return []
    fingerprint = _news_fingerprint(news_text)
    shingles = _news_shingles(news_text)
    excerpt = (news_text or "")[:300]
    target = (target_name or "").strip()

    with _lock:
        entries = list(load_ledger(path)["entries"].values())

    scored = []
    for e in _active_entries(entries):
        mat = e.get("materiality") or {}
        if (mat.get("event_type") or "") != et:
            continue
        if _same_material(e, fingerprint, shingles, excerpt):
            continue
        ref = _price_ref(e)
        review = e.get("review") or {}
        actual = ref.get("change_pct") if ref.get("available") else None
        # 排序权重：同口径 + 同标的 + 有实证行情 + 已裁决 + 裁决窗走完
        score = 0
        if _caliber(e) == CALIBER_TERMINAL:
            score += 5
        if target and (e.get("target_name") or "") == target:
            score += 4
        if actual is not None:
            score += 3
        if review.get("human_verdict") in REVIEW_ENUM:
            score += 2
        if ref.get("window_complete"):
            score += 1
        imp = e.get("star50_impact") or {}
        scored.append((score, e.get("created_at", ""), {
            "id": e.get("id", ""),
            "created_at": (e.get("created_at", "") or "")[:10],
            "event_type": et,
            "caliber": _caliber(e),
            "target_name": e.get("target_name", ""),
            "verdict": e.get("verdict", ""),
            "news_excerpt": (e.get("news_excerpt", "") or "")[:60],
            "predicted_pct": imp.get("magnitude_pct"),
            "actual_pct": actual,
            "data_source": ref.get("data_source", ""),
            "window_complete": bool(ref.get("window_complete")),
            "human_verdict": review.get("human_verdict", ""),
        }))
    scored.sort(key=lambda x: (x[0], x[1]), reverse=True)
    cases = [c for _, _, c in scored]
    return cases[:limit] if limit else cases


def _base_rate_stats(entries: list, et: str, fingerprint: str, shingles: list,
                      excerpt: str, min_resolved: int) -> dict:
    """单一口径的同类基率统计（内部用；行情快照按口径取）。"""
    n_total = n_resolved = n_correct = n_actual = n_actual_mock = 0
    pred_abs, act_abs = [], []
    for e in _active_entries(entries):
        if ((e.get("materiality") or {}).get("event_type") or "") != et:
            continue
        if _same_material(e, fingerprint, shingles, excerpt):
            continue
        n_total += 1
        hv = (e.get("review") or {}).get("human_verdict")
        if hv in ("correct", "wrong"):
            n_resolved += 1
            n_correct += 1 if hv == "correct" else 0
        ref = _price_ref(e)
        if not (ref.get("available") and ref.get("window_complete")
                and ref.get("change_pct") is not None):
            continue
        try:
            act_abs.append(abs(float(ref["change_pct"])))
        except (TypeError, ValueError):
            continue
        n_actual += 1
        if ref.get("data_source") == "mock":
            n_actual_mock += 1
        mag = (e.get("star50_impact") or {}).get("magnitude_pct")
        if isinstance(mag, (list, tuple)) and len(mag) == 2:
            try:
                pred_abs.append(abs((float(mag[0]) + float(mag[1])) / 2.0))
            except (TypeError, ValueError):
                pass

    return {
        "n_total": n_total,
        "n_resolved": n_resolved,
        "hit_rate": round(n_correct / n_resolved, 4) if n_resolved else None,
        "n_actual": n_actual,
        "n_actual_mock": n_actual_mock,
        "median_pred_abs_pct": round(statistics.median(pred_abs), 2) if pred_abs else None,
        "median_actual_abs_pct": round(statistics.median(act_abs), 2) if act_abs else None,
        "reliable": n_resolved >= min_resolved,
        "min_resolved": min_resolved,
    }


def base_rate(event_type: str, news_text: str = "", min_resolved: int = 3,
              path: str = VERDICT_LEDGER_PATH) -> dict:
    """同类事件基率（台账实证，零编造）：命中率 / 幅度中位数 / 样本量，**按口径分列**。

    口径与 find_similar_verdicts 一致（同 event_type、other 跳过、排除同一份资料），
    但不截断 limit——基率要全量统计，不是取 3 条样本。
    命中率只用 correct/wrong；幅度只用裁决窗走完且有实际行情的样本（mock 单列计数）。
    resolved < min_resolved → reliable=False，调用方须诚实标“暂无可靠基率”。
    顶层只给跨口径可比的计数与方向命中率；幅度中位跨口径不可比 → 只在 by_caliber 里给。
    """
    et = (event_type or "").strip()
    if not et or et == "other":
        return {"event_type": et, "n_total": 0, "n_resolved": 0, "reliable": False,
                "min_resolved": min_resolved, "by_caliber": {}}
    fingerprint = _news_fingerprint(news_text)
    shingles = _news_shingles(news_text)
    excerpt = (news_text or "")[:300]

    with _lock:
        entries = list(load_ledger(path)["entries"].values())

    by_caliber = {cal: _base_rate_stats([e for e in entries if _caliber(e) == cal],
                                        et, fingerprint, shingles, excerpt, min_resolved)
                  for cal in _CALIBERS}
    overall = _base_rate_stats(entries, et, fingerprint, shingles, excerpt, min_resolved)

    return {
        "event_type": et,
        "n_total": overall["n_total"],
        "n_resolved": overall["n_resolved"],
        "hit_rate": overall["hit_rate"],
        "n_actual": overall["n_actual"],
        "n_actual_mock": overall["n_actual_mock"],
        # 幅度量级跨口径不可比（旧短期窗 vs 终局累计）→ 顶层不给，读 by_caliber
        "median_pred_abs_pct": None,
        "median_actual_abs_pct": None,
        "reliable": overall["reliable"],
        "min_resolved": min_resolved,
        "by_caliber": by_caliber,
        "note": "幅度中位按口径分列（by_caliber.terminal / by_caliber.reaction_v1），不跨口径混算",
    }


def find_active_related(news_text: str = "",
                        limit: int = 5, path: str = VERDICT_LEDGER_PATH) -> list:
    """找观察期内的全部在途研判，供新事件分析时注入前情（事件链）。

    不做规则预筛：在途台账本就小（只重大新闻建档+去重），全量注入（上限 limit），
    相关性交给 LLM 判（主题相关但措辞/类型/标的不同的事件也能被看到，
    无关的判 independent 或 null 兜底）。
    排除：已裁决、创建超 180 天（与终局窗上限对齐，旧 60 天会把仍在终局观察期的事件误剔）、
    同一份资料（去重层已处理）。按创建时间倒序。
    """
    fingerprint = _news_fingerprint(news_text)
    shingles = _news_shingles(news_text)
    excerpt = (news_text or "")[:300]
    cutoff = (date.today() - timedelta(days=180)).strftime("%Y-%m-%d")

    with _lock:
        entries = list(load_ledger(path)["entries"].values())

    today = date.today().strftime("%Y-%m-%d")
    matched = []
    for e in _active_entries(entries):
        if e.get("review"):
            continue
        created = (e.get("created_at") or "")[:10]
        if not created or created < cutoff:
            continue
        if _same_material(e, fingerprint, shingles, excerpt):
            continue
        imp = e.get("star50_impact") or {}
        cal = _caliber(e)
        matched.append({
            "id": e.get("id", ""),
            "created_at": created,
            "topic": e.get("topic", ""),
            "news_excerpt": (e.get("news_excerpt", "") or "")[:60],
            "verdict": e.get("verdict", ""),
            "verdict_grade": e.get("verdict_grade", ""),
            "target_name": e.get("target_name", ""),
            "predicted_pct": imp.get("magnitude_pct"),
            "caliber": cal,
            "due_at": e.get("due_at", ""),
            "days_left": days_left(e, today),
            "ferment_due_at": e.get("ferment_due_at", ""),
            "terminal_due_at": e.get("ferment_due_at", "") if cal == CALIBER_TERMINAL else "",
            "next_node": e.get("next_node"),
            # 事件链 × 量/仓位（2026-12）：前情建档时的量价定性与建议仓位，供 prompt 判断量能是否延续
            "volume_price_label": ((e.get("volume_price") or {}).get("label")
                                   if isinstance(e.get("volume_price"), dict) else None),
            "position_pct": _suggested_position_pct(e),
        })
    matched.sort(key=lambda c: c["created_at"], reverse=True)
    return matched[:limit] if limit else matched


def _suggested_position_pct(entry: dict) -> int:
    """条目已建议仓位：优先读建档 position_plan 快照；旧条目回退强度×置信度旧公式。"""
    from financial_rag.shared.calibration import (
        POSITION_DOWN_REGIME_CAP_PCT, POSITION_FULL_PCT, POSITION_MIN_PCT, POSITION_STEP_PCT,
    )
    plan = entry.get("position_plan") if isinstance(entry.get("position_plan"), dict) else None
    raw_pos = plan.get("position_pct") if plan else None
    if isinstance(raw_pos, (int, float)) and not isinstance(raw_pos, bool):
        return int(raw_pos)
    gf = {"major": 1.0, "moderate": 0.5, "minor": 0.25}.get(entry.get("verdict_grade") or "", 0.5)
    cf = {"high": 1.0, "medium": 0.7, "low": 0.4}.get(
        (entry.get("confidence") or "").strip().lower(), 0.7)
    raw = POSITION_FULL_PCT * gf * cf
    cap = (POSITION_DOWN_REGIME_CAP_PCT if entry.get("market_regime") == "down"
           else POSITION_FULL_PCT)
    return max(POSITION_MIN_PCT, min(cap, int(raw / POSITION_STEP_PCT + 0.5) * POSITION_STEP_PCT))


def chain_position_context(related_verdict_id: str = "",
                           path: str = VERDICT_LEDGER_PATH) -> dict:
    """事件链在途仓位上下文（2026-12）：沿 chain / chain_links 的 reinforce/weaken/override
    边找同链在途条目并汇总建议仓位（independent 不入边、不计入链仓位）。

    只统计在途未裁决条目（_active_entries 排除废弃/黑天鹅/熔断，且 review 为空），
    用于新研判的链内仓位比例推荐（已有仓位 vs 链上限 → 本次增量）。
    返回 found / entries / count / existing_position_pct；找不到关联条或已闭环 → found=False。
    """
    if not related_verdict_id:
        return {"found": False, "entries": [], "count": 0, "existing_position_pct": 0}
    with _lock:
        all_entries = dict(load_ledger(path)["entries"])
    active = {e.get("id"): e for e in _active_entries(list(all_entries.values()))
              if e.get("id") and not e.get("review")}
    if related_verdict_id not in active:
        return {"found": False, "entries": [], "count": 0, "existing_position_pct": 0}
    adjacency = {eid: set() for eid in active}
    for eid, e in active.items():
        ch = e.get("chain") if isinstance(e.get("chain"), dict) else {}
        rid = ch.get("related_verdict_id")
        rel = str(ch.get("relation") or "").strip().lower()
        if rel in ("reinforce", "weaken", "override") and rid in active and rid != eid:
            adjacency[eid].add(rid)
            adjacency[rid].add(eid)
        for link in (e.get("chain_links") or []):
            lid = link.get("id") if isinstance(link, dict) else None
            lrel = str(link.get("relation") or "").strip().lower() if isinstance(link, dict) else ""
            if lrel in ("reinforce", "weaken", "override") and lid in active and lid != eid:
                adjacency[eid].add(lid)
                adjacency[lid].add(eid)
    seen = set()
    stack = [related_verdict_id]
    while stack:
        cur = stack.pop()
        if cur in seen:
            continue
        seen.add(cur)
        stack.extend(adjacency.get(cur, ()))
    members = sorted((active[i] for i in seen), key=lambda x: x.get("created_at") or "")
    total = sum(_suggested_position_pct(e) for e in members)
    return {
        "found": True,
        "entries": [{
            "id": e.get("id", ""),
            "created_at": (e.get("created_at") or "")[:10],
            "topic": (e.get("topic") or "")[:30],
            "verdict": e.get("verdict", ""),
            "verdict_grade": e.get("verdict_grade", ""),
            "position_pct": _suggested_position_pct(e),
        } for e in members],
        "count": len(members),
        "existing_position_pct": total,
    }


def recent_major_negatives(news_text: str = "", days: int = None, limit: int = 3,
                          path: str = VERDICT_LEDGER_PATH) -> list:
    """找近 days 自然日内的重大利空建档（含已裁决），供大利好后系统侧对冲防备。

    大利空后没多久出现的大利好，疑似把存货利好放出对冲利空（2026-12 用户追加）；
    不靠 LLM 自觉，由台账交叉核验。排除：已废弃、同一份资料（去重已处理）；
    按建档时间倒序，返回摘要列表。
    """
    days = RECENT_NEGATIVE_HEDGE_DAYS if days is None else days
    fingerprint = _news_fingerprint(news_text)
    shingles = _news_shingles(news_text)
    excerpt = (news_text or "")[:300]
    cutoff = (date.today() - timedelta(days=days)).strftime("%Y-%m-%d")
    with _lock:
        entries = list(load_ledger(path)["entries"].values())
    matched = []
    for e in entries:
        if e.get("deprecated"):
            continue
        if e.get("verdict") != "bearish" or e.get("verdict_grade") != "major":
            continue
        created = (e.get("created_at") or "")[:10]
        if not created or created < cutoff:
            continue
        if _same_material(e, fingerprint, shingles, excerpt):
            continue
        matched.append({
            "id": e.get("id", ""),
            "created_at": created,
            "topic": e.get("topic", ""),
            "news_excerpt": (e.get("news_excerpt", "") or "")[:60],
            "verdict_grade": e.get("verdict_grade", ""),
            "predicted_pct": (e.get("star50_impact") or {}).get("magnitude_pct"),
        })
    matched.sort(key=lambda c: (c["created_at"], c["id"]), reverse=True)
    return matched[:limit] if limit else matched


def apply_recent_negative_hedge(structured: dict, negatives: list) -> bool:
    """大利空后短期大利好：系统侧确定性对冲标记（原地写 structured["news_meta"]）。

    仅当本条为大利好（verdict=bullish 且 verdict_grade=major）且近 days 内有重大利空时生效：
    强制 hedge_level=strong、hedge_type=counter_negative（原为托市/both 则 both），
    hedge_evidence 追加系统检测依据（保留 LLM 原有依据）；系统交叉核验不靠 LLM 自觉。
    返回是否命中；只降权（折扣×0.6）/机器不判方向对错，不翻转方向。
    """
    if not isinstance(structured, dict) or not negatives:
        return False
    if structured.get("verdict") != "bullish" or structured.get("verdict_grade") != "major":
        return False
    top = negatives[0]
    nm = structured.get("news_meta")
    if not isinstance(nm, dict):
        nm = {}
        structured["news_meta"] = nm
    try:
        d0 = date.fromisoformat((top.get("created_at") or "")[:10])
        age = max(0, (date.today() - d0).days)
    except ValueError:
        age = None
    age_s = f"前 {age} 天" if isinstance(age, int) else "近期"
    topic = (top.get("topic") or top.get("news_excerpt") or "").strip()[:30]
    ev = (f"系统检测：台账{'「' + topic + '」' if topic else ''}（id={top.get('id', '')}）"
          f"{age_s}内为重大利空，本条大利好紧随其后，疑似存货利好对冲利空")
    prev_ev = nm.get("hedge_evidence") if isinstance(nm.get("hedge_evidence"), str) else ""
    if prev_ev.strip():
        nm["hedge_evidence"] = (prev_ev.strip()[:80] + "；" + ev)[:160] if ev not in prev_ev else prev_ev.strip()[:160]
    else:
        nm["hedge_evidence"] = ev[:160]
    nm["hedge_level"] = "strong"
    nm["hedge_type"] = "both" if nm.get("hedge_type") in ("market_stimulus", "both") else "counter_negative"
    return True


# ---------------------------------------------------------------------------
# v3 单事件链模型（2026-12）：不再跨事件合成链级目标带
# ---------------------------------------------------------------------------
# 每条研判是独立事件影响段，只按自身窗口/锚点/幅度画自己的预测带（展示层按单条口径
# anchorOf/targetOf 计算，不再有服务端链级 chain_plan）；chain_relation（接前情/原因/
# combined_view）仅保留为纯文字说明，不参与计算/分组；黑天鹅/熔断/链起点派生见
# _compute_guards，人工黑天鹅标记见 mark_black_swan。




# ---------------------------------------------------------------------------
# 建档 / 裁决 / 改窗口 / 行情快照
# ---------------------------------------------------------------------------

def _apply_chain(data: dict, entry: dict, chain_relation: dict, created_at: str) -> None:
    """事件链落盘（须在 _lock 内调用）：新条目记前情，被关联条目追加反向链接。

    软错：relation 非法/目标不存在/自关联 → 丢弃 chain 不阻断建档。
    override 不自动关闭旧条目：机器给证据，人裁决 superseded。
    正向 chain 与反向 chain_links 同生同灭：清空/换链/软错丢弃都必须先摘旧反向链接，
    否则重析未给链关系时会留下孤儿反向链接，把已解除的关联继续画进事件链。
    """
    old_rid = (entry.get("chain") or {}).get("related_verdict_id")
    entry["chain"] = None

    # 先解析新链（软错一律降级为 rid=""，不阻断建档）
    rel = rid = reason = ""
    target = None
    if isinstance(chain_relation, dict) and chain_relation:
        rel = chain_relation.get("relation", "")
        rid = chain_relation.get("related_verdict_id", "")
        reason = chain_relation.get("reason", "")
        if rel not in _CHAIN_RELATION_ENUM or not rid or rid == entry.get("id"):
            logger.warning(f"[Verdict] 事件链关联无效（relation={rel!r}, id={rid!r}），已丢弃")
            rid = ""
        else:
            target = data["entries"].get(rid)
            if not target:
                logger.warning(f"[Verdict] 事件链目标不存在: {rid}，已丢弃关联")
                rid = ""

    # 摘旧反向链接：换链或清空都要做，不能只在「成功建立新链」时才做
    if old_rid and old_rid != rid:
        old_target = data["entries"].get(old_rid)
        if old_target:
            old_target["chain_links"] = [l for l in (old_target.get("chain_links") or [])
                                         if l.get("id") != entry.get("id")]
    if not rid:
        return

    entry["chain"] = {
        "related_verdict_id": rid,
        "relation": rel,
        "reason": reason,
        "combined_view": chain_relation.get("combined_view", ""),
    }
    # 反向链接带上 reason：前端故事线连接段靠它显示关联理由（旧数据无此字段则缺席）
    links = list(target.get("chain_links") or [])
    mine = next((l for l in links if l.get("id") == entry.get("id")), None)
    if mine is None:
        links.append({"id": entry.get("id"), "relation": rel,
                      "reason": reason, "created_at": created_at})
    else:
        mine["relation"] = rel
        mine["reason"] = reason
    target["chain_links"] = links


def link_chain(verdict_id: str, related_verdict_id: str, relation: str,
               reason: str = "", path: str = VERDICT_LEDGER_PATH) -> dict:
    """人工关联事件链（机器漏连时人补上）：写前向 chain + 目标反向链接。

    复用 _apply_chain（换链先摘旧反向链接）。非法枚举/自关联/目标不存在抛 ValueError；
    本条不存在返回 {}。已裁决条目也可关联（链是观测事实，不影响命中率）。
    """
    if relation not in _CHAIN_RELATION_ENUM:
        raise ValueError(f"非法关系: {relation!r}（须为 reinforce/weaken/override/independent）")
    if not related_verdict_id or related_verdict_id == verdict_id:
        raise ValueError("关联目标不能为空或自关联")
    with _lock:
        data = load_ledger(path)
        entry = data["entries"].get(verdict_id)
        if not entry:
            return {}
        if related_verdict_id not in data["entries"]:
            raise ValueError(f"关联目标不存在: {related_verdict_id}")
        _apply_chain(data, entry,
                     {"related_verdict_id": related_verdict_id, "relation": relation,
                      "reason": reason, "combined_view": ""},
                     datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
        _save_ledger(data, path)
    logger.info(f"[Verdict] 人工链关联: {verdict_id} → {related_verdict_id} ({relation})")
    return _decorate_with_ledger(entry, data)


def unlink_chain(verdict_id: str, path: str = VERDICT_LEDGER_PATH) -> dict:
    """人工解除事件链：清本条 chain，并从目标摘掉反向链接。条目不存在返回 {}。"""
    with _lock:
        data = load_ledger(path)
        entry = data["entries"].get(verdict_id)
        if not entry:
            return {}
        old_rid = (entry.get("chain") or {}).get("related_verdict_id")
        if old_rid:
            target = data["entries"].get(old_rid)
            if target:
                target["chain_links"] = [l for l in (target.get("chain_links") or [])
                                         if l.get("id") != verdict_id]
        entry["chain"] = None
        _save_ledger(data, path)
    logger.info(f"[Verdict] 人工解除链关联: {verdict_id}")
    return _decorate_with_ledger(entry, data)


def deprecate(verdict_id: str, reason: str = "",
              path: str = VERDICT_LEDGER_PATH) -> dict:
    """废弃一条研判（人工数据治理）：记录与证据原样保留，只打 deprecated 标记。

    废弃后派生状态为 deprecated：不进 summarize 与所有分项统计（命中率/校准/幅度/
    里程碑/手段/地域/行情分档/买卖点）、不自动补行情与机器裁断、不注入同类历史佐证
    与在途前情、不参与同资料去重；可 restore 恢复。记录不存在返回 {}。
    """
    with _lock:
        data = load_ledger(path)
        entry = data["entries"].get(verdict_id)
        if not entry:
            return {}
        entry["deprecated"] = {
            "deprecated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "reason": (reason or "").strip()[:200],
        }
        _save_ledger(data, path)
    logger.info(f"[Verdict] 废弃研判: {verdict_id} {reason!r}")
    return _decorate_with_ledger(entry, data)


def restore(verdict_id: str, path: str = VERDICT_LEDGER_PATH) -> dict:
    """恢复被废弃的研判：摘掉 deprecated 标记，恢复后重新进入统计与裁断流程。"""
    with _lock:
        data = load_ledger(path)
        entry = data["entries"].get(verdict_id)
        if not entry:
            return {}
        if entry.pop("deprecated", None) is not None:
            _save_ledger(data, path)
    logger.info(f"[Verdict] 恢复废弃研判: {verdict_id}")
    return _decorate_with_ledger(entry, data)


def mark_black_swan(verdict_id: str, reason: str = "",
                    path: str = VERDICT_LEDGER_PATH) -> dict:
    """人工标记黑天鹅（全球性/全行业系统性冲击，人工兜底 LLM 漏判）。

    写 entry["black_swan"]（source="human"）；熔断保护范围（在途重叠 + 熔断期内条目
    标 circuit_breaker）不落盘，由读取时 _compute_guards 按全量台账实时派生。
    黑天鹅本身不开启链、不进任何统计、不自动裁断/注入分析；可 unmark_black_swan 恢复。
    记录不存在返回 {}。
    """
    with _lock:
        data = load_ledger(path)
        entry = data["entries"].get(verdict_id)
        if not entry:
            return {}
        entry["black_swan"] = {
            "is_black_swan": True,
            "reason": (reason or "").strip()[:200],
            "source": "human",
            "marked_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        }
        _save_ledger(data, path)
    logger.info(f"[Verdict] 人工标记黑天鹅: {verdict_id} {reason!r}")
    return _decorate_with_ledger(entry, data)


def unmark_black_swan(verdict_id: str, path: str = VERDICT_LEDGER_PATH) -> dict:
    """取消黑天鹅标记（人工误标恢复）：摘掉 black_swan，熔断派生下次读取重算。"""
    with _lock:
        data = load_ledger(path)
        entry = data["entries"].get(verdict_id)
        if not entry:
            return {}
        if entry.pop("black_swan", None) is not None:
            _save_ledger(data, path)
    logger.info(f"[Verdict] 取消黑天鹅标记: {verdict_id}")
    return _decorate_with_ledger(entry, data)


def _position_plan_snapshot(plan) -> dict | None:
    """建议仓位快照归一（2026-12 方案 A）：只落 ok=True 的完整计划，缺失/异常存 None。"""
    if not isinstance(plan, dict) or plan.get("ok") is not True:
        return None
    keys = ("ok", "direction", "side", "anchor_price", "anchor_date", "anchor_source",
            "target_price", "target_pct", "far_pct", "stop_price", "stop_pct", "stop_basis",
            "position_pct", "tier", "cap_pct", "down_regime_capped", "base_soft_cap",
            "risk_position_pct", "risk_budget_pct", "grade", "confidence",
            "modifiers", "chain_position", "degraded", "degraded_reason")
    snap = {k: plan.get(k) for k in keys}
    snap["factors"] = plan.get("factors") if isinstance(plan.get("factors"), dict) else {}
    return snap


def record(session_id: str, topic: str, news_text: str, structured: dict,
           assessment: str = "", confidence: str = "", analysis_path: str = "",
           entities: dict = None, materiality: dict = None,
           judgment_trace: dict = None, source_region: str = "domestic",
           market_regime: str = "", volume_price: dict = None,
           position_plan: dict = None, model: str = "",
           path: str = VERDICT_LEDGER_PATH) -> dict:
    """新闻研判建档。verification 缺失时补诚实默认（不编造口径）。

    科创50 温度与重大性一并落盘，供复盘时对照「当时预期幅度 vs 实际」。
    终局口径（2026-12）：新条目一律 caliber=terminal——预测与裁决锚定终局结算窗
    （fermentation，固定 30 自然日，缺失补默认）；verification 降为过程观察窗。
    事件链：chain_relation 指向在途前情，非法关联丢弃不阻断建档。
    黑天鹅（v3）：structured.black_swan.is_black_swan 为真时落 black_swan 标记（source=llm）。
    精准留痕（2026-12-29）：model + prompt_hash（NEWS_ASSESSMENT_SYSTEM md5 前 12 位）
    落盘——改 prompt / 换模型前后的战绩可按版本分桶；无 LLM 路径/旧条目记 unknown。
    """
    from financial_rag.judge.analysis_contract import _default_verification, _default_fermentation

    # 精准留痕（2026-12-29）：判定模型 + prompt 版本指纹——按版本分桶战绩不混锅
    from financial_rag.prompts.assessment import NEWS_ASSESSMENT_SYSTEM
    prompt_hash = hashlib.md5(NEWS_ASSESSMENT_SYSTEM.encode("utf-8")).hexdigest()[:12]
    model_name = (model or "").strip()[:64] or "unknown"

    structured = structured or {}
    # 新闻来源地域归一：只认 domestic/international，其余（含旧条目空值）归 unlabeled
    region = source_region if source_region in ("domestic", "international") else "unlabeled"
    # 建档时行情分档归一：只认 up/range/down，其余（含旧调用缺省）归 unknown
    regime = market_regime if market_regime in ("up", "range", "down") else "unknown"
    # 建档时量价定性快照归一（2026-12-29）：只认真实 feed 且可用的快照，存精简字段；
    # mock/缺席存 None（旧条目无此字段归 unknown 分桶，不回填不编造）
    vp_snap = None
    if (isinstance(volume_price, dict) and volume_price.get("available")
            and volume_price.get("data_source") == "user_feed"):
        vp_snap = {
            "label": volume_price.get("label"),
            "volume_trend": volume_price.get("volume_trend"),
            "price_dir": volume_price.get("price_dir"),
            "volume_ratio_pct": volume_price.get("volume_ratio_pct"),
            "price_change_pct": volume_price.get("price_change_pct"),
        }
    verification = structured.get("verification")
    if not isinstance(verification, dict) or not verification:
        verification = _default_verification()
    verification = dict(verification)

    # 发酵窗：只有重大新闻才建档，缺失时补诚实默认（不编造兑现判据）
    fermentation = structured.get("fermentation")
    if not isinstance(fermentation, dict) or not fermentation:
        fermentation = _default_fermentation()
    fermentation = dict(fermentation)

    # 标的：LLM 给的 target 优先，否则取抽取到的首个公司名
    target_name = (verification.get("target") or "").strip()
    if not target_name:
        companies = (entities or {}).get("companies") or []
        if companies:
            first = companies[0]
            target_name = (first.get("name", "") if isinstance(first, dict) else str(first)).strip()
    ts_code, market = resolve_target(target_name)

    created_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    # 信息时效（2026-12 反提线木偶）：事件实际发生早于建档 → 窗口从事件日起锚（旧闻不吃完整冷静期）；
    # 解析不出/未来/超上限 → 维持建档日起锚（旧行为不变）
    news_meta = structured.get("news_meta") if isinstance(structured.get("news_meta"), dict) else None
    anchor_date = created_at[:10]
    event_age = news_meta.get("event_age_days") if news_meta else None
    if (isinstance(event_age, int) and not isinstance(event_age, bool)
            and 0 < event_age <= _EVENT_ANCHOR_MAX_AGE_DAYS):
        anchor_date = (_parse_dt(created_at) - timedelta(days=event_age)).strftime("%Y-%m-%d")
    calendar = _trading_calendar_safe()
    due_at, is_estimate = compute_due(anchor_date, verification, calendar=calendar)
    ferment_due_at, ferment_is_estimate = compute_due(
        anchor_date, fermentation, calendar=calendar, max_days=_TERMINAL_MAX_DAYS)
    verdict_id = f"vd_{datetime.now().strftime('%Y%m%d%H%M%S')}_{uuid.uuid4().hex[:6]}"
    fingerprint = _news_fingerprint(news_text)
    shingles = _news_shingles(news_text)
    excerpt = (news_text or "")[:300]
    # 黑天鹅（v3）：LLM 判定全球性/全行业系统性冲击 → 落 black_swan 标记；
    # 熔断保护与统计排除均由读取时派生（不落盘派生字段）
    _bsw = structured.get("black_swan")
    black_swan = None
    if isinstance(_bsw, dict) and _bsw.get("is_black_swan"):
        black_swan = {
            "is_black_swan": True,
            "reason": str(_bsw.get("reason") or "").strip()[:200],
            "source": "llm",
            "marked_at": created_at,
        }

    entry = {
        "id": verdict_id,
        "caliber": CALIBER_TERMINAL,
        "session_id": session_id or "",
        "created_at": created_at,
        "topic": (topic or "")[:50],
        "news_excerpt": excerpt,
        "news_fingerprint": fingerprint,
        "news_shingles": shingles,
        # 信息时效与来源（2026-12 反提线木偶）：LLM 核验的事件时间线/新鲜度/来源层级/事实类型；
        # window_anchor_date 是窗口起锚日（事件发生日，未回拨时=建档日），行情基准与之对齐
        "window_anchor_date": anchor_date,
        "news_meta": news_meta,
        "verdict": structured.get("verdict") or assessment or "",
        "verdict_grade": structured.get("verdict_grade", ""),
        "confidence": confidence or structured.get("confidence", ""),
        "verdict_reasoning": structured.get("verdict_reasoning", ""),
        "reasoning_plan": structured.get("reasoning_plan", ""),
        "analysis_path": analysis_path or "",
        # 精准留痕（2026-12-29）：判定模型 + prompt 版本指纹（按版本分桶复盘）
        "model": model_name,
        "prompt_hash": prompt_hash,
        "degraded": bool(structured.get("degraded")),
        "verification": verification,
        "target_name": target_name,
        "ts_code": ts_code,
        "market": market,
        "due_at": due_at,
        "due_is_estimate": is_estimate,
        "price_ref": None,
        # 双阶段观察：发酵窗（中期兑现）独立到期日与行情快照位
        "fermentation": fermentation,
        "ferment_due_at": ferment_due_at,
        "ferment_due_is_estimate": ferment_is_estimate,
        "ferment_price_ref": None,
        "review": None,
        "window_edited": False,
        # 自研评判：指数温度（非实测，影响面分档）+ 重大性得分 + 下一个节点
        "star50_impact": structured.get("star50_impact"),
        "materiality": materiality or None,
        # 手段明细落盘（2026-12）：权重/各手段得分/幅度流水线，供事后按手段切分战绩
        "judgment_trace": judgment_trace or None,
        # 新闻来源地域（2026-12）：国内/国际，供分地域战绩对比量化国内利好偏向
        "source_region": region,
        # 建档时行情分档（2026-12-14）：up/range/down/unknown，供下跌仓位封顶与分行情战绩
        "market_regime": regime,
        # 建档时量价定性快照（2026-12-29）：放量上攻/缩量阴跌…，供分能量桶战绩校准
        "volume_price": vp_snap,
        # 建档时建议仓位快照（2026-12 方案 A）：ATR 止损 + 风险预算 + 量能/K线修正，
        # 供复盘按仓位档分桶校准与结算对账（旧条目无此字段，不补造）
        "position_plan": _position_plan_snapshot(position_plan),
        # 单边上涨市的回调vs反转判别（LLM 输出软校验）；2026-12-15 硬兜底：
        # 仅 up 市利空/回调信号保留，其他行情或利好/中性强制 null（不污染 tv_hit_rate）
        "trend_view": (structured.get("trend_view")
                       if regime == "up" and (structured.get("verdict") or assessment or "") == "bearish"
                       else None),
        # 黑天鹅（v3）：全球性/全行业系统性冲击标记（LLM 判定或人工标记，未触发为 None）
        "black_swan": black_swan,
        # 图谱页签用的结构化底料（additive）：原文信号 + 四维影响。
        # 缺失/降级时落空容器，前端据此诚实降级为「事件 → 指数」两层，不补造节点。
        "key_signals": structured.get("key_signals") or [],
        "impact": structured.get("impact") or {},
        "next_node": structured.get("next_node"),
        # 概率输出层（2026-12 P0）：p_hit / p_big_move，落盘供 Brier 与可靠性分箱
        "probabilities": structured.get("probabilities"),
        # 事件链：前情关联（chain）与后续事件反向链接（chain_links）
        "chain": None,
        "chain_links": [],
    }

    with _lock:
        data = load_ledger(path)
        # 同一份资料去重：复用未裁决的既有建档，刷新结论不新增条目；
        # 已裁决的是历史快照不动，重新分析开新周期。
        # 只在同口径内复用：旧口径（reaction_v1）条目的幅度是短期量级，
        # 拿终局结论去刷新它会造成口径错位 → 旧条目不动，新分析另建终局条目。
        dup = None
        if fingerprint or shingles:
            candidates = [e for e in data["entries"].values()
                          if not e.get("review") and not e.get("deprecated")
                          and _caliber(e) == CALIBER_TERMINAL
                          and _same_material(e, fingerprint, shingles, excerpt)]
            if candidates:
                dup = max(candidates, key=lambda e: e.get("created_at", ""))
        if dup is None and (fingerprint or shingles):
            # 同事件旧闻重炒（2026-12 防“新闻顺序被控制”）：台账已有同事件建档（含已裁决）→
            # 沿用最早事件锚，不重启冷静期；回拨天数在事件年龄上限内才继承，否则维持建档日起锚
            same = [e for e in data["entries"].values()
                    if not e.get("deprecated") and _caliber(e) == CALIBER_TERMINAL
                    and _same_material(e, fingerprint, shingles, excerpt)]
            anchors = [(str(e.get("window_anchor_date") or "")[:10], e.get("id", "")) for e in same]
            anchors = [(a, eid) for a, eid in anchors if a and a < anchor_date]
            if anchors:
                first, first_id = min(anchors, key=lambda x: x[0])
                try:
                    age_days = (_parse_dt(created_at).date() - _parse_dt(first).date()).days
                except Exception:
                    age_days = None
                if age_days is not None and 0 < age_days <= _EVENT_ANCHOR_MAX_AGE_DAYS:
                    entry["window_anchor_date"] = first
                    entry["anchor_inherited_from"] = first_id
                    due_at, is_estimate = compute_due(first, verification, calendar=calendar)
                    ferment_due_at, ferment_is_estimate = compute_due(
                        first, fermentation, calendar=calendar, max_days=_TERMINAL_MAX_DAYS)
                    entry.update({"due_at": due_at, "due_is_estimate": is_estimate,
                                  "ferment_due_at": ferment_due_at,
                                  "ferment_due_is_estimate": ferment_is_estimate})
        if dup is not None:
            dup.update({
                "session_id": session_id or dup.get("session_id", ""),
                "verdict": entry["verdict"],
                "verdict_grade": entry["verdict_grade"],
                "confidence": entry["confidence"],
                "verdict_reasoning": entry["verdict_reasoning"],
                "reasoning_plan": entry["reasoning_plan"],
                "analysis_path": entry["analysis_path"],
                "model": entry["model"],
                "prompt_hash": entry["prompt_hash"],
                "degraded": entry["degraded"],
                "star50_impact": entry["star50_impact"],
                "materiality": entry["materiality"],
                "judgment_trace": entry["judgment_trace"],
                "source_region": entry["source_region"],
                "market_regime": entry["market_regime"],
                "volume_price": entry["volume_price"],
                "position_plan": entry["position_plan"],
                "trend_view": entry["trend_view"],
                # 黑天鹅：人工标记优先保留，否则跟随新结论刷新
                "black_swan": (dup.get("black_swan")
                               if isinstance(dup.get("black_swan"), dict)
                               and dup["black_swan"].get("source") == "human"
                               else entry["black_swan"]),
                "key_signals": entry["key_signals"],
                "impact": entry["impact"],
                "next_node": entry["next_node"],
                "probabilities": entry["probabilities"],
                "news_meta": entry["news_meta"] or dup.get("news_meta"),
                "news_fingerprint": fingerprint or dup.get("news_fingerprint", ""),
                "news_shingles": shingles or dup.get("news_shingles", []),
                "reanalyze_count": dup.get("reanalyze_count", 0) + 1,
                "last_analyzed_at": created_at,
            })
            # 验证窗口未手动改过才跟随新结论；改过的保留用户口径
            if not dup.get("window_edited"):
                dup.update({
                    "verification": verification, "target_name": target_name,
                    "ts_code": ts_code, "market": market,
                    "due_at": due_at, "due_is_estimate": is_estimate,
                })
            # 事件链跟随新结论刷新（发酵窗锚定首次建档日，不随重析漂移）
            _apply_chain(data, dup, structured.get("chain_relation"), created_at)
            _save_ledger(data, path)
            logger.info(f"[Verdict] 同一资料复用建档: {dup['id']} "
                        f"(重析 {dup['reanalyze_count']} 次) → {dup['verdict']}")
            out = _decorate_with_ledger(dup, data)
            out["deduplicated"] = True
            return out
        data["entries"][verdict_id] = entry
        _apply_chain(data, entry, structured.get("chain_relation"), created_at)
        _save_ledger(data, path)
    logger.info(f"[Verdict] 建档: {verdict_id} {topic!r} → {entry['verdict']} "
                f"(到期 {due_at}, 标的 {target_name or '无'}/{market})")
    return _decorate_with_ledger(entry, data)


def save_review(verdict_id: str, human_verdict: str, note: str = "",
                path: str = VERDICT_LEDGER_PATH, machine_confirmed: bool = False) -> dict:
    """人工裁决落盘。非法枚举抛 ValueError；条目不存在返回 {}。

    人工裁决 source="human"（优先级最高，可覆盖机器自动收集的裁决；覆盖时
    review.overrode_machine 留痕）。machine_confirmed=True 表示人一键确认了
    机器预裁决建议（review.machine_confirmed 留痕）：仅当当前机器建议与裁决
    一致时才落痕，防陈旧/伪造确认。
    """
    if human_verdict not in REVIEW_ENUM:
        raise ValueError(f"非法裁决: {human_verdict!r}（须为 correct/wrong/inconclusive/unfermented/superseded）")
    with _lock:
        data = load_ledger(path)
        entry = data["entries"].get(verdict_id)
        if not entry:
            return {}
        if entry.get("deprecated"):
            raise ValueError("已废弃的研判不可裁决，请先恢复")
        _g = next((x for x in _guarded_view(list(data["entries"].values()))
                   if x.get("id") == verdict_id), {})
        if _g.get("is_black_swan"):
            raise ValueError("黑天鹅事件不参与统计与裁决")
        if _g.get("circuit_breaker"):
            raise ValueError("熔断作废条目不参与统计与裁决")
        review = {
            "human_verdict": human_verdict,
            "note": (note or "")[:500],
            "reviewed_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "source": "human",
        }
        if machine_confirmed and (machine_suggest(entry) or {}).get("verdict") == human_verdict:
            review["machine_confirmed"] = True
        if (entry.get("review") or {}).get("source") == "machine":
            review["overrode_machine"] = True
        entry["review"] = review
        _save_ledger(data, path)
    logger.info(f"[Verdict] 裁决: {verdict_id} → {human_verdict}")
    return _decorate_with_ledger(entry, data)


def collect_machine_reviews(path: str = VERDICT_LEDGER_PATH) -> dict:
    """自动收集机器裁决：到期 + 窗口走完 + 真实行情 → 用 machine_suggest 裁断落盘。

    写 review（source="machine"，note=裁断理由，machine_basis=证据快照），
    让命中率与 Brier 无需逐条人工点击也能自动积累样本；人工可随时改判覆盖
    （save_review → source="human"，overrode_machine 留痕）。
    只收「已到期未裁决」且机器能给出明确结论的条目：行情不可用 / mock /
    窗口未走完 / 证据不足 → 诚实跳过并在 skipped 给原因，不硬判。
    已废弃/黑天鹅/熔断作废条目直接跳过（不进统计与裁断）。
    返回 {"due", "collected", "by_verdict", "items", "skipped"}。
    """
    collected, skipped, by_verdict = [], [], {}
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    with _lock:
        data = load_ledger(path)
        excluded = {e.get("id") for e in _guarded_view(list(data["entries"].values()))
                    if e.get("deprecated") or e.get("is_black_swan") or e.get("circuit_breaker")}
        for e in data["entries"].values():
            if e.get("id") in excluded or e.get("review"):
                continue
            if derive_status(e) != "due":
                continue
            sug = machine_suggest(e) or {}
            v = sug.get("verdict")
            if v not in REVIEW_ENUM:
                skipped.append({"id": e.get("id", ""),
                                "reason": sug.get("reason", "机器未能裁断")})
                continue
            e["review"] = {
                "human_verdict": v,
                "note": (sug.get("reason") or "")[:500],
                "reviewed_at": now,
                "source": "machine",
                "machine_basis": sug.get("basis") or {},
            }
            collected.append({"id": e.get("id", ""), "verdict": v,
                              "reason": sug.get("reason", "")})
            by_verdict[v] = by_verdict.get(v, 0) + 1
        if collected:
            _save_ledger(data, path)
    if collected:
        logger.info(f"[Verdict] 机器裁决收集: {len(collected)} 条 {by_verdict}")
    return {"due": len(collected) + len(skipped), "collected": len(collected),
            "by_verdict": by_verdict, "items": collected, "skipped": skipped}


def update_window(verdict_id: str, horizon_days: int = None, horizon_type: str = None,
                  criteria: str = None, target: str = None,
                  path: str = VERDICT_LEDGER_PATH) -> dict:
    """改窗口/口径并重算到期日。人工裁决条目拒绝（保住原判与窗口的一致性）。

    机器自动收集的裁决（source=machine）不是终局人工判断：改窗口时作废该裁决，
    等新窗口走完重新收集。
    target：observation 改过程观察窗（verification），terminal 改终局结算窗（fermentation）；
    缺省按条目口径（旧条目 → observation，终局条目 → terminal）。
    终局窗固定自然日，horizon_type 传入时被忽略。
    """
    with _lock:
        data = load_ledger(path)
        entry = data["entries"].get(verdict_id)
        if not entry:
            return {}
        if entry.get("deprecated"):
            raise ValueError("已废弃的研判不可修改验证窗口，请先恢复")
        _g = next((x for x in _guarded_view(list(data["entries"].values()))
                   if x.get("id") == verdict_id), {})
        if _g.get("is_black_swan") or _g.get("circuit_breaker"):
            raise ValueError("黑天鹅/熔断作废条目不参与预测统计，不可修改验证窗口")
        if entry.get("review") and _review_source(entry) != "machine":
            raise ValueError("已裁决的研判不可修改验证窗口")

        cal = _caliber(entry)
        tgt = target if target in ("observation", "terminal") else (
            "terminal" if cal == CALIBER_TERMINAL else "observation")

        if tgt == "terminal":
            f = dict(entry.get("fermentation") or {})
            if not entry.get("window_edited"):
                entry["original_fermentation"] = dict(f)
            if horizon_days is not None:
                f["horizon_days"] = max(_TERMINAL_MIN_DAYS,
                                        min(_TERMINAL_MAX_DAYS, int(horizon_days)))
            if criteria is not None:
                f["criteria"] = criteria.strip()[:200]
            f["horizon_type"] = "calendar"   # 终局窗固定自然日
            f["source"] = "user"
            entry["fermentation"] = f
            entry["ferment_due_at"], entry["ferment_due_is_estimate"] = compute_due(
                entry.get("window_anchor_date") or entry["created_at"], f,
                calendar=_trading_calendar_safe(), max_days=_TERMINAL_MAX_DAYS)
            due_log = entry["ferment_due_at"]
        else:
            v = dict(entry.get("verification") or {})
            if not entry.get("window_edited"):
                entry["original_verification"] = dict(v)

            if horizon_days is not None:
                days = max(1, min(60, int(horizon_days)))
                v["horizon_days"] = days
            if horizon_type is not None:
                if horizon_type not in {"trading", "calendar"}:
                    raise ValueError(f"非法窗口类型: {horizon_type!r}")
                v["horizon_type"] = horizon_type
            if criteria is not None:
                v["criteria"] = criteria.strip()[:200]
            v["source"] = "user"

            entry["verification"] = v
            entry["due_at"], entry["due_is_estimate"] = compute_due(
                entry.get("window_anchor_date") or entry["created_at"], v,
                calendar=_trading_calendar_safe())
            due_log = entry["due_at"]

        entry["window_edited"] = True
        # 机器自动收集的裁决不是终局人工判断：窗口改了旧结论即失效，作废待新窗走完重收
        if _review_source(entry) == "machine":
            entry["review"] = None
        _save_ledger(data, path)
    logger.info(f"[Verdict] 改窗口({tgt}): {verdict_id} → {due_log}")
    return _decorate_with_ledger(entry, data)


def save_price_ref(verdict_id: str, ref: dict, phase: str = "reaction",
                   path: str = VERDICT_LEDGER_PATH) -> dict:
    """行情参考快照落盘（留证，允许先看行情再裁决）。

    phase=reaction 落 price_ref（短期反应窗）；phase=fermentation 落 ferment_price_ref（发酵窗）。
    """
    field = "ferment_price_ref" if phase == "fermentation" else "price_ref"
    with _lock:
        data = load_ledger(path)
        entry = data["entries"].get(verdict_id)
        if not entry:
            return {}
        entry[field] = ref
        _save_ledger(data, path)
    return _decorate_with_ledger(entry, data)