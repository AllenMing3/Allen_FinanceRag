"""
DeepSeek API 客户端（OpenAI 兼容 Chat Completions）

模块路径沿用历史文件名 dashscope_client.py（避免大范围改 import 路径）；
实现已切换为 DeepSeek 官方 API：https://api.deepseek.com

可用模型（2026-12 GET /models 实测）：deepseek-flash / deepseek-v4-pro

能力边界：DeepSeek 仅提供 Chat（含 function calling），不提供 Embedding / Rerank /
联网搜索 / 图片理解；缺失能力由上层按可选能力降级处理。
"""
import os
import json
import logging
from typing import List, Dict, Optional, Union
from dataclasses import dataclass, field

import httpx

logger = logging.getLogger(__name__)

_DEFAULT_BASE_URL = "https://api.deepseek.com"
_CHAT_TIMEOUT = httpx.Timeout(300.0, connect=10.0)


# ===================== 数据类 =====================

@dataclass
class LLMResponse:
    content: str
    model: str
    usage: Dict = field(default_factory=dict)
    finish_reason: str = ""
    tool_calls: List[Dict] = field(default_factory=list)  # function calling 返回的工具调用


# ===================== LLM 客户端 =====================

class DeepSeekLLM:
    """DeepSeek Chat 模型客户端（OpenAI 兼容协议）"""

    def __init__(
        self,
        api_key: Optional[str] = None,
        model: str = "deepseek-flash",
        temperature: float = 0.0,
        max_tokens: int = 4096,
        top_p: float = 0.9,
        base_url: str = _DEFAULT_BASE_URL,
    ):
        self.api_key = api_key if api_key is not None else os.getenv("DEEPSEEK_API_KEY", "")
        self.model = model
        self.temperature = temperature
        self.max_tokens = max_tokens
        self.top_p = top_p
        self.base_url = (base_url or _DEFAULT_BASE_URL).rstrip("/")
        self.chat_url = f"{self.base_url}/chat/completions"

    # ---------- Chat Completions 传输 ----------

    def _chat_payload(self, msgs: List[Dict], **kwargs) -> Dict:
        """构造请求体。deepseek-flash 默认开启思考、reasoning 会挤占 max_tokens 导致
        JSON 截断/空输出；默认发 thinking={"type":"disabled"} 关闭，需要深思考时
        调用方可显式传 enable_thinking=True。"""
        enable_thinking = bool(kwargs.get("enable_thinking", False))
        return {
            "model": self.model,
            "messages": msgs,
            "temperature": kwargs.get("temperature", self.temperature),
            "max_tokens": kwargs.get("max_tokens", self.max_tokens),
            "top_p": kwargs.get("top_p", self.top_p),
            "thinking": {"type": "enabled" if enable_thinking else "disabled"},
        }

    def _post_chat(self, payload: Dict) -> Dict:
        """非流式调用 Chat Completions，返回响应 JSON。

        非 200 / 网络异常统一抛 RuntimeError（LLMCaller 的重试契约只捕获 RuntimeError）。
        """
        try:
            r = httpx.post(
                self.chat_url,
                headers={"Authorization": f"Bearer {self.api_key}"},
                json=payload,
                timeout=_CHAT_TIMEOUT,
            )
        except httpx.HTTPError as e:
            raise RuntimeError(f"DeepSeek LLM error: {e}") from e
        if r.status_code != 200:
            try:
                msg = (r.json().get("error") or {}).get("message") or r.text[:200]
            except ValueError:
                msg = r.text[:200]
            raise RuntimeError(
                f"DeepSeek LLM error: code={r.status_code}, message={msg}"
            )
        return r.json()

    # ---------- 单轮 ----------

    def chat(
        self,
        messages: Union[str, List[Dict]],
        system: Optional[str] = None,
        **kwargs,
    ) -> LLMResponse:
        """单轮对话"""
        if isinstance(messages, str):
            msgs = []
            if system:
                msgs.append({"role": "system", "content": system})
            msgs.append({"role": "user", "content": messages})
        else:
            msgs = list(messages)

        data = self._post_chat(self._chat_payload(msgs, **kwargs))
        choice = (data.get("choices") or [{}])[0]
        msg = choice.get("message") or {}
        return LLMResponse(
            content=msg.get("content") or "",
            model=self.model,
            usage=data.get("usage") or {},
            finish_reason=choice.get("finish_reason") or "",
        )

    # ---------- Function Calling ----------

    def chat_with_tools(
        self,
        messages: List[Dict],
        tools: List[Dict],
        tool_choice: str = "auto",
        **kwargs,
    ) -> LLMResponse:
        """Function Calling 模式 — 发送 tools 定义，解析 LLM 返回的工具调用。

        DeepSeek 支持 OpenAI 兼容的 tools/tool_choice 参数。

        Args:
            messages: 对话历史
            tools: 工具定义列表 (OpenAI JSON Schema 格式)
            tool_choice: "auto" | "required" | "none" | {"type": "function", "function": {"name": "xxx"}}
            **kwargs: 覆盖 temperature/max_tokens 等

        Returns:
            LLMResponse，其中 tool_calls 包含 LLM 选择的工具调用
        """
        payload = self._chat_payload(messages, **kwargs)
        payload["tools"] = tools
        payload["tool_choice"] = tool_choice
        data = self._post_chat(payload)
        choice = (data.get("choices") or [{}])[0]
        msg = choice.get("message") or {}
        tool_calls = [dict(tc) for tc in (msg.get("tool_calls") or [])]
        return LLMResponse(
            content=msg.get("content") or "",
            model=self.model,
            usage=data.get("usage") or {},
            finish_reason=choice.get("finish_reason") or "",
            tool_calls=tool_calls,
        )

    # ---------- 多模态 (图片理解，占位) ----------

    def describe_image(
        self,
        image_path: str,
        prompt: str = "请详细描述这张图片的所有可见内容。",
        **kwargs,
    ) -> LLMResponse:
        """DeepSeek 官方文本 API 不支持图片理解；保留方法签名让工具层优雅降级。"""
        abs_path = os.path.abspath(image_path)
        if not os.path.isfile(abs_path):
            raise FileNotFoundError(f"图片文件不存在: {abs_path}")
        raise RuntimeError("DeepSeek API 不支持图片理解（仅文本 Chat 模型），图片解析不可用")

    # ---------- 流式 ----------

    def chat_stream(
        self,
        messages: Union[str, List[Dict]],
        system: Optional[str] = None,
        **kwargs,
    ):
        """流式对话 — 返回生成器"""
        if isinstance(messages, str):
            msgs = []
            if system:
                msgs.append({"role": "system", "content": system})
            msgs.append({"role": "user", "content": messages})
        else:
            msgs = list(messages)

        payload = self._chat_payload(msgs, **kwargs)
        payload["stream"] = True
        try:
            with httpx.stream(
                "POST", self.chat_url,
                headers={"Authorization": f"Bearer {self.api_key}"},
                json=payload,
                timeout=_CHAT_TIMEOUT,
            ) as r:
                if r.status_code != 200:
                    r.read()
                    raise RuntimeError(f"DeepSeek stream error: {r.text[:200]}")
                for line in r.iter_lines():
                    if not line.startswith("data:"):
                        continue
                    data_str = line[5:].strip()
                    if data_str == "[DONE]":
                        break
                    chunk = json.loads(data_str)
                    choices = chunk.get("choices") or []
                    if not choices:
                        continue  # 尾部 usage-only chunk
                    delta = (choices[0].get("delta") or {}).get("content") or ""
                    finish = choices[0].get("finish_reason") or ""
                    yield delta, finish
        except httpx.HTTPError as e:
            raise RuntimeError(f"DeepSeek stream error: {e}") from e


# 兼容旧名（模块/类名切换前的 import 路径）
DashScopeLLM = DeepSeekLLM


# ===================== 便捷工厂 =====================

_client_cache: Dict[str, object] = {}


def create_client(
    client_type: str = "llm",
    api_key: Optional[str] = None,
    **kwargs,
):
    """创建 DeepSeek 客户端（仅支持 llm，兼容旧调用签名）"""
    key = api_key if api_key is not None else os.getenv("DEEPSEEK_API_KEY", "")
    cache_key = f"{client_type}:{key}:{kwargs}"

    if cache_key in _client_cache:
        return _client_cache[cache_key]

    if not key:
        raise ValueError(
            "请设置 DEEPSEEK_API_KEY 环境变量或传入 api_key"
        )

    if client_type != "llm":
        raise ValueError(
            f"DeepSeek API 仅提供 LLM Chat，不支持: {client_type}"
        )

    client = DeepSeekLLM(api_key=key, **kwargs)
    _client_cache[cache_key] = client
    return client


def get_llm(**kwargs):
    """获取 LLM 单例"""
    return create_client("llm", **kwargs)
