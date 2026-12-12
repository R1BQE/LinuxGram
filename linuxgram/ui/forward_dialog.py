"""Accessible recipient picker for forwarding Telegram messages."""

from collections.abc import Callable
from typing import Any

import gi

gi.require_version("Gtk", "4.0")
from gi.repository import Gtk

from linuxgram.utils.async_bridge import create_task_with_callback


class ForwardDialog(Gtk.Window):
    """Choose a folder, chat, or forum topic as a forwarding destination."""

    def __init__(
        self,
        parent: Gtk.Window,
        client: Any,
        folders: list[tuple[str, list[Any]]],
        on_select: Callable[[Any, int | None], None],
    ) -> None:
        super().__init__(
            title="Forward messages",
            transient_for=parent,
            modal=True,
            default_width=460,
            default_height=560,
        )
        self._client = client
        self._folders = folders
        self._on_select = on_select
        self._current_dialogs: list[Any] = []
        self._current_destination: Any = None
        self._build_ui()

    def _build_ui(self) -> None:
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        box.set_margin_start(12)
        box.set_margin_end(12)
        box.set_margin_top(12)
        box.set_margin_bottom(12)

        self._folder_model = Gtk.StringList.new([name for name, _ in self._folders])
        self._folder_dropdown = Gtk.DropDown(model=self._folder_model)
        self._folder_dropdown.update_property(
            [Gtk.AccessibleProperty.LABEL], ["Choose chat folder"]
        )
        self._folder_dropdown.connect("notify::selected", self._on_folder_changed)
        box.append(self._folder_dropdown)

        self._search = Gtk.SearchEntry()
        self._search.set_placeholder_text("Search chats in selected folder")
        self._search.update_property(
            [Gtk.AccessibleProperty.LABEL], ["Search chats in selected folder"]
        )
        self._search.connect("search-changed", self._render_rows)
        box.append(self._search)

        self._back_button = Gtk.Button(label="Back to chats")
        self._back_button.update_property(
            [Gtk.AccessibleProperty.LABEL], ["Back to chat list"]
        )
        self._back_button.set_visible(False)
        self._back_button.connect("clicked", self._on_back_to_chats)
        box.append(self._back_button)

        self._status = Gtk.Label(label="Choose a folder and recipient")
        self._status.set_xalign(0)
        self._status.set_wrap(True)
        box.append(self._status)

        scrolled = Gtk.ScrolledWindow()
        scrolled.set_vexpand(True)
        self._list = Gtk.ListBox()
        self._list.set_selection_mode(Gtk.SelectionMode.SINGLE)
        self._list.set_activate_on_single_click(True)
        self._list.update_property(
            [Gtk.AccessibleProperty.LABEL], ["Forwarding destinations"]
        )
        self._list.connect("row-activated", self._on_row_activated)
        scrolled.set_child(self._list)
        box.append(scrolled)

        self.set_child(box)
        self._folder_dropdown.set_selected(0)
        self._folder_dropdown.grab_focus()

    def _on_folder_changed(self, dropdown: Gtk.DropDown, _param: Any) -> None:
        index = dropdown.get_selected()
        if index >= len(self._folders):
            return
        self._current_dialogs = self._folders[index][1]
        self._current_destination = None
        self._status.set_label(
            f"{self._folders[index][0]}: {len(self._current_dialogs)} chats"
        )
        self._render_rows()

    def _clear_rows(self) -> None:
        while (row := self._list.get_first_child()) is not None:
            self._list.remove(row)

    def _render_rows(self, *_args: Any) -> None:
        self._back_button.set_visible(False)
        self._search.set_visible(True)
        self._folder_dropdown.set_sensitive(True)
        self._clear_rows()
        query = self._search.get_text().casefold().strip()
        for dialog in self._current_dialogs:
            name = str(getattr(dialog, "name", "") or "Unknown chat")
            if query and query not in name.casefold():
                continue
            row = Gtk.ListBoxRow()
            row.destination = dialog.entity
            row.topic_id = None
            label = Gtk.Label(label=name)
            label.set_xalign(0)
            label.set_margin_start(10)
            label.set_margin_end(10)
            label.set_margin_top(8)
            label.set_margin_bottom(8)
            row.set_child(label)
            row.update_property([Gtk.AccessibleProperty.LABEL], [name])
            self._list.append(row)
        count = sum(
            1 for dialog in self._current_dialogs
            if not query or query in str(getattr(dialog, "name", "")).casefold()
        )
        self._status.set_label(f"{count} chats. Activate a chat to choose it.")

    def _on_row_activated(self, _listbox: Gtk.ListBox, row: Gtk.ListBoxRow) -> None:
        destination = getattr(row, "destination", None)
        if destination is None:
            return
        if getattr(row, "topic_id", None) is not None:
            self._on_select(destination, row.topic_id)
            self.close()
            return
        if getattr(destination, "forum", False):
            self._current_destination = destination
            self._load_topics(destination)
            return
        self._on_select(destination, None)
        self.close()

    def _load_topics(self, destination: Any) -> None:
        self._clear_rows()
        self._back_button.set_visible(True)
        self._search.set_visible(False)
        self._folder_dropdown.set_sensitive(False)
        self._status.set_label("Loading forum topics…")
        create_task_with_callback(
            self._client.get_forum_topics(destination),
            lambda topics: self._show_topics(destination, topics),
            lambda error: self._status.set_label(f"Could not load topics: {error}"),
        )

    def _show_topics(self, destination: Any, topics: list[Any]) -> None:
        self._back_button.set_visible(True)
        self._search.set_visible(False)
        self._folder_dropdown.set_sensitive(False)
        self._clear_rows()
        general = Gtk.ListBoxRow()
        general.destination = destination
        general.topic_id = 1
        general.set_child(Gtk.Label(label="General topic", xalign=0))
        general.update_property(
            [Gtk.AccessibleProperty.LABEL], ["General topic"]
        )
        self._list.append(general)
        for topic in topics:
            if not hasattr(topic, "title"):
                continue
            row = Gtk.ListBoxRow()
            row.destination = destination
            row.topic_id = int(topic.id)
            label = Gtk.Label(label=str(topic.title or f"Topic {topic.id}"))
            label.set_xalign(0)
            label.set_margin_start(10)
            label.set_margin_end(10)
            label.set_margin_top(8)
            label.set_margin_bottom(8)
            row.set_child(label)
            row.update_property(
                [Gtk.AccessibleProperty.LABEL], [f"{label.get_label()}, topic"]
            )
            self._list.append(row)
        self._status.set_label(
            f"{getattr(destination, 'title', 'Forum group')}: "
            f"{len(topics)} topics. Choose a destination topic."
        )
        first = self._list.get_row_at_index(0)
        if first is not None:
            self._list.select_row(first)
            first.grab_focus()

    def _on_back_to_chats(self, _button: Gtk.Button) -> None:
        self._current_destination = None
        self._render_rows()
        self._status.set_label("Choose a chat or forum group")
        self._search.grab_focus()
