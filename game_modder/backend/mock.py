"""模拟内存后端：在没有 Windows 的环境（Linux 沙盒 / CI）里跑通扫描与写入。

它按与真实后端完全相同的接口工作，测试可以随意「种植」数值、制造不可读区间。
"""

from __future__ import annotations

import threading
from dataclasses import dataclass, field
from typing import Optional

from ..core.errors import MemoryAccessError, ProcessError
from .base import (
    AccessCheck,
    AccessFailure,
    MemoryBackend,
    MemoryRegion,
    ModuleInfo,
    ProcessInfo,
    WindowInfo,
    WriteEvent,
    WriteWatchSession,
    arch_label,
    classify_access_error,
    filter_processes,
)


@dataclass
class MockRegion:
    base: int
    size: int
    data: bytearray
    readable: bool = True
    protect: int = 0x04
    state: int = 0x1000
    region_type: int = 0x20000

    def as_region(self) -> MemoryRegion:
        return MemoryRegion(
            base=self.base,
            size=self.size,
            protect=self.protect,
            state=self.state,
            region_type=self.region_type,
            readable=self.readable,
        )


@dataclass
class MockProcess:
    pid: int
    name: str
    arch: str = "x64"
    exe_path: str = ""
    regions: list[MockRegion] = field(default_factory=list)


@dataclass
class MockWindow:
    """假窗口：rect 为屏幕坐标 (left, top, right, bottom)。"""

    hwnd: int
    pid: int
    title: str
    rect: tuple[int, int, int, int] = (0, 0, 800, 600)
    visible: bool = True

    def contains(self, x: int, y: int) -> bool:
        left, top, right, bottom = self.rect
        return left <= x < right and top <= y < bottom


class MockWriteWatch(WriteWatchSession):
    """模拟硬件断点：目标地址被写入时生成带指令 / 寄存器的事件。"""

    def __init__(self, backend: "MockMemoryBackend", addresses: list[int]) -> None:
        self._backend = backend
        self._addresses = {int(address) for address in addresses}
        self._events: list[WriteEvent] = []
        self._active = False
        self._lock = threading.RLock()

    @property
    def active(self) -> bool:
        return self._active

    def start(self) -> None:
        self._active = True

    def stop(self) -> None:
        self._active = False
        try:
            self._backend._watches.remove(self)
        except ValueError:
            pass

    def poll(self) -> list[WriteEvent]:
        with self._lock:
            events = list(self._events)
            self._events.clear()
        return events

    def notify(self, address: int, size: int) -> None:
        if not self._active or address not in self._addresses:
            return
        # 与演示模块里的 `mov [rbx+0x18], eax`（89 43 18）保持一致
        registers = {"rbx": address - 0x18, "rip": 0x140001003, "eax": 0}
        with self._lock:
            self._events.append(
                WriteEvent(
                    address=address,
                    instruction_address=0x140001003,
                    registers=registers,
                    thread_id=1,
                    size=size,
                    note="模拟硬件断点：mov [rbx+0x18], eax",
                )
            )


