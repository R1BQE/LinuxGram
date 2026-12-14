"""Keyboard-accessible destination chooser for forwarding Telegram messages."""

from collections.abc import Callable
from typing import Any

import gi

gi.require_version("Gtk", "4.0")
from gi.repository import Gtk

from linuxgram.utils.i18n import tr
from linuxgram.utils.async_bridge import create_task_with_callback


class ForwardDialog(Gtk.Window):
    """Choose a folder, chat, or forum topic using Enter and Tab."""

    def __init__(
        self,
        parent: Gtk.Window,
        client: Any,
        folders: list[tuple[str, list[Any]]],
        on_select: Callable[[Any, int | None], None],
    ) -> None:
        super().__init__(
            title=tr("Forward messages"),
            transient_for=parent,
            modal=True,
            default_width=480,
            default_height=600,
        )
        self._client = client
        self._folders = folders
        self._on_select = on_select
        self._current_dialogs: list[Any] = []
        self._current_destination: Any = None
        self._build_ui()

    def _build_ui(self) -> None:
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        for setter in (
            box.set_margin_start,
            box.set_margin_end,
            box.set_margin_top,
            box.set_margin_bottom,
        ):
            setter(12)

        self._status = Gtk.Label(label=tr("Choose a folder. Press Enter to open it."))
        self._status.set_xalign(0)
        self._status.set_wrap(True)
        box.append(self._status)

        folder_label = Gtk.Label(label=tr("Folders"))
        folder_label.set_xalign(0)
        box.append(folder_label)

        folder_scroll = Gtk.ScrolledWindow()
        folder_scroll.set_min_content_height(130)
        self._folder_list = Gtk.ListBox()
        self._folder_list.set_selection_mode(Gtk.SelectionMode.SINGLE)
        self._folder_list.set_activate_on_single_click(False)
        self._folder_list.update_property(
            [Gtk.AccessibleProperty.LABEL], [tr("Folders")]
        )
        self._folder_list.connect("row-activated", self._on_folder_activated)
        folder_scroll.set_child(self._folder_list)
        box.append(folder_scroll)

        chat_label = Gtk.Label(label=tr("Chats in selected folder"))
        chat_label.set_xalign(0)
        box.append(chat_label)

        chat_scroll = Gtk.ScrolledWindow()
        chat_scroll.set_vexpand(True)
        self._chat_list = Gtk.ListBox()
        self._chat_list.set_selection_mode(Gtk.SelectionMode.SINGLE)
        self._chat_list.set_activate_on_single_click(False)
        self._chat_list.update_property(
            [Gtk.AccessibleProperty.LABEL], [tr("Chats in selected folder")]
        )
        self._chat_list.connect("row-activated", self._on_chat_activated)
        chat_scroll.set_child(self._chat_list)
        box.append(chat_scroll)

        self._search = Gtk.SearchEntry()
        self._search.set_placeholder_text(tr("Filter chats"))
        self._search.update_property(
            [Gtk.AccessibleProperty.LABEL], [tr("Filter chats in selected folder")]
        )
        self._search.connect("search-changed", self._render_chats)
        box.append(self._search)

        self._back_button = Gtk.Button(label=tr("Back to chats"))
        self._back_button.update_property(
            [Gtk.AccessibleProperty.LABEL], [tr("Back to chat list")]
        )
        self._back_button.set_visible(False)
        self._back_button.connect("clicked", self._on_back_to_chats)
        box.append(self._back_button)

        topic_scroll = Gtk.ScrolledWindow()
        topic_scroll.set_vexpand(True)
        self._topic_list = Gtk.ListBox()
        self._topic_list.set_selection_mode(Gtk.SelectionMode.SINGLE)
        self._topic_list.set_activate_on_single_click(False)
        self._topic_list.update_property(
            [Gtk.AccessibleProperty.LABEL], [tr("Forum topics")]
        )
        self._topic_list.connect("row-activated", self._on_topic_activated)
        topic_scroll.set_child(self._topic_list)
        self._topic_scroll = topic_scroll
        self._topic_label = Gtk.Label(label=tr("Forum topics"))
        self._topic_label.set_xalign(0)
        self._topic_label.set_visible(False)
        self._topic_scroll.set_visible(False)
        box.append(self._topic_label)
        box.append(self._topic_scroll)

        self.set_child(box)

        for name, dialogs in self._folders:
            row = Gtk.ListBoxRow()
            row.folder_dialogs = dialogs
            label = Gtk.Label(label=name)
            label.set_xalign(0)
            label.set_margin_start(10)
            label.set_margin_end(10)
            label.set_margin_top(7)
            label.set_margin_bottom(7)
            row.set_child(label)
            row.update_property(
                [Gtk.AccessibleProperty.LABEL],
                [tr(f"{name}, {len(dialogs)} chats")],
            )
            self._folder_list.append(row)

        first = self._folder_list.get_row_at_index(0)
        if first is not None:
            self._folder_list.select_row(first)
            first.grab_focus()

    def _clear_list(self, listbox: Gtk.ListBox) -> None:
        while (row := listbox.get_first_child()) is not None:
            listbox.remove(row)

    def _on_folder_activated(
        self, _listbox: Gtk.ListBox, row: Gtk.ListBoxRow
    ) -> None:
        self._current_dialogs = list(row.folder_dialogs)
        self._search.set_text("")
        self._render_chats()
        name = row.get_child().get_label()
        self._status.set_label(
            tr(f"{name} selected. Press Tab to move to its chat list.")
        )

    def _render_chats(self, *_args: Any) -> None:
        self._clear_list(self._chat_list)
        query = self._search.get_text().casefold().strip()
        shown = 0
        for dialog in self._current_dialogs:
            name = str(getattr(dialog, "name", "") or tr("Unknown chat"))
            if query and query not in name.casefold():
                continue
            row = Gtk.ListBoxRow()
            row.destination = dialog.entity
            label = Gtk.Label(label=name)
            label.set_xalign(0)
            label.set_margin_start(10)
            label.set_margin_end(10)
            label.set_margin_top(7)
            label.set_margin_bottom(7)
            row.set_child(label)
            row.update_property([Gtk.AccessibleProperty.LABEL], [name])
            self._chat_list.append(row)
            shown += 1
        self._status.set_label(
            tr(f"{shown} chats. Focus the chat list and press Enter to select a destination.")
        )

    def _on_chat_activated(
        self, _listbox: Gtk.ListBox, row: Gtk.ListBoxRow
    ) -> None:
        destination = getattr(row, "destination", None)
        if destination is None:
            return
        if getattr(destination, "forum", False):
            self._current_destination = destination
            self._load_topics(destination)
            return
        self._on_select(destination, None)
        self.close()

    def _load_topics(self, destination: Any) -> None:
        self._status.set_label(tr("Loading forum topics…"))
        self._chat_list.set_sensitive(False)
        create_task_with_callback(
            self._client.get_forum_topics(destination),
            lambda topics: self._show_topics(destination, topics),
            lambda error: self._topics_failed(error),
        )

    def _topics_failed(self, error: Exception) -> None:
        self._chat_list.set_sensitive(True)
        self._status.set_label(tr(f"Could not load topics: {error}"))
        self._chat_list.grab_focus()

    def _show_topics(self, destination: Any, topics: list[Any]) -> None:
        self._clear_list(self._topic_list)
        self._chat_list.set_visible(False)
        self._search.set_visible(False)
        self._topic_label.set_visible(True)
        self._topic_scroll.set_visible(True)
        self._back_button.set_visible(True)
        self._chat_list.set_sensitive(True)

        topic_items = [topic for topic in topics if hasattr(topic, "id")]
        if not topic_items:
            self._on_select(destination, None)
            self.close()
            return

        if not any(int(topic.id) == 1 for topic in topic_items):
            general = Gtk.ListBoxRow()
            general.destination = destination
            general.topic_id = 1
            general.set_child(Gtk.Label(label=tr("General topic"), xalign=0))
            general.update_property(
                [Gtk.AccessibleProperty.LABEL], [tr("General topic")]
            )
            self._topic_list.append(general)

        for topic in topic_items:
            row = Gtk.ListBoxRow()
            row.destination = destination
            row.topic_id = int(topic.id)
            title = str(getattr(topic, "title", "") or tr(f"Topic {topic.id}"))
            label = Gtk.Label(label=title)
            label.set_xalign(0)
            label.set_margin_start(10)
            label.set_margin_end(10)
            label.set_margin_top(7)
            label.set_margin_bottom(7)
            row.set_child(label)
            row.update_property(
                [Gtk.AccessibleProperty.LABEL], [tr(f"{title}, topic")]
            )
            self._topic_list.append(row)

        destination_title = getattr(destination, "title", None) or tr("Forum group")
        self._status.set_label(
            tr(
                f"{destination_title}: {len(topic_items)} topics. "
                "Press Enter on a topic to forward."
            )
        )
        first = self._topic_list.get_row_at_index(0)
        if first is not None:
            self._topic_list.select_row(first)
            first.grab_focus()

    def _on_topic_activated(
        self, _listbox: Gtk.ListBox, row: Gtk.ListBoxRow
    ) -> None:
        self._on_select(row.destination, row.topic_id)
        self.close()

    def _on_back_to_chats(self, _button: Gtk.Button) -> None:
        self._current_destination = None
        self._topic_scroll.set_visible(False)
        self._topic_label.set_visible(False)
        self._back_button.set_visible(False)
        self._chat_list.set_visible(True)
        self._search.set_visible(True)
        self._chat_list.grab_focus()
        self._status.set_label(tr("Choose a chat from the selected folder."))
