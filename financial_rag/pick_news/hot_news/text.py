"""文本与时间工具（纯函数，无业务语义）。"""
from __future__ import annotations

import re
from datetime import datetime
from typing import Optional

_PUNCT_RE = re.compile(r"[\s\u3000，。、！？；：“”‘’（）()【】\[\]《》<>—\-_·,.;:!?\"'/\\|]+")
_SPACE_RE = re.compile(r"\s+")


def norm(text: str) -> str:
    """归一化：去标点与空白、小写（标题聚类 / 事件归并去重用）"""
    return _PUNCT_RE.sub("", str(text or "")).lower()


def squash(text: str) -> str:
    """去掉全部空白并小写（逐字片段核验用）"""
    return _SPACE_RE.sub("", str(text or "")).lower()


def collapse_ws(text: str) -> str:
    """连续空白折叠为单空格并去首尾（标题 / 摘要清洗用）"""
    return _SPACE_RE.sub(" ", str(text or "")).strip()


def bigrams(n: str):
    if len(n) < 2:
        return frozenset([n]) if n else frozenset()
    return frozenset(n[i:i + 2] for i in range(len(n) - 1))


def sim_big(a, b) -> float:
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


def parse_time(raw) -> Optional[datetime]:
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
