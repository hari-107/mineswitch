"""Offscreen construction test; skipped if the optional GUI dependency is absent."""
import json
import os
import sys
from types import SimpleNamespace

import psutil
import pytest

os.environ["QT_QPA_PLATFORM"] = "offscreen"
pytest.importorskip("PySide6")

from PySide6.QtCore import QEvent
from PySide6.QtWidgets import QApplication, QLabel, QPushButton

from app.core.profile_manager import ProfileManager
from app.core.discovery import DiscoveryResult, discover_paths
from app.core.settings import SettingsManager
from app.models.profile import Profile
from app.ui.profile_dialog import ProfileDialog
from app.ui.settings_dialog import SettingsDialog
import app.ui.main_window as ui_module
from tests.test_installed_minecraft import _installed_version
from tests.test_fabric_mods import _fabric, _mod

# Keep the Qt application alive until all test windows and queued callbacks are gone.
QT_APP = QApplication.instance() or QApplication([])


@pytest.fixture(autouse=True)
def cleanup_windows():
    """Flush queued widget deletions while the offscreen QApplication is still alive."""
    yield
    for window in QT_APP.topLevelWidgets():
        if isinstance(window, (ui_module.MainWindow, ProfileDialog, SettingsDialog)):
            window.deleteLater()
    QT_APP.sendPostedEvents(None, QEvent.Type.DeferredDelete)


def test_main_window_constructs_with_two_profiles(tmp_path, monkeypatch):
    profiles = ProfileManager(tmp_path / "profiles.json")
    profiles.create_profile(Profile(name="Single Player", minecraft_version="26.3"))
    profiles.create_profile(Profile(name="Multiplayer", minecraft_version="26.2"))
    settings = SettingsManager(tmp_path / "settings.json")
    settings.save({})
    monkeypatch.setattr(ui_module, "ProfileManager", lambda: profiles)
    monkeypatch.setattr(ui_module, "SettingsManager", lambda: settings)
    monkeypatch.setattr(ui_module, "discover_paths", lambda **kwargs: DiscoveryResult())
    app = QApplication.instance() or QApplication([])
    window = ui_module.MainWindow()
    window.show()
    app.processEvents()
    assert window.isVisible()
    assert window.profiles_layout.count() == 3  # two cards and stretch
    window.close()


def test_switch_stops_test_owned_conflict_then_launches_other_profile(tmp_path, monkeypatch):
    profiles = ProfileManager(tmp_path / "profiles.json")
    entries = []
    for name, version in [("Single Player", "26.3"), ("Multiplayer", "26.2")]:
        directory = tmp_path / version
        directory.mkdir()
        entries.append(profiles.create_profile(Profile(
            name=name, minecraft_version=version, minecraft_directory=str(directory),
            direct_command=[sys.executable, "-c", "import time; time.sleep(30)",
                            "--gameDir", "{minecraft_directory}", "--version", "{minecraft_version}"])))
    settings = SettingsManager(tmp_path / "settings.json")
    settings.save({})
    monkeypatch.setattr(ui_module, "ProfileManager", lambda: profiles)
    monkeypatch.setattr(ui_module, "SettingsManager", lambda: settings)
    monkeypatch.setattr(ui_module, "discover_paths", lambda **kwargs: DiscoveryResult())
    app = QApplication.instance() or QApplication([])
    window = ui_module.MainWindow()

    def run_now(function, success, failure=None):
        success(function())

    monkeypatch.setattr(window, "_run", run_now)
    monkeypatch.setattr(ui_module.QMessageBox, "exec", lambda box: box.buttons()[0].click())
    launched_pids = set()
    try:
        window.launch_profile(entries[0].id)
        launched_pids.update(window.process_manager._owned)
        assert len(launched_pids) == 1
        window.launch_profile(entries[1].id)
        launched_pids.update(window.process_manager._owned)
        found = window.process_manager.detect_minecraft_processes(entries)
        assert len(found) == 1
        assert found[0].profile_id == entries[1].id and found[0].managed
    finally:
        for pid in launched_pids:
            try:
                process = psutil.Process(pid)
                process.kill()
                process.wait(timeout=5)
            except psutil.NoSuchProcess:
                pass
        window.close()


