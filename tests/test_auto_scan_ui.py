"""v1.2.0 界面冒烟：自动定位结果确认入库、继续收窄、设置对话框。"""

from __future__ import annotations

import os
import tempfile
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("XDG_CONFIG_HOME", tempfile.mkdtemp(prefix="gme-test-config-"))

import pytest

try:
    from PySide6.QtWidgets import QApplication, QDialog  # noqa: E402
except ImportError as exc:  # pragma: no cover - 无 Qt 时整模块跳过
    pytest.skip(f"PySide6 不可用：{exc}", allow_module_level=True)

import game_modder.ui.main_window as main_window_module  # noqa: E402
from game_modder.backend.mock import MockMemoryBackend  # noqa: E402
from game_modder.core.auto_scan import AutoScanConfig, AutoScanEngine  # noqa: E402
from game_modder.core.user_config import AppConfig  # noqa: E402
from game_modder.core.value_types import ValueType  # noqa: E402
from game_modder.ui.main_window import MainWindow  # noqa: E402
from game_modder.ui.settings_dialog import SettingsDialog  # noqa: E402


@pytest.fixture(scope="module")
def app():
    instance = QApplication.instance()
    if instance is None:
        instance = QApplication([])
    yield instance


class StubCandidateDialog:
    instances: list["StubCandidateDialog"] = []

    def __init__(self, outcome, default_name, ocr_text="", parent=None) -> None:
        self.outcome = outcome
        self.default_name = default_name
        self.ocr_text = ocr_text
        self.wants_narrow = False
        StubCandidateDialog.instances.append(self)

    def exec(self) -> int:
        return QDialog.Accepted

    @property
    def entry_name(self) -> str:
        return self.default_name

    def selected_candidate(self):
        return self.outcome.candidates[0]


def make_backend() -> MockMemoryBackend:
    backend = MockMemoryBackend()
    backend.attach(4242)
    backend.add_region(0x10000000, 0x10000)
    backend.plant_value(0x10001000, 1234, ValueType.INT32)
    return backend


def wait_until(app: QApplication, predicate, timeout: float = 8.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        app.processEvents()
        if predicate():
            return
        time.sleep(0.02)
    raise AssertionError("等待超时")


def test_auto_outcome_confirms_into_book(app, monkeypatch) -> None:
    monkeypatch.setattr(main_window_module, "load_config", lambda: AppConfig())
    monkeypatch.setattr(main_window_module, "CandidateDialog", StubCandidateDialog)
    StubCandidateDialog.instances.clear()

    backend = make_backend()
    window = MainWindow(backend)
    try:
        assert window.attach_pid(4242)
        outcome = AutoScanEngine(backend, AutoScanConfig(sample_delay=0.0)).run(
            1234, ocr_text="金币: 1,234"
        )
        window._on_auto_scan_completed(outcome)
        wait_until(app, lambda: len(window.book) == 1)

        entry = window.book.entries[0]
        assert entry.name == "金币"
        assert entry.address == outcome.best.address
        assert entry.value_type is ValueType.INT32
        assert entry.last_value == 1234
        assert "原始值：1234" in entry.note
        assert "金币: 1,234" in entry.note
        assert window.book_table.rowCount() == 1
    finally:
        window.close()
        app.processEvents()


def test_continue_narrow_keeps_changed_candidate(app, monkeypatch) -> None:
    monkeypatch.setattr(main_window_module, "load_config", lambda: AppConfig())
    monkeypatch.setattr(main_window_module, "CandidateDialog", StubCandidateDialog)
    StubCandidateDialog.instances.clear()

    backend = make_backend()
    window = MainWindow(backend)
    try:
        assert window.attach_pid(4242)
        outcome = AutoScanEngine(backend, AutoScanConfig(sample_delay=0.0)).run(1234)
        window._auto_outcome = outcome
        # 模拟玩家在游戏里把金币改成 1300
        backend.simulated_write(outcome.best.address, ValueType.INT32.encode(1300))

        window.continue_auto_narrow()
        wait_until(app, lambda: len(window.book) == 1)

        entry = window.book.entries[0]
        assert entry.address == outcome.best.address
        assert entry.last_value == 1300
        assert window._auto_outcome is not None
        assert window._auto_outcome.total_found == 1
    finally:
        window.close()
        app.processEvents()


def test_no_candidate_reports_and_clears_state(app, monkeypatch) -> None:
    class InfoBox:
        messages: list[str] = []

        @staticmethod
        def information(parent, title, text, *args, **kwargs):
            InfoBox.messages.append(title)

        @staticmethod
        def warning(parent, title, text, *args, **kwargs):
            InfoBox.messages.append(title)

        @staticmethod
        def critical(parent, title, text, *args, **kwargs):
            InfoBox.messages.append(title)

    monkeypatch.setattr(main_window_module, "load_config", lambda: AppConfig())
    monkeypatch.setattr(main_window_module, "QMessageBox", InfoBox)

    backend = MockMemoryBackend()
    backend.attach(4242)
    backend.add_region(0x10000000, 0x1000)
    window = MainWindow(backend)
    try:
        assert window.attach_pid(4242)
        outcome = AutoScanEngine(backend, AutoScanConfig(sample_delay=0.0)).run(987654)
        window._on_auto_scan_completed(outcome)
        assert window._auto_outcome is None
        assert "没有候选" in InfoBox.messages
    finally:
        window.close()
        app.processEvents()


def test_settings_dialog_returns_config(app, tmp_path) -> None:
    dialog = SettingsDialog(AppConfig(), tmp_path / "config.json")
    try:
        assert dialog.types_list.count() == 5
        assert dialog.threshold_spin.value() == 200
        dialog.base_url_edit.setText("http://127.0.0.1:11434/v1")
        dialog.model_edit.setText("local-model")
        dialog.api_key_edit.setText("sk-local")
        dialog.llm_enabled.setChecked(True)
        dialog._on_accept()

        config = dialog.result_config
        assert config is not None
        assert config.llm.enabled is True
        assert config.llm.api_key == "sk-local"
        assert config.auto_stop_threshold == 200
        assert len(config.value_types()) == 5
    finally:
        dialog.close()
        app.processEvents()
