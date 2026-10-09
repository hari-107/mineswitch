import sys
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from app.core.launcher import DirectMinecraftService, LaunchError
from app.core.process_manager import ProcessManager
from app.models.profile import Profile
from app.services.tlauncher import TLauncherService
import app.services.tlauncher as tlauncher_module


def test_direct_command_generation(tmp_path):
    game = tmp_path / "game"
    game.mkdir()
    executable = tmp_path / "launcher"
    executable.write_text("ok")
    executable.chmod(0o755)
    profile = Profile(name="One", minecraft_version="26.3", minecraft_directory=str(game),
                      direct_command=[str(executable), "--gameDir", "{minecraft_directory}",
                                      "--version", "{minecraft_version}", "{java_arguments}"],
                      java_arguments=["-Xmx4G"])
    with patch("app.core.launcher.os.access", return_value=True):
        assert DirectMinecraftService().build_command(profile) == [str(executable), "--gameDir", str(game), "--version", "26.3", "-Xmx4G"]


def test_invalid_profile_paths(tmp_path):
    profile = Profile(name="One", minecraft_version="26.3", minecraft_directory=str(tmp_path / "missing"),
                      direct_command=["/bin/java"])
    with pytest.raises(LaunchError, match="Minecraft directory not found"):
        DirectMinecraftService().build_command(profile)


def test_tlauncher_does_not_invent_version_flag(tmp_path):
    game = tmp_path / "game"
    game.mkdir()
    jar = tmp_path / "TLauncher.jar"
    jar.write_text("jar")
    java = tmp_path / "java"
    java.write_text("binary")
    java.chmod(0o755)
    profile = Profile(name="One", minecraft_version="26.3", minecraft_directory=str(game),
                      launcher_path=str(jar), java_path=str(java), launch_mode="tlauncher")
    with patch("app.core.launcher.os.access", return_value=True):
        command = TLauncherService().build_command(profile)
    assert command == [str(java), "-Xmx4096M", "-jar", str(jar)]
    assert "26.3" not in command


def test_exe_launcher_does_not_require_stale_unused_java(tmp_path):
    game = tmp_path / "game"
    game.mkdir()
    launcher = tmp_path / "TLauncher.exe"
    launcher.write_text("binary")
    launcher.chmod(0o755)
    profile = Profile(name="One", minecraft_version="26.3", minecraft_directory=str(game),
                      launcher_path=str(launcher), java_path=str(tmp_path / "old-java"),
                      launch_mode="tlauncher")
    assert TLauncherService().build_command(profile) == [str(launcher)]


def test_windows_exe_uses_desktop_shell(tmp_path, monkeypatch):
    game = tmp_path / "game"
    game.mkdir()
    launcher = tmp_path / "TLauncher.exe"
    launcher.write_text("binary")
    launcher.chmod(0o755)
    profile = Profile(name="One", minecraft_version="26.3", minecraft_directory=str(game),
                      launcher_path=str(launcher), launch_mode="tlauncher",
                      launcher_arguments=["--example", "two words"])
    expected = object()
    calls = []
    monkeypatch.setattr(tlauncher_module, "os", SimpleNamespace(name="nt"))
    monkeypatch.setattr(tlauncher_module, "launch_windows_executable",
                        lambda command, cwd: calls.append((command, cwd)) or expected)
    assert TLauncherService().launch(profile) is expected
    assert calls == [([str(launcher), "--example", "two words"], str(game))]


def test_launch_uses_argument_array_and_no_shell(tmp_path):
    game = tmp_path / "game"
    game.mkdir()
    executable = tmp_path / "runner"
    executable.write_text("binary")
    executable.chmod(0o755)
    profile = Profile(name="One", minecraft_version="26.3", minecraft_directory=str(game),
                      direct_command=[str(executable), "--gameDir", "{minecraft_directory}",
                                      "--version", "{minecraft_version}"])
    with patch("app.core.launcher.os.access", return_value=True), patch("app.core.launcher.subprocess.Popen") as popen:
        DirectMinecraftService().launch(profile)
    args, kwargs = popen.call_args
    assert args[0] == [str(executable), "--gameDir", str(game), "--version", "26.3"]
    assert kwargs["shell"] is False and kwargs["cwd"] == str(game)


def test_direct_command_without_identifying_arguments_is_rejected(tmp_path):
    game = tmp_path / "game"
    game.mkdir()
    executable = tmp_path / "runner"
    executable.write_text("binary")
    executable.chmod(0o755)
    profile = Profile(name="One", minecraft_version="26.3", minecraft_directory=str(game),
                      direct_command=[str(executable)])
    with patch("app.core.launcher.os.access", return_value=True):
        with pytest.raises(LaunchError, match="identify Minecraft"):
            DirectMinecraftService().build_command(profile)


def test_safe_fake_game_lifecycle(tmp_path):
    """Only a test-owned sleeper is terminated; no Minecraft process is touched."""
    game = tmp_path / "game"
    game.mkdir()
    profile = Profile(name="Fake game", minecraft_version="26.3", minecraft_directory=str(game),
                      direct_command=[sys.executable, "-c", "import time; time.sleep(30)",
                                      "--gameDir", "{minecraft_directory}",
                                      "--version", "{minecraft_version}"])
    process = DirectMinecraftService().launch(profile)
    manager = ProcessManager()
    try:
        manager.register(process.pid, profile.id, profile.minecraft_directory, profile.minecraft_version)
        found = manager.detect_minecraft_processes([profile])
        assert any(item.pid == process.pid and item.managed for item in found)
        assert manager.stop_process(process.pid)
        assert process.poll() is not None
    finally:
        if process.poll() is None:
            process.kill()
            process.wait(timeout=5)
