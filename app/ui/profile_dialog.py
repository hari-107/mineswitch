import shlex

from PySide6.QtWidgets import (QComboBox, QDialog, QDialogButtonBox, QFileDialog,
                               QFormLayout, QHBoxLayout, QLineEdit, QMessageBox, QPushButton,
                               QTextEdit, QVBoxLayout)

from app.models.profile import Profile


class ProfileDialog(QDialog):
    def __init__(self, profile: Profile | None = None, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Edit profile" if profile else "Add profile")
        self.setMinimumWidth(560)
        self.profile = profile
        layout = QVBoxLayout(self)
        form = QFormLayout()
        layout.addLayout(form)
        self.name = QLineEdit(profile.name if profile else "")
        self.version = QLineEdit(profile.minecraft_version if profile else "")
        self.kind = QComboBox()
        self.kind.addItems(["singleplayer", "multiplayer", "other"])
        self.kind.setCurrentText(profile.profile_type if profile else "singleplayer")
        self.mode = QComboBox()
        self.mode.addItems(["direct", "tlauncher"])
        self.mode.setCurrentText(profile.launch_mode if profile else "direct")
        self.directory = QLineEdit(profile.minecraft_directory if profile else "")
        self.launcher = QLineEdit(profile.launcher_path if profile else "")
        self.java = QLineEdit(profile.java_path if profile else "")
        self.ram = QLineEdit(profile.ram if profile else "4096M")
        self.java_args = QLineEdit(shlex.join(profile.java_arguments) if profile else "")
        self.launcher_args = QLineEdit(shlex.join(profile.launcher_arguments) if profile else "")
        self.command = QLineEdit(shlex.join(profile.direct_command) if profile else "")
        self.command.setPlaceholderText('e.g. /usr/bin/java -Xmx{ram} -jar /absolute/path/game.jar')
        self.description = QTextEdit(profile.description if profile else "")
        self.description.setFixedHeight(65)
        for label, widget in [
            ("Profile name", self.name), ("Minecraft version", self.version),
            ("Profile type", self.kind), ("Launch mode", self.mode),
            ("Minecraft directory", self.directory), ("TLauncher path", self.launcher),
            ("Java executable", self.java), ("RAM", self.ram),
            ("Java arguments", self.java_args), ("Launcher arguments", self.launcher_args),
            ("Direct command", self.command), ("Description", self.description),
        ]:
            if widget in (self.directory, self.launcher, self.java):
                row = QHBoxLayout()
                row.addWidget(widget)
                browse = QPushButton("Browse")
                browse.clicked.connect(lambda _, field=widget: self._browse(field))
                row.addWidget(browse)
                form.addRow(label, row)
            else:
                form.addRow(label, widget)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self._accept_valid)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def _browse(self, field):
        if field is self.directory:
            path = QFileDialog.getExistingDirectory(self, "Minecraft directory")
        else:
            path, _ = QFileDialog.getOpenFileName(self, "Select file")
        if path:
            field.setText(path)

    def _accept_valid(self):
        try:
            data = self.values()
            Profile(**data).validate()
        except (ValueError, TypeError) as exc:
            QMessageBox.warning(self, "Invalid profile", str(exc))
            return
        self.accept()

    def values(self) -> dict:
        return dict(name=self.name.text().strip(), minecraft_version=self.version.text().strip(),
                    profile_type=self.kind.currentText(), launch_mode=self.mode.currentText(),
                    minecraft_directory=self.directory.text().strip(), launcher_path=self.launcher.text().strip(),
                    java_path=self.java.text().strip(), ram=self.ram.text().strip(),
                    java_arguments=shlex.split(self.java_args.text()),
                    launcher_arguments=shlex.split(self.launcher_args.text()),
                    direct_command=shlex.split(self.command.text()),
                    description=self.description.toPlainText().strip())
