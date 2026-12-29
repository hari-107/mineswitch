import pytest

from app.core.settings import SettingsManager


def test_settings_persist_and_validate(tmp_path):
    path = tmp_path / "settings.json"
    manager = SettingsManager(path)
    assert manager.first_launch
    manager.save({"refresh_interval": 5, "start_minimized": True})
    assert not manager.first_launch
    assert SettingsManager(path).load()["refresh_interval"] == 5
    with pytest.raises(ValueError):
        manager.save({"refresh_interval": 0})
    assert manager.load()["refresh_interval"] == 5
    assert manager.load()["switch_action"] == "sleep"
    manager.save({"switch_action": "stop"})
    assert manager.load()["switch_action"] == "stop"
    with pytest.raises(ValueError, match="sleep or stop"):
        manager.save({"switch_action": "kill"})
