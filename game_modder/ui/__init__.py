"""界面层（PySide6）。

``MainWindow`` 采用延迟导入：这样 ``ui.process_model`` 这类纯逻辑模块
在没有安装 PySide6 的环境里也能被测试导入。
"""

from __future__ import annotations

__all__ = ["MainWindow"]


def __getattr__(name: str):
    if name == "MainWindow":
        from .main_window import MainWindow

        return MainWindow
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
