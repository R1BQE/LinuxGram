"""Configuration management for LinuxGram.

Handles user configuration, API credentials, and session paths
following XDG Base Directory specification.
"""

import json
import logging
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)


# Letter shortcuts use XKB physical keycodes so their meaning does not
# change when the user switches keyboard layouts. Format:
# physical:<XKB keycode>:<Gdk modifier mask>
DEFAULT_SHORTCUTS = {
    "copy_message_text": "physical:54:4",  # Ctrl + physical C
    "show_message_text": "physical:54:8",  # Alt + physical C
    "media_play": "physical:33:8",  # Alt + physical P
    "media_toggle": "space",
    "media_seek_backward": "<Control><Shift>Left",
    "media_seek_forward": "<Control><Shift>Right",
    "media_speed": "physical:39:8",  # Alt + physical S
    "announce_chat_status": "physical:28:8",  # Alt + physical T
    "toggle_chat_status_announcements": "physical:28:5",  # Ctrl + Shift + physical T
    "show_forum_topics": "physical:28:4",  # Ctrl + physical T
    "cancel_voice_recording": "physical:40:4",  # Ctrl + physical D
    "announce_message_datetime": "physical:25:8",  # Alt + physical W
}



def _load_api_credentials() -> tuple[int, str]:
    """Load credentials from environment, generated release config, or private file."""
    env_id = os.environ.get("TELEGRAM_API_ID", "").strip()
    env_hash = os.environ.get("TELEGRAM_API_HASH", "").strip()
    if env_id and env_hash:
        try:
            return int(env_id), env_hash
        except ValueError:
            logger.warning("TELEGRAM_API_ID must be an integer")

    try:
        from linuxgram._build_config import API_ID, API_HASH
        if API_ID and API_HASH:
            return int(API_ID), str(API_HASH)
    except (ImportError, AttributeError, TypeError, ValueError):
        pass

    credentials_path = get_config_dir() / "credentials.json"
    try:
        with credentials_path.open(encoding="utf-8") as credentials_file:
            credentials = json.load(credentials_file)
        api_id = int(credentials.get("api_id", 0))
        api_hash = str(credentials.get("api_hash", "")).strip()
        if api_id > 0 and api_hash:
            return api_id, api_hash
    except FileNotFoundError:
        pass
    except (OSError, json.JSONDecodeError, TypeError, ValueError) as error:
        logger.warning("Could not read Telegram credentials file: %s", error)

    return 0, ""


# Application name for XDG directories
APP_NAME = "linuxgram"
LEGACY_APP_NAME = "accessgram"


def _get_app_directory(base: Path) -> Path:
    """Return the LinuxGram directory, migrating the former AccessGram directory."""
    current = base / APP_NAME
    legacy = base / LEGACY_APP_NAME
    if not current.exists() and legacy.exists():
        try:
            legacy.rename(current)
            logger.info("Migrated legacy application directory %s to %s", legacy, current)
        except OSError as error:
            logger.warning("Could not migrate legacy application directory: %s", error)
            return legacy
    return current


def get_data_dir() -> Path:
    """Get XDG data directory for LinuxGram.

    Returns:
        Path to ~/.local/share/linuxgram/
    """
    xdg_data_home = os.environ.get("XDG_DATA_HOME", "")
    if xdg_data_home:
        base = Path(xdg_data_home)
    else:
        base = Path.home() / ".local" / "share"

    data_dir = _get_app_directory(base)
    data_dir.mkdir(parents=True, exist_ok=True)
    return data_dir


def get_config_dir() -> Path:
    """Get XDG config directory for LinuxGram.

    Returns:
        Path to ~/.config/linuxgram/
    """
    xdg_config_home = os.environ.get("XDG_CONFIG_HOME", "")
    if xdg_config_home:
        base = Path(xdg_config_home)
    else:
        base = Path.home() / ".config"

    config_dir = _get_app_directory(base)
    config_dir.mkdir(parents=True, exist_ok=True)
    return config_dir


