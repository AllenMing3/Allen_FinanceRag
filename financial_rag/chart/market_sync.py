"""指数行情与两市成交额自动同步（同花顺官方金融数据 API，fuyao.aicubes.cn）。

数据源（2026-12-27 实测探针，需 .env 配置 HITHINK_FINANCE_API_KEY，Key 申请见
https://fuyao.aicubes.cn/admin/；全部 GET + X-api-key 鉴权）：
- 指数日线：GET /api/a-share-index/prices/historical?thscode=000688.SH&interval=1d
  &start=<ms>&end=<ms> —— 单代码、仅 1d、近 5 个自然年，item 含 date_ms / open_price /
  high_price / low_price / close_price / volume(股) / turnover(元)；
- 场内基金（ETF）：GET /api/fund/market/historical —— 同参数、前复权口径，item 字段同构。
  feed 里登记的 513100.SH 纳指ETF 走这条（指数端点不认 ETF 代码，返回 1002）；
- 响应信封 {code, message, request_id, data}：成功 = HTTP 200 且 code == 0；限流 HTTP 429。
  1xxx（参数）/ 2xxx（鉴权）/ 3xxx（标的数据）业务错误不重试。

口径换算：feed 沿用「volume 手、amount 元」——同花顺 volume 为股/份，÷100 → 手（与腾讯旧源
逐日核对一致）；turnover 即元。两市成交额口径 = 上证指数(全沪市) + 深证综指(全深市) 成交额
之和（元÷1e8 → 亿元，四舍五入 2 位；与腾讯旧源 25/25 天完全一致）。

落盘仍走 market.append_index_rows / append_turnover_rows（唯一写入口，按日期 upsert
原子写）；本模块只负责「抓取 → 口径换算 → 交给写入函数」。feed 仍是唯一事实源，
自动同步只是替代手敲：只写已收盘的交易日（盘中不采今天半截 bar），未变化行不重写。
缺口自动补齐（2026-12-29）：按本地 feed 每代码最新日期回退算抓取起点——多日未启动
服务时，下次启动一次请求把中间缺的交易日全部带回（不越过源端 5 自然年上限）。

入口：
- sync_market_feed(days=10) 手动/启动补录（data_router POST /api/market-feed/sync）
- auto_sync_tick() 交易收盘后（15:05 起）每进程每日自动同步一次（web.py 后台线程）
- 命令行：python -m financial_rag.chart.market_sync
"""
import json
import logging
import math
import re
import time
from datetime import datetime, timedelta, timezone
from typing import Dict, List, Optional

import httpx

from financial_rag.chart import market
from financial_rag.config import config

logger = logging.getLogger(__name__)

HITHINK_INDEX_HISTORICAL_PATH = "/api/a-share-index/prices/historical"
HITHINK_FUND_HISTORICAL_PATH = "/api/fund/market/historical"
# 两市成交额的两个成分：上证指数=全沪市，深证综指=全深市（深证成指 399001 报同一成交额，
# 用综指口径更名正言顺）
SH_TURNOVER_CODE = "000001.SH"
SZ_TURNOVER_CODE = "399106.SZ"
# A 股 15:00 收盘，留 5 分钟等日线 bar 落定；未到点不采今天的盘中半截 bar
CLOSE_READY_TIME = (15, 5)
_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
# 交易所指数代码段（沪市 000xxx / 深市 399xxx / 北交所 899xxx）走指数端点；
# 其余带市场后缀的 feed 键（如 513100.SH 纳指ETF）走场内基金（ETF）端点
_INDEX_CODE_RE = re.compile(r"^(000|399|899)\d{3}\.(SH|SZ|BJ)$")
_CST = timezone(timedelta(hours=8))
# 缺口补齐抓取起点下限：源端只保留近 5 个自然年，留 30 天余量
_MAX_LOOKBACK_DAYS = 1796
# 缺口补齐在本地最新行前多回退几天做重叠（对齐/更正最近一行）
_GAP_OVERLAP_DAYS = 7


