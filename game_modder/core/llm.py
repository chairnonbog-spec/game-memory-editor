"""可选的 LLM 辅助：OpenAI 兼容接口，只发送候选摘要，不发内存原文。

规则排序始终先生成；LLM 只提供排序建议 / 类型判断 / 收窄策略，
调用失败或超时由调用方退回规则结果。
"""

from __future__ import annotations

import json
import re
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from typing import Callable, Optional, Sequence

DEFAULT_SYSTEM_PROMPT = (
    "你是单机游戏内存数值定位的辅助助手。用户会给出进程名、窗口标题、OCR 文本和候选地址摘要，"
    "不会提供内存原文。请只根据这些信息给出建议，不要索取或编造内存内容。"
    "只输出一段 JSON，格式为 "
    '{"ranking": ["0x7FF6A1B2C3D4"], "type": "int32", "strategy": "一句中文收窄建议"}。'
    "ranking 按推荐优先级排列（最多 5 个地址，必须是用户给出的地址）；"
    "type 是猜测的数值类型；strategy 说明下一步怎么收窄。"
)

_FENCE = re.compile(r"^```[a-zA-Z]*\s*|\s*```$")


@dataclass
class LlmConfig:
    """OpenAI 兼容接口配置；api_key 只写入本地配置文件。"""

    enabled: bool = False
    base_url: str = ""
    model: str = ""
    api_key: str = ""
    timeout: float = 10.0

    def ready(self) -> bool:
        return bool(self.enabled and self.base_url.strip() and self.model.strip())

    def chat_url(self) -> str:
        base = (self.base_url or "").strip().rstrip("/")
        if not base:
            return ""
        if base.endswith("/chat/completions"):
            return base
        return f"{base}/chat/completions"

    def to_dict(self) -> dict:
        return {
            "enabled": self.enabled,
            "base_url": self.base_url,
            "model": self.model,
            "api_key": self.api_key,
            "timeout": self.timeout,
        }

    @classmethod
    def from_dict(cls, data: dict) -> "LlmConfig":
        data = data or {}
        try:
            timeout = float(data.get("timeout", 10.0))
        except (TypeError, ValueError):
            timeout = 10.0
        return cls(
            enabled=bool(data.get("enabled", False)),
            base_url=str(data.get("base_url", "") or ""),
            model=str(data.get("model", "") or ""),
            api_key=str(data.get("api_key", "") or ""),
            timeout=max(1.0, min(120.0, timeout)),
        )


@dataclass
class LlmSuggestion:
    """模型返回的建议（已解析）。"""

    ok: bool
    ranking: list[int] = field(default_factory=list)
    type_hint: str = ""
    strategy: str = ""
    raw: str = ""
    error: str = ""

    def describe(self) -> str:
        if not self.ok:
            return f"AI 建议不可用：{self.error or '未知原因'}"
        parts = []
        if self.ranking:
            parts.append("优先 " + "、".join(f"0x{address:X}" for address in self.ranking[:3]))
        if self.type_hint:
            parts.append(f"类型 {self.type_hint}")
        if self.strategy:
            parts.append(f"下一步：{self.strategy}")
        return "AI 建议：" + "；".join(parts) if parts else "AI 建议：无可用内容"


def candidate_summary(candidates: Sequence, limit: int = 20) -> list[dict]:
    """把候选转成可发送的摘要：地址 / 类型 / 值 / 分数，不含任何内存原文。"""
    summary = []
    for item in list(candidates)[: max(1, limit)]:
        summary.append(
            {
                "address": f"0x{item.address:X}",
                "type": item.value_type.value,
                "value": item.display_value(),
                "score": int(getattr(item, "score", 0)),
            }
        )
    return summary


def build_request_payload(
    config: LlmConfig,
    *,
    process_name: str,
    window_title: str,
    ocr_text: str,
    candidates: Sequence,
) -> dict:
    """构造 chat/completions 请求体；隐私边界：只含元数据与候选摘要。"""
    user_payload = {
        "process": process_name or "",
        "window_title": window_title or "",
        "ocr_text": ocr_text or "",
        "candidate_count": len(candidates),
        "candidates": candidate_summary(candidates),
    }
    return {
        "model": config.model,
        "messages": [
            {"role": "system", "content": DEFAULT_SYSTEM_PROMPT},
            {"role": "user", "content": json.dumps(user_payload, ensure_ascii=False)},
        ],
        "temperature": 0.2,
        "max_tokens": 400,
    }


