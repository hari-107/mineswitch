import pytest

from app.core.profile_manager import ProfileManager
from app.models.profile import Profile


def test_create_persist_update_duplicate_delete(tmp_path):
    path = tmp_path / "profiles.json"
    manager = ProfileManager(path)
    assert manager.get_profiles() == []
    first = manager.create_profile(Profile(name="Single Player", minecraft_version="26.3"))
    assert ProfileManager(path).get_profile(first.id).name == "Single Player"
    updated = manager.update_profile(first.id, minecraft_version="26.2")
    assert updated.minecraft_version == "26.2"
    duplicate = manager.duplicate_profile(first.id, "Multiplayer")
    assert duplicate.id != first.id and duplicate.name == "Multiplayer"
    manager.delete_profile(first.id)
    assert [p.id for p in manager.get_profiles()] == [duplicate.id]


def test_invalid_profile_fields(tmp_path):
    manager = ProfileManager(tmp_path / "profiles.json")
    with pytest.raises(ValueError, match="absolute"):
        manager.create_profile(Profile(name="Bad", minecraft_version="26.3", minecraft_directory="relative/path"))
    with pytest.raises(ValueError, match="argument list"):
        manager.create_profile(Profile(name="Bad", minecraft_version="26.3", direct_command="java -jar game.jar"))
    assert manager.get_profiles() == []
