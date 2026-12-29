"""Bounded local discovery of Minecraft, TLauncher, and Java installations."""
from dataclasses import dataclass, field
import json
import logging
import os
from pathlib import Path
import shutil
import sys

from app.models.profile import Profile

log = logging.getLogger("mineswitch.discovery")


def version_matches(installed: str, wanted: str) -> bool:
    """Match a base version to names such as fabric-loader-0.19.5-26.3."""
    installed = installed.casefold()
    wanted = wanted.casefold()
    return installed == wanted or any(installed.endswith(sep + wanted) for sep in ("-", "_", " "))


@dataclass(frozen=True)
class DiscoveryResult:
    minecraft_directories: tuple[str, ...] = ()
    launcher_paths: tuple[str, ...] = ()
    java_paths: tuple[str, ...] = ()
    versions_by_directory: dict[str, tuple[str, ...]] = field(default_factory=dict)
    instances: dict[tuple[str, str], str] = field(default_factory=dict)

    @property
    def installed_versions(self) -> tuple[str, ...]:
        return tuple(dict.fromkeys(version for versions in self.versions_by_directory.values()
                                   for version in versions))

    def game_directory_for(self, version: str) -> str:
        for directory in self.minecraft_directories:
            if version in self.versions_by_directory.get(directory, ()):
                return directory
        for directory in self.minecraft_directories:
            if any(version_matches(item, version) for item in self.versions_by_directory.get(directory, ())):
                return directory
        return self.minecraft_directories[0] if self.minecraft_directories else ""

    def instance_for(self, directory: str, version: str) -> str:
        return self.instances.get((directory, version), "")


def _launcher_instances(directory: str, versions: tuple[str, ...]) -> dict[tuple[str, str], str]:
    """Use an existing gameDir only if the launcher has a single choice for that version."""
    try:
        with (Path(directory) / "launcher_profiles.json").open(encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, ValueError):
        return {}
    if not isinstance(data, dict) or not isinstance(data.get("profiles"), dict):
        return {}
    choices = {}
    for entry in data["profiles"].values():
        if not isinstance(entry, dict) or entry.get("lastVersionId") not in versions:
            continue
        folder = entry.get("gameDir") or directory
        if isinstance(folder, str) and Path(folder).is_absolute() and Path(folder).is_dir():
            choices.setdefault(entry["lastVersionId"], set()).add(str(Path(folder).resolve()))
    return {(directory, name): next(iter(paths)) for name, paths in choices.items()
            if len(paths) == 1 and directory not in paths}


def _existing_unique(paths, executable=False) -> tuple[str, ...]:
    found = []
    seen = set()
    for path in paths:
        try:
            candidate = Path(path).expanduser().resolve()
            if not (candidate.is_file() if executable else candidate.is_dir()):
                continue
            if executable and candidate.suffix.lower() != ".jar" and not os.access(candidate, os.X_OK):
                continue
            key = os.path.normcase(str(candidate))
            if key not in seen:
                seen.add(key)
                found.append(str(candidate))
        except (OSError, ValueError):
            continue
    return tuple(found)


def discover_paths(home: Path | None = None, environ: dict | None = None,
                   system: str | None = None, extra_directories: tuple[str, ...] = ()) -> DiscoveryResult:
    """Inspect known locations only; never recurse through the home directory."""
    home = Path.home() if home is None else Path(home)
    env = os.environ if environ is None else environ
    windows = (system or sys.platform).lower().startswith("win")
    appdata = Path(env["APPDATA"]) if env.get("APPDATA") else home / "AppData" / "Roaming"
    localappdata = Path(env["LOCALAPPDATA"]) if env.get("LOCALAPPDATA") else home / "AppData" / "Local"
    game_candidates = [home / ".minecraft", home / "Minecraft", home / "Games" / "Minecraft",
                       home / ".local" / "share" / "minecraft"]
    if windows:
        game_candidates.insert(0, appdata / ".minecraft")
    if env.get("MINECRAFT_HOME"):
        game_candidates.insert(0, Path(env["MINECRAFT_HOME"]))
    game_candidates.extend(Path(path) for path in extra_directories if path)
    game_directories = tuple(path for path in _existing_unique(game_candidates)
                             if (Path(path) / "versions").is_dir())

    launcher_dirs = [*(Path(path) for path in game_directories), home / "TLauncher",
                     home / ".tlauncher", home / "Downloads"]
    if windows:
        launcher_dirs.extend([appdata / ".tlauncher", localappdata / "Programs" / "TLauncher"])
        for key in ("PROGRAMFILES", "PROGRAMFILES(X86)"):
            if env.get(key):
                launcher_dirs.append(Path(env[key]) / "TLauncher")
    else:
        launcher_dirs.extend([home / ".local" / "share" / "TLauncher", Path("/opt/TLauncher")])
    launcher_candidates = []
    for directory in launcher_dirs:
        if not directory.is_dir():
            continue
        try:
            launcher_candidates.extend(path for path in directory.iterdir()
                                       if path.is_file() and "tlauncher" in path.name.casefold()
                                       and path.suffix.lower() in {".jar", ".exe"})
        except OSError:
            continue
    if env.get("TLAUNCHER_PATH"):
        launcher_candidates.insert(0, Path(env["TLAUNCHER_PATH"]))
    launchers = _existing_unique(launcher_candidates, executable=True)

    java_candidates = []
    if env.get("JAVA_HOME"):
        java_candidates.append(Path(env["JAVA_HOME"]) / "bin" / ("java.exe" if windows else "java"))
    if windows:
        for key in ("PROGRAMFILES", "PROGRAMFILES(X86)"):
            if env.get(key):
                for parent in (Path(env[key]) / "Java", Path(env[key]) / "Eclipse Adoptium"):
                    if parent.is_dir():
                        try:
                            java_candidates.extend(child / "bin" / "java.exe" for child in sorted(parent.iterdir())
                                                   if child.is_dir())
                        except OSError:
                            pass
                java_candidates.append(Path(env[key]) / "Common Files" / "Oracle" /
                                       "Java" / "javapath" / "java.exe")
    java_on_path = shutil.which("java")
    if java_on_path:
        java_candidates.append(Path(java_on_path))
    if not windows:
        java_candidates.append(Path("/usr/bin/java"))
    java_paths = _existing_unique(java_candidates, executable=True)

    versions = {}
    for directory in game_directories:
        try:
            versions[directory] = tuple(sorted(child.name for child in (Path(directory) / "versions").iterdir()
                                               if child.is_dir() and (child / f"{child.name}.json").is_file()))
        except OSError:
            versions[directory] = ()
    log.info("Local discovery: %d game directories, %d launchers, %d Java executables, %d versions",
             len(game_directories), len(launchers), len(java_paths), sum(map(len, versions.values())))
    instances = {}
    for directory, names in versions.items():
        instances.update(_launcher_instances(directory, names))
    return DiscoveryResult(game_directories, launchers, java_paths, versions, instances)