def test_detected_paths_fill_ui_fields(tmp_path):
    game = tmp_path / "game"
    game.mkdir()
    launcher = tmp_path / "TLauncher.jar"
    launcher.write_text("jar")
    java = tmp_path / "java"
    java.write_text("binary")
    result = DiscoveryResult((str(game),), (str(launcher),), (str(java),))
    app = QApplication.instance() or QApplication([])
    dialog = ProfileDialog(Profile(name="One", minecraft_version="26.3"), discovery=result)
    dialog.fill_detected()
    assert dialog.directory.text() == str(game)
    assert dialog.launcher.text() == str(launcher)
    assert dialog.java.text() == str(java)
    assert dialog.mode.currentText() == "tlauncher"
    dialog.close()
    settings = SettingsManager(tmp_path / "settings.json")
    settings_dialog = SettingsDialog(settings.load(), discovery=result)
    settings_dialog.fill_detected()
    assert settings_dialog.values()["minecraft_directory"] == str(game)
    settings_dialog.close()


def test_detected_paths_replace_missing_ui_values(tmp_path):
    game = tmp_path / "game"
    game.mkdir()
    launcher = tmp_path / "TLauncher.exe"
    launcher.write_text("binary")
    result = DiscoveryResult((str(game),), (str(launcher),))
    app = QApplication.instance() or QApplication([])
    profile = Profile(name="One", minecraft_version="26.3",
                      minecraft_directory=str(tmp_path / "old-game"),
                      launcher_path=str(tmp_path / "old-launcher"))
    dialog = ProfileDialog(profile, discovery=result)
    dialog.fill_detected()
    assert dialog.directory.text() == str(game)
    assert dialog.launcher.text() == str(launcher)
    assert dialog.mode.currentText() == "tlauncher"
    dialog.close()


def test_scan_button_replaces_saved_paths_and_shows_command(tmp_path, monkeypatch):
    game = tmp_path / "game"
    game.mkdir()
    old_launcher = tmp_path / "TLauncher32bit.exe"
    old_launcher.write_text("old")
    new_launcher = tmp_path / "TLauncher.exe"
    new_launcher.write_text("new")
    new_launcher.chmod(0o755)
    profiles = ProfileManager(tmp_path / "profiles.json")
    profile = profiles.create_profile(Profile(name="One", minecraft_version="26.3",
                                              minecraft_directory=str(game),
                                              launcher_path=str(old_launcher), launch_mode="tlauncher"))
    settings = SettingsManager(tmp_path / "settings.json")
    settings.save({"minecraft_directory": str(game), "tlauncher_path": str(old_launcher)})
    result = DiscoveryResult((str(game),), (str(new_launcher),))
    monkeypatch.setattr(ui_module, "ProfileManager", lambda: profiles)
    monkeypatch.setattr(ui_module, "SettingsManager", lambda: settings)
    monkeypatch.setattr(ui_module, "discover_paths", lambda **kwargs: result)
    app = QApplication.instance() or QApplication([])
    window = ui_module.MainWindow()
    monkeypatch.setattr(window, "_run", lambda function, success, failure=None: success(function()))
    button = next(button for button in window.findChildren(QPushButton)
                  if button.text() == "Use paths from this PC")
    button.click()
    assert profiles.get_profile(profile.id).launcher_path == str(new_launcher)
    card = window.profiles_layout.itemAt(0).widget()
    assert str(new_launcher) in card.command_preview.text()
    assert "Profiles updated: 1" in window.discovery_status.text()
    window.close()


def test_launcher_watch_reports_invisible_start_then_visible_window(tmp_path, monkeypatch):
    profiles = ProfileManager(tmp_path / "profiles.json")
    profile = profiles.create_profile(Profile(name="One", minecraft_version="26.3"))
    settings = SettingsManager(tmp_path / "settings.json")
    settings.save({})
    monkeypatch.setattr(ui_module, "ProfileManager", lambda: profiles)
    monkeypatch.setattr(ui_module, "SettingsManager", lambda: settings)
    monkeypatch.setattr(ui_module, "discover_paths", lambda **kwargs: DiscoveryResult())
    app = QApplication.instance() or QApplication([])
    window = ui_module.MainWindow()
    process = SimpleNamespace(pid=12345, poll=lambda: None)
    window._launcher_processes[profile.id] = process
    window._launcher_children[profile.id] = {}
    monkeypatch.setattr(ui_module.psutil, "Process", lambda pid: SimpleNamespace(children=lambda recursive: []))
    monkeypatch.setattr(ui_module.QTimer, "singleShot", lambda *args: None)
    monkeypatch.setattr(ui_module, "launcher_window_visible", lambda pid: False)
    window._watch_launcher(profile, process, checks=15)
    assert "without a visible window" in window._launcher_statuses[profile.id]
    monkeypatch.setattr(ui_module, "launcher_window_visible", lambda pid: True)
    window._watch_launcher(profile, process, checks=16)
    assert window._launcher_statuses[profile.id] == "TLauncher open"
    window.close()


