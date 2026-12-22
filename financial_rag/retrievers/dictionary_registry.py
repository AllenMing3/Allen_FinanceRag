"""
DictionaryRegistry — jieba 领域词典注入注册中心

唯一职责：给 jieba 补领域词，供 guard/rule_layers 的 L1 来源锚定分词使用。
1. 内置领域词来自 dictionaries.JIEBA_FINANCE_WORDS
2. 从 data/dictionaries/*.json 的 "jieba_words" 键热扩展（加词只改 JSON）
3. 运行时增词（如 judgment.load_star50 注入科创50 成分股名）
4. set_jieba() 把已登记词注入 jieba（幂等；先增词后设置 / 先设置后增词都生效）

事件/情绪/公司名等语义词表在 data/dictionaries/lexicon.json（见 shared/lexicon.py），
不归本注册中心管；标的解析映射在 data/dictionaries/stocks_extended.json（见 review/verdict.py）。

使用:
    from financial_rag.retrievers.dictionary_registry import get_registry
    get_registry().set_jieba(jieba)
"""
import json
import logging
from pathlib import Path
from typing import List, Optional

logger = logging.getLogger(__name__)

# 默认外部词典目录（shared/data_layer.py 巡检复用此常量）
_DEFAULT_DICT_DIR = Path(__file__).parent.parent.parent / "data" / "dictionaries"


class DictionaryRegistry:
    """jieba 领域词注册中心：内置词 + 外部 JSON 的 jieba_words + 运行时增词。"""

    def __init__(self):
        self._words: List[str] = []
        self._seen: set = set()
        self._loaded_files: List[str] = []
        # jieba 引用 (延迟设置)
        self._jieba = None

    # ===================== 登记 =====================

    def _append(self, words) -> int:
        """去重追加领域词，返回新增数量。"""
        added = 0
        for w in words or []:
            if not isinstance(w, str):
                continue
            w = w.strip()
            if not w or w in self._seen:
                continue
            self._seen.add(w)
            self._words.append(w)
            added += 1
        return added

    def register_builtins(self, jieba_words=None) -> int:
        """登记内置领域词 (来自 dictionaries.JIEBA_FINANCE_WORDS)"""
        return self._append(jieba_words)

    def load_external(self, directory: str = None) -> int:
        """从目录加载所有 .json 的 jieba_words 键并合并

        Returns:
            成功解析的文件数
        """
        dir_path = Path(directory) if directory else _DEFAULT_DICT_DIR
        if not dir_path.exists():
            logger.debug(f"DictionaryRegistry: 外部词典目录不存在: {dir_path}")
            return 0

        count = 0
        for json_file in sorted(dir_path.glob("*.json")):
            try:
                with open(json_file, "r", encoding="utf-8") as f:
                    data = json.load(f)
            except Exception as e:
                logger.warning(f"DictionaryRegistry: 加载失败 {json_file.name}: {e}")
                continue
            if isinstance(data, dict) and isinstance(data.get("jieba_words"), list):
                self._append(data["jieba_words"])
            self._loaded_files.append(str(json_file))
            count += 1

        logger.info(
            f"DictionaryRegistry: 解析 {count} 个词表文件，jieba 领域词共 {len(self._words)} 个"
        )
        return count

    # ===================== jieba 注入 / 运行时增词 =====================

    def set_jieba(self, jieba_module):
        """设置 jieba 引用并注入全部已登记词 (幂等)"""
        if self._jieba is jieba_module:
            return  # 已设置，不重复注入
        self._jieba = jieba_module
        if self._words:
            jieba_module.setLogLevel(20)
            for w in self._words:
                jieba_module.add_word(w)
            logger.debug(f"DictionaryRegistry: 注入 {len(self._words)} 词到 jieba")

    def add_words(self, words, source: str = "runtime") -> int:
        """运行时增词（如 star50 成分股名）并即时注入 jieba；返回新增数量。"""
        before = len(self._words)
        added = self._append(words)
        if added and self._jieba:
            for w in self._words[before:]:
                self._jieba.add_word(w)
        if added:
            logger.debug(f"DictionaryRegistry: +{added} 词 from {source}")
        return added

    @property
    def words(self) -> List[str]:
        """已登记的全部 jieba 领域词（副本）"""
        return list(self._words)


# ===================== 全局单例 =====================

_registry: Optional[DictionaryRegistry] = None


def get_registry() -> DictionaryRegistry:
    """获取全局 DictionaryRegistry 实例"""
    global _registry
    if _registry is None:
        _registry = DictionaryRegistry()
    return _registry


def initialize_registry(jieba_words=None, dict_dir: str = None) -> DictionaryRegistry:
    """初始化全局 registry: 登记内置领域词 + 加载外部 JSON 的 jieba_words。

    由 dictionaries.py 在模块加载时调用。

    Args:
        jieba_words: 内置 jieba 领域词列表
        dict_dir: 外部 JSON 目录 (None 用默认路径)

    Returns:
        初始化后的 DictionaryRegistry
    """
    reg = get_registry()
    reg.register_builtins(jieba_words)
    reg.load_external(dict_dir)
    return reg
