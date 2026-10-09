"""TLauncher starter. No version-selection API is assumed."""
import logging
import os
from pathlib import Path

from app.core.launcher import (LaunchError, Launcher, _executable, launch_windows_executable,
                               validate_profile_for_launch)
from app.models.profile import Profile

log = logging.getLogger("mineswitch.launcher")


class TLauncherService(Launcher):
    def launch(self, profile: Profile):
        if os.name == "nt" and Path(profile.launcher_path).suffix.lower() == ".exe":
            command = self.build_command(profile)
            log.info("Launch attempt: profile %s mode %s via Windows shell", profile.id, profile.launch_mode)
            return launch_windows_executable(command, profile.minecraft_directory)
        return super().launch(profile)

    def build_command(self, profile: Profile) -> list[str]:
        validate_profile_for_launch(profile)
        if not profile.launcher_path:
            raise LaunchError("TLauncher path is not configured. Edit the profile first.")
        path = Path(profile.launcher_path)
        if not path.is_file():
            raise LaunchError(f"TLauncher path not found: {profile.launcher_path}")
        if path.suffix.lower() == ".jar":
            if not profile.java_path:
                raise LaunchError("Java executable is required to start a TLauncher JAR")
            return [_executable(profile.java_path), f"-Xmx{profile.ram}",
                    *profile.java_arguments, "-jar", str(path), *profile.launcher_arguments]
        return [_executable(str(path)), *profile.launcher_arguments]
