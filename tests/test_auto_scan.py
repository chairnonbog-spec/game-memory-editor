"""v1.2.0 自动定位流水线：多类型扫描、候选评分、继续收窄、自动命名。"""

from __future__ import annotations

import struct

from game_modder.backend.mock import MockMemoryBackend, MockProcess
from game_modder.core.address_book import AddressBook
from game_modder.core.auto_scan import (
    AutoScanConfig,
    AutoScanEngine,
    rank_candidates,
    refine_candidates,
    suggest_entry_name,
)
from game_modder.core.numparse import parse_number
from game_modder.core.scanner import ScanResult
from game_modder.core.value_types import ValueType


def make_backend(*, protect: int = 0x04, region_type: int = 0x20000, size: int = 0x10000) -> MockMemoryBackend:
    process = MockProcess(pid=1000, name="testgame.exe", arch="x64", exe_path=r"C:\test\testgame.exe")
    backend = MockMemoryBackend([process])
    backend.attach(1000)
    backend.add_region(0x10000000, size, protect=protect, region_type=region_type)
    return backend


def config(**overrides) -> AutoScanConfig:
    defaults = {"sample_delay": 0.0}
    defaults.update(overrides)
    return AutoScanConfig(**defaults)


# --------------------------------------------------------------------- 多类型扫描
def test_stops_at_first_type_within_threshold() -> None:
    backend = make_backend()
    backend.plant_value(0x10001000, 1234, ValueType.INT32)

    outcome = AutoScanEngine(backend, config()).run(1234)

    assert outcome.used_type is ValueType.INT32
    assert outcome.total_found == 1
    assert [value_type for value_type, _ in outcome.type_counts] == [ValueType.INT32]
    assert outcome.candidates[0].address == 0x10001000
    assert outcome.candidates[0].value == 1234
    assert outcome.candidates[0].score > 0
    assert outcome.candidates[0].reason_text()


def test_zero_hits_continue_to_next_type() -> None:
    backend = make_backend()
    backend.plant_value(0x10002000, 3_000_000_000, ValueType.UINT32)

    outcome = AutoScanEngine(backend, config()).run(3_000_000_000)

    assert outcome.used_type is ValueType.UINT32
    assert outcome.type_counts[0] == (ValueType.INT32, 0)
    assert outcome.type_counts[1] == (ValueType.UINT32, 1)
    assert outcome.notes and "int32" in outcome.notes[0]


def test_falls_back_to_smallest_set_when_all_above_threshold() -> None:
    backend = make_backend()
    outcome = AutoScanEngine(backend, config(stop_threshold=10, display_limit=5)).run(0)

    assert outcome.oversized is True
    assert outcome.used_type is ValueType.INT64
    assert outcome.total_found == 0x10000 // 8
    assert len(outcome.candidates) == 5
    assert any("超过" in note for note in outcome.notes)


def test_cancellation_stops_pipeline() -> None:
    backend = make_backend()
    backend.plant_value(0x10001000, 1234, ValueType.INT32)
    engine = AutoScanEngine(backend, config())
    messages: list[str] = []

    def on_progress(progress) -> None:
        messages.append(progress.message)
        engine.cancel()

    engine.set_progress(on_progress)
    outcome = engine.run(1234)

    assert outcome.cancelled is True
    assert outcome.candidates == []
    assert messages


# --------------------------------------------------------------------- 评分
def test_rank_prefers_writable_region() -> None:
    backend = make_backend()
    backend.add_region(0x30000000, 0x1000, protect=0x02, region_type=0x100000)
    results = [
        ScanResult(address=0x30000010, value=777, value_type=ValueType.INT32),
        ScanResult(address=0x20000010, value=777, value_type=ValueType.INT32),
    ]
    backend.add_region(0x20000000, 0x1000, protect=0x04, region_type=0x20000)
    ranked = rank_candidates(backend, results, config())

    assert ranked[0].address == 0x20000010
    assert ranked[0].writable is True
    assert "可写" in ranked[0].reason_text()
    assert "只读" in ranked[1].reason_text()


def test_rank_rewards_neighbors_and_alignment() -> None:
    backend = make_backend()
    results = [
        ScanResult(address=0x10000010, value=777, value_type=ValueType.INT32),
        ScanResult(address=0x10000020, value=777, value_type=ValueType.INT32),
        ScanResult(address=0x10000030, value=777, value_type=ValueType.INT32),
    ]
    ranked = rank_candidates(backend, results, config(neighbor_span=0x10))

    assert ranked[0].address == 0x10000020
    assert ranked[0].neighbors == 2
    assert "附近有 2 个同值候选" in ranked[0].reason_text()
    assert "16 字节对齐" in ranked[0].reason_text()