class MockMemoryBackend(MemoryBackend):
    """基于字节数组的假进程内存。"""

    key = "mock"
    label = "模拟内存（仅测试）"

    def __init__(
        self,
        processes: Optional[list[MockProcess]] = None,
        windows: Optional[list[MockWindow]] = None,
    ) -> None:
        super().__init__()
        self._lock = threading.RLock()
        self._processes: dict[int, MockProcess] = {}
        default_set = processes is None
        for process in processes or default_mock_processes():
            self._processes[process.pid] = process
        # 只在默认数据下提供假窗口，避免干扰只关心内存的用例
        self.windows: list[MockWindow] = list(
            windows if windows is not None else (default_mock_windows() if default_set else [])
        )
        self.cursor_pos: tuple[int, int] = (100, 100)
        self.denied_pids: set[int] = set()
        self.protected_pids: set[int] = set()
        self.host_bits = 64
        self.read_calls = 0
        self.write_calls = 0
        self.fail_reads = False
        self._modules: list[ModuleInfo] = []
        self._stack_ranges: list[tuple[int, int]] = []
        self._watches: list[MockWriteWatch] = []


    # ------------------------------------------------------------------ 进程
    def list_processes(self, name_filter: str = "") -> list[ProcessInfo]:
        infos = [
            ProcessInfo(pid=item.pid, name=item.name, arch=item.arch, exe_path=item.exe_path)
            for item in self._processes.values()
        ]
        return filter_processes(infos, name_filter)

    def add_process(self, process: MockProcess) -> None:
        self._processes[process.pid] = process

    # ------------------------------------------------------------------ 窗口
    def add_window(self, window: MockWindow) -> None:
        self.windows.append(window)

    def _window_info(self, window: MockWindow) -> WindowInfo:
        process = self._processes.get(window.pid)
        return WindowInfo(
            hwnd=window.hwnd,
            title=window.title,
            pid=window.pid,
            process_name=process.name if process else "",
            exe_path=process.exe_path if process else "",
            arch=process.arch if process else "unknown",
        )

    def list_windows(self) -> list[WindowInfo]:
        """只返回可见窗口；隐藏窗口由「显示全部进程」开关兜底。"""
        return [self._window_info(window) for window in self.windows if window.visible]

    def window_at(self, x: Optional[int] = None, y: Optional[int] = None) -> Optional[WindowInfo]:
        """按屏幕坐标命中窗口（后加入的视为更靠上层）。"""
        if x is None or y is None:
            x, y = self.cursor_pos
        for window in reversed(self.windows):
            if window.visible and window.contains(int(x), int(y)):
                return self._window_info(window)
        return None

    def preflight(self, pid: int) -> AccessCheck:
        """模拟 OpenProcess 预检：支持 denied / protected / 32 位宿主不匹配三种失败。"""
        process = self._processes.get(int(pid))
        if process is None:
            return classify_access_error(87, process_name="")
        if int(pid) in self.protected_pids:
            return AccessCheck(
                ok=False,
                failure=AccessFailure.PROTECTED,
                message=(
                    f"受保护进程：「{process.name}」属于系统保护 / PPL 进程，"
                    "即使管理员权限也无法读写内存，请换一个目标。"
                ),
                arch=process.arch,
            )
        if int(pid) in self.denied_pids:
            return AccessCheck(
                ok=False,
                failure=AccessFailure.PERMISSION,
                message=(
                    f"权限不足：打开「{process.name}」被拒绝（错误码 5）。"
                    "请右键以管理员身份运行本工具。"
                ),
                arch=process.arch,
            )
        if self.host_bits < 64 and process.arch in ("x64", "arm64"):
            return classify_access_error(0, process.arch, process.name, self.host_bits)
        return AccessCheck(
            ok=True,
            message=f"可读写「{process.name}」（{arch_label(process.arch)}）",
            arch=process.arch,
        )

    # ------------------------------------------------------------------ 模块 / 栈 / 断点
    def add_module(self, module: ModuleInfo) -> None:
        self._modules.append(module)

    def modules(self) -> list[ModuleInfo]:
        return list(self._modules)

    def add_stack_range(self, start: int, end: int) -> None:
        self._stack_ranges.append((int(start), int(end)))

    def stack_ranges(self) -> list[tuple[int, int]]:
        return list(self._stack_ranges)

    def create_write_watch(self, addresses: list[int]) -> MockWriteWatch:
        watch = MockWriteWatch(self, addresses)
        self._watches.append(watch)
        return watch

    def _notify_watches(self, address: int, size: int) -> None:
        for watch in list(self._watches):
            watch.notify(address, size)

    def enable_stable_address_demo(
        self,
        candidate_address: int,
        *,
        module_base: int = 0x140000000,
        module_size: int = 0x10000,
        code_offset: int = 0x1000,
        static_offset: int = 0x2000,
        heap_slot: int = 0x21000000,
        displacement: int = 0x18,
    ) -> None:
        """布置一套可反解的模拟现场：mov [rbx+disp], eax + 静态指针链。

        模块静态槽 → 堆槽 → 基址寄存器值（candidate - disp）。
        """
        module_name = "mockgame.exe"
        if not any(item.base == module_base for item in self._modules):
            self.add_module(ModuleInfo(module_name, module_base, module_size, r"C:\Games\MockGame\mockgame.exe"))
            if not any(region.base == module_base for region in self.get_process().regions):
                self.add_region(module_base, module_size, protect=0x20, region_type=0x100000)
        if not any(region.base == heap_slot for region in self.get_process().regions):
            self.add_region(heap_slot, 0x1000, protect=0x04, region_type=0x20000)
        code = b"\x89\x43" + bytes([displacement & 0xFF])
        self.plant(module_base + code_offset, code)
        self.plant(heap_slot, (candidate_address - displacement).to_bytes(8, "little"))
        self.plant(module_base + static_offset, heap_slot.to_bytes(8, "little"))

    def attach(self, pid: int) -> ProcessInfo:
        process = self._processes.get(pid)
        if process is None:
            raise ProcessError(f"PID {pid} 不存在（模拟后端）")
        info = ProcessInfo(pid=process.pid, name=process.name, arch=process.arch, exe_path=process.exe_path)
        self._attached_pid = pid
        self._process = info
        return info

    def detach(self) -> None:
        self._attached_pid = None
        self._process = None

    # ------------------------------------------------------------------ 测试工具
    def get_process(self, pid: Optional[int] = None) -> MockProcess:
        target = pid if pid is not None else self._attached_pid
        if target is None or target not in self._processes:
            raise ProcessError("未附加模拟进程")
        return self._processes[target]

    def add_region(
        self,
        base: int,
        size: int,
        *,
        readable: bool = True,
        fill: int = 0,
        pid: Optional[int] = None,
        protect: int = 0x04,
        region_type: int = 0x20000,
    ) -> MockRegion:
        process = self.get_process(pid)
        with self._lock:
            region = MockRegion(
                base=base,
                size=size,
                data=bytearray([fill]) * size,
                readable=readable,
                protect=protect,
                region_type=region_type,
            )
            process.regions.append(region)
            process.regions.sort(key=lambda item: item.base)
            return region

    def plant(self, address: int, payload: bytes, pid: Optional[int] = None) -> None:
        """向指定地址写入字节（用于构造待扫描数据）。"""
        self._write_raw(address, payload, pid)

    def plant_value(self, address: int, value, value_type, pid: Optional[int] = None) -> None:
        self.plant(address, value_type.encode(value), pid)

    def snapshot(self, address: int, size: int, pid: Optional[int] = None) -> bytes:
        return self.read(address, size)

    # ------------------------------------------------------------------ 内存
    def readable_regions(self) -> list[MemoryRegion]:
        process = self.get_process()
        with self._lock:
            return [region.as_region() for region in process.regions if region.readable]

    def _find_region(self, address: int, size: int, process: MockProcess, *, for_write: bool) -> MockRegion:
        for region in process.regions:
            if region.base <= address and address + size <= region.base + region.size:
                if not region.readable:
                    raise MemoryAccessError(f"地址 0x{address:X} 不可读")
                return region
        raise MemoryAccessError(f"地址 0x{address:X} 不在任何已提交区间内（长度 {size}）")

    def read(self, address: int, size: int) -> bytes:
        if self.fail_reads:
            raise MemoryAccessError("模拟读取失败")
        process = self.get_process()
        with self._lock:
            self.read_calls += 1
            region = self._find_region(address, size, process, for_write=False)
            offset = address - region.base
            return bytes(region.data[offset : offset + size])

    def write(self, address: int, data: bytes) -> int:
        process = self.get_process()
        with self._lock:
            self.write_calls += 1
            region = self._find_region(address, len(data), process, for_write=True)
            offset = address - region.base
            region.data[offset : offset + len(data)] = data
            self._notify_watches(address, len(data))
            return len(data)

    def _write_raw(self, address: int, payload: bytes, pid: Optional[int]) -> None:
        process = self.get_process(pid)
        with self._lock:
            region = self._find_region(address, len(payload), process, for_write=True)
            offset = address - region.base
            region.data[offset : offset + len(payload)] = payload
            self._notify_watches(address, len(payload))

    def simulated_write(self, address: int, payload: bytes) -> None:
        """供测试模拟「游戏内部改变了数值」。"""
        self._write_raw(address, payload, None)


