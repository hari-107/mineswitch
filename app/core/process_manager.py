"""Conservative Minecraft discovery and owned-process controls."""
from dataclasses import dataclass
from datetime import timedelta
import logging
from pathlib import Path
import time

import psutil

log = logging.getLogger("mineswitch.processes")
MAIN_CLASSES = ("net.minecraft.client.main.Main", "net.minecraft.launchwrapper.Launch",
                "cpw.mods.modlauncher.Launcher", "org.quiltmc.loader.impl.launch.knot.KnotClient",
                "net.fabricmc.loader.impl.launch.knot.KnotClient")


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
                    and (version is None or version == self._owned_versions.get(pid)))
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
                            and (version is None or version == profile.minecraft_version)):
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
                record = self._owned.get(pid)
                owned_profile = by_id.get(record[1]) if record else None
                managed = bool(record and owned_profile and abs(proc.info["create_time"] - record[0]) < 0.01
                               and self._minecraft_signature(cmd)
                               and self._directory_match(cmd, self._owned_directories.get(pid, ""))
                               and (actual_version is None or actual_version == owned_profile.minecraft_version))
                profile = by_id.get(record[1]) if managed else next(
                    (p for p in profiles if self._minecraft_signature(cmd)
                     and self._directory_match(cmd, p.minecraft_directory)), None)
                if profile is None:
                    continue
                if not managed and not self._minecraft_signature(cmd):
                    continue
                status = "Suspended" if proc.info["status"] == psutil.STATUS_STOPPED else "Running"
                ram = proc.info["memory_info"].rss if proc.info["memory_info"] else 0
                found.append(ProcessInfo(pid, profile.id, profile.name,
                                         actual_version or profile.minecraft_version, status,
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
            proc.terminate()
            proc.wait(timeout=timeout)
            self._owned.pop(pid, None)
            self._owned_directories.pop(pid, None)
            self._owned_versions.pop(pid, None)
            log.info("Process stop: PID %s", pid)
            return True
        except psutil.TimeoutExpired:
            if force:
                proc.kill()
                proc.wait(timeout=timeout)
                self._owned.pop(pid, None)
                self._owned_directories.pop(pid, None)
                self._owned_versions.pop(pid, None)
                log.warning("Process force-kill: PID %s", pid)
                return True
            return False
        except psutil.NoSuchProcess:
            self._owned.pop(pid, None)
            self._owned_directories.pop(pid, None)
            self._owned_versions.pop(pid, None)
            return True

    def suspend_process(self, pid: int) -> None:
        self._require_owned(pid).suspend()
        log.info("Process suspension: PID %s", pid)

    def resume_process(self, pid: int) -> None:
        self._require_owned(pid).resume()
        log.info("Process resume: PID %s", pid)
