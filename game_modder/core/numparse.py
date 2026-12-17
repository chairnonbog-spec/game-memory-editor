"""OCR 文本 -> 数值 解析。

游戏画面上的数字常见形式：
- ``1,234`` / ``1，234`` / ``1 234``（千分位）
- ``金币: 1234`` / ``1234 金币`` / ``$1,234.50``（前缀后缀）
- OCR 容易把数字认成 ``O o l I | S B`` 等字符，这里只在数字候选串内部做纠正。

纯标准库实现，便于单元测试。
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from typing import Optional, Union

Number = Union[int, float]

# 全角 / 各种排版数字归一化
_FULLWIDTH_DIGITS = {ord(c): str(i) for i, c in enumerate("０１２３４５６７８９")}
_FULLWIDTH_EXTRA = {
    ord("，"): ",",
    ord("．"): ".",
    ord("－"): "-",
    ord("＋"): "+",
    ord("　"): " ",
    ord("\u00a0"): " ",
    ord("\u2009"): " ",
    ord("\u202f"): " ",
    ord("，"): ",",
}

# 数字候选串：允许前导正负号、数字、逗号、点、空格
_NUMBER_TOKEN = re.compile(r"[+\-]?\d[\d,，.\s]*\d|[+\-]?\d")
# OCR 常见混淆字符（只作用于数字候选串，且仅在没有其他解释时使用）
_OCR_FIX = str.maketrans(
    {
        "O": "0",
        "o": "0",
        "D": "0",
        "Q": "0",
        "l": "1",
        "I": "1",
        "|": "1",
        "i": "1",
        "S": "5",
        "s": "5",
        "B": "8",
        "Z": "2",
        "z": "2",
        "g": "9",
        "q": "9",
        "T": "7",
    }
)
_THOUSAND_GROUP = re.compile(r"^\d{1,3}(?:,\d{3})+$")
# 紧挨数字前的 OCR 混淆字符（如 "l234" -> "1234"），只处理前导位置，避免误伤后缀字母
_LEADING_OCR = re.compile(r"(?<![A-Za-z0-9])([OoDlI|iSsBZzgqT])(?=\d)")
_OCR_LETTERS = set("OoDlI|iSsBZzgqT")


@dataclass
class ParseResult:
    """解析结果。"""

    raw: str
    token: str
    value: Optional[Number]
    is_float: bool = False
    had_separator: bool = False
    notes: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return self.value is not None


def normalize_text(text: str) -> str:
    """统一全角字符、去掉不可见字符。"""
    if not text:
        return ""
    text = unicodedata.normalize("NFKC", text)
    text = text.translate(_FULLWIDTH_DIGITS)
    text = text.translate(_FULLWIDTH_EXTRA)
    # 零宽字符
    for ch in ("\u200b", "\u200c", "\u200d", "\ufeff"):
        text = text.replace(ch, "")
    return text


def _fix_ocr_chars(token: str) -> str:
    """把数字候选串里混进来的字母纠正为数字。"""
    fixed = []
    for ch in token:
        if ch.isdigit() or ch in "+-.,":
            fixed.append(ch)
        elif ch == " ":
            continue
        else:
            mapped = ch.translate(_OCR_FIX)
            fixed.append(mapped if mapped.isdigit() else "")
    return "".join(fixed)


def _fix_isolated_ocr_text(text: str) -> str:
    """整串都是「数字 + OCR 混淆字符」时（如 ``S0O``），按数字纠正。

    含空格或其它文字的文本不做整体替换，避免把 ``1234 S`` 误伤成 ``12345``。
    """
    compact = "".join(text.split())
    if not compact:
        return text
    if not any(ch.isdigit() for ch in compact):
        return text
    if not any(ch in _OCR_LETTERS for ch in compact):
        return text
    if all(ch.isdigit() or ch in _OCR_LETTERS or ch in ".,+-" for ch in compact):
        return compact.translate(_OCR_FIX)
    return text


def _split_thousand(token: str) -> tuple[str, bool]:
    """移除千分位分隔符，返回 (清理后的串, 是否出现过千分位)。

    规则：
    - 逗号和点同时出现时，逗号视为千分位；
    - 只有逗号且符合 ``1,234`` / ``1,234,567`` 分组时视为千分位；
    - 只有空格（含窄空格）时直接移除空格，视为千分位。
    """
    token = token.replace(" ", "")
    has_comma = "," in token
    has_dot = "." in token
    if has_comma:
        if _THOUSAND_GROUP.match(token):
            return token.replace(",", ""), True
        if has_dot:
            # 逗号当千分位，点当小数点
            return token.replace(",", ""), True
        # 只有逗号且分组不标准：可能把小数点认成了逗号
        if token.count(",") == 1:
            return token.replace(",", "."), True
        return token.replace(",", ""), True
    return token, False


def parse_number(text: str, *, prefer_float: bool = False) -> ParseResult:
    """从一段 OCR 文本里提取数值。

    识别失败时 ``value`` 为 ``None``，``notes`` 里给出原因，便于界面提示。
    """
    raw = text or ""
    normalized = normalize_text(raw)
    normalized = _fix_isolated_ocr_text(normalized)
    normalized = _LEADING_OCR.sub(lambda match: match.group(1).translate(_OCR_FIX), normalized)
    if not normalized.strip():
        return ParseResult(raw=raw, token="", value=None, notes=["文本为空"])

    token = ""
    for match in _NUMBER_TOKEN.finditer(normalized):
        candidate = match.group(0).strip()
        if candidate:
            token = candidate
            break

    notes: list[str] = []
    if not token:
        fixed = _fix_ocr_chars(normalized.strip())
        if any(ch.isdigit() for ch in fixed):
            token = fixed
            notes.append("使用了 OCR 混淆字符纠正")
        else:
            return ParseResult(raw=raw, token="", value=None, notes=["未找到数字"])

    cleaned, had_sep = _split_thousand(token)
    if had_sep:
        notes.append("已处理千分位分隔符")

    is_float = prefer_float or "." in cleaned
    try:
        if is_float:
            # 多个点：保留第一个作为小数点，其余视为噪声
            if cleaned.count(".") > 1:
                head, _, tail = cleaned.partition(".")
                cleaned = head + "." + tail.replace(".", "")
                notes.append("多个小数点，已按第一个处理")
            value: Number = float(cleaned)
        else:
            value = int(cleaned)
    except ValueError:
        return ParseResult(raw=raw, token=token, value=None, notes=notes + ["数值格式非法"])

    # 浮点结果的整数形态对整数类型更友好（例如 12.0）
    if isinstance(value, float) and value.is_integer() and not (prefer_float or "." in token):
        is_float = False
        value = int(value)

    return ParseResult(
        raw=raw,
        token=token,
        value=value,
        is_float=is_float,
        had_separator=had_sep,
        notes=notes,
    )


def parse_for_type(text: str, value_type) -> ParseResult:
    """按目标数值类型解析：整数类型走整数解析，浮点类型保留小数。"""
    is_float_type = bool(getattr(value_type, "is_float", False))
    return parse_number(text, prefer_float=is_float_type)