def _missing_path(value: str, directory: bool) -> bool:
    """An empty or vanished path can be filled from local discovery."""
    if not value:
        return True
    try:
        path = Path(value)
        return not (path.is_dir() if directory else path.is_file())
    except (OSError, ValueError):
        return True


def _launcher_ready(path: str, java: str) -> bool:
    return bool(path and not _missing_path(path, False)
                and (Path(path).suffix.lower() != ".jar" or not _missing_path(java, False)))


def missing_settings(existing: dict, result: DiscoveryResult,
                     replace_existing: bool = False) -> dict:
    """Fill missing paths, or select detected paths on an explicit rescan."""
    candidates = {"minecraft_directory": result.minecraft_directories,
                  "tlauncher_path": result.launcher_paths, "java_path": result.java_paths}
    return {field: values[0] for field, values in candidates.items()
            if values and values[0] != existing.get(field, "")
            and (replace_existing or _missing_path(existing.get(field, ""),
                                                   field == "minecraft_directory"))}


def missing_profile_fields(profile: Profile, result: DiscoveryResult,
                           defaults: dict | None = None,
                           replace_existing: bool = False) -> dict:
    """Repair missing paths and use a runnable detected launcher when possible."""
    changes = {}
    defaults = defaults or {}
    if replace_existing or _missing_path(profile.minecraft_directory, True):
        preferred = defaults.get("minecraft_directory", "")
        directory = result.game_directory_for(profile.minecraft_version) if replace_existing else (
            preferred if preferred and Path(preferred).is_dir() else result.game_directory_for(profile.minecraft_version))
        if (profile.launch_mode == "installed"
                and profile.minecraft_version not in result.versions_by_directory.get(directory, ())
                and profile.minecraft_version in result.installed_versions):
            directory = result.game_directory_for(profile.minecraft_version)
        if directory and directory != profile.minecraft_directory:
            changes["minecraft_directory"] = directory
    if profile.launch_mode == "installed" and not profile.instance_directory:
        directory = changes.get("minecraft_directory", profile.minecraft_directory)
        instance = result.instance_for(directory, profile.minecraft_version)
        if instance:
            changes["instance_directory"] = instance
    if replace_existing or _missing_path(profile.launcher_path, False):
        preferred = defaults.get("tlauncher_path", "")
        if preferred and Path(preferred).is_file():
            launcher = preferred
        elif result.launcher_paths:
            launcher = result.launcher_paths[0]
        else:
            launcher = ""
        if launcher and launcher != profile.launcher_path:
            changes["launcher_path"] = launcher
    if replace_existing or _missing_path(profile.java_path, False):
        preferred = defaults.get("java_path", "")
        if preferred and Path(preferred).is_file():
            java = preferred
        elif result.java_paths:
            java = result.java_paths[0]
        else:
            java = ""
        if java and java != profile.java_path:
            changes["java_path"] = java
    launcher_path = changes.get("launcher_path", profile.launcher_path)
    java_path = changes.get("java_path", profile.java_path)
    if (profile.launch_mode == "direct" and not profile.direct_command
            and _launcher_ready(launcher_path, java_path)):
        changes["launch_mode"] = "tlauncher"
    return changes


@dataclass(frozen=True)
class DiscoveryChanges:
    settings_fields: tuple[str, ...]
    profiles_updated: int


def apply_discovery(settings_manager, profile_manager, result: DiscoveryResult,
                    replace_existing: bool = False) -> DiscoveryChanges:
    """Persist detected paths, replacing valid paths only on explicit request."""
    settings = settings_manager.load()
    settings_patch = missing_settings(settings, result, replace_existing)
    if settings_patch:
        settings_manager.save({**settings, **settings_patch})
        settings.update(settings_patch)
    count = 0
    for profile in profile_manager.get_profiles():
        patch = missing_profile_fields(profile, result, settings, replace_existing)
        if patch:
            profile_manager.update_profile(profile.id, **patch)
            count += 1
    return DiscoveryChanges(tuple(settings_patch), count)