def _cutoff_date(now: datetime) -> str:
    """可采信的最后日期：交易日收盘后（>=15:05）取今天，否则取昨天（不采半截 bar）。"""
    today = now.date()
    after_close = now.weekday() < 5 and (now.hour, now.minute) >= CLOSE_READY_TIME
    return (today if after_close else today - timedelta(days=1)).isoformat()


def _sync_start(now: datetime, days: int, latest_local: Optional[str]) -> datetime:
    """抓取起点 = 常规窗口 ∪ 本地缺口（latest_local → 今天）。

    用户不会每天打开服务：本地最新日期更早时，起点回退到该日附近（留
    _GAP_OVERLAP_DAYS 天重叠），一次请求把中间缺的交易日全部带回；不越过源端
    5 自然年上限。无本地行（首次）保持常规窗口。
    """
    base = now - timedelta(days=max(30, days * 3 + 10))
    if not latest_local:
        return base
    try:
        latest_dt = datetime.strptime(str(latest_local)[:10], "%Y-%m-%d")
    except ValueError:
        return base
    earliest = now - timedelta(days=_MAX_LOOKBACK_DAYS)
    gap_start = max(latest_dt - timedelta(days=_GAP_OVERLAP_DAYS), earliest)
    return min(base, gap_start)


def _ms_to_date(ms: int) -> str:
    """毫秒 Unix 时间戳 → 北京时间日期 YYYY-MM-DD（date_ms 为北京时间零点）。"""
    return datetime.fromtimestamp(int(ms) / 1000, tz=_CST).strftime("%Y-%m-%d")


def _is_index_code(code: str) -> bool:
    """指数代码（沪 000xxx / 深 399xxx / 北 899xxx）→ True；ETF 等走场内基金端点。"""
    return bool(_INDEX_CODE_RE.match(str(code).strip().upper()))


def _hithink_items(path: str, params: dict, timeout: float = 15.0) -> List[dict]:
    """调用同花顺 GET 端点，返回 data.item 列表；失败抛错（不返回半截数据）。

    统一信封：成功 = HTTP 200 且 code == 0。网络异常 / HTTP 429 / 5xxx 重试一次；
    HTTP 429 且 message 含 daily_limited（当日限额）或 1xxx/2xxx/3xxx 业务错误不重试。
    """
    api_key = str(getattr(config.hithink, "api_key", "") or "").strip()
    if not api_key:
        raise RuntimeError("HITHINK_FINANCE_API_KEY 未配置，请在 .env 中设置")
    base_url = str(getattr(config.hithink, "base_url", "") or "https://fuyao.aicubes.cn").rstrip("/")
    url = base_url + path
    last_err = ""
    for attempt in range(2):
        retryable = True
        try:
            resp = httpx.get(url, params=params, headers={"X-api-key": api_key}, timeout=timeout)
            if resp.status_code == 429:
                msg = ""
                try:
                    msg = str(resp.json().get("message") or "")
                except Exception:  # noqa: BLE001 — 429 响应体非 JSON 时退回原文片段
                    msg = resp.text[:120]
                last_err = f"HTTP 429 {msg}".strip()
                if "daily_limited" in msg:
                    retryable = False
            else:
                resp.raise_for_status()
                body = resp.json()
                code = body.get("code")
                if code == 0:
                    return (body.get("data") or {}).get("item") or []
                last_err = f"code={code} {body.get('message') or ''}".strip()
                if isinstance(code, int) and 1000 <= code < 4000:
                    retryable = False
        except Exception as e:  # noqa: BLE001 — 上游异常一律带上原因降级为错误条目
            last_err = f"{type(e).__name__}: {e}"
        if not retryable:
            break
        if attempt == 0:
            time.sleep(0.8)
    raise RuntimeError(f"同花顺日线获取失败 {params.get('thscode', path)}: {last_err}")


