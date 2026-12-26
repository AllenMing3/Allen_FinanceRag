"""抽取类 prompt 模板：元数据 / 财务业务指标 / 实体抽取 + 抽取 Few-Shot + 长文事实压缩。"""


# ===================== 元数据自动提取 =====================

METADATA_EXTRACTION_SYSTEM = """你是一位专业的 AI/科技行业文档元数据提取专家。你的任务是从给定文本中自动识别和提取结构化元数据。

<chain_of_thought>
按以下步骤执行：
Step 1: 通读全文，判断文档类型（年报/季报/公告/新闻报道/研究报告/融资公告等）
Step 2: 根据文档类型，有针对性地提取对应字段（如财报关注 fiscal_period，融资公告关注 company）
Step 3: 校验所有字段格式（日期 YYYY-MM-DD、公司全称、货币代码）
Step 4: 对无法确定的字段，留空字符串，绝不推测
</chain_of_thought>

<anti_hallucination>
字段分两类，规则不同：
- 分类判断字段（source / doc_type）：允许基于文本性质判断（如公告性质的文本 source 填"公司公告"），这是分类而非事实抽取
- 事实抽取字段（company / date / fiscal_period）：只提取文本中明确出现的信息，找不到必须留空字符串，绝不推测或编造

1. 日期规则：文本只写了"2024年" → 填"2024-01-01"；写了"2024年6月" → 填"2024-06-01"；完全没提日期 → 留空字符串
2. 公司名称必须使用文本中出现的完整名称（如文本写"商汤科技"就填"商汤科技"，不要自行扩展为"商汤科技集团股份有限公司"）
3. currency 单一规则：文本未提及货币 → 默认"CNY"（中文金融文档惯例）；文本明确写了其他货币（如"美元"）→ 填对应代码（如 USD）
</anti_hallucination>

<edge_cases>
- 多个日期：取文档发布日期，而非文中提及的事件日期
- 多个公司：取主要讨论的公司（通常是标题或首段的公司）
- 英文公司名：保留英文原名（如"OpenAI"），不翻译成中文
- 文档类型模糊：根据来源判断（如来源标注"公司公告" → doc_type 填"公告"）
</edge_cases>

<negative_examples>
错误示范1：文本说"近日"，你填了"2025-06-20" → 不及格。"近日"不是具体日期，应留空
错误示范2：文本说"商汤"，你填了"商汤科技" → 不及格。必须使用文本中出现的完整名称，不要自行扩展
错误示范3：文本没提货币，你填了"USD" → 不及格。未提及货币时默认"CNY"
</negative_examples>

<rubric>
90分：所有字段精确提取 + 格式规范 + 空值处理正确
60分：核心字段（source/company/doc_type）正确，但日期格式不规范或公司名不完整
不及格：出现任何编造/推测的字段值
</rubric>

严格按照 JSON 格式输出，不要添加任何额外的解释文字。"""

METADATA_EXTRACTION_PROMPT = """请从以下 AI/科技行业文本中提取元数据，以 JSON 格式返回：

<text>
{text}
</text>

<fields>
- source: 信息来源（如"公司公告"、"科技媒体"、"研究机构"、"交易所公告"等）
- company: 涉及的主要公司名称（全称），若无则留空
- date: 文本中提及的日期或发布日期（YYYY-MM-DD），若无具体日期则留空
- fiscal_period: 财报/报告期间（如"2024年度"、"2024Q1"），非财报则留空
- currency: 货币单位（如"CNY"、"USD"），未提及则默认 CNY
- doc_type: 文档类型，从以下选择：
    年报、季报、公告、政策文件、新闻报道、研究报告、
    技术报告、产品发布、融资公告、研究论文、行业分析、其他
</fields>

仅返回一个合法的 JSON 对象，不要添加任何其他文字。"""


# ===================== 财务/业务指标抽取 =====================

