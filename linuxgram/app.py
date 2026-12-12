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

from gi.repository import Gdk, Gio, GLib, Gtk

from linuxgram.core.auth import AuthManager, AuthState
from linuxgram.core.client import LinuxGramClient
from linuxgram.ui.login import LoginView
from linuxgram.ui.window import MainWindow
from linuxgram.utils.async_bridge import run_async
from linuxgram.utils.config import DEFAULT_SHORTCUTS, Config

logger = logging.getLogger(__name__)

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
            comments="An accessible Telegram client for Linux",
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
            title="LinuxGram - Preferences",
            default_width=640,
            default_height=650,
            transient_for=self._main_window or self._login_window,
            modal=True,
        )
        preferences.set_application(self)

        preferences.update_property(
            [Gtk.AccessibleProperty.LABEL],
            ["LinuxGram Preferences"],
        )

        scroll = Gtk.ScrolledWindow(vexpand=True)
        scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)

        content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=16)
        content.set_margin_top(24)
        content.set_margin_bottom(24)
        content.set_margin_start(24)
        content.set_margin_end(24)

        title = Gtk.Label(label="Preferences")
        title.add_css_class("title-2")
        title.set_xalign(0)
        content.append(title)

        # -- Sounds section ------------------------------------------------

        sounds_heading = Gtk.Label(label="Sounds")
        sounds_heading.add_css_class("heading")
        sounds_heading.set_xalign(0)
        content.append(sounds_heading)

        sounds_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
        sounds_row.set_hexpand(True)

        sounds_label = Gtk.Label(label="Enable sounds")
        sounds_label.set_xalign(0)
        sounds_label.set_hexpand(True)
        sounds_row.append(sounds_label)

        sounds_switch = Gtk.Switch()
        sounds_switch.set_active(self._config.sound_effects_enabled)
        sounds_switch.update_property(
            [Gtk.AccessibleProperty.LABEL, Gtk.AccessibleProperty.HELP_TEXT],
            ["Enable sounds", "Toggle UI sounds on or off"],
        )
        sounds_row.append(sounds_switch)
        content.append(sounds_row)

        voice_shortcut_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
        voice_shortcut_row.set_hexpand(True)

        voice_shortcut_label = Gtk.Label(label="Voice shortcut stops and sends immediately")
        voice_shortcut_label.set_xalign(0)
        voice_shortcut_label.set_hexpand(True)
        voice_shortcut_row.append(voice_shortcut_label)

        voice_shortcut_switch = Gtk.Switch()
        voice_shortcut_switch.set_active(self._config.voice_recording_shortcut_sends_immediately)
        voice_shortcut_switch.update_property(
            [Gtk.AccessibleProperty.LABEL, Gtk.AccessibleProperty.HELP_TEXT],
            [
                "Voice shortcut stops and sends immediately",
                "If enabled, pressing Control Shift R to stop a recording sends the voice message immediately. If disabled, stopping enters review mode and focuses the send and cancel controls.",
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
            event_label = SOUND_EVENT_LABELS.get(event, event.name)
            config_attr = _event_config_attrs[event]
            current_path = getattr(self._config, config_attr, "")

            event_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)

            label_widget = Gtk.Label(label=event_label)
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
                [f"Current sound for {event_label}"],
            )
            row.append(file_label)

            choose_btn = Gtk.Button(label="Choose...")
            choose_btn.update_property(
                [Gtk.AccessibleProperty.LABEL],
                [f"Choose sound file for {event_label}"],
            )
            row.append(choose_btn)

            preview_btn = Gtk.Button(label="Preview")
            preview_btn.update_property(
                [Gtk.AccessibleProperty.LABEL],
                [f"Preview sound for {event_label}"],
            )
            row.append(preview_btn)

            reset_btn = Gtk.Button(label="Reset")
            reset_btn.update_property(
                [Gtk.AccessibleProperty.LABEL],
                [f"Reset {event_label} to bundled Telegram default sound"],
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
                    dialog.set_title(f"Select sound for {SOUND_EVENT_LABELS.get(ev, '')}")

                    audio_filter = Gtk.FileFilter()
                    audio_filter.set_name("Audio files")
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
                    lbl.set_label("Telegram default")

                return on_reset

            choose_btn.connect("clicked", _make_choose_cb(event, config_attr, file_label))
            preview_btn.connect("clicked", _make_preview_cb(event))
            reset_btn.connect("clicked", _make_reset_cb(event, config_attr, file_label))

        accessibility_separator = Gtk.Separator(orientation=Gtk.Orientation.HORIZONTAL)
        content.append(accessibility_separator)

        accessibility_title = Gtk.Label(label="Accessibility")
        accessibility_title.add_css_class("heading")
        accessibility_title.set_xalign(0)
        content.append(accessibility_title)

        typing_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
        typing_row.set_hexpand(True)

        typing_label = Gtk.Label(label="Announce chat status and activity")
        typing_label.set_xalign(0)
        typing_label.set_hexpand(True)
        typing_row.append(typing_label)

        typing_switch = Gtk.Switch()
        typing_switch.set_active(self._config.typing_announcements_enabled)
        typing_switch.update_property(
            [Gtk.AccessibleProperty.LABEL, Gtk.AccessibleProperty.HELP_TEXT],
            [
                "Announce chat status and activity",
                "Toggle screen reader announcements for online status, typing, recording, and uploading in the current chat",
            ],
        )
        typing_row.append(typing_switch)
        content.append(typing_row)

        typing_timeout_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
        typing_timeout_box.set_hexpand(True)

        typing_timeout_label = Gtk.Label(label="Typing activity timeout (seconds)")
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
                "Typing activity timeout in seconds",
                "How long someone stays in the typing activity summary before LinuxGram assumes the activity has stopped if no further update arrives",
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

        # Keyboard shortcuts are kept on a separate tab and can be recorded
        # directly from the keyboard, without typing accelerator syntax.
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
            label="Select a shortcut field and press the desired key combination. "
            "Press Backspace to clear a shortcut. Changes are saved automatically."
        )
        shortcuts_intro.set_xalign(0)
        shortcuts_intro.set_wrap(True)
        shortcuts_content.append(shortcuts_intro)

        shortcut_labels = {
            "copy_message_text": "Copy focused message text",
            "show_message_text": "Open focused message text for reading",
            "media_play": "Play video or toggle audio playback",
            "media_toggle": "Play or pause focused audio message",
            "media_seek_backward": "Seek audio backward by 5 seconds",
            "media_seek_forward": "Seek audio forward by 5 seconds",
            "media_speed": "Change audio playback speed",
            "announce_chat_status": "Announce current chat status",
            "toggle_chat_status_announcements": "Toggle automatic chat status announcements",
        }
        shortcut_entries: dict[str, Gtk.Entry] = {}
        shortcut_status = Gtk.Label()
        shortcut_status.set_xalign(0)
        shortcut_status.set_wrap(True)

        for shortcut_name, shortcut_label in shortcut_labels.items():
            row = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
            label_widget = Gtk.Label(label=shortcut_label)
            label_widget.set_xalign(0)
            label_widget.update_property(
                [Gtk.AccessibleProperty.LABEL],
                [shortcut_label],
            )
            row.append(label_widget)

            entry = Gtk.Entry()
            entry.set_editable(False)
            entry.set_hexpand(True)
            entry.set_text(
                self._config.shortcut_bindings.get(
                    shortcut_name, DEFAULT_SHORTCUTS[shortcut_name]
                ) or "Disabled"
            )
            entry.set_placeholder_text("Focus and press a shortcut")
            entry.update_property(
                [Gtk.AccessibleProperty.LABEL, Gtk.AccessibleProperty.HELP_TEXT],
                [shortcut_label, "Press a key combination to assign it. Backspace clears it."],
            )
            row.append(entry)
            shortcuts_content.append(row)
            shortcut_entries[shortcut_name] = entry

            recorder = Gtk.EventControllerKey()
            recorder.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)

            def on_shortcut_recorded(
                _controller: Gtk.EventControllerKey,
                keyval: int,
                _keycode: int,
                state: int,
                *,
                name: str = shortcut_name,
                target: Gtk.Entry = entry,
                label_text: str = shortcut_label,
            ) -> bool:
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
                    accelerator = ""
                elif keyval == Gdk.KEY_space and not modifiers:
                    accelerator = "space"
                elif modifiers:
                    accelerator = Gdk.accelerator_name(keyval, modifiers)
                else:
                    shortcut_status.set_text(
                        "Use at least one modifier key, or Space."
                    )
                    return True

                if accelerator:
                    try:
                        if Gtk.ShortcutTrigger.parse_string(accelerator) is None:
                            raise ValueError("Invalid shortcut")
                    except (TypeError, ValueError, GLib.Error):
                        shortcut_status.set_text("This key combination is not supported.")
                        return True

                    duplicate = next(
                        (
                            other_name
                            for other_name, other_value in self._config.shortcut_bindings.items()
                            if other_name != name and other_value == accelerator
                        ),
                        None,
                    )
                    if duplicate:
                        shortcut_status.set_text(
                            f"This combination is already assigned to: "
                            f"{shortcut_labels.get(duplicate, duplicate)}."
                        )
                        return True

                self._config.shortcut_bindings[name] = accelerator
                self._config.save()
                target.set_text(accelerator or "Disabled")
                shortcut_status.set_text(
                    f"{label_text} {'disabled' if not accelerator else 'assigned'}"
                )
                if self._main_window:
                    self._main_window._setup_custom_shortcuts()
                return True

            recorder.connect("key-pressed", on_shortcut_recorded)
            entry.add_controller(recorder)

        shortcuts_content.append(shortcut_status)
        reset_shortcuts = Gtk.Button(label="Restore default shortcuts")
        reset_shortcuts.set_halign(Gtk.Align.START)

        def on_reset_shortcuts(_button: Gtk.Button) -> None:
            self._config.shortcut_bindings = DEFAULT_SHORTCUTS.copy()
            self._config.save()
            for name, entry in shortcut_entries.items():
                entry.set_text(DEFAULT_SHORTCUTS[name])
            shortcut_status.set_text("Default shortcuts restored.")
            if self._main_window:
                self._main_window._setup_custom_shortcuts()

        reset_shortcuts.connect("clicked", on_reset_shortcuts)
        shortcuts_content.append(reset_shortcuts)
        shortcuts_scroll.set_child(shortcuts_content)

        notebook = Gtk.Notebook()
        notebook.append_page(scroll, Gtk.Label(label="General"))
        notebook.append_page(shortcuts_scroll, Gtk.Label(label="Keyboard shortcuts"))
        notebook.update_property(
            [Gtk.AccessibleProperty.LABEL],
            ["Preferences tabs"],
        )
        preferences.set_child(notebook)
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
            title="LinuxGram - Login",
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
            message=title,
            detail=message,
        )
        dialog.show(self._main_window or self._login_window)

    def get_client(self) -> LinuxGramClient | None:
        """Get the Telegram client."""
        return self._client

    def get_config(self) -> Config:
        """Get the application configuration."""
        return self._config
