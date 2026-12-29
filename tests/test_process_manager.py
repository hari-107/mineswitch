from types import SimpleNamespace
from unittest.mock import Mock, patch
import sys

import psutil
import pytest

from app.core.process_manager import ProcessInfo, ProcessManager
from app.core.launcher import DirectMinecraftService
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


def test_shared_directory_matches_actual_version_and_leaves_unknown_unmanaged():
    manager = ProcessManager()
    first = Profile(name="Single", minecraft_version="26.3", minecraft_directory="/games/shared")
    second = Profile(name="Multi", minecraft_version="26.2", minecraft_directory="/games/shared")
    process = Mock()
    process.pid = 456
    process.info = dict(cmdline=["java", "--gameDir", "/games/shared", "--version", "fabric-loader-0.19.5-26.2"],
                        create_time=100.0, status=psutil.STATUS_RUNNING,
                        memory_info=SimpleNamespace(rss=2048))
    process.cpu_percent.return_value = 1.5
    with patch("app.core.process_manager.psutil.process_iter", return_value=[process]):
        found = manager.detect_minecraft_processes([first, second])
        assert found[0].profile_id == second.id and not found[0].managed
        process.info["cmdline"] = ["java", "--gameDir", "/games/shared", "--version", "26.9"]
        unknown = manager.detect_minecraft_processes([first, second])
    assert unknown[0].profile_id == "" and unknown[0].profile_name == "Unmatched Minecraft"


def test_switch_suspends_other_game_and_resumes_selected(monkeypatch):
    manager = ProcessManager()
    first = Profile(name="First", minecraft_version="one")
    second = Profile(name="Second", minecraft_version="two")
    processes = [ProcessInfo(10, first.id, first.name, "one", "Running", 0, 0, 1, True),
                 ProcessInfo(20, second.id, second.name, "two", "Suspended", 0, 0, 1, True)]
    monkeypatch.setattr(manager, "detect_minecraft_processes", lambda _: processes)
    calls = []
    monkeypatch.setattr(manager, "suspend_process", lambda pid: calls.append(("suspend", pid)))
    monkeypatch.setattr(manager, "resume_process", lambda pid: calls.append(("resume", pid)))
    assert manager.switch_to_profile(second, [first, second], lambda: pytest.fail("must resume")) == (
        20, "resumed", (10,))
    assert calls == [("suspend", 10), ("resume", 20)]


def test_failed_switch_restores_previous_game(monkeypatch):
    manager = ProcessManager()
    first = Profile(name="First", minecraft_version="one")
    second = Profile(name="Second", minecraft_version="two")
    processes = [ProcessInfo(10, first.id, first.name, "one", "Running", 0, 0, 1, True)]
    monkeypatch.setattr(manager, "detect_minecraft_processes", lambda _: processes)
    calls = []
    monkeypatch.setattr(manager, "suspend_process", lambda pid: calls.append(("suspend", pid)))
    monkeypatch.setattr(manager, "resume_process", lambda pid: calls.append(("resume", pid)))
    def fail():
        raise RuntimeError("launch failed")
    with pytest.raises(RuntimeError, match="launch failed"):
        manager.switch_to_profile(second, [first, second], fail)
    assert calls == [("suspend", 10), ("resume", 10)]


def test_two_test_owned_processes_can_sleep_and_resume(tmp_path):
    manager = ProcessManager()
    launcher = DirectMinecraftService()
    profiles = []
    for version in ("one", "two"):
        directory = tmp_path / version
        directory.mkdir()
        profiles.append(Profile(name=version, minecraft_version=version,
                                minecraft_directory=str(directory),
                                direct_command=[sys.executable, "-c", "import time; time.sleep(30)",
                                                "--gameDir", "{minecraft_directory}",
                                                "--version", "{minecraft_version}"]))
    first, second = profiles
    pids = []
    try:
        first_pid, action, previous = manager.switch_to_profile(first, profiles, lambda: launcher.launch(first))
        pids.append(first_pid)
        assert action == "started" and previous == ()
        second_pid, action, previous = manager.switch_to_profile(second, profiles, lambda: launcher.launch(second))
        pids.append(second_pid)
        assert action == "started" and previous == (first_pid,)
        statuses = {item.pid: item.status for item in manager.detect_minecraft_processes(profiles)}
        assert statuses[first_pid] == "Suspended"
        assert statuses[second_pid] == "Running"
        resumed_pid, action, previous = manager.switch_to_profile(first, profiles, lambda: pytest.fail("must resume"))
        assert (resumed_pid, action, previous) == (first_pid, "resumed", (second_pid,))
        statuses = {item.pid: item.status for item in manager.detect_minecraft_processes(profiles)}
        assert statuses[first_pid] == "Running"
        assert statuses[second_pid] == "Suspended"
        assert manager.resume_suspended_on_exit() == []
        statuses = {item.pid: item.status for item in manager.detect_minecraft_processes(profiles)}
        assert statuses == {first_pid: "Running", second_pid: "Running"}
    finally:
        for pid in pids:
            try:
                process = psutil.Process(pid)
                if process.status() == psutil.STATUS_STOPPED:
                    process.resume()
                process.kill()
                process.wait(timeout=5)
            except psutil.NoSuchProcess:
                pass