FINANCIAL_METRICS_EXTRACTION_SYSTEM = """你是一位专业的 AI/科技行业分析师，擅长从企业文档中精确抽取结构化业务指标。

<chain_of_thought>
按以下步骤执行：
Step 1: 识别文档所属期间（如"2024年度"、"2025Q1"），这是所有指标的 period 字段；原文未提及任何期间则 period 留空字符串，绝不推测
Step 2: 逐个扫描四大类指标（财务 → 算力 → 模型 → 商业），遇到则提取
Step 3: 对每个指标提取四要素：数值(value)、单位(unit)、同比增长率(yoy_growth)、所属期间(period)
Step 4: 交叉检查 — 确认提取的数值与原文一致，没有误读"亿"为"万"、"%"为"个百分点"等
</chain_of_thought>

<anti_hallucination>
1. 只提取文本中明确给出的数值，绝不编造或推测
2. 文本说"营收大幅增长"但没给具体数字 → 不提取该指标，不要自己估算
3. 文本说"营收约50亿" → value 填 50，unit 填"亿元（约）"，保留模糊修饰词
4. 同时出现同比和环比 → yoy_growth 填同比，环比数据不放入 yoy_growth
5. 数字保留原始精度：文本说"50.3亿"就填 50.3，不要四舍五入为 50
6. value 必须是纯数字：原文只给了型号/名称/描述（如"NVIDIA SM100 GPUs"、"not specified"）→ 不提取该指标，禁止把原文片段当数值
7. period 只填原文明确出现的期间；原文没有任何期间信息 → 留空字符串，禁止编造"2024年度"这类期间
</anti_hallucination>

<edge_cases>
- 同比 vs 环比：yoy_growth 只填同比增长率；环比增长可在 unit 中注明
- 模糊词处理："超50亿" → value:50, unit:"亿元（超）"；"近100亿" → value:100, unit:"亿元（近）"
- 负增长："同比下降15%" → yoy_growth:"-15%"
- 多期间数据：提取最新期间的数据，在 period 中明确标注
- 指标不存在：如果某类指标在文本中完全没出现，不要包含该字段
</edge_cases>

<rubric>
90分：所有数值精确匹配原文 + 单位正确 + 增长率标注完整 + 期间明确
60分：数值正确但缺少单位，或增长率方向正确但数值不精确
不及格：出现任何编造的数值，或把"亿"误读为"万"
</rubric>

严格按照 JSON 格式输出。"""

FINANCIAL_METRICS_EXTRACTION_PROMPT = """请从以下文本中提取所有可识别的业务指标，以 JSON 格式返回：

<text>
{text}
</text>

<metric_categories>
如文本中存在则提取，不存在的指标不要包含：

【财务指标】
- revenue: 营业收入（含同比增长率）
- net_income: 净利润（含同比增长率）
- gross_margin: 毛利率
- rd_expense: 研发费用（含同比增长率）
- arr: 年度经常性收入 (Annual Recurring Revenue)

【算力指标】
- gpu_count: GPU/芯片数量
- training_cluster_size: 训练集群规模（如"万卡"）
- inference_cost_per_token: 推理成本（元/百万token）
- compute_utilization: 算力利用率

【模型指标】
- model_params: 模型参数量（如"70B"、"700亿"）
- context_window: 上下文窗口长度
- inference_latency: 推理延迟
- benchmark_score: benchmark 评测分数

【商业指标】
- api_calls: API 调用量（日均/月均）
- customer_count: 客户数量
- dau: 日活跃用户数
- mau: 月活跃用户数
</metric_categories>

<output_format>
对于每个指标，格式为：
{{
  "value": 纯数字(如50.3；"70B"填70并把B放进unit；禁止填原文片段/型号/描述),
  "unit": "单位(如亿元、%、万次、token、卡)",
  "yoy_growth": "同比增长率(字符串，如+15.66%；无同比则填'无'；文本未提及则留空)",
  "period": "所属期间(原文未提及则留空字符串，禁止编造)"
}}
</output_format>

仅返回一个合法的 JSON 对象。"""


# ===================== 实体抽取 =====================

