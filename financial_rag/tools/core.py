"""
能力注册中心 — 集中管理所有 Agent 可通过 Function Calling 调起的能力

设计思路:
    每个能力是一个 FunctionDef（name + description + JSON Schema + callback），
    注册到 FunctionRegistry。
    LLM 根据用户意图通过 function calling 选择能力 → ToolExecutor 执行 → 结果回传。

用法:
    >>> from financial_rag.tools import FunctionRegistry, FunctionDef, ToolExecutor
    >>> registry = FunctionRegistry()
    >>> @registry.register()
    ... def search_data(query: str, top_k: int = 5) -> dict: ...
    >>> executor = ToolExecutor(registry)
    >>> results = executor.run("search_data", {"query": "茅台营收", "top_k": 3})
"""
import json
import time
import logging
from typing import Dict, List, Optional, Callable, Any, Union
from dataclasses import dataclass, field
from concurrent.futures import ThreadPoolExecutor, as_completed

logger = logging.getLogger(__name__)


# ===================== 数据类 =====================

@dataclass
class FunctionDef:
    """单个能力的完整定义 — name + description + JSON Schema + callback"""
    name: str                           # 函数名（LLM 选能力用的 key）
    description: str                    # 功能描述（给 LLM 看）
    parameters: Dict                    # JSON Schema 格式的 parameters
    callback: Callable                  # 实际执行的函数
    category: str = "general"           # 分类: retrieval | analysis | compute | data
    require_context: bool = False       # 是否需要检索上下文
    timeout_sec: float = 30.0           # 执行超时
    tags: List[str] = field(default_factory=list)

    def to_openai_schema(self) -> Dict:
        """转换为 OpenAI/DashScope 兼容的 tool schema"""
        return {
            "type": "function",
            "function": {
                "name": self.name,
                "description": self.description,
                "parameters": self.parameters,
            },
        }


@dataclass
class ToolCallRequest:
    """LLM 返回的工具调用请求"""
    id: str                             # 调用 ID
    name: str                           # 函数名
    arguments: Dict[str, Any] = field(default_factory=dict)

    @classmethod
    def from_llm(cls, tool_call: Dict) -> "ToolCallRequest":
        func = tool_call.get("function", {})
        args = func.get("arguments", "{}")
        if isinstance(args, str):
            try:
                args = json.loads(args)
            except json.JSONDecodeError:
                args = {}
        return cls(
            id=tool_call.get("id", ""),
            name=func.get("name", ""),
            arguments=args,
        )


@dataclass
class ToolCallResult:
    """工具调用执行结果"""
    call_id: str
    name: str
    success: bool
    result: Any = None
    error: str = ""
    elapsed_ms: float = 0
    token_count: int = 0

    def to_llm_message(self) -> Dict:
        """转换为 tool 角色的消息，回传给 LLM"""
        content = json.dumps(self.result, ensure_ascii=False) if self.success else f"错误: {self.error}"
        return {
            "role": "tool",
            "tool_call_id": self.call_id,
            "content": content,
        }


@dataclass
class ToolCallStats:
    """一次 Function Calling 会话的统计"""
    query: str
    calls: List[ToolCallResult] = field(default_factory=list)
    total_elapsed_ms: float = 0
    total_tokens: int = 0
    rounds: int = 0  # 多轮调用轮次

    @property
    def succeeded(self) -> int:
        return sum(1 for c in self.calls if c.success)

    @property
    def failed(self) -> int:
        return sum(1 for c in self.calls if not c.success)

    @property
    def tools_used(self) -> List[str]:
        return list(set(c.name for c in self.calls))


# ===================== 注册中心 =====================

