import json
import os
from pathlib import Path
from unittest.mock import patch

import pytest

from app.core.launcher import LaunchError
from app.models.profile import Profile
from app.services.installed_minecraft import InstalledMinecraftService, minecraft_command, offline_uuid


def _installed_version(root: Path, name="demo"):
    version = root / "versions" / name
    version.mkdir(parents=True)
    (version / "natives").mkdir()
    (version / f"{name}.jar").write_bytes(b"jar")
    library = root / "libraries" / "example" / "lib" / "1.0" / "lib-1.0.jar"
    library.parent.mkdir(parents=True)
    library.write_bytes(b"jar")
    java = root / "runtime" / "java-runtime-epsilon" / "windows" / "java-runtime-epsilon" / "bin" / (
        "javaw.exe" if os.name == "nt" else "java")
    java.parent.mkdir(parents=True)
    java.write_bytes(b"java")
    java.chmod(0o755)
    metadata = {"id": name, "type": "release", "mainClass": "net.minecraft.client.main.Main",
                "javaVersion": {"component": "java-runtime-epsilon", "majorVersion": 25},
                "libraries": [{"name": "example:lib:1.0"}],
                "arguments": {"jvm": ["-cp", "${classpath}"],
                              "game": [{"values": ["--username", "${auth_player_name}"]},
                                       "--version", "${version_name}",
                                       "--gameDir", "${game_directory}",
                                       "--accessToken", "${auth_access_token}",
                                       "--userType", "${user_type}",
                                       "--clientId", "${clientid}",
                                       "--xuid", "${auth_xuid}"]}}
    (version / f"{name}.json").write_text(json.dumps(metadata), encoding="utf-8")
    return java


def test_offline_installed_command_uses_local_files_and_small_heap(tmp_path):
    java = _installed_version(tmp_path)
    profile = Profile(name="One", minecraft_version="demo", minecraft_directory=str(tmp_path),
                      launch_mode="installed", offline_username="Player_1", ram="768M")
    command = InstalledMinecraftService().build_command(profile)
    assert command[0] == str(java)
    assert "-Xms128M" in command and "-Xmx768M" in command
    assert command[command.index("--username") + 1] == "Player_1"
    assert command[command.index("--gameDir") + 1] == str(tmp_path)
    assert command[command.index("--version") + 1] == "demo"
    assert command[command.index("--userType") + 1] == "legacy"
    assert command[command.index("--clientId") + 1] == ""
    assert command[command.index("--xuid") + 1] == ""
    assert len(offline_uuid("Player_1")) == 32


def test_incomplete_inherited_version_is_rejected(tmp_path):
    version = tmp_path / "versions" / "broken"
    version.mkdir(parents=True)
    (version / "broken.json").write_text(json.dumps({"id": "broken", "inheritsFrom": "missing"}),
                                          encoding="utf-8")
    profile = Profile(name="One", minecraft_version="broken", minecraft_directory=str(tmp_path),
                      launch_mode="installed")
    with pytest.raises(LaunchError, match="missing base version"):
        InstalledMinecraftService().build_command(profile)


@pytest.mark.parametrize("argument, message", [("--gameDir", "game folder"), ("--version", "version name")])
def test_unmanageable_installed_game_is_rejected(tmp_path, argument, message):
    _installed_version(tmp_path)
    metadata = tmp_path / "versions" / "demo" / "demo.json"
    data = json.loads(metadata.read_text(encoding="utf-8"))
    args = data["arguments"]["game"]
    args[args.index(argument) + 1] = "something-else"
    metadata.write_text(json.dumps(data), encoding="utf-8")
    profile = Profile(name="One", minecraft_version="demo", minecraft_directory=str(tmp_path),
                      launch_mode="installed")
    with pytest.raises(LaunchError, match=message):
        InstalledMinecraftService().build_command(profile)


def test_classpath_cache_rechecks_files_and_metadata(tmp_path):
    _installed_version(tmp_path)
    profile = Profile(name="One", minecraft_version="demo", minecraft_directory=str(tmp_path),
                      launch_mode="installed")
    service = InstalledMinecraftService()
    with patch.object(minecraft_command, "get_libraries", wraps=minecraft_command.get_libraries) as build:
        service.build_command(profile)
        profile.ram = "1G"
        assert "-Xmx1G" in service.build_command(profile)
        jar = tmp_path / "libraries" / "example" / "lib" / "1.0" / "lib-1.0.jar"
        jar.unlink()
        with pytest.raises(LaunchError, match="lib-1.0.jar"):
            service.build_command(profile)
        assert build.call_count == 1

        metadata = tmp_path / "versions" / "demo" / "demo.json"
        data = json.loads(metadata.read_text(encoding="utf-8"))
        data["libraries"][0]["name"] = "example:lib:2.0"
        metadata.write_text(json.dumps(data), encoding="utf-8")
        with pytest.raises(LaunchError, match="lib-2.0.jar"):
            service.build_command(profile)
        assert build.call_count == 2
