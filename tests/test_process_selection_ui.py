"""v1.1.0 界面冒烟：分组树、显示全部开关、准星解析与预检失败提示。"""

from __future__ import annotations

import os
import tempfile
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("XDG_CONFIG_HOME", tempfile.mkdtemp(prefix="gme-test-config-"))

import pytest

try:
    from PySide6.QtCore import Qt  # noqa: E402
    from PySide6.QtWidgets import QApplication  # noqa: E402
except ImportError as exc:  # pragma: no cover - 无 Qt 时整模块跳过
    pytest.skip(f"PySide6 不可用：{exc}", allow_module_level=True)

import game_modder.ui.main_window as main_window_module  # noqa: E402
from game_modder.backend.mock import MockMemoryBackend  # noqa: E402
from game_modder.ui.crosshair import CrosshairPicker  # noqa: E402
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


def find_item(tree, pid: int):
    for index in range(tree.topLevelItemCount()):
        group = tree.topLevelItem(index)
        for child_index in range(group.childCount()):
            child = group.child(child_index)
            if child.data(0, Qt.UserRole) == pid:
                return child
    return None


class StubBox:
    def __init__(self) -> None:
        self.messages: list[tuple[str, str]] = []

    def critical(self, parent, title, text, *args, **kwargs):
        self.messages.append((title, text))
        return None

    def information(self, parent, title, text, *args, **kwargs):
        self.messages.append((title, text))
        return None


def test_tree_groups_and_show_all_toggle(app) -> None:
    backend = MockMemoryBackend()
    window = MainWindow(backend)
    window.show()
    try:
        wait_until(app, lambda: find_item(window.process_tree, 4242) is not None)
        assert window.process_tree.topLevelItemCount() == 2
        assert window.show_all_check.isChecked() is False

        window.show_all_check.setChecked(True)
        wait_until(app, lambda: find_item(window.process_tree, 4244) is not None)
        group = window.process_tree.topLevelItem(0)
        assert group.childCount() == 3
    finally:
        window.close()
        app.processEvents()


def test_crosshair_picker_emits_release_point(app) -> None:
    picker = CrosshairPicker()
    picked: list[tuple[int, int]] = []
    cancelled: list[bool] = []
    picker.picked.connect(lambda x, y: picked.append((x, y)))
    picker.cancelled.connect(lambda: cancelled.append(True))

    picker.start()
    assert picker.active
    picker.finish(640, 360)
    assert picked == [(640, 360)]
    assert picker.active is False

    picker.start()
    picker.cancel()
    assert cancelled == [True]
    assert picker.active is False


def test_crosshair_resolves_window_and_attaches(app) -> None:
    backend = MockMemoryBackend()
    window = MainWindow(backend)
    window.show()
    try:
        wait_until(app, lambda: find_item(window.process_tree, 4242) is not None)
        pid = window._resolve_crosshair_target(950, 10)
        assert pid == 4243
        assert backend.attached_pid == 4243
    finally:
        window.close()
        app.processEvents()


def test_crosshair_denied_shows_reason_without_attach(app, monkeypatch) -> None:
    stub = StubBox()
    monkeypatch.setattr(main_window_module, "QMessageBox", stub)

    backend = MockMemoryBackend()
    backend.denied_pids.add(4243)
    window = MainWindow(backend)
    window.show()
    try:
        pid = window._resolve_crosshair_target(950, 10)
        assert pid == 4243
        assert backend.is_attached is False
        assert stub.messages and "权限不足" in stub.messages[0][0]
    finally:
        window.close()
        app.processEvents()


def test_crosshair_miss_reports_and_does_not_attach(app, monkeypatch) -> None:
    stub = StubBox()
    monkeypatch.setattr(main_window_module, "QMessageBox", stub)

    backend = MockMemoryBackend()
    window = MainWindow(backend)
    window.show()
    try:
        assert window._resolve_crosshair_target(5000, 5000) is None
        assert backend.is_attached is False
        assert stub.messages and "未命中" in stub.messages[0][0]
    finally:
        window.close()
        app.processEvents()