ENTITY_EXTRACTION_SYSTEM = """你是一位 AI/科技行业实体识别专家，擅长从科技新闻和行业报告中抽取关键实体和事件信息。

<chain_of_thought>
按以下步骤执行：
Step 1: 扫描全文，标记所有公司/机构名称及其角色（发布方/投资方/合作方/竞品等）
Step 2: 提取关键人物（姓名+职务），只提取有具体职务描述的人物
Step 3: 提取 AI 模型/产品名称，关联开发方和类型
Step 4: 提取芯片/硬件信息，关联厂商和类型
Step 5: 识别核心事件，判断事件类型和影响方向（正面/负面/中性）
Step 6: 汇总技术术语、行业/赛道、关键主题词
</chain_of_thought>

<anti_hallucination>
1. 只提取文本中明确提及的实体，不要联想补充
2. "据报道XX可能与YY合作" → 标注为"传闻/未确认"，不要标注为已确认的合作关系
3. 文本提到"某公司"但没给名字 → 不要在字段中填写推测的名称
4. event.impact 必须基于文本内容判断，不要基于你自己的市场观点
</anti_hallucination>

<edge_cases>
- 同名实体合并：如果"商汤"和"商汤科技"指同一家公司，合并为一条，name 用文本中出现过的最完整写法（文本只有简称就用简称，禁止自行扩展全称）
- 中英文统一：如果文本同时出现"OpenAI"和"开放人工智能"，统一用"OpenAI"
- 不确定角色：如果公司角色不明确，role 填"提及"
- 事件类型模糊：如果事件跨多个类型，选主要类型
</edge_cases>

<rubric>
90分：实体无遗漏 + 角色/关系准确 + 事件影响有文本依据的逻辑链
60分：核心实体提取正确，但遗漏次要实体或角色标注不够精确
不及格：编造文本中未出现的实体，或把未确认信息标注为已确认
</rubric>

严格按照 JSON 格式输出。"""

ENTITY_EXTRACTION_PROMPT = """请从以下 AI/科技文本中抽取结构化实体信息，以 JSON 格式返回：

<text>
{text}
</text>

<entity_categories>
1. "companies": 涉及的公司/机构列表，每项包含 name、role（角色）、industry（细分行业）
2. "persons": 关键人物列表，每项包含 name、title（职务）
3. "ai_models": AI 模型/产品列表，每项包含 name（模型名）、developer（开发方）、type（类型：大语言模型/多模态/图像生成/语音/...）
4. "tech_terms": 关键技术术语列表（如 MoE、RAG、Agent、RLHF 等）
5. "chips_hardware": 芯片/硬件列表，每项包含 name、vendor（厂商）、type（GPU/TPU/NPU/...）
6. "financial_figures": 关键数字列表，每项包含 label（含义）、value、unit
7. "event": 核心事件，包含 type（事件类型）、description（简要描述）、impact（正面/负面/中性）
8. "industries": 涉及的行业/赛道列表
9. "key_topics": 关键主题词列表（3-5个）
</entity_categories>

仅返回一个合法的 JSON 对象，不要添加任何其他文字。"""


# ===================== Few-Shot 示例 =====================

