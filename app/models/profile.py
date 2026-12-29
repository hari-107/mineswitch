"""Validated, serializable Minecraft launch profile."""
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
import re
import uuid


def timestamp() -> str:
    return datetime.now(timezone.utc).isoformat()


def new_id() -> str:
    return uuid.uuid4().hex


@dataclass
class Profile:
    id: str = field(default_factory=new_id)
    name: str = ""
    minecraft_version: str = ""
    profile_type: str = "singleplayer"
    minecraft_directory: str = ""
    launcher_path: str = ""
    java_path: str = ""
    ram: str = "4096M"
    java_arguments: list[str] = field(default_factory=list)
    launcher_arguments: list[str] = field(default_factory=list)
    description: str = ""
    created_at: str = field(default_factory=timestamp)
    updated_at: str = field(default_factory=timestamp)
    launch_mode: str = "direct"
    direct_command: list[str] = field(default_factory=list)
    offline_username: str = ""
    instance_directory: str = ""

    @property
    def game_directory(self) -> str:
        """Where the running game reads saves, configuration and mods."""
        if self.launch_mode == "installed" and self.instance_directory:
            return self.instance_directory
        return self.minecraft_directory

    def validate(self) -> None:
        if not self.id or not isinstance(self.id, str):
            raise ValueError("Profile ID is required")
        if not isinstance(self.name, str) or not self.name.strip():
            raise ValueError("Profile name is required")
        if not isinstance(self.minecraft_version, str) or not self.minecraft_version.strip():
            raise ValueError("Minecraft version is required")
        if not isinstance(self.profile_type, str) or self.profile_type not in {"singleplayer", "multiplayer", "other"}:
            raise ValueError("Invalid profile type")
        if not isinstance(self.launch_mode, str) or self.launch_mode not in {"direct", "tlauncher", "installed"}:
            raise ValueError("Invalid launch mode")
        if not isinstance(self.offline_username, str) or (self.offline_username and
                not re.fullmatch(r"[A-Za-z0-9_]{3,16}", self.offline_username)):
            raise ValueError("Offline username must be 3–16 letters, digits, or underscores")
        if not isinstance(self.ram, str) or not re.fullmatch(r"[1-9][0-9]*[MG]", self.ram):
            raise ValueError("RAM must look like 4096M or 4G")
        for field_name in ("java_arguments", "launcher_arguments", "direct_command"):
            value = getattr(self, field_name)
            if not isinstance(value, list) or any(not isinstance(item, str) or "\x00" in item for item in value):
                raise ValueError(f"{field_name} must be an argument list")
        for field_name in ("minecraft_directory", "instance_directory", "launcher_path", "java_path"):
            value = getattr(self, field_name)
            if not isinstance(value, str) or "\x00" in value:
                raise ValueError(f"Invalid {field_name}")
            if value and not Path(value).is_absolute():
                raise ValueError(f"{field_name} must be an absolute path")

    def to_dict(self) -> dict:
        self.validate()
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict) -> "Profile":
        profile = cls(**data)
        profile.validate()
        return profile
