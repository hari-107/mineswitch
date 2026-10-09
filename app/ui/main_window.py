"""Native dashboard and safe profile-switch workflow."""
import logging
import os
import shlex
import subprocess

import psutil
from PySide6.QtCore import QThreadPool, QTimer
from PySide6.QtWidgets import (QComboBox, QHBoxLayout, QInputDialog, QLabel, QMainWindow, QMessageBox,
                               QPushButton, QScrollArea, QVBoxLayout, QWidget)

from app.core.discovery import DiscoveryResult, apply_discovery, discover_paths
from app.core.launcher import DirectMinecraftService, focus_process_window, launcher_window_visible
from app.core.process_manager import ProcessManager
from app.core.profile_manager import ProfileManager
from app.core.resource_monitor import BackgroundTask
from app.core.settings import SettingsManager
from app.models.profile import Profile
from app.services.tlauncher import TLauncherService
from app.services.installed_minecraft import InstalledMinecraftService, default_username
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
        self.discovery = DiscoveryResult()
        self._unavailable_versions = []
        self._startup_discovery_done = False
        self.process_manager = ProcessManager()
        self.pool = QThreadPool(self)
        self.pool.setMaxThreadCount(1)
        self._busy = False
        self._closing = False
        self._task = None
        self._last_processes = []
        self._launcher_processes = {}
        self._launcher_children = {}
        self._launcher_seen_windows = set()
        self._launcher_statuses = {}
        self._startup_watch_pid = None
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
        self.version_picker = QComboBox()
        self.version_picker.setMinimumWidth(210)
        self.version_picker.setToolTip("Installed versions that can run from local files")
        section.addWidget(self.version_picker)
        self.switch_version_button = QPushButton("Switch to version")
        self.switch_version_button.setEnabled(False)
        self.switch_version_button.clicked.connect(self.switch_selected_version)
        section.addWidget(self.switch_version_button)
        scan = QPushButton("Use paths from this PC")
        scan.clicked.connect(lambda: self.scan_installations(replace_existing=True))
        section.addWidget(scan)
        layout.addLayout(section)
        self.discovery_status = QLabel("Scanning installed Minecraft versions and Java…")
        layout.addWidget(self.discovery_status)
        self.launch_status = QLabel("")
        self.launch_status.setWordWrap(True)
        layout.addWidget(self.launch_status)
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
        self.initial_scan = QTimer(self)
        self.initial_scan.setSingleShot(True)
        self.initial_scan.timeout.connect(self.scan_installations)
        self.initial_scan.start(0)

    def _run(self, function, success, failure=None):
        if self._closing:
            return
        if self._busy:
            QTimer.singleShot(100, lambda: self._run(function, success, failure))
            return
        self._busy = True
        task = BackgroundTask(function)
        self._task = task

        def finished(value):
            self._busy = False
            self._task = None
            if not self._closing:
                success(value)

        def failed(exc):
            self._busy = False
            self._task = None
            if self._closing:
                return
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
            command_text = ""
            try:
                service = (InstalledMinecraftService() if profile.launch_mode == "installed" else
                           TLauncherService() if profile.launch_mode == "tlauncher" else DirectMinecraftService())
                command = service.build_command(profile)
                command_text = (f"{profile.minecraft_version} • Java heap {profile.ram} • offline"
                                if profile.launch_mode == "installed" else
                                subprocess.list2cmdline(command) if os.name == "nt" else shlex.join(command))
                status = "Running" if profile.id in running else "Ready"
            except Exception:
                status = "Running" if profile.id in running else "Needs setup"
            if profile.id not in running and profile.id in self._launcher_statuses:
                status = self._launcher_statuses[profile.id]
            card = ProfileCard(profile, status, command_text)
            card.launch_requested.connect(self.launch_profile)
            card.edit_requested.connect(self.edit_profile)
            card.duplicate_requested.connect(self.duplicate_profile)
            card.delete_requested.connect(self.delete_profile)
            self.profiles_layout.addWidget(card)
        self.profiles_layout.addStretch()

    def refresh_processes(self):
        if self._busy or self._closing:
            return
        try:
            profiles = self.manager.get_profiles()
        except Exception as exc:
            self.error(exc)
            return
        self._run(lambda: self.process_manager.detect_minecraft_processes(profiles), self._show_processes)

    def scan_installations(self, replace_existing=False):
        if self._closing:
            return
        first_launch = self.settings_manager.first_launch and not self._startup_discovery_done
        self.discovery_status.setText("Scanning known installation locations…")
        self._run(discover_paths,
                  lambda result: self._discovery_ready(result, first_launch, replace_existing),
                  lambda exc: self._discovery_failed(exc, first_launch))

    def _discovery_ready(self, result, first_launch, replace_existing=False):
        self.discovery = result
        try:
            changes = apply_discovery(self.settings_manager, self.manager, result, replace_existing)
            self.settings = self.settings_manager.load()
            self._show_installed_versions(result)
            self.refresh_profiles()
            versions = ", ".join(self.version_picker.itemText(index)
                                 for index in range(min(self.version_picker.count(), 4))) or "none found"
            unavailable = len(result.installed_versions) - self.version_picker.count()
            self.discovery_status.setText(
                f"Runnable versions: {versions}    ·    Unavailable: {unavailable}"
                f"    ·    Java: {'found' if result.java_paths else 'not found'}"
                f"    ·    Profiles updated: {changes.profiles_updated}")
            self.discovery_status.setToolTip("\n".join((*result.minecraft_directories,
                                                        *result.java_paths, *self._unavailable_versions)))
            self.statusBar().showMessage(
                f"PC scan complete: {changes.profiles_updated} profile(s), "
                f"{len(changes.settings_fields)} setting(s) updated.", 7000)
        except Exception as exc:
            self.error(exc)
        if first_launch:
            self.open_settings(welcome=True)
        elif not self._startup_discovery_done and self.settings["start_minimized"]:
            self.showMinimized()
        self._startup_discovery_done = True
        self.refresh_processes()

    def _discovery_failed(self, exc, first_launch):
        log.error("Local discovery failed: %s", exc)
        self.discovery_status.setText("Could not scan this PC. Set paths manually in Settings.")
        if first_launch:
            self.open_settings(welcome=True)
        self._startup_discovery_done = True
        self.refresh_processes()

    def _show_installed_versions(self, result):
        self.version_picker.clear()
        self._unavailable_versions = []
        service = InstalledMinecraftService()
        for version in result.installed_versions:
            directory = result.game_directory_for(version)
            candidate = Profile(name=version, minecraft_version=version,
                                minecraft_directory=directory, launch_mode="installed",
                                ram="512M", offline_username=default_username())
            try:
                service.build_command(candidate)
            except Exception as exc:
                log.info("Installed version %s is unavailable: %s", version, exc)
                self._unavailable_versions.append(f"{version}: {exc}")
                continue
            self.version_picker.addItem(version)
        self.switch_version_button.setEnabled(self.version_picker.count() > 0)

    def switch_selected_version(self):
        version = self.version_picker.currentText()
        if not version:
            return
        try:
            profile = next((item for item in self.manager.get_profiles()
                            if item.launch_mode == "installed" and item.minecraft_version == version), None)
            if profile is None:
                username = next((item.offline_username for item in self.manager.get_profiles()
                                 if item.launch_mode == "installed" and item.offline_username), default_username())
                profile = self.manager.create_profile(Profile(
                    name=version, minecraft_version=version,
                    minecraft_directory=self.discovery.game_directory_for(version),
                    launch_mode="installed", ram="512M", offline_username=username))
                self.refresh_profiles()
            self.launch_profile(profile.id)
        except Exception as exc:
            self.error(exc)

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
        username = next((item.offline_username for item in self.manager.get_profiles()
                         if item.launch_mode == "installed" and item.offline_username), default_username())
        default = Profile(minecraft_directory=self.settings["minecraft_directory"],
                          launcher_path=self.settings["tlauncher_path"], java_path=self.settings["java_path"],
                          launch_mode="installed", ram="512M", offline_username=username)
        dialog = ProfileDialog(default, self, discovery=self.discovery)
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
        dialog = ProfileDialog(profile, self, discovery=self.discovery)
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
        launcher = (InstalledMinecraftService() if profile.launch_mode == "installed" else
                    TLauncherService() if profile.launch_mode == "tlauncher" else DirectMinecraftService())
        try:
            launcher.build_command(profile)
        except Exception as exc:
            self.error(exc)
            return
        if profile.launch_mode == "installed":
            self._startup_watch_pid = None
            self.statusBar().showMessage(f"Switching to {profile.minecraft_version}…")
            self._run(lambda: self.process_manager.switch_to_profile(
                profile, self.manager.get_profiles(), lambda: launcher.launch(profile)),
                lambda result: self._installed_ready(profile, result))
            return
        if profile.launch_mode == "tlauncher":
            QMessageBox.information(self, "TLauncher version selection",
                                    "MineSwitch can start TLauncher, but cannot select a version through a verified interface. "
                                    "Select the intended version in TLauncher before starting Minecraft.")
        self._run(lambda: self.process_manager.detect_minecraft_processes(self.manager.get_profiles()),
                  lambda processes: self._resolve_launch(profile, launcher, processes))

    def _installed_ready(self, profile, result):
        pid, action, previous = result
        self.statusBar().showMessage(f"{profile.minecraft_version} {action} (PID {pid})", 8000)
        self._focus_installed(pid, attempts=10 if action == "started" else 2)
        if action == "started":
            self._startup_watch_pid = pid
            QTimer.singleShot(5000, lambda: self._watch_installed_startup(profile, pid, previous, 6))
        self.refresh_processes()

    def _watch_installed_startup(self, profile, pid, previous, checks):
        if self._closing or self._startup_watch_pid != pid:
            return
        if self.process_manager.is_managed_process(pid):
            if checks > 0:
                QTimer.singleShot(5000, lambda: self._watch_installed_startup(
                    profile, pid, previous, checks - 1))
            else:
                self._startup_watch_pid = None
            return
        self._startup_watch_pid = None

        def restored(_):
            self.refresh_processes()
            self.error(RuntimeError(f"{profile.minecraft_version} exited during startup. "
                                    f"See logs/game-{profile.id}.log for details."))

        self._run(lambda: [self.process_manager.resume_process(old_pid) for old_pid in previous
                           if self.process_manager.is_managed_process(old_pid)], restored)

    def _focus_installed(self, pid, attempts):
        if os.name != "nt" or focus_process_window(pid) or attempts <= 0:
            return
        QTimer.singleShot(1000, lambda: self._focus_installed(pid, attempts - 1))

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
            return process
        def started(process):
            if profile.launch_mode == "tlauncher":
                self._launcher_processes[profile.id] = process
                self._launcher_children[profile.id] = {}
                self._launcher_seen_windows.discard(profile.id)
                self._launcher_statuses[profile.id] = "Opening TLauncher"
                self.launch_status.setText(f"Opening TLauncher for {profile.name} (PID {process.pid})…")
                self._watch_launcher(profile, process)
            else:
                self.statusBar().showMessage(f"Started {profile.name} (PID {process.pid})", 5000)
            self.refresh_processes()
        self._run(work, started)

    def _watch_launcher(self, profile, process, checks=0):
        if self._closing:
            return
        if self._launcher_processes.get(profile.id) is not process:
            return
        children = self._launcher_children[profile.id]
        if process.poll() is None:
            try:
                for child in psutil.Process(process.pid).children(recursive=True):
                    children[child.pid] = child.create_time()
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                pass
        active_children = []
        for pid, started_at in list(children.items()):
            try:
                if abs(psutil.Process(pid).create_time() - started_at) < 0.01:
                    active_children.append(pid)
                else:
                    children.pop(pid)
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                children.pop(pid)
        exit_code = process.poll()
        if exit_code is not None and not active_children:
            self._launcher_processes.pop(profile.id, None)
            self._launcher_children.pop(profile.id, None)
            self._launcher_statuses.pop(profile.id, None)
            self.launch_status.setText(f"TLauncher for {profile.name} closed (code {exit_code}).")
            self.refresh_profiles()
            if checks < 15 and profile.id not in self._launcher_seen_windows:
                self.error(RuntimeError(f"TLauncher exited before showing a window (code {exit_code}). "
                                        "Check the TLauncher startup logs for details."))
            self._launcher_seen_windows.discard(profile.id)
            return
        visible = None if os.name != "nt" else any(launcher_window_visible(pid) for pid in active_children)
        if not visible and exit_code is None:
            visible = launcher_window_visible(process.pid)
        if visible:
            self._launcher_seen_windows.add(profile.id)
            if self._launcher_statuses.get(profile.id) != "TLauncher open":
                self._launcher_statuses[profile.id] = "TLauncher open"
                self.launch_status.setText(f"TLauncher is open for {profile.name}. Select the version and start Minecraft there.")
                self.refresh_profiles()
        elif checks >= 15:
            if visible is False:
                status = "TLauncher running without a visible window"
                message = (f"TLauncher is running (PID {process.pid}) but has no visible window. "
                           "Its startup may be waiting on a network request; check TLauncher logs.")
            else:
                status = "TLauncher still starting"
                message = f"TLauncher is still running (PID {process.pid}); check its startup logs if it does not open."
            if self._launcher_statuses.get(profile.id) != status:
                self._launcher_statuses[profile.id] = status
                self.launch_status.setText(message)
                self.refresh_profiles()
        QTimer.singleShot(2000, lambda: self._watch_launcher(profile, process, checks + 1))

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

    def open_settings(self, welcome=False):
        dialog = SettingsDialog(self.settings, welcome, self, discovery=self.discovery)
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

    def closeEvent(self, event):
        self._closing = True
        self.timer.stop()
        self.initial_scan.stop()
        self.pool.clear()
        self.pool.waitForDone()
        super().closeEvent(event)