def test_rank_flags_unstable_sample() -> None:
    class FlakyBackend(MockMemoryBackend):
        def __init__(self, *args, **kwargs) -> None:
            super().__init__(*args, **kwargs)
            self.flips = 0

        def read(self, address: int, size: int) -> bytes:
            self.flips += 1
            if address == 0x10000000 and self.flips % 2 == 0:
                return struct.pack("<i", 999)
            return super().read(address, size)

    process = MockProcess(pid=1000, name="testgame.exe", arch="x64")
    backend = FlakyBackend([process])
    backend.attach(1000)
    backend.add_region(0x10000000, 0x1000)
    backend.plant_value(0x10000000, 777, ValueType.INT32)

    ranked = rank_candidates(
        backend,
        [ScanResult(address=0x10000000, value=777, value_type=ValueType.INT32)],
        config(),
    )

    assert ranked[0].stable is False
    assert "发生变化" in ranked[0].reason_text()
    assert ranked[0].score < 80


def test_rank_handles_missing_region_info() -> None:
    backend = make_backend()
    backend.plant_value(0x10001000, 42, ValueType.INT32)
    ranked = rank_candidates(
        backend,
        [ScanResult(address=0x60000000, value=42, value_type=ValueType.INT32)],
        config(),
    )
    assert "未找到内存区间信息" in ranked[0].reason_text()
    assert ranked[0].writable is False


# --------------------------------------------------------------------- 继续收窄
def test_refine_keeps_only_changed_values() -> None:
    backend = make_backend()
    backend.plant_value(0x10001000, 1234, ValueType.INT32)
    backend.plant_value(0x10002000, 1234, ValueType.INT32)
    results = [
        ScanResult(address=0x10001000, value=1234, value_type=ValueType.INT32),
        ScanResult(address=0x10002000, value=1234, value_type=ValueType.INT32),
    ]
    ranked = rank_candidates(backend, results, config())
    backend.simulated_write(0x10002000, struct.pack("<i", 1300))

    refined = refine_candidates(backend, ranked)

    assert refined.ok
    assert refined.changed == 1
    assert refined.unchanged == 1
    assert refined.kept[0].address == 0x10002000
    assert refined.kept[0].value == 1300


def test_refine_reports_when_nothing_changed() -> None:
    backend = make_backend()
    backend.plant_value(0x10001000, 1234, ValueType.INT32)
    ranked = rank_candidates(
        backend,
        [ScanResult(address=0x10001000, value=1234, value_type=ValueType.INT32)],
        config(),
    )

    refined = refine_candidates(backend, ranked)

    assert not refined.ok
    assert refined.unchanged == 1
    assert "未检测到" in refined.message


# --------------------------------------------------------------------- 命名 / 整链
def test_suggest_entry_name_uses_ocr_context() -> None:
    assert suggest_entry_name("金币: 1,234") == "金币"
    assert suggest_entry_name("Gold 1,234") == "Gold"
    assert suggest_entry_name("$1,234.50") == "数值"
    assert suggest_entry_name("1,234") == "数值"
    assert suggest_entry_name("", fallback="数值7") == "数值7"
    assert suggest_entry_name("血量 1234 点").startswith("血量")


def test_ocr_to_scan_to_address_book_chain() -> None:
    backend = make_backend()
    backend.plant_value(0x10001000, 1234, ValueType.INT32)

    readout = parse_number("金币: 1,234")
    assert readout.value == 1234

    outcome = AutoScanEngine(backend, config()).run(readout.value, ocr_text=readout.raw)
    best = outcome.best
    assert best is not None

    book = AddressBook()
    entry = book.add_from_scan(
        suggest_entry_name(outcome.ocr_text, f"数值{len(book) + 1}"),
        best.address,
        best.value_type,
        best.value,
    )
    entry.note = f"OCR：{outcome.ocr_text}；原始值：{outcome.value}；评分：{best.score}（{best.reason_text()}）"

    assert entry.name == "金币"
    assert entry.value_type is ValueType.INT32
    assert entry.last_value == 1234
    assert "原始值：1234" in entry.note
    assert len(book) == 1
