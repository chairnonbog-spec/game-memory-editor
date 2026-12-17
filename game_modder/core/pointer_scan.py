"""有限深度指针链扫描：把写入指令的基址寄存器回溯到「模块 + 偏移」。"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional, Sequence

from ..backend.base import ModuleInfo, WriteEvent
from .disasm import DecodedInstruction
from .value_types import ValueType

POINTER_SIZE = 8


@dataclass
class ChainLink:
    address: int
    value: int
    module: str = ""
    module_offset: int = 0

    @property
    def hex_address(self) -> str:
        return f"0x{self.address:X}"

    @property
    def hex_value(self) -> str:
        return f"0x{self.value:X}"


@dataclass
class StableAddress:
    """可保存的稳定地址：模块 + 偏移 + 多级指针链 + 最终偏移。"""

    module: str
    module_offset: int
    offsets: tuple[int, ...]
    final_offset: int
    chain: list[ChainLink]
    instruction_address: int
    instruction_text: str
    base_register: str
    value_type: ValueType
    instruction_module: str = ""
    instruction_offset: int = 0
    effective_address: int = 0
    note: str = ""

    @property
    def depth(self) -> int:
        return len(self.chain)

    @property
    def expression(self) -> str:
        text = f"{self.module}+0x{self.module_offset:X}"
        for offset in self.offsets:
            if offset:
                text = f"[{text}]+0x{offset:X}"
            else:
                text = f"[{text}]"
        text = f"[{text}]"
        if self.final_offset:
            text += f"+0x{self.final_offset:X}"
        return text

    def resolve(self, reader, modules: Sequence[ModuleInfo]) -> Optional[int]:
        """按「模块 + 偏移」重算当前地址；模块缺失或读取失败返回 None。"""
        base = None
        for module in modules:
            if module.name.lower() == self.module.lower():
                base = module.base
                break
        if base is None:
            return None
        address = base + self.module_offset
        try:
            for offset in self.offsets:
                address = _read_pointer(reader, address) + offset
            address = _read_pointer(reader, address)
        except Exception:
            return None
        return address + self.final_offset

    def describe_chain(self) -> str:
        parts = [f"{self.module}+0x{self.module_offset:X}"]
        for link in self.chain[1:]:
            parts.append(f"[{link.hex_address}]")
        return " → ".join(parts) + f" → +0x{self.final_offset:X}"


@dataclass
class PointerScanConfig:
    max_depth: int = 3
    max_region_bytes: int = 0x800000
    max_total_bytes: int = 0x4000000
    max_results: int = 8


def _read_pointer(reader, address: int) -> int:
    return int.from_bytes(reader.read(address, POINTER_SIZE), "little")


def _module_at(modules: Sequence[ModuleInfo], address: int) -> Optional[ModuleInfo]:
    for module in modules:
        if module.contains(address):
            return module
    return None


def find_pointer_chain(
    reader,
    target_value: int,
    modules: Sequence[ModuleInfo],
    *,
    config: Optional[PointerScanConfig] = None,
) -> list[ChainLink]:
    """在可读内存里搜索指针链，要求终点落在某个模块的地址范围内。

    返回顺序：静态槽 → ... → 基址寄存器值所在槽；找不到返回空列表。
    """
    config = config or PointerScanConfig()
    if not modules:
        return []
    regions = []
    total = 0
    for region in reader.readable_regions():
        if total >= config.max_total_bytes:
            break
        if region.size <= 0:
            continue
        size = min(region.size, config.max_region_bytes)
        regions.append((region.base, size))
        total += size

    visited: set[int] = set()

    def search(value: int, depth: int) -> Optional[list[ChainLink]]:
        if value in visited or depth >= config.max_depth:
            return None
        visited.add(value)
        for base, size in regions:
            try:
                data = reader.read(base, size)
            except Exception:
                continue
            limit = len(data) - POINTER_SIZE + 1
            for offset in range(0, limit, POINTER_SIZE):
                if int.from_bytes(data[offset:offset + POINTER_SIZE], "little") != value:
                    continue
                address = base + offset
                module = _module_at(modules, address)
                if module is not None:
                    return [ChainLink(address, value, module.name, address - module.base)]
                if depth + 1 < config.max_depth:
                    tail = search(address, depth + 1)
                    if tail:
                        return tail + [ChainLink(address, value)]
        return None

    chain = search(int(target_value), 0)
    return chain or []


def build_stable_address(
    reader,
    event: WriteEvent,
    instruction: DecodedInstruction,
    modules: Sequence[ModuleInfo],
    value_type: ValueType,
    *,
    config: Optional[PointerScanConfig] = None,
) -> Optional[StableAddress]:
    """由写入事件 + 解码后的指令生成稳定地址候选。"""
    if instruction.index_register:
        return None  # 含索引寄存器的寻址暂不反解
    base_register = instruction.base_register
    if not base_register:
        return None
    register_value = event.registers.get(base_register)
    if register_value is None:
        return None
    chain = find_pointer_chain(reader, register_value, modules, config=config)
    if not chain:
        return None
    static_link = chain[0]
    instruction_module = _module_at(modules, event.instruction_address)
    stable = StableAddress(
        module=static_link.module,
        module_offset=static_link.module_offset,
        offsets=tuple(0 for _ in range(len(chain) - 1)),
        final_offset=instruction.displacement,
        chain=chain,
        instruction_address=event.instruction_address,
        instruction_text=instruction.text,
        base_register=base_register,
        value_type=value_type,
        instruction_module=instruction_module.name if instruction_module else "",
        instruction_offset=(
            event.instruction_address - instruction_module.base if instruction_module else 0
        ),
        effective_address=int(instruction.effective_address(event.registers) or 0),
    )
    resolved = stable.resolve(reader, modules)
    if resolved != event.address:
        return None
    return stable
