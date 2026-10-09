# MineSwitch

MineSwitch is a local Python desktop application for launching installed Minecraft versions and switching among game processes. It uses PySide6, psutil, minecraft-launcher-lib, and a JSON profile file.

## Requirements

- Linux or Windows with a graphical desktop
- Python 3.12 or newer recommended
- Installed Minecraft version files, libraries, assets, and a compatible local Java runtime

## Run

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python3 main.py
```

On Windows, activate `.venv\Scripts\Activate.ps1` and run `python main.py`.

MineSwitch scans known local locations for installed version folders and Java. The **Switch to version** picker lists versions whose local files can form a launch command. Selecting a version starts it directly or resumes its sleeping process. The first selection creates a profile; **Add Profile** offers the same local versions. The two saved profiles use Fabric 26.3 and Fabric 26.2. An installed version that refers to a missing parent version stays unavailable until that parent is installed.

## Configuring a profile

Every profile needs an existing Minecraft directory. Choose one launch mode:

**Installed:** Select the exact folder name from `versions` and an offline username. MineSwitch builds the Java command from local version metadata, libraries, assets, natives, and the matching local runtime. It does not open TLauncher, install or download files, load a world automatically, or reuse launcher tokens. Offline accounts can use single player and servers that allow offline authentication; online authenticated servers and Realms require an authenticated Microsoft session. The default Java heap limit is 512 MB, with a small initial heap. You may raise it in the profile if a modded version needs more.

**Direct:** Enter a complete command as space-separated arguments. Quoted paths are supported. The first argument must be an absolute executable path. MineSwitch substitutes `{minecraft_directory}`, `{minecraft_version}`, `{java}`, and `{ram}` in each argument. For example, if you already have a working script that runs a specific Minecraft installation, a direct command can be:

```text
/absolute/path/to/launch-26.3.sh --gameDir {minecraft_directory} --version {minecraft_version}
```

That command is illustrative; it is only usable if the script exists and accepts those arguments. MineSwitch requires the direct command to expose a Minecraft signature and `--gameDir` matching the profile, so it can identify the process safely. MineSwitch does not generate Minecraft classpaths or authentication parameters. Keep the launched game process running in the foreground of the command for process control to work reliably. Place `{java_arguments}` and `{launcher_arguments}` as standalone arguments to insert those lists; `{ram}` inserts the configured RAM value.

**TLauncher:** Set the TLauncher executable or JAR. A JAR also requires an absolute Java executable path. MineSwitch starts TLauncher with your explicitly entered launcher arguments. It does **not** select the Minecraft version in TLauncher automatically: no verified version-selection interface is assumed. Choose the version in TLauncher. A Minecraft child process can be associated with the profile only when it remains a descendant of the started launcher, its `--gameDir` matches the configured profile directory, and its reported version matches the profile.

MineSwitch checks paths and executable permissions before launch. Installed versions, direct commands, and TLauncher JARs use `subprocess.Popen` with an argument list and `shell=False`. On Windows, TLauncher EXEs open through the Windows desktop shell.

## Process safety

MineSwitch shows processes with a Minecraft-specific command signature and a matching profile game directory. When several profiles use the same directory, MineSwitch uses the process's reported version to identify the correct profile. An unmatched version is shown without controls. Only processes started by MineSwitch in the current app session can be stopped, suspended, or resumed. Ownership is checked with PID and process start time to avoid PID reuse. Switching to an installed version suspends other MineSwitch owned games, resumes the selected game if it was sleeping, or starts it. A failed switch resumes the previous game. Manual Suspend still asks for confirmation. A normal Stop sends graceful termination and waits three seconds; a force kill requires separate confirmation.

Suspension stops game CPU activity and further chunk processing while the process sleeps. It does not unload a world already open or discard that process's heap. On Windows, MineSwitch asks the OS to trim a sleeping game's physical working set; resuming it may take longer while pages are restored. The 512 MB heap is a Java setting, not a guarantee that total process RAM stays below 1 GB. For a low memory PC, open only the versions you need and watch each process card's actual RAM figure. Do not open the same world in two game processes at once.

Monitoring happens in a Qt background worker. The active-process cards show PID, CPU, RAM, runtime, and status. Process ownership does not persist across MineSwitch restarts. TLauncher may spawn a game process after the launcher exits or without a matching game directory; MineSwitch will not claim ownership in that case. A direct command that forks and exits similarly cannot be safely managed as the game process.

## Storage and logs

- `data/profiles.json`: profiles. Profile deletion never touches Minecraft files.
- `data/settings.json`: local settings, created when the welcome dialog is saved.
- `logs/mineswitch.log`: rotating application log.
- `logs/game-<profile-id>.log`: output from directly launched installed versions.

## Tests

```bash
pytest -v
```

Tests use mocks and temporary files. They do not terminate a real Minecraft process.

## Desktop launcher

To add an application menu entry, copy `mineswitch.desktop.example` to `~/.local/share/applications/mineswitch.desktop` and replace the placeholder in `Exec` with the absolute path to your Python interpreter and this repository's `main.py`.
