"""Voice message player widget for LinuxGram.

Provides an accessible audio player for Telegram voice messages
with play/pause controls and progress display.
"""

import logging
from pathlib import Path
from typing import Any

import gi

gi.require_version("Gtk", "4.0")

from gi.repository import GLib, Gtk

from linuxgram.utils.i18n import tr
from linuxgram.audio.player import AudioPlayer, PlayerState, get_player
from linuxgram.core.media import MediaManager
from linuxgram.utils.async_bridge import create_task_with_callback
from linuxgram.utils.formatting import get_media_duration

logger = logging.getLogger(__name__)


class VoicePlayerWidget(Gtk.Box):
    """Widget for playing voice messages.

    Displays play/pause button, progress bar, and duration.
    Handles downloading voice messages before playback.
    """

    def __init__(
        self,
        message: Any,
        media_manager: MediaManager | None = None,
        *,
        is_voice: bool = True,
        on_announce: Any = None,
    ) -> None:
        """Initialize the voice player widget.

        Args:
            message: The Telethon message containing a voice note.
            media_manager: Optional media manager for downloads.
        """
        super().__init__(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self.message = message
        self._media_manager = media_manager
        self._is_voice = is_voice
        self._media_label = tr("voice message") if is_voice else tr("audio file")
        self._on_announce = on_announce
        self._player = get_player()
        self._voice_path: Path | None = None
        self._is_current = False  # Whether this widget owns the player
        self._is_loading = False
        self._speed_values = (1.0, 1.5, 2.0, 0.5)
        self._speed_index = 0
        self._duration = self._get_duration()

        self._build_ui()

    def _get_duration(self) -> int:
        """Get voice message duration in seconds."""
        return get_media_duration(self.message)

    def _format_time(self, seconds: float) -> str:
        """Format seconds as M:SS."""
        mins = int(seconds) // 60
        secs = int(seconds) % 60
        return f"{mins}:{secs:02d}"

    def _build_ui(self) -> None:
        """Build the player UI."""
        # Play/Pause button
        self._play_button = Gtk.Button()
        self._play_button.set_icon_name("media-playback-start-symbolic")
        self._play_button.add_css_class("circular")
        self._play_button.update_property(
            [Gtk.AccessibleProperty.LABEL],
            [tr(f"Play {self._media_label}")],
        )
        self._play_button.connect("clicked", self._on_play_clicked)
        self.append(self._play_button)

        # Progress/time display
        time_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        time_box.set_hexpand(True)

        # Progress bar
        self._progress = Gtk.ProgressBar()
        self._progress.set_fraction(0)
        self._progress.set_hexpand(True)
        self._progress.update_property(
            [Gtk.AccessibleProperty.LABEL],
            [tr("Playback progress")],
        )
        time_box.append(self._progress)

        # Time labels
        time_labels = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL)
        time_labels.set_hexpand(True)

        self._position_label = Gtk.Label(label=tr("0:00"))
        self._position_label.add_css_class("caption")
        self._position_label.add_css_class("dim-label")
        self._position_label.set_xalign(0)
        time_labels.append(self._position_label)

        spacer = Gtk.Box()
        spacer.set_hexpand(True)
        time_labels.append(spacer)

        self._duration_label = Gtk.Label(label=self._format_time(self._duration))
        self._duration_label.add_css_class("caption")
        self._duration_label.add_css_class("dim-label")
        self._duration_label.set_xalign(1)
        time_labels.append(self._duration_label)

        time_box.append(time_labels)
        self.append(time_box)

        # Loading spinner (hidden by default)
        self._spinner = Gtk.Spinner()
        self._spinner.set_visible(False)
        self.append(self._spinner)

    def _on_play_clicked(self, button: Gtk.Button) -> None:
        """Handle play/pause button click."""
        self.toggle_playback()

    def _announce(self, text: str) -> None:
        if self._on_announce:
            self._on_announce(text)
        else:
            logger.info("Audio player: %s", text)

    def toggle_playback(self) -> bool:
        """Toggle this message's playback without moving keyboard focus."""
        if self._is_loading:
            self._announce("Download is already in progress")
            return True
        owns_loaded_track = (
            self._voice_path is not None
            and self._player.current_file == self._voice_path
        )
        if owns_loaded_track and self._player.state == PlayerState.PLAYING:
            if self._player.pause():
                self._is_current = True
                self._update_button_state(PlayerState.PAUSED)
            return True
        if owns_loaded_track and self._player.state == PlayerState.PAUSED:
            if self._player.play():
                self._is_current = True
                self._update_button_state(PlayerState.PLAYING)
            return True
        if self._voice_path and self._voice_path.exists():
            self._start_playback()
        else:
            self._download_and_play()
        return True

    def seek_by(self, seconds: float) -> bool:
        """Seek relative to the current position in five-second increments."""
        if self._player.current_file != self._voice_path or self._player.state == PlayerState.STOPPED:
            return False
        duration = self._player.get_duration() or float(self._duration)
        position = self._player.get_position()
        target = max(0.0, min(position + seconds, duration)) if duration > 0 else max(0.0, position + seconds)
        return self._player.seek(target)

    def cycle_speed(self) -> bool:
        """Cycle playback speed through 1x, 1.5x, 2x and 0.5x."""
        if (
            self._voice_path is None
            or self._player.current_file != self._voice_path
            or self._player.state == PlayerState.STOPPED
        ):
            return False
        next_index = (self._speed_index + 1) % len(self._speed_values)
        rate = self._speed_values[next_index]
        if not self._player.set_rate(rate):
            logger.warning("Playback rate change to %s failed", rate)
            self._announce("Could not change playback speed")
            return True
        self._speed_index = next_index
        logger.info("Playback speed changed to %s", rate)
        self._announce(f"Playback speed {rate:g}x")
        return True

    def _download_and_play(self) -> None:
        """Download the voice message and then play it."""
        self._set_loading(True)
        self._play_button.set_sensitive(False)

        # Download to cache
        create_task_with_callback(
            self._download_voice(),
            self._on_download_complete,
            self._on_download_error,
        )

    async def _download_voice(self) -> Path | None:
        """Download the voice message."""
        if self._media_manager:
            if self._is_voice:
                return await self._media_manager.download_voice(self.message)
            return await self._media_manager.download_media(self.message)
        else:
            # Fallback: use client directly (need to get it somehow)
            # For now, just return None
            logger.warning("No media manager available for download")
            return None

    def _on_download_complete(self, path: Path | None) -> None:
        """Handle download completion."""
        self._set_loading(False)
        self._play_button.set_sensitive(True)

        if path:
            self._voice_path = path
            self._start_playback()
        else:
            logger.error("Failed to download audio message")
            self._announce("Download failed")

    def _on_download_error(self, error: Exception) -> None:
        """Handle download error."""
        self._set_loading(False)
        self._play_button.set_sensitive(True)
        logger.exception("Failed to download audio message: %s", error)
        self._announce("Download failed")

    def _start_playback(self) -> None:
        """Start playing the voice message."""
        if not self._voice_path:
            return

        # Stop any other playback
        if self._player.state != PlayerState.STOPPED:
            self._player.stop()

        # Set up callbacks
        self._player.set_callbacks(
            on_state_changed=self._on_state_changed,
            on_position_changed=self._on_position_changed,
            on_finished=self._on_finished,
            on_error=self._on_error,
        )

        # Load and play
        if self._player.load(self._voice_path):
            self._is_current = True
            self._speed_index = 0
            if self._player.play():
                self._update_button_state(PlayerState.PLAYING)
            else:
                self._is_current = False
                self._announce("Не удалось начать воспроизведение")
        else:
            self._is_current = False
            self._announce("Could not load audio file")

    def _on_state_changed(self, state: PlayerState) -> None:
        """Handle player state changes."""
        GLib.idle_add(self._update_button_state, state)

    def _on_position_changed(self, position: float, duration: float) -> None:
        """Handle position updates."""

        def update():
            if duration > 0:
                self._progress.set_fraction(position / duration)
            self._position_label.set_label(self._format_time(position))
            return False

        GLib.idle_add(update)

    def _on_finished(self) -> None:
        """Handle playback finished."""

        def reset():
            self._is_current = False
            self._update_button_state(PlayerState.STOPPED)
            self._progress.set_fraction(0)
            self._position_label.set_label(tr("0:00"))
            return False

        GLib.idle_add(reset)

    def _on_error(self, error: str) -> None:
        """Handle playback error."""
        logger.error("Voice playback error: %s", error)
        GLib.idle_add(self._on_finished)

    def _update_button_state(self, state: PlayerState) -> None:
        """Update button icon based on player state."""
        if state == PlayerState.PLAYING:
            self._play_button.set_icon_name("media-playback-pause-symbolic")
            self._play_button.update_property(
                [Gtk.AccessibleProperty.LABEL],
                [tr(f"Pause {self._media_label}")],
            )
        else:
            self._play_button.set_icon_name("media-playback-start-symbolic")
            self._play_button.update_property(
                [Gtk.AccessibleProperty.LABEL],
                [tr(f"Play {self._media_label}")],
            )

    def _set_loading(self, loading: bool) -> None:
        """Show/hide loading state."""
        self._is_loading = loading
        self._spinner.set_visible(loading)
        if loading:
            self._spinner.start()
        else:
            self._spinner.stop()

    def stop(self) -> None:
        """Stop playback only if this widget still owns the shared player."""
        if self._is_current and self._player.current_file == self._voice_path:
            self._player.stop()
        self._is_current = False
