"""
LLM hook — 全局单点绑定 + 统一调用封装

收口分散各处的 LLM 注入与调用样板：
- 工具模块不再各自维护 `_llm_ref` / `inject_*_llm`，统一用 bound_llm() 取实例
- 业务模块不再重复 `from ...caller import LLMCaller` + 实例化，统一走 llm_call / llm_json

规则：
- create_financial_registry() 启动时单点 bind_llm(llm)（None 即解绑）
- 显式传入的 llm 始终优先（直调链路 / 测试 stub 不被全局绑定覆盖）
- 无可用 LLM 时 llm_call / llm_json 返回 None，调用方保持各自的降级语义
- LLMCaller 运行时从 caller 模块属性解析，兼容测试 monkeypatch
"""
from financial_rag.llm import caller as _caller_mod

_llm_ref = {"llm": None}


def bind_llm(llm) -> None:
    """全局绑定 LLM 实例；传 None 解绑。"""
    _llm_ref["llm"] = llm


def bound_llm():
    """当前全局绑定的 LLM 实例（未绑定返回 None）。"""
    return _llm_ref["llm"]


def _resolve(llm=None):
    return llm if llm is not None else _llm_ref["llm"]


def llm_call(messages, *, llm=None, system=None, **kwargs):
    """统一文本调用。显式 llm 优先，缺省全局绑定；无 LLM 返回 None。"""
    target = _resolve(llm)
    if target is None:
        return None
    return _caller_mod.LLMCaller(target).call(messages, system=system, **kwargs)


def llm_json(messages, *, llm=None, system=None, **kwargs):
    """统一 JSON 调用。显式 llm 优先，缺省全局绑定；无 LLM 返回 None。

    return_meta=True 时原样返回 (data, meta) 二元组。
    """
    target = _resolve(llm)
    if target is None:
        return None
    return _caller_mod.LLMCaller(target).call_json(messages, system=system, **kwargs)
