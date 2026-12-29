import json
from pathlib import Path

from app.core.discovery import (discover_paths, missing_profile_fields,
                                missing_settings, version_matches, apply_discovery, DiscoveryResult)
from app.core.profile_manager import ProfileManager
from app.core.settings import SettingsManager
from app.models.profile import Profile


def _file(path: Path):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("test", encoding="utf-8")
    path.chmod(0o755)
    return path


def test_windows_discovery_and_safe_fill(tmp_path, monkeypatch):
    monkeypatch.setattr("app.core.discovery.shutil.which", lambda _: None)
    roaming = tmp_path / "Roaming"
    game = roaming / ".minecraft"
    _file(game / "versions" / "fabric-loader-0.19.5-26.2" / "fabric-loader-0.19.5-26.2.json")
    _file(game / "versions" / "Forge 26.3" / "Forge 26.3.json")
    launcher = _file(game / "TLauncher32bit.exe")
    java = _file(tmp_path / "Program Files" / "Java" / "jdk-21" / "bin" / "java.exe")
    env = {"APPDATA": str(roaming), "LOCALAPPDATA": str(tmp_path / "Local"),
           "PROGRAMFILES": str(tmp_path / "Program Files")}
    result = discover_paths(home=tmp_path, environ=env, system="Windows")
    assert result.minecraft_directories == (str(game.resolve()),)
    assert result.launcher_paths == (str(launcher.resolve()),)
    assert result.java_paths == (str(java.resolve()),)
    assert result.game_directory_for("26.2") == str(game.resolve())
    assert version_matches("Forge 26.3", "26.3")
    assert not version_matches("Forge 126.3", "26.3")
    profile = Profile(name="Multiplayer", minecraft_version="26.2")
    assert missing_profile_fields(profile, result) == {
        "minecraft_directory": str(game.resolve()), "launcher_path": str(launcher.resolve()),
        "java_path": str(java.resolve()), "launch_mode": "tlauncher"}
    assert missing_settings({"minecraft_directory": "already-set"}, result) == {
        "minecraft_directory": str(game.resolve()), "tlauncher_path": str(launcher.resolve()),
        "java_path": str(java.resolve())}


def test_linux_discovery_and_existing_command_preserved(tmp_path, monkeypatch):
    monkeypatch.setattr("app.core.discovery.shutil.which", lambda _: None)
    game = tmp_path / ".minecraft"
    _file(game / "versions" / "26.3" / "26.3.json")
    launcher = _file(tmp_path / "Downloads" / "TLauncher-2.0.jar")
    java = _file(tmp_path / "jdk" / "bin" / "java")
    result = discover_paths(home=tmp_path, environ={"JAVA_HOME": str(tmp_path / "jdk")}, system="Linux")
    assert str(launcher.resolve()) in result.launcher_paths
    assert str(java.resolve()) in result.java_paths
    profile = Profile(name="One", minecraft_version="26.3", minecraft_directory=str(game),
                      direct_command=[str(java), "net.minecraft.client.main.Main", "--gameDir", str(game)])
    changes = missing_profile_fields(profile, result)
    assert "launch_mode" not in changes and "minecraft_directory" not in changes
    assert changes["launcher_path"] == str(launcher.resolve())


def test_apply_discovery_repairs_stale_paths_and_keeps_existing_values(tmp_path):
    game = tmp_path / "game"
    (game / "versions").mkdir(parents=True)
    launcher = _file(game / "TLauncher.jar")
    java = _file(tmp_path / "bin" / "java")
    result = discover_paths(home=tmp_path, environ={"MINECRAFT_HOME": str(game), "JAVA_HOME": str(tmp_path)},
                            system="Linux")
    settings = SettingsManager(tmp_path / "settings.json")
    chosen = str(tmp_path / "already" / "chosen" / "java")
    custom = str(tmp_path / "custom" / "java")
    settings.save({"java_path": chosen})
    profiles = ProfileManager(tmp_path / "profiles.json")
    profile = profiles.create_profile(Profile(name="One", minecraft_version="26.3", java_path=custom))
    first = apply_discovery(settings, profiles, result)
    assert first.profiles_updated == 1
    saved = profiles.get_profile(profile.id)
    assert saved.launch_mode == "tlauncher"
    assert saved.java_path == str(java.resolve())
    assert saved.minecraft_directory == str(game.resolve())
    assert saved.launcher_path == str(launcher.resolve())
    assert settings.load()["java_path"] == str(java.resolve())
    assert apply_discovery(settings, profiles, result).profiles_updated == 0

    configured = _file(tmp_path / "custom" / "java")
    settings.save({**settings.load(), "java_path": str(configured)})
    profiles.update_profile(profile.id, java_path=str(configured))
    assert apply_discovery(settings, profiles, result).profiles_updated == 0
    assert profiles.get_profile(profile.id).java_path == str(configured)
    assert settings.load()["java_path"] == str(configured)


