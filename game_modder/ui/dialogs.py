"""对话框：OCR 结果确认、手动地址 / 偏移输入。"""

from __future__ import annotations

from typing import Optional

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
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

        hint = QLabel("确认后将填入「首次值」。若识别有偏差，请手动修正后再扫描。")
        hint.setWordWrap(True)
        hint.setStyleSheet("color:#8fa3c8;")
        layout.addWidget(hint)

        buttons = QDialogButtonBox()
        fill_button = QPushButton("仅填入")
        scan_button = QPushButton("填入并扫描")
        scan_button.setDefault(True)
        cancel_button = QPushButton("取消")
        buttons.addButton(fill_button, QDialogButtonBox.AcceptRole)
        buttons.addButton(scan_button, QDialogButtonBox.AcceptRole)
        buttons.addButton(cancel_button, QDialogButtonBox.RejectRole)
        fill_button.clicked.connect(lambda: self._accept(False))
        scan_button.clicked.connect(lambda: self._accept(True))
        cancel_button.clicked.connect(self.reject)
        layout.addWidget(buttons)

    def _accept(self, scan: bool) -> None:
        if not self.value_edit.text().strip():
            QMessageBox.warning(self, "提示", "数值不能为空")
            return
        self.wants_scan = scan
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
