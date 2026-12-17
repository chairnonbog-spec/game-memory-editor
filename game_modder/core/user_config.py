"""本地配置文件：自动扫描类型顺序 / 阈值、LLM 接口设置。

Windows 下位于 ``%LOCALAPPDATA%\\GameMemoryEditor\\config.json``，
其他系统退回 ``~/.config/GameMemoryEditor/config.json``。
api_key 以明文保存（含设置页风险提示），文件权限尽量设为 600。
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

from .auto_scan import AutoScanConfig
from .llm import LlmConfig
from .value_types import ValueType

APP_DIR = "GameMemoryEditor"
CONFIG_ENV = "GAME_MEMORY_EDITOR_CONFIG"
DEFAULT_AUTO_TYPES: tuple[str, ...] = ("int32", "uint32", "int64", "float", "double")


def config_path() -> Path:
    """配置文件路径；环境变量 ``GAME_MEMORY_EDITOR_CONFIG`` 可覆盖（测试用）。"""
    override = os.environ.get(CONFIG_ENV)
    if override:
        return Path(override)
    if os.name == "nt":
        base = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
    else:
        base = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
    return base / APP_DIR / "config.json"


@dataclass
class AppConfig:
    """应用级配置（与 QSettings 里的界面状态互不影响）。"""

    llm: LlmConfig = field(default_factory=LlmConfig)
    auto_types: tuple[str, ...] = DEFAULT_AUTO_TYPES
    auto_stop_threshold: int = 200

    def value_types(self) -> tuple[ValueType, ...]:
        result: list[ValueType] = []
        for name in self.auto_types:
            try:
                value_type = ValueType(name)
            except ValueError:
                continue
            if value_type not in result:
                result.append(value_type)
        return tuple(result) or AutoScanConfig().types

    def auto_config(self) -> AutoScanConfig:
        return AutoScanConfig(
            types=self.value_types(),
            stop_threshold=max(1, int(self.auto_stop_threshold)),
        )

    def to_dict(self) -> dict:
        return {
            "llm": self.llm.to_dict(),
            "auto_scan": {
                "types": list(self.auto_types),
                "stop_threshold": int(self.auto_stop_threshold),
            },
        }

    @classmethod
    def from_dict(cls, data: dict) -> "AppConfig":
        data = data or {}
        auto = data.get("auto_scan") or {}
        raw_types = auto.get("types")
        types = DEFAULT_AUTO_TYPES
        if isinstance(raw_types, list):
            cleaned = tuple(str(item) for item in raw_types if str(item) in {value.value for value in ValueType})
            if cleaned:
                types = cleaned
        try:
            threshold = int(auto.get("stop_threshold", 200))
        except (TypeError, ValueError):
            threshold = 200
        return cls(
            llm=LlmConfig.from_dict(data.get("llm") or {}),
            auto_types=types,
            auto_stop_threshold=max(1, min(100_000, threshold)),
        )


def load_config(path: Optional[Path] = None) -> AppConfig:
    """读取配置文件；不存在或损坏时返回默认配置。"""
    target = Path(path) if path is not None else config_path()
    try:
        data = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return AppConfig()
    if not isinstance(data, dict):
        return AppConfig()
    return AppConfig.from_dict(data)


def save_config(config: AppConfig, path: Optional[Path] = None) -> Path:
    """保存配置并尽量收紧权限（api_key 为明文，见 README 隐私说明）。"""
    target = Path(path) if path is not None else config_path()
    target.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(config.to_dict(), ensure_ascii=False, indent=2)
    temporary = target.with_suffix(target.suffix + ".tmp")
    temporary.write_text(payload, encoding="utf-8")
    os.replace(temporary, target)
    try:
        os.chmod(target, 0o600)
    except OSError:
        pass
    return target
