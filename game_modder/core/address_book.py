"""地址簿、数值读写与锁定定时器。

锁定使用「定时写回」策略：UI 侧用 QTimer 周期调用 :meth:`LockManager.tick`，
测试里可以直接循环调用，避免依赖 Qt。
"""

from __future__ import annotations

import time
import uuid
from dataclasses import dataclass, field
from typing import Optional, Protocol

from .errors import MemoryAccessError
from .pointer import resolve_pointer_chain
from .value_types import Number, ValueType


class ReaderWriter(Protocol):
    def read(self, address: int, size: int) -> bytes: ...

    def write(self, address: int, data: bytes) -> int: ...


@dataclass
class AddressEntry:
    """地址簿条目。"""

    name: str
    address: int
    value_type: ValueType
    note: str = ""
    locked: bool = False
    lock_value: Optional[Number] = None
    base_address: Optional[int] = None
    offsets: tuple[int, ...] = ()
    uid: str = field(default_factory=lambda: uuid.uuid4().hex)
    last_value: Optional[Number] = None
    last_error: str = ""

    @property
    def is_pointer_chain(self) -> bool:
        return bool(self.offsets)

    @property
    def chain_text(self) -> str:
        if not self.offsets:
            return ""
        offsets = ", ".join(f"0x{value:X}" for value in self.offsets)
        base = f"0x{(self.base_address or 0):X}"
        return f"[{base}] + {offsets}"

    def target_address(self, reader: Optional[ReaderWriter] = None, pointer_size: int = 8) -> int:
        """计算当前应读写的地址；指针链需要 reader 解引用。"""
        if not self.offsets:
            return self.address
        if reader is None:
            raise MemoryAccessError("指针链条目需要已附加进程才能解析")
        base = self.base_address if self.base_address is not None else self.address
        return resolve_pointer_chain(reader, base, self.offsets, pointer_size)

    def display_value(self) -> str:
        if self.last_error:
            return "读取失败"
        if self.last_value is None:
            return "-"
        return self.value_type.format_value(self.last_value)


def read_value(reader: ReaderWriter, address: int, value_type: ValueType) -> Number:
    data = reader.read(address, value_type.size)
    if len(data) < value_type.size:
        raise MemoryAccessError(f"读取地址 0x{address:X} 失败：数据不足")
    return value_type.decode(data)


def write_value(reader: ReaderWriter, address: int, value_type: ValueType, value: Number) -> Number:
    """把数值写回目标地址，返回实际写入的值（已按类型规整）。"""
    coerced = value_type.coerce(value)
    payload = value_type.encode(coerced)
    written = reader.write(address, payload)
    if written != len(payload):
        raise MemoryAccessError(f"写入地址 0x{address:X} 失败：只写入 {written}/{len(payload)} 字节")
    return coerced


class AddressBook:
    """地址簿容器（无 UI 依赖）。"""

    def __init__(self) -> None:
        self._entries: list[AddressEntry] = []

    def __len__(self) -> int:
        return len(self._entries)

    @property
    def entries(self) -> list[AddressEntry]:
        return list(self._entries)

    def get(self, uid: str) -> Optional[AddressEntry]:
        for entry in self._entries:
            if entry.uid == uid:
                return entry
        return None

    def add(self, entry: AddressEntry) -> AddressEntry:
        if any(item.address == entry.address and item.value_type is entry.value_type for item in self._entries):
            raise ValueError(f"地址 0x{entry.address:X}（{entry.value_type.label}）已在地址簿中")
        self._entries.append(entry)
        return entry

    def add_from_scan(self, name: str, address: int, value_type: ValueType, value: Optional[Number] = None) -> AddressEntry:
        entry = AddressEntry(name=name, address=address, value_type=value_type, last_value=value)
        if value is not None:
            entry.lock_value = value
        return self.add(entry)

    def remove(self, uid: str) -> bool:
        for index, entry in enumerate(self._entries):
            if entry.uid == uid:
                del self._entries[index]
                return True
        return False

    def clear(self) -> None:
        self._entries.clear()

    def refresh(self, reader: ReaderWriter, pointer_size: int = 8) -> list[AddressEntry]:
        """刷新所有条目的当前值；读失败写入 ``last_error``。"""
        for entry in self._entries:
            entry.last_error = ""
            try:
                address = entry.target_address(reader, pointer_size)
                entry.last_value = read_value(reader, address, entry.value_type)
            except Exception as exc:
                entry.last_value = None
                entry.last_error = str(exc)
        return self.entries


@dataclass
class LockStatus:
    uid: str
    name: str
    ok: bool
    message: str = ""
    written: Optional[Number] = None


class LockManager:
    """定时把锁定条目的值写回目标进程。"""

    def __init__(self, reader: ReaderWriter, book: AddressBook, pointer_size: int = 8) -> None:
        self.reader = reader
        self.book = book
        self.pointer_size = pointer_size
        self.last_tick = 0.0
        self.success_count = 0
        self.error_count = 0
        self._last_errors: dict[str, str] = {}

    def tick(self) -> list[LockStatus]:
        statuses: list[LockStatus] = []
        now = time.monotonic()
        self.last_tick = now
        for entry in self.book.entries:
            if not entry.locked:
                continue
            if entry.lock_value is None:
                statuses.append(LockStatus(entry.uid, entry.name, False, "未设置锁定值"))
                continue
            try:
                address = entry.target_address(self.reader, self.pointer_size)
                written = write_value(self.reader, address, entry.value_type, entry.lock_value)
                entry.last_value = written
                entry.last_error = ""
                self.success_count += 1
                statuses.append(LockStatus(entry.uid, entry.name, True, written=written))
                self._last_errors.pop(entry.uid, None)
            except Exception as exc:
                self.error_count += 1
                entry.last_error = str(exc)
                statuses.append(LockStatus(entry.uid, entry.name, False, str(exc)))
                self._last_errors[entry.uid] = str(exc)
        return statuses
