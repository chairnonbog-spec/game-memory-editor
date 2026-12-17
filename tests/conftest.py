"""pytest 公共配置：把项目根目录加入 sys.path，并提供模拟内存夹具。"""

from __future__ import annotations

import struct
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from game_modder.backend.mock import MockMemoryBackend, MockProcess  # noqa: E402
from game_modder.core.value_types import ValueType  # noqa: E402


def make_backend() -> MockMemoryBackend:
    """低地址新区（指针测试用）+ 64KB 可读区间 + 一段不可读区间。"""
    process = MockProcess(pid=1000, name="testgame.exe", arch="x64", exe_path=r"C:\test\testgame.exe")
    backend = MockMemoryBackend([process])
    backend.attach(1000)
    backend.add_region(0x1000, 0x10000, readable=True)
    backend.add_region(0x10000000, 0x10000, readable=True)
    backend.add_region(0x20000000, 0x1000, readable=False)
    return backend


@pytest.fixture()
def backend() -> MockMemoryBackend:
    return make_backend()


@pytest.fixture()
def planted_backend() -> MockMemoryBackend:
    """金币 1234 同时出现在两个地址，另有一个 float 与 int64。"""
    backend = make_backend()
    backend.plant_value(0x10001000, 1234, ValueType.INT32)
    backend.plant_value(0x10002400, 1234, ValueType.INT32)
    backend.plant_value(0x10003000, 99.5, ValueType.FLOAT)
    backend.plant_value(0x10004000, 9876543210, ValueType.INT64)
    # 不可读区间里也放一份，扫描时不应命中
    region = next(item for item in backend.get_process().regions if item.base == 0x20000000)
    region.data[0x100 : 0x104] = struct.pack("<i", 1234)
    return backend
