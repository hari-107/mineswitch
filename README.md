# MineSwitch

MineSwitch is a local Python desktop application for keeping Minecraft launch profiles and managing Minecraft processes started from those profiles. It uses PySide6, psutil, and a JSON profile file. It does not modify Minecraft or TLauncher.

## Requirements

- Linux with a graphical desktop
- Python 3.12 or newer
- A configured Minecraft installation and launch command, or TLauncher

## Run

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python3 main.py
```

On first launch, optionally set default paths. Two starter profiles appear: Single Player 26.3 and Multiplayer 26.2. Their paths and commands are intentionally empty. Edit each profile before using Launch.

## Configuring a profile

Every profile needs an existing Minecraft directory. Choose one launch mode:

**Direct:** Enter a complete command as space-separated arguments. Quoted paths are supported. The first argument must be an absolute executable path. MineSwitch substitutes `{minecraft_directory}`, `{minecraft_version}`, `{java}`, and `{ram}` in each argument. For example, if you already have a working script that runs a specific Minecraft installation, a direct command can be:

```text
/absolute/path/to/launch-26.3.sh --gameDir {minecraft_directory} --version {minecraft_version}
```

That command is illustrative; it is only usable if the script exists and accepts those arguments. MineSwitch requires the direct command to expose a Minecraft signature and `--gameDir` matching the profile, so it can identify the process safely. MineSwitch does not generate Minecraft classpaths or authentication parameters. Keep the launched game process running in the foreground of the command for process control to work reliably. Place `{java_arguments}` and `{launcher_arguments}` as standalone arguments to insert those lists; `{ram}` inserts the configured RAM value.

**TLauncher:** Set the TLauncher executable or JAR. A JAR also requires an absolute Java executable path. MineSwitch starts TLauncher with your explicitly entered launcher arguments. It does **not** select the Minecraft version in TLauncher automatically: no verified version-selection interface is assumed. Choose the version in TLauncher. A Minecraft child process can be associated with the profile only when it remains a descendant of the started launcher and its `--gameDir` matches the configured profile directory.

In both modes, MineSwitch checks paths and executable permissions before launch. It uses `subprocess.Popen` with an argument list and `shell=False`.

## Process safety

MineSwitch shows processes with a Minecraft-specific command signature and a matching profile game directory. Only processes started by MineSwitch in the current app session can be stopped, suspended, or resumed. Ownership is checked with PID and process start time to avoid PID reuse. The controls are not shown for merely detected processes. A normal Stop sends a graceful termination and waits three seconds; a force kill requires a separate confirmation. Suspension uses psutil's OS process suspend/resume operations and asks for confirmation. No Java-wide kill is used.

Monitoring happens in a Qt background worker. The active-process cards show PID, CPU, RAM, runtime, and status. Process ownership does not persist across MineSwitch restarts. TLauncher may spawn a game process after the launcher exits or without a matching game directory; MineSwitch will not claim ownership in that case. A direct command that forks and exits similarly cannot be safely managed as the game process.

## Storage and logs

- `data/profiles.json`: profiles. Profile deletion never touches Minecraft files.
- `data/settings.json`: local settings, created when the welcome dialog is saved.
- `logs/mineswitch.log`: rotating application log.

## Tests

```bash
pytest -v
```

Tests use mocks and temporary files. They do not terminate a real Minecraft process.

## Desktop launcher

To add an application menu entry, copy `mineswitch.desktop.example` to `~/.local/share/applications/mineswitch.desktop` and replace the placeholder in `Exec` with the absolute path to your Python interpreter and this repository's `main.py`.
