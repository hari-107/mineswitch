"""Choose a Fabric mod set without changing the user's mod files."""
from dataclasses import dataclass
from functools import lru_cache
import json
import os
from pathlib import Path
import re
from zipfile import BadZipFile, ZipFile

from app.core.launcher import LaunchError
from app.models.profile import Profile
from app.utils.paths import DATA_DIR


@dataclass(frozen=True)
class FabricMods:
    folder: Path
    selected: tuple[Path, ...]
    skipped: tuple[Path, ...] = ()

    @property
    def search_folder(self) -> Path:
        return DATA_DIR / "empty-mods" if self.skipped else self.folder

    @property
    def summary(self) -> str:
        count = len(self.selected)
        summary = f"{count} mod" if count == 1 else f"{count} mods"
        return summary + (f" · {len(self.skipped)} skipped" if self.skipped else "")

    def arguments(self) -> list[str]:
        if not self.skipped:
            return [f"-Dfabric.modsFolder={self.folder}"]
        # Fabric's addMods is additive. Replace the shared search folder first.
        empty = self.search_folder
        if empty.exists() and (not empty.is_dir() or any(empty.iterdir())):
            raise LaunchError(f"Fabric needs an empty directory at {empty}")
        args = [f"-Dfabric.modsFolder={empty}"]
        if self.selected:
            if any(os.pathsep in str(path) for path in self.selected):
                raise LaunchError(f"A shared mod path contains the path separator {os.pathsep!r}")
            args.append("-Dfabric.addMods=" + os.pathsep.join(map(str, self.selected)))
        return args


@lru_cache(maxsize=1024)
def _jar_metadata(path: Path, size: int, modified: int, member: str) -> dict:
    try:
        with ZipFile(path) as jar:
            if jar.getinfo(member).file_size > 1024 * 1024:
                return {}
            parsed = json.loads(jar.read(member))
            return parsed if isinstance(parsed, dict) else {}
    except (OSError, ValueError, KeyError, BadZipFile, RuntimeError):
        return {}


def _metadata(path: Path, member: str) -> dict:
    try:
        stat = path.stat()
    except OSError:
        return {}
    return _jar_metadata(path, stat.st_size, stat.st_mtime_ns, member)


def _matches_term(version: str, term: str) -> bool:
    """Common Fabric release predicates, including 26.3.x and ~26.3-."""
    if term == "*" or term == version:
        return True
    match = re.fullmatch(r"(>=|<=|>|<|=|~|\^)?(\d+(?:\.\d+)*)(\.[xX*]|-)?", term)
    if not match or not re.fullmatch(r"\d+(?:\.\d+)*", version):
        return False
    op, target, suffix = match.groups()
    current = tuple(map(int, version.split(".")))
    wanted = tuple(map(int, target.split(".")))
    width = max(2, len(current), len(wanted))
    current += (0,) * (width - len(current))
    if suffix and suffix.startswith("."):
        return current[:len(wanted)] == wanted
    wanted += (0,) * (width - len(wanted))
    return {">=": current >= wanted, "<=": current <= wanted, ">": current > wanted,
            "<": current < wanted, "=": current == wanted,
            "~": current >= wanted and current[:2] == wanted[:2],
            "^": current >= wanted and current[:1] == wanted[:1]}[op or "="]


def _matches(version: str, constraints) -> bool:
    alternatives = constraints if isinstance(constraints, list) else [constraints]
    return any(isinstance(rule, str) and rule.strip()
               and all(_matches_term(version, term) for term in rule.split())
               for rule in alternatives)


def _compatible(path: Path, game: str, loader: str) -> bool:
    meta = _metadata(path, "fabric.mod.json")
    if not meta.get("id") or meta.get("environment") == "server":
        return False
    depends = meta.get("depends", {})
    breaks = meta.get("breaks", {})
    if not isinstance(depends, dict) or not isinstance(breaks, dict):
        return False
    for key, version in (("minecraft", game), ("fabricloader", loader)):
        if key in depends and not _matches(version, depends[key]):
            return False
        if key in breaks and _matches(version, breaks[key]):
            return False
    # Some mods (e.g. Iris) only mark their target in the build suffix.
    if depends.get("minecraft", "*") == "*":
        tag = re.search(r"\+mc(\d+(?:\.\d+)+)", f"{meta.get('version', '')} {path.name}", re.I)
        if tag and not _matches_term(game, tag.group(1)):
            return False
    return True


def fabric_mods(profile: Profile, data: dict) -> FabricMods | None:
    loader = next((lib["name"].split(":")[2] for lib in data["libraries"]
                   if lib["name"].startswith("net.fabricmc:fabric-loader:")), None)
    if not loader or any(arg.startswith(("-Dfabric.modsFolder=", "-Dfabric.addMods="))
                         for arg in profile.java_arguments):
        return None
    version = profile.minecraft_version
    root = Path(profile.minecraft_directory)
    jar = data.get("jar") or data["id"]
    game = _metadata(root / "versions" / jar / f"{jar}.jar", "version.json").get("id")
    if not isinstance(game, str) or not game:
        game = data.get("inheritsFrom") or re.split(r"[-_ ]", version)[-1]
    shared = Path(profile.game_directory) / "mods"
    dedicated_instance = Path(profile.game_directory).resolve() != root.resolve()
    if dedicated_instance:
        folder = shared
    else:
        candidates = [root / "versions" / version / "mods", shared / version]
        if Path(game).name == game and game not in (".", ".."):
            candidates.append(shared / game)
        folder = next((path for path in candidates if path.is_dir()), shared)
    jars = tuple(sorted(path for path in folder.glob("*.jar")
                        if not path.name.startswith(".") and path.is_file()))
    # Dedicated folders are complete, user-selected packs. Let Fabric resolve them.
    if folder != shared or dedicated_instance:
        return FabricMods(folder, jars)
    selected, skipped = [], []
    for path in jars:
        (selected if _compatible(path, game, loader) else skipped).append(path)
    return FabricMods(folder, tuple(selected), tuple(skipped))
