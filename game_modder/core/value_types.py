"""数值类型：编解码、范围校验与比较。

纯标准库实现，不依赖任何第三方包，方便在 Linux 沙盒里直接跑单测。
"""

from __future__ import annotations

import math
import struct
from enum import Enum
from typing import Union

Number = Union[int, float]

_SPEC = {
    "int32": ("<i", 4, False, "32 位整数"),
    "uint32": ("<I", 4, False, "32 位无符号整数"),
    "int64": ("<q", 8, False, "64 位整数"),
    "float": ("<f", 4, True, "单精度浮点"),
    "double": ("<d", 8, True, "双精度浮点"),
}

# 每种类型允许的取值范围（闭区间），浮点用 None 表示不做整数范围校验
_RANGE = {
    "int32": (-(2**31), 2**31 - 1),
    "uint32": (0, 2**32 - 1),
    "int64": (-(2**63), 2**63 - 1),
}


class ValueType(Enum):
    """可扫描 / 可写入的数值类型。

    刻意不继承 ``str``：本类自定义了 ``encode`` / ``decode``（内存编解码），
    继承 str 会与 ``str.encode`` 冲突。
    """

    INT32 = "int32"
    UINT32 = "uint32"
    INT64 = "int64"
    FLOAT = "float"
    DOUBLE = "double"

    @property
    def size(self) -> int:
        return _SPEC[self.value][1]

    @property
    def struct_format(self) -> str:
        return _SPEC[self.value][0]

    @property
    def is_float(self) -> bool:
        return _SPEC[self.value][2]

    @property
    def label(self) -> str:
        return _SPEC[self.value][3]

    def decode(self, data: bytes, offset: int = 0) -> Number:
        """从字节串中解码一个值。"""
        fmt = self.struct_format
        size = self.size
        if len(data) - offset < size:
            raise ValueError(f"数据长度不足：需要 {size} 字节，实际 {len(data) - offset}")
        return struct.unpack_from(fmt, data, offset)[0]

    def encode(self, value: Number) -> bytes:
        """把数值编码为小端字节串，写入前会做范围校验。"""
        return struct.pack(self.struct_format, self.coerce(value))

    def coerce(self, value: Number) -> Number:
        """把用户输入（字符串以外的数值）规整成该类型可表示的值。"""
        if isinstance(value, bool):
            raise ValueError("布尔值不是合法的数值输入")
        if self.is_float:
            try:
                result = float(value)
            except (TypeError, ValueError) as exc:
                raise ValueError(f"无法把 {value!r} 转换为浮点数") from exc
            if math.isnan(result):
                raise ValueError("NaN 不是可扫描的数值")
            # 单精度需要先舍入，保证写入值与界面上显示的值一致
            if self is ValueType.FLOAT:
                result = struct.unpack("<f", struct.pack("<f", result))[0]
            return result

        try:
            if isinstance(value, float):
                if not value.is_integer():
                    raise ValueError(f"{value} 不是整数，请改用浮点类型或输入整数")
                number = int(value)
            else:
                number = int(value)
        except (TypeError, ValueError) as exc:
            raise ValueError(f"无法把 {value!r} 转换为整数") from exc

        low, high = _RANGE[self.value]
        if not low <= number <= high:
            raise ValueError(f"{number} 超出 {self.label} 范围 [{low}, {high}]")
        return number

    def format_value(self, value: Number) -> str:
        """界面展示用格式化。"""
        if self.is_float:
            # 去掉无意义的小数位，同时保留有效精度
            return f"{value:.6g}"
        return str(value)

    @classmethod
    def from_label(cls, label: str) -> "ValueType":
        for item in cls:
            if item.value == label or item.label == label:
                return item
        raise ValueError(f"未知数值类型：{label}")

    @classmethod
    def labels(cls) -> list[str]:
        return [item.value for item in cls]


def values_equal(a: Number, b: Number, value_type: ValueType) -> bool:
    """判断两次读到的值是否「相等」。

    浮点使用相对容差，避免尾数抖动导致「未变」判断失败。
    """
    if value_type.is_float:
        if math.isnan(a) or math.isnan(b):
            return False
        return abs(a - b) <= max(1e-9, 1e-6 * max(abs(a), abs(b)))
    return int(a) == int(b)
