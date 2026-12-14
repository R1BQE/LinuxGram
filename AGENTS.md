# Repository Guidelines

## Project entry point

Before changing code, read [docs/AI_CONTEXT.md](docs/AI_CONTEXT.md). It links to the architecture, module map, feature status, roadmap, accessibility requirements, development instructions, tests, and architecture decisions.

The project is an accessible GTK 4 / Python Telegram client. Keyboard and screen-reader accessibility are core requirements.

## Project Structure

- `linuxgram/core/`: Telethon wrapper, authentication, and media operations.
- `linuxgram/ui/`: GTK4 main window, dialogs, and reusable widgets.
- `linuxgram/accessibility/`: screen-reader announcements and focus helpers.
- `linuxgram/audio/`: GStreamer playback, recording, and sound effects.
- `linuxgram/utils/`: configuration, formatting, and GLib/asyncio bridge.
- `tests/`: automated tests. Current coverage is limited; see [docs/TESTING.md](docs/TESTING.md).
- `docs/`: technical documentation and roadmap.

## Build and Run

Use the repository scripts:

```bash
clear
./build.sh
./run.sh
```

The build script creates/uses `.venv` and pulls `origin/main` before building. Check `git status` before running it if local changes exist.

For Python commands:

```bash
clear
source .venv/bin/activate
python -m linuxgram
python -m pytest -q
```

Debian/Ubuntu system dependencies are listed in `packaging/debian/system-dependencies.txt`.

## Code and UI Rules

- Use Python 4-space indentation and type hints consistent with nearby code.
- Follow the configured Black/Ruff style in `pyproject.toml`.
- Inspect all call sites before changing a shared method or callback.
- Do not rewrite large parts of `ui/window.py` for a local change.
- GTK widgets must only be updated in the GTK/GLib main context.
- Use `utils/async_bridge.py` for async operations initiated from GTK callbacks.
- Preserve chat-session token checks and other stale-result guards.
- Every interactive widget needs a meaningful accessible name and correct role.
- Test keyboard navigation, focus restoration, and screen-reader announcements.
- Keep layout-independent shortcuts in the physical XKB keycode format already used by the project.
- Do not treat code presence as proof of manual verification.

## Tests and Documentation

- Add focused automated tests where practical.
- Record manual test steps and actual results.
- Update `docs/FEATURES.md` and `docs/ROADMAP.md` when feature status changes.
- Update `README.md` when user-visible installation steps or shortcuts change.
- Update architecture/accessibility documentation when implementation patterns change.

## Git Workflow

- `main` is the primary working branch.
- Keep changes focused and commits descriptive.
- Do not create branches or pull requests as a routine requirement without agreement.
- Never commit Telegram credentials, session files, private user data, or chat contents.

## Runtime Data

- Config: `~/.config/linuxgram/config.json`
- Credentials: `~/.config/linuxgram/credentials.json`
- Telethon session: `~/.local/share/linuxgram/session.session`
- Downloads: `~/.local/share/linuxgram/downloads/`
- Cache: `~/.cache/linuxgram/`

Do not delete the data directory when cleaning the cache; it contains the Telegram session.
