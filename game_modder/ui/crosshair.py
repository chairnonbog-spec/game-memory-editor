"""准星拖拽拾取：按住准星按钮拖到游戏窗口上松手，直接解析目标窗口所属进程。

和框选覆盖层（selector.py）一样，每个显示器一个半透明全屏窗口；区别是这里
只需要一次鼠标释放的屏幕坐标，不截图、不保存图像。解析窗口 / PID 的动作由
后端 ``window_at()`` 完成（Windows 下是 WindowFromPoint + GetWindowThreadProcessId）。
"""

from __future__ import annotations

from typing import Optional

from PySide6.QtCore import QObject, QPoint, QRect, Qt, Signal
from PySide6.QtGui import QColor, QCursor, QFont, QGuiApplication, QIcon, QPainter, QPen, QPixmap
from PySide6.QtWidgets import QPushButton, QWidget


def make_crosshair_icon(size: int = 20) -> QIcon:
    """用 QPainter 画一个准星图标（不依赖外部资源文件）。"""
    pixmap = QPixmap(size, size)
    pixmap.fill(Qt.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.Antialiasing)
    pen = QPen(QColor(120, 200, 255), 1.6)
    painter.setPen(pen)
    center = size / 2
    painter.drawEllipse(QRect(3, 3, size - 6, size - 6))
    painter.drawLine(QPoint(int(center), 1), QPoint(int(center), int(center) - 3))
    painter.drawLine(QPoint(int(center), int(center) + 3), QPoint(int(center), size - 1))
    painter.drawLine(QPoint(1, int(center)), QPoint(int(center) - 3, int(center)))
    painter.drawLine(QPoint(int(center) + 3, int(center)), QPoint(size - 1, int(center)))
    painter.setBrush(QColor(255, 90, 90))
    painter.setPen(Qt.NoPen)
    painter.drawEllipse(QRect(int(center) - 1, int(center) - 1, 2, 2))
    painter.end()
    return QIcon(pixmap)


class CrosshairButton(QPushButton):
    """按下即开始拾取：主窗口会先隐藏，再把全屏准星层交给用户。"""

    dragStarted = Signal()

    def __init__(self, text: str = "准星拖拽", parent: Optional[QWidget] = None) -> None:
        super().__init__(text, parent)
        self.setIcon(make_crosshair_icon())
        self.setCursor(Qt.OpenHandCursor)
        self.setToolTip("按住这个按钮拖到游戏窗口上松手，即可直接附加该窗口所属进程（Esc 取消）")

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.LeftButton:
            event.accept()
            self.dragStarted.emit()
            return
        super().mousePressEvent(event)


class _PickerOverlay(QWidget):
    def __init__(self, picker: "CrosshairPicker", screen) -> None:
        super().__init__()
        self._picker = picker
        self._screen = screen
        self._pos: Optional[QPoint] = None
        self.setWindowFlags(
            Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool | Qt.NoDropShadowWindowHint
        )
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WA_DeleteOnClose, True)
        self.setCursor(Qt.CrossCursor)
        self.setMouseTracking(True)
        self.setGeometry(screen.geometry())
        self._pos = self.mapFromGlobal(QCursor.pos())

    # ------------------------------------------------------------ 事件
    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.RightButton:
            self._picker.cancel()

    def mouseMoveEvent(self, event) -> None:
        self._pos = event.position().toPoint()
        self.update()

    def mouseReleaseEvent(self, event) -> None:
        if event.button() != Qt.LeftButton:
            return
        global_point = self._to_native(event.globalPosition().toPoint())
        self._picker.finish(global_point.x(), global_point.y())

    def _to_native(self, logical: QPoint) -> QPoint:
        """Qt 的全局坐标是逻辑像素，WindowFromPoint 要的是物理像素，按屏幕 DPI 换算。"""
        screen = self.screen() or QGuiApplication.screenAt(logical)
        ratio = float(screen.devicePixelRatio()) if screen is not None else 1.0
        if ratio <= 0 or ratio == 1.0:
            return logical
        return QPoint(round(logical.x() * ratio), round(logical.y() * ratio))

    def keyPressEvent(self, event) -> None:
        if event.key() == Qt.Key_Escape:
            self._picker.cancel()

    # ------------------------------------------------------------ 绘制
    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.fillRect(self.rect(), QColor(10, 16, 30, 60))

        pos = self._pos or self.rect().center()
        # 准星
        painter.setPen(QPen(QColor(90, 180, 255), 1.4, Qt.SolidLine))
        painter.drawLine(QPoint(0, pos.y()), QPoint(self.width(), pos.y()))
        painter.drawLine(QPoint(pos.x(), 0), QPoint(pos.x(), self.height()))
        painter.setPen(QPen(QColor(255, 120, 120), 1.6))
        painter.drawEllipse(pos, 14, 14)

        hint = "移动到游戏窗口上松开左键即附加  |  Esc / 右键取消"
        painter.setFont(QFont("Microsoft YaHei", 12))
        metrics = painter.fontMetrics()
        text_width = metrics.horizontalAdvance(hint) + 24
        hint_rect = QRect((self.width() - text_width) // 2, 16, text_width, 30)
        painter.fillRect(hint_rect, QColor(16, 24, 40, 220))
        painter.setPen(QColor(240, 245, 255))
        painter.drawText(hint_rect, Qt.AlignCenter, hint)
        painter.end()


class CrosshairPicker(QObject):
    """准星拾取控制器：``picked`` 带回松手时的全局屏幕坐标（物理像素，已按 DPI 换算）。"""

    picked = Signal(int, int)
    cancelled = Signal()

    def __init__(self, parent: Optional[QObject] = None) -> None:
        super().__init__(parent)
        self._windows: list[_PickerOverlay] = []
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
        cursor_screen = QGuiApplication.screenAt(QCursor.pos()) or QGuiApplication.primaryScreen()
        focused = None
        for screen in screens:
            overlay = _PickerOverlay(self, screen)
            overlay.show()
            overlay.raise_()
            self._windows.append(overlay)
            if screen is cursor_screen:
                focused = overlay
        if focused is not None:
            focused.activateWindow()
            focused.setFocus(Qt.OtherFocusReason)
            focused.grabMouse()
            focused.grabKeyboard()

    def finish(self, x: int, y: int) -> None:
        if not self._active:
            return
        self._close_all()
        self.picked.emit(int(x), int(y))

    def cancel(self) -> None:
        if not self._active:
            return
        self._close_all()
        self.cancelled.emit()

    def _close_all(self) -> None:
        self._active = False
        windows = self._windows
        self._windows = []
        for overlay in windows:
            try:
                overlay.releaseMouse()
                overlay.releaseKeyboard()
            except Exception:
                pass
            overlay.hide()
            overlay.close()
