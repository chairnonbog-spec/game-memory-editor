"""模拟内存后端：在没有 Windows 的环境（Linux 沙盒 / CI）里跑通扫描与写入。

它按与真实后端完全相同的接口工作，测试可以随意「种植」数值、制造不可读区间。
"""

from __future__ import annotations

import threading
from dataclasses import dataclass, field
from typing import Optional

from ..core.errors import MemoryAccessError, ProcessError
from .base import MemoryBackend, MemoryRegion, ProcessInfo, filter_processes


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


class MockMemoryBackend(MemoryBackend):
    """基于字节数组的假进程内存。"""

    key = "mock"
    label = "模拟内存（仅测试）"

    def __init__(self, processes: Optional[list[MockProcess]] = None) -> None:
        super().__init__()
        self._lock = threading.RLock()
        self._processes: dict[int, MockProcess] = {}
        for process in processes or default_mock_processes():
            self._processes[process.pid] = process
        self.read_calls = 0
        self.write_calls = 0
        self.fail_reads = False

    # ------------------------------------------------------------------ 进程
    def list_processes(self, name_filter: str = "") -> list[ProcessInfo]:
        infos = [
            ProcessInfo(pid=item.pid, name=item.name, arch=item.arch, exe_path=item.exe_path)
            for item in self._processes.values()
        ]
        return filter_processes(infos, name_filter)

    def add_process(self, process: MockProcess) -> None:
        self._processes[process.pid] = process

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

    def add_region(self, base: int, size: int, *, readable: bool = True, fill: int = 0, pid: Optional[int] = None) -> MockRegion:
        process = self.get_process(pid)
        with self._lock:
            region = MockRegion(base=base, size=size, data=bytearray([fill]) * size, readable=readable)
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
            return len(data)

    def _write_raw(self, address: int, payload: bytes, pid: Optional[int]) -> None:
        process = self.get_process(pid)
        with self._lock:
            region = self._find_region(address, len(payload), process, for_write=True)
            offset = address - region.base
            region.data[offset : offset + len(payload)] = payload

    def simulated_write(self, address: int, payload: bytes) -> None:
        """供测试模拟「游戏内部改变了数值」。"""
        self._write_raw(address, payload, None)


def default_mock_processes() -> list[MockProcess]:
    """两个演示进程，便于界面在非 Windows 环境下展示。"""
    return [
        MockProcess(pid=4242, name="mockgame.exe", arch="x64", exe_path=r"C:\Games\MockGame\mockgame.exe"),
        MockProcess(pid=5150, name="mockgame32.exe", arch="x86", exe_path=r"C:\Games\MockGame32\mockgame32.exe"),
    ]
