from PySide6.QtCore import Signal
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QPushButton, QVBoxLayout


class ProcessCard(QFrame):
    stop_requested = Signal(int)
    suspend_requested = Signal(int)
    resume_requested = Signal(int)

    def __init__(self, info, parent=None):
        super().__init__(parent)
        self.setObjectName("card")
        layout = QVBoxLayout(self)
        title = QLabel(f"{info.profile_name}  ·  Minecraft {info.minecraft_version}")
        title.setObjectName("cardTitle")
        layout.addWidget(title)
        layout.addWidget(QLabel(f"● {info.status}    PID {info.pid}    CPU {info.cpu:.1f}%    "
                                f"RAM {info.ram / 1024**3:.2f} GB    Runtime {info.runtime}"))
        if info.managed:
            row = QHBoxLayout()
            stop = QPushButton("Stop")
            stop.clicked.connect(lambda: self.stop_requested.emit(info.pid))
            row.addWidget(stop)
            if info.status == "Suspended":
                resume = QPushButton("Resume")
                resume.clicked.connect(lambda: self.resume_requested.emit(info.pid))
                row.addWidget(resume)
            else:
                suspend = QPushButton("Suspend")
                suspend.clicked.connect(lambda: self.suspend_requested.emit(info.pid))
                row.addWidget(suspend)
            layout.addLayout(row)
