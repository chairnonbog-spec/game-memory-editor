"""崩溃诊断：日志文件、异常钩子、正常退出重命名。"""

from __future__ import annotations

import sys

from game_modder.diagnostics import Diagnostics, default_log_dir, install


def make_diagnostics(tmp_path) -> Diagnostics:
    return Diagnostics(tmp_path, enable_qt_handler=False, show_dialog=False).start()


def test_startup_log_contains_environment(tmp_path) -> None:
    diag = make_diagnostics(tmp_path)
    try:
        diag.log("hello-diagnostics")
        path = diag.log_path
        assert path.exists()
        assert path.name.startswith("crash_")
        text = path.read_text(encoding="utf-8")
        assert "hello-diagnostics" in text
        assert "Python：" in text
        assert "PySide6：" in text
        assert "winsdk：" in text
        assert "Tesseract 程序：" in text
        assert "日志文件：" in text
    finally:
        diag.close(clean=True)


def test_exception_hook_writes_traceback(tmp_path) -> None:
    diag = make_diagnostics(tmp_path)
    try:
        try:
            raise RuntimeError("boom-for-test")
        except RuntimeError:
            diag.handle_exception(*sys.exc_info())
        assert diag.had_crash
        text = diag.log_path.read_text(encoding="utf-8")
        assert "未捕获异常" in text
        assert "RuntimeError: boom-for-test" in text
        assert "Traceback" in text
        path = diag.log_path
        diag.close(clean=True)  # 崩溃过：不能被重命名/删除
        assert path.exists()
        assert path.name.startswith("crash_")
    finally:
        diag.close(clean=False)


def test_clean_exit_renames_log(tmp_path) -> None:
    diag = make_diagnostics(tmp_path)
    path = diag.log_path
    diag.close(clean=True)
    assert not path.exists()
    sessions = list(tmp_path.glob("session_*.log"))
    assert len(sessions) == 1
    assert "正常退出" in sessions[0].read_text(encoding="utf-8")


def test_install_returns_started_diagnostics(tmp_path) -> None:
    diag = install(tmp_path, show_dialog=False, enable_qt_handler=False)
    try:
        assert diag.log_path.exists()
        assert getattr(sys.excepthook, "__self__", None) is diag
    finally:
        diag.close(clean=False)
    assert getattr(sys.excepthook, "__self__", None) is not diag


def test_default_log_dir_respects_env(monkeypatch, tmp_path) -> None:
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path))
    path = default_log_dir()
    if sys.platform.startswith("win"):
        assert "GameMemoryEditor" in str(path)
    else:
        assert path == tmp_path / "GameMemoryEditor" / "logs"
