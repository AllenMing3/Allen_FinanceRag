"""共享资产与支撑 — 词表 / 数值口径 / 会话 / 数据巡检

文件：
    lexicon.py      — 语义词表资产（data/dictionaries/lexicon.json 装载 + 编译匹配器，筛选与研判共用）
    calibration.py  — 数值口径配置（重大性偏移 / 窗口系数 / 行情环境阈值 / beta 系数）
    conversation.py — 追问会话档案（会话 CRUD + 历史压缩）
    data_layer.py   — 数据层巡检（存储归属 / 数据流 / 一致性，只读）
"""
