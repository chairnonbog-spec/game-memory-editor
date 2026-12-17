"""界面冒烟测试（离屏渲染）：附加模拟进程 -> 注入演示数值 -> 扫描 -> 锁定写回。"""

from __future__ import annotations

import os
import struct
import tempfile
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
# 隔离 QSettings，避免测试写入真实用户配置
os.environ.setdefault("XDG_CONFIG_HOME", tempfile.mkdtemp(prefix="gme-test-config-"))

import pytest

try:
    from PySide6.QtCore import QRect, QThread, Qt  # noqa: E402
    from PySide6.QtGui import QImage  # noqa: E402
    from PySide6.QtWidgets import QApplication, QDialog  # noqa: E402
except ImportError as exc:  # 没有 PySide6 / 缺少图形库时跳过
    pytest.skip(f"PySide6 不可用：{exc}", allow_module_level=True)

import game_modder.ui.main_window as main_window_module  # noqa: E402
from game_modder.backend.mock import MockMemoryBackend  # noqa: E402
from game_modder.core.value_types import ValueType  # noqa: E402
from game_modder.ui.capture import capture_rect  # noqa: E402
from game_modder.ui.main_window import MainWindow  # noqa: E402


@pytest.fixture(scope="module")
def app():
    instance = QApplication.instance()
    if instance is None:
        instance = QApplication([])
    yield instance


def wait_until(app: QApplication, predicate, timeout: float = 8.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        app.processEvents()
        if predicate():
            return
        time.sleep(0.02)
    raise AssertionError("等待超时")


def find_process_item(tree, pid: int):
    """在「按 exe 分组」的进程树里找到指定 PID 的叶子节点。"""
    for index in range(tree.topLevelItemCount()):
        group = tree.topLevelItem(index)
        for child_index in range(group.childCount()):
            child = group.child(child_index)
            if child.data(0, Qt.UserRole) == pid:
                return child
    return None


def test_main_window_scan_and_lock(app) -> None:
    backend = MockMemoryBackend()
    window = MainWindow(backend)
    window.show()
    try:
        wait_until(app, lambda: find_process_item(window.process_tree, 4242) is not None)

        target = find_process_item(window.process_tree, 4242)
        assert target is not None
        window.process_tree.setCurrentItem(target)
        window.attach_selected()
        assert backend.is_attached

        window.inject_demo_values()
        window.first_value_edit.setText("1,234")
        window.start_first_scan()
        wait_until(app, lambda: not window._scanning)

        assert window.scanner is not None
        assert window.scanner.result_count == 2
        assert window.result_table.rowCount() == 2

        entry = window.book.add_from_scan("金币", 0x10001000, ValueType.INT32, 1234)
        entry.locked = True
        entry.lock_value = 777
        window._reload_book_table()
        window._on_lock_tick()
        assert backend.read(0x10001000, 4) == struct.pack("<i", 777)
        assert entry.last_value == 777
    finally:
        window.close()
        app.processEvents()


def test_capture_rect_is_safe(app) -> None:
    """回归：QPixmap 必须先转 QImage，否则 QPainter.drawImage 会抛 TypeError。"""
    image = capture_rect(QRect(0, 0, 80, 40))
    assert isinstance(image, QImage)
    if image.isNull():
        pytest.skip("当前离屏平台无法抓屏，跳过像素尺寸断言")
    assert (image.width(), image.height()) == (80, 40)


def test_ocr_chain_uses_worker_then_main_thread_dialog(app, monkeypatch, tmp_path) -> None:
    """模拟「截图 → OCR → 确认框」：确认框必须在主线程创建，且拿到的是 PIL.Image。"""
    Image = pytest.importorskip("PIL.Image")
    ImageDraw = pytest.importorskip("PIL.ImageDraw")
    ImageFont = pytest.importorskip("PIL.ImageFont")

    font = ImageFont.load_default(size=48)
    pil_image = Image.new("RGB", (300, 96), (24, 28, 38))
    ImageDraw.Draw(pil_image).text((12, 18), "12,345", fill=(240, 244, 252), font=font)

    calls: list[dict] = []

    class StubDialog:
        def __init__(self, readout, image, value_type, parent=None) -> None:
            calls.append(
                {
                    "readout": readout,
                    "image": image,
                    "thread": QThread.currentThread(),
                    "app_thread": QApplication.instance().thread(),
                    "is_pil": isinstance(image, Image.Image),
                }
            )
            self.value_text = value_type.format_value(readout.value) if readout.value is not None else ""
            self.wants_scan = False

        def exec(self) -> int:  # 模拟用户点「仅填入」
            return QDialog.Accepted

    monkeypatch.setattr(main_window_module, "ConfirmOcrDialog", StubDialog)

    window = MainWindow(MockMemoryBackend())
    try:
        index = window.ocr_combo.findData("glyph")
        assert index >= 0
        window.ocr_combo.setCurrentIndex(index)
        window.show()
        window._start_ocr(pil_image.convert("RGB"))
        wait_until(app, lambda: window._ocr_worker is None)

        assert calls, "确认框没有在主线程被调用"
        assert calls[0]["is_pil"], "工作线程/对话框不应再接触 QImage"
        assert calls[0]["thread"] == calls[0]["app_thread"], "确认框必须在主线程创建"
        assert calls[0]["readout"].value == 12345
        assert window.first_value_edit.text() == "12345"
    finally:
        window.close()
        app.processEvents()