def _parse_bars(raw: List[dict]) -> List[dict]:
    """同花顺日线 item → feed 行结构（volume 手、amount 元）。

    同花顺 volume 单位为股/份（÷100 → 手，对齐 feed 既有口径）；turnover 单位为元。
    字段缺失/非法的行跳过不猜（append_index_rows 会再校验一次）。
    """
    out: List[dict] = []
    for b in raw or []:
        if not isinstance(b, dict):
            continue
        try:
            d = _ms_to_date(b["date_ms"])
            o = float(b["open_price"])
            h = float(b["high_price"])
            l = float(b["low_price"])
            c = float(b["close_price"])
            v = float(b["volume"]) / 100.0
            amt = float(b["turnover"])
        except (KeyError, TypeError, ValueError):
            continue
        if not _DATE_RE.match(d):
            continue
        if not all(math.isfinite(x) for x in (o, h, l, c, v, amt)):
            continue
        out.append({
            "date": d, "open": o, "high": h, "low": l, "close": c,
            "volume": int(round(v)), "amount": int(round(amt)),
        })
    return out


def _fetch_day_rows(code: str, days: int, now: datetime, timeout: float = 15.0,
                    start: Optional[datetime] = None) -> List[dict]:
    """拉单个代码的日线（指数 → 指数端点；ETF 等 → 场内基金端点），窗口覆盖最近 days 交易日。

    start 给定时以其为起点（缺口补齐用：多日未运行 → 起点回退到本地最新行附近）；
    缺省按 days 估算常规窗口。
    """
    start_dt = start or (now - timedelta(days=max(30, days * 3 + 10)))
    params = {
        "thscode": code,
        "interval": "1d",
        "start": int(start_dt.timestamp() * 1000),
        "end": int(now.timestamp() * 1000),
    }
    path = HITHINK_INDEX_HISTORICAL_PATH if _is_index_code(code) else HITHINK_FUND_HISTORICAL_PATH
    return _parse_bars(_hithink_items(path, params, timeout=timeout))


def _select_rows(rows: List[dict], latest_local: Optional[str], days: int,
                 cutoff: str) -> List[dict]:
    """窗口筛选：最近 days 根 ∪ 本地最新日之后的缺口行（≤ cutoff），按日期升序去重。

    多日未运行后缺口可能早于常规窗口：把 latest_local 之后的全部行带上（缺口补齐）；
    常规场景（本地最新已在近期）退化为原「最近 days 根」口径。
    """
    rows = sorted(
        (r for r in rows if isinstance(r, dict) and r.get("date") and r["date"] <= cutoff),
        key=lambda r: r["date"],
    )
    recent = rows[-days:]
    if not latest_local:
        return recent
    gap = [r for r in rows if r["date"] > latest_local]
    if not gap:
        return recent
    seen = {r["date"] for r in gap}
    merged = gap + [r for r in recent if r["date"] not in seen]
    merged.sort(key=lambda r: r["date"])
    return merged


def _same_index_row(old: Optional[dict], new: dict) -> bool:
    """已落盘行与抓取行是否一致（一致不重写，updated 计数才有意义）。"""
    if not old:
        return False
    for k in ("open", "high", "low", "close"):
        try:
            if abs(float(old.get(k)) - float(new[k])) > 1e-6:
                return False
        except (TypeError, ValueError):
            return False
    for k in ("volume", "amount"):
        try:
            if int(old.get(k) or 0) != int(new[k]):
                return False
        except (TypeError, ValueError):
            return False
    return True


