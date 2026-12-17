"""主窗口：进程 / 取词 / 扫描 / 结果 / 地址簿。"""

from __future__ import annotations

import time
from datetime import datetime
from typing import Optional

from PySide6.QtCore import QObject, QRect, QSettings, Qt, QTimer, Signal
from PySide6.QtGui import QAction, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QFrame,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QProgressDialog,
    QPushButton,
    QScrollArea,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from .. import __version__
from ..backend import MemoryBackend
from ..backend.hotkey import GlobalHotkey, available as hotkey_available, hotkey_display
from ..core.address_book import AddressBook, AddressEntry, LockManager, read_value, write_value
from ..core.auto_scan import (
    AutoScanConfig,
    AutoScanEngine,
    AutoScanOutcome,
    rank_candidates,
    refine_candidates,
    suggest_entry_name,
)
from ..core.change_monitor import ChangeMode, ChangeMonitor
from ..core.disasm import find_write_instruction_before
from ..core.llm import LlmClient
from ..core.numparse import parse_for_type
from ..core.pointer import format_address
from ..core.pointer_scan import build_stable_address
from ..core.profile import GameProfile, list_profiles, save_profile
from ..core.scanner import ScanMode, Scanner, ScanResult, format_bytes
from ..core.user_config import config_path, load_config, save_config
from ..core.value_types import ValueType
from ..ocr import all_engines, create_engine
from ..ocr.engines import OcrEngine
from .capture import capture_rect, qimage_to_pil
from .crosshair import CrosshairButton, CrosshairPicker
from .dialogs import CandidateDialog, ConfirmOcrDialog, ManualAddressDialog, StableAddressDialog
from .process_model import build_process_groups
from .selector import RegionSelector
from .settings_dialog import SettingsDialog
from .workers import AutoScanWorker, OcrWorker, ProcessListWorker, ScanWorker, UnknownScanWorker

RESULT_DISPLAY_LIMIT = 5000
VALUE_REFRESH_LIMIT = 300


class HotkeyBridge(QObject):
    """把热键线程里的回调安全地送到 UI 线程。"""

    triggered = Signal()


