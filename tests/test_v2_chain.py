"""v2.0 整链：首扫 → 变化过滤 → 断点反解（模拟）→ 档案保存 → 重载命中。"""

from __future__ import annotations

import struct

from game_modder.backend.mock import MockMemoryBackend, MockProcess
from game_modder.core.auto_scan import AutoScanConfig, rank_candidates
from game_modder.core.change_monitor import ChangeMode, ChangeMonitor
from game_modder.core.disasm import find_write_instruction_before
from game_modder.core.pointer_scan import build_stable_address
from game_modder.core.profile import GameProfile, load_profile, save_profile
from game_modder.core.scanner import Scanner
from game_modder.core.value_types import ValueType


def make_game() -> MockMemoryBackend:
    process = MockProcess(pid=1000, name="mockgame.exe", arch="x64", exe_path=r"C:\Games\MockGame\mockgame.exe")
    backend = MockMemoryBackend([process])
    backend.attach(1000)
    backend.add_region(0x20000000, 0x10000, protect=0x04, region_type=0x20000)
    backend.add_region(0x30000000, 0x1000, protect=0x02, region_type=0x20000)
    backend.add_region(0x40000000, 0x1000, protect=0x20, region_type=0x100000)
    backend.plant_value(0x20001000, 1234, ValueType.INT32)  # 真金币
    backend.plant_value(0x20002000, 7, ValueType.INT32)
    backend.plant_value(0x20003000, 356, ValueType.INT32)
    backend.plant_value(0x30000200, 1234, ValueType.INT32)
    backend.plant_value(0x40000200, 1234, ValueType.INT32)
    backend.enable_stable_address_demo(0x20001000)
    return backend


def test_full_v2_pipeline(tmp_path) -> None:
    backend = make_game()
    scanner = Scanner(backend, ValueType.INT32)
    results = scanner.first_scan(1234)
    assert len(results) >= 3

    monitor = ChangeMonitor.from_results(backend, ValueType.INT32, results)
    assert monitor.count >= 3

    # 玩家在游戏里把金币从 1234 改成 1300
    backend.simulated_write(0x20001000, struct.pack("<i", 1300))
    filtered = monitor.filter(ChangeMode.INCREASED)
    assert filtered.after_count == 1
    assert monitor.candidates[0][0] == 0x20001000

    # 只对过滤后的少量候选评分（strict_filters 排除只读 / 映像干扰）
    candidates = [
        type(results[0])(address=address, value=value, value_type=ValueType.INT32)
        for address, value in monitor.candidates
    ]
    ranked = rank_candidates(
        backend,
        candidates,
        AutoScanConfig(strict_filters=True, sample_rounds=1, sample_delay=0.0),
    )
    assert ranked and ranked[0].address == 0x20001000

    # 写入断点（模拟）→ 反解指令 → 指针链 → 模块 + 偏移
    watch = backend.create_write_watch([0x20001000])
    watch.start()
    backend.simulated_write(0x20001000, struct.pack("<i", 999999))
    events = watch.poll()
    watch.stop()
    assert events and events[0].instruction_address == 0x140001003

    instruction = find_write_instruction_before(backend, events[0].instruction_address)
    assert instruction is not None
    stable = build_stable_address(backend, events[0], instruction, backend.modules(), ValueType.INT32)
    assert stable is not None
    assert stable.module == "mockgame.exe"
    assert stable.module_offset == 0x2000
    assert stable.resolve(backend, backend.modules()) == 0x20001000

    # 档案保存 → 重载 → 地址仍命中
    profile = GameProfile.from_stable(stable, "金币", "mockgame.exe", "整链测试")
    path = save_profile(profile, tmp_path)
    loaded = load_profile(path)
    assert loaded.resolve(backend, backend.modules()) == 0x20001000
    assert loaded.value_type is ValueType.INT32
