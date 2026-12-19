"""Main application window for LinuxGram.

This module contains the main window with the chat list sidebar
and message view area.
"""

import asyncio
import logging
import re
import time
from urllib.parse import parse_qs, unquote, urlparse
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import gi

gi.require_version("Gtk", "4.0")

from gi.repository import Gdk, Gio, GLib, GObject, Gtk
from telethon import utils as tl_utils
from telethon.tl import types as tl_types

from linuxgram.accessibility.announcer import ScreenReaderAnnouncer
from linuxgram.audio.sound_effects import SoundEvent, get_sound_effects
from linuxgram.core.client import LinuxGramClient
from linuxgram.core.media import MediaManager
from linuxgram.ui.profile_dialog import ProfileDialog
from linuxgram.ui.forward_dialog import ForwardDialog
from linuxgram.ui.search_dialog import SearchDialog
from linuxgram.ui.widgets.inline_buttons import InlineButtonWidget
from linuxgram.ui.widgets.media_download import MediaDownloadWidget
from linuxgram.ui.widgets.voice_player import VoicePlayerWidget
from linuxgram.ui.widgets.voice_recorder import VoiceRecorderWidget
from linuxgram.utils.async_bridge import create_task_with_callback, run_async
from linuxgram.utils.config import Config, get_cache_dir
from linuxgram.utils.diagnostics import instrument_class, log_event
from linuxgram.utils.formatting import (
    format_message_preview,
    get_media_duration,
    to_local_datetime,
    truncate_text,
)
from linuxgram.utils.i18n import tr
from linuxgram.utils.messages import group_consecutive_album_messages

logger = logging.getLogger(__name__)
URL_PATTERN = re.compile(r"https?://[^\s<>()]+")


class ChatRow(Gtk.ListBoxRow):
    """A row in the chat list representing a dialog."""

    def __init__(
        self, dialog: Any, muted: bool = False, client: LinuxGramClient | None = None
    ) -> None:
        """Initialize a chat row.

        Args:
            dialog: The Telethon Dialog object.
            muted: Whether the chat is muted.
            client: Optional Telegram client for getting user status.
        """
        super().__init__()
        self.dialog = dialog
        self._muted = muted
        self._client = client
        self._build_ui()
        self._update_accessibility()

    def _build_ui(self) -> None:
        """Build the row UI."""
        box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
        box.set_margin_start(12)
        box.set_margin_end(12)
        box.set_margin_top(8)
        box.set_margin_bottom(8)

        # Chat info (name and preview)
        info_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        info_box.set_hexpand(True)

        # Chat name with optional status
        name_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        self._name_label = Gtk.Label(label=self.dialog.name or tr("Unknown"))
        self._name_label.set_xalign(0)
        self._name_label.set_hexpand(True)
        self._name_label.set_ellipsize(True)
        self._name_label.add_css_class("heading")
        name_row.append(self._name_label)

        self._type_label = Gtk.Label(label=self._get_dialog_kind(self.dialog.entity))
        self._type_label.add_css_class("caption")
        self._type_label.add_css_class("dim-label")
        self._type_label.set_valign(Gtk.Align.CENTER)
        name_row.append(self._type_label)

        # User status (for private chats only)
        self._status_label = Gtk.Label()
        self._status_label.add_css_class("caption")
        self._status_label.set_visible(False)
        name_row.append(self._status_label)
        self._update_status_display()

        info_box.append(name_row)

        # Last message preview
        preview_text = self._get_preview_text()
        self._preview_label = Gtk.Label(label=preview_text)
        self._preview_label.set_xalign(0)
        self._preview_label.set_ellipsize(True)
        self._preview_label.add_css_class("dim-label")
        info_box.append(self._preview_label)

        box.append(info_box)

        # Right side: unread count and time
        right_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        right_box.set_valign(Gtk.Align.CENTER)

        # Time of last message
        self._time_label = Gtk.Label()
        self._time_label.add_css_class("dim-label")
        self._time_label.add_css_class("caption")
        self._time_label.set_visible(False)
        if self.dialog.message and self.dialog.message.date:
            self._time_label.set_label(self._format_time(self.dialog.message.date))
            self._time_label.set_visible(True)
        right_box.append(self._time_label)

        # Muted indicator
        self._muted_label = Gtk.Label(label=tr("(muted)"))
        self._muted_label.add_css_class("dim-label")
        self._muted_label.add_css_class("caption")
        self._muted_label.set_halign(Gtk.Align.END)
        self._muted_label.set_visible(self._muted)
        right_box.append(self._muted_label)

        # Unread count badge (always create, hide if 0)
        unread_mark = bool(
            getattr(getattr(self.dialog, "dialog", None), "unread_mark", False)
        )
        unread_label = (
            str(self.dialog.unread_count)
            if self.dialog.unread_count
            else "•" if unread_mark else ""
        )
        self._unread_label = Gtk.Label(label=unread_label)
        self._unread_label.add_css_class("badge")
        self._unread_label.add_css_class("accent")
        self._unread_label.set_halign(Gtk.Align.END)
        self._unread_label.set_visible(self.dialog.unread_count > 0 or unread_mark)
        right_box.append(self._unread_label)

        box.append(right_box)
        self.set_child(box)

    @staticmethod
    def _get_dialog_kind(entity: Any) -> str:
        """Return a human-readable Telegram peer type."""
        if isinstance(entity, tl_types.User):
            return tr("Bot") if getattr(entity, "bot", False) else tr("Private chat")
        if isinstance(entity, tl_types.Chat):
            return tr("Group")
        if isinstance(entity, tl_types.Channel):
            if getattr(entity, "broadcast", False):
                return tr("Channel")
            if getattr(entity, "forum", False):
                return tr("Forum group")
            if getattr(entity, "megagroup", False):
                return "Group"
        return tr("Chat")

    def _get_preview_text(self) -> str:
        """Get preview text for the last message."""
        if not self.dialog.message:
            return tr("No messages")

        msg = self.dialog.message
        if msg.text:
            return msg.text[:50].replace("\n", " ")
        elif msg.photo:
            return tr("Photo")
        elif msg.video:
            return tr("Video")
        elif msg.voice:
            return tr("Voice message")
        elif msg.audio:
            return tr("Audio")
        elif msg.document:
            return tr("Document")
        elif msg.sticker:
            return tr("Sticker")
        else:
            return tr("Message")

    def _format_time(self, dt: datetime) -> str:
        """Format a datetime for display."""
        local_dt = to_local_datetime(dt)
        now = datetime.now().astimezone() if local_dt.tzinfo else datetime.now()
        delta = now - local_dt

        if delta.days == 0:
            return local_dt.strftime("%H:%M")
        elif delta.days == 1:
            return tr("Yesterday")
        elif delta.days < 7:
            return tr(local_dt.strftime("%a"))
        else:
            return local_dt.strftime("%d/%m/%y")

    def _update_status_display(self) -> None:
        """Update the status display for private chats."""
        from telethon.tl.types import User

        # Only show status for private chats with users
        entity = getattr(self.dialog, "entity", None)
        if not isinstance(entity, User) or not self._client:
            self._status_label.set_visible(False)
            return

        # Skip bots - they don't have online status
        if getattr(entity, "bot", False):
            self._status_label.set_visible(False)
            return

        # Get status info
        status_info = self._client.get_user_status(entity)
        is_online = status_info.get("is_online", False)

        if is_online:
            self._status_label.set_label(tr("(online)"))
            self._status_label.remove_css_class("dim-label")
            self._status_label.add_css_class("success")
        else:
            # For offline users, just show a dot indicator
            self._status_label.set_label(tr(""))
            self._status_label.remove_css_class("success")
            self._status_label.add_css_class("dim-label")

        self._status_label.set_visible(is_online)

    def update_user_status(self, user: Any) -> None:
        """Update status display when user status changes.

        Args:
            user: The user whose status changed.
        """
        from telethon.tl.types import User

        entity = getattr(self.dialog, "entity", None)
        if not isinstance(entity, User):
            return

        # Check if this is the same user
        if getattr(entity, "id", None) != getattr(user, "id", None):
            return

        # Update the entity with new status
        if hasattr(user, "status"):
            entity.status = user.status

        self._update_status_display()
        self._update_accessibility()

    def _update_accessibility(self) -> None:
        """Update accessible properties."""
        from telethon.tl.types import User

        entity = getattr(self.dialog, "entity", None)
        parts = [
            self.dialog.name or tr("Unknown chat"),
            self._get_dialog_kind(entity),
        ]

        # Add status for private chats
        if isinstance(entity, User) and self._client and not getattr(entity, "bot", False):
            status_info = self._client.get_user_status(entity)
            if status_info.get("is_online"):
                parts.append(tr("online"))

        if self._muted:
            parts.append(tr("muted"))

        if self.dialog.unread_count > 0:
            parts.append(tr(f"{self.dialog.unread_count} unread messages"))
        elif getattr(getattr(self.dialog, "dialog", None), "unread_mark", False):
            parts.append(tr("marked as unread"))

        preview = self._get_preview_text()
        parts.append(tr(f"Last message: {preview}"))

        accessible_label = ", ".join(parts)
        self.update_property(
            [Gtk.AccessibleProperty.LABEL],
            [accessible_label],
        )

    def set_muted(self, muted: bool) -> None:
        """Set the muted state of this chat row."""
        self._muted = muted
        self._muted_label.set_visible(muted)
        self._update_accessibility()

    def update_dialog(self, dialog: Any) -> None:
        """Update the row with new dialog data."""
        self.dialog = dialog
        self._name_label.set_label(dialog.name or tr("Unknown"))
        self._type_label.set_label(self._get_dialog_kind(dialog.entity))
        self._preview_label.set_label(self._get_preview_text())

        if dialog.message and dialog.message.date:
            self._time_label.set_label(self._format_time(dialog.message.date))
            self._time_label.set_visible(True)
        else:
            self._time_label.set_label(tr(""))
            self._time_label.set_visible(False)

        # Update unread badge or Telegram's manual unread marker.
        unread_mark = bool(
            getattr(getattr(dialog, "dialog", None), "unread_mark", False)
        )
        if dialog.unread_count > 0:
            self._unread_label.set_label(str(dialog.unread_count))
            self._unread_label.set_visible(True)
        elif unread_mark:
            self._unread_label.set_label(tr("•"))
            self._unread_label.set_visible(True)
        else:
            self._unread_label.set_label(tr(""))
            self._unread_label.set_visible(False)

        # Update status display
        self._update_status_display()
        self._update_accessibility()


class MessageRow(Gtk.ListBoxRow):
    """A row displaying a single message."""

    __gsignals__ = {
        "hashtag-activated": (GObject.SignalFlags.RUN_LAST, None, (str,)),
    }

    def __init__(
        self,
        message: Any,
        media_manager: Any = None,
        client: Any = None,
        *,
        grouped_messages: list[Any] | None = None,
        config: Config | None = None,
    ) -> None:
        """Initialize a message row.

        Args:
            message: The Telethon Message object.
            media_manager: Optional MediaManager for downloading media.
            client: Optional LinuxGramClient for inline button interactions.
        """
        super().__init__()
        self.set_focusable(True)
        self.messages = sorted(
            list(grouped_messages or [message]),
            key=lambda item: int(getattr(item, "id", 0) or 0),
        )
        self.message = next((item for item in self.messages if getattr(item, "text", None)), self.messages[0])
        self.grouped_id = getattr(self.message, "grouped_id", None)
        self._media_manager = media_manager
        self._client = client
        self._config = config
        self._inline_buttons_widget: InlineButtonWidget | None = None
        self._entity_action_buttons: list[Gtk.Widget] = []
        self._media_widget: Gtk.Widget | None = None
        self._media_widgets: list[Gtk.Widget] = []
        self._media_navigation_controller: Gtk.EventControllerKey | None = None
        self._reply_to_msg_id = getattr(
            getattr(self.message, "reply_to", None), "reply_to_msg_id", None
        )
        self._build_ui()
        self._update_accessibility()

    def _announce(self, message: str) -> None:
        """Send a message-row announcement through the shared announcer."""
        message = tr(message)
        root = self.get_root()
        announcer = getattr(root, "_announcer", None) if root is not None else None
        announce = getattr(announcer, "announce", None)
        if callable(announce):
            announce(message)
            return

        # Keep a native GTK fallback for standalone rows and tests.
        priority_type = getattr(Gtk, "AccessibleAnnouncementPriority", None)
        if priority_type is None or not hasattr(self, "announce"):
            logger.info("Accessibility announcement: %s", message)
            return
        try:
            self.announce(message, priority_type.MEDIUM)
        except Exception:
            logger.exception("Could not announce message-row status: %s", message)

    def _build_ui(self) -> None:
        """Build the message UI."""
        self._entity_action_buttons = []
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        box.set_margin_start(12)
        box.set_margin_end(12)
        box.set_margin_top(6)
        box.set_focusable(False)  # Let focus pass through to children
        box.set_margin_bottom(6)

        # Reply context (if this is a reply)
        reply_widget = self._build_reply_context()
        if reply_widget:
            box.append(reply_widget)

        # Header: sender and time
        header = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)

        sender_name = self._get_sender_name()
        sender_label = Gtk.Label(label=sender_name)
        sender_label.set_xalign(0)
        sender_label.add_css_class("heading")
        header.append(sender_label)

        if self.message.date:
            time_str = to_local_datetime(self.message.date).strftime("%H:%M")
            time_label = Gtk.Label(label=tr(time_str))
            time_label.add_css_class("dim-label")
            time_label.add_css_class("caption")
            header.append(time_label)

        # Read status indicator for outgoing messages
        if self.message.out:
            self._status_label = Gtk.Label()
            self._status_label.add_css_class("dim-label")
            self._status_label.add_css_class("caption")
            self._update_read_status()
            header.append(self._status_label)
        else:
            self._status_label = None

        forwarded_source = self._get_forward_source()
        if forwarded_source is not None:
            forwarded_name, forwarded_url = forwarded_source
            if forwarded_url:
                source_label = tr(f"Forward source: {forwarded_name}")
                source_button = Gtk.LinkButton.new_with_label(
                    forwarded_url, source_label
                )
                source_button.set_halign(Gtk.Align.START)
                source_button.set_hexpand(False)
                source_button.add_css_class("entity-action")
                source_button.update_property(
                    [Gtk.AccessibleProperty.LABEL], [source_label]
                )

                def on_forward_source_activated(
                    _button, url=forwarded_url
                ) -> bool:
                    self._confirm_and_open_url(url)
                    return True

                source_button.connect("activate-link", on_forward_source_activated)
                header.append(source_button)
                self._entity_action_buttons.append(source_button)
            else:
                source_label = Gtk.Label(label=tr(f"Forwarded from {forwarded_name}"))
                source_label.set_xalign(0)
                source_label.add_css_class("caption")
                header.append(source_label)

        box.append(header)

        # Message content
        content = self._build_content()
        box.append(content)

        # Inline buttons (for bot messages)
        buttons_widget = self._build_inline_buttons()
        if buttons_widget:
            box.append(buttons_widget)
            # Add keyboard controller for button navigation
            self._setup_button_navigation()

        self.set_child(box)
        self._setup_media_navigation()

    def add_album_message(self, message: Any) -> None:
        """Append a live Telegram album item and rebuild its single accessible row."""
        if any(getattr(item, "id", None) == getattr(message, "id", None) for item in self.messages):
            return
        self.messages.append(message)
        self.messages.sort(key=lambda item: int(getattr(item, "id", 0) or 0))
        self.message = next((item for item in self.messages if getattr(item, "text", None)), self.messages[0])
        self.grouped_id = getattr(self.message, "grouped_id", None)
        self._reply_to_msg_id = getattr(getattr(self.message, "reply_to", None), "reply_to_msg_id", None)
        self._build_ui()
        self._update_accessibility()

    def replace_album_message(self, message: Any) -> None:
        """Replace an edited member of this album and refresh the row."""
        self.messages = [message if item.id == message.id else item for item in self.messages]
        self.messages.sort(key=lambda item: int(getattr(item, "id", 0) or 0))
        self.message = next((item for item in self.messages if getattr(item, "text", None)), self.messages[0])
        self.grouped_id = getattr(self.message, "grouped_id", None)
        self._reply_to_msg_id = getattr(getattr(self.message, "reply_to", None), "reply_to_msg_id", None)
        self._build_ui()
        self._update_accessibility()

    def remove_album_message(self, message_id: int) -> bool:
        """Remove one deleted album item; return whether the row became empty."""
        self.messages = [item for item in self.messages if getattr(item, "id", None) != message_id]
        if not self.messages:
            return True
        self.message = next((item for item in self.messages if getattr(item, "text", None)), self.messages[0])
        self.grouped_id = getattr(self.message, "grouped_id", None)
        self._build_ui()
        self._update_accessibility()
        return False

    def _build_reply_context(self) -> Gtk.Widget | None:
        """Build the reply context widget if this message is a reply."""
        # Check if message has reply_to info
        if not hasattr(self.message, "reply_to") or not self.message.reply_to:
            return None

        reply_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        reply_box.add_css_class("dim-label")

        # Reply icon
        reply_icon = Gtk.Image.new_from_icon_name("mail-reply-sender-symbolic")
        reply_icon.set_pixel_size(12)
        reply_box.append(reply_icon)

        # Replace the vague reply header with an explicit, focusable action.
        reply_info = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        reply_msg = getattr(self.message, "reply_to_msg", None)
        if reply_msg is not None:
            if reply_msg.out:
                sender = tr("yourself")
            else:
                sender_obj = getattr(reply_msg, "sender", None)
                sender = (
                    getattr(sender_obj, "title", None)
                    or " ".join(
                        part for part in (
                            getattr(sender_obj, "first_name", None),
                            getattr(sender_obj, "last_name", None),
                        ) if part
                    )
                    or getattr(sender_obj, "username", None)
                    or tr("Unknown")
                )
            preview = truncate_text(format_message_preview(reply_msg), 60)
            button_label = tr(f"Reply to {sender}: {preview}")
        else:
            button_label = tr("Go to replied-to message")

        reply_button = Gtk.Button(label=button_label)
        reply_button.set_halign(Gtk.Align.START)
        reply_button.set_hexpand(False)
        reply_button.add_css_class("flat")
        reply_button.add_css_class("caption")
        reply_button.update_property(
            [Gtk.AccessibleProperty.LABEL], [button_label]
        )

        def on_reply_clicked(_button) -> None:
            root = self.get_root()
            navigate = getattr(root, "_navigate_to_replied_message", None)
            if callable(navigate):
                run_async(navigate(self, move_focus=True))
            else:
                self._announce("Could not open the original replied-to message")

        reply_button.connect("clicked", on_reply_clicked)
        reply_info.append(reply_button)
        self._entity_action_buttons.append(reply_button)
        reply_box.append(reply_info)
        self._reply_to_msg_id = getattr(
            self.message.reply_to, "reply_to_msg_id", None
        )
        return reply_box

    def _get_forward_source(self) -> tuple[str, str | None] | None:
        """Return the source name and Telegram URL for a forwarded message."""
        forwarded = getattr(self.message, "fwd_from", None)
        if forwarded is None:
            return None

        entities = getattr(self.message, "_entities", {}) or {}
        source_peer = (
            getattr(forwarded, "saved_from_peer", None)
            or getattr(forwarded, "from_id", None)
        )
        source_message_id = (
            getattr(forwarded, "saved_from_msg_id", None)
            or getattr(forwarded, "channel_post", None)
        )
        source_entity = None
        if source_peer is not None:
            try:
                source_entity = entities.get(tl_utils.get_peer_id(source_peer))
            except (TypeError, ValueError):
                source_entity = None
        if source_entity is None:
            forward_object = getattr(self.message, "forward", None)
            source_entity = (
                getattr(forward_object, "sender", None)
                or getattr(forward_object, "chat", None)
            )

        name = (
            getattr(forwarded, "from_name", None)
            or getattr(source_entity, "title", None)
            or " ".join(
                part for part in (
                    getattr(source_entity, "first_name", None),
                    getattr(source_entity, "last_name", None),
                ) if part
            )
            or getattr(source_entity, "username", None)
        )
        if not name and source_peer is not None:
            name = (
                tr("Channel")
                if isinstance(source_peer, tl_types.PeerChannel)
                else tr("Telegram user")
            )
        if not name:
            return None

        username = getattr(source_entity, "username", None)
        url = None
        if username:
            suffix = f"/{int(source_message_id)}" if source_message_id else ""
            url = f"https://t.me/{username}{suffix}"
        elif isinstance(source_peer, tl_types.PeerChannel) and source_message_id:
            url = (
                f"https://t.me/c/{int(source_peer.channel_id)}/"
                f"{int(source_message_id)}"
            )
        return name, url

    def _get_sender_name(self) -> str:
        """Get the sender's display name."""
        if self.message.out:
            return tr("You")
        if self.message.sender:
            if hasattr(self.message.sender, "first_name"):
                name = self.message.sender.first_name or ""
                if self.message.sender.last_name:
                    name += " " + self.message.sender.last_name
                return name or tr("Unknown")
            elif hasattr(self.message.sender, "title"):
                return self.message.sender.title or tr("Unknown")
        return tr("Unknown")

    def _is_real_photo_message(self) -> bool:
        """Return whether this message contains an actual attached photo."""
        return isinstance(getattr(self.message, "media", None), tl_types.MessageMediaPhoto)

    def _is_real_document_message(self) -> bool:
        """Return whether this message contains an actual attached document."""
        return isinstance(getattr(self.message, "media", None), tl_types.MessageMediaDocument)

    @staticmethod
    def _utf16_offset_to_index(text: str, offset: int) -> int:
        """Convert Telegram's UTF-16 entity offset to a Python string index."""
        units = 0
        for index, character in enumerate(text):
            if units >= offset:
                return index
            units += 2 if ord(character) > 0xFFFF else 1
        return len(text)

    def _copy_message_text(self, value: str, description: str) -> None:
        """Copy an entity's exact text to the system clipboard."""
        display = Gdk.Display.get_default()
        if display is None:
            self._announce("Не удалось получить системный буфер обмена.")
            return
        display.get_clipboard().set(value)
        self._announce(f"{description} скопировано в буфер обмена: {value}")

    def _confirm_and_open_url(self, url: str) -> None:
        """Ask for confirmation before opening a URL from a message."""
        root = self.get_root()
        open_telegram_link = getattr(root, "_open_telegram_link", None)
        if callable(open_telegram_link) and open_telegram_link(url):
            return

        parent = root if isinstance(root, Gtk.Window) else None
        logger.info(
            "URL action entered: message_id=%s url=%r parent=%r",
            getattr(self.message, "id", None),
            url,
            parent,
        )
        self._announce("Требуется подтверждение открытия ссылки.")

        def open_url() -> None:
            try:
                logger.info("User confirmed URL opening: %s", url)
                launched = Gio.AppInfo.launch_default_for_uri(url, None)
                if launched is False:
                    raise RuntimeError("Система не смогла запустить приложение для ссылки")
                self._announce(f"Открыта ссылка: {url}")
            except Exception as error:
                logger.exception("Failed to open URI %s: %s", url, error)
                self._announce(f"Не удалось открыть ссылку: {error}")

        try:
            # Gtk.AlertDialog is available from GTK 4.10. Keep it as the
            # preferred API, but retain a Gtk.MessageDialog fallback for
            # environments whose GTK typelib does not expose AlertDialog.
            alert_dialog_type = getattr(Gtk, "AlertDialog", None)
            if alert_dialog_type is not None:
                dialog = alert_dialog_type()
                dialog.set_message("Открыть ссылку?")
                dialog.set_detail(
                    f"Ссылка из сообщения:\n{url}\n\n"
                    "Открывайте её только если доверяете источнику."
                )
                dialog.set_buttons(["Отмена", "Открыть"])
                dialog.set_default_button(0)
                dialog.set_cancel_button(0)

                def on_alert_response(current_dialog: Any, result: Any) -> None:
                    try:
                        response = current_dialog.choose_finish(result)
                    except GLib.Error as error:
                        logger.info("URL confirmation was cancelled: %s", error)
                        self._announce("Открытие ссылки отменено.")
                        return
                    if response == 1:
                        open_url()
                    else:
                        self._announce("Открытие ссылки отменено.")

                dialog.choose(parent, None, on_alert_response)
                logger.info("URL confirmation dialog presented using Gtk.AlertDialog")
                return

            raise RuntimeError("Gtk.AlertDialog is unavailable")
        except Exception:
            logger.warning(
                "Could not present Gtk.AlertDialog; falling back to Gtk.MessageDialog",
                exc_info=True,
            )

        try:
            dialog = Gtk.MessageDialog.new(
                parent,
                Gtk.DialogFlags.MODAL,
                Gtk.MessageType.QUESTION,
                Gtk.ButtonsType.NONE,
                "Открыть ссылку?",
            )
            dialog.set_secondary_text(
                f"Ссылка из сообщения:\n{url}\n\n"
                "Открывайте её только если доверяете источнику."
            )
            dialog.add_button("Отмена", Gtk.ResponseType.CANCEL)
            dialog.add_button("Открыть", Gtk.ResponseType.ACCEPT)
            dialog.set_default_response(Gtk.ResponseType.CANCEL)

            def on_message_dialog_response(
                current_dialog: Gtk.MessageDialog, response_id: int
            ) -> None:
                current_dialog.destroy()
                if response_id == Gtk.ResponseType.ACCEPT:
                    open_url()
                else:
                    self._announce("Открытие ссылки отменено.")

            dialog.connect("response", on_message_dialog_response)
            dialog.present()
            logger.info("URL confirmation dialog presented using Gtk.MessageDialog")
        except Exception as error:
            logger.exception("Could not present URL confirmation dialog: %s", error)
            self._announce(f"Не удалось показать подтверждение ссылки: {error}")

    def _activate_message_entity(
        self, action: str, value: str, description: str = "Фрагмент"
    ) -> None:
        """Perform an action associated with an interactive message entity."""
        if action == "url":
            self._confirm_and_open_url(value)
        elif action == "hashtag":
            self.emit("hashtag-activated", value)
        elif action == "command":
            if self._client is None:
                logger.error("Cannot send message command: Telegram client is missing")
                self._announce("Нет подключения к Telegram.")
                return

            # Telethon's peer_id is a PeerUser/PeerChat TL object. Its
            # send_message API is designed to receive the resolved chat ID
            # (or input entity), so use Message.chat_id rather than peer_id.
            chat_id = getattr(self.message, "chat_id", None)
            if chat_id is None:
                logger.error(
                    "Cannot send command %s: message %s has no chat_id (peer_id=%r)",
                    value,
                    getattr(self.message, "id", None),
                    getattr(self.message, "peer_id", None),
                )
                self._announce("Не удалось определить чат для команды.")
                return

            logger.info(
                "Command action entered: command=%r chat_id=%r message_id=%r "
                "client_type=%s",
                value,
                chat_id,
                getattr(self.message, "id", None),
                type(self._client).__name__,
            )
            self._announce(f"Отправляю команду {value}")

            try:
                task = create_task_with_callback(
                    self._client.send_message(chat_id, value),
                    lambda _result: self._on_command_send_success(value, chat_id),
                    lambda error: self._on_command_send_error(value, chat_id, error),
                )
                logger.info(
                    "Command send task scheduled: command=%r chat_id=%r task=%r",
                    value,
                    chat_id,
                    task,
                )
            except Exception as error:
                logger.exception(
                    "Could not schedule command send: command=%r chat_id=%r",
                    value,
                    chat_id,
                )
                self._announce(f"Не удалось запустить отправку команды {value}: {error}")
        else:
            self._copy_message_text(value, description)

    def _on_command_send_success(self, command: str, chat_id: int) -> None:
        """Announce a command only after Telegram confirms successful sending."""
        logger.info("Command sent successfully: command=%r chat_id=%r", command, chat_id)
        self._announce(f"Команда {command} отправлена.")

    def _on_command_send_error(
        self, command: str, chat_id: int, error: Exception
    ) -> None:
        """Log and announce a failed command send."""
        logger.error(
            "Failed to send command %r to chat %r: %s",
            command,
            chat_id,
            error,
            exc_info=(type(error), error, error.__traceback__),
        )
        self._announce(f"Не удалось отправить команду {command}: {error}")

    def _get_raw_message_text(self) -> str:
        """Return Telegram's unformatted text, whose offsets match message entities."""
        raw_text = getattr(self.message, "raw_text", None)
        if raw_text is None:
            raw_text = getattr(self.message, "message", None)
        if raw_text is None:
            raw_text = getattr(self.message, "text", None)
        return raw_text or ""

    def _build_text_label(self, text: str) -> Gtk.Widget:
        """Build message text and keyboard-focusable actions from raw Telegram text."""
        # Telethon's Message.text may reinsert Markdown/HTML syntax from entities.
        # Telegram entity offsets are measured against the original raw text, not
        # that formatted representation. Always use raw_text for both display and
        # entity slicing so offsets and characters share the same coordinate space.
        text = self._get_raw_message_text()
        container = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        label = Gtk.Label(label=text)
        label.set_xalign(0)
        label.set_yalign(0)
        label.set_wrap(True)
        # Message text itself is read-only content, not a Tab stop.
        # Only the explicit action controls below belong in keyboard traversal.
        label.set_selectable(False)
        label.set_focusable(False)
        label.set_hexpand(True)
        container.append(label)

        message_entities = getattr(self.message, "entities", None) or []
        code_ranges = []
        for entity in message_entities:
            if type(entity).__name__ not in {
                "MessageEntityCode",
                "MessageEntityPre",
            }:
                continue
            code_start = self._utf16_offset_to_index(text, int(entity.offset))
            code_end = self._utf16_offset_to_index(
                text, int(entity.offset) + int(entity.length)
            )
            if code_end > code_start:
                code_ranges.append((code_start, code_end))

        def is_inside_code(start: int, end: int) -> bool:
            return any(
                start >= code_start and end <= code_end
                for code_start, code_end in code_ranges
            )

        entities = []
        actionable = {
            "MessageEntityUrl": ("url", "Ссылка"),
            "MessageEntityTextUrl": ("url", "Скрытая ссылка"),
            "MessageEntityBotCommand": ("command", "Команда"),
            "MessageEntityMention": ("copy", "Имя пользователя"),
            "MessageEntityHashtag": ("hashtag", "Хештег"),
            "MessageEntityCashtag": ("copy", "Тикер"),
            "MessageEntityPhone": ("copy", "Телефон"),
            "MessageEntityCode": ("copy", "Код"),
            "MessageEntityPre": ("copy", "Блок кода"),
            "MessageEntityBankCard": ("copy", "Номер карты"),
            "MessageEntityEmail": ("copy", "Адрес электронной почты"),
            "MessageEntitySpoiler": ("reveal", "Спойлер"),
            "MessageEntityCustomEmoji": ("copy", "Эмодзи"),
            "MessageEntityMentionName": ("copy", "ID пользователя"),
            "MessageEntityInputMentionName": ("copy", "ID пользователя"),
        }

        for entity in message_entities:
            kind = type(entity).__name__
            if kind not in actionable:
                continue
            start = self._utf16_offset_to_index(text, int(entity.offset))
            end = self._utf16_offset_to_index(
                text, int(entity.offset) + int(entity.length)
            )
            if end <= start:
                continue

            # Code/pre content is always copy-only. Ignore any overlapping
            # command or link entity rather than treating code as an action.
            if kind not in {"MessageEntityCode", "MessageEntityPre"} and is_inside_code(
                start, end
            ):
                continue

            action, description = actionable[kind]
            value = text[start:end]
            if kind == "MessageEntityTextUrl":
                value = getattr(entity, "url", None) or value
            elif kind in {"MessageEntityMentionName", "MessageEntityInputMentionName"}:
                user_id = getattr(entity, "user_id", None)
                if user_id is None:
                    continue
                value = str(user_id)
            entities.append((start, end, action, description, value))

        # Detect commands that Telegram did not mark as MessageEntityBotCommand.
        # Markdown code/pre ranges take precedence: commands inside them are
        # examples to copy, never commands to send to the chat.
        # Use an ASCII boundary instead of Unicode-aware \w so a command
        # immediately following Cyrillic text is still detected.
        command_pattern = re.compile(
            r"(?<![A-Za-z0-9_/])/[A-Za-z_][A-Za-z0-9_]{0,31}(?:@[A-Za-z0-9_]{1,32})?"
        )
        known_command_ranges = {
            (item[0], item[1]) for item in entities if item[2] == "command"
        }
        for match in command_pattern.finditer(text):
            match_range = (match.start(), match.end())
            if match_range in known_command_ranges or is_inside_code(*match_range):
                continue
            entities.append(
                (match.start(), match.end(), "command", "Команда", match.group(0))
            )

        # Discover plain URLs, but do not turn URLs inside code blocks into links.
        known_url_ranges = {
            (item[0], item[1]) for item in entities if item[2] == "url"
        }
        for match in URL_PATTERN.finditer(text):
            match_range = (match.start(), match.end())
            if match_range in known_url_ranges or is_inside_code(*match_range):
                continue
            entities.append(
                (match.start(), match.end(), "url", "Ссылка", match.group(0))
            )

        entities.sort(key=lambda item: (item[0], -(item[1] - item[0])))
        cursor = 0
        accepted = []
        for item in entities:
            start, end = item[0], item[1]
            if start < cursor:
                continue
            accepted.append(item)
            cursor = end

        if accepted:
            actions_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
            actions_label = Gtk.Label(label=tr("Действия в сообщении"))
            actions_label.set_xalign(0)
            actions_label.add_css_class("heading")
            actions_box.append(actions_label)

            for start, end, action, description, value in accepted:
                visible_text = text[start:end]
                if action == "command":
                    accessible_text = f"Команда {visible_text}"
                elif action == "url":
                    # Use the visible caption as the accessible name; the
                    # target URL is not repeated in the spoken message.
                    accessible_text = visible_text
                elif action == "reveal":
                    accessible_text = f"Показать {visible_text}"
                elif action == "hashtag":
                    accessible_text = f"Открыть сообщения с хештегом {visible_text}"
                else:
                    accessible_text = f"Копировать {visible_text}"

                # Keep the Link role for assistive technology, but never give
                # Gtk.LinkButton the real destination: its native activation can
                # otherwise launch an external URI before our confirmation flow.
                # The actual URL is handled only by LinuxGram's callbacks below.
                if action == "url":
                    action_widget = Gtk.LinkButton.new_with_label(
                        "about:blank", visible_text
                    )
                else:
                    action_widget = Gtk.Button(label=tr(accessible_text))
                action_widget.set_halign(Gtk.Align.START)
                action_widget.set_hexpand(False)
                action_widget.add_css_class("entity-action")
                action_widget.update_property(
                    [Gtk.AccessibleProperty.LABEL], [accessible_text]
                )

                def on_entity_action_clicked(
                    button,
                    selected_action=action,
                    selected_value=value,
                    selected_text=visible_text,
                    selected_description=description,
                ):
                    if selected_action == "reveal":
                        button.set_label(tr(f"Спойлер раскрыт: {selected_text}"))
                        button.set_sensitive(False)
                        self._announce(f"Спойлер раскрыт: {selected_text}")
                        return
                    logger.info(
                        "Message entity action activated: message_id=%r action=%r "
                        "value=%r",
                        getattr(self.message, "id", None),
                        selected_action,
                        selected_value,
                    )
                    try:
                        self._activate_message_entity(
                            selected_action, selected_value, selected_description
                        )
                    except Exception:
                        logger.exception(
                            "Unhandled message entity action error: "
                            "message_id=%r action=%r value=%r",
                            getattr(self.message, "id", None),
                            selected_action,
                            selected_value,
                        )
                        self._announce(
                            f"Не удалось выполнить действие: {selected_description}"
                        )

                if action == "url":
                    # Gtk.LinkButton may emit both "clicked" and "activate-link"
                    # during one activation. Handle either signal, but show only
                    # one confirmation dialog for that key/click event.
                    activation_guard = {"pending": False}

                    def activate_link_once(
                        link,
                        selected_value=value,
                        selected_description=description,
                        selected_text=visible_text,
                    ) -> None:
                        if activation_guard["pending"]:
                            return
                        activation_guard["pending"] = True
                        on_entity_action_clicked(
                            link,
                            selected_action="url",
                            selected_value=selected_value,
                            selected_text=selected_text,
                            selected_description=selected_description,
                        )

                        def reset_activation_guard() -> bool:
                            activation_guard["pending"] = False
                            return GLib.SOURCE_REMOVE

                        GLib.idle_add(reset_activation_guard)

                    def on_link_activated(_link) -> bool:
                        activate_link_once(_link)
                        # Stop Gtk.LinkButton's native URI launcher. The widget
                        # URI is deliberately harmless ("about:blank") as well.
                        return True

                    action_widget.connect("clicked", activate_link_once)
                    action_widget.connect("activate-link", on_link_activated)
                else:
                    action_widget.connect("clicked", on_entity_action_clicked)
                actions_box.append(action_widget)
                self._entity_action_buttons.append(action_widget)
            container.append(actions_box)

        return container

    def _is_audio_file_message(self) -> bool:
        """Detect Telegram audio documents, including files sent as generic documents."""
        if not self._is_real_document_message():
            return False
        if self.message.voice:
            return False
        if self.message.audio:
            return True

        document = self.message.document
        mime_type = (getattr(document, "mime_type", "") or "").lower()
        if mime_type.startswith("audio/"):
            return True

        audio_extensions = {
            ".mp3", ".m4a", ".ogg", ".oga", ".opus", ".flac",
            ".wav", ".aac", ".wma", ".aiff", ".ape",
        }
        for attribute in getattr(document, "attributes", []) or []:
            filename = getattr(attribute, "file_name", None)
            if filename and Path(filename).suffix.lower() in audio_extensions:
                return True
        return False

    def _build_media_content_for_message(self, message: Any) -> Gtk.Widget | None:
        """Build one downloadable album item, retaining its own Telegram message."""
        media = getattr(message, "media", None)
        if isinstance(media, tl_types.MessageMediaPhoto):
            return MediaDownloadWidget(message, self._media_manager, "photo")
        if isinstance(media, tl_types.MessageMediaDocument):
            if getattr(message, "video", None):
                return MediaDownloadWidget(message, self._media_manager, "video", on_announce=self._announce)
            if getattr(message, "audio", None) or getattr(message, "voice", None):
                return MediaDownloadWidget(message, self._media_manager, "audio")
            return MediaDownloadWidget(message, self._media_manager, "document")
        return None

    def _build_media_content(self) -> Gtk.Widget | None:
        """Build the media portion of a message, if any."""
        if self.message.voice and self._is_real_document_message():
            return self._build_voice_widget(is_voice=True)

        if self._is_real_photo_message():
            return MediaDownloadWidget(self.message, self._media_manager, "photo")

        if self.message.video and self._is_real_document_message():
            return MediaDownloadWidget(
                self.message,
                self._media_manager,
                "video",
                on_announce=self._announce,
            )

        if self._is_audio_file_message():
            return self._build_voice_widget(is_voice=False)

        if self.message.document and self._is_real_document_message():
            return MediaDownloadWidget(self.message, self._media_manager, "document")

        return None

    def _build_content(self) -> Gtk.Widget:
        """Build message content, keeping a Telegram album in one history row."""
        self._media_widgets = []
        message_text = self._get_raw_message_text()

        if len(self.messages) > 1:
            album_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
            for album_message in self.messages:
                media_widget = self._build_media_content_for_message(album_message)
                if media_widget is not None:
                    self._media_widgets.append(media_widget)
                    album_box.append(media_widget)
            self._media_widget = self._media_widgets[0] if self._media_widgets else None
            if message_text:
                album_box.append(self._build_text_label(message_text))
            return album_box

        media_widget = self._build_media_content()
        self._media_widget = media_widget
        if media_widget:
            self._media_widgets = [media_widget]

        if media_widget:
            if message_text:
                box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
                box.append(media_widget)
                box.append(self._build_text_label(message_text))
                return box
            return media_widget

        # Text-only message
        if message_text:
            return self._build_text_label(message_text)

        # Sticker
        if self.message.sticker:
            emoji = ""
            if self.message.sticker.attributes:
                for attr in self.message.sticker.attributes:
                    if hasattr(attr, "alt"):
                        emoji = attr.alt
                        break
            label = Gtk.Label(label=tr(f"[Sticker {emoji}]"))
            label.set_xalign(0)
            return label

        # Fallback
        label = Gtk.Label(label=tr("[Message]"))
        label.set_xalign(0)
        label.add_css_class("dim-label")
        return label

    def _get_media_action_buttons(self) -> list[Gtk.Button]:
        """Return enabled download buttons in visual album order."""
        buttons: list[Gtk.Button] = []
        def collect(widget: Gtk.Widget) -> None:
            child = widget.get_first_child()
            while child is not None:
                if isinstance(child, Gtk.Button) and child.get_focusable() and child.get_visible() and child.get_sensitive():
                    buttons.append(child)
                collect(child)
                child = child.get_next_sibling()
        for media_widget in self._media_widgets:
            collect(media_widget)
        return buttons

    def _setup_media_navigation(self) -> None:
        if len(self._media_widgets) < 2 or self._media_navigation_controller is not None:
            return
        controller = Gtk.EventControllerKey()
        controller.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        controller.connect("key-pressed", self._on_media_key_pressed)
        self.add_controller(controller)
        self._media_navigation_controller = controller

    def _on_media_key_pressed(self, controller: Gtk.EventControllerKey, keyval: int, keycode: int, state: int) -> bool:
        from gi.repository import Gdk
        if keyval not in (Gdk.KEY_Right, Gdk.KEY_Left):
            return False
        buttons = self._get_media_action_buttons()
        root = self.get_root()
        focus = root.get_focus() if root else None
        current = next((i for i, button in enumerate(buttons) if self._is_widget_inside(focus, button)), None)
        if current is None:
            if keyval == Gdk.KEY_Right and focus is self and buttons:
                buttons[0].grab_focus()
                return True
            return False
        target = current + (1 if keyval == Gdk.KEY_Right else -1)
        if 0 <= target < len(buttons):
            buttons[target].grab_focus()
            return True
        return False

    def get_tab_focusable_widgets(self) -> list[Gtk.Widget]:
        """Return this message's focusable controls in GTK child order."""
        widgets: list[Gtk.Widget] = [self]

        def visit(parent: Gtk.Widget) -> None:
            child = parent.get_first_child()
            while child is not None:
                if child.get_visible() and child.get_sensitive():
                    if child.get_focusable():
                        widgets.append(child)
                    visit(child)
                child = child.get_next_sibling()

        visit(self)
        return widgets

    @staticmethod
    def _is_widget_inside(widget: Gtk.Widget | None, ancestor: Gtk.Widget) -> bool:
        current = widget
        while current is not None:
            if current is ancestor:
                return True
            current = current.get_parent()
        return False

    def focus_first_media_action(self) -> bool:
        """Focus the first actionable control belonging to this message's media."""
        buttons = self._get_media_action_buttons()
        if not buttons:
            return False
        button = buttons[0]

        focused = button.grab_focus()
        root = self.get_root()
        actual_focus = root.get_focus() if root is not None else None
        current = actual_focus
        while current is not None and current is not button:
            current = current.get_parent()
        if current is not button:
            logger.warning(
                "Could not focus media action for message %s: grabbed=%s "
                "button=%r mapped=%s root_focus=%r",
                getattr(self.message, "id", None),
                focused,
                button,
                button.get_mapped(),
                actual_focus,
            )
            return False
        return True

    def _build_voice_widget(self, *, is_voice: bool) -> Gtk.Widget:
        """Build the in-app player for voice messages and audio files."""
        return VoicePlayerWidget(
            self.message,
            self._media_manager,
            is_voice=is_voice,
            on_announce=self._announce,
        )

    def toggle_media_playback(self) -> bool:
        """Play/pause this message's audio or download/open its video."""
        if isinstance(self._media_widget, VoicePlayerWidget):
            return self._media_widget.toggle_playback()
        if isinstance(self._media_widget, MediaDownloadWidget):
            return self._media_widget.start_or_open_external()
        return False

    def seek_media_by(self, seconds: float) -> bool:
        if isinstance(self._media_widget, VoicePlayerWidget):
            return self._media_widget.seek_by(seconds)
        return False

    def cycle_media_speed(self) -> bool:
        if isinstance(self._media_widget, VoicePlayerWidget):
            return self._media_widget.cycle_speed()
        return False

    def _build_inline_buttons(self) -> Gtk.Widget | None:
        """Build inline buttons widget if message has buttons.

        Returns:
            InlineButtonWidget if message has buttons, None otherwise.
        """
        # Check if message has inline buttons
        # message.buttons returns the inline keyboard buttons if present
        if not hasattr(self.message, "buttons") or not self.message.buttons:
            return None

        # Create the inline buttons widget
        self._inline_buttons_widget = InlineButtonWidget(
            message=self.message,
            client=self._client,
            on_callback_result=self._on_button_callback_result,
        )
        return self._inline_buttons_widget

    def _on_button_callback_result(self, message: str) -> None:
        """Handle callback result from inline button.

        Args:
            message: The callback result message to display.
        """
        # The InlineButtonWidget handles announcements internally
        # This callback can be used for additional UI updates if needed
        pass

    def _setup_button_navigation(self) -> None:
        """Set up keyboard navigation for inline buttons."""
        if not self._inline_buttons_widget:
            return

        key_controller = Gtk.EventControllerKey()
        key_controller.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        key_controller.connect("key-pressed", self._on_button_key_pressed)
        self.add_controller(key_controller)

    def focus_first_inline_button(self) -> bool:
        """Move focus to the first bot button in this message."""
        if not self._inline_buttons_widget:
            return False
        return self._inline_buttons_widget.focus_first_button()

    def _on_button_key_pressed(
        self,
        controller: Gtk.EventControllerKey,
        keyval: int,
        keycode: int,
        state: int,
    ) -> bool:
        """Navigate the inline keyboard with arrows and leave it with Escape."""
        from gi.repository import Gdk

        widget = self._inline_buttons_widget
        if not widget or not widget._buttons:
            return False

        root = self.get_root()
        focus_widget = root.get_focus() if root else None
        buttons = widget._buttons
        current = widget.button_index_for_focus(focus_widget)
        if current is None:
            return False

        if keyval == Gdk.KEY_Escape:
            self.grab_focus()
            return True

        if keyval in (Gdk.KEY_Right, Gdk.KEY_Left):
            step = 1 if keyval == Gdk.KEY_Right else -1
            target = current + step
            if 0 <= target < len(buttons):
                widget.focus_button_at(target)
            return True

        if keyval in (Gdk.KEY_Down, Gdk.KEY_Up):
            positions = widget._button_positions
            row, column = positions[current]
            target_row = row + (1 if keyval == Gdk.KEY_Down else -1)
            candidates = [
                (abs(candidate_column - column), index)
                for index, (candidate_row, candidate_column) in enumerate(positions)
                if candidate_row == target_row
            ]
            if candidates:
                _, target = min(candidates)
                widget.focus_button_at(target)
            return True

        return False

    def _update_accessibility(self) -> None:
        """Update accessible properties."""
        sender = self._get_sender_name()
        time_str = to_local_datetime(self.message.date).strftime("%H:%M") if self.message.date else ""

        # Use the actual sender when the replied-to message is available.
        # Never invent a "someone" placeholder when Telegram has not loaded it.
        reply_prefix = ""
        if getattr(self.message, "reply_to", None):
            reply_msg = getattr(self.message, "reply_to_msg", None)
            if reply_msg is not None:
                if reply_msg.out:
                    reply_sender = tr("yourself")
                else:
                    sender_obj = getattr(reply_msg, "sender", None)
                    reply_sender = (
                        getattr(sender_obj, "title", None)
                        or " ".join(
                            part for part in (
                                getattr(sender_obj, "first_name", None),
                                getattr(sender_obj, "last_name", None),
                            ) if part
                        )
                        or getattr(sender_obj, "username", None)
                        or tr("Unknown")
                    )
                reply_prefix = tr(f"Reply to {reply_sender}: ")
            else:
                reply_prefix = tr("Reply to a message: ")

        media_description = None
        if self.message.voice and self._is_real_document_message():
            media_description = tr("Voice message")
        elif self._is_real_photo_message():
            media_description = tr("Photo")
        elif self.message.video and self._is_real_document_message():
            media_description = tr("Video")
        elif self._is_audio_file_message():
            media_description = tr("Audio")
        elif self.message.document and self._is_real_document_message():
            media_description = tr("Document")

        if media_description in ("Voice message", "Audio"):
            duration = get_media_duration(self.message)
            if duration > 0:
                media_description = tr(f"{media_description}, {duration // 60}:{duration % 60:02d}")
        elif self.message.sticker:
            media_description = tr("Sticker")

        if media_description and self.message.text:
            content = tr(
                f"{media_description} with caption: {self._get_raw_message_text()}"
            )
        elif self.message.text:
            content = self._get_raw_message_text()
        elif media_description:
            content = media_description
        else:
            content = tr("Message")

        # Add read status for outgoing messages
        status_suffix = ""
        if self.message.out:
            is_read = getattr(self, "_is_read", False)
            status_suffix = tr(", seen") if is_read else tr(", sent")

        # Add inline buttons info
        buttons_suffix = ""
        if hasattr(self.message, "buttons") and self.message.buttons:
            button_count = sum(len(row) for row in self.message.buttons if row)
            if button_count == 1:
                buttons_suffix = tr(", has 1 button")
            elif button_count > 1:
                buttons_suffix = tr(f", has {button_count} buttons")

        selection_prefix = (
            tr("Selected for forwarding. ")
            if getattr(self, "_selected_for_forwarding", False)
            else ""
        )
        if len(self.messages) > 1:
            caption = self._get_raw_message_text()
            content = tr(f"{len(self.messages)} attachments")
            if caption:
                content = f"{content}. {caption}"

        include_sender = getattr(self._config, "announce_sender_name", True)
        sender_after = getattr(self._config, "sender_name_position", "before") == "after"
        forwarded_source = self._get_forward_source()
        forwarded_suffix = ""
        if getattr(self.message, "fwd_from", None) is not None:
            forwarded_suffix = (
                f"{tr('Forwarded from')} {forwarded_source[0]}"
                if forwarded_source is not None
                else tr("Forwarded message")
            )

        message_part = f"{reply_prefix}{content}{status_suffix}{buttons_suffix}"
        if forwarded_suffix:
            message_part = f"{forwarded_suffix}. {message_part}"
        if include_sender and sender_after:
            accessible_label = f"{selection_prefix}{message_part}, {sender}"
        elif include_sender:
            accessible_label = f"{selection_prefix}{sender}, {message_part}"
        else:
            accessible_label = f"{selection_prefix}{message_part}"
        if time_str:
            accessible_label = f"{accessible_label}, {time_str}"
        self.update_property(
            [Gtk.AccessibleProperty.LABEL],
            [accessible_label],
        )

    def _update_read_status(self) -> None:
        """Update the read status indicator."""
        if not self._status_label or not self.message.out:
            return

        # Check if message has been read
        # For private chats, we track this via the _is_read attribute we set
        is_read = getattr(self, "_is_read", False)

        if is_read:
            self._status_label.set_label(tr("✓✓"))  # Double checkmark for read
            self._status_label.set_tooltip_text(tr("Seen"))
        else:
            self._status_label.set_label(tr("✓"))  # Single checkmark for sent
            self._status_label.set_tooltip_text(tr("Sent"))

    def mark_as_read(self) -> None:
        """Mark this message as read by the recipient."""
        if self.message.out:
            self._is_read = True
            self._update_read_status()
            self._update_accessibility()

    @property
    def is_read(self) -> bool:
        """Check if message has been read."""
        return getattr(self, "_is_read", False)


