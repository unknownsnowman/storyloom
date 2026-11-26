"""模型设置对话框：凭据 / 连接测试 / 默认模型。

安全口径（规格 §2「模型」）：工作区只展示**掩码**（末 4 位），
连接失败的文案只用错误码 + 人话，不把请求细节打到界面上。
"""

from __future__ import annotations

from typing import Any

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from wenmo.desktop.client import ApiClient, ApiError


class SettingsDialog(QDialog):
    def __init__(self, client: ApiClient, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("模型设置")
        self.resize(760, 520)
        self._client = client
        self._credentials: list[dict[str, Any]] = []
        self._current: dict[str, Any] | None = None

        layout = QVBoxLayout(self)
        hint = QLabel(
            "支持任意 OpenAI 兼容端点（DeepSeek / OpenAI / 本地 Ollama、vLLM）。"
            "密钥加密保存，界面只显示末 4 位；作品可单独设为「仅本地模型」。"
        )
        hint.setWordWrap(True)
        hint.setObjectName("hintText")
        layout.addWidget(hint)

        body = QHBoxLayout()
        self.list_widget = QListWidget()
        self.list_widget.currentItemChanged.connect(self._on_select)
        body.addWidget(self.list_widget, 1)

        form_host = QWidget()
        form = QFormLayout(form_host)
        self.preset_combo = QComboBox()
        self.preset_combo.currentIndexChanged.connect(self._on_preset)
        form.addRow("厂商预设", self.preset_combo)

        self.label_edit = QLineEdit()
        self.base_url_edit = QLineEdit()
        self.protocol_combo = QComboBox()
        self.protocol_combo.addItem("openai（只允许公网）", "openai")
        self.protocol_combo.addItem("local（允许本机 / 局域网）", "local")
        self.api_key_edit = QLineEdit()
        self.api_key_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self.api_key_edit.setPlaceholderText("留空 = 不修改；本地端点可留空")
        self.models_edit = QLineEdit()
        self.models_edit.setPlaceholderText("模型名，逗号分隔，例如 deepseek-flash")
        form.addRow("名称", self.label_edit)
        form.addRow("base_url", self.base_url_edit)
        form.addRow("协议", self.protocol_combo)
        form.addRow("API Key", self.api_key_edit)
        form.addRow("模型", self.models_edit)

        key_hint = QLabel("")
        key_hint.setObjectName("metaText")
        form.addRow("当前密钥", key_hint)
        self.key_hint_label = key_hint

        row = QHBoxLayout()
        self.new_button = QPushButton("新增")
        self.new_button.clicked.connect(self._start_new)
        self.save_button = QPushButton("保存")
        self.save_button.clicked.connect(self._save)
        self.test_button = QPushButton("测试连接")
        self.test_button.clicked.connect(self._test)
        self.default_button = QPushButton("设为默认模型")
        self.default_button.clicked.connect(self._set_default)
        self.delete_button = QPushButton("删除")
        self.delete_button.setObjectName("dangerAction")
        self.delete_button.clicked.connect(self._delete)
        for button in (self.new_button, self.save_button, self.test_button, self.default_button, self.delete_button):
            row.addWidget(button)
        form.addRow(row)

        self.result_label = QLabel("")
        self.result_label.setWordWrap(True)
        self.result_label.setObjectName("metaText")
        form.addRow(self.result_label)

        body.addWidget(form_host, 2)
        layout.addLayout(body, 1)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

        self._load_presets()
        self._load_credentials()

    # ------------------------------------------------------------ 数据

    def _load_presets(self) -> None:
        try:
            presets = self._client.presets()
        except ApiError:
            presets = []
        self.preset_combo.blockSignals(True)
        self.preset_combo.clear()
        self.preset_combo.addItem("（自定义）", None)
        for preset in presets:
            self.preset_combo.addItem(str(preset.get("label")), preset)
        self.preset_combo.blockSignals(False)

    def _load_credentials(self) -> None:
        self.list_widget.clear()
        try:
            self._credentials = self._client.credentials()
        except ApiError as error:
            self.result_label.setText(f"读取凭据失败：{error.message}")
            return
        for credential in self._credentials:
            hint = credential.get("key_hint") or ("本地端点" if credential.get("protocol") == "local" else "无密钥")
            item = QListWidgetItem(f"{credential.get('label')}（{credential.get('protocol')} · {hint}）")
            item.setData(Qt.ItemDataRole.UserRole, credential)
            self.list_widget.addItem(item)
        if self._credentials:
            self.list_widget.setCurrentRow(0)
        else:
            self._start_new()

    def _start_new(self) -> None:
        self._current = None
        self.list_widget.clearSelection()
        self.label_edit.clear()
        self.base_url_edit.clear()
        self.api_key_edit.clear()
        self.models_edit.clear()
        self.key_hint_label.setText("—")
        self.result_label.setText("填好之后点「保存」再「测试连接」。")

    def _on_select(self, current: QListWidgetItem | None, previous: QListWidgetItem | None) -> None:
        if current is None:
            return
        credential = current.data(Qt.ItemDataRole.UserRole)
        if not isinstance(credential, dict):
            return
        self._current = credential
        self.label_edit.setText(str(credential.get("label") or ""))
        self.base_url_edit.setText(str(credential.get("base_url") or ""))
        index = self.protocol_combo.findData(credential.get("protocol"))
        if index >= 0:
            self.protocol_combo.setCurrentIndex(index)
        self.api_key_edit.clear()
        self.key_hint_label.setText(str(credential.get("key_hint") or "无密钥"))
        self.models_edit.setText(", ".join(credential.get("models") or []))
        self.result_label.setText(
            f"状态：{credential.get('status')}"
            + (f"（最近失败：{credential.get('last_error')}）" if credential.get("last_error") else "")
        )

    def _on_preset(self, index: int) -> None:
        preset = self.preset_combo.itemData(index)
        if not isinstance(preset, dict):
            return
        self.base_url_edit.setText(str(preset.get("base_url") or ""))
        protocol_index = self.protocol_combo.findData(preset.get("protocol"))
        if protocol_index >= 0:
            self.protocol_combo.setCurrentIndex(protocol_index)
        default_models = preset.get("default_models") or []
        if default_models:
            self.models_edit.setText(", ".join(str(name) for name in default_models[:1]))
        if not self.label_edit.text().strip():
            self.label_edit.setText(str(preset.get("label") or ""))

    # ------------------------------------------------------------ 动作

    def _payload(self) -> dict[str, Any]:
        models = [name.strip() for name in self.models_edit.text().split(",") if name.strip()]
        payload: dict[str, Any] = {
            "label": self.label_edit.text().strip() or "未命名",
            "base_url": self.base_url_edit.text().strip(),
            "protocol": self.protocol_combo.currentData(),
            "models": models or None,
        }
        key = self.api_key_edit.text()
        if key:
            payload["api_key"] = key
        return payload

    def _save(self) -> None:
        payload = self._payload()
        try:
            if self._current is None:
                created = self._client.create_credential(**payload)
                self.result_label.setText("已保存新凭据。建议点「测试连接」。")
                self._load_credentials()
                self._select_credential(str(created.get("id")))
            else:
                self._client.update_credential(str(self._current["id"]), **payload)
                self.result_label.setText("已更新。地址或密钥变过时，之前验证状态会作废。")
                self._load_credentials()
                self._select_credential(str(self._current["id"]))
        except ApiError as error:
            # 失败保留表单（不清空已填内容）
            self.result_label.setText(f"保存失败：{error.code} — {error.message}")

    def _select_credential(self, credential_id: str) -> None:
        for index in range(self.list_widget.count()):
            item = self.list_widget.item(index)
            credential = item.data(Qt.ItemDataRole.UserRole)
            if isinstance(credential, dict) and str(credential.get("id")) == credential_id:
                self.list_widget.setCurrentRow(index)
                return

    def _test(self) -> None:
        if self._current is None:
            self.result_label.setText("先保存凭据，再测试连接。")
            return
        try:
            result = self._client.test_credential(str(self._current["id"]))
        except ApiError as error:
            self.result_label.setText(f"测试失败：{error.code} — {error.message}")
            return
        if result.get("ok"):
            models = ", ".join(result.get("models") or [])
            self.result_label.setText(f"连接成功（{result.get('latency_ms')} ms）{('：' + models) if models else ''}")
        else:
            self.result_label.setText(f"连接失败：{result.get('error_code')} — {result.get('message')}")
        self._load_credentials()
        if self._current is not None:
            self._select_credential(str(self._current["id"]))

    def _set_default(self) -> None:
        if self._current is None:
            self.result_label.setText("先选一个已保存的凭据。")
            return
        models = self._current.get("models") or []
        model_name = models[0] if models else self.models_edit.text().split(",")[0].strip()
        if not model_name:
            self.result_label.setText("这个凭据还没有模型名；在「模型」里填一个再保存。")
            return
        try:
            self._client.set_model_preference(str(self._current["id"]), model_name)
            self.result_label.setText(f"默认模型已设为 {model_name}")
        except ApiError as error:
            self.result_label.setText(f"设置失败：{error.code} — {error.message}")

    def _delete(self) -> None:
        if self._current is None:
            return
        answer = QMessageBox.question(self, "删除凭据", "删除后相关模型会一起移除，确定吗？")
        if answer != QMessageBox.StandardButton.Yes:
            return
        try:
            self._client.delete_credential(str(self._current["id"]))
        except ApiError as error:
            self.result_label.setText(f"删除失败：{error.code} — {error.message}")
            return
        self.result_label.setText("已删除。")
        self._load_credentials()


__all__ = ["SettingsDialog"]
