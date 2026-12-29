import shlex

from PySide6.QtWidgets import (QComboBox, QDialog, QDialogButtonBox, QFileDialog,
                               QFormLayout, QHBoxLayout, QLineEdit, QMessageBox, QPushButton,
                               QTextEdit, QVBoxLayout)

from app.core.discovery import DiscoveryResult, _launcher_ready
from app.models.profile import Profile
from app.services.installed_minecraft import InstalledMinecraftService, default_username


class ProfileDialog(QDialog):
    def __init__(self, profile: Profile | None = None, parent=None,
                 discovery: DiscoveryResult | None = None):
        super().__init__(parent)
        self.discovery = discovery or DiscoveryResult()
        self.setWindowTitle("Edit profile" if profile else "Add profile")
        self.setMinimumWidth(560)
        self.profile = profile
        layout = QVBoxLayout(self)
        form = QFormLayout()
        layout.addLayout(form)
        self.name = QLineEdit(profile.name if profile else "")
        self.version = QLineEdit(profile.minecraft_version if profile else "")
        self.installed_versions = QComboBox()
        self.installed_versions.addItem("Select installed version…")
        self.installed_versions.addItems(self.discovery.installed_versions)
        self.installed_versions.currentIndexChanged.connect(self._selected_version)
        self.kind = QComboBox()
        self.kind.addItems(["singleplayer", "multiplayer", "other"])
        self.kind.setCurrentText(profile.profile_type if profile else "singleplayer")
        self.mode = QComboBox()
        self.mode.addItems(["installed", "direct", "tlauncher"])
        self.mode.setCurrentText(profile.launch_mode if profile else "installed")
        self.directory = QLineEdit(profile.minecraft_directory if profile else "")
        self.instance = QLineEdit(profile.instance_directory if profile else "")
        self.instance.setPlaceholderText("Optional folder containing this version’s mods, config and saves")
        self.launcher = QLineEdit(profile.launcher_path if profile else "")
        self.java = QLineEdit(profile.java_path if profile else "")
        self.ram = QLineEdit(profile.ram if profile else "512M")
        self.username = QLineEdit(profile.offline_username or default_username() if profile else default_username())
        self.java_args = QLineEdit(shlex.join(profile.java_arguments) if profile else "")
        self.launcher_args = QLineEdit(shlex.join(profile.launcher_arguments) if profile else "")
        self.command = QLineEdit(shlex.join(profile.direct_command) if profile else "")
        self.command.setPlaceholderText('e.g. /usr/bin/java -Xmx{ram} -jar /absolute/path/game.jar')
        self.description = QTextEdit(profile.description if profile else "")
        self.description.setFixedHeight(65)
        for label, widget in [
            ("Profile name", self.name), ("Minecraft version", self.version),
            ("Choose local version", self.installed_versions),
            ("Profile type", self.kind), ("Launch mode", self.mode),
            ("Offline username", self.username),
            ("Minecraft directory", self.directory), ("Game instance folder", self.instance),
            ("TLauncher path", self.launcher),
            ("Java executable", self.java), ("RAM", self.ram),
            ("Java arguments", self.java_args), ("Launcher arguments", self.launcher_args),
            ("Direct command", self.command), ("Description", self.description),
        ]:
            if widget in (self.directory, self.instance, self.launcher, self.java):
                row = QHBoxLayout()
                row.addWidget(widget)
                browse = QPushButton("Browse")
                browse.clicked.connect(lambda _, field=widget: self._browse(field))
                row.addWidget(browse)
                form.addRow(label, row)
            else:
                form.addRow(label, widget)
        detect = QPushButton("Use detected paths from this PC")
        detect.clicked.connect(self.fill_detected)
        layout.addWidget(detect)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self._accept_valid)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def _browse(self, field):
        if field in (self.directory, self.instance):
            path = QFileDialog.getExistingDirectory(self, "Game folder")
        else:
            path, _ = QFileDialog.getOpenFileName(self, "Select file")
        if path:
            field.setText(path)

    def _selected_version(self, index):
        if index > 0:
            version = self.installed_versions.currentText()
            self.version.setText(version)
            directory = self.discovery.game_directory_for(version)
            if directory:
                self.directory.setText(directory)
            self.instance.setText(self.discovery.instance_for(directory, version))
            self.mode.setCurrentText("installed")

    def _accept_valid(self):
        try:
            data = self.values()
            candidate = Profile(**data)
            candidate.validate()
            if candidate.launch_mode == "installed":
                InstalledMinecraftService().build_command(candidate)
        except (ValueError, TypeError) as exc:
            QMessageBox.warning(self, "Invalid profile", str(exc))
            return
        self.accept()

    def fill_detected(self):
        directory = self.discovery.game_directory_for(self.version.text().strip())
        if directory:
            self.directory.setText(directory)
        if self.discovery.launcher_paths:
            self.launcher.setText(self.discovery.launcher_paths[0])
        if self.discovery.java_paths:
            self.java.setText(self.discovery.java_paths[0])
        if self.version.text().strip() in self.discovery.installed_versions:
            self.mode.setCurrentText("installed")
        elif (self.mode.currentText() == "direct" and not self.command.text().strip()
                and _launcher_ready(self.launcher.text(), self.java.text())):
            self.mode.setCurrentText("tlauncher")

    def values(self) -> dict:
        return dict(name=self.name.text().strip(), minecraft_version=self.version.text().strip(),
                    profile_type=self.kind.currentText(), launch_mode=self.mode.currentText(),
                    minecraft_directory=self.directory.text().strip(), instance_directory=self.instance.text().strip(),
                    launcher_path=self.launcher.text().strip(),
                    java_path=self.java.text().strip(), ram=self.ram.text().strip(),
                    java_arguments=shlex.split(self.java_args.text()),
                    launcher_arguments=shlex.split(self.launcher_args.text()),
                    direct_command=shlex.split(self.command.text()),
                    description=self.description.toPlainText().strip(),
                    offline_username=self.username.text().strip())