class MainWindow(Gtk.ApplicationWindow):
    """Main application window with chat list and message view."""

    def __init__(
        self,
        application: Gtk.Application,
        client: LinuxGramClient,
        config: Config,
        user_name: str,
    ) -> None:
        """Initialize the main window.

        Args:
            application: The GTK application.
            client: The Telegram client.
            config: Application configuration.
            user_name: Current user's name for display.
        """
        super().__init__(
            application=application,
            title=tr(f"LinuxGram - {user_name}"),
            default_width=900,
            default_height=600,
        )

        self._client = client
        self._config = config
        self._user_name = user_name
        self._current_dialog = None
        self._current_topic = None
        self._active_hashtag_filter: str | None = None
        self._hashtag_search_generation = 0
        self._dialogs: list[Any] = []
        self._all_dialogs: list[Any] = []
        # Archive membership survives partial dialog objects produced by live updates.
        self._archived_dialog_ids: set[int] = set()
        self._folder_filters: list[Any] = []
        self._selected_folder_id: int = 0
        self._folder_rows: dict[int, Gtk.ListBoxRow] = {}
        self._dialog_rows: dict[int, ChatRow] = {}
        self._dialog_render_generation = 0
        self._message_rows: dict[int, MessageRow] = {}  # Track message rows by ID
        self._selected_message_ids: set[int] = set()
        self._mark_read_advance_chat = False
        self._muted_chats: set[int] = set()  # Track muted chat IDs locally
        self._reply_to_message: Any = None  # Message being replied to
        self._editing_message: Any = None  # Message being edited
        self._action_target_dialog: Any = None  # Target dialog for context menu actions
        self._oldest_loaded_message_id: int | None = None
        self._history_exhausted = False
        self._loading_older_messages = False
        self._chat_session_token = 0
        self._messages_loading = False
        self._initial_focus_pending = False
        self._pending_message_navigation: str | None = None
        self._message_entry_return_row: MessageRow | None = None
        self._message_entry_return_session_token: int | None = None
        self._chat_read_inbox_max_id = 0
        self._typing_activity_state: dict[int, dict[int, tuple[str, str, float]]] = {}
        self._last_typing_summary: dict[int, str] = {}
        self._last_chat_user_status: dict[int, str] = {}
        self._pending_attachments: list[Path] = []

        # Media manager for downloads/uploads
        self._media_manager = MediaManager(client)

        # Screen reader announcer
        self._announcer = ScreenReaderAnnouncer(self)

        self._sound_effects = get_sound_effects()
        self._sound_effects.set_enabled(self._config.sound_effects_enabled)
        self._sound_effects.set_volume(self._config.sound_effects_volume)

        # Apply custom sound files from config
        _sound_config_map = {
            SoundEvent.MESSAGE_SENT: self._config.sound_file_message_sent,
            SoundEvent.MESSAGE_RECEIVED: self._config.sound_file_message_received,
            SoundEvent.MESSAGE_OTHER_CHAT: self._config.sound_file_message_other_chat,
            SoundEvent.SYSTEM_NOTIFICATION: self._config.sound_file_system_notification,
        }
        for event, path in _sound_config_map.items():
            if path:
                self._sound_effects.set_custom_sound(event, path)

        self._build_ui()
        self._setup_shortcuts()
        self._setup_event_handlers()

        # Record keyboard shortcuts/navigation and focus changes without logging
        # ordinary typed characters or message contents.
        self.connect("notify::focus-widget", self._on_diagnostic_focus_changed)
        diagnostic_keys = Gtk.EventControllerKey()
        diagnostic_keys.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        diagnostic_keys.connect("key-pressed", self._on_diagnostic_key_pressed)
        self.add_controller(diagnostic_keys)

        # Set up accessibility
        self.update_property(
            [Gtk.AccessibleProperty.LABEL],
            [tr(f"LinuxGram main window, logged in as {user_name}")],
        )

    def _on_diagnostic_key_pressed(
        self,
        controller: Gtk.EventControllerKey,
        keyval: int,
        keycode: int,
        state: int,
    ) -> bool:
        """Log shortcuts and navigation keys, never ordinary typed text."""
        from gi.repository import Gdk

        key_name = Gdk.keyval_name(keyval) or str(keyval)
        modifiers = int(state)
        navigation_keys = {
            Gdk.KEY_Tab, Gdk.KEY_ISO_Left_Tab, Gdk.KEY_Return, Gdk.KEY_KP_Enter,
            Gdk.KEY_Escape, Gdk.KEY_Delete, Gdk.KEY_BackSpace, Gdk.KEY_Up,
            Gdk.KEY_Down, Gdk.KEY_Left, Gdk.KEY_Right, Gdk.KEY_Page_Up,
            Gdk.KEY_Page_Down, Gdk.KEY_Home, Gdk.KEY_End, Gdk.KEY_space,
        }
        if modifiers or keyval in navigation_keys or key_name.startswith("F"):
            focus = self.get_focus()
            log_event(
                "keyboard",
                key=key_name,
                keycode=keycode,
                modifiers=modifiers,
                focus_widget=type(focus).__name__ if focus else None,
                focus_name=focus.get_name() if focus else None,
            )
        return False

    def _on_diagnostic_focus_changed(self, *_args: Any) -> None:
        """Record focus transitions to help diagnose unexpected focus jumps."""
        focus = self.get_focus()
        log_event(
            "focus_changed",
            widget=type(focus).__name__ if focus else None,
            widget_name=focus.get_name() if focus else None,
        )

    def _build_ui(self) -> None:
        """Build the main window UI."""
        # Header bar
        header = Gtk.HeaderBar()
        self.set_titlebar(header)

        # Menu button
        menu_button = Gtk.MenuButton()
        menu_button.set_icon_name("open-menu-symbolic")
        menu_button.update_property(
            [Gtk.AccessibleProperty.LABEL],
            [tr("Main menu")],
        )

        # Create menu
        menu = Gio.Menu()
        menu.append(tr("Preferences"), "app.preferences")
        menu.append(tr("About"), "app.about")
        menu.append(tr("Quit"), "app.quit")
        menu_button.set_menu_model(menu)
        header.pack_end(menu_button)

        # Search button
        search_button = Gtk.Button()
        self._global_search_button = search_button
        search_button.set_icon_name("system-search-symbolic")
        search_button.update_property(
            [Gtk.AccessibleProperty.LABEL],
            [tr("Search for people, groups, and channels")],
        )
        search_button.connect("clicked", self._on_search_clicked)
        search_keys = Gtk.EventControllerKey()
        search_keys.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        search_keys.connect("key-pressed", self._on_global_search_button_key_pressed)
        search_button.add_controller(search_keys)
        header.pack_start(search_button)

        # Main content: Paned view
        paned = Gtk.Paned(orientation=Gtk.Orientation.HORIZONTAL)
        paned.set_position(300)
        paned.set_shrink_start_child(False)
        paned.set_shrink_end_child(False)

        # Left pane: Chat list
        left_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)

        # Chat filter entry
        self._chat_filter = Gtk.SearchEntry()
        self._chat_filter.set_placeholder_text(tr("Filter chats..."))
        self._chat_filter.set_margin_start(8)
        self._chat_filter.set_margin_end(8)
        self._chat_filter.set_margin_top(8)
        self._chat_filter.set_margin_bottom(8)
        self._chat_filter.update_property(
            [Gtk.AccessibleProperty.LABEL],
            [tr("Filter conversations")],
        )
        self._chat_filter.connect("search-changed", self._on_filter_changed)
        left_box.append(self._chat_filter)

        # Folder list (shown with Alt+4)
        self._folder_listbox = Gtk.ListBox()
        self._folder_listbox.set_selection_mode(Gtk.SelectionMode.SINGLE)
        self._folder_listbox.set_activate_on_single_click(True)
        self._folder_listbox.update_property(
            [Gtk.AccessibleProperty.LABEL],
            [tr("Chat folders")],
        )
        self._folder_listbox.connect("row-activated", self._on_folder_activated)
        folder_click = Gtk.GestureClick()
        folder_click.set_button(Gdk.BUTTON_SECONDARY)
        folder_click.connect("pressed", self._on_folder_context_menu_click)
        self._folder_listbox.add_controller(folder_click)
        folder_keys = Gtk.EventControllerKey()
        folder_keys.connect("key-pressed", self._on_folder_context_menu_key)
        self._folder_listbox.add_controller(folder_keys)
        self._folder_listbox.set_visible(True)
        self._setup_list_tab_behavior(self._folder_listbox, self._get_folder_list_tab_targets)
        left_box.append(self._folder_listbox)

        # Chat list
        scrolled = Gtk.ScrolledWindow()
        scrolled.set_vexpand(True)
        scrolled.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)

        self._chat_listbox = Gtk.ListBox()
        self._chat_listbox.set_selection_mode(Gtk.SelectionMode.SINGLE)
        self._chat_listbox.set_activate_on_single_click(True)
        self._chat_listbox.update_property(
            [Gtk.AccessibleProperty.LABEL],
            [tr("Conversations list")],
        )
        self._chat_listbox.connect("row-activated", self._on_chat_activated)
        self._setup_list_tab_behavior(self._chat_listbox, self._get_chat_list_tab_targets)
        self._setup_chat_context_menu()
        scrolled.set_child(self._chat_listbox)
        left_box.append(scrolled)

        paned.set_start_child(left_box)

        # Right pane: Chat view
        self._right_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)

        # Placeholder when no chat selected
        self._placeholder = Gtk.Label(label=tr("Select a chat to start messaging"))
        self._placeholder.set_vexpand(True)
        self._placeholder.add_css_class("dim-label")
        self._right_box.append(self._placeholder)

        # Chat view (initially hidden)
        self._chat_view = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        self._chat_view.set_visible(False)
        self._chat_view.set_vexpand(True)

        # Chat header
        chat_header = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        chat_header.set_margin_start(12)
        chat_header.set_margin_end(12)
        chat_header.set_margin_top(8)
        chat_header.set_margin_bottom(8)

        self._chat_title = Gtk.Label()
        self._chat_title.set_xalign(0)
        self._chat_title.set_hexpand(True)
        self._chat_title.add_css_class("title-2")
        chat_header.append(self._chat_title)

        self._back_to_topics_button = Gtk.Button(label=tr("Back to topics"))
        self._back_to_topics_button.update_property(
            [Gtk.AccessibleProperty.LABEL],
            [tr("Back to forum topics")],
        )
        self._back_to_topics_button.connect("clicked", self._on_back_to_topics)
        self._back_to_topics_button.set_visible(False)
        chat_header.append(self._back_to_topics_button)

        self._chat_view.append(chat_header)

        self._load_older_button = Gtk.Button(label=tr("Load older messages"))
        self._load_older_button.set_margin_start(12)
        self._load_older_button.set_margin_end(12)
        self._load_older_button.set_margin_top(4)
        self._load_older_button.set_margin_bottom(4)
        self._load_older_button.set_halign(Gtk.Align.CENTER)
        self._load_older_button.update_property(
            [Gtk.AccessibleProperty.LABEL],
            [tr("Load older messages")],
        )
        self._load_older_button.connect("clicked", self._on_load_older_messages_clicked)
        self._chat_view.append(self._load_older_button)

        # Messages list
        self._messages_scrolled = Gtk.ScrolledWindow()
        self._messages_scrolled.set_vexpand(True)
        self._messages_scrolled.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)

        self._messages_listbox = Gtk.ListBox()
        self._messages_listbox.set_selection_mode(Gtk.SelectionMode.SINGLE)
        self._messages_listbox.set_activate_on_single_click(True)
        self._messages_listbox.update_property(
            [Gtk.AccessibleProperty.LABEL],
            [tr("Messages - press Enter to reply")],
        )
        self._messages_listbox.connect("row-activated", self._on_message_activated)
        self._setup_messages_list_tab_behavior()
        self._setup_message_context_menu()
        self._messages_scrolled.set_child(self._messages_listbox)
        self._chat_view.append(self._messages_scrolled)

        self._topics_scrolled = Gtk.ScrolledWindow()
        self._topics_scrolled.set_vexpand(True)
        self._topics_scrolled.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        self._topics_scrolled.set_visible(False)
        self._topics_listbox = Gtk.ListBox()
        self._topics_listbox.set_selection_mode(Gtk.SelectionMode.SINGLE)
        self._topics_listbox.set_activate_on_single_click(True)
        self._topics_listbox.update_property(
            [Gtk.AccessibleProperty.LABEL],
            [tr("Forum topics")],
        )
        self._topics_listbox.connect("row-activated", self._on_topic_activated)
        self._setup_list_tab_behavior(
            self._topics_listbox, self._get_topics_list_tab_targets
        )
        self._topics_scrolled.set_child(self._topics_listbox)
        self._chat_view.append(self._topics_scrolled)

        # Reply indicator (hidden by default)
        self._reply_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self._reply_box.set_margin_start(12)
        self._reply_box.set_margin_end(12)
        self._reply_box.set_margin_top(8)
        self._reply_box.set_visible(False)

        reply_icon = Gtk.Image.new_from_icon_name("mail-reply-sender-symbolic")
        self._reply_box.append(reply_icon)

        reply_info = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        reply_info.set_hexpand(True)

        self._reply_to_label = Gtk.Label(label=tr("Replying to"))
        self._reply_to_label.set_xalign(0)
        self._reply_to_label.add_css_class("dim-label")
        self._reply_to_label.add_css_class("caption")
        reply_info.append(self._reply_to_label)

        self._reply_preview_label = Gtk.Label()
        self._reply_preview_label.set_xalign(0)
        self._reply_preview_label.set_ellipsize(True)
        reply_info.append(self._reply_preview_label)

        self._reply_box.append(reply_info)

        # Cancel reply button
        cancel_reply_button = Gtk.Button()
        cancel_reply_button.set_icon_name("window-close-symbolic")
        cancel_reply_button.add_css_class("flat")
        cancel_reply_button.update_property(
            [Gtk.AccessibleProperty.LABEL],
            [tr("Cancel reply")],
        )
        cancel_reply_button.connect("clicked", self._on_cancel_reply)
        self._reply_box.append(cancel_reply_button)

        self._chat_view.append(self._reply_box)

        # Edit indicator (hidden by default)
        self._edit_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self._edit_box.set_margin_start(12)
        self._edit_box.set_margin_end(12)
        self._edit_box.set_margin_top(8)
        self._edit_box.set_visible(False)

        edit_icon = Gtk.Image.new_from_icon_name("document-edit-symbolic")
        self._edit_box.append(edit_icon)

        edit_info = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        edit_info.set_hexpand(True)

        self._edit_label = Gtk.Label(label=tr("Editing message"))
        self._edit_label.set_xalign(0)
        self._edit_label.add_css_class("dim-label")
        self._edit_label.add_css_class("caption")
        edit_info.append(self._edit_label)

        self._edit_preview_label = Gtk.Label()
        self._edit_preview_label.set_xalign(0)
        self._edit_preview_label.set_ellipsize(True)
        edit_info.append(self._edit_preview_label)

        self._edit_box.append(edit_info)

        # Cancel edit button
        cancel_edit_button = Gtk.Button()
        cancel_edit_button.set_icon_name("window-close-symbolic")
        cancel_edit_button.add_css_class("flat")
        cancel_edit_button.update_property(
            [Gtk.AccessibleProperty.LABEL],
            [tr("Cancel edit")],
        )
        cancel_edit_button.connect("clicked", self._on_cancel_edit)
        self._edit_box.append(cancel_edit_button)

        self._chat_view.append(self._edit_box)

        # Compose area
        compose_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        self._compose_box = compose_box
        compose_box.set_margin_start(12)
        compose_box.set_margin_end(12)
        compose_box.set_margin_top(8)
        compose_box.set_margin_bottom(12)

        self._attachments_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        self._attachments_box.set_visible(False)

        attachments_header = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        attachments_icon = Gtk.Image.new_from_icon_name("mail-attachment-symbolic")
        attachments_header.append(attachments_icon)

        self._attachments_label = Gtk.Label(label=tr("Pending attachments"))
        self._attachments_label.set_xalign(0)
        self._attachments_label.add_css_class("dim-label")
        self._attachments_label.add_css_class("caption")
        self._attachments_label.set_hexpand(True)
        attachments_header.append(self._attachments_label)

        self._clear_attachments_button = Gtk.Button()
        self._clear_attachments_button.set_icon_name("edit-clear-symbolic")
        self._clear_attachments_button.add_css_class("flat")
        self._clear_attachments_button.update_property(
            [Gtk.AccessibleProperty.LABEL],
            [tr("Clear pending attachments")],
        )
        self._clear_attachments_button.connect("clicked", self._on_clear_attachments_clicked)
        self._add_attachment_navigation_controller(self._clear_attachments_button)
        attachments_header.append(self._clear_attachments_button)

        self._attachments_box.append(attachments_header)

        self._attachments_list = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        self._attachments_box.append(self._attachments_list)
        compose_box.append(self._attachments_box)

        message_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        message_row.set_hexpand(True)

        # Message entry
        message_entry_scroll = Gtk.ScrolledWindow()
        message_entry_scroll.set_hexpand(True)
        message_entry_scroll.set_min_content_height(96)
        message_entry_scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)

        self._message_entry = Gtk.TextView()
        self._message_entry.set_wrap_mode(Gtk.WrapMode.WORD_CHAR)
        self._message_entry.set_accepts_tab(False)
        self._message_entry.set_hexpand(True)
        self._message_entry.set_top_margin(8)
        self._message_entry.set_bottom_margin(8)
        self._message_entry.set_left_margin(8)
        self._message_entry.set_right_margin(8)
        self._message_entry.update_property(
            [Gtk.AccessibleProperty.LABEL],
            [tr("Message input")],
        )
        self._message_entry.update_property(
            [Gtk.AccessibleProperty.DESCRIPTION],
            [tr("Type your message here. Press Enter to send, or Shift+Enter for a new line")],
        )
        message_key_controller = Gtk.EventControllerKey()
        message_key_controller.connect("key-pressed", self._on_message_entry_key_pressed)
        self._message_entry.add_controller(message_key_controller)
        self._message_entry.connect("paste-clipboard", self._on_message_entry_paste_clipboard)
        message_entry_scroll.set_child(self._message_entry)
        message_row.append(message_entry_scroll)
        compose_box.append(message_row)

        controls_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        controls_row.set_halign(Gtk.Align.END)

        # Attach button
        self._attach_button = Gtk.Button()
        self._attach_button.set_icon_name("mail-attachment-symbolic")
        self._attach_button.update_property(
            [Gtk.AccessibleProperty.LABEL],
            [tr("Attach file")],
        )
        self._attach_button.connect("clicked", self._on_attach_clicked)
        controls_row.append(self._attach_button)

        # Voice recorder widget
        self._voice_recorder = VoiceRecorderWidget(
            on_recording_complete=self._on_voice_recording_complete,
            on_recording_cancelled=self._on_voice_recording_cancelled,
            shortcut_sends_immediately=self._config.voice_recording_shortcut_sends_immediately,
        )
        controls_row.append(self._voice_recorder)

        # Send button
        self._send_button = Gtk.Button()
        self._send_button.set_icon_name("document-send-symbolic")
        self._send_button.add_css_class("suggested-action")
        self._send_button.update_property(
            [Gtk.AccessibleProperty.LABEL],
            [tr("Send message")],
        )
        self._send_button.connect("clicked", self._on_send_message)
        controls_row.append(self._send_button)
        compose_box.append(controls_row)

        self._chat_view.append(compose_box)
        self._right_box.append(self._chat_view)
        self._setup_load_older_button_tab_behavior()
        self._setup_attach_button_tab_behavior()
        self._update_load_older_button_state()

        paned.set_end_child(self._right_box)
        self.set_child(paned)

        # Set up window actions
        self._setup_actions()

    def _setup_actions(self) -> None:
        """Set up window-level actions."""
        # Mark as read action
        mark_read_action = Gio.SimpleAction.new("mark-as-read", None)
        mark_read_action.connect("activate", self._on_mark_as_read)
        self.add_action(mark_read_action)

        mark_unread_action = Gio.SimpleAction.new("mark-as-unread", None)
        mark_unread_action.connect("activate", self._on_mark_chat_unread)
        self.add_action(mark_unread_action)

        toggle_pin_dialog_action = Gio.SimpleAction.new("toggle-pin-dialog", None)
        toggle_pin_dialog_action.connect("activate", self._on_toggle_pin_dialog)
        self.add_action(toggle_pin_dialog_action)

        toggle_archive_dialog_action = Gio.SimpleAction.new("toggle-archive-dialog", None)
        toggle_archive_dialog_action.connect("activate", self._on_toggle_archive_dialog)
        self.add_action(toggle_archive_dialog_action)

        move_chat_to_folder_action = Gio.SimpleAction.new(
            "move-chat-to-folder", GLib.VariantType.new("i")
        )
        move_chat_to_folder_action.connect("activate", self._on_move_chat_to_folder)
        self.add_action(move_chat_to_folder_action)

        mark_folder_read_action = Gio.SimpleAction.new("mark-folder-as-read", None)
        mark_folder_read_action.connect("activate", self._on_mark_folder_as_read_action)
        self.add_action(mark_folder_read_action)

        delete_folder_action = Gio.SimpleAction.new("delete-folder", None)
        delete_folder_action.connect("activate", self._on_delete_folder_action)
        self.add_action(delete_folder_action)

        edit_folder_action = Gio.SimpleAction.new("edit-folder", None)
        edit_folder_action.connect("activate", self._on_edit_folder_action)
        self.add_action(edit_folder_action)

        unarchive_all_action = Gio.SimpleAction.new("unarchive-all-dialogs", None)
        unarchive_all_action.connect("activate", self._on_unarchive_all_dialogs)
        self.add_action(unarchive_all_action)

        view_chat_profile_action = Gio.SimpleAction.new("view-chat-profile", None)
        view_chat_profile_action.connect("activate", self._on_view_chat_profile)
        self.add_action(view_chat_profile_action)

        # Toggle mute action
        toggle_mute_action = Gio.SimpleAction.new("toggle-mute", None)
        toggle_mute_action.connect("activate", self._on_toggle_mute)
        self.add_action(toggle_mute_action)

        # Leave chat action
        leave_action = Gio.SimpleAction.new("leave-chat", None)
        leave_action.connect("activate", self._on_leave_chat)
        self.add_action(leave_action)

        # Delete chat actions
        delete_chat_for_me_action = Gio.SimpleAction.new("delete-chat-for-me", None)
        delete_chat_for_me_action.connect("activate", self._on_delete_chat_for_me)
        self.add_action(delete_chat_for_me_action)

        delete_chat_for_both_action = Gio.SimpleAction.new("delete-chat-for-both", None)
        delete_chat_for_both_action.connect("activate", self._on_delete_chat_for_both)
        self.add_action(delete_chat_for_both_action)

        # Reply to message action
        reply_action = Gio.SimpleAction.new("reply-to-message", None)
        reply_action.connect("activate", self._on_reply_to_message)
        self.add_action(reply_action)

        # View sender profile action
        view_profile_action = Gio.SimpleAction.new("view-sender-profile", None)
        view_profile_action.connect("activate", self._on_view_sender_profile)
        self.add_action(view_profile_action)

        # Edit message action
        edit_message_action = Gio.SimpleAction.new("edit-message", None)
        edit_message_action.connect("activate", self._on_edit_message)
        self.add_action(edit_message_action)

        # Delete message actions
        delete_for_all_action = Gio.SimpleAction.new("delete-message-for-all", None)
        delete_for_all_action.connect("activate", self._on_delete_message_for_all)
        self.add_action(delete_for_all_action)

        delete_for_me_action = Gio.SimpleAction.new("delete-message-for-me", None)
        delete_for_me_action.connect("activate", self._on_delete_message_for_me)
        self.add_action(delete_for_me_action)

        copy_message_text_action = Gio.SimpleAction.new("copy-message-text", None)
        copy_message_text_action.connect("activate", self._on_copy_context_message_text)
        self.add_action(copy_message_text_action)

        copy_message_link_action = Gio.SimpleAction.new("copy-message-link", None)
        copy_message_link_action.connect("activate", self._on_copy_context_message_link)
        self.add_action(copy_message_link_action)

        forward_message_action = Gio.SimpleAction.new("forward-message", None)
        forward_message_action.connect("activate", self._on_forward_context_message)
        self.add_action(forward_message_action)

        save_to_saved_messages_action = Gio.SimpleAction.new("save-to-saved-messages", None)
        save_to_saved_messages_action.connect("activate", self._on_save_to_saved_messages)
        self.add_action(save_to_saved_messages_action)

        save_message_media_action = Gio.SimpleAction.new("save-message-media", None)
        save_message_media_action.connect("activate", self._on_save_context_message_media)
        self.add_action(save_message_media_action)

        toggle_pin_message_action = Gio.SimpleAction.new("toggle-pin-message", None)
        toggle_pin_message_action.connect("activate", self._on_toggle_pin_context_message)
        self.add_action(toggle_pin_message_action)

    def _setup_list_tab_behavior(
        self,
        listbox: Gtk.ListBox,
        get_targets: callable,
    ) -> None:
        """Set up Tab key behavior for a listbox.

        Makes Tab/Shift+Tab move focus out of the list instead of
        cycling through individual items. Arrow keys still navigate items.

        Args:
            listbox: The listbox to configure.
            get_targets: Callable returning (next_widget, prev_widget) for Tab targets.
        """
        controller = Gtk.EventControllerKey()

        def on_key_pressed(ctrl, keyval, keycode, state):
            from gi.repository import Gdk

            # Let GTK perform normal focus traversal inside bot keyboards.
            # Otherwise this list-level handler steals Tab before it can move
            # from one inline button to the next.
            if keyval in (Gdk.KEY_Tab, Gdk.KEY_ISO_Left_Tab):
                focus = self.get_focus()
                current = focus
                while current is not None and current is not listbox:
                    if isinstance(current, MessageRow):
                        widget = current._inline_buttons_widget
                        if widget is not None and focus in widget._buttons:
                            return False
                    current = current.get_parent()

            # Shift+Tab sends ISO_Left_Tab, regular Tab sends KEY_Tab
            if keyval == Gdk.KEY_ISO_Left_Tab:
                next_widget, prev_widget = get_targets()
                if prev_widget:
                    prev_widget.grab_focus()
                    return True
            elif keyval == Gdk.KEY_Tab:
                next_widget, prev_widget = get_targets()
                if next_widget:
                    next_widget.grab_focus()
                    return True

            return False

        controller.connect("key-pressed", on_key_pressed)
        listbox.add_controller(controller)

    def _get_chat_list_tab_targets(self) -> tuple[Gtk.Widget | None, Gtk.Widget | None]:
        """Get Tab navigation targets for the chat list.

        Returns:
            Tuple of (next_widget, prev_widget).
        """
        # Tab forward follows whichever right-pane view is currently active.
        if self._topics_scrolled.get_visible():
            next_widget = self._topics_listbox
        elif self._chat_view.get_visible() and self._messages_scrolled.get_visible():
            next_widget = (
                self._load_older_button
                if self._load_older_button.get_sensitive()
                else self._messages_listbox
            )
        else:
            next_widget = self._chat_filter

        # Ensure a real folder row is selected before moving focus into the list.
        prev_widget = self._folder_listbox.get_selected_row()
        if prev_widget is None:
            prev_widget = self._folder_rows.get(self._selected_folder_id)
            if prev_widget is None:
                prev_widget = self._folder_listbox.get_row_at_index(0)
            if prev_widget is not None:
                self._folder_listbox.select_row(prev_widget)
        if prev_widget is None:
            prev_widget = self._folder_listbox

        return next_widget, prev_widget

    def _get_folder_list_tab_targets(self) -> tuple[Gtk.Widget | None, Gtk.Widget | None]:
        """Move from folders to the first chat and back to the chat filter."""
        first_chat = self._chat_listbox.get_selected_row()
        if first_chat is None:
            first_chat = self._chat_listbox.get_row_at_index(0)
            if first_chat is not None:
                self._chat_listbox.select_row(first_chat)
        return first_chat or self._chat_listbox, self._chat_filter

    def _get_topics_list_tab_targets(self) -> tuple[Gtk.Widget | None, Gtk.Widget | None]:
        """Move focus between the forum topic list and the conversation list."""
        return self._chat_listbox, self._chat_listbox

    def _get_messages_list_tab_targets(self) -> tuple[Gtk.Widget | None, Gtk.Widget | None]:
        """Get Tab navigation targets for the messages list.

        Returns:
            Tuple of (next_widget, prev_widget).
        """
        # Read-only channels have no compose controls to tab into.
        next_widget = (
            self._get_first_compose_focus_widget()
            if self._compose_box.get_visible()
            else None
        )

        # Shift+Tab can return to the topic list when viewing a forum thread.
        if self._back_to_topics_button.get_visible():
            prev_widget = self._back_to_topics_button
        else:
            prev_widget = (
                self._load_older_button
                if self._load_older_button.get_sensitive()
                else self._chat_listbox
            )

        return next_widget, prev_widget

    def _get_first_compose_focus_widget(self) -> Gtk.Widget | None:
        """Get the first focusable widget in the compose area, if it is available."""
        if not self._compose_box.get_visible():
            return None
        if self._pending_attachments:
            return self._clear_attachments_button
        return self._message_entry

    def _get_last_message_action_widget(self) -> Gtk.Widget | None:
        """Return the last focusable action in the selected message."""
        focus = self.get_focus()
        row = self._get_focused_message_row(focus)
        if not isinstance(row, MessageRow):
            row = self._message_entry_return_row
        if not isinstance(row, MessageRow) or row.get_parent() is not self._messages_listbox:
            row = self._messages_listbox.get_selected_row()
        if not isinstance(row, MessageRow):
            row = self._messages_listbox.get_last_child()
        if not isinstance(row, MessageRow):
            return self._messages_listbox if self._messages_listbox.get_visible() else None

        inline_widget = row._inline_buttons_widget
        if inline_widget is not None and inline_widget._buttons:
            return inline_widget._buttons[-1]
        if row._entity_action_buttons:
            return row._entity_action_buttons[-1]
        return row

    def _on_global_search_button_key_pressed(
        self,
        controller: Gtk.EventControllerKey,
        keyval: int,
        keycode: int,
        state: int,
    ) -> bool:
        """Reverse the custom message/composer Tab order from the header search button."""
        is_shift_tab = (
            keyval == Gdk.KEY_ISO_Left_Tab
            or (
                keyval == Gdk.KEY_Tab
                and bool(state & Gdk.ModifierType.SHIFT_MASK)
            )
        )
        if not is_shift_tab:
            return False

        # The composer is deliberately hidden in channels where this account
        # cannot post. Never send focus into its invisible TextView or controls.
        if self._compose_box.get_visible():
            target = self._send_button
        else:
            target = self._get_last_message_action_widget()

        if target is not None and self._grab_focus_and_verify(target):
            return True
        return False

    def _get_attachment_remove_buttons(self) -> list[Gtk.Button]:
        """Get attachment remove buttons in display order."""
        buttons: list[Gtk.Button] = []
        row = self._attachments_list.get_first_child()
        while row is not None:
            button = row.get_last_child()
            if isinstance(button, Gtk.Button):
                buttons.append(button)
            row = row.get_next_sibling()
        return buttons

    def _get_last_attachment_focus_widget(self) -> Gtk.Widget | None:
        """Get the last focusable widget in the pending attachments area."""
        buttons = self._get_attachment_remove_buttons()
        if buttons:
            return buttons[-1]
        if self._pending_attachments:
            return self._clear_attachments_button
        return None

    def _grab_focus_and_verify(self, widget: Gtk.Widget | None) -> bool:
        """Focus a widget and verify that GTK actually assigned keyboard focus."""
        if widget is None or not widget.get_visible() or not widget.get_sensitive():
            return False
        if not widget.grab_focus():
            return False
        root = self.get_root()
        actual_focus = root.get_focus() if root is not None else self.get_focus()
        return self._is_widget_inside(actual_focus, widget)

    def _focus_previous_message_target(self) -> bool:
        """Move focus from compose controls back toward the message list."""
        selected_row = self._messages_listbox.get_selected_row()

        if selected_row and isinstance(selected_row, MessageRow):
            # Reverse the forward order: Telegram's inline keyboard comes
            # after entity actions, so it is the first target from the editor.
            buttons_widget = selected_row._inline_buttons_widget
            if buttons_widget and buttons_widget._buttons:
                if self._grab_focus_and_verify(buttons_widget._buttons[-1]):
                    return True

            if selected_row._entity_action_buttons:
                if self._grab_focus_and_verify(selected_row._entity_action_buttons[-1]):
                    return True

            if self._grab_focus_and_verify(selected_row):
                return True

        last_row = self._messages_listbox.get_last_child()
        if last_row and isinstance(last_row, Gtk.ListBoxRow):
            self._messages_listbox.select_row(last_row)
            if isinstance(last_row, MessageRow) and last_row._entity_action_buttons:
                if self._grab_focus_and_verify(last_row._entity_action_buttons[-1]):
                    return True
            if self._grab_focus_and_verify(last_row):
                return True

        return self._grab_focus_and_verify(self._chat_listbox)

    def _add_attachment_navigation_controller(self, widget: Gtk.Widget) -> None:
        """Install explicit Tab navigation for attachment controls."""
        controller = Gtk.EventControllerKey()

        def on_key_pressed(ctrl, keyval, keycode, state):
            from gi.repository import Gdk

            remove_buttons = self._get_attachment_remove_buttons()
            current_index = remove_buttons.index(widget) if widget in remove_buttons else -1

            if keyval == Gdk.KEY_Tab:
                if widget == self._clear_attachments_button:
                    if remove_buttons:
                        remove_buttons[0].grab_focus()
                    else:
                        self._message_entry.grab_focus()
                    return True

                if current_index != -1:
                    if current_index < len(remove_buttons) - 1:
                        remove_buttons[current_index + 1].grab_focus()
                    else:
                        self._message_entry.grab_focus()
                    return True

            if keyval == Gdk.KEY_ISO_Left_Tab:
                if widget == self._clear_attachments_button:
                    return self._focus_previous_message_target()

                if current_index > 0:
                    remove_buttons[current_index - 1].grab_focus()
                else:
                    self._clear_attachments_button.grab_focus()
                return True

            return False

        controller.connect("key-pressed", on_key_pressed)
        widget.add_controller(controller)

    def _setup_messages_list_tab_behavior(self) -> None:
        """Set up a single, reversible Tab order for message actions."""
        controller = Gtk.EventControllerKey()
        controller.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)

        def on_key_pressed(ctrl, keyval, keycode, state):
            from gi.repository import Gdk

            focus_widget = self.get_focus()
            if not self._is_widget_inside(focus_widget, self._messages_listbox):
                return False

            focused_row = self._get_focused_message_row(focus_widget)
            if not isinstance(focused_row, MessageRow):
                return False

            # GDK normally reports Shift+Tab as ISO_Left_Tab, but some
            # keyboard/layout combinations report KEY_Tab plus SHIFT.
            is_shift_tab = (
                keyval == Gdk.KEY_ISO_Left_Tab
                or (
                    keyval == Gdk.KEY_Tab
                    and bool(state & Gdk.ModifierType.SHIFT_MASK)
                )
            )
            is_tab = keyval == Gdk.KEY_Tab or keyval == Gdk.KEY_ISO_Left_Tab

            if focus_widget is focused_row:
                if keyval == Gdk.KEY_Right:
                    if focused_row.focus_first_media_action():
                        return True
                    self._announcer.announce("No media action in this message")
                    return True

                if keyval == Gdk.KEY_Left:
                    move_focus = bool(state & Gdk.ModifierType.SHIFT_MASK)
                    run_async(
                        self._navigate_to_replied_message(
                            focused_row, move_focus=move_focus
                        )
                    )
                    return True

                message = focused_row.message
                if keyval in (Gdk.KEY_Return, Gdk.KEY_KP_Enter):
                    self._on_message_activated(self._messages_listbox, focused_row)
                    return True

                if keyval == Gdk.KEY_Delete:
                    revoke = bool(state & Gdk.ModifierType.SHIFT_MASK)
                    self._delete_message(message, revoke=revoke)
                    return True

                if (
                    keyval == Gdk.KEY_BackSpace
                    and state & Gdk.ModifierType.ALT_MASK
                ):
                    if not message.out:
                        self._announcer.announce(
                            "You can only edit your own messages"
                        )
                        return True
                    self._context_menu_message = message
                    self._on_edit_message(None, None)
                    return True

            if is_tab:
                targets = focused_row.get_tab_focusable_widgets()
                # The row itself is targets[0] and contains every child.
                # Search from the deepest descendant first, otherwise the row
                # would always match and Tab would repeatedly select item 1.
                current_index = next(
                    (
                        index
                        for index in range(len(targets) - 1, 0, -1)
                        if self._is_widget_inside(focus_widget, targets[index])
                    ),
                    None,
                )
                if current_index is None and focus_widget is focused_row:
                    current_index = 0
                if current_index is None:
                    return False

                if not is_shift_tab:
                    for index in range(current_index + 1, len(targets)):
                        if self._grab_focus_and_verify(targets[index]):
                            return True
                    next_widget = self._get_first_compose_focus_widget()
                    if self._grab_focus_and_verify(next_widget):
                        return True
                    return self._grab_focus_and_verify(self._chat_listbox)

                for index in range(current_index - 1, -1, -1):
                    if self._grab_focus_and_verify(targets[index]):
                        return True
                previous_widget = (
                    self._load_older_button
                    if self._load_older_button.get_sensitive()
                    else self._chat_listbox
                )
                return self._grab_focus_and_verify(previous_widget)

            return False

        controller.connect("key-pressed", on_key_pressed)
        # Capture Tab at the window boundary, before Gtk.LinkButton and other
        # nested controls can consume it. The handler itself only acts while
        # focus belongs to a message row.
        self.add_controller(controller)

    async def _navigate_to_replied_message(
        self, row: MessageRow, move_focus: bool
    ) -> None:
        """Read the replied-to message or move focus to it."""
        message = row.message
        reply_id = getattr(row, "_reply_to_msg_id", None)
        if reply_id is None:
            self._announcer.announce("This message is not a reply")
            return

        session_token = self._chat_session_token
        chat_id = self._current_dialog.id if self._current_dialog else None
        reply_message = getattr(message, "reply_to_msg", None)

        if reply_message is None:
            try:
                reply_message = await message.get_reply_message()
            except Exception as error:
                logger.warning("Could not load replied-to message %s: %s", reply_id, error)
                reply_message = None

        if (
            self._chat_session_token != session_token
            or self._current_dialog is None
            or self._current_dialog.id != chat_id
            or row.get_parent() is not self._messages_listbox
        ):
            return

        if reply_message is None:
            self._announcer.announce(
                "The original message is unavailable; it may have been deleted"
            )
            return

        if move_focus:
            GLib.idle_add(
                self._insert_and_focus_replied_message,
                reply_message,
                session_token,
                chat_id,
            )
        else:
            GLib.idle_add(self._announce_replied_message, reply_message)

    def _announce_replied_message(self, message: Any) -> bool:
        """Read the replied-to message without changing keyboard focus."""
        sender = self._get_message_sender_name(message)
        content = (getattr(message, "text", None) or "").strip()
        if not content:
            content = format_message_preview(message)
        self._announcer.announce(f"Original message from {sender}: {content}")
        return False

    def _insert_and_focus_replied_message(
        self, message: Any, session_token: int, chat_id: int
    ) -> bool:
        """Insert an unloaded replied-to message into the list and focus it."""
        if (
            self._chat_session_token != session_token
            or self._current_dialog is None
            or self._current_dialog.id != chat_id
        ):
            return False

        message_id = getattr(message, "id", None)
        if not message_id:
            self._announcer.announce("The original message has no usable message ID")
            return False

        row = self._message_rows.get(message_id)
        if row is None or row.get_parent() is not self._messages_listbox:
            row = MessageRow(message, self._media_manager, self._client, config=self._config)
            insert_index = 0
            sibling = self._messages_listbox.get_first_child()
            while sibling is not None:
                sibling_message = getattr(sibling, "message", None)
                sibling_id = getattr(sibling_message, "id", None)
                if sibling_id is not None and sibling_id > message_id:
                    break
                insert_index += 1
                sibling = sibling.get_next_sibling()
            self._messages_listbox.insert(row, insert_index)
            self._track_message_row(row, message)

        self._focus_message_row(row)
        sender = self._get_message_sender_name(message)
        self._announcer.announce(f"Moved to original message from {sender}")
        return False

    def _setup_load_older_button_tab_behavior(self) -> None:
        """Set up Tab behavior for the load-older button."""
        from gi.repository import Gdk

        controller = Gtk.EventControllerKey()

        def on_key_pressed(ctrl, keyval, keycode, state):
            if keyval == Gdk.KEY_Tab:
                self._messages_listbox.grab_focus()
                return True
            if keyval == Gdk.KEY_ISO_Left_Tab:
                self._chat_listbox.grab_focus()
                return True
            return False

        controller.connect("key-pressed", on_key_pressed)
        self._load_older_button.add_controller(controller)

    def _setup_attach_button_tab_behavior(self) -> None:
        """Set up Shift+Tab on attach button to focus the compose box.

        The compose box sits before the controls row in the intended focus
        order, so backward navigation from the attach button should return to
        the message input rather than jumping back into the message list.
        """
        from gi.repository import Gdk

        controller = Gtk.EventControllerKey()

        def on_key_pressed(ctrl, keyval, keycode, state):
            if keyval == Gdk.KEY_ISO_Left_Tab:
                self._message_entry.grab_focus()
                return True
            return False

        controller.connect("key-pressed", on_key_pressed)
        self._attach_button.add_controller(controller)

    def _setup_chat_context_menu(self) -> None:
        """Set up context menu for chat list items."""
        from gi.repository import Gdk

        # Track which dialog the context menu is targeting
        self._context_menu_dialog = None
        self._context_menu_folder_id: int | None = None
        self._chat_context_menu = None
        self._folder_context_menu = None

        # Right-click gesture
        click_gesture = Gtk.GestureClick()
        click_gesture.set_button(Gdk.BUTTON_SECONDARY)
        click_gesture.connect("pressed", self._on_chat_context_menu_click)
        self._chat_listbox.add_controller(click_gesture)

        # Keyboard controller for F10 and Menu key
        key_controller = Gtk.EventControllerKey()
        key_controller.connect("key-pressed", self._on_chat_context_menu_key)
        self._chat_listbox.add_controller(key_controller)


    def _show_folder_context_menu(self, row: Gtk.ListBoxRow) -> None:
        """Show actions for a Telegram chat folder."""
        folder_id = getattr(row, "_linuxgram_folder_id", None)
        if folder_id is None:
            return
        self._context_menu_folder_id = int(folder_id)
        if self._folder_context_menu is not None:
            self._folder_context_menu.unparent()
        menu = Gio.Menu()
        if folder_id not in (0, 1):
            menu.append(tr("Edit folder"), "win.edit-folder")
        menu.append(tr("Mark all as read"), "win.mark-folder-as-read")
        if folder_id == 1:
            menu.append(tr("Unarchive all chats"), "win.unarchive-all-dialogs")
        elif folder_id not in (0, 1):
            menu.append(tr("Delete folder"), "win.delete-folder")
        self._folder_context_menu = Gtk.PopoverMenu.new_from_model(menu)
        self._folder_context_menu.set_parent(row)
        self._folder_context_menu.set_has_arrow(False)
        self._folder_context_menu.popup()

    def _on_folder_context_menu_click(self, gesture, n_press: int, x: float, y: float) -> None:
        row = self._folder_listbox.get_row_at_y(int(y))
        if row is not None:
            self._folder_listbox.select_row(row)
            self._show_folder_context_menu(row)

    def _on_folder_context_menu_key(self, controller, keyval: int, keycode: int, state: int) -> bool:
        if keyval in (Gdk.KEY_F10, Gdk.KEY_Menu):
            row = self._folder_listbox.get_selected_row()
            if row is not None:
                self._show_folder_context_menu(row)
                return True
        return False

    def _on_unarchive_all_dialogs(self, action: Gio.SimpleAction, param: None) -> None:
        """Move every chat out of Telegram's Archive folder."""
        def completed(_result: Any) -> None:
            self._archived_dialog_ids.clear()
            for item in self._all_dialogs:
                raw_dialog = getattr(item, "dialog", None)
                if raw_dialog is not None and hasattr(raw_dialog, "folder_id"):
                    raw_dialog.folder_id = 0
            self._build_folder_rows()
            self._render_dialog_list()
            self._announcer.announce("All archived chats moved to All chats")

        create_task_with_callback(
            self._client.unarchive_all_dialogs(),
            completed,
            lambda error: self._announcer.announce(f"Failed to unarchive chats: {error}"),
        )

    def _on_view_chat_profile(self, action: Gio.SimpleAction, param: None) -> None:
        """Open the profile for the selected private conversation."""
        target = self._get_context_menu_target()
        entity = getattr(target, "entity", None)
        if isinstance(entity, tl_types.User):
            self._show_profile_dialog(entity)

    def _on_mark_folder_as_read_action(self, action, param) -> None:
        folder_id = self._context_menu_folder_id
        if folder_id is None:
            row = self._folder_listbox.get_selected_row()
            folder_id = getattr(row, "_linuxgram_folder_id", None)
        if folder_id is not None:
            self._mark_folder_as_read(int(folder_id))

    @staticmethod
    def _dialog_has_unread_state(dialog: Any) -> bool:
        """Return whether a dialog has unread messages or a manual unread marker."""
        raw_dialog = getattr(dialog, "dialog", None)
        return bool(
            getattr(dialog, "unread_count", 0) > 0
            or getattr(dialog, "unread_mark", False)
            or getattr(raw_dialog, "unread_mark", False)
        )

    def _mark_folder_as_read(self, folder_id: int) -> None:
        # Telegram allows marking a dialog as unread without any unread messages.
        # Such dialogs have unread_count == 0 but still need to be included here.
        dialogs = [
            dialog
            for dialog in self._get_dialogs_for_folder(folder_id)
            if self._dialog_has_unread_state(dialog)
        ]
        if not dialogs:
            self._announcer.announce("No unread chats in this folder")
            return

        async def mark_all() -> int:
            completed = 0
            for item in dialogs:
                try:
                    # Passing None marks the whole conversation as read, including
                    # manually unread dialogs that have no unread message counter.
                    await self._client.mark_read(item.entity, None)
                    await self._client.mark_dialog_unread(item.entity, unread=False)
                    item.unread_count = 0
                    if hasattr(item, "unread_mark"):
                        item.unread_mark = False
                    raw_dialog = getattr(item, "dialog", None)
                    if raw_dialog is not None and hasattr(raw_dialog, "unread_mark"):
                        raw_dialog.unread_mark = False
                    completed += 1
                except Exception:
                    logger.exception("Failed to mark folder chat as read: %s", item.name)
            return completed

        title = self._folder_display_name(folder_id)
        create_task_with_callback(
            mark_all(),
            lambda count: self._on_folder_mark_read_complete(title, dialogs, count),
            lambda error: self._announcer.announce(f"Failed to mark folder as read: {error}"),
        )

    def _on_folder_mark_read_complete(self, title: str, dialogs: list[Any], count: int) -> None:
        for item in dialogs:
            row = self._dialog_rows.get(item.id)
            if row is not None:
                row.update_dialog(item)
        self._update_folder_counts()
        self._announcer.announce(f"{title}: {count} chats marked as read")

    def _on_edit_folder_action(self, action: Gio.SimpleAction, param: None) -> None:
        """Open an accessible editor for a custom folder's title and filter rules."""
        folder_id = self._context_menu_folder_id
        if folder_id in (None, 0, 1):
            return
        folder = next(
            (item for item in self._folder_filters if int(getattr(item, "id", 0)) == folder_id),
            None,
        )
        if folder is None:
            self._announcer.announce("The selected folder no longer exists")
            return

        editor = Gtk.Window(
            title=tr(f"Edit folder: {self._folder_title(folder)}"),
            transient_for=self,
            modal=True,
            default_width=460,
            default_height=560,
        )
        editor.set_application(self)
        editor.update_property(
            [Gtk.AccessibleProperty.LABEL],
            [tr(f"Edit folder {self._folder_title(folder)}")],
        )
        content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        content.set_margin_top(20)
        content.set_margin_bottom(20)
        content.set_margin_start(20)
        content.set_margin_end(20)

        title_label = Gtk.Label(label=tr("Folder name"))
        title_label.set_xalign(0)
        content.append(title_label)
        title_entry = Gtk.Entry()
        title_entry.set_text(self._folder_title(folder))
        title_entry.set_activates_default(True)
        title_entry.update_property(
            [Gtk.AccessibleProperty.LABEL], [tr("Folder name")]
        )
        content.append(title_entry)

        options = [
            ("contacts", tr("Contacts")),
            ("non_contacts", tr("Non-contacts")),
            ("groups", tr("Groups")),
            ("broadcasts", tr("Channels")),
            ("bots", tr("Bots")),
            ("exclude_muted", tr("Exclude muted chats")),
            ("exclude_read", tr("Exclude read chats")),
            ("exclude_archived", tr("Exclude archived chats")),
        ]
        controls: dict[str, Gtk.CheckButton] = {}
        for name, label in options:
            check = Gtk.CheckButton(label=tr(label))
            check.set_active(bool(getattr(folder, name, False)))
            controls[name] = check
            content.append(check)

        help_label = Gtk.Label(
            label=tr(
                "Chats explicitly added or removed through the chat context menu "
                "will remain in the folder membership lists."
            )
        )
        help_label.set_xalign(0)
        help_label.set_wrap(True)
        help_label.add_css_class("dim-label")
        content.append(help_label)

        buttons = Gtk.Box(
            orientation=Gtk.Orientation.HORIZONTAL,
            spacing=8,
            halign=Gtk.Align.END,
        )
        cancel = Gtk.Button(label=tr("Cancel"))
        save = Gtk.Button(label=tr("Save"))
        save.add_css_class("suggested-action")
        buttons.append(cancel)
        buttons.append(save)
        content.append(buttons)
        editor.set_child(content)

        cancel.connect("clicked", lambda _button: editor.close())

        def save_changes(_button: Gtk.Button) -> None:
            title = title_entry.get_text().strip()
            if not title:
                self._announcer.announce("Folder name cannot be empty")
                title_entry.grab_focus()
                return
            settings = {
                name: control.get_active()
                for name, control in controls.items()
            }
            save.set_sensitive(False)
            create_task_with_callback(
                self._client.edit_dialog_filter(folder_id, title, settings),
                lambda _result: self._on_folder_edit_saved(editor, title),
                lambda error: self._on_folder_edit_error(editor, save, error),
            )

        save.connect("clicked", save_changes)
        editor.set_default_widget(save)
        editor.present()
        GLib.idle_add(title_entry.grab_focus)

    def _on_folder_edit_saved(self, editor: Gtk.Window, title: str) -> None:
        editor.close()

        async def refresh() -> list[Any]:
            return await self._client.get_dialog_filters()

        create_task_with_callback(
            refresh(),
            lambda filters: self._finish_folder_edit(filters, title),
            lambda error: self._announcer.announce(f"Folder refresh failed: {error}"),
        )

    def _on_folder_edit_error(
        self, editor: Gtk.Window, save_button: Gtk.Button, error: Exception
    ) -> None:
        save_button.set_sensitive(True)
        self._announcer.announce(f"Failed to save folder: {error}")
        logger.exception("Failed to edit chat folder: %s", error)

    def _finish_folder_edit(self, filters: list[Any], title: str) -> None:
        self._folder_filters = filters
        self._build_folder_rows()
        self._render_dialog_list()
        self._announcer.announce(f"Folder updated: {title}")

    def _on_delete_folder_action(self, action, param) -> None:
        folder_id = self._context_menu_folder_id
        if folder_id is None or folder_id in (0, 1):
            return
        folder = next((item for item in self._folder_filters if getattr(item, "id", None) == folder_id), None)
        if folder is None:
            return
        title = self._folder_title(folder)
        dialog = Gtk.MessageDialog(
            transient_for=self,
            modal=True,
            message_type=Gtk.MessageType.QUESTION,
            buttons=Gtk.ButtonsType.NONE,
            text="Удалить эту папку?",
        )
        dialog.format_secondary_text(title)
        dialog.add_button("Нет", Gtk.ResponseType.NO)
        dialog.add_button("Да", Gtk.ResponseType.YES)
        dialog.set_default_response(Gtk.ResponseType.NO)
        dialog.connect("response", self._on_delete_folder_confirmation, folder_id, title)
        dialog.present()

    def _on_delete_folder_confirmation(self, dialog, response: int, folder_id: int, title: str) -> None:
        dialog.destroy()
        if response != Gtk.ResponseType.YES:
            self._announcer.announce("Folder deletion cancelled")
            return
        create_task_with_callback(
            self._client.delete_dialog_filter(folder_id),
            lambda result: self._on_folder_deleted(folder_id, title),
            lambda error: self._announcer.announce(f"Failed to delete folder: {error}"),
        )

    def _on_folder_deleted(self, folder_id: int, title: str) -> None:
        self._folder_filters = [item for item in self._folder_filters if getattr(item, "id", None) != folder_id]
        if self._selected_folder_id == folder_id:
            self._selected_folder_id = 0
        self._build_folder_rows()
        self._render_dialog_list()
        self._announcer.announce(f"Folder {title} deleted")

    def _on_mark_read_shortcut(self, *args) -> bool:
        """Mark the focused chat or folder as read."""
        current = self.get_focus()
        while current is not None:
            if isinstance(current, Gtk.ListBoxRow):
                folder_id = getattr(current, "_linuxgram_folder_id", None)
                if folder_id is not None:
                    self._mark_folder_as_read(int(folder_id))
                    return True
                item = getattr(current, "dialog", None)
                if item is not None:
                    self._context_menu_dialog = item
                    self._mark_read_advance_chat = True
                    self._on_mark_as_read(None, None)
                    return True
            current = current.get_parent()
        selected = self._chat_listbox.get_selected_row()
        if isinstance(selected, ChatRow):
            self._context_menu_dialog = selected.dialog
            self._mark_read_advance_chat = True
            self._on_mark_as_read(None, None)
        else:
            self._announcer.announce("Focus a chat or folder first")
        return True

    def _build_chat_context_menu_model(self, dialog: Any) -> Gio.Menu:
        """Build Telegram-style context actions for a dialog."""
        menu = Gio.Menu()
        entity = getattr(dialog, "entity", None)
        raw_dialog = getattr(dialog, "dialog", None)
        has_unread = bool(
            getattr(dialog, "unread_count", 0)
            or getattr(raw_dialog, "unread_mark", False)
        )
        if has_unread:
            menu.append(tr("Mark as read"), "win.mark-as-read")
        else:
            menu.append(tr("Mark as unread"), "win.mark-as-unread")

        if isinstance(entity, tl_types.User):
            menu.append(tr("View profile"), "win.view-chat-profile")

        menu.append(
            tr("Unpin from top" if getattr(dialog, "pinned", False) else "Pin to top"),
            "win.toggle-pin-dialog",
        )
        menu.append(
            tr("Unarchive" if self._is_dialog_archived(dialog) else "Archive"),
            "win.toggle-archive-dialog",
        )

        if self._folder_filters:
            folder_menu = Gio.Menu()
            for folder in self._folder_filters:
                folder_id = int(getattr(folder, "id", 0))
                if folder_id <= 1 or folder_id == self._selected_folder_id:
                    continue
                item = Gio.MenuItem.new(
                    tr(f"Move to {self._folder_title(folder)}"), None
                )
                item.set_action_and_target_value(
                    "win.move-chat-to-folder", GLib.Variant("i", folder_id)
                )
                folder_menu.append_item(item)
            if self._selected_folder_id > 1:
                item = Gio.MenuItem.new(tr("Remove from this folder"), None)
                item.set_action_and_target_value(
                    "win.move-chat-to-folder",
                    GLib.Variant("i", -int(self._selected_folder_id)),
                )
                folder_menu.append_item(item)
            if folder_menu.get_n_items():
                menu.append_submenu(tr("Move to folder"), folder_menu)

        if dialog.id in self._muted_chats:
            menu.append(tr("Unmute notifications"), "win.toggle-mute")
        else:
            menu.append(tr("Mute notifications"), "win.toggle-mute")

        is_group_or_channel = isinstance(entity, (tl_types.Chat, tl_types.Channel))
        if is_group_or_channel:
            menu.append(
                tr("Leave group" if isinstance(entity, tl_types.Chat) else "Leave channel"),
                "win.leave-chat",
            )
        elif isinstance(entity, tl_types.User):
            delete_submenu = Gio.Menu()
            delete_submenu.append(tr("Delete just for me"), "win.delete-chat-for-me")
            delete_submenu.append(tr("Delete for both"), "win.delete-chat-for-both")
            menu.append_submenu(tr("Delete chat"), delete_submenu)
        return menu

    def _show_chat_context_menu(self, row: Gtk.ListBoxRow) -> None:
        """Show context menu for a chat row."""
        if not hasattr(row, "dialog"):
            return

        # Store the target dialog for actions
        self._context_menu_dialog = row.dialog

        # Clean up previous popover if it exists
        if self._chat_context_menu is not None:
            self._chat_context_menu.unparent()

        # Create menu model with correct mute/unmute label
        menu_model = self._build_chat_context_menu_model(row.dialog)

        # Create new popover parented to this row
        self._chat_context_menu = Gtk.PopoverMenu.new_from_model(menu_model)
        self._chat_context_menu.set_parent(row)
        self._chat_context_menu.set_has_arrow(False)
        self._chat_context_menu.connect("closed", self._on_context_menu_closed)
        self._chat_context_menu.popup()

    def _on_context_menu_closed(self, popover: Gtk.PopoverMenu) -> None:
        """Handle context menu close."""
        # Don't clear _context_menu_dialog here - the action handlers
        # need it and they run after the menu closes. It gets cleared
        # when the next menu opens in _show_chat_context_menu.
        pass

    def _on_chat_context_menu_click(
        self, gesture: Gtk.GestureClick, n_press: int, x: float, y: float
    ) -> None:
        """Handle right-click on chat list."""
        row = self._chat_listbox.get_row_at_y(int(y))
        if row is not None:
            self._show_chat_context_menu(row)

    def _on_chat_context_menu_key(
        self, controller: Gtk.EventControllerKey, keyval: int, keycode: int, state: int
    ) -> bool:
        """Handle keyboard shortcuts for context menu (F10, Menu key)."""
        from gi.repository import Gdk

        if keyval in (Gdk.KEY_F10, Gdk.KEY_Menu):
            row = self._chat_listbox.get_selected_row()
            if row is not None:
                self._show_chat_context_menu(row)
                return True
        return False

    def _get_context_menu_target(self) -> Any:
        """Get the dialog that context menu actions should target.

        Returns the context menu target if set, otherwise the current dialog.
        """
        return self._context_menu_dialog or self._current_dialog

    def _setup_message_context_menu(self) -> None:
        """Set up context menu for message list items."""
        from gi.repository import Gdk

        # Track which message the context menu is targeting
        self._context_menu_message = None
        self._message_context_menu = None

        # Right-click gesture
        click_gesture = Gtk.GestureClick()
        click_gesture.set_button(Gdk.BUTTON_SECONDARY)
        click_gesture.connect("pressed", self._on_message_context_menu_click)
        self._messages_listbox.add_controller(click_gesture)

        # Keyboard controller for F10 and Menu key
        key_controller = Gtk.EventControllerKey()
        key_controller.connect("key-pressed", self._on_message_context_menu_key)
        self._messages_listbox.add_controller(key_controller)

    def _build_message_context_menu_model(self, message: Any) -> Gio.Menu:
        """Build context actions according to message content and peer type."""
        menu = Gio.Menu()
        menu.append(tr("Reply"), "win.reply-to-message")

        entity = getattr(self, "_context_menu_message_chat", None)
        protected_content = bool(
            getattr(message, "noforwards", False)
            or getattr(entity, "noforwards", False)
        )
        if not protected_content:
            if message.text:
                menu.append(tr("Copy text"), "win.copy-message-text")

            if entity is not None and (
                getattr(entity, "username", None)
                or isinstance(entity, tl_types.Channel)
            ):
                menu.append(tr("Copy message link"), "win.copy-message-link")

            menu.append(tr("Forward"), "win.forward-message")
            menu.append(tr("Save to Saved Messages"), "win.save-to-saved-messages")

            if getattr(message, "file", None) is not None:
                menu.append(tr("Save media as..."), "win.save-message-media")

        if isinstance(entity, (tl_types.Chat, tl_types.Channel)):
            menu.append(
                tr("Unpin message" if getattr(message, "pinned", False) else "Pin message"),
                "win.toggle-pin-message",
            )

        if not message.out and message.sender:
            menu.append(tr("View sender profile"), "win.view-sender-profile")

        if message.out and message.text:
            menu.append(tr("Edit"), "win.edit-message")

        can_delete_for_everyone = bool(message.out)
        if isinstance(entity, tl_types.User):
            can_delete_for_everyone = True
        elif isinstance(entity, (tl_types.Chat, tl_types.Channel)):
            rights = getattr(entity, "admin_rights", None)
            can_delete_for_everyone = can_delete_for_everyone or bool(
                getattr(entity, "creator", False)
                or getattr(rights, "delete_messages", False)
            )
        if can_delete_for_everyone:
            menu.append(tr("Delete for everyone"), "win.delete-message-for-all")
        menu.append(tr("Delete for me"), "win.delete-message-for-me")
        return menu

    def _show_message_context_menu(self, row: Gtk.ListBoxRow) -> None:
        """Show context menu for a message row."""
        if not hasattr(row, "message"):
            return

        # Store the target message for actions
        self._context_menu_message = row.message
        self._context_menu_message_chat = (
            self._current_dialog.entity if self._current_dialog else None
        )

        # Clean up previous popover if it exists
        if self._message_context_menu is not None:
            self._message_context_menu.unparent()

        # Create menu model
        menu_model = self._build_message_context_menu_model(row.message)

        # Create new popover parented to this row
        self._message_context_menu = Gtk.PopoverMenu.new_from_model(menu_model)
        self._message_context_menu.set_parent(row)
        self._message_context_menu.set_has_arrow(False)
        self._message_context_menu.popup()

    def _on_message_context_menu_click(
        self, gesture: Gtk.GestureClick, n_press: int, x: float, y: float
    ) -> None:
        """Handle right-click on message list."""
        row = self._messages_listbox.get_row_at_y(int(y))
        if row is not None:
            self._show_message_context_menu(row)

    def _on_message_context_menu_key(
        self, controller: Gtk.EventControllerKey, keyval: int, keycode: int, state: int
    ) -> bool:
        """Handle keyboard shortcuts for message context menu (F10, Menu key)."""
        from gi.repository import Gdk

        if keyval in (Gdk.KEY_F10, Gdk.KEY_Menu):
            row = self._messages_listbox.get_selected_row()
            if row is not None:
                self._show_message_context_menu(row)
                return True
        return False

    def _setup_shortcuts(self) -> None:
        """Register built-in shortcuts by physical XKB key position.

        GTK shortcut strings are resolved to keyvals, and keyvals change when
        the active keyboard layout changes. Gdk's keycode is the physical XKB
        key position, so Ctrl+N remains on the same physical key in every
        layout.
        """
        controller = Gtk.EventControllerKey()
        controller.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        controller.connect("key-pressed", self._on_builtin_shortcut_key_pressed)
        self.add_controller(controller)
        self._builtin_shortcut_controller = controller
        self._setup_custom_shortcuts()

    def _on_builtin_shortcut_key_pressed(
        self,
        controller: Gtk.EventControllerKey,
        keyval: int,
        keycode: int,
        state: int,
    ) -> bool:
        """Dispatch built-in shortcuts using physical keys, independent of layout."""
        modifiers = state & (
            Gdk.ModifierType.CONTROL_MASK
            | Gdk.ModifierType.ALT_MASK
            | Gdk.ModifierType.SHIFT_MASK
            | Gdk.ModifierType.SUPER_MASK
        )

        # XKB keycodes used by GDK on Linux (evdev keycode + 8).
        # Number row: 1..0 = 10..19; letters are their physical QWERTY positions.
        physical = {
            (19, int(Gdk.ModifierType.CONTROL_MASK)): lambda: self._on_folder_number_shortcut(0),
            (10, int(Gdk.ModifierType.CONTROL_MASK)): lambda: self._on_folder_number_shortcut(1),
            (11, int(Gdk.ModifierType.CONTROL_MASK)): lambda: self._on_folder_number_shortcut(2),
            (12, int(Gdk.ModifierType.CONTROL_MASK)): lambda: self._on_folder_number_shortcut(3),
            (13, int(Gdk.ModifierType.CONTROL_MASK)): lambda: self._on_folder_number_shortcut(4),
            (14, int(Gdk.ModifierType.CONTROL_MASK)): lambda: self._on_folder_number_shortcut(5),
            (15, int(Gdk.ModifierType.CONTROL_MASK)): lambda: self._on_folder_number_shortcut(6),
            (16, int(Gdk.ModifierType.CONTROL_MASK)): lambda: self._on_folder_number_shortcut(7),
            (17, int(Gdk.ModifierType.CONTROL_MASK)): lambda: self._on_folder_number_shortcut(8),
            (18, int(Gdk.ModifierType.CONTROL_MASK)): lambda: self._on_folder_number_shortcut(9),
            (10, int(Gdk.ModifierType.ALT_MASK)): self._on_focus_chat_list_shortcut,
            (13, int(Gdk.ModifierType.ALT_MASK)): self._on_focus_folder_list_shortcut,
            (11, int(Gdk.ModifierType.ALT_MASK)): lambda: self._navigate_to_message_shortcut("last"),
            (12, int(Gdk.ModifierType.ALT_MASK)): lambda: self._navigate_to_message_shortcut("unread"),
            (56, int(Gdk.ModifierType.ALT_MASK)): self._on_focus_bot_buttons_shortcut,
            (27, int(Gdk.ModifierType.ALT_MASK)): self._on_mark_read_shortcut,
            (40, int(Gdk.ModifierType.ALT_MASK)): self._on_toggle_message_editor_shortcut,
            (57, int(Gdk.ModifierType.CONTROL_MASK)): lambda: self._on_search_clicked(None) or True,
            (41, int(Gdk.ModifierType.CONTROL_MASK)): lambda: self._chat_filter.grab_focus() or True,
            (27, int(Gdk.ModifierType.CONTROL_MASK)): self._on_voice_recording_shortcut,
            (41, int(Gdk.ModifierType.ALT_MASK)): self._on_forward_messages_shortcut,
        }
        if keyval in (Gdk.KEY_Up, Gdk.KEY_Down) and modifiers == int(Gdk.ModifierType.CONTROL_MASK):
            if self._is_widget_inside(self.get_focus(), self._chat_listbox):
                return bool(self._navigate_unread_chat(-1 if keyval == Gdk.KEY_Up else 1))
        if keyval == Gdk.KEY_space and modifiers == int(Gdk.ModifierType.CONTROL_MASK):
            return bool(self._toggle_focused_message_selection())

        callback = physical.get((keycode, int(modifiers)))
        if callback is not None:
            return bool(callback())

        # Non-letter navigation keys do not depend on the active layout.
        if keyval == Gdk.KEY_Escape and not modifiers:
            return bool(self._on_escape())
        if keyval == Gdk.KEY_Page_Up and not modifiers:
            return bool(self._on_load_older_messages_shortcut())
        return False

    def _setup_custom_shortcuts(self) -> None:
        """Install configurable shortcuts in the key-event capture phase."""
        previous = getattr(self, "_custom_shortcut_controller", None)
        if previous is not None:
            self.remove_controller(previous)

        controller = Gtk.EventControllerKey()
        controller.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        controller.connect("key-pressed", self._on_custom_shortcut_key_pressed)
        self.add_controller(controller)
        self._custom_shortcut_controller = controller

    def _on_custom_shortcut_key_pressed(
        self,
        controller: Gtk.EventControllerKey,
        keyval: int,
        keycode: int,
        state: int,
    ) -> bool:
        """Dispatch configured shortcuts before child widgets handle the key."""
        modifiers = state & (
            Gdk.ModifierType.CONTROL_MASK
            | Gdk.ModifierType.ALT_MASK
            | Gdk.ModifierType.SHIFT_MASK
            | Gdk.ModifierType.SUPER_MASK
        )
        accelerator = Gtk.accelerator_name(keyval, modifiers)
        physical_accelerator = f"physical:{keycode}:{int(modifiers)}"
        # Compatibility for shortcuts recorded by older LinuxGram versions.
        # Gtk.accelerator_name() may have saved either a Latin or Cyrillic
        # keyval; both symbols are mapped to the same physical XKB position.
        russian_key_positions = {
            "Cyrillic_shorti": 24, "Cyrillic_tse": 25, "Cyrillic_u": 26,
            "Cyrillic_ka": 27, "Cyrillic_ie": 28, "Cyrillic_en": 29,
            "Cyrillic_ghe": 30, "Cyrillic_sha": 31, "Cyrillic_shcha": 32,
            "Cyrillic_ze": 33, "Cyrillic_ef": 38, "Cyrillic_yeru": 39,
            "Cyrillic_ve": 40, "Cyrillic_a": 41, "Cyrillic_pe": 42,
            "Cyrillic_er": 43, "Cyrillic_o": 44, "Cyrillic_el": 45,
            "Cyrillic_de": 46, "Cyrillic_ya": 52, "Cyrillic_che": 53,
            "Cyrillic_es": 54, "Cyrillic_em": 55, "Cyrillic_i": 56,
            "Cyrillic_te": 57, "Cyrillic_softsign": 58,
        }
        latin_key_positions = {
            "q": 24, "w": 25, "e": 26, "r": 27, "t": 28, "y": 29,
            "u": 30, "i": 31, "o": 32, "p": 33, "a": 38, "s": 39,
            "d": 40, "f": 41, "g": 42, "h": 43, "j": 44, "k": 45,
            "l": 46, "z": 52, "x": 53, "c": 54, "v": 55, "b": 56,
            "n": 57, "m": 58,
        }

        def legacy_binding_matches(configured: str) -> bool:
            if configured.startswith("physical:"):
                return configured == physical_accelerator
            parsed, configured_keyval, configured_modifiers = Gtk.accelerator_parse(
                configured
            )
            if not parsed or configured_modifiers != modifiers:
                return configured == accelerator
            key_name = Gdk.keyval_name(configured_keyval) or ""
            physical_key = latin_key_positions.get(key_name.lower())
            if physical_key is None:
                physical_key = next(
                    (
                        position for name, position in russian_key_positions.items()
                        if name.lower() == key_name.lower()
                    ),
                    None,
                )
            if physical_key is not None:
                return physical_key == keycode
            return configured == accelerator

        callbacks = {
            "announce_message_datetime": self._on_announce_message_datetime_shortcut,
            "cancel_voice_recording": self._on_cancel_voice_recording_shortcut,
            "copy_message_text": self._on_copy_message_text_shortcut,
            "show_message_text": self._on_show_message_text_shortcut,
            "media_play": self._on_media_play_shortcut,
            "media_toggle": self._on_media_space_shortcut,
            "media_seek_backward": lambda *args: self._on_media_seek_shortcut(-5),
            "media_seek_forward": lambda *args: self._on_media_seek_shortcut(5),
            "media_speed": self._on_media_speed_shortcut,
            "announce_chat_status": self._on_announce_chat_status_shortcut,
            "toggle_chat_status_announcements": self._on_toggle_chat_status_announcements_shortcut,
            "show_forum_topics": self._on_show_forum_topics_shortcut,
        }
        for name, callback in callbacks.items():
            configured = self._config.shortcut_bindings.get(name, "")
            if configured and legacy_binding_matches(configured):
                logger.debug(
                    "Keyboard shortcut activated: %s (%s)",
                    name,
                    configured,
                )
                return bool(callback())
        return False

    def _get_media_shortcut_row(self, *, require_row_focus: bool = False) -> MessageRow | None:
        """Return the focused message row, without falling back to an unrelated selection."""
        focus = self.get_focus()
        if not self._is_widget_inside(focus, self._messages_listbox):
            return None
        row = self._get_focused_message_row(focus)
        if not isinstance(row, MessageRow):
            return None
        if require_row_focus and focus is not row:
            return None
        return row

    def _get_text_shortcut_row(self) -> MessageRow | None:
        """Return the message row that currently contains keyboard focus."""
        return self._get_media_shortcut_row()

    def _on_copy_message_text_shortcut(self, *args) -> bool:
        """Copy the selected messages or focused message text."""
        selected = self._get_selected_messages()
        if selected and self._is_widget_inside(self.get_focus(), self._messages_listbox):
            self._copy_messages_text(selected)
            return True
        row = self._get_text_shortcut_row()
        if row is None:
            return False

        message_text = row._get_raw_message_text()
        if not message_text.strip():
            self._announcer.announce("Has no text")
            return True

        display = Gdk.Display.get_default()
        if display is None:
            self._announcer.announce("Could not access the clipboard")
            return True

        display.get_clipboard().set(message_text)
        self._announcer.announce("Message text copied")
        return True

    def _on_show_message_text_shortcut(self, *args) -> bool:
        """Open a separate, screen-reader-friendly window with message text."""
        row = self._get_text_shortcut_row()
        if row is None:
            return False

        message_text = row._get_raw_message_text()
        if not message_text.strip():
            self._announcer.announce("Has no text")
            return True

        dialog = Gtk.Window(
            title=tr("Message text"),
            transient_for=self,
            modal=True,
            default_width=650,
            default_height=450,
        )
        dialog.update_property(
            [Gtk.AccessibleProperty.LABEL],
            [tr("Message text")],
        )

        content = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL,
            spacing=8,
        )
        content.set_margin_start(12)
        content.set_margin_end(12)
        content.set_margin_top(12)
        content.set_margin_bottom(12)

        text_view = Gtk.TextView()
        text_view.get_buffer().set_text(message_text)
        text_view.set_editable(False)
        text_view.set_cursor_visible(True)
        text_view.set_wrap_mode(Gtk.WrapMode.WORD_CHAR)
        text_view.get_buffer().place_cursor(text_view.get_buffer().get_start_iter())
        text_view.set_monospace(False)
        text_view.update_property(
            [Gtk.AccessibleProperty.LABEL],
            [tr("Full text of the focused message")],
        )

        scrolled = Gtk.ScrolledWindow()
        scrolled.set_hexpand(True)
        scrolled.set_vexpand(True)
        scrolled.set_child(text_view)
        content.append(scrolled)

        close_button = Gtk.Button(label=tr("Close"))
        close_button.set_halign(Gtk.Align.END)
        close_button.connect("clicked", lambda _button: dialog.close())
        content.append(close_button)

        dialog.set_child(content)

        escape_controller = Gtk.EventControllerKey()
        escape_controller.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)

        def close_on_escape(_controller, keyval, _keycode, _state):
            if keyval == Gdk.KEY_Escape:
                dialog.close()
                return True
            return False

        escape_controller.connect("key-pressed", close_on_escape)
        dialog.add_controller(escape_controller)
        dialog.present()

        def focus_text_view():
            text_view.grab_focus()
            return GLib.SOURCE_REMOVE

        GLib.idle_add(focus_text_view)
        return True

    def _on_media_play_shortcut(self, *args) -> bool:
        row = self._get_media_shortcut_row()
        return row.toggle_media_playback() if row else False

    def _on_media_space_shortcut(self, *args) -> bool:
        row = self._get_media_shortcut_row(require_row_focus=True)
        if row is None:
            return False
        if isinstance(row._media_widget, VoicePlayerWidget):
            return row.toggle_media_playback()
        return True

    def _on_media_seek_shortcut(self, seconds: float) -> bool:
        row = self._get_media_shortcut_row()
        return row.seek_media_by(seconds) if row else False

    def _on_media_speed_shortcut(self, *args) -> bool:
        row = self._get_media_shortcut_row()
        if row is None or not isinstance(row._media_widget, VoicePlayerWidget):
            return False
        if row.cycle_media_speed():
            return True
        self._announcer.announce("Start audio playback before changing its speed")
        return True

    def _on_announce_message_datetime_shortcut(self, *args) -> bool:
        """Announce the focused message's local date, time, and edit status."""
        row = self._get_text_shortcut_row()
        if row is None:
            self._announcer.announce("Focus a message first")
            return True

        message = row.message
        message_date = getattr(message, "date", None)
        if message_date is None:
            self._announcer.announce("Message date is unavailable")
            return True

        date_text = to_local_datetime(message_date).strftime("%d.%m.%Y, %H:%M")
        if getattr(message, "edit_date", None) is not None:
            date_text = f"{date_text}, {tr('Edited')}"
        self._announcer.announce(date_text)
        return True

    def _on_announce_chat_status_shortcut(self, *args) -> bool:
        if not self._current_dialog:
            self._announcer.announce("No chat selected")
            return True

        dialog = self._current_dialog
        name = dialog.name or "Chat"
        entity = getattr(dialog, "entity", None)
        from telethon.tl.types import User

        if isinstance(entity, User):
            if getattr(entity, "bot", False):
                status = "bot"
            else:
                status = self._client.format_user_status(entity)
        else:
            status = "group or channel"

        chat_id = getattr(dialog, "id", None)
        activities = self._typing_activity_state.get(chat_id, {})
        now = time.monotonic()
        active = {
            user_id: value
            for user_id, value in activities.items()
            if value[2] > now
        }
        activity = self._format_typing_summary(active)
        announcement = f"{name}. {status}"
        if activity:
            announcement = f"{announcement}. {activity}"
        self._announcer.announce(announcement)
        return True

    def _on_toggle_chat_status_announcements_shortcut(self, *args) -> bool:
        enabled = not self._config.typing_announcements_enabled
        self._config.typing_announcements_enabled = enabled
        self._config.save()
        self._announcer.announce(
            "Automatic chat status announcements enabled"
            if enabled
            else "Automatic chat status announcements disabled"
        )
        return True

    def _remember_current_chat_user_status(self) -> None:
        dialog = self._current_dialog
        if not dialog:
            return
        from telethon.tl.types import User

        entity = getattr(dialog, "entity", None)
        if isinstance(entity, User) and not getattr(entity, "bot", False):
            self._last_chat_user_status[dialog.id] = self._client.format_user_status(entity)

    def _navigate_unread_chat(self, direction: int) -> bool:
        """Move focus to the previous or next unread conversation."""
        rows = []
        child = self._chat_listbox.get_first_child()
        while child is not None:
            if isinstance(child, ChatRow) and child.get_visible():
                rows.append(child)
            child = child.get_next_sibling()
        if not rows:
            self._announcer.announce("No chats in this folder")
            return True

        focus = self.get_focus()
        current = self._chat_listbox.get_selected_row()
        if not isinstance(current, ChatRow) or current not in rows:
            current = None
            node = focus
            while node is not None and node is not self._chat_listbox:
                if isinstance(node, ChatRow):
                    current = node
                    break
                node = node.get_parent()
        index = rows.index(current) if current in rows else (-1 if direction > 0 else 0)
        for step in range(1, len(rows)):
            candidate = rows[(index + direction * step) % len(rows)]
            if self._dialog_has_unread_state(candidate.dialog):
                self._chat_listbox.select_row(candidate)
                candidate.grab_focus()
                self._announcer.announce(
                    f"{candidate.dialog.name}, unread chat"
                )
                return True
        self._announcer.announce("No unread chats in this folder")
        return True

    def _on_focus_chat_list_shortcut(self, *args) -> bool:
        """Move keyboard focus to the conversations list."""
        if self._messages_loading or self._initial_focus_pending:
            self._pending_message_navigation = "chat_list"
        else:
            selected = self._chat_listbox.get_selected_row()
            if selected is None:
                selected = self._chat_listbox.get_row_at_index(0)
                if selected is not None:
                    self._chat_listbox.select_row(selected)
            if selected is not None:
                selected.grab_focus()
            else:
                self._chat_listbox.grab_focus()
        return True

    def _navigate_to_message_shortcut(self, target: str) -> bool:
        """Navigate to the latest or first unread message in the current chat."""
        if not self._current_dialog:
            self._announcer.announce("No chat selected")
            return True
        if self._topics_scrolled.get_visible():
            self._announcer.announce("Select a topic before navigating messages")
            return True

        if self._messages_loading or self._initial_focus_pending:
            # The initial history request and its deferred focus restoration
            # are asynchronous. Preserve the most recent navigation request.
            self._pending_message_navigation = target
            return True

        if target == "last":
            row = self._messages_listbox.get_last_child()
            if row is None:
                self._announcer.announce("No messages in this chat")
                return True
            self._focus_message_row(row)
        else:
            # The first unread message may be older than the initially loaded
            # page. Search backwards through history until it is found.
            run_async(self._navigate_to_first_unread_message())
        return True

    def _is_widget_inside(self, widget: Gtk.Widget | None, ancestor: Gtk.Widget) -> bool:
        """Return whether widget is ancestor or one of its descendants."""
        current = widget
        while current is not None:
            if current is ancestor:
                return True
            current = current.get_parent()
        return False

    def _get_focused_message_row(self, focus: Gtk.Widget | None) -> MessageRow | None:
        """Find the message row containing the currently focused widget."""
        current = focus
        while current is not None and current is not self._messages_listbox:
            if isinstance(current, MessageRow):
                return current
            current = current.get_parent()
        return self._messages_listbox.get_selected_row()

    def _on_focus_bot_buttons_shortcut(self, *args) -> bool:
        """Focus the inline keyboard belonging to the current message."""
        focus = self.get_focus()
        row = self._get_focused_message_row(focus)
        if row is None:
            self._announcer.announce("Focus a message with bot buttons first")
            return True

        if row._inline_buttons_widget is None or not row._inline_buttons_widget._buttons:
            self._announcer.announce("This message has no bot buttons")
        elif not row.focus_first_inline_button():
            self._announcer.announce("Could not move focus to the bot buttons")
        return True

    def _on_toggle_message_editor_shortcut(self, *args) -> bool:
        """Toggle focus between the compose editor and the message list."""
        if not self._current_dialog or not self._chat_view.get_visible():
            return True
        if not self._compose_box.get_visible():
            self._messages_listbox.grab_focus()
            return True

        focus = self.get_focus()
        in_message_list = self._is_widget_inside(focus, self._messages_listbox)
        in_message_entry = self._is_widget_inside(focus, self._message_entry)

        if in_message_list:
            row = self._get_focused_message_row(focus)
            if isinstance(row, MessageRow):
                self._message_entry_return_row = row
                self._message_entry_return_session_token = self._chat_session_token
            else:
                self._message_entry_return_row = None
                self._message_entry_return_session_token = self._chat_session_token

            self._message_entry.grab_focus()
            return True

        if in_message_entry:
            row = self._message_entry_return_row
            session_token = self._message_entry_return_session_token

            if (
                row is None
                or session_token != self._chat_session_token
                or row.get_parent() is not self._messages_listbox
            ):
                selected_row = self._messages_listbox.get_selected_row()
                row = (
                    selected_row
                    if isinstance(selected_row, MessageRow)
                    else self._messages_listbox.get_last_child()
                )

            if isinstance(row, MessageRow):
                self._message_entry_return_row = row
                self._message_entry_return_session_token = self._chat_session_token
                self._focus_message_row(row)
            else:
                self._announcer.announce("No messages in this chat")
            return True

        # The shortcut is global while a chat is open: from any other
        # widget, move to the compose editor without requiring a saved row.
        self._message_entry.grab_focus()
        return True

    def _find_first_unread_message_row(self, topic: Any = None) -> MessageRow | None:
        """Return the oldest loaded incoming message that is still unread."""
        topic = topic or self._current_topic
        read_max_id = int(
            getattr(topic, "read_inbox_max_id", 0)
            or self._chat_read_inbox_max_id
            or 0
        )
        for row in sorted(
            self._message_rows.values(),
            key=lambda item: getattr(item.message, "id", 0),
        ):
            message = row.message
            message_id = getattr(message, "id", 0) or 0
            if message_id > read_max_id and not getattr(message, "out", False):
                return row
        return None

    async def _navigate_to_first_unread_message(
        self, *, fallback_to_last: bool = False
    ) -> None:
        """Load older history as needed and focus the first unread message."""
        dialog = self._current_dialog
        if dialog is None:
            return

        session_token = self._chat_session_token
        chat_id = dialog.id
        row = self._find_first_unread_message_row(self._current_topic)

        while (
            row is None
            and not self._history_exhausted
            and self._oldest_loaded_message_id is not None
        ):
            reply_to_id = (
                int(getattr(self._current_topic, "id", 0))
                if self._current_topic is not None else None
            )
            logger.debug(
                "Loading older history for unread navigation: chat_id=%s "
                "limit=%s offset_id=%s reply_to=%s",
                chat_id,
                self._config.max_messages_to_load,
                self._oldest_loaded_message_id,
                reply_to_id,
            )
            try:
                messages = await self._client.get_messages(
                    dialog.entity,
                    limit=self._config.max_messages_to_load,
                    offset_id=self._oldest_loaded_message_id,
                    reply_to=reply_to_id,
                )
            except Exception:
                logger.exception("Could not load older messages for unread navigation")
                self._announcer.announce_error(
                    "Could not load older messages to find the first unread message"
                )
                return

            if (
                self._chat_session_token != session_token
                or self._current_dialog is None
                or self._current_dialog.id != chat_id
            ):
                return

            if not messages:
                self._history_exhausted = True
                break

            message_ids = [
                message.id for message in messages
                if getattr(message, "id", None)
            ]
            if message_ids:
                new_oldest_id = min(message_ids)
                if new_oldest_id >= self._oldest_loaded_message_id:
                    # Avoid an endless loop if the API returns a duplicate page.
                    self._history_exhausted = True
                else:
                    self._oldest_loaded_message_id = new_oldest_id

            if len(messages) < self._config.max_messages_to_load:
                self._history_exhausted = True

            insert_index = 0
            older_messages = [message for message in reversed(messages) if message.text or message.media]
            for album_messages in group_consecutive_album_messages(older_messages):
                if any(item.id in self._message_rows for item in album_messages if getattr(item, "id", None)):
                    continue
                row_to_add = MessageRow(
                    album_messages[0], self._media_manager, self._client,
                    grouped_messages=album_messages, config=self._config,
                )
                self._messages_listbox.insert(row_to_add, insert_index)
                self._track_message_row(row_to_add, album_messages[0])
                insert_index += 1

            row = self._find_first_unread_message_row(self._current_topic)

        if (
            self._chat_session_token != session_token
            or self._current_dialog is None
            or self._current_dialog.id != chat_id
        ):
            return

        if row is None:
            if fallback_to_last:
                last_row = self._messages_listbox.get_last_child()
                if isinstance(last_row, MessageRow):
                    self._focus_message_row(last_row)
                    return
                self._messages_listbox.grab_focus()
                return
            self._announcer.announce(tr("No unread messages in this chat"))
            return

        self._focus_message_row(row)

    def _focus_message_row(self, row: MessageRow) -> None:
        """Select, scroll to, and focus a message row."""
        self._messages_listbox.select_row(row)

        # Keep the focused row visible in the messages scroller.
        adjustment = self._messages_scrolled.get_vadjustment()
        allocation = row.get_allocation()
        current_value = adjustment.get_value()
        page_size = adjustment.get_page_size()
        target_value = current_value
        if allocation.y < current_value:
            target_value = allocation.y
        elif allocation.y + allocation.height > current_value + page_size:
            target_value = allocation.y + allocation.height - page_size

        max_value = max(
            adjustment.get_lower(),
            adjustment.get_upper() - page_size,
        )
        adjustment.set_value(
            max(adjustment.get_lower(), min(target_value, max_value))
        )
        row.grab_focus()

    def _setup_event_handlers(self) -> None:
        """Set up Telegram event handlers."""
        self._client.on_new_message(self._on_new_message_event)
        self._client.on_message_edited(self._on_message_edited_event)
        self._client.on_message_read(self._on_message_read_event)
        self._client.on_user_update(self._on_user_update_event)

    def _on_escape(self, *args) -> bool:
        """Handle Escape key, clearing message selection before leaving a chat."""
        if self._voice_recorder.is_recording:
            self._voice_recorder.cancel_recording()
            return True

        if (
            self._chat_view.get_visible()
            and self._current_dialog
            and self._selected_message_ids
        ):
            selected_count = len(self._selected_message_ids)
            self._clear_selected_messages()
            self._announcer.announce(
                f"Selection cleared. {selected_count} message(s) deselected"
            )
            return True

        if self._chat_view.get_visible() and self._active_hashtag_filter:
            hashtag = self._active_hashtag_filter
            self._active_hashtag_filter = None
            self._hashtag_search_generation += 1
            self._pending_message_navigation = "last"
            run_async(self._load_messages())
            self._announcer.announce(f"Поиск по хештегу {hashtag} сброшен")
            return True

        if self._chat_filter.has_focus() and self._chat_filter.get_text():
            self._chat_filter.set_text("")
            self._chat_listbox.grab_focus()
            return True

        if self._chat_view.get_visible() and self._current_dialog:
            if self._current_topic is not None:
                self._on_back_to_topics(None)
                self._announcer.announce("Forum topics")
                return True
            self._close_current_chat()
            self._chat_listbox.grab_focus()
            self._announcer.announce("Closed chat")
            return True

        if self._chat_filter.has_focus():
            self._chat_listbox.grab_focus()

        return True

    def _on_cancel_voice_recording_shortcut(self, *args) -> bool:
        """Cancel an active or reviewed voice recording without sending it."""
        if not self._voice_recorder.is_recording and not self._voice_recorder.is_in_review:
            self._announcer.announce("Нет активной записи голосового сообщения")
            return True
        self._voice_recorder.cancel_recording()
        return True

    def _on_voice_recording_shortcut(self, *args) -> bool:
        """Handle Ctrl+R for voice recording in any keyboard layout."""
        if not self._current_dialog:
            self._announcer.announce("No chat selected")
            return True
        if not self._compose_box.get_visible():
            self._announcer.announce("Voice messages are not available in this channel")
            return True

        handled = self._voice_recorder.toggle_recording_shortcut()
        if handled and self._voice_recorder.is_in_review:
            self._announcer.announce("Voice recording ready to review")
        elif handled and self._voice_recorder.is_recording:
            self._announcer.announce("Recording voice message")
        return handled

    def _on_load_older_messages_shortcut(self, *args) -> bool:
        """Handle the Page Up shortcut for loading older messages."""
        if (
            not self._current_dialog
            or self._loading_older_messages
            or not self._messages_scrolled.get_visible()
        ):
            return False

        run_async(self._load_older_messages())
        return True

    def _on_load_older_messages_clicked(self, button: Gtk.Button) -> None:
        """Load older messages for the current chat."""
        if not self._current_dialog or self._loading_older_messages:
            return
        run_async(self._load_older_messages())

    def _update_load_older_button_state(self) -> None:
        """Update the load-older button label and sensitivity."""
        if self._loading_older_messages:
            self._load_older_button.set_label(tr("Loading older messages..."))
            self._load_older_button.set_sensitive(False)
            return

        self._load_older_button.set_label(tr("Load older messages"))
        has_chat = self._current_dialog is not None
        can_load_more = has_chat and self._oldest_loaded_message_id is not None and not self._history_exhausted
        self._load_older_button.set_sensitive(bool(can_load_more))

    def _on_message_hashtag_activated(self, row: MessageRow, hashtag: str) -> None:
        """Search the current conversation for messages containing a hashtag."""
        if not self._current_dialog:
            self._announcer.announce("Сначала откройте канал")
            return
        chat = self._current_dialog.entity
        session_token = self._chat_session_token
        self._active_hashtag_filter = hashtag
        self._hashtag_search_generation += 1
        search_generation = self._hashtag_search_generation
        self._announcer.announce(f"Поиск по хештегу {hashtag}")

        def show_results(messages: list[Any]) -> None:
            if (
                session_token != self._chat_session_token
                or search_generation != self._hashtag_search_generation
                or self._current_dialog is None
            ):
                return
            while True:
                old_row = self._messages_listbox.get_first_child()
                if old_row is None:
                    break
                self._messages_listbox.remove(old_row)
            self._message_rows.clear()
            for message in reversed(messages):
                if message.text or message.media:
                    result_row = MessageRow(message, self._media_manager, self._client, config=self._config)
                    self._messages_listbox.append(result_row)
                    self._track_message_row(result_row, message)
            self._messages_listbox.update_property(
                [Gtk.AccessibleProperty.LABEL],
                [tr(f"Результаты поиска по хештегу {hashtag} в {self._current_dialog.name}")],
            )
            self._oldest_loaded_message_id = None
            self._history_exhausted = True
            self._update_load_older_button_state()
            first = self._messages_listbox.get_row_at_index(0)
            if first is not None:
                self._focus_message_row(first)
            else:
                self._messages_listbox.grab_focus()
                self._announcer.announce(f"По хештегу {hashtag} ничего не найдено")
            if messages:
                self._announcer.announce(f"Найдено сообщений: {len(messages)}")

        create_task_with_callback(
            self._client.search_messages(chat, hashtag, limit=self._config.max_messages_to_load),
            show_results,
            lambda error: self._announcer.announce(f"Ошибка поиска хештега: {error}"),
        )

    def _track_message_row(self, row: MessageRow, message: Any) -> None:
        """Track every Telegram message represented by a visible history row."""
        if not getattr(row, "_linuxgram_tracked", False):
            row.connect("hashtag-activated", self._on_message_hashtag_activated)
            row._linuxgram_tracked = True
        for album_message in getattr(row, "messages", [message]):
            message_id = getattr(album_message, "id", None)
            if message_id:
                self._message_rows[message_id] = row

    # =========================================================================
    # Dialog Loading
    # =========================================================================

    async def load_dialogs(self) -> None:
        """Load dialogs and the user's Telegram folders."""
        import time

        logger.info("Loading dialogs...")
        self._all_dialogs = await self._client.get_dialogs(limit=None)
        self._archived_dialog_ids = {
            int(dialog.id) for dialog in self._all_dialogs
            if self._is_dialog_archived(dialog)
        }
        self._folder_filters = await self._client.get_dialog_filters()
        logger.info(
            "Loaded %d archived dialogs out of %d",
            len(self._archived_dialog_ids), len(self._all_dialogs),
        )
        self._muted_chats.clear()

        current_time = time.time()
        for dialog in self._all_dialogs:
            try:
                notify_settings = dialog.dialog.notify_settings
                if notify_settings and notify_settings.mute_until:
                    mute_until = notify_settings.mute_until
                    if hasattr(mute_until, "timestamp"):
                        mute_until = mute_until.timestamp()
                    if mute_until > current_time:
                        self._muted_chats.add(dialog.id)
            except (AttributeError, TypeError):
                pass

        self._build_folder_rows()
        self._render_dialog_list()
        logger.info(
            "Loaded %d dialogs and %d folders",
            len(self._all_dialogs),
            len(self._folder_filters),
        )
        if self._chat_listbox.get_first_child() is not None:
            self._announcer.announce("done")

    def _folder_title(self, folder: Any) -> str:
        title = getattr(folder, "title", "")
        if hasattr(title, "text"):
            title = title.text
        return str(title) if title else tr("Folder")

    def _build_folder_rows(self) -> None:
        while True:
            row = self._folder_listbox.get_first_child()
            if row is None:
                break
            self._folder_listbox.remove(row)
        self._folder_rows.clear()

        folders: list[tuple[int, str, Any]] = [(0, tr("All chats"), None)]
        folders.extend(
            (int(folder.id), self._folder_title(folder), folder)
            for folder in self._folder_filters
            if hasattr(folder, "id")
        )
        folders.append((1, tr("Archive"), None))

        for folder_id, title, folder in folders:
            row = Gtk.ListBoxRow()
            label = Gtk.Label()
            label.set_xalign(0)
            label.set_margin_start(12)
            label.set_margin_end(12)
            label.set_margin_top(8)
            label.set_margin_bottom(8)
            row._linuxgram_folder_id = folder_id
            row._linuxgram_folder = folder
            row._linuxgram_folder_label = label
            row.set_child(label)
            row.update_property(
                [Gtk.AccessibleProperty.LABEL],
                [tr(f"{title}, 0 unread chats")],
            )
            self._folder_listbox.append(row)
            self._folder_rows[folder_id] = row

        selected_folder = self._folder_rows.get(self._selected_folder_id)
        if selected_folder is not None:
            self._folder_listbox.select_row(selected_folder)
        self._update_folder_counts()

    @staticmethod
    def _dialog_folder_id(dialog: Any) -> int | None:
        """Return the explicit Telegram folder ID when it is available."""
        raw_dialog = getattr(dialog, "dialog", None)
        folder_id = getattr(raw_dialog, "folder_id", None)
        if folder_id is None:
            folder_id = getattr(dialog, "folder_id", None)
        return int(folder_id) if folder_id is not None else None

    def _is_dialog_archived(self, dialog: Any) -> bool:
        """Return archive membership, including cached membership for partial updates."""
        folder_id = self._dialog_folder_id(dialog)
        if folder_id is not None:
            return folder_id == 1

        # Telethon's convenience property is useful when the underlying TL
        # Dialog does not expose folder_id, but it may be absent on update stubs.
        archived = getattr(dialog, "archived", None)
        if archived:
            return True

        dialog_id = getattr(dialog, "id", None)
        return dialog_id is not None and int(dialog_id) in self._archived_dialog_ids

    def _dialog_matches_folder(self, dialog: Any, folder_id: int, folder: Any) -> bool:
        """Apply Telegram dialog-filter rules to a loaded dialog."""
        is_archived = self._is_dialog_archived(dialog)
        if folder_id == 0:
            return not is_archived
        if folder_id == 1:
            return is_archived
        if folder is None:
            return False

        entity = getattr(dialog, "entity", None)
        try:
            peer_id = tl_utils.get_peer_id(entity)
        except (TypeError, ValueError):
            peer_id = None

        included = set()
        excluded = set()
        pinned = set()
        for peer in getattr(folder, "include_peers", []) or []:
            try:
                included.add(tl_utils.get_peer_id(peer))
            except (TypeError, ValueError):
                pass
        for peer in getattr(folder, "exclude_peers", []) or []:
            try:
                excluded.add(tl_utils.get_peer_id(peer))
            except (TypeError, ValueError):
                pass
        for peer in getattr(folder, "pinned_peers", []) or []:
            try:
                pinned.add(tl_utils.get_peer_id(peer))
            except (TypeError, ValueError):
                pass

        if peer_id in excluded:
            return False
        if getattr(folder, "exclude_archived", False) and is_archived:
            return False
        if getattr(folder, "exclude_muted", False) and dialog.id in self._muted_chats:
            return False
        if getattr(folder, "exclude_read", False) and not getattr(dialog, "unread_count", 0):
            return False

        if peer_id in included or peer_id in pinned:
            return True

        from telethon.tl.types import User, Chat, Channel

        is_user = isinstance(entity, User)
        is_bot = bool(getattr(entity, "bot", False))
        is_contact = bool(getattr(entity, "contact", False))
        is_group = isinstance(entity, Chat) or (
            isinstance(entity, Channel) and bool(getattr(entity, "megagroup", False))
        )
        is_broadcast = isinstance(entity, Channel) and bool(getattr(entity, "broadcast", False))

        categories = []
        if is_user and is_contact and not is_bot and getattr(folder, "contacts", False):
            categories.append(True)
        if is_user and not is_contact and not is_bot and getattr(folder, "non_contacts", False):
            categories.append(True)
        if is_group and getattr(folder, "groups", False):
            categories.append(True)
        if is_broadcast and getattr(folder, "broadcasts", False):
            categories.append(True)
        if is_bot and getattr(folder, "bots", False):
            categories.append(True)

        return bool(categories)

    def _get_dialogs_for_folder(self, folder_id: int) -> list[Any]:
        folder = next(
            (item for item in self._folder_filters if getattr(item, "id", None) == folder_id),
            None,
        )
        if folder_id not in (0, 1) and folder is None:
            return []
        dialogs = [
            dialog for dialog in self._all_dialogs
            if self._dialog_matches_folder(dialog, folder_id, folder)
        ]
        if folder is not None:
            pinned_order = {}
            for index, peer in enumerate(getattr(folder, "pinned_peers", []) or []):
                try:
                    pinned_order[tl_utils.get_peer_id(peer)] = index
                except (TypeError, ValueError):
                    pass
            if pinned_order:
                dialogs.sort(
                    key=lambda item: (
                        0 if self._dialog_peer_id(item) in pinned_order else 1,
                        pinned_order.get(self._dialog_peer_id(item), 0),
                    )
                )
        return dialogs

    @staticmethod
    def _dialog_peer_id(dialog: Any) -> int | None:
        try:
            return tl_utils.get_peer_id(dialog.entity)
        except (AttributeError, TypeError, ValueError):
            return None

    def _update_folder_counts(self) -> None:
        for folder_id, row in self._folder_rows.items():
            title = tr("All chats") if folder_id == 0 else (
                tr("Archive") if folder_id == 1 else self._folder_title(row._linuxgram_folder)
            )
            dialogs = self._get_dialogs_for_folder(folder_id)
            unread_chats = sum(1 for dialog in dialogs if self._dialog_has_unread_state(dialog))
            label_text = tr(f"{title}, {unread_chats} unread chats")
            row._linuxgram_folder_label.set_label(
                tr(f"{title} ({unread_chats})") if unread_chats else title
            )
            row.update_property([Gtk.AccessibleProperty.LABEL], [label_text])

    def _ensure_dialog_row(self, dialog: Any) -> ChatRow:
        """Create a chat row at its current position if it has not been rendered."""
        dialog_id = int(dialog.id)
        existing = self._dialog_rows.get(dialog_id)
        if existing is not None:
            return existing

        dialog_index = next(
            (
                index for index, item in enumerate(self._dialogs)
                if getattr(item, "id", None) == dialog_id
            ),
            len(self._dialogs),
        )
        insert_index = sum(
            1
            for item in self._dialogs[:dialog_index]
            if getattr(item, "id", None) in self._dialog_rows
        )

        row = ChatRow(
            dialog,
            muted=dialog_id in self._muted_chats,
            client=self._client,
        )
        filter_text = self._chat_filter.get_text().lower().strip()
        if filter_text:
            row.set_visible(filter_text in (dialog.name or "").lower())
        self._chat_listbox.insert(row, insert_index)
        self._dialog_rows[dialog_id] = row
        return row

    def _render_dialog_list(self) -> None:
        """Rebuild the chat list in small batches to keep GTK responsive."""
        self._dialog_render_generation += 1
        generation = self._dialog_render_generation
        self._dialogs = self._get_dialogs_for_folder(self._selected_folder_id)

        while True:
            row = self._chat_listbox.get_first_child()
            if row is None:
                break
            self._chat_listbox.remove(row)
        self._dialog_rows.clear()

        offset = 0
        batch_size = 6

        def render_batch() -> bool:
            nonlocal offset
            if generation != self._dialog_render_generation:
                return False

            batch = self._dialogs[offset : offset + batch_size]
            for dialog in batch:
                self._ensure_dialog_row(dialog)

            offset += len(batch)
            if offset < len(self._dialogs):
                GLib.idle_add(render_batch)
            else:
                self._update_folder_counts()
            return False

        # Render the first few rows immediately so callers that focus the
        # first chat after a folder switch still have a real row to focus.
        render_batch()

    def _on_folder_number_shortcut(self, key: int) -> bool:
        """Switch directly to a folder using Ctrl+number shortcuts."""
        if key == 0:
            saved_dialog = next(
                (
                    dialog for dialog in self._all_dialogs
                    if (
                        getattr(getattr(dialog, "entity", None), "is_self", False)
                        or getattr(getattr(dialog, "entity", None), "self", False)
                        or (getattr(dialog, "name", "") or "").lower()
                        in ("saved messages", "избранное")
                    )
                ),
                None,
            )
            if saved_dialog is None:
                self._announcer.announce("Saved Messages not found")
                return True

            row = self._dialog_rows.get(saved_dialog.id)
            if row is None:
                # Saved Messages may be hidden by the currently selected folder.
                self._selected_folder_id = 0
                self._render_dialog_list()
                row = self._ensure_dialog_row(saved_dialog)
            if row is not None:
                self._folder_listbox.set_visible(True)
                self._chat_filter.set_visible(True)
                self._chat_listbox.set_visible(True)
                self._chat_listbox.select_row(row)
                self._on_chat_activated(self._chat_listbox, row)
            else:
                self._announcer.announce("Saved Messages not found in chat list")
            return True

        if key == 1:
            folder_id = 0
        elif key == 9:
            folder_id = 1
        else:
            folder_index = key - 2
            custom_folders = [
                folder for folder in self._folder_filters
                if hasattr(folder, "id") and int(folder.id) not in (0, 1)
            ]
            if folder_index >= len(custom_folders):
                self._announcer.announce(f"Folder shortcut Ctrl+{key} is not assigned")
                return True
            folder_id = int(custom_folders[folder_index].id)

        self._switch_to_folder(folder_id)
        return True

    def _switch_to_folder(self, folder_id: int) -> None:
        """Display a folder and focus its first chat without opening it."""
        self._selected_folder_id = folder_id
        self._render_dialog_list()
        self._folder_listbox.set_visible(True)
        self._chat_listbox.set_visible(True)
        self._chat_filter.set_visible(True)

        first_row = self._chat_listbox.get_row_at_index(0)
        if first_row is not None:
            self._chat_listbox.select_row(first_row)
            first_row.grab_focus()
            first_dialog = getattr(first_row, "dialog", None)
            name = getattr(first_dialog, "name", "") or "chat"
            self._announcer.announce(
                f"{self._folder_display_name(folder_id)}, {len(self._dialogs)} chats. "
                f"First chat: {name}"
            )
        else:
            self._chat_listbox.unselect_all()
            self._chat_listbox.grab_focus()
            self._announcer.announce(
                f"{self._folder_display_name(folder_id)}, no chats"
            )

    def _folder_display_name(self, folder_id: int) -> str:
        if folder_id == 0:
            return "All chats"
        if folder_id == 1:
            return "Archive"
        folder = next(
            (item for item in self._folder_filters if getattr(item, "id", None) == folder_id),
            None,
        )
        return self._folder_title(folder) if folder is not None else "Folder"

    def _on_focus_folder_list_shortcut(self, *args) -> bool:
        """Show and focus the folder list."""
        if not self._folder_rows:
            self._announcer.announce("No chat folders available")
            return True
        self._folder_listbox.set_visible(True)
        self._chat_listbox.set_visible(True)
        self._chat_filter.set_visible(True)
        row = self._folder_rows.get(self._selected_folder_id)
        if row is None:
            row = self._folder_listbox.get_row_at_index(0)
        if row is not None:
            self._folder_listbox.select_row(row)
            row.grab_focus()
        self._announcer.announce("Chat folders")
        return True

    def _on_folder_activated(self, listbox: Gtk.ListBox, row: Gtk.ListBoxRow) -> None:
        folder_id = getattr(row, "_linuxgram_folder_id", 0)
        self._selected_folder_id = folder_id
        self._render_dialog_list()
        self._folder_listbox.set_visible(True)
        self._chat_listbox.set_visible(True)
        self._chat_filter.set_visible(True)
        title = tr("All chats") if folder_id == 0 else (
            tr("Archive") if folder_id == 1 else self._folder_title(row._linuxgram_folder)
        )
        self._announcer.announce(f"{title}, {len(self._dialogs)} chats")
        first_row = self._chat_listbox.get_row_at_index(0)
        if first_row is not None:
            self._chat_listbox.select_row(first_row)
            first_row.grab_focus()
        else:
            self._chat_listbox.unselect_all()
            self._chat_listbox.grab_focus()

    def _create_dialog_stub(
        self,
        entity: Any,
        message: Any = None,
        unread_count: int = 0,
    ) -> Any:
        """Create a lightweight dialog-like object for chats not yet in the list."""
        return SimpleNamespace(
            entity=entity,
            id=getattr(entity, "id", 0),
            name=self._get_entity_name(entity),
            message=message,
            unread_count=unread_count,
            dialog=SimpleNamespace(read_outbox_max_id=0, notify_settings=None),
        )

    def _upsert_dialog(self, dialog: Any, move_to_top: bool = False) -> None:
        """Update a dialog without rebuilding the entire visible list."""
        dialog_id = getattr(dialog, "id", None)
        if dialog_id is None:
            return

        # Preserve folder membership when an update supplies a lightweight
        # dialog object without the original TL Dialog/folder_id fields.
        incoming_folder_id = self._dialog_folder_id(dialog)
        if incoming_folder_id is not None:
            if incoming_folder_id == 1:
                self._archived_dialog_ids.add(int(dialog_id))
            else:
                self._archived_dialog_ids.discard(int(dialog_id))
        elif getattr(dialog, "archived", False):
            self._archived_dialog_ids.add(int(dialog_id))

        for index, existing in enumerate(self._all_dialogs):
            if existing.id == dialog_id:
                self._all_dialogs[index] = dialog
                break
        else:
            self._all_dialogs.insert(0, dialog) if move_to_top else self._all_dialogs.append(dialog)

        if self._current_dialog and getattr(self._current_dialog, "id", None) == dialog_id:
            self._current_dialog = dialog

        folder = next(
            (item for item in self._folder_filters
             if getattr(item, "id", None) == self._selected_folder_id),
            None,
        )
        matches = self._dialog_matches_folder(
            dialog, self._selected_folder_id, folder
        )
        row = self._dialog_rows.get(dialog_id)

        if not matches:
            if row is not None:
                self._chat_listbox.remove(row)
                self._dialog_rows.pop(dialog_id, None)
            self._dialogs = [
                item for item in self._dialogs if getattr(item, "id", None) != dialog_id
            ]
        elif row is not None:
            row.update_dialog(dialog)
            for index, existing in enumerate(self._dialogs):
                if existing.id == dialog_id:
                    self._dialogs[index] = dialog
                    break
            if move_to_top:
                self._move_dialog_to_top(dialog_id)
        else:
            self._dialogs.insert(0, dialog) if move_to_top else self._dialogs.append(dialog)
            row = ChatRow(
                dialog,
                muted=dialog_id in self._muted_chats,
                client=self._client,
            )
            filter_text = self._chat_filter.get_text().lower().strip()
            if filter_text:
                row.set_visible(filter_text in (dialog.name or "").lower())
            if move_to_top:
                self._chat_listbox.prepend(row)
            else:
                self._chat_listbox.append(row)
            self._dialog_rows[dialog_id] = row

        self._update_folder_counts()

    def _on_filter_changed(self, entry: Gtk.SearchEntry) -> None:
        """Handle chat filter text change."""
        filter_text = entry.get_text().lower()

        for dialog in self._dialogs:
            row = self._dialog_rows.get(dialog.id)
            if row:
                name = dialog.name or ""
                visible = filter_text in name.lower()
                row.set_visible(visible)

    def _move_dialog_to_top(self, dialog_id: int) -> None:
        """Move a dialog to the top of the chat list."""
        row = self._dialog_rows.get(dialog_id)
        if not row:
            return

        # Check if already at top
        first_row = self._chat_listbox.get_row_at_index(0)
        if first_row == row:
            return  # Already at top, nothing to do

        # Find the dialog in our list and move it to front
        for i, dialog in enumerate(self._dialogs):
            if dialog.id == dialog_id:
                # Move to front of list
                self._dialogs.insert(0, self._dialogs.pop(i))
                break

        # Make row non-selectable and non-focusable during move to prevent
        # accessibility announcements
        row.set_selectable(False)
        row.set_can_focus(False)

        # Remove and re-insert the row at the top
        self._chat_listbox.remove(row)
        self._chat_listbox.prepend(row)

        # Restore selectability
        row.set_selectable(True)
        row.set_can_focus(True)

    # =========================================================================
    # Chat Selection
    # =========================================================================

    def _on_chat_activated(self, listbox: Gtk.ListBox, row: ChatRow) -> None:
        """Open a conversation, or its topic list when it is a forum group."""
        self._clear_selected_messages()
        self._active_hashtag_filter = None
        self._hashtag_search_generation += 1
        self._current_dialog = row.dialog
        self._current_topic = None
        self._remember_current_chat_user_status()
        self._chat_session_token += 1
        self._message_entry_return_row = None
        self._message_entry_return_session_token = None
        self._messages_loading = True
        self._initial_focus_pending = True
        self._pending_message_navigation = None
        self._show_chat_view()

        entity = self._current_dialog.entity
        if isinstance(entity, tl_types.Channel) and getattr(entity, "forum", False):
            self._show_topics_view()
            run_async(self._load_forum_topics())
        else:
            self._topics_scrolled.set_visible(False)
            self._messages_scrolled.set_visible(True)
            self._back_to_topics_button.set_visible(False)
            run_async(self._load_messages())

    def _show_chat_view(self) -> None:
        """Show the chat view and hide placeholder."""
        self._placeholder.set_visible(False)
        self._chat_view.set_visible(True)

        if self._current_dialog:
            name = self._current_dialog.name or "Chat"
            kind = ChatRow._get_dialog_kind(self._current_dialog.entity)
            self._chat_title.set_label(tr(f"{name} — {kind}"))
            self._messages_listbox.update_property(
                [Gtk.AccessibleProperty.LABEL],
                [tr(f"Messages in {name}, {kind}")],
            )

    def _show_topics_view(self) -> None:
        """Display the forum topic list for the selected supergroup."""
        self._messages_scrolled.set_visible(False)
        self._topics_scrolled.set_visible(True)
        self._compose_box.set_visible(False)
        self._back_to_topics_button.set_visible(False)
        self._reply_box.set_visible(False)
        self._edit_box.set_visible(False)
        self._clear_reply()
        self._clear_edit()
        self._clear_pending_attachments()
        self._set_message_entry_text("")
        while True:
            row = self._topics_listbox.get_first_child()
            if row is None:
                break
            self._topics_listbox.remove(row)
        name = self._current_dialog.name or "group"
        self._topics_listbox.update_property(
            [Gtk.AccessibleProperty.LABEL],
            [tr(f"Topics in {name}")],
        )
        self._chat_title.set_label(tr(f"{name} — Forum topics"))
        self._topics_listbox.grab_focus()

    async def _load_forum_topics(self) -> None:
        """Fetch and render topics for the currently selected forum group."""
        dialog = self._current_dialog
        if dialog is None:
            return
        token = self._chat_session_token
        try:
            topics = await self._client.get_forum_topics(dialog.entity)
            if token != self._chat_session_token or self._current_dialog is not dialog:
                return

            def render_topics() -> bool:
                while True:
                    row = self._topics_listbox.get_first_child()
                    if row is None:
                        break
                    self._topics_listbox.remove(row)

                for topic in topics:
                    if not hasattr(topic, "title"):
                        continue
                    title = getattr(topic, "title", None) or tr(f"Topic {topic.id}")
                    unread_count = int(getattr(topic, "unread_count", 0) or 0)
                    row = Gtk.ListBoxRow()
                    row._linuxgram_topic = topic
                    label = Gtk.Label(
                        label=(
                            f"{title} — {unread_count} unread"
                            if unread_count else title
                        )
                    )
                    label.set_xalign(0)
                    label.set_margin_start(12)
                    label.set_margin_end(12)
                    label.set_margin_top(10)
                    label.set_margin_bottom(10)
                    row.set_child(label)
                    row.update_property(
                        [Gtk.AccessibleProperty.LABEL],
                        [
                            tr(f"{title}, topic")
                            + (tr(f", {unread_count} unread messages") if unread_count else tr(""))
                        ],
                    )
                    self._topics_listbox.append(row)

                if not topics:
                    self._announcer.announce("This group has no topics")
                else:
                    self._announcer.announce(
                        f"{dialog.name}, forum group. {len(topics)} topics"
                    )
                    first = self._topics_listbox.get_row_at_index(0)
                    if first is not None:
                        self._topics_listbox.select_row(first)
                        first.grab_focus()
                self._messages_loading = False
                self._initial_focus_pending = False
                return False

            GLib.idle_add(render_topics)
        except Exception as error:
            logger.exception("Could not load forum topics: %s", error)
            def announce_error(error: Exception = error) -> bool:
                self._announcer.announce(f"Failed to load forum topics: {error}")
                self._messages_loading = False
                self._initial_focus_pending = False
                return False
            GLib.idle_add(announce_error)

    def _on_topic_activated(
        self, listbox: Gtk.ListBox, row: Gtk.ListBoxRow
    ) -> None:
        """Open the selected forum topic's message history."""
        topic = getattr(row, "_linuxgram_topic", None)
        if topic is None:
            return
        self._current_topic = topic
        self._active_hashtag_filter = None
        self._hashtag_search_generation += 1
        self._chat_session_token += 1
        self._messages_loading = True
        self._initial_focus_pending = True
        self._topics_scrolled.set_visible(False)
        self._messages_scrolled.set_visible(True)
        self._back_to_topics_button.set_visible(True)
        self._compose_box.set_visible(True)
        self._chat_title.set_label(
            f"{self._current_dialog.name} — {getattr(topic, 'title', 'Topic')}"
        )
        self._messages_listbox.update_property(
            [Gtk.AccessibleProperty.LABEL],
            [
                tr(
                    f"Messages in topic {getattr(topic, 'title', 'Topic')}, "
                    f"group {self._current_dialog.name}"
                )
            ],
        )
        run_async(self._load_messages())

    def _on_show_forum_topics_shortcut(self, *args: Any) -> bool:
        """Return to the topic list of the currently open forum group."""
        dialog = self._current_dialog
        entity = getattr(dialog, "entity", None) if dialog is not None else None
        if not isinstance(entity, tl_types.Channel) or not getattr(entity, "forum", False):
            return False

        if self._current_topic is not None:
            self._on_back_to_topics(None)
            self._announcer.announce("Forum topics")
            return True

        if self._topics_scrolled.get_visible():
            self._topics_listbox.grab_focus()
            self._announcer.announce("Already in the forum topic list")
            return True

        return False

    def _on_back_to_topics(self, button: Gtk.Button) -> None:
        """Return from a topic history to the group's topic list."""
        if self._current_dialog is None:
            return
        self._clear_selected_messages()
        self._current_topic = None
        self._chat_session_token += 1
        self._messages_loading = False
        self._clear_reply()
        self._clear_edit()
        self._clear_pending_attachments()
        self._set_message_entry_text("")
        self._topics_scrolled.set_visible(True)
        self._messages_scrolled.set_visible(False)
        self._compose_box.set_visible(False)
        self._back_to_topics_button.set_visible(False)
        self._chat_title.set_label(tr(f"{self._current_dialog.name} — Forum topics"))
        self._topics_listbox.grab_focus()

    def _close_current_chat(self) -> None:
        """Return the window to its no-chat-selected state."""
        self._chat_session_token += 1
        self._current_dialog = None
        self._current_topic = None
        self._messages_loading = False
        self._initial_focus_pending = False
        self._pending_message_navigation = None
        self._message_entry_return_row = None
        self._message_entry_return_session_token = None
        self._chat_read_inbox_max_id = 0
        self._clear_reply()
        self._clear_edit()
        self._clear_pending_attachments()
        self._set_message_entry_text("")
        self._set_compose_controls_sensitive(True)
        self._message_rows.clear()
        self._clear_selected_messages()
        self._oldest_loaded_message_id = None
        self._history_exhausted = False
        self._loading_older_messages = False
        self._typing_activity_state.clear()
        self._last_typing_summary.clear()
        self._update_load_older_button_state()

        while True:
            row = self._messages_listbox.get_first_child()
            if row is None:
                break
            self._messages_listbox.remove(row)

        self._chat_listbox.select_row(None)
        self._placeholder.set_visible(True)
        self._chat_view.set_visible(False)
        self._chat_title.set_label(tr(""))
        self._topics_scrolled.set_visible(False)
        self._messages_scrolled.set_visible(True)
        self._compose_box.set_visible(True)
        self._back_to_topics_button.set_visible(False)
        self._current_topic = None

    def _find_first_unread_message_row(self, topic: Any = None) -> MessageRow | None:
        """Return the earliest loaded incoming message not yet read in this chat/topic."""
        read_max_id = int(
            getattr(topic, "read_inbox_max_id", 0)
            or self._chat_read_inbox_max_id
            or getattr(getattr(self._current_dialog, "dialog", None), "read_inbox_max_id", 0)
            or 0
        )
        row = self._messages_listbox.get_first_child()
        while row is not None:
            if (
                isinstance(row, MessageRow)
                and not getattr(row.message, "out", False)
                and int(getattr(row.message, "id", 0) or 0) > read_max_id
            ):
                return row
            row = row.get_next_sibling()
        return None

    async def _append_message_rows_in_batches(
        self,
        messages: list[Any],
        read_outbox_max_id: int,
        session_token: int,
        dialog: Any,
        topic: Any,
        batch_size: int = 6,
    ) -> bool:
        """Append history rows in small GLib idle batches.

        Yielding to the GLib main loop between batches keeps keyboard input,
        accessibility events and window updates responsive while a long
        history is rendered. The session checks prevent stale batches from
        adding messages after the user switches chats or topics.
        """
        visible_messages = [
            message
            for message in reversed(messages)
            if message.text or message.media
        ]
        visible_rows = group_consecutive_album_messages(visible_messages)
        if not visible_rows:
            return True

        loop = asyncio.get_running_loop()
        completed: asyncio.Future[bool] = loop.create_future()
        offset = 0

        def render_batch() -> bool:
            nonlocal offset
            if completed.done():
                return False

            if (
                self._chat_session_token != session_token
                or self._current_dialog is not dialog
                or self._current_topic is not topic
            ):
                completed.set_result(False)
                return False

            try:
                batch = visible_rows[offset : offset + batch_size]
                for album_messages in batch:
                    existing_row = next(
                        (
                            self._message_rows[item.id]
                            for item in album_messages
                            if getattr(item, "id", None) in self._message_rows
                        ),
                        None,
                    )
                    if existing_row is not None:
                        existing_ids = {
                            getattr(item, "id", None) for item in existing_row.messages
                        }
                        for item in album_messages:
                            if getattr(item, "id", None) not in existing_ids:
                                existing_row.add_album_message(item)
                                self._track_message_row(existing_row, item)
                        continue

                    row = MessageRow(
                        album_messages[0], self._media_manager, self._client,
                        grouped_messages=album_messages, config=self._config,
                    )
                    self._messages_listbox.append(row)
                    self._track_message_row(row, album_messages[0])
                    if any(item.out and item.id and item.id <= read_outbox_max_id for item in album_messages):
                        row.mark_as_read()

                offset += len(batch)
                if offset >= len(visible_rows):
                    completed.set_result(True)
                else:
                    GLib.idle_add(render_batch)
            except Exception as error:
                completed.set_exception(error)
            return False

        GLib.idle_add(render_batch)
        return await completed

    async def _prepend_message_rows_in_batches(
        self,
        messages: list[Any],
        session_token: int,
        dialog: Any,
        topic: Any,
        batch_size: int = 6,
    ) -> bool:
        """Prepend older history in small GTK batches without blocking input."""
        visible_messages = [
            message
            for message in reversed(messages)
            if message.text or message.media
        ]
        visible_rows = group_consecutive_album_messages(visible_messages)
        if not visible_rows:
            return True

        loop = asyncio.get_running_loop()
        completed: asyncio.Future[bool] = loop.create_future()
        offset = 0
        inserted = 0

        def render_batch() -> bool:
            nonlocal offset, inserted
            if completed.done():
                return False

            if (
                self._chat_session_token != session_token
                or self._current_dialog is not dialog
                or self._current_topic is not topic
            ):
                completed.set_result(False)
                return False

            try:
                batch = visible_rows[offset : offset + batch_size]
                for album_messages in batch:
                    if any(
                        item.id in self._message_rows
                        for item in album_messages
                        if getattr(item, "id", None)
                    ):
                        continue

                    row = MessageRow(
                        album_messages[0],
                        self._media_manager,
                        self._client,
                        grouped_messages=album_messages,
                        config=self._config,
                    )
                    self._messages_listbox.insert(row, inserted)
                    self._track_message_row(row, album_messages[0])
                    inserted += 1

                offset += len(batch)
                if offset >= len(visible_rows):
                    completed.set_result(True)
                else:
                    GLib.idle_add(render_batch)
            except Exception as error:
                completed.set_exception(error)
            return False

        GLib.idle_add(render_batch)
        return await completed

    async def _load_messages(self) -> None:
        """Load messages for current chat."""
        if not self._current_dialog:
            return

        dialog = self._current_dialog
        chat_id = dialog.id
        chat_name = getattr(dialog, "name", None) or "chat"
        chat_entity = dialog.entity
        topic = self._current_topic
        topic_reply_id = int(getattr(topic, "id", 0)) if topic is not None else None
        session_token = self._chat_session_token
        self._messages_loading = True

        is_broadcast_channel = (
            isinstance(chat_entity, tl_types.Channel)
            and bool(getattr(chat_entity, "broadcast", False))
        )
        if is_broadcast_channel:
            # Permission lookup is a network request. Keep it off the critical
            # path so the message history can load and receive focus first.
            self._compose_box.set_visible(False)

            def apply_compose_permission(can_compose: bool) -> None:
                # A permission result belongs only to the chat/topic session
                # that started the request; ignore stale background results.
                if (
                    self._chat_session_token != session_token
                    or self._current_dialog is not dialog
                    or self._current_topic is not topic
                ):
                    return
                self._compose_box.set_visible(can_compose)
                if not can_compose:
                    self._clear_reply()
                    self._clear_edit()
                    self._clear_pending_attachments()

            def on_permission_error(error: Exception) -> None:
                logger.error(
                    "Could not check channel posting permissions: %s",
                    error,
                    exc_info=(type(error), error, error.__traceback__),
                )
                apply_compose_permission(False)

            create_task_with_callback(
                self._client.can_post_to_channel(chat_entity),
                apply_compose_permission,
                on_permission_error,
            )
        else:
            self._compose_box.set_visible(True)
        self._chat_read_inbox_max_id = int(
            getattr(getattr(dialog, "dialog", None), "read_inbox_max_id", 0) or 0
        )

        try:
            # Clear existing messages
            while True:
                row = self._messages_listbox.get_first_child()
                if row is None:
                    break
                self._messages_listbox.remove(row)
            self._message_rows.clear()
            self._oldest_loaded_message_id = None
            self._history_exhausted = False
            self._typing_activity_state.clear()
            self._last_typing_summary.clear()
            self._update_load_older_button_state()

            # Prefer the local SQLite page so a previously opened chat becomes
            # readable immediately, even while Telegram is slow or unavailable.
            cached_messages = await self._client.get_cached_messages(
                chat_entity,
                limit=self._config.max_messages_to_load,
                reply_to=topic_reply_id,
            )
            if cached_messages:
                if (
                    self._chat_session_token != session_token
                    or self._current_dialog is not dialog
                    or self._current_topic is not topic
                ):
                    return

                cached_ids = [
                    int(message.id) for message in cached_messages
                    if getattr(message, "id", None)
                ]
                self._oldest_loaded_message_id = min(cached_ids) if cached_ids else None
                self._history_exhausted = (
                    len(cached_messages) < self._config.max_messages_to_load
                )
                rendered = await self._append_message_rows_in_batches(
                    cached_messages,
                    int(getattr(getattr(dialog, "dialog", None), "read_outbox_max_id", 0) or 0),
                    session_token,
                    dialog,
                    topic,
                )
                if not rendered:
                    return
                self._update_load_older_button_state()

                # Refresh the cache in the background. New messages missed while
                # offline are appended without clearing the focused history list.
                def on_history_refreshed(fresh_messages: list[Any]) -> None:
                    if (
                        self._chat_session_token != session_token
                        or self._current_dialog is not dialog
                        or self._current_topic is not topic
                    ):
                        return
                    new_messages = [
                        message for message in fresh_messages
                        if getattr(message, "id", None) not in self._message_rows
                    ]
                    if new_messages:
                        run_async(
                            self._append_message_rows_in_batches(
                                new_messages,
                                int(getattr(
                                    getattr(dialog, "dialog", None),
                                    "read_outbox_max_id",
                                    0,
                                ) or 0),
                                session_token,
                                dialog,
                                topic,
                            )
                        )
                        self._update_load_older_button_state()

                def on_history_refresh_error(error: Exception) -> None:
                    logger.debug("Background Telegram history refresh failed: %s", error)

                logger.debug(
                    "Refreshing latest Telegram history page: chat_id=%s "
                    "limit=%s offset_id=0 reply_to=%s",
                    chat_id,
                    self._config.max_messages_to_load,
                    topic_reply_id,
                )
                create_task_with_callback(
                    self._client.get_messages(
                        chat_entity,
                        limit=self._config.max_messages_to_load,
                        reply_to=topic_reply_id,
                    ),
                    on_history_refreshed,
                    on_history_refresh_error,
                )

                if dialog.unread_count > 0:
                    dialog.unread_count = 0
                    dialog_row = self._dialog_rows.get(dialog.id)
                    if dialog_row:
                        dialog_row.update_dialog(dialog)
                create_task_with_callback(
                    self._client.mark_read(chat_entity),
                    lambda _result: None,
                    lambda error: logger.debug("Could not mark cached history as read: %s", error),
                )
                return

            # No local page exists yet; fetch the first page from Telegram.
            logger.debug(
                "Loading initial Telegram history page: chat_id=%s "
                "limit=%s offset_id=0 reply_to=%s",
                chat_id,
                self._config.max_messages_to_load,
                topic_reply_id,
            )
            messages = await self._client.get_messages(
                chat_entity,
                limit=self._config.max_messages_to_load,
                reply_to=topic_reply_id,
            )

            if self._chat_session_token != session_token:
                return
            if not self._current_dialog or self._current_dialog.id != chat_id:
                return

            message_ids = [message.id for message in messages if getattr(message, "id", None)]
            self._oldest_loaded_message_id = min(message_ids) if message_ids else None
            self._history_exhausted = len(messages) < self._config.max_messages_to_load

            # Get the read_outbox_max_id to determine which outgoing messages have been read
            read_outbox_max_id = getattr(
                getattr(self._current_dialog, "dialog", None),
                "read_outbox_max_id",
                0,
            )

            # Render oldest-first in small GLib batches so the UI remains
            # responsive and stale work stops when the chat/topic changes.
            rendered = await self._append_message_rows_in_batches(
                messages,
                int(read_outbox_max_id or 0),
                session_token,
                dialog,
                topic,
            )
            if not rendered:
                return

            self._update_load_older_button_state()

            # Update the local unread state immediately. The Telegram
            # acknowledgement is a network request and must not delay focus.
            if self._current_dialog.unread_count > 0:
                self._current_dialog.unread_count = 0
                row = self._dialog_rows.get(self._current_dialog.id)
                if row:
                    row.update_dialog(self._current_dialog)

            def on_mark_read_error(error: Exception) -> None:
                logger.debug("Could not mark messages as read: %s", error)

            create_task_with_callback(
                self._client.mark_read(chat_entity),
                lambda _result: None,
                on_mark_read_error,
            )

        except Exception as e:
            logger.exception("Error loading messages: %s", e)

        finally:
            if self._chat_session_token == session_token and self._current_dialog and self._current_dialog.id == chat_id:
                self._messages_loading = False

                # Restore the normal entry focus unless the user requested
                # message navigation while the initial history was loading.
                def focus_and_announce():
                    if self._chat_session_token != session_token:
                        return False
                    if not self._current_dialog or self._current_dialog.id != chat_id:
                        return False

                    if topic is not None:
                        self._announcer.announce(
                            f"Opened topic {getattr(topic, 'title', 'Topic')} "
                            f"in group {chat_name}"
                        )
                    else:
                        kind = ChatRow._get_dialog_kind(chat_entity)
                        self._announcer.announce(f"Opened {kind.lower()} {chat_name}")
                    self._initial_focus_pending = False
                    pending_navigation = self._pending_message_navigation
                    self._pending_message_navigation = None
                    if pending_navigation == "chat_list":
                        selected_chat = self._chat_listbox.get_selected_row()
                        if selected_chat is None:
                            selected_chat = self._chat_listbox.get_row_at_index(0)
                            if selected_chat is not None:
                                self._chat_listbox.select_row(selected_chat)
                        if selected_chat is not None:
                            selected_chat.grab_focus()
                        else:
                            self._chat_listbox.grab_focus()
                    elif pending_navigation:
                        self._navigate_to_message_shortcut(pending_navigation)
                    else:
                        run_async(self._navigate_to_first_unread_message(fallback_to_last=True))
                    return False

                GLib.idle_add(focus_and_announce)

    async def _load_older_messages(self) -> None:
        """Load and incrementally prepend an older page of messages."""
        if (
            not self._current_dialog
            or not self._messages_scrolled.get_visible()
            or self._oldest_loaded_message_id is None
            or self._history_exhausted
            or self._loading_older_messages
        ):
            return

        dialog = self._current_dialog
        topic = self._current_topic
        session_token = self._chat_session_token
        self._loading_older_messages = True
        page_offset_id = self._oldest_loaded_message_id
        GLib.idle_add(self._update_load_older_button_state)

        try:
            messages = await self._client.get_cached_messages(
                dialog.entity,
                limit=self._config.max_messages_to_load,
                offset_id=page_offset_id,
                reply_to=int(getattr(topic, "id", 0)) if topic is not None else None,
            )
            if not messages:
                messages = await self._client.get_messages(
                    dialog.entity,
                    limit=self._config.max_messages_to_load,
                    offset_id=page_offset_id,
                    reply_to=int(getattr(topic, "id", 0)) if topic is not None else None,
                )
            else:
                # A cached older page is shown immediately; Telegram refreshes
                # it asynchronously and updates the database for the next visit.
                async def refresh_older_page() -> None:
                    await self._client.get_messages(
                        dialog.entity,
                        limit=self._config.max_messages_to_load,
                        offset_id=page_offset_id,
                        reply_to=int(getattr(topic, "id", 0)) if topic is not None else None,
                    )

                def older_refresh_done(_result: Any) -> None:
                    logger.debug("Cached older history page refreshed")

                create_task_with_callback(
                    refresh_older_page(),
                    older_refresh_done,
                    lambda error: logger.debug(
                        "Background older-history refresh failed: %s", error
                    ),
                )

            if (
                self._chat_session_token != session_token
                or self._current_dialog is not dialog
                or self._current_topic is not topic
            ):
                return

            if not messages:
                self._history_exhausted = True
                self._announcer.announce_polite("No older messages available")
                return

            message_ids = [
                message.id for message in messages
                if getattr(message, "id", None)
            ]
            if message_ids:
                self._oldest_loaded_message_id = min(message_ids)
            if len(messages) < self._config.max_messages_to_load:
                self._history_exhausted = True

            rendered = await self._prepend_message_rows_in_batches(
                messages,
                session_token,
                dialog,
                topic,
            )
            if not rendered:
                return

            self._update_load_older_button_state()
            self._announcer.announce_polite(
                f"Loaded {sum(1 for message in messages if message.text or message.media)} older messages"
            )

        except Exception as e:
            logger.exception("Error loading older messages: %s", e)

            def announce_error() -> bool:
                self._update_load_older_button_state()
                self._announcer.announce_error(f"Failed to load older messages: {e}")
                return False

            GLib.idle_add(announce_error)
        finally:
            self._loading_older_messages = False
            GLib.idle_add(self._update_load_older_button_state)

    # =========================================================================
    # Reply Handling
    # =========================================================================

    def _on_message_activated(self, listbox: Gtk.ListBox, row: Gtk.ListBoxRow) -> None:
        """Handle message row activation - set as reply target."""
        if not isinstance(row, MessageRow):
            return

        message = row.message
        self._reply_to_message = message

        # Update reply indicator
        sender = self._get_message_sender_name(message)
        self._reply_to_label.set_label(tr(f"Replying to {sender}"))

        # Set preview text
        preview = truncate_text(format_message_preview(message), 60)
        self._reply_preview_label.set_label(preview)

        # Show reply indicator
        self._reply_box.set_visible(True)

        # Focus message entry
        self._message_entry.grab_focus()
        self._announcer.announce(f"Replying to {sender}")

    def _on_cancel_reply(self, button: Gtk.Button) -> None:
        """Cancel replying to a message."""
        self._clear_reply()
        self._announcer.announce("Reply cancelled")
        self._message_entry.grab_focus()

    def _clear_reply(self) -> None:
        """Clear the reply state."""
        self._reply_to_message = None
        self._reply_box.set_visible(False)
        self._reply_to_label.set_label(tr("Replying to"))
        self._reply_preview_label.set_label(tr(""))

    def _get_message_sender_name(self, message: Any) -> str:
        """Get the sender name for a message."""
        if message.out:
            return "yourself"
        if message.sender:
            if hasattr(message.sender, "first_name"):
                name = message.sender.first_name or ""
                if message.sender.last_name:
                    name += " " + message.sender.last_name
                return name or "Unknown"
            elif hasattr(message.sender, "title"):
                return message.sender.title or "Unknown"
        return "Unknown"

    # =========================================================================
    # Message Sending
    # =========================================================================

    def _get_compose_reply_to_id(self) -> int | None:
        """Return the explicit reply target or the current forum topic root."""
        if self._reply_to_message is not None:
            return int(self._reply_to_message.id)
        if self._current_topic is not None:
            return int(getattr(self._current_topic, "id", 0))
        return None

    def _get_message_entry_text(self) -> str:
        """Get the current compose text."""
        buffer = self._message_entry.get_buffer()
        start = buffer.get_start_iter()
        end = buffer.get_end_iter()
        return buffer.get_text(start, end, False)

    def _set_message_entry_text(self, text: str) -> None:
        """Replace the current compose text."""
        self._message_entry.get_buffer().set_text(text)

    def _set_compose_controls_sensitive(self, sensitive: bool) -> None:
        """Enable or disable compose controls during send operations."""
        self._message_entry.set_sensitive(sensitive)
        self._attach_button.set_sensitive(sensitive)
        self._send_button.set_sensitive(sensitive)
        self._voice_recorder.set_sensitive(sensitive)

    def _refresh_pending_attachments(self) -> None:
        """Refresh the pending attachments UI."""
        while True:
            child = self._attachments_list.get_first_child()
            if child is None:
                break
            self._attachments_list.remove(child)

        count = len(self._pending_attachments)
        self._attachments_box.set_visible(count > 0)
        if count == 0:
            return

        self._attachments_label.set_label(
            tr(f"Pending attachment{'s' if count != 1 else ''}: {count}")
        )

        for index, file_path in enumerate(self._pending_attachments):
            row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)

            icon_name = "image-x-generic-symbolic" if file_path.suffix.lower() in {
                ".jpg",
                ".jpeg",
                ".png",
                ".gif",
                ".webp",
                ".bmp",
                ".tiff",
            } else "text-x-generic-symbolic"
            row.append(Gtk.Image.new_from_icon_name(icon_name))

            label = Gtk.Label(label=file_path.name)
            label.set_xalign(0)
            label.set_ellipsize(True)
            label.set_hexpand(True)
            row.append(label)

            remove_button = Gtk.Button()
            remove_button.set_icon_name("window-close-symbolic")
            remove_button.add_css_class("flat")
            remove_button.update_property(
                [Gtk.AccessibleProperty.LABEL],
                [tr(f"Remove attachment {file_path.name}")],
            )
            remove_button.connect(
                "clicked",
                lambda _button, attachment_index=index: self._remove_pending_attachment(
                    attachment_index
                ),
            )
            self._add_attachment_navigation_controller(remove_button)
            row.append(remove_button)

            self._attachments_list.append(row)

    def _queue_pending_attachments(
        self,
        file_paths: list[Path],
        announce: bool = True,
    ) -> None:
        """Add one or more files to the pending attachment list."""
        if not file_paths:
            return
        if not self._compose_box.get_visible():
            self._announcer.announce("This channel does not allow attachments")
            return

        if self._editing_message:
            self._announcer.announce("Finish editing before adding attachments")
            return

        valid_paths = [Path(file_path) for file_path in file_paths if Path(file_path).exists()]
        if not valid_paths:
            self._announcer.announce("No valid files to attach")
            return

        self._pending_attachments.extend(valid_paths)
        self._refresh_pending_attachments()

        if announce:
            if len(valid_paths) == 1:
                self._announcer.announce(f"Attached {valid_paths[0].name}")
            else:
                self._announcer.announce(f"Attached {len(valid_paths)} files")

    def _remove_pending_attachment(self, index: int) -> None:
        """Remove one pending attachment by index."""
        if index < 0 or index >= len(self._pending_attachments):
            return

        removed = self._pending_attachments.pop(index)
        self._refresh_pending_attachments()
        self._announcer.announce(f"Removed {removed.name}")

    def _clear_pending_attachments(self, announce: bool = False) -> None:
        """Clear all pending attachments."""
        if not self._pending_attachments:
            return

        self._pending_attachments.clear()
        self._refresh_pending_attachments()
        if announce:
            self._announcer.announce("Cleared pending attachments")

    def _on_clear_attachments_clicked(self, button: Gtk.Button) -> None:
        """Clear all pending attachments from the compose area."""
        self._clear_pending_attachments(announce=True)

    def _on_message_entry_paste_clipboard(self, text_view: Gtk.TextView) -> None:
        """Handle clipboard paste for files and images before falling back to text."""
        clipboard = text_view.get_clipboard()
        formats = clipboard.get_formats()

        if not self._current_dialog:
            if formats.contain_gtype(Gdk.FileList.__gtype__) or formats.contain_gtype(
                Gdk.Texture.__gtype__
            ):
                GObject.signal_stop_emission_by_name(text_view, "paste-clipboard")
                self._announcer.announce("No chat selected")
            return

        if formats.contain_gtype(Gdk.FileList.__gtype__):
            GObject.signal_stop_emission_by_name(text_view, "paste-clipboard")
            clipboard.read_value_async(
                Gdk.FileList.__gtype__,
                GLib.PRIORITY_DEFAULT,
                None,
                self._on_clipboard_file_list_read,
                None,
            )
            return

        if formats.contain_gtype(Gdk.Texture.__gtype__):
            GObject.signal_stop_emission_by_name(text_view, "paste-clipboard")
            clipboard.read_texture_async(
                None,
                self._on_clipboard_texture_read,
                None,
            )

    def _on_clipboard_file_list_read(
        self,
        clipboard: Gdk.Clipboard,
        result: Gio.AsyncResult,
        user_data: Any = None,
    ) -> None:
        """Send pasted files from the clipboard."""
        try:
            value = clipboard.read_value_finish(result)
            file_list = value.get_boxed() if hasattr(value, "get_boxed") else value
        except GLib.Error as error:
            self._announcer.announce(f"Failed to read pasted files: {error.message}")
            logger.exception("Failed to read pasted files from clipboard: %s", error)
            return

        if not file_list:
            self._announcer.announce("Clipboard did not contain any files")
            return

        file_paths: list[Path] = []
        skipped_non_local = 0

        for file in file_list.get_files():
            file_path = file.get_path()
            if file_path:
                file_paths.append(Path(file_path))
            else:
                skipped_non_local += 1

        if not file_paths:
            if skipped_non_local:
                self._announcer.announce("Pasted files must be local files")
            else:
                self._announcer.announce("Clipboard did not contain any files")
            return

        if skipped_non_local:
            self._announcer.announce(
                f"Attached {len(file_paths)} pasted file"
                f"{'s' if len(file_paths) != 1 else ''}; skipped {skipped_non_local} non-local item"
                f"{'s' if skipped_non_local != 1 else ''}"
            )
            self._queue_pending_attachments(file_paths, announce=False)
            return

        self._queue_pending_attachments(file_paths, announce=False)
        if len(file_paths) == 1:
            self._announcer.announce(f"Attached {file_paths[0].name}")
        else:
            self._announcer.announce(f"Attached {len(file_paths)} pasted files")

    def _on_clipboard_texture_read(
        self,
        clipboard: Gdk.Clipboard,
        result: Gio.AsyncResult,
        user_data: Any = None,
    ) -> None:
        """Send a pasted image from the clipboard."""
        try:
            texture = clipboard.read_texture_finish(result)
        except GLib.Error as error:
            self._announcer.announce(f"Failed to read pasted image: {error.message}")
            logger.exception("Failed to read pasted image from clipboard: %s", error)
            return

        if not texture:
            self._announcer.announce("Clipboard did not contain an image")
            return

        clipboard_dir = get_cache_dir() / "clipboard"
        clipboard_dir.mkdir(parents=True, exist_ok=True)
        image_path = clipboard_dir / f"pasted-image-{int(time.time() * 1000)}.png"

        try:
            if not texture.save_to_png(str(image_path)):
                raise RuntimeError("GTK could not save the pasted image")
        except Exception as error:
            self._announcer.announce(f"Failed to save pasted image: {error}")
            logger.exception("Failed to save pasted image to %s: %s", image_path, error)
            return

        self._queue_pending_attachments([image_path], announce=False)
        self._announcer.announce("Attached pasted image")

    def _on_message_entry_key_pressed(
        self,
        controller: Gtk.EventControllerKey,
        keyval: int,
        keycode: int,
        state: int,
    ) -> bool:
        """Handle compose-box keyboard navigation and sending."""
        from gi.repository import Gdk

        if keyval in (Gdk.KEY_Return, Gdk.KEY_KP_Enter):
            if state & Gdk.ModifierType.SHIFT_MASK:
                return False

            self._on_send_message(self._message_entry)
            return True

        if keyval == Gdk.KEY_Tab:
            self._attach_button.grab_focus()
            return True

        if keyval == Gdk.KEY_ISO_Left_Tab:
            last_attachment_widget = self._get_last_attachment_focus_widget()
            if last_attachment_widget:
                last_attachment_widget.grab_focus()
                return True

            return self._focus_previous_message_target()

        return False

    def _on_send_message(self, widget: Gtk.Widget) -> None:
        """Handle send message action."""
        if not self._current_dialog:
            return
        if not self._compose_box.get_visible():
            self._announcer.announce("This channel does not allow you to post messages")
            return

        text = self._get_message_entry_text().strip()
        has_attachments = bool(self._pending_attachments)
        if not text and not has_attachments:
            return

        # Check if we're in edit mode
        if self._editing_message:
            if has_attachments:
                self._announcer.announce("Finish editing before sending attachments")
                return
            self._do_edit_message(text)
            return

        self._set_message_entry_text("")
        self._set_compose_controls_sensitive(False)

        # Get reply_to message ID if replying
        reply_to = self._get_compose_reply_to_id()

        if has_attachments:
            create_task_with_callback(
                self._send_pending_attachments_async(
                    self._current_dialog.entity,
                    list(self._pending_attachments),
                    text,
                    reply_to,
                ),
                self._on_pending_attachments_sent,
                self._on_pending_attachments_error,
            )
            return

        create_task_with_callback(
            self._send_message_async(self._current_dialog.entity, text, reply_to),
            self._on_message_sent,
            self._on_message_error,
        )

    async def _send_pending_attachments_async(
        self,
        entity: Any,
        file_paths: list[Path],
        caption: str,
        reply_to: int | None,
    ) -> list[Any]:
        """Send pending attachments, using text as the first caption if present."""
        messages = []
        for index, file_path in enumerate(file_paths):
            messages.append(
                await self._media_manager.upload_file(
                    entity,
                    file_path,
                    caption=caption if index == 0 else "",
                    reply_to=reply_to if index == 0 else None,
                    progress_callback=self._on_upload_progress,
                )
            )
        return messages

    def _do_edit_message(self, new_text: str) -> None:
        """Send the edited message."""
        message = self._editing_message
        if not message or not self._current_dialog:
            return

        # Don't edit if text hasn't changed
        if new_text == message.text:
            self._clear_edit()
            self._announcer.announce("No changes made")
            return

        self._set_message_entry_text("")
        self._set_compose_controls_sensitive(False)

        create_task_with_callback(
            self._client.edit_message(
                self._current_dialog.entity,
                message.id,
                new_text,
            ),
            self._on_message_edited,
            self._on_edit_error,
        )

    def _on_message_edited(self, edited_message: Any) -> None:
        """Handle successful message edit."""
        self._set_compose_controls_sensitive(True)
        self._message_entry.grab_focus()

        original_message = self._editing_message
        self._clear_edit()

        # Update the message row in the UI
        if original_message and original_message.id in self._message_rows:
            old_row = self._message_rows[original_message.id]
            if len(old_row.messages) > 1:
                old_row.replace_album_message(edited_message)
                self._track_message_row(old_row, edited_message)
            else:
                index = old_row.get_index()
                self._messages_listbox.remove(old_row)
                new_row = MessageRow(edited_message, self._media_manager, self._client, config=self._config)
                self._messages_listbox.insert(new_row, index)
                self._track_message_row(new_row, edited_message)

        self._announcer.announce("Message edited")

    def _on_edit_error(self, error: Exception) -> None:
        """Handle message edit error."""
        self._set_compose_controls_sensitive(True)
        self._announcer.announce(f"Failed to edit message: {error}")
        logger.exception("Failed to edit message: %s", error)

    async def _send_message_async(self, entity: Any, text: str, reply_to: int | None) -> Any:
        """Send a message, optionally as a reply inside a forum topic."""
        return await self._client.send_message(entity, text, reply_to=reply_to)

    def _on_message_sent(self, message: Any) -> None:
        """Handle successful message send."""
        self._set_compose_controls_sensitive(True)
        self._message_entry.grab_focus()

        # If this was a reply, attach the reply message before clearing
        if self._reply_to_message:
            message.reply_to_msg = self._reply_to_message

        # Clear reply state
        self._clear_reply()

        # Preserve and then clear the reply target for voice messages too.
        if self._reply_to_message:
            message.reply_to_msg = self._reply_to_message
        self._clear_reply()

        # Add message to list
        row = MessageRow(message, self._media_manager, self._client, config=self._config)
        self._messages_listbox.append(row)
        self._track_message_row(row, message)

        # Update the dialog in the chat list
        if self._current_dialog:
            self._current_dialog.message = message
            self._upsert_dialog(self._current_dialog, move_to_top=True)

        self._sound_effects.play(SoundEvent.MESSAGE_SENT)

        if self._config.announce_sent_messages:
            self._announcer.announce("Message sent")

    def _on_pending_attachments_sent(self, messages: list[Any]) -> None:
        """Handle successful send of pending attachments."""
        self._set_compose_controls_sensitive(True)
        self._message_entry.grab_focus()

        if not messages:
            self._announcer.announce("Nothing was sent")
            return

        self._clear_pending_attachments()
        self._clear_reply()

        for message in messages:
            row = MessageRow(message, self._media_manager, self._client, config=self._config)
            self._messages_listbox.append(row)
            self._track_message_row(row, message)

        if self._current_dialog:
            self._current_dialog.message = messages[-1]
            self._upsert_dialog(self._current_dialog, move_to_top=True)

        self._sound_effects.play(SoundEvent.MESSAGE_SENT)

        if self._config.announce_sent_messages:
            if len(messages) == 1:
                self._announcer.announce("Attachment sent")
            else:
                self._announcer.announce(f"Sent {len(messages)} attachments")

    def _on_pending_attachments_error(self, error: Exception) -> None:
        """Handle pending attachment send error."""
        self._set_compose_controls_sensitive(True)
        self._announcer.announce(f"Failed to send attachments: {error}")
        logger.exception("Failed to send pending attachments: %s", error)

    def _on_message_error(self, error: Exception) -> None:
        """Handle message send error."""
        self._set_compose_controls_sensitive(True)
        self._announcer.announce(f"Failed to send message: {error}")
        logger.exception("Failed to send message: %s", error)

    # =========================================================================
    # Event Handlers
    # =========================================================================

    def _on_new_message_event(self, event) -> None:
        """Handle incoming message event."""
        message = event.message
        chat_id = event.chat_id

        # Check if this is the currently open chat
        is_current_chat = bool(self._current_dialog and self._current_dialog.id == chat_id)

        # A dialog can be absent from the currently selected folder while still
        # existing in Telegram's complete dialog list. Checking only _dialogs
        # (the visible folder subset) incorrectly treated such chats as new and
        # inserted a metadata-poor stub into _all_dialogs. That stub lost the
        # original folder/archive information and could then leak into other
        # folders, including All chats.
        dialog_exists = chat_id is not None and any(
            getattr(dialog, "id", None) == chat_id for dialog in self._all_dialogs
        )

        # Update the canonical dialog object, not just the visible folder subset.
        def update_dialog_list():
            dialog = next(
                (
                    item for item in self._all_dialogs
                    if getattr(item, "id", None) == chat_id
                ),
                None,
            )
            if dialog is not None:
                dialog.message = message

                # Increment unread count if not current chat and not our own message.
                if not is_current_chat and not message.out:
                    dialog.unread_count = getattr(dialog, "unread_count", 0) + 1

                # _upsert_dialog applies the selected folder's filter and keeps
                # chats outside this folder out of the visible list.
                self._upsert_dialog(dialog, move_to_top=True)
            return False  # Don't repeat

        GLib.idle_add(update_dialog_list)

        async def ensure_missing_dialog() -> None:
            if chat_id is None or dialog_exists or chat_id in self._dialog_rows:
                return

            entity = None
            try:
                entity = await message.get_chat()
            except Exception as e:
                logger.debug("Could not fetch chat entity for new dialog: %s", e)

            if entity is None and not message.out:
                try:
                    entity = await message.get_sender()
                except Exception as e:
                    logger.debug("Could not fetch sender entity for new dialog: %s", e)

            if entity is None:
                return

            unread_count = 0 if is_current_chat or message.out else 1
            dialog = self._create_dialog_stub(entity, message=message, unread_count=unread_count)

            def add_dialog() -> bool:
                if chat_id not in self._dialog_rows:
                    self._upsert_dialog(dialog, move_to_top=True)
                return False

            GLib.idle_add(add_dialog)

        if chat_id is not None and not dialog_exists:
            run_async(ensure_missing_dialog())

        # Send system notification for incoming messages in unmuted chats
        if chat_id is not None and not message.out and chat_id not in self._muted_chats:
            run_async(self._prepare_and_notify_message(message, chat_id))

        # Play sounds for incoming messages in unmuted chats
        if (
            not message.out
            and chat_id is not None
            and chat_id not in self._muted_chats
            and self._window_is_focused()
        ):
            if is_current_chat:
                self._sound_effects.play(SoundEvent.MESSAGE_RECEIVED)
            else:
                self._sound_effects.play(SoundEvent.MESSAGE_OTHER_CHAT)

        # Add to the visible message view only when the update belongs to the
        # currently selected forum topic (or the chat is not a forum thread).
        if is_current_chat and self._message_belongs_to_current_topic(message):
            current_session_token = self._chat_session_token
            run_async(self._prepare_and_add_message(message, chat_id, current_session_token))
            # Mark as read since we're viewing this chat
            if not message.out:
                run_async(self._client.mark_read(self._current_dialog.entity))

    def _message_belongs_to_current_topic(self, message: Any) -> bool:
        """Check whether a live update belongs to the currently opened forum topic."""
        topic = self._current_topic
        if topic is None:
            return True
        topic_id = int(getattr(topic, "id", 0))
        if int(getattr(message, "id", 0) or 0) == topic_id:
            return True
        reply_header = getattr(message, "reply_to", None)
        if reply_header is None:
            return False
        reply_top_id = getattr(reply_header, "reply_to_top_id", None)
        if reply_top_id is not None:
            return int(reply_top_id) == topic_id
        reply_message_id = getattr(reply_header, "reply_to_msg_id", None)
        return reply_message_id is not None and int(reply_message_id) == topic_id

    async def _prepare_and_add_message(
        self,
        message: Any,
        chat_id: int,
        session_token: int,
    ) -> None:
        """Fetch sender and reply message, then add the message row."""
        # Fetch sender if not available
        if not message.sender:
            try:
                sender = await message.get_sender()
                if sender:
                    message._sender = sender
            except Exception as e:
                logger.debug("Could not fetch sender: %s", e)

        # Fetch reply message if this is a reply
        if message.reply_to:
            try:
                reply_msg = await message.get_reply_message()
                if reply_msg:
                    message.reply_to_msg = reply_msg
            except Exception as e:
                logger.debug("Could not fetch reply message: %s", e)

        if self._chat_session_token != session_token:
            return
        if not self._current_dialog or self._current_dialog.id != chat_id:
            return

        GLib.idle_add(self._add_message_row, message)

        # Announce after adding (so sender info is available)
        self._announce_new_message(message, chat_id)

    async def _prepare_and_notify_message(self, message: Any, chat_id: int) -> None:
        """Fetch sender info if needed, then send a system notification."""
        if not message.sender:
            try:
                sender = await message.get_sender()
                if sender:
                    message._sender = sender
            except Exception as e:
                logger.debug("Could not fetch sender for notification: %s", e)

        sender_name = self._get_message_sender_name(message)
        chat_name = self._get_chat_notification_title(chat_id, message, sender_name)

        if message.text:
            preview = truncate_text(message.text, self._config.message_preview_length)
        else:
            preview = format_message_preview(message)

        body = preview
        if sender_name and sender_name != "Unknown" and sender_name != chat_name:
            body = f"{sender_name}: {preview}"

        notification_id = self._build_notification_id(chat_id, message)

        def notify(title=chat_name, body_text=body, notif_id=notification_id):
            self._send_system_notification(notif_id, title, body_text)
            return False

        GLib.idle_add(notify)

    def _build_notification_id(self, chat_id: int, message: Any) -> str:
        """Build a unique notification ID."""
        message_id = getattr(message, "id", None)
        if message_id:
            return f"message-{chat_id}-{message_id}"
        return f"message-{chat_id}-{GLib.uuid_string_random()}"

    def _get_chat_notification_title(self, chat_id: int, message: Any, sender_name: str) -> str:
        """Resolve the best title for a chat notification."""
        title = ""
        row = self._dialog_rows.get(chat_id)
        if row:
            title = row.dialog.name or ""

        if not title:
            for dialog in self._dialogs:
                if dialog.id == chat_id:
                    title = dialog.name or ""
                    break

        if not title:
            chat = getattr(message, "chat", None)
            if chat:
                title = getattr(chat, "title", "") or getattr(chat, "username", "")

        if not title and sender_name and sender_name != "Unknown":
            title = sender_name

        return title or "New message"

    def _send_system_notification(self, notification_id: str, title: str, body: str) -> None:
        """Send a system notification via the application."""
        if self._window_is_focused():
            return

        app = self.get_application()
        if not isinstance(app, Gio.Application):
            return

        self._sound_effects.play(SoundEvent.SYSTEM_NOTIFICATION)

        notification = Gio.Notification.new(title or "New message")
        if body:
            notification.set_body(body)
        notification.set_priority(Gio.NotificationPriority.NORMAL)

        app.send_notification(notification_id, notification)

    def _window_is_focused(self) -> bool:
        """Check if this window is currently focused/active."""
        try:
            is_active_attr = getattr(self, "is_active", None)
            if isinstance(is_active_attr, bool):
                return is_active_attr
            if callable(is_active_attr):
                return bool(is_active_attr())

            props = getattr(self, "props", None)
            if props and hasattr(props, "is_active"):
                return bool(props.is_active)

            return bool(self.get_property("is-active"))
        except Exception as e:
            logger.debug("Could not determine window focus: %s", e)
            return True

    def _announce_new_message(self, message: Any, chat_id: int) -> None:
        """Announce a new message to the screen reader."""
        is_muted = chat_id in self._muted_chats
        if self._config.announce_new_messages and not message.out and not is_muted:
            sender = self._get_message_sender_name(message)
            content = message.text or format_message_preview(message)
            include_sender = getattr(self._config, "announce_sender_name", True)
            sender_after = getattr(self._config, "sender_name_position", "before") == "after"
            if not include_sender:
                announcement = tr(f"New message: {content}")
            elif sender_after:
                announcement = tr(f"New message: {content}, {sender}")
            else:
                announcement = tr(f"New message from {sender}: {content}")

            def announce(text=announcement):
                self._announcer.announce(text)
                return False

            GLib.idle_add(announce)

    def _add_message_row(self, message: Any) -> bool:
        """Add a message row, extending an existing Telegram album when applicable."""
        if message.id and message.id in self._message_rows:
            return False
        grouped_id = getattr(message, "grouped_id", None)
        if grouped_id is not None:
            existing_rows = {id(row): row for row in self._message_rows.values()}
            album_row = next((row for row in existing_rows.values() if getattr(row, "grouped_id", None) == grouped_id), None)
            if album_row is not None:
                album_row.add_album_message(message)
                self._track_message_row(album_row, message)
                return False
        if message.text or message.media:
            row = MessageRow(message, self._media_manager, self._client, config=self._config)
            self._messages_listbox.append(row)
            self._track_message_row(row, message)
        return False  # Don't repeat

    def _on_message_edited_event(self, event) -> None:
        """Handle message edited event from Telegram.

        This is triggered when messages are edited externally,
        such as when bots update inline buttons.
        """
        message = event.message
        if not message or not message.id:
            return

        # Get the chat ID from the event
        chat_id = getattr(event, "chat_id", None) or getattr(message, "chat_id", None)
        if not chat_id:
            return

        # Only process if this is for the current chat
        if not self._current_dialog or self._current_dialog.id != chat_id:
            return

        def update_message_row():
            # Check if we have this message row tracked
            if message.id in self._message_rows:
                old_row = self._message_rows[message.id]
                if len(old_row.messages) > 1:
                    old_row.replace_album_message(message)
                    self._track_message_row(old_row, message)
                else:
                    index = old_row.get_index()
                    self._messages_listbox.remove(old_row)
                    new_row = MessageRow(message, self._media_manager, self._client, config=self._config)
                    self._messages_listbox.insert(new_row, index)
                    self._track_message_row(new_row, message)
                logger.debug("Updated message row %d with edited content", message.id)
            return False

        GLib.idle_add(update_message_row)

    def _on_message_read_event(self, event) -> None:
        """Handle message read event."""
        # event.max_id contains the ID of the last read message
        # All messages with ID <= max_id have been read
        max_id = event.max_id
        chat_id = event.chat_id

        # Only process if this is for the current chat
        if not self._current_dialog or self._current_dialog.id != chat_id:
            return

        # Update read status for all outgoing messages up to max_id
        def update_read_status():
            for msg_id, row in list(self._message_rows.items()):
                if msg_id <= max_id and row.message.out and not row.is_read:
                    row.mark_as_read()
            return False

        GLib.idle_add(update_read_status)

    async def _prepare_user_update_event(self, event) -> None:
        """Fetch user information for a user update event if needed."""
        user = getattr(event, "user", None) or getattr(event, "sender", None)
        if not user:
            try:
                user = await event.get_user()
            except Exception as e:
                logger.debug("Could not fetch user update sender: %s", e)
                return

        GLib.idle_add(self._apply_user_update_event, event, user)

    def _apply_user_update_event(self, event, user: Any) -> bool:
        """Apply user update changes on the GTK main thread."""
        user_id = getattr(user, "id", None)
        current_chat = self._current_dialog
        is_current_chat_user = bool(
            current_chat
            and getattr(current_chat, "id", None) == user_id
        )
        previous_status = (
            self._last_chat_user_status.get(current_chat.id)
            if is_current_chat_user
            else None
        )

        if user_id:
            for row in self._dialog_rows.values():
                entity = getattr(row.dialog, "entity", None)
                if entity and getattr(entity, "id", None) == user_id:
                    row.update_user_status(user)
                    break

        if is_current_chat_user:
            from telethon.tl.types import User

            entity = getattr(current_chat, "entity", None)
            if isinstance(entity, User) and not getattr(entity, "bot", False):
                if hasattr(user, "status"):
                    entity.status = user.status
                new_status = self._client.format_user_status(entity)
                if previous_status is None:
                    previous_status = new_status
                self._last_chat_user_status[current_chat.id] = new_status
                if (
                    self._config.typing_announcements_enabled
                    and previous_status != new_status
                ):
                    chat_name = current_chat.name or self._get_entity_name(entity)
                    self._announcer.announce_polite(f"{chat_name}: {new_status}")

        self._maybe_announce_typing_event(event, user)
        return False

    def _join_names(self, names: list[str]) -> str:
        """Join a list of names into a natural-language string."""
        names = [name for name in names if name]
        if not names:
            return ""
        if len(names) == 1:
            return names[0]
        if len(names) == 2:
            return f"{names[0]} and {names[1]}"
        return f"{', '.join(names[:-1])}, and {names[-1]}"

    def _format_typing_summary(self, activities: dict[int, tuple[str, str, float]]) -> str:
        """Build a readable summary of current chat activity."""
        grouped: dict[str, list[str]] = {"typing": [], "recording": [], "uploading": []}
        for name, kind, _expires_at in activities.values():
            if kind in grouped:
                grouped[kind].append(name)

        parts: list[str] = []

        for kind, singular, plural in (
            ("typing", "is typing", "are typing"),
            ("recording", "is recording audio", "are recording audio"),
            ("uploading", "is uploading", "are uploading"),
        ):
            names = sorted(set(grouped[kind]))
            if not names:
                continue
            joined = self._join_names(names)
            verb = singular if len(names) == 1 else plural
            parts.append(f"{joined} {verb}")

        return "; ".join(parts)

    def _maybe_announce_typing_event(self, event, user: Any) -> None:
        """Announce typing/recording/uploading activity for the current chat."""
        if not self._config.typing_announcements_enabled or not self._current_dialog:
            return

        chat_id = getattr(event, "chat_id", None) or getattr(event, "user_id", None)
        if chat_id != self._current_dialog.id:
            return

        user_id = getattr(user, "id", None)
        if not user_id:
            return

        timeout_seconds = max(1.0, float(self._config.typing_activity_timeout_seconds))
        now = time.monotonic()

        chat_state = self._typing_activity_state.setdefault(chat_id, {})

        # Expire stale entries first so summaries stay honest.
        expired_user_ids = [
            active_user_id
            for active_user_id, (_name, _kind, expires_at) in chat_state.items()
            if expires_at <= now
        ]
        for active_user_id in expired_user_ids:
            chat_state.pop(active_user_id, None)

        # Compare against the currently active summary after pruning stale state,
        # not the last announced summary from some earlier moment.
        previous_summary = self._format_typing_summary(chat_state)
        self._last_typing_summary[chat_id] = previous_summary

        sender_name = self._get_entity_name(user)
        previous_activity = chat_state.get(user_id)

        if getattr(event, "cancel", False):
            chat_state.pop(user_id, None)
        elif getattr(event, "typing", False):
            chat_state[user_id] = (sender_name, "typing", now + timeout_seconds)
        elif getattr(event, "recording", False):
            chat_state[user_id] = (sender_name, "recording", now + timeout_seconds)
        elif getattr(event, "uploading", False):
            chat_state[user_id] = (sender_name, "uploading", now + timeout_seconds)
        else:
            return

        current_summary = self._format_typing_summary(chat_state)
        self._last_typing_summary[chat_id] = current_summary

        if current_summary != previous_summary:
            if current_summary:
                self._announcer.announce_polite(current_summary)
            elif previous_activity:
                _name, previous_kind, _expires_at = previous_activity
                stopped_text = {
                    "typing": "stopped typing",
                    "recording": "stopped recording audio",
                    "uploading": "stopped uploading",
                }.get(previous_kind, "activity stopped")
                self._announcer.announce_polite(f"{sender_name} {stopped_text}")

    def _on_user_update_event(self, event) -> None:
        """Handle user status and typing update events."""
        user = getattr(event, "user", None) or getattr(event, "sender", None)
        if user:
            GLib.idle_add(self._apply_user_update_event, event, user)
        else:
            run_async(self._prepare_user_update_event(event))

    # =========================================================================
    # Actions
    # =========================================================================

    def _on_search_clicked(self, button: Gtk.Button | None) -> None:
        """Open search dialog."""
        dialog = SearchDialog(
            parent=self,
            client=self._client,
            on_select=self._on_search_select,
            on_view_profile=self._on_search_view_profile,
        )
        dialog.present()

    @staticmethod
    def _parse_telegram_link(url: str) -> dict[str, Any] | None:
        """Parse supported Telegram chat/message links without opening a browser."""
        try:
            parsed = urlparse(url)
            host = (parsed.hostname or "").lower()
            query = parse_qs(parsed.query)

            if parsed.scheme == "tg" and parsed.netloc.lower() == "resolve":
                username = (query.get("domain") or [None])[0]
                post = (query.get("post") or [None])[0]
                if not username:
                    return None
                return {
                    "entity": username,
                    "message_id": int(post) if post and post.isdigit() else None,
                }

            if host not in {
                "t.me", "www.t.me", "telegram.me", "www.telegram.me"
            }:
                return None

            parts = [
                unquote(part) for part in parsed.path.split("/") if part
            ]
            if parts and parts[0].lower() == "s":
                parts = parts[1:]
            if not parts:
                return None

            if parts[0].lower() == "c":
                if len(parts) < 2 or not parts[1].isdigit():
                    return None
                channel_id = int(parts[1])
                target: dict[str, Any] = {
                    "entity": -1_000_000_000_000 - channel_id,
                    "message_id": None,
                }
                numeric_tail = [part for part in parts[2:] if part.isdigit()]
                if numeric_tail:
                    target["message_id"] = int(numeric_tail[-1])
                return target

            username = parts[0].lstrip("@")
            if not username or username.startswith("+"):
                return None
            target = {"entity": username, "message_id": None}
            if len(parts) >= 2 and parts[1].isdigit():
                target["message_id"] = int(parts[-1]) if parts[-1].isdigit() else None
            return target
        except (TypeError, ValueError):
            return None

    def _open_telegram_link(self, url: str) -> bool:
        """Handle Telegram deep links internally; return False for other URLs."""
        try:
            parsed = urlparse(url)
        except ValueError:
            return False
        host = (parsed.hostname or "").lower()
        is_telegram_link = (
            host in {"t.me", "www.t.me", "telegram.me", "www.telegram.me"}
            or (parsed.scheme == "tg" and parsed.netloc.lower() == "resolve")
        )
        if not is_telegram_link:
            return False

        target = self._parse_telegram_link(url)
        if target is None:
            self._announcer.announce(
                "This type of Telegram link is not supported for in-app navigation"
            )
            return True

        run_async(self._navigate_telegram_link(target))
        return True

    async def _navigate_telegram_link(self, target: dict[str, Any]) -> None:
        """Open a Telegram chat and, when present, focus its linked message."""
        if self._client is None:
            self._announcer.announce("Telegram is not connected")
            return

        entity_key = target.get("entity")
        message_id = target.get("message_id")
        try:
            entity = await self._client.get_entity(entity_key)
        except Exception as error:
            logger.warning("Could not resolve Telegram link target %r: %s", entity_key, error)
            entity = None
        if entity is None:
            self._announcer.announce("Could not find the Telegram chat from this link")
            return

        try:
            dialog_id = int(tl_utils.get_peer_id(entity))
        except (TypeError, ValueError):
            dialog_id = int(getattr(entity, "id", 0) or 0)
        dialog = next(
            (
                item for item in self._all_dialogs
                if int(getattr(item, "id", 0) or 0) == dialog_id
            ),
            None,
        )
        if dialog is None:
            dialog = self._create_dialog_stub(entity)
            # Dialog.id uses Telethon's marked peer ID (not the raw entity ID).
            dialog.id = dialog_id

        same_chat = (
            self._current_dialog is not None
            and int(getattr(self._current_dialog, "id", 0) or 0) == dialog_id
            and self._current_topic is None
        )
        if not same_chat:
            self._clear_selected_messages()
            self._active_hashtag_filter = None
            self._hashtag_search_generation += 1
            self._current_dialog = dialog
            self._current_topic = None
            self._remember_current_chat_user_status()
            self._chat_session_token += 1
            self._message_entry_return_row = None
            self._message_entry_return_session_token = None
            self._messages_loading = True
            self._initial_focus_pending = True
            self._pending_message_navigation = None
            row = self._dialog_rows.get(dialog_id)
            if row is not None:
                self._chat_listbox.select_row(row)
            self._show_chat_view()
            self._topics_scrolled.set_visible(False)
            self._messages_scrolled.set_visible(True)
            self._back_to_topics_button.set_visible(False)
            await self._load_messages()

        session_token = self._chat_session_token
        if message_id is None:
            self._announcer.announce(
                f"Opened Telegram chat {getattr(dialog, 'name', 'chat')}"
            )
            return

        existing_row = self._message_rows.get(int(message_id))
        if existing_row is not None and existing_row.get_parent() is self._messages_listbox:
            target_message = existing_row.message
        else:
            try:
                nearby = await self._client.get_messages(
                    entity, limit=1, offset_id=int(message_id) + 1
                )
            except Exception as error:
                logger.warning(
                    "Could not load Telegram message %s from %r: %s",
                    message_id, entity_key, error,
                )
                nearby = []

            target_message = next(
                (
                    item for item in nearby
                    if int(getattr(item, "id", 0) or 0) == int(message_id)
                ),
                None,
            )

        if (
            target_message is None
            or self._chat_session_token != session_token
            or self._current_dialog is None
            or int(getattr(self._current_dialog, "id", 0) or 0) != dialog_id
        ):
            self._announcer.announce(
                f"Could not find message {message_id} in the Telegram chat"
            )
            return

        def focus_target_message() -> bool:
            if (
                self._chat_session_token != session_token
                or self._current_dialog is None
                or int(getattr(self._current_dialog, "id", 0) or 0) != dialog_id
            ):
                return False

            target_row = self._message_rows.get(int(message_id))
            if target_row is None or target_row.get_parent() is not self._messages_listbox:
                target_row = MessageRow(
                    target_message,
                    self._media_manager,
                    self._client,
                    config=self._config,
                )
                insert_index = 0
                sibling = self._messages_listbox.get_first_child()
                while sibling is not None:
                    sibling_message = getattr(sibling, "message", None)
                    sibling_id = int(getattr(sibling_message, "id", 0) or 0)
                    if sibling_id > int(message_id):
                        break
                    insert_index += 1
                    sibling = sibling.get_next_sibling()
                self._messages_listbox.insert(target_row, insert_index)
                self._track_message_row(target_row, target_message)

            self._focus_message_row(target_row)
            sender = self._get_message_sender_name(target_message)
            self._announcer.announce(
                f"Opened message {message_id} from {sender}"
            )
            return False

        GLib.idle_add(focus_target_message)

    def _on_search_view_profile(self, entity: Any) -> None:
        """Handle view profile from search dialog."""
        self._show_profile_dialog(entity)

    def _on_search_select(self, entity: Any) -> None:
        """Handle selection from search dialog."""
        # Check if we already have a dialog with this entity
        entity_id = getattr(entity, "id", None)
        if entity_id:
            for dialog in self._dialogs:
                if dialog.entity.id == entity_id:
                    # Select the existing dialog
                    row = self._dialog_rows.get(dialog.id)
                    if row:
                        self._chat_listbox.select_row(row)
                        self._on_chat_activated(self._chat_listbox, row)
                    return

        # Start a new conversation
        self._announcer.announce(f"Starting conversation with {self._get_entity_name(entity)}")
        create_task_with_callback(
            self._start_conversation(entity),
            lambda _: None,
            self._on_start_conversation_error,
        )

    async def _start_conversation(self, entity: Any) -> None:
        """Start a new conversation with an entity."""
        pseudo_dialog = self._create_dialog_stub(entity)

        # Set this as current dialog and show the chat view
        self._current_dialog = pseudo_dialog
        self._remember_current_chat_user_status()
        self._chat_session_token += 1
        self._show_chat_view()

        # Clear existing messages
        while True:
            row = self._messages_listbox.get_first_child()
            if row is None:
                break
            self._messages_listbox.remove(row)
        self._message_rows.clear()

        # Try to load any existing messages
        messages = await self._client.get_messages(entity, limit=self._config.max_messages_to_load)

        if messages:
            pseudo_dialog.message = messages[0]

            def add_pseudo_dialog() -> bool:
                self._upsert_dialog(pseudo_dialog, move_to_top=True)
                return False

            GLib.idle_add(add_pseudo_dialog)

        visible_messages = [message for message in reversed(messages) if message.text or message.media]
        for album_messages in group_consecutive_album_messages(visible_messages):
            row = MessageRow(
                album_messages[0], self._media_manager, self._client,
                grouped_messages=album_messages, config=self._config,
            )
            self._messages_listbox.append(row)
            self._track_message_row(row, album_messages[0])

        # Focus message entry
        self._message_entry.grab_focus()
        self._announcer.announce(f"Opened chat with {pseudo_dialog.name}")

    def _on_start_conversation_error(self, error: Exception) -> None:
        """Handle error starting conversation."""
        self._announcer.announce(f"Failed to start conversation: {error}")
        logger.exception("Failed to start conversation: %s", error)

    def _get_entity_name(self, entity: Any) -> str:
        """Get display name for an entity."""
        if hasattr(entity, "first_name"):
            name = entity.first_name or ""
            if entity.last_name:
                name += " " + entity.last_name
            return name or "Unknown"
        elif hasattr(entity, "title"):
            return entity.title or "Unknown"
        return "Unknown"

    def _on_attach_clicked(self, button: Gtk.Button) -> None:
        """Open file chooser for attachment."""
        if not self._current_dialog:
            self._announcer.announce("No chat selected")
            return
        if not self._compose_box.get_visible():
            self._announcer.announce("This channel does not allow attachments")
            return

        if self._editing_message:
            self._announcer.announce("Finish editing before adding attachments")
            return

        # Create file dialog
        dialog = Gtk.FileDialog()
        dialog.set_title(tr("Select file to attach"))
        dialog.set_modal(True)

        # Open file chooser
        dialog.open_multiple(self, None, self._on_file_selected)

    def _on_file_selected(self, dialog: Gtk.FileDialog, result: Any) -> None:
        """Handle file selection from dialog."""
        try:
            files = dialog.open_multiple_finish(result)
            file_paths: list[Path] = []
            for index in range(files.get_n_items()):
                file = files.get_item(index)
                if file:
                    file_path = file.get_path()
                    if file_path:
                        file_paths.append(Path(file_path))

            self._queue_pending_attachments(file_paths)
        except GLib.Error as e:
            # User cancelled or error
            if e.code != 2:  # Not "cancelled" error
                logger.error("File dialog error: %s", e)

    def _send_file(self, file_path: Path) -> None:
        """Send a file to the current chat."""
        if not self._current_dialog:
            return
        if not self._compose_box.get_visible():
            self._announcer.announce("This channel does not allow attachments")
            return

        filename = file_path.name
        self._announcer.announce(f"Sending {filename}")

        create_task_with_callback(
            self._media_manager.upload_file(
                self._current_dialog.entity,
                file_path,
                reply_to=self._get_compose_reply_to_id(),
                progress_callback=self._on_upload_progress,
            ),
            self._on_file_sent,
            self._on_file_send_error,
        )

    def _send_files(self, file_paths: list[Path]) -> None:
        """Send one or more files to the current chat."""
        if not file_paths or not self._current_dialog:
            return
        if not self._compose_box.get_visible():
            self._announcer.announce("This channel does not allow attachments")
            return

        if len(file_paths) == 1:
            self._send_file(file_paths[0])
            return

        create_task_with_callback(
            self._send_files_async(
                self._current_dialog.entity,
                file_paths,
                self._get_compose_reply_to_id(),
            ),
            self._on_files_sent,
            self._on_file_send_error,
        )

    async def _send_files_async(
        self, entity: Any, file_paths: list[Path], reply_to: int | None = None
    ) -> list[Any]:
        """Upload multiple files sequentially, preserving forum topic context."""
        messages = []
        for file_path in file_paths:
            messages.append(
                await self._media_manager.upload_file(
                    entity,
                    file_path,
                    reply_to=reply_to,
                    progress_callback=self._on_upload_progress,
                )
            )
        return messages

    def _on_upload_progress(self, current: int, total: int) -> None:
        """Handle upload progress."""
        # Could show a progress indicator in the UI
        if total > 0:
            percent = int((current / total) * 100)
            if percent % 25 == 0:  # Announce at 25%, 50%, 75%, 100%
                logger.debug("Upload progress: %d%%", percent)

    def _on_file_sent(self, message: Any) -> None:
        """Handle successful file send."""
        self._set_compose_controls_sensitive(True)

        # Add message to list
        row = MessageRow(message, self._media_manager, self._client, config=self._config)
        self._messages_listbox.append(row)
        self._track_message_row(row, message)

        # Update the dialog in the chat list
        if self._current_dialog:
            self._current_dialog.message = message
            dialog_row = self._dialog_rows.get(self._current_dialog.id)
            if dialog_row:
                dialog_row.update_dialog(self._current_dialog)
            self._move_dialog_to_top(self._current_dialog.id)

        self._sound_effects.play(SoundEvent.MESSAGE_SENT)
        self._announcer.announce("File sent")
        self._message_entry.grab_focus()

    def _on_files_sent(self, messages: list[Any]) -> None:
        """Handle successful multi-file send."""
        self._set_compose_controls_sensitive(True)
        if not messages:
            return

        for message in messages:
            row = MessageRow(message, self._media_manager, self._client, config=self._config)
            self._messages_listbox.append(row)
            self._track_message_row(row, message)

        if self._current_dialog:
            self._current_dialog.message = messages[-1]
            dialog_row = self._dialog_rows.get(self._current_dialog.id)
            if dialog_row:
                dialog_row.update_dialog(self._current_dialog)
            self._move_dialog_to_top(self._current_dialog.id)

        self._sound_effects.play(SoundEvent.MESSAGE_SENT)
        self._announcer.announce(f"Sent {len(messages)} files")
        self._message_entry.grab_focus()

    def _on_file_send_error(self, error: Exception) -> None:
        """Handle file send error."""
        self._set_compose_controls_sensitive(True)
        self._announcer.announce(f"Failed to send file: {error}")
        logger.exception("Failed to send file: %s", error)

    def _on_voice_recording_complete(self, voice_path: Path, duration_seconds: int) -> None:
        """Handle completed voice recording."""
        if not self._current_dialog:
            self._announcer.announce("No chat selected")
            return
        if not self._compose_box.get_visible():
            self._announcer.announce("This channel does not allow voice messages")
            return

        self._set_compose_controls_sensitive(False)
        self._announcer.announce("Sending voice message")

        reply_to = self._get_compose_reply_to_id()
        create_task_with_callback(
            self._media_manager.send_voice(
                self._current_dialog.entity,
                voice_path,
                duration_seconds=duration_seconds,
                reply_to=reply_to,
            ),
            self._on_voice_sent,
            self._on_voice_send_error,
        )

    def _on_voice_recording_cancelled(self) -> None:
        """Handle cancelled voice recording."""
        self._set_compose_controls_sensitive(True)
        self._announcer.announce("Voice recording cancelled")
        self._message_entry.grab_focus()

    def _on_voice_sent(self, message: Any) -> None:
        """Handle successful voice message send."""
        self._set_compose_controls_sensitive(True)

        # Add message to list
        row = MessageRow(message, self._media_manager, self._client, config=self._config)
        self._messages_listbox.append(row)
        self._track_message_row(row, message)

        # Update the dialog in the chat list
        if self._current_dialog:
            self._current_dialog.message = message
            dialog_row = self._dialog_rows.get(self._current_dialog.id)
            if dialog_row:
                dialog_row.update_dialog(self._current_dialog)
            self._move_dialog_to_top(self._current_dialog.id)

        self._sound_effects.play(SoundEvent.MESSAGE_SENT)
        self._announcer.announce("Voice message sent")
        self._message_entry.grab_focus()

    def _on_voice_send_error(self, error: Exception) -> None:
        """Handle voice message send error."""
        self._set_compose_controls_sensitive(True)
        self._announcer.announce(f"Failed to send voice message: {error}")
        logger.exception("Failed to send voice message: %s", error)

    def _on_mark_as_read(self, action: Gio.SimpleAction, param: None) -> None:
        """Mark the target chat as read."""
        target = self._get_context_menu_target()
        if not target:
            return

        chat_name = target.name or "this chat"
        chat_id = target.id
        # Pass the last message to mark all messages up to it as read
        last_message = target.message if hasattr(target, "message") else None

        async def mark_target_read() -> bool:
            await self._client.mark_read(target.entity, last_message)
            await self._client.mark_dialog_unread(target.entity, unread=False)
            return True

        create_task_with_callback(
            mark_target_read(),
            lambda result: self._on_mark_read_complete(result, chat_name, chat_id, target),
            lambda error: self._on_mark_read_error(error, chat_name),
        )

    def _on_mark_chat_unread(self, action: Gio.SimpleAction, param: None) -> None:
        """Mark the context-menu chat as unread."""
        target = self._get_context_menu_target()
        if target is None:
            return
        name = target.name or "chat"

        def completed(success: Any) -> None:
            if success:
                raw_dialog = getattr(target, "dialog", None)
                if raw_dialog is not None and hasattr(raw_dialog, "unread_mark"):
                    raw_dialog.unread_mark = True
                row = self._dialog_rows.get(target.id)
                if row is not None:
                    row.update_dialog(target)
                self._announcer.announce(f"{name} marked as unread")
            else:
                self._announcer.announce(f"Could not mark {name} as unread")

        create_task_with_callback(
            self._client.mark_dialog_unread(target.entity, unread=True),
            completed,
            lambda error: self._announcer.announce(f"Failed to mark chat unread: {error}"),
        )

    def _on_toggle_pin_dialog(self, action: Gio.SimpleAction, param: None) -> None:
        """Pin or unpin the target conversation."""
        target = self._get_context_menu_target()
        if target is None:
            return
        pinned = not bool(getattr(target, "pinned", False))
        name = target.name or "chat"

        def completed(success: Any) -> None:
            if success:
                target.pinned = pinned
                self._all_dialogs.sort(key=lambda item: not bool(getattr(item, "pinned", False)))
                self._render_dialog_list()
                pin_status = tr("pinned to top") if pinned else tr("unpinned")
                self._announcer.announce(f"{name}: {pin_status}")
            else:
                self._announcer.announce(f"Could not change pin state for {name}")

        create_task_with_callback(
            self._client.set_dialog_pinned(target.entity, pinned),
            completed,
            lambda error: self._announcer.announce(f"Failed to pin chat: {error}"),
        )

    def _on_move_chat_to_folder(
        self, action: Gio.SimpleAction, parameter: GLib.Variant
    ) -> None:
        """Add the selected chat to or remove it from a custom folder."""
        target = self._get_context_menu_target()
        if target is None or parameter is None:
            return
        requested_id = parameter.get_int32()
        folder_id = abs(requested_id)
        included = requested_id > 0
        folder = next(
            (item for item in self._folder_filters if int(getattr(item, "id", 0)) == folder_id),
            None,
        )
        if folder is None:
            self._announcer.announce("The selected folder no longer exists")
            return
        folder_title = self._folder_title(folder)
        async def update_membership() -> bool:
            current_folder_id = int(self._selected_folder_id)
            if included and current_folder_id > 1 and current_folder_id != folder_id:
                await self._client.set_dialog_folder_membership(
                    target.entity, current_folder_id, included=False
                )
            return await self._client.set_dialog_folder_membership(
                target.entity, folder_id, included=included
            )

        create_task_with_callback(
            update_membership(),
            lambda _result: self._on_chat_folder_membership_updated(
                folder_title, included
            ),
            lambda error: self._announcer.announce(f"Failed to update folder: {error}"),
        )

    def _on_chat_folder_membership_updated(self, folder_title: str, included: bool) -> None:
        async def refresh_filters() -> list[Any]:
            return await self._client.get_dialog_filters()

        create_task_with_callback(
            refresh_filters(),
            lambda filters: self._finish_chat_folder_membership_update(
                filters, folder_title, included
            ),
            lambda error: self._announcer.announce(f"Folder list refresh failed: {error}"),
        )

    def _finish_chat_folder_membership_update(
        self, filters: list[Any], folder_title: str, included: bool
    ) -> None:
        self._folder_filters = filters
        self._build_folder_rows()
        self._render_dialog_list()
        membership_status = tr("added to") if included else tr("removed from")
        self._announcer.announce(f"Chat {membership_status} {folder_title}")

    def _on_toggle_archive_dialog(self, action: Gio.SimpleAction, param: None) -> None:
        """Archive or unarchive the target conversation."""
        target = self._get_context_menu_target()
        if target is None:
            return
        archived = not self._is_dialog_archived(target)
        name = target.name or "chat"

        def completed(_result: Any) -> None:
            if archived:
                self._archived_dialog_ids.add(target.id)
            else:
                self._archived_dialog_ids.discard(target.id)
            raw_dialog = getattr(target, "dialog", None)
            if raw_dialog is not None and hasattr(raw_dialog, "folder_id"):
                raw_dialog.folder_id = 1 if archived else 0
            self._build_folder_rows()
            self._render_dialog_list()
            archive_status = tr("archived") if archived else tr("moved out of Archive")
            self._announcer.announce(f"{name}: {archive_status}")

        create_task_with_callback(
            self._client.archive_dialog(target.entity, archived=archived),
            completed,
            lambda error: self._announcer.announce(f"Failed to archive chat: {error}"),
        )

    def _on_mark_read_complete(
        self, result: Any, chat_name: str, chat_id: int, dialog: Any
    ) -> None:
        """Handle mark as read completion."""
        if result:
            # Update the dialog's unread count
            dialog.unread_count = 0
            if hasattr(dialog, "unread_mark"):
                dialog.unread_mark = False
            raw_dialog = getattr(dialog, "dialog", None)
            if raw_dialog is not None and hasattr(raw_dialog, "unread_mark"):
                raw_dialog.unread_mark = False

            # Update the UI
            row = self._dialog_rows.get(chat_id)
            if row:
                row.update_dialog(dialog)

            self._update_folder_counts()
            self._announcer.announce(f"{chat_name} marked as read")
            if self._mark_read_advance_chat:
                self._mark_read_advance_chat = False
                current_row = self._dialog_rows.get(chat_id)
                next_row = (
                    current_row.get_next_sibling()
                    if current_row is not None
                    else None
                )
                while next_row is not None and not isinstance(next_row, ChatRow):
                    next_row = next_row.get_next_sibling()
                if not isinstance(next_row, ChatRow):
                    next_row = self._chat_listbox.get_first_child()
                    while next_row is not None and not isinstance(next_row, ChatRow):
                        next_row = next_row.get_next_sibling()
                if isinstance(next_row, ChatRow):
                    self._chat_listbox.select_row(next_row)
                    next_row.grab_focus()
        else:
            self._mark_read_advance_chat = False
            self._announcer.announce(f"Failed to mark {chat_name} as read")

    def _on_mark_read_error(self, error: Exception, chat_name: str) -> None:
        """Handle mark as read error."""
        self._mark_read_advance_chat = False
        self._announcer.announce(f"Failed to mark {chat_name} as read: {error}")
        logger.exception("Failed to mark chat as read: %s", error)

    def _on_toggle_mute(self, action: Gio.SimpleAction, param: None) -> None:
        """Toggle mute state for the target chat."""
        target = self._get_context_menu_target()
        if not target:
            return

        chat_name = target.name or "this chat"
        chat_id = target.id
        # Check current state and toggle
        currently_muted = chat_id in self._muted_chats
        new_mute_state = not currently_muted
        create_task_with_callback(
            self._client.mute_chat(target.entity, mute=new_mute_state),
            lambda success: self._on_mute_complete(success, chat_name, chat_id, new_mute_state),
            lambda error: self._on_mute_error(error, new_mute_state),
        )

    def _on_mute_complete(self, success: bool, chat_name: str, chat_id: int, muted: bool) -> None:
        """Handle mute/unmute completion."""
        if success:
            if muted:
                self._muted_chats.add(chat_id)
            else:
                self._muted_chats.discard(chat_id)

            # Update the row's muted indicator
            row = self._dialog_rows.get(chat_id)
            if row:
                row.set_muted(muted)

            action = "muted" if muted else "unmuted"
            self._announcer.announce(f"{chat_name} {action}")
        else:
            action = "mute" if muted else "unmute"
            self._announcer.announce(f"Failed to {action} {chat_name}")

    def _on_mute_error(self, error: Exception, muting: bool) -> None:
        """Handle mute/unmute error."""
        action = "mute" if muting else "unmute"
        self._announcer.announce(f"Failed to {action} chat: {error}")
        logger.exception("Failed to %s chat: %s", action, error)

    def _on_leave_chat(self, action: Gio.SimpleAction, param: None) -> None:
        """Leave target chat (group/channel)."""
        target = self._get_context_menu_target()
        if not target:
            return

        # Store target for use in confirmation callback
        self._action_target_dialog = target
        chat_name = target.name or "this chat"

        # Create confirmation dialog
        dialog = Gtk.AlertDialog()
        dialog.set_message(tr(f"Leave {chat_name}?"))
        dialog.set_detail(tr("You will no longer receive messages from this group or channel."))
        dialog.set_buttons([tr("Cancel"), tr("Leave")])
        dialog.set_default_button(0)
        dialog.set_cancel_button(0)

        dialog.choose(self, None, self._on_leave_chat_response)

    def _on_leave_chat_response(self, dialog: Gtk.AlertDialog, result: Any) -> None:
        """Handle leave chat confirmation response."""
        try:
            response = dialog.choose_finish(result)
            if response == 1:  # "Leave" button
                self._do_leave_chat()
        except GLib.Error:
            self._action_target_dialog = None  # Clear on cancel

    def _do_leave_chat(self) -> None:
        """Perform the leave chat action."""
        target = self._action_target_dialog
        if not target:
            return

        chat_name = target.name or "chat"
        self._announcer.announce(f"Leaving {chat_name}")

        create_task_with_callback(
            self._client.delete_dialog(target.entity, revoke=False),
            lambda _: self._on_chat_left(target),
            self._on_leave_chat_error,
        )

    def _on_chat_left(self, target: Any) -> None:
        """Handle successful leave."""
        chat_name = target.name if target else "chat"
        dialog_id = target.id

        # Remove from dialogs list
        self._dialogs = [d for d in self._dialogs if d.id != dialog_id]

        # Remove from UI
        row = self._dialog_rows.get(dialog_id)
        if row:
            self._chat_listbox.remove(row)
            del self._dialog_rows[dialog_id]

        # Clear current chat view if this was the open chat
        if self._current_dialog and self._current_dialog.id == dialog_id:
            self._current_dialog = None
            self._placeholder.set_visible(True)
            self._chat_view.set_visible(False)

            # Clear messages
            while True:
                row = self._messages_listbox.get_first_child()
                if row is None:
                    break
                self._messages_listbox.remove(row)

        self._action_target_dialog = None
        self._announcer.announce(f"Left {chat_name}")
        self._chat_listbox.grab_focus()

    def _on_leave_chat_error(self, error: Exception) -> None:
        """Handle leave chat error."""
        self._announcer.announce(f"Failed to leave chat: {error}")
        logger.exception("Failed to leave chat: %s", error)

    def _on_delete_chat_for_me(self, action: Gio.SimpleAction, param: None) -> None:
        """Delete target chat just for me."""
        self._show_delete_chat_confirmation(revoke=False)

    def _on_delete_chat_for_both(self, action: Gio.SimpleAction, param: None) -> None:
        """Delete target chat for both parties."""
        self._show_delete_chat_confirmation(revoke=True)

    def _show_delete_chat_confirmation(self, revoke: bool) -> None:
        """Show delete chat confirmation dialog."""
        target = self._get_context_menu_target()
        if not target:
            return

        # Store target and revoke flag for use in confirmation callback
        self._action_target_dialog = target
        self._delete_chat_revoke = revoke
        chat_name = target.name or "this chat"

        # Create confirmation dialog
        dialog = Gtk.AlertDialog()
        if revoke:
            dialog.set_message(tr(f"Delete conversation with {chat_name} for both?"))
            dialog.set_detail(
                tr(
                    "This will delete the chat history for you and the other person. "
                    "This action cannot be undone."
                )
            )
        else:
            dialog.set_message(tr(f"Delete conversation with {chat_name}?"))
            dialog.set_detail(
                tr(
                    "This will delete the chat history just for you. "
                    "The other person will still have the conversation."
                )
            )
        dialog.set_buttons([tr("Cancel"), tr("Delete")])
        dialog.set_default_button(0)
        dialog.set_cancel_button(0)

        dialog.choose(self, None, self._on_delete_chat_response)

    def _on_delete_chat_response(self, dialog: Gtk.AlertDialog, result: Any) -> None:
        """Handle delete chat confirmation response."""
        try:
            response = dialog.choose_finish(result)
            if response == 1:  # "Delete" button
                self._do_delete_chat()
        except GLib.Error:
            self._action_target_dialog = None  # Clear on cancel
            self._delete_chat_revoke = False

    def _do_delete_chat(self) -> None:
        """Perform the delete chat action."""
        target = self._action_target_dialog
        if not target:
            return

        revoke = getattr(self, "_delete_chat_revoke", False)
        chat_name = target.name or "chat"
        self._announcer.announce(f"Deleting conversation with {chat_name}")

        create_task_with_callback(
            self._client.delete_dialog(target.entity, revoke=revoke),
            lambda _: self._on_chat_deleted(target),
            self._on_delete_chat_error,
        )

    def _on_chat_deleted(self, target: Any) -> None:
        """Handle successful delete."""
        chat_name = target.name if target else "chat"
        dialog_id = target.id

        # Remove from dialogs list
        self._dialogs = [d for d in self._dialogs if d.id != dialog_id]

        # Remove from UI
        row = self._dialog_rows.get(dialog_id)
        if row:
            self._chat_listbox.remove(row)
            del self._dialog_rows[dialog_id]

        # Clear current chat view if this was the open chat
        if self._current_dialog and self._current_dialog.id == dialog_id:
            self._current_dialog = None
            self._placeholder.set_visible(True)
            self._chat_view.set_visible(False)

            # Clear messages
            while True:
                row = self._messages_listbox.get_first_child()
                if row is None:
                    break
                self._messages_listbox.remove(row)

        self._action_target_dialog = None
        self._delete_chat_revoke = False
        self._announcer.announce(f"Deleted conversation with {chat_name}")
        self._chat_listbox.grab_focus()

    def _on_delete_chat_error(self, error: Exception) -> None:
        """Handle delete chat error."""
        self._action_target_dialog = None
        self._delete_chat_revoke = False
        self._announcer.announce(f"Failed to delete chat: {error}")
        logger.exception("Failed to delete chat: %s", error)

    def _get_context_message_and_chat(self) -> tuple[Any, Any]:
        return (
            getattr(self, "_context_menu_message", None),
            getattr(self, "_context_menu_message_chat", None),
        )

    def _on_copy_context_message_text(self, action: Gio.SimpleAction, param: None) -> None:
        message, _chat = self._get_context_message_and_chat()
        if message is None or not getattr(message, "text", None):
            return
        display = Gdk.Display.get_default()
        if display is None:
            self._announcer.announce("System clipboard is unavailable")
            return
        display.get_clipboard().set(message.text)
        self._announcer.announce("Message text copied to clipboard")

    def _on_copy_context_message_link(self, action: Gio.SimpleAction, param: None) -> None:
        message, entity = self._get_context_message_and_chat()
        if message is None or entity is None:
            return
        username = getattr(entity, "username", None)
        if username:
            url = f"https://t.me/{username}/{message.id}"
        elif isinstance(entity, tl_types.Channel):
            url = f"https://t.me/c/{entity.id}/{message.id}"
        else:
            self._announcer.announce("A message link is not available for this chat")
            return
        display = Gdk.Display.get_default()
        if display is None:
            self._announcer.announce("System clipboard is unavailable")
            return
        display.get_clipboard().set(url)
        self._announcer.announce(f"Message link copied: {url}")

    def _on_forward_context_message(self, action: Gio.SimpleAction, param: None) -> None:
        message, source = self._get_context_message_and_chat()
        if message is None or source is None:
            return
        self._start_forwarding_messages([message], source)

    def _get_selected_messages(self) -> list[Any]:
        messages = []
        row = self._messages_listbox.get_first_child()
        while row is not None:
            if isinstance(row, MessageRow) and any(getattr(item, "id", None) in self._selected_message_ids for item in row.messages):
                messages.extend(row.messages)
            row = row.get_next_sibling()
        return messages

    def _clear_selected_messages(self) -> None:
        """Clear multi-selection and its visual markers."""
        row = self._messages_listbox.get_first_child()
        while row is not None:
            if isinstance(row, MessageRow):
                row._selected_for_forwarding = False
                row.remove_css_class("forward-selected")
                row._update_accessibility()
            row = row.get_next_sibling()
        self._selected_message_ids.clear()

    def _toggle_focused_message_selection(self) -> bool:
        focus = self.get_focus()
        if not self._is_widget_inside(focus, self._messages_listbox):
            return False
        row = self._get_focused_message_row(focus)
        if not isinstance(row, MessageRow):
            self._announcer.announce("Focus a message to select it")
            return True
        message_ids = {int(item.id) for item in row.messages if getattr(item, "id", None)}
        if not message_ids:
            return True
        if message_ids.issubset(self._selected_message_ids):
            self._selected_message_ids.difference_update(message_ids)
            row._selected_for_forwarding = False
            row.remove_css_class("forward-selected")
            row._update_accessibility()
            self._announcer.announce("Message deselected")
        else:
            self._selected_message_ids.update(message_ids)
            row._selected_for_forwarding = True
            row.add_css_class("forward-selected")
            row._update_accessibility()
            self._announcer.announce(f"Message selected. {len(self._selected_message_ids)} selected")
        return True

    def _copy_messages_text(self, messages: list[Any]) -> None:
        text = "\\n\\n".join(
            str(getattr(message, "text", "") or "")
            for message in messages if getattr(message, "text", None)
        )
        if not text:
            self._announcer.announce("Selected messages contain no text")
            return
        display = Gdk.Display.get_default()
        if display is None:
            self._announcer.announce("System clipboard is unavailable")
            return
        display.get_clipboard().set(text)
        self._announcer.announce(f"Copied text from {len(messages)} messages")

    def _on_forward_messages_shortcut(self, *args: Any) -> bool:
        focus = self.get_focus()
        if not self._is_widget_inside(focus, self._messages_listbox):
            self._announcer.announce("Focus a message before forwarding")
            return True
        selected = self._get_selected_messages()
        if not selected:
            row = self._get_focused_message_row(focus)
            if isinstance(row, MessageRow):
                selected = list(row.messages)
        if not selected or self._current_dialog is None:
            self._announcer.announce("Select one or more messages to forward")
            return True
        self._start_forwarding_messages(selected, self._current_dialog.entity)
        return True

    def _start_forwarding_messages(self, messages: list[Any], source: Any) -> None:
        folders: list[tuple[str, list[Any]]] = [("All chats", self._get_dialogs_for_folder(0))]
        folders.append(("Archive", self._get_dialogs_for_folder(1)))
        for folder in self._folder_filters:
            folder_id = int(getattr(folder, "id", 0))
            if folder_id:
                folders.append((self._folder_title(folder), self._get_dialogs_for_folder(folder_id)))
        dialog = ForwardDialog(
            parent=self, client=self._client, folders=folders,
            on_select=lambda destination, topic_id: self._forward_context_message_to(
                destination, messages, source, topic_id
            ),
        )
        dialog.present()

    def _on_save_to_saved_messages(self, action: Gio.SimpleAction, param: None) -> None:
        """Forward the selected message to the user's Saved Messages."""
        message, source = self._get_context_message_and_chat()
        if message is None or source is None:
            return
        create_task_with_callback(
            self._client.forward_messages("me", message, source),
            lambda _result: self._announcer.announce("Message saved to Saved Messages"),
            lambda error: self._announcer.announce(f"Failed to save message: {error}"),
        )

    def _forward_context_message_to(
        self, destination: Any, messages: list[Any], source: Any, topic_id: int | None = None
    ) -> None:
        destination_name = getattr(destination, "title", None) or getattr(
            destination, "first_name", None
        ) or "chat"
        create_task_with_callback(
            self._client.forward_messages(destination, messages, source, top_msg_id=topic_id),
            lambda _result: self._announcer.announce(
                f"{len(messages)} message(s) forwarded to {destination_name}"
            ),
            lambda error: self._announcer.announce(f"Failed to forward messages: {error}"),
        )

    def _on_save_context_message_media(self, action: Gio.SimpleAction, param: None) -> None:
        message, _chat = self._get_context_message_and_chat()
        if message is None or getattr(message, "media", None) is None:
            return
        file_dialog = Gtk.FileDialog()
        media_name = getattr(getattr(message, "file", None), "name", None)
        file_dialog.set_initial_name(media_name or f"telegram-media-{message.id}")
        file_dialog.save(self, None, self._on_save_context_message_media_response)

    def _on_save_context_message_media_response(self, dialog: Gtk.FileDialog, result: Any) -> None:
        try:
            file = dialog.save_finish(result)
            path = file.get_path()
            if not path:
                raise RuntimeError("The selected destination is not a local file")
        except GLib.Error as error:
            logger.info("Saving message media cancelled or failed: %s", error)
            return
        message, _chat = self._get_context_message_and_chat()
        if message is None:
            return
        destination = Path(path)
        create_task_with_callback(
            self._client.download_media(message, destination),
            lambda saved: self._announcer.announce(
                f"Media saved to {saved or destination}"
            ),
            lambda error: self._announcer.announce(f"Failed to save media: {error}"),
        )

    def _on_toggle_pin_context_message(self, action: Gio.SimpleAction, param: None) -> None:
        message, chat = self._get_context_message_and_chat()
        if message is None or chat is None:
            return
        pinned = not bool(getattr(message, "pinned", False))
        create_task_with_callback(
            self._client.pin_message(chat, message, pinned=pinned),
            lambda _result: self._announcer.announce(
                "Message pinned" if pinned else "Message unpinned"
            ),
            lambda error: self._announcer.announce(f"Failed to change message pin: {error}"),
        )

    def _on_reply_to_message(self, action: Gio.SimpleAction, param: None) -> None:
        """Reply to the selected message from context menu."""
        message = self._context_menu_message
        if not message:
            return

        # Use the same logic as _on_message_activated
        self._reply_to_message = message

        # Update reply indicator
        sender = self._get_message_sender_name(message)
        self._reply_to_label.set_label(tr(f"Replying to {sender}"))

        # Set preview text
        preview = truncate_text(format_message_preview(message), 60)
        self._reply_preview_label.set_label(preview)

        # Show reply indicator
        self._reply_box.set_visible(True)

        # Focus message entry
        self._message_entry.grab_focus()
        self._announcer.announce(f"Replying to {sender}")

    def _on_view_sender_profile(self, action: Gio.SimpleAction, param: None) -> None:
        """View the profile of the message sender."""
        message = self._context_menu_message
        if not message or not message.sender:
            self._announcer.announce("Cannot view profile for this message")
            return

        self._show_profile_dialog(message.sender)

    def _show_profile_dialog(
        self,
        user: Any,
        on_message: Callable[[Any], None] | None = None,
    ) -> None:
        """Show profile dialog for a user.

        Args:
            user: The user entity to display.
            on_message: Optional callback when "Message" is clicked.
        """

        def default_on_message(selected_user: Any) -> None:
            """Default handler for messaging from profile dialog."""
            self._on_search_select(selected_user)

        dialog = ProfileDialog(
            parent=self,
            client=self._client,
            user=user,
            on_message=on_message or default_on_message,
        )
        dialog.present()

    # =========================================================================
    # Edit Message
    # =========================================================================

    def _on_edit_message(self, action: Gio.SimpleAction, param: None) -> None:
        """Enter edit mode for a message."""
        message = self._context_menu_message
        if not message or not message.out or not message.text:
            return

        # Clear any reply state first
        self._clear_reply()

        # Set editing state
        self._editing_message = message

        # Show edit indicator
        preview = message.text[:60]
        if len(message.text) > 60:
            preview += "..."
        self._edit_preview_label.set_label(preview)
        self._edit_box.set_visible(True)

        # Populate message entry with current text
        self._set_message_entry_text(message.text)
        self._message_entry.grab_focus()

        self._announcer.announce("Editing message")

    def _on_cancel_edit(self, button: Gtk.Button) -> None:
        """Cancel editing a message."""
        self._clear_edit()
        self._announcer.announce("Edit cancelled")
        self._message_entry.grab_focus()

    def _clear_edit(self) -> None:
        """Clear the edit state."""
        self._editing_message = None
        self._edit_box.set_visible(False)
        self._edit_preview_label.set_label(tr(""))
        self._set_message_entry_text("")

    # =========================================================================
    # Delete Message
    # =========================================================================

    def _on_delete_message_for_all(self, action: Gio.SimpleAction, param: None) -> None:
        """Delete selected messages for everyone, or the context message."""
        message = self._context_menu_message
        if message is not None:
            self._delete_message(message, revoke=True)

    def _on_delete_message_for_me(self, action: Gio.SimpleAction, param: None) -> None:
        """Delete selected messages for self, or the context message."""
        message = self._context_menu_message
        if message is not None:
            self._delete_message(message, revoke=False)

    def _delete_message(self, message: Any, revoke: bool) -> None:
        """Delete selected messages, or the focused/context message when none are selected."""
        if not self._current_dialog:
            return

        selected = self._get_selected_messages()
        messages = selected if selected else [message]
        message_ids = list(dict.fromkeys(
            int(item.id) for item in messages if getattr(item, "id", None) is not None
        ))
        if not message_ids:
            return

        action_text = "for everyone" if revoke else "for me"
        self._announcer.announce(
            f"Deleting {len(message_ids)} messages {action_text}"
            if len(message_ids) > 1
            else f"Deleting message {action_text}"
        )

        create_task_with_callback(
            self._client.delete_messages(
                self._current_dialog.entity,
                message_ids,
                revoke=revoke,
            ),
            lambda _: self._on_messages_deleted(messages),
            self._on_message_delete_error,
        )

    def _on_messages_deleted(self, messages: list[Any]) -> None:
        for message in messages:
            self._on_message_deleted(message, announce=False)
        self._announcer.announce(
            f"{len(messages)} messages deleted" if len(messages) > 1 else "Message deleted"
        )

    def _on_message_deleted(self, message: Any, *, announce: bool = True) -> None:
        """Remove a deleted message and restore focus to a nearby surviving row."""
        message_id = getattr(message, "id", None)
        focus_before = self.get_focus()
        row = self._message_rows.get(message_id)
        original_row_index = row.get_index() if row is not None else None
        focus_was_inside_row = bool(
            row and focus_before and self._is_widget_inside(focus_before, row)
        )
        log_event(
            "message_row_removal_started",
            message_id=message_id,
            row_index=original_row_index,
            row_message_ids=[
                int(item.id) for item in getattr(row, "messages", [])
                if getattr(item, "id", None) is not None
            ],
            focus_widget=type(focus_before).__name__ if focus_before else None,
            focus_inside_row=focus_was_inside_row,
            row_found=row is not None,
        )
        self._selected_message_ids.discard(message_id)
        row = self._message_rows.pop(message_id, None)
        row_removed = False
        if row is not None:
            became_empty = row.remove_album_message(message_id)
            if became_empty:
                self._messages_listbox.remove(row)
                row_removed = True
                for tracked_id, tracked_row in list(self._message_rows.items()):
                    if tracked_row is row:
                        del self._message_rows[tracked_id]
            else:
                for album_message in row.messages:
                    self._message_rows[album_message.id] = row

        # Removing the focused Gtk.ListBoxRow can leave GTK focus on the list
        # itself (or nowhere). Restore it only when focus was inside the row;
        # never steal focus from the composer or another control.
        focus_target = None
        if focus_was_inside_row and original_row_index is not None:
            if row is not None and not row_removed:
                focus_target = row
            else:
                # The row now at the old index is the next message. If the
                # deleted row was last, fall back to the previous message.
                focus_target = self._messages_listbox.get_row_at_index(original_row_index)
                if focus_target is None and original_row_index > 0:
                    focus_target = self._messages_listbox.get_row_at_index(
                        original_row_index - 1
                    )
            if focus_target is not None:
                focus_target.grab_focus()

        focus_after = self.get_focus()
        focus_row = focus_after
        while focus_row is not None and not isinstance(focus_row, MessageRow):
            focus_row = focus_row.get_parent()
        focus_message_ids = [
            int(item.id) for item in getattr(focus_row, "messages", [])
            if getattr(item, "id", None) is not None
        ]
        target_message_ids = [
            int(item.id) for item in getattr(focus_target, "messages", [])
            if getattr(item, "id", None) is not None
        ]
        log_event(
            "message_row_removal_finished",
            message_id=message_id,
            has_message_rows=self._messages_listbox.get_first_child() is not None,
            focus_widget=type(focus_after).__name__ if focus_after else None,
            focused_row_index=focus_row.get_index() if focus_row is not None else None,
            focused_row_message_ids=focus_message_ids,
            focus_target_message_ids=target_message_ids,
            focus_restored=bool(focus_target and focus_target is focus_row),
        )
        if announce:
            self._announcer.announce("Message deleted")

    def _on_message_delete_error(self, error: Exception) -> None:
        """Handle message deletion error."""
        self._announcer.announce(f"Failed to delete message: {error}")
        logger.exception("Failed to delete message: %s", error)

 
