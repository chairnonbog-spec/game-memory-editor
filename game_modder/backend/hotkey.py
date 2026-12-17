"""Windows 全局热键（RegisterHotKey + 消息轮询）。

在非 Windows 平台 ``available()`` 返回 False，界面会退回窗口内快捷键。
"""

from __future__ import annotations

import ctypes
import os
import threading
import time
from ctypes import wintypes
from typing import Callable, Optional

WM_HOTKEY = 0x0312
MOD_ALT = 0x0001
MOD_CONTROL = 0x0002
MOD_SHIFT = 0x0004
MOD_WIN = 0x0008

_VK_LETTERS = {chr(ord("A") + i): 0x41 + i for i in range(26)}
_VK_DIGITS = {str(i): 0x30 + i for i in range(10)}
_VK_FKEYS = {f"f{i}": 0x6F + i for i in range(1, 13)}
_VK_MAP = {**_VK_LETTERS, **_VK_DIGITS, **_VK_FKEYS, "space": 0x20, "insert": 0x2D, "home": 0x24}


def parse_hotkey(spec: str) -> tuple[int, int]:
    """解析 ``ctrl+alt+o`` 这类热键串，返回 (modifiers, vk)。"""
    parts = [item.strip().lower() for item in (spec or "").split("+") if item.strip()]
    if not parts:
        raise ValueError("热键不能为空")
    modifiers = 0
    vk = 0
    for part in parts:
        if part in ("ctrl", "control"):
            modifiers |= MOD_CONTROL
        elif part == "alt":
            modifiers |= MOD_ALT
        elif part == "shift":
            modifiers |= MOD_SHIFT
        elif part in ("win", "meta"):
            modifiers |= MOD_WIN
        elif part in _VK_MAP:
            vk = _VK_MAP[part]
        else:
            raise ValueError(f"无法识别的热键按键：{part}")
    if not vk:
        raise ValueError("热键缺少主键（例如 O / F8）")
    return modifiers, vk


def available() -> bool:
    return os.name == "nt"


class GlobalHotkey:
    """在独立线程里注册并监听全局热键。"""

    def __init__(self, spec: str = "ctrl+alt+o", callback: Optional[Callable[[], None]] = None) -> None:
        self.spec = spec
        self.callback = callback
        self.error: Optional[str] = None
        self._thread: Optional[threading.Thread] = None
        self._stop = threading.Event()
        self._ready = threading.Event()
        self._thread_id: Optional[int] = None

    @property
    def running(self) -> bool:
        return bool(self._thread and self._thread.is_alive())

    def start(self) -> bool:
        """尝试启动监听；成功返回 True（可通过 ready 状态判断是否注册成功）。"""
        if not available():
            self.error = "当前系统不支持全局热键（仅 Windows）"
            return False
        if self.running:
            return True
        self._stop.clear()
        self._ready.clear()
        self.error = None
        self._thread = threading.Thread(target=self._run, name="GlobalHotkey", daemon=True)
        self._thread.start()
        self._ready.wait(1.0)
        return self.error is None

    def stop(self) -> None:
        self._stop.set()
        thread = self._thread
        if thread and thread.is_alive():
            thread.join(0.5)
        self._thread = None

    def _run(self) -> None:
        try:
            user32 = ctypes.WinDLL("user32", use_last_error=True)
            kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        except Exception as exc:  # pragma: no cover - 仅 Windows
            self.error = f"加载 user32 失败：{exc}"
            self._ready.set()
            return
        try:
            modifiers, vk = parse_hotkey(self.spec)
        except ValueError as exc:
            self.error = str(exc)
            self._ready.set()
            return
        hotkey_id = 0xB001
        if not user32.RegisterHotKey(None, hotkey_id, modifiers, vk):
            code = ctypes.get_last_error()
            self.error = f"注册热键 {self.spec} 失败（错误码 {code}），可能已被其他程序占用"
            self._ready.set()
            return

        self._thread_id = kernel32.GetCurrentThreadId()
        self._ready.set()
        msg = wintypes.MSG()
        try:
            while not self._stop.is_set():
                # 用 PeekMessage 轮询，便于及时响应 stop
                if user32.PeekMessageW(ctypes.byref(msg), None, 0, 0, 1):
                    if msg.message == WM_HOTKEY and msg.wParam == hotkey_id:
                        if self.callback:
                            try:
                                self.callback()
                            except Exception:
                                pass
                    user32.TranslateMessage(ctypes.byref(msg))
                    user32.DispatchMessageW(ctypes.byref(msg))
                else:
                    time.sleep(0.03)
        finally:
            user32.UnregisterHotKey(None, hotkey_id)
            self._thread_id = None


def hotkey_display(spec: str) -> str:
    """把 ``ctrl+alt+o`` 转成更好读的 ``Ctrl+Alt+O``。"""
    parts = []
    for item in (spec or "").split("+"):
        item = item.strip()
        if not item:
            continue
        parts.append(item.upper() if len(item) == 1 else item.capitalize())
    return "+".join(parts)
