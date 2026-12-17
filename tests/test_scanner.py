"""扫描器：首次扫描、再次扫描收窄、取消、上限、线程分块。"""

from __future__ import annotations

import struct

import pytest

from game_modder.core.errors import ScanError
from game_modder.core.scanner import ScanMode, Scanner
from game_modder.core.value_types import ValueType


def addresses(results) -> set[int]:
    return {item.address for item in results}


def test_first_scan_finds_all_matching_addresses(planted_backend) -> None:
    scanner = Scanner(planted_backend, ValueType.INT32, chunk_size=64)
    results = scanner.first_scan(1234)
    assert addresses(results) == {0x10001000, 0x10002400}
    assert scanner.result_count == 2
    assert scanner.last_mode is ScanMode.EXACT


def test_first_scan_skips_unreadable_regions(planted_backend) -> None:
    scanner = Scanner(planted_backend, ValueType.INT32)
    results = scanner.first_scan(1234)
    assert all(not (0x20000000 <= item.address < 0x20001000) for item in results)


def test_first_scan_float_and_int64(planted_backend) -> None:
    float_scanner = Scanner(planted_backend, ValueType.FLOAT, chunk_size=64)
    assert addresses(float_scanner.first_scan(99.5)) == {0x10003000}

    int64_scanner = Scanner(planted_backend, ValueType.INT64, chunk_size=64)
    assert addresses(int64_scanner.first_scan(9876543210)) == {0x10004000}


def test_first_scan_across_chunk_boundary(backend) -> None:
    """分块边界上的值也必须被找到（地址按类型对齐）。"""
    offsets = (0x3C, 0x40, 0x7C, 0x100)
    for offset in offsets:
        backend.plant_value(0x10000000 + offset, 4242, ValueType.INT32)
    scanner = Scanner(backend, ValueType.INT32, chunk_size=16, max_threads=2)
    results = scanner.first_scan(4242)
    assert addresses(results) == {0x10000000 + offset for offset in offsets}


def test_rescan_changed_unchanged(planted_backend) -> None:
    scanner = Scanner(planted_backend, ValueType.INT32)
    scanner.first_scan(1234)
    # 模拟游戏里金币从 1234 变成 2000
    planted_backend.simulated_write(0x10001000, struct.pack("<i", 2000))
    results = scanner.rescan(ScanMode.CHANGED)
    assert addresses(results) == {0x10001000}
    assert results[0].value == 2000

    # 再点「未变化」仍然保留
    results = scanner.rescan(ScanMode.UNCHANGED)
    assert addresses(results) == {0x10001000}


def test_rescan_increased_decreased(planted_backend) -> None:
    scanner = Scanner(planted_backend, ValueType.INT32)
    scanner.first_scan(1234)
    planted_backend.simulated_write(0x10001000, struct.pack("<i", 1300))
    planted_backend.simulated_write(0x10002400, struct.pack("<i", 1200))
    increased = scanner.rescan(ScanMode.INCREASED)
    assert addresses(increased) == {0x10001000}

    planted_backend.simulated_write(0x10001000, struct.pack("<i", 900))
    decreased = scanner.rescan(ScanMode.DECREASED)
    assert addresses(decreased) == {0x10001000}


def test_rescan_exact_value(planted_backend) -> None:
    scanner = Scanner(planted_backend, ValueType.INT32)
    scanner.first_scan(1234)
    planted_backend.simulated_write(0x10001000, struct.pack("<i", 5000))
    planted_backend.simulated_write(0x10002400, struct.pack("<i", 6000))
    results = scanner.rescan(ScanMode.EXACT, 6000)
    assert addresses(results) == {0x10002400}
    assert addresses(scanner.results) == {0x10002400}


def test_rescan_without_results_raises(backend) -> None:
    scanner = Scanner(backend, ValueType.INT32)
    with pytest.raises(ScanError):
        scanner.rescan(ScanMode.CHANGED)


def test_rescan_exact_requires_value(planted_backend) -> None:
    scanner = Scanner(planted_backend, ValueType.INT32)
    scanner.first_scan(1234)
    with pytest.raises(ScanError):
        scanner.rescan(ScanMode.EXACT)


def test_result_limit_stops_scan(backend) -> None:
    backend.add_region(0x30000000, 0x4000, fill=0)
    scanner = Scanner(backend, ValueType.INT32, chunk_size=1024, max_results=10)
    results = scanner.first_scan(0)
    assert len(results) == 10
    assert scanner.limit_reached


def test_cancel_scan(backend) -> None:
    backend.add_region(0x30000000, 8 * 1024 * 1024, fill=0)
    scanner = Scanner(backend, ValueType.INT32, chunk_size=1024 * 1024, max_results=1_000_000)
    scanner.set_progress(lambda progress: scanner.cancel())
    results = scanner.first_scan(0)
    assert results == []
    assert scanner.last_cancelled


def test_progress_reports_bytes(planted_backend) -> None:
    seen = []
    scanner = Scanner(planted_backend, ValueType.INT32, progress=seen.append)
    scanner.first_scan(1234)
    assert seen
    assert seen[-1].scanning is False
    assert seen[-1].percent == 100
    assert seen[-1].scanned == seen[-1].total


def test_uint32_scan(backend) -> None:
    backend.plant_value(0x10000100, 4000000000, ValueType.UINT32)
    scanner = Scanner(backend, ValueType.UINT32)
    assert addresses(scanner.first_scan(4000000000)) == {0x10000100}
    with pytest.raises(ValueError):
        Scanner(backend, ValueType.UINT32).first_scan(-1)


def test_float_rescan_uses_tolerance(planted_backend) -> None:
    scanner = Scanner(planted_backend, ValueType.FLOAT)
    scanner.first_scan(99.5)
    # 浮点尾数抖动应视为未变化
    jitter = struct.unpack("<f", struct.pack("<f", 99.500001))[0]
    planted_backend.simulated_write(0x10003000, struct.pack("<f", jitter))
    assert addresses(scanner.rescan(ScanMode.UNCHANGED)) == {0x10003000}
    planted_backend.simulated_write(0x10003000, struct.pack("<f", 120.0))
    assert scanner.rescan(ScanMode.UNCHANGED) == []
