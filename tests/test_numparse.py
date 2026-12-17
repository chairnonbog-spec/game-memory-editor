"""OCR 文本数值解析。"""

from __future__ import annotations

import pytest

from game_modder.core.numparse import normalize_text, parse_for_type, parse_number
from game_modder.core.value_types import ValueType


@pytest.mark.parametrize(
    "text,expected",
    [
        ("1234", 1234),
        ("1,234", 1234),
        ("1,234,567", 1234567),
        ("金币：12,345", 12345),
        ("金币 1 234", 1234),
        ("$1,234", 1234),
        ("1234 金币", 1234),
        ("+42", 42),
        ("-42", -42),
        ("１２３４", 1234),
        ("l234", 1234),
        ("S0O", 500),
        ("  88  ", 88),
    ],
)
def test_parse_integers(text: str, expected: int) -> None:
    result = parse_number(text)
    assert result.value == expected, result.notes


@pytest.mark.parametrize(
    "text,expected",
    [
        ("99.5", 99.5),
        ("$1,234.50", 1234.5),
        ("-0.25", -0.25),
        ("12,5", 12.5),  # 欧洲写法：单个逗号当小数点
        ("99.0", 99.0),
    ],
)
def test_parse_floats(text: str, expected: float) -> None:
    result = parse_number(text, prefer_float=True)
    assert result.value == pytest.approx(expected)


def test_parse_float_keeps_fraction() -> None:
    result = parse_number("12.75")
    assert result.is_float
    assert result.value == 12.75


def test_parse_failure_returns_none() -> None:
    result = parse_number("没有数字")
    assert result.value is None
    assert result.notes
    empty = parse_number("")
    assert empty.value is None


def test_parse_thousand_separator_flag() -> None:
    result = parse_number("1,234")
    assert result.had_separator
    assert "千分位" in "".join(result.notes)


def test_normalize_fullwidth() -> None:
    assert normalize_text("１２３，４５６") == "123,456"


def test_parse_for_type() -> None:
    assert parse_for_type("1,234", ValueType.INT32).value == 1234
    result = parse_for_type("1,234", ValueType.DOUBLE)
    assert result.value == 1234.0
    assert isinstance(result.value, float)


def test_parse_extra_notes_for_multiple_dots() -> None:
    result = parse_number("1.2.3", prefer_float=True)
    assert result.value == pytest.approx(1.23)
