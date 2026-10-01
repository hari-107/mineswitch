from types import SimpleNamespace
from unittest.mock import Mock, patch

import psutil
import pytest

from app.core.process_manager import ProcessManager
from app.models.profile import Profile


def test_signature_and_directory_match():
    manager = ProcessManager()
    assert not manager._minecraft_signature(["java", "-jar", "unrelated.jar"])
    assert not manager._minecraft_signature(["java", "--version", "17"])
    assert manager._minecraft_signature(["java", "net.minecraft.client.main.Main"])
    assert manager._directory_match(["java", "--gameDir", "/games/one"], "/games/one")
    assert not manager._directory_match(["java", "--gameDir", "/games/two"], "/games/one")


def test_detect_and_ownership_are_distinct():
    manager = ProcessManager()
    profile = Profile(name="One", minecraft_version="26.3", minecraft_directory="/games/one")
    process = Mock()
    process.pid = 123
    process.info = dict(cmdline=["java", "--gameDir", "/games/one", "net.minecraft.client.main.Main"],
                        create_time=100.0, status=psutil.STATUS_RUNNING,
                        memory_info=SimpleNamespace(rss=1024))
    process.cpu_percent.return_value = 4.0
    with patch("app.core.process_manager.psutil.process_iter", return_value=[process]):
        found = manager.detect_minecraft_processes([profile])
    assert found[0].profile_id == profile.id and not found[0].managed
    with pytest.raises(PermissionError):
        manager.stop_process(123)
    manager._owned[123] = (100.0, profile.id)
    manager._owned_directories[123] = "/games/one"
    manager._owned_versions[123] = "26.3"
    with patch("app.core.process_manager.psutil.Process") as process_cls:
        process_cls.return_value.create_time.return_value = 100.0
        process_cls.return_value.cmdline.return_value = process.info["cmdline"]
        assert manager.is_managed_process(123)
        process_cls.return_value.create_time.return_value = 101.0
        assert not manager.is_managed_process(123)


def test_controls_reject_unowned_and_graceful_stop_never_kills():
    manager = ProcessManager()
    with pytest.raises(PermissionError):
        manager.suspend_process(321)
    with pytest.raises(PermissionError):
        manager.resume_process(321)
    manager._owned[321] = (100.0, "profile")
    manager._owned_directories[321] = "/games/one"
    manager._owned_versions[321] = "26.3"
    with patch("app.core.process_manager.psutil.Process") as process_cls:
        proc = process_cls.return_value
        proc.create_time.return_value = 100.0
        proc.cmdline.return_value = ["java", "--gameDir", "/games/one", "net.minecraft.client.main.Main"]
        proc.status.return_value = psutil.STATUS_RUNNING
        proc.wait.side_effect = psutil.TimeoutExpired(3, 321)
        assert manager.stop_process(321, timeout=3) is False
        proc.terminate.assert_called_once()
        proc.kill.assert_not_called()


def test_wrong_version_is_not_owned():
    manager = ProcessManager()
    manager._owned[333] = (100.0, "profile")
    manager._owned_directories[333] = "/games/one"
    manager._owned_versions[333] = "26.3"
    with patch("app.core.process_manager.psutil.Process") as process_cls:
        proc = process_cls.return_value
        proc.create_time.return_value = 100.0
        proc.cmdline.return_value = ["java", "--gameDir", "/games/one", "--version", "26.2"]
        assert not manager.is_managed_process(333)
