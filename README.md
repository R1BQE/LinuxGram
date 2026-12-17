# LinuxGram

An accessible Telegram client for Linux, designed for keyboard-first use and screen reader support through GTK Accessibility / AT-SPI.

## Features

- Keyboard navigation and screen reader support.
- Private chats, groups, channels, and forum topics.
- Sending and receiving text messages.
- Multi-line message composer: `Enter` sends, `Shift+Enter` inserts a new line.
- Voice message recording and playback.
- In-app playback of audio files, including MP3, M4A, OGG, and Opus.
- Video downloads with automatic opening in the system's default media player.
- File uploads and downloads.
- Search for users, groups, and channels.
- Keyboard-accessible user profiles and selectable profile fields.
- Telegram chat folders and archive navigation.
- Mute and unmute chats.
- Message replies, editing, deletion, forwarding, and read receipts.
- Configurable sound effects.
- Typing, recording, and uploading status announcements for the current chat.
- Loading older messages on demand.
- Keyboard navigation for inline bot keyboards.

Some functions are still being refined and require regression testing. The documentation distinguishes implemented features from planned work.

## Project documentation

The `docs/` directory contains the technical documentation and is the starting point for contributors and AI coding agents:

- [AI agent context and working rules](docs/AI_CONTEXT.md)
- [Architecture](docs/ARCHITECTURE.md)
- [Source module map](docs/MODULES.md)
- [Implemented features and current status](docs/FEATURES.md)
- [Development roadmap](docs/ROADMAP.md)
- [Accessibility requirements](docs/ACCESSIBILITY.md)
- [Development, configuration, and runtime paths](docs/DEVELOPMENT.md)
- [Testing and manual regression scenarios](docs/TESTING.md)
- [Architecture decisions](docs/DECISIONS.md)

Start with [docs/AI_CONTEXT.md](docs/AI_CONTEXT.md) before assigning repository work to an AI agent.

## Installation

### Debian and Ubuntu

The easiest way to install LinuxGram from source is to clone the repository, install the system packages from the included dependency list, build the application, and run it.

**1. Clone the repository:**

```bash
clear
git clone https://github.com/R1BQE/LinuxGram.git
cd LinuxGram
```

**2. Install system dependencies:**

The file `packaging/debian/system-dependencies.txt` contains the required Debian/Ubuntu packages, one package per line.

```bash
clear
sudo apt update
xargs -r sudo apt install -y < packaging/debian/system-dependencies.txt
```

This installs Python and virtual-environment support, GTK 4 and its Python bindings, GStreamer and its plugins, and GeoClue 2 for system location requests.

**3. Build LinuxGram:**

```bash
clear
./build.sh
```

The build script creates the local `.venv` virtual environment, installs the required Python packages, installs LinuxGram into that environment, and checks the main imports. It does not install system packages; those are installed in the previous step. The script updates from `origin/main` before building, so check your local Git status before running it if you have uncommitted changes.

**4. Configure Telegram API credentials:**

