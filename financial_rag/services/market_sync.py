"""指数行情与两市成交额自动同步（腾讯公开日线，无需 token）。

数据源现状（2026-12-18 探针）：
- Tushare 全接口无权限；
- 东财 push2his 可用但会限流（连续请求后 RemoteDisconnected，重试 4 次仍失败）；
- 腾讯 newfqkline 稳定，日线行 = [date, open, close, high, low, volume(手), _, pct,
  amount(万元), ...]——同一天既有指数 OHLCV 也有成交额，一个源覆盖两类数据。

两市成交额口径 = 上证指数(全沪市) + 深证综指(全深市) 成交额之和（元÷1e8 → 亿元），
与用户手填的新闻口径（四舍五入到百亿）是同一事实的精确版。

落盘仍走 market.append_index_rows / append_turnover_rows（唯一写入口，按日期 upsert
原子写）；本模块只负责「抓取 → 口径换算 → 交给写入函数」。feed 仍是唯一事实源，
自动同步只是替代手敲：只写已收盘的交易日（盘中不采今天半截 bar），未变化行不重写。

入口：
- sync_market_feed(days=10) 手动/启动补录（data_router POST /api/market-feed/sync）
- auto_sync_tick() 交易收盘后（15:05 起）每进程每日自动同步一次（web.py 后台线程）
- 命令行：python -m financial_rag.services.market_sync
"""
import json
import logging
import math
import re
import time
from datetime import datetime, timedelta
from typing import Dict, List, Optional

import httpx

from financial_rag.services import market

logger = logging.getLogger(__name__)

TENCENT_KLINE_URL = "https://proxy.finance.qq.com/ifzqgtimg/appstock/app/newfqkline/get"
TENCENT_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                  "(KHTML, like Gecko) Chrome/120 Safari/537.36",
    "Referer": "https://gu.qq.com/",
}
# 两市成交额的两个成分：上证指数=全沪市，深证综指=全深市（深证成指 399001 报同一成交额，
# 用综指口径更名正言顺）
SH_TURNOVER_SYMBOL = "sh000001"
SZ_TURNOVER_SYMBOL = "sz399106"
# A 股 15:00 收盘，留 5 分钟等日线 bar 落定；未到点不采今天的盘中半截 bar
CLOSE_READY_TIME = (15, 5)
_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def _to_tencent_symbol(code: str) -> str:
    """feed 键（如 000688.SH / 513100.SH / 399106.SZ）→ 腾讯符号（sh000688 / sz399106）。"""
    num, _, mkt = str(code).partition(".")
    return ("sz" if mkt.upper() == "SZ" else "sh") + num


def _cutoff_date(now: datetime) -> str:
    """可采信的最后日期：交易日收盘后（>=15:05）取今天，否则取昨天（不采半截 bar）。"""
    today = now.date()
    after_close = now.weekday() < 5 and (now.hour, now.minute) >= CLOSE_READY_TIME
    return (today if after_close else today - timedelta(days=1)).isoformat()


def _fetch_kline(symbol: str, days: int, now: datetime, timeout: float = 10.0) -> List[list]:
    """拉腾讯日线原始行；失败重试一次后抛错（不返回半截数据）。"""
    start = (now.date() - timedelta(days=max(30, days * 3 + 10))).isoformat()
    end = (now.date() + timedelta(days=1)).isoformat()
    # 第 6 个参数（复权方式）留空=不复权：尾部逗号不能省，省了腾讯只回 version 不回 day
    url = f"{TENCENT_KLINE_URL}?param={symbol},day,{start},{end},{days},"
    last_err = ""
    for attempt in range(2):
        try:
            resp = httpx.get(url, headers=TENCENT_HEADERS, timeout=timeout)
            resp.raise_for_status()
            data = (resp.json().get("data") or {}).get(symbol) or {}
            raw = data.get("day") or data.get("qfqday") or []
            if raw:
                return raw
            last_err = "返回数据为空"
        except Exception as e:  # noqa: BLE001 — 上游异常一律带上原因降级为错误条目
            last_err = f"{type(e).__name__}: {e}"
        if attempt == 0:
            time.sleep(0.8)
    raise RuntimeError(f"腾讯日线获取失败 {symbol}: {last_err}")


def _parse_day_rows(raw: List[list]) -> List[dict]:
    """腾讯日线行 → feed 行结构（volume 手、amount 元）。

    列序 [date, open, close, high, low, volume, _, pct, amount(万元), ...]。
    字段缺失/非法的行跳过不猜（append_index_rows 会再校验一次）。
    """
    out: List[dict] = []
    for r in raw or []:
        if not isinstance(r, list) or len(r) < 6:
            continue
        d = str(r[0])[:10]
        if not _DATE_RE.match(d):
            continue
        try:
            o, c, h, l, v = float(r[1]), float(r[2]), float(r[3]), float(r[4]), float(r[5])
        except (TypeError, ValueError):
            continue
        if not all(math.isfinite(x) for x in (o, c, h, l, v)):
            continue
        amt_wan = 0.0
        if len(r) > 8:
            try:
                amt_wan = float(r[8] or 0)
            except (TypeError, ValueError):
                amt_wan = 0.0
        if not math.isfinite(amt_wan):
            amt_wan = 0.0
        out.append({
            "date": d, "open": o, "high": h, "low": l, "close": c,
            "volume": int(round(v)), "amount": int(round(amt_wan * 10000)),
        })
    return out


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
    """抓腾讯日线并 upsert 进 feed：feed 里已登记的全部指数 + 两市成交额。

    days：向源端请求的最近交易日数（1~60，默认 10）；index_codes 缺省取 feed 里
    所有带市场后缀的键（科创50/沪深300/纳指ETF…）+ 科创50 保底。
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
        sym = _to_tencent_symbol(code)
        try:
            raw = _fetch_kline(sym, days, now)
        except Exception as e:  # noqa: BLE001
            errors.append(f"{code}: {e}")
            index_out[code] = {"added": 0, "updated": 0, "unchanged": 0, "error": str(e),
                               "total": len(feed.get(code) or [])}
            continue
        rows = [r for r in _parse_day_rows(raw) if r["date"] <= cutoff]
        have = {r.get("date"): r for r in (feed.get(code) or []) if r.get("date")}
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
    try:
        sh_map = {r["date"]: r for r in _parse_day_rows(_fetch_kline(SH_TURNOVER_SYMBOL, days, now))
                  if r["date"] <= cutoff}
        sz_map = {r["date"]: r for r in _parse_day_rows(_fetch_kline(SZ_TURNOVER_SYMBOL, days, now))
                  if r["date"] <= cutoff}
        trows = []
        for d in sorted(set(sh_map) & set(sz_map)):
            amt_yi = (sh_map[d]["amount"] + sz_map[d]["amount"]) / 1e8
            if amt_yi > 0:
                trows.append({"date": d, "amount": round(amt_yi, 2)})
        have_t = {r.get("date"): r for r in (feed.get("turnover") or []) if r.get("date")}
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
        "source": "tencent_newfqkline",
        "fetched_at": now.strftime("%Y-%m-%d %H:%M:%S"),
        "cutoff_date": cutoff,
        "index": index_out,
        "turnover": turnover_out,
        "errors": errors,
    }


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
    logging.basicConfig(level=logging.INFO, format="[%(levelname)s] %(message)s")
    print(json.dumps(sync_market_feed(), ensure_ascii=False, indent=2))
