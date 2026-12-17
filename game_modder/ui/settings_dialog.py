"""设置对话框：自动扫描类型顺序 / 阈值，以及可选的 OpenAI 兼容 LLM 配置。"""

from __future__ import annotations

from pathlib import Path
from typing import Optional

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QSpinBox,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from ..core.llm import LlmConfig
from ..core.user_config import AppConfig, config_path
from ..core.value_types import ValueType


class SettingsDialog(QDialog):
    """配置自动扫描的顺序/阈值，以及 LLM 接口参数。"""

    def __init__(
        self,
        config: AppConfig,
        config_file: Optional[Path] = None,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("设置")
        self.setMinimumWidth(560)
        self._config = config
        self._result: Optional[AppConfig] = None
        self._path = Path(config_file) if config_file is not None else config_path()

        layout = QVBoxLayout(self)
        tabs = QTabWidget()
        tabs.addTab(self._build_auto_tab(config), "自动扫描")
        tabs.addTab(self._build_llm_tab(config), "AI 辅助")
        layout.addWidget(tabs)

        buttons = QDialogButtonBox()
        buttons.addButton("保存", QDialogButtonBox.AcceptRole)
        buttons.addButton("取消", QDialogButtonBox.RejectRole)
        buttons.accepted.connect(self._on_accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    # ------------------------------------------------------------------ 自动扫描
    def _build_auto_tab(self, config: AppConfig) -> QWidget:
        widget = QWidget()
        layout = QVBoxLayout(widget)

        layout.addWidget(QLabel("扫描类型顺序（勾选启用，可用上移/下移调整先后）："))
        self.types_list = QListWidget()
        enabled = [value_type.value for value_type in config.value_types()]
        ordered: list[str] = list(enabled)
        for value_type in ValueType:
            if value_type.value not in ordered:
                ordered.append(value_type.value)
        for name in ordered:
            value_type = ValueType(name)
            item = QListWidgetItem(f"{value_type.label}（{name}）")
            item.setData(Qt.UserRole, name)
            item.setFlags(item.flags() | Qt.ItemIsUserCheckable)
            item.setCheckState(Qt.Checked if name in enabled else Qt.Unchecked)
            self.types_list.addItem(item)
        layout.addWidget(self.types_list, 1)

        row = QHBoxLayout()
        up_button = QPushButton("上移")
        down_button = QPushButton("下移")
        up_button.clicked.connect(lambda: self._move_type(-1))
        down_button.clicked.connect(lambda: self._move_type(1))
        row.addWidget(up_button)
        row.addWidget(down_button)
        row.addStretch(1)
        layout.addLayout(row)

        form = QFormLayout()
        self.threshold_spin = QSpinBox()
        self.threshold_spin.setRange(1, 100_000)
        self.threshold_spin.setValue(max(1, int(config.auto_stop_threshold)))
        self.threshold_spin.setToolTip("某个类型命中数不超过该值就停止继续尝试其他类型")
        form.addRow("命中数上限", self.threshold_spin)
        layout.addLayout(form)

        hint = QLabel(
            "顺序：命中 0 个就继续下一种；命中数 ≤ 上限就进入排序。"
            "全部类型都超过上限时，取命中最少的类型并提示继续收窄。"
        )
        hint.setWordWrap(True)
        hint.setStyleSheet("color:#8fa3c8;")
        layout.addWidget(hint)
        return widget

    def _move_type(self, delta: int) -> None:
        row = self.types_list.currentRow()
        target = row + delta
        if row < 0 or target < 0 or target >= self.types_list.count():
            return
        item = self.types_list.takeItem(row)
        self.types_list.insertItem(target, item)
        self.types_list.setCurrentRow(target)

    # ------------------------------------------------------------------ AI 辅助
    def _build_llm_tab(self, config: AppConfig) -> QWidget:
        widget = QWidget()
        layout = QVBoxLayout(widget)
        llm = config.llm

        self.llm_enabled = QCheckBox("启用 LLM 辅助排序（默认关闭；失败自动退回规则排序）")
        self.llm_enabled.setChecked(bool(llm.enabled))
        layout.addWidget(self.llm_enabled)

        form = QFormLayout()
        self.base_url_edit = QLineEdit(llm.base_url)
        self.base_url_edit.setPlaceholderText("例如 https://api.openai.com/v1 或 http://127.0.0.1:11434/v1")
        form.addRow("Base URL", self.base_url_edit)
        self.model_edit = QLineEdit(llm.model)
        self.model_edit.setPlaceholderText("例如 gpt-4o-mini / deepseek-chat")
        form.addRow("模型", self.model_edit)
        self.api_key_edit = QLineEdit(llm.api_key)
        self.api_key_edit.setEchoMode(QLineEdit.Password)
        self.api_key_edit.setPlaceholderText("本地模型可留空")
        form.addRow("API Key", self.api_key_edit)
        self.timeout_spin = QDoubleSpinBox()
        self.timeout_spin.setRange(1.0, 120.0)
        self.timeout_spin.setSingleStep(1.0)
        self.timeout_spin.setValue(max(1.0, float(llm.timeout)))
        self.timeout_spin.setSuffix(" 秒")
        form.addRow("超时", self.timeout_spin)
        layout.addLayout(form)

        self.show_key_check = QCheckBox("显示 API Key")
        self.show_key_check.toggled.connect(
            lambda checked: self.api_key_edit.setEchoMode(QLineEdit.Normal if checked else QLineEdit.Password)
        )
        layout.addWidget(self.show_key_check)

        warning = QLabel(
            f"API Key 以明文保存在本地配置文件：\n{self._path}\n"
            "请勿把该文件提交到仓库或分享给他人；建议为本工具单独申请一把可随时吊销的 key。"
        )
        warning.setWordWrap(True)
        warning.setTextInteractionFlags(Qt.TextSelectableByMouse)
        warning.setStyleSheet("color:#ffd48a;background:#3a2f1b;border:1px solid #6b5526;border-radius:4px;padding:6px;")
        layout.addWidget(warning)

        privacy = QLabel(
            "隐私边界：调用时只发送进程名、窗口标题、OCR 文本和候选摘要（地址 / 类型 / 值 / 分数），"
            "绝不发送进程内存原文或截图。"
        )
        privacy.setWordWrap(True)
        privacy.setStyleSheet("color:#8fa3c8;")
        layout.addWidget(privacy)
        layout.addStretch(1)
        return widget

    # ------------------------------------------------------------------ 结果
    def _on_accept(self) -> None:
        types: list[str] = []
        for row in range(self.types_list.count()):
            item = self.types_list.item(row)
            if item.checkState() == Qt.Checked:
                types.append(str(item.data(Qt.UserRole)))
        if not types:
            QMessageBox.warning(self, "设置", "至少启用一种数值类型")
            return
        llm = LlmConfig(
            enabled=self.llm_enabled.isChecked(),
            base_url=self.base_url_edit.text().strip(),
            model=self.model_edit.text().strip(),
            api_key=self.api_key_edit.text().strip(),
            timeout=float(self.timeout_spin.value()),
        )
        if llm.enabled and (not llm.base_url or not llm.model):
            QMessageBox.warning(self, "设置", "启用 AI 辅助时，Base URL 和模型名不能为空")
            return
        self._result = AppConfig(
            llm=llm,
            auto_types=tuple(types),
            auto_stop_threshold=int(self.threshold_spin.value()),
        )
        super().accept()

    @property
    def result_config(self) -> Optional[AppConfig]:
        return self._result