class FunctionRegistry:
    """能力注册中心 — 集中管理所有可调用的能力。

    支持两种注册方式:
    1. 装饰器: @registry.register() 装饰普通函数
    2. 显式注册: registry.add(FunctionDef(...))
    """

    def __init__(self, name: str = "default"):
        self.name = name
        self._functions: Dict[str, FunctionDef] = {}

    # ---------- 注册 ----------

    def register(
        self,
        name: str = None,
        description: str = None,
        parameters: Dict = None,
        *,
        category: str = "general",
        require_context: bool = False,
        timeout_sec: float = 30.0,
        tags: List[str] = None,
    ):
        """装饰器 — 自动从函数签名推断 parameters schema"""

        def decorator(fn: Callable):
            func_name = name or fn.__name__
            func_desc = description or (fn.__doc__ or "").strip().split("\n")[0]
            func_params = parameters or _infer_parameters(fn)

            self._functions[func_name] = FunctionDef(
                name=func_name,
                description=func_desc,
                parameters=func_params,
                callback=fn,
                category=category,
                require_context=require_context,
                timeout_sec=timeout_sec,
                tags=tags or [],
            )
            return fn

        return decorator

    def add(self, func_def: FunctionDef):
        """显式注册一个能力"""
        self._functions[func_def.name] = func_def

    # ---------- 查询 ----------

    def get(self, name: str) -> Optional[FunctionDef]:
        return self._functions.get(name)

    def can_handle(self, name: str) -> bool:
        return name in self._functions

    def to_openai_schemas(self) -> List[Dict]:
        """导出为 DashScope/OpenAI 兼容的 tools 参数"""
        return [f.to_openai_schema() for f in self._functions.values()]

    @property
    def functions(self) -> Dict[str, FunctionDef]:
        return dict(self._functions)

    def __len__(self) -> int:
        return len(self._functions)

    def __repr__(self) -> str:
        cats = {}
        for f in self._functions.values():
            cats.setdefault(f.category, []).append(f.name)
        lines = [f"FunctionRegistry('{self.name}') — {len(self._functions)} 个能力:"]
        for cat, names in sorted(cats.items()):
            lines.append(f"  [{cat}] {', '.join(names)}")
        return "\n".join(lines)


# ===================== 执行器 =====================

class ToolExecutor:
    """能力执行器 — 接收 LLM 的工具调用请求，执行并返回结果"""

    def __init__(self, registry: FunctionRegistry, max_workers: int = 8):
        self.registry = registry
        self.max_workers = max_workers

    def execute(self, request: ToolCallRequest) -> ToolCallResult:
        """执行单个工具调用"""
        t0 = time.time()
        func_def = self.registry.get(request.name)

        if not func_def:
            return ToolCallResult(
                call_id=request.id, name=request.name, success=False,
                error=f"未知能力: {request.name}",
                elapsed_ms=(time.time() - t0) * 1000,
            )

        try:
            result = func_def.callback(**request.arguments)
            elapsed = (time.time() - t0) * 1000
            token_count = _estimate_tokens(str(result))
            return ToolCallResult(
                call_id=request.id, name=request.name, success=True,
                result=result, elapsed_ms=elapsed, token_count=token_count,
            )
        except Exception as e:
            elapsed = (time.time() - t0) * 1000
            logger.warning(f"工具执行失败 [{request.name}]: {e}")
            return ToolCallResult(
                call_id=request.id, name=request.name, success=False,
                error=str(e), elapsed_ms=elapsed,
            )

    def execute_batch(self, requests: List[ToolCallRequest]) -> List[ToolCallResult]:
        """并行执行多个工具调用（同一 phase 内可并行）"""
        if not requests:
            return []
        if len(requests) == 1:
            return [self.execute(requests[0])]

        results_map: Dict[str, ToolCallResult] = {}
        with ThreadPoolExecutor(max_workers=min(self.max_workers, len(requests))) as pool:
            futures = {pool.submit(self.execute, r): r.id for r in requests}
            for f in as_completed(futures):
                result = f.result()
                results_map[futures[f]] = result
        return [results_map[r.id] for r in requests]

    def execute_and_report(
        self, requests: List[ToolCallRequest], scorecard=None
    ) -> List[ToolCallResult]:
        """执行并自动记录到打分卡"""
        results = self.execute_batch(requests)
        if scorecard:
            for r in results:
                stage_key = f"tool_{r.name}"
                score = 0.9 if r.success else 0.2
                scorecard.record(
                    stage_key,
                    f"[能力] {r.name}",
                    score,
                    elapsed_ms=r.elapsed_ms,
                    details={"success": r.success, "tokens": r.token_count,
                              "error": r.error if not r.success else ""},
                )
        return results


