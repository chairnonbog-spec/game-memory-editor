"""Windows x64 内存后端：ctypes 调用 Win32 API。

集中封装 OpenProcess / ReadProcessMemory / WriteProcessMemory / VirtualQueryEx，
上层完全感知不到 ctypes 细节。

注意：本模块只在 Windows 上可用；在 Linux 导入不会报错，但调用会抛 ProcessError。
"""

from __future__ import annotations

import ctypes
import os
import sys
from ctypes import wintypes
from typing import Optional

from ..core.errors import MemoryAccessError, ProcessError
from .base import (
    AccessCheck,
    MemoryBackend,
    MemoryRegion,
    ProcessInfo,
    WindowInfo,
    arch_label,
    arch_mismatch,
    classify_access_error,
    filter_processes,
)

# ---------------------------------------------------------------- 常量
PROCESS_QUERY_INFORMATION = 0x0400
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
PROCESS_VM_OPERATION = 0x0008
PROCESS_VM_READ = 0x0010
PROCESS_VM_WRITE = 0x0020

GA_ROOT = 2

MEM_COMMIT = 0x1000
MEM_PRIVATE = 0x20000
MEM_MAPPED = 0x40000
MEM_IMAGE = 0x100000

PAGE_NOACCESS = 0x01
PAGE_GUARD = 0x100

IMAGE_FILE_MACHINE_UNKNOWN = 0x0000
IMAGE_FILE_MACHINE_I386 = 0x014C
IMAGE_FILE_MACHINE_AMD64 = 0x8664
IMAGE_FILE_MACHINE_ARM64 = 0xAA64

MAX_ULONG_PTR = 0x7FFFFFFF if sys.maxsize <= 2**32 else 0x7FFFFFFFFFFF


class MEMORY_BASIC_INFORMATION64(ctypes.Structure):
    _fields_ = [
        ("BaseAddress", ctypes.c_ulonglong),
        ("AllocationBase", ctypes.c_ulonglong),
        ("AllocationProtect", wintypes.DWORD),
        ("__alignment1", wintypes.DWORD),
        ("RegionSize", ctypes.c_ulonglong),
        ("State", wintypes.DWORD),
        ("Protect", wintypes.DWORD),
        ("Type", wintypes.DWORD),
        ("__alignment2", wintypes.DWORD),
    ]


class MEMORY_BASIC_INFORMATION32(ctypes.Structure):
    _fields_ = [
        ("BaseAddress", wintypes.DWORD),
        ("AllocationBase", wintypes.DWORD),
        ("AllocationProtect", wintypes.DWORD),
        ("RegionSize", wintypes.DWORD),
        ("State", wintypes.DWORD),
        ("Protect", wintypes.DWORD),
        ("Type", wintypes.DWORD),
    ]


def _require_windows() -> None:
    if os.name != "nt":
        raise ProcessError("Windows 内存后端只能在 Windows 上使用；当前环境请使用模拟后端")


_KERNEL32 = None


def _kernel32():
    """加载并配置 kernel32 函数原型（HANDLE 是 64 位指针，必须显式声明返回类型）。"""
    global _KERNEL32
    _require_windows()
    if _KERNEL32 is not None:
        return _KERNEL32
    lib = ctypes.WinDLL("kernel32", use_last_error=True)
    lib.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    lib.OpenProcess.restype = wintypes.HANDLE
    lib.CloseHandle.argtypes = [wintypes.HANDLE]
    lib.CloseHandle.restype = wintypes.BOOL
    lib.ReadProcessMemory.argtypes = [
        wintypes.HANDLE,
        ctypes.c_void_p,
        ctypes.c_void_p,
        ctypes.c_size_t,
        ctypes.POINTER(ctypes.c_size_t),
    ]
    lib.ReadProcessMemory.restype = wintypes.BOOL
    lib.WriteProcessMemory.argtypes = [
        wintypes.HANDLE,
        ctypes.c_void_p,
        ctypes.c_void_p,
        ctypes.c_size_t,
        ctypes.POINTER(ctypes.c_size_t),
    ]
    lib.WriteProcessMemory.restype = wintypes.BOOL
    lib.VirtualQueryEx.argtypes = [wintypes.HANDLE, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_size_t]
    lib.VirtualQueryEx.restype = ctypes.c_size_t
    _KERNEL32 = lib
    return lib


