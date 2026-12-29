from pathlib import Path, PurePosixPath, PureWindowsPath

ROOT = Path(__file__).resolve().parents[2]
DATA_DIR = ROOT / "data"
LOG_DIR = ROOT / "logs"
STARTER_PROFILES_FILE = DATA_DIR / "profiles.json"
PROFILES_FILE = DATA_DIR / "profiles.local.json"
SETTINGS_FILE = DATA_DIR / "settings.json"


def clear_foreign_paths(data: dict, fields: tuple[str, ...]) -> None:
    """Let discovery refill saved paths from another OS. Keep relative paths invalid."""
    for field in fields:
        value = data.get(field)
        if not isinstance(value, str) or not value or "\x00" in value:
            continue
        if not Path(value).is_absolute() and (
                PureWindowsPath(value).is_absolute() or PurePosixPath(value).is_absolute()):
            data[field] = ""