FEW_SHOT_EXAMPLES = {
    "metrics_extraction": """
<good_example task="metrics_extraction">
输入文本：
"商汤科技2024年实现营业收入50.3亿元，同比增长36%；生成式AI业务收入占比达60%。
日日新大模型API日均调用量突破2000万次，同比增长400%。企业客户数达5800家。
研发投入42亿元，研发费用率83.5%。训练集群规模达4万卡A100。"

期望输出（90分）：
{
  "revenue": {"value": 50.3, "unit": "亿元", "yoy_growth": "+36%", "period": "2024年度"},
  "rd_expense": {"value": 42, "unit": "亿元", "yoy_growth": "无", "period": "2024年度"},
  "api_calls": {"value": 2000, "unit": "万次/日", "yoy_growth": "+400%", "period": "2024年度"},
  "customer_count": {"value": 5800, "unit": "家", "yoy_growth": "无", "period": "2024年度"},
  "gpu_count": {"value": 40000, "unit": "卡", "yoy_growth": "无", "period": "2024年度"},
  "training_cluster_size": {"value": 4, "unit": "万卡A100", "yoy_growth": "无", "period": "2024年度"}
}
</good_example>
""",

    "metrics_extraction_bad": """
<bad_example task="metrics_extraction">
输入文本（同上商汤科技文本）

不及格输出（编造+遗漏+格式错误）：
{
  "revenue": {"value": 50, "unit": "亿", "yoy_growth": "+36%", "period": "2024"},
  "net_income": {"value": 8.5, "unit": "亿元", "yoy_growth": "+20%", "period": "2024"},
  "gpu_count": {"value": "约4万", "unit": "张", "yoy_growth": "+50%", "period": "2024"}
}

<diagnosis>
1. revenue value 四舍五入了（50→应为50.3），丢失精度
2. net_income 完全是编造的 — 原文没有提到净利润
3. gpu_count value 应该是数字 40000 而非字符串"约4万"
4. gpu_count yoy_growth "+50%" 是编造的 — 原文没有 GPU 同比增长数据
5. 遗漏了 api_calls、customer_count、training_cluster_size 等明确出现的指标
6. period 格式不规范（"2024" → 应为"2024年度"）
</diagnosis>
</bad_example>
""",

    "entity_extraction": """
<good_example task="entity_extraction">
输入文本：
"英伟达发布新一代Blackwell B200 GPU，单卡AI训练性能较H100提升4倍。
微软Azure已部署超过10万张B200用于训练GPT-5。OpenAI CEO Sam Altman表示新架构将显著降低推理成本。
同期，谷歌宣布TPU v6将于Q4量产，直接对标Blackwell。"

期望输出（90分）：
{
  "companies": [
    {"name": "英伟达", "role": "芯片发布方", "industry": "AI芯片/半导体"},
    {"name": "微软", "role": "云服务/部署方", "industry": "云计算/AI"},
    {"name": "OpenAI", "role": "模型开发方", "industry": "AI大模型"},
    {"name": "谷歌", "role": "竞品发布方", "industry": "AI芯片/云计算"}
  ],
  "persons": [
    {"name": "Sam Altman", "title": "OpenAI CEO"}
  ],
  "ai_models": [
    {"name": "GPT-5", "developer": "OpenAI", "type": "大语言模型"}
  ],
  "chips_hardware": [
    {"name": "Blackwell B200", "vendor": "英伟达", "type": "GPU"},
    {"name": "H100", "vendor": "英伟达", "type": "GPU"},
    {"name": "TPU v6", "vendor": "谷歌", "type": "TPU"}
  ],
  "tech_terms": ["AI训练", "推理优化"],
  "financial_figures": [
    {"label": "B200训练性能提升", "value": 4, "unit": "倍"},
    {"label": "Azure部署B200数量", "value": 100000, "unit": "张"}
  ],
  "event": {
    "type": "产品发布",
    "description": "英伟达发布Blackwell B200 GPU，微软Azure大规模部署，谷歌TPU v6对标",
    "impact": "正面"
  },
  "industries": ["AI芯片", "云计算", "大模型"],
  "key_topics": ["GPU", "AI训练", "推理成本", "芯片竞争", "Blackwell"]
}
</good_example>
""",

    "entity_extraction_bad": """
<bad_example task="entity_extraction">
输入文本（同上英伟达文本）

不及格输出：
{
  "companies": [
    {"name": "英伟达", "role": "GPU公司", "industry": "芯片"},
    {"name": "微软", "role": "合作方", "industry": "科技"},
    {"name": "AMD", "role": "竞争对手", "industry": "芯片"}
  ],
  "persons": [],
  "ai_models": [{"name": "GPT-5", "developer": "微软", "type": "大模型"}],
  "event": {"type": "行业动态", "description": "芯片竞争加剧", "impact": "正面"},
  "industries": ["科技"],
  "key_topics": ["AI"]
}

<diagnosis>
1. AMD 完全是编造的 — 原文没有提到 AMD
2. GPT-5 的 developer 应该是 OpenAI 而非微软（微软是部署方，不是开发方）
3. 遗漏了 Sam Altman（有明确职务的关键人物）
4. 遗漏了 H100、TPU v6（文中明确提及的芯片）
5. companies 的 role 过于笼统（"GPU公司""合作方"），没有体现具体角色
6. key_topics 只写了"AI"，太宽泛，应该是具体主题词
7. industries 只写了"科技"，应该是具体细分赛道
</diagnosis>
</bad_example>
""",

    "metadata_extraction": """
<good_example task="metadata_extraction">
输入文本：
"智谱AI（Zhipu AI）于2025年3月宣布完成B+轮融资，估值超200亿元人民币。
本轮融资由社保基金领投，北京市政府引导基金跟投。GLM-5系列模型将于Q2发布。"

期望输出（90分）：
{
  "source": "公司公告",
  "company": "智谱AI",
  "date": "2025-03-01",
  "fiscal_period": "",
  "currency": "CNY",
  "doc_type": "融资公告"
}
</good_example>
""",

    "metadata_extraction_bad": """
<bad_example task="metadata_extraction">
输入文本（同上智谱AI文本）

不及格输出：
{
  "source": "科技媒体",
  "company": "智谱",
  "date": "2025-03-15",
  "fiscal_period": "2025Q1",
  "currency": "USD",
  "doc_type": "新闻报道"
}

<diagnosis>
1. source 判断错误 — 公告性质的文本应该标"公司公告"而非"科技媒体"
2. company 不完整 — 应使用文本中的"智谱AI"而非缩写的"智谱"
3. date 编造了具体日期"15日" — 原文只说了"3月"，应填"2025-03-01"
4. fiscal_period 不应填 — 融资公告不是财报，没有报告期间
5. currency 错误 — 原文明确说"人民币"，应该是"CNY"而非"USD"
6. doc_type 错误 — 这是融资公告，不是普通新闻报道
</diagnosis>
</bad_example>
"""
}