def sync_market_feed(days: int = 10, index_codes: Optional[List[str]] = None,
                     path: Optional[str] = None, now: Optional[datetime] = None) -> dict:
    """抓同花顺日线并 upsert 进 feed：feed 里已登记的全部指数 + 两市成交额。

    days：常规窗口的最近交易日数（1~60，默认 10），保证最近 days 根会核对/更新；
    本地 feed 最新日期更早（多日未启动）时，抓取起点自动回退到该日附近把中间
    缺的交易日一次补齐。index_codes 缺省取 feed 里所有带市场后缀的键
    （科创50/沪深300/纳指ETF…）+ 科创50 保底。
    只写 date <= cutoff_date 的行；已一致的行不重写。返回明细，不抛异常。
    """
    now = now or datetime.now()
    try:
        days = max(1, min(int(days or 10), 60))
    except (TypeError, ValueError):
        days = 10
    cutoff = _cutoff_date(now)
    feed = market._load_feed(path)
    if index_codes:
        codes = list(index_codes)
    else:
        codes = [k for k in feed.keys() if k != "turnover" and "." in str(k)]
    if market.DEFAULT_INDEX not in codes:
        codes.insert(0, market.DEFAULT_INDEX)

    errors: List[str] = []
    index_out: Dict[str, dict] = {}

    for code in codes:
        have = {r.get("date"): r for r in (feed.get(code) or []) if r.get("date")}
        latest_local = max(have) if have else None
        try:
            rows = _fetch_day_rows(code, days, now, start=_sync_start(now, days, latest_local))
        except Exception as e:  # noqa: BLE001
            errors.append(f"{code}: {e}")
            index_out[code] = {"added": 0, "updated": 0, "unchanged": 0, "error": str(e),
                               "total": len(feed.get(code) or [])}
            continue
        # 最近 days 根 ∪ 本地最新日之后的缺口行（多日未运行 → 缺口一次补齐）
        rows = _select_rows(rows, latest_local, days, cutoff)
        fresh = [r for r in rows if not _same_index_row(have.get(r["date"]), r)]
        unchanged = len(rows) - len(fresh)
        if fresh:
            res = market.append_index_rows(code, fresh, path=path)
            added, updated = res["added"], res["updated"]
        else:
            added = updated = 0
        index_out[code] = {
            "added": added, "updated": updated, "unchanged": unchanged,
            "total": len(have) + added, "latest": rows[-1]["date"] if rows else None,
        }

    # 两市成交额：沪市 + 深市 同日都必须有值才写（缺一边不写半截）
    turnover_out: dict
    have_t = {r.get("date"): r for r in (feed.get("turnover") or []) if r.get("date")}
    latest_t = max(have_t) if have_t else None
    try:
        t_start = _sync_start(now, days, latest_t)
        sh_map = {r["date"]: r for r in _fetch_day_rows(SH_TURNOVER_CODE, days, now, start=t_start)
                  if r["date"] <= cutoff}
        sz_map = {r["date"]: r for r in _fetch_day_rows(SZ_TURNOVER_CODE, days, now, start=t_start)
                  if r["date"] <= cutoff}
        trows = []
        for d in sorted(set(sh_map) & set(sz_map)):
            amt_yi = (sh_map[d]["amount"] + sz_map[d]["amount"]) / 1e8
            if amt_yi > 0:
                trows.append({"date": d, "amount": round(amt_yi, 2)})
        trows = _select_rows(trows, latest_t, days, cutoff)
        fresh_t, unchanged_t = [], 0
        for r in trows:
            old = have_t.get(r["date"])
            try:
                same = old is not None and abs(float(old.get("amount")) - r["amount"]) < 0.01
            except (TypeError, ValueError):
                same = False
            if same:
                unchanged_t += 1
            else:
                fresh_t.append(r)
        if fresh_t:
            res = market.append_turnover_rows(fresh_t, path=path)
            added_t, updated_t = res["added"], res["updated"]
        else:
            added_t = updated_t = 0
        turnover_out = {
            "added": added_t, "updated": updated_t, "unchanged": unchanged_t,
            "total": len(have_t) + added_t,
            "latest": trows[-1]["date"] if trows else None,
            "latest_amount": trows[-1]["amount"] if trows else None,
        }
    except Exception as e:  # noqa: BLE001
        errors.append(f"两市成交额: {e}")
        turnover_out = {"added": 0, "updated": 0, "unchanged": 0, "error": str(e)}

    ok = not errors
    if ok:
        logger.info(f"[market_sync] 同步完成 截止 {cutoff}: 指数 {index_out} 成交额 {turnover_out}")
    else:
        logger.warning(f"[market_sync] 同步有失败 截止 {cutoff}: {errors}")
    return {
        "ok": ok,
        "source": "hithink_fuyao",
        "fetched_at": now.strftime("%Y-%m-%d %H:%M:%S"),
        "cutoff_date": cutoff,
        "index": index_out,
        "turnover": turnover_out,
        "errors": errors,
    }


