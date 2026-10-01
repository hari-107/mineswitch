"""TLauncher starter. No version-selection API is assumed."""
from pathlib import Path

from app.core.launcher import LaunchError, Launcher, _executable, validate_profile_for_launch
from app.models.profile import Profile


class TLauncherService(Launcher):
    def build_command(self, profile: Profile) -> list[str]:
        validate_profile_for_launch(profile)
        if not profile.launcher_path:
            raise LaunchError("TLauncher path is not configured. Edit the profile first.")
        path = Path(profile.launcher_path)
        if path.suffix.lower() == ".jar":
            if not profile.java_path:
                raise LaunchError("Java executable is required to start a TLauncher JAR")
            return [_executable(profile.java_path), f"-Xmx{profile.ram}",
                    *profile.java_arguments, "-jar", str(path), *profile.launcher_arguments]
        return [_executable(str(path)), *profile.launcher_arguments]
