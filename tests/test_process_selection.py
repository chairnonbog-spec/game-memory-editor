"""v1.1.0 进程识别（纯逻辑）：窗口过滤、同名分组、准星解析、可访问性预检分类。

不含 Qt，缺少 PySide6 时也能完整运行。
"""

from __future__ import annotations

from game_modder.backend import AccessFailure
from game_modder.backend.base import ProcessInfo
from game_modder.backend.mock import MockMemoryBackend, MockWindow
from game_modder.backend.win32 import classify_access_error as win32_classify
from game_modder.ui.process_model import NO_WINDOW_TITLE, build_process_groups


def make_backend() -> MockMemoryBackend:
    return MockMemoryBackend()


# --------------------------------------------------------------------- 窗口 / 分组
def test_list_windows_skips_hidden() -> None:
    backend = make_backend()
    windows = backend.list_windows()
    assert [item.hwnd for item in windows] == [1001, 1002, 1003]
    assert windows[1].title == "Mock Game - 小号"
    assert windows[1].pid == 4243
    assert windows[2].arch == "x86"


def test_grouping_same_exe_keeps_window_rows_separate() -> None:
    backend = make_backend()
    groups = build_process_groups(backend.list_windows(), [], include_all=False)
    assert [group.name for group in groups] == ["mockgame.exe", "mockgame32.exe"]

    game_group, game32_group = groups
    assert [row.pid for row in game_group.rows] == [4242, 4243]
    assert [row.title for row in game_group.rows] == ["Mock Game - 主窗口", "Mock Game - 小号"]
    assert game_group.label == "mockgame.exe（2）"
    assert len(game32_group.rows) == 1


def test_show_all_adds_windowless_process() -> None:
    backend = make_backend()
    windows = backend.list_windows()
    processes = backend.list_processes("")
    shown = build_process_groups(windows, processes, include_all=False)
    assert all(row.has_window for group in shown for row in group.rows)

    groups = build_process_groups(windows, processes, include_all=True)
    game_group = next(group for group in groups if group.name == "mockgame.exe")
    assert [row.pid for row in game_group.rows] == [4242, 4243, 4244]
    windowless = game_group.rows[-1]
    assert windowless.title == NO_WINDOW_TITLE
    assert windowless.has_window is False


def test_keyword_filter_matches_title_name_and_path() -> None:
    backend = make_backend()
    windows = backend.list_windows()
    processes = backend.list_processes("")

    by_title = build_process_groups(windows, processes, include_all=True, keyword="小号")
    assert len(by_title) == 1
    assert [row.pid for row in by_title[0].rows] == [4243]

    by_name = build_process_groups(windows, processes, include_all=True, keyword="MOCKGAME32")
    assert len(by_name) == 1
    assert by_name[0].rows[0].pid == 5150

    by_path = build_process_groups(windows, processes, include_all=True, keyword=r"games\mockgame32")
    assert len(by_path) == 1
    assert by_path[0].rows[0].pid == 5150

    assert build_process_groups(windows, processes, include_all=True, keyword="不存在的游戏") == []


def test_group_without_exe_path_falls_back_to_name() -> None:
    groups = build_process_groups([], [ProcessInfo(pid=7, name="nogui.exe", arch="x64")], include_all=True)
    assert len(groups) == 1
    assert groups[0].name == "nogui.exe"
    assert groups[0].rows[0].title == NO_WINDOW_TITLE


# --------------------------------------------------------------------- 准星解析
def test_window_at_resolves_each_visible_window() -> None:
    backend = make_backend()
    assert backend.window_at(100, 100).pid == 4242
    assert backend.window_at(950, 10).pid == 4243
    assert backend.window_at(1750, 100).pid == 5150
    # 隐藏窗口不参与命中
    assert backend.window_at(10, 800) is None
    assert backend.window_at(5000, 5000) is None


def test_window_at_defaults_to_cursor_position() -> None:
    backend = make_backend()
    backend.cursor_pos = (950, 10)
    window = backend.window_at()
    assert window is not None
    assert window.pid == 4243
    backend.cursor_pos = (4000, 4000)
    assert backend.window_at() is None


def test_window_at_prefers_topmost_window() -> None:
    backend = make_backend()
    backend.add_window(MockWindow(hwnd=1005, pid=4242, title="浮层", rect=(0, 0, 800, 600)))
    assert backend.window_at(100, 100).hwnd == 1005


# --------------------------------------------------------------------- 预检分类
def test_mock_preflight_classifications() -> None:
    backend = make_backend()
    assert backend.preflight(4242).ok

    backend.denied_pids.add(4243)
    denied = backend.preflight(4243)
    assert denied.failure is AccessFailure.PERMISSION
    assert "管理员" in denied.message

    backend.protected_pids.add(4242)
    protected = backend.preflight(4242)
    assert protected.failure is AccessFailure.PROTECTED
    assert "受保护" in protected.message

    missing = backend.preflight(9999)
    assert missing.failure is AccessFailure.NOT_FOUND

    backend32 = make_backend()
    backend32.host_bits = 32
    assert backend32.preflight(5150).ok  # x86 目标在 32 位宿主下仍可读
    mismatch = backend32.preflight(4242)
    assert mismatch.failure is AccessFailure.ARCH
    assert "位数不匹配" in mismatch.failure_label


def test_classify_access_error_messages() -> None:
    permission = win32_classify(5, "x64", "game.exe")
    assert permission.failure is AccessFailure.PERMISSION
    assert permission.failure_label == "权限不足"

    protected = win32_classify(5, "x64", "lsass.exe")
    assert protected.failure is AccessFailure.PROTECTED

    missing = win32_classify(87, "x64", "game.exe")
    assert missing.failure is AccessFailure.NOT_FOUND

    arch = win32_classify(0, "x64", "game.exe", host_bits=32)
    assert arch.failure is AccessFailure.ARCH
    assert "32 位" in arch.message

    unknown = win32_classify(1234, "x64", "game.exe")
    assert unknown.failure is AccessFailure.UNKNOWN
    assert unknown.failure_label == "未知错误"
