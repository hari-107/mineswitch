from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QLineEdit, QPushButton, QVBoxLayout


class ProfileCard(QFrame):
    launch_requested = Signal(str)
    edit_requested = Signal(str)
    duplicate_requested = Signal(str)
    delete_requested = Signal(str)

    def __init__(self, profile, status="Ready", command="", parent=None, *, setup_error=""):
        super().__init__(parent)
        self.setObjectName("card")
        self.setMinimumWidth(275)
        self.setMaximumWidth(420)
        layout = QVBoxLayout(self)
        title = QLabel(profile.name)
        title.setObjectName("cardTitle")
        layout.addWidget(title)
        layout.addWidget(QLabel(f"Minecraft {profile.minecraft_version}  ·  {profile.profile_type}"))
        layout.addWidget(QLabel(f"● {status}"))
        if setup_error and status == "Needs setup":
            reason = QLabel(setup_error)
            reason.setTextFormat(Qt.TextFormat.PlainText)
            reason.setWordWrap(True)
            layout.addWidget(reason)
        if command:
            layout.addWidget(QLabel("Launch settings" if profile.launch_mode == "installed" else "Command from this PC"))
            self.command_preview = QLineEdit(command)
            self.command_preview.setCursorPosition(0)
            self.command_preview.setReadOnly(True)
            self.command_preview.setToolTip(command)
            layout.addWidget(self.command_preview)
        row = QHBoxLayout()
        launch_text = ("Switch / Resume" if profile.launch_mode == "installed" else
                       "Open TLauncher" if profile.launch_mode == "tlauncher" else "Launch")
        for caption, signal in [(launch_text, self.launch_requested), ("Edit", self.edit_requested),
                                ("Duplicate", self.duplicate_requested), ("Delete", self.delete_requested)]:
            button = QPushButton(caption)
            button.clicked.connect(lambda _, s=signal, pid=profile.id: s.emit(pid))
            row.addWidget(button)
        layout.addLayout(row)
