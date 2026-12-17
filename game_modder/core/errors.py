"""通用异常定义。"""

from __future__ import annotations


class ModderError(Exception):
    """本项目所有自定义异常的基类。"""


class ProcessError(ModderError):
    """进程查找 / 附加 / 脱离失败。"""


class MemoryAccessError(ModderError):
    """内存读取 / 写入失败（无权限、地址无效等）。"""


class ScanError(ModderError):
    """扫描参数或扫描过程错误。"""


class ScanCancelled(ModderError):
    """扫描被用户取消。"""


class OcrError(ModderError):
    """OCR 引擎不可用或识别失败。"""