def _extract_content(body: str) -> str:
    """从 chat/completions 响应里取 message.content；也接受直接返回 JSON。"""
    try:
        data = json.loads(body)
    except (TypeError, ValueError):
        return body or ""
    if isinstance(data, dict):
        choices = data.get("choices")
        if isinstance(choices, list) and choices:
            first = choices[0]
            if isinstance(first, dict):
                message = first.get("message")
                if isinstance(message, dict) and "content" in message:
                    return str(message.get("content") or "")
                if "text" in first:
                    return str(first.get("text") or "")
        if "content" in data:
            return str(data.get("content") or "")
    return body or ""


def parse_suggestion(text: str) -> LlmSuggestion:
    """解析模型输出，容忍 ```json 包裹与前后杂文本。"""
    raw = (text or "").strip()
    if not raw:
        return LlmSuggestion(ok=False, error="模型返回为空")
    cleaned = _FENCE.sub("", raw).strip()
    data = None
    try:
        data = json.loads(cleaned)
    except (TypeError, ValueError):
        match = re.search(r"\{.*\}", cleaned, re.S)
        if match:
            try:
                data = json.loads(match.group(0))
            except (TypeError, ValueError):
                data = None
    if not isinstance(data, dict):
        return LlmSuggestion(ok=False, raw=raw, error="无法解析模型返回的 JSON")

    if isinstance(data.get("suggestion"), dict):
        data = data["suggestion"]

    ranking_raw = data.get("ranking") or data.get("order") or data.get("sorted") or []
    ranking: list[int] = []
    if isinstance(ranking_raw, list):
        for item in ranking_raw:
            if isinstance(item, dict):
                item = item.get("address")
            if isinstance(item, bool):
                continue
            if isinstance(item, int):
                ranking.append(item)
            elif isinstance(item, str):
                token = item.strip().lower()
                try:
                    ranking.append(int(token, 16) if token.startswith("0x") else int(token))
                except ValueError:
                    continue

    type_hint = str(data.get("type") or data.get("type_guess") or "").strip()
    strategy = str(data.get("strategy") or data.get("next") or data.get("next_strategy") or "").strip()
    if not ranking and not type_hint and not strategy:
        return LlmSuggestion(ok=False, raw=raw, error="模型没有给出有效建议")
    return LlmSuggestion(ok=True, ranking=ranking, type_hint=type_hint, strategy=strategy, raw=raw)


def post_json(url: str, payload: dict, api_key: str, timeout: float) -> str:
    """标准库实现的最小 HTTPS POST，供默认 transport 使用。"""
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    headers = {"Content-Type": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    request = urllib.request.Request(url, data=data, headers=headers, method="POST")
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return response.read().decode("utf-8", "replace")


class LlmClient:
    """带兜底的 LLM 客户端：所有失败都返回 ``ok=False``，不抛异常给界面。"""

    def __init__(
        self,
        config: LlmConfig,
        transport: Optional[Callable[[str, dict, str, float], str]] = None,
    ) -> None:
        self.config = config
        self._transport = transport or post_json

    def suggest(
        self,
        *,
        process_name: str,
        window_title: str,
        ocr_text: str,
        candidates: Sequence,
    ) -> LlmSuggestion:
        if not self.config.ready():
            return LlmSuggestion(ok=False, error="LLM 未启用或配置不完整")
        payload = build_request_payload(
            self.config,
            process_name=process_name,
            window_title=window_title,
            ocr_text=ocr_text,
            candidates=candidates,
        )
        try:
            body = self._transport(self.config.chat_url(), payload, self.config.api_key, self.config.timeout)
        except urllib.error.HTTPError as exc:
            return LlmSuggestion(ok=False, error=f"接口返回 HTTP {exc.code}")
        except Exception as exc:
            return LlmSuggestion(ok=False, error=f"调用失败或超时：{exc}")
        return parse_suggestion(_extract_content(body))
