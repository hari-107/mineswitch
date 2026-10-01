"""Launch command construction without a shell or undocumented launcher switches."""
from abc import ABC, abstractmethod
import logging
import os
from pathlib import Path
import subprocess

from app.core.process_manager import ProcessManager
from app.models.profile import Profile

log = logging.getLogger("mineswitch.launcher")


class LaunchError(ValueError):
    pass


def _executable(path: str) -> str:
    candidate = Path(path).expanduser()
    if not candidate.is_absolute() or not candidate.is_file():
        raise LaunchError(f"Executable not found: {path}")
    if not os.access(candidate, os.X_OK):
        raise LaunchError(f"File is not executable: {path}")
    return str(candidate)


def validate_profile_for_launch(profile: Profile) -> None:
    profile.validate()
    if not profile.minecraft_directory:
        raise LaunchError("Minecraft directory is not configured. Edit the profile first.")
    directory = Path(profile.minecraft_directory)
    if not directory.is_dir():
        raise LaunchError(f"Minecraft directory not found: {directory}")
    if not os.access(directory, os.R_OK | os.X_OK):
        raise LaunchError(f"Cannot access Minecraft directory: {directory}")
    if profile.java_path:
        _executable(profile.java_path)
    if profile.launcher_path and not Path(profile.launcher_path).is_file():
        raise LaunchError(f"TLauncher path not found: {profile.launcher_path}")


class Launcher(ABC):
    @abstractmethod
    def build_command(self, profile: Profile) -> list[str]:
        raise NotImplementedError

    def launch(self, profile: Profile) -> subprocess.Popen:
        command = self.build_command(profile)
        log.info("Launch attempt: profile %s mode %s", profile.id, profile.launch_mode)
        try:
            return subprocess.Popen(command, cwd=profile.minecraft_directory, shell=False,
                                    stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                    stderr=subprocess.DEVNULL)
        except OSError as exc:
            log.exception("Launch failed for profile %s", profile.id)
            raise LaunchError(f"Could not start the configured command: {exc}") from exc


class DirectMinecraftService(Launcher):
    """Runs a fully configured argument array; MineSwitch does not construct Minecraft classpaths."""

    def build_command(self, profile: Profile) -> list[str]:
        validate_profile_for_launch(profile)
        if not profile.direct_command:
            raise LaunchError("Direct launch command is empty. Edit the profile and configure it.")
        values = {"minecraft_directory": profile.minecraft_directory,
                  "minecraft_version": profile.minecraft_version,
                  "java": profile.java_path, "ram": profile.ram}
        try:
            command = []
            for arg in profile.direct_command:
                if arg == "{java_arguments}":
                    command.extend(profile.java_arguments)
                elif arg == "{launcher_arguments}":
                    command.extend(profile.launcher_arguments)
                else:
                    command.append(arg.format_map(values))
        except (KeyError, ValueError) as exc:
            raise LaunchError(f"Unknown or invalid command placeholder: {exc}") from exc
        if not command or not command[0]:
            raise LaunchError("Direct command executable is empty")
        command[0] = _executable(command[0])
        if not (ProcessManager._minecraft_signature(command)
                and ProcessManager._directory_match(command, profile.minecraft_directory)):
            raise LaunchError("Direct command must identify Minecraft and include --gameDir for this profile. "
                              "Add --version and --gameDir arguments or a known Minecraft main class.")
        return command
