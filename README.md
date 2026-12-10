# LinuxGram

An accessible Telegram client for Linux, designed to work well with screen readers like Orca.

## Features

- Full keyboard navigation and screen reader support
- Private chats, groups, and channels
- Send and receive text messages
- Multi-line message composer with `Enter` to send and `Shift+Enter` for a new line
- Voice message recording and playback
- Keyboard shortcut flow for voice messages with optional review-before-send behaviour
- File uploads and downloads
- Search for users, groups, and channels
- View user profiles with keyboard-focusable, selectable profile fields
- Mute/unmute chats
- Message reply support with context display
- Read receipts (sent/seen status)
- Configurable sound effects with bundled Telegram-style defaults
- Current-chat typing / recording / uploading announcements for screen reader users
- Load older messages on demand instead of being limited to the first loaded page

## Installation

### System Dependencies

**Gentoo:**
```bash
emerge -av gtk:4 pygobject gst-plugins-base gst-plugins-good gst-plugins-bad
```

**Debian/Ubuntu:**
```bash
sudo apt install python3-gi python3-gi-cairo gir1.2-gtk-4.0 gir1.2-gstreamer-1.0 \
    gstreamer1.0-plugins-base gstreamer1.0-plugins-good gstreamer1.0-plugins-bad
```

**Fedora:**
```bash
sudo dnf install python3-gobject gtk4 gstreamer1 gstreamer1-plugins-base \
    gstreamer1-plugins-good gstreamer1-plugins-bad-free
```

**Arch:**
```bash
sudo pacman -S python-gobject gtk4 gst-plugins-base gst-plugins-good gst-plugins-bad
```

### Install LinuxGram

```bash
pip install -e .
```

## Setup

Official release packages include the LinuxGram Telegram API configuration. Users do not need to register an application or enter API credentials.

Run the application:

```bash
linuxgram
```

### Developer setup

Forks and local source builds must use their own Telegram API credentials. Install the project with `pip install -e .` and run it with `linuxgram`. Credentials are read in this order:

1. `TELEGRAM_API_ID` and `TELEGRAM_API_HASH` environment variables.
2. A generated `linuxgram/_build_config.py` file in official release packages.
3. A private file at `~/.config/linuxgram/credentials.json`.

Example private credentials file:

```json
{
  "api_id": 123456,
  "api_hash": "your_api_hash"
}
```

Restrict the file permissions:

```bash
chmod 600 ~/.config/linuxgram/credentials.json
```

Never commit credentials or add them to a public issue. The generated release configuration is excluded from Git. Note that credentials embedded in a distributed application package can be extracted from that package; GitHub Secrets only prevent them from being published in the source repository.

The current AppImage bundles LinuxGram and its Python Telegram client dependencies, but uses the host system's Python, GTK 4, PyGObject, and GStreamer runtime. It is not yet a fully self-contained image. The first automated release targets x86_64; additional architectures and distribution-specific package checks will be added after initial validation.

## Keyboard Shortcuts

| Shortcut | Action |
|----------|--------|
| `Ctrl+N` | Search |
| `Ctrl+F` | Filter chat list |
| `Ctrl+Q` | Quit |
| `Alt+1` | Focus the conversations list |
| `Alt+2` | Focus the latest message in the current chat |
| `Alt+3` | Focus the first unread incoming message in the current chat |
| `Alt+B` | Focus the inline bot keyboard on the focused message |
| `Left Arrow` | Read the original message when the focused message is a reply |
| `Shift+Left Arrow` | Move focus to the original message when the focused message is a reply |
| `Right Arrow` | Focus the first media action (download/play) on the focused message |
| `Page Up` | Load older messages in the current chat |
| `Escape` | Go back / cancel active voice recording |
| `Enter` | Send message / activate |
| `Shift+Enter` | Insert a new line in the message composer |
| `Tab` | Navigate between areas |
| `Arrow Keys` | Navigate within lists and move between focused inline bot buttons |
| `Escape` (on a bot button) | Return focus to its message |

## Accessibility and Preferences Notes

- Typing activity announcements are limited to the currently open chat to avoid screen reader spam.
- Typing activity timeout can be adjusted in Preferences.
- Voice recording shortcut behaviour can be configured in Preferences:
  - stop and review before sending
  - stop and send immediately
- Sound effects can be previewed, customised per event, or reset back to the bundled defaults.
- Profile fields such as bio, phone number, and username are keyboard-focusable and selectable for easier review and copying.

## License

MIT
