"""Native dashboard and safe profile-switch workflow."""
import logging
import os
from dataclasses import replace
import shlex
import subprocess
import time

import psutil
from PySide6.QtCore import Qt, QThreadPool, QTimer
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
from app.utils.paths import LOG_DIR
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
        self._foreground_pid = None
        self._pending_launch = None
        self._startup_started = 0.0
        self._startup_log_offset = 0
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
        self.discovery_status.setWordWrap(True)
        layout.addWidget(self.discovery_status)
        self.version_details = QLabel()
        self.version_details.setWordWrap(True)
        self.version_details.setTextFormat(Qt.TextFormat.PlainText)
        self.version_picker.currentIndexChanged.connect(self._show_version_details)
        layout.addWidget(self.version_details)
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
        self.refresh_profiles(scanning=True)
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

    @staticmethod
    def _profile_preview(profile):
        if profile.launch_mode == "installed":
            _, mods = InstalledMinecraftService().prepare(profile)
            summary = f"{mods.summary} • " if mods else ""
            return f"{summary}Java heap {profile.ram} • offline"
        service = TLauncherService() if profile.launch_mode == "tlauncher" else DirectMinecraftService()
        command = service.build_command(profile)
        return subprocess.list2cmdline(command) if os.name == "nt" else shlex.join(command)

    def refresh_profiles(self, *, scanning=False):
        self._clear(self.profiles_layout)
        try:
            profiles = self.manager.get_profiles()
        except Exception as exc:
            self.error(exc)
            return
        running = {p.profile_id: "Loading…" if p.pid == self._startup_watch_pid else p.status
                   for p in self._last_processes}
        for profile in profiles:
            command_text = ""
            setup_error = ""
            if scanning and profile.launch_mode == "installed":
                status = "Checking installation…"
            else:
                try:
                    command_text = self._profile_preview(profile)
                    status = "Ready"
                except Exception as exc:
                    status = "Needs setup"
                    setup_error = str(exc)
            status = running.get(profile.id, self._launcher_statuses.get(profile.id, status))
            card = ProfileCard(profile, status, command_text, setup_error=setup_error)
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
        self._run(self._scan_local_versions,
                  lambda result: self._discovery_ready(result, first_launch, replace_existing),
                  lambda exc: self._discovery_failed(exc, first_launch))

    def _discovery_ready(self, scan, first_launch, replace_existing=False):
        result, runnable, self._unavailable_versions = scan
        self.discovery = result
        try:
            changes = apply_discovery(self.settings_manager, self.manager, result, replace_existing)
            self.settings = self.settings_manager.load()
            self.version_picker.clear()
            for version, mods in runnable.items():
                self.version_picker.addItem(version, mods)
            self._show_version_details()
            self.switch_version_button.setEnabled(bool(runnable))
            self.refresh_profiles()
            versions = ", ".join(list(runnable)[:4]) or "none found"
            unavailable = len(self._unavailable_versions)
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

    def _scan_local_versions(self):
        """Check local metadata and libraries in the discovery worker."""
        profiles = self.manager.get_profiles()
        roots = (self.settings["minecraft_directory"], *(p.minecraft_directory for p in profiles))
        result = discover_paths(extra_directories=roots)
        runnable = {}
        unavailable = []
        service = InstalledMinecraftService()
        for version in result.installed_versions:
            directory = result.game_directory_for(version)
            saved = next((p for p in profiles if p.launch_mode == "installed"
                          and p.minecraft_version == version and p.minecraft_directory == directory), None)
            candidate = saved or Profile(name=version, minecraft_version=version,
                                         minecraft_directory=directory, launch_mode="installed",
                                         ram="512M", offline_username=default_username())
            if not candidate.instance_directory:
                candidate = replace(candidate, instance_directory=result.instance_for(directory, version))
            try:
                _, mods = service.prepare(candidate)
            except Exception as exc:
                log.info("Installed version %s is unavailable: %s", version, exc)
                unavailable.append(f"{version}: {exc}")
                continue
            runnable[version] = mods
        return result, runnable, unavailable

    def _show_version_details(self):
        mods = self.version_picker.currentData()
        action = "Sleep" if self.settings["switch_action"] == "sleep" else "Shut down"
        text = f"{action} the previous game before switching"
        tooltip = ""
        if mods is not None:
            text = f"{mods.summary} · {text}"
            tooltip = "\n".join([str(mods.folder), *(p.name for p in mods.selected),
                                 *(f"Skipped: {p.name}" for p in mods.skipped)])
        self.version_details.setText(text)
        self.version_details.setToolTip(tooltip)

    def switch_selected_version(self):
        version = self.version_picker.currentText()
        if not version:
            return
        try:
            directory = self.discovery.game_directory_for(version)
            profile = next((item for item in self.manager.get_profiles()
                            if item.launch_mode == "installed" and item.minecraft_version == version
                            and item.minecraft_directory == directory), None)
            if profile is None:
                username = next((item.offline_username for item in self.manager.get_profiles()
                                 if item.launch_mode == "installed" and item.offline_username), default_username())
                profile = self.manager.create_profile(Profile(
                    name=version, minecraft_version=version,
                    minecraft_directory=directory,
                    instance_directory=self.discovery.instance_for(directory, version),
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
        if self._foreground_pid in previous - current and self._startup_watch_pid is None:
            self._foreground_pid = None
            self.launch_status.clear()
        self._last_processes = processes
        self._clear(self.process_layout)
        if not processes:
            self.process_layout.addWidget(QLabel("No matching Minecraft processes found."))
        if any(item.managed and item.status == "Suspended" for item in processes):
            self.process_layout.addWidget(QLabel("Games paused by MineSwitch will resume when you close it."))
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

    def launch_profile(self, profile_id, *, resume_pid=None):
        if self._closing:
            return
        if self._busy:
            if self._pending_launch is None:
                QTimer.singleShot(100, self._launch_pending)
            self._pending_launch = profile_id, resume_pid
            return
        self._pending_launch = None
        profile = self.manager.get_profile(profile_id)
        if profile is None:
            self.error(ValueError("Profile no longer exists"))
            return
        if profile.launch_mode == "installed" or resume_pid is not None:
            self._switch_game(profile, resume_pid)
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

    def _launch_pending(self):
        if self._pending_launch is not None:
            profile_id, pid = self._pending_launch
            self._pending_launch = None
            self.launch_profile(profile_id, resume_pid=pid)

    def _switch_game(self, profile, resume_pid):
        action = self.settings["switch_action"]
        self.launch_status.setText(f"Switching to {profile.minecraft_version}…")
        launcher = InstalledMinecraftService()

        def switch():
            return self.process_manager.switch_to_profile(
                profile, self.manager.get_profiles(), lambda: launcher.launch(profile),
                switch_action=action, resume_pid=resume_pid, preflight=lambda: launcher.build_command(profile))

        def failed(exc):
            self.launch_status.setText(f"Could not switch to {profile.minecraft_version}.")
            self.refresh_processes()
            self.error(exc)

        self._run(switch, lambda result: self._installed_ready(profile, result, launcher.log_offset), failed)

    def _installed_ready(self, profile, result, log_offset=0):
        pid, action, previous = result
        self._foreground_pid = pid
        self.statusBar().showMessage(f"{profile.minecraft_version} {action} (PID {pid})", 8000)
        self._focus_installed(pid, attempts=10 if action == "started" else 2)
        if action == "started":
            self._startup_watch_pid = pid
            self._startup_started = time.monotonic()
            self._startup_log_offset = log_offset
            self.launch_status.setText(f"Loading {profile.minecraft_version}…")
            QTimer.singleShot(1000, lambda: self._watch_installed_startup(profile, pid, previous, 180))
        elif self._startup_watch_pid != pid:
            self._startup_watch_pid = None
            self.launch_status.setText(f"{profile.minecraft_version} {action}.")
        self.refresh_processes()

    def _rendering_started(self, profile):
        # Only consult the current launch's output. The log is appended across restarts.
        try:
            with (LOG_DIR / f"game-{profile.id}.log").open("rb") as handle:
                end = handle.seek(0, os.SEEK_END)
                handle.seek(max(self._startup_log_offset, end - 65536))
                output = handle.read(65536)
        except OSError:
            return False
        return b"Sound engine started" in output or b"textures/atlas/" in output

    def _watch_installed_startup(self, profile, pid, previous, checks):
        if self._closing or self._startup_watch_pid != pid:
            return
        if self._busy:
            QTimer.singleShot(250, lambda: self._watch_installed_startup(profile, pid, previous, checks))
            return
        if self.process_manager.is_managed_process(pid):
            elapsed = int(time.monotonic() - self._startup_started)
            if checks > 0 and not self._rendering_started(profile):
                self.launch_status.setText(f"Loading {profile.minecraft_version}… {elapsed}s")
                QTimer.singleShot(1000, lambda: self._watch_installed_startup(
                    profile, pid, previous, checks - 1))
            else:
                self._startup_watch_pid = None
                self.launch_status.setText(f"{profile.minecraft_version} is running (PID {pid}).")
                self.refresh_processes()
            return
        self._startup_watch_pid = None
        self.launch_status.setText(f"{profile.minecraft_version} exited during startup.")

        def restored(_):
            self.refresh_processes()
            self.error(RuntimeError(f"{profile.minecraft_version} exited during startup. "
                                    f"See logs/game-{profile.id}.log for details."))

        self._run(lambda: [self.process_manager.resume_process(old_pid) for old_pid in previous
                           if self.process_manager.is_managed_process(old_pid)], restored)

    def _focus_installed(self, pid, attempts):
        if (self._closing or pid != self._foreground_pid or os.name != "nt"
                or not self.process_manager.is_managed_process(pid)
                or focus_process_window(pid) or attempts <= 0):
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
        if self._startup_watch_pid == pid:
            self._startup_watch_pid = None
            self.launch_status.clear()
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
            if self._startup_watch_pid == pid:
                self._startup_watch_pid = None
                self.launch_status.clear()
            self._run(lambda: self.process_manager.suspend_process(pid), lambda _: self.refresh_processes())

    def resume_process(self, pid):
        info = next((p for p in self._last_processes if p.pid == pid and p.managed), None)
        if info:
            self.launch_profile(info.profile_id, resume_pid=pid)

    def open_settings(self, welcome=False):
        dialog = SettingsDialog(self.settings, welcome, self, discovery=self.discovery)
        if dialog.exec():
            try:
                self.settings_manager.save(dialog.values())
                self.settings = self.settings_manager.load()
                self.timer.setInterval(self.settings["refresh_interval"] * 1000)
                self._show_version_details()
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
        # A switch in the worker may have paused a game since the last GUI refresh.
        failed = self.process_manager.resume_suspended_on_exit()
        if failed:
            answer = QMessageBox.warning(
                self, "Games may still be paused",
                f"MineSwitch could not resume these processes: {', '.join(map(str, failed))}.\n"
                "Closing will give up control of these games. Close anyway?",
                QMessageBox.StandardButton.Cancel | QMessageBox.StandardButton.Close,
                QMessageBox.StandardButton.Cancel)
            if answer != QMessageBox.StandardButton.Close:
                event.ignore()
                self._closing = False
                self._busy = False
                self._task = None
                self.timer.start()
                self.refresh_processes()
                return
        super().closeEvent(event)
