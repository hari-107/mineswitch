"""Build an offline command from an already installed version directory."""
from functools import lru_cache
import hashlib
import json
import logging
import os
from pathlib import Path
import re
import subprocess
import uuid

from minecraft_launcher_lib import command as minecraft_command

from app.core.discovery import version_matches
from app.core.launcher import LaunchError, Launcher, _executable, validate_profile_for_launch
from app.core.process_manager import ProcessManager
from app.models.profile import Profile
from app.services.fabric_mods import FabricMods, fabric_mods
from app.utils.paths import LOG_DIR

log = logging.getLogger("mineswitch.launcher")
USERNAME = re.compile(r"[A-Za-z0-9_]{3,16}\Z")


def offline_uuid(username: str) -> str:
    """Minecraft's stable offline UUID for a local username."""
    digest = hashlib.md5(f"OfflinePlayer:{username}".encode("utf-8")).digest()
    return uuid.UUID(bytes=digest, version=3).hex


def default_username() -> str:
    value = os.environ.get("USERNAME") or os.environ.get("USER") or "LocalPlayer"
    return value if USERNAME.fullmatch(value) else "LocalPlayer"


def _version_data(directory: Path, version: str) -> dict:
    if version in (".", "..") or Path(version).name != version:
        raise LaunchError("Select the name of an installed version folder")
    version_file = directory / "versions" / version / f"{version}.json"
    if not version_file.is_file():
        raise LaunchError(f"Installed version not found: {version}")
    try:
        with version_file.open(encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, ValueError) as exc:
        raise LaunchError(f"Could not read installed version {version}: {exc}") from exc
    if data.get("inheritsFrom"):
        parent = data["inheritsFrom"]
        parent_file = directory / "versions" / parent / f"{parent}.json"
        if not parent_file.is_file():
            raise LaunchError(f"{version} needs the missing base version {parent}. Choose another installed version.")
        data = minecraft_command.inherit_json(data, str(directory))
    if not data.get("mainClass") or not data.get("libraries") or not data.get("arguments"):
        raise LaunchError(f"Installed version {version} is incomplete")
    for key in ("jvm", "game"):
        data["arguments"][key] = [
            {**item, "value": item["values"]} if isinstance(item, dict) and "values" in item else item
            for item in data["arguments"].get(key, [])]
    return data


def _java_for(directory: Path, data: dict, configured: str) -> str:
    component = data.get("javaVersion", {}).get("component")
    candidates = []
    if component:
        folder = directory / "runtime" / component
        executable = "javaw.exe" if os.name == "nt" else "java"
        candidates.extend(folder.glob(f"*/{component}/bin/{executable}"))
        candidates.extend(folder.glob(f"*/{component}/bin/java.exe"))
    if configured and not component:
        candidates.append(Path(configured))
    for candidate in candidates:
        try:
            return _executable(str(candidate))
        except LaunchError:
            continue
    major = data.get("javaVersion", {}).get("majorVersion", "required")
    raise LaunchError(f"Java {major} for this version was not found in the local runtime folder")


@lru_cache(maxsize=32)
def _classpath(directory: str, metadata: str) -> str:
    """Cache the library list by resolved metadata, including any inherited changes."""
    return minecraft_command.get_libraries(json.loads(metadata), directory)


class InstalledMinecraftService(Launcher):
    log_offset = 0

    def build_command(self, profile: Profile) -> list[str]:
        return self.prepare(profile)[0]

    def prepare(self, profile: Profile) -> tuple[list[str], FabricMods | None]:
        validate_profile_for_launch(profile)
        directory = Path(profile.minecraft_directory)
        if not Path(profile.game_directory).is_dir():
            raise LaunchError(f"Game instance folder not found: {profile.game_directory}")
        data = _version_data(directory, profile.minecraft_version)
        username = profile.offline_username or default_username()
        if not USERNAME.fullmatch(username):
            raise LaunchError("Offline username must be 3–16 letters, digits, or underscores")
        java = _java_for(directory, data, profile.java_path)
        natives = directory / "versions" / profile.minecraft_version / "natives"
        if not natives.is_dir():
            raise LaunchError(f"Native libraries missing for {profile.minecraft_version}")
        options = {"username": username, "uuid": offline_uuid(username), "token": "0",
                   "gameDirectory": profile.game_directory, "nativesDirectory": str(natives),
                   "launcherName": "MineSwitch", "launcherVersion": "1"}
        classpath = _classpath(str(directory), json.dumps(data))
        # Recheck the actual files even when the metadata hasn't changed.
        missing = [path for path in classpath.split(os.pathsep) if not Path(path).is_file()]
        if missing:
            raise LaunchError(f"{profile.minecraft_version} is missing {len(missing)} library file(s): {missing[0]}")
        jvm = minecraft_command.get_arguments(data["arguments"]["jvm"], data, str(directory), options, classpath)
        game = minecraft_command.get_arguments(data["arguments"]["game"], data, str(directory), options, classpath)
        mods = fabric_mods(profile, data)
        mod_args = mods.arguments() if mods else []
        command = [java, "-Xms128M", f"-Xmx{profile.ram}", *profile.java_arguments, *mod_args,
                   *jvm, data["mainClass"], *game]
        # These account fields are deliberately blank for a local offline session.
        command = [item.replace("${clientid}", "").replace("${auth_xuid}", "") for item in command]
        for index, item in enumerate(command[:-1]):
            if item == "--userType":
                command[index + 1] = "legacy"
        if any("${" in item for item in command):
            raise LaunchError(f"Unsupported placeholder in {profile.minecraft_version} launch metadata")
        reported = ProcessManager._version(game)
        if not ProcessManager._directory_match(game, profile.game_directory):
            raise LaunchError("The installed version does not use the selected game folder.")
        if not reported or not version_matches(reported, profile.minecraft_version):
            raise LaunchError("The installed version does not report the selected version name.")
        return command, mods

    def launch(self, profile: Profile) -> subprocess.Popen:
        command, mods = self.prepare(profile)
        if mods and mods.skipped:
            mods.search_folder.mkdir(parents=True, exist_ok=True)
        LOG_DIR.mkdir(parents=True, exist_ok=True)
        output = LOG_DIR / f"game-{profile.id}.log"
        log.info("Direct installed launch: profile %s version %s", profile.id, profile.minecraft_version)
        try:
            with output.open("ab") as handle:
                self.log_offset = handle.tell()
                return subprocess.Popen(command, cwd=profile.game_directory, shell=False,
                                        stdin=subprocess.DEVNULL, stdout=handle, stderr=subprocess.STDOUT)
        except OSError as exc:
            raise LaunchError(f"Could not start {profile.minecraft_version}: {exc}") from exc
