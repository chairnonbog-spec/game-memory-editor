# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller 打包配置：单文件、无控制台窗口的 Windows exe。

用法（在项目根目录）：
    pyinstaller --noconfirm --clean game-memory-editor.spec

调试构建（保留控制台，能看到 traceback）：
    set GME_DEBUG_CONSOLE=1
    pyinstaller --noconfirm --clean game-memory-editor.spec

说明：
- 图标留空（icon=None），需要时改成 .ico 路径即可；
- winsdk 是可选依赖，只有打包机装了才收集；
- 附带 Qt 中文翻译，保证「确定 / 取消」等按钮是中文。
"""

import os
import sys

from PyInstaller.utils.hooks import collect_data_files, collect_submodules

ROOT = SPECPATH if "SPECPATH" in globals() else os.getcwd()

DEBUG_CONSOLE = os.environ.get("GME_DEBUG_CONSOLE", "").strip().lower() in ("1", "true", "yes", "on")

hiddenimports = [
    "PySide6.QtCore",
    "PySide6.QtGui",
    "PySide6.QtWidgets",
]

datas = []
binaries = []

# Qt 中文翻译（缺失时忽略，不影响构建）
try:
    datas += collect_data_files("PySide6", includes=["Qt/translations/qt_zh_CN.qm"])
except Exception:
    pass

# winsdk 仅在 Windows 且已安装时收集（Windows 原生 OCR 用）
if sys.platform == "win32":
    try:
        import winsdk  # noqa: F401

        hiddenimports += collect_submodules("winsdk")
    except ImportError:
        pass

a = Analysis(
    [os.path.join(ROOT, "main.py")],
    pathex=[ROOT],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=["tkinter", "pytest", "PIL.ImageTk"],
    noarchive=False,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name="GameMemoryEditor",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=DEBUG_CONSOLE,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=None,
)