A source checkout needs Telegram API credentials. Obtain an API ID and API hash from [my.telegram.org](https://my.telegram.org), then create the private credentials file:

```bash
clear
install -d -m 700 "$HOME/.config/linuxgram"
cat > "$HOME/.config/linuxgram/credentials.json" <<'EOF'
{
  "api_id": 123456,
  "api_hash": "PUT_YOUR_API_HASH_HERE"
}
EOF
chmod 600 "$HOME/.config/linuxgram/credentials.json"
```

Replace `123456` and `PUT_YOUR_API_HASH_HERE` with your own values. Keep this file secret. Do not commit it to Git or publish it in an issue.

**5. Run LinuxGram:**

```bash
clear
./run.sh
```

After initial setup, use `./run.sh` to start the application. To update the source and rebuild, run `./build.sh` after checking the working tree.

### Other distributions

The Debian package list is not intended for other distributions. Install the equivalent system packages for Python 3, Python venv, PyGObject, GTK 4, GStreamer 1.0 and its base/good/bad plugins, and GeoClue 2 using your distribution's package manager. Then run `./build.sh` and `./run.sh`.

## Telegram API credentials

Official release packages may include the project's generated Telegram API configuration. A checkout cloned from GitHub does not contain those credentials and must be configured using the private `~/.config/linuxgram/credentials.json` file described above.

Credentials embedded in a distributed application package can be extracted from that package. Never commit API credentials or send them in public bug reports.

## AppImage status

The current AppImage bundles LinuxGram and its Python Telegram client dependencies, but uses the host system's Python, GTK 4, PyGObject, and GStreamer runtime. It is not yet fully self-contained. The first automated release targets x86_64; additional architectures and distribution-specific package checks will be added after initial validation.

## Keyboard shortcuts

| Shortcut | Action |
|----------|--------|
| `Ctrl+N` | Search for users, groups, and channels |
| `Ctrl+F` | Filter the chat list |
| `Ctrl+Q` | Quit |
| `Alt+1` | Focus the conversations list |
| `Alt+2` | Focus the latest message in the current chat |
| `Alt+3` | Focus the first unread incoming message in the current chat |
| `Alt+4` | Focus the folders list |
| `Ctrl+0` | Open Favorites |
| `Ctrl+1` | Open All chats |
| `Ctrl+2` … `Ctrl+8` | Open the corresponding chat folder |
| `Ctrl+9` | Open Archive |
| `Alt+D` | Switch between the composer and message list |
| `Ctrl+T` | Open forum topics |
| `Alt+R` | Mark the current chat as read |
| `Alt+B` | Focus the inline bot keyboard on the focused message |
| `Ctrl+C` (on a message) | Copy the complete text of the focused message |
| `Alt+C` (on a message) | Open the complete message text in a separate reading window |
| `Alt+W` (on a message) | Announce the message date, local time, and whether it was edited |
| `Alt+P` | Play/pause audio on the focused media message; download and open video externally |
| `Space` (on a focused voice/audio message) | Play or pause the message |
| `Ctrl+Shift+Left` / `Ctrl+Shift+Right` | Seek 5 seconds backward / forward in the focused audio message |
| `Alt+S` | Cycle audio speed: 1x, 1.5x, 2x, 0.5x |
| `Alt+T` | Announce the current chat's contact/status and active typing or upload activity |
|  | Message, media, and chat-status shortcuts can be reassigned in Preferences → Keyboard shortcuts |
| `Ctrl+Shift+T` | Toggle automatic status and activity announcements for the current chat |
| `Left Arrow` | Read the original message when the focused message is a reply |
| `Shift+Left` | Move focus to the original message when the focused message is a reply |
| `Right Arrow` | Focus the first media action (download/play) on the focused message |
| `Page Up` | Load older messages in the current chat |
| `Ctrl+R` | Start or stop voice message recording (works in any keyboard layout) |
| `Delete` (on a message) | Delete all selected messages for yourself, or the focused message if none are selected |
| `Shift+Delete` (on a message) | Delete all selected messages for everyone, or the focused message if none are selected, when Telegram permits it |
| `Alt+Backspace` (on your own message) | Edit the message |
| `Enter` (on a message) | Reply to that message and focus the composer |
| `Enter` (on a command action) | Send the command to the current chat |
| `Enter` (on a link action) | Ask for confirmation, then open the link |
| `Escape` | Go back / cancel the active operation, depending on context |
| `Enter` | Send message / activate the focused control |
| `Shift+Enter` | Insert a new line in the message composer |
| `Tab` / `Shift+Tab` | Move through message actions, bot buttons, and the composer in forward or reverse order |
| `Arrow Keys` | Navigate within lists and move between focused inline bot buttons |
| `Escape` (on a bot button) | Return focus to its message |

Message navigation order is consistent in both directions: focus the message row, press Tab to visit its detected text actions (commands, links, and copyable fragments), then the inline bot keyboard, then the composer. Shift+Tab follows the same sequence in reverse. Links from messages require explicit confirmation before they are opened.

Letter shortcuts that must work independently of the active keyboard layout use physical XKB keycodes. User assignments can be changed in Preferences.

## Diagnostic logging

Detailed development tracing is enabled automatically. The private rotating log is stored at `~/.local/state/linuxgram/logs/linuxgram.log` (or under `$XDG_STATE_HOME`). It covers application/login/settings callbacks, chat and folder navigation, topics, search, message reading and actions, Telegram API calls, history cache, media upload/download/playback, keyboard shortcuts, focus changes, screen-reader announcement events, async tasks, and exceptions. Ordinary typed message text and message bodies are not logged by default. Safe technical chat/message identifiers may be recorded.

For a local-only investigation of the exact text sent to GTK screen-reader announcements, set `LINUXGRAM_DIAGNOSTIC_CONTENT=1` before launching. This can record private names and message excerpts; unset it after testing. Logs rotate at 10 MiB with five backups. Review logs before sharing.

## Accessibility and preferences

- Typing activity announcements are limited to the currently open chat.
- The typing activity timeout can be adjusted in Preferences.
- Voice recording shortcut behaviour can be configured to stop and review before sending, or stop and send immediately.
- Sound effects can be previewed, customised per event, or reset to the bundled defaults.
- Profile fields such as bio, phone number, and username are keyboard-focusable and selectable for easier review and copying.

## License

MIT
