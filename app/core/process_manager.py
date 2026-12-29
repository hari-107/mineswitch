"""Conservative Minecraft discovery and owned-process controls."""
from dataclasses import dataclass
from datetime import timedelta
import logging
import os
from pathlib import Path
import time

import psutil

from app.core.discovery import version_matches

log = logging.getLogger("mineswitch.processes")
MAIN_CLASSES = ("net.minecraft.client.main.Main", "net.minecraft.launchwrapper.Launch",
                "cpw.mods.modlauncher.Launcher", "org.quiltmc.loader.impl.launch.knot.KnotClient",
                "net.fabricmc.loader.impl.launch.knot.KnotClient")


def _close_windows_game(pid: int) -> bool:
    """Request a normal window close. psutil.terminate() is a force kill on Windows."""
    import ctypes
    from ctypes import wintypes

    user32 = ctypes.windll.user32
    user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    user32.IsWindowVisible.argtypes = [wintypes.HWND]
    user32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
    sent = False

    def visit(hwnd, _):
        nonlocal sent
        owner = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(owner))
        if owner.value == pid and user32.IsWindowVisible(hwnd):
            sent = bool(user32.PostMessageW(hwnd, 0x0010, 0, 0))  # WM_CLOSE
        return not sent

    callback = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)(visit)
    user32.EnumWindows(callback, 0)
    return sent


@dataclass
class ProcessInfo:
    pid: int
    profile_id: str
    profile_name: str
    minecraft_version: str
    status: str
    cpu: float
    ram: int
    start_time: float
    managed: bool

    @property
    def runtime(self) -> str:
        seconds = max(0, int(time.time() - self.start_time))
        return str(timedelta(seconds=seconds))


