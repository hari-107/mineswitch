"""Launch command construction without a shell or undocumented launcher switches."""
from abc import ABC, abstractmethod
import logging
import os
from pathlib import Path
import subprocess

import psutil

from app.core.process_manager import ProcessManager
from app.models.profile import Profile

log = logging.getLogger("mineswitch.launcher")


class LaunchError(ValueError):
    pass


class WindowsShellProcess:
    """The process handle returned by ShellExecuteEx, with Popen's used interface."""

    def __init__(self, pid: int, handle):
        self.pid = pid
        self._handle = handle
        self._exit_code = None

    def poll(self) -> int | None:
        if self._handle is None:
            return self._exit_code
        import ctypes
        from ctypes import wintypes

        kernel32 = ctypes.windll.kernel32
        kernel32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
        kernel32.WaitForSingleObject.restype = wintypes.DWORD
        result = kernel32.WaitForSingleObject(self._handle, 0)
        if result == 0x102:  # WAIT_TIMEOUT
            return None
        if result != 0:  # WAIT_OBJECT_0
            raise ctypes.WinError()
        code = wintypes.DWORD()
        kernel32.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
        kernel32.GetExitCodeProcess.restype = wintypes.BOOL
        if not kernel32.GetExitCodeProcess(self._handle, ctypes.byref(code)):
            raise ctypes.WinError()
        self._exit_code = code.value
        self.close()
        return self._exit_code

    def close(self) -> None:
        if self._handle is not None:
            import ctypes
            ctypes.windll.kernel32.CloseHandle(self._handle)
            self._handle = None

    def __del__(self):
        self.close()


def launch_windows_executable(command: list[str], cwd: str) -> WindowsShellProcess:
    """Open an EXE as Explorer does, while retaining its process handle."""
    import ctypes
    from ctypes import wintypes

    class ShellExecuteInfo(ctypes.Structure):
        _fields_ = [("cbSize", wintypes.DWORD), ("fMask", wintypes.ULONG),
                    ("hwnd", wintypes.HWND), ("lpVerb", wintypes.LPCWSTR),
                    ("lpFile", wintypes.LPCWSTR), ("lpParameters", wintypes.LPCWSTR),
                    ("lpDirectory", wintypes.LPCWSTR), ("nShow", ctypes.c_int),
                    ("hInstApp", wintypes.HINSTANCE), ("lpIDList", ctypes.c_void_p),
                    ("lpClass", wintypes.LPCWSTR), ("hkeyClass", wintypes.HKEY),
                    ("dwHotKey", wintypes.DWORD), ("hIcon", wintypes.HANDLE),
                    ("hProcess", wintypes.HANDLE)]

    info = ShellExecuteInfo()
    info.cbSize = ctypes.sizeof(info)
    info.fMask = 0x40  # SEE_MASK_NOCLOSEPROCESS
    info.lpVerb = "open"
    info.lpFile = command[0]
    info.lpParameters = subprocess.list2cmdline(command[1:])
    info.lpDirectory = cwd
    info.nShow = 1  # SW_SHOWNORMAL
    shell_execute = ctypes.windll.shell32.ShellExecuteExW
    shell_execute.argtypes = [ctypes.POINTER(ShellExecuteInfo)]
    shell_execute.restype = wintypes.BOOL
    ole32 = ctypes.windll.ole32
    ole32.CoInitializeEx.argtypes = [ctypes.c_void_p, wintypes.DWORD]
    ole32.CoInitializeEx.restype = ctypes.c_long
    initialized = ole32.CoInitializeEx(None, 0x2 | 0x4)  # STA, disable OLE1 DDE
    if initialized < 0 and initialized != -2147417850:  # RPC_E_CHANGED_MODE
        raise LaunchError(f"Could not initialize Windows desktop launch: 0x{initialized & 0xffffffff:08x}")
    try:
        opened = shell_execute(ctypes.byref(info))
        error = ctypes.WinError() if not opened else None
    finally:
        if initialized in (0, 1):
            ole32.CoUninitialize()
    if not opened:
        raise LaunchError(f"Could not open TLauncher: {error}")
    kernel32 = ctypes.windll.kernel32
    kernel32.GetProcessId.argtypes = [wintypes.HANDLE]
    kernel32.GetProcessId.restype = wintypes.DWORD
    pid = kernel32.GetProcessId(info.hProcess)
    if not pid:
        kernel32.CloseHandle(info.hProcess)
        raise LaunchError("TLauncher opened, but its process ID could not be read")
    return WindowsShellProcess(pid, info.hProcess)


def launcher_window_visible(pid: int) -> bool | None:
    """Check the starter and its children for a visible Windows launcher window."""
    if os.name != "nt":
        return None
    import ctypes
    from ctypes import wintypes

    try:
        pids = {pid, *(child.pid for child in psutil.Process(pid).children(recursive=True))}
    except (psutil.NoSuchProcess, psutil.AccessDenied):
        return False
    found = False
    user32 = ctypes.windll.user32

    def visit(hwnd, _):
        nonlocal found
        if user32.IsWindowVisible(hwnd):
            owner = wintypes.DWORD()
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(owner))
            if owner.value in pids:
                found = True
                return False
        return True

    callback = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)(visit)
    user32.EnumWindows(callback, 0)
    return found


def focus_process_window(pid: int) -> bool:
    """Restore a visible Windows game window when a suspended process resumes."""
    if os.name != "nt":
        return False
    import ctypes
    from ctypes import wintypes

    user32 = ctypes.windll.user32
    focused = False

    def visit(hwnd, _):
        nonlocal focused
        owner = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(owner))
        if owner.value == pid and user32.IsWindowVisible(hwnd):
            user32.ShowWindow(hwnd, 9)  # SW_RESTORE
            focused = bool(user32.SetForegroundWindow(hwnd))
            return False
        return True

    callback = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)(visit)
    user32.EnumWindows(callback, 0)
    return focused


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
