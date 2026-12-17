"""平台层抽象：进程枚举、附加、内存区间与读写。

所有平台相关调用（ctypes / psutil / Windows API）都集中在 backend 包内，
上层（core、ui）只依赖这里的接口，方便在 Linux 上用模拟后端跑测试。
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from enum import Enum
from typing import Optional


def arch_label(arch: str) -> str:
    """把内部架构标识转成界面文字。"""
    return {"x64": "x64", "x86": "x86", "arm64": "ARM64"}.get(arch, "未知")


@dataclass(frozen=True)
class ProcessInfo:
    """进程列表项。"""

    pid: int
    name: str
    arch: str = "unknown"  # x64 / x86 / arm64 / unknown
    exe_path: str = ""

    @property
    def arch_label(self) -> str:
        return arch_label(self.arch)


@dataclass(frozen=True)
class WindowInfo:
    """顶层窗口及其所属进程（CE 式「按窗口选进程」的基础数据）。"""

    hwnd: int
    title: str
    pid: int
    process_name: str = ""
    exe_path: str = ""
    arch: str = "unknown"

    @property
    def arch_label(self) -> str:
        return arch_label(self.arch)

    @property
    def display_title(self) -> str:
        return self.title.strip() or "（无标题窗口）"


class AccessFailure(str, Enum):
    """附加前可访问性预检的失败分类。"""

    PERMISSION = "permission"      # 权限不足（需要管理员）
    ARCH = "arch"                  # 位数不匹配
    PROTECTED = "protected"        # 受保护进程（PPL / 系统进程）
    NOT_FOUND = "not_found"        # 进程已退出 / PID 不存在
    UNKNOWN = "unknown"            # 其他错误


@dataclass(frozen=True)
class AccessCheck:
    """可访问性预检结果。"""

    ok: bool = True
    failure: Optional[AccessFailure] = None
    message: str = ""
    arch: str = "unknown"

    @property
    def failure_label(self) -> str:
        return {
            AccessFailure.PERMISSION: "权限不足",
            AccessFailure.ARCH: "位数不匹配",
            AccessFailure.PROTECTED: "受保护进程",
            AccessFailure.NOT_FOUND: "进程不存在",
            AccessFailure.UNKNOWN: "未知错误",
        }.get(self.failure, "")


# 常见系统 / 受保护进程：OpenProcess 一律拒绝访问，不应误报成「请用管理员运行」
PROTECTED_PROCESS_NAMES = frozenset(
    {
        "system",
        "system idle process",
        "registry",
        "smss.exe",
        "csrss.exe",
        "wininit.exe",
        "services.exe",
        "lsass.exe",
        "winlogon.exe",
        "fontdrvhost.exe",
        "audiodg.exe",
        "msmpeng.exe",
        "securityhealthservice.exe",
    }
)


def is_protected_process(name: str) -> bool:
    return (name or "").strip().lower() in PROTECTED_PROCESS_NAMES


def arch_mismatch(target_arch: str, host_bits: int = 64) -> bool:
    """当前解释器位数与目标是否无法互通。

    64 位宿主可以读写 32 位目标；反过来 32 位宿主无法操作 64 位目标。
    """
    if host_bits >= 64:
        return False
    return target_arch in ("x64", "arm64")


def classify_access_error(
    error_code: int,
    target_arch: str = "unknown",
    process_name: str = "",
    host_bits: int = 64,
) -> AccessCheck:
    """把 OpenProcess 失败原因归类成可读提示（纯函数，便于单测）。"""
    name = (process_name or "").strip() or "目标进程"
    if arch_mismatch(target_arch, host_bits):
        return AccessCheck(
            ok=False,
            failure=AccessFailure.ARCH,
            message=(
                f"位数不匹配：当前工具是 32 位，无法操作 64 位目标「{name}」。"
                "请改用 64 位的 Python / exe 重新运行。"
            ),
            arch=target_arch,
        )
    if error_code == 5:  # ERROR_ACCESS_DENIED
        if is_protected_process(process_name):
            return AccessCheck(
                ok=False,
                failure=AccessFailure.PROTECTED,
                message=(
                    f"受保护进程：「{name}」属于系统保护 / PPL 进程，"
                    "即使管理员权限也无法读写内存，请换一个目标。"
                ),
                arch=target_arch,
            )
        return AccessCheck(
            ok=False,
            failure=AccessFailure.PERMISSION,
            message=(
                f"权限不足：打开「{name}」被拒绝（错误码 5）。"
                "请右键以管理员身份运行本工具；若已是管理员，"
                "说明该游戏带反作弊保护，本工具不支持。"
            ),
            arch=target_arch,
        )
    if error_code in (87, 1168):  # ERROR_INVALID_PARAMETER / ERROR_NOT_FOUND
        return AccessCheck(
            ok=False,
            failure=AccessFailure.NOT_FOUND,
            message=f"进程不存在：PID 可能已退出（错误码 {error_code}），请刷新进程列表。",
            arch=target_arch,
        )
    if error_code == 299:  # ERROR_PARTIAL_COPY
        return AccessCheck(
            ok=False,
            failure=AccessFailure.ARCH,
            message=(
                f"位数不匹配：读取「{name}」只返回了部分数据（错误码 299）。"
                "请确认工具与目标的位数组合。"
            ),
            arch=target_arch,
        )
    return AccessCheck(
        ok=False,
        failure=AccessFailure.UNKNOWN,
        message=f"打开「{name}」失败，OpenProcess 返回错误码 {error_code}。",
        arch=target_arch,
    )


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


@dataclass(frozen=True)
class ModuleInfo:
    """目标进程加载的模块（用于把指针链终点映射成「模块 + 偏移」）。"""

    name: str
    base: int
    size: int
    path: str = ""

    @property
    def end(self) -> int:
        return self.base + self.size

    def contains(self, address: int) -> bool:
        return self.base <= address < self.end


@dataclass
class WriteEvent:
    """一次对候选地址的写入（硬件断点 / 模拟监听都会产生）。"""

    address: int
    instruction_address: int = 0
    registers: dict[str, int] = field(default_factory=dict)
    thread_id: int = 0
    size: int = 0
    note: str = ""


class WriteWatchSession(ABC):
    """写入监听会话：硬件断点或模拟实现都遵循同一接口。"""

    @property
    @abstractmethod
    def active(self) -> bool: ...

    @abstractmethod
    def start(self) -> None: ...

    @abstractmethod
    def stop(self) -> None: ...

    @abstractmethod
    def poll(self) -> list[WriteEvent]:
        """取出自上次调用以来捕获到的写入事件。"""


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

    def list_windows(self) -> list[WindowInfo]:
        """枚举可见的顶层窗口（默认实现：平台不支持时返回空列表）。"""
        return []

    def window_at(self, x: Optional[int] = None, y: Optional[int] = None) -> Optional[WindowInfo]:
        """返回坐标 (x, y) 下最外层窗口的信息；坐标缺省时用鼠标当前位置。

        默认实现返回 None（平台不支持准星拾取）。
        """
        return None

    def preflight(self, pid: int) -> AccessCheck:
        """附加前预检：能否以读写权限打开目标进程。默认实现视为可用。"""
        return AccessCheck(arch="unknown", message="当前后端不做可访问性预检")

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

    def modules(self) -> list[ModuleInfo]:
        """已加载模块列表；用于把稳定地址换算成「模块 + 偏移」。"""
        return []

    def stack_ranges(self) -> list[tuple[int, int]]:
        """线程栈区间（best-effort）；用于排序时排除栈上候选。"""
        return []

    def create_write_watch(self, addresses: list[int]) -> WriteWatchSession:
        """创建写入监听（Windows 下是硬件断点）。不支持的平台抛 NotImplementedError。"""
        raise NotImplementedError("当前后端不支持写入监听 / 硬件断点")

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
