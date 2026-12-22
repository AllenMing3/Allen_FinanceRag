# retrievers — 保留文件职责说明

混合检索主链路（BM25 / Chroma / 切分 / 融合 / 过滤 / 索引持久化 / 预处理）已于 2026-12 随旧检索通路整体移除。
本目录仅保留现役通路仍在消费的 2 个模块（`context_builder.py` 已移至 `evidence/context_builder.py`）：

| 文件 | 干什么 | 消费方 |
|------|--------|--------|
| `dictionaries.py` | 内置 jieba 领域词 `JIEBA_FINANCE_WORDS`，加载时注册进 registry 并合并 `data/dictionaries/*.json` 的 `jieba_words` 键 | guard/rule_layers（L1 来源锚定分词） |
| `dictionary_registry.py` | jieba 领域词注册中心（内置词 + 外部 JSON 热扩展 + 运行时增词，向 jieba 注入） | guard/rule_layers、judge/judgment/assets、shared/data_layer |

事件/情绪/公司名等语义词表在 `data/dictionaries/lexicon.json`（`shared/lexicon.py` 读取）；
标的解析映射在 `data/dictionaries/stocks_extended.json`（`review/verdict.py` 读取），都不经本目录。
