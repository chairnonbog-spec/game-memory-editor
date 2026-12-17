"""对话框：OCR 结果确认、手动地址 / 偏移输入。"""

from __future__ import annotations

from typing import Optional

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ..core.address_book import AddressEntry
from ..core.pointer import parse_address, parse_offsets, resolve_pointer_chain
from ..core.value_types import ValueType
from .capture import pil_to_pixmap


class ConfirmOcrDialog(QDialog):
    """展示截图与识别结果，确认后作为首次扫描值。

    ``image`` 必须是由主线程传入的 PIL.Image（不要传 QImage/QPixmap）。
    """

    def __init__(self, readout, image, value_type: ValueType, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("确认 OCR 识别结果")
        self.setMinimumWidth(460)
        self._readout = readout
        self.wants_scan = False
        self.wants_auto = False

        layout = QVBoxLayout(self)
        preview = QLabel()
        preview.setAlignment(Qt.AlignCenter)
        preview.setMinimumHeight(110)
        preview.setStyleSheet("background:#1d2433;border:1px solid #33415c;border-radius:4px;")
        try:
            pixmap = pil_to_pixmap(image)
            preview.setPixmap(
                pixmap.scaled(420, 150, Qt.KeepAspectRatio, Qt.SmoothTransformation)
            )
        except Exception:
            preview.setText("（截图预览不可用）")
        layout.addWidget(preview)

        form = QFormLayout()
        form.addRow("OCR 引擎", QLabel(readout.engine))
        text_label = QLabel(readout.text or "（空）")
        text_label.setWordWrap(True)
        text_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        form.addRow("识别文本", text_label)
        parse_notes = "；".join(readout.parse.notes) or "无"
        form.addRow("解析说明", QLabel(parse_notes))
        self.value_edit = QLineEdit()
        if readout.value is not None:
            self.value_edit.setText(value_type.format_value(readout.value))
        self.value_edit.setPlaceholderText("识别失败时可手动输入数值")
        form.addRow(f"首次扫描值（{value_type.label}）", self.value_edit)
        layout.addLayout(form)

        hint = QLabel(
            "「自动定位」会依次尝试 int32 → uint32 → int64 → float → double 精确扫描，"
            "命中进入合理区间后按可写页 / 稳定性 / 邻近同值 / 对齐评分。"
        )
        hint.setWordWrap(True)
        hint.setStyleSheet("color:#8fa3c8;")
        layout.addWidget(hint)

        buttons = QDialogButtonBox()
        auto_button = QPushButton("自动定位地址（推荐）")
        scan_button = QPushButton("填入并扫描")
        fill_button = QPushButton("仅填入")
        cancel_button = QPushButton("取消")
        auto_button.setDefault(True)
        buttons.addButton(auto_button, QDialogButtonBox.AcceptRole)
        buttons.addButton(scan_button, QDialogButtonBox.AcceptRole)
        buttons.addButton(fill_button, QDialogButtonBox.AcceptRole)
        buttons.addButton(cancel_button, QDialogButtonBox.RejectRole)
        auto_button.clicked.connect(lambda: self._accept(auto=True))
        scan_button.clicked.connect(lambda: self._accept(scan=True))
        fill_button.clicked.connect(lambda: self._accept())
        cancel_button.clicked.connect(self.reject)
        layout.addWidget(buttons)

    def _accept(self, scan: bool = False, auto: bool = False) -> None:
        if not self.value_edit.text().strip():
            QMessageBox.warning(self, "提示", "数值不能为空")
            return
        self.wants_scan = scan
        self.wants_auto = auto
        self.accept()

    @property
    def value_text(self) -> str:
        return self.value_edit.text().strip()


class ManualAddressDialog(QDialog):
    """手动输入地址与偏移链（v1 不自动搜索指针，这里提供手工入口）。"""

    def __init__(self, backend, default_type: ValueType, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("手动添加地址 / 偏移链")
        self.setMinimumWidth(520)
        self._backend = backend
        self.entry: Optional[AddressEntry] = None

        layout = QVBoxLayout(self)
        form = QFormLayout()

        self.name_edit = QLineEdit("新地址")
        form.addRow("名称", self.name_edit)

        self.type_combo = QComboBox()
        for value_type in ValueType:
            self.type_combo.addItem(f"{value_type.label}（{value_type.value}）", value_type.value)
        self.type_combo.setCurrentIndex(self.type_combo.findData(default_type.value))
        form.addRow("数值类型", self.type_combo)

        self.address_edit = QLineEdit()
        self.address_edit.setPlaceholderText("例如 0x7FF6A1B2C3D4 或 140234567890")
        form.addRow("基址 / 直接地址", self.address_edit)

        self.offsets_edit = QLineEdit()
        self.offsets_edit.setPlaceholderText("可留空；例如 0x10, 0x8, 0x2C（最后一级不回读）")
        form.addRow("偏移链（可选）", self.offsets_edit)

        self.pointer_combo = QComboBox()
        self.pointer_combo.addItem("自动（按目标进程架构）", 0)
        self.pointer_combo.addItem("4 字节（32 位）", 4)
        self.pointer_combo.addItem("8 字节（64 位）", 8)
        form.addRow("指针大小", self.pointer_combo)

        self.note_edit = QLineEdit()
        self.note_edit.setPlaceholderText("例如：金币，来自 CE 手动指针链")
        form.addRow("备注", self.note_edit)
        layout.addLayout(form)

        self.result_label = QLabel("最终地址：-")
        self.result_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.result_label.setStyleSheet("color:#6fb2ff;")
        layout.addWidget(self.result_label)

        hint = QLabel(
            "指针链格式：读 [基址+偏移1] -> 读 [结果+偏移2] -> … -> 最终地址 + 末级偏移。"
            "需要附加进程后才能验算；v1 不会自动搜索指针。"
        )
        hint.setWordWrap(True)
        hint.setStyleSheet("color:#8fa3c8;")
        layout.addWidget(hint)

        row = QHBoxLayout()
        preview_button = QPushButton("验算地址")
        preview_button.clicked.connect(self._preview)
        row.addWidget(preview_button)
        row.addStretch(1)
        layout.addLayout(row)

        buttons = QDialogButtonBox()
        buttons.addButton("确定", QDialogButtonBox.AcceptRole)
        buttons.addButton("取消", QDialogButtonBox.RejectRole)
        buttons.accepted.connect(self._on_ok)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def _pointer_size(self) -> int:
        value = self.pointer_combo.currentData()
        if value:
            return int(value)
        return getattr(self._backend, "pointer_size", 8)

    def _parse(self) -> tuple[int, tuple[int, ...]]:
        address = parse_address(self.address_edit.text())
        offsets = parse_offsets(self.offsets_edit.text())
        return address, offsets

    def _preview(self) -> None:
        try:
            address, offsets = self._parse()
        except ValueError as exc:
            QMessageBox.warning(self, "地址格式错误", str(exc))
            return
        if not offsets:
            self.result_label.setText(f"最终地址：0x{address:X}")
            return
        if not getattr(self._backend, "is_attached", False):
            self.result_label.setText("最终地址：需要附加进程后才能验算指针链")
            return
        try:
            final = resolve_pointer_chain(self._backend, address, offsets, self._pointer_size())
        except Exception as exc:
            QMessageBox.warning(self, "验算失败", str(exc))
            return
        self.result_label.setText(f"最终地址：0x{final:X}")

    def _on_ok(self) -> None:
        try:
            address, offsets = self._parse()
        except ValueError as exc:
            QMessageBox.warning(self, "输入有误", str(exc))
            return
        value_type = ValueType(self.type_combo.currentData())
        name = self.name_edit.text().strip() or "新地址"
        self.entry = AddressEntry(
            name=name,
            address=address,
            value_type=value_type,
            note=self.note_edit.text().strip(),
            base_address=address if offsets else None,
            offsets=offsets,
        )
        self.accept()


class CandidateDialog(QDialog):
    """自动定位的候选面板：总数、地址、类型、当前值、评分理由，默认选中 Top1。"""

    def __init__(self, outcome, default_name: str, ocr_text: str = "", parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("自动定位：确认候选地址")
        self.resize(860, 480)
        self.outcome = outcome
        self.wants_narrow = False
        self.wants_stable = False
        self._default_name = default_name or "数值"
        candidates = outcome.candidates

        layout = QVBoxLayout(self)
        used_label = outcome.used_type.label if outcome.used_type else "未知"
        summary = QLabel(
            f"原始值 {outcome.value}（{used_label}）；命中 {outcome.total_found} 个，"
            f"展示前 {len(candidates)} 个（已按评分排序，默认选中 Top1）"
        )
        summary.setWordWrap(True)
        layout.addWidget(summary)

        if outcome.oversized:
            warn = QLabel("候选仍然偏多：可以先用「继续收窄」，或先写入一个再回游戏验证。")
            warn.setWordWrap(True)
            warn.setStyleSheet("color:#ffd48a;")
            layout.addWidget(warn)
        elif outcome.total_found > 1:
            hint = QLabel(
                f"候选仍有 {outcome.total_found} 个：回游戏改变数值后点「继续收窄」，"
                "自动重读并只保留发生变化的地址。"
            )
            hint.setWordWrap(True)
            hint.setStyleSheet("color:#8fa3c8;")
            layout.addWidget(hint)

        table = QTableWidget(len(candidates), 5)
        table.setHorizontalHeaderLabels(["评分", "地址", "类型", "当前值", "评分理由"])
        table.verticalHeader().setVisible(False)
        table.setSelectionBehavior(QAbstractItemView.SelectRows)
        table.setSelectionMode(QAbstractItemView.SingleSelection)
        table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        table.setAlternatingRowColors(True)
        header = table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeToContents)
        header.setSectionResizeMode(1, QHeaderView.ResizeToContents)
        header.setSectionResizeMode(2, QHeaderView.ResizeToContents)
        header.setSectionResizeMode(3, QHeaderView.ResizeToContents)
        header.setSectionResizeMode(4, QHeaderView.Stretch)
        for row, item in enumerate(candidates):
            table.setItem(row, 0, QTableWidgetItem(str(item.score)))
            table.setItem(row, 1, QTableWidgetItem(item.hex_address))
            table.setItem(row, 2, QTableWidgetItem(item.value_type.value))
            table.setItem(row, 3, QTableWidgetItem(item.display_value()))
            table.setItem(row, 4, QTableWidgetItem(item.reason_text()))
        if candidates:
            table.selectRow(0)
        table.doubleClicked.connect(lambda _index: self._accept_selected())
        layout.addWidget(table, 1)
        self._table = table

        form = QFormLayout()
        self.name_edit = QLineEdit(self._default_name)
        form.addRow("地址簿名称", self.name_edit)
        note_text = ocr_text or outcome.ocr_text or "（无）"
        note = QLabel(f"备注将记录 OCR 原文「{note_text}」与原始值 {outcome.value}")
        note.setWordWrap(True)
        form.addRow("备注", note)
        layout.addLayout(form)

        if outcome.llm is not None and getattr(outcome.llm, "ok", False):
            llm_text = outcome.llm.describe()
            llm_color = "#8fd18f"
        elif outcome.llm_error:
            llm_text = f"AI 建议不可用，已按规则排序：{outcome.llm_error}"
            llm_color = "#ffd48a"
        else:
            llm_text = "AI 辅助未启用，当前按规则评分排序。"
            llm_color = "#8fa3c8"
        llm_label = QLabel(llm_text)
        llm_label.setWordWrap(True)
        llm_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        llm_label.setStyleSheet(f"color:{llm_color};")
        layout.addWidget(llm_label)

        buttons = QDialogButtonBox()
        save_button = QPushButton("写入地址簿")
        narrow_button = QPushButton("继续收窄")
        stable_button = QPushButton("生成稳定地址…")
        cancel_button = QPushButton("取消")
        save_button.setDefault(True)
        buttons.addButton(save_button, QDialogButtonBox.AcceptRole)
        buttons.addButton(narrow_button, QDialogButtonBox.AcceptRole)
        buttons.addButton(stable_button, QDialogButtonBox.AcceptRole)
        buttons.addButton(cancel_button, QDialogButtonBox.RejectRole)
        save_button.clicked.connect(self._accept_selected)
        narrow_button.clicked.connect(self._accept_narrow)
        stable_button.clicked.connect(self._accept_stable)
        cancel_button.clicked.connect(self.reject)
        layout.addWidget(buttons)

    def _accept_selected(self) -> None:
        if self.selected_candidate() is None:
            QMessageBox.information(self, "提示", "请先在候选列表里选择一个地址")
            return
        self.wants_narrow = False
        self.wants_stable = False
        self.accept()

    def _accept_narrow(self) -> None:
        self.wants_narrow = True
        self.wants_stable = False
        self.accept()

    def _accept_stable(self) -> None:
        if self.selected_candidate() is None:
            QMessageBox.information(self, "提示", "请先在候选列表里选择一个地址")
            return
        self.wants_narrow = False
        self.wants_stable = True
        self.accept()

    @property
    def entry_name(self) -> str:
        return self.name_edit.text().strip() or self._default_name

    def selected_candidate(self):
        row = self._table.currentRow()
        if row < 0 or row >= len(self.outcome.candidates):
            return None
        return self.outcome.candidates[row]


class StableAddressDialog(QDialog):
    """展示断点反解出的稳定地址，并允许命名保存为游戏档案。"""

    def __init__(self, stable, default_name: str = "稳定地址", parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("稳定地址（写入断点反解）")
        self.resize(640, 340)
        self.stable = stable

        layout = QVBoxLayout(self)
        form = QFormLayout()
        instruction = QLabel(
            f"0x{stable.instruction_address:X}  {stable.instruction_text}"
            + (
                f"（{stable.instruction_module}+0x{stable.instruction_offset:X}）"
                if stable.instruction_module
                else ""
            )
        )
        instruction.setWordWrap(True)
        form.addRow("写入指令", instruction)
        form.addRow("模块", QLabel(f"{stable.module} + 0x{stable.module_offset:X}"))
        form.addRow("基址寄存器", QLabel(f"{stable.base_register} + 0x{stable.final_offset:X}"))
        form.addRow("有效地址", QLabel(f"0x{stable.effective_address:X}"))
        form.addRow("指针链层级", QLabel(str(stable.depth)))
        chain = QLabel(stable.describe_chain())
        chain.setWordWrap(True)
        form.addRow("指针链", chain)
        expression = QLabel(stable.expression)
        expression.setWordWrap(True)
        expression.setTextInteractionFlags(Qt.TextSelectableByMouse)
        form.addRow("表达式", expression)
        layout.addLayout(form)

        hint = QLabel("保存后下次启动可直接加载档案，不必重新扫描；模块基址变化时按偏移自动重算。")
        hint.setWordWrap(True)
        hint.setStyleSheet("color:#8fa3c8;")
        layout.addWidget(hint)

        name_row = QHBoxLayout()
        name_row.addWidget(QLabel("档案名称"))
        self.name_edit = QLineEdit(default_name)
        name_row.addWidget(self.name_edit, 1)
        layout.addLayout(name_row)

        buttons = QDialogButtonBox()
        save_button = QPushButton("保存档案")
        cancel_button = QPushButton("取消")
        save_button.setDefault(True)
        buttons.addButton(save_button, QDialogButtonBox.AcceptRole)
        buttons.addButton(cancel_button, QDialogButtonBox.RejectRole)
        save_button.clicked.connect(self.accept)
        cancel_button.clicked.connect(self.reject)
        layout.addWidget(buttons)

    @property
    def entry_name(self) -> str:
        return self.name_edit.text().strip() or "稳定地址"
