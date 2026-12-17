"""后端工厂：根据平台自动选择真实 Windows 后端或模拟后端。"""

from __future__ import annotations

import os

from .base import (
    AccessCheck,
    AccessFailure,
    MemoryBackend,
    MemoryRegion,
    ProcessInfo,
    WindowInfo,
    classify_access_error,
    filter_processes,
)


def create_backend(prefer: str | None = None) -> MemoryBackend:
    """创建内存后端。

    - ``prefer="mock"`` 或环境变量 ``GAME_MODDER_BACKEND=mock`` 强制模拟后端；
    - 非 Windows 平台自动回退到模拟后端，保证无 Windows 时也能启动 / 跑测试。
    """
    choice = (prefer or os.environ.get("GAME_MODDER_BACKEND") or "").strip().lower()
    if choice == "mock" or os.name != "nt":
        from .mock import MockMemoryBackend

        return MockMemoryBackend()
    from .win32 import Win32MemoryBackend

    return Win32MemoryBackend()


def backend_choices() -> dict[str, str]:
    """返回可选后端 {key: label}，用于界面下拉框。"""
    choices = {"mock": "模拟内存（测试用）"}
    if os.name == "nt":
        choices["win32"] = "Windows 内存"
    return choices


__all__ = [
    "AccessCheck",
    "AccessFailure",
    "MemoryBackend",
    "MemoryRegion",
    "ProcessInfo",
    "WindowInfo",
    "classify_access_error",
    "filter_processes",
    "create_backend",
    "backend_choices",
]