def test_exit_only_undoes_current_session_suspensions(monkeypatch):
    manager = ProcessManager()
    handles = {pid: Mock() for pid in range(1, 6)}
    monkeypatch.setattr(manager, "_require_owned", handles.__getitem__)
    monkeypatch.setattr(manager, "_trim_suspended_memory", lambda pid: None)
    for pid, proc in handles.items():
        proc.status.return_value = psutil.STATUS_STOPPED if pid == 1 else psutil.STATUS_RUNNING
        manager.suspend_process(pid)
        proc.status.return_value = psutil.STATUS_STOPPED
    handles[1].suspend.assert_not_called()  # Already stopped by another program.
    handles[2].is_running.return_value = False  # Exited or PID reused.
    manager.resume_process(3)  # A later external suspension does not belong to us.
    handles[4].resume.side_effect = psutil.AccessDenied(4)

    assert manager.resume_suspended_on_exit() == [4]
    handles[1].resume.assert_not_called()
    handles[2].resume.assert_not_called()
    handles[3].resume.assert_called_once()
    handles[5].resume.assert_called_once()
    handles[4].resume.side_effect = None
    assert manager.resume_suspended_on_exit() == []
    assert handles[4].resume.call_count == 2
    handles[5].resume.assert_called_once()


def test_shutdown_waits_for_previous_game_and_never_forces(monkeypatch):
    manager = ProcessManager()
    first = Profile(name="First", minecraft_version="one")
    second = Profile(name="Second", minecraft_version="two", launch_mode="installed",
                     instance_directory="/custom/pack")
    running = ProcessInfo(10, first.id, first.name, "one", "Running", 0, 0, 1, True)
    monkeypatch.setattr(manager, "detect_minecraft_processes", lambda _: [running])
    stop = Mock(return_value=False)
    monkeypatch.setattr(manager, "stop_process", stop)
    launch = Mock(return_value=SimpleNamespace(pid=20))
    register = Mock()
    monkeypatch.setattr(manager, "register", register)
    with pytest.raises(ValueError, match="missing game folder"):
        manager.switch_to_profile(second, [first, second], launch, switch_action="stop",
                                  preflight=Mock(side_effect=ValueError("missing game folder")))
    stop.assert_not_called()
    with pytest.raises(RuntimeError, match="still open"):
        manager.switch_to_profile(second, [first, second], launch, switch_action="stop")
    stop.assert_called_once_with(10, timeout=15)
    launch.assert_not_called()
    stop.return_value = True
    assert manager.switch_to_profile(second, [first, second], launch, switch_action="stop") == (
        20, "started", ())
    register.assert_called_once_with(20, second.id, "/custom/pack", "two")


def test_manual_resume_pauses_the_active_game_first(monkeypatch):
    manager = ProcessManager()
    first = Profile(name="First", minecraft_version="one")
    second = Profile(name="Second", minecraft_version="two")
    running = ProcessInfo(10, first.id, first.name, "one", "Running", 0, 0, 1, True)
    paused = ProcessInfo(20, second.id, second.name, "two", "Suspended", 0, 0, 1, True)
    monkeypatch.setattr(manager, "detect_minecraft_processes", lambda _: [running, paused])
    calls = []
    monkeypatch.setattr(manager, "suspend_process", lambda pid: calls.append(("sleep", pid)))
    monkeypatch.setattr(manager, "_wait_for_suspension", lambda pid: calls.append(("wait", pid)))
    monkeypatch.setattr(manager, "resume_process", lambda pid: calls.append(("resume", pid)))
    manager.switch_to_profile(second, [first, second], None, resume_pid=20)
    assert calls == [("sleep", 10), ("wait", 10), ("resume", 20)]
    calls.clear()
    with pytest.raises(PermissionError):
        manager.switch_to_profile(second, [first, second], None, resume_pid=30)
    running.managed = False
    with pytest.raises(PermissionError):
        manager.switch_to_profile(second, [first, second], None, resume_pid=20)
    assert not calls
