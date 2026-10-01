"""Offscreen construction test; skipped if the optional GUI dependency is absent."""
import os
import sys

import psutil
import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6")

from PySide6.QtWidgets import QApplication

from app.core.profile_manager import ProfileManager
from app.core.settings import SettingsManager
from app.models.profile import Profile
import app.ui.main_window as ui_module


def test_main_window_constructs_with_two_profiles(tmp_path, monkeypatch):
    profiles = ProfileManager(tmp_path / "profiles.json")
    profiles.create_profile(Profile(name="Single Player", minecraft_version="26.3"))
    profiles.create_profile(Profile(name="Multiplayer", minecraft_version="26.2"))
    settings = SettingsManager(tmp_path / "settings.json")
    settings.save({})
    monkeypatch.setattr(ui_module, "ProfileManager", lambda: profiles)
    monkeypatch.setattr(ui_module, "SettingsManager", lambda: settings)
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
