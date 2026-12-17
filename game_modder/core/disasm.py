"""最小 x86 / x64 写入指令解码器。

只覆盖硬件断点常见写指令形式（mov / add / sub / or / xor 到内存），
用于从异常发生时的 RIP 反推「基址寄存器 + 偏移」。不追求完整反汇编；
如果需要更完整的指令集，可安装 capstone 后在此处替换实现。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional

REG64 = ["rax", "rcx", "rdx", "rbx", "rsp", "rbp", "rsi", "rdi",
         "r8", "r9", "r10", "r11", "r12", "r13", "r14", "r15"]
REG32 = ["eax", "ecx", "edx", "ebx", "esp", "ebp", "esi", "edi",
         "r8d", "r9d", "r10d", "r11d", "r12d", "r13d", "r14d", "r15d"]
REG16 = ["ax", "cx", "dx", "bx", "sp", "bp", "si", "di",
         "r8w", "r9w", "r10w", "r11w", "r12w", "r13w", "r14w", "r15w"]
REG8 = ["al", "cl", "dl", "bl", "spl", "bpl", "sil", "dil",
        "r8b", "r9b", "r10b", "r11b", "r12b", "r13b", "r14b", "r15b"]

_PREFIXES = {0x66, 0x67, 0xF0, 0xF2, 0xF3}


@dataclass
class DecodedInstruction:
    address: int
    length: int
    mnemonic: str
    operands: str
    text: str
    is_write: bool = False
    memory: bool = False
    base_register: str = ""
    index_register: str = ""
    scale: int = 1
    displacement: int = 0
    rip_relative: bool = False
    size_bytes: int = 0
    immediate: Optional[int] = None
    extra: dict = field(default_factory=dict)

    def effective_address(self, registers: dict[str, int]) -> Optional[int]:
        if not self.memory:
            return None
        if self.rip_relative:
            return self.address + self.length + self.displacement
        if self.index_register and self.base_register:
            base = registers.get(self.base_register)
            index = registers.get(self.index_register)
            if base is None or index is None:
                return None
            return base + index * self.scale + self.displacement
        if self.base_register:
            base = registers.get(self.base_register)
            if base is None:
                return None
            return base + self.displacement
        return self.displacement

    def describe_expression(self) -> str:
        parts = []
        if self.base_register:
            parts.append(self.base_register)
        if self.index_register:
            if self.base_register:
                parts.append(f"+{self.index_register}*{self.scale}")
            else:
                parts.append(f"{self.index_register}*{self.scale}")
        if self.displacement:
            sign = "+" if self.displacement > 0 else "-"
            parts.append(f"{sign}0x{abs(self.displacement):X}")
        return "[" + "".join(parts) + "]" if parts else f"[0x{self.displacement:X}]"


class _Reader:
    def __init__(self, code: bytes, address: int) -> None:
        self.code = code
        self.address = address
        self.pos = 0

    def u8(self) -> int:
        value = self.code[self.pos]
        self.pos += 1
        return value

    def take(self, count: int) -> bytes:
        value = self.code[self.pos:self.pos + count]
        if len(value) < count:
            raise ValueError("指令被截断")
        self.pos += count
        return value

    def i8(self) -> int:
        value = self.u8()
        return value - 0x100 if value >= 0x80 else value

    def i16(self) -> int:
        return int.from_bytes(self.take(2), "little", signed=True)

    def i32(self) -> int:
        return int.from_bytes(self.take(4), "little", signed=True)

    def u32(self) -> int:
        return int.from_bytes(self.take(4), "little", signed=False)


def _register(reg: int, bits: int) -> str:
    table = REG8 if bits == 8 else REG16 if bits == 16 else REG32 if bits == 32 else REG64
    return table[reg & 0xF]


def _parse_modrm(reader: _Reader, bits: int, addr_bits: int, rex_r: int, rex_x: int, rex_b: int):
    """返回 (mod, reg_name, rm_is_memory, base, index, scale, disp, rip_relative, rm_reg)。"""
    modrm = reader.u8()
    mod = modrm >> 6
    reg = ((modrm >> 3) & 7) | (rex_r << 3)
    rm = (modrm & 7) | (rex_b << 3)
    reg_name = _register(reg, bits)
    base = ""
    index = ""
    scale = 1
    disp = 0
    rip_relative = False
    memory = mod != 3

    if not memory:
        return mod, reg_name, False, "", "", 1, 0, False, _register(rm, bits)

    if rm == 4:  # SIB
        sib = reader.u8()
        scale = 1 << (sib >> 6)
        index_reg = ((sib >> 3) & 7) | (rex_x << 3)
        base_reg = (sib & 7) | (rex_b << 3)
        if index_reg != 4:
            index = _register(index_reg, addr_bits)
        if (sib & 7) == 5 and mod == 0:
            disp = reader.i32()
            base = ""
        else:
            base = _register(base_reg, addr_bits)
            if mod == 1:
                disp = reader.i8()
            elif mod == 2:
                disp = reader.i32()
    elif rm == 5 and mod == 0:
        disp = reader.i32()
        rip_relative = addr_bits == 64
        base = ""
    else:
        base = _register(rm, addr_bits)
        if mod == 1:
            disp = reader.i8()
        elif mod == 2:
            disp = reader.i32()
    return mod, reg_name, True, base, index, scale, disp, rip_relative, ""


def decode_instruction(code: bytes, address: int = 0, is_64: bool = True) -> Optional[DecodedInstruction]:
    """解码一条指令；无法识别时返回 None。"""
    if not code:
        return None
    reader = _Reader(code, address)
    try:
        prefix_66 = False
        rex = 0
        while reader.pos < len(code):
            byte = code[reader.pos]
            if byte in _PREFIXES:
                prefix_66 = prefix_66 or byte == 0x66
                reader.pos += 1
                continue
            if is_64 and 0x40 <= byte <= 0x4F:
                rex = byte
                reader.pos += 1
                continue
            break
        opcode = reader.u8()
        rex_w = bool(rex & 0x8)
        rex_r = (rex >> 2) & 1
        rex_x = (rex >> 1) & 1
        rex_b = rex & 1
        bits = 64 if is_64 and rex_w else (16 if prefix_66 else 32)

        if opcode not in (0x88, 0x89, 0x8A, 0x8B, 0xC6, 0xC7, 0x01, 0x29, 0x09, 0x31):
            return None
        is_write = opcode in (0x88, 0x89, 0xC6, 0xC7, 0x01, 0x29, 0x09, 0x31)
        mnemonic = {
            0x88: "mov", 0x89: "mov", 0x8A: "mov", 0x8B: "mov",
            0xC6: "mov", 0xC7: "mov", 0x01: "add", 0x29: "sub",
            0x09: "or", 0x31: "xor",
        }[opcode]
        mod, reg_name, memory, base, index, scale, disp, rip_relative, rm_reg = _parse_modrm(
            reader, bits, 64 if is_64 else 32, rex_r, rex_x, rex_b
        )
        immediate = None
        if opcode in (0xC6,):
            immediate = reader.u8()
        elif opcode in (0xC7,):
            immediate = reader.i32() if bits != 16 else reader.i16()

        if opcode in (0x88, 0xC6):
            size_bytes = 1
        else:
            size_bytes = bits // 8

        if not memory:
            target = rm_reg
            source = reg_name if opcode in (0x88, 0x89, 0x8A, 0x8B) else (
                f"0x{immediate:X}" if immediate is not None else reg_name
            )
            operands = f"{target}, {source}"
        else:
            mem = DecodedInstruction(
                address, 0, mnemonic, "", "", base_register=base, index_register=index,
                scale=scale, displacement=disp, rip_relative=rip_relative, memory=True,
            ).describe_expression()
            if opcode in (0x88, 0x89):
                source = reg_name
            elif opcode in (0xC6, 0xC7):
                source = f"0x{immediate:X}"
            elif opcode in (0x01, 0x29, 0x09, 0x31):
                source = reg_name
            else:
                source = f"0x{immediate:X}" if immediate is not None else reg_name
            operands = f"{mem}, {source}"

        length = reader.pos
        size_name = {1: "byte", 2: "word", 4: "dword", 8: "qword"}.get(size_bytes, f"{size_bytes}")
        text = f"{mnemonic} {size_name} ptr {operands}" if memory else f"{mnemonic} {operands}"
        return DecodedInstruction(
            address=address,
            length=length,
            mnemonic=mnemonic,
            operands=operands,
            text=text,
            is_write=is_write,
            memory=memory,
            base_register=base,
            index_register=index,
            scale=scale,
            displacement=disp,
            rip_relative=rip_relative,
            size_bytes=size_bytes,
            immediate=immediate,
        )
    except (IndexError, ValueError):
        return None


def find_write_instruction_before(reader, rip: int, *, max_back: int = 15, is_64: bool = True):
    """硬件断点异常里的 RIP 指向写入指令之后，向前搜索该指令。"""
    start = 0
    code = b""
    for back in range(max_back, 1, -1):
        start = rip - back
        if start < 0:
            continue
        try:
            code = reader.read(start, back)
        except Exception:
            continue
        if code:
            break
    if not code:
        return None
    # 从最短的候选开始尝试，找到「刚好结束于 RIP」的内存写指令
    for length in range(2, len(code) + 1):
        offset = len(code) - length
        candidate = decode_instruction(code[offset:], start + offset, is_64=is_64)
        if candidate is None:
            continue
        if candidate.address + candidate.length == rip and candidate.is_write and candidate.memory:
            return candidate
    return None
