from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFileDialog,
                               QFormLayout, QHBoxLayout, QLabel, QLineEdit,
                               QPushButton, QSpinBox, QVBoxLayout)

from app.core.discovery import DiscoveryResult, missing_settings


class SettingsDialog(QDialog):
    def __init__(self, values: dict, welcome=False, parent=None,
                 discovery: DiscoveryResult | None = None):
        super().__init__(parent)
        self.discovery = discovery or DiscoveryResult()
        self.setWindowTitle("Welcome to MineSwitch" if welcome else "Settings")
        self.setMinimumWidth(540)
        layout = QVBoxLayout(self)
        if welcome:
            layout.addWidget(QLabel("Let's configure your Minecraft environment. Fields may be left empty."))
        form = QFormLayout()
        layout.addLayout(form)
        self.launcher = QLineEdit(values["tlauncher_path"])
        self.directory = QLineEdit(values["minecraft_directory"])
        self.java = QLineEdit(values["java_path"])
        for label, field in [("TLauncher path", self.launcher),
                             ("Default Minecraft directory", self.directory),
                             ("Default Java executable", self.java)]:
            row = QHBoxLayout()
            row.addWidget(field)
            browse = QPushButton("Browse")
            browse.clicked.connect(lambda _, target=field: self._browse(target))
            row.addWidget(browse)
            form.addRow(label, row)
        self.switch_action = QComboBox()
        self.switch_action.addItem("Sleep and keep in memory", "sleep")
        self.switch_action.addItem("Shut down and reload next time", "stop")
        self.switch_action.setCurrentIndex(1 if values.get("switch_action") == "stop" else 0)
        form.addRow("Previous game on switch", self.switch_action)
        hint = QLabel("Shutdown requests an automatic close. Save your world before switching.")
        hint.setWordWrap(True)
        form.addRow("", hint)
        self.interval = QSpinBox()
        self.interval.setRange(1, 60)
        self.interval.setValue(values["refresh_interval"])
        self.interval.setSuffix(" seconds")
        form.addRow("Resource refresh interval", self.interval)
        self.minimized = QCheckBox()
        self.minimized.setChecked(values["start_minimized"])
        form.addRow("Start minimized", self.minimized)
        self.confirm_stop = QCheckBox()
        self.confirm_stop.setChecked(values["confirm_before_stopping"])
        form.addRow("Confirm before stopping", self.confirm_stop)
        detect = QPushButton("Use detected paths from this PC")
        detect.clicked.connect(self.fill_detected)
        layout.addWidget(detect)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        if welcome:
            buttons.button(QDialogButtonBox.StandardButton.Save).setText("Continue")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def _browse(self, field):
        if field is self.directory:
            path = QFileDialog.getExistingDirectory(self, "Minecraft directory")
        else:
            path, _ = QFileDialog.getOpenFileName(self, "Select file")
        if path:
            field.setText(path)

    def values(self):
        return dict(tlauncher_path=self.launcher.text().strip(),
                    minecraft_directory=self.directory.text().strip(),
                    java_path=self.java.text().strip(),
                    switch_action=self.switch_action.currentData(),
                    refresh_interval=self.interval.value(),
                    start_minimized=self.minimized.isChecked(),
                    confirm_before_stopping=self.confirm_stop.isChecked())

    def fill_detected(self):
        patch = missing_settings(self.values(), self.discovery, replace_existing=True)
        for field, widget in (("tlauncher_path", self.launcher),
                              ("minecraft_directory", self.directory), ("java_path", self.java)):
            if field in patch:
                widget.setText(patch[field])
