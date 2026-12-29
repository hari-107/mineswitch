# MineSwitch

MineSwitch is an open-source Python desktop app for launching installed Minecraft versions and switching between them. It runs locally and uses PySide6, psutil, minecraft-launcher-lib, and a JSON profile file.

[Run MineSwitch](#run) · [Switch games](#switching-games) · [Set up mods](#mods-and-separate-game-folders) · [FAQ](#faq) · [Contribute](#open-source-and-contributions)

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

MineSwitch scans known Minecraft locations, saved installation folders and Java in the background when it opens. Games start only when you select **Switch to version** or launch a profile. MineSwitch creates a profile on the first switch to an unsaved version.

The starter profiles use the folder names `Fabric 26.3` and `Fabric 26.2`. If a card says **Needs setup**, check the reason on the card. If your folder name differs, open **Edit**, select **Choose local version**, and save. Scanning can fill in missing paths but leaves your saved version and offline username alone.

## Switching games

The version picker, **Switch / Resume** and the process card's **Resume** button keep one managed game active at a time. In **Settings**, choose what to do with the previous game.

- **Sleep** pauses the game and keeps it in memory. Switching back resumes the same process. If a new launch fails during startup, MineSwitch tries to wake the previous game.
- **Shut down** requests a normal close and waits up to 15 seconds for the previous game to exit. Save your world before switching. If the game stays open, MineSwitch cancels the switch. Returning to a closed game requires a fresh launch.

While a game loads, the dashboard shows elapsed time. MineSwitch checks new game log output for graphics or sound initialization and watches for early exits for up to three minutes. A slow launch can continue beyond that point. The running status describes the process and does not guarantee that the main menu is ready.

## Mods and separate game folders

Use **Edit → Game instance folder** for a modpack with its own `mods`, `config` and `saves`. The installation folder still supplies libraries, Java and assets. MineSwitch can detect an existing `gameDir` in `launcher_profiles.json` when a version has one unambiguous location. For other mod loaders such as Forge, use the pack's instance folder and let the loader manage its mods.

For Fabric profiles using the main Minecraft folder, MineSwitch looks for a dedicated pack in this order.

1. `versions/<installed folder name>/mods`
2. `mods/<installed folder name>`
3. `mods/<Minecraft version>`, such as `mods/26.2`

The first existing folder wins, even when empty. Dedicated packs and separate instances use their own JARs without adding the shared set. If none exists, MineSwitch checks the JARs in the shared `mods` directory for Fabric metadata, common Minecraft and loader version requirements, and explicit `+mc` build tags. Hover over the mod count to see which files were selected or skipped. Fabric still resolves dependencies and conflicts. If a mod has incomplete or unusual metadata, use a dedicated pack. Explicit `-Dfabric.modsFolder` or `-Dfabric.addMods` arguments override automatic selection.

MineSwitch leaves your mod files in place. Restart a game to pick up changed mods. Resuming a sleeping process keeps its existing set.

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

MineSwitch identifies processes by their Minecraft command, game directory and version. Only games started in the current session can be controlled. MineSwitch checks the PID and process start time before acting. A matching game running outside the session blocks switching until you close it. Manual **Suspend** asks for confirmation. Manual **Stop** requests a close and waits three seconds. A force kill requires separate confirmation.

Suspension stops game CPU activity and further chunk processing while the process sleeps. It does not unload a world already open or discard that process's heap. On Windows, MineSwitch asks the OS to trim a sleeping game's physical working set; resuming it may take longer while pages are restored. The 512 MB heap is a Java setting, not a guarantee that total process RAM stays below 1 GB. For a low memory PC, open only the versions you need and watch each process card's actual RAM figure. Do not open the same world in two game processes at once.

**Closing MineSwitch resumes games it paused during this session** and leaves the games running. If a game cannot be resumed, you can cancel closing and retry. After a restart, MineSwitch can display existing games but no longer controls them.

Monitoring happens in a Qt background worker. The active-process cards show PID, CPU, RAM, runtime, and status. MineSwitch cannot manage a TLauncher game that starts after the launcher exits or lacks a matching game directory. The same limitation applies to a direct command that forks and exits.

## Storage and logs

- MineSwitch copies `data/profiles.json` into `data/profiles.local.json` on first use. The local copy holds your profiles and is ignored by Git. Deleting a profile never deletes Minecraft files.
- If you move profiles between Windows and Linux, MineSwitch clears paths specific to the previous OS on load so discovery can find replacements. Check any custom direct commands manually.
- Local settings live in `data/settings.json`.
- The rotating application log is `logs/mineswitch.log`. Installed games write their output to `logs/game-<profile-id>.log`.

## Tests

```bash
pytest -v
```

Tests use temporary files and short-lived test processes. GUI tests run offscreen and leave real Minecraft processes alone.

## Desktop launcher

To add an application menu entry, copy `mineswitch.desktop.example` to `~/.local/share/applications/mineswitch.desktop` and replace the placeholder in `Exec` with the absolute path to your Python interpreter and this repository's `main.py`.

## FAQ

### Why use Python when Minecraft is written in Java?

Minecraft runs in its own Java process. MineSwitch uses Python to find installed versions, build launch commands and manage those processes. PySide6 provides the desktop interface, and psutil lets MineSwitch pause, resume and monitor games on Linux and Windows. You need Python to [run MineSwitch from source](#run) and a compatible Java runtime for each game version.

### Would rewriting MineSwitch in Java improve my FPS?

A launcher rewrite alone is unlikely to improve FPS. Minecraft handles rendering and game logic in its own process. If memory is tight, check the RAM figures under **Active Processes** and try **Shut down** when switching.

### Does MineSwitch start every version it finds?

No. Opening MineSwitch scans your installations. You choose which game to start. For example, switching from 26.3 to 26.2 pauses 26.3 by default. Switching back pauses 26.2 and wakes the same 26.3 session.

### Why is my installed version missing from the picker?

Hover over the scan summary to see why a version is unavailable. Check the exact folder name under `versions`, the required Java runtime, libraries and any parent version. MineSwitch uses files already on your PC. Use your usual launcher to install missing files, then reopen MineSwitch.

### Should I use Sleep or Shut down?

Choose **Sleep** for quicker returns to an open game. A sleeping game still holds memory. Choose **Shut down** to free that memory if you can wait for a fresh launch next time. Save your world first. Change this under **Settings → Previous game on switch**.

### Why does the game use more than 512 MB of RAM?

The starter profiles set a 512 MB limit on the Java heap. The JVM and native libraries also use memory. If a modpack runs out of heap space, open **Edit → RAM** and raise the limit to a value your PC can support.

### Why are some mods skipped, or why are my new mods missing?

A shared Fabric mod may target a different Minecraft or loader version. Hover over the mod count to see the selected folder and skipped files. An empty [version-specific folder](#mods-and-separate-game-folders) also takes priority over shared mods. After changing a pack, fully close and relaunch that game. Resuming keeps the mods already loaded.

### Can I open the same world in two versions if one is asleep?

No. A paused game can still have the world open. Save and exit the world first. Use separate **Game instance folder** paths to keep each version's saves, mods and settings apart.

### What happens if the new game takes a long time or crashes?

MineSwitch shows elapsed loading time. It lets the game keep loading after the startup checks end. If the game exits during those checks, MineSwitch tries to resume the game it just paused. For an installed version, check `logs/game-<profile-id>.log` for the launch error.

### What happens when I close MineSwitch?

MineSwitch wakes games it paused, so several games may run at once after you exit. Close any games you no longer need first. A new MineSwitch session can display games left open by the previous session, but it cannot control them.

### Does the Multiplayer profile host a LAN server or sign me in?

No. It's a launch profile. MineSwitch doesn't host a server or sign you in to Microsoft. [Installed mode](#configuring-a-profile) uses an offline username. Realms and servers that require authentication need a signed-in session.

## Open source and contributions

[MineSwitch](https://github.com/hari-107/mineswitch) is available under the [MIT License](LICENSE). You can use, modify and share the code, including commercially. Keep the copyright and license notices with copies or substantial portions of the software.

Contributions are welcome, even if you've never written Python. A report about a missing Minecraft version, a test on Windows or Linux, or a clearer setup instruction can help other players.

- [Report a bug or suggest a feature](https://github.com/hari-107/mineswitch/issues). Tell us what you tried, what you expected and what happened.
- [Read the contribution guide](CONTRIBUTING.md) to set up a development copy, run the tests and submit a pull request.
