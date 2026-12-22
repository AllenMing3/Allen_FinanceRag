# retrievers — 保留文件职责说明

混合检索主链路（BM25 / Chroma / 切分 / 融合 / 过滤 / 索引持久化 / 预处理）已于 2026-12 随旧检索通路整体移除。
本目录仅保留现役通路仍在消费的 3 个模块：

| 文件 | 干什么 | 消费方 |
|------|--------|--------|
| `dictionaries.py` | 领域词典数据（股票映射 / 金融术语 / 行业词 / 同义词 / 概念关联），加载时合并 `data/dictionaries/*.json` | ingestion_scorer、dictionary_registry |
| `dictionary_registry.py` | 词典注册中心（内置 + 外部 JSON 热扩展，向 jieba 注入领域词） | guard/rule_layers、services/judgment/assets、services/data_layer |
| `context_builder.py` | 证据 grounding 统一组装（同一份同时供 LLM 与 Guard 打分，产出 ContextAssemblyTrace） | tools/analysis/conversation_tools |
