"""启动诊断与崩溃日志。

解决的问题：windowed exe 崩溃时没有控制台，用户只看到闪退。
这里把未捕获异常、线程异常、Qt 消息和致命信号统一写进

    %LOCALAPPDATA%\\GameMemoryEditor\\logs\\crash_YYYYmmdd_HHMMSS.log

并尽量弹窗告知日志路径。正常退出时日志重命名为 ``session_*.log``，
崩溃时保留 ``crash_*.log`` 方便用户回传。
"""

from __future__ import annotations

import faulthandler
import importlib.metadata
import importlib.util
import os
import platform
import shutil
import sys
import threading
import traceback
from datetime import datetime
from pathlib import Path
from typing import Optional

APP_DIR_NAME = "GameMemoryEditor"
MAX_LOG_FILES = 30


def default_log_dir() -> Path:
    """Windows 用 %LOCALAPPDATA%，其他系统给一个合理回退（便于测试）。"""
    if os.name == "nt":
        base = os.environ.get("LOCALAPPDATA") or os.environ.get("APPDATA") or str(Path.home())
    else:
        base = os.environ.get("XDG_STATE_HOME") or str(Path.home() / ".local" / "state")
    return Path(base) / APP_DIR_NAME / "logs"


def _dependency_version(dist_name: str, module_name: Optional[str] = None) -> str:
    try:
        return importlib.metadata.version(dist_name)
    except Exception:
        pass
    if module_name:
        try:
            module = __import__(module_name)
            return getattr(module, "__version__", "已安装（版本未知）")
        except Exception:
            pass
    return "未安装"


def _module_available(name: str) -> bool:
    try:
        return importlib.util.find_spec(name) is not None
    except Exception:
        return False


def _tesseract_status() -> str:
    executable = os.environ.get("TESSERACT_CMD")
    if executable and os.path.exists(executable):
        return executable
    found = shutil.which("tesseract")
    if found:
        return found
    for candidate in (
        r"C:\Program Files\Tesseract-OCR\tesseract.exe",
        r"C:\Program Files (x86)\Tesseract-OCR\tesseract.exe",
    ):
        if os.path.exists(candidate):
            return candidate
    return "未找到"