_USER32 = None


def _user32():
    """加载并配置 user32 的窗口枚举 / 命中测试函数原型。"""
    global _USER32
    _require_windows()
    if _USER32 is not None:
        return _USER32
    lib = ctypes.WinDLL("user32", use_last_error=True)
    lib.IsWindowVisible.argtypes = [wintypes.HWND]
    lib.IsWindowVisible.restype = wintypes.BOOL
    lib.GetWindowTextLengthW.argtypes = [wintypes.HWND]
    lib.GetWindowTextLengthW.restype = ctypes.c_int
    lib.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    lib.GetWindowTextW.restype = ctypes.c_int
    lib.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    lib.GetWindowThreadProcessId.restype = wintypes.DWORD
    lib.WindowFromPoint.argtypes = [wintypes.POINT]
    lib.WindowFromPoint.restype = wintypes.HWND
    lib.GetAncestor.argtypes = [wintypes.HWND, wintypes.UINT]
    lib.GetAncestor.restype = wintypes.HWND
    lib.GetCursorPos.argtypes = [ctypes.POINTER(wintypes.POINT)]
    lib.GetCursorPos.restype = wintypes.BOOL
    _USER32 = lib
    return lib


def host_bits() -> int:
    """当前解释器位数（32 / 64）。"""
    return 64 if sys.maxsize > 2**32 else 32


def _window_title(user32, hwnd: int) -> str:
    length = user32.GetWindowTextLengthW(hwnd)
    if length <= 0:
        return ""
    buffer = ctypes.create_unicode_buffer(length + 1)
    user32.GetWindowTextW(hwnd, buffer, length + 1)
    return buffer.value


def _process_meta(pid: int) -> tuple[str, str, str]:
    """返回目标的 (进程名, exe 路径, 架构)；查不到时给出占位名。"""
    name = ""
    exe = ""
    try:
        import psutil

        proc = psutil.Process(int(pid))
        name = proc.name() or ""
        try:
            exe = proc.exe() or ""
        except Exception:
            exe = ""
    except Exception:
        pass
    arch = "unknown"
    try:
        kernel32 = _kernel32()
        handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
        if handle:
            try:
                arch = _query_arch(handle)
            finally:
                kernel32.CloseHandle(handle)
    except Exception:
        pass
    return name or f"PID {pid}", exe, arch


def is_elevated() -> bool:
    """当前进程是否以管理员权限运行（用于界面提示）。"""
    if os.name != "nt":
        return False
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


def _query_arch(handle: int) -> str:
    """优先用 IsWow64Process2 判断目标进程架构。"""
    kernel32 = _kernel32()
    try:
        func = kernel32.IsWow64Process2
        func.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.USHORT), ctypes.POINTER(wintypes.USHORT)]
        func.restype = wintypes.BOOL
        process_machine = wintypes.USHORT(0)
        native_machine = wintypes.USHORT(0)
        if func(handle, ctypes.byref(process_machine), ctypes.byref(native_machine)):
            if process_machine.value == IMAGE_FILE_MACHINE_UNKNOWN:
                return "x64" if native_machine.value == IMAGE_FILE_MACHINE_AMD64 else "unknown"
            if process_machine.value == IMAGE_FILE_MACHINE_I386:
                return "x86"
            if process_machine.value == IMAGE_FILE_MACHINE_AMD64:
                return "x64"
            if process_machine.value == IMAGE_FILE_MACHINE_ARM64:
                return "arm64"
    except AttributeError:
        pass
    # 回退：Win7/8 只有 IsWow64Process
    try:
        wow64 = wintypes.BOOL()
        if kernel32.IsWow64Process(wintypes.HANDLE(handle), ctypes.byref(wow64)):
            if wow64.value:
                return "x86"
            return "x64" if sys.maxsize > 2**32 else "x86"
    except Exception:
        pass
    return "unknown"


