"""游戏数据修改器（单机版）入口。

用法::

    python main.py                # Windows 自动使用真实内存后端
    python main.py --mock         # 强制模拟后端（可在任意系统体验界面）

崩溃日志（含启动环境信息）默认写到：
    %LOCALAPPDATA%\\GameMemoryEditor\\logs\\crash_*.log
"""

from __future__ import annotations

import os
import sys

from game_modder import APP_NAME, __version__
from game_modder.diagnostics import install as install_diagnostics

STYLESHEET = """
QWidget {
    background: #161b24;
    color: #d8e2f2;
    font-size: 13px;
}
QMainWindow, QDialog { background: #121722; }
QGroupBox {
    border: 1px solid #2b374b;
    border-radius: 6px;
    margin-top: 12px;
    padding-top: 10px;
    font-weight: 600;
}
QGroupBox::title {
    subcontrol-origin: margin;
    left: 10px;
    padding: 0 4px;
    color: #7fb7ff;
}
QLineEdit, QComboBox, QPlainTextEdit, QTableWidget {
    background: #1b2230;
    border: 1px solid #2b374b;
    border-radius: 4px;
    selection-background-color: #2f6fbf;
}
QLineEdit, QComboBox { padding: 4px 6px; }
QLineEdit:focus, QComboBox:focus { border: 1px solid #4c8dff; }
QTableWidget {
    gridline-color: #232e40;
    alternate-background-color: #1a2130;
}
QHeaderView::section {
    background: #202a3a;
    color: #a9bcd8;
    border: none;
    border-right: 1px solid #2b374b;
    padding: 4px 6px;
}
QTableWidget::item:selected { background: #27466f; }
QPushButton {
    background: #24314a;
    border: 1px solid #33445f;
    border-radius: 4px;
    padding: 5px 12px;
}
QPushButton:hover { background: #2c3d5c; }
QPushButton:pressed { background: #1e2a40; }
QPushButton:disabled { color: #61708a; background: #1b2230; }
QPushButton:default { background: #2f6fbf; border-color: #3f7fd0; }
QPushButton:default:hover { background: #3a7ed2; }
QProgressBar {
    background: #1b2230;
    border: 1px solid #2b374b;
    border-radius: 4px;
    text-align: center;
    height: 18px;
}
QProgressBar::chunk { background: #3f7fd0; border-radius: 3px; }
QMenuBar { background: #121722; }
QMenuBar::item:selected { background: #24314a; }
QMenu { background: #1b2230; border: 1px solid #2b374b; }
QMenu::item:selected { background: #27466f; }
QStatusBar { background: #121722; color: #8fa3c8; }
QScrollBar:vertical { background: #161b24; width: 10px; }
QScrollBar::handle:vertical { background: #33445f; border-radius: 5px; min-height: 20px; }
QScrollBar::add-line, QScrollBar::sub-line { height: 0; }
"""


def _load_translations(app) -> None:
    """让 Qt 自带按钮（确定 / 取消 / 是 / 否）显示中文。"""
    try:
        from PySide6.QtCore import QLibraryInfo, QLocale, QTranslator

        QLocale.setDefault(QLocale(QLocale.Chinese, QLocale.China))
        translator = QTranslator(app)
        base = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
        for path in (
            QLibraryInfo.path(QLibraryInfo.TranslationsPath),
            os.path.join(base, "PySide6", "Qt", "translations"),
        ):
            if translator.load("qt_zh_CN", path):
                app.installTranslator(translator)
                break
    except Exception:
        pass


def main() -> int:
    # 诊断器先于一切重依赖安装：即便后面导入失败也能留下日志
    diagnostics = install_diagnostics(show_dialog=True)
    diagnostics.log(f"{APP_NAME} v{__version__} 启动")
    clean = True
    try:
        from PySide6.QtGui import QFont
        from PySide6.QtWidgets import QApplication

        from game_modder.backend import create_backend
        from game_modder.ui.main_window import MainWindow

        force_mock = "--mock" in sys.argv
        args = [arg for arg in sys.argv if arg != "--mock"]

        app = QApplication(args)
        app.setApplicationName("GameMemoryEditor")
        app.setOrganizationName("TeamTools")
        app.setApplicationDisplayName(APP_NAME)

        # 关键修复：框选时主窗口会隐藏，覆盖层关闭后若 Qt 认为「最后一个窗口已关闭」
        # 就会直接退出（表现为截图后闪退）。这里改为手动控制退出。
        app.setQuitOnLastWindowClosed(False)

        _load_translations(app)

        font = QFont("Microsoft YaHei UI")
        if not font.exactMatch():
            font = QFont("Microsoft YaHei")
        font.setPointSize(9)
        app.setFont(font)
        app.setStyleSheet(STYLESHEET)

        backend = create_backend("mock" if force_mock else os.environ.get("GAME_MODDER_BACKEND"))
        diagnostics.log(f"内存后端：{backend.label}（{backend.key}）")

        window = MainWindow(backend, diagnostics=diagnostics)
        window.show()
        code = app.exec()
        diagnostics.log(f"事件循环结束，返回码 {code}")
        return code
    except SystemExit:
        raise
    except BaseException:
        clean = False
        diagnostics.handle_exception(*sys.exc_info())
        return 1
    finally:
        diagnostics.close(clean=clean)


if __name__ == "__main__":
    raise SystemExit(main())