# ---- 分类映射 ----

CATEGORIES = {
    "retrieval": "检索类 — 从知识库获取数据",
    "analysis": "分析类 — 计算比率、对比、趋势分析",
    "compute": "计算类 — 通用数学/统计计算",
    "data": "数据类 — 实时数据获取（新闻、公告、行情等）",
}


# ===================== 工具函数 =====================

def _infer_parameters(fn: Callable) -> Dict:
    """从函数签名 + docstring 自动推断 parameters JSON Schema"""
    import inspect
    sig = inspect.signature(fn)
    props = {}
    required = []

    for pname, param in sig.parameters.items():
        if pname in ("self", "cls"):
            continue
        ptype = "string"
        if param.annotation is not inspect.Parameter.empty:
            anno = param.annotation
            if anno is int:
                ptype = "integer"
            elif anno is float:
                ptype = "number"
            elif anno is bool:
                ptype = "boolean"
            elif anno is list or str(anno).startswith("typing.List"):
                ptype = "array"
            elif anno is dict or str(anno).startswith("typing.Dict"):
                ptype = "object"

        prop_def = {"type": ptype}
        if param.default is not inspect.Parameter.empty:
            prop_def["default"] = param.default
        else:
            required.append(pname)
        props[pname] = prop_def

    return {
        "type": "object",
        "properties": props,
        "required": required,
    }


def _estimate_tokens(text: str) -> int:
    """粗略估计文本 token 数（中文约 1 字 1 token，英文约 4 字符 1 token）"""
    cn = sum(1 for c in text if '\u4e00' <= c <= '\u9fff')
    en = len(text) - cn
    return cn + en // 4


# ===================== 注册中心工厂 =====================

def create_financial_registry(retriever=None, llm=None) -> FunctionRegistry:
    """创建预置金融能力的注册中心

    Args:
        retriever: 可选的 HybridRetriever 实例 (注入分析工具)
        llm: 可选的 DashScopeLLM 实例 (注入抽取工具)
    """
    registry = FunctionRegistry(name="financial")

    # 注入抽取工具的 LLM
    from financial_rag.tools.extraction.extraction_tools import inject_extraction_llm, EXTRACTION_TOOLS
    if llm:
        inject_extraction_llm(llm)

    # ---- 抽取类 (ExtractionAgent / IngestionAgent 调用) ----
    for tool_def in EXTRACTION_TOOLS:
        registry.add(tool_def)

    # ---- ETF K线报告类（高级封装，含统计分析 + Markdown）----
    from financial_rag.tools.data.kline_tools import KLINE_REPORT_TOOL
    registry.add(KLINE_REPORT_TOOL)

    # ---- 事件影响分析工具（日期事件 → 利好/利空 + 影响因子）----
    from financial_rag.tools.analysis.event_impact_tools import EVENT_IMPACT_TOOLS, inject_event_llm
    if llm:
        inject_event_llm(llm)
    for tool_def in EVENT_IMPACT_TOOLS:
        registry.add(tool_def)

    # ---- K线技术分析工具 (供 KLineAgent 调用) ----
    from financial_rag.tools.data.kline_tools import KLINE_ANALYSIS_TOOLS, inject_kline_llm
    if llm:
        inject_kline_llm(llm)
    for tool_def in KLINE_ANALYSIS_TOOLS:
        registry.add(tool_def)

    # ---- 评分工具 (供 ScoringAgent 调用) ----
    from financial_rag.tools.analysis.scoring_tools import SCORING_TOOLS
    for tool_def in SCORING_TOOLS:
        registry.add(tool_def)

    # ---- 报告合成工具 (供 ReportAgent 调用) ----
    from financial_rag.tools.analysis.report_tools import REPORT_TOOLS, inject_report_llm
    if llm:
        inject_report_llm(llm)
    for tool_def in REPORT_TOOLS:
        registry.add(tool_def)

    # ---- 深度分析工具 ----
    from financial_rag.tools.analysis.analysis_tools import ANALYSIS_TOOLS, inject_analysis_deps
    inject_analysis_deps(llm=llm, retriever=retriever, kb_built=retriever is not None)
    for tool_def in ANALYSIS_TOOLS:
        registry.add(tool_def)

    # ---- 追问问答工具（新闻解读后的持续对话）----
    # cm 在 app_state 中晚于本工厂创建，届时需二次全量注入
    from financial_rag.tools.analysis.conversation_tools import CONVERSATION_TOOLS, inject_conversation_deps
    inject_conversation_deps(llm=llm)
    for tool_def in CONVERSATION_TOOLS:
        registry.add(tool_def)

    # ---- 文档解析工具（PDF + 图片多模态）----
    from financial_rag.tools.extraction.document_parse_tools import DOCUMENT_PARSE_TOOLS, inject_document_parse_llm
    if llm:
        inject_document_parse_llm(llm)
    for tool_def in DOCUMENT_PARSE_TOOLS:
        registry.add(tool_def)

    # ---- 研判闭环工具（建档 / 行情参考 / 人工裁决）----
    from financial_rag.tools.analysis.verdict_tools import VERDICT_TOOLS
    for tool_def in VERDICT_TOOLS:
        registry.add(tool_def)

    return registry