# Development diagnostics: trace user-facing callbacks and navigation workflows.
_DIAGNOSTIC_CALLBACK_PREFIXES = (
    "on_", "_on_", "_handle_", "_switch_", "_load_", "_open_",
    "_navigate_", "_send_", "_delete_", "_mark_", "_select_",
    "_forward_", "_download_", "_upload_", "_play_", "_pause_",
    "_seek_", "_toggle_", "_move_", "_archive_", "_mute_", "_pin_",
    "_leave_", "_join_", "_search_", "_refresh_", "_edit_", "_reply_",
    "_copy_", "_save_", "_cancel_", "_start_", "_stop_", "_clear_",
    "_add_", "_remove_", "_update_",
)
instrument_class(ChatRow, include=lambda name: name.startswith(("on_", "_on_")))
instrument_class(
    MessageRow,
    include=lambda name: name.startswith(("on_", "_on_", "_activate_", "_build_")),
)
instrument_class(
    MainWindow,
    include=lambda name: name.startswith(_DIAGNOSTIC_CALLBACK_PREFIXES)
    or name in {
        "load_dialogs", "update_dialog", "update_dialog_list", "add_dialog",
        "notify", "announce", "mark_target_read", "mark_as_read", "is_read",
        "set_muted", "update_user_status", "toggle_media_playback",
        "seek_media_by", "cycle_media_speed",
    },
)