class ProcessManager:
    def __init__(self):
        self._owned: dict[int, tuple[float, str]] = {}
        self._owned_directories: dict[int, str] = {}
        self._owned_versions: dict[int, str] = {}
        self._launchers: dict[int, tuple[float, str]] = {}
        self._suspended: dict[int, psutil.Process] = {}
        self._last_detected: set[int] = set()

    def register(self, pid: int, profile_id: str, directory: str, version: str, launcher: bool = False) -> None:
        proc = psutil.Process(pid)
        record = (proc.create_time(), profile_id)
        (self._launchers if launcher else self._owned)[pid] = record
        if not launcher:
            self._owned_directories[pid] = directory
            self._owned_versions[pid] = version
        log.info("Process start: PID %s profile %s launcher=%s", pid, profile_id, launcher)

    @staticmethod
    def _minecraft_signature(cmdline: list[str]) -> bool:
        return any(any(main in arg for main in MAIN_CLASSES) for arg in cmdline) or (
            any(arg == "--gameDir" or arg.startswith("--gameDir=") for arg in cmdline)
            and any(arg == "--version" or arg.startswith("--version=") or arg == "--assetIndex"
                    for arg in cmdline)
        )

    @staticmethod
    def _directory_match(cmdline: list[str], directory: str) -> bool:
        if not directory:
            return False
        target = str(Path(directory).resolve())
        for index, arg in enumerate(cmdline):
            if arg in ("--gameDir", "--workDir") and index + 1 < len(cmdline):
                if str(Path(cmdline[index + 1]).resolve()) == target:
                    return True
            if arg.startswith("--gameDir=") and str(Path(arg.split("=", 1)[1]).resolve()) == target:
                return True
        return False

    @staticmethod
    def _version(cmdline: list[str]) -> str | None:
        for index, arg in enumerate(cmdline):
            if arg == "--version" and index + 1 < len(cmdline):
                return cmdline[index + 1]
            if arg.startswith("--version="):
                return arg.split("=", 1)[1]
        return None

    def _same_process(self, pid: int, start: float) -> bool:
        try:
            return abs(psutil.Process(pid).create_time() - start) < 0.01
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            return False

    def is_managed_process(self, pid: int) -> bool:
        record = self._owned.get(pid)
        directory = self._owned_directories.get(pid)
        if not record or not directory or not self._same_process(pid, record[0]):
            return False
        try:
            cmd = psutil.Process(pid).cmdline()
            version = self._version(cmd)
            return (self._minecraft_signature(cmd) and self._directory_match(cmd, directory)
                    and (version is None or version_matches(version, self._owned_versions.get(pid, ""))))
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            return False

    def _adopt_launcher_children(self, profiles: dict) -> None:
        for launcher_pid, (start, profile_id) in list(self._launchers.items()):
            if not self._same_process(launcher_pid, start):
                self._launchers.pop(launcher_pid, None)
                continue
            profile = profiles.get(profile_id)
            if profile is None:
                continue
            try:
                children = psutil.Process(launcher_pid).children(recursive=True)
                for child in children:
                    cmd = child.cmdline()
                    version = self._version(cmd)
                    if (self._minecraft_signature(cmd)
                            and self._directory_match(cmd, profile.minecraft_directory)
                            and version is not None and version_matches(version, profile.minecraft_version)):
                        self._owned[child.pid] = (child.create_time(), profile_id)
                        self._owned_directories[child.pid] = profile.minecraft_directory
                        self._owned_versions[child.pid] = profile.minecraft_version
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                continue

    def detect_minecraft_processes(self, profiles: list) -> list[ProcessInfo]:
        by_id = {p.id: p for p in profiles}
        self._adopt_launcher_children(by_id)
        found = []
        for proc in psutil.process_iter(["pid", "cmdline", "create_time", "status", "memory_info"]):
            try:
                pid = proc.pid
                cmd = proc.info["cmdline"] or []
                actual_version = self._version(cmd)
                if not self._minecraft_signature(cmd):
                    continue
                record = self._owned.get(pid)
                owned_profile = by_id.get(record[1]) if record else None
                managed = bool(record and owned_profile and abs(proc.info["create_time"] - record[0]) < 0.01
                               and self._directory_match(cmd, self._owned_directories.get(pid, ""))
                               and (actual_version is None or
                                    version_matches(actual_version, owned_profile.minecraft_version)))
                directory_matches = [p for p in profiles if self._directory_match(cmd, p.game_directory)]
                if not directory_matches:
                    continue
                if managed:
                    profile = owned_profile
                elif actual_version:
                    exact = [p for p in directory_matches
                             if p.minecraft_version.casefold() == actual_version.casefold()]
                    compatible = exact or [p for p in directory_matches
                                           if version_matches(actual_version, p.minecraft_version)]
                    profile = compatible[0] if len(compatible) == 1 else None
                else:
                    profile = directory_matches[0] if len(directory_matches) == 1 else None
                status = "Suspended" if proc.info["status"] == psutil.STATUS_STOPPED else "Running"
                ram = proc.info["memory_info"].rss if proc.info["memory_info"] else 0
                found.append(ProcessInfo(pid, profile.id if profile else "",
                                         profile.name if profile else "Unmatched Minecraft",
                                         actual_version or (profile.minecraft_version if profile else "Unknown"), status,
                                         proc.cpu_percent(interval=None), ram, proc.info["create_time"], managed))
            except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess, TypeError, ValueError):
                continue
        detected = {item.pid for item in found}
        if detected != self._last_detected:
            log.info("Process detection: %d matching processes", len(found))
            self._last_detected = detected
        return found

    def _require_owned(self, pid: int):
        if not self.is_managed_process(pid):
            raise PermissionError("This process was not started by MineSwitch in this session")
        return psutil.Process(pid)

    def stop_process(self, pid: int, timeout: float = 3.0, force: bool = False) -> bool:
        proc = self._require_owned(pid)
        try:
            if proc.status() == psutil.STATUS_STOPPED:
                proc.resume()
            self._suspended.pop(pid, None)
            if os.name == "nt":
                if not _close_windows_game(pid) and not force:
                    return False
            else:
                proc.terminate()
            try:
                proc.wait(timeout=timeout)
            except psutil.TimeoutExpired:
                if not force:
                    return False
                proc.kill()
                proc.wait(timeout=timeout)
                log.warning("Process force-kill: PID %s", pid)
        except psutil.NoSuchProcess:
            pass
        self._suspended.pop(pid, None)
        self._owned.pop(pid, None)
        self._owned_directories.pop(pid, None)
        self._owned_versions.pop(pid, None)
        log.info("Process stop: PID %s", pid)
        return True

    def suspend_process(self, pid: int) -> None:
        proc = self._require_owned(pid)
        if proc.status() == psutil.STATUS_STOPPED:
            return
        proc.suspend()
        self._suspended[pid] = proc
        try:
            self._trim_suspended_memory(pid)
        except OSError:
            log.exception("Could not trim sleeping process %s", pid)
        log.info("Process suspension: PID %s", pid)

    @staticmethod
    def _trim_suspended_memory(pid: int) -> None:
        """Ask Windows to page out a sleeping game without changing its heap limit."""
        if os.name != "nt":
            return
        import ctypes
        from ctypes import wintypes

        kernel32 = ctypes.windll.kernel32
        kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        kernel32.OpenProcess.restype = wintypes.HANDLE
        kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
        kernel32.CloseHandle.restype = wintypes.BOOL
        handle = kernel32.OpenProcess(0x0100 | 0x0400, False, pid)
        if not handle:
            log.warning("Could not trim sleeping process %s", pid)
            return
        try:
            empty_working_set = ctypes.windll.psapi.EmptyWorkingSet
            empty_working_set.argtypes = [wintypes.HANDLE]
            empty_working_set.restype = wintypes.BOOL
            if not empty_working_set(handle):
                log.warning("Could not trim sleeping process %s", pid)
        finally:
            kernel32.CloseHandle(handle)

    def resume_process(self, pid: int) -> None:
        self._require_owned(pid).resume()
        self._suspended.pop(pid, None)
        log.info("Process resume: PID %s", pid)

    def resume_suspended_on_exit(self) -> list[int]:
        """Undo only our suspensions, including games whose profile was edited or removed."""
        failed = []
        for pid, proc in list(self._suspended.items()):
            try:
                # The original psutil handle also checks for PID reuse.
                if proc.is_running() and proc.status() == psutil.STATUS_STOPPED:
                    self.resume_process(pid)
            except psutil.NoSuchProcess:
                pass
            except (psutil.Error, OSError):
                log.exception("Could not resume PID %s on exit", pid)
                failed.append(pid)
                continue
            self._suspended.pop(pid, None)
        return failed

    def switch_to_profile(self, profile, profiles: list, launch, *, switch_action: str = "sleep",
                          resume_pid: int | None = None, preflight=None) -> tuple[int, str, tuple[int, ...]]:
        """Finish pausing or closing the active game before running the next one."""
        if switch_action not in ("sleep", "stop"):
            raise ValueError("Unknown switch action")
        processes = self.detect_minecraft_processes(profiles)
        # A profile may have been edited or removed while its JVM was running.
        visible = {item.pid for item in processes}
        for pid in self._owned.keys() - visible:
            if self.is_managed_process(pid):
                raise RuntimeError(f"Game {pid} no longer matches a profile. Close it before switching.")
        selected = [item for item in processes if item.profile_id == profile.id]
        if any(not item.managed and (item.status != "Suspended" or item.profile_id == profile.id)
               for item in processes):
            raise PermissionError("Minecraft is running outside this MineSwitch session. Close it before switching.")
        if resume_pid is not None:
            selected = [item for item in selected if item.pid == resume_pid]
            if not selected:
                raise PermissionError("The selected game is no longer managed by MineSwitch")
        if len(selected) > 1:
            raise RuntimeError("Multiple copies of this profile are open. Select one in Active Processes.")
        target = selected[0] if selected else None
        if target is None and preflight is not None:
            preflight()
        others = [item for item in processes if item.managed and item is not target
                  and item.status != "Suspended"]
        sleeping = []
        try:
            for item in others:
                if switch_action == "stop":
                    if not self.stop_process(item.pid, timeout=15):
                        raise RuntimeError(f"{item.profile_name} is still open. Close it and try switching again.")
                else:
                    self.suspend_process(item.pid)
                    sleeping.append(item.pid)
                    self._wait_for_suspension(item.pid)
            if target:
                if target.status == "Suspended":
                    self.resume_process(target.pid)
                    return target.pid, "resumed", tuple(sleeping)
                return target.pid, "active", tuple(sleeping)
            process = launch()
            self.register(process.pid, profile.id, profile.game_directory,
                          profile.minecraft_version)
            return process.pid, "started", tuple(sleeping)
        except Exception:
            for pid in reversed(sleeping):
                try:
                    self.resume_process(pid)
                except Exception:
                    log.exception("Could not resume PID %s after switch failure", pid)
            raise

    def _wait_for_suspension(self, pid: int) -> None:
        proc = self._suspended.get(pid)
        if proc is None:
            return
        deadline = time.monotonic() + 2
        try:
            while proc.status() != psutil.STATUS_STOPPED:
                if time.monotonic() >= deadline:
                    raise RuntimeError(f"Game {pid} did not pause. Switch cancelled.")
                time.sleep(0.02)
        except psutil.NoSuchProcess:
            self._suspended.pop(pid, None)