# ===================== 会话管理 =====================

class ToolCallSession:
    """
    Function Calling 会话管理器

    封装完整的 LLM function calling 循环:
    1. 发送用户消息 + tools → LLM 返回 tool_calls
    2. 执行 tool_calls → 结果作为 tool 消息回传
    3. LLM 综合结果生成最终回答
    """

    def __init__(
        self,
        llm,
        registry: FunctionRegistry,
        executor: ToolExecutor = None,
        system_prompt: str = "",
        max_rounds: int = 5,
        verbose: bool = False,
    ):
        self.llm = llm
        self.registry = registry
        self.executor = executor or ToolExecutor(registry)
        self.system_prompt = system_prompt or (
            "你是专业金融分析师。当需要具体数据时，请调用提供的工具函数获取。"
            "如果工具返回了数据，基于数据给出准确的分析结论。"
            "不要捏造任何具体数字，不确定的数据请说明。"
        )
        self.max_rounds = max_rounds
        self.verbose = verbose

    def run(self, query: str, scorecard=None) -> ToolCallStats:
        """
        执行一次完整的 function calling 会话

        Args:
            query: 用户问题
            scorecard: 可选，PipelineScoreCard 用于记录每个工具调用的评分

        Returns:
            ToolCallStats 包含所有工具调用和执行统计
        """
        stats = ToolCallStats(query=query)
        messages = [
            {"role": "system", "content": self.system_prompt},
            {"role": "user", "content": query},
        ]
        tools = self.registry.to_openai_schemas()
        final_answer = ""

        t_session = time.time()

        for round_num in range(self.max_rounds):
            if self.verbose:
                logger.info(f"[Round {round_num + 1}] 发送 {len(tools)} 个 tools")

            # 调用 LLM
            t_call = time.time()
            resp = self._call_llm(messages, tools)
            call_elapsed = (time.time() - t_call) * 1000

            # LLM 没有 tool call → 最终回答
            if not resp.tool_calls:
                final_answer = resp.content
                if self.verbose:
                    logger.info(f"[Round {round_num + 1}] 无 tool call, 最终回答: {resp.content[:100]}...")
                break

            # 执行工具调用
            if self.verbose:
                names = [tc.get("function", {}).get("name", "?") for tc in resp.tool_calls]
                logger.info(f"[Round {round_num + 1}] LLM 选择了: {names}")

            requests = [ToolCallRequest.from_llm(tc) for tc in resp.tool_calls]
            results = self.executor.execute_and_report(requests, scorecard)
            stats.calls.extend(results)
            stats.rounds = round_num + 1

            # 构建下一轮消息
            messages.append({"role": "assistant", "content": resp.content or "",
                             "tool_calls": resp.tool_calls})
            for r in results:
                messages.append(r.to_llm_message())

        stats.total_elapsed_ms = (time.time() - t_session) * 1000
        stats.total_tokens = sum(r.token_count for r in stats.calls)

        if self.verbose:
            logger.info(
                f"会话完成: {stats.rounds} 轮, {stats.succeeded}/{len(stats.calls)} 个工具成功, "
                f"耗时 {stats.total_elapsed_ms:.0f}ms"
            )

        # 记录汇总到打分卡
        if scorecard:
            avg_score = sum(
                (0.9 if c.success else 0.2) for c in stats.calls
            ) / max(len(stats.calls), 1) if stats.calls else 0
            scorecard.record(
                "tool_session_summary",
                "Function Calling 汇总",
                avg_score,
                elapsed_ms=stats.total_elapsed_ms,
                details={
                    "rounds": stats.rounds,
                    "tools_used": stats.tools_used,
                    "succeeded": stats.succeeded,
                    "failed": stats.failed,
                },
            )

        return stats

    def _call_llm(self, messages: List[Dict], tools: List[Dict]):
        """调用 LLM 并解析 tool_calls"""
        try:
            resp = self.llm.chat_with_tools(
                messages=messages,
                tools=tools,
                tool_choice="auto",
            )
            return resp
        except AttributeError:
            # 回退：LLM 不支持 chat_with_tools，用普通 chat + 手动解析
            logger.warning("LLM 不支持 chat_with_tools，回退到普通 chat")
            tool_desc = "\n".join(
                f"- {t['function']['name']}: {t['function']['description']}"
                for t in tools
            )
            fallback_msg = (
                f"你可以调用以下工具:\n{tool_desc}\n\n"
                f"如果需要调用工具，请用 JSON 格式回复: "
                f'{{"tool": "函数名", "args": {{...}}}}\n'
                f"如果直接回答即可，正常回复。"
            )
            messages.append({"role": "system", "content": fallback_msg})
            resp = self.llm.chat(messages=messages)
            # 尝试解析 JSON tool call
            content = resp.content
            # 简单包装：如果检测到 JSON，手动执行
            resp.tool_calls = _try_parse_fallback_tool(content)
            return resp


def _try_parse_fallback_tool(text: str) -> List[Dict]:
    """尝试从文本中解析 JSON tool call（回退模式）"""
    import re
    # 查找 JSON 块: {"tool": "xxx", "args": {...}}
    match = re.search(r'\{[^{}]*"tool"\s*:\s*"(\w+)"[^{}]*"args"\s*:\s*(\{[^}]+\})[^{}]*\}', text)
    if match:
        name = match.group(1)
        try:
            args = json.loads(match.group(2))
            return [{
                "id": "fallback_0",
                "type": "function",
                "function": {"name": name, "arguments": json.dumps(args, ensure_ascii=False)},
            }]
        except json.JSONDecodeError:
            pass
    return []


# ===================== 便捷工厂 =====================

def create_tool_session(
    llm,
    retriever=None,
    registry: FunctionRegistry = None,
    executor: ToolExecutor = None,
    **kwargs,
) -> ToolCallSession:
    """快速创建 ToolCallSession"""
    if registry is None:
        registry = create_financial_registry(retriever=retriever, llm=llm)
    if executor is None:
        executor = ToolExecutor(registry)
    return ToolCallSession(llm=llm, registry=registry, executor=executor, **kwargs)
