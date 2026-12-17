"""平台层抽象：进程枚举、附加、内存区间与读写。

所有平台相关调用（ctypes / psutil / Windows API）都集中在 backend 包内，
上层（core、ui）只依赖这里的接口，方便在 Linux 上用模拟后端跑测试。
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Optional


@dataclass(frozen=True)
class ProcessInfo:
    """进程列表项。"""

    pid: int
    name: str
    arch: str = "unknown"  # x64 / x86 / unknown
    exe_path: str = ""

    @property
    def arch_label(self) -> str:
        return {"x64": "x64", "x86": "x86"}.get(self.arch, "未知")


@dataclass(frozen=True)
class MemoryRegion:
    """一段已提交的内存区间。"""

    base: int
    size: int
    protect: int = 0
    state: int = 0
    region_type: int = 0
    readable: bool = True

    @property
    def end(self) -> int:
        return self.base + self.size


class MemoryBackend(ABC):
    """内存后端接口。"""

    key: str = "base"
    label: str = "抽象后端"

    def __init__(self) -> None:
        self._attached_pid: Optional[int] = None
        self._process: Optional[ProcessInfo] = None

    # ------------------------------------------------------------------ 进程
    @abstractmethod
    def list_processes(self, name_filter: str = "") -> list[ProcessInfo]:
        """枚举进程，``name_filter`` 为不区分大小写的子串过滤。"""

    @abstractmethod
    def attach(self, pid: int) -> ProcessInfo:
        """附加到目标进程，返回进程信息。"""

    @abstractmethod
    def detach(self) -> None:
        """脱离目标进程，释放句柄。"""

    @property
    def attached_pid(self) -> Optional[int]:
        return self._attached_pid

    @property
    def is_attached(self) -> bool:
        return self._attached_pid is not None

    @property
    def process(self) -> Optional[ProcessInfo]:
        return self._process

    @property
    def pointer_size(self) -> int:
        """指针大小：x86 目标用 4 字节，其余用 8 字节。"""
        return 4 if (self._process and self._process.arch == "x86") else 8

    # ------------------------------------------------------------------ 内存
    @abstractmethod
    def readable_regions(self) -> list[MemoryRegion]:
        """返回所有可读、已提交的内存区间。"""

    @abstractmethod
    def read(self, address: int, size: int) -> bytes:
        """读取内存，失败抛 ``MemoryAccessError``。"""

    @abstractmethod
    def write(self, address: int, data: bytes) -> int:
        """写入内存，返回实际写入字节数。"""

    # ------------------------------------------------------------------ 杂项
    def supports_hotkey(self) -> bool:
        return False

    def describe(self) -> str:
        if self._process:
            return f"{self._process.name} (PID {self._process.pid}, {self._process.arch_label})"
        return "未附加进程"

    def close(self) -> None:
        if self.is_attached:
            self.detach()

    def __enter__(self) -> "MemoryBackend":
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.close()


def filter_processes(processes: list[ProcessInfo], name_filter: str) -> list[ProcessInfo]:
    """按名称子串过滤，大小写不敏感。"""
    keyword = (name_filter or "").strip().lower()
    if not keyword:
        return list(processes)
    return [item for item in processes if keyword in item.name.lower()]
