"""v2.0 界面：变化监听面板过滤后写入结果表。"""

from __future__ import annotations

import os
import tempfile
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("XDG_CONFIG_HOME", tempfile.mkdtemp(prefix="gme-v2-ui-"))

import pytest

try:
    from PySide6.QtWidgets import QApplication
except ImportError as exc:  # pragma: no cover
    pytest.skip(f"PySide6 不可用：{exc}", allow_module_level=True)

import game_modder.ui.main_window as main_window_module  # noqa: E402
from game_modder.backend.mock import MockMemoryBackend, MockProcess, MockWindow  # noqa: E402
from game_modder.core.change_monitor import ChangeMode, ChangeMonitor  # noqa: E402
from game_modder.core.scanner import ScanResult  # noqa: E402
from game_modder.core.user_config import AppConfig  # noqa: E402
from game_modder.core.value_types import ValueType  # noqa: E402
from game_modder.ui.main_window import MainWindow  # noqa: E402


@pytest.fixture(scope="module")
def app():
    instance = QApplication.instance()
    if instance is None:
        instance = QApplication([])
    yield instance


def make_backend() -> MockMemoryBackend:
    process = MockProcess(pid=4242, name="mockgame.exe", arch="x64")
    backend = MockMemoryBackend([process], [MockWindow(2001, 4242, "模拟游戏 - 金币", (0, 0, 1280, 720))])
    backend.attach(4242)
    backend.add_region(0x10000000, 0x10000)
    backend.plant_value(0x10001000, 1234, ValueType.INT32)
    backend.plant_value(0x10002000, 1234, ValueType.INT32)
    return backend


def test_monitor_filter_updates_panel_and_table(app, monkeypatch) -> None:
    monkeypatch.setattr(main_window_module, "load_config", lambda: AppConfig())
    backend = make_backend()
    window = MainWindow(backend)
    try:
        assert window.attach_pid(4242)
        results = [
            ScanResult(address=0x10001000, value=1234, value_type=ValueType.INT32),
            ScanResult(address=0x10002000, value=1234, value_type=ValueType.INT32),
        ]
        window.start_change_monitor(ChangeMonitor.from_results(backend, ValueType.INT32, results))
        assert window.monitor_increase_button.isEnabled()

        backend.simulated_write(0x10001000, ValueType.INT32.encode(1300))
        window.apply_monitor_filter(ChangeMode.INCREASED)

        assert window.result_table.rowCount() == 1
        assert "监听中" in window.monitor_count_label.text()
        assert window._current_results[0].address == 0x10001000

        window.stop_change_monitor()
        assert not window.monitor_increase_button.isEnabled()
    finally:
        window.close()
        app.processEvents()
        time.sleep(0.02)
