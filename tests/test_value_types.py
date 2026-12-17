"""数值类型编解码与范围校验。"""

from __future__ import annotations

import math
import struct

import pytest

from game_modder.core.value_types import ValueType, values_equal


@pytest.mark.parametrize(
    "value_type,value",
    [
        (ValueType.INT32, -123456),
        (ValueType.INT32, 0),
        (ValueType.UINT32, 4294967295),
        (ValueType.INT64, 9223372036854775807),
        (ValueType.FLOAT, 99.5),
        (ValueType.DOUBLE, -3.1415926535),
    ],
)
def test_roundtrip(value_type: ValueType, value) -> None:
    encoded = value_type.encode(value)
    assert len(encoded) == value_type.size
    decoded = value_type.decode(encoded)
    if value_type.is_float:
        assert math.isclose(decoded, value, rel_tol=1e-6)
    else:
        assert decoded == value


def test_little_endian_layout() -> None:
    assert ValueType.INT32.encode(1) == b"\x01\x00\x00\x00"
    assert ValueType.INT64.encode(1) == b"\x01\x00\x00\x00\x00\x00\x00\x00"
    assert ValueType.INT32.decode(b"\xff\xff\xff\xff") == -1
    assert ValueType.UINT32.decode(b"\xff\xff\xff\xff") == 4294967295


def test_float_encode_matches_float32() -> None:
    assert ValueType.FLOAT.encode(0.1) == struct.pack("<f", 0.1)
    # 单精度会把 0.1 舍入到最近的 float32
    assert ValueType.FLOAT.decode(ValueType.FLOAT.encode(0.1)) != 0.1


def test_int_coerce_rejects_fractional_and_overflow() -> None:
    with pytest.raises(ValueError):
        ValueType.INT32.coerce(1.5)
    with pytest.raises(ValueError):
        ValueType.INT32.coerce(2**31)
    with pytest.raises(ValueError):
        ValueType.UINT32.coerce(-1)
    with pytest.raises(ValueError):
        ValueType.INT64.coerce(2**63)
    assert ValueType.INT32.coerce(3.0) == 3


def test_float_rejects_nan() -> None:
    with pytest.raises(ValueError):
        ValueType.FLOAT.coerce(float("nan"))


def test_values_equal_float_tolerance() -> None:
    a = ValueType.FLOAT.decode(ValueType.FLOAT.encode(99.9))
    b = 99.9
    assert values_equal(a, b, ValueType.FLOAT)
    assert not values_equal(a, 99.8, ValueType.FLOAT)
    assert values_equal(1234, 1234.0, ValueType.INT32)


def test_labels_and_from_label() -> None:
    assert ValueType.from_label("int32") is ValueType.INT32
    assert ValueType.from_label("单精度浮点") is ValueType.FLOAT
    assert ValueType.FLOAT.format_value(1.23456789) == "1.23457"
    assert ValueType.INT32.format_value(5) == "5"
