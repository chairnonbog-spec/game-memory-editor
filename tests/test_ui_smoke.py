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
    from PySide6.QtCore import Qt  # noqa: E402
    from PySide6.QtWidgets import QApplication  # noqa: E402
except ImportError as exc:  # 没有 PySide6 / 缺少图形库时跳过
    pytest.skip(f"PySide6 不可用：{exc}", allow_module_level=True)

from game_modder.backend.mock import MockMemoryBackend  # noqa: E402
from game_modder.core.value_types import ValueType  # noqa: E402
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


def test_main_window_scan_and_lock(app) -> None:
    backend = MockMemoryBackend()
    window = MainWindow(backend)
    window.show()
    try:
        wait_until(app, lambda: window.process_table.rowCount() > 0)

        target_row = None
        for row in range(window.process_table.rowCount()):
            if window.process_table.item(row, 0).data(Qt.UserRole) == 4242:
                target_row = row
                break
        assert target_row is not None
        window.process_table.selectRow(target_row)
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
