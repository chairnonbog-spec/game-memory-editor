"""v1.2.0 LLM 辅助与本地配置：请求内容、解析、失败兜底、明文存储。"""

from __future__ import annotations

import json

from game_modder.backend.mock import MockMemoryBackend, MockProcess
from game_modder.core.auto_scan import AutoScanConfig, AutoScanEngine
from game_modder.core.llm import (
    LlmClient,
    LlmConfig,
    LlmSuggestion,
    build_request_payload,
    parse_suggestion,
)
from game_modder.core.user_config import AppConfig, load_config, save_config
from game_modder.core.value_types import ValueType


def make_config(**overrides) -> LlmConfig:
    defaults = {
        "enabled": True,
        "base_url": "https://api.example.com/v1",
        "model": "test-model",
        "api_key": "sk-test-secret",
        "timeout": 5.0,
    }
    defaults.update(overrides)
    return LlmConfig(**defaults)


def candidate(address: int = 0x10001000, score: int = 80, value: int = 1234):
    from game_modder.core.auto_scan import RankedCandidate

    return RankedCandidate(
        address=address,
        value=value,
        value_type=ValueType.INT32,
        score=score,
        reasons=["位于可写数据页"],
    )


# --------------------------------------------------------------------- 配置 / URL
def test_chat_url_normalization() -> None:
    assert LlmConfig(base_url="https://api.openai.com/v1").chat_url() == "https://api.openai.com/v1/chat/completions"
    assert LlmConfig(base_url="http://127.0.0.1:11434/v1/").chat_url() == "http://127.0.0.1:11434/v1/chat/completions"
    assert (
        LlmConfig(base_url="https://host/v1/chat/completions").chat_url()
        == "https://host/v1/chat/completions"
    )
    assert LlmConfig(base_url="").chat_url() == ""


def test_ready_requires_enabled_and_fields() -> None:
    assert make_config().ready()
    assert not make_config(enabled=False).ready()
    assert not make_config(model="").ready()
    assert not make_config(base_url="").ready()


# --------------------------------------------------------------------- 隐私边界
def test_request_payload_only_contains_metadata() -> None:
    config = make_config()
    payload = build_request_payload(
        config,
        process_name="game.exe",
        window_title="Game - 主窗口",
        ocr_text="金币: 1,234",
        candidates=[candidate()],
    )
    user_content = json.loads(payload["messages"][1]["content"])

    assert user_content["process"] == "game.exe"
    assert user_content["window_title"] == "Game - 主窗口"
    assert user_content["ocr_text"] == "金币: 1,234"
    assert user_content["candidates"][0] == {
        "address": "0x10001000",
        "type": "int32",
        "value": "1234",
        "score": 80,
    }
    serialized = json.dumps(payload, ensure_ascii=False)
    assert "raw" not in serialized
    assert "bytes" not in serialized
    # 只发送摘要字段，不包含内存数据（十六进制长串 / 二进制转义）
    assert "\\x" not in serialized


def test_request_payload_limits_candidates() -> None:
    payload = build_request_payload(
        make_config(),
        process_name="game.exe",
        window_title="",
        ocr_text="1234",
        candidates=[candidate(address=0x10000000 + index * 4) for index in range(50)],
    )
    user_content = json.loads(payload["messages"][1]["content"])
    assert user_content["candidate_count"] == 50
    assert len(user_content["candidates"]) == 20


# --------------------------------------------------------------------- 解析
def test_parse_suggestion_with_fence_and_hex() -> None:
    text = '```json\n{"ranking": ["0x10001000", 268443648], "type": "int32", "strategy": "变大了"}\n```'
    suggestion = parse_suggestion(text)
    assert suggestion.ok
    assert suggestion.ranking == [0x10001000, 268443648]
    assert suggestion.type_hint == "int32"
    assert suggestion.strategy == "变大了"
    assert "优先" in suggestion.describe()


def test_parse_suggestion_rejects_empty_or_invalid() -> None:
    assert not parse_suggestion("").ok
    assert not parse_suggestion("这不是 JSON").ok
    assert not parse_suggestion('{"foo": 1}').ok


def test_parse_suggestion_nested_payload() -> None:
    suggestion = parse_suggestion('{"suggestion": {"order": ["0x10"], "next": "再收窄"}}')
    assert suggestion.ok
    assert suggestion.ranking == [0x10]
    assert suggestion.strategy == "再收窄"


# --------------------------------------------------------------------- 客户端
def test_client_parses_openai_response_and_passes_key() -> None:
    calls: list[tuple] = []

    def transport(url, payload, api_key, timeout):
        calls.append((url, payload, api_key, timeout))
        body = {
            "choices": [
                {"message": {"content": '{"ranking": ["0x10001000"], "type": "int32", "strategy": "继续收窄"}'}}
            ]
        }
        return json.dumps(body)

    client = LlmClient(make_config(), transport=transport)
    suggestion = client.suggest(
        process_name="game.exe",
        window_title="Game",
        ocr_text="金币 1234",
        candidates=[candidate()],
    )

    assert suggestion.ok
    assert suggestion.ranking == [0x10001000]
    assert calls and calls[0][0] == "https://api.example.com/v1/chat/completions"
    assert calls[0][1]["model"] == "test-model"
    assert calls[0][2] == "sk-test-secret"
    assert calls[0][3] == 5.0


