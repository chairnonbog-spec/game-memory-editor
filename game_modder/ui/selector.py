"""全屏框选覆盖层：拖拽框住画面上的数字。

每个显示器一个覆盖窗口，避免多屏 / 高 DPI 下的坐标错位；任意窗口完成拖拽
都会发出全局坐标矩形。右键或 Esc 取消。
"""

from __future__ import annotations

from typing import Optional

from PySide6.QtCore import QObject, QPoint, QRect, Qt, Signal
from PySide6.QtGui import QColor, QFont, QGuiApplication, QPainter, QPen
from PySide6.QtWidgets import QWidget


class _OverlayWindow(QWidget):
    def __init__(self, manager: "RegionSelector", screen) -> None:
        super().__init__()
        self._manager = manager
        self._screen = screen
        self._origin: Optional[QPoint] = None
        self._current: Optional[QPoint] = None
        self.setWindowFlags(
            Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool | Qt.NoDropShadowWindowHint
        )
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WA_DeleteOnClose, True)
        self.setCursor(Qt.CrossCursor)
        self.setMouseTracking(True)
        self.setGeometry(screen.geometry())

    # ------------------------------------------------------------ 事件
    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.RightButton:
            self._manager.cancel()
            return
        if event.button() == Qt.LeftButton:
            self._origin = event.position().toPoint()
            self._current = self._origin
            self.update()

    def mouseMoveEvent(self, event) -> None:
        self._current = event.position().toPoint()
        self.update()

    def mouseReleaseEvent(self, event) -> None:
        if event.button() != Qt.LeftButton or self._origin is None:
            return
        rect = self._selection()
        self._origin = None
        self._current = None
        if rect.width() < 8 or rect.height() < 8:
            return
        global_rect = QRect(rect)
        global_rect.translate(self.geometry().topLeft())
        self._manager.finish(global_rect)

    def keyPressEvent(self, event) -> None:
        if event.key() == Qt.Key_Escape:
            self._manager.cancel()

    def _selection(self) -> QRect:
        if self._origin is None or self._current is None:
            return QRect()
        return QRect(self._origin, self._current).normalized()

    # ------------------------------------------------------------ 绘制
    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.fillRect(self.rect(), QColor(10, 16, 30, 130))

        selection = self._selection()
        if not selection.isEmpty():
            painter.setCompositionMode(QPainter.CompositionMode_Clear)
            painter.fillRect(selection, Qt.transparent)
            painter.setCompositionMode(QPainter.CompositionMode_SourceOver)

            pen = QPen(QColor(90, 180, 255), 2, Qt.SolidLine)
            painter.setPen(pen)
            painter.drawRect(selection.adjusted(0, 0, -1, -1))

            label = f"{selection.width()} x {selection.height()}"
            painter.setFont(QFont("Microsoft YaHei", 10))
            metrics = painter.fontMetrics()
            text_width = metrics.horizontalAdvance(label) + 12
            text_rect = QRect(selection.left(), max(0, selection.top() - 26), text_width, 22)
            painter.fillRect(text_rect, QColor(20, 28, 46, 210))
            painter.setPen(QColor(235, 242, 255))
            painter.drawText(text_rect, Qt.AlignCenter, label)

            # 十字辅助线
            painter.setPen(QPen(QColor(255, 255, 255, 90), 1, Qt.DashLine))
            center = selection.center()
            painter.drawLine(selection.left(), center.y(), selection.right(), center.y())
            painter.drawLine(center.x(), selection.top(), center.x(), selection.bottom())

        hint = "拖拽框选画面上的数字  |  Esc / 右键取消"
        painter.setFont(QFont("Microsoft YaHei", 11))
        painter.setPen(QColor(240, 245, 255))
        hint_rect = QRect(0, 12, self.width(), 28)
        painter.drawText(hint_rect, Qt.AlignHCenter | Qt.AlignVCenter, hint)
        painter.end()


class RegionSelector(QObject):
    """框选控制器。"""

    selected = Signal(QRect)
    cancelled = Signal()

    def __init__(self, parent: Optional[QObject] = None) -> None:
        super().__init__(parent)
        self._windows: list[_OverlayWindow] = []
        self._active = False

    @property
    def active(self) -> bool:
        return self._active

    def start(self) -> None:
        if self._active:
            return
        screens = QGuiApplication.screens()
        if not screens:
            self.cancelled.emit()
            return
        self._active = True
        for screen in screens:
            window = _OverlayWindow(self, screen)
            window.show()
            window.raise_()
            window.activateWindow()
            self._windows.append(window)

    def finish(self, rect: QRect) -> None:
        if not self._active:
            return
        self._close_all()
        self.selected.emit(rect)

    def cancel(self) -> None:
        if not self._active:
            return
        self._close_all()
        self.cancelled.emit()

    def _close_all(self) -> None:
        self._active = False
        windows = self._windows
        self._windows = []
        for window in windows:
            window.hide()
            window.close()
