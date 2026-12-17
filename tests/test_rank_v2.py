"""v2.0 排序改进：数组降权、栈 / 映射 / 只读 / 字符串过滤、采样变化加分。"""

from __future__ import annotations

import struct

from game_modder.backend.mock import MockMemoryBackend, MockProcess
from game_modder.core.auto_scan import (
    AutoScanConfig,
    filter_candidates,
    rank_candidates,
)
from game_modder.core.scanner import ScanResult
from game_modder.core.value_types import ValueType


def make_backend() -> MockMemoryBackend:
    process = MockProcess(pid=1000, name="testgame.exe", arch="x64")
    backend = MockMemoryBackend([process])
    backend.attach(1000)
    backend.add_region(0x10000000, 0x10000)
    return backend


def result(address: int, value: int = 1234) -> ScanResult:
    return ScanResult(address=address, value=value, value_type=ValueType.INT32)


def test_strict_filter_excludes_stack_mapped_readonly_and_strings() -> None:
    backend = make_backend()
    backend.add_region(0x30000000, 0x1000)
    backend.add_stack_range(0x30000000, 0x30001000)
    backend.add_region(0x40000000, 0x1000, protect=0x04, region_type=0x40000)  # MEM_MAPPED
    backend.add_region(0x50000000, 0x1000, protect=0x02, region_type=0x20000)  # 只读页
    backend.plant(0x10000204, b"COIN_GOLD")  # 紧邻字符串常量

    candidates = [
        result(0x10001000),  # 干净的可写页
        result(0x10000200),  # 紧邻字符串
        result(0x30000010),  # 栈
        result(0x40000010),  # 映射区
        result(0x50000010),  # 只读页
    ]
    kept = filter_candidates(backend, candidates, AutoScanConfig())

    assert [item.address for item in kept] == [0x10001000]


def test_array_like_candidates_are_downweighted() -> None:
    backend = make_backend()
    addresses = [0x10000200 + index * 4 for index in range(10)]
    results = [result(address) for address in addresses]
    results.append(result(0x10001000))

    ranked = rank_candidates(backend, results, AutoScanConfig(sample_delay=0.0))

    assert ranked[0].address == 0x10001000
    array_candidate = next(item for item in ranked if item.address == 0x10000200)
    assert any("疑似数组" in reason for reason in array_candidate.reasons)
    assert array_candidate.score < ranked[0].score


def test_stack_candidate_reason_and_score() -> None:
    backend = make_backend()
    backend.add_region(0x30000000, 0x1000)
    backend.add_stack_range(0x30000000, 0x30001000)
    ranked = rank_candidates(
        backend,
        [result(0x30000010), result(0x10001000)],
        AutoScanConfig(sample_delay=0.0),
    )
    stack_candidate = next(item for item in ranked if item.address == 0x30000010)
    assert "线程栈" in stack_candidate.reason_text()
    assert stack_candidate.score < ranked[0].score


def test_modified_during_sampling_gets_bonus() -> None:
    class FlakyBackend(MockMemoryBackend):
        def __init__(self, *args, **kwargs) -> None:
            super().__init__(*args, **kwargs)
            self.flips = 0

        def read(self, address: int, size: int) -> bytes:
            if address == 0x10001000:
                self.flips += 1
                if self.flips % 2 == 0:
                    return struct.pack("<i", 999)
            return super().read(address, size)

    process = MockProcess(pid=1000, name="testgame.exe", arch="x64")
    backend = FlakyBackend([process])
    backend.attach(1000)
    backend.add_region(0x10000000, 0x10000)
    backend.plant_value(0x10001000, 777, ValueType.INT32)
    backend.plant_value(0x10002000, 777, ValueType.INT32)

    ranked = rank_candidates(
        backend,
        [result(0x10001000, 777), result(0x10002000, 777)],
        AutoScanConfig(sample_delay=0.0),
    )

    modified = next(item for item in ranked if item.address == 0x10001000)
    assert any("发生变化" in reason for reason in modified.reasons)
    assert ranked[0].address == 0x10001000
