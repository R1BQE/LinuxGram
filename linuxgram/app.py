"""LinuxGram GTK Application.

Main application class that manages the GTK lifecycle, windows,
and coordinates between the Telegram client and UI.
"""

import asyncio
import logging
import os
import sys

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")

from gi.repository import Gdk, Gio, GLib, Gtk

from linuxgram.core.auth import AuthManager, AuthState
from linuxgram.core.client import LinuxGramClient
from linuxgram.ui.login import LoginView
from linuxgram.ui.window import MainWindow
from linuxgram.utils.async_bridge import run_async
from linuxgram.utils.config import DEFAULT_SHORTCUTS, Config
from linuxgram.utils.i18n import set_language, tr
from linuxgram.utils.diagnostics import instrument_class

logger = logging.getLogger(__name__)


class _PreferencesTabList(Gtk.Box):
    """Accessible container for the preferences tab controls."""

    __gtype_name__ = "LinuxGramPreferencesTabList"


class _PreferencesTab(Gtk.ToggleButton):
    """A toggle button exposed to assistive technology as a tab."""

    __gtype_name__ = "LinuxGramPreferencesTab"


_PreferencesTabList.set_accessible_role(Gtk.AccessibleRole.TAB_LIST)
_PreferencesTab.set_accessible_role(Gtk.AccessibleRole.TAB)

# Configure logging
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
)


def _basename_or_default(path: str) -> str:
    """Return the file basename for display, or the bundled Telegram default when empty."""
    if path:
        return os.path.basename(path)
    return "Telegram default"


