import json
import os

import pytest

import app.core.profile_manager as storage
from app.core.discovery import DiscoveryResult, apply_discovery
from app.core.profile_manager import ProfileManager
from app.core.settings import SettingsManager
from app.models.profile import Profile


def test_create_persist_update_duplicate_delete(tmp_path):
    path = tmp_path / "profiles.json"
    manager = ProfileManager(path)
    assert manager.get_profiles() == []
    first = manager.create_profile(Profile(name="Single Player", minecraft_version="26.3"))
    assert ProfileManager(path).get_profile(first.id).name == "Single Player"
    updated = manager.update_profile(first.id, minecraft_version="26.2")
    assert updated.minecraft_version == "26.2"
    duplicate = manager.duplicate_profile(first.id, "Multiplayer")
    assert duplicate.id != first.id and duplicate.name == "Multiplayer"
    manager.delete_profile(first.id)
    assert [p.id for p in manager.get_profiles()] == [duplicate.id]


def test_invalid_profile_fields(tmp_path):
    manager = ProfileManager(tmp_path / "profiles.json")
    with pytest.raises(ValueError, match="absolute"):
        manager.create_profile(Profile(name="Bad", minecraft_version="26.3", minecraft_directory="relative/path"))
    with pytest.raises(ValueError, match="argument list"):
        manager.create_profile(Profile(name="Bad", minecraft_version="26.3", direct_command="java -jar game.jar"))
    assert manager.get_profiles() == []


def test_starter_profiles_are_portable_and_only_copied_once(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "PROFILES_FILE", tmp_path / "profiles.local.json")
    manager = ProfileManager()
    profiles = manager.get_profiles()
    assert [p.minecraft_version for p in profiles] == ["Fabric 26.3", "Fabric 26.2"]
    for profile in profiles:
        assert profile.launch_mode == "installed"
        assert not any((profile.minecraft_directory, profile.java_path,
                        profile.launcher_path, profile.offline_username))
        manager.delete_profile(profile.id)
    assert ProfileManager().get_profiles() == []


def test_import_foreign_paths_before_discovery_preserves_profile(tmp_path, monkeypatch):
    foreign = "/home/user/.minecraft" if os.name == "nt" else r"C:\Users\user\.minecraft"
    starter = tmp_path / "profiles.json"
    data = dict(id="saved", name="Player", minecraft_version="pinned-version", launch_mode="installed",
                minecraft_directory=foreign, launcher_path=foreign, java_path=foreign,
                offline_username="Player_1", ram="2G")
    starter.write_text(json.dumps([data]), encoding="utf-8")
    monkeypatch.setattr(storage, "STARTER_PROFILES_FILE", starter)
    monkeypatch.setattr(storage, "PROFILES_FILE", tmp_path / "profiles.local.json")
    profiles = ProfileManager()
    settings = SettingsManager(tmp_path / "settings.json")
    settings.save({"minecraft_directory": foreign, "java_path": foreign, "tlauncher_path": foreign})
    assert settings.load()["tlauncher_path"] == ""
    result = DiscoveryResult((str(tmp_path),), versions_by_directory={str(tmp_path): ("another-version",)})
    apply_discovery(settings, profiles, result)
    saved = ProfileManager().get_profile("saved")
    assert saved.minecraft_directory == str(tmp_path)
    assert saved.java_path == saved.launcher_path == ""
    assert (saved.minecraft_version, saved.ram, saved.offline_username) == ("pinned-version", "2G", "Player_1")
    assert json.loads(starter.read_text(encoding="utf-8")) == [data]


def test_relative_paths_in_saved_profiles_are_still_invalid(tmp_path):
    profile_file = tmp_path / "profiles.json"
    profile_file.write_text(json.dumps([dict(name="Bad", minecraft_version="demo", java_path="bin/java")]))
    with pytest.raises(ValueError, match="absolute"):
        ProfileManager(profile_file).get_profiles()