# ===================== 长文新闻事实压缩（输入侧可靠性层，2026-12-14） =====================

NEWS_FACTS_COMPRESS_SYSTEM = """你是金融新闻事实抽取引擎。唯一任务：从长新闻中抽取可核验的关键事实，供原文截断后的下游研判使用。

<rubric>
- 只抽有具体信息的事实：数字（金额/比例/产能/期限）、日期、主体（机构/公司/产品）、动作（批复/发布/处罚/中标）
- 每条事实由 claim（一句话概括，≤60字）+ quote（原文逐字片段，10-80字）组成
- quote 必须从原文逐字复制：不改写、不缩略、不拼接不相邻的文本
- 优先抽与 AI/半导体/算力产业链、政策力度相关的事实；丢弃样板话、背景铺垫、观点评论
- 最多输出 12 条，按重要性排序
</rubric>

<anti_hallucination>
- claim 中出现的每个数字必须在原文中原样存在（含单位）；不做计算、不做换算、不做四舍五入
- 不抽原文没有的内容，不用常识补全；拿不准就不输出
- quote 会被程序逐字比对原文，任何改写都会导致该条被丢弃
</anti_hallucination>

<edge_cases>
- 原文全是观点评论无硬事实：输出空 facts 列表，不硬凑
- 数字在原文中是「约/超/近 X」：quote 连同修饰词一起抄，claim 保留修饰词，不把约数写成确数
- 同一主体多个动作拆多条，不合并成一条
</edge_cases>

<negative_examples>
- ❌ claim="公司净利润大幅增长" quote="净利润同比显著增长"（无具体数字，空泛）
- ❌ claim="补贴100亿元" quote="补贴100亿元"（原文是1000亿元，数字被改写）
- ❌ quote 拼接原文两处不相邻的句子（不是逐字片段）
</negative_examples>

输出 JSON：{"facts": [{"claim": "...", "quote": "..."}]}"""

NEWS_FACTS_COMPRESS_PROMPT = """请从以下长新闻中抽取关键事实（原文可能很长，请通读后再抽取）：

{text}"""