class LinuxGramApplication(Gtk.Application):
    """Main GTK Application for LinuxGram.

    This class manages the application lifecycle, handles authentication,
    and creates the main window.
    """

    def __init__(self) -> None:
        """Initialize the application."""
        super().__init__(
            application_id="org.r1bqe.LinuxGram",
            flags=Gio.ApplicationFlags.DEFAULT_FLAGS,
        )

        self._config = Config.load()
        set_language(self._config.language)
        self._auth_manager: AuthManager | None = None
        self._client: LinuxGramClient | None = None
        self._main_window: MainWindow | None = None
        self._login_window: Gtk.Window | None = None
        self._preferences_window: Gtk.Window | None = None
        self._holding = False
        self._activation_started = False

    def do_startup(self) -> None:
        """Called when the application starts."""
        Gtk.Application.do_startup(self)
        self._setup_actions()
        logger.info("LinuxGram started")

    def do_activate(self) -> None:
        """Called when the application is activated."""
        # Gtk.Application forwards subsequent launches to the existing process.
        # Do not create a second Telethon client against the same SQLite session.
        if self._activation_started:
            logger.info("Ignoring duplicate application activation")
            window = self._main_window or self._login_window
            if window is not None:
                window.present()
            return

        self._activation_started = True

        # Hold the app to prevent it from quitting before async startup completes.
        self.hold()
        self._holding = True

        # API credentials are supplied by the release build or local configuration.
        run_async(self._start_auth())

    def do_shutdown(self) -> None:
        """Called when the application shuts down."""
        # Disconnect client
        if self._client and self._client.is_connected:
            run_async(self._client.disconnect())

        # Save configuration
        self._config.save()

        Gtk.Application.do_shutdown(self)
        logger.info("LinuxGram shut down")

    def _setup_actions(self) -> None:
        """Set up application actions (menu items, shortcuts)."""
        # Quit action
        quit_action = Gio.SimpleAction.new("quit", None)
        quit_action.connect("activate", self._on_quit)
        self.add_action(quit_action)
        self.set_accels_for_action("app.quit", ["<Control>q"])

        # About action
        about_action = Gio.SimpleAction.new("about", None)
        about_action.connect("activate", self._on_about)
        self.add_action(about_action)

        # Preferences action
        preferences_action = Gio.SimpleAction.new("preferences", None)
        preferences_action.connect("activate", self._on_preferences)
        self.add_action(preferences_action)
        self.set_accels_for_action("app.preferences", ["<Control>comma"])

    def _release_hold(self) -> None:
        """Release the application hold if held."""
        if self._holding:
            self.release()
            self._holding = False

    def _on_quit(self, action: Gio.SimpleAction, param: None) -> None:
        """Handle quit action."""
        self.quit()

    def _on_about(self, action: Gio.SimpleAction, param: None) -> None:
        """Show about dialog."""
        about = Gtk.AboutDialog(
            transient_for=self._main_window or self._login_window,
            modal=True,
            program_name="LinuxGram",
            version="0.1.0",
            comments=tr("An accessible Telegram client for Linux"),
            website="https://github.com/R1BQE/LinuxGram",
            license_type=Gtk.License.MIT_X11,
            authors=["LinuxGram Contributors"],
        )
        about.present()

    def _on_preferences(self, action: Gio.SimpleAction, param: None) -> None:
        """Show preferences dialog."""
        if self._preferences_window:
            self._preferences_window.present()
            return

        from linuxgram.audio.sound_effects import (
            SOUND_EVENT_LABELS,
            SoundEvent,
            get_sound_effects,
        )

        preferences = Gtk.Window(
            title=tr("LinuxGram - Preferences"),
            default_width=640,
            default_height=650,
            transient_for=self._main_window or self._login_window,
            modal=True,
        )
        preferences.set_application(self)

        preferences.update_property(
            [Gtk.AccessibleProperty.LABEL],
            [tr("LinuxGram Preferences")],
        )

        scroll = Gtk.ScrolledWindow(vexpand=True)
        scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)

        content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=16)
        content.set_margin_top(24)
        content.set_margin_bottom(24)
        content.set_margin_start(24)
        content.set_margin_end(24)

        title = Gtk.Label(label=tr("Preferences"))
        title.add_css_class("title-2")
        title.set_xalign(0)
        content.append(title)

        language_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
        language_label = Gtk.Label(label=tr("Interface language"))
        language_label.set_xalign(0)
        language_label.set_hexpand(True)
        language_row.append(language_label)

        # Gtk.DropDown exposes its selected item and model strings to AT-SPI.
        # Gtk.ComboBoxText was announced by some screen readers as anonymous panels.
        language_model = Gtk.StringList.new(["Русский", "English"])
        language_selector = Gtk.DropDown.new(language_model, None)
        language_selector.set_selected(0 if self._config.language == "ru" else 1)
        language_selector.set_enable_search(False)
        language_label.set_mnemonic_widget(language_selector)
        language_selector.update_property(
            [Gtk.AccessibleProperty.LABEL, Gtk.AccessibleProperty.HELP_TEXT],
            [tr("Interface language"), tr("Choose the language used by LinuxGram")],
        )
        language_row.append(language_selector)
        content.append(language_row)

        def on_language_changed(selector: Gtk.DropDown, _property: object) -> None:
            selected_index = selector.get_selected()
            selected_language = {0: "ru", 1: "en"}.get(selected_index)
            if selected_language and selected_language != self._config.language:
                self._config.language = selected_language
                self._config.save()
                set_language(selected_language)
                language_label.set_text(tr("Interface language"))
                if self._main_window:
                    self._main_window._announcer.announce(
                        tr("Language saved. Restart LinuxGram to apply it everywhere.")
                    )

        language_selector.connect("notify::selected", on_language_changed)

        # -- Message history cache ----------------------------------------
        cache_heading = Gtk.Label(label=tr("Message history cache"))
        cache_heading.add_css_class("heading")
        cache_heading.set_xalign(0)
        content.append(cache_heading)

        cache_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
        cache_label = Gtk.Label(label=tr("Keep downloaded message history"))
        cache_label.set_xalign(0)
        cache_label.set_hexpand(True)
        cache_row.append(cache_label)

        cache_values = [0, 1, 7, 30]
        cache_labels = [
            tr("Do not cache"),
            tr("1 day"),
            tr("7 days"),
            tr("30 days"),
        ]
        cache_selector = Gtk.DropDown.new(Gtk.StringList.new(cache_labels), None)
        cache_selector.set_selected(
            cache_values.index(self._config.history_cache_days)
            if self._config.history_cache_days in cache_values else 2
        )
        cache_selector.set_enable_search(False)
        cache_label.set_mnemonic_widget(cache_selector)
        cache_selector.update_property(
            [Gtk.AccessibleProperty.LABEL, Gtk.AccessibleProperty.HELP_TEXT],
            [
                tr("Keep downloaded message history"),
                tr("Choose how long locally downloaded message history is retained"),
            ],
        )
        cache_row.append(cache_selector)
        content.append(cache_row)

        def on_history_cache_changed(selector: Gtk.DropDown, _property: object) -> None:
            selected = selector.get_selected()
            if selected >= len(cache_values):
                return
            days = cache_values[selected]
            self._config.history_cache_days = days
            self._config.save()
            if self._client is not None:
                run_async(self._client.set_history_cache_days(days))

        cache_selector.connect("notify::selected", on_history_cache_changed)

        # -- Sounds section ------------------------------------------------

        sounds_heading = Gtk.Label(label=tr("Sounds"))
        sounds_heading.add_css_class("heading")
        sounds_heading.set_xalign(0)
        content.append(sounds_heading)

        sounds_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
        sounds_row.set_hexpand(True)

        sounds_label = Gtk.Label(label=tr("Enable sounds"))
        sounds_label.set_xalign(0)
        sounds_label.set_hexpand(True)
        sounds_row.append(sounds_label)

        sounds_switch = Gtk.Switch()
        sounds_switch.set_active(self._config.sound_effects_enabled)
        sounds_switch.update_property(
            [Gtk.AccessibleProperty.LABEL, Gtk.AccessibleProperty.HELP_TEXT],
            [tr("Enable sounds"), tr("Toggle UI sounds on or off")],
        )
        sounds_row.append(sounds_switch)
        content.append(sounds_row)

        voice_shortcut_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
        voice_shortcut_row.set_hexpand(True)

        voice_shortcut_label = Gtk.Label(label=tr("Voice shortcut stops and sends immediately"))
        voice_shortcut_label.set_xalign(0)
        voice_shortcut_label.set_hexpand(True)
        voice_shortcut_row.append(voice_shortcut_label)

        voice_shortcut_switch = Gtk.Switch()
        voice_shortcut_switch.set_active(self._config.voice_recording_shortcut_sends_immediately)
        voice_shortcut_switch.update_property(
            [Gtk.AccessibleProperty.LABEL, Gtk.AccessibleProperty.HELP_TEXT],
            [
                tr("Voice shortcut stops and sends immediately"),
                tr("If enabled, pressing Control Shift R to stop a recording sends the voice message immediately. If disabled, stopping enters review mode and focuses the send and cancel controls."),
            ],
        )
        voice_shortcut_row.append(voice_shortcut_switch)
        content.append(voice_shortcut_row)

        # Mapping from SoundEvent to config attribute name
        _event_config_attrs: dict[SoundEvent, str] = {
            SoundEvent.MESSAGE_SENT: "sound_file_message_sent",
            SoundEvent.MESSAGE_RECEIVED: "sound_file_message_received",
            SoundEvent.MESSAGE_OTHER_CHAT: "sound_file_message_other_chat",
            SoundEvent.SYSTEM_NOTIFICATION: "sound_file_system_notification",
        }

        sound_effects = get_sound_effects()

        for event in SoundEvent:
            event_label = tr(SOUND_EVENT_LABELS.get(event, event.name))
            config_attr = _event_config_attrs[event]
            current_path = getattr(self._config, config_attr, "")

            event_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)

            label_widget = Gtk.Label(label=tr(event_label))
            label_widget.set_xalign(0)
            label_widget.add_css_class("caption-heading")
            event_box.append(label_widget)

            row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)

            file_label = Gtk.Label(
                label=_basename_or_default(current_path),
                ellipsize=3,  # Pango.EllipsizeMode.END
            )
            file_label.set_xalign(0)
            file_label.set_hexpand(True)
            file_label.update_property(
                [Gtk.AccessibleProperty.LABEL],
                [tr(f"Current sound for {event_label}")],
            )
            row.append(file_label)

            choose_btn = Gtk.Button(label=tr("Choose..."))
            choose_btn.update_property(
                [Gtk.AccessibleProperty.LABEL],
                [tr(f"Choose sound file for {event_label}")],
            )
            row.append(choose_btn)

            preview_btn = Gtk.Button(label=tr("Preview"))
            preview_btn.update_property(
                [Gtk.AccessibleProperty.LABEL],
                [tr(f"Preview sound for {event_label}")],
            )
            row.append(preview_btn)

            reset_btn = Gtk.Button(label=tr("Reset"))
            reset_btn.update_property(
                [Gtk.AccessibleProperty.LABEL],
                [tr(f"Reset {event_label} to bundled Telegram default sound")],
            )
            row.append(reset_btn)

            event_box.append(row)
            content.append(event_box)

            # -- callbacks (capture loop vars) --

            def _make_choose_cb(
                ev: SoundEvent, attr: str, lbl: Gtk.Label
            ):  # type: ignore[no-untyped-def]
                def on_choose(_btn: Gtk.Button) -> None:
                    dialog = Gtk.FileDialog()
                    dialog.set_title(tr(f"Select sound for {SOUND_EVENT_LABELS.get(ev, '')}"))

                    audio_filter = Gtk.FileFilter()
                    audio_filter.set_name(tr("Audio files"))
                    for pattern in ("*.wav", "*.ogg", "*.opus", "*.mp3", "*.m4a", "*.flac"):
                        audio_filter.add_pattern(pattern)

                    filters = Gio.ListStore.new(Gtk.FileFilter)
                    filters.append(audio_filter)
                    dialog.set_filters(filters)
                    dialog.set_default_filter(audio_filter)

                    dialog.open(
                        preferences, None, lambda d, res: _on_file_chosen(d, res, ev, attr, lbl)
                    )

                return on_choose

            def _on_file_chosen(
                dialog: Gtk.FileDialog,
                result: Gio.AsyncResult,
                ev: SoundEvent,
                attr: str,
                lbl: Gtk.Label,
            ) -> None:
                try:
                    gfile = dialog.open_finish(result)
                except GLib.Error:
                    return
                if not gfile:
                    return
                path = gfile.get_path() or ""
                if not path:
                    return

                setattr(self._config, attr, path)
                self._config.save()
                sound_effects.set_custom_sound(ev, path)
                lbl.set_label(_basename_or_default(path))

            def _make_preview_cb(ev: SoundEvent):  # type: ignore[no-untyped-def]
                def on_preview(_btn: Gtk.Button) -> None:
                    sound_effects.play(ev)

                return on_preview

            def _make_reset_cb(
                ev: SoundEvent, attr: str, lbl: Gtk.Label
            ):  # type: ignore[no-untyped-def]
                def on_reset(_btn: Gtk.Button) -> None:
                    setattr(self._config, attr, "")
                    self._config.save()
                    sound_effects.clear_custom_sound(ev)
                    lbl.set_label(tr("Telegram default"))

                return on_reset

            choose_btn.connect("clicked", _make_choose_cb(event, config_attr, file_label))
            preview_btn.connect("clicked", _make_preview_cb(event))
            reset_btn.connect("clicked", _make_reset_cb(event, config_attr, file_label))

        accessibility_separator = Gtk.Separator(orientation=Gtk.Orientation.HORIZONTAL)
        content.append(accessibility_separator)

        accessibility_title = Gtk.Label(label=tr("Accessibility"))
        accessibility_title.add_css_class("heading")
        accessibility_title.set_xalign(0)
        content.append(accessibility_title)

        sender_announcement_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
        sender_announcement_row.set_hexpand(True)
        sender_announcement_label = Gtk.Label(label=tr("Announce sender name"))
        sender_announcement_label.set_xalign(0)
        sender_announcement_label.set_hexpand(True)
        sender_announcement_row.append(sender_announcement_label)
        sender_announcement_switch = Gtk.Switch()
        sender_announcement_switch.set_active(self._config.announce_sender_name)
        sender_announcement_switch.update_property(
            [Gtk.AccessibleProperty.LABEL, Gtk.AccessibleProperty.HELP_TEXT],
            [tr("Announce sender name"), tr("Include the sender name in the accessible announcement for each message")],
        )
        sender_announcement_row.append(sender_announcement_switch)
        content.append(sender_announcement_row)

        sender_position_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
        sender_position_label = Gtk.Label(label=tr("Sender name position"))
        sender_position_label.set_xalign(0)
        sender_position_label.set_hexpand(True)
        sender_position_row.append(sender_position_label)
        sender_position_model = Gtk.StringList.new([tr("Before message"), tr("After message")])
        sender_position_selector = Gtk.DropDown.new(sender_position_model, None)
        sender_position_selector.set_selected(1 if self._config.sender_name_position == "after" else 0)
        sender_position_selector.set_sensitive(self._config.announce_sender_name)
        sender_position_selector.update_property(
            [Gtk.AccessibleProperty.LABEL, Gtk.AccessibleProperty.HELP_TEXT],
            [tr("Sender name position"), tr("Choose whether the sender name is spoken before or after the message text")],
        )
        sender_position_row.append(sender_position_selector)
        content.append(sender_position_row)

        def on_sender_announcement_toggled(switch: Gtk.Switch, _param: object) -> None:
            enabled = bool(switch.get_active())
            self._config.announce_sender_name = enabled
            sender_position_selector.set_sensitive(enabled)
            self._config.save()

        def on_sender_position_changed(selector: Gtk.DropDown, _param: object) -> None:
            self._config.sender_name_position = "after" if selector.get_selected() == 1 else "before"
            self._config.save()

        sender_announcement_switch.connect("notify::active", on_sender_announcement_toggled)
        sender_position_selector.connect("notify::selected", on_sender_position_changed)

        typing_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
        typing_row.set_hexpand(True)

        typing_label = Gtk.Label(label=tr("Announce chat status and activity"))
        typing_label.set_xalign(0)
        typing_label.set_hexpand(True)
        typing_row.append(typing_label)

        typing_switch = Gtk.Switch()
        typing_switch.set_active(self._config.typing_announcements_enabled)
        typing_switch.update_property(
            [Gtk.AccessibleProperty.LABEL, Gtk.AccessibleProperty.HELP_TEXT],
            [
                tr("Announce chat status and activity"),
                tr("Toggle screen reader announcements for online status, typing, recording, and uploading in the current chat"),
            ],
        )
        typing_row.append(typing_switch)
        content.append(typing_row)

        typing_timeout_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
        typing_timeout_box.set_hexpand(True)

        typing_timeout_label = Gtk.Label(label=tr("Typing activity timeout (seconds)"))
        typing_timeout_label.set_xalign(0)
        typing_timeout_label.set_hexpand(True)
        typing_timeout_box.append(typing_timeout_label)

        typing_timeout_adjustment = Gtk.Adjustment(
            value=self._config.typing_activity_timeout_seconds,
            lower=1.0,
            upper=30.0,
            step_increment=0.5,
            page_increment=1.0,
            page_size=0.0,
        )
        typing_timeout_spin = Gtk.SpinButton(adjustment=typing_timeout_adjustment, climb_rate=0.5, digits=1)
        typing_timeout_spin.set_numeric(True)
        typing_timeout_spin.set_sensitive(self._config.typing_announcements_enabled)
        typing_timeout_spin.update_property(
            [Gtk.AccessibleProperty.LABEL, Gtk.AccessibleProperty.HELP_TEXT],
            [
                tr("Typing activity timeout in seconds"),
                tr("How long someone stays in the typing activity summary before LinuxGram assumes the activity has stopped if no further update arrives"),
            ],
        )
        typing_timeout_box.append(typing_timeout_spin)
        content.append(typing_timeout_box)

        separator = Gtk.Separator(orientation=Gtk.Orientation.HORIZONTAL)
        content.append(separator)

        def on_sounds_toggled(switch: Gtk.Switch, _param: object) -> None:
            enabled = bool(switch.get_active())
            self._config.sound_effects_enabled = enabled
            self._config.save()
            sound_effects.set_enabled(enabled)

        sounds_switch.connect("notify::active", on_sounds_toggled)

        def on_voice_shortcut_toggled(switch: Gtk.Switch, _param: object) -> None:
            enabled = bool(switch.get_active())
            self._config.voice_recording_shortcut_sends_immediately = enabled
            self._config.save()
            if self._main_window and hasattr(self._main_window, "_voice_recorder"):
                self._main_window._voice_recorder.set_shortcut_sends_immediately(enabled)

        voice_shortcut_switch.connect("notify::active", on_voice_shortcut_toggled)

        def on_typing_toggled(switch: Gtk.Switch, _param: object) -> None:
            enabled = bool(switch.get_active())
            self._config.typing_announcements_enabled = enabled
            typing_timeout_spin.set_sensitive(enabled)
            self._config.save()

        def on_typing_timeout_changed(spin: Gtk.SpinButton) -> None:
            self._config.typing_activity_timeout_seconds = float(spin.get_value())
            self._config.save()

        typing_switch.connect("notify::active", on_typing_toggled)
        typing_timeout_spin.connect("value-changed", on_typing_timeout_changed)

        def on_close_request(*_args: object) -> bool:
            self._preferences_window = None
            return False

        preferences.connect("close-request", on_close_request)

        scroll.set_child(content)

        # Keyboard shortcuts use explicit, labelled page buttons instead of
        # notebook tabs, which were not reliably announced by screen readers.
        shortcuts_scroll = Gtk.ScrolledWindow(vexpand=True)
        shortcuts_scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        shortcuts_content = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL,
            spacing=12,
        )
        shortcuts_content.set_margin_top(24)
        shortcuts_content.set_margin_bottom(24)
        shortcuts_content.set_margin_start(24)
        shortcuts_content.set_margin_end(24)

        shortcuts_intro = Gtk.Label(
            label=tr(
                "Choose a shortcut and press Enter or Space to change it. "
                "In the recording window, press the desired combination, then Enter to save "
                "or Escape to cancel."
            )
        )
        shortcuts_intro.set_xalign(0)
        shortcuts_intro.set_wrap(True)
        shortcuts_content.append(shortcuts_intro)

        shortcut_labels = {
            "copy_message_text": tr("Copy focused message text"),
            "show_message_text": tr("Open focused message text for reading"),
            "media_play": tr("Play video or toggle audio playback"),
            "media_toggle": tr("Play or pause focused audio message"),
            "media_seek_backward": tr("Seek audio backward by 5 seconds"),
            "media_seek_forward": tr("Seek audio forward by 5 seconds"),
            "media_speed": tr("Change audio playback speed"),
            "announce_chat_status": tr("Announce current chat status"),
            "toggle_chat_status_announcements": tr("Toggle automatic chat status announcements"),
            "show_forum_topics": tr("Return to forum topic list"),
            "cancel_voice_recording": tr("Cancel voice recording without sending"),
            "announce_message_datetime": tr("Announce focused message date and edit status"),
        }
        shortcut_buttons: dict[str, Gtk.Button] = {}

        def announce_shortcut_dialog(dialog: Gtk.Window, message: str) -> None:
            dialog.announce(tr(message), Gtk.AccessibleAnnouncementPriority.MEDIUM)

        def open_shortcut_dialog(
            shortcut_name: str,
            shortcut_label: str,
            shortcut_button: Gtk.Button,
        ) -> None:
            pending_accelerator: str | None = None

            dialog = Gtk.Window(
                title=tr(f"Change shortcut: {shortcut_label}"),
                transient_for=preferences,
                modal=True,
                default_width=440,
                default_height=220,
            )
            dialog.set_application(self)
            dialog.update_property(
                [Gtk.AccessibleProperty.LABEL],
                [tr(f"Change shortcut for {shortcut_label}")],
            )

            dialog_content = Gtk.Box(
                orientation=Gtk.Orientation.VERTICAL,
                spacing=16,
            )
            dialog_content.set_margin_top(24)
            dialog_content.set_margin_bottom(24)
            dialog_content.set_margin_start(24)
            dialog_content.set_margin_end(24)

            instruction = Gtk.Label(
                label=tr(
                    "Press the key combination you want to use. "
                    "Then press Enter to save, or Escape to cancel."
                )
            )
            instruction.set_xalign(0)
            instruction.set_wrap(True)
            dialog_content.append(instruction)

            selected_label = Gtk.Label(label=tr("No combination selected yet."))
            selected_label.set_xalign(0)
            selected_label.set_wrap(True)
            selected_label.update_property(
                [Gtk.AccessibleProperty.LABEL],
                [tr("Selected shortcut")],
            )
            dialog_content.append(selected_label)

            buttons = Gtk.Box(
                orientation=Gtk.Orientation.HORIZONTAL,
                spacing=8,
                halign=Gtk.Align.END,
            )
            save_button = Gtk.Button(label=tr("Save shortcut"))
            save_button.update_property(
                [Gtk.AccessibleProperty.LABEL],
                [tr("Save the selected keyboard shortcut")],
            )
            cancel_button = Gtk.Button(label=tr("Cancel"))
            cancel_button.update_property(
                [Gtk.AccessibleProperty.LABEL],
                [tr("Cancel changing the keyboard shortcut")],
            )
            buttons.append(save_button)
            buttons.append(cancel_button)
            dialog_content.append(buttons)
            dialog.set_child(dialog_content)

            closing = False

            def return_focus() -> bool:
                shortcut_button.grab_focus()
                return GLib.SOURCE_REMOVE

            def close_dialog() -> None:
                nonlocal closing
                if closing:
                    return
                closing = True
                dialog.close()
                GLib.idle_add(return_focus)

            def cancel_recording() -> None:
                announce_shortcut_dialog(dialog, "Shortcut change cancelled.")
                close_dialog()

            def save_recording() -> None:
                if pending_accelerator is None:
                    announce_shortcut_dialog(
                        dialog,
                        "No shortcut selected. Press a key combination first.",
                    )
                    return

                duplicate = next(
                    (
                        other_name
                        for other_name, other_value in self._config.shortcut_bindings.items()
                        if other_name != shortcut_name
                        and other_value == pending_accelerator
                        and pending_accelerator
                    ),
                    None,
                )
                if duplicate:
                    duplicate_label = shortcut_labels.get(duplicate, duplicate)
                    announce_shortcut_dialog(
                        dialog,
                        f"This combination is already assigned to {duplicate_label}. "
                        "Choose another combination.",
                    )
                    return

                self._config.shortcut_bindings[shortcut_name] = pending_accelerator
                self._config.save()
                shortcut_button.set_label(
                    f"{shortcut_label} ({format_shortcut(pending_accelerator)})"
                    if pending_accelerator
                    else f"{shortcut_label} ({tr('Disabled')})"
                )
                shortcut_button.update_property(
                    [Gtk.AccessibleProperty.LABEL],
                    [
                        tr(
                            f"{shortcut_label}. Current shortcut: "
                            f"{format_shortcut(pending_accelerator) if pending_accelerator else 'Disabled'}"
                        )
                    ],
                )
                if self._main_window:
                    self._main_window._setup_custom_shortcuts()
                announce_shortcut_dialog(dialog, f"{shortcut_label} shortcut saved.")
                close_dialog()

            def on_dialog_key_pressed(
                _controller: Gtk.EventControllerKey,
                keyval: int,
                keycode: int,
                state: int,
            ) -> bool:
                nonlocal pending_accelerator

                if keyval == Gdk.KEY_Escape:
                    cancel_recording()
                    return True

                if keyval in (Gdk.KEY_Return, Gdk.KEY_KP_Enter):
                    save_recording()
                    return True

                modifiers = state & (
                    Gdk.ModifierType.CONTROL_MASK
                    | Gdk.ModifierType.ALT_MASK
                    | Gdk.ModifierType.SHIFT_MASK
                    | Gdk.ModifierType.SUPER_MASK
                )

                if keyval in (
                    Gdk.KEY_Control_L, Gdk.KEY_Control_R,
                    Gdk.KEY_Alt_L, Gdk.KEY_Alt_R,
                    Gdk.KEY_Shift_L, Gdk.KEY_Shift_R,
                    Gdk.KEY_Super_L, Gdk.KEY_Super_R,
                ):
                    return True

                if keyval == Gdk.KEY_BackSpace and not modifiers:
                    pending_accelerator = ""
                    spoken_shortcut = "Disabled"
                elif keyval == Gdk.KEY_space and not modifiers:
                    pending_accelerator = "space"
                    spoken_shortcut = "Space"
                elif modifiers:
                    # Store the physical XKB keycode, not the translated keyval.
                    # The keyval changes with the active keyboard layout.
                    pending_accelerator = f"physical:{keycode}:{int(modifiers)}"
                    key_name = Gdk.keyval_name(keyval) or f"key {keycode}"
                    spoken_shortcut = (
                        f"{Gtk.accelerator_get_label(keyval, modifiers)} "
                        f"(physical key {key_name})"
                    )
                else:
                    announce_shortcut_dialog(
                        dialog,
                        "Use at least one modifier key, or Space.",
                    )
                    return True

                selected_label.set_text(
                    f"Selected: {spoken_shortcut}. Press Enter to save or Escape to cancel."
                )
                announce_shortcut_dialog(dialog, f"{spoken_shortcut}. Press Enter to save.")
                return True

            key_controller = Gtk.EventControllerKey()
            key_controller.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
            key_controller.connect("key-pressed", on_dialog_key_pressed)
            dialog.add_controller(key_controller)

            save_button.connect("clicked", lambda _button: save_recording())
            cancel_button.connect("clicked", lambda _button: cancel_recording())

            def on_dialog_close_request(_window: Gtk.Window) -> bool:
                if not closing:
                    GLib.idle_add(return_focus)
                return False

            dialog.connect("close-request", on_dialog_close_request)
            def focus_save_button() -> bool:
                save_button.grab_focus()
                return GLib.SOURCE_REMOVE

            dialog.present()
            GLib.idle_add(focus_save_button)

        def format_shortcut(accelerator: str) -> str:
            if not accelerator:
                return "Disabled"
            if accelerator == "space":
                return "Space"
            if accelerator.startswith("physical:"):
                try:
                    _kind, keycode_text, modifiers_text = accelerator.split(":", 2)
                    keycode = int(keycode_text)
                    modifiers = Gdk.ModifierType(int(modifiers_text))
                    physical_names = {
                        10: "1", 11: "2", 12: "3", 13: "4", 14: "5",
                        15: "6", 16: "7", 17: "8", 18: "9", 19: "0",
                        24: "Q", 25: "W", 26: "E", 27: "R", 28: "T",
                        29: "Y", 30: "U", 31: "I", 32: "O", 33: "P",
                        38: "A", 39: "S", 40: "D", 41: "F", 42: "G",
                        43: "H", 44: "J", 45: "K", 46: "L",
                        52: "Z", 53: "X", 54: "C", 55: "V", 56: "B",
                        57: "N", 58: "M", 65: "Space",
                    }
                    key_name = physical_names.get(keycode, f"Key {keycode}")
                    parts = []
                    if modifiers & Gdk.ModifierType.CONTROL_MASK:
                        parts.append("Ctrl")
                    if modifiers & Gdk.ModifierType.ALT_MASK:
                        parts.append("Alt")
                    if modifiers & Gdk.ModifierType.SHIFT_MASK:
                        parts.append("Shift")
                    if modifiers & Gdk.ModifierType.SUPER_MASK:
                        parts.append("Super")
                    parts.append(key_name)
                    return "+".join(parts)
                except (TypeError, ValueError):
                    return accelerator
            try:
                parsed = Gtk.ShortcutTrigger.parse_string(accelerator)
                if parsed is not None:
                    parsed_ok, keyval, modifiers = Gtk.accelerator_parse(accelerator)
                    if parsed_ok:
                        return Gtk.accelerator_get_label(keyval, modifiers)
            except (TypeError, ValueError, GLib.Error):
                pass
            return accelerator

        for shortcut_name, shortcut_label in shortcut_labels.items():
            current_accelerator = self._config.shortcut_bindings.get(
                shortcut_name, DEFAULT_SHORTCUTS[shortcut_name]
            )
            shortcut_button = Gtk.Button(
                label=(
                    f"{shortcut_label} ({format_shortcut(current_accelerator)})"
                    if current_accelerator
                    else f"{shortcut_label} ({tr('Disabled')})"
                )
            )
            shortcut_button.set_halign(Gtk.Align.FILL)
            shortcut_button.set_hexpand(True)
            shortcut_button.update_property(
                [Gtk.AccessibleProperty.LABEL, Gtk.AccessibleProperty.HELP_TEXT],
                [
                    tr(f"{shortcut_label}. Current shortcut: {format_shortcut(current_accelerator)}"),
                    tr("Press Enter or Space to change this shortcut."),
                ],
            )
            shortcut_button.connect(
                "clicked",
                lambda _button, name=shortcut_name, label=shortcut_label, target=shortcut_button:
                    open_shortcut_dialog(name, label, target),
            )
            shortcuts_content.append(shortcut_button)
            shortcut_buttons[shortcut_name] = shortcut_button

        reset_shortcuts = Gtk.Button(label=tr("Restore default shortcuts"))
        reset_shortcuts.set_halign(Gtk.Align.START)

        def on_reset_shortcuts(_button: Gtk.Button) -> None:
            self._config.shortcut_bindings = DEFAULT_SHORTCUTS.copy()
            self._config.save()
            for name, button in shortcut_buttons.items():
                label = shortcut_labels[name]
                accelerator = DEFAULT_SHORTCUTS[name]
                button.set_label(tr(f"{label} ({format_shortcut(accelerator)})"))
                button.update_property(
                    [Gtk.AccessibleProperty.LABEL],
                    [tr(f"{label}. Current shortcut: {format_shortcut(accelerator)}")],
                )
            if self._main_window:
                self._main_window._setup_custom_shortcuts()

        reset_shortcuts.connect("clicked", on_reset_shortcuts)
        shortcuts_content.append(reset_shortcuts)
        shortcuts_scroll.set_child(shortcuts_content)

        # Build an explicit accessible tab interface. Gtk.Notebook's tab
        # headers are exposed inconsistently by some GTK/AT-SPI combinations,
        # so use the GTK-recommended GtkStack + custom tab list pattern.
        pages = Gtk.Stack()
        pages.set_vexpand(True)
        pages.set_transition_type(Gtk.StackTransitionType.NONE)

        general_page = pages.add_titled(
            scroll,
            "general-settings",
            "General settings",
        )
        shortcuts_page = pages.add_titled(
            shortcuts_scroll,
            "keyboard-shortcuts",
            "Keyboard shortcuts",
        )

        tab_bar = _PreferencesTabList(
            orientation=Gtk.Orientation.HORIZONTAL,
            spacing=6,
        )
        tab_bar.update_property(
            [Gtk.AccessibleProperty.LABEL],
            [tr("Preferences pages")],
        )

        general_tab = _PreferencesTab(label=tr("General settings"))
        shortcuts_tab = _PreferencesTab(label=tr("Keyboard shortcuts"))
        shortcuts_tab.set_group(general_tab)

        for tab, label, page in (
            (general_tab, "General settings", general_page),
            (shortcuts_tab, "Keyboard shortcuts", shortcuts_page),
        ):
            tab.set_focusable(True)
            tab.update_property(
                [Gtk.AccessibleProperty.LABEL],
                [label],
            )
            tab_bar.append(tab)

        def update_tab_selection() -> None:
            general_selected = general_tab.get_active()
            shortcuts_selected = shortcuts_tab.get_active()

            general_tab.update_property(
                [Gtk.AccessibleState.SELECTED],
                [general_selected],
            )
            shortcuts_tab.update_property(
                [Gtk.AccessibleState.SELECTED],
                [shortcuts_selected],
            )
            # Roving tab stop: only the active page tab participates in Tab traversal.
            general_tab.set_focusable(general_selected)
            shortcuts_tab.set_focusable(shortcuts_selected)
            pages.set_visible_child_name(
                "general-settings" if general_selected else "keyboard-shortcuts"
            )

        general_tab.connect(
            "toggled",
            lambda _button: update_tab_selection(),
        )
        shortcuts_tab.connect(
            "toggled",
            lambda _button: update_tab_selection(),
        )

        def on_tab_key_pressed(
            _controller: Gtk.EventControllerKey,
            keyval: int,
            _keycode: int,
            _state: Gdk.ModifierType,
        ) -> bool:
            if keyval in (Gdk.KEY_Left, Gdk.KEY_Right, Gdk.KEY_Home, Gdk.KEY_End):
                if keyval in (Gdk.KEY_Left, Gdk.KEY_Home):
                    general_tab.set_active(True)
                    general_tab.grab_focus()
                else:
                    shortcuts_tab.set_active(True)
                    shortcuts_tab.grab_focus()
                return True
            return False

        tab_key_controller = Gtk.EventControllerKey()
        tab_key_controller.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        tab_key_controller.connect("key-pressed", on_tab_key_pressed)
        tab_bar.add_controller(tab_key_controller)

        general_tab.set_active(True)
        update_tab_selection()

        preferences_content = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL,
            spacing=8,
        )
        preferences_content.append(tab_bar)
        preferences_content.append(pages)

        preferences.set_child(preferences_content)
        self._preferences_window = preferences
        preferences.present()

    async def _start_auth(self) -> None:
        """Start the authentication process."""
        self._auth_manager = AuthManager(self._config)
        result = await self._auth_manager.start()

        if result.state == AuthState.AUTHORIZED:
            # Already logged in, show main window
            await self._show_main_window()
        elif result.state == AuthState.ERROR:
            self._show_error_dialog("Authentication Error", result.error or "Unknown error")
        else:
            # Need to log in, show login view
            self._show_login_window()

    def _show_login_window(self) -> None:
        """Show the login window."""
        if self._login_window:
            self._login_window.present()
            return

        self._login_window = Gtk.Window(
            title=tr("LinuxGram - Login"),
            default_width=400,
            default_height=350,
        )
        self._login_window.set_application(self)

        # Create login view
        login_view = LoginView(self._auth_manager)
        login_view.connect_authorized_callback(self._on_authorized)

        self._login_window.set_child(login_view)
        self._login_window.present()

        # Release the hold now that we have a window
        self._release_hold()

    def _on_authorized(self, user) -> None:
        """Called when user is successfully authorized."""
        # Hold the app while transitioning between windows
        self.hold()
        self._holding = True

        if self._login_window:
            self._login_window.close()
            self._login_window = None

        run_async(self._show_main_window())

    async def _show_main_window(self) -> None:
        """Show the main application window."""
        # Take over the client from auth manager (reuse existing connection)
        if self._auth_manager and self._auth_manager.client:
            self._client = LinuxGramClient(self._config, self._auth_manager.client)
        else:
            # Fallback: create new client (shouldn't happen normally)
            self._client = LinuxGramClient(self._config)
            await self._client.connect()

        # Get user info
        user = await self._client.get_me()
        user_name = user.first_name if user else "User"

        # Create main window
        self._main_window = MainWindow(
            application=self,
            client=self._client,
            config=self._config,
            user_name=user_name,
        )
        self._main_window.present()

        # Release the hold now that we have a window
        self._release_hold()

        # Load initial data
        await self._main_window.load_dialogs()

    def _show_error_dialog(self, title: str, message: str) -> None:
        """Show an error dialog."""
        # Release hold if we're showing an error during startup
        self._release_hold()

        dialog = Gtk.AlertDialog(
            message=tr(title),
            detail=tr(message),
        )
        dialog.show(self._main_window or self._login_window)

    def get_client(self) -> LinuxGramClient | None:
        """Get the Telegram client."""
        return self._client

    def get_config(self) -> Config:
        """Get the application configuration."""
        return self._config


# Trace application lifecycle, preferences, authentication and login workflows.
instrument_class(
    LinuxGramApplication,
    include=lambda name: not name.startswith("__"),
)
