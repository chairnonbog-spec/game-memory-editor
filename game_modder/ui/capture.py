"""屏幕截图与图像格式转换（Qt / Pillow 互转）。"""

from __future__ import annotations

from PySide6.QtCore import QRect, Qt
from PySide6.QtGui import QGuiApplication, QImage, QPainter, QPixmap

try:
    from PIL import Image
except ImportError:  # pragma: no cover
    Image = None  # type: ignore[assignment]


def capture_rect(rect: QRect) -> QImage:
    """截取屏幕上的指定区域（全局逻辑坐标），支持多显示器拼接。"""
    if rect.width() <= 0 or rect.height() <= 0:
        return QImage()
    screens = QGuiApplication.screens()
    if not screens:
        return QImage()

    center = rect.center()
    anchor = QGuiApplication.screenAt(center) or screens[0]
    dpr = anchor.devicePixelRatio() or 1.0
    target = QImage(
        max(1, int(round(rect.width() * dpr))),
        max(1, int(round(rect.height() * dpr))),
        QImage.Format_ARGB32,
    )
    target.fill(Qt.black)

    painter = QPainter(target)
    try:
        for screen in screens:
            geometry = screen.geometry()
            inter = geometry.intersected(rect)
            if inter.isEmpty():
                continue
            shot = screen.grabWindow(0)
            if shot.isNull():
                continue
            screen_dpr = screen.devicePixelRatio() or 1.0
            source = QRect(
                int(round((inter.x() - geometry.x()) * screen_dpr)),
                int(round((inter.y() - geometry.y()) * screen_dpr)),
                max(1, int(round(inter.width() * screen_dpr))),
                max(1, int(round(inter.height() * screen_dpr))),
            )
            crop = shot.copy(source)
            # QPainter.drawImage 只接受 QImage，QPixmap 必须先转换
            crop_image = crop.toImage() if not crop.isNull() else QImage()
            if crop_image.isNull():
                continue
            dest = QRect(
                int(round((inter.x() - rect.x()) * dpr)),
                int(round((inter.y() - rect.y()) * dpr)),
                max(1, int(round(inter.width() * dpr))),
                max(1, int(round(inter.height() * dpr))),
            )
            painter.drawImage(dest, crop_image)
    finally:
        painter.end()
    return target


def qimage_to_pil(image: QImage):
    """QImage -> PIL.Image（OCR 引擎使用）。"""
    if Image is None:
        raise RuntimeError("缺少 Pillow，无法进行 OCR")
    converted = image.convertToFormat(QImage.Format_RGBA8888)
    width = converted.width()
    height = converted.height()
    stride = converted.bytesPerLine()
    buffer = bytes(converted.constBits())
    pil = Image.frombuffer("RGBA", (width, height), buffer, "raw", "RGBA", stride, 1)
    return pil.convert("RGB")


def pil_to_qimage(pil_image):
    """PIL.Image -> QImage（预览用）。"""
    if pil_image.mode != "RGBA":
        pil_image = pil_image.convert("RGBA")
    data = pil_image.tobytes("raw", "RGBA")
    image = QImage(data, pil_image.width, pil_image.height, QImage.Format_RGBA8888)
    return image.copy()


def pil_to_pixmap(pil_image) -> QPixmap:
    return QPixmap.fromImage(pil_to_qimage(pil_image))
