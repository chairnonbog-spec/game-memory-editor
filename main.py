"""游戏数据修改器（单机版）入口。

用法::

    python main.py                # Windows 自动使用真实内存后端
    python main.py --mock         # 强制模拟后端（可在任意系统体验界面）
"""

from __future__ import annotations

import os
import sys

from PySide6.QtCore import QLibraryInfo, QLocale, QTranslator
from PySide6.QtGui import QFont
from PySide6.QtWidgets import QApplication

from game_modder import APP_NAME
from game_modder.backend import create_backend
from game_modder.ui.main_window import MainWindow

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


def main() -> int:
    args = [arg for arg in sys.argv if arg not in ("--mock",)]
    force_mock = "--mock" in sys.argv

    app = QApplication(args)
    app.setApplicationName("GameMemoryEditor")
    app.setOrganizationName("TeamTools")
    app.setApplicationDisplayName(APP_NAME)

    # Qt 自带对话框按钮（确定 / 取消 / 是 / 否）尽量中文化
    QLocale.setDefault(QLocale(QLocale.Chinese, QLocale.China))
    translator = QTranslator(app)
    for path in (
        QLibraryInfo.path(QLibraryInfo.TranslationsPath),
        os.path.join(os.path.dirname(os.path.abspath(__file__)), "PySide6", "Qt", "translations"),
    ):
        if translator.load("qt_zh_CN", path):
            app.installTranslator(translator)
            break

    font = QFont("Microsoft YaHei UI")
    if not font.exactMatch():
        font = QFont("Microsoft YaHei")
    font.setPointSize(9)
    app.setFont(font)
    app.setStyleSheet(STYLESHEET)

    backend = create_backend("mock" if force_mock else os.environ.get("GAME_MODDER_BACKEND"))
    window = MainWindow(backend)
    window.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
