"""地址解析与指针链（手动多级偏移）。

v1 不自动搜索指针，但允许用户手动输入基址 + 偏移链，按指针解引用得到最终地址。
"""

from __future__ import annotations

import re
from typing import Protocol, Sequence

from .errors import MemoryAccessError


class ReaderLike(Protocol):
    def read(self, address: int, size: int) -> bytes: ...


_HEX_SPLIT = re.compile(r"[,;\s]+")


def parse_address(text: str) -> int:
    """解析用户输入的地址，支持 ``0x7FF6...``、``7FF6...``、十进制。

    纯十六进制字母串（含 A-F）按十六进制处理。
    """
    raw = (text or "").strip().replace("_", "")
    if not raw:
        raise ValueError("地址不能为空")
    if raw.lower().startswith("0x"):
        raw = raw[2:]
        if not raw:
            raise ValueError("地址格式错误")
        return int(raw, 16)
    if re.fullmatch(r"[0-9A-Fa-f]+", raw) and re.search(r"[A-Fa-f]", raw):
        return int(raw, 16)
    try:
        return int(raw, 10)
    except ValueError as exc:
        raise ValueError(f"无法解析地址：{text!r}") from exc


def format_address(address: int) -> str:
    return f"0x{address:016X}"


def parse_offsets(text: str) -> tuple[int, ...]:
    """解析偏移列表，支持 ``0x10, 0x8`` / ``16 8`` / 空串。"""
    raw = (text or "").strip()
    if not raw:
        return ()
    parts = [part for part in _HEX_SPLIT.split(raw) if part]
    offsets: list[int] = []
    for part in parts:
        value = parse_address(part)
        if value < 0:
            raise ValueError(f"偏移不能为负数：{part}")
        offsets.append(value)
    return tuple(offsets)


def resolve_pointer_chain(
    reader: ReaderLike,
    base_address: int,
    offsets: Sequence[int],
    pointer_size: int = 8,
    *,
    max_depth: int = 8,
) -> int:
    """按 ``[[base] + offset0] + offset1 ...`` 解引用，返回最终地址。

    末级偏移不读取，直接相加（与 Cheat Engine 的手动指针链一致）。
    """
    if pointer_size not in (4, 8):
        raise ValueError("指针大小只能是 4 或 8 字节")
    if len(offsets) > max_depth:
        raise ValueError(f"偏移层数超过上限 {max_depth}")
    fmt_size = pointer_size
    current = base_address
    if not offsets:
        return current
    for depth, offset in enumerate(offsets):
        is_last = depth == len(offsets) - 1
        if is_last:
            return current + offset
        try:
            data = reader.read(current + offset, fmt_size)
        except Exception as exc:
            raise MemoryAccessError(f"读取指针失败（第 {depth + 1} 级，地址 0x{current + offset:X}）：{exc}") from exc
        if len(data) < fmt_size:
            raise MemoryAccessError(f"指针读取长度不足（地址 0x{current + offset:X}）")
        current = int.from_bytes(data, "little", signed=False)
        if current == 0:
            raise MemoryAccessError(f"第 {depth + 1} 级指针为空（0x0）")
    return current
