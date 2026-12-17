"""核心层：数值类型、扫描、地址簿、数值解析、指针链。"""

from .address_book import AddressBook, AddressEntry, LockManager, LockStatus, read_value, write_value
from .errors import (
    MemoryAccessError,
    ModderError,
    OcrError,
    ProcessError,
    ScanCancelled,
    ScanError,
)
from .numparse import ParseResult, normalize_text, parse_for_type, parse_number
from .pointer import format_address, parse_address, parse_offsets, resolve_pointer_chain
from .scanner import ScanMode, ScanProgress, ScanResult, Scanner
from .value_types import ValueType, values_equal

__all__ = [
    "AddressBook",
    "AddressEntry",
    "LockManager",
    "LockStatus",
    "MemoryAccessError",
    "ModderError",
    "OcrError",
    "ParseResult",
    "ProcessError",
    "ScanCancelled",
    "ScanError",
    "ScanMode",
    "ScanProgress",
    "ScanResult",
    "Scanner",
    "ValueType",
    "format_address",
    "normalize_text",
    "parse_address",
    "parse_for_type",
    "parse_number",
    "parse_offsets",
    "read_value",
    "resolve_pointer_chain",
    "values_equal",
    "write_value",
]
