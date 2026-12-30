"""Accessible Forum Topics dialog for Telegram Forum Supergroups."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import wx

from linuxgram.core.user_message import plain
from linuxgram.services.chat_service import ChatService, extract_forum_topic_id


class TopicsDialog(wx.Dialog):
    """Lists Forum Topics with Enter to open, pagination, Create, Pin, Close, and Delete."""

    def __init__(
        self,
        parent: wx.Window,
        chat_id: int,
        title: str,
        chat_svc: ChatService,
        run_async: Callable[[Any], None],
        on_open_topic: Callable[[int, int], None],
    ) -> None:
        super().__init__(parent, title=f"Forum Topics — {title}", size=(560, 440))
        self._chat_id = chat_id
        self._chat_svc = chat_svc
        self._run_async = run_async
        self._on_open_topic = on_open_topic
        self._topics: list[dict[str, Any]] = []
        self._has_more = False

        root = wx.BoxSizer(wx.VERTICAL)
        self._list = wx.ListBox(self)
        self._list.SetName("Forum Topics")
        root.Add(self._list, 1, wx.ALL | wx.EXPAND, 10)

        self._status = wx.StaticText(self, label="Loading topics...")
        root.Add(self._status, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM | wx.EXPAND, 10)

        row = wx.BoxSizer(wx.HORIZONTAL)
        open_btn = wx.Button(self, label="Open Topic")
        open_btn.SetDefault()
        new_btn = wx.Button(self, label="New Topic...")
        pin_btn = wx.Button(self, label="Pin / Unpin")
        close_topic_btn = wx.Button(self, label="Close / Reopen")
        link_btn = wx.Button(self, label="Copy &Link")
        del_btn = wx.Button(self, label="Delete")
        self._more_btn = wx.Button(self, label="Load &More")
        self._more_btn.Hide()
        self._retry_btn = wx.Button(self, label="&Retry")
        self._retry_btn.Hide()
        close_btn = wx.Button(self, wx.ID_CLOSE, "&Close")
        self.SetEscapeId(wx.ID_CLOSE)

        for b in (open_btn, new_btn, pin_btn, close_topic_btn, link_btn, del_btn, self._more_btn, self._retry_btn):
            row.Add(b, 0, wx.RIGHT, 6)
        row.AddStretchSpacer()
        row.Add(close_btn, 0)
        root.Add(row, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM | wx.EXPAND, 10)
        self.SetSizer(root)

        self._list.Bind(wx.EVT_LISTBOX_DCLICK, lambda _e: self._open_selected())
        self._list.Bind(wx.EVT_KEY_DOWN, self._on_list_key)
        open_btn.Bind(wx.EVT_BUTTON, lambda _e: self._open_selected())
        new_btn.Bind(wx.EVT_BUTTON, self._on_new)
        pin_btn.Bind(wx.EVT_BUTTON, self._on_toggle_pinned)
        close_topic_btn.Bind(wx.EVT_BUTTON, self._on_toggle_closed)
        link_btn.Bind(wx.EVT_BUTTON, self._on_copy_link)
        del_btn.Bind(wx.EVT_BUTTON, self._on_delete)
        self._more_btn.Bind(wx.EVT_BUTTON, self._on_load_more)
        self._retry_btn.Bind(wx.EVT_BUTTON, lambda _e: self._run_async(self._load()))
        close_btn.Bind(wx.EVT_BUTTON, lambda _e: self.Close())

        self._run_async(self._load())
        self._list.SetFocus()

    async def _load(self, *, append: bool = False) -> None:
        try:
            kwargs: dict[str, Any] = {}
            if append and self._topics:
                tail = self._topics[-1]
                last_msg = tail.get("last_message") or {}
                kwargs = {
                    "offset_date": int(last_msg.get("date", 0) or 0),
                    "offset_message_id": int(last_msg.get("id", 0) or 0),
                    "offset_forum_topic_id": extract_forum_topic_id(tail),
                }
            topics = await self._chat_svc.get_forum_topics(self._chat_id, **kwargs)
            wx.CallAfter(self._apply, topics, append)
        except Exception as exc:
            wx.CallAfter(self._set_load_error, plain(exc))

    def _on_load_more(self, _event: wx.CommandEvent) -> None:
        self._status.SetLabel("Loading more topics...")
        self._run_async(self._load(append=True))

    def _set_load_error(self, message: str) -> None:
        if not self or self.IsBeingDeleted():
            return
        self._status.SetLabel(f"Could not load topics: {message}")
        self._retry_btn.Show()
        self.Layout()

    def _set_status(self, message: str) -> None:
        if not self or self.IsBeingDeleted():
            return
        self._status.SetLabel(message)

    def _on_list_key(self, event: wx.KeyEvent) -> None:
        if event.GetKeyCode() in (wx.WXK_RETURN, wx.WXK_NUMPAD_ENTER):
            self._open_selected()
            return
        event.Skip()

    def _apply(self, topics: list[dict[str, Any]], append: bool = False) -> None:
        if not self or self.IsBeingDeleted():
            return
        prev_idx = self._list.GetSelection()
        prev_tid = extract_forum_topic_id(self._topics[prev_idx]) if 0 <= prev_idx < len(self._topics) else 0
        self._retry_btn.Hide()
        if append:
            seen = {extract_forum_topic_id(t) for t in self._topics}
            fresh = [t for t in topics if extract_forum_topic_id(t) not in seen]
            self._topics.extend(fresh)
        else:
            self._topics = list(topics)
        self._has_more = len(topics) >= 50
        self._more_btn.Show(self._has_more)
        self._list.Clear()
        restore_idx = wx.NOT_FOUND
        for idx, t in enumerate(self._topics):
            info = t.get("info") or {}
            name = str(info.get("name") or "Topic")
            unread = int(t.get("unread_count", 0) or 0)
            parts = [name]
            if t.get("is_pinned"):
                parts.append("Pinned")
            if info.get("is_closed"):
                parts.append("Closed")
            if unread > 0:
                parts.append(f"{unread} unread")
            self._list.Append(" — ".join(parts))
            if prev_tid and extract_forum_topic_id(t) == prev_tid:
                restore_idx = idx
        if restore_idx != wx.NOT_FOUND:
            self._list.SetSelection(restore_idx)
        elif self._topics:
            fallback = min(max(0, prev_idx), len(self._topics) - 1) if prev_idx >= 0 else 0
            self._list.SetSelection(fallback)
        self._status.SetLabel(
            f"{len(self._topics)} topic(s)." if self._topics else "No topics found."
        )
        self.Layout()

    def _selected_topic(self) -> dict[str, Any] | None:
        idx = self._list.GetSelection()
        if 0 <= idx < len(self._topics):
            return self._topics[idx]
        return None

    def _open_selected(self) -> None:
        t = self._selected_topic()
        if t is None:
            return
        thread_id = extract_forum_topic_id(t)
        if not thread_id:
            self._set_status("Could not determine this topic's ID.")
            return
        self.EndModal(wx.ID_OK)
        self._on_open_topic(self._chat_id, thread_id)

    async def _mutate_and_reload(self, action_label: str, coro: Any) -> None:
        try:
            await coro
        except Exception as exc:
            wx.CallAfter(self._set_status, f"{action_label} failed: {plain(exc)}")
            return
        await self._load()

    def _on_new(self, _event: wx.CommandEvent) -> None:
        name = wx.GetTextFromUser("New topic name:", "Create Forum Topic", "", self)
        if name.strip():
            self._run_async(
                self._mutate_and_reload(
                    "Create topic",
                    self._chat_svc.create_forum_topic(self._chat_id, name.strip()),
                )
            )

    def _on_toggle_closed(self, _event: wx.CommandEvent) -> None:
        t = self._selected_topic()
        if t is None:
            return
        info = t.get("info") or {}
        tid = extract_forum_topic_id(t)
        if not tid:
            self._set_status("Could not determine this topic's ID.")
            return
        closed = bool(info.get("is_closed", False))
        self._run_async(
            self._mutate_and_reload(
                "Update topic",
                self._chat_svc.close_forum_topic(self._chat_id, tid, not closed),
            )
        )

    def _on_toggle_pinned(self, _event: wx.CommandEvent) -> None:
        t = self._selected_topic()
        if t is None:
            return
        tid = extract_forum_topic_id(t)
        if not tid:
            self._set_status("Could not determine this topic's ID.")
            return
        pinned = bool(t.get("is_pinned", False))
        self._run_async(
            self._mutate_and_reload(
                "Pin topic",
                self._chat_svc.toggle_forum_topic_pinned(self._chat_id, tid, not pinned),
            )
        )

    def _on_copy_link(self, _event: wx.CommandEvent) -> None:
        t = self._selected_topic()
        if t is None:
            return
        tid = extract_forum_topic_id(t)
        if not tid:
            self._set_status("Could not determine this topic's ID.")
            return
        self._set_status("Fetching topic link...")
        self._run_async(self._fetch_and_copy_link(tid))

    async def _fetch_and_copy_link(self, forum_topic_id: int) -> None:
        try:
            link = await self._chat_svc.get_forum_topic_link(self._chat_id, forum_topic_id)
            if not link:
                wx.CallAfter(self._set_status, "No link available for this topic.")
                return
            wx.CallAfter(self._copy_link_to_clipboard, link)
        except Exception as exc:
            wx.CallAfter(self._set_status, f"Could not fetch topic link: {plain(exc)}")

    def _copy_link_to_clipboard(self, link: str) -> None:
        if not self or self.IsBeingDeleted():
            return
        if wx.TheClipboard.Open():
            try:
                wx.TheClipboard.SetData(wx.TextDataObject(link))
            finally:
                wx.TheClipboard.Close()
            self._set_status(f"Copied topic link: {link}")
        else:
            self._set_status("Could not open clipboard to copy topic link.")

    def _on_delete(self, _event: wx.CommandEvent) -> None:
        t = self._selected_topic()
        if t is None:
            return
        info = t.get("info") or {}
        tid = extract_forum_topic_id(t)
        if not tid:
            self._set_status("Could not determine this topic's ID.")
            return
        name = str(info.get("name", "this topic"))
        if (
            wx.MessageBox(
                f"Delete topic '{name}'?",
                "Delete Topic",
                wx.YES_NO | wx.NO_DEFAULT | wx.ICON_WARNING,
                self,
            )
            == wx.YES
        ):
            self._run_async(
                self._mutate_and_reload(
                    "Delete topic",
                    self._chat_svc.delete_forum_topic(self._chat_id, tid),
                )
            )