class Diagnostics:
    """进程级诊断器：线程安全地写日志，并接管各种异常钩子。"""

    def __init__(
        self,
        log_dir: Optional[Path] = None,
        *,
        enable_qt_handler: bool = True,
        show_dialog: bool = True,
    ) -> None:
        self.log_dir = Path(log_dir) if log_dir else default_log_dir()
        self.show_dialog = show_dialog
        self.enable_qt_handler = enable_qt_handler
        self.had_crash = False
        self.closed = False
        self._lock = threading.Lock()
        self._qt_prev = None
        self._old_excepthook = sys.excepthook
        self._old_thread_excepthook = threading.excepthook
        self.started_at = datetime.now()
        self._ensure_dir()
        self.log_path = self.log_dir / f"crash_{self.started_at:%Y%m%d_%H%M%S}.log"
        self._fp = open(self.log_path, "a", encoding="utf-8", buffering=1)

    # ------------------------------------------------------------------ 生命周期
    def _ensure_dir(self) -> None:
        try:
            self.log_dir.mkdir(parents=True, exist_ok=True)
        except OSError:
            # 极端情况下（无写权限）退回当前目录，保证还有日志
            self.log_dir = Path.cwd()

    def start(self) -> "Diagnostics":
        """安装所有钩子并写入启动信息。"""
        try:
            faulthandler.enable(file=self._fp, all_threads=True)
        except Exception:
            pass
        sys.excepthook = self.handle_exception
        threading.excepthook = self.handle_thread_exception
        if self.enable_qt_handler:
            self._install_qt_handler()
        self.log_startup()
        self._cleanup_old_logs()
        return self

    def close(self, clean: bool = True) -> None:
        if self.closed:
            return
        self.closed = True
        if not self.had_crash:
            self.log("正常退出" if clean else "退出（未检测到未捕获异常）")
        try:
            faulthandler.disable()
        except Exception:
            pass
        try:
            sys.excepthook = self._old_excepthook
            threading.excepthook = self._old_thread_excepthook
        except Exception:
            pass
        if self.enable_qt_handler:
            try:
                from PySide6.QtCore import qInstallMessageHandler

                if self._qt_prev is not None:
                    qInstallMessageHandler(self._qt_prev)
            except Exception:
                pass
        with self._lock:
            try:
                self._fp.flush()
                self._fp.close()
            except Exception:
                pass
        if clean and not self.had_crash:
            target = self.log_dir / f"session_{self.started_at:%Y%m%d_%H%M%S}.log"
            try:
                self.log_path.replace(target)
                self.log_path = target
            except OSError:
                pass

    # ------------------------------------------------------------------ 写日志
    def _write(self, text: str) -> None:
        with self._lock:
            if self._fp is None or self._fp.closed:
                return
            try:
                self._fp.write(text)
                self._fp.flush()
            except Exception:
                pass

    def log(self, message: str) -> None:
        self._write(f"[{datetime.now():%H:%M:%S}] {message}\n")

    def log_startup(self, extra: Optional[dict] = None) -> None:
        frozen = bool(getattr(sys, "frozen", False))
        lines = [
            "=" * 70,
            f"启动时间：{self.started_at:%Y-%m-%d %H:%M:%S}",
            f"Python：{sys.version}",
            f"平台：{platform.platform()} / {platform.machine()}",
            f"可执行文件：{sys.executable}",
            f"工作目录：{os.getcwd()}",
            f"打包运行（frozen）：{frozen}",
            f"PySide6：{_dependency_version('PySide6', 'PySide6')}",
            f"psutil：{_dependency_version('psutil', 'psutil')}",
            f"Pillow：{_dependency_version('pillow', 'PIL')}",
            f"pytesseract：{_dependency_version('pytesseract', 'pytesseract')}",
            f"Tesseract 程序：{_tesseract_status()}",
            f"winsdk：{'已安装' if _module_available('winsdk') else '未安装'}",
            f"日志文件：{self.log_path}",
        ]
        if getattr(sys, "frozen", False):
            lines.append(f"解包目录（_MEIPASS）：{getattr(sys, '_MEIPASS', '')}")
        for key, value in (extra or {}).items():
            lines.append(f"{key}：{value}")
        lines.append("=" * 70)
        self._write("\n".join(lines) + "\n")

    # ------------------------------------------------------------------ 异常钩子
    def handle_exception(self, exc_type, exc_value, exc_tb) -> None:
        self.had_crash = True
        detail = "".join(traceback.format_exception(exc_type, exc_value, exc_tb))
        self._write(f"\n[未捕获异常 {datetime.now():%Y-%m-%d %H:%M:%S}]\n{detail}\n")
        self._notify_crash(detail)
        try:
            self._old_excepthook(exc_type, exc_value, exc_tb)
        except Exception:
            pass

    def handle_thread_exception(self, args) -> None:
        self.had_crash = True
        name = getattr(args.thread, "name", "未知线程") if args.thread else "未知线程"
        detail = "".join(traceback.format_exception(args.exc_type, args.exc_value, args.exc_traceback))
        self._write(f"\n[线程未捕获异常 {name} {datetime.now():%Y-%m-%d %H:%M:%S}]\n{detail}\n")
        self._notify_crash(detail)

    def _notify_crash(self, detail: str) -> None:
        if not self.show_dialog:
            return
        summary = detail.strip().splitlines()[-1] if detail.strip() else "未知错误"
        message = (
            "程序遇到未处理异常，已写入日志：\n"
            f"{self.log_path}\n\n"
            f"{summary[:300]}"
        )
        # 只有在主线程且 Qt 可用时才创建 QMessageBox，避免又制造跨线程 UI 问题
        try:
            from PySide6.QtCore import QThread
            from PySide6.QtWidgets import QApplication, QMessageBox

            app = QApplication.instance()
            if app is not None and QThread.currentThread() is app.thread():
                QMessageBox.critical(None, "程序异常", message)
                return
        except Exception:
            pass
        # 没有 Qt 或发生在子线程：Windows 下退回到原生消息框
        if os.name == "nt":
            try:
                import ctypes

                ctypes.windll.user32.MessageBoxW(None, message, "程序异常", 0x10)
            except Exception:
                pass

    # ------------------------------------------------------------------ Qt 消息
    def _install_qt_handler(self) -> None:
        try:
            from PySide6.QtCore import qInstallMessageHandler
        except Exception:
            return

        def handler(mode, context, message):  # noqa: ANN001
            location = ""
            if context is not None and context.file:
                location = f" ({context.file}:{context.line})"
            self._write(f"[Qt] {message}{location}\n")
            if sys.stderr is not None:
                try:
                    print(f"[Qt] {message}{location}", file=sys.stderr)
                except Exception:
                    pass

        try:
            self._qt_prev = qInstallMessageHandler(handler)
        except Exception:
            pass

    # ------------------------------------------------------------------ 日志清理
    def _cleanup_old_logs(self) -> None:
        try:
            files = sorted(
                [path for path in self.log_dir.glob("*.log") if path != self.log_path],
                key=lambda path: path.stat().st_mtime,
            )
            for path in files[: max(0, len(files) - MAX_LOG_FILES + 1)]:
                try:
                    path.unlink()
                except OSError:
                    pass
        except Exception:
            pass


def install(
    log_dir: Optional[Path] = None,
    *,
    show_dialog: bool = True,
    enable_qt_handler: bool = True,
) -> Diagnostics:
    """创建并安装诊断器，返回实例（调用方负责在退出时 ``close``）。"""
    return Diagnostics(
        log_dir=log_dir,
        show_dialog=show_dialog,
        enable_qt_handler=enable_qt_handler,
    ).start()


__all__ = ["Diagnostics", "install", "default_log_dir", "MAX_LOG_FILES"]
