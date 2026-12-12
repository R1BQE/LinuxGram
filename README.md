# LinuxGram

An accessible Telegram client for Linux, designed to work with screen readers such as Orca.

## Features

- Keyboard navigation and screen reader support.
- Private chats, groups, and channels.
- Sending and receiving text messages.
- Multi-line message composer: `Enter` sends, `Shift+Enter` inserts a new line.
- Voice message recording and playback.
- In-app playback of audio files, including MP3, M4A, OGG, and Opus.
- Video downloads with automatic opening in the system's default media player.
- File uploads and downloads.
- Search for users, groups, and channels.
- Keyboard-accessible user profiles and selectable profile fields.
- Mute and unmute chats.
- Message replies and read receipts.
- Configurable sound effects.
- Typing, recording, and uploading status announcements for the current chat.
- Loading older messages on demand.
- Keyboard navigation for inline bot keyboards.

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

The build script creates the local `.venv` virtual environment, installs the required Python packages, installs LinuxGram into that environment, and checks the main imports. It does not install system packages; those are installed in the previous step.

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

That's it. After the initial setup, use `./run.sh` to start the application. To update the source and rebuild, run `./build.sh` again; it pulls the latest changes from the `main` branch before building.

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
| `Ctrl+N` | Search |
| `Ctrl+F` | Filter chat list |
| `Ctrl+Q` | Quit |
| `Alt+1` | Focus the conversations list |
| `Alt+2` | Focus the latest message in the current chat |
| `Alt+3` | Focus the first unread incoming message in the current chat |
| `Alt+B` | Focus the inline bot keyboard on the focused message |
| `Ctrl+C` (on a message) | Copy the complete text of the focused message |
| `Alt+C` (on a message) | Open the complete message text in a separate reading window |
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
| `Delete` (on a message) | Delete the message only for yourself |
| `Shift+Delete` (on a message) | Delete the message for everyone, when Telegram permits it |
| `Alt+Backspace` (on your own message) | Edit the message |
| `Enter` (on a message) | Reply to that message and focus the composer |
| `Enter` (on a command action) | Send the command to the current chat |
| `Enter` (on a link action) | Ask for confirmation, then open the link |
| `Escape` | Go back / cancel active voice recording |
| `Enter` | Send message / activate the focused control |
| `Shift+Enter` | Insert a new line in the message composer |
| `Tab` / `Shift+Tab` | Move through message actions, bot buttons, and the composer in forward or reverse order |
| `Arrow Keys` | Navigate within lists and move between focused inline bot buttons |
| `Escape` (on a bot button) | Return focus to its message |

Message navigation order is consistent in both directions: focus the message row, press Tab to visit its detected text actions (commands, links, and copyable fragments), then the inline bot keyboard, then the composer. Shift+Tab follows the same sequence in reverse. Links from messages require explicit confirmation before they are opened.

## Accessibility and preferences

- Typing activity announcements are limited to the currently open chat.
- The typing activity timeout can be adjusted in Preferences.
- Voice recording shortcut behaviour can be configured to stop and review before sending, or stop and send immediately.
- Sound effects can be previewed, customised per event, or reset to the bundled defaults.
- Profile fields such as bio, phone number, and username are keyboard-focusable and selectable for easier review and copying.

## License

MIT
