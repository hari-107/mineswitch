"""Local JSON settings."""
import json
import os
from pathlib import Path
import tempfile

from app.utils.paths import SETTINGS_FILE, clear_foreign_paths

DEFAULTS = dict(tlauncher_path="", minecraft_directory="", java_path="",
                refresh_interval=2, start_minimized=False, confirm_before_stopping=True,
                switch_action="sleep")


class SettingsManager:
    def __init__(self, path: Path = SETTINGS_FILE):
        self.path = Path(path)

    @property
    def first_launch(self) -> bool:
        return not self.path.exists()

    def load(self) -> dict:
        if not self.path.exists():
            return DEFAULTS.copy()
        with self.path.open(encoding="utf-8") as handle:
            data = json.load(handle)
        clear_foreign_paths(data, ("minecraft_directory", "tlauncher_path", "java_path"))
        return {**DEFAULTS, **data}

    def save(self, values: dict) -> None:
        data = {**DEFAULTS, **values}
        if data["switch_action"] not in ("sleep", "stop"):
            raise ValueError("Choose sleep or stop for the previous game")
        if not isinstance(data["refresh_interval"], int) or not 1 <= data["refresh_interval"] <= 60:
            raise ValueError("Refresh interval must be between 1 and 60 seconds")
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temp_name = None
        try:
            with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=self.path.parent, delete=False) as handle:
                temp_name = handle.name
                json.dump(data, handle, indent=2)
                handle.write("\n")
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temp_name, self.path)
        finally:
            if temp_name and os.path.exists(temp_name):
                os.unlink(temp_name)