class MainWindow(QMainWindow):
    def __init__(self, backend: MemoryBackend, parent: Optional[QWidget] = None, diagnostics=None) -> None:
        super().__init__(parent)
        self.backend = backend
        self.diagnostics = diagnostics
        self.book = AddressBook()
        self.lock_manager = LockManager(backend, self.book)
        self.settings = QSettings("TeamTools", "GameMemoryEditor")
        self.app_config = load_config()
        self.scanner: Optional[Scanner] = None
        self._scan_worker: Optional[ScanWorker] = None
        self._auto_engine: Optional[AutoScanEngine] = None
        self._auto_worker: Optional[AutoScanWorker] = None
        self._auto_outcome: Optional[AutoScanOutcome] = None
        self._last_ocr_text = ""
        self._attached_window_title = ""
        self._monitor: Optional[ChangeMonitor] = None
        self._unknown_worker: Optional[UnknownScanWorker] = None
        self._current_results: list = []
        self._monitor_results: list = []
        self._process_worker: Optional[ProcessListWorker] = None
        self._ocr_worker: Optional[OcrWorker] = None
        self._hotkey: Optional[GlobalHotkey] = None
        self._scanning = False
        self._loading_book = False
        self._demo_loaded = False
        self._lock_error_logged: set[str] = set()
        self._ocr_engine_cache = None
        self._hotkey_bridge = HotkeyBridge(self)
        self._hotkey_bridge.triggered.connect(self.start_selection, Qt.QueuedConnection)
        self._selector = RegionSelector(self)
        self._selector.selected.connect(self._on_region_selected)
        self._selector.cancelled.connect(self._on_selection_cancelled)

        self._crosshair = CrosshairPicker(self)
        self._crosshair.picked.connect(self._on_crosshair_picked, Qt.QueuedConnection)
        self._crosshair.cancelled.connect(self._on_crosshair_cancelled, Qt.QueuedConnection)
        self._windows: list = []
        self._processes: list = []

        self._build_ui()
        self._build_menu()
        self._load_settings()
        self._setup_timers()
        self._setup_hotkey()
        self._update_attach_state()
        engine = self._resolved_engine()
        self.log(f"OCR 引擎：{engine.label if engine else '未配置'}")
        self.refresh_processes()

    # ================================================================== 构建界面
    def _build_ui(self) -> None:
        self.setWindowTitle("游戏数据修改器（单机版）")
        self.resize(1240, 880)

        central = QWidget()
        self.setCentralWidget(central)
        outer = QVBoxLayout(central)
        outer.setContentsMargins(10, 8, 10, 8)

        banner = QLabel(
            "仅限单机 / 离线游戏使用。本工具不包含绕过反作弊、远程线程注入或联网游戏修改功能，请勿用于违规场景。"
        )
        banner.setWordWrap(True)
        banner.setStyleSheet(
            "background:#3a2f1b;color:#ffd48a;border:1px solid #6b5526;border-radius:4px;padding:6px 10px;"
        )
        outer.addWidget(banner)

        vertical = QSplitter(Qt.Vertical)
        upper = QSplitter(Qt.Horizontal)
        upper.addWidget(self._build_left_panel())
        upper.addWidget(self._build_right_panel())
        upper.setStretchFactor(0, 0)
        upper.setStretchFactor(1, 1)
        upper.setSizes([450, 740])
        vertical.addWidget(upper)
        vertical.addWidget(self._build_log_panel())
        vertical.setSizes([710, 96])
        outer.addWidget(vertical, 1)

        self.status_backend = QLabel()
        self.status_attach = QLabel()
        self.status_ocr = QLabel()
        self.statusBar().addWidget(self.status_backend, 0)
        self.statusBar().addPermanentWidget(self.status_attach)
        self.statusBar().addPermanentWidget(self.status_ocr)
        self._refresh_status_bar()

    def _build_left_panel(self) -> QWidget:
        panel = QWidget()
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(0, 0, 6, 0)
        layout.addWidget(self._build_process_group())
        layout.addWidget(self._build_capture_group())
        layout.addWidget(self._build_scan_group())
        layout.addStretch(1)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        scroll.setWidget(panel)
        scroll.setMinimumWidth(430)
        return scroll

    def _build_right_panel(self) -> QWidget:
        panel = QWidget()
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(6, 0, 0, 0)
        layout.addWidget(self._build_monitor_group())
        layout.addWidget(self._build_result_group(), 3)
        layout.addWidget(self._build_book_group(), 4)
        return panel

    def _build_process_group(self) -> QGroupBox:
        group = QGroupBox("1. 选择进程")
        layout = QVBoxLayout(group)

        self.crosshair_button = CrosshairButton("按住准星，拖到游戏窗口上松手 → 直接附加")
        self.crosshair_button.setMinimumHeight(34)
        self.crosshair_button.dragStarted.connect(self.start_crosshair_pick)
        layout.addWidget(self.crosshair_button)

        crosshair_hint = QLabel("主要入口：准星落在哪个窗口，就附加它所属的进程；Esc 取消。下面的列表是备选。")
        crosshair_hint.setWordWrap(True)
        crosshair_hint.setStyleSheet("color:#6f7f99;")
        layout.addWidget(crosshair_hint)

        row = QHBoxLayout()
        self.process_filter = QLineEdit()
        self.process_filter.setPlaceholderText("过滤窗口标题 / 进程名 / exe 路径")
        self.process_filter.setClearButtonEnabled(True)
        self.process_filter.textChanged.connect(self._on_filter_changed)
        row.addWidget(self.process_filter, 1)
        self.refresh_button = QPushButton("刷新")
        self.refresh_button.clicked.connect(self.refresh_processes)
        row.addWidget(self.refresh_button)
        layout.addLayout(row)

        self.process_tree = QTreeWidget()
        self.process_tree.setColumnCount(5)
        self.process_tree.setHeaderLabels(["窗口标题", "进程名", "架构", "PID", "exe 路径"])
        self.process_tree.setRootIsDecorated(True)
        self.process_tree.setAlternatingRowColors(True)
        self.process_tree.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.process_tree.setSelectionMode(QAbstractItemView.SingleSelection)
        self.process_tree.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.process_tree.setMinimumHeight(150)
        header = self.process_tree.header()
        header.setSectionResizeMode(0, QHeaderView.Stretch)
        for column in (1, 2, 3):
            header.setSectionResizeMode(column, QHeaderView.ResizeToContents)
        header.setSectionResizeMode(4, QHeaderView.Stretch)
        self.process_tree.itemDoubleClicked.connect(lambda *_: self.attach_selected())
        layout.addWidget(self.process_tree, 1)

        row = QHBoxLayout()
        self.show_all_check = QCheckBox("显示全部进程（含无窗口）")
        self.show_all_check.setToolTip("默认只看有可见窗口的进程，避免列表里全是后台服务")
        self.show_all_check.toggled.connect(lambda _checked: self.refresh_processes())
        row.addWidget(self.show_all_check, 1)
        self.attach_button = QPushButton("附加")
        self.attach_button.clicked.connect(self.attach_selected)
        self.detach_button = QPushButton("脱离")
        self.detach_button.clicked.connect(self.detach_process)
        row.addWidget(self.attach_button)
        row.addWidget(self.detach_button)
        layout.addLayout(row)

        self.process_info = QLabel("未附加进程")
        self.process_info.setStyleSheet("color:#8fa3c8;")
        self.process_info.setWordWrap(True)
        layout.addWidget(self.process_info)
        return group

    def _build_capture_group(self) -> QGroupBox:
        group = QGroupBox("2. 框选取词（截图 + OCR）")
        layout = QVBoxLayout(group)

        row = QHBoxLayout()
        row.addWidget(QLabel("全局热键"))
        self.hotkey_edit = QLineEdit("ctrl+alt+o")
        self.hotkey_edit.setMaximumWidth(130)
        row.addWidget(self.hotkey_edit)
        self.hotkey_apply = QPushButton("应用")
        self.hotkey_apply.clicked.connect(self._apply_hotkey)
        row.addWidget(self.hotkey_apply)
        self.hotkey_status = QLabel("")
        self.hotkey_status.setStyleSheet("color:#8fa3c8;")
        row.addWidget(self.hotkey_status, 1)
        layout.addLayout(row)

        row = QHBoxLayout()
        self.capture_button = QPushButton("框选识别（Alt+O）")
        self.capture_button.clicked.connect(self.start_selection)
        row.addWidget(self.capture_button, 1)
        self.ocr_combo = QComboBox()
        self.ocr_combo.addItem("自动选择 OCR", "")
        for engine in all_engines():
            mark = "" if self._engine_ready(engine) else "（不可用）"
            self.ocr_combo.addItem(f"{engine.label}{mark}", engine.key)
        self.ocr_combo.currentIndexChanged.connect(self._on_ocr_engine_changed)
        row.addWidget(self.ocr_combo)
        layout.addLayout(row)

        hint = QLabel("支持千分位与前后缀，例如「金币: 1,234」。")
        hint.setWordWrap(True)
        hint.setStyleSheet("color:#8fa3c8;")
        layout.addWidget(hint)
        return group

    def _build_scan_group(self) -> QGroupBox:
        group = QGroupBox("3. 扫描")
        layout = QVBoxLayout(group)

        row = QHBoxLayout()
        row.addWidget(QLabel("类型"))
        self.type_combo = QComboBox()
        for value_type in ValueType:
            self.type_combo.addItem(f"{value_type.label}（{value_type.value}）", value_type.value)
        row.addWidget(self.type_combo, 1)
        layout.addLayout(row)

        row = QHBoxLayout()
        row.addWidget(QLabel("首次值"))
        self.first_value_edit = QLineEdit()
        self.first_value_edit.setPlaceholderText("例如 1234 / 1,234 / 99.5")
        row.addWidget(self.first_value_edit, 1)
        self.first_scan_button = QPushButton("首次扫描")
        self.first_scan_button.clicked.connect(self.start_first_scan)
        row.addWidget(self.first_scan_button)
        layout.addLayout(row)

        row = QHBoxLayout()
        self.auto_scan_button = QPushButton("自动定位（多类型）")
        self.auto_scan_button.setToolTip("按设置里的类型顺序依次精确扫描，命中进入合理区间后自动评分")
        self.auto_scan_button.clicked.connect(self.start_auto_scan_from_input)
        row.addWidget(self.auto_scan_button)
        self.continue_narrow_button = QPushButton("继续收窄（自动）")
        self.continue_narrow_button.setToolTip("回游戏改变数值后点这里：自动重读候选并收窄")
        self.continue_narrow_button.setEnabled(False)
        self.continue_narrow_button.clicked.connect(self.continue_auto_narrow)
        row.addWidget(self.continue_narrow_button)
        layout.addLayout(row)

        row = QHBoxLayout()
        row.addWidget(QLabel("再次扫描"))
        self.rescan_value_edit = QLineEdit()
        self.rescan_value_edit.setPlaceholderText("精确值（可留空）")
        row.addWidget(self.rescan_value_edit, 1)
        self.exact_button = QPushButton("精确值")
        self.exact_button.clicked.connect(lambda: self.start_rescan(ScanMode.EXACT))
        row.addWidget(self.exact_button)
        layout.addLayout(row)

        row = QHBoxLayout()
        self.increased_button = QPushButton("变大了")
        self.increased_button.clicked.connect(lambda: self.start_rescan(ScanMode.INCREASED))
        self.decreased_button = QPushButton("变小了")
        self.decreased_button.clicked.connect(lambda: self.start_rescan(ScanMode.DECREASED))
        self.unchanged_button = QPushButton("未变化")
        self.unchanged_button.clicked.connect(lambda: self.start_rescan(ScanMode.UNCHANGED))
        for button in (self.increased_button, self.decreased_button, self.unchanged_button):
            row.addWidget(button, 1)
        layout.addLayout(row)

        row = QHBoxLayout()
        self.progress = QProgressBar()
        self.progress.setRange(0, 100)
        self.progress.setValue(0)
        self.progress.setTextVisible(True)
        self.progress.setFormat("%p%")
        row.addWidget(self.progress, 1)
        self.cancel_button = QPushButton("取消")
        self.cancel_button.setEnabled(False)
        self.cancel_button.clicked.connect(self.cancel_scan)
        row.addWidget(self.cancel_button)
        layout.addLayout(row)

        self.scan_status = QLabel("等待附加进程")
        self.scan_status.setStyleSheet("color:#8fa3c8;")
        self.scan_status.setWordWrap(True)
        layout.addWidget(self.scan_status)

        hint = QLabel("找不到？可能是加密数值或指针链，请用「手动地址 / 偏移链」入口。")
        hint.setWordWrap(True)
        hint.setStyleSheet("color:#6f7f99;")
        layout.addWidget(hint)
        return group

    def _build_monitor_group(self) -> QGroupBox:
        group = QGroupBox("变化监听（自动收窄）")
        layout = QVBoxLayout(group)

        self.monitor_count_label = QLabel("未开始：首次扫描后自动进入监听，或点「未知值开始」")
        self.monitor_count_label.setWordWrap(True)
        layout.addWidget(self.monitor_count_label)
        self.monitor_last_label = QLabel("最近变化：-")
        self.monitor_last_label.setWordWrap(True)
        self.monitor_last_label.setStyleSheet("color:#8fa3c8;")
        layout.addWidget(self.monitor_last_label)

        row = QHBoxLayout()
        self.monitor_increase_button = QPushButton("变大了")
        self.monitor_decrease_button = QPushButton("变小了")
        self.monitor_same_button = QPushButton("没变")
        self.monitor_auto_button = QPushButton("自动方向")
        for button, mode in (
            (self.monitor_increase_button, ChangeMode.INCREASED),
            (self.monitor_decrease_button, ChangeMode.DECREASED),
            (self.monitor_same_button, ChangeMode.UNCHANGED),
            (self.monitor_auto_button, ChangeMode.AUTO),
        ):
            button.setEnabled(False)
            button.clicked.connect(lambda _checked=False, m=mode: self.apply_monitor_filter(m))
            row.addWidget(button)
        layout.addLayout(row)

        row = QHBoxLayout()
        self.unknown_button = QPushButton("未知初始值开始")
        self.unknown_button.setToolTip("不输入数值，采集全部对齐值后按游戏内变化逐步收窄")
        self.unknown_button.clicked.connect(self.start_unknown_monitor)
        row.addWidget(self.unknown_button)
        self.monitor_stop_button = QPushButton("停止监听")
        self.monitor_stop_button.setEnabled(False)
        self.monitor_stop_button.clicked.connect(self.stop_change_monitor)
        row.addWidget(self.monitor_stop_button)
        self.monitor_stable_button = QPushButton("生成稳定地址…")
        self.monitor_stable_button.setToolTip("对结果表中选中的地址设置写入断点，反解模块 + 偏移")
        self.monitor_stable_button.setEnabled(False)
        self.monitor_stable_button.clicked.connect(self.generate_stable_from_result)
        row.addWidget(self.monitor_stable_button)
        layout.addLayout(row)
        return group

    def _build_result_group(self) -> QGroupBox:
        group = QGroupBox("4. 扫描结果")
        layout = QVBoxLayout(group)

        row = QHBoxLayout()
        self.result_label = QLabel("尚无结果")
        self.result_label.setStyleSheet("color:#8fa3c8;")
        row.addWidget(self.result_label, 1)
        self.refresh_values_button = QPushButton("刷新值")
        self.refresh_values_button.clicked.connect(self.refresh_result_values)
        row.addWidget(self.refresh_values_button)
        self.add_book_button = QPushButton("加入地址簿")
        self.add_book_button.clicked.connect(self.add_result_to_book)
        row.addWidget(self.add_book_button)
        self.clear_result_button = QPushButton("清空")
        self.clear_result_button.clicked.connect(self.clear_scan_results)
        row.addWidget(self.clear_result_button)
        layout.addLayout(row)

        self.result_table = self._make_table(["地址", "类型", "当前值"])
        self.result_table.itemDoubleClicked.connect(lambda _: self.add_result_to_book())
        self.result_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        layout.addWidget(self.result_table, 1)
        return group

    def _build_book_group(self) -> QGroupBox:
        group = QGroupBox("5. 地址簿（命名 / 实时值 / 写入 / 锁定）")
        layout = QVBoxLayout(group)

        row = QHBoxLayout()
        self.manual_button = QPushButton("手动地址 / 偏移链…")
        self.manual_button.clicked.connect(self.add_manual_address)
        row.addWidget(self.manual_button)
        self.book_refresh_button = QPushButton("刷新值")
        self.book_refresh_button.clicked.connect(self.refresh_book_values)
        row.addWidget(self.book_refresh_button)
        self.book_remove_button = QPushButton("删除选中")
        self.book_remove_button.clicked.connect(self.remove_book_entry)
        row.addWidget(self.book_remove_button)
        row.addStretch(1)
        layout.addLayout(row)

        self.book_table = self._make_table(["名称", "类型", "地址", "当前值", "锁定", "备注"])
        self.book_table.setMinimumHeight(150)
        self.book_table.itemChanged.connect(self._on_book_item_changed)
        header = self.book_table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeToContents)
        header.setSectionResizeMode(1, QHeaderView.ResizeToContents)
        header.setSectionResizeMode(2, QHeaderView.Stretch)
        header.setSectionResizeMode(3, QHeaderView.ResizeToContents)
        header.setSectionResizeMode(4, QHeaderView.ResizeToContents)
        layout.addWidget(self.book_table, 1)

        row = QHBoxLayout()
        row.addWidget(QLabel("新值"))
        self.write_value_edit = QLineEdit()
        self.write_value_edit.setPlaceholderText("要写入的数值")
        row.addWidget(self.write_value_edit, 1)
        self.write_button = QPushButton("写入选中")
        self.write_button.clicked.connect(self.write_selected_entry)
        row.addWidget(self.write_button)
        self.lock_button = QPushButton("锁定选中")
        self.lock_button.clicked.connect(self.lock_selected_entry)
        row.addWidget(self.lock_button)
        self.unlock_button = QPushButton("解锁选中")
        self.unlock_button.clicked.connect(self.unlock_selected_entry)
        row.addWidget(self.unlock_button)
        layout.addLayout(row)

        hint = QLabel("锁定 = 每 250ms 把锁定值写回（适合生命值 / 金币）；双击结果行也可直接加入地址簿。")
        hint.setWordWrap(True)
        hint.setStyleSheet("color:#6f7f99;")
        layout.addWidget(hint)
        return group

    def _build_log_panel(self) -> QWidget:
        wrapper = QWidget()
        layout = QVBoxLayout(wrapper)
        layout.setContentsMargins(0, 4, 0, 0)
        label = QLabel("运行日志")
        label.setStyleSheet("color:#8fa3c8;")
        layout.addWidget(label)
        self.log_view = QPlainTextEdit()
        self.log_view.setReadOnly(True)
        self.log_view.setMaximumBlockCount(800)
        self.log_view.setStyleSheet("font-family:Consolas,'Microsoft YaHei';font-size:12px;")
        layout.addWidget(self.log_view, 1)
        return wrapper

    def _make_table(self, headers: list[str]) -> QTableWidget:
        table = QTableWidget(0, len(headers))
        table.setHorizontalHeaderLabels(headers)
        table.verticalHeader().setVisible(False)
        table.setSelectionBehavior(QAbstractItemView.SelectRows)
        table.setSelectionMode(QAbstractItemView.SingleSelection)
        table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        table.setAlternatingRowColors(True)
        table.horizontalHeader().setStretchLastSection(True)
        return table

    def _build_menu(self) -> None:
        menu = self.menuBar()
        file_menu = menu.addMenu("文件(&F)")
        quit_action = QAction("退出", self)
        quit_action.setShortcut(QKeySequence.Quit)
        quit_action.triggered.connect(self.close)
        file_menu.addAction(quit_action)

        tools = menu.addMenu("工具(&T)")
        refresh_action = QAction("刷新进程列表", self)
        refresh_action.setShortcut(QKeySequence("F5"))
        refresh_action.triggered.connect(self.refresh_processes)
        tools.addAction(refresh_action)
        settings_action = QAction("设置（自动扫描 / AI 辅助）…", self)
        settings_action.triggered.connect(self.open_settings)
        tools.addAction(settings_action)
        profile_action = QAction("加载游戏档案…", self)
        profile_action.triggered.connect(self.load_game_profile)
        tools.addAction(profile_action)
        manual_action = QAction("手动地址 / 偏移链…", self)
        manual_action.triggered.connect(self.add_manual_address)
        tools.addAction(manual_action)
        tools.addSeparator()
        clear_results_action = QAction("清空扫描结果", self)
        clear_results_action.triggered.connect(self.clear_scan_results)
        tools.addAction(clear_results_action)
        clear_book_action = QAction("清空地址簿", self)
        clear_book_action.triggered.connect(self.clear_address_book)
        tools.addAction(clear_book_action)
        if self.backend.key == "mock":
            tools.addSeparator()
            demo_action = QAction("演示：注入示例数值（模拟后端）", self)
            demo_action.triggered.connect(self.inject_demo_values)
            tools.addAction(demo_action)

        help_menu = menu.addMenu("帮助(&H)")
        guide_action = QAction("使用说明", self)
        guide_action.triggered.connect(self.show_guide)
        help_menu.addAction(guide_action)
        about_action = QAction("关于 / 合规说明", self)
        about_action.triggered.connect(self.show_about)
        help_menu.addAction(about_action)

    # ================================================================== 设置 / 定时器
    def _load_settings(self) -> None:
        hotkey = self.settings.value("hotkey", "ctrl+alt+o", type=str)
        self.hotkey_edit.setText(hotkey)
        value_type = self.settings.value("value_type", ValueType.INT32.value, type=str)
        index = self.type_combo.findData(value_type)
        if index >= 0:
            self.type_combo.setCurrentIndex(index)
        engine_key = self.settings.value("ocr_engine", "", type=str)
        if engine_key:
            index = self.ocr_combo.findData(engine_key)
            if index >= 0:
                self.ocr_combo.setCurrentIndex(index)
        geometry = self.settings.value("geometry")
        if geometry:
            self.restoreGeometry(geometry)
        self._refresh_status_bar()

    def _save_settings(self) -> None:
        self.settings.setValue("hotkey", self.hotkey_edit.text().strip() or "ctrl+alt+o")
        self.settings.setValue("value_type", self.type_combo.currentData())
        self.settings.setValue("ocr_engine", self.ocr_combo.currentData() or "")
        self.settings.setValue("geometry", self.saveGeometry())

    def _setup_timers(self) -> None:
        self.lock_timer = QTimer(self)
        self.lock_timer.setInterval(250)
        self.lock_timer.timeout.connect(self._on_lock_tick)
        self.lock_timer.start()

        self.refresh_timer = QTimer(self)
        self.refresh_timer.setInterval(800)
        self.refresh_timer.timeout.connect(self._on_refresh_tick)
        self.refresh_timer.start()

        self.monitor_timer = QTimer(self)
        self.monitor_timer.setInterval(1200)
        self.monitor_timer.timeout.connect(self._peek_monitor)

    def _setup_hotkey(self) -> None:
        self._shortcut = QShortcut(QKeySequence("Alt+O"), self)
        self._shortcut.activated.connect(self.start_selection)
        self._register_hotkey(self.hotkey_edit.text().strip() or "ctrl+alt+o")

    def _register_hotkey(self, spec: str) -> None:
        if self._hotkey:
            self._hotkey.stop()
            self._hotkey = None
        if not hotkey_available():
            self.hotkey_status.setText("非 Windows：仅窗口内 Alt+O 生效")
            self.log("当前系统不支持全局热键，已退回窗口内快捷键 Alt+O")
            return
        hotkey = GlobalHotkey(spec, callback=self._hotkey_bridge.triggered.emit)
        if hotkey.start():
            self._hotkey = hotkey
            self.hotkey_status.setText(f"已注册 {hotkey_display(spec)}")
            self.log(f"全局热键已注册：{hotkey_display(spec)}")
        else:
            self.hotkey_status.setText("热键注册失败，见日志")
            self.log(f"全局热键注册失败：{hotkey.error}")

    def _apply_hotkey(self) -> None:
        spec = self.hotkey_edit.text().strip()
        if not spec:
            QMessageBox.warning(self, "提示", "热键不能为空")
            return
        self._register_hotkey(spec)
        self._save_settings()

    # ================================================================== 进程
    def _on_filter_changed(self, _text: str) -> None:
        # 过滤是纯本地逻辑，直接重建树，避免每次输入都重新枚举进程
        self._rebuild_process_tree()

    def refresh_processes(self) -> None:
        if self._process_worker and self._process_worker.isRunning():
            self._process_worker.cancel()
        worker = ProcessListWorker(self.backend, self.show_all_check.isChecked(), self)
        worker.loaded.connect(self._on_processes_loaded, Qt.QueuedConnection)
        worker.failed.connect(self._on_processes_failed, Qt.QueuedConnection)
        worker.finished.connect(lambda item=worker: self._on_process_worker_finished(item), Qt.QueuedConnection)
        self._process_worker = worker
        self.refresh_button.setEnabled(False)
        worker.start()

    def _on_process_worker_finished(self, worker: ProcessListWorker) -> None:
        if self._process_worker is worker:
            self._process_worker = None
        worker.deleteLater()

    def _on_processes_loaded(self, windows: list, processes: list) -> None:
        self.refresh_button.setEnabled(True)
        self._windows = list(windows)
        self._processes = list(processes)
        self._rebuild_process_tree()
        extra = f"，全部进程 {len(processes)} 个" if self.show_all_check.isChecked() else ""
        self.log(f"进程列表已刷新：可见窗口 {len(windows)} 个{extra}")

    def _rebuild_process_tree(self) -> None:
        groups = build_process_groups(
            self._windows,
            self._processes,
            include_all=self.show_all_check.isChecked(),
            keyword=self.process_filter.text().strip(),
        )
        selected = self._selected_pid()
        tree = self.process_tree
        tree.setUpdatesEnabled(False)
        tree.clear()
        restored = None
        for group in groups:
            parent = QTreeWidgetItem(tree)
            parent.setText(0, group.label)
            parent.setFirstColumnSpanned(True)
            parent.setToolTip(0, group.exe_path or group.name)
            font = parent.font(0)
            font.setBold(True)
            parent.setFont(0, font)
            parent.setExpanded(True)
            for row in group.rows:
                child = QTreeWidgetItem(parent)
                child.setText(0, row.display_title)
                child.setText(1, row.name)
                child.setText(2, row.arch_label)
                child.setText(3, str(row.pid))
                child.setText(4, row.exe_path)
                child.setData(0, Qt.UserRole, row.pid)
                child.setToolTip(0, row.title or row.display_title)
                child.setToolTip(4, row.exe_path)
                if row.pid == selected:
                    restored = child
        if not groups:
            placeholder = QTreeWidgetItem(tree)
            placeholder.setText(0, "没有匹配的窗口：点「刷新」，或勾选「显示全部进程（含无窗口）」")
            placeholder.setFlags(Qt.NoItemFlags)
        tree.setUpdatesEnabled(True)
        if restored is not None:
            tree.setCurrentItem(restored)

    def _on_processes_failed(self, message: str) -> None:
        self.refresh_button.setEnabled(True)
        self.log(f"枚举进程失败：{message}")

    def _selected_pid(self) -> Optional[int]:
        item = self.process_tree.currentItem()
        if item is None:
            return None
        value = item.data(0, Qt.UserRole)
        return int(value) if value else None

    def _window_title_for_pid(self, pid: int) -> str:
        """从进程树里取该 PID 对应的窗口标题（用于 AI 摘要，不含内存内容）。"""
        tree = self.process_tree
        for index in range(tree.topLevelItemCount()):
            group = tree.topLevelItem(index)
            for child_index in range(group.childCount()):
                child = group.child(child_index)
                if int(child.data(0, Qt.UserRole) or 0) == int(pid):
                    return child.text(0)
        return ""

    def attach_selected(self) -> None:
        pid = self._selected_pid()
        if pid is None:
            QMessageBox.information(self, "提示", "请先在列表里选一个窗口 / 进程，或直接用准星拖到游戏窗口上")
            return
        self.attach_pid(pid)

    def attach_pid(self, pid: int, window_title: str = "") -> bool:
        """附加前先做可访问性预检，失败时按「权限 / 位数 / 受保护」给出具体原因。"""
        if self._scanning:
            QMessageBox.information(self, "提示", "扫描进行中，请先取消扫描")
            return False
        try:
            check = self.backend.preflight(int(pid))
        except Exception as exc:
            QMessageBox.critical(self, "预检失败", f"无法检查 PID {pid} 的可访问性：{exc}")
            self.log(f"附加 PID {pid} 预检异常：{exc}")
            return False
        if not check.ok:
            title = f"无法附加：{check.failure_label or '预检未通过'}"
            QMessageBox.critical(self, title, check.message)
            self.log(f"附加 PID {pid} 预检未通过（{check.failure_label}）：{check.message}")
            return False
        try:
            info = self.backend.attach(pid)
        except Exception as exc:
            QMessageBox.critical(self, "附加失败", str(exc))
            self.log(f"附加 PID {pid} 失败：{exc}")
            return False
        self.scanner = None
        self._auto_outcome = None
        self._attached_window_title = window_title or self._window_title_for_pid(int(pid))
        self._monitor = None
        self._monitor_results = []
        self.monitor_timer.stop()
        self.monitor_count_label.setText("未开始：首次扫描后自动进入监听，或点「未知值开始」")
        self._clear_result_table()
        if len(self.book) > 0:
            self.book.clear()
            self._reload_book_table()
            self.log("已清空地址簿：切换到新进程后旧地址可能失效，避免误写")
        self._update_attach_state()
        self.log(f"已附加：{info.name}（PID {info.pid}，{info.arch_label}，指针 {self.backend.pointer_size} 字节）")
        if self.backend.key == "mock":
            self.log("模拟后端：可从「工具 → 演示：注入示例数值」生成内存数据")
        self.refresh_book_values()
        return True

    # ================================================================== 准星拾取
    def start_crosshair_pick(self) -> None:
        if self._crosshair.active:
            return
        if self._scanning:
            QMessageBox.information(self, "提示", "扫描进行中，请先取消扫描")
            return
        self.hide()
        QTimer.singleShot(120, self, self._crosshair.start)

    def _on_crosshair_picked(self, x: int, y: int) -> None:
        # 覆盖层已隐藏，稍等一拍让系统把准星层从命中测试里摘掉
        QTimer.singleShot(150, self, lambda: self._resolve_crosshair_target(x, y))

    def _on_crosshair_cancelled(self) -> None:
        self._show_after_selection()
        self.log("已取消准星拾取")

    def _resolve_crosshair_target(self, x: Optional[int] = None, y: Optional[int] = None) -> Optional[int]:
        """解析松手位置下的窗口并附加，返回命中的 PID（失败为 None）。"""
        try:
            window = self.backend.window_at(x, y)
        except Exception as exc:
            self._show_after_selection()
            QMessageBox.critical(self, "准星解析失败", f"解析窗口所属进程时出错：{exc}")
            self.log(f"准星解析失败：{exc}")
            return None
        self._show_after_selection()
        if window is None:
            QMessageBox.information(
                self,
                "未命中窗口",
                "准星没有落在任何可见窗口上。\n请对准游戏窗口重试，或用下方列表选择进程。",
            )
            self.log("准星未命中可见窗口")
            return None
        self.log(
            f"准星命中窗口：{window.display_title} → {window.process_name}"
            f"（PID {window.pid}，{window.arch_label}）"
        )
        self.attach_pid(window.pid, window.display_title)
        return window.pid

    def detach_process(self) -> None:
        if self._scanning:
            self.cancel_scan()
        self.backend.detach()
        self.scanner = None
        self._auto_outcome = None
        self._attached_window_title = ""
        self._monitor = None
        self._monitor_results = []
        self.monitor_timer.stop()
        self.monitor_count_label.setText("未开始：首次扫描后自动进入监听，或点「未知值开始」")
        self._clear_result_table()
        for entry in self.book.entries:
            entry.locked = False
            entry.last_value = None
        self._reload_book_table()
        self._update_attach_state()
        self.log("已脱离进程")

    def _update_attach_state(self) -> None:
        attached = self.backend.is_attached
        self.attach_button.setEnabled(not attached)
        self.detach_button.setEnabled(attached)
        self.first_scan_button.setEnabled(attached)
        self.auto_scan_button.setEnabled(attached)
        self.continue_narrow_button.setEnabled(
            attached and self._auto_outcome is not None and bool(self._auto_outcome.candidates)
        )
        for button in (self.exact_button, self.increased_button, self.decreased_button, self.unchanged_button):
            button.setEnabled(attached)
        self.process_info.setText(f"已附加：{self.backend.describe()}" if attached else "未附加进程")
        if attached:
            self.scan_status.setText("可框选识别后「自动定位」，或手动填值后用「首次扫描」")
            self.setWindowTitle(f"游戏数据修改器（单机版） - {self.backend.describe()}")
        else:
            self.scan_status.setText("等待附加进程")
            self.setWindowTitle("游戏数据修改器（单机版）")
        self._update_monitor_ui()
        self._refresh_status_bar()

    # ================================================================== 扫描
    def _selected_value_type(self) -> ValueType:
        return ValueType(self.type_combo.currentData())

    def _parse_value_for_type(self, text: str, value_type: ValueType):
        result = parse_for_type(text, value_type)
        if result.value is None:
            return None
        try:
            return value_type.coerce(result.value)
        except ValueError:
            return None

    def start_first_scan(self) -> None:
        if not self.backend.is_attached:
            QMessageBox.information(self, "提示", "请先附加目标进程")
            return
        if self._scanning:
            return
        value_type = self._selected_value_type()
        text = self.first_value_edit.text().strip()
        if not text:
            QMessageBox.information(self, "提示", "请输入首次扫描值，或用框选取词自动填入")
            return
        value = self._parse_value_for_type(text, value_type)
        if value is None:
            QMessageBox.warning(self, "数值无效", f"「{text}」无法解析为 {value_type.label}")
            return

        scanner = Scanner(
            self.backend,
            value_type,
            chunk_size=2 * 1024 * 1024,
            max_threads=4,
            max_results=100_000,
        )
        self.scanner = scanner
        self._start_scan_worker(scanner, ScanMode.EXACT, value, first=True)
        self.log(f"开始首次扫描：{value_type.label} = {value}")

    def start_rescan(self, mode: ScanMode) -> None:
        if not self.backend.is_attached:
            QMessageBox.information(self, "提示", "请先附加目标进程")
            return
        if self._scanning:
            return
        if not self.scanner or not self.scanner.results:
            QMessageBox.information(self, "提示", "还没有扫描结果，请先执行首次扫描")
            return
        value_type = self._selected_value_type()
        if value_type is not self.scanner.value_type:
            QMessageBox.warning(
                self,
                "类型不匹配",
                f"当前结果来自 {self.scanner.value_type.label} 扫描，请把类型切回后再继续收窄。",
            )
            return
        value = None
        if mode is ScanMode.EXACT:
            text = self.rescan_value_edit.text().strip()
            if not text:
                QMessageBox.information(self, "提示", "精确值扫描需要填写数值")
                return
            value = self._parse_value_for_type(text, value_type)
            if value is None:
                QMessageBox.warning(self, "数值无效", f"「{text}」无法解析为 {value_type.label}")
                return
        self._start_scan_worker(self.scanner, mode, value, first=False)
        self.log(f"再次扫描：{mode.label}" + (f" = {value}" if value is not None else ""))

    def _start_scan_worker(self, scanner: Scanner, mode: ScanMode, value, *, first: bool) -> None:
        worker = ScanWorker(scanner, scanner.value_type, mode, value, self)
        scanner.set_progress(worker.progress.emit)
        worker.progress.connect(self._on_scan_progress, Qt.QueuedConnection)
        worker.completed.connect(self._on_scan_completed, Qt.QueuedConnection)
        worker.failed.connect(self._on_scan_failed, Qt.QueuedConnection)
        worker.finished.connect(self._on_scan_finished, Qt.QueuedConnection)
        self._scan_worker = worker
        self._set_scanning(True)
        worker.start()

    def _set_scanning(self, scanning: bool) -> None:
        self._scanning = scanning
        self.cancel_button.setEnabled(scanning)
        attached = self.backend.is_attached
        self.first_scan_button.setEnabled(not scanning and attached)
        self.auto_scan_button.setEnabled(not scanning and attached)
        self.continue_narrow_button.setEnabled(
            not scanning
            and attached
            and self._auto_outcome is not None
            and bool(self._auto_outcome.candidates)
        )
        for button in (self.exact_button, self.increased_button, self.decreased_button, self.unchanged_button):
            button.setEnabled(not scanning and attached)
        self._update_monitor_ui()
        self.progress.setValue(0 if scanning else self.progress.value())
        if scanning:
            self.scan_status.setText("正在扫描…")

    def _on_scan_progress(self, progress) -> None:
        self.progress.setValue(progress.percent)
        self.scan_status.setText(
            f"{'扫描中' if progress.scanning else '完成'}：已扫描 {format_bytes(progress.scanned)} / "
            f"{format_bytes(progress.total)}，命中 {progress.found} 个"
        )

    def _on_scan_completed(self, results: list, limit: bool) -> None:
        self._fill_result_table(results)
        self.progress.setValue(100)
        self.scan_status.setText(f"扫描完成：{len(results)} 个候选地址")
        self.log(f"扫描完成，候选地址 {len(results)} 个")
        if not results:
            self.scan_status.setText("未找到匹配值：可换数值类型重试，或该数值经过加密")
            self.log(
                "未找到匹配值：请确认数值类型（金币常见 int32，血量常见 float/double）；"
                "加密数值或指针链请用「手动地址 / 偏移链」入口"
            )
        if self.scanner and self.scanner.last_cancelled:
            self.log("扫描已取消（保留已扫描到的部分结果）")
        if limit:
            self.log("注意：结果数量达到上限，已提前停止；建议用更精确的初始数值")
        if results and not (self.scanner and self.scanner.last_cancelled):
            value_type = getattr(self.scanner, "value_type", self._selected_value_type())
            self.start_change_monitor(
                ChangeMonitor.from_results(self.backend, value_type, results)
            )

    # ================================================================== 变化监听
    def start_change_monitor(self, monitor: ChangeMonitor) -> None:
        self._monitor = monitor
        self._monitor_results = []
        self.monitor_timer.start()
        self._update_monitor_ui()
        self.monitor_count_label.setText(f"监听中：{monitor.count} 个候选（只重读这些地址）")
        self.monitor_last_label.setText("最近变化：等待游戏内数值变化…")
        self.log(
            f"进入变化监听：{monitor.count} 个候选；回游戏改变数值后点「变大了 / 变小了 / 没变 / 自动方向」"
        )

    def _update_monitor_ui(self) -> None:
        attached = self.backend.is_attached
        active = self._monitor is not None and self._monitor.count > 0
        for button in (
            self.monitor_increase_button,
            self.monitor_decrease_button,
            self.monitor_same_button,
            self.monitor_auto_button,
        ):
            button.setEnabled(attached and active and not self._scanning)
        self.monitor_stop_button.setEnabled(attached and active)
        self.unknown_button.setEnabled(attached and not self._scanning)
        self.monitor_stable_button.setEnabled(
            attached and not self._scanning and bool(self._current_results)
        )

    def _peek_monitor(self) -> None:
        monitor = self._monitor
        if monitor is None or self._scanning or not self.backend.is_attached:
            return
        changed = monitor.peek()
        if changed:
            latest = changed[-1]
            self.monitor_last_label.setText(
                f"最近变化：{format_address(latest.address)}  {latest.old_value} → {latest.new_value}"
                f"（共 {len(changed)} 个变化）"
            )

    def apply_monitor_filter(self, mode: ChangeMode) -> None:
        monitor = self._monitor
        if monitor is None:
            QMessageBox.information(self, "提示", "还没有监听候选：请先首次扫描或「未知初始值开始」")
            return
        if self._scanning:
            return
        result = monitor.filter(mode)
        self._monitor_results = [
            ScanResult(address=address, value=value, value_type=monitor.value_type)
            for address, value in monitor.candidates
        ]
        self.monitor_count_label.setText(
            f"监听中：{monitor.count} 个候选（本轮 {result.before_count} → {result.after_count}）"
        )
        if result.changed:
            latest = result.changed[-1]
            self.monitor_last_label.setText(
                f"最近变化：{format_address(latest.address)}  {latest.old_value} → {latest.new_value}"
            )
        self.log(result.message)
        if result.after_count == 0:
            QMessageBox.information(
                self,
                "候选已清零",
                "没有候选符合这次变化。可能选错了过滤方向，或该数值不是这个类型；"
                "可换类型重新首扫，或使用「未知初始值开始」。",
            )
            self._update_monitor_ui()
            return

        config = self.app_config.auto_config()
        if len(self._monitor_results) <= max(50, config.stop_threshold):
            scan_config = AutoScanConfig(
                types=(monitor.value_type,),
                stop_threshold=config.stop_threshold,
                strict_filters=True,
                sample_rounds=3,
            )
            ranked = rank_candidates(self.backend, self._monitor_results, scan_config)
            self._fill_result_table(ranked)
            self.scan_status.setText(
                f"变化收窄：{len(self._monitor_results)} 个候选，已按可写页 / 采样 / 数组特征排序"
            )
            self.log(f"变化收窄后剩余 {len(self._monitor_results)} 个候选，已评分排序（只对剩余项打分）")
        else:
            self.scan_status.setText(f"变化收窄：仍有 {len(self._monitor_results)} 个候选，继续按变化过滤")
            self.log(f"变化收窄后仍有 {len(self._monitor_results)} 个候选，先不评分，继续过滤")
        self._update_monitor_ui()

    def stop_change_monitor(self) -> None:
        self.monitor_timer.stop()
        count = self._monitor.count if self._monitor else 0
        self._monitor = None
        self.monitor_count_label.setText(f"监听已停止（停止前 {count} 个候选）")
        self.monitor_last_label.setText("最近变化：-")
        self._update_monitor_ui()
        self.log("已停止变化监听")

    def start_unknown_monitor(self) -> None:
        if not self.backend.is_attached:
            QMessageBox.information(self, "提示", "请先附加目标进程")
            return
        if self._scanning:
            return
        value_type = self._selected_value_type()
        worker = UnknownScanWorker(self.backend, value_type, pool_limit=50_000, parent=self)
        worker.completed.connect(self._on_unknown_completed, Qt.QueuedConnection)
        worker.failed.connect(self._on_unknown_failed, Qt.QueuedConnection)
        worker.finished.connect(self._on_unknown_finished, Qt.QueuedConnection)
        self._unknown_worker = worker
        self.progress.setRange(0, 0)
        self.scan_status.setText("未知初始值：正在采集可读内存中的对齐数值…")
        self._set_scanning(True)
        self.log(f"未知初始值开始：类型 {value_type.value}，采集上限 50000 个地址")
        worker.start()

    def _on_unknown_completed(self, monitor: ChangeMonitor) -> None:
        self.progress.setRange(0, 100)
        self.progress.setValue(100)
        if monitor.count == 0:
            QMessageBox.information(self, "没有采集到候选", "目标进程没有可读内存或类型大小异常")
            return
        self.start_change_monitor(monitor)

    def _on_unknown_failed(self, message: str) -> None:
        self.progress.setRange(0, 100)
        self.progress.setValue(0)
        self.scan_status.setText(f"未知值采集失败：{message}")
        self.log(f"未知值采集失败：{message}")

    def _on_unknown_finished(self) -> None:
        self._set_scanning(False)
        worker = self._unknown_worker
        self._unknown_worker = None
        if worker is not None:
            worker.deleteLater()

    # ================================================================== 稳定地址 / 档案
    def generate_stable_from_result(self) -> None:
        row = self.result_table.currentRow()
        if row < 0 or row >= len(self._current_results):
            QMessageBox.information(self, "提示", "请先在结果表里选中一个地址")
            return
        item = self._current_results[row]
        self.generate_stable_address(item.address, item.value_type, "稳定地址")

    def generate_stable_address(self, address: int, value_type: ValueType, default_name: str) -> None:
        if not self.backend.is_attached:
            QMessageBox.information(self, "提示", "请先附加目标进程")
            return
        try:
            session = self.backend.create_write_watch([address])
            session.start()
        except Exception as exc:
            QMessageBox.warning(
                self,
                "无法设置写入断点",
                f"{exc}\n\n当前后端可能不支持硬件断点（Linux 模拟后端支持模拟写入事件）。",
            )
            return

        dialog = QProgressDialog(
            f"已对 {format_address(address)} 设置写入断点。\n请回到游戏改变这个数值（最多等待 15 秒）…",
            "取消",
            0,
            0,
            self,
        )
        dialog.setWindowTitle("等待写入断点命中")
        dialog.setWindowModality(Qt.NonModal)
        dialog.setMinimumDuration(0)
        dialog.show()
        events = []
        deadline = time.monotonic() + 15.0
        try:
            while time.monotonic() < deadline:
                QApplication.processEvents()
                events = session.poll()
                if events or dialog.wasCanceled():
                    break
                time.sleep(0.05)
        finally:
            session.stop()
            dialog.close()

        if not events:
            QMessageBox.information(
                self,
                "没有捕获到写入",
                "15 秒内没有检测到该地址被写入。请确认在游戏里真的改变了数值，或该地址不是真实数据。",
            )
            return
        event = events[0]
        instruction = find_write_instruction_before(
            self.backend,
            event.instruction_address,
            is_64=(getattr(self.backend.process, "arch", "x64") != "x86"),
        )
        if instruction is None:
            QMessageBox.warning(self, "反解失败", "捕获到写入，但无法解码写入指令（可能是不支持的指令形式）")
            self.log(f"断点命中 0x{event.instruction_address:X}，但无法解码指令")
            return
        modules = self.backend.modules()
        if not modules:
            QMessageBox.warning(self, "反解失败", "没有拿到模块列表，无法把指针链终点换算成模块 + 偏移")
            return
        stable = build_stable_address(self.backend, event, instruction, modules, value_type)
        if stable is None:
            QMessageBox.warning(
                self,
                "反解失败",
                "没有找到指向模块静态地址的指针链（可能层级超过 3、使用索引寄存器，或指针在未扫描区域内）。",
            )
            self.log(f"断点命中，但指针链未回溯到模块：{instruction.text}")
            return
        self.log(
            f"稳定地址反解成功：{stable.instruction_text}；{stable.describe_chain()}；表达式 {stable.expression}"
        )
        self._show_stable_dialog(stable, default_name)

    def _show_stable_dialog(self, stable, default_name: str) -> None:
        dialog = StableAddressDialog(stable, default_name, self)
        if dialog.exec() != QDialog.Accepted:
            return
        process_name = self.backend.process.name if self.backend.process else ""
        profile = GameProfile.from_stable(
            stable,
            dialog.entry_name,
            process_name,
            note="来自写入断点反解（模拟后端时指令与寄存器为模拟值）",
        )
        try:
            path = save_profile(profile)
        except Exception as exc:
            QMessageBox.warning(self, "保存失败", str(exc))
            return
        self.log(f"游戏档案已保存：{path}（{profile.expression}）")
        QMessageBox.information(
            self,
            "档案已保存",
            f"已保存到：\n{path}\n\n下次启动可用「工具 → 加载游戏档案…」直接重算地址。",
        )

    def load_profile_object(self, profile: GameProfile) -> bool:
        if not self.backend.is_attached:
            QMessageBox.information(self, "提示", "请先附加目标进程")
            return False
        modules = self.backend.modules()
        address = profile.resolve(self.backend, modules)
        if address is None:
            QMessageBox.warning(
                self,
                "档案无法命中",
                f"模块 {profile.module} 未加载，或指针链读取失败；请确认进程正确、模块基址已变化后偏移仍有效。",
            )
            return False
        try:
            value = profile.value_type.decode(self.backend.read(address, profile.value_type.size))
        except Exception as exc:
            QMessageBox.warning(self, "档案读取失败", str(exc))
            return False
        try:
            entry = self.book.add_from_scan(profile.name, address, profile.value_type, value)
        except ValueError as exc:
            QMessageBox.warning(self, "无法加入地址簿", str(exc))
            return False
        entry.note = f"游戏档案：{profile.expression}；{profile.note}"
        entry.lock_value = value
        self._reload_book_table()
        self.log(f"已从档案加载：{profile.name} @ {format_address(address)}（{profile.expression}）")
        return True

    def load_game_profile(self) -> None:
        profiles = list_profiles()
        if not profiles:
            QMessageBox.information(
                self,
                "没有游戏档案",
                "还没有保存过档案。可先对候选地址「生成稳定地址」，命名保存后再来加载。",
            )
            return
        labels = [
            f"{profile.name}｜{profile.process_name or '未知进程'}｜{profile.module}+0x{profile.module_offset:X}｜{profile.value_type.value}"
            for profile in profiles
        ]
        choice, ok = QInputDialog.getItem(self, "加载游戏档案", "选择档案：", labels, 0, False)
        if not ok:
            return
        index = labels.index(choice)
        self.load_profile_object(profiles[index])

    def _on_scan_failed(self, message: str) -> None:
        self.scan_status.setText(f"扫描失败：{message}")
        self.log(f"扫描失败：{message}")
        if "取消" not in message:
            QMessageBox.warning(self, "扫描失败", message)

    def _on_scan_finished(self) -> None:
        self._set_scanning(False)
        worker = self._scan_worker
        self._scan_worker = None
        if worker:
            worker.deleteLater()

    def cancel_scan(self) -> None:
        if self._auto_worker is not None and self._auto_worker.isRunning():
            self._auto_worker.cancel()
            self.log("已请求取消自动定位")
            return
        if self.scanner and self._scanning:
            self.scanner.cancel()
            self.log("已请求取消扫描")

    # ================================================================== 自动定位
    def open_settings(self) -> None:
        dialog = SettingsDialog(self.app_config, config_path(), self)
        if dialog.exec() != QDialog.Accepted:
            return
        config = dialog.result_config
        if config is None:
            return
        self.app_config = config
        try:
            path = save_config(config)
            self.log(f"设置已保存：{path}（API Key 为明文，请勿分享该文件）")
        except Exception as exc:
            QMessageBox.warning(self, "保存失败", str(exc))
            self.log(f"保存设置失败：{exc}")

    def _make_llm_client(self) -> Optional[LlmClient]:
        llm = self.app_config.llm
        if not llm.enabled:
            return None
        if not llm.ready():
            self.log("AI 辅助已启用但 Base URL / 模型为空，本次使用规则排序")
            return None
        self.log("AI 辅助已启用：只发送进程名、窗口标题、OCR 文本和候选摘要，不发送内存原文")
        return LlmClient(llm)

    def start_auto_scan_from_input(self) -> None:
        text = self.first_value_edit.text().strip()
        if not text:
            QMessageBox.information(self, "提示", "请先框选取词，或在「首次值」里填写数值")
            return
        parsed = parse_for_type(text, ValueType.DOUBLE)
        if parsed.value is None:
            QMessageBox.warning(self, "数值无效", f"「{text}」无法解析为数值")
            return
        self.start_auto_scan(parsed.value, ocr_text=self._last_ocr_text)

    def start_auto_scan(self, value, *, ocr_text: str = "") -> None:
        if not self.backend.is_attached:
            QMessageBox.information(self, "提示", "请先附加目标进程")
            return
        if self._scanning:
            QMessageBox.information(self, "提示", "扫描进行中，请先取消")
            return
        engine = AutoScanEngine(self.backend, self.app_config.auto_config())
        process = self.backend.process
        worker = AutoScanWorker(
            engine,
            value,
            ocr_text=ocr_text,
            process_name=process.name if process else "",
            window_title=self._attached_window_title,
            llm_client=self._make_llm_client(),
            parent=self,
        )
        engine.set_progress(worker.progress.emit)
        worker.progress.connect(self._on_auto_progress, Qt.QueuedConnection)
        worker.completed.connect(self._on_auto_scan_completed, Qt.QueuedConnection)
        worker.failed.connect(self._on_auto_scan_failed, Qt.QueuedConnection)
        worker.finished.connect(self._on_auto_worker_finished, Qt.QueuedConnection)
        self._auto_engine = engine
        self._auto_worker = worker
        self._auto_outcome = None
        self._last_ocr_text = ocr_text
        self._update_attach_state()
        self._set_scanning(True)
        self.scan_status.setText("自动定位：准备扫描…")
        order = " → ".join(value_type.value for value_type in self.app_config.value_types())
        self.log(f"开始自动定位：原始值 {value}，类型顺序 {order}")
        worker.start()

    def _on_auto_progress(self, progress) -> None:
        self.progress.setValue(progress.percent)
        self.scan_status.setText(progress.message)

    def _on_auto_scan_failed(self, message: str) -> None:
        self.scan_status.setText(f"自动定位失败：{message}")
        self.log(f"自动定位失败：{message}")
        QMessageBox.warning(self, "自动定位失败", message)

    def _on_auto_worker_finished(self) -> None:
        self._set_scanning(False)
        worker = self._auto_worker
        engine = self._auto_engine
        self._auto_worker = None
        self._auto_engine = None
        if engine is not None and engine.cancelled:
            self.scan_status.setText("自动定位已取消")
            self.log("自动定位已取消")
        if worker is not None:
            worker.deleteLater()

    def _on_auto_scan_completed(self, outcome: AutoScanOutcome) -> None:
        self.progress.setValue(100)
        counts = "；".join(f"{value_type.value} {count}" for value_type, count in outcome.type_counts)
        used = outcome.used_type.value if outcome.used_type else "无"
        self.log(f"自动定位完成：{counts}｜采用 {used}")
        for note in outcome.notes:
            self.log(note)
        if outcome.llm is not None:
            self.log(outcome.llm.describe())
        elif outcome.llm_error:
            self.log(f"AI 建议不可用（已按规则排序）：{outcome.llm_error}")
        if not outcome.candidates:
            self._auto_outcome = None
            self._update_attach_state()
            self.scan_status.setText("自动定位：没有候选地址")
            QMessageBox.information(
                self,
                "没有候选",
                "没有找到匹配的地址。\n可能数值经过加密 / 缩放，或类型不在自动扫描范围内；"
                "可以换用「手动地址 / 偏移链」或调整设置里的类型。",
            )
            return
        self._auto_outcome = outcome
        if outcome.used_type is not None and outcome.candidates:
            monitor_results = [
                ScanResult(address=item.address, value=item.value, value_type=item.value_type)
                for item in outcome.candidates
            ]
            self.start_change_monitor(
                ChangeMonitor.from_results(self.backend, outcome.used_type, monitor_results)
            )
        self._update_attach_state()
        self.scan_status.setText(f"自动定位完成：{outcome.total_found} 个候选，已按评分排序")
        self._show_candidates(outcome)

    def _show_candidates(self, outcome: AutoScanOutcome) -> None:
        fallback = f"数值{len(self.book) + 1}"
        default_name = suggest_entry_name(outcome.ocr_text or self._last_ocr_text, fallback)
        dialog = CandidateDialog(outcome, default_name, outcome.ocr_text, self)
        if dialog.exec() != QDialog.Accepted:
            self.log("已取消自动定位结果")
            return
        candidate = dialog.selected_candidate()
        if getattr(dialog, "wants_stable", False):
            if candidate is not None:
                self.generate_stable_address(candidate.address, candidate.value_type, dialog.entry_name)
            return
        if dialog.wants_narrow:
            QMessageBox.information(
                self,
                "继续收窄",
                "请回到游戏改变这个数值（例如捡金币），然后点主界面的「继续收窄（自动）」。",
            )
            self.log("已进入收窄等待：回游戏改变数值后点「继续收窄（自动）」")
            return
        candidate = dialog.selected_candidate()
        if candidate is None:
            return
        try:
            entry = self.book.add_from_scan(
                dialog.entry_name,
                candidate.address,
                candidate.value_type,
                candidate.value,
            )
        except ValueError as exc:
            QMessageBox.warning(self, "无法添加", str(exc))
            return
        entry.note = (
            f"OCR：{outcome.ocr_text or '（无）'}；原始值：{outcome.value}；"
            f"候选当前值：{candidate.value}；评分：{candidate.score}（{candidate.reason_text()}）"
        )
        entry.lock_value = candidate.value
        self._reload_book_table()
        self.refresh_book_values()
        self.log(
            f"已写入地址簿：{entry.name} @ {candidate.hex_address}"
            f"（{candidate.value_type.value} = {candidate.display_value()}，评分 {candidate.score}）"
        )

    def continue_auto_narrow(self) -> None:
        if not self.backend.is_attached:
            QMessageBox.information(self, "提示", "请先附加目标进程")
            return
        if self._scanning:
            return
        outcome = self._auto_outcome
        if outcome is None or not outcome.candidates:
            QMessageBox.information(self, "提示", "还没有自动定位候选，请先执行一次自动定位")
            return
        refined = refine_candidates(self.backend, outcome.candidates, sample_delay=0.01)
        if not refined.kept:
            self.log(f"继续收窄失败：{refined.message}")
            QMessageBox.information(
                self,
                "未检测到变化",
                refined.message or "候选值没有变化，请回游戏改变数值后再试",
            )
            return
        results = [
            ScanResult(address=item.address, value=item.value, value_type=item.value_type)
            for item in refined.kept
        ]
        config = self.app_config.auto_config()
        ranked = rank_candidates(self.backend, results, config)
        updated = AutoScanOutcome(
            value=outcome.value,
            used_type=outcome.used_type,
            candidates=ranked[: config.display_limit],
            total_found=len(refined.kept),
            type_counts=[(outcome.used_type, len(refined.kept))] if outcome.used_type else [],
            oversized=len(refined.kept) > config.stop_threshold,
            notes=[f"继续收窄：保留 {len(refined.kept)} 个变化地址（原 {len(outcome.candidates)} 个）"],
            ocr_text=outcome.ocr_text or self._last_ocr_text,
            llm=outcome.llm,
            llm_error=outcome.llm_error,
        )
        self._auto_outcome = updated
        self._update_attach_state()
        self.scan_status.setText(f"继续收窄：剩 {len(refined.kept)} 个候选")
        self.log(f"继续收窄：{refined.changed} 个变化，{refined.unchanged} 个未变，{refined.failed} 个读取失败")
        self._show_candidates(updated)

    def _fill_result_table(self, results: list) -> None:
        table = self.result_table
        table.setRowCount(0)
        shown = results[:RESULT_DISPLAY_LIMIT]
        table.setRowCount(len(shown))
        for row, result in enumerate(shown):
            table.setItem(row, 0, QTableWidgetItem(format_address(result.address)))
            table.setItem(row, 1, QTableWidgetItem(result.value_type.label))
            table.setItem(row, 2, QTableWidgetItem(result.display_value()))
        total = len(results)
        self._current_results = list(shown)
        self._update_monitor_ui()
        if total > len(shown):
            self.result_label.setText(f"结果 {total} 个（仅显示前 {len(shown)} 个）")
        else:
            self.result_label.setText(f"结果 {total} 个")

    def _clear_result_table(self) -> None:
        self.result_table.setRowCount(0)
        self.result_label.setText("尚无结果")
        self.progress.setValue(0)

    def clear_scan_results(self) -> None:
        if self._scanning:
            self.cancel_scan()
        self.scanner = None
        if self._monitor is not None:
            self.stop_change_monitor()
        self._current_results = []
        self._monitor_results = []
        self._clear_result_table()
        self.scan_status.setText("扫描结果已清空")
        self.log("已清空扫描结果")

    def refresh_result_values(self) -> None:
        if not self.backend.is_attached or not self.scanner or not self.scanner.results:
            return
        if self._scanning:
            return
        results = self.scanner.results
        type_ = self.scanner.value_type
        count = min(len(results), RESULT_DISPLAY_LIMIT, VALUE_REFRESH_LIMIT)
        errors = 0
        for row in range(count):
            result = results[row]
            try:
                value = read_value(self.backend, result.address, type_)
                text = type_.format_value(value)
            except Exception:
                text = "读取失败"
                errors += 1
            item = self.result_table.item(row, 2)
            if item is not None:
                item.setText(text)
        if errors:
            self.log(f"刷新结果值时 {errors} 个地址读取失败（进程可能已退出或内存被释放）")

    def add_result_to_book(self) -> None:
        if not self._current_results:
            QMessageBox.information(self, "提示", "请先执行扫描或变化收窄")
            return
        row = self.result_table.currentRow()
        if row < 0 or row >= len(self._current_results):
            QMessageBox.information(self, "提示", "请先选中一条扫描结果")
            return
        result = self._current_results[row]
        default_name = f"数值{len(self.book) + 1}"
        name, ok = QInputDialog.getText(self, "加入地址簿", "给这个地址起个名字（如「金币」）：", text=default_name)
        if not ok:
            return
        name = name.strip() or default_name
        try:
            entry = self.book.add_from_scan(name, result.address, result.value_type, result.value)
        except ValueError as exc:
            QMessageBox.warning(self, "无法添加", str(exc))
            return
        entry.lock_value = result.value
        self._reload_book_table()
        self.log(f"已加入地址簿：{name} @ {format_address(result.address)}")

    # ================================================================== 地址簿
    def _reload_book_table(self) -> None:
        entries = self.book.entries
        table = self.book_table
        self._loading_book = True
        try:
            table.setRowCount(len(entries))
            for row, entry in enumerate(entries):
                name_item = QTableWidgetItem(entry.name)
                name_item.setData(Qt.UserRole, entry.uid)
                address_text = entry.chain_text if entry.is_pointer_chain else format_address(entry.address)
                type_item = QTableWidgetItem(entry.value_type.value)
                address_item = QTableWidgetItem(address_text)
                address_item.setToolTip("指针链，需要附加进程解析" if entry.is_pointer_chain else "")
                value_item = QTableWidgetItem(entry.display_value())
                lock_item = QTableWidgetItem("已锁定" if entry.locked else "")
                if entry.locked and entry.lock_value is not None:
                    lock_item.setToolTip(f"锁定值：{entry.value_type.format_value(entry.lock_value)}")
                note_item = QTableWidgetItem(entry.last_error or entry.note)
                note_item.setToolTip(entry.last_error or entry.note)
                table.setItem(row, 0, name_item)
                table.setItem(row, 1, type_item)
                table.setItem(row, 2, address_item)
                table.setItem(row, 3, value_item)
                table.setItem(row, 4, lock_item)
                table.setItem(row, 5, note_item)
        finally:
            self._loading_book = False

    def _on_book_item_changed(self, item: QTableWidgetItem) -> None:
        if self._loading_book or item.column() != 0:
            return
        uid = None
        name_item = self.book_table.item(item.row(), 0)
        if name_item is not None:
            uid = name_item.data(Qt.UserRole)
        entry = self.book.get(uid) if uid else None
        if entry is None:
            return
        new_name = item.text().strip() or entry.name
        if new_name != entry.name:
            entry.name = new_name
            self.log(f"地址簿重命名：{new_name}")

    def _selected_entry(self) -> Optional[AddressEntry]:
        row = self.book_table.currentRow()
        if row < 0:
            return None
        item = self.book_table.item(row, 0)
        if item is None:
            return None
        return self.book.get(item.data(Qt.UserRole))

    def refresh_book_values(self) -> None:
        if not self.backend.is_attached:
            return
        self.book.refresh(self.backend, self.backend.pointer_size)
        self._update_book_values()

    def _update_book_values(self) -> None:
        entries = self.book.entries
        table = self.book_table
        if table.rowCount() != len(entries):
            self._reload_book_table()
            return
        self._loading_book = True
        try:
            for row, entry in enumerate(entries):
                value_item = table.item(row, 3)
                if value_item is not None:
                    value_item.setText(entry.display_value())
                lock_item = table.item(row, 4)
                if lock_item is not None:
                    lock_item.setText("已锁定" if entry.locked else "")
                    if entry.locked and entry.lock_value is not None:
                        lock_item.setToolTip(f"锁定值：{entry.value_type.format_value(entry.lock_value)}")
                    else:
                        lock_item.setToolTip("")
                note_item = table.item(row, 5)
                if note_item is not None:
                    note_item.setText(entry.last_error or entry.note)
                    note_item.setToolTip(entry.last_error or entry.note)
        finally:
            self._loading_book = False

    def write_selected_entry(self) -> None:
        if not self.backend.is_attached:
            QMessageBox.information(self, "提示", "请先附加进程")
            return
        entry = self._selected_entry()
        if entry is None:
            QMessageBox.information(self, "提示", "请先在地址簿中选择一项")
            return
        text = self.write_value_edit.text().strip()
        if not text:
            QMessageBox.information(self, "提示", "请输入要写入的数值")
            return
        parsed = parse_for_type(text, entry.value_type)
        if parsed.value is None:
            QMessageBox.warning(self, "数值无效", f"「{text}」无法解析为 {entry.value_type.label}")
            return
        try:
            address = entry.target_address(self.backend, self.backend.pointer_size)
            written = write_value(self.backend, address, entry.value_type, parsed.value)
        except Exception as exc:
            QMessageBox.critical(self, "写入失败", str(exc))
            self.log(f"写入 {entry.name} 失败：{exc}")
            return
        entry.last_value = written
        entry.last_error = ""
        self._update_book_values()
        self.log(f"写入成功：{entry.name} @ {format_address(address)} = {entry.value_type.format_value(written)}")

    def lock_selected_entry(self) -> None:
        entry = self._selected_entry()
        if entry is None:
            QMessageBox.information(self, "提示", "请先在地址簿中选择一项")
            return
        text = self.write_value_edit.text().strip()
        value = None
        if text:
            parsed = parse_for_type(text, entry.value_type)
            if parsed.value is None:
                QMessageBox.warning(self, "数值无效", f"「{text}」无法解析为 {entry.value_type.label}")
                return
            value = entry.value_type.coerce(parsed.value)
        if value is None:
            if entry.last_value is not None:
                value = entry.last_value
            elif self.backend.is_attached:
                try:
                    address = entry.target_address(self.backend, self.backend.pointer_size)
                    value = read_value(self.backend, address, entry.value_type)
                except Exception as exc:
                    QMessageBox.critical(self, "无法锁定", str(exc))
                    return
        if value is None:
            QMessageBox.information(self, "提示", "没有可用的锁定值，请先在「新值」里填写")
            return
        entry.lock_value = value
        entry.locked = True
        entry.last_error = ""
        self._update_book_values()
        self.log(f"已锁定：{entry.name} = {entry.value_type.format_value(value)}（每 250ms 写回）")

    def unlock_selected_entry(self) -> None:
        entry = self._selected_entry()
        if entry is None:
            QMessageBox.information(self, "提示", "请先在地址簿中选择一项")
            return
        entry.locked = False
        entry.last_error = ""
        self._update_book_values()
        self.log(f"已解锁：{entry.name}")

    def remove_book_entry(self) -> None:
        entry = self._selected_entry()
        if entry is None:
            QMessageBox.information(self, "提示", "请先在地址簿中选择一项")
            return
        self.book.remove(entry.uid)
        self._reload_book_table()
        self.log(f"已从地址簿删除：{entry.name}")

    def clear_address_book(self) -> None:
        if len(self.book) == 0:
            return
        answer = QMessageBox.question(self, "确认", "确定清空地址簿吗？", QMessageBox.Yes | QMessageBox.No)
        if answer != QMessageBox.Yes:
            return
        self.book.clear()
        self._reload_book_table()
        self.log("地址簿已清空")

    def add_manual_address(self) -> None:
        dialog = ManualAddressDialog(self.backend, self._selected_value_type(), self)
        if dialog.exec() != QDialog.Accepted or dialog.entry is None:
            return
        try:
            entry = self.book.add(dialog.entry)
        except ValueError as exc:
            QMessageBox.warning(self, "无法添加", str(exc))
            return
        self._reload_book_table()
        self.refresh_book_values()
        text = entry.chain_text or format_address(entry.address)
        self.log(f"手动添加地址：{entry.name} @ {text}")

    # ================================================================== 定时刷新
    def _on_lock_tick(self) -> None:
        if not self.backend.is_attached or not any(entry.locked for entry in self.book.entries):
            return
        for status in self.lock_manager.tick():
            if status.ok:
                self._lock_error_logged.discard(status.uid)
            elif status.uid not in self._lock_error_logged:
                self._lock_error_logged.add(status.uid)
                self.log(f"锁定写回失败：{status.name} - {status.message}")
        self._update_book_values()

    def _on_refresh_tick(self) -> None:
        if not self.backend.is_attached:
            return
        if not self.book.entries and not (self.scanner and self.scanner.results):
            return
        if not self._scanning:
            self.refresh_book_values()
            self.refresh_result_values()

    # ================================================================== 取词
    def _engine_ready(self, engine: OcrEngine) -> bool:
        try:
            return engine.available()
        except Exception:
            return False

    def _resolved_engine(self) -> Optional[OcrEngine]:
        """按当前选择解析 OCR 引擎（带缓存，避免反复探测依赖）。"""
        if self._ocr_engine_cache is not None:
            return self._ocr_engine_cache
        key = self.ocr_combo.currentData() if hasattr(self, "ocr_combo") else None
        try:
            engine = create_engine(key or None)
        except Exception:
            engine = None
        self._ocr_engine_cache = engine
        return engine

    def _on_ocr_engine_changed(self, _index: int) -> None:
        self._ocr_engine_cache = None
        self._refresh_status_bar()

    def _current_engine(self) -> Optional[OcrEngine]:
        engine = self._resolved_engine()
        if engine is None or not self._engine_ready(engine):
            QMessageBox.warning(
                self,
                "OCR 不可用",
                "没有可用的 OCR 引擎。\n请安装 winsdk（Windows 原生 OCR）或 Tesseract，"
                "或确认已安装 Pillow 以使用内置数字模板。",
            )
            return None
        return engine

    def start_selection(self) -> None:
        if self._selector.active:
            return
        if not self.backend.is_attached:
            self.log("提示：当前未附加进程，取词仍可进行，但无法扫描")
        self.hide()
        # 带上下文对象，窗口销毁后定时器不会回调到已释放的对象
        QTimer.singleShot(120, self, self._selector.start)

    def _on_region_selected(self, rect: QRect) -> None:
        # 先截图，再把主窗口显示出来，避免主窗口遮挡游戏画面被截进去
        QTimer.singleShot(120, self, lambda: self._capture_and_ocr(rect))

    def _on_selection_cancelled(self) -> None:
        self.show()
        self.log("已取消框选取词")

    def _capture_and_ocr(self, rect: QRect) -> None:
        try:
            image = capture_rect(rect)
        except Exception as exc:
            self._show_after_selection()
            self.log(f"截图失败：{exc}")
            QMessageBox.warning(self, "截图失败", f"截图时发生异常：{exc}")
            return
        self._show_after_selection()
        if image.isNull():
            QMessageBox.warning(self, "截图失败", "未能截取所选区域，请重试")
            return
        # QImage -> PIL 必须在主线程完成，工作线程只接收纯 Python 对象
        try:
            pil_image = qimage_to_pil(image)
        except Exception as exc:
            self.log(f"截图转换失败：{exc}")
            QMessageBox.warning(self, "截图转换失败", str(exc))
            return
        self._start_ocr(pil_image)

    def _show_after_selection(self) -> None:
        self.show()
        if self.isMinimized():
            self.showNormal()
        self.raise_()
        self.activateWindow()

    def _start_ocr(self, pil_image) -> None:
        """在主线程准备引擎和线程，子线程只做 OCR 计算。"""
        engine = self._current_engine()
        if engine is None:
            return
        value_type = self._selected_value_type()
        self.capture_button.setEnabled(False)
        worker = OcrWorker(pil_image, engine, prefer_float=value_type.is_float, parent=self)
        # 显式 QueuedConnection：识别结果回到主线程再创建对话框
        worker.completed.connect(self._on_ocr_completed, Qt.QueuedConnection)
        worker.failed.connect(self._on_ocr_failed, Qt.QueuedConnection)
        worker.finished.connect(self._on_ocr_finished, Qt.QueuedConnection)
        self._ocr_worker = worker
        self.statusBar().showMessage("正在识别截图…")
        self.log(f"开始 OCR：引擎 {engine.label}，截图 {getattr(pil_image, 'size', '未知')}")
        worker.start()

    def _on_ocr_completed(self, readout, pil_image) -> None:
        self.statusBar().clearMessage()
        value_type = self._selected_value_type()
        dialog = ConfirmOcrDialog(readout, pil_image, value_type, self)
        if dialog.exec() != QDialog.Accepted:
            self.log("已取消 OCR 结果确认")
            return
        self.first_value_edit.setText(dialog.value_text)
        self._last_ocr_text = readout.text or ""
        self.log(f"OCR 取词：{readout.text!r} -> {dialog.value_text}")
        if getattr(dialog, "wants_auto", False):
            parsed = parse_for_type(dialog.value_text, ValueType.DOUBLE)
            if parsed.value is None:
                QMessageBox.warning(self, "数值无效", f"「{dialog.value_text}」无法解析为数值")
                return
            self.start_auto_scan(parsed.value, ocr_text=readout.text or "")
            return
        if dialog.wants_scan:
            self.start_first_scan()

    def _on_ocr_failed(self, message: str) -> None:
        self.statusBar().clearMessage()
        self.log(f"OCR 失败：{message}")
        QMessageBox.warning(self, "OCR 失败", message)

    def _on_ocr_finished(self) -> None:
        self.capture_button.setEnabled(True)
        worker = self._ocr_worker
        self._ocr_worker = None
        if worker:
            worker.deleteLater()

    # ================================================================== 状态 / 帮助
    def _refresh_status_bar(self) -> None:
        self.status_backend.setText(f"后端：{self.backend.label}")
        if self.backend.is_attached:
            self.status_attach.setText(
                f"已附加：{self.backend.describe()} | 指针 {self.backend.pointer_size} 字节"
            )
        else:
            self.status_attach.setText("未附加进程")
        engine = self._resolved_engine()
        if engine is None:
            self.status_ocr.setText("OCR：未配置")
        else:
            suffix = "" if self._engine_ready(engine) else "（不可用）"
            self.status_ocr.setText(f"OCR：{engine.label}{suffix}")

    def log(self, message: str) -> None:
        stamp = datetime.now().strftime("%H:%M:%S")
        self.log_view.appendPlainText(f"[{stamp}] {message}")
        if self.diagnostics is not None:
            try:
                self.diagnostics.log(message)
            except Exception:
                pass

    def inject_demo_values(self) -> None:
        """模拟后端专用：生成一批可供扫描的内存数据。"""
        if self.backend.key != "mock" or not self.backend.is_attached:
            QMessageBox.information(self, "提示", "请先附加模拟进程（mockgame.exe）")
            return
        try:
            process = self.backend.get_process()
            if not self._demo_loaded:
                for region in process.regions:
                    if region.base == 0x10000000:
                        break
                else:
                    self.backend.add_region(0x10000000, 0x20000)
                self.backend.plant_value(0x10001000, 1234, ValueType.INT32)
                self.backend.plant_value(0x10001010, 1234, ValueType.INT32)
                self.backend.plant_value(0x10002000, 99.5, ValueType.FLOAT)
                self.backend.plant_value(0x10003000, 9876543210, ValueType.INT64)
                self._demo_loaded = True
        except Exception as exc:
            QMessageBox.critical(self, "演示数据失败", str(exc))
            return
        self.first_value_edit.setText("1234")
        self.log("已注入演示数值：int32 1234 @ 0x10001000、0x10001010；float 99.5 @ 0x10002000；int64 9876543210 @ 0x10003000")
        self.log("可以点「首次扫描」体验扫描与收窄流程（模拟后端不会自动变化，可用「精确值」验证）")

    def show_guide(self) -> None:
        QMessageBox.information(
            self,
            "使用说明",
            "1) 选进程：按住「准星拖拽」按钮拖到游戏窗口上松手，直接附加；也可在列表里选（默认只看有窗口的进程）。\n"
            "2) 点「框选识别」或按全局热键，拖框选中游戏里的数字；确认框里点「自动定位地址」，"
            "工具会按设置的类型顺序依次扫描并给候选评分。\n"
            "3) 在候选面板里确认 Top1（可改名）→ 写入地址簿；候选太多时回游戏改变数值，"
            "再点「继续收窄（自动）」。\n"
            "4) 首扫后会自动进入「变化监听」：回游戏改变数值，点「变大了 / 变小了 / 没变 / 自动方向」，"
            "只重读候选地址；也可以点「未知初始值开始」不输入数值直接监听。\n"
            "5) 选中结果后点「生成稳定地址…」：工具设置写入断点，等你改变数值后反解写入指令和指针链，"
            "产出「模块 + 偏移」并保存为游戏档案；下次用「工具 → 加载游戏档案…」直接命中。\n"
            "6) 「工具 → 设置」可调整自动扫描类型顺序、命中上限，以及可选的 AI 辅助（默认关闭）。\n\n"
            "附加失败会提示具体原因（权限不足 / 位数不匹配 / 受保护进程）。\n"
            "提示：加密数值仍未覆盖；断点反解与指针链当前以 x64 模拟实现为主，真机需复验；"
            "已知指针链也可用「手动地址 / 偏移链」输入。",
        )

    def show_about(self) -> None:
        QMessageBox.information(
            self,
            "关于 / 合规说明",
            f"游戏数据修改器（单机版）v{__version__}\n\n"
            "技术栈：Python 3.11+ / PySide6 / ctypes(Win32) / psutil / OCR。\n"
            "仅面向单机、离线游戏，不提供绕过反作弊、远程线程注入、联网游戏修改能力。\n"
            "请自行确认使用场景合法合规，因使用本工具造成的后果由使用者承担。",
        )

    def closeEvent(self, event) -> None:
        try:
            self._save_settings()
        except Exception:
            pass
        if self._hotkey:
            self._hotkey.stop()
        try:
            if self._scan_worker and self._scan_worker.isRunning():
                if self.scanner:
                    self.scanner.cancel()
                self._scan_worker.wait(5000)
        except RuntimeError:
            pass
        try:
            if self._auto_worker and self._auto_worker.isRunning():
                self._auto_worker.cancel()
                self._auto_worker.wait(5000)
        except RuntimeError:
            pass
        try:
            self.monitor_timer.stop()
            if self._unknown_worker and self._unknown_worker.isRunning():
                self._unknown_worker.wait(5000)
        except RuntimeError:
            pass
        try:
            if self._process_worker and self._process_worker.isRunning():
                self._process_worker.cancel()
                self._process_worker.wait(3000)
        except RuntimeError:
            pass
        try:
            if self._ocr_worker and self._ocr_worker.isRunning():
                self._ocr_worker.wait(5000)
        except RuntimeError:
            pass
        self.backend.close()
        super().closeEvent(event)
        # 主窗口是唯一常驻窗口（quitOnLastWindowClosed 已关闭），这里显式退出
        app = QApplication.instance()
        if app is not None:
            app.quit()
