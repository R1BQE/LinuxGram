# CLAUDE.md

Claude Code instructions for the LinuxGram repository.

## First read

Read [docs/AI_CONTEXT.md](docs/AI_CONTEXT.md) before starting a task. Then consult the relevant architecture, module, feature, roadmap, accessibility, development, and testing documents under `docs/`.

LinuxGram is an accessible Telegram client for Linux built with Python, GTK 4, Telethon, asyncio/GLib, and GStreamer. Keyboard and screen-reader support are core product requirements.

## Build and development

Use the repository scripts:

```bash
clear
./build.sh
./run.sh
```

The build script creates/uses `.venv` and pulls the latest `origin/main` before building. Check the Git working tree before running it if local modifications exist.

For Python tools:

```bash
clear
source .venv/bin/activate
python -m pytest -q
ruff check linuxgram tests
black --check linuxgram tests
mypy linuxgram
```

The current automated test coverage is limited. See [docs/TESTING.md](docs/TESTING.md).

## Architecture essentials

- `linuxgram/__main__.py` initializes GTK/GStreamer and configures the GLib asyncio policy.
- `linuxgram/app.py` owns Gtk.Application lifecycle, authentication startup, windows, and Preferences.
- `linuxgram/core/auth.py` implements phone/code/2FA authentication.
- `linuxgram/core/client.py` wraps Telethon operations and dispatches Telegram events.
- `linuxgram/ui/window.py` contains MainWindow, ChatRow, MessageRow, keyboard handling, chat/message lists, and much of the UI behavior.
- `linuxgram/utils/async_bridge.py` provides `run_async()` and `create_task_with_callback()`.
- `linuxgram/accessibility/` contains announcements and focus helpers.
- `linuxgram/audio/` contains GStreamer playback, recording, and sound effects.

The main window is large and highly connected. Before changing it, locate all relevant methods and call sites. Do not replace whole sections without understanding state, focus, async tasks, and event callbacks.

## Event loop and UI updates

GTK and asyncio are integrated with PyGObject's `GLibEventLoopPolicy`.

- Schedule coroutines from GTK callbacks through the existing async bridge.
- Update GTK widgets only in the GTK/GLib main context.
- Use `GLib.idle_add()` where appropriate to schedule UI updates.
- Keep stale-result/session-token checks when chat or topic changes during a request.
- Handle exceptions from background tasks; do not silently discard them.

## Accessibility requirements

- Every interactive widget needs a useful accessible label and correct semantic role.
- Preserve keyboard operation and logical Tab/Shift+Tab order.
- Ensure focus is restored after dialogs and asynchronous operations.
- Announce important state changes and errors without excessive duplicate announcements.
- Do not turn every focusable element into a link or button.
- Layout-independent letter shortcuts use physical XKB keycodes in the format documented in `docs/ACCESSIBILITY.md`.
- Test with an actual screen reader/AT-SPI where possible; source inspection alone is not verification.

## Data and secrets

- Config: `~/.config/linuxgram/config.json`
- Credentials: `~/.config/linuxgram/credentials.json` or environment variables / build config.
- Telethon session: `~/.local/share/linuxgram/session.session`
- Downloads: `~/.local/share/linuxgram/downloads/`
- Cache: `~/.cache/linuxgram/`

Never commit credentials, session files, private chat content, or personal user data. Cache cleanup must not remove the session in the data directory.

## Mandatory documentation workflow

Documentation is part of every implementation task. Do not treat it as optional cleanup or defer it to a later task.

Before changing code, read the relevant documentation and identify which documents the planned change affects. Update those documents alongside the implementation, preferably in the same logical commit.

Update the applicable files:
- `docs/FEATURES.md` for feature behavior, status, limitations, and verification state.
- `docs/ROADMAP.md` for progress, completed items, priorities, and new follow-up work.
- `docs/ARCHITECTURE.md` / `docs/MODULES.md` for architecture, module responsibilities, data flow, and new files.
- `docs/ACCESSIBILITY.md` for keyboard interaction, focus, accessible labels/roles, announcements, and AT-SPI.
- `docs/DEVELOPMENT.md` for dependencies, setup, build/run instructions, configuration, and diagnostics.
- `docs/TESTING.md` for tests and regression procedures, including actual results.
- `docs/DECISIONS.md` for significant design decisions and rationale.
- `README.md` for user-facing changes, installation, usage, and shortcuts.

Before declaring the task complete, compare the documentation with the final code and ensure that planned, implemented, and manually verified states are clearly distinguished. Never claim tests or manual checks that were not run. Do not leave documentation for a future task. If no document needs changing, explain why in the completion report. Always list the documents updated.

## Working rules

- `main` is the primary branch; do not introduce branch/PR workflow without agreement.
- Inspect relevant code and all call sites before modifying behavior.
- Keep changes focused and avoid unrelated refactors.
- Preserve existing shortcut behavior unless a change is explicitly requested.
- Add tests where practical and report exactly which tests were run.
- Update documentation whenever behavior, architecture, shortcuts, or task status changes.
- Distinguish implemented, verified, and planned functionality. Never claim a manual test was run if it was not.