def test_version_picker_creates_local_profile_without_tlauncher(tmp_path, monkeypatch):
    _installed_version(tmp_path)
    broken = tmp_path / "versions" / "broken"
    broken.mkdir()
    (broken / "broken.json").write_text(json.dumps({"id": "broken", "inheritsFrom": "missing"}),
                                        encoding="utf-8")
    profiles = ProfileManager(tmp_path / "profiles.json")
    settings = SettingsManager(tmp_path / "settings.json")
    settings.save({"minecraft_directory": str(tmp_path)})
    result = DiscoveryResult((str(tmp_path),), versions_by_directory={str(tmp_path): ("demo", "broken")})
    monkeypatch.setattr(ui_module, "ProfileManager", lambda: profiles)
    monkeypatch.setattr(ui_module, "SettingsManager", lambda: settings)
    monkeypatch.setattr(ui_module, "discover_paths", lambda **kwargs: result)
    app = QApplication.instance() or QApplication([])
    window = ui_module.MainWindow()
    monkeypatch.setattr(window, "_run", lambda function, success, failure=None: success(function()))
    window.scan_installations()
    assert window.version_picker.count() == 1
    assert "broken" in window._unavailable_versions[0]
    launched = []
    monkeypatch.setattr(window, "launch_profile", launched.append)
    window.switch_selected_version()
    saved = profiles.get_profiles()
    assert len(saved) == 1
    assert saved[0].minecraft_version == "demo" and saved[0].launch_mode == "installed"
    assert saved[0].ram == "512M"
    assert launched == [saved[0].id]
    window.close()


def test_failed_installed_startup_resumes_previous_game(tmp_path, monkeypatch):
    profiles = ProfileManager(tmp_path / "profiles.json")
    profile = profiles.create_profile(Profile(name="One", minecraft_version="demo",
                                              minecraft_directory=str(tmp_path), launch_mode="installed"))
    settings = SettingsManager(tmp_path / "settings.json")
    settings.save({})
    monkeypatch.setattr(ui_module, "ProfileManager", lambda: profiles)
    monkeypatch.setattr(ui_module, "SettingsManager", lambda: settings)
    monkeypatch.setattr(ui_module, "discover_paths", lambda **kwargs: DiscoveryResult())
    app = QApplication.instance() or QApplication([])
    window = ui_module.MainWindow()
    window._startup_watch_pid = 20
    monkeypatch.setattr(window.process_manager, "is_managed_process", lambda pid: pid == 10)
    resumed = []
    monkeypatch.setattr(window.process_manager, "resume_process", resumed.append)
    monkeypatch.setattr(window, "_run", lambda function, success, failure=None: success(function()))
    monkeypatch.setattr(window, "refresh_processes", lambda: None)
    errors = []
    monkeypatch.setattr(window, "error", errors.append)
    window._watch_installed_startup(profile, 20, (10,), 3)
    assert resumed == [10]
    assert "exited during startup" in str(errors[0])
    window.close()


def test_missing_version_explains_setup_and_keeps_saved_choice(tmp_path, monkeypatch):
    _installed_version(tmp_path)
    profiles = ProfileManager(tmp_path / "profiles.json")
    saved = profiles.create_profile(Profile(name="Modded", minecraft_version="absent", launch_mode="installed"))
    settings = SettingsManager(tmp_path / "settings.json")
    settings.save({})
    result = DiscoveryResult((str(tmp_path),), versions_by_directory={str(tmp_path): ("demo",)})
    monkeypatch.setattr(ui_module, "ProfileManager", lambda: profiles)
    monkeypatch.setattr(ui_module, "SettingsManager", lambda: settings)
    monkeypatch.setattr(ui_module, "discover_paths", lambda **kwargs: result)
    window = ui_module.MainWindow()
    monkeypatch.setattr(window, "_run", lambda function, success, failure=None: success(function()))
    window.scan_installations()
    card = window.profiles_layout.itemAt(0).widget()
    assert any("Installed version not found: absent" in label.text() for label in card.findChildren(QLabel))
    assert window.version_picker.currentText() == "demo"
    assert profiles.get_profile(saved.id).minecraft_version == "absent"
    window.close()


