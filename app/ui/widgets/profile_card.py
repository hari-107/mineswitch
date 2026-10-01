from PySide6.QtCore import Signal
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QPushButton, QVBoxLayout


class ProfileCard(QFrame):
    launch_requested = Signal(str)
    edit_requested = Signal(str)
    duplicate_requested = Signal(str)
    delete_requested = Signal(str)

    def __init__(self, profile, status="Ready", parent=None):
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
        row = QHBoxLayout()
        for caption, signal in [("Launch", self.launch_requested), ("Edit", self.edit_requested),
                                ("Duplicate", self.duplicate_requested), ("Delete", self.delete_requested)]:
            button = QPushButton(caption)
            button.clicked.connect(lambda _, s=signal, pid=profile.id: s.emit(pid))
            row.addWidget(button)
        layout.addLayout(row)
