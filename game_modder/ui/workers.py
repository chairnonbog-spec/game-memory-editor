"""后台线程：进程枚举、扫描、OCR。避免阻塞界面。"""

from __future__ import annotations

from PySide6.QtCore import QThread, Signal

from ..core.scanner import ScanMode, Scanner
from ..core.value_types import Number, ValueType


class ProcessListWorker(QThread):
    """枚举进程（Windows 下需要逐个查询架构，可能较慢）。"""

    loaded = Signal(list)
    failed = Signal(str)

    def __init__(self, backend, name_filter: str = "", parent=None) -> None:
        super().__init__(parent)
        self._backend = backend
        self._name_filter = name_filter
        self._cancelled = False

    def cancel(self) -> None:
        self._cancelled = True

    def run(self) -> None:
        try:
            processes = self._backend.list_processes(self._name_filter)
        except Exception as exc:
            if not self._cancelled:
                self.failed.emit(str(exc))
            return
        if not self._cancelled:
            self.loaded.emit(processes)


class ScanWorker(QThread):
    """执行首次扫描或再次扫描。"""

    progress = Signal(object)
    completed = Signal(list, bool)
    failed = Signal(str)

    def __init__(self, scanner: Scanner, value_type: ValueType, mode: ScanMode, value: Number | None, parent=None) -> None:
        super().__init__(parent)
        self._scanner = scanner
        self._value_type = value_type
        self._mode = mode
        self._value = value
        self._first = mode is ScanMode.EXACT and not scanner.results

    @property
    def is_first_scan(self) -> bool:
        return self._first

    def run(self) -> None:
        try:
            if self._first:
                results = self._scanner.first_scan(self._value)
                limit = self._scanner.limit_reached
            else:
                results = self._scanner.rescan(self._mode, self._value)
                limit = False
        except Exception as exc:
            self.failed.emit(str(exc))
            return
        self.completed.emit(results, limit)


class OcrWorker(QThread):
    """把截图交给 OCR 引擎识别（含预处理与数值解析）。"""

    completed = Signal(object, object)  # OcrReadout, QImage
    failed = Signal(str)

    def __init__(self, image, engine, prefer_float: bool = False, parent=None) -> None:
        super().__init__(parent)
        self._image = image
        self._engine = engine
        self._prefer_float = prefer_float

    def run(self) -> None:
        from ..ocr.pipeline import read_number
        from .capture import qimage_to_pil

        try:
            pil_image = qimage_to_pil(self._image)
            readout = read_number(pil_image, self._engine, prefer_float=self._prefer_float)
        except Exception as exc:
            self.failed.emit(str(exc))
            return
        self.completed.emit(readout, self._image)