def test_jar_launcher_needs_java_before_automatic_mode_switch(tmp_path):
    game = tmp_path / "game"
    game.mkdir()
    launcher = _file(tmp_path / "TLauncher.jar")
    result = DiscoveryResult((str(game),), (str(launcher),))
    profile = Profile(name="One", minecraft_version="26.3")
    patch = missing_profile_fields(profile, result)
    assert patch["launcher_path"] == str(launcher)
    assert "launch_mode" not in patch


def test_windows_oracle_java_is_detected_without_path_entry(tmp_path, monkeypatch):
    monkeypatch.setattr("app.core.discovery.shutil.which", lambda _: None)
    program_files = tmp_path / "Program Files"
    java = _file(program_files / "Common Files" / "Oracle" / "Java" / "javapath" / "java.exe")
    result = discover_paths(home=tmp_path, environ={"PROGRAMFILES": str(program_files)}, system="Windows")
    assert result.java_paths == (str(java.resolve()),)


def test_profile_uses_valid_user_default_before_other_detected_launcher(tmp_path):
    game = tmp_path / "game"
    game.mkdir()
    preferred = _file(tmp_path / "preferred" / "TLauncher.exe")
    other = _file(tmp_path / "other" / "TLauncher.exe")
    result = DiscoveryResult((str(game),), (str(other), str(preferred)))
    profile = Profile(name="One", minecraft_version="26.3")
    patch = missing_profile_fields(profile, result, {"tlauncher_path": str(preferred)})
    assert patch["launcher_path"] == str(preferred)


def test_explicit_rescan_replaces_existing_launcher_and_java(tmp_path):
    game = tmp_path / "game"
    game.mkdir()
    old_launcher = _file(tmp_path / "old" / "TLauncher32bit.exe")
    new_launcher = _file(tmp_path / "new" / "TLauncher.exe")
    old_java = _file(tmp_path / "old" / "java.exe")
    new_java = _file(tmp_path / "new" / "java.exe")
    result = DiscoveryResult((str(game),), (str(new_launcher),), (str(new_java),))
    settings = SettingsManager(tmp_path / "settings.json")
    settings.save({"minecraft_directory": str(game), "tlauncher_path": str(old_launcher),
                   "java_path": str(old_java)})
    profiles = ProfileManager(tmp_path / "profiles.json")
    profile = profiles.create_profile(Profile(name="One", minecraft_version="26.3",
                                              minecraft_directory=str(game),
                                              launcher_path=str(old_launcher), java_path=str(old_java),
                                              launch_mode="tlauncher"))
    assert apply_discovery(settings, profiles, result).profiles_updated == 0
    changes = apply_discovery(settings, profiles, result, replace_existing=True)
    assert changes.profiles_updated == 1
    assert settings.load()["tlauncher_path"] == str(new_launcher)
    updated = profiles.get_profile(profile.id)
    assert updated.launcher_path == str(new_launcher)
    assert updated.java_path == str(new_java)


def test_custom_installation_and_unique_launcher_instance(tmp_path):
    default = tmp_path / ".minecraft"
    root = tmp_path / "custom"
    _file(default / "versions/Fabric 26.3/Fabric 26.3.json")
    _file(root / "versions/26.3/26.3.json")
    instance = tmp_path / "pack"
    instance.mkdir()
    profiles = {"one": {"lastVersionId": "26.3", "gameDir": str(instance)}}
    config = root / "launcher_profiles.json"
    config.write_text(json.dumps({"profiles": profiles}))
    result = discover_paths(home=tmp_path, environ={}, extra_directories=(str(root),))
    assert result.game_directory_for("26.3") == str(root)
    assert result.instance_for(str(root), "26.3") == str(instance)
    profile = Profile(name="Vanilla", minecraft_version="26.3", launch_mode="installed")
    fields = missing_profile_fields(profile, result, {"minecraft_directory": str(default)})
    assert fields["minecraft_directory"] == str(root)
    assert fields["instance_directory"] == str(instance)
    profiles["two"] = {"lastVersionId": "26.3"}
    config.write_text(json.dumps({"profiles": profiles}))
    result = discover_paths(home=tmp_path, environ={}, extra_directories=(str(root),))
    assert result.instance_for(str(root), "26.3") == ""
