"""Accessible dialog for capturing one keyboard shortcut."""

from __future__ import annotations

import wx

from linuxgram.ui.shortcut_config import display_gesture, gesture_from_key_event


class ShortcutCaptureDialog(wx.Dialog):
    def __init__(self, parent: wx.Window) -> None:
        super().__init__(parent, title="Assign keyboard shortcut", size=(430, 170))
        root = wx.BoxSizer(wx.VERTICAL)
        root.Add(
            wx.StaticText(
                self,
                label="Press the key combination you want to assign. "
                      "Use Ctrl, Alt or Super with a key, or a function key.",
            ),
            0,
            wx.ALL | wx.EXPAND,
            12,
        )
        self._capture = wx.TextCtrl(
            self, value="Waiting for a key combination…", style=wx.TE_READONLY
        )
        self._capture.SetName("Press a key combination")
        root.Add(self._capture, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM | wx.EXPAND, 12)
        root.Add(
            wx.StaticText(self, label="Escape cancels. A combination is accepted immediately."),
            0,
            wx.LEFT | wx.RIGHT | wx.BOTTOM,
            12,
        )
        self.SetSizerAndFit(root)
        self._gesture: str | None = None
        self._capture.Bind(wx.EVT_KEY_DOWN, self._on_key_down)
        self.Bind(wx.EVT_CHAR_HOOK, self._on_key_down)
        wx.CallAfter(self._capture.SetFocus)

    @property
    def gesture(self) -> str | None:
        return self._gesture

    def _on_key_down(self, event: wx.KeyEvent) -> None:
        if event.GetKeyCode() == wx.WXK_ESCAPE:
            self.EndModal(wx.ID_CANCEL)
            return
        gesture = gesture_from_key_event(event)
        if gesture:
            self._gesture = gesture
            self._capture.SetValue(display_gesture(gesture))
            self.EndModal(wx.ID_OK)
            return
        event.Skip()