def default_mock_processes() -> list[MockProcess]:
    """演示进程：同一 exe 的两个实例 + 一个 32 位进程 + 一个没有窗口的实例。"""
    return [
        MockProcess(pid=4242, name="mockgame.exe", arch="x64", exe_path=r"C:\Games\MockGame\mockgame.exe"),
        MockProcess(pid=4243, name="mockgame.exe", arch="x64", exe_path=r"C:\Games\MockGame\mockgame.exe"),
        MockProcess(pid=4244, name="mockgame.exe", arch="x64", exe_path=r"C:\Games\MockGame\mockgame.exe"),
        MockProcess(pid=5150, name="mockgame32.exe", arch="x86", exe_path=r"C:\Games\MockGame32\mockgame32.exe"),
    ]


def default_mock_windows() -> list[MockWindow]:
    """假窗口：三个可见窗口 + 一个隐藏窗口，覆盖过滤与同名分组场景。"""
    return [
        MockWindow(hwnd=1001, pid=4242, title="Mock Game - 主窗口", rect=(0, 0, 800, 600)),
        MockWindow(hwnd=1002, pid=4243, title="Mock Game - 小号", rect=(900, 0, 1600, 500)),
        MockWindow(hwnd=1003, pid=5150, title="Mock Game 32 - 窗口", rect=(1700, 0, 2300, 400)),
        MockWindow(hwnd=1004, pid=4244, title="隐藏的启动画面", rect=(0, 700, 400, 1000), visible=False),
    ]
