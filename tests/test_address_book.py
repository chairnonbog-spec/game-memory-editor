"""地址簿、写入、锁定与指针链。"""

from __future__ import annotations

import struct

import pytest

from game_modder.core.address_book import AddressBook, AddressEntry, LockManager, read_value, write_value
from game_modder.core.errors import MemoryAccessError
from game_modder.core.pointer import format_address, parse_address, parse_offsets, resolve_pointer_chain
from game_modder.core.value_types import ValueType


def test_write_and_read_back(backend) -> None:
    written = write_value(backend, 0x10000100, ValueType.INT32, 888)
    assert written == 888
    assert read_value(backend, 0x10000100, ValueType.INT32) == 888
    assert backend.snapshot(0x10000100, 4) == struct.pack("<i", 888)


def test_write_value_coerces_float_to_int(backend) -> None:
    assert write_value(backend, 0x10000104, ValueType.INT32, 12.0) == 12
    with pytest.raises(ValueError):
        write_value(backend, 0x10000104, ValueType.INT32, 12.5)


def test_write_out_of_range_raises(backend) -> None:
    with pytest.raises(MemoryAccessError):
        write_value(backend, 0x90000000, ValueType.INT32, 1)


def test_address_book_duplicate_rejected(backend) -> None:
    book = AddressBook()
    book.add_from_scan("金币", 0x10000100, ValueType.INT32, 1)
    with pytest.raises(ValueError):
        book.add_from_scan("金币2", 0x10000100, ValueType.INT32, 2)
    # 不同类型允许同地址
    book.add_from_scan("金币浮点", 0x10000100, ValueType.FLOAT, 1.0)
    assert len(book) == 2


def test_refresh_reads_current_values(backend) -> None:
    book = AddressBook()
    entry = book.add_from_scan("金币", 0x10000100, ValueType.INT32, 0)
    backend.plant_value(0x10000100, 4321, ValueType.INT32)
    book.refresh(backend)
    assert entry.last_value == 4321
    assert entry.last_error == ""


def test_refresh_records_error(backend) -> None:
    book = AddressBook()
    entry = book.add_from_scan("坏地址", 0x90000000, ValueType.INT32, 0)
    book.refresh(backend)
    assert entry.last_value is None
    assert entry.last_error
    assert entry.display_value() == "读取失败"


def test_lock_manager_keeps_writing(backend) -> None:
    book = AddressBook()
    entry = book.add_from_scan("生命值", 0x10000200, ValueType.INT32, 100)
    entry.locked = True
    entry.lock_value = 100
    manager = LockManager(backend, book)
    statuses = manager.tick()
    assert statuses and statuses[0].ok
    assert read_value(backend, 0x10000200, ValueType.INT32) == 100

    # 模拟游戏把血量改回 60，锁定会写回 100
    backend.simulated_write(0x10000200, struct.pack("<i", 60))
    manager.tick()
    assert read_value(backend, 0x10000200, ValueType.INT32) == 100

    entry.locked = False
    backend.simulated_write(0x10000200, struct.pack("<i", 60))
    manager.tick()
    assert read_value(backend, 0x10000200, ValueType.INT32) == 60


def test_lock_manager_reports_error(backend) -> None:
    book = AddressBook()
    entry = book.add_from_scan("坏地址", 0x90000000, ValueType.INT32, 1)
    entry.locked = True
    entry.lock_value = 1
    manager = LockManager(backend, book)
    statuses = manager.tick()
    assert statuses and not statuses[0].ok
    assert manager.error_count == 1


def test_pointer_chain(backend) -> None:
    """[0x2000 + 0x10] -> 0x3000；[0x3000 + 0x8] -> 0x4000；最终 0x4000 + 0x2C。"""
    backend.plant(0x2010, (0x3000).to_bytes(8, "little"))
    backend.plant(0x3008, (0x4000).to_bytes(8, "little"))
    backend.plant_value(0x402C, 777, ValueType.INT32)
    final = resolve_pointer_chain(backend, 0x2000, (0x10, 0x8, 0x2C), 8)
    assert final == 0x402C
    assert read_value(backend, final, ValueType.INT32) == 777


def test_pointer_chain_single_offset_no_deref(backend) -> None:
    assert resolve_pointer_chain(backend, 0x1000, (0x20,), 8) == 0x1020
    assert resolve_pointer_chain(backend, 0x1000, (), 8) == 0x1000


def test_pointer_chain_null_pointer(backend) -> None:
    backend.plant(0x2010, (0).to_bytes(8, "little"))
    with pytest.raises(MemoryAccessError):
        resolve_pointer_chain(backend, 0x2000, (0x10, 0x8), 8)


def test_pointer_chain_32bit(backend) -> None:
    backend.plant(0x2010, (0x3000).to_bytes(4, "little"))
    backend.plant(0x3008, (0x4000).to_bytes(4, "little"))
    final = resolve_pointer_chain(backend, 0x2000, (0x10, 0x8, 0x2C), 4)
    assert final == 0x402C


def test_entry_target_address_uses_chain(backend) -> None:
    backend.plant(0x2010, (0x3000).to_bytes(8, "little"))
    entry = AddressEntry(
        name="链式金币",
        address=0x2000,
        value_type=ValueType.INT32,
        base_address=0x2000,
        offsets=(0x10, 0x2C),
    )
    assert entry.is_pointer_chain
    assert entry.target_address(backend, 8) == 0x302C
    assert "0x2C" in entry.chain_text


def test_parse_address_and_offsets() -> None:
    assert parse_address("0x7FF6A1B2") == 0x7FF6A1B2
    assert parse_address("7FF6A1B2") == 0x7FF6A1B2
    assert parse_address("1234") == 1234
    assert parse_offsets("0x10, 0x8 0x2C") == (0x10, 0x8, 0x2C)
    assert parse_offsets("") == ()
    with pytest.raises(ValueError):
        parse_address("")
    with pytest.raises(ValueError):
        parse_address("0xZZ")
    assert format_address(0x1000) == "0x0000000000001000"