def backfill_turnover_history(start_date: str, path: Optional[str] = None,
                              now: Optional[datetime] = None) -> dict:
    """一次性回填两市成交额历史（同花顺口径与自动同步完全一致）。

    start_date：回填起点 YYYY-MM-DD（建议取指数 feed 最早日期使两者覆盖对齐）。
    只写 date <= cutoff_date 的已收盘交易日；按日期 upsert，已存在且一致的行不重写。
    返回明细，不抛异常。
    """
    now = now or datetime.now()
    cutoff = _cutoff_date(now)
    try:
        start_dt = datetime.strptime(str(start_date), "%Y-%m-%d")
    except (TypeError, ValueError):
        return {"ok": False, "error": f"start_date 非法: {start_date!r}（需 YYYY-MM-DD）",
                "errors": []}
    try:
        sh_map = {r["date"]: r for r in _fetch_day_rows(SH_TURNOVER_CODE, 10, now, start=start_dt)
                  if r["date"] <= cutoff}
        sz_map = {r["date"]: r for r in _fetch_day_rows(SZ_TURNOVER_CODE, 10, now, start=start_dt)
                  if r["date"] <= cutoff}
        rows = []
        for d in sorted(set(sh_map) & set(sz_map)):
            amt_yi = (sh_map[d]["amount"] + sz_map[d]["amount"]) / 1e8
            if amt_yi > 0:
                rows.append({"date": d, "amount": round(amt_yi, 2)})
        if not rows:
            return {"ok": False, "error": "源端未返回可回填的交易日行", "errors": []}
        res = market.append_turnover_rows(rows, path=path)
        logger.info(f"[market_sync] 成交额历史回填 {rows[0]['date']} → {rows[-1]['date']}: "
                    f"+{res['added']} ~{res['updated']} 共{res['total']}行")
        return {
            "ok": True, "source": "hithink_fuyao", "start_date": start_date,
            "rows_from_src": len(rows), "first": rows[0]["date"], "last": rows[-1]["date"],
            "added": res["added"], "updated": res["updated"],
            "skipped": res["skipped"], "total": res["total"], "errors": [],
        }
    except Exception as e:  # noqa: BLE001
        logger.warning(f"[market_sync] 成交额历史回填失败: {e}")
        return {"ok": False, "error": str(e), "errors": [str(e)]}


_auto_state = {"last_date": None}


def auto_sync_tick(now: Optional[datetime] = None) -> dict:
    """交易收盘后（>=15:05）每个交易日自动同步一次；失败下个 tick 再试。"""
    now = now or datetime.now()
    if now.weekday() >= 5:
        return {"ran": False, "reason": "周末不同步"}
    if (now.hour, now.minute) < CLOSE_READY_TIME:
        return {"ran": False, "reason": "未到收盘后同步时间（15:05）"}
    today = now.strftime("%Y-%m-%d")
    if _auto_state["last_date"] == today:
        return {"ran": False, "reason": "今日已自动同步"}
    res = sync_market_feed(now=now)
    if res.get("ok"):
        _auto_state["last_date"] = today
    return {"ran": True, **res}


if __name__ == "__main__":
    import argparse

    logging.basicConfig(level=logging.INFO, format="[%(levelname)s] %(message)s")
    ap = argparse.ArgumentParser(description="同花顺指数/两市成交额同步")
    ap.add_argument("--backfill-turnover", metavar="START_DATE",
                    help="一次性回填两市成交额历史（起点 YYYY-MM-DD，如取指数 feed 最早日期）")
    ns = ap.parse_args()
    if ns.backfill_turnover:
        print(json.dumps(backfill_turnover_history(ns.backfill_turnover), ensure_ascii=False, indent=2))
    else:
        print(json.dumps(sync_market_feed(), ensure_ascii=False, indent=2))
