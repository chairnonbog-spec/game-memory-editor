"""v2.0 变化收窄：只重读候选、按方向过滤、自动方向、未知初始值。"""

from __future__ import annotations

import struct

from game_modder.backend.mock import MockMemoryBackend, MockProcess
from game_modder.core.change_monitor import ChangeMode, ChangeMonitor
from game_modder.core.scanner import ScanResult
from game_modder.core.value_types import ValueType


def make_backend(size: int = 0x4000) -> MockMemoryBackend:
    process = MockProcess(pid=1000, name="testgame.exe", arch="x64")
    backend = MockMemoryBackend([process])
    backend.attach(1000)
    backend.add_region(0x10000000, size)
    return backend


def results(*pairs) -> list[ScanResult]:
    return [ScanResult(address=address, value=value, value_type=ValueType.INT32) for address, value in pairs]


def test_filter_keeps_only_increased() -> None:
    backend = make_backend()
    backend.plant_value(0x10000010, 1234, ValueType.INT32)
    backend.plant_value(0x10000020, 1234, ValueType.INT32)
    monitor = ChangeMonitor.from_results(backend, ValueType.INT32, results((0x10000010, 1234), (0x10000020, 1234)))

    backend.simulated_write(0x10000010, struct.pack("<i", 1300))
    backend.simulated_write(0x10000020, struct.pack("<i", 1200))
    result = monitor.filter(ChangeMode.INCREASED)

    assert result.before_count == 2
    assert result.after_count == 1
    assert monitor.candidates == [(0x10000010, 1300)]
    assert result.changed and len(result.changed) == 2
    assert "变大了" in result.message


def test_filter_decreased_and_unchanged() -> None:
    backend = make_backend()
    backend.plant_value(0x10000010, 100, ValueType.INT32)
    backend.plant_value(0x10000020, 200, ValueType.INT32)
    backend.plant_value(0x10000030, 300, ValueType.INT32)
    monitor = ChangeMonitor.from_results(
        backend,
        ValueType.INT32,
        results((0x10000010, 100), (0x10000020, 200), (0x10000030, 300)),
    )
    backend.simulated_write(0x10000010, struct.pack("<i", 90))
    backend.simulated_write(0x10000020, struct.pack("<i", 260))
    assert monitor.filter(ChangeMode.DECREASED).after_count == 1

    monitor = ChangeMonitor.from_results(
        backend,
        ValueType.INT32,
        results((0x10000010, 100), (0x10000020, 200), (0x10000030, 300)),
    )
    assert monitor.filter(ChangeMode.UNCHANGED).after_count == 1


def test_auto_direction_picks_majority() -> None:
    backend = make_backend()
    monitor = ChangeMonitor.from_results(
        backend,
        ValueType.INT32,
        results((0x10000010, 100), (0x10000020, 200), (0x10000030, 300)),
    )
    backend.simulated_write(0x10000010, struct.pack("<i", 150))
    backend.simulated_write(0x10000020, struct.pack("<i", 250))
    backend.simulated_write(0x10000030, struct.pack("<i", 250))

    result = monitor.filter(ChangeMode.AUTO)

    assert result.mode is ChangeMode.INCREASED
    assert monitor.count == 2
    assert "自动" not in result.direction


def test_auto_direction_tie_keeps_all_changed() -> None:
    backend = make_backend()
    monitor = ChangeMonitor.from_results(
        backend,
        ValueType.INT32,
        results((0x10000010, 100), (0x10000020, 200)),
    )
    backend.simulated_write(0x10000010, struct.pack("<i", 140))
    backend.simulated_write(0x10000020, struct.pack("<i", 160))

    result = monitor.filter(ChangeMode.AUTO)

    assert result.mode is ChangeMode.AUTO
    assert result.after_count == 2
    assert "不明确" in result.direction


def test_filter_only_reads_candidates() -> None:
    class CountingBackend(MockMemoryBackend):
        def __init__(self, *args, **kwargs) -> None:
            super().__init__(*args, **kwargs)
            self.addresses: list[int] = []

        def read(self, address: int, size: int) -> bytes:
            self.addresses.append(address)
            return super().read(address, size)

    process = MockProcess(pid=1000, name="testgame.exe", arch="x64")
    backend = CountingBackend([process])
    backend.attach(1000)
    backend.add_region(0x10000000, 0x4000)
    backend.plant_value(0x10000010, 1234, ValueType.INT32)
    monitor = ChangeMonitor.from_results(backend, ValueType.INT32, results((0x10000010, 1234)))
    backend.addresses.clear()

    monitor.filter(ChangeMode.INCREASED)

    assert backend.addresses == [0x10000010], "变化过滤只应重读候选地址，不能全量扫描"


def test_unknown_initial_value_collects_aligned_values() -> None:
    backend = make_backend(size=0x100)
    backend.plant_value(0x10000000, 11, ValueType.INT32)
    backend.plant_value(0x10000004, 22, ValueType.INT32)

    monitor = ChangeMonitor.from_unknown(backend, ValueType.INT32, pool_limit=100)

    assert monitor.count == 0x100 // 4
    candidates = dict(monitor.candidates)
    assert candidates[0x10000000] == 11
    assert candidates[0x10000004] == 22

    backend.simulated_write(0x10000004, struct.pack("<i", 33))
    result = monitor.filter(ChangeMode.INCREASED)
    assert result.after_count == 1
    assert monitor.candidates == [(0x10000004, 33)]


def test_peek_does_not_mutate_candidates() -> None:
    backend = make_backend()
    backend.plant_value(0x10000010, 1234, ValueType.INT32)
    backend.plant_value(0x10000020, 1234, ValueType.INT32)
    monitor = ChangeMonitor.from_results(backend, ValueType.INT32, results((0x10000010, 1234), (0x10000020, 1234)))
    backend.simulated_write(0x10000010, struct.pack("<i", 1300))

    changed = monitor.peek()

    assert [item.address for item in changed] == [0x10000010]
    assert monitor.count == 2
    assert monitor.last_changes
