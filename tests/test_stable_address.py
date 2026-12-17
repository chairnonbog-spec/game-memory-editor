"""v2.0 断点反解：模拟写入 → 解码指令 → 指针链 → 档案保存 / 重载命中。"""

from __future__ import annotations

import struct

from game_modder.backend.mock import MockMemoryBackend, MockProcess
from game_modder.core.disasm import find_write_instruction_before
from game_modder.core.pointer_scan import (
    PointerScanConfig,
    build_stable_address,
    find_pointer_chain,
)
from game_modder.core.profile import GameProfile, list_profiles, load_profile, save_profile
from game_modder.core.value_types import ValueType


def make_backend() -> MockMemoryBackend:
    process = MockProcess(pid=1000, name="testgame.exe", arch="x64", exe_path=r"C:\test\testgame.exe")
    backend = MockMemoryBackend([process])
    backend.attach(1000)
    backend.add_region(0x20000000, 0x10000, protect=0x04, region_type=0x20000)
    backend.plant_value(0x20001000, 1234, ValueType.INT32)
    backend.enable_stable_address_demo(0x20001000)
    return backend


def capture_event(backend: MockMemoryBackend):
    watch = backend.create_write_watch([0x20001000])
    watch.start()
    backend.simulated_write(0x20001000, struct.pack("<i", 1300))
    events = watch.poll()
    watch.stop()
    assert events, "模拟写入应产生硬件断点事件"
    return events[0]


def test_write_watch_records_instruction_and_registers() -> None:
    backend = make_backend()
    event = capture_event(backend)
    assert event.address == 0x20001000
    assert event.instruction_address == 0x140001003
    assert event.registers["rbx"] == 0x20001000 - 0x18

    instruction = find_write_instruction_before(backend, event.instruction_address)
    assert instruction is not None
    assert instruction.text.startswith("mov")
    assert instruction.base_register == "rbx"
    assert instruction.displacement == 0x18


def test_pointer_chain_reaches_module_static_slot() -> None:
    backend = make_backend()
    modules = backend.modules()
    chain = find_pointer_chain(backend, 0x20001000 - 0x18, modules, config=PointerScanConfig(max_depth=3))

    assert len(chain) == 2
    assert chain[0].module == "mockgame.exe"
    assert chain[0].module_offset == 0x2000
    assert chain[0].value == 0x21000000
    assert chain[1].address == 0x21000000


def test_build_stable_address_and_resolve() -> None:
    backend = make_backend()
    modules = backend.modules()
    event = capture_event(backend)
    instruction = find_write_instruction_before(backend, event.instruction_address)
    assert instruction is not None

    stable = build_stable_address(backend, event, instruction, modules, ValueType.INT32)
    assert stable is not None
    assert stable.module == "mockgame.exe"
    assert stable.module_offset == 0x2000
    assert stable.final_offset == 0x18
    assert stable.base_register == "rbx"
    assert stable.instruction_text.startswith("mov")
    assert "movgame" not in stable.expression
    assert stable.resolve(backend, modules) == 0x20001000


def test_pointer_depth_limit_returns_empty() -> None:
    backend = make_backend()
    modules = backend.modules()
    chain = find_pointer_chain(backend, 0x20001000 - 0x18, modules, config=PointerScanConfig(max_depth=1))
    assert chain == []


def test_profile_save_load_and_resolve(tmp_path) -> None:
    backend = make_backend()
    modules = backend.modules()
    event = capture_event(backend)
    instruction = find_write_instruction_before(backend, event.instruction_address)
    stable = build_stable_address(backend, event, instruction, modules, ValueType.INT32)
    assert stable is not None

    profile = GameProfile.from_stable(
        stable,
        name="金币",
        process_name="testgame.exe",
        note="模拟断点反解",
    )
    path = save_profile(profile, tmp_path)
    assert path.exists()
    assert "金币" in path.name

    loaded = load_profile(path)
    assert loaded.name == "金币"
    assert loaded.module == "mockgame.exe"
    assert loaded.resolve(backend, modules) == 0x20001000

    # 模拟重启：模块基址变化，偏移仍能命中
    moved = [type(module)(module.name, 0x150000000, module.size, module.path) for module in modules]
    backend.add_region(0x150000000, 0x10000, protect=0x20, region_type=0x100000)
    backend.plant(0x150002000, (0x21000000).to_bytes(8, "little"))
    assert loaded.resolve(backend, moved) == 0x20001000

    assert [item.name for item in list_profiles(tmp_path)] == ["金币"]
