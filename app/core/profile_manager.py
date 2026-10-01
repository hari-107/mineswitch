"""Small atomic JSON profile store."""
import json
import logging
import os
from pathlib import Path
import tempfile

from app.models.profile import Profile, new_id, timestamp
from app.utils.paths import PROFILES_FILE

log = logging.getLogger("mineswitch.profiles")


class ProfileManager:
    def __init__(self, path: Path = PROFILES_FILE):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        if not self.path.exists():
            self._write([])

    def _read(self) -> list[Profile]:
        with self.path.open(encoding="utf-8") as handle:
            data = json.load(handle)
        if not isinstance(data, list):
            raise ValueError("Profile database must contain a JSON list")
        return [Profile.from_dict(item) for item in data]

    def _write(self, profiles: list[Profile]) -> None:
        payload = [profile.to_dict() for profile in profiles]
        temp_name = None
        try:
            with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=self.path.parent, delete=False) as handle:
                temp_name = handle.name
                json.dump(payload, handle, indent=2)
                handle.write("\n")
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temp_name, self.path)
        finally:
            if temp_name and os.path.exists(temp_name):
                os.unlink(temp_name)

    def get_profiles(self) -> list[Profile]:
        return self._read()

    def get_profile(self, profile_id: str) -> Profile | None:
        return next((profile for profile in self._read() if profile.id == profile_id), None)

    def create_profile(self, profile: Profile | dict) -> Profile:
        profile = Profile.from_dict(profile) if isinstance(profile, dict) else profile
        profile.validate()
        profiles = self._read()
        if any(p.id == profile.id for p in profiles):
            raise ValueError("Profile ID already exists")
        profiles.append(profile)
        self._write(profiles)
        log.info("Profile creation: %s", profile.id)
        return profile

    def update_profile(self, profile_id: str, **changes) -> Profile:
        profiles = self._read()
        for index, profile in enumerate(profiles):
            if profile.id == profile_id:
                if {"id", "created_at", "updated_at"} & changes.keys():
                    raise ValueError("Profile identity and timestamps cannot be edited")
                data = profile.to_dict()
                if not changes.keys() <= data.keys():
                    raise ValueError("Unknown profile field")
                data.update(changes)
                data["updated_at"] = timestamp()
                updated = Profile.from_dict(data)
                profiles[index] = updated
                self._write(profiles)
                log.info("Profile modification: %s", profile_id)
                return updated
        raise KeyError(profile_id)

    def delete_profile(self, profile_id: str) -> None:
        profiles = self._read()
        filtered = [p for p in profiles if p.id != profile_id]
        if len(filtered) == len(profiles):
            raise KeyError(profile_id)
        self._write(filtered)
        log.info("Profile deletion: %s", profile_id)

    def duplicate_profile(self, profile_id: str, name: str) -> Profile:
        original = self.get_profile(profile_id)
        if original is None:
            raise KeyError(profile_id)
        data = original.to_dict()
        data.update(id=new_id(), name=name, created_at=timestamp(), updated_at=timestamp())
        return self.create_profile(data)
