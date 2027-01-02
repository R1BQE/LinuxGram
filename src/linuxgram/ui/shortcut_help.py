"""Searchable keyboard reference, exposed through native controls."""

import wx

from linuxgram.ui.shortcut_config import (
    CORE_SHORTCUTS,
    display_gesture,
    effective_shortcuts,
)

SHORTCUTS = (
    "Down or Up in search — Move to the first or last result",
    "Enter in the folder list — Open the selected folder",
    "Escape — Clear sidebar search or return to the chat list",
    "Tab — Explore links and actions on a message",
    "Enter on a bot message — Open bot buttons (also in the context menu)",
    "Escape while recording — Cancel voice recording",
    "Shift+Enter — Insert a new line in a message",
    "Ctrl+Enter — Send a multiline message when enabled in Appearance settings",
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
