"""v2.0 写入指令解析：常见 mov / add / SIB / RIP 相对寻址。"""

from __future__ import annotations

from game_modder.core.disasm import decode_instruction, find_write_instruction_before


class CodeReader:
    def __init__(self, base: int, code: bytes) -> None:
        self.base = base
        self.code = code

    def read(self, address: int, size: int) -> bytes:
        offset = address - self.base
        if offset < 0 or offset + size > len(self.code):
            raise OSError("out of range")
        return self.code[offset:offset + size]


def test_mov_reg_plus_disp32() -> None:
    instruction = decode_instruction(b"\x89\x43\x18", 0x140001000)
    assert instruction is not None
    assert instruction.mnemonic == "mov"
    assert instruction.length == 3
    assert instruction.is_write and instruction.memory
    assert instruction.base_register == "rbx"
    assert instruction.displacement == 0x18
    assert "dword ptr" in instruction.text
    assert instruction.effective_address({"rbx": 0x20000FE8}) == 0x20001000


def test_mov_r64_and_immediate() -> None:
    instruction = decode_instruction(b"\x48\x89\x4b\x10", 0x1000)
    assert instruction is not None
    assert instruction.base_register == "rbx"
    assert instruction.displacement == 0x10
    assert instruction.size_bytes == 8
    assert "qword ptr" in instruction.text

    immediate = decode_instruction(b"\xc7\x00\x34\x12\x00\x00", 0x1000)
    assert immediate is not None
    assert immediate.base_register == "rax"
    assert immediate.immediate == 0x1234
    assert immediate.length == 6
    assert immediate.is_write


def test_sib_index_scale() -> None:
    instruction = decode_instruction(b"\x89\x44\x8b\x10", 0x1000)
    assert instruction is not None
    assert instruction.base_register == "rbx"
    assert instruction.index_register == "rcx"
    assert instruction.scale == 4
    assert instruction.displacement == 0x10
    assert instruction.effective_address({"rbx": 0x1000, "rcx": 2}) == 0x1018


def test_rip_relative() -> None:
    instruction = decode_instruction(b"\x89\x0d\x10\x00\x00\x00", 0x140001000)
    assert instruction is not None
    assert instruction.rip_relative is True
    assert instruction.base_register == ""
    assert instruction.effective_address({}) == 0x140001016


def test_find_instruction_before_rip() -> None:
    base = 0x140001000
    reader = CodeReader(base, b"\x90\x90\x89\x43\x18")
    instruction = find_write_instruction_before(reader, base + 5)
    assert instruction is not None
    assert instruction.address == base + 2
    assert instruction.base_register == "rbx"
    assert instruction.displacement == 0x18


def test_reject_unknown_opcode() -> None:
    assert decode_instruction(b"\xff\xff\xff\xff") is None