def get_cache_dir() -> Path:
    """Get XDG cache directory for LinuxGram.

    Returns:
        Path to ~/.cache/linuxgram/
    """
    xdg_cache_home = os.environ.get("XDG_CACHE_HOME", "")
    if xdg_cache_home:
        base = Path(xdg_cache_home)
    else:
        base = Path.home() / ".cache"

    cache_dir = _get_app_directory(base)
    cache_dir.mkdir(parents=True, exist_ok=True)
    return cache_dir


def get_session_path() -> Path:
    """Get path for Telethon session file.

    Returns:
        Path to session file (without .session extension).
    """
    return get_data_dir() / "session"


def get_downloads_dir() -> Path:
    """Get directory for downloaded files.

    Returns:
        Path to downloads directory.
    """
    downloads = get_data_dir() / "downloads"
    downloads.mkdir(parents=True, exist_ok=True)
    return downloads


@dataclass
class Config:
    """Application configuration."""

    # Telegram API credentials (not stored in user preferences)
    api_id: int = field(default_factory=lambda: _load_api_credentials()[0])
    api_hash: str = field(default_factory=lambda: _load_api_credentials()[1])

    # UI preferences
    language: str = "ru"
    message_preview_length: int = 50
    max_messages_to_load: int = 100
    history_cache_days: int = 7

    # Accessibility settings
    announce_new_messages: bool = True
    announce_sent_messages: bool = True
    high_contrast: bool = False
    typing_announcements_enabled: bool = True
    typing_activity_timeout_seconds: float = 5.0
    announce_sender_name: bool = True
    sender_name_position: str = "before"
    shortcut_bindings: dict[str, str] = field(
        default_factory=lambda: DEFAULT_SHORTCUTS.copy()
    )

    # Audio settings
    voice_message_volume: float = 1.0
    voice_recording_shortcut_sends_immediately: bool = False
    sound_effects_enabled: bool = True
    sound_effects_volume: float = 2.0

    # Custom sound file paths (empty string = use bundled default sound)
    sound_file_message_sent: str = ""
    sound_file_message_received: str = ""
    sound_file_message_other_chat: str = ""
    sound_file_system_notification: str = ""

    # Internal - not saved
    _config_path: Path = field(default_factory=lambda: get_config_dir() / "config.json")

    def has_credentials(self) -> bool:
        """Check if API credentials are configured."""
        return bool(self.api_id and self.api_hash)

    def save(self) -> None:
        """Save configuration to disk."""
        data = {
            "language": self.language,
            "message_preview_length": self.message_preview_length,
            "max_messages_to_load": self.max_messages_to_load,
            "history_cache_days": self.history_cache_days,
            "announce_new_messages": self.announce_new_messages,
            "announce_sent_messages": self.announce_sent_messages,
            "high_contrast": self.high_contrast,
            "typing_announcements_enabled": self.typing_announcements_enabled,
            "typing_activity_timeout_seconds": self.typing_activity_timeout_seconds,
            "announce_sender_name": self.announce_sender_name,
            "sender_name_position": self.sender_name_position,
            "shortcut_bindings": self.shortcut_bindings,
            "voice_message_volume": self.voice_message_volume,
            "voice_recording_shortcut_sends_immediately": self.voice_recording_shortcut_sends_immediately,
            "sound_effects_enabled": self.sound_effects_enabled,
            "sound_effects_volume": self.sound_effects_volume,
            "sound_file_message_sent": self.sound_file_message_sent,
            "sound_file_message_received": self.sound_file_message_received,
            "sound_file_message_other_chat": self.sound_file_message_other_chat,
            "sound_file_system_notification": self.sound_file_system_notification,
        }

        try:
            # Write atomically
            tmp_path = self._config_path.with_suffix(".tmp")
            with open(tmp_path, "w") as f:
                json.dump(data, f, indent=2)
            tmp_path.rename(self._config_path)
            logger.debug("Configuration saved to %s", self._config_path)
        except OSError as e:
            logger.error("Failed to save configuration: %s", e)

    @classmethod
    def load(cls) -> "Config":
        """Load configuration from disk.

        Returns:
            Config instance with loaded or default values.
        """
        config_path = get_config_dir() / "config.json"
        config = cls(_config_path=config_path)

        if config_path.exists():
            try:
                with open(config_path) as f:
                    data = json.load(f)
                config._load_from_dict(data)
                logger.debug("Configuration loaded from %s", config_path)
            except (OSError, json.JSONDecodeError) as e:
                logger.warning("Failed to load configuration: %s", e)

        return config

    def _load_from_dict(self, data: dict[str, Any]) -> None:
        """Load values from a dictionary."""
        # Migrate old credentials only if no newer credential source is configured.
        if not self.has_credentials() and data.get("api_id") and data.get("api_hash"):
            try:
                self.api_id = int(data["api_id"])
                self.api_hash = str(data["api_hash"])
            except (TypeError, ValueError):
                logger.warning("Ignoring invalid legacy Telegram API credentials")
        if data.get("language") in {"ru", "en"}:
            self.language = str(data["language"])
        if "message_preview_length" in data:
            self.message_preview_length = int(data["message_preview_length"])
        if "max_messages_to_load" in data:
            self.max_messages_to_load = int(data["max_messages_to_load"])
        if data.get("history_cache_days") in {0, 1, 7, 30}:
            self.history_cache_days = int(data["history_cache_days"])
        if "announce_new_messages" in data:
            self.announce_new_messages = bool(data["announce_new_messages"])
        if "announce_sent_messages" in data:
            self.announce_sent_messages = bool(data["announce_sent_messages"])
        if "high_contrast" in data:
            self.high_contrast = bool(data["high_contrast"])
        if "typing_announcements_enabled" in data:
            self.typing_announcements_enabled = bool(data["typing_announcements_enabled"])
        if "typing_activity_timeout_seconds" in data:
            self.typing_activity_timeout_seconds = float(data["typing_activity_timeout_seconds"])
        if "announce_sender_name" in data:
            self.announce_sender_name = bool(data["announce_sender_name"])
        if data.get("sender_name_position") in {"before", "after"}:
            self.sender_name_position = str(data["sender_name_position"])
        saved_shortcuts = data.get("shortcut_bindings")
        if isinstance(saved_shortcuts, dict):
            self.shortcut_bindings = DEFAULT_SHORTCUTS.copy()
            legacy_defaults = {
                "copy_message_text": "<Control>c",
                "show_message_text": "<Alt>c",
                "media_play": "<Alt>p",
                "media_toggle": "space",
                "media_seek_backward": "<Control><Shift>Left",
                "media_seek_forward": "<Control><Shift>Right",
                "media_speed": "<Alt>s",
                "announce_chat_status": "<Alt>t",
                "toggle_chat_status_announcements": "<Control><Shift>t",
            }
            for name, accelerator in saved_shortcuts.items():
                if name not in DEFAULT_SHORTCUTS or not isinstance(accelerator, str):
                    continue
                # Upgrade shipped defaults from layout-dependent keyvals to
                # their physical-key equivalents. New user assignments are
                # already stored in the physical:<keycode>:<modifiers> format.
                if accelerator == legacy_defaults.get(name):
                    accelerator = DEFAULT_SHORTCUTS[name]
                self.shortcut_bindings[name] = accelerator
        elif "typing_announcement_debounce_seconds" in data:
            # Backward compatibility with older config files.
            self.typing_activity_timeout_seconds = float(data["typing_announcement_debounce_seconds"])
        if "voice_message_volume" in data:
            self.voice_message_volume = float(data["voice_message_volume"])
        if "voice_recording_shortcut_sends_immediately" in data:
            self.voice_recording_shortcut_sends_immediately = bool(
                data["voice_recording_shortcut_sends_immediately"]
            )
        if "sound_effects_enabled" in data:
            self.sound_effects_enabled = bool(data["sound_effects_enabled"])
        if "sound_effects_volume" in data:
            self.sound_effects_volume = float(data["sound_effects_volume"])
        if "sound_file_message_sent" in data:
            self.sound_file_message_sent = str(data["sound_file_message_sent"])
        if "sound_file_message_received" in data:
            self.sound_file_message_received = str(data["sound_file_message_received"])
        if "sound_file_message_other_chat" in data:
            self.sound_file_message_other_chat = str(data["sound_file_message_other_chat"])
        if "sound_file_system_notification" in data:
            self.sound_file_system_notification = str(data["sound_file_system_notification"])
