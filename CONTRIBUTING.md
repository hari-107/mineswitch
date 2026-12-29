# Contributing to MineSwitch

You can help by testing a Minecraft setup, improving the [FAQ](README.md#faq), reporting a bug or contributing code.

MineSwitch uses the [MIT License](LICENSE). Please submit only work you have permission to share under those terms.

## Report a bug or suggest a feature

Search [existing issues](https://github.com/hari-107/mineswitch/issues) for the same problem. If you find a match, add any new details there. Otherwise, [open an issue](https://github.com/hari-107/mineswitch/issues/new).

For a bug, include the steps to reproduce it, what you expected and what actually happened. Mention your operating system, Python and Java versions, Minecraft version and mod loader. For switching problems, include both game versions and whether you chose **Sleep** or **Shut down**.

Share only the relevant lines from [the logs](README.md#storage-and-logs). Remove usernames, personal file paths, server addresses and access tokens from logs and screenshots before posting.

For a feature request, describe what you're trying to do and how the change would help. A short example is useful.

## Submit a change

1. [Fork MineSwitch](https://github.com/hari-107/mineswitch/fork), clone your fork and open the project directory.
2. Create a branch for one change, for example `git switch -c fix-version-picker`.
3. Follow the [setup instructions](README.md#run) to create a virtual environment and install dependencies.
4. Make your change. For a bug fix, add a test that reproduces the problem when practical. Run `python -m pytest -q` from the project root.
5. Review `git diff` and `git status` before committing. Keep local profiles, settings, logs, game files and mod JARs out of your commit.
6. Push your branch to your fork and [open a pull request](https://github.com/hari-107/mineswitch/compare) against `main`. Explain the change, link any related issue and mention what you tested.

## Test safely

The automated tests run the interface offscreen and use temporary files and test processes. You can run them without a Minecraft installation. For code that pauses, resumes or stops a game, test with a process created by the test itself. Keep the checks that protect games started outside the current MineSwitch session.

For manual testing, use a separate **Game instance folder** with a disposable world. Never open the same world in two game processes, even if one is asleep.
