"""Searchable keyboard reference, exposed through native controls."""

import wx

from linuxgram.ui.shortcut_config import (
    CORE_SHORTCUTS,
    display_gesture,
    effective_shortcuts,
)

SHORTCUTS = (
    "Ctrl+K — Search chats and messages (in message composer, Ctrl+K inserts a link)",
    "Ctrl+F — Search chats and messages from anywhere, including the composer",
    "Ctrl+Page Down — Load more message results in search",
    "Down or Up in search — Move to the first or last result",
    "Ctrl+N — Open contacts",
    "Ctrl+Shift+S — Saved Messages",
    "Ctrl+1 through Ctrl+9 — Switch folders in the chat list",
    "Ctrl+Shift+A — Archive or restore a chat",
    "Ctrl+Shift+U — Mark the highlighted chat as read or unread",
    "Ctrl+Shift+P — Pin or unpin a chat",
    "F6 — Switch between chats and messages when both panes are visible",
    "Escape — Clear sidebar search or return to the chat list",
    "Tab — Explore links and actions on a message",
    "Alt+Up — Jump to the original message of a reply",
    "Ctrl+Space — Select or deselect a message",
    "Ctrl+Shift+R — Reply to the selected message",
    "Ctrl+R — Start or stop and send a voice message",
    "Escape while recording — Cancel voice recording",
    "Ctrl+V — Paste files, images, screenshots, or SVG",
    "F2 — Edit the selected message",
    "Ctrl+C — Copy the selected message",
    "Ctrl+Shift+B — Star or unstar the selected message on this device",
    "Ctrl+Alt+B — Browse starred messages",
    "Enter on bot message — Open bot buttons (also in context menu)",
    "Space — Play or pause a voice message",
    "Alt+Left or Alt+Right — Seek by five seconds",
    "Ctrl+Shift+H — Call history and redial",
    "Ctrl+Alt+D — Call noise filters and diagnostics",
    "Ctrl+A — Answer in a private call window",
    "Ctrl+E — Decline or hang up in a private call window",
    "Ctrl+M — Mute or unmute in a private call window",
    "Ctrl+H — Hold or resume in a private call window",
    "Ctrl+D — Read status and duration in a private call window",
    "Ctrl+, — Settings",
    "Ctrl+Shift+J — Find and run an Integrated command",
    "Ctrl+Alt+F — Add or remove a favorite chat",
    "Ctrl+Alt+R — Recently opened chats",
    "Ctrl+Alt+U — Next unread chat",
    "Ctrl+Shift+F — Filter loaded messages by sender, type, date and text",
    "Alt+Down — Return from a message jump",
    "Alt+1 through Alt+9 — Review recent messages without moving focus",
    "Ctrl+Alt+I — Message details",
    "Ctrl+Alt+X — Mark both ends of a message range",
    "Ctrl+Alt+Q — Quick replies",
    "Ctrl+Alt+W — Draft statistics",
    "Shift+Enter — New line in a message",
    "Ctrl+Enter — Send a multiline message",
    "F1 — Keyboard shortcuts",
)


class ShortcutHelp(wx.Dialog):
    def __init__(self, parent, overrides=None):
        super().__init__(parent, title="Keyboard shortcuts", size=(620, 460))
        effective = effective_shortcuts(overrides)
        editable_defaults = {item.default.replace(" ", "").casefold() for item in CORE_SHORTCUTS}
        legacy = []
        for row in SHORTCUTS:
            gesture = row.split(" — ", 1)[0].replace(" ", "").casefold()
            if gesture in editable_defaults or gesture == "ctrl+," or "through" in gesture:
                continue
            legacy.append(row)
        current = [
            f"{display_gesture(effective[item.id])} — {item.description}"
            for item in CORE_SHORTCUTS
        ]
        rows = current + legacy
        root = wx.BoxSizer(wx.VERTICAL)
        root.Add(wx.StaticText(self, label="&Find a command or key"), 0, wx.ALL, 8)
        self.search = wx.TextCtrl(self, name="Find a command or key")
        root.Add(self.search, 0, wx.EXPAND | wx.ALL, 8)
        self.results = wx.ListBox(self, choices=rows, name="Keyboard shortcuts")
        root.Add(self.results, 1, wx.EXPAND | wx.ALL, 8)
        root.Add(wx.Button(self, wx.ID_CANCEL, "Close"), 0, wx.ALL | wx.ALIGN_RIGHT, 8)
        self.SetSizer(root)
        self._all_rows = rows
        self.search.Bind(wx.EVT_TEXT, self.filter)
        self.search.SetFocus()

    def filter(self, event):
        query = self.search.GetValue().strip().casefold()
        rows = [row for row in self._all_rows if query in row.casefold()]
        self.results.Set(rows or ["No matching shortcuts"])
        self.results.SetSelection(0)
