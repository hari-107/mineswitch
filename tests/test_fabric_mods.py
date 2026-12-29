import json
import os
from pathlib import Path
from zipfile import ZipFile

import pytest

from app.core.launcher import LaunchError
from app.core.process_manager import ProcessManager
from app.models.profile import Profile
from app.services.installed_minecraft import InstalledMinecraftService
from tests.test_installed_minecraft import _installed_version


def _fabric(root: Path) -> Profile:
    _installed_version(root, "Fabric pack")
    folder = root / "versions" / "Fabric pack"
    metadata = folder / "Fabric pack.json"
    data = json.loads(metadata.read_text())
    data["libraries"] = [{"name": "net.fabricmc:fabric-loader:0.19.5"}]
    data["mainClass"] = "net.fabricmc.loader.impl.launch.knot.KnotClient"
    data["arguments"]["game"].extend(["--assetsDir", "${assets_root}"])
    metadata.write_text(json.dumps(data))
    loader = root / "libraries/net/fabricmc/fabric-loader/0.19.5/fabric-loader-0.19.5.jar"
    loader.parent.mkdir(parents=True)
    loader.write_bytes(b"loader")
    with ZipFile(folder / "Fabric pack.jar", "w") as jar:
        jar.writestr("version.json", json.dumps({"id": "26.3"}))
    return Profile(name="Play", minecraft_version="Fabric pack", minecraft_directory=str(root),
                   launch_mode="installed")


def _mod(folder, name, **metadata):
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{name}.jar"
    with ZipFile(path, "w") as jar:
        jar.writestr("fabric.mod.json", json.dumps({"id": name, **metadata}))
    return path


def test_shared_mods_are_filtered_without_touching_files(tmp_path):
    profile = _fabric(tmp_path)
    folder = tmp_path / "mods"
    api = _mod(folder, "api", depends={"minecraft": "~26.3-", "fabricloader": ">=0.19.3"})
    graphics = _mod(folder, "graphics", depends={"minecraft": ["26.3.x", "26.4.x"]})
    _mod(folder, "older", depends={"minecraft": ">=26.1 <26.3"})
    _mod(folder, "newer", depends={"minecraft": "^26.4"})
    _mod(folder, "other-loader", depends={"fabricloader": ">=0.20.1"})
    _mod(folder, "wrong-build", version="1.0+mc26.2")
    _mod(folder, "conflict", breaks={"minecraft": "26.3"})
    _mod(folder, "server", environment="server")
    (folder / "bad.jar").write_bytes(b"broken")
    (folder / "disabled.jar.disabled").touch()
    before = {p: p.read_bytes() for p in folder.iterdir()}
    cmd, mods = InstalledMinecraftService().prepare(profile)
    assert mods.selected == (api, graphics)
    assert len(mods.skipped) == 7
    assert "-Dfabric.addMods=" + os.pathsep.join(map(str, mods.selected)) in cmd
    assert f"-Dfabric.modsFolder={folder}" not in cmd
    assert any(arg.startswith("-Dfabric.modsFolder=") for arg in cmd)
    assert before == {p: p.read_bytes() for p in folder.iterdir()}
    assert ProcessManager._directory_match(cmd, str(tmp_path))


def test_no_matching_mods_disables_the_shared_directory(tmp_path):
    profile = _fabric(tmp_path)
    _mod(tmp_path / "mods", "old", depends={"minecraft": "26.2.x"})
    cmd, mods = InstalledMinecraftService().prepare(profile)
    assert not mods.selected
    assert any(arg.endswith("empty-mods") for arg in cmd)
    assert not any(arg.startswith("-Dfabric.addMods=") for arg in cmd)


def test_dedicated_packs_take_precedence_and_can_be_empty(tmp_path):
    profile = _fabric(tmp_path)
    shared = tmp_path / "mods"
    _mod(shared, "shared")
    base = _mod(shared / "26.3", "base")
    service = InstalledMinecraftService()
    assert service.prepare(profile)[1].selected == (base,)
    exact = _mod(shared / "Fabric pack", "exact")
    assert service.prepare(profile)[1].selected == (exact,)
    dedicated = tmp_path / "versions" / "Fabric pack" / "mods"
    dedicated.mkdir()
    cmd, mods = service.prepare(profile)
    assert not mods.selected
    assert f"-Dfabric.modsFolder={dedicated}" in cmd
    assert not any(arg.startswith("-Dfabric.addMods=") for arg in cmd)


def test_custom_game_instance_keeps_libraries_and_assets_at_installation(tmp_path):
    profile = _fabric(tmp_path)
    instance = tmp_path / "my separate instance"
    profile.instance_directory = str(instance)
    service = InstalledMinecraftService()
    with pytest.raises(LaunchError, match="instance folder"):
        service.prepare(profile)
    mod = _mod(instance / "mods", "exclusive")
    _mod(tmp_path / "mods", "other")
    cmd, mods = service.prepare(profile)
    assert mods.selected == (mod,)
    assert cmd[cmd.index("--gameDir") + 1] == str(instance)
    assert cmd[cmd.index("--assetsDir") + 1] == str(tmp_path / "assets")
    assert str(tmp_path / "libraries") in cmd[cmd.index("-cp") + 1]
    assert f"-Dfabric.modsFolder={instance / 'mods'}" in cmd
    assert ProcessManager._directory_match(cmd, profile.game_directory)


def test_vanilla_and_explicit_jvm_options_are_preserved(tmp_path):
    _installed_version(tmp_path)
    profile = Profile(name="Play", minecraft_version="demo", minecraft_directory=str(tmp_path),
                      launch_mode="installed")
    service = InstalledMinecraftService()
    cmd, mods = service.prepare(profile)
    assert mods is None and not any(arg.startswith("-Dfabric.") for arg in cmd)
    profile = _fabric(tmp_path / "separate")
    profile.java_arguments = [f"-Dfabric.modsFolder={tmp_path}"]
    cmd, mods = service.prepare(profile)
    assert mods is None
    assert [arg for arg in cmd if arg.startswith("-Dfabric.")] == profile.java_arguments
