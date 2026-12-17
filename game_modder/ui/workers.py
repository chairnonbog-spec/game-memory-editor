"""后台线程：进程枚举、扫描、OCR。避免阻塞界面。"""

from __future__ import annotations

from PySide6.QtCore import QThread, Signal

from ..core.scanner import ScanMode, Scanner
from ..core.value_types import Number, ValueType


class ProcessListWorker(QThread):
    """枚举窗口与进程（Windows 下需要逐个查询架构，可能较慢）。

    默认只取可见顶层窗口；``include_all=True`` 时再补一份完整进程列表，
    用于「显示全部进程（含无窗口）」开关。关键字过滤在界面层完成。
    """

    loaded = Signal(list, list)  # windows, processes
    failed = Signal(str)

    def __init__(self, backend, include_all: bool = False, parent=None) -> None:
        super().__init__(parent)
        self._backend = backend
        self._include_all = include_all
        self._cancelled = False

    def cancel(self) -> None:
        self._cancelled = True

    def run(self) -> None:
        try:
            windows = self._backend.list_windows()
            processes = self._backend.list_processes("") if self._include_all else []
        except Exception as exc:
            if not self._cancelled:
                self.failed.emit(str(exc))
            return
        if not self._cancelled:
            self.loaded.emit(windows, processes)


class UnknownScanWorker(QThread):
    """未知初始值：采集全部对齐值作为变化监听起点。"""

    completed = Signal(object)
    failed = Signal(str)

    def __init__(self, reader, value_type, *, pool_limit: int = 50_000, parent=None) -> None:
        super().__init__(parent)
        self._reader = reader
        self._value_type = value_type
        self._pool_limit = pool_limit

    def run(self) -> None:
        from ..core.change_monitor import ChangeMonitor

        try:
            monitor = ChangeMonitor.from_unknown(
                self._reader,
                self._value_type,
                pool_limit=self._pool_limit,
            )
        except Exception as exc:
            self.failed.emit(str(exc))
            return
        self.completed.emit(monitor)


class AutoScanWorker(QThread):
    """自动定位：多类型扫描 + 评分（可选 LLM），在后台线程执行。"""

    progress = Signal(object)
    completed = Signal(object)
    failed = Signal(str)

    def __init__(
        self,
        engine,
        value,
        *,
        ocr_text: str = "",
        process_name: str = "",
        window_title: str = "",
        llm_client=None,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self._engine = engine
        self._value = value
        self._ocr_text = ocr_text
        self._process_name = process_name
        self._window_title = window_title
        self._llm_client = llm_client

    def cancel(self) -> None:
        self._engine.cancel()

    def run(self) -> None:
        try:
            outcome = self._engine.run(
                self._value,
                ocr_text=self._ocr_text,
                process_name=self._process_name,
                window_title=self._window_title,
                llm_client=self._llm_client,
            )
        except Exception as exc:
            self.failed.emit(str(exc))
            return
        if not outcome.cancelled:
            self.completed.emit(outcome)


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
    """在子线程里做纯计算：PIL 图像预处理 + OCR + 数值解析。

    注意：这里**不创建/操作任何 QWidget、QPixmap、QDialog**，
    QImage 到 PIL 的转换在进入线程前由主线程完成。
    """

    completed = Signal(object, object)  # OcrReadout, PIL.Image
    failed = Signal(str)

    def __init__(self, pil_image, engine, prefer_float: bool = False, parent=None) -> None:
        super().__init__(parent)
        self._image = pil_image
        self._engine = engine
        self._prefer_float = prefer_float

    def run(self) -> None:
        from ..ocr.pipeline import read_number

        try:
            readout = read_number(self._image, self._engine, prefer_float=self._prefer_float)
        except Exception as exc:
            self.failed.emit(str(exc))
            return
        self.completed.emit(readout, self._image)