class Win32MemoryBackend(MemoryBackend):
    """基于 ctypes 的 Windows 内存后端。"""

    key = "win32"
    label = "Windows 内存"

    def __init__(self) -> None:
        super().__init__()
        self._handle: Optional[int] = None

    # ------------------------------------------------------------------ 进程
    def list_processes(self, name_filter: str = "") -> list[ProcessInfo]:
        _require_windows()
        try:
            import psutil
        except ImportError as exc:  # pragma: no cover - 依赖缺失时给出明确提示
            raise ProcessError("缺少 psutil，请先执行 pip install psutil") from exc

        kernel32 = _kernel32()
        infos: list[ProcessInfo] = []
        for proc in psutil.process_iter(["pid", "name", "exe"]):
            try:
                pid = int(proc.info["pid"])
                if pid <= 4:
                    continue
                name = proc.info.get("name") or ""
                exe = proc.info.get("exe") or ""
                arch = "unknown"
                handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
                if handle:
                    try:
                        arch = _query_arch(handle)
                    finally:
                        kernel32.CloseHandle(handle)
                infos.append(ProcessInfo(pid=pid, name=name, arch=arch, exe_path=exe))
            except (psutil.NoSuchProcess, psutil.AccessDenied, OSError):
                continue
        return filter_processes(infos, name_filter)

    # ------------------------------------------------------------------ 窗口
    def list_windows(self) -> list[WindowInfo]:
        """枚举可见的顶层窗口（EnumWindows + IsWindowVisible）。"""
        _require_windows()
        user32 = _user32()
        self_pid = os.getpid()
        found: list[tuple[int, int]] = []

        enum_proc_type = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
        user32.EnumWindows.argtypes = [enum_proc_type, wintypes.LPARAM]
        user32.EnumWindows.restype = wintypes.BOOL

        def callback(hwnd, _lparam):
            if not user32.IsWindowVisible(hwnd):
                return True
            pid = wintypes.DWORD(0)
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            # 跳过本工具自身进程，避免误附加到自己
            if pid.value and int(pid.value) != self_pid:
                found.append((int(hwnd), int(pid.value)))
            return True

        callback_ref = enum_proc_type(callback)
        user32.EnumWindows(callback_ref, 0)

        windows: list[WindowInfo] = []
        cache: dict[int, tuple[str, str, str]] = {}
        for hwnd, pid in found:
            if pid not in cache:
                cache[pid] = _process_meta(pid)
            name, exe, arch = cache[pid]
            windows.append(
                WindowInfo(
                    hwnd=hwnd,
                    title=_window_title(user32, hwnd),
                    pid=pid,
                    process_name=name,
                    exe_path=exe,
                    arch=arch,
                )
            )
        return windows

    def window_at(self, x: Optional[int] = None, y: Optional[int] = None) -> Optional[WindowInfo]:
        """准星拾取：WindowFromPoint → GetAncestor(GA_ROOT) → 所属 PID。"""
        _require_windows()
        user32 = _user32()
        if x is None or y is None:
            point = wintypes.POINT()
            if not user32.GetCursorPos(ctypes.byref(point)):
                return None
            x, y = point.x, point.y
        hwnd = user32.WindowFromPoint(wintypes.POINT(int(x), int(y)))
        if not hwnd:
            return None
        root = user32.GetAncestor(hwnd, GA_ROOT) or hwnd
        pid = wintypes.DWORD(0)
        user32.GetWindowThreadProcessId(root, ctypes.byref(pid))
        if not pid.value:
            return None
        # 命中本工具自己的窗口时不做解析，避免误附加
        if int(pid.value) == os.getpid():
            return None
        name, exe, arch = _process_meta(int(pid.value))
        return WindowInfo(
            hwnd=int(root),
            title=_window_title(user32, root),
            pid=int(pid.value),
            process_name=name,
            exe_path=exe,
            arch=arch,
        )

    def preflight(self, pid: int) -> AccessCheck:
        """附加前用真实访问权限试开一次句柄，并给出失败分类。"""
        _require_windows()
        name, _exe, arch = _process_meta(pid)
        bits = host_bits()
        if arch_mismatch(arch, bits):
            return classify_access_error(0, arch, name, bits)
        kernel32 = _kernel32()
        access = PROCESS_VM_READ | PROCESS_VM_WRITE | PROCESS_QUERY_INFORMATION
        handle = kernel32.OpenProcess(access, False, int(pid))
        if not handle:
            return classify_access_error(ctypes.get_last_error(), arch, name, bits)
        kernel32.CloseHandle(handle)
        return AccessCheck(
            ok=True,
            message=f"可读写「{name}」（{arch_label(arch)}）",
            arch=arch,
        )

    def attach(self, pid: int) -> ProcessInfo:
        _require_windows()
        if self._handle:
            self.detach()
        kernel32 = _kernel32()
        name, exe, arch = _process_meta(pid)
        access = PROCESS_QUERY_INFORMATION | PROCESS_VM_OPERATION | PROCESS_VM_READ | PROCESS_VM_WRITE
        handle = kernel32.OpenProcess(access, False, int(pid))
        if not handle:
            error = ctypes.get_last_error()
            check = classify_access_error(error, arch, name, host_bits())
            raise ProcessError(f"打开进程 PID {pid} 失败：{check.message}")
        self._handle = handle
        self._attached_pid = int(pid)
        self._process = ProcessInfo(pid=pid, name=name, arch=arch, exe_path=exe)
        return self._process

    def detach(self) -> None:
        if self._handle and os.name == "nt":
            try:
                _kernel32().CloseHandle(self._handle)
            except Exception:
                pass
        self._handle = None
        self._attached_pid = None
        self._process = None

    # ------------------------------------------------------------------ 内存
    def _ensure_handle(self) -> int:
        if not self._handle:
            raise MemoryAccessError("尚未附加进程")
        return self._handle

    def readable_regions(self) -> list[MemoryRegion]:
        _require_windows()
        handle = self._ensure_handle()
        kernel32 = _kernel32()
        is_64 = sys.maxsize > 2**32
        mbi = MEMORY_BASIC_INFORMATION64() if is_64 else MEMORY_BASIC_INFORMATION32()
        size = ctypes.sizeof(mbi)
        regions: list[MemoryRegion] = []
        address = 0
        while address < MAX_ULONG_PTR:
            result = kernel32.VirtualQueryEx(handle, ctypes.c_void_p(address), ctypes.byref(mbi), size)
            if not result:
                break
            base = int(mbi.BaseAddress)
            region_size = int(mbi.RegionSize)
            if region_size <= 0:
                break
            protect = int(mbi.Protect)
            state = int(mbi.State)
            readable = (
                state == MEM_COMMIT
                and protect != 0
                and not (protect & PAGE_NOACCESS)
                and not (protect & PAGE_GUARD)
            )
            if readable:
                regions.append(
                    MemoryRegion(
                        base=base,
                        size=region_size,
                        protect=protect,
                        state=state,
                        region_type=int(mbi.Type),
                        readable=True,
                    )
                )
            next_address = base + region_size
            if next_address <= address:
                break
            address = next_address
        return regions

    def read(self, address: int, size: int) -> bytes:
        handle = self._ensure_handle()
        kernel32 = _kernel32()
        buffer = ctypes.create_string_buffer(size)
        read_bytes = ctypes.c_size_t(0)
        ok = kernel32.ReadProcessMemory(
            handle, ctypes.c_void_p(address), buffer, ctypes.c_size_t(size), ctypes.byref(read_bytes)
        )
        if not ok:
            error = ctypes.get_last_error()
            raise MemoryAccessError(f"读取地址 0x{address:X} 失败，错误码 {error}")
        return buffer.raw[: read_bytes.value]

    def write(self, address: int, data: bytes) -> int:
        handle = self._ensure_handle()
        kernel32 = _kernel32()
        buffer = ctypes.create_string_buffer(bytes(data), len(data))
        written = ctypes.c_size_t(0)
        ok = kernel32.WriteProcessMemory(
            handle, ctypes.c_void_p(address), buffer, ctypes.c_size_t(len(data)), ctypes.byref(written)
        )
        if not ok:
            error = ctypes.get_last_error()
            raise MemoryAccessError(f"写入地址 0x{address:X} 失败，错误码 {error}")
        return written.value

    def supports_hotkey(self) -> bool:
        return True
