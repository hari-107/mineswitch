"""Native dashboard and safe profile-switch workflow."""
import logging

from PySide6.QtCore import QThreadPool, QTimer
from PySide6.QtWidgets import (QHBoxLayout, QInputDialog, QLabel, QMainWindow, QMessageBox,
                               QPushButton, QScrollArea, QVBoxLayout, QWidget)

from app.core.launcher import DirectMinecraftService
from app.core.process_manager import ProcessManager
from app.core.profile_manager import ProfileManager
from app.core.resource_monitor import BackgroundTask
from app.core.settings import SettingsManager
from app.models.profile import Profile
from app.services.tlauncher import TLauncherService
from app.ui.profile_dialog import ProfileDialog
from app.ui.settings_dialog import SettingsDialog
from app.ui.widgets.process_card import ProcessCard
from app.ui.widgets.profile_card import ProfileCard

log = logging.getLogger("mineswitch.ui")
STYLE = """
QWidget { background: #151922; color: #e9eef8; font: 13px 'Sans Serif'; }
QFrame#card { background: #232a36; border: 1px solid #394353; border-radius: 12px; margin: 5px; padding: 12px; }
QLabel#heading { font-size: 20px; font-weight: 700; }
QLabel#cardTitle { font-size: 16px; font-weight: 700; }
QPushButton { background: #333e51; border: 1px solid #50617c; border-radius: 7px; padding: 7px 10px; }
QPushButton:hover { background: #465878; }
QLineEdit, QTextEdit, QComboBox, QSpinBox { background: #202735; border: 1px solid #50617c; border-radius: 5px; padding: 5px; }
"""


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.manager = ProfileManager()
        self.settings_manager = SettingsManager()
        self.settings = self.settings_manager.load()
        self.process_manager = ProcessManager()
        self.pool = QThreadPool(self)
        self.pool.setMaxThreadCount(1)
        self._busy = False
        self._task = None
        self._last_processes = []
        self.setWindowTitle("MineSwitch")
        self.resize(1000, 720)
        self.setStyleSheet(STYLE)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        self.setCentralWidget(scroll)
        body = QWidget()
        scroll.setWidget(body)
        layout = QVBoxLayout(body)
        header = QHBoxLayout()
        title = QLabel("MineSwitch")
        title.setObjectName("heading")
        header.addWidget(title)
        header.addStretch()
        settings_button = QPushButton("⚙ Settings")
        settings_button.clicked.connect(self.open_settings)
        header.addWidget(settings_button)
        layout.addLayout(header)
        section = QHBoxLayout()
        heading = QLabel("Minecraft Profiles")
        heading.setObjectName("heading")
        section.addWidget(heading)
        section.addStretch()
        add = QPushButton("+ Add Profile")
        add.clicked.connect(self.add_profile)
        section.addWidget(add)
        layout.addLayout(section)
        self.profiles_host = QWidget()
        self.profiles_layout = QHBoxLayout(self.profiles_host)
        layout.addWidget(self.profiles_host)
        active = QLabel("Active Processes")
        active.setObjectName("heading")
        layout.addWidget(active)
        self.process_host = QWidget()
        self.process_layout = QVBoxLayout(self.process_host)
        layout.addWidget(self.process_host)
        layout.addStretch()
        self.refresh_profiles()
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.refresh_processes)
        self.timer.start(self.settings["refresh_interval"] * 1000)
        QTimer.singleShot(0, self.first_launch)
        QTimer.singleShot(100, self.refresh_processes)

    def _run(self, function, success, failure=None):
        if self._busy:
            QTimer.singleShot(100, lambda: self._run(function, success, failure))
            return
        self._busy = True
        task = BackgroundTask(function)
        self._task = task

        def finished(value):
            self._busy = False
            self._task = None
            success(value)

        def failed(exc):
            self._busy = False
            self._task = None
            if failure:
                failure(exc)
            else:
                self.error(exc)

        task.signals.finished.connect(finished)
        task.signals.failed.connect(failed)
        self.pool.start(task)

    @staticmethod
    def _clear(layout):
        while layout.count():
            item = layout.takeAt(0)
            if item.widget():
                item.widget().deleteLater()

    def refresh_profiles(self):
        self._clear(self.profiles_layout)
        try:
            profiles = self.manager.get_profiles()
        except Exception as exc:
            self.error(exc)
            return
        running = {p.profile_id for p in self._last_processes}
        for profile in profiles:
            if profile.id in running:
                status = "Running"
            else:
                try:
                    service = TLauncherService() if profile.launch_mode == "tlauncher" else DirectMinecraftService()
                    service.build_command(profile)
                    status = "Ready"
                except Exception:
                    status = "Needs setup"
            card = ProfileCard(profile, status)
            card.launch_requested.connect(self.launch_profile)
            card.edit_requested.connect(self.edit_profile)
            card.duplicate_requested.connect(self.duplicate_profile)
            card.delete_requested.connect(self.delete_profile)
            self.profiles_layout.addWidget(card)
        self.profiles_layout.addStretch()

    def refresh_processes(self):
        if self._busy:
            return
        try:
            profiles = self.manager.get_profiles()
        except Exception as exc:
            self.error(exc)
            return
        self._run(lambda: self.process_manager.detect_minecraft_processes(profiles), self._show_processes)

    def _show_processes(self, processes):
        previous = {p.pid for p in self._last_processes if p.managed}
        current = {p.pid for p in processes if p.managed}
        if previous - current:
            self.statusBar().showMessage("A managed Minecraft process exited.", 6000)
        self._last_processes = processes
        self._clear(self.process_layout)
        if not processes:
            self.process_layout.addWidget(QLabel("No matching Minecraft processes found."))
        for info in processes:
            card = ProcessCard(info)
            card.stop_requested.connect(self.stop_process)
            card.suspend_requested.connect(self.suspend_process)
            card.resume_requested.connect(self.resume_process)
            self.process_layout.addWidget(card)
        self.refresh_profiles()

    def add_profile(self):
        default = Profile(minecraft_directory=self.settings["minecraft_directory"],
                          launcher_path=self.settings["tlauncher_path"], java_path=self.settings["java_path"],
                          launch_mode="tlauncher" if self.settings["tlauncher_path"] else "direct")
        dialog = ProfileDialog(default, self)
        dialog.setWindowTitle("Add profile")
        if dialog.exec():
            try:
                self.manager.create_profile(Profile(**dialog.values()))
                self.refresh_profiles()
            except Exception as exc:
                self.error(exc)

    def edit_profile(self, profile_id):
        profile = self.manager.get_profile(profile_id)
        if profile is None:
            return
        dialog = ProfileDialog(profile, self)
        if dialog.exec():
            try:
                self.manager.update_profile(profile_id, **dialog.values())
                self.refresh_profiles()
            except Exception as exc:
                self.error(exc)

    def duplicate_profile(self, profile_id):
        profile = self.manager.get_profile(profile_id)
        if profile is None:
            return
        name, ok = QInputDialog.getText(self, "Duplicate profile", "New profile name:", text=f"{profile.name} Copy")
        if ok:
            try:
                self.manager.duplicate_profile(profile_id, name)
                self.refresh_profiles()
            except Exception as exc:
                self.error(exc)

    def delete_profile(self, profile_id):
        profile = self.manager.get_profile(profile_id)
        if profile is None:
            return
        answer = QMessageBox.question(self, "Delete profile", f'Delete "{profile.name}" profile?\n\n'
                                      "This only removes the MineSwitch profile.\nYour Minecraft files will NOT be deleted.",
                                      QMessageBox.StandardButton.Cancel | QMessageBox.StandardButton.Yes,
                                      QMessageBox.StandardButton.Cancel)
        if answer == QMessageBox.StandardButton.Yes:
            try:
                self.manager.delete_profile(profile_id)
                self.refresh_profiles()
            except Exception as exc:
                self.error(exc)

    def launch_profile(self, profile_id):
        if self._busy:
            QTimer.singleShot(100, lambda: self.launch_profile(profile_id))
            return
        profile = self.manager.get_profile(profile_id)
        if profile is None:
            self.error(ValueError("Profile no longer exists"))
            return
        launcher = TLauncherService() if profile.launch_mode == "tlauncher" else DirectMinecraftService()
        try:
            launcher.build_command(profile)
        except Exception as exc:
            self.error(exc)
            return
        if profile.launch_mode == "tlauncher":
            QMessageBox.information(self, "TLauncher version selection",
                                    "MineSwitch can start TLauncher, but cannot select a version through a verified interface. "
                                    "Select the intended version in TLauncher before starting Minecraft.")
        self._run(lambda: self.process_manager.detect_minecraft_processes(self.manager.get_profiles()),
                  lambda processes: self._resolve_launch(profile, launcher, processes))

    def _resolve_launch(self, profile, launcher, processes):
        self._show_processes(processes)
        same = [p for p in processes if p.profile_id == profile.id]
        if same:
            QMessageBox.information(self, "Already running", f"{profile.name} already has a matching Minecraft process.")
            return
        conflicts = [p for p in processes if p.managed and p.profile_id != profile.id and p.status != "Suspended"]
        if conflicts:
            names = ", ".join(f"{p.profile_name} (PID {p.pid})" for p in conflicts)
            box = QMessageBox(self)
            box.setWindowTitle("Minecraft is running")
            box.setText(f"{names} is currently running. Choose an action.")
            stop = box.addButton("Stop and launch", QMessageBox.ButtonRole.AcceptRole)
            suspend = box.addButton("Suspend and launch", QMessageBox.ButtonRole.ActionRole)
            box.addButton("Cancel", QMessageBox.ButtonRole.RejectRole)
            box.setDefaultButton(stop)
            box.exec()
            chosen = box.clickedButton()
            if chosen == stop:
                self._continue_stopping(conflicts, profile, launcher)
            elif chosen == suspend and self._confirm_suspend():
                self._run(lambda: [self.process_manager.suspend_process(p.pid) for p in conflicts],
                          lambda _: self._start_profile(profile, launcher))
            return
        self._start_profile(profile, launcher)

    def _continue_stopping(self, conflicts, profile, launcher):
        if not conflicts:
            self._start_profile(profile, launcher)
            return
        current, *remaining = conflicts

        def stopped(ok):
            if ok:
                self._continue_stopping(remaining, profile, launcher)
            elif self._confirm_force(current.pid):
                self._run(lambda: self.process_manager.stop_process(current.pid, force=True),
                          lambda success: self._continue_stopping(remaining, profile, launcher) if success else None)

        self._run(lambda: self.process_manager.stop_process(current.pid), stopped)

    def _start_profile(self, profile, launcher):
        def work():
            process = launcher.launch(profile)
            self.process_manager.register(process.pid, profile.id, profile.minecraft_directory,
                                          profile.minecraft_version,
                                          launcher=profile.launch_mode == "tlauncher")
            return process.pid
        def started(pid):
            self.statusBar().showMessage(f"Started {profile.name} (PID {pid})", 5000)
            self.refresh_processes()
        self._run(work, started)

    def stop_process(self, pid):
        if self.settings["confirm_before_stopping"]:
            answer = QMessageBox.question(self, "Stop Minecraft", f"Stop MineSwitch-managed process {pid}?",
                                          QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
                                          QMessageBox.StandardButton.Cancel)
            if answer != QMessageBox.StandardButton.Yes:
                return
        self._run(lambda: self.process_manager.stop_process(pid), lambda ok: self._after_user_stop(pid, ok))

    def _after_user_stop(self, pid, ok):
        if not ok and self._confirm_force(pid):
            self._run(lambda: self.process_manager.stop_process(pid, force=True), lambda _: self.refresh_processes())
        else:
            self.refresh_processes()

    def _confirm_force(self, pid):
        answer = QMessageBox.question(self, "Force stop?", f"Process {pid} did not stop gracefully. Force kill it?\nUnsaved game data may be lost.",
                                      QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
                                      QMessageBox.StandardButton.Cancel)
        return answer == QMessageBox.StandardButton.Yes

    def _confirm_suspend(self):
        answer = QMessageBox.warning(self, "Suspend Minecraft",
                                     "Suspending Minecraft freezes the process in memory.\nUnsaved game state may be affected.",
                                     QMessageBox.StandardButton.Cancel | QMessageBox.StandardButton.Yes,
                                     QMessageBox.StandardButton.Cancel)
        return answer == QMessageBox.StandardButton.Yes

    def suspend_process(self, pid):
        if self._confirm_suspend():
            self._run(lambda: self.process_manager.suspend_process(pid), lambda _: self.refresh_processes())

    def resume_process(self, pid):
        self._run(lambda: self.process_manager.resume_process(pid), lambda _: self.refresh_processes())

    def first_launch(self):
        if self.settings_manager.first_launch:
            self.open_settings(welcome=True)
        elif self.settings["start_minimized"]:
            self.showMinimized()

    def open_settings(self, welcome=False):
        dialog = SettingsDialog(self.settings, welcome, self)
        if dialog.exec():
            try:
                self.settings_manager.save(dialog.values())
                self.settings = self.settings_manager.load()
                self.timer.setInterval(self.settings["refresh_interval"] * 1000)
            except Exception as exc:
                self.error(exc)

    def error(self, exc):
        log.error("UI operation failed: %s", exc, exc_info=exc)
        QMessageBox.critical(self, "MineSwitch", str(exc))