def test_client_returns_error_on_transport_failure() -> None:
    def transport(*_args, **_kwargs):
        raise TimeoutError("timed out")

    suggestion = LlmClient(make_config(), transport=transport).suggest(
        process_name="game.exe",
        window_title="",
        ocr_text="1234",
        candidates=[candidate()],
    )
    assert not suggestion.ok
    assert "超时" in suggestion.error or "失败" in suggestion.error


def test_client_disabled_does_not_call_transport() -> None:
    calls: list[int] = []

    def transport(*_args, **_kwargs):
        calls.append(1)
        return "{}"

    client = LlmClient(make_config(enabled=False), transport=transport)
    suggestion = client.suggest(process_name="game.exe", window_title="", ocr_text="", candidates=[])
    assert not suggestion.ok
    assert "未启用" in suggestion.error
    assert calls == []


# --------------------------------------------------------------------- 与引擎集成
class StubClient:
    def __init__(self, suggestion: LlmSuggestion) -> None:
        self.suggestion = suggestion
        self.calls: list[dict] = []

    def suggest(self, *, process_name, window_title, ocr_text, candidates):
        self.calls.append(
            {
                "process_name": process_name,
                "window_title": window_title,
                "ocr_text": ocr_text,
                "candidates": list(candidates),
            }
        )
        return self.suggestion


def make_backend() -> MockMemoryBackend:
    process = MockProcess(pid=1000, name="testgame.exe", arch="x64", exe_path=r"C:\test\testgame.exe")
    backend = MockMemoryBackend([process])
    backend.attach(1000)
    backend.add_region(0x10000000, 0x10000)
    backend.plant_value(0x10001000, 1234, ValueType.INT32)
    backend.plant_value(0x10002000, 1234, ValueType.INT32)
    return backend


def test_engine_applies_llm_ranking_when_available() -> None:
    backend = make_backend()
    client = StubClient(LlmSuggestion(ok=True, ranking=[0x10002000], type_hint="int32", strategy="改变数值再收窄"))

    outcome = AutoScanEngine(backend, AutoScanConfig(sample_delay=0.0)).run(
        1234,
        ocr_text="金币 1234",
        process_name="testgame.exe",
        window_title="Test - 主窗口",
        llm_client=client,
    )

    assert outcome.llm is not None
    assert outcome.candidates[0].address == 0x10002000
    assert client.calls and client.calls[0]["window_title"] == "Test - 主窗口"
    assert any("AI 类型判断" in note for note in outcome.notes)


def test_engine_falls_back_to_rules_when_llm_fails() -> None:
    backend = make_backend()
    client = StubClient(LlmSuggestion(ok=False, error="HTTP 500"))
    result = AutoScanEngine(backend, AutoScanConfig(sample_delay=0.0)).run(1234, llm_client=client)

    assert result.llm is None
    assert "HTTP 500" in result.llm_error
    assert result.candidates, "规则排序结果必须保留"


def test_engine_survives_client_exception() -> None:
    class BrokenClient:
        def suggest(self, **_kwargs):
            raise RuntimeError("boom")

    backend = make_backend()
    result = AutoScanEngine(backend, AutoScanConfig(sample_delay=0.0)).run(1234, llm_client=BrokenClient())

    assert result.candidates
    assert "boom" in result.llm_error


# --------------------------------------------------------------------- 本地配置
def test_config_roundtrip_keeps_plaintext_key(tmp_path) -> None:
    path = tmp_path / "config.json"
    config = AppConfig(
        llm=make_config(),
        auto_types=("uint32", "int32"),
        auto_stop_threshold=50,
    )
    saved = save_config(config, path)
    assert saved == path

    text = path.read_text(encoding="utf-8")
    assert "sk-test-secret" in text  # 明文风险：README / 设置页均有提示

    loaded = load_config(path)
    assert loaded.llm.enabled is True
    assert loaded.llm.api_key == "sk-test-secret"
    assert loaded.auto_types == ("uint32", "int32")
    assert loaded.auto_stop_threshold == 50
    assert loaded.auto_config().types[0] is ValueType.UINT32


def test_config_falls_back_on_missing_or_broken_file(tmp_path) -> None:
    missing = load_config(tmp_path / "not-exist.json")
    assert missing.llm.enabled is False
    assert missing.auto_stop_threshold == 200

    broken = tmp_path / "broken.json"
    broken.write_text("{not json", encoding="utf-8")
    assert load_config(broken).auto_stop_threshold == 200

    invalid_types = tmp_path / "invalid.json"
    invalid_types.write_text('{"auto_scan": {"types": ["nope"], "stop_threshold": "x"}}', encoding="utf-8")
    loaded = load_config(invalid_types)
    assert [item.value for item in loaded.value_types()] == ["int32", "uint32", "int64", "float", "double"]
    assert loaded.auto_stop_threshold == 200