def test_close_retries_failed_resume_after_cancel(tmp_path, monkeypatch):
    profiles = ProfileManager(tmp_path / "profiles.json")
    settings = SettingsManager(tmp_path / "settings.json")
    settings.save({})
    monkeypatch.setattr(ui_module, "ProfileManager", lambda: profiles)
    monkeypatch.setattr(ui_module, "SettingsManager", lambda: settings)
    window = ui_module.MainWindow()
    window.show()
    results = iter([[123], []])
    monkeypatch.setattr(window.process_manager, "resume_suspended_on_exit", lambda: next(results))
    monkeypatch.setattr(window, "refresh_processes", lambda: None)
    warnings = []

    def cancel(parent, title, message, buttons, default):
        warnings.append(message)
        return ui_module.QMessageBox.StandardButton.Cancel

    monkeypatch.setattr(ui_module.QMessageBox, "warning", cancel)
    assert not window.close()
    assert window.isVisible() and window.timer.isActive() and not window._closing
    assert len(warnings) == 1 and "123" in warnings[0]
    assert window.close()
    assert not window.isVisible() and not window.timer.isActive()


def test_discovery_previews_mod_set_and_switch_preference(tmp_path, monkeypatch):
    root = tmp_path / "game"
    profile = _fabric(root)
    _mod(root / "mods", "matching", depends={"minecraft": "26.3.x"})
    _mod(root / "mods", "incompatible", depends={"minecraft": "26.2.x"})
    profiles = ProfileManager(tmp_path / "profiles.json")
    profiles.create_profile(profile)
    settings = SettingsManager(tmp_path / "settings.json")
    settings.save({"switch_action": "stop"})
    monkeypatch.setattr(ui_module, "ProfileManager", lambda: profiles)
    monkeypatch.setattr(ui_module, "SettingsManager", lambda: settings)
    monkeypatch.setattr(ui_module, "discover_paths",
                        lambda **kwargs: discover_paths(home=tmp_path, environ={}, **kwargs))

    window = ui_module.MainWindow()
    monkeypatch.setattr(window, "_run", lambda function, success, failure=None: success(function()))
    window.scan_installations()
    assert window.version_picker.currentText() == "Fabric pack"
    assert "1 mod · 1 skipped" in window.version_details.text()
    assert "Shut down" in window.version_details.text()
    assert "matching.jar" in window.version_details.toolTip()
    assert "Skipped: incompatible.jar" in window.version_details.toolTip()
    dialog = SettingsDialog(settings.load())
    assert dialog.values()["switch_action"] == "stop"
    dialog.switch_action.setCurrentIndex(0)
    assert dialog.values()["switch_action"] == "sleep"
    dialog.close()
    window.close()


def test_slow_start_ignores_old_log_and_coalesces_queued_switches(tmp_path, monkeypatch):
    profiles = ProfileManager(tmp_path / "profiles.json")
    settings = SettingsManager(tmp_path / "settings.json")
    settings.save({})
    monkeypatch.setattr(ui_module, "ProfileManager", lambda: profiles)
    monkeypatch.setattr(ui_module, "SettingsManager", lambda: settings)
    monkeypatch.setattr(ui_module, "LOG_DIR", tmp_path)
    window = ui_module.MainWindow()
    profile = Profile(name="Modded", minecraft_version="pack", launch_mode="installed")
    path = tmp_path / f"game-{profile.id}.log"
    path.write_bytes(b"Sound engine started\n")
    monkeypatch.setattr(window.process_manager, "is_managed_process", lambda pid: True)
    monkeypatch.setattr(window, "refresh_processes", lambda: None)
    timers = []
    monkeypatch.setattr(ui_module.QTimer, "singleShot", lambda ms, call: timers.append(call))
    window._installed_ready(profile, (10, "started", ()), path.stat().st_size)
    window._startup_started -= 50
    timers.pop()()
    assert "Loading pack" in window.launch_status.text()
    assert window._startup_watch_pid == 10
    with path.open("ab") as handle:
        handle.write(b"Sound engine started\n")
    timers.pop()()
    assert window._startup_watch_pid is None
    assert "is running" in window.launch_status.text()
    window._busy = True
    window.launch_profile("old")
    window.launch_profile("latest")
    assert len(timers) == 1
    requested = []
    monkeypatch.setattr(window, "launch_profile", lambda profile_id, **kw: requested.append(profile_id))
    timers.pop()()
    assert requested == ["latest"]
    window.close()
